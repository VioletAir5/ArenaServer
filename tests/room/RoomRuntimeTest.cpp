#include "room/RoomRuntime.h"

#include <array>
#include <limits>
#include <random>
#include <stdexcept>
#include <utility>

#include <gtest/gtest.h>

namespace
{
using namespace service::room;
constexpr std::uint64_t managedRoom = (std::uint64_t{1} << 63) | 7;
RuntimeAuthorization auth(std::uint64_t player)
{
    return {
        {PlayerId{player}, SessionId{player + 10}, player + 99},
        player + 20,
        player + 1000,
        true
    };
}
RuntimeAllocation allocation()
{
    return {7, {auth(1).member, auth(2).member}, {1000, 2000}};
}
RuntimeImage make(bool managed = false, std::uint64_t duration = 3)
{
    RuntimePolicy policy;
    policy.battleDurationTicks = duration;
    auto value = RoomRuntime::create(
        RoomId{managed ? managedRoom : 7},
        9,
        policy,
        managed ? std::optional(allocation()) : std::nullopt,
        100
    );
    if (!value)
        throw std::runtime_error("runtime create failed");
    return std::move(*value);
}
RuntimeCutoff cutoff(const RuntimeImage& image)
{
    return {
        {auth(1), auth(2)},
        {auth(1), auth(2)},
        {},
        static_cast<std::int64_t>(
            (image.logicalCutoff + 1) * 50'000'000
        ),
        100 + image.logicalCutoff * 50
    };
}
RuntimeCommand
command(RuntimeCommandKind kind, std::uint64_t player = 1)
{
    RuntimeCommand value;
    value.kind = kind;
    value.caller = auth(player);
    value.incarnation = 9;
    value.matchId = 7;
    return value;
}
RuntimeCommand input(std::uint64_t sequence, int dx = 1)
{
    auto value = command(RuntimeCommandKind::Input);
    value.sequence = sequence;
    value.dx = dx;
    return value;
}
RuntimeCommand ack(bool committed)
{
    RuntimeCommand value;
    value.kind = RuntimeCommandKind::SettlementAck;
    value.matchId = 7;
    value.committed = committed;
    return value;
}
RuntimeProposal step(
    const RuntimeImage& image,
    std::vector<RuntimeCommand> commands = {}
)
{
    auto cut = cutoff(image);
    cut.commands = std::move(commands);
    auto result = RoomRuntime::step(image, cut);
    if (!result)
        throw std::runtime_error(
            "runtime step failed: " +
            std::to_string(static_cast<int>(result.error()))
        );
    return std::move(*result);
}
RuntimeImage playing(std::uint64_t duration = 3)
{
    auto image = make(true, duration);
    auto a = command(RuntimeCommandKind::Ready, 1);
    auto b = command(RuntimeCommandKind::Ready, 2);
    a.ready = b.ready = true;
    image = step(image, {a, b}).image;
    if (image.managed->phase != RuntimePhase::Ready)
        throw std::runtime_error("first ready cutoff was skipped");
    return step(image).image;
}
RuntimeImage settling()
{
    auto image = playing(2);
    return step(image, {input(1)}).image;
}

TEST(
    RoomRuntimeTest,
    IsolatedCandidatePreservesCommittedBaseAndCanonicalReplay
)
{
    auto original = make();
    const auto before = original.actor;
    const auto first = step(original, {input(1)});
    const auto repeat = step(original, {input(1)});
    EXPECT_EQ(original.actor, before);
    EXPECT_EQ(original.logicalCutoff, 0u);
    EXPECT_EQ(first.image.actor, repeat.image.actor);
    ASSERT_TRUE(first.replay);
    ASSERT_EQ(first.results.size(), 1u);
    EXPECT_EQ(first.results[0].input, InputStatus::Applied);
    auto replay = RoomActor::replay(
        {original.policy.actor, original.actor, {*first.replay}}
    );
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, first.image.actor);
    EXPECT_EQ(first.image.logicalCutoff, 1u);
}

TEST(
    RoomRuntimeTest,
    ManagedLifecycleWaitsForDurableSettlementAcknowledgement
)
{
    auto image = playing(2);
    EXPECT_EQ(image.managed->phase, RuntimePhase::Playing);
    EXPECT_EQ(image.managed->playedTicks, 1u);
    auto ended = step(image, {input(1)});
    ASSERT_EQ(ended.image.managed->phase, RuntimePhase::Settling);
    EXPECT_FALSE(ended.releaseMembership);
    EXPECT_EQ(ended.image.counters.battlesCompleted, 0u);
    const auto frozen = ended.image.actor;
    auto query = step(
        ended.image,
        {command(RuntimeCommandKind::Status),
         command(RuntimeCommandKind::Settlement)}
    );
    EXPECT_EQ(query.image.actor, frozen);
    EXPECT_FALSE(query.replay);
    EXPECT_EQ(
        query.image.logicalCutoff,
        ended.image.logicalCutoff + 1
    );
    EXPECT_FALSE(query.results[0].error);
    EXPECT_EQ(query.results[1].error, RuntimeError::Unavailable);
    auto committed = step(query.image, {ack(true)});
    EXPECT_EQ(committed.image.managed->phase, RuntimePhase::Finished);
    EXPECT_TRUE(committed.releaseMembership);
    EXPECT_EQ(committed.image.actor, frozen);
    EXPECT_FALSE(committed.replay);
    EXPECT_EQ(committed.image.counters.battlesCompleted, 1u);
    EXPECT_EQ(committed.image.counters.settlementsCommitted, 1u);
    auto repeated = step(committed.image, {ack(true)});
    EXPECT_FALSE(repeated.releaseMembership);
    EXPECT_EQ(repeated.image.counters, committed.image.counters);
}

