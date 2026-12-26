#include "../../services/lobby/src/RoomCapacityPlan.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <limits>
#include <optional>
#include <span>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "lobby/RoomClient.h"

namespace
{
using Plan = service::lobby::detail::CapacityPlan;
using Client = service::lobby::RoomClient;
using Profile = Client::WorkerProfile;

Profile profile(std::string node, std::size_t inflight)
{
    Profile value;
    value.nodeId = std::move(node);
    value.maxInflight = inflight;
    return value;
}
Client::Config clientConfig()
{
    Client::Config value;
    value.token = std::string(48, 'r');
    value.nodes = {
        {"room-a", {boost::asio::ip::address_v4::loopback(), 1}},
        {"room-b", {boost::asio::ip::address_v4::loopback(), 2}}};
    value.workerProfiles = {
        profile("room-a", 32),
        profile("room-b", 8)};
    return value;
}
} // namespace

TEST(RoomCapacityPlan, CheckedArithmeticNeverPublishesWrappedCounts)
{
    const auto max = std::numeric_limits<std::size_t>::max();
    struct Case
    {
        std::size_t left, right;
        std::optional<std::size_t> sum, product;
    };
    const std::array cases{
        Case{0, 0, 0, 0},
        Case{0, max, max, 0},
        Case{max, 0, max, 0},
        Case{max, 1, {}, max},
        Case{max, max, {}, {}},
        Case{max / 2, 2, max / 2 + 2, max - 1},
        Case{max / 2 + 1, 2, max / 2 + 3, {}},
        Case{max / 2, max / 2, max - 1, {}},
        Case{max / 2 + 1, max / 2 + 1, {}, {}}};
    for (const auto& test : cases)
    {
        EXPECT_EQ(Plan::add(test.left, test.right), test.sum);
        EXPECT_EQ(
            Plan::multiply(test.left, test.right),
            test.product
        );
    }
}

TEST(
    RoomCapacityPlan,
    HeterogeneousProfilesDeriveJointCountsWithoutCallingThemCpuSlots
)
{
    const std::vector profiles{
        profile("room-a", 32),
        profile("room-b", 8)};
    const auto plan = Plan::derive(profiles, 128, 512 * 1024 * 1024);
    ASSERT_TRUE(plan);
    EXPECT_EQ(plan->inflight, 40u);
    EXPECT_EQ(plan->data, 80u);
    EXPECT_EQ(plan->control, 40u);
    EXPECT_EQ(plan->admin, 40u);
    EXPECT_EQ(plan->transports, 40u);
    EXPECT_EQ(plan->batch, 40u);
    EXPECT_EQ(plan->dataBytes, 512u * 1024 * 1024);
    const auto smallCommands = Plan::derive(profiles, 3, 1);
    ASSERT_TRUE(smallCommands);
    EXPECT_EQ(smallCommands->batch, 1u);
    EXPECT_EQ(smallCommands->inflight, 40u);
    const auto oneCommand = Plan::derive(profiles, 1, 1);
    ASSERT_TRUE(oneCommand);
    EXPECT_EQ(oneCommand->batch, 1u);
    EXPECT_EQ(profiles[0].maxInflight, 32u);
    EXPECT_EQ(profiles[1].maxInflight, 8u);
    EXPECT_EQ(profiles[0].computeThreads, 4u);
    EXPECT_EQ(profiles[1].computeThreads, 4u);
}

TEST(
    RoomCapacityPlan,
    ConfigurationExtremesStayFiniteAndRefuseOversizedDeployment
)
{
    auto minimum = profile("room-min", 1);
    minimum.computeThreads = 2;
    minimum.maxPendingBytes = minimum.maxPendingOperations =
        minimum.maxRoomJobs = minimum.maxRoomPendingBytes =
            minimum.maxRoomPendingOperations = minimum
                                                   .messageBudget = 1;
    const std::array minimumProfiles{minimum};
    const auto tiny = Plan::derive(minimumProfiles, 1, 1);
    ASSERT_TRUE(tiny);
    EXPECT_EQ(tiny->inflight, 1u);
    EXPECT_EQ(tiny->data, 2u);
    EXPECT_EQ(tiny->control, 1u);
    EXPECT_EQ(tiny->transports, 1u);
    EXPECT_EQ(tiny->batch, 1u);
    auto maximum = profile("room-max", 256);
    maximum.computeThreads = 32;
    maximum.maxPendingBytes = maximum.maxRoomPendingBytes = 16 *
                                                            1024 *
                                                            1024;
    maximum
        .maxPendingOperations = maximum
                                    .maxRoomPendingOperations = 65536;
    maximum.maxRoomJobs = 256;
    maximum.messageBudget = 257;
    std::vector<Profile> deployment;
    for (unsigned i = 0; i < 16; ++i)
    {
        maximum.nodeId = "room-" + std::to_string(i);
        deployment.push_back(maximum);
    }
    const auto large = Plan::derive(
        deployment,
        65536,
        1024u * 1024 * 1024
    );
    ASSERT_TRUE(large);
    EXPECT_EQ(large->inflight, 4096u);
    EXPECT_EQ(large->data, 8192u);
    EXPECT_EQ(large->control, 4096u);
    EXPECT_EQ(large->admin, 4096u);
    EXPECT_EQ(large->transports, 4096u);
    EXPECT_EQ(large->batch, 4096u);
    maximum.nodeId = "room-16";
    deployment.push_back(maximum);
    EXPECT_FALSE(Plan::derive(deployment, 65536, 1024u * 1024 * 1024)
    );
    deployment.clear();
    for (unsigned i = 0; i < 128; ++i)
        deployment.push_back(profile("room-" + std::to_string(i), 1));
    EXPECT_TRUE(Plan::derive(deployment, 128, 1));
    deployment.push_back(profile("room-128", 1));
    EXPECT_FALSE(Plan::derive(deployment, 128, 1));
}

