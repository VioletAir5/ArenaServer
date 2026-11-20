#include "rpc/MultiplexedClient.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <limits>
#include <map>
#include <mutex>
#include <new>
#include <stdexcept>
#include <utility>

#include <boost/asio/bind_executor.hpp>
#include <boost/asio/error.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>

#include "RequestContract.h"
#include "security/SecureErase.h"

namespace arena::internal_rpc
{
namespace
{
using Tcp = boost::asio::ip::tcp;
using Clock = std::chrono::steady_clock;
using Status = arena::rpc::Status;
using arena::security::eraseSecret;

struct RequestCleanup
{
    arena::rpc::Request& request;
    ~RequestCleanup() noexcept
    {
        if (!request.payload().empty())
            eraseSecret(*request.mutable_payload());
        if (!request.service_token().empty())
            eraseSecret(*request.mutable_service_token());
    }
};
struct StringCleanup
{
    std::string& value;
    ~StringCleanup() noexcept
    {
        eraseSecret(value);
    }
};
struct ResponseCleanup
{
    arena::rpc::Response& response;
    ~ResponseCleanup() noexcept
    {
        if (!response.payload().empty())
            eraseSecret(*response.mutable_payload());
    }
};
Status sendError(MultiplexSendError error) noexcept
{
    switch (error)
    {
    case MultiplexSendError::Capacity:
        return arena::rpc::OVERLOADED;
    case MultiplexSendError::Invalid:
        return arena::rpc::INVALID_ARGUMENT;
    case MultiplexSendError::Unavailable:
        return arena::rpc::UNAVAILABLE;
    }
    return arena::rpc::INTERNAL;
}
} // namespace

struct MultiplexedClient::State : std::enable_shared_from_this<State>
{
    struct Entry
    {
        std::uint64_t id;
        std::string correlation;
        std::uint32_t version;
        Clock::time_point deadline;
        Completion complete;
        bool cancelled{false}, selected{false}, peerTerminal{false};
        bool offerPending{false};
    };

    State(
        MultiplexedChannel::Owner executor,
        Tcp::endpoint endpoint,
        Config configured
    )
        : owner(std::move(executor))
        , peer(std::move(endpoint))
        , config(configured)
        , timer(owner)
    {
        const auto prefix = MultiplexedChannel::framePrefixBytes;
        if (!config.maxActive || config.maxActive > 4096 ||
            config.maxPendingOffers >= config.maxActive ||
            config.channel.maxQueuedFrames <= config.maxActive ||
            config.channel.maxQueuedBytes <=
                (config.maxActive + 1) * prefix)
            throw std::invalid_argument(
                "invalid multiplexed RPC client capacity"
            );
    }

    void initialize(Tcp::socket socket)
    {
        const auto weak = weak_from_this();
        channel = std::make_unique<MultiplexedChannel>(
            owner,
            std::move(socket),
            MultiplexSide::Client,
            config.channel,
            [weak](MultiplexFrame frame)
            {
                if (const auto self = weak.lock())
                    self->receive(std::move(frame));
                else
                    eraseSecret(frame.payload);
            },
            [weak](auto)
            {
                if (const auto self = weak.lock())
                    self->closed();
            }
        );
    }

    void start()
    {
        std::lock_guard lock(mutex);
        if (started || stopping)
            return;
        channel->start();
        started = true;
        keepAlive = shared_from_this();
    }

