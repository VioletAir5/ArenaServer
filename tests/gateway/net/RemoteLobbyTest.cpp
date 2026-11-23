#include <array>
#include <atomic>
#include <filesystem>
#include <functional>
#include <memory>
#include <optional>
#include <set>
#include <stdexcept>
#include <thread>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <boost/asio/read.hpp>
#include <boost/asio/write.hpp>
#include <gtest/gtest.h>

#include "net/ArenaProtocol.h"
#include "net/RemoteLobbyRoutes.h"
#include "protocol/EnvelopeCodec.hpp"

#include "ProtocolTestHarness.h"
#include "rpc/MultiplexedServer.h"
#include "rpc/Server.h"
#include "runtime/RuntimeConfig.h"
#include "tracing/Tracer.h"

namespace
{
using namespace service::gateway;
using namespace std::chrono_literals;
namespace wire = arena::protocol;
using Server = arena::internal_rpc::Server;
using Clock = std::chrono::steady_clock;
using Binding = service::lobby::SessionBinding;
std::int64_t futureExpiry()
{
    return std::chrono::duration_cast<std::chrono::seconds>(
               std::chrono::system_clock::now().time_since_epoch()
           )
               .count() +
           300;
}
std::size_t descriptors()
{
    return std::distance(
        std::filesystem::directory_iterator("/proc/self/fd"),
        std::filesystem::directory_iterator{}
    );
}
arena::rpc::Response
response(arena::rpc::Status status = arena::rpc::OK)
{
    arena::rpc::Response result;
    result.set_status(status);
    return result;
}
LobbyClient::Context
context(std::string correlation = "remote-contract")
{
    return {
        Clock::now() + 900ms,
        std::move(correlation),
        {"gateway"}};
}
arena::lobby::ExecuteRequest command(
    unsigned payload = wire::MSG_LOGIN_REQUEST, std::uint64_t id = 1
)
{
    arena::lobby::ExecuteRequest value;
    value.set_connection_id(1);
    auto* message = value.mutable_message();
    message->set_request_id(id);
    message->set_msg_id(payload);
    const auto* field = message->GetDescriptor()->FindFieldByNumber(
        payload
    );
    message->GetReflection()->MutableMessage(message, field);
    if (payload == wire::MSG_LOGIN_REQUEST)
    {
        message->mutable_login_request()->set_account("alice");
        message->mutable_login_request()->set_credential(
            "test-password"
        );
        message->mutable_login_request()->set_operation_key(
            std::string(32, 'a')
        );
    }
    else
    {
        value.set_player_id(42);
        value.set_session_epoch(7);
    }
    return value;
}
struct Network
{
    struct Held
    {
        arena::lobby::ExecuteReply reply;
        Server::Completion complete;
    };
    boost::asio::io_context io;
    std::unique_ptr<Server> server;
    std::unique_ptr<boost::asio::ip::tcp::acceptor> muxListener;
    std::unique_ptr<arena::internal_rpc::MultiplexedServer> muxServer;
    unsigned muxCalls{0};
    std::shared_ptr<LobbyClient> client;
    std::vector<Held> held;
    std::vector<arena::lobby::ExecuteRequest> received;
    std::vector<arena::rpc::Request> metadata;
    std::vector<arena::internal_rpc::Context> parents;
    std::vector<std::vector<std::uint64_t>> batches;
    std::vector<arena::internal_rpc::Context> heartbeatParents;
    std::vector<std::pair<arena::rpc::Response, Server::Completion>>
        heldHeartbeats;
    std::vector<arena::lobby::DetachRequest> detached;
    std::vector<std::uint64_t> revokeIds;
    arena::rpc::Status executeStatus{arena::rpc::OK},
        heartbeatStatus{arena::rpc::OK};
    bool hold{false}, publicFailure{false}, holdHeartbeat{false};
    wire::ErrorCode publicFailureCode{wire::ERR_UNAVAILABLE};
    unsigned fault{0}, cancelled{0}, healthCalls{0};
    bool authReady{true};
    std::vector<arena::rpc::Request> healthMetadata;
    explicit Network(
        std::size_t maxInflight = 1,
        std::size_t maxConnections = 600,
        bool wrongRole = false,
        std::shared_ptr<arena::runtime::ConfigStore> runtime = {},
        bool reuse = false,
        std::function<void(LobbyClient::Config&)> customize = {},
        std::size_t muxWindow = 0
    )
    {
        Server::Config configured;
        configured.service = "lobby";
        configured.allowConnectionReuse = reuse;
        if (reuse)
            configured.readTimeout = 1000ms;
        configured.callerTokens = {
            {wrongRole ? "auth" : "gateway", std::string(32, 'g')}};
        Server::Handlers handlers;
        handlers.emplace(
            "lobby.execute",
            [this](auto request, auto parent, auto complete)
                -> Server::Cancellation
            {
                metadata.push_back(request);
                parents.push_back(parent);
                arena::lobby::ExecuteRequest input;
                if (!input.ParseFromString(request.payload()))
                {
                    complete(response(arena::rpc::INVALID_ARGUMENT));
                    return {};
                }
                received.push_back(input);
                if (executeStatus != arena::rpc::OK)
                {
                    complete(response(executeStatus));
                    return {};
                }
                arena::lobby::ExecuteReply reply;
                reply.set_committed_revision(19);
                auto* message = reply.mutable_message();
                message->set_request_id(input.message().request_id());
                const auto expected = static_cast<unsigned>(
                                          input.message()
                                              .payload_case()
                                      ) +
                                      1;
                message->set_msg_id(expected);
                message->GetReflection()->MutableMessage(
                    message,
                    message->GetDescriptor()->FindFieldByNumber(
                        expected
                    )
                );
                if (input.message().has_login_request())
                {
                    auto* login = message->mutable_login_response();
                    login->set_accepted(true);
                    login->set_player_id(42);
                    login->set_session_epoch(7);
                    login->set_session_id(900);
                    login->set_session_token(
                        "opaque-lobby-issued-token"
                    );
                }
                auto* session = reply.mutable_session();
                session->set_player_id(42);
                session->set_epoch(7);
                session->set_session_id(900);
                session->set_expires_at_unix(futureExpiry());
                if (publicFailure)
                {
                    message->set_msg_id(wire::MSG_ERROR);
                    message->mutable_error()->set_code(
                        publicFailureCode
                    );
                    reply.clear_session();
                }
                if (fault == 1)
                {
                    message->mutable_room_leave_response();
                    message->set_msg_id(wire::MSG_ROOM_LEAVE_RESPONSE
                    );
                }
                if (fault == 2)
                    session->set_epoch(8);
                if (fault == 3)
                    session->set_expires_at_unix(0);
                if (fault == 4)
                    message->set_request_id(999999);
                if (fault == 5)
                    reply.clear_session();
                if (hold)
                    held.push_back(
                        {std::move(reply), std::move(complete)}
                    );
                else
                {
                    auto result = response();
                    reply.SerializeToString(result.mutable_payload());
                    complete(std::move(result));
                }
                return [this] { ++cancelled; };
            }
        );
        handlers.emplace(
            "lobby.detach",
            [this](auto request, auto, auto complete)
                -> Server::Cancellation
            {
                arena::lobby::DetachRequest input;
                EXPECT_TRUE(input.ParseFromString(request.payload()));
                detached.push_back(input);
                arena::lobby::DetachReply reply;
                reply.set_committed_revision(20);
                auto result = response();
                reply.SerializeToString(result.mutable_payload());
                complete(std::move(result));
                return {};
            }
        );
        handlers.emplace(
            "lobby.heartbeat",
            [this](auto request, auto parent, auto complete)
                -> Server::Cancellation
            {
                arena::lobby::HeartbeatRequest input;
                EXPECT_TRUE(input.ParseFromString(request.payload()));
                batches.emplace_back(
                    input.connection_ids().begin(),
                    input.connection_ids().end()
                );
                heartbeatParents.push_back(parent);
                auto result = response(heartbeatStatus);
                if (heartbeatStatus == arena::rpc::OK)
                {
                    arena::lobby::HeartbeatReply reply;
                    reply.set_committed_revision(21);
                    for (const auto id : revokeIds)
                        reply.add_revoked_connection_ids(id);
                    reply.SerializeToString(result.mutable_payload());
                }
                if (holdHeartbeat)
                    heldHeartbeats.emplace_back(
                        std::move(result),
                        std::move(complete)
                    );
                else
                    complete(std::move(result));
                return {};
            }
        );
        handlers.emplace(
            "health.ready",
            [this](auto request, auto, auto complete)
                -> Server::Cancellation
            {
                ++healthCalls;
                healthMetadata.push_back(request);
                complete(response(
                    authReady ? arena::rpc::OK
                              : arena::rpc::UNAVAILABLE
                ));
                return {};
            }
        );
        std::uint16_t muxPort = 0;
        if (muxWindow)
        {
            using Tcp = boost::asio::ip::tcp;
            muxListener = std::make_unique<Tcp::acceptor>(
                io,
                Tcp::endpoint(
                    boost::asio::ip::address_v4::loopback(),
                    0
                )
            );
            muxPort = muxListener->local_endpoint().port();
            auto muxConfig = configured;
            muxConfig.maxActive = muxWindow;
            Server::Handlers muxHandlers;
            muxHandlers.emplace(
                "lobby.execute",
                [this,
                 execute = handlers.at("lobby.execute"
                 )](auto request, auto parent, auto complete) mutable
                {
                    ++muxCalls;
                    return execute(
                        std::move(request),
                        std::move(parent),
                        std::move(complete)
                    );
                }
            );
            muxListener->async_accept(
                [this,
                 muxConfig = std::move(muxConfig),
                 muxHandlers = std::move(muxHandlers),
                 muxWindow](auto error, Tcp::socket socket) mutable
                {
                    if (error)
                        return;
                    muxServer = std::make_unique<
                        arena::internal_rpc::MultiplexedServer>(
                        std::move(socket),
                        std::move(muxConfig),
                        std::move(muxHandlers),
                        arena::internal_rpc::MultiplexedChannel::
                            Limits{
                                16 * 1024,
                                2 * muxWindow + 1,
                                256 * 1024,
                                250ms,
                                250ms}
                    );
                    muxServer->start();
                }
            );
        }
        server = std::make_unique<Server>(
            io.get_executor(),
            std::move(configured),
            std::move(handlers)
        );
        LobbyClient::Config config;
        config.endpoint.port(server->port());
        config.serviceToken = std::string(32, 'g');
        config.gatewayInstance = std::string(32, 'a');
        config.maxInflight = maxInflight;
        config.maxConnections = maxConnections;
        config.inputMuxPort = muxPort;
        if (muxWindow)
            config.inputMuxWindow = muxWindow;
        config.runtime = std::move(runtime);
        if (customize)
            customize(config);
        client = std::make_shared<LobbyClient>(
            io.get_executor(),
            std::move(config)
        );
    }
    bool until(
        const std::function<bool()>& predicate,
        std::chrono::milliseconds timeout = 2000ms
    )
    {
        const auto end = Clock::now() + timeout;
        do
        {
            io.restart();
            io.poll();
            if (predicate())
                return true;
            std::this_thread::sleep_for(1ms);
        } while (Clock::now() < end);
        io.restart();
        io.poll();
        return predicate();
    }
    void release()
    {
        auto pending = std::exchange(held, {});
        for (auto& job : pending)
        {
            auto result = response();
            job.reply.SerializeToString(result.mutable_payload());
            job.complete(std::move(result));
        }
    }
    void releaseHeartbeats()
    {
        auto pending = std::exchange(heldHeartbeats, {});
        for (auto& [reply, complete] : pending)
            complete(std::move(reply));
    }
    ~Network()
    {
        client->stop();
        if (muxListener)
        {
            boost::system::error_code ignored;
            muxListener->close(ignored);
        }
        if (muxServer)
            muxServer->stop();
        release();
        releaseHeartbeats();
        server->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return client->stats().stopped &&
                       server->stats().stopped &&
                       (!muxServer || muxServer->stats().stopped);
            }
        ));
        client.reset();
        muxServer.reset();
        muxListener.reset();
        server.reset();
        io.restart();
        io.poll();
    }
};
class RemoteLobbyTest : public service::gateway::test::ProtocolTest
{
protected:
    std::unique_ptr<Network> network;
    void SetUp() override
    {
        startRemote(false);
    }
    void startRemote(
        bool emitTraceContext,
        std::shared_ptr<arena::tracing::Tracer> tracer = {},
        RequestAdmission admission = {}
    )
    {
        network = std::make_unique<Network>();
        start(makeArenaProtocolHandler(
            context,
            makeRemoteLobbyMessageRegistry(
                network->client,
                emitTraceContext
            ),
            {},
            {},
            std::move(admission),
            RequestDispatcher::kMaxPendingRequests,
            {},
            {},
            std::move(tracer)
        ));
    }
    void flush()
    {
        auto ready = std::exchange(posts, {});
        for (auto& action : ready)
            action();
    }
    bool until(const std::function<bool()>& predicate)
    {
        return network->until(
            [&]
            {
                flush();
                return predicate();
            }
        );
    }
    void send(wire::Envelope request)
    {
        const auto encoded = service::protocol::EnvelopeCodec::encode(
            request
        );
        ASSERT_TRUE(encoded);
        receive(frame(*encoded));
    }
    std::vector<wire::Envelope> replies()
    {
        std::vector<wire::Envelope> result;
        service::protocol::PacketCodec decoder;
        decoder.feed(
            std::as_bytes(std::span(transport->output)),
            [&](const auto&, auto bytes)
            {
                wire::Envelope reply;
                EXPECT_TRUE(service::protocol::EnvelopeCodec::decode(
                    std::as_bytes(std::span(bytes)),
                    reply
                ));
                result.push_back(std::move(reply));
                return true;
            }
        );
        return result;
    }
    void TearDown() override
    {
        if (host)
            host->close();
        flush();
        if (network)
        {
            network->release();
            network->until(
                [&]
                {
                    flush();
                    return network->client->stats()
                               .businessInflight == 0;
                }
            );
        }
        host.reset();
        posts.clear();
        deadlines.clear();
        network.reset();
    }
};