TEST(
    RoomRuntimeTest,
    ExactCurrentTransportAndRoomMembershipAreDifferentFences
)
{
    auto image = make();
    auto cut = cutoff(image);
    auto old = input(1);
    --old.caller->sessionEpoch;
    auto badMember = input(1);
    ++badMember.caller->member.epoch;
    auto badActor = input(1);
    ++badActor.incarnation;
    cut.commands = {old, badMember, badActor};
    auto result = RoomRuntime::step(image, cut);
    ASSERT_TRUE(result);
    EXPECT_EQ(
        result->results[0].error,
        RuntimeError::Unauthenticated
    );
    EXPECT_EQ(
        result->results[1].error,
        RuntimeError::BusinessFailure
    );
    EXPECT_EQ(
        result->results[2].error,
        RuntimeError::BusinessFailure
    );
    cut.roster.erase(cut.roster.begin());
    cut.commands = {command(RuntimeCommandKind::Snapshot)};
    result = RoomRuntime::step(image, cut);
    ASSERT_TRUE(result);
    EXPECT_EQ(
        result->results[0].error,
        RuntimeError::BusinessFailure
    );
}

TEST(
    RoomRuntimeTest,
    DetachedCohortSurvivesGraceAndReconnectRetainsSequence
)
{
    auto image = playing(20);
    image = step(image, {input(1)}).image;
    auto cut = cutoff(image);
    cut.roster[0].online = false;
    cut.roster[0].connectionHandle = 0;
    cut.currentAuthorizations[0] = cut.roster[0];
    cut.commands = {input(2)};
    auto detached = RoomRuntime::step(image, cut);
    ASSERT_TRUE(detached);
    EXPECT_EQ(detached->image.managed->phase, RuntimePhase::Playing);
    EXPECT_FALSE(detached->image.managed->online[0]);
    EXPECT_EQ(
        detached->results[0].error,
        RuntimeError::Unauthenticated
    );
    EXPECT_EQ(detached->image.actor.players[0].sequence, 1u);
    auto resumed = cutoff(detached->image);
    ++resumed.roster[0].sessionEpoch;
    ++resumed.roster[0].connectionHandle;
    resumed.currentAuthorizations = resumed.roster;
    auto request = input(2);
    request.caller = resumed.roster[0];
    resumed.commands = {request};
    const auto applied = RoomRuntime::step(detached->image, resumed);
    ASSERT_TRUE(applied);
    EXPECT_EQ(applied->results[0].input, InputStatus::Applied);
    EXPECT_EQ(applied->image.actor.players[0].sequence, 2u);
}

TEST(
    RoomRuntimeTest,
    ExpiredCohortFreezesLastStateWithoutInventingActorTick
)
{
    auto image = playing(20);
    image = step(image, {input(1)}).image;
    const auto before = image.actor;
    auto cut = cutoff(image);
    cut.roster.erase(cut.roster.begin());
    cut.currentAuthorizations.erase(
        cut.currentAuthorizations.begin()
    );
    auto lost = RoomRuntime::step(image, cut);
    ASSERT_TRUE(lost);
    EXPECT_EQ(lost->image.actor, before);
    EXPECT_FALSE(lost->replay);
    EXPECT_EQ(lost->image.logicalCutoff, image.logicalCutoff + 1);
    EXPECT_EQ(lost->image.managed->phase, RuntimePhase::Settling);
    EXPECT_EQ(
        lost->image.managed->result->reason,
        RuntimeReason::MemberUnavailable
    );
}

TEST(
    RoomRuntimeTest, InitialDisconnectStillRecordsCompleteFixedCohort
)
{
    auto image = make(true);
    auto cut = cutoff(image);
    cut.roster.clear();
    cut.currentAuthorizations.clear();
    auto result = RoomRuntime::step(image, cut);
    ASSERT_TRUE(result);
    ASSERT_TRUE(result->replay);
    EXPECT_EQ(result->image.actor.tick, 1u);
    EXPECT_EQ(result->image.actor.players.size(), 2u);
    EXPECT_EQ(result->image.managed->playedTicks, 0u);
    EXPECT_EQ(result->image.managed->waitedTicks, 0u);
    EXPECT_EQ(
        result->image.managed->result->reason,
        RuntimeReason::MemberUnavailable
    );
    EXPECT_TRUE(RoomRuntime::validate(result->image));
}

TEST(
    RoomRuntimeTest,
    SequenceDuplicatesGapsAndConflictingPayloadsUseRealActor
)
{
    auto image = make();
    auto first = step(image, {input(1)});
    auto next = step(first.image, {input(1), input(3), input(1, -1)});
    EXPECT_EQ(next.results[0].input, InputStatus::Conflict);
    EXPECT_EQ(next.results[1].input, InputStatus::Gap);
    EXPECT_EQ(next.results[2].input, InputStatus::Conflict);
    auto retry = step(first.image, {input(1)});
    EXPECT_EQ(retry.results[0].input, InputStatus::Duplicate);
    EXPECT_EQ(retry.image.actor.players[0].x, 1);
}

TEST(
    RoomRuntimeTest,
    ReadyTimeoutAndPermanentPersistenceFailureRetainOneIntent
)
{
    auto image = make(true);
    image.policy.readyTimeoutTicks = 2;
    image = step(image).image;
    image = step(image).image;
    ASSERT_EQ(image.managed->phase, RuntimePhase::Settling);
    EXPECT_EQ(
        image.managed->result->reason,
        RuntimeReason::ReadyTimeout
    );
    EXPECT_EQ(image.counters.settlementIntents, 1u);
    auto failed = step(image, {ack(false)});
    EXPECT_TRUE(failed.image.managed->persistenceBlocked);
    EXPECT_FALSE(failed.releaseMembership);
    auto repeated = step(failed.image, {ack(false), ack(true)});
    EXPECT_FALSE(repeated.results[0].error);
    EXPECT_EQ(
        repeated.results[1].error,
        RuntimeError::BusinessFailure
    );
    EXPECT_EQ(repeated.image.counters.settlementsFailed, 1u);
    EXPECT_EQ(repeated.image.managed->phase, RuntimePhase::Settling);
}

