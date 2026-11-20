#include <array>
#include <chrono>
#include <cstdint>
#include <functional>
#include <limits>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "logging/StructuredLog.h"
#include "metrics/Registry.h"
#include "rpc/Server.h"

namespace
{
using namespace std::chrono_literals;
using namespace arena::logging;
using namespace arena::internal_rpc;
using Clock = std::chrono::steady_clock;
using Tcp = boost::asio::ip::tcp;

std::string hex(std::string_view input)
{
    constexpr char digits[] = "0123456789abcdef";
    std::string result;
    for (const unsigned char c : input)
    {
        result.push_back(digits[c >> 4]);
        result.push_back(digits[c & 15]);
    }
    return result;
}

class RpcTraceTest : public ::testing::Test
{
protected:
    boost::asio::io_context io;
    std::string gatewayOutput, lobbyOutput;
    std::shared_ptr<StructuredLog> gateway, lobby;
    std::shared_ptr<arena::metrics::Registry> gatewayMetrics,
        lobbyMetrics;
    std::unique_ptr<Server> server;
    std::unique_ptr<Client> client;
    std::size_t calls{0}, waiting{0}, cancellations{0};
    Server::Completion held;
    std::optional<PlayerHash> playerHash;

    virtual bool reuseConnection() const
    {
        return false;
    }
    virtual bool metricsOnly() const
    {
        return false;
    }