class TracedRemoteLobbyTest : public RemoteLobbyTest
{
    void SetUp() override
    {
        startRemote(true);
    }
};

class RecordedRemoteLobbyTest : public RemoteLobbyTest
{
public:
    void SetUp() override
    {
        auto tracer = std::make_shared<arena::tracing::Tracer>(
            arena::tracing::Service::Gateway,
            [this](std::string_view record)
            {
                records.emplace_back(record);
                return arena::logging::WriteResult{
                    record.size(),
                    arena::logging::WriteState::Progress};
            }
        );
        startRemote(
            false,
            std::move(tracer),
            [this](auto) { return admitted; }
        );
    }

    std::vector<std::string> records;
    bool admitted{true};
};

TEST_F(
    RecordedRemoteLobbyTest, ForwardedParentsMatchRecordedPublicRoots
)
{
    const std::array routes{
        std::pair{wire::MSG_LOGIN_REQUEST, "gateway.login"},
        std::pair{wire::MSG_MATCH_JOIN_REQUEST, "gateway.match.join"},
        std::pair{
            wire::MSG_SETTLEMENT_REQUEST,
            "gateway.settlement"}};
    std::uint64_t id = 0;
    for (const auto& [message, name] : routes)
    {
        send(command(message, ++id).message());
        ASSERT_TRUE(until([&] { return replies().size() == id; }));
        ASSERT_EQ(records.size(), id);
        ASSERT_EQ(network->parents.size(), id);
        const auto& forwarded = network->parents.back().traceParent;
        ASSERT_TRUE(forwarded);
        EXPECT_TRUE(forwarded->view().ends_with("-01"));
        EXPECT_NE(records.back().find(name), std::string::npos);
        EXPECT_NE(
            records.back().find(forwarded->traceId()),
            std::string::npos
        );
        EXPECT_NE(
            records.back().find(forwarded->parentId()),
            std::string::npos
        );
        EXPECT_EQ(
            records.back().find("parentSpanId"),
            std::string::npos
        );
    }
    send(command(wire::MSG_SESSION_STATE_REQUEST, ++id).message());
    ASSERT_TRUE(until([&] { return replies().size() == id; }));
    ASSERT_EQ(network->parents.size(), id);
    EXPECT_FALSE(network->parents.back().traceParent);
    EXPECT_EQ(records.size(), routes.size());
}

