#include <atomic>
#include <barrier>
#include <cstdint>
#include <memory>
#include <optional>
#include <span>
#include <sstream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#include <gtest/gtest.h>
#include <spdlog/sinks/ostream_sink.h>

#include "net/ArenaProtocol.h"
#include "net/ConnectionHost.h"
#include "net/PacketBuffer.h"
#include "net/PreLoginHandshake.h"
#include "net/RequestExecution.h"
#include "protocol/EnvelopeCodec.hpp"
#include "protocol/PacketCodec.hpp"

#include "../../../services/gateway/app/StartupLimits.h"
#include "logging/StructuredLog.h"
#include "runtime/OwnerScheduler.h"

namespace
{
using namespace service::gateway;
namespace wire = arena::protocol;
struct Transport final : ITransport
{
    std::string output;
    std::string outputAtShutdown;
    unsigned shutdownCalls{0};
    bool open = true;
    std::uint64_t id() const noexcept override
    {
        return 1;
    }
    void send(std::span<const std::byte> bytes) override
    {
        if (shutdownCalls)
            return;
        output.append(
            reinterpret_cast<const char*>(bytes.data()),
            bytes.size()
        );
    }
    void shutdown() override
    {
        ++shutdownCalls;
        outputAtShutdown = output;
    }
    void close() override
    {
        open = false;
    }
    bool connected() const noexcept override
    {
        return open;
    }
    void pauseRead() override
    {
    }
    void resumeRead() override
    {
    }
    std::size_t pendingBytes() const noexcept override
    {
        return 0;
    }
};
struct MessageDispatchTest : testing::Test
{
    std::shared_ptr<Transport>
        transport = std::make_shared<Transport>();
    ConnectionContext::Ptr
        context = std::make_shared<ConnectionContext>(
            1,
            InetAddress("127.0.0.1", 1),
            arena::runtime::OwnerClock::now(),
            std::make_shared<RejectionCounters>()
        );
    std::vector<std::function<void()>> posts;
    std::vector<std::function<void()>> deadlines;
    int cancellations = 0;
    std::shared_ptr<ConnectionHost> runtime;

    void start(
        std::shared_ptr<MessageRegistry> registry,
        std::shared_ptr<spdlog::logger> logger = {},
        RequestAdmission admission = {},
        std::optional<std::size_t> maxPendingRequests = {},
        bool preLogin = false,
        std::shared_ptr<RoomInputLog> inputLog = {},
        std::shared_ptr<arena::logging::StructuredLog> diagnostics =
            {}
    )
    {
        registry->seal();
        auto handler = [&]
        {
            if (preLogin)
            {
                if (maxPendingRequests)
                    return makePreLoginHandshakeHandler(
                        context,
                        std::move(registry),
                        {},
                        std::move(admission),
                        *maxPendingRequests,
                        inputLog,
                        diagnostics
                    );
                return makePreLoginHandshakeHandler(
                    context,
                    std::move(registry),
                    {},
                    std::move(admission),
                    RequestDispatcher::kMaxPendingRequests,
                    inputLog,
                    diagnostics
                );
            }
            if (maxPendingRequests)
                return makeArenaProtocolHandler(
                    context,
                    std::move(registry),
                    {},
                    std::move(logger),
                    std::move(admission),
                    *maxPendingRequests,
                    inputLog,
                    diagnostics
                );
            return makeArenaProtocolHandler(
                context,
                std::move(registry),
                {},
                std::move(logger),
                std::move(admission),
                RequestDispatcher::kMaxPendingRequests,
                inputLog,
                diagnostics
            );
        }();
        runtime = std::make_shared<ConnectionHost>(
            transport,
            context,
            arena::runtime::OwnerScheduler{
                [&](auto task) { posts.push_back(std::move(task)); },
                [&](auto, auto task)
                {
                    deadlines.push_back(std::move(task));
                    return arena::runtime::OwnerTimer(
                        [&] { ++cancellations; }
                    );
                }},
            std::move(handler)
        );
        runtime->start();
    }
    void receive(const wire::Envelope& request)
    {
        const auto payload = service::protocol::EnvelopeCodec::encode(
            request
        );
        ASSERT_TRUE(payload);
        const auto frame = service::protocol::PacketCodec::encode(
            1,
            7,
            std::as_bytes(std::span(*payload))
        );
        ASSERT_TRUE(frame);
        runtime->received(std::as_bytes(
            std::span(frame->peek(), frame->readableBytes())
        ));
    }
    wire::Envelope response()
    {
        wire::Envelope result;
        service::protocol::PacketCodec decoder(kMaxPacketSize);
        int responses = 0;
        decoder.feed(
            std::as_bytes(std::span(transport->output)),
            [&](const auto& header, std::string_view payload)
            {
                EXPECT_EQ(header.m_type, 2);
                EXPECT_EQ(header.m_requestId, 7);
                EXPECT_TRUE(service::protocol::EnvelopeCodec::decode(
                    std::as_bytes(std::span(payload)),
                    result
                ));
                ++responses;
                return true;
            }
        );
        EXPECT_EQ(responses, 1);
        return result;
    }
};
TEST_F(
    MessageDispatchTest,
    UnknownMessageReturnsStableTypedErrorAndRequestId
)
{
    start(std::make_shared<MessageRegistry>());
    wire::Envelope request;
    request.set_msg_id(999);
    request.set_request_id(1234567890123ULL);
    request.mutable_ping()->set_nonce(9);
    receive(request);
    const auto reply = response();
    EXPECT_EQ(reply.msg_id(), wire::MSG_ERROR);
    EXPECT_EQ(reply.request_id(), 1234567890123ULL);
    ASSERT_TRUE(reply.has_error());
    EXPECT_EQ(reply.error().code(), 1001);
    EXPECT_EQ(reply.error().message(), "unknown message");
    EXPECT_TRUE(runtime->connected());
}
TEST_F(MessageDispatchTest, TypedBusinessExceptionMapsToStableError)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [](auto, auto)
        { throw BusinessError(wire::ERR_BUSINESS_FAILURE); },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(77);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    const auto reply = response();
    EXPECT_EQ(reply.request_id(), 77);
    ASSERT_TRUE(reply.has_error());
    EXPECT_EQ(reply.error().code(), 2001);
    EXPECT_EQ(reply.error().message(), "business failure");
    EXPECT_TRUE(runtime->connected());
}
TEST_F(
    MessageDispatchTest, TimeoutRepliesOnceAndLateCompletionIsIgnored
)
{
    auto registry = std::make_shared<MessageRegistry>();
    RequestCompletion late;
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto, auto complete) { late = std::move(complete); },
        MessageRouteOptions{false, std::chrono::milliseconds(5)}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(88);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    EXPECT_TRUE(transport->output.empty());
    ASSERT_EQ(deadlines.size(), 1);
    deadlines.front()();
    const auto reply = response();
    EXPECT_EQ(reply.request_id(), 88);
    ASSERT_TRUE(reply.has_error());
    EXPECT_EQ(reply.error().code(), 1004);
    EXPECT_EQ(reply.error().message(), "request timed out");
    const auto before = transport->output;
    wire::Envelope success;
    success.mutable_login_response()->set_accepted(true);
    late(std::move(success));
    EXPECT_EQ(transport->output, before);
    EXPECT_EQ(cancellations, 1);
}
TEST_F(
    MessageDispatchTest, MalformedBusinessReplyBecomesInternalError
)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [](auto, auto complete) { complete(wire::Envelope{}); },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(99);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    const auto reply = response();
    ASSERT_TRUE(reply.has_error());
    EXPECT_EQ(reply.error().code(), 9000);
    EXPECT_EQ(reply.error().message(), "internal error");
    EXPECT_TRUE(runtime->connected());
}

