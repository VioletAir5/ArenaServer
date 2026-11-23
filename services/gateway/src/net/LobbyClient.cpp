/** @file
 * @brief Implements bounded Gateway-to-Lobby RPC and passive presence
 * tracking.
 */
#include "net/LobbyClient.h"
#include "runtime/TimerCancellation.h"

#include <algorithm>
#include <map>
#include <mutex>
#include <set>
#include <stdexcept>
#include <type_traits>
#include <utility>
#include <vector>

#include <boost/asio/bind_executor.hpp>
#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>

#include "lobby/RoomInputMuxLimits.h"
#include "rpc/MultiplexedClient.h"
#include "runtime/RuntimeConfig.h"
#include "security/SecureErase.h"

namespace service::gateway
{
namespace
{
using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
using Status = arena::rpc::Status;
using Binding = service::lobby::SessionBinding;
using Tcp = boost::asio::ip::tcp;
using MuxClient = arena::internal_rpc::MultiplexedClient;
void increment(std::atomic<std::uint64_t>& value) noexcept
{
    auto current = value.load(std::memory_order_relaxed);
    while (current != UINT64_MAX && !value.compare_exchange_weak(
                                        current,
                                        current + 1,
                                        std::memory_order_relaxed
                                    ))
    {
    }
}
std::size_t unaryCapacity(const LobbyClient::Config& config)
{
    return config.maxInflight -
           (config.inputMuxPort ? config.inputMuxWindow : 0);
}
bool validCache(
    const arena::internal_rpc::Client::Config& cache,
    std::size_t maximum
)
{
    return !cache.maxIdleConnections ||
           (cache.maxIdleConnections <= maximum &&
            cache.idleTimeout >= 1ms && cache.idleTimeout <= 1000ms);
}
LobbyClient::Config validated(LobbyClient::Config config)
{
    if (!config.endpoint.address().is_loopback() ||
        !config.endpoint.port() || config.serviceToken.size() < 32 ||
        config.serviceToken.size() > 256 ||
        config.gatewayInstance.size() != 32 ||
        !std::all_of(
            config.gatewayInstance.begin(),
            config.gatewayInstance.end(),
            [](char c) {
                return (c >= '0' && c <= '9') ||
                       (c >= 'a' && c <= 'f');
            }
        ) ||
        config.maxInflight < 1 || config.maxInflight > 1024 ||
        (config.inputMuxResultWindow &&
         (!config.inputMuxPort ||
          config.inputMuxResultWindow >= config.inputMuxWindow)) ||
        (config.inputMuxPort &&
         (config.inputMuxWindow < 1 ||
          config.inputMuxWindow > lobby::roomInputMux::maxWindow ||
          config.inputMuxWindow >= config.maxInflight ||
          config.inputMuxPort == config.endpoint.port())) ||
        config.maxConnections < 1 || config.maxConnections > 100000 ||
        config.timeout < 1ms || config.timeout > 1000ms ||
        config.heartbeatInterval < 1ms ||
        config.heartbeatInterval > 1000ms ||
        config.heartbeatTimeout < 1ms ||
        config.heartbeatTimeout > 1000ms ||
        config.heartbeatMaxInflight < 1 ||
        config.heartbeatMaxInflight > 64 ||
        !validCache(config.businessCache, unaryCapacity(config)) ||
        !validCache(
            config.heartbeatCache,
            config.heartbeatMaxInflight
        ) ||
        !validCache(config.probeCache, 1))
    {
        arena::security::eraseSecret(config.serviceToken);
        throw std::invalid_argument(
            "invalid Lobby client configuration"
        );
    }
    return config;
}
std::int64_t unixSeconds()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch()
    )
        .count();
}
bool same(const Binding& a, const Binding& b)
{
    return a.playerId == b.playerId &&
           a.connectionId == b.connectionId && a.epoch == b.epoch;
}
void closeSafely(std::function<void()> close) noexcept
{
    try
    {
        if (close)
            close();
    }
    catch (...)
    {
    }
}
void scrub(arena::protocol::Envelope& message) noexcept
{
    if (message.has_login_request())
        arena::security::eraseSecret(
            *message.mutable_login_request()->mutable_credential()
        );
    if (message.has_login_response())
        arena::security::eraseSecret(
            *message.mutable_login_response()->mutable_session_token()
        );
}
struct InputCleanup
{
    arena::lobby::ExecuteRequest& input;
    ~InputCleanup()
    {
        if (input.has_message())
            scrub(*input.mutable_message());
    }
};
struct ResponseCleanup
{
    arena::rpc::Response& response;
    ~ResponseCleanup()
    {
        if (!response.payload().empty())
            arena::security::eraseSecret(*response.mutable_payload());
    }
};
unsigned expectedReply(const arena::protocol::Envelope& message)
{
    const auto payload = static_cast<unsigned>(message.payload_case()
    );
    if (message.msg_id() && message.msg_id() != payload)
        return 0;
    switch (payload)
    {
    case arena::protocol::MSG_LOGIN_REQUEST:
    case arena::protocol::MSG_SESSION_STATE_REQUEST:
    case arena::protocol::MSG_ROOM_JOIN_REQUEST:
    case arena::protocol::MSG_ROOM_LEAVE_REQUEST:
    case arena::protocol::MSG_MATCH_JOIN_REQUEST:
    case arena::protocol::MSG_MATCH_CANCEL_REQUEST:
    case arena::protocol::MSG_MATCH_STATUS_REQUEST:
    case arena::protocol::MSG_ROOM_INPUT_REQUEST:
    case arena::protocol::MSG_ROOM_SNAPSHOT_REQUEST:
    case arena::protocol::MSG_ROOM_READY_REQUEST:
    case arena::protocol::MSG_ROOM_STATUS_REQUEST:
    case arena::protocol::MSG_SETTLEMENT_REQUEST:
    case arena::protocol::MSG_CHAT_SEND_REQUEST:
    case arena::protocol::MSG_CHAT_POLL_REQUEST:
        return payload + 1;
    default:
        return 0;
    }
}
struct Expected
{
    std::uint64_t requestId, player, epoch;
    unsigned message;
};
bool validReply(
    const arena::lobby::ExecuteReply& reply, const Expected& expected
)
{
    if (!reply.has_message() || !reply.committed_revision())
        return false;
    const auto& message = reply.message();
    const auto payload = static_cast<unsigned>(message.payload_case()
    );
    if (message.request_id() != expected.requestId ||
        (message.msg_id() && message.msg_id() != payload))
        return false;

    if (reply.has_session())
    {
        const auto& session = reply.session();
        if (!session.player_id() || !session.epoch() ||
            !session.session_id() ||
            session.expires_at_unix() <= unixSeconds())
            return false;
        if (expected.message != arena::protocol::MSG_LOGIN_RESPONSE &&
            (session.player_id() != expected.player ||
             session.epoch() != expected.epoch))
            return false;
    }
    if (message.has_error())
        return message.error().code() &&
               arena::protocol::ErrorCode_IsValid(
                   static_cast<int>(message.error().code())
               );
    if (payload != expected.message)
        return false;
    if (message.has_login_response())
    {
        const auto& login = message.login_response();
        return reply.has_session() && login.accepted() &&
               !login.session_token().empty() &&
               login.session_token().size() <= 4096 &&
               login.player_id() == reply.session().player_id() &&
               login.session_epoch() == reply.session().epoch() &&
               login.session_id() == reply.session().session_id() &&
               (!login.has_error() || !login.error().code());
    }
    return true;
}
} // namespace