TEST_F(
    RecordedRemoteLobbyTest, RejectionAndCancellationFinishOnlyOnce
)
{
    admitted = false;
    send(command(wire::MSG_LOGIN_REQUEST, 1).message());
    ASSERT_EQ(replies().size(), 1u);
    EXPECT_EQ(replies().back().error().code(), wire::ERR_UNAVAILABLE);
    EXPECT_TRUE(network->received.empty());
    ASSERT_EQ(records.size(), 1u);
    EXPECT_NE(records.back().find("\"code\":2"), std::string::npos);

    admitted = true;
    network->publicFailure = true;
    network->publicFailureCode = wire::ERR_UNAUTHENTICATED;
    send(command(wire::MSG_LOGIN_REQUEST, 2).message());
    ASSERT_TRUE(until([&] { return replies().size() == 2; }));
    EXPECT_EQ(
        replies().back().error().code(),
        wire::ERR_UNAUTHENTICATED
    );
    ASSERT_EQ(records.size(), 2u);
    EXPECT_NE(records.back().find("\"code\":2"), std::string::npos);

    network->publicFailure = false;
    network->hold = true;
    send(command(wire::MSG_LOGIN_REQUEST, 3).message());
    ASSERT_TRUE(until([&] { return network->held.size() == 1; }));
    EXPECT_EQ(records.size(), 2u);
    host->close();
    flush();
    host->transportClosed();
    ASSERT_EQ(records.size(), 3u);
    EXPECT_NE(records.back().find("\"code\":2"), std::string::npos);

    network->release();
    ASSERT_TRUE(until(
        [&] { return network->client->stats().businessInflight == 0; }
    ));
    EXPECT_EQ(records.size(), 3u);
    EXPECT_EQ(replies().size(), 2u);
}

TEST_F(
    TracedRemoteLobbyTest,
    CreatesDistinctParentsForSelectedPublicRoutes
)
{
    std::set<std::string> traceIds;
    std::uint64_t id = 1;
    for (const auto message :
         {wire::MSG_LOGIN_REQUEST,
          wire::MSG_MATCH_JOIN_REQUEST,
          wire::MSG_MATCH_STATUS_REQUEST,
          wire::MSG_MATCH_CANCEL_REQUEST,
          wire::MSG_SETTLEMENT_REQUEST,
          wire::MSG_SESSION_STATE_REQUEST})
    {
        send(command(message, id).message());
        ASSERT_TRUE(until([&] { return replies().size() == id; }));
        ASSERT_EQ(network->parents.size(), id++);
        EXPECT_EQ(
            replies().back().msg_id(),
            static_cast<unsigned>(message) + 1
        );
        const auto& parent = network->parents.back();
        const auto& metadata = network->metadata.back();
        EXPECT_FALSE(parent.correlationId.empty());
        if (message == wire::MSG_SESSION_STATE_REQUEST)
        {
            EXPECT_FALSE(parent.traceParent);
            EXPECT_TRUE(metadata.traceparent().empty());
            continue;
        }
        ASSERT_TRUE(parent.traceParent);
        EXPECT_EQ(parent.traceParent->view(), metadata.traceparent());
        EXPECT_TRUE(parent.traceParent->view().ends_with("-00"));
        EXPECT_TRUE(
            traceIds.emplace(parent.traceParent->traceId()).second
        );
    }
}

TEST_F(RemoteLobbyTest, ChatRoutesUseTheAuthenticatedLobbyBinding)
{
    send(command().message());
    ASSERT_TRUE(until([&] { return replies().size() == 1; }));

    wire::Envelope chat;
    chat.set_request_id(2);
    chat.set_msg_id(wire::MSG_CHAT_SEND_REQUEST);
    chat.mutable_chat_send_request()->set_room(true);
    chat.mutable_chat_send_request()->set_body("room hello");
    send(chat);
    ASSERT_TRUE(until([&] { return replies().size() == 2; }));
    EXPECT_TRUE(replies().back().has_chat_send_response());
    ASSERT_EQ(network->received.size(), 2u);
    EXPECT_EQ(network->received.back().player_id(), 42u);
    EXPECT_EQ(network->received.back().session_epoch(), 7u);
    EXPECT_EQ(
        network->received.back().message().chat_send_request().body(),
        "room hello"
    );

    wire::Envelope poll;
    poll.set_request_id(3);
    poll.set_msg_id(wire::MSG_CHAT_POLL_REQUEST);
    poll.mutable_chat_poll_request();
    send(poll);
    ASSERT_TRUE(until([&] { return replies().size() == 3; }));
    EXPECT_TRUE(replies().back().has_chat_poll_response());
    EXPECT_EQ(network->received.back().player_id(), 42u);
}

TEST_F(
    RemoteLobbyTest,
    LoginStateRoomAndInputForwardOriginalPayloadWithOwnerProjection
)
{
    auto login = command();
    login.mutable_message()->set_request_id(0
    ); // Dispatcher normalizes legacy identity.
    send(login.message());
    ASSERT_TRUE(
        until([&] { return context->session->binding().has_value(); })
    );
    ASSERT_EQ(network->received.size(), 1U);
    EXPECT_NE(network->received[0].message().request_id(), 0U);
    EXPECT_EQ(
        network->received[0].message().login_request().operation_key(
        ),
        std::string(32, 'a')
    );
    EXPECT_EQ(
        network->received[0].gateway_instance(),
        std::string(32, 'a')
    );
    EXPECT_EQ(network->metadata[0].caller_service(), "gateway");
    EXPECT_EQ(network->metadata[0].target_service(), "lobby");
    EXPECT_EQ(network->metadata[0].protocol_version(), 1U);
    EXPECT_EQ(
        network->parents[0].servicePath,
        (std::vector<std::string>{"gateway", "lobby"})
    );
    EXPECT_FALSE(network->parents[0].correlationId.empty());
    EXPECT_FALSE(network->parents[0].traceParent);
    EXPECT_TRUE(network->metadata[0].traceparent().empty());
    EXPECT_LE(network->parents[0].deadline, Clock::now() + 1000ms);
    auto state = command(wire::MSG_SESSION_STATE_REQUEST, 2);
    send(state.message());
    ASSERT_TRUE(until([&] { return replies().size() == 2; }));
    auto room = command(wire::MSG_ROOM_JOIN_REQUEST, 3);
    room.mutable_message()->mutable_room_join_request()->set_room_id(
        99
    );
    send(room.message());
    ASSERT_TRUE(until([&] { return replies().size() == 3; }));
    auto input = command(wire::MSG_ROOM_INPUT_REQUEST, 4);
    auto* control = input.mutable_message()
                        ->mutable_room_input_request();
    control->set_actor_incarnation(31);
    control->set_membership_epoch(17);
    control->set_seq(9);
    control->set_dx(-1);
    control->set_dy(1);
    send(input.message());
    ASSERT_TRUE(until([&] { return replies().size() == 4; }));
    EXPECT_EQ(
        network->received.back().message().SerializeAsString(),
        input.message().SerializeAsString()
    );
    EXPECT_EQ(network->received.back().player_id(), 42U);
    EXPECT_EQ(network->received.back().session_epoch(), 7U);
    EXPECT_EQ(network->client->stats().tracked, 1U);
    EXPECT_EQ(
        replies().front().login_response().session_token(),
        "opaque-lobby-issued-token"
    );
    context->session->disconnect();
    context->session->disconnect();
    ASSERT_TRUE(
        network->until([&] { return network->detached.size() == 1; })
    );
    EXPECT_EQ(network->detached[0].player_id(), 42U);
    EXPECT_EQ(network->detached[0].session_epoch(), 7U);
}