TEST(
    RoomRuntimeTest,
    RetainedResultAuthorizesLogicalCohortAfterRoomRelease
)
{
    auto image = step(settling(), {ack(true)}).image;
    auto cut = cutoff(image);
    cut.roster.clear();
    cut.commands = {
        command(RuntimeCommandKind::Status),
        command(RuntimeCommandKind::Settlement)
    };
    auto result = RoomRuntime::step(image, cut);
    ASSERT_TRUE(result);
    EXPECT_FALSE(result->results[0].error);
    EXPECT_FALSE(result->results[1].error);
    EXPECT_FALSE(result->replay);
    cut.currentAuthorizations[0].member.sessionId = SessionId{99};
    cut.commands[0].caller = cut.currentAuthorizations[0];
    result = RoomRuntime::step(image, cut);
    ASSERT_TRUE(result);
    EXPECT_EQ(
        result->results[0].error,
        RuntimeError::BusinessFailure
    );
    cut = cutoff(image);
    cut.roster.clear();
    cut.nowNanos = *image.managed->expiresAtNanos;
    cut.commands = {command(RuntimeCommandKind::Status)};
    result = RoomRuntime::step(image, cut);
    ASSERT_TRUE(result);
    EXPECT_TRUE(result->retire);
    EXPECT_EQ(
        result->results[0].error,
        RuntimeError::BusinessFailure
    );
}

TEST(
    RoomRuntimeTest,
    InvalidImagesCannotCreateAFreshOwnerWithChangedState
)
{
    auto image = playing(20);
    ++image.actor.checksum;
    EXPECT_EQ(
        RoomRuntime::validate(image).error(),
        RuntimeError::InvalidImage
    );
    image = playing(20);
    ++image.managed->room.revision;
    EXPECT_FALSE(RoomRuntime::validate(image));
    image = playing(20);
    ++image.managed->playedTicks;
    EXPECT_FALSE(RoomRuntime::validate(image));
    image = playing(20);
    image.logicalCutoff = 0;
    EXPECT_FALSE(RoomRuntime::validate(image));
}

TEST(RoomRuntimeTest, BoundsRejectWithoutChangingTheCommittedImage)
{
    auto image = make();
    auto cut = cutoff(image);
    cut.commands.resize(image.policy.maxCommands + 1);
    EXPECT_EQ(
        RoomRuntime::step(image, cut).error(),
        RuntimeError::Capacity
    );
    EXPECT_EQ(image.actor.tick, 0u);
    image.logicalCutoff = std::numeric_limits<std::uint64_t>::max();
    EXPECT_EQ(
        RoomRuntime::step(image, cutoff(make())).error(),
        RuntimeError::Capacity
    );
    image = settling();
    cut = cutoff(image);
    cut.commands = {ack(true)};
    cut.nowNanos = std::numeric_limits<std::int64_t>::max();
    EXPECT_EQ(
        RoomRuntime::step(image, cut).error(),
        RuntimeError::Capacity
    );
    EXPECT_EQ(image.managed->phase, RuntimePhase::Settling);
}

TEST(
    RoomRuntimeTest, ManualRosterOverflowRetiresWithoutDroppingMembers
)
{
    auto image = make();
    image.policy.actor.maxMembers = 1;
    auto cut = cutoff(image);
    cut.commands = {command(RuntimeCommandKind::Snapshot)};
    auto proposal = RoomRuntime::step(image, cut);
    ASSERT_TRUE(proposal);
    EXPECT_TRUE(proposal->retire);
    EXPECT_EQ(proposal->results[0].error, RuntimeError::Unavailable);
    EXPECT_EQ(proposal->image.actor, image.actor);
    EXPECT_FALSE(proposal->replay);
    EXPECT_EQ(proposal->image.logicalCutoff, 1u);
}

TEST(RoomRuntimeTest, LegacyPlayingCoverageCountsOnlyNewObservedTicks)
{
    auto image = playing(20);
    image.knownSinceTick = image.actor.tick;
    image.completeCounterHistory = false;
    image.counters = {};
    ASSERT_TRUE(RoomRuntime::validate(image));
    auto proposal = step(image, {input(1)});
    EXPECT_FALSE(proposal.image.completeCounterHistory);
    EXPECT_EQ(proposal.image.knownSinceTick, image.actor.tick);
    EXPECT_EQ(proposal.image.counters.ticks, 1u);
    EXPECT_EQ(proposal.image.counters.battlesStarted, 0u);
    EXPECT_EQ(proposal.image.counters.applied, 1u);
    auto invalid = image;
    invalid.counters.battlesStarted = 1;
    EXPECT_FALSE(RoomRuntime::validate(invalid));
    invalid = image;
    invalid.counters.ticks = 1;
    EXPECT_FALSE(RoomRuntime::validate(invalid));
    invalid = image;
    ++invalid.actor.checksum;
    EXPECT_FALSE(RoomRuntime::validate(invalid));
}