    bool until(const std::function<bool()>& predicate)
    {
        const auto limit = Clock::now() + 2s;
        while (!predicate() && Clock::now() < limit)
        {
            io.restart();
            io.run_for(2ms);
        }
        return predicate();
    }
    void SetUp() override
    {
        if (metricsOnly())
        {
            gatewayMetrics = std::make_shared<
                arena::metrics::Registry>(
                arena::metrics::Service::Gateway
            );
            lobbyMetrics = std::make_shared<arena::metrics::Registry>(
                arena::metrics::Service::Lobby
            );
        }
        else
        {
            gateway = std::make_shared<StructuredLog>(
                StructuredLog::Config{Service::Gateway, 64, 1},
                [&](std::string_view bytes)
                {
                    gatewayOutput.append(bytes);
                    return WriteResult{
                        bytes.size(),
                        WriteState::Progress};
                }
            );
            lobby = std::make_shared<StructuredLog>(
                StructuredLog::Config{Service::Lobby, 64, 1},
                [&](std::string_view bytes)
                {
                    lobbyOutput.append(bytes);
                    return WriteResult{
                        bytes.size(),
                        WriteState::Progress};
                }
            );
        }
        Server::Config config;
        config.service = "lobby";
        config.callerTokens = {{"gateway", std::string(48, 's')}};
        config.diagnostics = lobby;
        config.metrics = lobbyMetrics;
        config.allowConnectionReuse = reuseConnection();
        Server::Handlers handlers;
        handlers.emplace(
            "rpc.echo",
            [&](auto input, auto, auto complete)
            {
                ++calls;
                arena::rpc::Response reply;
                reply.set_payload(input.payload());
                reply.set_request_id(99999);
                reply.set_correlation_id(
                    "TOKEN_CANARY_NOT_FRAMEWORK_METADATA"
                );
                if (input.payload() == "unknown")
                {
                    reply.set_status(arena::rpc::OUTCOME_UNKNOWN);
                    reply.set_retryable(true);
                }
                if (playerHash && input.payload() == "bound player")
                    complete(Server::Reply{reply, playerHash});
                else
                    complete(reply);
                complete(reply);
                return Server::Cancellation{};
            }
        );
        handlers.emplace(
            "rpc.wait",
            [&](auto, auto, auto complete)
            {
                ++waiting;
                held = std::move(complete);
                return Server::Cancellation(
                    [&]
                    {
                        ++cancellations;
                        auto complete = std::move(held);
                        if (complete)
                        {
                            arena::rpc::Response response;
                            response.set_status(arena::rpc::CANCELLED
                            );
                            complete(std::move(response));
                        }
                    }
                );
            }
        );
        server = std::make_unique<Server>(
            io.get_executor(),
            config,
            std::move(handlers)
        );
        client = std::make_unique<Client>(
            io.get_executor(),
            Tcp::endpoint{
                boost::asio::ip::address_v4::loopback(),
                server->port()},
            1,
            gateway,
            ClientConfig{
                std::size_t{reuseConnection() ? 1u : 0u},
                1s},
            gatewayMetrics
        );
    }
    void TearDown() override
    {
        if (client)
            client->stop();
        if (server)
            server->stop();
        EXPECT_TRUE(until(
            [&]
            {
                return (!client || client->inflight() == 0) &&
                       (!server || server->stats().stopped);
            }
        ));
        client.reset();
        server.reset();
        io.restart();
        io.poll();
    }
    arena::rpc::Request
    request(std::string correlation, std::string payload = "actual")
    {
        arena::rpc::Request result;
        result.set_method("rpc.echo");
        result.set_payload(std::move(payload));
        result.set_service_token(std::string(48, 's'));
        result.set_protocol_version(protocolVersion);
        result.set_caller_service("gateway");
        result.set_target_service("lobby");
        result.add_service_path("gateway");
        result.set_request_id(7777);
        result.set_correlation_id(std::move(correlation));
        return result;
    }
    arena::rpc::Response call(arena::rpc::Request request)
    {
        const auto result = std::make_shared<
            std::optional<arena::rpc::Response>>();
        auto accepted = client->call(
            std::move(request),
            {},
            [result](auto value)
            { result->emplace(std::move(value)); }
        );
        if (!accepted || !until([&] { return result->has_value(); }))
            throw std::runtime_error(
                "actual trace RPC did not complete"
            );
        return **result;
    }
    void witness()
    {
        gateway->drain(4096);
        lobby->drain(4096);
        EXPECT_EQ(gateway->stats().pending, 0u);
        EXPECT_EQ(lobby->stats().pending, 0u);
        EXPECT_EQ(gateway->stats().seen, gateway->stats().emitted);
        EXPECT_EQ(lobby->stats().seen, lobby->stats().emitted);
        RecordProperty("gateway_ndjson_hex", hex(gatewayOutput));
        RecordProperty("lobby_ndjson_hex", hex(lobbyOutput));
    }
};

class RpcMetricsOnlyTest : public RpcTraceTest
{
protected:
    bool metricsOnly() const override
    {
        return true;
    }
    bool reuseConnection() const override
    {
        return true;
    }
};

TEST_F(
    RpcMetricsOnlyTest,
    RealReusedTransportCountsOnceWithoutLoggerOrCorrelationRewrite
)
{
    ASSERT_FALSE(gateway);
    ASSERT_FALSE(lobby);
    for (const auto* correlation :
         {"existing-parent-one", "existing-parent-two"})
    {
        const auto response = call(request(correlation));
        EXPECT_EQ(response.status(), arena::rpc::OK);
        EXPECT_EQ(response.correlation_id(), correlation);
        EXPECT_EQ(response.payload(), "actual");
    }
    EXPECT_EQ(calls, 2U);
    ASSERT_TRUE(until([&] { return server->stats().active == 0; }));
    EXPECT_EQ(client->stats().opened, 1U);
    EXPECT_EQ(client->stats().reused, 1U);
    const auto gatewayText = gatewayMetrics->expose();
    const auto lobbyText = lobbyMetrics->expose();
    EXPECT_NE(
        gatewayText.find("arena_rpc_client_duration_seconds_count{"
                         "service=\"gateway\"} 2\n"),
        std::string::npos
    );
    EXPECT_NE(
        gatewayText.find("arena_rpc_client_results_total{service="
                         "\"gateway\",status=\"0\"} 2\n"),
        std::string::npos
    );
    EXPECT_NE(
        lobbyText.find("arena_rpc_server_duration_seconds_count{"
                       "service=\"lobby\"} 2\n"),
        std::string::npos
    );
    EXPECT_NE(
        lobbyText.find("arena_rpc_server_results_total{service="
                       "\"lobby\",status=\"0\"} 2\n"),
        std::string::npos
    );
    EXPECT_EQ(
        gatewayText.find("arena_rpc_client_duration_seconds_sum{"
                         "service=\"gateway\"} 0.000000000\n"),
        std::string::npos
    );
    EXPECT_EQ(
        lobbyText.find("arena_rpc_server_duration_seconds_sum{"
                       "service=\"lobby\"} 0.000000000\n"),
        std::string::npos
    );
    EXPECT_EQ(gatewayText.find("existing-parent"), std::string::npos);
    EXPECT_EQ(lobbyText.find("TOKEN_CANARY"), std::string::npos);
    EXPECT_EQ(gatewayMetrics->expose(), gatewayText);
    EXPECT_EQ(lobbyMetrics->expose(), lobbyText);
    ::testing::Test::RecordProperty(
        "metrics_only_gateway_hex",
        hex(gatewayText)
    );
    ::testing::Test::RecordProperty(
        "metrics_only_lobby_hex",
        hex(lobbyText)
    );
}

class ReusableRpcTraceTest : public RpcTraceTest
{
protected:
    bool reuseConnection() const override
    {
        return true;
    }
};
} // namespace

