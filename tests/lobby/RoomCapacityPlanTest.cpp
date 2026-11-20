#include "../../services/lobby/src/RoomCapacityPlan.h"

#include <algorithm>
#include <array>
#include <cstddef>
#include <limits>
#include <memory>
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
    EXPECT_EQ(plan->submissions, 8u);
    EXPECT_EQ(plan->dataBytes, 512u * 1024 * 1024);
    const auto smallCommands = Plan::derive(profiles, 3, 1);
    ASSERT_TRUE(smallCommands);
    EXPECT_EQ(smallCommands->batch, 1u);
    EXPECT_EQ(smallCommands->inflight, 40u);
    EXPECT_EQ(smallCommands->submissions, 8u);
    const auto oneCommand = Plan::derive(profiles, 1, 1);
    ASSERT_TRUE(oneCommand);
    EXPECT_EQ(oneCommand->batch, 1u);
    EXPECT_EQ(oneCommand->submissions, 8u);
    EXPECT_EQ(profiles[0].maxInflight, 32u);
    EXPECT_EQ(profiles[1].maxInflight, 8u);
    EXPECT_EQ(profiles[0].computeThreads, 4u);
    EXPECT_EQ(profiles[1].computeThreads, 4u);
}

TEST(
    RoomCapacityPlan,
    BufferedDataCanSetABatchLargerThanWorkerConcurrency
)
{
    const std::vector profiles{
        profile("room-a", 64),
        profile("room-b", 64)};
    const auto plan = Plan::derive(profiles, 512, 256 * 1024 * 1024);
    ASSERT_TRUE(plan);
    EXPECT_EQ(plan->batch, 128U);
    EXPECT_EQ(plan->inflight, 128U);
    EXPECT_EQ(plan->data, 256U);
    EXPECT_EQ(plan->control, 128U);
    EXPECT_EQ(plan->dataBytes, 256U * 1024 * 1024);
    EXPECT_EQ(Plan::batchLimit(plan->data, 512), 256U);
    EXPECT_EQ(Plan::batchLimit(plan->data, 255), 127U);
    EXPECT_EQ(Plan::batchLimit(plan->data, 1), 1U);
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
    EXPECT_EQ(tiny->submissions, 2u);
    EXPECT_EQ(tiny->admin, 1u);
    EXPECT_EQ(tiny->dataBytes, 1u);

    // A smaller command budget does not shrink the independent window
    // or increase any physical, queue or byte-credit count.
    struct Deployment
    {
        std::size_t first, second, submissions;
    };
    const std::array deployments{
        Deployment{1, 1, 2},
        Deployment{1, 2, 3},
        Deployment{1, 3, 4},
        Deployment{3, 4, 7},
        Deployment{3, 5, 8},
        Deployment{4, 5, 8}};
    for (const auto& deployment : deployments)
    {
        const std::array profiles{
            profile("room-a", deployment.first),
            profile("room-b", deployment.second)};
        const auto bounded = Plan::derive(profiles, 3, 1);
        ASSERT_TRUE(bounded);
        const auto inflight = deployment.first + deployment.second;
        EXPECT_EQ(bounded->inflight, inflight);
        EXPECT_EQ(bounded->submissions, deployment.submissions);
        EXPECT_EQ(bounded->batch, 1u);
        EXPECT_EQ(bounded->data, 2 * inflight);
        EXPECT_EQ(bounded->control, inflight);
        EXPECT_EQ(bounded->admin, inflight);
        EXPECT_EQ(bounded->transports, inflight);
        EXPECT_EQ(bounded->dataBytes, 1u);
        EXPECT_EQ(profiles[0].maxInflight, deployment.first);
        EXPECT_EQ(profiles[1].maxInflight, deployment.second);
    }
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
    EXPECT_EQ(large->submissions, 8u);
    EXPECT_EQ(large->dataBytes, 1024u * 1024 * 1024);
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

TEST(
    RoomCapacityPlan,
    WorkerMethodPermitsRetainBothLanesUntilTheLastPhysicalCapture
)
{
    using Credits = service::lobby::detail::WorkerRpcCredits;
    using Kind = service::lobby::detail::WorkerRpcClass;
    Credits actualInstance(4), replacementInstance(4);
    EXPECT_EQ(actualInstance.jointLimit(), 3u);
    EXPECT_EQ(actualInstance.dataLimit(), 2u);
    EXPECT_EQ(actualInstance.controlLimit(), 1u);
    auto first = actualInstance.acquire(Kind::Execute);
    auto second = actualInstance.acquire(Kind::Execute);
    auto control = actualInstance.acquire(Kind::Control);
    ASSERT_TRUE(first && second && control);
    EXPECT_EQ(actualInstance.jointUsed(), 3u);
    EXPECT_EQ(actualInstance.dataUsed(), 2u);
    EXPECT_EQ(actualInstance.controlUsed(), 1u);
    EXPECT_FALSE(actualInstance.acquire(Kind::Execute));
    EXPECT_FALSE(actualInstance.acquire(Kind::Control));
    EXPECT_FALSE(actualInstance.acquire(Kind::Probe));
    EXPECT_EQ(actualInstance.jointUsed(), 3u);
    auto callbackCapture = first;
    std::weak_ptr<Credits::Permit> physical = first;
    first.reset();
    EXPECT_FALSE(physical.expired());
    EXPECT_EQ(actualInstance.dataUsed(), 2u);
    control.reset();
    EXPECT_EQ(actualInstance.jointUsed(), 2u);
    // A method refusal must roll back its tentative joint
    // reservation.
    EXPECT_FALSE(actualInstance.acquire(Kind::Execute));
    EXPECT_EQ(actualInstance.jointUsed(), 2u);
    control = actualInstance.acquire(Kind::Control);
    ASSERT_TRUE(control);
    auto replacement = replacementInstance.acquire(Kind::Control);
    ASSERT_TRUE(replacement);
    callbackCapture.reset();
    EXPECT_TRUE(physical.expired());
    EXPECT_EQ(actualInstance.dataUsed(), 1u);
    EXPECT_EQ(actualInstance.jointUsed(), 2u);
    EXPECT_EQ(replacementInstance.controlUsed(), 1u);
    EXPECT_EQ(replacementInstance.jointUsed(), 1u);
    auto another = actualInstance.acquire(Kind::Execute);
    ASSERT_TRUE(another);
    EXPECT_EQ(actualInstance.jointUsed(), 3u);
    second.reset();
    another.reset();
    control.reset();
    EXPECT_EQ(actualInstance.jointUsed(), 0u);
    EXPECT_EQ(actualInstance.dataUsed(), 0u);
    EXPECT_EQ(actualInstance.controlUsed(), 0u);
    EXPECT_EQ(replacementInstance.jointUsed(), 1u);
    replacement.reset();
    EXPECT_EQ(replacementInstance.jointUsed(), 0u);
    Credits tiny(1);
    auto tinyControl = tiny.acquire(Kind::Control);
    ASSERT_TRUE(tinyControl);
    EXPECT_FALSE(tiny.acquire(Kind::Execute));
    tinyControl.reset();
    auto tinyData = tiny.acquire(Kind::Execute);
    ASSERT_TRUE(tinyData);
    EXPECT_FALSE(tiny.acquire(Kind::Control));
    tinyData.reset();
    EXPECT_EQ(tiny.jointUsed(), 0u);
    Credits largest(256);
    EXPECT_EQ(largest.jointLimit(), 255u);
    EXPECT_EQ(largest.dataLimit(), 254u);
    EXPECT_EQ(largest.controlLimit(), 127u);
    EXPECT_THROW(Credits(0), std::invalid_argument);
    EXPECT_THROW(Credits(257), std::invalid_argument);
}

TEST(RoomCapacityPlan, ReducingRetainedLoanReturnsOnlyRetiredBytes)
{
    using Credits = service::lobby::detail::CapacityCredits;
    auto budget = std::make_shared<Credits>(1024);
    auto first = budget->acquire(1000);
    ASSERT_TRUE(first);
    EXPECT_FALSE(budget->acquire(25));
    auto retained = first;
    first->reduceTo(100);
    EXPECT_EQ(retained->amount(), 100u);
    EXPECT_EQ(budget->used(), 100u);
    EXPECT_EQ(budget->peak(), 1000u);
    first->reduceTo(200);
    first->reduceTo(0);
    auto second = budget->acquire(924);
    ASSERT_TRUE(second);
    EXPECT_EQ(budget->used(), 1024u);
    first.reset();
    EXPECT_EQ(budget->used(), 1024u);
    retained.reset();
    EXPECT_EQ(budget->used(), 924u);
    second.reset();
    EXPECT_EQ(budget->used(), 0u);
}

TEST(
    RoomCapacityPlan,
    RefusedMethodDoesNotBorrowJointCapacityOrShortenTheLastTail
)
{
    using Credits = service::lobby::detail::WorkerRpcCredits;
    using Kind = service::lobby::detail::WorkerRpcClass;
    auto instance = std::make_unique<Credits>(4);
    auto control = instance->acquire(Kind::Control);
    ASSERT_TRUE(control);
    auto controlTail = control;
    control.reset();
    EXPECT_FALSE(instance->acquire(Kind::Control));
    EXPECT_EQ(instance->jointUsed(), 1u);
    EXPECT_EQ(instance->controlUsed(), 1u);
    auto firstData = instance->acquire(Kind::Execute);
    auto secondData = instance->acquire(Kind::Execute);
    ASSERT_TRUE(firstData && secondData);
    EXPECT_FALSE(instance->acquire(Kind::Execute));
    EXPECT_EQ(instance->jointUsed(), instance->jointLimit());
    firstData.reset();
    EXPECT_FALSE(instance->acquire(Kind::Control));
    EXPECT_EQ(instance->jointUsed(), 2u);
    EXPECT_EQ(instance->dataUsed(), 1u);
    auto replacementData = instance->acquire(Kind::Execute);
    ASSERT_TRUE(replacementData);
    EXPECT_EQ(instance->jointUsed(), 3u);
    const auto joint = controlTail->joint->ledger;
    const auto method = controlTail->method->ledger;
    secondData.reset();
    replacementData.reset();
    EXPECT_EQ(joint->used(), 1u);
    EXPECT_EQ(method->used(), 1u);
    // An exact old-instance capture owns the ledgers after its
    // wrapper dies.
    instance.reset();
    Credits replacement(4);
    auto newControl = replacement.acquire(Kind::Control);
    ASSERT_TRUE(newControl);
    EXPECT_EQ(joint->used(), 1u);
    controlTail.reset();
    EXPECT_EQ(joint->used(), 0u);
    EXPECT_EQ(method->used(), 0u);
    EXPECT_EQ(replacement.jointUsed(), 1u);
    EXPECT_EQ(replacement.controlUsed(), 1u);
    newControl.reset();
    EXPECT_EQ(replacement.jointUsed(), 0u);
    EXPECT_EQ(replacement.controlUsed(), 0u);
}

TEST(
    RoomCapacityPlan, MethodPeekBorrowsNothingAndTracksTheLastCapture
)
{
    using Credits = service::lobby::detail::WorkerRpcCredits;
    using Kind = service::lobby::detail::WorkerRpcClass;
    Credits credits(4);
    EXPECT_TRUE(credits.canAcquire(Kind::Execute));
    EXPECT_TRUE(credits.canAcquire(Kind::Control));
    EXPECT_FALSE(credits.canAcquire(Kind::Probe));
    EXPECT_EQ(credits.jointUsed(), 0u);
    auto control = credits.acquire(Kind::Control);
    ASSERT_TRUE(control);
    auto controlTail = control;
    control.reset();
    EXPECT_FALSE(credits.canAcquire(Kind::Control));
    EXPECT_TRUE(credits.canAcquire(Kind::Execute));
    EXPECT_FALSE(credits.canAcquire(Kind::Probe));
    EXPECT_EQ(credits.jointUsed(), 1u);
    EXPECT_EQ(credits.controlUsed(), 1u);
    EXPECT_EQ(credits.dataUsed(), 0u);
    auto first = credits.acquire(Kind::Execute);
    auto second = credits.acquire(Kind::Execute);
    ASSERT_TRUE(first && second);
    EXPECT_FALSE(credits.canAcquire(Kind::Execute));
    EXPECT_FALSE(credits.canAcquire(Kind::Control));
    EXPECT_EQ(credits.jointUsed(), credits.jointLimit());
    controlTail.reset();
    EXPECT_FALSE(credits.canAcquire(Kind::Execute));
    EXPECT_TRUE(credits.canAcquire(Kind::Control));
    EXPECT_EQ(credits.jointUsed(), 2u);
    EXPECT_EQ(credits.controlUsed(), 0u);
    EXPECT_EQ(credits.dataUsed(), credits.dataLimit());
    auto firstTail = first;
    first.reset();
    EXPECT_FALSE(credits.canAcquire(Kind::Execute));
    EXPECT_EQ(credits.jointUsed(), 2u);
    firstTail.reset();
    EXPECT_TRUE(credits.canAcquire(Kind::Execute));
    EXPECT_TRUE(credits.canAcquire(Kind::Control));
    EXPECT_EQ(credits.jointUsed(), 1u);
    EXPECT_EQ(credits.dataUsed(), 1u);
    auto admittedAfterPeek = credits.acquire(Kind::Execute);
    ASSERT_TRUE(admittedAfterPeek);
    EXPECT_EQ(credits.jointUsed(), 2u);
    EXPECT_EQ(credits.dataUsed(), 2u);
    second.reset();
    admittedAfterPeek.reset();
    EXPECT_EQ(credits.jointUsed(), 0u);
    EXPECT_EQ(credits.dataUsed(), 0u);
    EXPECT_EQ(credits.controlUsed(), 0u);
}