    std::expected<Cancellation, Status> call(
        arena::rpc::Request request,
        Options options,
        Completion completion
    )
    {
        const auto admitted = Clock::now();
        RequestCleanup cleanup{request};
        if (!completion)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        std::lock_guard lock(mutex);
        if (!started || stopping)
            return std::unexpected(arena::rpc::UNAVAILABLE);
        if (entries.size() >= config.maxActive ||
            (config.maxPendingOffers &&
             pendingOffers >= config.maxPendingOffers))
            return std::unexpected(arena::rpc::OVERLOADED);
        if (sequence == std::numeric_limits<std::uint64_t>::max())
            return std::unexpected(arena::rpc::INTERNAL);
        const auto id = sequence + 1;
        bool inserted = false;
        try
        {
            const auto
                deadline = detail::prepareMultiplexClientRequest(
                    request,
                    options,
                    peer,
                    admitted,
                    id,
                    config.channel.maxPayloadBytes
                );
            if (!deadline)
                return std::unexpected(deadline.error());
            std::string bytes;
            StringCleanup encodedCleanup{bytes};
            if (!request.SerializeToString(&bytes) || bytes.empty() ||
                bytes.size() > config.channel.maxPayloadBytes)
                return std::unexpected(arena::rpc::INVALID_ARGUMENT);
            const auto queued = channel->stats();
            if (!queued.accepting)
                return std::unexpected(arena::rpc::UNAVAILABLE);
            const auto prefix = MultiplexedChannel::framePrefixBytes;
            const auto dataFrames = config.channel.maxQueuedFrames -
                                    config.maxActive;
            const auto dataBytes = config.channel.maxQueuedBytes -
                                   config.maxActive * prefix;
            // Every possible local cancellation retains a header
            // credit. Queued Cancel frames also count as pressure
            // for later Request admission, so they cannot accumulate
            // an unbounded retired-call queue.
            if (queued.pendingFrames >= dataFrames ||
                queued.pendingBytes > dataBytes ||
                bytes.size() + prefix >
                    dataBytes - queued.pendingBytes)
                return std::unexpected(arena::rpc::OVERLOADED);
            auto entry = std::make_shared<Entry>(Entry{
                id,
                request.correlation_id(),
                request.protocol_version(),
                *deadline,
                Completion{}});
            Cancellation cancel = [weak = weak_from_this(), id]
            {
                if (const auto self = weak.lock())
                    self->cancel(id);
            };
            entries.emplace(id, entry);
            inserted = true;
            // Allocate the one coalesced wake before any wire send.
            // The owner observes it after this lock ends.
            postPumpLocked();
            if (Clock::now() >= *deadline)
            {
                entries.erase(id);
                return std::unexpected(arena::rpc::DEADLINE_EXCEEDED);
            }
            const auto sent = channel->trySend(
                MultiplexFrameKind::Request,
                id,
                bytes
            );
            if (!sent)
            {
                entries.erase(id);
                return std::unexpected(sendError(sent.error()));
            }
            // This same lock orders ID assignment and frame enqueue.
            sequence = id;
            if (config.maxPendingOffers)
            {
                entry->offerPending = true;
                ++pendingOffers;
            }
            entry->complete = std::move(completion);
            return std::move(cancel);
        }
        catch (const std::bad_alloc&)
        {
            if (inserted)
                entries.erase(id);
            return std::unexpected(arena::rpc::OVERLOADED);
        }
    }

    void cancel(std::uint64_t id) noexcept
    {
        std::lock_guard lock(mutex);
        const auto found = entries.find(id);
        if (found == entries.end() || found->second->selected ||
            found->second->cancelled)
            return;
        found->second->cancelled = true;
        try
        {
            postPumpLocked();
        }
        catch (...)
        {
            failLocked();
        }
    }

    void stop() noexcept
    {
        std::lock_guard lock(mutex);
        if (!stopping)
            explicitStop = true;
        stopping = true;
        channel->stop();
        if (!started)
        {
            channelDrained = true;
            stopped = true;
            return;
        }
        try
        {
            postPumpLocked();
        }
        catch (...)
        {
            // Closing reception provides another bounded owner wake.
        }
    }

    Stats stats() const noexcept
    {
        std::lock_guard lock(mutex);
        return {
            entries.size(),
            stopped,
            pendingOffers,
            admissionNotices};
    }

    void postPumpLocked()
    {
        if (pumpPosted)
            return;
        boost::asio::post(
            owner,
            [self = shared_from_this()] { self->pump(); }
        );
        pumpPosted = true;
    }

    void failLocked() noexcept
    {
        stopping = true;
        channel->stop();
    }