TEST(
    RpcTraceSourceTest,
    StrictReaderRejectsMalformedRootsAndPreservesCanonicalBounds
)
{
    const auto max = std::numeric_limits<std::uint64_t>::max();
    for (const auto fields : std::array{
             std::array<std::uint64_t, 3>{1, 0, 1},
             std::array<std::uint64_t, 3>{0, 1, 42},
             std::array<std::uint64_t, 3>{max, max, max}})
    {
        const auto trace = makeTraceId(
            fields[0],
            fields[1],
            fields[2]
        );
        ASSERT_TRUE(trace);
        const auto parsed = readTraceId(trace->view());
        ASSERT_TRUE(parsed);
        EXPECT_EQ(parsed->view(), trace->view());
        EXPECT_EQ(parsed->requestId(), fields[2]);
    }
    const auto good = makeTraceId(1, 2, 3).value();
    for (const auto& value : std::vector<std::string>{
             "",
             "legacy-root",
             std::string(good.view()) + "x",
             std::string(good.view().substr(0, 55)),
             "TRACE-0000000000000001-0000000000000002-"
             "0000000000000003",
             "trace-0000000000000000-0000000000000000-"
             "0000000000000001",
             "trace-0000000000000001-0000000000000002-"
             "0000000000000000"})
        EXPECT_FALSE(readTraceId(value));
}

TEST(
    RpcTraceSourceTest,
    IndependentRootsDistinguishFreshOriginsFromLostParents
)
{
    TraceSource source(9, 10);
    auto first = source.select("", false);
    ASSERT_TRUE(first);
    EXPECT_EQ(first->requestId(), 1u);
    EXPECT_EQ(source.discontinuities(), 0u);
    const auto inherited = makeTraceId(3, 4, 10000).value();
    EXPECT_EQ(
        source.select(inherited.view())->view(),
        inherited.view()
    );
    EXPECT_EQ(source.discontinuities(), 0u);
    auto broken = source.select("legacy-parent");
    ASSERT_TRUE(broken);
    EXPECT_EQ(broken->requestId(), 2u);
    EXPECT_EQ(source.discontinuities(), 1u);
    auto missing = source.select("");
    ASSERT_TRUE(missing);
    EXPECT_EQ(missing->requestId(), 3u);
    EXPECT_EQ(source.discontinuities(), 2u);
    EXPECT_EQ(source.exhaustions(), 0u);
    EXPECT_EQ(&processTraceSource(), &processTraceSource());
}