TEST_F(MessageDispatchTest, ResponseRespectsOuterPacketBudget)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [](auto, auto complete)
        {
            wire::Envelope reply;
            reply.mutable_pong();
            reply.GetReflection()
                ->MutableUnknownFields(&reply)
                ->AddLengthDelimited(
                    100,
                    std::string(
                        service::protocol::EnvelopeCodec::kMaxBytes -
                            16,
                        'x'
                    )
                );
            complete(std::move(reply));
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(107);
    request.mutable_ping();
    receive(request);
    const auto reply = response();
    ASSERT_TRUE(reply.has_error());
    EXPECT_EQ(reply.error().code(), wire::ERR_INTERNAL);
    EXPECT_TRUE(runtime->connected());
}
TEST_F(
    MessageDispatchTest,
    PublicResultSharesExecutionTraceAndCoversRejection
)
{
    using namespace arena::logging;
    std::string output;
    auto diagnostics = std::make_shared<StructuredLog>(
        StructuredLog::Config{Service::Gateway},
        [&](std::string_view bytes)
        {
            output.append(bytes);
            return WriteResult{bytes.size(), WriteState::Progress};
        }
    );
    std::ostringstream legacyOutput;
    auto legacyLogger = std::make_shared<spdlog::logger>(
        "public-result",
        std::make_shared<spdlog::sinks::ostream_sink_mt>(legacyOutput)
    );
    auto inputLog = std::make_shared<RoomInputLog>();
    std::string forwardedTrace;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto request, auto complete)
        {
            forwardedTrace = request->execution->correlationId();
            wire::Envelope reply;
            reply.mutable_pong()->set_nonce(
                request->envelope.ping().nonce()
            );
            complete(std::move(reply));
        },
        MessageRouteOptions{false}
    );
    bool admitted = true;
    start(
        registry,
        legacyLogger,
        [&](auto) { return admitted; },
        {},
        false,
        inputLog,
        diagnostics
    );
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(101);
    request.mutable_ping()->set_nonce(17);
    receive(request);
    ASSERT_EQ(response().pong().nonce(), 17u);
    transport->output.clear();
    admitted = false;
    request.Clear();
    request.set_msg_id(wire::MSG_ROOM_INPUT_REQUEST);
    request.set_request_id(102);
    request.mutable_room_input_request()->set_seq(1);
    receive(request);
    ASSERT_EQ(response().error().code(), wire::ERR_UNAVAILABLE);

    const auto counts = inputLog->stats();
    EXPECT_EQ(counts.started, 1u);
    EXPECT_EQ(counts.ended, 1u);
    EXPECT_EQ(counts.retainedPairs, 0u);
    EXPECT_EQ(counts.suppressedPairs, 1u);
    EXPECT_TRUE(legacyOutput.str().empty());

    diagnostics->drain();
    ASSERT_TRUE(readTraceId(forwardedTrace));
    ASSERT_EQ(diagnostics->stats().recordsWritten, 2u);
    const auto end = output.find('\n');
    ASSERT_NE(end, std::string::npos);
    EXPECT_NE(
        output.substr(0, end).find(forwardedTrace),
        std::string::npos
    );
    EXPECT_NE(
        output.substr(0, end).find("\"public_request_id\":101"),
        std::string::npos
    );
    EXPECT_NE(
        output.substr(end + 1).find("\"public_request_id\":102"),
        std::string::npos
    );
    EXPECT_NE(
        output.substr(end + 1).find("\"public_error_code\":2002"),
        std::string::npos
    );
    EXPECT_EQ(
        output.substr(end + 1).find(forwardedTrace),
        std::string::npos
    );
}
TEST_F(
    MessageDispatchTest,
    LegacyRequestIdFallbackAndSpdlogTraceStayConsistent
)
{
    std::ostringstream output;
    auto sink = std::make_shared<spdlog::sinks::ostream_sink_mt>(
        output
    );
    auto logger = std::make_shared<spdlog::logger>(
        "request-test",
        sink
    );
    logger->set_pattern("%v");
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [](auto request, auto complete)
        {
            EXPECT_EQ(request->requestId, 7);
            EXPECT_EQ(request->context->connectionId, 1);
            wire::Envelope reply;
            reply.mutable_login_response()->set_accepted(true);
            complete(reply);
            complete(std::move(reply)
            ); // A copied completion still replies once.
        },
        MessageRouteOptions{false}
    );
    start(registry, logger);
    wire::Envelope
        request; // no MsgId, no inner request_id: v1 fallback
    request.mutable_login_request()->set_credential(
        "never-log-this-secret"
    );
    receive(request);
    const auto reply = response();
    EXPECT_EQ(reply.request_id(), 7);
    EXPECT_EQ(reply.msg_id(), 0);
    EXPECT_TRUE(reply.login_response().accepted());
    EXPECT_EQ(cancellations, 0);
    const auto logs = output.str();
    EXPECT_NE(
        logs.find("event=request_start connection_id=1 request_id=7 "
                  "msg_id=10"),
        std::string::npos
    );
    EXPECT_NE(
        logs.find("event=request_handler connection_id=1 "
                  "request_id=7 msg_id=10"),
        std::string::npos
    );
    EXPECT_NE(
        logs.find("event=request_end connection_id=1 request_id=7 "
                  "msg_id=10 code=0"),
        std::string::npos
    );
    EXPECT_EQ(logs.find("never-log-this-secret"), std::string::npos);
}
TEST_F(
    MessageDispatchTest,
    AuthenticationIsCheckedBeforeRegisteredBusinessHandler
)
{
    int calls = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto, auto complete)
        {
            ++calls;
            wire::Envelope reply;
            reply.mutable_login_response()->set_accepted(true);
            complete(std::move(reply));
        }
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(101);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    EXPECT_EQ(response().error().code(), 1003);
    EXPECT_EQ(calls, 0);
    EXPECT_TRUE(deadlines.empty());
    transport->output.clear();
    ASSERT_TRUE(context->session->markAuthenticated());
    receive(request);
    EXPECT_TRUE(response().login_response().accepted());
    EXPECT_EQ(calls, 1);
}
TEST_F(
    MessageDispatchTest, MismatchedMsgIdAndPayloadNeverInvokeHandler
)
{
    int calls = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto) { ++calls; },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(102);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    EXPECT_EQ(response().error().code(), 1002);
    EXPECT_EQ(calls, 0);
}
TEST_F(
    MessageDispatchTest,
    OldCompletionAndTimerCannotFinishReusedRequestId
)
{
    std::vector<RequestCompletion> callbacks;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto, auto complete)
        { callbacks.push_back(std::move(complete)); },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(103);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    deadlines[0]();
    EXPECT_EQ(response().error().code(), 1004);
    transport->output.clear();
    receive(request);
    wire::Envelope reply;
    reply.mutable_login_response()->set_accepted(true);
    callbacks[0](reply);
    deadlines[0]();
    EXPECT_TRUE(transport->output.empty());
    callbacks[1](std::move(reply));
    EXPECT_TRUE(response().login_response().accepted());
}
TEST_F(
    MessageDispatchTest,
    DuplicateActiveRequestTerminatesOriginalWithOneError
)
{
    RequestCompletion late;
    int calls = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto, auto complete)
        {
            ++calls;
            late = std::move(complete);
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(104);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    receive(request);
    EXPECT_EQ(response().error().code(), 1006);
    EXPECT_EQ(calls, 1);
    const auto before = transport->output;
    late(std::unexpected(wire::ERR_BUSINESS_FAILURE));
    EXPECT_EQ(transport->output, before);
}
TEST_F(MessageDispatchTest, PendingRequestsHaveAnExplicitBound)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [](auto, auto) {},
        MessageRouteOptions{false}
    );
    registry->registerHandler(
        wire::MSG_ROOM_INPUT_REQUEST,
        [](auto, auto) {},
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.mutable_login_request()->set_account("alice");
    for (int i = 1; i <= 65; ++i)
    {
        request.set_request_id(i);
        receive(request);
    }
    EXPECT_EQ(response().error().code(), 1005);
    EXPECT_EQ(deadlines.size(), 1u);
    EXPECT_EQ(
        context->rejections->count(
            RejectionReason::RoomInputPendingLimit
        ),
        0U
    );

    transport->output.clear();
    wire::Envelope input;
    input.set_request_id(66);
    input.set_msg_id(wire::MSG_ROOM_INPUT_REQUEST);
    input.mutable_room_input_request();
    receive(input);
    EXPECT_EQ(response().error().code(), wire::ERR_TOO_MANY_REQUESTS);
    EXPECT_EQ(deadlines.size(), 1u);
    EXPECT_EQ(
        context->rejections->count(
            RejectionReason::RoomInputPendingLimit
        ),
        1U
    );
}
TEST_F(
    MessageDispatchTest,
    DisconnectCancelsTimersAndLateCallbacksOwnNoConnection
)
{
    RequestCompletion late;
    std::shared_ptr<const RequestMessage> ownedRequest;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto complete)
        {
            ownedRequest = std::move(request);
            late = std::move(complete);
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(105);
    request.mutable_login_request()->set_account("copied");
    receive(request);
    std::weak_ptr<ConnectionHost> weak = runtime;
    runtime->close();
    posts[0]();
    runtime->transportClosed();
    runtime.reset();
    EXPECT_TRUE(weak.expired());
    EXPECT_EQ(cancellations, 1);
    EXPECT_EQ(
        ownedRequest->envelope.login_request().account(),
        "copied"
    );
    late(std::unexpected(wire::ERR_BUSINESS_FAILURE));
    deadlines[0]();
    EXPECT_TRUE(transport->output.empty());
}
TEST_F(
    MessageDispatchTest,
    UntypedExceptionsAndInvalidTypedCodesMapToInternal
)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [](auto, auto) {
            throw std::runtime_error("private implementation detail");
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(106);
    request.mutable_login_request()->set_account("alice");
    receive(request);
    EXPECT_EQ(response().error().code(), 9000);
    EXPECT_EQ(
        transport->output.find("private implementation detail"),
        std::string::npos
    );
    EXPECT_EQ(
        BusinessError(static_cast<ErrorCode>(9999)).code(),
        wire::ERR_INTERNAL
    );
}
TEST(
    MessageRegistryTest,
    RejectsDuplicateMissingInvalidAndLateRegistrations
)
{
    MessageRegistry registry;
    MessageHandler handler = [](auto, auto) {};
    EXPECT_THROW(
        registry.registerHandler(wire::MSG_UNSPECIFIED, handler),
        std::invalid_argument
    );
    EXPECT_THROW(
        registry.registerHandler(wire::MSG_ERROR, handler),
        std::invalid_argument
    );
    EXPECT_THROW(
        registry.registerHandler(wire::MSG_PING, {}),
        std::invalid_argument
    );
    EXPECT_THROW(
        registry.registerHandler(
            wire::MSG_PING,
            handler,
            {false, std::chrono::milliseconds(0)}
        ),
        std::invalid_argument
    );
    registry.registerHandler(wire::MSG_PING, handler);
    EXPECT_THROW(
        registry.registerHandler(wire::MSG_PING, handler),
        std::invalid_argument
    );
    registry.seal();
    EXPECT_THROW(
        registry.registerHandler(wire::MSG_LOGIN_REQUEST, handler),
        std::logic_error
    );
}