    arena::rpc::Response terminal(const Entry& entry, Status status)
    {
        arena::rpc::Response response;
        response.set_request_id(entry.id);
        response.set_correlation_id(entry.correlation);
        response.set_protocol_version(entry.version);
        response.set_status(status);
        return response;
    }

    void deliver(
        const std::shared_ptr<Entry>& entry,
        arena::rpc::Response response
    ) noexcept
    {
        Completion completion;
        {
            std::lock_guard lock(mutex);
            completion = std::move(entry->complete);
        }
        try
        {
            if (completion)
                completion(std::move(response));
        }
        catch (...)
        {
            // User code cannot unwind through a socket or timer.
        }
        if (!response.payload().empty())
            eraseSecret(*response.mutable_payload());
        completion = {};
        std::lock_guard lock(mutex);
        if (entry->peerTerminal)
            entries.erase(entry->id);
    }

    void releaseOffer(Entry& entry) noexcept
    {
        if (!entry.offerPending)
            return;
        entry.offerPending = false;
        --pendingOffers;
    }

    void receive(MultiplexFrame frame) noexcept
    {
        if (frame.kind == MultiplexFrameKind::Admission)
        {
            std::lock_guard lock(mutex);
            const auto found = entries.find(frame.callId);
            if (found == entries.end() ||
                !found->second->offerPending)
            {
                failLocked();
                return;
            }
            releaseOffer(*found->second);
            ++admissionNotices;
            return;
        }
        StringCleanup cleanup{frame.payload};
        try
        {
            arena::rpc::Response response;
            ResponseCleanup responseCleanup{response};
            if (frame.kind != MultiplexFrameKind::Response ||
                !response.ParseFromString(frame.payload))
            {
                std::lock_guard lock(mutex);
                failLocked();
                return;
            }
            std::shared_ptr<Entry> entry;
            bool notify = false;
            {
                std::lock_guard lock(mutex);
                const auto found = entries.find(frame.callId);
                if (found == entries.end() ||
                    response.request_id() != frame.callId ||
                    response.correlation_id() !=
                        found->second->correlation ||
                    response.protocol_version() !=
                        found->second->version ||
                    response.status() < arena::rpc::OK ||
                    response.status() > arena::rpc::CALL_CYCLE ||
                    response.keep_alive())
                {
                    failLocked();
                    return;
                }
                entry = found->second;
                releaseOffer(*entry);
                entry->peerTerminal = true;
                if (!entry->selected)
                {
                    if (entry->cancelled)
                        response = terminal(
                            *entry,
                            arena::rpc::CANCELLED
                        );
                    else if (Clock::now() >= entry->deadline)
                        response = terminal(
                            *entry,
                            arena::rpc::DEADLINE_EXCEEDED
                        );
                    entry->selected = true;
                    notify = true;
                }
                else
                    entries.erase(found);
            }
            if (notify)
                deliver(entry, std::move(response));
            else if (!response.payload().empty())
                eraseSecret(*response.mutable_payload());
            std::lock_guard lock(mutex);
            postPumpLocked();
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            failLocked();
        }
    }

    void closed() noexcept
    {
        std::lock_guard lock(mutex);
        stopping = true;
        channelDrained = true;
        try
        {
            // Run after the channel closure callback itself retires.
            postPumpLocked();
        }
        catch (...)
        {
            // No callbacks or peer identities escape on allocation
            // failure; physical entries remain bounded until stop.
        }
    }

    void refreshTimerLocked()
    {
        auto due = Clock::time_point::max();
        if (!stopping)
            for (const auto& [id, entry] : entries)
            {
                (void)id;
                if (!entry->selected)
                    due = std::min(due, entry->deadline);
            }
        if (timerPending)
        {
            if (due < timerDue || due == Clock::time_point::max())
            {
                boost::system::error_code ignored;
                timer.cancel(ignored);
            }
            return;
        }
        if (due == Clock::time_point::max())
            return;
        timer.expires_at(due);
        timer.async_wait(boost::asio::bind_executor(
            owner,
            [self = shared_from_this()](auto error)
            {
                std::lock_guard lock(self->mutex);
                self->timerPending = false;
                if (error &&
                    error != boost::asio::error::operation_aborted)
                    self->failLocked();
                try
                {
                    self->postPumpLocked();
                }
                catch (...)
                {
                    self->failLocked();
                }
            }
        ));
        timerDue = due;
        timerPending = true;
    }