TEST_F(
    RemoteLobbyTest,
    PublicErrorsReachFrontendWithRequestIdentityAndRejectionCounts
)
{
    network->publicFailure = true;
    std::size_t count = 0;
    for (const auto code :
         {wire::ERR_UNAUTHENTICATED, wire::ERR_UNAVAILABLE})
    {
        SCOPED_TRACE(static_cast<int>(code));
        network->publicFailureCode = code;
        const auto requestId = 101 + count;
        send(command(wire::MSG_LOGIN_REQUEST, requestId).message());
        ++count;
        ASSERT_TRUE(until([&] { return replies().size() == count; }));
        const auto output = replies();
        ASSERT_TRUE(output.back().has_error());
        EXPECT_EQ(output.back().msg_id(), wire::MSG_ERROR);
        EXPECT_EQ(output.back().request_id(), requestId);
        EXPECT_EQ(output.back().error().code(), code);
        ASSERT_EQ(network->received.size(), count);
        EXPECT_EQ(
            network->received.back().message().request_id(),
            requestId
        );
        EXPECT_FALSE(context->session->binding());
        EXPECT_EQ(
            context->session->loginState(),
            ConnectionSession::LoginState::Pending
        );
        EXPECT_EQ(network->client->stats().tracked, 0U);
        EXPECT_EQ(
            counters->count(RejectionReason::Unauthenticated),
            1U
        );
        EXPECT_EQ(
            counters->count(RejectionReason::HandlerRejected),
            count - 1
        );
        EXPECT_EQ(
            counters->count(RejectionReason::InvalidEnvelope),
            0U
        );
        EXPECT_EQ(
            counters->count(RejectionReason::CallbackFailure),
            0U
        );
    }
    network->publicFailure = false;
    send(command(wire::MSG_LOGIN_REQUEST, 103).message());
    ASSERT_TRUE(
        until([&] { return context->session->binding().has_value(); })
    );
    ASSERT_EQ(replies().size(), 3U);
    EXPECT_TRUE(replies().back().has_login_response());
    EXPECT_EQ(replies().back().request_id(), 103U);
    EXPECT_EQ(counters->count(RejectionReason::Unauthenticated), 1U);
    EXPECT_EQ(counters->count(RejectionReason::HandlerRejected), 1U);
}
TEST_F(
    RemoteLobbyTest,
    LateOwnerReplyAfterDisconnectDoesNotBindAndConditionallyDetaches
)
{
    send(command().message());
    bool receivedReply = false;
    // A foreign RPC completion must enqueue behind the idle owner.
    // Polling on the owner would intentionally install it inline.
    std::thread rpcThread(
        [&]
        {
            receivedReply = network->until(
                [&]
                {
                    return network->received.size() == 1 &&
                           network->client->stats()
                                   .businessInflight == 0;
                }
            );
        }
    );
    rpcThread.join();
    ASSERT_TRUE(receivedReply);
    ASSERT_FALSE(posts.empty());
    ASSERT_EQ(
        context->session->loginState(),
        ConnectionSession::LoginState::Pending
    );
    EXPECT_EQ(network->client->stats().tracked, 0U);
    host->close();
    flush();
    ASSERT_TRUE(network->until(
        [&]
        {
            flush();
            return network->detached.size() == 1;
        }
    ));
    EXPECT_FALSE(context->session->binding());
    EXPECT_EQ(network->client->stats().tracked, 0U);
    EXPECT_TRUE(transport->output.empty());
    EXPECT_EQ(network->detached[0].connection_id(), 1U);
    EXPECT_EQ(network->detached[0].player_id(), 42U);
    EXPECT_EQ(network->detached[0].session_epoch(), 7U);
}

TEST_F(
    RemoteLobbyTest,
    DeadlineCancellationAndLateCompletionCannotAuthenticate
)
{
    network->hold = true;
    send(command().message());
    ASSERT_TRUE(
        network->until([&] { return network->held.size() == 1; })
    );
    ASSERT_FALSE(deadlines.empty());
    deadlines.back()();
    flush();
    ASSERT_TRUE(network->until([&] { return network->cancelled != 0; }
    ));
    network->release();
    ASSERT_TRUE(
        until([&] { return network->server->stats().active == 0; })
    );
    EXPECT_FALSE(context->session->binding());
    EXPECT_EQ(network->client->stats().tracked, 0U);
    const auto output = replies();
    ASSERT_EQ(output.size(), 1U);
    EXPECT_TRUE(output[0].has_error());
}

TEST(
    RemoteLobbyClientTest,
    TypedMismatchVersionCycleAndUnknownOutcomeAreNeverRetried
)
{
    Network network;
    for (const auto status :
         {arena::rpc::INCOMPATIBLE_VERSION,
          arena::rpc::CALL_CYCLE,
          arena::rpc::OUTCOME_UNKNOWN})
    {
        network.executeStatus = status;
        std::optional<LobbyClient::ExecuteResult> result;
        ASSERT_TRUE(network.client->execute(
            command(),
            context(),
            [&](auto reply) { result = std::move(reply); }
        ));
        ASSERT_TRUE(network.until([&] { return result.has_value(); })
        );
        ASSERT_FALSE(*result);
        EXPECT_EQ(result->error(), status);
    }
    EXPECT_EQ(network.received.size(), 3U);
    network.executeStatus = arena::rpc::OK;
    for (unsigned fault = 1; fault != 6; ++fault)
    {
        SCOPED_TRACE(fault);
        network.fault = fault;
        std::optional<LobbyClient::ExecuteResult> result;
        ASSERT_TRUE(network.client->execute(
            command(),
            context(),
            [&](auto reply) { result = std::move(reply); }
        ));
        ASSERT_TRUE(network.until([&] { return result.has_value(); })
        );
        ASSERT_FALSE(*result);
        EXPECT_EQ(result->error(), arena::rpc::INTERNAL);
    }
    network.fault = 0;
    network.publicFailure = true;
    std::optional<LobbyClient::ExecuteResult> result;
    ASSERT_TRUE(network.client->execute(
        command(),
        context(),
        [&](auto reply) { result = std::move(reply); }
    ));
    ASSERT_TRUE(network.until([&] { return result.has_value(); }));
    ASSERT_TRUE(*result);
    EXPECT_TRUE((*result)->message().has_error());
    EXPECT_FALSE((*result)->has_session());
}

TEST(
    RemoteLobbyClientTest,
    WrongRoleRejectsBeforeHandlerAndNeverFallsBack
)
{
    Network network(1, 2, true);
    std::optional<LobbyClient::ExecuteResult> result;
    ASSERT_TRUE(network.client->execute(
        command(),
        context(),
        [&](auto reply) { result = std::move(reply); }
    ));
    ASSERT_TRUE(network.until([&] { return result.has_value(); }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), arena::rpc::UNAUTHENTICATED);
    EXPECT_TRUE(network.received.empty());
    auto snapshot = arena::runtime::ConfigSnapshot::parse(
        R"({"version":"1","desiredReady":true,"drainGraceMs":0,"nodes":[{"service":"auth","nodeId":"auth-a","host":"127.0.0.1","port":7101,"ready":true}]})"
    );
    ASSERT_TRUE(snapshot);
    auto runtime = std::make_shared<arena::runtime::ConfigStore>(
        *snapshot
    );
    Network missing(1, 2, false, runtime);
    bool called = false;
    const auto rejected = missing.client->execute(
        command(),
        context(),
        [&](auto) { called = true; }
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), arena::rpc::UNAVAILABLE);
    missing.io.poll();
    EXPECT_FALSE(called);
    EXPECT_TRUE(missing.received.empty());
}

TEST(
    RemoteLobbyClientTest,
    BusinessOverloadCannotStarveHeartbeatAndOutagesCannotRevokeOrRevive
)
{
    Network network;
    network.hold = true;
    auto closes = std::make_shared<std::atomic<unsigned>>(0);
    auto first = network.client->track(
        {arena::domain::PlayerId{42}, 1, 7},
        futureExpiry(),
        [closes] { ++*closes; }
    );
    auto second = network.client->track(
        {arena::domain::PlayerId{43}, 2, 8},
        futureExpiry(),
        [closes] { ++*closes; }
    );
    ASSERT_TRUE(first);
    ASSERT_TRUE(second);
    std::optional<LobbyClient::ExecuteResult> held;
    ASSERT_TRUE(network.client->execute(
        command(),
        context(),
        [&](auto reply) { held = std::move(reply); }
    ));
    ASSERT_TRUE(network.until([&] { return network.held.size() == 1; }
    ));
    bool unexpected = false;
    const auto overloaded = network.client->execute(
        command(),
        context(),
        [&](auto) { unexpected = true; }
    );
    ASSERT_FALSE(overloaded);
    EXPECT_EQ(overloaded.error(), arena::rpc::OVERLOADED);
    EXPECT_FALSE(unexpected);
    arena::lobby::HeartbeatRequest heartbeat;
    heartbeat.add_connection_ids(1);
    heartbeat.add_connection_ids(2);
    for (unsigned scenario = 0; scenario != 4; ++scenario)
    {
        network.revokeIds = scenario == 0
                                ? std::vector<std::uint64_t>{999}
                            : scenario == 2
                                ? std::vector<std::uint64_t>{1}
                                : std::vector<std::uint64_t>{};
        network.heartbeatStatus = scenario == 1
                                      ? arena::rpc::UNAVAILABLE
                                      : arena::rpc::OK;
        std::optional<LobbyClient::HeartbeatResult> result;
        ASSERT_TRUE(network.client->heartbeat(
            heartbeat,
            context(),
            [&](auto reply) { result = std::move(reply); }
        ));
        ASSERT_TRUE(network.until([&] { return result.has_value(); })
        );
        if (scenario < 2)
        {
            EXPECT_FALSE(*result);
            EXPECT_TRUE((*first)->load());
            EXPECT_TRUE((*second)->load());
        }
        else
        {
            ASSERT_TRUE(*result);
            EXPECT_FALSE((*first)->load());
            EXPECT_TRUE((*second)->load());
        }
    }
    EXPECT_EQ(closes->load(), 1U);
    network.client->invalidate({arena::domain::PlayerId{42}, 1, 7});
    EXPECT_EQ(closes->load(), 1U);
    network.release();
    ASSERT_TRUE(network.until([&] { return held.has_value(); }));
}