TEST_F(
    MessageDispatchTest,
    ForeignThreadCompletionRunsOnlyOnConnectionOwner
)
{
    RequestCompletion complete;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto request, auto callback)
        {
            EXPECT_EQ(request->envelope.ping().nonce(), 42);
            complete = std::move(callback);
        },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(701);
    request.mutable_ping()->set_nonce(42);
    receive(request);
    std::thread worker(
        [complete]
        {
            wire::Envelope reply;
            reply.mutable_pong()->set_nonce(42);
            complete(reply);
            complete(std::move(reply));
        }
    );
    worker.join();
    EXPECT_TRUE(transport->output.empty());
    ASSERT_EQ(posts.size(), 1);
    posts.front()();
    EXPECT_EQ(response().pong().nonce(), 42);
    EXPECT_EQ(cancellations, 0);
    const auto sent = transport->output;
    deadlines.front()();
    EXPECT_EQ(transport->output, sent);
    EXPECT_EQ(cancellations, 1);
}

TEST_F(MessageDispatchTest, ImmediateRejectionsShareOneOwnerTimer)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [](auto, auto complete)
        { complete(std::unexpected(wire::ERR_TOO_MANY_REQUESTS)); },
        {false, std::chrono::seconds(15)}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.mutable_ping();
    for (unsigned i = 1; i <= 128; ++i)
    {
        request.set_request_id(i);
        receive(request);
        EXPECT_EQ(
            response().error().code(),
            wire::ERR_TOO_MANY_REQUESTS
        );
        transport->output.clear();
    }
    ASSERT_EQ(deadlines.size(), 1u);
    EXPECT_EQ(cancellations, 0);
    deadlines.front()();
    EXPECT_TRUE(transport->output.empty());
    EXPECT_EQ(cancellations, 1);
}