    void pump() noexcept
    {
        {
            std::lock_guard lock(mutex);
            pumpPosted = false;
        }
        try
        {
            std::uint64_t after = 0;
            // Bound each turn even when a completion admits new work.
            for (std::size_t visited = 0; visited != config.maxActive;
                 ++visited)
            {
                std::shared_ptr<Entry> entry;
                arena::rpc::Response response;
                bool notify = false;
                {
                    std::lock_guard lock(mutex);
                    const auto found = entries.upper_bound(after);
                    if (found == entries.end())
                        break;
                    entry = found->second;
                    after = found->first;
                    if (channelDrained)
                    {
                        releaseOffer(*entry);
                        entry->peerTerminal = true;
                        if (!entry->selected)
                        {
                            response = terminal(
                                *entry,
                                explicitStop
                                    ? arena::rpc::CANCELLED
                                    : arena::rpc::OUTCOME_UNKNOWN
                            );
                            entry->selected = true;
                            notify = true;
                        }
                        else
                            entries.erase(found);
                    }
                    else if (!stopping && !entry->selected &&
                             (entry->cancelled ||
                              Clock::now() >= entry->deadline))
                    {
                        response = terminal(
                            *entry,
                            entry->cancelled
                                ? arena::rpc::CANCELLED
                                : arena::rpc::DEADLINE_EXCEEDED
                        );
                        const auto sent = channel->trySend(
                            MultiplexFrameKind::Cancel,
                            entry->id
                        );
                        if (!sent)
                            failLocked();
                        entry->selected = true;
                        notify = true;
                    }
                }
                if (notify)
                    deliver(entry, std::move(response));
            }
            std::lock_guard lock(mutex);
            refreshTimerLocked();
            if (channelDrained && entries.empty() && !timerPending &&
                !pumpPosted)
            {
                stopped = true;
                keepAlive.reset();
            }
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            failLocked();
        }
    }

    const MultiplexedChannel::Owner owner;
    const Tcp::endpoint peer;
    const Config config;
    boost::asio::steady_timer timer;
    std::unique_ptr<MultiplexedChannel> channel;
    mutable std::mutex mutex;
    std::map<std::uint64_t, std::shared_ptr<Entry>> entries;
    std::shared_ptr<State> keepAlive;
    std::uint64_t sequence{0};
    std::size_t pendingOffers{0};
    std::uint64_t admissionNotices{0};
    Clock::time_point timerDue{};
    bool started{false}, stopping{false}, explicitStop{false},
        channelDrained{false}, stopped{false}, pumpPosted{false},
        timerPending{false};
};

MultiplexedClient::MultiplexedClient(
    Tcp::socket socket, Config config
)
{
    config.channel.admissionNotices = config.maxPendingOffers != 0;
    auto owner = boost::asio::make_strand(socket.get_executor());
    auto state = std::make_shared<State>(
        std::move(owner),
        socket.remote_endpoint(),
        config
    );
    state->initialize(std::move(socket));
    m_state = std::move(state);
}
MultiplexedClient::~MultiplexedClient() noexcept
{
    stop();
}
void MultiplexedClient::start()
{
    m_state->start();
}
std::expected<MultiplexedClient::Cancellation, arena::rpc::Status>
MultiplexedClient::call(
    arena::rpc::Request request, Options options, Completion complete
)
{
    return m_state->call(
        std::move(request),
        std::move(options),
        std::move(complete)
    );
}
void MultiplexedClient::stop() noexcept
{
    m_state->stop();
}
MultiplexedClient::Stats MultiplexedClient::stats() const noexcept
{
    return m_state->stats();
}
} // namespace arena::internal_rpc
