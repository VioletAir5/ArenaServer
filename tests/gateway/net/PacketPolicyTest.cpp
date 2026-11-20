#include <limits>
#include <map>
#include <string>

#include "net/FrameProtocol.h"
#include "net/PacketEcho.h"
#include "net/PacketRatePolicy.h"
#include "net/PacketTypePolicy.h"

#include "../../../services/gateway/app/StartupLimits.h"
#include "ProtocolTestHarness.h"

namespace
{
using namespace service::gateway;
namespace protocol = service::protocol;
using PacketPolicyTest = test::ProtocolTest;

TEST_F(PacketPolicyTest, BucketBurstRefillCapacityAndBackwardClock)
{
    PacketRatePolicy::Clock::time_point now{};
    PacketRatePolicy
        bucket(2, 2, PacketDecision::Drop, [&] { return now; });
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Drop
    );
    now += std::chrono::milliseconds(250);
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Drop
    );
    now += std::chrono::milliseconds(250);
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    now += std::chrono::seconds(100);
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Drop
    );
    now -= std::chrono::seconds(1);
    EXPECT_EQ(
        bucket.inspect(*context, {1, {}}),
        PacketDecision::Drop
    );
}

TEST_F(PacketPolicyTest, BucketsAreIndependentPerProtocol)
{
    const auto now = []
    { return PacketRatePolicy::Clock::time_point{}; };
    PacketRatePolicy first(1, 0.1, PacketDecision::Close, now);
    PacketRatePolicy second(1, 0.1, PacketDecision::Close, now);
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    EXPECT_EQ(
        second.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
}

TEST_F(
    PacketPolicyTest, PacketTypeAllowlistDeniesUnknownAndEmptyLists
)
{
    PacketTypePolicy selected({1, 1, 7});
    PacketTypePolicy empty({});
    EXPECT_EQ(
        selected.inspect(*context, {7, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        selected.inspect(*context, {2, {}}),
        PacketDecision::Close
    );
    EXPECT_EQ(
        empty.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
}

TEST_F(PacketPolicyTest, OnlyCompleteFramesConsumeTokens)
{
    PacketPolicyChain policies;
    policies.add<PacketRatePolicy>(
        2,
        0.1,
        PacketDecision::Close,
        [] { return PacketRatePolicy::Clock::time_point{}; }
    );
    start(makePacketEchoHandler(1024, counters, std::move(policies)));
    const auto bytes = frame("partial");
    for (std::size_t i = 0; i + 1 < bytes.size(); ++i)
    {
        receive(std::string_view(bytes.data() + i, 1));
        EXPECT_TRUE(transport->output.empty());
        EXPECT_TRUE(host->connected());
    }
    receive(std::string_view(bytes.data() + bytes.size() - 1, 1));
    EXPECT_EQ(transport->output.size(), bytes.size());
    receive(bytes);
    EXPECT_EQ(transport->output.size(), bytes.size() * 2);
    receive(bytes);
    EXPECT_FALSE(host->connected());
    EXPECT_EQ(transport->output.size(), bytes.size() * 2);
}

TEST_F(PacketPolicyTest, DroppedFrameDoesNotPreventNextCoalescedFrame)
{
    struct Filter final : PacketPolicy
    {
        PacketDecision
        inspect(const ConnectionContext&, PacketView view) override
        {
            const auto value = std::string_view(
                reinterpret_cast<const char*>(view.payload.data()),
                view.payload.size()
            );
            return value == "drop" ? PacketDecision::Drop
                                   : PacketDecision::Continue;
        }
    };
    PacketPolicyChain policies;
    policies.add<Filter>();
    start(makePacketEchoHandler(1024, counters, std::move(policies)));
    receive(frame("drop") + frame("keep"));
    const auto expected = protocol::PacketCodec::encode(
        2,
        7,
        std::as_bytes(std::span("keep", 4))
    );
    EXPECT_EQ(
        transport->output,
        std::string(expected->peek(), expected->readableBytes())
    );
    EXPECT_TRUE(host->connected());
}

TEST_F(PacketPolicyTest, PolicyExceptionsFailClosedBeforeFrameHandler)
{
    struct Throwing final : PacketPolicy
    {
        PacketDecision
        inspect(const ConnectionContext&, PacketView) override
        {
            throw std::runtime_error("policy failure");
        }
    };
    PacketPolicyChain policies;
    policies.add<Throwing>();
    int calls = 0;
    start(makeFrameProtocolHandler(
        [&](FrameContext&)
        {
            ++calls;
            return FrameResult::Handled;
        },
        1024,
        counters,
        std::move(policies)
    ));
    receive(frame("a"));
    EXPECT_EQ(calls, 0);
    EXPECT_FALSE(host->connected());
    EXPECT_EQ(counters->count(RejectionReason::CallbackFailure), 1);
}

TEST(
    PacketRatePolicyConfigurationTest,
    RejectsNonfiniteAndNonlimitingConfiguration
)
{
    EXPECT_THROW(PacketRatePolicy(0.5, 1), std::invalid_argument);
    EXPECT_THROW(PacketRatePolicy(1, 0), std::invalid_argument);
    EXPECT_THROW(
        PacketRatePolicy(std::numeric_limits<double>::infinity(), 1),
        std::invalid_argument
    );
    EXPECT_THROW(
        PacketRatePolicy(1, std::numeric_limits<double>::quiet_NaN()),
        std::invalid_argument
    );
    EXPECT_THROW(
        PacketRatePolicy(1, 1, PacketDecision::Continue),
        std::invalid_argument
    );
    EXPECT_THROW(
        PacketRatePolicy(1, 1, PacketDecision::Close, {}),
        std::invalid_argument
    );
}

TEST_F(
    PacketPolicyTest,
    StartupPolicyUsesFrozenBudgetAndIndependentBuckets
)
{
    std::map<std::string, std::string> values{
        {"ARENA_PACKET_RATE_CAPACITY", "3"},
        {"ARENA_PACKET_RATE_PER_SECOND", "4"}};
    const auto lookup = [&](const char* name) -> const char*
    {
        const auto found = values.find(name);
        return found == values.end() ? nullptr
                                     : found->second.c_str();
    };
    auto limits = app::packetRateLimits(lookup);
    PacketRatePolicy::Clock::time_point now{};
    const auto factory = app::handshakePacketPolicies(
        limits,
        [&] { return now; }
    );
    values["ARENA_PACKET_RATE_CAPACITY"] = "999";
    limits.capacity = 999;
    PacketPolicyChain first, second;
    factory(first, *context);
    factory(second, *context);
    for (unsigned index = 0; index < 3; ++index)
        EXPECT_EQ(
            first.inspect(*context, {1, {}}),
            PacketDecision::Continue
        );
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    now += std::chrono::milliseconds(125);
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    now += std::chrono::milliseconds(125);
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    for (unsigned index = 0; index < 3; ++index)
        EXPECT_EQ(
            second.inspect(*context, {1, {}}),
            PacketDecision::Continue
        );
    EXPECT_EQ(
        second.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    now += std::chrono::seconds(10);
    for (unsigned index = 0; index < 3; ++index)
        EXPECT_EQ(
            first.inspect(*context, {1, {}}),
            PacketDecision::Continue
        );
    EXPECT_EQ(
        first.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
}

TEST_F(PacketPolicyTest, DefaultStartupPolicyRetainsBurstAndRefill)
{
    const auto limits = app::packetRateLimits(
        [](const char*) -> const char* { return nullptr; }
    );
    PacketRatePolicy::Clock::time_point now{};
    PacketPolicyChain policies;
    app::handshakePacketPolicies(limits, [&] { return now; })(
        policies,
        *context
    );
    for (unsigned index = 0; index < 200; ++index)
        ASSERT_EQ(
            policies.inspect(*context, {1, {}}),
            PacketDecision::Continue
        );
    EXPECT_EQ(
        policies.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    now += std::chrono::milliseconds(5);
    EXPECT_EQ(
        policies.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
    now += std::chrono::milliseconds(5);
    EXPECT_EQ(
        policies.inspect(*context, {1, {}}),
        PacketDecision::Continue
    );
}

TEST_F(PacketPolicyTest, MaximumStartupPolicyStillHasAFiniteBurst)
{
    const auto limits = app::packetRateLimits([](const char*)
                                              { return "1000000"; });
    PacketPolicyChain policies;
    app::handshakePacketPolicies(
        limits,
        [] { return PacketRatePolicy::Clock::time_point{}; }
    )(policies, *context);
    for (unsigned index = 0; index < 1000000; ++index)
        ASSERT_EQ(
            policies.inspect(*context, {1, {}}),
            PacketDecision::Continue
        );
    EXPECT_EQ(
        policies.inspect(*context, {1, {}}),
        PacketDecision::Close
    );
}

TEST(
    PacketRatePolicyConfigurationTest,
    StartupRejectsInvalidOrUnboundedValues
)
{
    for (const auto name :
         {"ARENA_PACKET_RATE_CAPACITY",
          "ARENA_PACKET_RATE_PER_SECOND"})
        for (const auto value :
             {"",
              "0",
              "-1",
              "+1",
              "1.5",
              "1e6",
              "nan",
              "NaN",
              "inf",
              "Infinity",
              " 2",
              "2 ",
              "1000001",
              "18446744073709551616"})
        {
            SCOPED_TRACE(std::string(name) + "=" + value);
            EXPECT_THROW(
                app::packetRateLimits(
                    [&](const char* key) -> const char* {
                        return std::string_view(key) == name
                                   ? value
                                   : nullptr;
                    }
                ),
                std::invalid_argument
            );
        }
}

TEST(PacketPolicyChainTest, SealedChainRejectsReconfiguration)
{
    PacketPolicyChain chain;
    chain.seal();
    EXPECT_THROW(
        chain.add<PacketTypePolicy>(std::vector<std::uint16_t>{1}),
        std::logic_error
    );
}

TEST(
    GatewayRpcStartupTest,
    DefaultsOptOutAndNewBusinessLimitOverridesLegacy
)
{
    std::map<std::string, std::string> values;
    const auto lookup = [&](const char* name) -> const char*
    {
        const auto it = values.find(name);
        return it == values.end() ? nullptr : it->second.c_str();
    };
    const auto defaults = app::lobbyRpcLimits(lookup);
    EXPECT_EQ(defaults.maxInflight, 64u);
    EXPECT_EQ(
        defaults.businessIdle + defaults.heartbeatIdle +
            defaults.probeIdle,
        0u
    );
    EXPECT_EQ(defaults.idleTimeoutMs, 100u);
    EXPECT_EQ(defaults.heartbeatMaxInflight, 1u);
    EXPECT_EQ(defaults.heartbeatIntervalMs, 250u);
    EXPECT_EQ(defaults.heartbeatTimeoutMs, 1000u);
    values["ARENA_LOBBY_MAX_INFLIGHT"] = "17";
    EXPECT_EQ(app::lobbyRpcLimits(lookup).maxInflight, 17u);
    values["ARENA_GATEWAY_LOBBY_MAX_INFLIGHT"] = "0016";
    values["ARENA_LOBBY_MAX_INFLIGHT"] = "ignored-invalid";
    EXPECT_EQ(app::lobbyRpcLimits(lookup).maxInflight, 16u);
    values["ARENA_LOBBY_RPC_IDLE_CONNECTIONS"] = "16";
    values["ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT"] = "64";
    values["ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS"] = "64";
    values["ARENA_LOBBY_PROBE_IDLE_CONNECTIONS"] = "1";
    values["ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS"] = "1000";
    const auto configured = app::lobbyRpcLimits(lookup);
    EXPECT_EQ(configured.businessIdle, 16u);
    EXPECT_EQ(configured.heartbeatIdle, 64u);
    EXPECT_EQ(configured.probeIdle, 1u);
    EXPECT_EQ(configured.idleTimeoutMs, 1000u);
}

TEST(
    GatewayRpcStartupTest,
    RejectsBadGrammarRangesAndRelativeBoundsByNameOnly
)
{
    const std::map<std::string, std::size_t> maxima{
        {"ARENA_GATEWAY_LOBBY_MAX_INFLIGHT", 1024},
        {"ARENA_LOBBY_RPC_IDLE_CONNECTIONS", 1024},
        {"ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS", 64},
        {"ARENA_LOBBY_PROBE_IDLE_CONNECTIONS", 1},
        {"ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS", 1000},
        {"ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT", 64},
        {"ARENA_LOBBY_HEARTBEAT_INTERVAL_MS", 1000},
        {"ARENA_LOBBY_HEARTBEAT_TIMEOUT_MS", 1000}};
    for (const auto& [name, maximum] : maxima)
        for (const std::string bad :
             {std::string{},
              std::string("-1"),
              std::string("+1"),
              std::string("1.5"),
              std::string(" 1"),
              std::string("1 "),
              std::string("private-sentinel"),
              std::string("18446744073709551616"),
              std::to_string(maximum + 1)})
        {
            try
            {
                (void)app::lobbyRpcLimits(
                    [&](const char* key) -> const char*
                    { return key == name ? bad.c_str() : nullptr; }
                );
                ADD_FAILURE() << name;
            }
            catch (const std::invalid_argument& error)
            {
                EXPECT_NE(
                    std::string(error.what()).find(name),
                    std::string::npos
                );
                EXPECT_EQ(
                    std::string(error.what())
                        .find("private-sentinel"),
                    std::string::npos
                );
            }
        }
    for (const auto name :
         {"ARENA_GATEWAY_LOBBY_MAX_INFLIGHT",
          "ARENA_LOBBY_RPC_IDLE_TIMEOUT_MS",
          "ARENA_LOBBY_HEARTBEAT_MAX_INFLIGHT",
          "ARENA_LOBBY_HEARTBEAT_INTERVAL_MS",
          "ARENA_LOBBY_HEARTBEAT_TIMEOUT_MS"})
        EXPECT_THROW(
            app::lobbyRpcLimits(
                [&](const char* key) -> const char* {
                    return std::string_view(key) == name ? "0"
                                                         : nullptr;
                }
            ),
            std::invalid_argument
        );
    for (const auto name :
         {"ARENA_LOBBY_RPC_IDLE_CONNECTIONS",
          "ARENA_LOBBY_HEARTBEAT_IDLE_CONNECTIONS"})
        EXPECT_THROW(
            app::lobbyRpcLimits(
                [&](const char* key) -> const char* {
                    return std::string_view(key) == name ? "65"
                                                         : nullptr;
                }
            ),
            std::invalid_argument
        );
}
TEST_F(
    PacketPolicyTest,
    InputMuxStartupIsExplicitAndCarvesBusinessCapacity
)
{
    std::map<std::string, std::string> values;
    const auto lookup = [&](const char* name) -> const char*
    {
        const auto found = values.find(name);
        return found == values.end() ? nullptr
                                     : found->second.c_str();
    };
    const auto disabled = app::lobbyRpcLimits(lookup);
    EXPECT_EQ(disabled.inputMuxPort, 0u);
    EXPECT_EQ(disabled.inputMuxWindow, 16u);
    values["ARENA_LOBBY_INPUT_MUX_WINDOW"] = "1";
    EXPECT_THROW(app::lobbyRpcLimits(lookup), std::invalid_argument);
    values["ARENA_LOBBY_INPUT_MUX_PORT"] = "17012";
    values.erase("ARENA_LOBBY_INPUT_MUX_WINDOW");
    auto enabled = app::lobbyRpcLimits(lookup);
    EXPECT_EQ(enabled.inputMuxPort, 17012u);
    EXPECT_EQ(enabled.inputMuxWindow, 16u);
    for (const auto* bad : {"", "0", "-1", "+1", "65536", " 1"})
    {
        values["ARENA_LOBBY_INPUT_MUX_PORT"] = bad;
        EXPECT_THROW(
            app::lobbyRpcLimits(lookup),
            std::invalid_argument
        );
    }
    values["ARENA_LOBBY_INPUT_MUX_PORT"] = "17012";
    for (const auto* bad : {"", "0", "-1", "+1", "1025", " 1"})
    {
        values["ARENA_LOBBY_INPUT_MUX_WINDOW"] = bad;
        EXPECT_THROW(
            app::lobbyRpcLimits(lookup),
            std::invalid_argument
        );
    }
    values["ARENA_LOBBY_INPUT_MUX_WINDOW"] = "63";
    values["ARENA_LOBBY_RPC_IDLE_CONNECTIONS"] = "1";
    EXPECT_NO_THROW(app::lobbyRpcLimits(lookup));
    values["ARENA_LOBBY_RPC_IDLE_CONNECTIONS"] = "2";
    EXPECT_THROW(app::lobbyRpcLimits(lookup), std::invalid_argument);
    values["ARENA_LOBBY_RPC_IDLE_CONNECTIONS"] = "0";
    values["ARENA_LOBBY_INPUT_MUX_WINDOW"] = "64";
    EXPECT_THROW(app::lobbyRpcLimits(lookup), std::invalid_argument);
    values["ARENA_GATEWAY_LOBBY_MAX_INFLIGHT"] = "1000";
    values["ARENA_LOBBY_INPUT_MUX_WINDOW"] = "256";
    enabled = app::lobbyRpcLimits(lookup);
    EXPECT_EQ(enabled.inputMuxWindow, 256u);

    values["ARENA_LOBBY_INPUT_MUX_WINDOW"] = "768";
    values["ARENA_LOBBY_INPUT_MUX_RESULT_WINDOW"] = "64";
    values["ARENA_LOBBY_RPC_IDLE_CONNECTIONS"] = "232";
    enabled = app::lobbyRpcLimits(lookup);
    EXPECT_EQ(enabled.inputMuxWindow, 768u);
    EXPECT_EQ(enabled.inputMuxResultWindow, 64u);
    EXPECT_EQ(enabled.maxInflight - enabled.inputMuxWindow, 232u);
    values["ARENA_LOBBY_RPC_IDLE_CONNECTIONS"] = "233";
    EXPECT_THROW(app::lobbyRpcLimits(lookup), std::invalid_argument);
}
} // namespace