TEST_F(
    MessageDispatchTest,
    EarlierDeadlineReplacesWakeAndRearmsLongerRequest
)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [](auto, auto) {},
        {false, std::chrono::seconds(15)}
    );
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [](auto, auto) {},
        {false, std::chrono::seconds(5)}
    );
    start(registry);
    wire::Envelope slow, fast;
    slow.set_msg_id(wire::MSG_PING);
    slow.set_request_id(1);
    slow.mutable_ping();
    fast.set_msg_id(wire::MSG_LOGIN_REQUEST);
    fast.set_request_id(2);
    fast.mutable_login_request();
    receive(slow);
    ASSERT_EQ(deadlines.size(), 1u);
    auto oldWake = deadlines.front();
    receive(fast);
    ASSERT_EQ(deadlines.size(), 2u);
    EXPECT_EQ(cancellations, 1);
    oldWake();
    EXPECT_TRUE(transport->output.empty());
    auto earlyWake = deadlines.back();
    earlyWake();
    EXPECT_EQ(response().request_id(), 2u);
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
    transport->output.clear();
    ASSERT_EQ(deadlines.size(), 3u);
    oldWake();
    EXPECT_TRUE(transport->output.empty());
    deadlines.back()();
    EXPECT_EQ(response().request_id(), 1u);
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
}

TEST_F(
    MessageDispatchTest,
    SaturatedCompletionMailboxFallsBackToExistingDeadline
)
{
    std::vector<RequestCompletion> completions;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto complete)
        { completions.push_back(std::move(complete)); },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(702);
    request.mutable_ping();
    receive(request);
    const auto post = runtime->poster();
    std::thread worker(
        [&, post]
        {
            for (std::size_t i = 0;
                 i < ConnectionHost::kMaxPostedActions;
                 ++i)
                EXPECT_TRUE(post([](ConnectionChannel&) {}));
            wire::Envelope reply;
            reply.mutable_pong();
            completions.front()(std::move(reply));
        }
    );
    worker.join();
    EXPECT_EQ(posts.size(), ConnectionHost::kMaxPostedActions);
    EXPECT_TRUE(transport->output.empty());
    deadlines.front()();
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
    transport->output.clear();
    for (auto& task : posts)
        task();
    receive(request
    ); // The deadline released the original pending slot.
    ASSERT_EQ(completions.size(), 2);
    wire::Envelope reply;
    reply.mutable_pong()->set_nonce(9);
    completions.front()(reply);
    EXPECT_TRUE(transport->output.empty());
    completions.back()(std::move(reply));
    EXPECT_EQ(response().pong().nonce(), 9);
}

TEST_F(
    MessageDispatchTest,
    ForeignThreadCompletionAfterTeardownRetainsNoHost
)
{
    RequestCompletion complete;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto callback) { complete = std::move(callback); },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(703);
    request.mutable_ping();
    receive(request);
    const std::weak_ptr<ConnectionHost> weak = runtime;
    runtime->transportClosed();
    runtime.reset();
    EXPECT_TRUE(weak.expired());
    std::thread worker(
        [complete]
        { complete(std::unexpected(wire::ERR_BUSINESS_FAILURE)); }
    );
    worker.join();
    EXPECT_TRUE(posts.empty());
    EXPECT_TRUE(transport->output.empty());
    EXPECT_EQ(cancellations, 1);
}

TEST(MessageRegistryTest, RouteLookupRequiresPublishedSealedTable)
{
    MessageRegistry registry;
    registry
        .registerHandler(wire::MSG_PING, [](auto, auto) {}, {false});
    EXPECT_THROW(registry.find(wire::MSG_PING), std::logic_error);
    registry.seal();
    ASSERT_NE(registry.find(wire::MSG_PING), nullptr);
    EXPECT_FALSE(
        registry.find(wire::MSG_PING)->options.requiresAuthentication
    );
    EXPECT_EQ(registry.find(999), nullptr);
}

TEST_F(
    MessageDispatchTest,
    PendingForeignReplyEnqueuesBeforeTransportShutdown
)
{
    RequestCompletion complete;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto callback) { complete = std::move(callback); },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(801);
    request.mutable_ping();
    receive(request);
    runtime->shutdown();
    runtime->shutdown();
    EXPECT_TRUE(runtime->connected());
    EXPECT_FALSE(runtime->acceptingInput());
    EXPECT_EQ(transport->shutdownCalls, 0);
    std::thread worker(
        [complete]
        {
            wire::Envelope reply;
            reply.mutable_pong()->set_nonce(801);
            complete(std::move(reply));
        }
    );
    worker.join();
    EXPECT_EQ(transport->shutdownCalls, 0);
    ASSERT_EQ(posts.size(), 1);
    posts.front()();
    EXPECT_EQ(response().pong().nonce(), 801);
    EXPECT_EQ(transport->shutdownCalls, 1);
    EXPECT_EQ(transport->outputAtShutdown, transport->output);
}

TEST_F(
    MessageDispatchTest,
    ExistingDeadlineCompletesDrainAfterTimeoutReply
)
{
    RequestCompletion late;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto complete) { late = std::move(complete); },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(802);
    request.mutable_ping();
    receive(request);
    runtime->shutdown();
    EXPECT_EQ(transport->shutdownCalls, 0);
    deadlines.front()();
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
    EXPECT_EQ(transport->shutdownCalls, 1);
    EXPECT_EQ(transport->outputAtShutdown, transport->output);
    const auto before = transport->output;
    late(std::unexpected(wire::ERR_BUSINESS_FAILURE));
    deadlines.front()();
    EXPECT_EQ(transport->output, before);
    EXPECT_EQ(transport->shutdownCalls, 1);
}