TEST_F(
    RpcTraceTest,
    ActualReplyKeepsRootSeparateFromHopAndOmitsPayloadSecrets
)
{
    const auto trace = makeTraceId(31, 41, 4242).value();
    const std::string
        secret = "TOKEN_CANARY postgresql://secret raw_player_12345";
    const auto response = call(
        request(std::string(trace.view()), secret)
    );
    EXPECT_EQ(response.status(), arena::rpc::OK);
    EXPECT_EQ(response.payload(), secret);
    EXPECT_EQ(response.correlation_id(), trace.view());
    EXPECT_EQ(response.request_id(), 1u);
    EXPECT_EQ(calls, 1u);
    witness();
    for (const auto& output : {gatewayOutput, lobbyOutput})
    {
        EXPECT_NE(
            output.find("\"request_id\":4242"),
            std::string::npos
        );
        EXPECT_NE(
            output.find("\"rpc_request_id\":1"),
            std::string::npos
        );
        EXPECT_EQ(output.find("TOKEN_CANARY"), std::string::npos);
        EXPECT_EQ(output.find("postgresql"), std::string::npos);
        EXPECT_EQ(output.find("raw_player"), std::string::npos);
    }
    EXPECT_EQ(gateway->stats().recordsWritten, 1u);
    EXPECT_EQ(lobby->stats().recordsWritten, 1u);
}

TEST_F(ReusableRpcTraceTest, PlayerPseudonymIsLocalAndPerRequest)
{
    std::array<unsigned char, 32> key{};
    key.fill(0x47);
    PlayerHasher hasher(key);
    const auto expected = hasher.hash(42);
    ASSERT_TRUE(expected);
    playerHash = *expected;
    const auto identified = call(request(
        std::string(makeTraceId(46, 56, 1201)->view()),
        "bound player"
    ));
    EXPECT_EQ(identified.status(), arena::rpc::OK);
    EXPECT_TRUE(identified.keep_alive());
    EXPECT_EQ(identified.payload(), "bound player");
    EXPECT_EQ(
        identified.SerializeAsString().find(expected->view()),
        std::string::npos
    );
    const auto anonymous = call(request(
        std::string(makeTraceId(46, 56, 1202)->view()),
        "other request"
    ));
    EXPECT_EQ(anonymous.status(), arena::rpc::OK);
    EXPECT_TRUE(anonymous.keep_alive());
    EXPECT_EQ(anonymous.payload(), "other request");
    EXPECT_EQ(client->stats().reused, 1u);
    witness();
    ASSERT_EQ(lobby->stats().recordsWritten, 2u);
    const auto firstEnd = lobbyOutput.find('\n');
    ASSERT_NE(firstEnd, std::string::npos);
    EXPECT_NE(
        lobbyOutput.substr(0, firstEnd).find(expected->view()),
        std::string::npos
    );
    EXPECT_EQ(
        lobbyOutput.substr(firstEnd + 1).find(expected->view()),
        std::string::npos
    );
    EXPECT_NE(
        lobbyOutput.substr(firstEnd + 1).find("\"player_hash\":null"),
        std::string::npos
    );
    EXPECT_EQ(
        gatewayOutput.find(expected->view()),
        std::string::npos
    );
}

TEST_F(
    RpcTraceTest,
    OutcomeUnknownAndSynchronousRejectKeepOriginalCallbackContract
)
{
    const auto trace = makeTraceId(32, 42, 4343).value();
    const auto response = call(
        request(std::string(trace.view()), "unknown")
    );
    EXPECT_EQ(response.status(), arena::rpc::OUTCOME_UNKNOWN);
    EXPECT_FALSE(response.retryable());
    EXPECT_EQ(calls, 1u);
    bool callback = false;
    auto invalid = request(
        std::string(makeTraceId(32, 42, 4344)->view())
    );
    invalid.set_method("INVALID_METHOD");
    const auto rejected = client->call(
        std::move(invalid),
        {},
        [&](auto) { callback = true; }
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), arena::rpc::INVALID_ARGUMENT);
    io.restart();
    io.poll();
    EXPECT_FALSE(callback);
    EXPECT_EQ(calls, 1u);
    witness();
    EXPECT_EQ(
        gateway->stats().codes[arena::rpc::OUTCOME_UNKNOWN].emitted,
        1u
    );
    EXPECT_EQ(
        gateway->stats().codes[arena::rpc::INVALID_ARGUMENT].emitted,
        1u
    );
    EXPECT_EQ(
        lobby->stats().codes[arena::rpc::OUTCOME_UNKNOWN].emitted,
        1u
    );
}