TEST(
    RemoteLobbyClientTest,
    CountsHeartbeatAndLocalRevocationsSeparately
)
{
    unsigned closes = 0;
    Network network;
    const service::lobby::SessionBinding firstBinding{
        arena::domain::PlayerId{42},
        1,
        7};
    const service::lobby::SessionBinding secondBinding{
        arena::domain::PlayerId{43},
        2,
        8};
    auto first = network.client->track(
        firstBinding,
        futureExpiry(),
        [&] { ++closes; }
    );
    auto second = network.client->track(
        secondBinding,
        futureExpiry(),
        [&] { ++closes; }
    );
    ASSERT_TRUE(first);
    ASSERT_TRUE(second);
    network.revokeIds = {1};
    arena::lobby::HeartbeatRequest request;
    request.add_connection_ids(1);
    request.add_connection_ids(2);
    std::optional<LobbyClient::HeartbeatResult> reply;
    ASSERT_TRUE(network.client->heartbeat(
        std::move(request),
        context(),
        [&](auto result) { reply = std::move(result); }
    ));
    ASSERT_TRUE(network.until([&] { return reply.has_value(); }));
    ASSERT_TRUE(*reply);
    EXPECT_FALSE((*first)->load());
    EXPECT_TRUE((*second)->load());
    EXPECT_EQ(network.client->stats().heartbeatRevoked, 1U);
    EXPECT_EQ(network.client->stats().revoked, 1U);

    network.client->invalidate(firstBinding);
    network.client->invalidate(secondBinding);
    EXPECT_EQ(network.client->stats().heartbeatRevoked, 1U);
    EXPECT_EQ(network.client->stats().revoked, 2U);
    EXPECT_EQ(closes, 2U);
}

TEST(
    RemoteLobbyClientTest,
    AutomaticHeartbeatsUseFiniteRoundRobinBatchesAndTrackBound
)
{
    Network network(1, 513);
    for (std::uint64_t id = 1; id != 514; ++id)
        ASSERT_TRUE(network.client->track(
            {arena::domain::PlayerId{id}, id, id},
            futureExpiry(),
            [] {}
        ));
    auto full = network.client->track(
        {arena::domain::PlayerId{514}, 514, 514},
        futureExpiry(),
        [] {}
    );
    ASSERT_FALSE(full);
    EXPECT_EQ(full.error(), arena::rpc::OVERLOADED);
    ASSERT_TRUE(
        network.until([&] { return network.batches.size() >= 2; })
    );
    std::set<std::uint64_t> seen;
    for (const auto& batch : network.batches)
    {
        EXPECT_LE(batch.size(), 512U);
        seen.insert(batch.begin(), batch.end());
    }
    EXPECT_EQ(seen.size(), 513U);
}

TEST(
    RemoteLobbyClientTest,
    StopCancelsPhysicalCallsAndReturnsDescriptorsToBaseline
)
{
    const auto before = descriptors();
    {
        Network network;
        network.hold = true;
        std::optional<LobbyClient::ExecuteResult> result;
        const auto accepted = network.client->execute(
            command(),
            context(),
            [&](auto reply) { result = std::move(reply); }
        );
        ASSERT_TRUE(accepted);
        ASSERT_TRUE(
            network.until([&] { return network.held.size() == 1; })
        );
        accepted->cancel();
        accepted->cancel();
        ASSERT_TRUE(network.until([&] { return result.has_value(); })
        );
        ASSERT_FALSE(*result);
        EXPECT_EQ(result->error(), arena::rpc::CANCELLED);
        network.client->stop();
        network.client->stop();
        network.release();
        ASSERT_TRUE(network.until(
            [&]
            {
                return network.client->stats().stopped &&
                       network.server->stats().active == 0;
            }
        ));
        EXPECT_EQ(network.client->stats().businessInflight, 0U);
        EXPECT_EQ(network.client->stats().heartbeatInflight, 0U);
    }
    EXPECT_EQ(descriptors(), before);
}

TEST(
    RemoteLobbyProjectionTest,
    CleanupIsOnceAndFinalForeignReleaseHasNoOwnerIo
)
{
    auto released = std::make_shared<std::atomic<unsigned>>(0);
    auto valid = std::make_shared<std::atomic<bool>>(true);
    const Binding binding{arena::domain::PlayerId{42}, 17, 7};
    auto session = std::make_shared<ConnectionSession>();
    ASSERT_TRUE(session->bind(
        {binding,
         [valid] { return valid->load(); },
         [released] { ++*released; }}
    ));
    session->disconnect();
    session->disconnect();
    session.reset();
    EXPECT_EQ(released->load(), 1U);
    session = std::make_shared<ConnectionSession>();
    ASSERT_TRUE(session->bind(
        {binding,
         [valid] { return valid->load(); },
         [released] { ++*released; }}
    ));
    std::thread finalOwner([retained = std::move(session)]() mutable
                           { retained.reset(); });
    finalOwner.join();
    EXPECT_EQ(released->load(), 2U);
}
TEST(
    RemoteLobbyClientTest,
    ProbesRealLobbyHealthBeforeLoginAndFencesAuthAndLobbyOutages
)
{
    Network network;
    EXPECT_FALSE(network.client->stats().dependencyReady);
    ASSERT_TRUE(network.until(
        [&] { return network.client->stats().dependencyReady; }
    ));
    EXPECT_EQ(network.client->stats().tracked, 0U);
    ASSERT_FALSE(network.healthMetadata.empty());
    EXPECT_EQ(network.healthMetadata[0].method(), "health.ready");
    EXPECT_EQ(network.healthMetadata[0].caller_service(), "gateway");
    EXPECT_EQ(network.healthMetadata[0].target_service(), "lobby");
    EXPECT_EQ(network.healthMetadata[0].protocol_version(), 1U);
    network.authReady = false;
    ASSERT_TRUE(network.until(
        [&] { return !network.client->stats().dependencyReady; }
    ));
    network.authReady = true;
    ASSERT_TRUE(network.until(
        [&] { return network.client->stats().dependencyReady; }
    ));
    network.server->stop();
    ASSERT_TRUE(network.until(
        [&] { return !network.client->stats().dependencyReady; }
    ));
    network.client->stop();
    ASSERT_TRUE(
        network.until([&] { return network.client->stats().stopped; })
    );
    EXPECT_EQ(network.client->stats().probeInflight, 0U);
}

TEST(
    RemoteLobbyClientTest,
    SuccessfulHealthRefreshNeverPublishesTemporaryNotReady
)
{
    Network network;
    network.client->stop();
    ASSERT_TRUE(
        network.until([&] { return network.client->stats().stopped; })
    );
    std::string document =
        R"({"version":"1","desiredReady":true,"drainGraceMs":0,"nodes":[)";
    for (unsigned index = 0; index < 128; ++index)
    {
        if (index)
            document += ",";
        document += R"({"service":"lobby","nodeId":"lobby-)" +
                    std::to_string(1000 + index) +
                    R"(","host":"127.0.0.1","port":)" +
                    std::to_string(network.server->port()) +
                    R"(,"ready":)" +
                    (index == 127 ? "true" : "false") + "}";
    }
    document += "]}";
    const auto snapshot = arena::runtime::ConfigSnapshot::parse(
        document
    );
    ASSERT_TRUE(snapshot);
    auto runtime = std::make_shared<arena::runtime::ConfigStore>(
        *snapshot
    );
    LobbyClient::Config config;
    config.endpoint.port(network.server->port());
    config.serviceToken = std::string(32, 'g');
    config.gatewayInstance = std::string(32, 'a');
    config.runtime = runtime;
    network.client = std::make_shared<LobbyClient>(
        network.io.get_executor(),
        std::move(config)
    );
    ASSERT_TRUE(network.until(
        [&] { return network.client->stats().dependencyReady; }
    ));
    const auto previousCalls = network.healthCalls;
    std::atomic<std::uint64_t> observations{0}, falseObservations{0};
    std::jthread observer(
        [&](std::stop_token stopped)
        {
            while (!stopped.stop_requested())
            {
                if (!network.client->stats().dependencyReady)
                    ++falseObservations;
                ++observations;
            }
        }
    );
    ASSERT_TRUE(network.until(
        [&]
        {
            return network.healthCalls >= previousCalls + 3 &&
                   !network.client->stats().probeInflight;
        }
    ));
    observer.request_stop();
    observer.join();
    EXPECT_GT(observations.load(), 0);
    EXPECT_EQ(falseObservations.load(), 0);
    document.replace(
        document.find("\"version\":\"1\""),
        13,
        "\"version\":\"2\""
    );
    const auto replacement = arena::runtime::ConfigSnapshot::parse(
        document
    );
    ASSERT_TRUE(replacement);
    ASSERT_TRUE(runtime->publish(*replacement));
    EXPECT_FALSE(network.client->stats().dependencyReady);
    ASSERT_TRUE(network.until(
        [&] { return network.client->stats().dependencyReady; }
    ));
    network.authReady = false;
    ASSERT_TRUE(network.until(
        [&] { return !network.client->stats().dependencyReady; }
    ));
    network.client->stop();
    EXPECT_FALSE(network.client->stats().dependencyReady);
    ASSERT_TRUE(
        network.until([&] { return network.client->stats().stopped; })
    );
}