struct LobbyClient::State : std::enable_shared_from_this<State>
{
    struct Route
    {
        boost::asio::ip::tcp::endpoint endpoint;
        std::uint64_t version;
        std::string nodeId;
        bool operator==(const Route&) const = default;
    };
    struct Tracked
    {
        Binding binding;
        std::int64_t expiresAt;
        std::shared_ptr<std::atomic<bool>> valid;
        std::function<void()> close;
    };
    using Flags = std::
        map<std::uint64_t, std::shared_ptr<std::atomic<bool>>>;
    Config config;
    boost::asio::strand<boost::asio::any_io_executor> strand;
    arena::internal_rpc::Client business, control, probeClient;
    boost::asio::steady_timer timer;
    mutable std::mutex mutex;
    std::map<std::uint64_t, Tracked> connections;
    std::atomic<bool> stopping{false}, timerPending{false},
        dependencyReady{false};
    std::atomic<std::uint64_t> probeVersion{0};
    std::atomic<std::uint64_t> roomInputRpcAdmissionOverloaded{0},
        roomInputRpcCompletionOverloaded{0};
    std::atomic<std::size_t> probeActive{0};
    std::atomic<std::size_t> businessActive{0}, controlActive{0},
        posts{0};
    std::uint64_t cursor{0}, heartbeats{0}, revoked{0},
        heartbeatRevoked{0};
    /// Connector and publication use this owner; readers borrow only
    /// the current fully started native client under muxMutex.
    struct MuxConnect
    {
        Tcp::socket socket;
        boost::asio::steady_timer timer;
        Route route;
        Clock::time_point deadline;
        bool connected{false}, connectDone{false}, timerDone{false};
        MuxConnect(
            boost::asio::strand<boost::asio::any_io_executor>
                executor,
            Route selected
        )
            : socket(executor)
            , timer(executor)
            , route(std::move(selected))
            , deadline(Clock::now() + 250ms)
        {
        }
    };
    mutable std::mutex muxMutex;
    std::shared_ptr<MuxClient> inputMux;
    MuxClient::OfferCredits retiredOfferCredits;
    std::optional<Route> inputMuxRoute;
    std::shared_ptr<MuxConnect> muxConnect;
    std::atomic<bool> muxWakePosted{false};
    std::atomic<std::size_t> muxConnectorPending{0};
    std::atomic<Clock::duration::rep> muxRetryAfter{0};
    std::atomic<std::uint64_t> muxRequests{0}, muxAdmitted{0},
        muxReplies{0}, muxCompletions{0};