TEST(
    RoomCapacityPlan,
    EveryInvalidProfileAndAggregateBudgetIsRejectedBeforeUse
)
{
    const auto base = profile("room-a", 32);
    std::vector<Profile> invalid;
    for (const auto member :
         {&Profile::maxInflight,
          &Profile::maxPendingBytes,
          &Profile::maxPendingOperations,
          &Profile::maxRoomJobs,
          &Profile::maxRoomPendingBytes,
          &Profile::maxRoomPendingOperations,
          &Profile::messageBudget})
    {
        auto value = base;
        value.*member = 0;
        invalid.push_back(value);
    }
    for (const auto& [member, value] :
         std::vector<std::pair<std::size_t Profile::*, std::size_t>>{
             {&Profile::maxInflight, 257},
             {&Profile::computeThreads, 1},
             {&Profile::computeThreads, 33},
             {&Profile::maxPendingBytes, 16 * 1024 * 1024 + 1},
             {&Profile::maxRoomPendingBytes, 16 * 1024 * 1024 + 1},
             {&Profile::maxPendingOperations, 65537},
             {&Profile::maxRoomPendingOperations, 65537},
             {&Profile::maxRoomJobs, 257},
             {&Profile::messageBudget, 258}})
    {
        auto copy = base;
        copy.*member = value;
        invalid.push_back(copy);
    }
    invalid.push_back(profile("", 32));
    invalid.push_back(profile(std::string(65, 'a'), 32));
    for (const auto& value : invalid)
    {
        EXPECT_FALSE(Plan::valid(value));
        EXPECT_FALSE(Plan::derive(std::span(&value, 1), 128, 1024));
    }
    const std::array profiles{base};
    EXPECT_FALSE(Plan::derive({}, 128, 1024));
    for (const auto commands :
         {std::size_t{0},
          std::size_t{65537},
          std::numeric_limits<std::size_t>::max()})
        EXPECT_FALSE(Plan::derive(profiles, commands, 1024));
    for (const auto bytes :
         {std::size_t{0},
          std::size_t{1024} * 1024 * 1024 + 1,
          std::numeric_limits<std::size_t>::max()})
        EXPECT_FALSE(Plan::derive(profiles, 128, bytes));
    const std::array duplicate{base, base};
    EXPECT_FALSE(Plan::derive(duplicate, 128, 1024));
}

TEST(
    RoomCapacityPlan,
    ActualClientRequiresExactUniqueNodeProfilesAndPreservesLegacyMode
)
{
    boost::asio::io_context io;
    auto config = clientConfig();
    std::reverse(
        config.workerProfiles.begin(),
        config.workerProfiles.end()
    );
    EXPECT_NO_THROW({
        Client client(io.get_executor(), config);
        client.stop();
    });
    auto missing = config;
    missing.workerProfiles.pop_back();
    EXPECT_THROW(
        Client(io.get_executor(), missing),
        std::invalid_argument
    );
    auto extra = config;
    extra.workerProfiles.push_back(profile("room-c", 4));
    EXPECT_THROW(
        Client(io.get_executor(), extra),
        std::invalid_argument
    );
    auto duplicate = config;
    duplicate.workerProfiles[1].nodeId = duplicate.workerProfiles[0]
                                             .nodeId;
    EXPECT_THROW(
        Client(io.get_executor(), duplicate),
        std::invalid_argument
    );
    auto mismatch = config;
    mismatch.workerProfiles[1].nodeId = "room-c";
    EXPECT_THROW(
        Client(io.get_executor(), mismatch),
        std::invalid_argument
    );
    auto legacy = config;
    legacy.workerProfiles.clear();
    legacy.maxInflight = 3;
    EXPECT_NO_THROW({
        Client client(io.get_executor(), legacy);
        client.stop();
    });
    io.restart();
    io.poll();
}