TEST_F(
    MessageDispatchTest,
    DrainingRefusesNewRoutesButPreservesAcceptedWork
)
{
    std::vector<RequestCompletion> completions;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto complete)
        { completions.push_back(std::move(complete)); },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(803);
    request.mutable_ping();
    receive(request);
    request.set_request_id(804);
    receive(request);
    runtime->shutdown();
    request.set_request_id(805);
    receive(request);
    ASSERT_EQ(completions.size(), 2);
    EXPECT_EQ(deadlines.size(), 1u);
    wire::Envelope reply;
    reply.mutable_pong();
    completions.front()(reply);
    EXPECT_EQ(transport->shutdownCalls, 0);
    const auto firstSize = transport->output.size();
    completions.back()(std::move(reply));
    EXPECT_GT(transport->output.size(), firstSize);
    EXPECT_EQ(transport->shutdownCalls, 1);
    EXPECT_EQ(transport->outputAtShutdown, transport->output);
}

TEST_F(
    MessageDispatchTest,
    CloseCancelsPendingDrainWithoutTransportShutdown
)
{
    RequestCompletion late;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto complete) { late = std::move(complete); },
        {false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(806);
    request.mutable_ping();
    receive(request);
    runtime->shutdown();
    runtime->close();
    ASSERT_EQ(posts.size(), 1);
    posts.front()();
    runtime->transportClosed();
    std::thread worker(
        [late] { late(std::unexpected(wire::ERR_BUSINESS_FAILURE)); }
    );
    worker.join();
    deadlines.front()();
    EXPECT_EQ(transport->shutdownCalls, 0);
    EXPECT_TRUE(transport->output.empty());
    EXPECT_EQ(cancellations, 1);
}

TEST_F(
    MessageDispatchTest,
    IdleProtocolDrainImmediatelyShutsTransportOnce
)
{
    start(std::make_shared<MessageRegistry>());
    runtime->shutdown();
    runtime->shutdown();
    EXPECT_EQ(transport->shutdownCalls, 1);
    EXPECT_FALSE(runtime->acceptingInput());
}

TEST_F(
    MessageDispatchTest,
    DispatcherDrainGatesDirectAdmissionAndNotifiesOnce
)
{
    RequestCompletion complete;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto callback) { complete = std::move(callback); },
        {false}
    );
    start(registry);
    unsigned replies = 0, drained = 0;
    RequestDispatcher dispatcher(
        context,
        registry,
        [&](ConnectionChannel&, const ReplyMetadata&, MessageReply)
        {
            ++replies;
            return wire::ERR_OK;
        }
    );
    const auto request = [&](std::uint64_t id)
    {
        wire::Envelope envelope;
        envelope.mutable_ping();
        return RequestMessage{
            1,
            id,
            wire::MSG_PING,
            std::move(envelope),
            context};
    };
    dispatcher.dispatch(*runtime, request(901), 7, true, true);
    dispatcher.drain([&] { ++drained; });
    dispatcher.drain([&] { drained += 100; });
    dispatcher.dispatch(*runtime, request(902), 7, true, true);
    EXPECT_EQ(deadlines.size(), 1);
    EXPECT_EQ(drained, 0);
    wire::Envelope reply;
    reply.mutable_pong();
    complete(reply);
    complete(std::move(reply));
    EXPECT_EQ(replies, 1);
    EXPECT_EQ(drained, 1);
    dispatcher.dispatch(*runtime, request(903), 7, true, true);
    EXPECT_EQ(deadlines.size(), 1);
}

TEST_F(
    MessageDispatchTest,
    ReentrantDrainWaitsUntilReplySinkHasEnqueuedReply
)
{
    RequestCompletion complete;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto callback) { complete = std::move(callback); },
        {false}
    );
    start(registry);
    std::vector<std::string> order;
    RequestDispatcher* current = nullptr;
    RequestDispatcher dispatcher(
        context,
        registry,
        [&](ConnectionChannel&, const ReplyMetadata&, MessageReply)
        {
            current->drain([&] { order.emplace_back("drained"); });
            order.emplace_back("reply");
            return wire::ERR_OK;
        }
    );
    current = &dispatcher;
    wire::Envelope request;
    request.mutable_ping();
    dispatcher.dispatch(
        *runtime,
        RequestMessage{
            1,
            904,
            wire::MSG_PING,
            std::move(request),
            context},
        7,
        true,
        true
    );
    wire::Envelope reply;
    reply.mutable_pong();
    complete(std::move(reply));
    EXPECT_EQ(order, (std::vector<std::string>{"reply", "drained"}));
}

TEST_F(MessageDispatchTest, DispatchKeepsDecodedPayloadThroughReply)
{
    std::shared_ptr<const RequestMessage> handled;
    std::shared_ptr<const RequestMessage> replied;
    RequestCompletion complete;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto request, auto callback)
        {
            handled = std::move(request);
            complete = std::move(callback);
        },
        {false}
    );
    start(registry);
    RequestDispatcher dispatcher(
        context,
        registry,
        [&](ConnectionChannel&,
            const ReplyMetadata& metadata,
            MessageReply)
        {
            replied = metadata.request;
            EXPECT_EQ(metadata.wireRequestId, 7);
            EXPECT_TRUE(metadata.explicitMsgId);
            return wire::ERR_OK;
        }
    );
    const auto originalPing = [&]
    {
        wire::Envelope decoded;
        auto* ping = decoded.mutable_ping();
        ping->set_nonce(42);
        const auto address = reinterpret_cast<std::uintptr_t>(ping);
        dispatcher.dispatch(
            *runtime,
            RequestMessage{
                1,
                905,
                wire::MSG_PING,
                std::move(decoded),
                context},
            7,
            true,
            true
        );
        return address;
    }();
    ASSERT_TRUE(handled);
    ASSERT_TRUE(handled->execution);
    EXPECT_EQ(
        reinterpret_cast<std::uintptr_t>(&handled->envelope.ping()),
        originalPing
    );
    EXPECT_EQ(handled->envelope.ping().nonce(), 42);

    wire::Envelope reply;
    reply.mutable_pong()->set_nonce(42);
    complete(std::move(reply));
    EXPECT_EQ(replied, handled);

    const std::weak_ptr<const RequestMessage> retained = handled;
    replied.reset();
    handled.reset();
    EXPECT_TRUE(retained.expired());
}