TEST_F(
    RpcTraceTest,
    LegacyCorrelationRemainsUnchangedButHasTwoExplicitLocalRoots
)
{
    const auto before = processTraceSource().discontinuities();
    const auto response = call(request("legacy_CANARY_correlation"));
    EXPECT_EQ(response.correlation_id(), "legacy_CANARY_correlation");
    EXPECT_EQ(processTraceSource().discontinuities(), before + 2);
    const auto fresh = call(request(""));
    EXPECT_TRUE(readTraceId(fresh.correlation_id()));
    EXPECT_EQ(fresh.status(), arena::rpc::OK);
    EXPECT_EQ(processTraceSource().discontinuities(), before + 2);
    witness();
    EXPECT_NE(gatewayOutput, lobbyOutput);
    EXPECT_EQ(gatewayOutput.find("legacy_CANARY"), std::string::npos);
    EXPECT_EQ(lobbyOutput.find("legacy_CANARY"), std::string::npos);
    EXPECT_EQ(gateway->stats().recordsWritten, 2u);
    EXPECT_EQ(lobby->stats().recordsWritten, 2u);
}

TEST_F(
    RpcTraceTest,
    AcceptedTimeoutAndCancellationEachFinishOnceAndReleasePhysicalJobs
)
{
    for (const bool cancel : {false, true})
    {
        const auto root = cancel ? 4545 : 4444;
        auto input = request(
            std::string(makeTraceId(33, 43, root)->view())
        );
        input.set_method("rpc.wait");
        const auto result = std::make_shared<
            std::optional<arena::rpc::Response>>();
        const auto callbacks = std::make_shared<unsigned>(0);
        Options options;
        options.timeout = cancel ? 1000ms : 100ms;
        const auto before = waiting;
        auto admitted = client->call(
            std::move(input),
            options,
            [result, callbacks](auto response)
            {
                ++*callbacks;
                result->emplace(std::move(response));
            }
        );
        ASSERT_TRUE(admitted);
        ASSERT_TRUE(until([&] { return waiting == before + 1; }));
        EXPECT_EQ(server->stats().active, 1u);
        EXPECT_FALSE(result->has_value());
        if (cancel)
            admitted->cancel();
        ASSERT_TRUE(until([&] { return result->has_value(); }));
        EXPECT_EQ(
            (**result).status(),
            cancel ? arena::rpc::CANCELLED
                   : arena::rpc::DEADLINE_EXCEEDED
        );
        EXPECT_EQ(*callbacks, 1u);
        EXPECT_FALSE((**result).retryable());
        ASSERT_TRUE(until(
            [&]
            {
                return client->inflight() == 0 &&
                       server->stats().active == 0 &&
                       server->stats().peers == 0;
            }
        ));
        EXPECT_EQ(*callbacks, 1u);
    }
    EXPECT_EQ(waiting, 2u);
    EXPECT_EQ(cancellations, 2u);
    witness();
    EXPECT_EQ(
        gateway->stats().codes[arena::rpc::DEADLINE_EXCEEDED].emitted,
        1u
    );
    EXPECT_EQ(
        gateway->stats().codes[arena::rpc::CANCELLED].emitted,
        1u
    );
    EXPECT_EQ(
        lobby->stats().codes[arena::rpc::DEADLINE_EXCEEDED].emitted +
            lobby->stats().codes[arena::rpc::CANCELLED].emitted,
        2u
    );
    EXPECT_EQ(gateway->stats().recordsWritten, 2u);
    EXPECT_EQ(lobby->stats().recordsWritten, 2u);
}
