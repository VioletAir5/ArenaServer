/** @file
 * @brief Serializes one private listener and one retiring mux
 * session.
 */
#include "RoomInputMultiplexListener.h"

#include <algorithm>
#include <chrono>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <utility>

#include <boost/asio/ip/tcp.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>

#include "rpc/MultiplexedServer.h"
#include "security/SecureErase.h"

namespace service::lobby::app
{
namespace
{
using Tcp = boost::asio::ip::tcp;
using Clock = std::chrono::steady_clock;
using Server = arena::internal_rpc::Server;
using Session = arena::internal_rpc::MultiplexedServer;
using namespace std::chrono_literals;

void add(std::uint64_t& value, std::uint64_t amount) noexcept
{
    value += std::min(amount, UINT64_MAX - value);
}
struct HandlerLoan
{
    explicit HandlerLoan(
        std::shared_ptr<std::atomic<std::size_t>> count
    )
        : pending(std::move(count))
    {
        ++*pending;
    }
    HandlerLoan(HandlerLoan&& other) noexcept
        : pending(std::move(other.pending))
    {
    }
    HandlerLoan(const HandlerLoan&) = delete;
    ~HandlerLoan()
    {
        if (pending)
            --*pending;
    }
    std::shared_ptr<std::atomic<std::size_t>> pending;
};
template <class Action> struct Tracked
{
    // Callback captures retire before the observer sees its loan
    // returned.
    HandlerLoan loan;
    Action action;
    template <class... Args> void operator()(Args&&... args)
    {
        action(std::forward<Args>(args)...);
    }
};
} // namespace

struct RoomInputMultiplexListener::State
    : std::enable_shared_from_this<State>
{
    State(
        boost::asio::any_io_executor executor,
        std::uint16_t port,
        std::size_t slots,
        Server::Config options,
        Server::Handler handler,
        std::shared_ptr<std::atomic<bool>> readiness,
        std::size_t maxResults
    )
        : owner(boost::asio::make_strand(executor))
        , listener(owner)
        , watchdog(owner)
        , config(std::move(options))
        , input(std::move(handler))
        , window(slots)
        , resultWindow(maxResults)
        , ready(std::move(readiness))
        , pending(std::make_shared<std::atomic<std::size_t>>(0))
    {
        if (!port || !window || window > 256 ||
            resultWindow >= window || !input || !ready)
            throw std::invalid_argument(
                "invalid private RoomInput listener"
            );
        ready->store(false);
        config.endpoint = {
            boost::asio::ip::address_v4::loopback(),
            port};
        config.maxPeers = 1;
        config.maxActive = window;
        config.maxFrame = 16 * 1024;
        config.allowConnectionReuse = false;
        config.strictRequestWire = true;
        listener.open(Tcp::v4());
        listener.set_option(Tcp::acceptor::reuse_address(true));
        listener.bind(config.endpoint);
        listener.listen(1);
        boundPort = listener.local_endpoint().port();
    }
    ~State()
    {
        for (auto& [caller, token] : config.callerTokens)
            arena::security::eraseSecret(token);
    }
    template <class Action> auto tracked(Action action)
    {
        return Tracked<Action>{
            HandlerLoan(pending),
            std::move(action)};
    }
    void start()
    {
        boost::asio::post(
            owner,
            tracked([self = shared_from_this()] { self->pulse(); })
        );
    }
    void stop() noexcept
    {
        ready->store(false);
        if (stopping.exchange(true))
            return;
        try
        {
            boost::asio::post(
                owner,
                tracked([self = shared_from_this()] { self->pulse(); }
                )
            );
        }
        catch (...)
        {
            // The prearmed watchdog observes the same atomic stop
            // fence.
        }
    }
    Stats stats() const noexcept
    {
        std::lock_guard lock(mutex);
        auto result = totals;
        if (session)
        {
            const auto current = session->stats();
            result.active = current.active;
            result.reservedResults = current.reservedResults;
            add(result.admissionNotices, current.admissionNotices);
            add(result.accepted, current.accepted);
            add(result.completed, current.completed);
            add(result.cancelled, current.cancelled);
        }
        result.ready = ready->load();
        result.stopped = drainReady.load() && !pending->load();
        return result;
    }
    void armWatchdog()
    {
        if (watchPending || drainReady.load())
            return;
        watchdog.expires_after(5ms);
        watchdog.async_wait(tracked(
            [self = shared_from_this()](auto)
            {
                self->watchPending = false;
                self->pulse();
            }
        ));
        watchPending = true;
    }
    void armAccept()
    {
        if (acceptPending || stopping.load() ||
            Clock::now() < retryAt)
            return;
        listener.async_accept(tracked(
            [self = shared_from_this(
             )](auto error, Tcp::socket socket)
            {
                self->acceptPending = false;
                if (error || self->stopping.load())
                {
                    boost::system::error_code ignored;
                    socket.close(ignored);
                    if (!self->stopping.load())
                        self->retryAt = Clock::now() + 25ms;
                    self->pulse();
                    return;
                }
                {
                    std::lock_guard lock(self->mutex);
                    add(self->totals.sessions, 1);
                }
                try
                {
                    Server::Handlers handlers;
                    handlers.emplace("lobby.execute", self->input);
                    auto next = std::make_shared<Session>(
                        std::move(socket),
                        self->config,
                        std::move(handlers),
                        arena::internal_rpc::MultiplexedChannel::
                            Limits{
                                16 * 1024,
                                2 * self->window + 1,
                                256 * 1024,
                                250ms,
                                250ms},
                        self->resultWindow
                    );
                    {
                        std::lock_guard lock(self->mutex);
                        self->session = std::move(next);
                    }
                    self->session->start();
                }
                catch (...)
                {
                    // No new admission is possible until a partially
                    // started session has actually drained. A failed
                    // construction owns and closes its accepted
                    // socket without any replay.
                    if (self->session)
                        self->session->stop();
                    self->retryAt = Clock::now() + 25ms;
                }
                self->pulse();
            }
        ));
        acceptPending = true;
    }
    void pulse() noexcept
    {
        if (drainReady.load())
            return;
        try
        {
            // Allocate the one fallback before any accept or session
            // can own asynchronous callbacks. No reconnect queue is
            // created.
            armWatchdog();
            std::shared_ptr<Session> current;
            {
                std::lock_guard lock(mutex);
                current = session;
            }
            if (stopping.load())
            {
                boost::system::error_code ignored;
                listener.close(ignored);
                if (current)
                    current->stop();
            }
            if (current)
            {
                const auto status = current->stats();
                if (status.stopped)
                {
                    {
                        std::lock_guard lock(mutex);
                        add(totals.accepted, status.accepted);
                        add(totals.completed, status.completed);
                        add(totals.cancelled, status.cancelled);
                        add(totals.admissionNotices,
                            status.admissionNotices);
                        session.reset();
                    }
                    // Release the drained wrapper before accepting
                    // its successor.
                    current.reset();
                }
            }
            if (!stopping.load() && !current)
                armAccept();
            ready->store(
                !stopping.load() && listener.is_open() &&
                (acceptPending || bool(current))
            );
            if (stopping.load() && !current && !acceptPending)
            {
                drainReady.store(true);
                boost::system::error_code ignored;
                watchdog.cancel(ignored);
            }
        }
        catch (...)
        {
            // The existing watchdog remains the only retry/stop
            // observer.
            ready->store(false);
            retryAt = Clock::now() + 25ms;
        }
    }

    boost::asio::strand<boost::asio::any_io_executor> owner;
    Tcp::acceptor listener;
    boost::asio::steady_timer watchdog;
    Server::Config config;
    const Server::Handler input;
    const std::size_t window, resultWindow;
    const std::shared_ptr<std::atomic<bool>> ready;
    const std::shared_ptr<std::atomic<std::size_t>> pending;
    mutable std::mutex mutex;
    std::shared_ptr<Session> session;
    Stats totals;
    std::uint16_t boundPort{0};
    std::atomic<bool> stopping{false}, drainReady{false};
    // Only owner reads or mutates the following I/O registration
    // state.
    bool acceptPending{false}, watchPending{false};
    Clock::time_point retryAt{};
};

RoomInputMultiplexListener::RoomInputMultiplexListener(
    boost::asio::any_io_executor executor,
    std::uint16_t port,
    std::size_t window,
    Server::Config config,
    Server::Handler handler,
    std::shared_ptr<std::atomic<bool>> ready,
    std::size_t resultWindow
)
    : m_state(std::make_shared<State>(
          executor,
          port,
          window,
          std::move(config),
          std::move(handler),
          std::move(ready),
          resultWindow
      ))
{
    m_state->start();
}
RoomInputMultiplexListener::~RoomInputMultiplexListener() noexcept
{
    stop();
}
std::uint16_t RoomInputMultiplexListener::port() const noexcept
{
    return m_state->boundPort;
}
void RoomInputMultiplexListener::stop() noexcept
{
    m_state->stop();
}
RoomInputMultiplexListener::Stats
RoomInputMultiplexListener::stats() const noexcept
{
    return m_state->stats();
}
} // namespace service::lobby::app