TEST_F(
    MessageDispatchTest,
    OwnerActionCannotRunAfterTimeoutOrFinishReusedId
)
{
    std::vector<std::shared_ptr<RequestExecution>> executions;
    unsigned cancelled = 0, mutations = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto)
        {
            ASSERT_TRUE(request->execution);
            EXPECT_GT(
                request->execution->deadline(),
                arena::runtime::OwnerClock::now()
            );
            EXPECT_FALSE(request->execution->correlationId().empty());
            request->execution->setCancellation([&] { ++cancelled; });
            executions.push_back(request->execution);
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(501);
    request.mutable_login_request();
    receive(request);
    ASSERT_EQ(executions.size(), 1);
    std::thread worker(
        [&]
        {
            EXPECT_TRUE(executions[0]->completeOnOwner(
                [&]() -> MessageReply
                {
                    ++mutations;
                    wire::Envelope reply;
                    reply.mutable_login_response()->set_accepted(true
                    );
                    return reply;
                }
            ));
        }
    );
    worker.join();
    ASSERT_EQ(posts.size(), 1);
    deadlines[0]();
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
    EXPECT_EQ(cancelled, 1);
    transport->output.clear();
    receive(request);
    ASSERT_EQ(executions.size(), 2);
    posts[0]();
    EXPECT_EQ(mutations, 0);
    EXPECT_TRUE(transport->output.empty());
    EXPECT_TRUE(executions[1]->completeOnOwner(
        [&]() -> MessageReply
        {
            ++mutations;
            wire::Envelope reply;
            reply.mutable_login_response()->set_accepted(true);
            return reply;
        }
    ));
    EXPECT_TRUE(response().login_response().accepted());
    EXPECT_EQ(mutations, 1);
    EXPECT_EQ(cancelled, 1);
}

TEST_F(
    MessageDispatchTest,
    DisconnectConsumesLateCancellationRegistrationOnce
)
{
    std::shared_ptr<RequestExecution> execution;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto) { execution = request->execution; },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(502);
    request.mutable_login_request();
    receive(request);
    ASSERT_TRUE(execution);
    runtime->transportClosed();
    std::atomic<unsigned> cancelled{0};
    std::vector<std::thread> threads;
    for (unsigned i = 0; i != 8; ++i)
        threads.emplace_back(
            [&] { execution->setCancellation([&] { ++cancelled; }); }
        );
    for (auto& thread : threads)
        thread.join();
    EXPECT_EQ(cancelled.load(), 1);
    EXPECT_FALSE(execution->completeOnOwner(
        []() -> MessageReply
        {
            ADD_FAILURE() << "late owner action executed";
            return wire::Envelope{};
        }
    ));
    EXPECT_TRUE(transport->output.empty());
}

TEST_F(
    MessageDispatchTest,
    NormalCompletionDiscardsLateCancelHandleAndCopies
)
{
    unsigned cancelled = 0;
    std::shared_ptr<RequestExecution> execution;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto complete)
        {
            execution = request->execution;
            wire::Envelope reply;
            reply.mutable_login_response()->set_accepted(true);
            complete(reply);
            execution->setCancellation([&] { ++cancelled; });
            complete(std::move(reply));
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(503);
    request.mutable_login_request();
    receive(request);
    EXPECT_TRUE(response().login_response().accepted());
    EXPECT_EQ(cancelled, 0);
    runtime->transportClosed();
    deadlines[0]();
    EXPECT_EQ(cancelled, 0);
}

TEST_F(
    MessageDispatchTest,
    CancellationRegistrationRacingDeadlineSettlesOnce
)
{
    std::shared_ptr<RequestExecution> execution;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto) { execution = request->execution; },
        MessageRouteOptions{false}
    );
    start(registry);
    std::atomic<unsigned> cancelled{0};
    for (unsigned round = 0; round != 16; ++round)
    {
        wire::Envelope request;
        request.set_msg_id(wire::MSG_LOGIN_REQUEST);
        request.set_request_id(600 + round);
        request.mutable_login_request();
        receive(request);
        std::barrier gate(2);
        std::thread worker(
            [&, accepted = execution]
            {
                gate.arrive_and_wait();
                accepted->setCancellation([&] { ++cancelled; });
            }
        );
        gate.arrive_and_wait();
        deadlines.back()();
        worker.join();
        EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
        EXPECT_EQ(cancelled.load(), round + 1);
        transport->output.clear();
    }
}

TEST_F(
    MessageDispatchTest,
    LateOwnerPostSuppressesActionWithoutTimerDelivery
)
{
    std::shared_ptr<RequestExecution> execution;
    unsigned mutations = 0, cancelled = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto)
        {
            execution = request->execution;
            execution->setCancellation([&] { ++cancelled; });
        },
        MessageRouteOptions{false, std::chrono::milliseconds(5)}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(700);
    request.mutable_login_request();
    receive(request);
    std::thread worker(
        [&]
        {
            execution->completeOnOwner(
                [&]() -> MessageReply
                {
                    ++mutations;
                    return wire::Envelope{};
                }
            );
        }
    );
    worker.join();
    std::this_thread::sleep_for(std::chrono::milliseconds(10));
    ASSERT_EQ(posts.size(), 1);
    posts[0]();
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
    EXPECT_EQ(mutations, 0);
    EXPECT_EQ(cancelled, 1);
}

TEST_F(
    MessageDispatchTest,
    OwnerActionDrainWaitsUntilAcceptedReplyEnqueues
)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto request, auto)
        {
            request->execution->completeOnOwner(
                [&]() -> MessageReply
                {
                    runtime->shutdown();
                    EXPECT_EQ(transport->shutdownCalls, 0);
                    wire::Envelope reply;
                    reply.mutable_login_response()->set_accepted(true
                    );
                    return reply;
                }
            );
        },
        MessageRouteOptions{false}
    );
    start(registry);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.set_request_id(701);
    request.mutable_login_request();
    receive(request);
    EXPECT_TRUE(response().login_response().accepted());
    EXPECT_EQ(transport->shutdownCalls, 1);
    EXPECT_EQ(transport->outputAtShutdown, transport->output);
}
TEST_F(
    MessageDispatchTest,
    QuiesceRejectsNewRequestsWhileAcceptedCompletionFinishes
)
{
    std::atomic<bool> ready{true};
    int calls = 0;
    RequestCompletion pending;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto completion)
        {
            ++calls;
            pending = std::move(completion);
        },
        MessageRouteOptions{false}
    );
    start(registry, {}, [&](auto) { return ready.load(); });
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(1);
    request.mutable_ping()->set_nonce(17);
    receive(request);
    EXPECT_TRUE(transport->output.empty());
    ready = false;
    request.set_request_id(2);
    receive(request);
    EXPECT_EQ(calls, 1);
    ASSERT_TRUE(response().has_error());
    EXPECT_EQ(response().error().code(), wire::ERR_UNAVAILABLE);
    transport->output.clear();
    wire::Envelope success;
    success.mutable_pong()->set_nonce(17);
    pending(success);
    auto queued = std::move(posts);
    posts.clear();
    for (auto& task : queued)
        task();
    EXPECT_TRUE(response().has_pong());
    EXPECT_EQ(response().request_id(), 1);
    EXPECT_TRUE(runtime->connected());
    ready = true;
    transport->output.clear();
    request.set_request_id(3);
    receive(request);
    EXPECT_EQ(calls, 2);
    pending(std::move(success));
    queued = std::move(posts);
    posts.clear();
    for (auto& task : queued)
        task();
    EXPECT_EQ(response().request_id(), 3);
}