TEST(
    RemoteLobbyClientTest, RejectsActualLegacyVersionReplyWithoutRetry
)
{
    using Tcp = boost::asio::ip::tcp;
    boost::asio::io_context io;
    Tcp::acceptor acceptor(
        io,
        {boost::asio::ip::address_v4::loopback(), 0}
    );
    unsigned requests = 0;
    std::function<void()> acceptNext;
    acceptNext = [&]
    {
        auto socket = std::make_shared<Tcp::socket>(io);
        acceptor.async_accept(
            *socket,
            [&, socket](boost::system::error_code error)
            {
                if (error)
                    return;
                acceptNext();
                auto prefix = std::make_shared<
                    std::array<unsigned char, 4>>();
                auto body = std::make_shared<std::string>();
                boost::asio::async_read(
                    *socket,
                    boost::asio::buffer(*prefix),
                    [&, socket, prefix, body](auto error, auto)
                    {
                        ASSERT_FALSE(error);
                        const auto size =
                            (static_cast<std::uint32_t>((*prefix)[0])
                             << 24) |
                            (static_cast<std::uint32_t>((*prefix)[1])
                             << 16) |
                            (static_cast<std::uint32_t>((*prefix)[2])
                             << 8) |
                            (*prefix)[3];
                        ASSERT_LE(
                            size,
                            arena::internal_rpc::Client::maxFrame
                        );
                        body->resize(size);
                        boost::asio::async_read(
                            *socket,
                            boost::asio::buffer(*body),
                            [&, socket, body](auto error, auto)
                            {
                                ASSERT_FALSE(error);
                                arena::rpc::Request input;
                                ASSERT_TRUE(
                                    input.ParseFromString(*body)
                                );
                                if (input.method() == "lobby.execute")
                                    ++requests;
                                auto legacy = response();
                                legacy.set_request_id(
                                    input.request_id()
                                );
                                legacy.set_correlation_id(
                                    input.correlation_id()
                                );
                                legacy.set_protocol_version(0);
                                const auto
                                    payload = legacy
                                                  .SerializeAsString(
                                                  );
                                auto frame = std::make_shared<
                                    std::string>(4, '\0');
                                for (unsigned i = 0; i != 4; ++i)
                                    (*frame)[i] = static_cast<char>(
                                        payload.size() >>
                                        ((3 - i) * 8)
                                    );
                                frame->append(payload);
                                boost::asio::async_write(
                                    *socket,
                                    boost::asio::buffer(*frame),
                                    [socket, frame](auto, auto)
                                    {
                                        boost::system::error_code
                                            ignored;
                                        socket->close(ignored);
                                    }
                                );
                            }
                        );
                    }
                );
            }
        );
    };
    acceptNext();
    LobbyClient::Config config;
    config.endpoint = acceptor.local_endpoint();
    config.serviceToken = std::string(32, 'g');
    config.gatewayInstance = std::string(32, 'a');
    LobbyClient client(io.get_executor(), std::move(config));
    std::optional<LobbyClient::ExecuteResult> result;
    ASSERT_TRUE(client.execute(
        command(),
        context(),
        [&](auto reply) { result = std::move(reply); }
    ));
    const auto until = [&](auto ready)
    {
        const auto deadline = Clock::now() + 2000ms;
        do
        {
            io.restart();
            io.poll();
            if (ready())
                return true;
            std::this_thread::sleep_for(1ms);
        } while (Clock::now() < deadline);
        return ready();
    };
    ASSERT_TRUE(until([&] { return result.has_value(); }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), arena::rpc::INCOMPATIBLE_VERSION);
    EXPECT_EQ(requests, 1U);
    EXPECT_FALSE(client.stats().dependencyReady);
    client.stop();
    ASSERT_TRUE(until([&] { return client.stats().stopped; }));
    boost::system::error_code ignored;
    acceptor.close(ignored);
    io.restart();
    io.poll();
    acceptNext = {};
}
TEST(
    RemoteLobbyClient,
    TypedCachesNegotiateOnlyWhenEnabledAndStopDrainsIdleAndBusy
)
{
    for (const bool enabled : {false, true})
    {
        Network n(
            4,
            600,
            false,
            {},
            true,
            [enabled](auto& config)
            {
                const arena::internal_rpc::Client::Config cache{
                    enabled ? 1u : 0u,
                    500ms};
                config.businessCache = config.heartbeatCache =
                    config.probeCache = cache;
                config.heartbeatInterval = 20ms;
            }
        );
        ASSERT_TRUE(n.until([&] { return n.healthCalls >= 2; }));
        for (unsigned id = 1; id <= 2; ++id)
        {
            auto reply = std::make_shared<
                std::optional<LobbyClient::ExecuteResult>>();
            ASSERT_TRUE(n.client->execute(
                command(wire::MSG_ROOM_STATUS_REQUEST, id),
                context(),
                [reply](auto value)
                { reply->emplace(std::move(value)); }
            ));
            ASSERT_TRUE(n.until(
                [&]
                {
                    return reply->has_value() &&
                           n.client->stats()
                                   .businessRpc.physicalCalls == 0;
                }
            ));
            ASSERT_TRUE(**reply);
            auto heartbeat = std::make_shared<
                std::optional<LobbyClient::HeartbeatResult>>();
            arena::lobby::HeartbeatRequest input;
            input.add_connection_ids(id);
            ASSERT_TRUE(n.client->heartbeat(
                std::move(input),
                context(),
                [heartbeat](auto value)
                { heartbeat->emplace(std::move(value)); }
            ));
            ASSERT_TRUE(n.until(
                [&]
                {
                    return heartbeat->has_value() &&
                           n.client->stats()
                                   .heartbeatRpc.physicalCalls == 0;
                }
            ));
            ASSERT_TRUE(**heartbeat);
        }
        const auto before = n.client->stats();
        EXPECT_EQ(before.businessRpc.opened, enabled ? 1u : 2u);
        EXPECT_EQ(before.businessRpc.reused, enabled ? 1u : 0u);
        EXPECT_EQ(before.heartbeatRpc.opened, enabled ? 1u : 2u);
        EXPECT_EQ(before.heartbeatRpc.reused, enabled ? 1u : 0u);
        if (enabled)
        {
            EXPECT_EQ(before.probeRpc.opened, 1u);
            EXPECT_GT(before.probeRpc.reused, 0u);
        }
        else
            EXPECT_EQ(before.probeRpc.reused, 0u);
        n.hold = true;
        auto replies = std::make_shared<unsigned>(0);
        ASSERT_TRUE(n.client->execute(
            command(wire::MSG_ROOM_STATUS_REQUEST, 3),
            context(),
            [replies](auto) { ++*replies; }
        ));
        ASSERT_TRUE(n.until([&] { return n.held.size() == 1; }));
        if (enabled)
            EXPECT_EQ(
                n.client->stats().heartbeatRpc.idleConnections,
                1u
            );
        n.client->stop();
        EXPECT_FALSE(n.client->stats().stopped);
        n.release();
        ASSERT_TRUE(n.until([&] { return n.client->stats().stopped; })
        );
        EXPECT_EQ(*replies, 1u);
        const auto ended = n.client->stats();
        for (const auto& rpc :
             {ended.businessRpc, ended.heartbeatRpc, ended.probeRpc})
        {
            EXPECT_TRUE(rpc.stopped);
            EXPECT_EQ(rpc.physicalCalls, 0u);
            EXPECT_EQ(rpc.physicalConnections, 0u);
            EXPECT_EQ(rpc.pendingIdleHandlers, 0u);
        }
        EXPECT_EQ(n.received.size(), 3u);
    }
}