TEST(
    RoomRuntimeTest,
    LegacySettlingCoverageDoesNotInventAnOldIntentOnAck
)
{
    auto image = settling();
    image.knownSinceTick = image.actor.tick;
    image.completeCounterHistory = false;
    image.counters = {};
    ASSERT_TRUE(RoomRuntime::validate(image));
    auto proposal = step(image, {ack(true)});
    EXPECT_TRUE(proposal.releaseMembership);
    EXPECT_EQ(proposal.image.managed->phase, RuntimePhase::Finished);
    EXPECT_EQ(proposal.image.counters.ticks, 0u);
    EXPECT_EQ(proposal.image.counters.settlementIntents, 0u);
    EXPECT_EQ(proposal.image.counters.battlesStarted, 0u);
    EXPECT_EQ(proposal.image.counters.settlementsCommitted, 1u);
    EXPECT_EQ(proposal.image.counters.battlesCompleted, 1u);
    EXPECT_EQ(proposal.image.actor, image.actor);
}

TEST(RoomRuntimeTest, RehydratedOwnersReplayTheSameOrderedCutoffs)
{
    std::mt19937 random(7399);
    for (unsigned game = 0; game != 25; ++game)
    {
        auto image = make();
        ReplayLog log{image.policy.actor, image.actor, {}};
        for (std::uint64_t n = 1; n != 31; ++n)
        {
            auto cut = cutoff(image);
            cut.commands = {
                input(n, static_cast<int>(random() % 3) - 1)
            };
            const auto first = RoomRuntime::step(image, cut);
            const auto second = RoomRuntime::step(image, cut);
            ASSERT_TRUE(first);
            ASSERT_TRUE(second);
            EXPECT_EQ(first->image.actor, second->image.actor);
            ASSERT_TRUE(first->replay);
            log.ticks.push_back(*first->replay);
            image = first->image;
        }
        const auto replay = RoomActor::replay(log);
        ASSERT_TRUE(replay);
        EXPECT_EQ(replay->snapshot, image.actor);
    }
}

template <class Value> struct InvalidChange
{
    const char* field;
    void (*alter)(Value&);
};

template <class Value, std::size_t N, class Check>
void rejectsChanges(
    const Value& valid,
    const InvalidChange<Value> (&changes)[N],
    Check check
)
{
    for (const auto& [field, alter] : changes)
    {
        SCOPED_TRACE(field);
        auto candidate = valid;
        alter(candidate);
        check(candidate);
    }
}

TEST(
    RoomRuntimeTest,
    RejectsPolicyAndAllocationOutsideTheirDurableBounds
)
{
    const InvalidChange<RuntimePolicy> policies[] = {
        {"member capacity", [](auto& p) { p.actor.maxMembers = 0; }},
        {"member ceiling",
         [](auto& p) { p.actor.maxMembers = 65537; }},
        {"input capacity",
         [](auto& p) { p.actor.maxInputsPerTick = 0; }},
        {"input ceiling",
         [](auto& p) { p.actor.maxInputsPerTick = 65537; }},
        {"history capacity",
         [](auto& p) { p.actor.historyTicks = 0; }},
        {"history ceiling",
         [](auto& p) { p.actor.historyTicks = 65537; }},
        {"position limit",
         [](auto& p) { p.actor.positionLimit = 0; }},
        {"command capacity", [](auto& p) { p.maxCommands = 0; }},
        {"command limit exceeds input limit",
         [](auto& p)
         { p.maxCommands = p.actor.maxInputsPerTick + 1; }},
        {"playing duration",
         [](auto& p) { p.battleDurationTicks = 0; }},
        {"ready timeout", [](auto& p) { p.readyTimeoutTicks = 0; }},
        {"bounded sum of tick limits",
         [](auto& p)
         {
             p.battleDurationTicks = std::numeric_limits<
                 std::uint64_t>::max();
         }},
        {"retention duration",
         [](auto& p) { p.resultRetentionNanos = 0; }},
        {"retention ceiling",
         [](auto& p)
         { p.resultRetentionNanos = 3'600'000'000'001LL; }},
    };
    rejectsChanges(
        RuntimePolicy{},
        policies,
        [](const auto& policy)
        {
            auto image = RoomRuntime::create(RoomId{7}, 9, policy);
            EXPECT_EQ(image, std::unexpected(RuntimeError::Invalid));
            auto restored = make();
            restored.policy = policy;
            EXPECT_EQ(
                RoomRuntime::validate(restored),
                std::unexpected(RuntimeError::InvalidImage)
            );
        }
    );

    const InvalidChange<RuntimeAllocation> allocations[] = {
        {"zero match", [](auto& a) { a.matchId = 0; }},
        {"match id enters room namespace",
         [](auto& a) { a.matchId = std::uint64_t{1} << 63; }},
        {"wrong match-to-room binding", [](auto& a) { ++a.matchId; }},
        {"out of order cohort",
         [](auto& a) { std::swap(a.members[0], a.members[1]); }},
        {"duplicate session",
         [](auto& a)
         { a.members[1].sessionId = a.members[0].sessionId; }},
        {"zero first member epoch",
         [](auto& a) { a.members[0].epoch = 0; }},
        {"zero second member epoch",
         [](auto& a) { a.members[1].epoch = 0; }},
        {"exhausted first member epoch",
         [](auto& a) {
             a.members[0]
                 .epoch = std::numeric_limits<std::uint64_t>::max();
         }},
        {"exhausted second member epoch",
         [](auto& a) {
             a.members[1]
                 .epoch = std::numeric_limits<std::uint64_t>::max();
         }},
        {"first rating ceiling",
         [](auto& a) { a.initialMmr[0] = 10001; }},
        {"second rating ceiling",
         [](auto& a) { a.initialMmr[1] = 10001; }},
    };
    rejectsChanges(
        allocation(),
        allocations,
        [](const auto& cohort)
        {
            EXPECT_EQ(
                RoomRuntime::create(
                    RoomId{managedRoom},
                    9,
                    {},
                    cohort
                ),
                std::unexpected(RuntimeError::Invalid)
            );
            auto restored = make(true);
            restored.managed->allocation = cohort;
            EXPECT_EQ(
                RoomRuntime::validate(restored),
                std::unexpected(RuntimeError::InvalidImage)
            );
        }
    );
    RuntimePolicy tooSmall;
    tooSmall.actor.maxMembers = 1;
    EXPECT_EQ(
        RoomRuntime::create(
            RoomId{managedRoom},
            9,
            tooSmall,
            allocation()
        ),
        std::unexpected(RuntimeError::Invalid)
    );
    EXPECT_EQ(
        RoomRuntime::create(RoomId{7}, 0, {}),
        std::unexpected(RuntimeError::Invalid)
    );
    const auto valid = RoomRuntime::create(
        RoomId{managedRoom},
        9,
        {},
        allocation(),
        0
    );
    ASSERT_TRUE(valid);
    EXPECT_EQ(valid->managed->createdUnixMs, 1u);
}