TEST(
    RequestDispatchConfigurationTest,
    StartupCapHasLiteralDefaultAndFiniteBounds
)
{
    EXPECT_EQ(
        app::pendingRequestLimit(
            [](const char*) -> const char* { return nullptr; }
        ),
        64
    );
    for (const auto& [text, expected] :
         std::vector<std::pair<const char*, std::size_t>>{
             {"1", 1},
             {"0064", 64},
             {"1024", 1024}})
        EXPECT_EQ(
            app::pendingRequestLimit(
                [&](const char* name)
                {
                    EXPECT_STREQ(name, "ARENA_MAX_PENDING_REQUESTS");
                    return text;
                }
            ),
            expected
        );
    for (const auto text :
         {"",
          "0",
          "-1",
          "+1",
          "1.5",
          "1e3",
          "nan",
          "inf",
          " 2",
          "2 ",
          "1025",
          "18446744073709551616"})
        EXPECT_THROW(
            app::pendingRequestLimit([&](const char*) { return text; }
            ),
            std::invalid_argument
        );
}

TEST_F(
    MessageDispatchTest,
    ConfiguredHandshakePendingCapRecoversAfterCompletionAndTimeout
)
{
    std::vector<RequestCompletion> callbacks;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_LOGIN_REQUEST,
        [&](auto, auto complete)
        { callbacks.push_back(std::move(complete)); },
        MessageRouteOptions{false}
    );
    start(registry, {}, {}, 3, true);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_LOGIN_REQUEST);
    request.mutable_login_request()->set_account("alice");
    for (unsigned id = 1; id <= 3; ++id)
    {
        request.set_request_id(id);
        receive(request);
    }
    ASSERT_EQ(callbacks.size(), 3);
    ASSERT_EQ(deadlines.size(), 1u);
    EXPECT_TRUE(transport->output.empty());
    request.set_request_id(4);
    receive(request);
    EXPECT_EQ(response().error().code(), wire::ERR_TOO_MANY_REQUESTS);
    EXPECT_EQ(callbacks.size(), 3);
    EXPECT_EQ(deadlines.size(), 1u);
    transport->output.clear();
    wire::Envelope reply;
    reply.mutable_login_response()->set_accepted(true);
    callbacks[0](reply);
    EXPECT_TRUE(response().login_response().accepted());
    transport->output.clear();
    receive(request);
    ASSERT_EQ(callbacks.size(), 4);
    ASSERT_EQ(deadlines.size(), 1u);
    auto firstWake = deadlines.front();
    firstWake();
    EXPECT_TRUE(transport->output.empty());
    ASSERT_EQ(deadlines.size(), 2u);
    auto expiredWake = deadlines.back();
    expiredWake();
    EXPECT_EQ(response().request_id(), 2u);
    EXPECT_EQ(response().error().code(), wire::ERR_TIMEOUT);
    transport->output.clear();
    request.set_request_id(5);
    receive(request);
    EXPECT_EQ(callbacks.size(), 5);
    EXPECT_EQ(deadlines.size(), 3u);
    callbacks[1](std::move(reply));
    expiredWake();
    EXPECT_TRUE(transport->output.empty());
}

TEST_F(
    MessageDispatchTest,
    MaximumHandshakePendingCapStillRejectsTheNextRequest
)
{
    unsigned calls = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto) { ++calls; },
        MessageRouteOptions{false}
    );
    start(registry, {}, {}, 1024, true);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.mutable_ping()->set_nonce(1);
    for (unsigned id = 1; id <= 1025; ++id)
    {
        request.set_request_id(id);
        receive(request);
    }
    EXPECT_EQ(calls, 1024);
    EXPECT_EQ(deadlines.size(), 1u);
    EXPECT_EQ(response().error().code(), wire::ERR_TOO_MANY_REQUESTS);
}

TEST_F(
    MessageDispatchTest,
    InvalidPendingCapsFailThroughEveryConstructionEntry
)
{
    auto registry = std::make_shared<MessageRegistry>();
    registry->seal();
    ReplySink sink = [](auto&, const auto&, auto) -> ErrorCode
    { return wire::ERR_OK; };
    for (const std::size_t limit : {0u, 1025u})
    {
        EXPECT_THROW(
            (RequestDispatcher(context, registry, sink, {}, {}, limit)
            ),
            std::invalid_argument
        );
        EXPECT_THROW(
            (ArenaProtocol(context, registry, {}, {}, {}, limit)),
            std::invalid_argument
        );
        EXPECT_THROW(
            makeArenaProtocolHandler(
                context,
                registry,
                {},
                {},
                {},
                limit
            ),
            std::invalid_argument
        );
        EXPECT_THROW(
            makePreLoginHandshakeHandler(
                context,
                registry,
                {},
                {},
                limit
            ),
            std::invalid_argument
        );
    }
}

TEST_F(
    MessageDispatchTest, DefaultHandshakePendingCapRemainsLiteral64
)
{
    unsigned calls = 0;
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto) { ++calls; },
        MessageRouteOptions{false}
    );
    start(registry, {}, {}, std::nullopt, true);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.mutable_ping()->set_nonce(1);
    for (unsigned id = 1; id <= 65; ++id)
    {
        request.set_request_id(id);
        receive(request);
    }
    EXPECT_EQ(calls, 64);
    EXPECT_EQ(deadlines.size(), 1u);
    EXPECT_EQ(response().error().code(), wire::ERR_TOO_MANY_REQUESTS);
}

} // namespace