TEST(
    RemoteLobbyClient,
    RejectedHeartbeatAdmissionDoesNotSkipItsRoundRobinBatch
)
{
    Network n(
        2,
        600,
        false,
        {},
        false,
        [](auto& config) { config.heartbeatInterval = 20ms; }
    );
    for (std::uint64_t id = 1; id <= 600; ++id)
        ASSERT_TRUE(n.client->track(
            {arena::domain::PlayerId{id}, id, id},
            futureExpiry(),
            [] {}
        ));
    n.holdHeartbeat = true;
    arena::lobby::HeartbeatRequest manual;
    manual.add_connection_ids(600);
    ASSERT_TRUE(
        n.client->heartbeat(std::move(manual), context(), [](auto) {})
    );
    ASSERT_TRUE(n.until([&] { return n.heldHeartbeats.size() == 1; })
    );
    ASSERT_TRUE(n.until([&] { return n.healthCalls >= 4; }));
    ASSERT_EQ(n.batches.size(), 1u);
    n.holdHeartbeat = false;
    n.releaseHeartbeats();
    ASSERT_TRUE(n.until([&] { return n.batches.size() >= 2; }));
    ASSERT_EQ(n.batches[1].size(), 512u);
    for (std::size_t index = 0; index != 512; ++index)
        EXPECT_EQ(n.batches[1][index], index + 1);
    EXPECT_TRUE(n.received.empty());
}

TEST(RemoteLobbyClient, RoomInputCapacityCountsOnlyRefusedInput)
{
    bool completed = false;
    Network network;
    network.hold = true;
    ASSERT_TRUE(network.client->execute(
        command(wire::MSG_ROOM_STATUS_REQUEST),
        context(),
        [&](auto result) { completed = bool(result); }
    ));
    ASSERT_TRUE(network.until([&] { return network.held.size() == 1; }
    ));
    const auto ignore = [](auto)
    { ADD_FAILURE() << "rejected call completed"; };
    const auto status = network.client->execute(
        command(wire::MSG_ROOM_STATUS_REQUEST, 2),
        context(),
        ignore
    );
    ASSERT_FALSE(status);
    EXPECT_EQ(status.error(), arena::rpc::OVERLOADED);
    EXPECT_EQ(
        network.client->stats().roomInputRpcAdmissionOverloaded,
        0U
    );
    const auto input = network.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 3),
        context(),
        ignore
    );
    ASSERT_FALSE(input);
    EXPECT_EQ(input.error(), arena::rpc::OVERLOADED);
    EXPECT_EQ(
        network.client->stats().roomInputRpcAdmissionOverloaded,
        1U
    );
    EXPECT_EQ(
        network.client->stats().roomInputRpcCompletionOverloaded,
        0U
    );
    EXPECT_EQ(
        network.client->stats().businessRpcConnectionOverloaded,
        0U
    );
    network.release();
    ASSERT_TRUE(network.until([&] { return completed; }));
    EXPECT_EQ(network.received.size(), 1U);
}

TEST(
    RemoteLobbyClient,
    HeartbeatPhysicalCapacityAndBudgetAreIndependentOfBusiness
)
{
    Network n(
        1,
        600,
        false,
        {},
        true,
        [](auto& config)
        {
            config.heartbeatInterval = 1000ms;
            config.heartbeatMaxInflight = 2;
            config.heartbeatTimeout = 200ms;
            config.heartbeatCache = {1, 500ms};
        }
    );
    n.hold = n.holdHeartbeat = true;
    auto business = std::make_shared<unsigned>(0);
    ASSERT_TRUE(n.client->execute(
        command(wire::MSG_ROOM_STATUS_REQUEST),
        context(),
        [business](auto) { ++*business; }
    ));
    auto callbacks = std::make_shared<unsigned>(0);
    for (unsigned id = 1; id <= 2; ++id)
    {
        arena::lobby::HeartbeatRequest request;
        request.add_connection_ids(id);
        ASSERT_TRUE(n.client->heartbeat(
            std::move(request),
            context(),
            [callbacks](auto result)
            {
                EXPECT_FALSE(result);
                if (!result)
                    EXPECT_EQ(
                        result.error(),
                        arena::rpc::DEADLINE_EXCEEDED
                    );
                ++*callbacks;
            }
        ));
    }
    arena::lobby::HeartbeatRequest extra;
    extra.add_connection_ids(3);
    const auto refused = n.client->heartbeat(
        std::move(extra),
        context(),
        [](auto)
        { ADD_FAILURE() << "rejected heartbeat queued a callback"; }
    );
    ASSERT_FALSE(refused);
    EXPECT_EQ(refused.error(), arena::rpc::OVERLOADED);
    ASSERT_TRUE(n.until([&] { return n.heldHeartbeats.size() == 2; })
    );
    EXPECT_EQ(n.client->stats().heartbeatRpc.physicalCalls, 2u);
    ASSERT_EQ(n.heartbeatParents.size(), 2u);
    const auto observed = Clock::now();
    for (const auto& parent : n.heartbeatParents)
        EXPECT_LE(parent.deadline, observed + 201ms);
    ASSERT_TRUE(n.until([&] { return *callbacks == 2; }));
    EXPECT_EQ(*business, 0u);
    EXPECT_EQ(n.client->stats().businessInflight, 1u);
    n.releaseHeartbeats();
    n.release();
    ASSERT_TRUE(n.until([&] { return *business == 1; }));
    EXPECT_EQ(n.batches.size(), 2u);
    EXPECT_EQ(n.received.size(), 1u);
}