    State(boost::asio::any_io_executor executor, Config configured)
        : config(validated(std::move(configured)))
        , strand(boost::asio::make_strand(std::move(executor)))
        , business(
              strand,
              config.endpoint,
              unaryCapacity(config),
              config.diagnostics,
              config.businessCache,
              config.metrics
          )
        , control(
              strand,
              config.endpoint,
              config.heartbeatMaxInflight,
              config.diagnostics,
              config.heartbeatCache,
              config.metrics
          )
        , probeClient(
              strand,
              config.endpoint,
              1,
              config.diagnostics,
              config.probeCache,
              config.metrics
          )
        , timer(strand)
    {
    }
    ~State()
    {
        arena::security::eraseSecret(config.serviceToken);
    }

    std::optional<Route> route() const
    {
        if (!config.runtime)
            return Route{config.endpoint, 0, "startup"};
        const auto snapshot = config.runtime->snapshot();
        const auto node = snapshot->resolve("lobby");
        if (!node)
            return std::nullopt;
        return Route{
            {boost::asio::ip::make_address(node->host), node->port},
            snapshot->version(),
            node->id};
    }
    void stopMux() noexcept
    {
        std::shared_ptr<MuxClient> current;
        {
            std::lock_guard lock(muxMutex);
            current = inputMux;
        }
        if (current)
            current->stop();
        if (muxConnect)
        {
            boost::system::error_code ignored;
            muxConnect->socket.close(ignored);
            arena::runtime::cancelTimer(muxConnect->timer, ignored);
        }
    }
    void finishMuxConnect(const std::shared_ptr<MuxConnect>& attempt
    ) noexcept
    {
        if (muxConnect != attempt || !attempt->connectDone ||
            !attempt->timerDone)
            return;
        try
        {
            const auto selected = route();
            if (attempt->connected && !stopping.load() && selected &&
                *selected == attempt->route)
            {
                MuxClient::Config configured;
                configured.maxActive = config.inputMuxWindow;
                configured.metrics = config.metrics;
                if (config.inputMuxResultWindow)
                    configured
                        .maxPendingOffers = config.inputMuxWindow -
                                            config
                                                .inputMuxResultWindow;
                configured
                    .channel = lobby::roomInputMux::channelLimits(
                    config.inputMuxWindow
                );
                auto connected = std::make_shared<MuxClient>(
                    std::move(attempt->socket),
                    configured
                );
                connected->start();
                std::lock_guard lock(muxMutex);
                if (stopping.load())
                    connected->stop();
                inputMux = std::move(connected);
                inputMuxRoute = attempt->route;
            }
        }
        catch (...)
        {
            // No queued business entry exists on a connector failure.
        }
        boost::system::error_code ignored;
        attempt->socket.close(ignored);
        muxConnect.reset();
        muxRetryAfter.store(
            (Clock::now() + config.heartbeatInterval)
                .time_since_epoch()
                .count(),
            std::memory_order_release
        );
    }
    void maintainMux() noexcept
    {
        if (!config.inputMuxPort)
            return;
        try
        {
            if (stopping.load())
            {
                stopMux();
                return;
            }
            const auto selected = route();
            std::shared_ptr<MuxClient> current;
            std::optional<Route> published;
            {
                std::lock_guard lock(muxMutex);
                current = inputMux;
                published = inputMuxRoute;
            }
            if (current)
            {
                if (selected && published &&
                    *selected == *published &&
                    !current->stats().stopped)
                    return;
                current->stop();
                const auto drained = current->stats();
                if (!drained.stopped)
                    return;
                std::lock_guard lock(muxMutex);
                if (inputMux == current)
                {
                    retiredOfferCredits.merge(drained.offerCredits);
                    inputMux.reset();
                    inputMuxRoute.reset();
                }
            }
            if (muxConnect)
            {
                if (!selected || *selected != muxConnect->route)
                {
                    boost::system::error_code ignored;
                    muxConnect->socket.close(ignored);
                    arena::runtime::cancelTimer(
                        muxConnect->timer,
                        ignored
                    );
                }
                return;
            }
            if (!selected ||
                !selected->endpoint.address().is_loopback() ||
                selected->endpoint.port() == config.inputMuxPort ||
                Clock::now().time_since_epoch().count() <
                    muxRetryAfter.load(std::memory_order_acquire))
                return;
            auto attempt = std::make_shared<MuxConnect>(
                strand,
                *selected
            );
            muxConnect = attempt;
            attempt->timer.expires_at(attempt->deadline);
            ++muxConnectorPending;
            try
            {
                attempt->timer.async_wait(boost::asio::bind_executor(
                    strand,
                    [self = shared_from_this(), attempt](auto error)
                    {
                        struct Done
                        {
                            std::atomic<std::size_t>& count;
                            ~Done()
                            {
                                --count;
                            }
                        } done{self->muxConnectorPending};
                        attempt->timerDone = true;
                        if (!error && !attempt->connectDone)
                        {
                            boost::system::error_code ignored;
                            attempt->socket.close(ignored);
                        }
                        self->finishMuxConnect(attempt);
                    }
                ));
            }
            catch (...)
            {
                --muxConnectorPending;
                attempt->timerDone = attempt->connectDone = true;
                finishMuxConnect(attempt);
                return;
            }
            ++muxConnectorPending;
            try
            {
                attempt->socket.async_connect(
                    {selected->endpoint.address(),
                     config.inputMuxPort},
                    boost::asio::bind_executor(
                        strand,
                        [self = shared_from_this(),
                         attempt](auto error)
                        {
                            struct Done
                            {
                                std::atomic<std::size_t>& count;
                                ~Done()
                                {
                                    --count;
                                }
                            } done{self->muxConnectorPending};
                            attempt->connectDone = true;
                            attempt->connected = !error &&
                                                 Clock::now() <
                                                     attempt
                                                         ->deadline;
                            boost::system::error_code ignored;
                            arena::runtime::cancelTimer(
                                attempt->timer,
                                ignored
                            );
                            self->finishMuxConnect(attempt);
                        }
                    )
                );
            }
            catch (...)
            {
                --muxConnectorPending;
                attempt->connectDone = true;
                boost::system::error_code ignored;
                arena::runtime::cancelTimer(attempt->timer, ignored);
                finishMuxConnect(attempt);
            }
        }
        catch (...)
        {
            stopMux();
            if (!muxConnectorPending.load())
                muxConnect.reset();
        }
    }
    void requestMuxWake() noexcept
    {
        if (stopping.load() || !config.inputMuxPort ||
            muxConnectorPending.load() ||
            Clock::now().time_since_epoch().count() <
                muxRetryAfter.load(std::memory_order_acquire) ||
            muxWakePosted.exchange(true))
            return;
        ++posts;
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    --self->posts;
                    self->muxWakePosted = false;
                    self->maintainMux();
                }
            );
        }
        catch (...)
        {
            --posts;
            muxWakePosted = false;
        }
    }
    std::expected<Call, Status> sendMux(
        arena::rpc::Request request,
        arena::internal_rpc::Options options,
        const Route& selected,
        arena::internal_rpc::Client::Completion complete
    )
    {
        struct Cleanup
        {
            arena::rpc::Request& value;
            ~Cleanup()
            {
                if (!value.payload().empty())
                    arena::security::eraseSecret(
                        *value.mutable_payload()
                    );
                if (!value.service_token().empty())
                    arena::security::eraseSecret(
                        *value.mutable_service_token()
                    );
            }
        } cleanup{request};
        std::unique_lock lock(muxMutex);
        if (stopping.load() || !inputMux || !inputMuxRoute ||
            *inputMuxRoute != selected)
        {
            lock.unlock();
            requestMuxWake();
            return std::unexpected(arena::rpc::UNAVAILABLE);
        }
        options.endpoint = Tcp::endpoint{
            selected.endpoint.address(),
            config.inputMuxPort};
        auto accepted = inputMux->call(
            std::move(request),
            std::move(options),
            std::move(complete)
        );
        if (!accepted)
        {
            const auto status = accepted.error();
            lock.unlock();
            if (status == arena::rpc::UNAVAILABLE)
                requestMuxWake();
            return std::unexpected(status);
        }
        increment(muxAdmitted);
        return Call(std::move(*accepted));
    }
    void probe()
    {
        if (stopping.load() || probeActive.load())
            return;
        const auto selected = route();
        if (!selected)
        {
            dependencyReady = false;
            return;
        }
        arena::rpc::Request request;
        request.set_method("health.ready");
        request.set_protocol_version(
            arena::internal_rpc::protocolVersion
        );
        request.set_caller_service("gateway");
        request.set_target_service("lobby");
        request.set_service_token(config.serviceToken);
        const auto budget = std::min(config.timeout, 300ms);
        arena::internal_rpc::Options options;
        options.timeout = budget;
        options.endpoint = selected->endpoint;
        options.context = Context{
            Clock::now() + budget,
            "gateway_lobby_ready",
            {"gateway"}};
        ++probeActive;
        try
        {
            auto accepted = probeClient.call(
                std::move(request),
                std::move(options),
                [self = shared_from_this(),
                 selected = *selected](arena::rpc::Response response)
                {
                    struct Done
                    {
                        std::atomic<std::size_t>& active;
                        ~Done()
                        {
                            --active;
                        }
                    } done{self->probeActive};
                    ResponseCleanup cleanup{response};
                    // Qualify the entire reply before publishing
                    // readiness. Readers on Gateway reactors must not
                    // see a temporary false on success.
                    bool qualified = false;
                    try
                    {
                        if (!self->stopping.load())
                        {
                            const auto current = self->route();
                            qualified = response.status() ==
                                            arena::rpc::OK &&
                                        response.protocol_version() ==
                                            arena::internal_rpc::
                                                protocolVersion &&
                                        response.payload().empty() &&
                                        current &&
                                        *current == selected;
                        }
                    }
                    catch (...)
                    {
                        // Resolver/allocation failures must revoke
                        // the prior result.
                        qualified = false;
                    }
                    qualified = qualified && !self->stopping.load();
                    if (qualified)
                        self->probeVersion.store(
                            selected.version,
                            std::memory_order_release
                        );
                    self->dependencyReady.store(
                        qualified,
                        std::memory_order_release
                    );
                }
            );
            if (!accepted)
            {
                --probeActive;
                dependencyReady = false;
            }
        }
        catch (...)
        {
            --probeActive;
            dependencyReady = false;
        }
    }
    bool gateway(std::string& supplied) const
    {
        if (supplied.empty())
            supplied = config.gatewayInstance;
        return supplied == config.gatewayInstance;
    }
    template <
        class Request,
        class Reply,
        class Validate,
        class Completion>
    std::expected<Call, Status> send(
        const Request& input,
        Context context,
        bool heartbeat,
        Validate validate,
        Completion completion
    )
    {
        bool roomInput = false;
        if constexpr (std::is_same_v<
                          Request,
                          arena::lobby::ExecuteRequest>)
            roomInput = input.message().has_room_input_request();
        const bool useMux = roomInput && config.inputMuxPort;
        if (useMux)
            increment(muxRequests);
        if (stopping.load())
            return std::unexpected(arena::rpc::UNAVAILABLE);
        const auto endpoint = route();
        if (!endpoint || !endpoint->endpoint.address().is_loopback())
            return std::unexpected(arena::rpc::UNAVAILABLE);
        arena::rpc::Request request;
        if constexpr (std::is_same_v<
                          Request,
                          arena::lobby::ExecuteRequest>)
            request.set_method("lobby.execute");
        else if constexpr (std::is_same_v<
                               Request,
                               arena::lobby::DetachRequest>)
            request.set_method("lobby.detach");
        else
            request.set_method("lobby.heartbeat");
        request.set_protocol_version(
            arena::internal_rpc::protocolVersion
        );
        request.set_caller_service("gateway");
        request.set_target_service("lobby");
        request.set_service_token(config.serviceToken);
        if (!input.SerializeToString(request.mutable_payload()))
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        arena::internal_rpc::Options options;
        options.timeout = heartbeat ? std::min(
                                          config.timeout,
                                          config.heartbeatTimeout
                                      )
                                    : config.timeout;
        options.context = std::move(context);
        options.endpoint = endpoint->endpoint;
        auto& count = heartbeat ? controlActive : businessActive;
        struct Admission
        {
            std::atomic<std::size_t>& count;
            bool transferred{false};
            explicit Admission(std::atomic<std::size_t>& value)
                : count(value)
            {
                ++count;
            }
            ~Admission()
            {
                if (!transferred)
                    --count;
            }
        } admission{count};
        auto onReply = [self = shared_from_this(),
                        heartbeat,
                        roomInput,
                        useMux,
                        validate = std::move(validate),
                        completion = std::move(completion
                        )](arena::rpc::Response response) mutable
        {
            struct Done
            {
                std::atomic<std::size_t>& count;
                ~Done()
                {
                    --count;
                }
            } done{
                heartbeat ? self->controlActive
                          : self->businessActive};
            ResponseCleanup cleanup{response};
            if (useMux)
                increment(self->muxCompletions);
            if (roomInput &&
                response.status() == arena::rpc::OVERLOADED)
                self->roomInputRpcCompletionOverloaded.fetch_add(
                    1,
                    std::memory_order_relaxed
                );
            if (response.status() != arena::rpc::OK)
                return completion(std::unexpected(response.status()));
            Reply reply;
            if (!reply.ParseFromString(response.payload()) ||
                !validate(reply))
            {
                if constexpr (std::is_same_v<
                                  Reply,
                                  arena::lobby::ExecuteReply>)
                    if (reply.has_message())
                        scrub(*reply.mutable_message());
                return completion(std::unexpected(arena::rpc::INTERNAL
                ));
            }
            if (useMux)
                increment(self->muxReplies);
            if constexpr (std::is_same_v<
                              Reply,
                              arena::lobby::ExecuteReply>)
            {
                struct Cleanup
                {
                    Reply& value;
                    ~Cleanup()
                    {
                        if (value.has_message())
                            scrub(*value.mutable_message());
                    }
                } owned{reply};
                completion(std::move(reply));
            }
            else
                completion(std::move(reply));
        };
        std::expected<Call, Status> accepted;
        if (useMux)
            accepted = sendMux(
                std::move(request),
                std::move(options),
                *endpoint,
                std::move(onReply)
            );
        else
        {
            auto unary = (heartbeat ? control : business)
                             .call(
                                 std::move(request),
                                 std::move(options),
                                 std::move(onReply)
                             );
            if (unary)
                accepted = Call(std::move(*unary));
            else
                accepted = std::unexpected(unary.error());
        }
        admission.transferred = bool(accepted);
        if (roomInput && !accepted &&
            accepted.error() == arena::rpc::OVERLOADED)
            roomInputRpcAdmissionOverloaded.fetch_add(
                1,
                std::memory_order_relaxed
            );
        return accepted;
    }
    std::expected<Call, Status> execute(
        arena::lobby::ExecuteRequest input,
        Context context,
        ExecuteCompletion completion
    )
    {
        InputCleanup cleanup{input};
        if (!completion)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        if (!gateway(*input.mutable_gateway_instance()) ||
            !input.connection_id() || !input.has_message() ||
            !input.message().request_id())
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        const auto expected = expectedReply(input.message());
        if (!expected)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        if (expected != arena::protocol::MSG_LOGIN_RESPONSE &&
            (!input.player_id() || !input.session_epoch()))
            return std::unexpected(arena::rpc::UNAUTHENTICATED);
        const Expected match{
            input.message().request_id(),
            input.player_id(),
            input.session_epoch(),
            expected};
        return send<
            arena::lobby::ExecuteRequest,
            arena::lobby::ExecuteReply>(
            input,
            std::move(context),
            false,
            [match](const auto& reply)
            { return validReply(reply, match); },
            std::move(completion)
        );
    }
    std::expected<Call, Status> detach(
        arena::lobby::DetachRequest input,
        Context context,
        DetachCompletion completion
    )
    {
        if (!completion)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        if (!gateway(*input.mutable_gateway_instance()) ||
            !input.connection_id() || !input.player_id() ||
            !input.session_epoch())
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        return send<
            arena::lobby::DetachRequest,
            arena::lobby::DetachReply>(
            input,
            std::move(context),
            false,
            [](const auto& reply)
            { return reply.committed_revision() != 0; },
            std::move(completion)
        );
    }
    enum class RevocationSource
    {
        Local,
        Heartbeat
    };

    void revoke(
        std::uint64_t id,
        const std::shared_ptr<std::atomic<bool>>& expected,
        RevocationSource source
    )
    {
        std::function<void()> close;
        {
            std::lock_guard lock(mutex);
            const auto found = connections.find(id);
            if (found == connections.end() ||
                found->second.valid != expected ||
                !expected->exchange(false))
                return;
            ++revoked;
            if (source == RevocationSource::Heartbeat)
                ++heartbeatRevoked;
            close = std::move(found->second.close);
        }
        closeSafely(std::move(close));
    }
    std::expected<Call, Status> heartbeat(
        arena::lobby::HeartbeatRequest input,
        Context context,
        HeartbeatCompletion completion
    )
    {
        if (!completion)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        if (!gateway(*input.mutable_gateway_instance()) ||
            input.connection_ids_size() > 512)
            return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        std::set<std::uint64_t> ids;
        for (const auto id : input.connection_ids())
            if (!id || !ids.insert(id).second)
                return std::unexpected(arena::rpc::INVALID_ARGUMENT);
        Flags flags;
        {
            std::lock_guard lock(mutex);
            for (const auto id : ids)
                if (const auto found = connections.find(id);
                    found != connections.end())
                    flags.emplace(id, found->second.valid);
        }
        return send<
            arena::lobby::HeartbeatRequest,
            arena::lobby::HeartbeatReply>(
            input,
            std::move(context),
            true,
            [ids = std::move(ids)](const auto& reply)
            {
                if (!reply.committed_revision() ||
                    reply.revoked_connection_ids_size() > 512)
                    return false;
                std::set<std::uint64_t> seen;
                for (const auto id : reply.revoked_connection_ids())
                    if (!ids.contains(id) || !seen.insert(id).second)
                        return false;
                return true;
            },
            [self = shared_from_this(),
             flags = std::move(flags),
             completion = std::move(completion
             )](HeartbeatResult result) mutable
            {
                if (result)
                {
                    {
                        std::lock_guard lock(self->mutex);
                        ++self->heartbeats;
                    }
                    for (const auto id :
                         result->revoked_connection_ids())
                        if (const auto flag = flags.find(id);
                            flag != flags.end())
                            self->revoke(
                                id,
                                flag->second,
                                RevocationSource::Heartbeat
                            );
                }
                completion(std::move(result));
            }
        );
    }
    void arm()
    {
        if (stopping.load())
            return;
        timer.expires_after(config.heartbeatInterval);
        timerPending = true;
        timer.async_wait(
            [weak = weak_from_this()](boost::system::error_code error)
            {
                const auto self = weak.lock();
                if (!self)
                    return;
                self->timerPending = false;
                if (error || self->stopping.load())
                    return;
                self->probe();
                self->maintainMux();
                arena::lobby::HeartbeatRequest request;
                std::uint64_t nextCursor;
                {
                    std::lock_guard lock(self->mutex);
                    nextCursor = self->cursor;
                    auto current = self->connections.upper_bound(
                        self->cursor
                    );
                    const auto size = self->connections.size();
                    for (std::size_t visited = 0;
                         visited < size &&
                         request.connection_ids_size() < 512;
                         ++visited)
                    {
                        if (current == self->connections.end())
                            current = self->connections.begin();
                        nextCursor = current->first;
                        if (current->second.valid->load())
                            request.add_connection_ids(current->first
                            );
                        ++current;
                    }
                }
                bool admitted = !request.connection_ids_size();
                if (request.connection_ids_size())
                    admitted = bool(self->heartbeat(
                        std::move(request),
                        Context{
                            Clock::now() +
                                std::min(
                                    self->config.timeout,
                                    self->config.heartbeatTimeout
                                ),
                            "gateway_presence",
                            {"gateway"}},
                        [](auto) {}
                    ));
                // A refused control call renewed no identity. The
                // next periodic scan must offer this same batch.
                if (admitted)
                {
                    std::lock_guard lock(self->mutex);
                    self->cursor = nextCursor;
                }
                self->arm();
            }
        );
    }
    void start()
    {
        ++posts;
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    --self->posts;
                    self->probe();
                    self->maintainMux();
                    self->arm();
                }
            );
        }
        catch (...)
        {
            --posts;
            throw;
        }
    }
    void stop() noexcept
    {
        if (stopping.exchange(true))
            return;
        std::map<std::uint64_t, Tracked> retired;
        {
            std::lock_guard lock(mutex);
            retired.swap(connections);
            for (auto& [id, entry] : retired)
            {
                (void)id;
                entry.valid->store(false);
            }
        }
        dependencyReady = false;
        business.stop();
        control.stop();
        probeClient.stop();
        ++posts;
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    --self->posts;
                    boost::system::error_code ignored;
                    arena::runtime::cancelTimer(self->timer, ignored);
                    self->stopMux();
                }
            );
        }
        catch (...)
        {
            --posts;
        }
        for (auto& [id, entry] : retired)
        {
            (void)id;
            closeSafely(std::move(entry.close));
        }
    }
};