namespace
{
struct CloseLoggedHost
{
    std::shared_ptr<ConnectionHost>& host;
    ~CloseLoggedHost()
    {
        if (host)
        {
            host->close();
            host->transportClosed();
            host.reset();
        }
    }
};

TEST_F(
    MessageDispatchTest,
    RoomInputSamplingKeepsExactWireCodesAndCompleteLogPairs
)
{
    std::ostringstream output;
    auto sink = std::make_shared<spdlog::sinks::ostream_sink_mt>(
        output
    );
    auto logger = std::make_shared<spdlog::logger>(
        "input-sampling",
        sink
    );
    auto log = std::make_shared<RoomInputLog>();
    auto registry = std::make_shared<MessageRegistry>();
    RequestCompletion held;
    CloseLoggedHost closeBeforeOutput{runtime};
    registry->registerHandler(
        wire::MSG_PING,
        [&](auto, auto complete) { held = std::move(complete); },
        MessageRouteOptions{false}
    );
    registry->registerHandler(
        wire::MSG_ROOM_INPUT_REQUEST,
        [](auto, auto)
        { ADD_FAILURE() << "full dispatcher invoked input"; },
        MessageRouteOptions{false}
    );
    start(registry, logger, {}, 1, false, log);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_PING);
    request.set_request_id(100);
    request.mutable_ping();
    receive(request);
    for (std::uint64_t i = 1; i <= 32; ++i)
    {
        transport->output.clear();
        request.Clear();
        request.set_msg_id(wire::MSG_ROOM_INPUT_REQUEST);
        request.set_request_id(100 + i);
        request.mutable_room_input_request()->set_seq(i);
        receive(request);
        EXPECT_EQ(
            response().error().code(),
            wire::ERR_TOO_MANY_REQUESTS
        );
    }
    runtime->close();
    runtime->transportClosed();
    const auto counts = log->stats();
    EXPECT_EQ(counts.started, 32u);
    EXPECT_EQ(counts.ended, 32u);
    EXPECT_EQ(counts.replied[5], 32u);
    EXPECT_EQ(
        context->rejections->count(
            RejectionReason::RoomInputPendingLimit
        ),
        32u
    );
    EXPECT_EQ(counts.retainedPairs + counts.suppressedPairs, 32u);
    const auto contents = output.str();
    std::size_t starts = 0, ends = 0;
    std::istringstream lines(contents);
    for (std::string line; std::getline(lines, line);)
        if (line.find("msg_id=50 ") != std::string::npos)
        {
            starts += line.find("event=request_start ") !=
                      std::string::npos;
            ends += line.find("event=request_end ") !=
                    std::string::npos;
            EXPECT_NE(
                line.find("deferred=1 started_monotonic_ns="),
                std::string::npos
            );
        }
    EXPECT_EQ(starts, counts.retainedPairs);
    EXPECT_EQ(ends, counts.retainedPairs);
    std::ostringstream summary;
    EXPECT_TRUE(log->closeAndWriteSummary(summary));
    EXPECT_TRUE(log->stats().drained());
}
TEST_F(
    MessageDispatchTest,
    DefaultRoomInputStartRemainsImmediateAndUnsampled
)
{
    std::ostringstream output;
    auto sink = std::make_shared<spdlog::sinks::ostream_sink_mt>(
        output
    );
    auto logger = std::make_shared<spdlog::logger>(
        "input-default",
        sink
    );
    auto registry = std::make_shared<MessageRegistry>();
    RequestCompletion held;
    CloseLoggedHost closeBeforeOutput{runtime};
    registry->registerHandler(
        wire::MSG_ROOM_INPUT_REQUEST,
        [&](auto, auto complete) { held = std::move(complete); },
        MessageRouteOptions{false}
    );
    start(registry, logger);
    wire::Envelope request;
    request.set_msg_id(wire::MSG_ROOM_INPUT_REQUEST);
    request.set_request_id(123);
    request.mutable_room_input_request()->set_seq(1);
    receive(request);
    EXPECT_NE(
        output.str().find("event=request_start connection_id=1 "
                          "request_id=123 msg_id=50"),
        std::string::npos
    );
    EXPECT_EQ(
        output.str().find("event=request_end"),
        std::string::npos
    );
    held(std::unexpected(wire::ERR_TOO_MANY_REQUESTS));
    for (auto& post : posts)
        post();
    posts.clear();
    EXPECT_EQ(response().error().code(), wire::ERR_TOO_MANY_REQUESTS);
    EXPECT_NE(
        output.str().find("event=request_end connection_id=1 "
                          "request_id=123 msg_id=50 code=1005"),
        std::string::npos
    );
    EXPECT_EQ(output.str().find("deferred="), std::string::npos);
    runtime->close();
    runtime->transportClosed();
}

TEST_F(
    MessageDispatchTest,
    RoomInputSamplingCountsHandlerAdmissionWithoutHandlerLogFlood
)
{
    std::ostringstream output;
    auto sink = std::make_shared<spdlog::sinks::ostream_sink_mt>(
        output
    );
    auto logger = std::make_shared<spdlog::logger>(
        "input-handler-sampling",
        sink
    );
    auto log = std::make_shared<RoomInputLog>();
    auto registry = std::make_shared<MessageRegistry>();
    registry->registerHandler(
        wire::MSG_ROOM_INPUT_REQUEST,
        [](auto, auto complete)
        { complete(std::unexpected(wire::ERR_TOO_MANY_REQUESTS)); },
        MessageRouteOptions{false}
    );
    CloseLoggedHost closeBeforeOutput{runtime};
    start(registry, logger, {}, {}, false, log);
    for (std::uint64_t i = 1; i <= 32; ++i)
    {
        transport->output.clear();
        wire::Envelope request;
        request.set_msg_id(wire::MSG_ROOM_INPUT_REQUEST);
        request.set_request_id(i);
        request.mutable_room_input_request()->set_seq(i);
        receive(request);
        EXPECT_EQ(
            response().error().code(),
            wire::ERR_TOO_MANY_REQUESTS
        );
    }
    runtime->close();
    runtime->transportClosed();
    const auto counts = log->stats();
    EXPECT_EQ(counts.started, 32u);
    EXPECT_EQ(counts.ended, 32u);
    EXPECT_EQ(counts.handlerEvents, 32u);
    EXPECT_EQ(counts.replied[5], 32u);
    EXPECT_EQ(
        context->rejections->count(
            RejectionReason::RoomInputPendingLimit
        ),
        0u
    );
    EXPECT_EQ(
        output.str().find("event=request_handler"),
        std::string::npos
    );
    std::ostringstream summary;
    EXPECT_TRUE(log->closeAndWriteSummary(summary));
    EXPECT_TRUE(log->stats().drained());
}

} // namespace