TEST(
    RemoteLobbyClient,
    NewCacheAndHeartbeatBoundsRejectBeforeRpcAdmission
)
{
    Network n;
    LobbyClient::Config base;
    base.endpoint.port(n.server->port());
    base.serviceToken = std::string(32, 'g');
    base.gatewayInstance = std::string(32, 'a');
    base.maxInflight = 2;
    const std::vector<std::function<void(LobbyClient::Config&)>>
        invalid{
            [](auto& c) {
                c.businessCache = {3, 100ms};
            },
            [](auto& c) {
                c.heartbeatCache = {2, 100ms};
            },
            [](auto& c) {
                c.probeCache = {2, 100ms};
            },
            [](auto& c) {
                c.businessCache = {1, 0ms};
            },
            [](auto& c) {
                c.probeCache = {1, 1001ms};
            },
            [](auto& c) { c.heartbeatMaxInflight = 0; },
            [](auto& c) { c.heartbeatMaxInflight = 65; },
            [](auto& c) { c.heartbeatInterval = 0ms; },
            [](auto& c) { c.heartbeatInterval = 1001ms; },
            [](auto& c) { c.heartbeatTimeout = 0ms; },
            [](auto& c) { c.heartbeatTimeout = 1001ms; }};
    for (const auto& mutate : invalid)
    {
        auto config = base;
        mutate(config);
        EXPECT_THROW(
            LobbyClient(n.io.get_executor(), std::move(config)),
            std::invalid_argument
        );
    }
    EXPECT_EQ(base.heartbeatInterval, 250ms);
    EXPECT_EQ(base.heartbeatTimeout, 1000ms);
    EXPECT_EQ(base.heartbeatMaxInflight, 1u);
    EXPECT_EQ(base.businessCache.maxIdleConnections, 0u);
}
TEST(RemoteLobbyClient, InputMuxCarriesOnlyInputAndExactParentContext)
{
    const auto baseline = descriptors();
    {
        Network n(4, 600, false, {}, false, {}, 2);
        ASSERT_TRUE(n.until(
            [&] { return n.client->stats().roomInputMuxConnected; }
        ));
        std::optional<LobbyClient::ExecuteResult> ordinary, input;
        ASSERT_TRUE(n.client->execute(
            command(wire::MSG_SESSION_STATE_REQUEST, 801),
            context(),
            [&](auto reply) { ordinary.emplace(std::move(reply)); }
        ));
        ASSERT_TRUE(n.until([&] { return ordinary.has_value(); }));
        ASSERT_TRUE(*ordinary);
        auto parent = context("mux-exact-parent");
        const auto expectedDeadline = parent.deadline;
        auto request = command(wire::MSG_ROOM_INPUT_REQUEST, 802);
        auto* body = request.mutable_message()
                         ->mutable_room_input_request();
        body->set_seq(17);
        body->set_actor_incarnation(88);
        body->set_membership_epoch(9);
        body->set_dx(-1);
        body->set_dy(1);
        ASSERT_TRUE(n.client->execute(
            std::move(request),
            std::move(parent),
            [&](auto reply) { input.emplace(std::move(reply)); }
        ));
        ASSERT_TRUE(n.until([&] { return input.has_value(); }));
        ASSERT_TRUE(*input);
        ASSERT_EQ(n.received.size(), 2u);
        EXPECT_EQ(n.muxCalls, 1u);
        const auto& received = n.received.back();
        EXPECT_EQ(received.gateway_instance(), std::string(32, 'a'));
        EXPECT_EQ(received.connection_id(), 1u);
        EXPECT_EQ(received.player_id(), 42u);
        EXPECT_EQ(received.session_epoch(), 7u);
        EXPECT_EQ(received.message().request_id(), 802u);
        EXPECT_EQ(received.message().room_input_request().seq(), 17u);
        EXPECT_EQ(received.message().room_input_request().dx(), -1);
        EXPECT_EQ(n.parents.back().correlationId, "mux-exact-parent");
        EXPECT_EQ(
            n.parents.back().servicePath,
            (std::vector<std::string>{"gateway", "lobby"})
        );
        EXPECT_LE(n.parents.back().deadline, expectedDeadline + 2ms);
        EXPECT_TRUE(n.metadata.back().service_token().empty());
        const auto stats = n.client->stats();
        EXPECT_EQ(stats.roomInputMuxRequests, 1u);
        EXPECT_EQ(stats.roomInputMuxAdmitted, 1u);
        EXPECT_EQ(stats.roomInputMuxReplies, 1u);
        EXPECT_EQ(stats.roomInputMuxCompletions, 1u);
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    RemoteLobbyClient, InputMuxWindowCarvesUnaryCapacityAndCancelsOne
)
{
    Network n(3, 600, false, {}, false, {}, 1);
    ASSERT_TRUE(n.until(
        [&] { return n.client->stats().roomInputMuxConnected; }
    ));
    n.hold = true;
    std::array<std::optional<LobbyClient::ExecuteResult>, 3> replies;
    for (std::size_t index = 0; index != 2; ++index)
        ASSERT_TRUE(n.client->execute(
            command(wire::MSG_SESSION_STATE_REQUEST, 900 + index),
            context(),
            [&, index](auto reply)
            { replies[index].emplace(std::move(reply)); }
        ));
    bool rejectedCalled = false;
    const auto fullUnary = n.client->execute(
        command(wire::MSG_SESSION_STATE_REQUEST, 902),
        context(),
        [&](auto) { rejectedCalled = true; }
    );
    ASSERT_FALSE(fullUnary);
    EXPECT_EQ(fullUnary.error(), arena::rpc::OVERLOADED);
    auto accepted = n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 903),
        context(),
        [&](auto reply) { replies[2].emplace(std::move(reply)); }
    );
    ASSERT_TRUE(accepted);
    ASSERT_TRUE(n.until([&] { return n.held.size() == 3; }));
    EXPECT_EQ(n.client->stats().businessInflight, 3u);
    const auto fullMux = n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 904),
        context(),
        [&](auto) { rejectedCalled = true; }
    );
    ASSERT_FALSE(fullMux);
    EXPECT_EQ(fullMux.error(), arena::rpc::OVERLOADED);
    const auto copied = *accepted;
    copied.cancel();
    accepted->cancel();
    ASSERT_TRUE(n.until([&] { return replies[2].has_value(); }));
    ASSERT_FALSE(*replies[2]);
    EXPECT_EQ(replies[2]->error(), arena::rpc::CANCELLED);
    EXPECT_FALSE(replies[0].has_value());
    EXPECT_FALSE(replies[1].has_value());
    EXPECT_FALSE(rejectedCalled);
    n.release();
    ASSERT_TRUE(n.until(
        [&]
        { return replies[0].has_value() && replies[1].has_value(); }
    ));
    EXPECT_TRUE(*replies[0]);
    EXPECT_TRUE(*replies[1]);
    EXPECT_EQ(n.muxCalls, 1u);
    EXPECT_EQ(n.client->stats().roomInputMuxAdmitted, 1u);
    EXPECT_EQ(n.client->stats().roomInputMuxCompletions, 1u);
}

TEST(RemoteLobbyClient, DependencyReadinessRequiresConfiguredInputMux)
{
    Network n(4, 600, false, {}, false, {}, 2);
    ASSERT_TRUE(
        n.until([&] { return n.client->stats().dependencyReady; })
    );
    ASSERT_TRUE(n.muxServer);
    ASSERT_TRUE(n.client->stats().roomInputMuxConnected);

    n.muxListener->close();
    n.muxServer->stop();
    const auto previousHealthCalls = n.healthCalls;
    ASSERT_TRUE(n.until(
        [&]
        {
            const auto stats = n.client->stats();
            return n.healthCalls > previousHealthCalls &&
                   !stats.probeInflight &&
                   !stats.roomInputMuxConnected;
        }
    ));
    EXPECT_FALSE(n.client->stats().dependencyReady);

    bool completed = false;
    const auto before = n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 1000),
        context(),
        [&](auto) { completed = true; }
    );
    ASSERT_FALSE(before);
    EXPECT_EQ(before.error(), arena::rpc::UNAVAILABLE);
    EXPECT_FALSE(completed);
    EXPECT_EQ(n.muxCalls, 0u);
    EXPECT_TRUE(n.received.empty());
}

TEST(RemoteLobbyClient, InputMuxUnreadyNeverFallsBackOrReplays)
{
    Network n(4, 600, false, {}, false, {}, 2);
    bool called = false;
    const auto early = n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 1001),
        context(),
        [&](auto) { called = true; }
    );
    ASSERT_FALSE(early);
    EXPECT_EQ(early.error(), arena::rpc::UNAVAILABLE);
    ASSERT_TRUE(n.until(
        [&] { return n.client->stats().roomInputMuxConnected; }
    ));
    EXPECT_TRUE(n.received.empty());
    EXPECT_FALSE(called);
    std::optional<LobbyClient::ExecuteResult> result;
    ASSERT_TRUE(n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 1002),
        context(),
        [&](auto reply) { result.emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(n.until([&] { return result.has_value(); }));
    ASSERT_TRUE(*result);
    ASSERT_EQ(n.received.size(), 1u);
    EXPECT_EQ(n.received.front().message().request_id(), 1002u);
    EXPECT_EQ(n.muxCalls, 1u);
    EXPECT_EQ(n.client->stats().roomInputMuxRequests, 2u);
    EXPECT_EQ(n.client->stats().roomInputMuxAdmitted, 1u);
}

TEST(RemoteLobbyClient, InputMuxDeadlinePreservesOtherEntryAndDrains)
{
    Network n(4, 600, false, {}, false, {}, 2);
    ASSERT_TRUE(n.until(
        [&] { return n.client->stats().roomInputMuxConnected; }
    ));
    n.hold = true;
    std::optional<LobbyClient::ExecuteResult> expired, success;
    unsigned expiredCallbacks = 0;
    auto shortParent = context("mux-short");
    shortParent.deadline = Clock::now() + 30ms;
    ASSERT_TRUE(n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 1101),
        shortParent,
        [&](auto reply)
        {
            ++expiredCallbacks;
            expired.emplace(std::move(reply));
        }
    ));
    ASSERT_TRUE(n.client->execute(
        command(wire::MSG_ROOM_INPUT_REQUEST, 1102),
        context("mux-long"),
        [&](auto reply) { success.emplace(std::move(reply)); }
    ));
    ASSERT_TRUE(n.until([&] { return n.held.size() == 2; }));
    ASSERT_TRUE(n.until([&] { return expired.has_value(); }));
    ASSERT_FALSE(*expired);
    EXPECT_EQ(expired->error(), arena::rpc::DEADLINE_EXCEEDED);
    EXPECT_FALSE(success.has_value());
    n.release();
    ASSERT_TRUE(n.until([&] { return success.has_value(); }));
    ASSERT_TRUE(*success);
    EXPECT_EQ(expiredCallbacks, 1u);
    EXPECT_EQ(n.client->stats().roomInputMuxCompletions, 2u);
}

TEST(RemoteLobbyClient, InputMuxStopBeforeOwnerStartsHasNoHiddenWork)
{
    const auto baseline = descriptors();
    {
        Network n(4, 600, false, {}, false, {}, 2);
        n.client->stop();
        ASSERT_TRUE(n.until([&] { return n.client->stats().stopped; })
        );
        const auto stats = n.client->stats();
        EXPECT_EQ(stats.roomInputMuxAdmitted, 0u);
        EXPECT_EQ(stats.roomInputMuxActive, 0u);
        EXPECT_EQ(stats.roomInputMuxConnectorPending, 0u);
        EXPECT_TRUE(stats.roomInputMuxStopped);
        EXPECT_EQ(n.muxCalls, 0u);
    }
    EXPECT_EQ(descriptors(), baseline);
}
} // namespace