TEST(
    RoomRuntimeTest,
    RejectsInvalidAuthorizationAndCapacityBeforeAnyCutoff
)
{
    const auto base = make(true);
    const auto valid = cutoff(base);
    const InvalidChange<RuntimeCutoff> malformed[] = {
        {"zero transport generation",
         [](auto& c) { c.roster[0].sessionEpoch = 0; }},
        {"online without handle",
         [](auto& c) { c.roster[0].connectionHandle = 0; }},
        {"offline with live handle",
         [](auto& c) { c.roster[0].online = false; }},
        {"duplicate roster player",
         [](auto& c) {
             c.roster[1].member.playerId = c.roster[0]
                                               .member.playerId;
         }},
        {"duplicate roster session",
         [](auto& c) {
             c.roster[1].member.sessionId = c.roster[0]
                                                .member.sessionId;
         }},
        {"conflicting current tuple",
         [](auto& c) {
             c.currentAuthorizations.push_back(
                 c.currentAuthorizations[0]
             );
         }},
        {"zero member generation",
         [](auto& c) { c.roster[0].member.epoch = 0; }},
        {"exhausted member generation",
         [](auto& c)
         {
             c.roster[0]
                 .member
                 .epoch = std::numeric_limits<std::uint64_t>::max();
         }},
        {"player outside fixed cohort",
         [](auto& c) { c.roster[0] = auth(3); }},
    };
    rejectsChanges(
        valid,
        malformed,
        [&](const auto& rejected)
        {
            EXPECT_EQ(
                RoomRuntime::step(base, rejected),
                std::unexpected(RuntimeError::Invalid)
            );
        }
    );
    auto negativeTime = valid;
    negativeTime.nowNanos = -1;
    EXPECT_EQ(
        RoomRuntime::step(base, negativeTime),
        std::unexpected(RuntimeError::Capacity)
    );
    auto excessRoster = valid;
    excessRoster.roster.resize(65537, auth(1));
    EXPECT_EQ(
        RoomRuntime::step(base, excessRoster),
        std::unexpected(RuntimeError::Capacity)
    );
    auto excessCallers = valid;
    excessCallers.currentAuthorizations.resize(
        base.policy.maxCommands + base.policy.actor.maxMembers + 1,
        auth(1)
    );
    EXPECT_EQ(
        RoomRuntime::step(base, excessCallers),
        std::unexpected(RuntimeError::Capacity)
    );
    auto rejectedImage = base;
    rejectedImage.managed->createdUnixMs = 0;
    EXPECT_EQ(
        RoomRuntime::step(rejectedImage, valid),
        std::unexpected(RuntimeError::InvalidImage)
    );
    EXPECT_EQ(base.logicalCutoff, 0u);
    EXPECT_TRUE(base.actor.players.empty());
}

TEST(RoomRuntimeTest, ReadyCanBeRevokedBeforeStartButNotDuringBattle)
{
    const auto base = make(true, 20);
    auto left = command(RuntimeCommandKind::Ready);
    auto right = command(RuntimeCommandKind::Ready, 2);
    left.ready = right.ready = true;
    const auto proposal = step(base, {input(1), left, right});
    EXPECT_EQ(
        proposal.results[0].error,
        RuntimeError::BusinessFailure
    );
    EXPECT_FALSE(proposal.results[0].input);
    ASSERT_EQ(proposal.image.managed->phase, RuntimePhase::Ready);
    auto revoke = right;
    revoke.ready = false;
    const auto lost = step(proposal.image, {revoke});
    ASSERT_EQ(lost.image.managed->phase, RuntimePhase::Forming);
    EXPECT_FALSE(lost.image.managed->ready[1]);
    EXPECT_EQ(lost.image.counters.battlesStarted, 0u);
    const auto readyAgain = step(lost.image, {right});
    const auto running = step(readyAgain.image);
    ASSERT_EQ(running.image.managed->phase, RuntimePhase::Playing);
    const auto late = step(running.image, {revoke, left});
    EXPECT_EQ(late.results[0].error, RuntimeError::BusinessFailure);
    EXPECT_FALSE(late.results[1].error);
    EXPECT_EQ(late.image.managed->ready, (std::array{true, true}));
    EXPECT_EQ(late.image.counters.battlesStarted, 1u);
}