LobbyClient::Call::Call(arena::internal_rpc::Call call)
    : m_unary(std::move(call))
{
}
LobbyClient::Call::Call(MuxClient::Cancellation cancellation)
    : m_mux(std::move(cancellation))
{
}
void LobbyClient::Call::cancel() const noexcept
{
    try
    {
        if (m_mux)
            m_mux();
        else
            m_unary.cancel();
    }
    catch (...)
    {
    }
}
LobbyClient::LobbyClient(
    boost::asio::any_io_executor executor, Config config
)
    : m_state(std::make_shared<State>(
          std::move(executor), std::move(config)
      ))
{
    m_state->start();
}
LobbyClient::~LobbyClient() noexcept
{
    stop();
}
std::expected<LobbyClient::Call, LobbyClient::Status>
LobbyClient::execute(
    arena::lobby::ExecuteRequest request,
    Context context,
    ExecuteCompletion completion
)
{
    return m_state->execute(
        std::move(request),
        std::move(context),
        std::move(completion)
    );
}
std::expected<LobbyClient::Call, LobbyClient::Status>
LobbyClient::detach(
    arena::lobby::DetachRequest request,
    Context context,
    DetachCompletion completion
)
{
    return m_state->detach(
        std::move(request),
        std::move(context),
        std::move(completion)
    );
}
std::expected<LobbyClient::Call, LobbyClient::Status>
LobbyClient::heartbeat(
    arena::lobby::HeartbeatRequest request,
    Context context,
    HeartbeatCompletion completion
)
{
    return m_state->heartbeat(
        std::move(request),
        std::move(context),
        std::move(completion)
    );
}
std::expected<std::shared_ptr<std::atomic<bool>>, LobbyClient::Status>
LobbyClient::track(
    Binding binding,
    std::int64_t expiresAt,
    std::function<void()> close
)
{
    if (!binding.connectionId || !binding.epoch ||
        expiresAt <= unixSeconds() || !close)
        return std::unexpected(arena::rpc::INVALID_ARGUMENT);
    auto state = m_state;
    std::lock_guard lock(state->mutex);
    if (state->stopping.load())
        return std::unexpected(arena::rpc::UNAVAILABLE);
    if (const auto found = state->connections.find(
            binding.connectionId
        );
        found != state->connections.end())
    {
        if (!same(found->second.binding, binding) ||
            found->second.expiresAt != expiresAt)
            return std::unexpected(arena::rpc::CONFLICT);
        return found->second.valid;
    }
    if (state->connections.size() >= state->config.maxConnections)
        return std::unexpected(arena::rpc::OVERLOADED);
    auto valid = std::make_shared<std::atomic<bool>>(true);
    state->connections.emplace(
        binding.connectionId,
        State::Tracked{binding, expiresAt, valid, std::move(close)}
    );
    return valid;
}
void LobbyClient::untrack(Binding binding, bool sendDetach) noexcept
{
    auto state = m_state;
    {
        std::lock_guard lock(state->mutex);
        const auto found = state->connections.find(
            binding.connectionId
        );
        if (found == state->connections.end() ||
            !same(found->second.binding, binding))
            return;
        found->second.valid->store(false);
        state->connections.erase(found);
    }
    if (sendDetach && !state->stopping.load())
        try
        {
            arena::lobby::DetachRequest request;
            request.set_connection_id(binding.connectionId);
            request.set_player_id(binding.playerId.value());
            request.set_session_epoch(binding.epoch);
            state->detach(
                std::move(request),
                Context{
                    Clock::now() + state->config.timeout,
                    "detach_" + std::to_string(binding.connectionId),
                    {"gateway"}},
                [](auto) {}
            );
        }
        catch (...)
        {
        }
}
void LobbyClient::invalidate(Binding binding) noexcept
{
    try
    {
        std::shared_ptr<std::atomic<bool>> flag;
        {
            std::lock_guard lock(m_state->mutex);
            const auto found = m_state->connections.find(
                binding.connectionId
            );
            if (found == m_state->connections.end() ||
                !same(found->second.binding, binding))
                return;
            flag = found->second.valid;
        }
        m_state->revoke(
            binding.connectionId,
            flag,
            State::RevocationSource::Local
        );
    }
    catch (...)
    {
    }
}
void LobbyClient::stop() noexcept
{
    m_state->stop();
}
LobbyClient::Stats LobbyClient::stats() const noexcept
{
    auto state = m_state;
    Stats result;
    {
        std::lock_guard lock(state->mutex);
        result.tracked = state->connections.size();
        result.heartbeats = state->heartbeats;
        result.revoked = state->revoked;
        result.heartbeatRevoked = state->heartbeatRevoked;
    }
    result.businessInflight = state->businessActive.load();
    result.heartbeatInflight = state->controlActive.load();
    result.probeInflight = state->probeActive.load();
    result.businessRpc = state->business.stats();
    result.businessRpcConnectionOverloaded = state->business
                                                 .connectionOverloads(
                                                 );
    result.heartbeatRpc = state->control.stats();
    result.probeRpc = state->probeClient.stats();
    result.roomInputRpcAdmissionOverloaded =
        state->roomInputRpcAdmissionOverloaded.load(
            std::memory_order_relaxed
        );
    result.roomInputRpcCompletionOverloaded =
        state->roomInputRpcCompletionOverloaded.load(
            std::memory_order_relaxed
        );
    const auto version = state->config.runtime
                             ? state->config.runtime->snapshot()
                                   ->version()
                             : 0;
    result.dependencyReady = !state->stopping.load() &&
                             state->dependencyReady.load(
                                 std::memory_order_acquire
                             ) &&
                             state->probeVersion.load(
                                 std::memory_order_acquire
                             ) == version;
    result.ownerPosts = state->posts.load();
    result.roomInputMuxEnabled = state->config.inputMuxPort != 0;
    result.roomInputMuxWindow = result.roomInputMuxEnabled
                                    ? state->config.inputMuxWindow
                                    : 0;
    result.roomInputMuxRequests = state->muxRequests.load();
    result.roomInputMuxAdmitted = state->muxAdmitted.load();
    result.roomInputMuxReplies = state->muxReplies.load();
    result.roomInputMuxCompletions = state->muxCompletions.load();
    result.roomInputMuxConnectorPending = state->muxConnectorPending
                                              .load();
    bool muxStopped = true;
    {
        std::lock_guard lock(state->muxMutex);
        result.roomInputOfferCredits = state->retiredOfferCredits;
        if (state->inputMux)
        {
            const auto native = state->inputMux->stats();
            result.roomInputOfferCredits.merge(native.offerCredits);
            result.roomInputMuxActive = native.active;
            muxStopped = native.stopped;
            result.roomInputMuxConnected = native.accepting &&
                                           state->inputMuxRoute &&
                                           state->inputMuxRoute
                                                   ->version ==
                                               version &&
                                           !state->stopping.load();
        }
    }
    // The unary health probe can recover before the RoomInput socket.
    result.dependencyReady = result.dependencyReady &&
                             (!result.roomInputMuxEnabled ||
                              result.roomInputMuxConnected);
    result
        .roomInputMuxStopped = !result.roomInputMuxEnabled ||
                               (state->stopping.load() &&
                                muxStopped &&
                                !result
                                     .roomInputMuxConnectorPending &&
                                !state->muxWakePosted.load());
    result.accepting = !state->stopping.load();
    result.stopped = !result.accepting && !result.businessInflight &&
                     !result.heartbeatInflight &&
                     !result.probeInflight && !result.ownerPosts &&
                     !state->timerPending.load() &&
                     result.businessRpc.stopped &&
                     result.heartbeatRpc.stopped &&
                     result.probeRpc.stopped &&
                     result.roomInputMuxStopped;
    return result;
}
} // namespace service::gateway