TEST(
    RoomRuntimeTest,
    CommandsRequireExactTransportAndAnAuthorizedRoster
)
{
    const auto manual = make();
    auto cut = cutoff(manual);
    auto noCaller = input(1);
    noCaller.caller.reset();
    auto staleHandle = input(1);
    ++staleHandle.caller->connectionHandle;
    auto staleSession = input(1);
    staleSession.caller->member.sessionId = SessionId{91};
    auto unknown = command(static_cast<RuntimeCommandKind>(0xff));
    auto ready = command(RuntimeCommandKind::Ready);
    cut.currentAuthorizations.push_back(auth(3));
    cut.commands = {
        noCaller,
        input(1),
        staleHandle,
        staleSession,
        command(RuntimeCommandKind::Input, 4),
        command(RuntimeCommandKind::Input, 3),
        unknown,
        ready};
    auto result = RoomRuntime::step(manual, cut);
    ASSERT_TRUE(result);
    EXPECT_EQ(
        result->results[0].error,
        RuntimeError::Unauthenticated
    );
    EXPECT_EQ(result->results[1].input, InputStatus::Applied);
    for (const auto index : {2, 3, 4})
        EXPECT_EQ(
            result->results[index].error,
            RuntimeError::Unauthenticated
        );
    EXPECT_EQ(
        result->results[5].error,
        RuntimeError::BusinessFailure
    );
    EXPECT_EQ(result->results[6].error, RuntimeError::Invalid);
    EXPECT_EQ(
        result->results[7].error,
        RuntimeError::BusinessFailure
    );

    cut = cutoff(manual);
    cut.roster.clear();
    cut.commands = {input(1)};
    result = RoomRuntime::step(manual, cut);
    ASSERT_TRUE(result);
    EXPECT_TRUE(result->retire);
    EXPECT_FALSE(result->replay);
    EXPECT_EQ(
        result->results[0].error,
        RuntimeError::BusinessFailure
    );
}

TEST(
    RoomRuntimeTest,
    SettlementAckAndPlayerCommandsRespectTheTerminalFence
)
{
    auto untrusted = ack(true);
    untrusted.caller = auth(1);
    auto otherMatch = ack(true);
    ++otherMatch.matchId;
    const auto early = step(
        make(true),
        {untrusted, otherMatch, ack(true)}
    );
    for (const auto& reply : early.results)
        EXPECT_EQ(reply.error, RuntimeError::BusinessFailure);
    EXPECT_EQ(
        step(make(), {ack(true)}).results[0].error,
        RuntimeError::BusinessFailure
    );

    const auto frozen = settling();
    auto cut = cutoff(frozen);
    cut.currentAuthorizations.push_back(auth(3));
    cut.commands = {
        input(2),
        command(RuntimeCommandKind::Ready, 2),
        command(RuntimeCommandKind::Input, 3)};
    auto waiting = RoomRuntime::step(frozen, cut);
    ASSERT_TRUE(waiting);
    EXPECT_EQ(waiting->results[0].error, RuntimeError::Unavailable);
    EXPECT_EQ(waiting->results[1].error, RuntimeError::Unavailable);
    EXPECT_EQ(
        waiting->results[2].error,
        RuntimeError::BusinessFailure
    );
    EXPECT_FALSE(waiting->replay);
    EXPECT_EQ(*waiting->image.managed, *frozen.managed);

    auto committed = step(frozen, {ack(true)}).image;
    const auto withinRetention = step(
        committed,
        {ack(false), input(2)}
    );
    for (const auto& reply : withinRetention.results)
        EXPECT_EQ(reply.error, RuntimeError::BusinessFailure);
    EXPECT_FALSE(withinRetention.releaseMembership);
    cut = cutoff(committed);
    cut.nowNanos = *committed.managed->expiresAtNanos;
    cut.commands = {input(2), ack(true)};
    auto expired = RoomRuntime::step(committed, cut);
    ASSERT_TRUE(expired);
    EXPECT_TRUE(expired->retire);
    for (const auto& reply : expired->results)
        EXPECT_EQ(reply.error, RuntimeError::BusinessFailure);
    EXPECT_EQ(expired->image.counters, committed.counters);
}

TEST(
    RoomRuntimeTest,
    AbortAcknowledgementsCompleteWithoutInventingPlayedTicks
)
{
    auto form = make(true);
    form.policy.readyTimeoutTicks = 1;
    const auto timeout = step(form);
    auto absent = cutoff(form);
    absent.roster.clear();
    const auto missingBeforeStart = RoomRuntime::step(form, absent);
    ASSERT_TRUE(missingBeforeStart);
    const auto play = playing(20);
    auto leave = cutoff(play);
    leave.roster.pop_back();
    leave.commands = {input(1)};
    const auto missingDuringPlay = RoomRuntime::step(play, leave);
    ASSERT_TRUE(missingDuringPlay);
    EXPECT_EQ(
        missingDuringPlay->results[0].error,
        RuntimeError::BusinessFailure
    );
    EXPECT_EQ(missingDuringPlay->image.actor, play.actor);
    EXPECT_FALSE(missingDuringPlay->replay);
    for (const auto* candidate :
         {&timeout, &*missingBeforeStart, &*missingDuringPlay})
    {
        const auto& settling = candidate->image;
        ASSERT_EQ(settling.managed->phase, RuntimePhase::Settling);
        const auto finished = step(settling, {ack(true)});
        ASSERT_EQ(
            finished.image.managed->phase,
            RuntimePhase::Finished
        );
        EXPECT_TRUE(finished.releaseMembership);
        EXPECT_EQ(finished.image.actor, settling.actor);
        EXPECT_EQ(
            finished.image.managed->result,
            settling.managed->result
        );
        EXPECT_EQ(
            finished.image.managed->battle.state,
            arena::domain::Battle::State::Aborted
        );
        EXPECT_EQ(
            finished.image.managed->battle.revision,
            settling.managed->playedTicks ? 2u : 1u
        );
        EXPECT_EQ(finished.image.counters.battlesAborted, 1u);
        EXPECT_EQ(finished.image.counters.battlesCompleted, 0u);
    }
}

TEST(RoomRuntimeTest, RejectsInconsistentCheckpointCounters)
{
    auto started = step(make(), {input(1)}).image;
    ASSERT_TRUE(RoomRuntime::validate(started));
    constexpr auto maximum = std::numeric_limits<std::uint64_t>::max(
    );
    const InvalidChange<RuntimeImage> common[] = {
        {"history starts beyond actor tick",
         [](auto& x) { x.knownSinceTick = x.actor.tick + 1; }},
        {"complete history starts after tick zero",
         [](auto& x) { x.knownSinceTick = x.actor.tick; }},
        {"completed multiple times",
         [](auto& x) { x.counters.battlesCompleted = 2; }},
        {"aborted multiple times",
         [](auto& x) { x.counters.battlesAborted = 2; }},
        {"completed and aborted",
         [](auto& x) {
             x.counters.battlesCompleted = x.counters
                                               .battlesAborted = 1;
         }},
        {"started multiple times",
         [](auto& x) { x.counters.battlesStarted = 2; }},
        {"created multiple intents",
         [](auto& x) { x.counters.settlementIntents = 2; }},
        {"committed multiple times",
         [](auto& x) { x.counters.settlementsCommitted = 2; }},
        {"failed multiple times",
         [](auto& x) { x.counters.settlementsFailed = 2; }},
        {"applied plus duplicate overflows",
         [](auto& x) { x.counters.duplicates = maximum; }},
        {"input outcomes overflow",
         [](auto& x) { x.counters.rejected = maximum; }},
        {"more outcomes than actor capacity",
         [](auto& x)
         { x.counters.rejected = x.policy.actor.maxInputsPerTick; }},
    };
    const auto invalid = [](const auto& x)
    {
        EXPECT_EQ(
            RoomRuntime::validate(x),
            std::unexpected(RuntimeError::InvalidImage)
        );
    };
    rejectsChanges(started, common, invalid);
    const InvalidChange<RuntimeImage> manual[] = {
        {"manual battle start",
         [](auto& x) { x.counters.battlesStarted = 1; }},
        {"manual battle complete",
         [](auto& x) { x.counters.battlesCompleted = 1; }},
        {"manual battle abort",
         [](auto& x) { x.counters.battlesAborted = 1; }},
        {"manual settlement intent",
         [](auto& x) { x.counters.settlementIntents = 1; }},
        {"manual settlement complete",
         [](auto& x) { x.counters.settlementsCommitted = 1; }},
        {"manual settlement failure",
         [](auto& x) { x.counters.settlementsFailed = 1; }},
    };
    rejectsChanges(started, manual, invalid);
    const InvalidChange<RuntimeImage> managed[] = {
        {"missing start observation",
         [](auto& x) { x.counters.battlesStarted = 0; }},
        {"missing intent observation",
         [](auto& x) { x.counters.settlementIntents = 0; }},
        {"early commit observation",
         [](auto& x) { x.counters.settlementsCommitted = 1; }},
        {"unexpected failure observation",
         [](auto& x) { x.counters.settlementsFailed = 1; }},
        {"early completed observation",
         [](auto& x) { x.counters.battlesCompleted = 1; }},
        {"early aborted observation",
         [](auto& x) { x.counters.battlesAborted = 1; }},
    };
    rejectsChanges(settling(), managed, invalid);
}

TEST(RoomRuntimeTest, RejectsUnreachableManagedCheckpoints)
{
    using Battle = arena::domain::Battle;
    using Room = arena::domain::Room;
    const auto invalid = [](const auto& x)
    {
        EXPECT_EQ(
            RoomRuntime::validate(x),
            std::unexpected(RuntimeError::InvalidImage)
        );
    };
    const InvalidChange<RuntimeImage> forming[] = {
        {"insufficient cohort capacity",
         [](auto& x) { x.policy.actor.maxMembers = 1; }},
        {"uncaptured creation timestamp",
         [](auto& x) { x.managed->createdUnixMs = 0; }},
        {"waiting budget exceeded",
         [](auto& x) {
             x.managed->waitedTicks = x.policy.readyTimeoutTicks + 1;
         }},
        {"playing budget exceeded",
         [](auto& x) {
             x.managed->playedTicks = x.policy.battleDurationTicks +
                                      1;
         }},
        {"result required in settling",
         [](auto& x) { x.managed->phase = RuntimePhase::Settling; }},
        {"premature retention",
         [](auto& x) { x.managed->expiresAtNanos = 0; }},
        {"empty actor marked ready",
         [](auto& x) { x.managed->phase = RuntimePhase::Ready; }},
        {"empty actor claims waiting ticks",
         [](auto& x) { ++x.managed->waitedTicks; }},
        {"empty actor claims played ticks",
         [](auto& x) { ++x.managed->playedTicks; }},
        {"empty actor claims first readiness",
         [](auto& x) { x.managed->ready[0] = true; }},
        {"empty actor claims second readiness",
         [](auto& x) { x.managed->ready[1] = true; }},
        {"start tick without playback",
         [](auto& x) { x.managed->startedTick = 1; }},
        {"start time without playback",
         [](auto& x)
         { x.managed->startedUnixMs = x.managed->createdUnixMs; }},
        {"finish marker before any battle",
         [](auto& x) { x.managed->finishedTick = 1; }},
        {"persistence failure before settlement",
         [](auto& x) { x.managed->persistenceBlocked = true; }},
        {"room claims too many transitions",
         [](auto& x) { x.managed->room.revision = 4; }},
        {"forming room already closed",
         [](auto& x)
         { x.managed->room.state = Room::State::Closed; }},
        {"forming battle already aborted",
         [](auto& x)
         { x.managed->battle.state = Battle::State::Aborted; }},
    };
    rejectsChanges(make(true), forming, invalid);

    const auto waiting = step(make(true)).image;
    const InvalidChange<RuntimeImage> checkpointed[] = {
        {"unaccounted actor tick",
         [](auto& x) { x.managed->waitedTicks = 0; }},
        {"pending after ready deadline",
         [](auto& x)
         { x.policy.readyTimeoutTicks = x.managed->waitedTicks; }},
        {"both ready while still forming",
         [](auto& x) {
             x.managed->ready = {true, true};
         }},
        {"invalid serialized phase",
         [](auto& x)
         { x.managed->phase = static_cast<RuntimePhase>(0xff); }},
        {"prepared battle has a transition",
         [](auto& x) { x.managed->battle.revision = 1; }},
    };
    rejectsChanges(waiting, checkpointed, invalid);

    auto missingRoster = waiting;
    RoomActor detachedActor(
        RoomId{managedRoom},
        9,
        waiting.policy.actor
    );
    missingRoster.actor = detachedActor.step({auth(1).member}, {})
                              .snapshot;
    invalid(missingRoster);
    auto differentRoster = waiting;
    RoomActor reassignedActor(
        RoomId{managedRoom},
        9,
        waiting.policy.actor
    );
    differentRoster.actor = reassignedActor
                                .step(
                                    {auth(1).member, auth(3).member},
                                    {}
                                )
                                .snapshot;
    invalid(differentRoster);

    const InvalidChange<RuntimeImage> inBattle[] = {
        {"start precedes creation",
         [](auto& x) {
             x.managed->startedUnixMs = x.managed->createdUnixMs - 1;
         }},
        {"missing playing start timestamp",
         [](auto& x) { x.managed->startedUnixMs = 0; }},
        {"incorrect starting cutoff",
         [](auto& x) { ++x.managed->startedTick; }},
        {"playing room is not running",
         [](auto& x) { x.managed->room.state = Room::State::Ready; }},
        {"playing battle is not running",
         [](auto& x)
         { x.managed->battle.state = Battle::State::Prepared; }},
        {"missing first readiness",
         [](auto& x) { x.managed->ready[0] = false; }},
        {"missing second readiness",
         [](auto& x) { x.managed->ready[1] = false; }},
        {"playing at completion budget",
         [](auto& x)
         { x.policy.battleDurationTicks = x.managed->playedTicks; }},
        {"playing after ready budget",
         [](auto& x)
         { x.policy.readyTimeoutTicks = x.managed->waitedTicks; }},
    };
    rejectsChanges(playing(20), inBattle, invalid);
}

TEST(
    RoomRuntimeTest, ValidatesFrozenSettlementAgainstTheActorAndMatch
)
{
    using Battle = arena::domain::Battle;
    using Room = arena::domain::Room;
    const auto invalid = [](const auto& x)
    {
        EXPECT_EQ(
            RoomRuntime::validate(x),
            std::unexpected(RuntimeError::InvalidImage)
        );
    };
    const InvalidChange<RuntimeImage> settlingFields[] = {
        {"settling room not closing",
         [](auto& x)
         { x.managed->room.state = Room::State::Running; }},
        {"result identity",
         [](auto& x) { ++x.managed->result->resultId; }},
        {"result match",
         [](auto& x) { ++x.managed->result->matchId; }},
        {"result room",
         [](auto& x) { x.managed->result->roomId = RoomId{7}; }},
        {"result tick",
         [](auto& x) { ++x.managed->result->finalTick; }},
        {"result checksum",
         [](auto& x) { ++x.managed->result->finalChecksum; }},
        {"frozen cohort",
         [](auto& x) { x.managed->result->players.pop_back(); }},
        {"unexpected winner",
         [](auto& x) { x.managed->result->winnerPlayerId = 1; }},
        {"result creation time",
         [](auto& x) { ++x.managed->result->createdUnixMs; }},
        {"result start time",
         [](auto& x) { ++x.managed->result->startedUnixMs; }},
        {"earlier result finish time",
         [](auto& x) { x.managed->result->finishedUnixMs = 0; }},
        {"result start tick",
         [](auto& x) { ++x.managed->result->startedTick; }},
        {"result playing duration",
         [](auto& x) { ++x.managed->result->playedTicks; }},
        {"terminal tick marker",
         [](auto& x) { ++x.managed->finishedTick; }},
        {"early completion",
         [](auto& x) { ++x.policy.battleDurationTicks; }},
        {"started battle cannot time out in readiness",
         [](auto& x) {
             x.managed->result->reason = RuntimeReason::ReadyTimeout;
         }},
        {"unknown result reason",
         [](auto& x) {
             x.managed->result->reason = static_cast<RuntimeReason>(
                 0xff
             );
         }},
        {"running battle was not started",
         [](auto& x)
         { x.managed->battle.state = Battle::State::Prepared; }},
    };
    const auto result = settling();
    rejectsChanges(result, settlingFields, invalid);
    auto beforeReady = make(true);
    beforeReady.policy.readyTimeoutTicks = 1;
    auto timedOut = step(beforeReady).image;
    ++timedOut.policy.readyTimeoutTicks;
    invalid(timedOut);

    const InvalidChange<RuntimeImage> finishedFields[] = {
        {"finished without retention",
         [](auto& x) { x.managed->expiresAtNanos.reset(); }},
        {"negative retention",
         [](auto& x) { x.managed->expiresAtNanos = -1; }},
        {"finished with failed persistence",
         [](auto& x) { x.managed->persistenceBlocked = true; }},
    };
    rejectsChanges(
        step(result, {ack(true)}).image,
        finishedFields,
        invalid
    );
}

} // namespace