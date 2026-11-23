#include "room/RoomActor.h"

#include <algorithm>
#include <limits>
#include <map>
#include <random>
#include <set>
#include <stdexcept>
#include <thread>
#include <tuple>

#include <gtest/gtest.h>

using namespace service::room;
namespace
{
Member member(
    std::uint64_t player,
    std::uint64_t epoch = 1,
    std::uint64_t session = 0
)
{
    return {
        PlayerId{player},
        SessionId{session ? session : player + 100},
        epoch
    };
}

// Independent format oracle: fixed-width bytes, never raw object
// representation or a production hash/serialization helper.
std::uint64_t
referenceChecksum(const Snapshot& snapshot, const ActorConfig& config)
{
    std::uint64_t value = 14695981039346656037ULL;
    const auto append = [&](std::uint64_t number, unsigned bytes)
    {
        for (unsigned i = 0; i < bytes; ++i)
        {
            value ^= number & 0xffU;
            value *= 1099511628211ULL;
            number >>= 8;
        }
    };
    append(1, 8);
    append(snapshot.roomId.value(), 8);
    append(snapshot.incarnation, 8);
    append(snapshot.tick, 8);
    append(static_cast<std::uint32_t>(config.positionLimit), 4);
    append(snapshot.players.size(), 8);
    for (const auto& player : snapshot.players)
    {
        append(player.member.playerId.value(), 8);
        append(player.member.sessionId.value(), 8);
        append(player.member.epoch, 8);
        append(static_cast<std::uint32_t>(player.x), 4);
        append(static_cast<std::uint32_t>(player.y), 4);
        append(player.sequence, 8);
        append(static_cast<std::uint32_t>(player.lastDx), 4);
        append(static_cast<std::uint32_t>(player.lastDy), 4);
    }
    return value;
}

struct ReferenceRoom
{
    std::map<std::uint64_t, PlayerState> players;
    Snapshot step(
        const std::vector<Member>& roster,
        std::vector<Input> attempts,
        const ActorConfig& config,
        std::uint64_t tick
    )
    {
        std::map<std::uint64_t, PlayerState> next;
        for (const auto& m : roster)
        {
            const auto old = players.find(m.playerId.value());
            next.emplace(
                m.playerId.value(),
                old != players.end() && old->second.member == m
                    ? old->second
                    : PlayerState{m}
            );
        }
        players = std::move(next);
        std::sort(
            attempts.begin(),
            attempts.end(),
            [](const Input& a, const Input& b)
            {
                return std::tuple{
                           a.member.playerId.value(),
                           a.sequence,
                           a.dx,
                           a.dy
                       } < std::tuple{
                               b.member.playerId.value(),
                               b.sequence,
                               b.dx,
                               b.dy
                           };
            }
        );
        for (std::size_t begin = 0; begin < attempts.size();)
        {
            std::size_t end = begin + 1;
            while (end < attempts.size() &&
                   attempts[end].member == attempts[begin].member &&
                   attempts[end].sequence == attempts[begin].sequence)
                ++end;
            const auto& input = attempts[begin];
            const bool conflicts = std::any_of(
                attempts.begin() + begin,
                attempts.begin() + end,
                [&](const auto& other)
                {
                    return other.dx != input.dx ||
                           other.dy != input.dy;
                }
            );
            const auto found = players.find(
                input.member.playerId.value()
            );
            if (!conflicts && found != players.end() &&
                found->second.member == input.member &&
                input.sequence != 0 && input.dx >= -1 &&
                input.dx <= 1 && input.dy >= -1 && input.dy <= 1)
            {
                auto& state = found->second;
                if (state.sequence != UINT64_MAX &&
                    input.sequence == state.sequence + 1)
                {
                    state.x = std::clamp(
                        state.x + input.dx,
                        -config.positionLimit,
                        config.positionLimit
                    );
                    state.y = std::clamp(
                        state.y + input.dy,
                        -config.positionLimit,
                        config.positionLimit
                    );
                    state.sequence = input.sequence;
                    state.lastDx = input.dx;
                    state.lastDy = input.dy;
                }
            }
            begin = end;
        }
        Snapshot result{RoomId{7}, 9, tick, 0, {}};
        for (const auto& [id, state] : players)
        {
            (void)id;
            result.players.push_back(state);
        }
        result.checksum = referenceChecksum(result, config);
        return result;
    }
};

TEST(
    RoomActorTest,
    CanonicalChecksumMatchesIndependentGoldenIncludingNegativeCoordinates
)
{
    ActorConfig config;
    config.positionLimit = 100;
    Snapshot snapshot{
        RoomId{7},
        9,
        3,
        0,
        {{member(1, 21, 11), -1, 2, 5, -1, 1},
         {member(2, 22, 12), 3, -4, 6, 1, -1}}
    };
    constexpr auto golden = 13475540215897792617ULL;
    EXPECT_EQ(referenceChecksum(snapshot, config), golden);
    EXPECT_EQ(RoomActor::checksum(snapshot, config), golden);
    auto changed = snapshot;
    changed.players[0].member.epoch++;
    EXPECT_NE(referenceChecksum(changed, config), golden);
    changed = snapshot;
    changed.players[0].lastDx = 1;
    EXPECT_NE(referenceChecksum(changed, config), golden);
}

TEST(
    RoomActorTest,
    ValidatesConfigurationAndBatchesBeforeChangingStateOrJournal
)
{
    auto config = ActorConfig{};
    config.maxMembers = 0;
    EXPECT_THROW(
        (RoomActor(RoomId{7}, 9, config)),
        std::invalid_argument
    );
    config = {};
    config.historyTicks = 0;
    EXPECT_THROW(
        (RoomActor(RoomId{7}, 9, config)),
        std::invalid_argument
    );
    config = {};
    config.positionLimit = 0;
    EXPECT_THROW(
        (RoomActor(RoomId{7}, 9, config)),
        std::invalid_argument
    );
    EXPECT_THROW((RoomActor(RoomId{7}, 0)), std::invalid_argument);
    config = {};
    config.maxMembers = 1;
    config.maxInputsPerTick = 1;
    RoomActor actor(RoomId{7}, 9, config);
    const auto before = actor.snapshot();
    EXPECT_THROW(
        actor.step({member(1), member(2)}, {}),
        std::invalid_argument
    );
    EXPECT_THROW(
        actor.step(
            {member(1)},
            {{member(1), 1, 0, 1}, {member(1), 2, 1, 0}}
        ),
        std::invalid_argument
    );
    EXPECT_THROW(
        actor.step({member(1), member(1)}, {}),
        std::invalid_argument
    );
    EXPECT_EQ(actor.snapshot(), before);
    EXPECT_TRUE(actor.replayLog().ticks.empty());
}

TEST(
    RoomActorTest,
    RosterAndInputPermutationPreserveStateAndCanonicalJournal
)
{
    RoomActor first(RoomId{7}, 9), second(RoomId{7}, 9);
    const std::vector<Input> forward{
        {member(1), 1, -1, 0},
        {member(1), 2, 0, 1},
        {member(2), 1, 1, 1}
    };
    auto reverse = forward;
    std::reverse(reverse.begin(), reverse.end());
    auto a = first.step({member(1), member(2)}, forward);
    auto b = second.step({member(2), member(1)}, reverse);
    EXPECT_EQ(a.snapshot, b.snapshot);
    EXPECT_EQ(
        first.replayLog().ticks[0].inputs,
        second.replayLog().ticks[0].inputs
    );
    EXPECT_EQ(
        first.replayLog().ticks[0].members,
        second.replayLog().ticks[0].members
    );
    EXPECT_EQ(a.snapshot.checksum, referenceChecksum(a.snapshot, {}));
}

TEST(
    RoomActorTest,
    IdenticalDuplicatesApplyOnceAndSequenceSortAllowsReversedContiguousInputs
)
{
    RoomActor actor(RoomId{7}, 9);
    const auto result = actor.step(
        {member(1)},
        {{member(1), 2, 0, 1},
         {member(1), 1, 1, 0},
         {member(1), 1, 1, 0}}
    );
    ASSERT_EQ(result.snapshot.players.size(), 1U);
    EXPECT_EQ(result.snapshot.players[0].sequence, 2U);
    EXPECT_EQ(result.snapshot.players[0].x, 1);
    EXPECT_EQ(result.snapshot.players[0].y, 1);
    EXPECT_EQ(
        std::count(
            result.results.begin(),
            result.results.end(),
            InputStatus::Applied
        ),
        2
    );
    EXPECT_EQ(
        std::count(
            result.results.begin(),
            result.results.end(),
            InputStatus::Duplicate
        ),
        1
    );
    EXPECT_EQ(
        result.results,
        (std::vector{
            InputStatus::Applied,
            InputStatus::Applied,
            InputStatus::Duplicate
        })
    );
}

TEST(
    RoomActorTest,
    ConflictingControlsInOneBatchRejectAllOccurrencesBeforeSequenceAdvances
)
{
    RoomActor actor(RoomId{7}, 9);
    const auto conflict = actor.step(
        {member(1)},
        {{member(1), 1, 1, 0},
         {member(1), 1, 0, 1},
         {member(1), 1, 1, 0}}
    );
    EXPECT_EQ(
        conflict.results,
        std::vector(3, InputStatus::Conflict)
    );
    EXPECT_EQ(conflict.snapshot.players[0].sequence, 0U);
    const auto retry = actor.step(
        {member(1)},
        {{member(1), 1, 1, 0}}
    );
    EXPECT_EQ(retry.results[0], InputStatus::Applied);
}

TEST(
    RoomActorTest,
    GapRetryDuplicateStaleAndDifferentLastControlsAreDistinct
)
{
    RoomActor actor(RoomId{7}, 9);
    EXPECT_EQ(
        actor.step({member(1)}, {{member(1), 2, 1, 0}}).results[0],
        InputStatus::Gap
    );
    EXPECT_EQ(
        actor.step({member(1)}, {{member(1), 1, 1, 0}}).results[0],
        InputStatus::Applied
    );
    EXPECT_EQ(
        actor.step({member(1)}, {{member(1), 1, 1, 0}}).results[0],
        InputStatus::Duplicate
    );
    EXPECT_EQ(
        actor.step({member(1)}, {{member(1), 1, 0, 1}}).results[0],
        InputStatus::Conflict
    );
    EXPECT_EQ(
        actor.step({member(1)}, {{member(1), 2, 0, 1}}).results[0],
        InputStatus::Applied
    );
    EXPECT_EQ(
        actor.step({member(1)}, {{member(1), 1, 1, 0}}).results[0],
        InputStatus::Stale
    );
}

TEST(
    RoomActorTest,
    MembershipGenerationResetsControlsButSameMemberSurvivesPollingAndEmptyTicks
)
{
    RoomActor actor(RoomId{7}, 9);
    auto moved = actor.step({member(1)}, {{member(1), 1, 1, 0}})
                     .snapshot;
    EXPECT_EQ(actor.snapshot(), moved);
    auto unchanged = actor.step({member(1)}, {}).snapshot;
    EXPECT_EQ(unchanged.players, moved.players);
    EXPECT_EQ(unchanged.tick, moved.tick + 1);
    auto replaced = actor.step(
        {member(1, 2)},
        {{member(1), 2, 1, 0}}
    );
    EXPECT_EQ(replaced.results[0], InputStatus::NotMember);
    EXPECT_EQ(replaced.snapshot.players[0].x, 0);
    EXPECT_EQ(replaced.snapshot.players[0].sequence, 0U);
    actor.step({}, {});
    auto rejoined = actor.step(
        {member(1, 3)},
        {{member(1, 3), 1, -1, 0}}
    );
    EXPECT_EQ(rejoined.results[0], InputStatus::Applied);
    EXPECT_EQ(rejoined.snapshot.players[0].x, -1);
}

TEST(
    RoomActorTest,
    PositionClampsAtBothBoundariesWithoutIntegerOverflow
)
{
    ActorConfig config;
    config.positionLimit = 2;
    RoomActor actor(RoomId{7}, 9, config);
    for (std::uint64_t seq = 1; seq <= 5; ++seq)
        actor.step({member(1)}, {{member(1), seq, 1, -1}});
    EXPECT_EQ(actor.snapshot().players[0].x, 2);
    EXPECT_EQ(actor.snapshot().players[0].y, -2);
    for (std::uint64_t seq = 6; seq <= 10; ++seq)
        actor.step({member(1)}, {{member(1), seq, -1, 1}});
    EXPECT_EQ(actor.snapshot().players[0].x, -2);
    EXPECT_EQ(actor.snapshot().players[0].y, 2);
}

TEST(RoomActorTest, MovementCreditBoundsCatchUpAndSurvivesRestore)
{
    ActorConfig config;
    config.movementBurst = 7;
    config.historyTicks = 4;
    RoomActor actor(RoomId{9}, 1, config);
    const auto a = member(1);
    const auto b = member(2);
    for (unsigned tick = 0; tick < 12; ++tick)
        actor.step({a, b}, {});

    std::vector<Input> attempts;
    for (std::uint64_t sequence = 8; sequence; --sequence)
        attempts.push_back({a, sequence, 1, 0});
    attempts.push_back({b, 1, -1, 0});
    const auto burst = actor.step({a, b}, std::move(attempts));
    ASSERT_EQ(burst.results.size(), 9U);
    EXPECT_EQ(burst.results.front(), InputStatus::MovementLimit);
    EXPECT_TRUE(std::all_of(
        burst.results.begin() + 1,
        burst.results.end(),
        [](auto status) { return status == InputStatus::Applied; }
    ));
    EXPECT_EQ(burst.snapshot.players[0].x, 7);
    EXPECT_EQ(burst.snapshot.players[0].sequence, 7U);
    EXPECT_EQ(burst.snapshot.players[0].movementCredits, 0U);
    EXPECT_EQ(burst.snapshot.players[1].movementCredits, 6U);
    EXPECT_EQ(burst.snapshot.movementBurst, 7U);

    auto restored = RoomActor::restore(burst.snapshot, config);
    ASSERT_TRUE(restored);
    const std::vector<Input> next{
        {a, 7, 1, 0},
        {a, 8, 1, 0},
        {a, 9, 0, 0},
        {a, 10, 1, 0}};
    const auto applied = actor.step({a, b}, next);
    const auto resumed = (*restored)->step({a, b}, next);
    EXPECT_EQ(
        applied.results,
        (std::vector{
            InputStatus::Duplicate,
            InputStatus::Applied,
            InputStatus::Applied,
            InputStatus::MovementLimit})
    );
    EXPECT_EQ(resumed.results, applied.results);
    EXPECT_EQ(resumed.snapshot, applied.snapshot);
    EXPECT_EQ(applied.snapshot.players[0].x, 8);
    EXPECT_EQ(applied.snapshot.players[0].sequence, 9U);

    const auto replay = RoomActor::replay(actor.replayLog());
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, applied.snapshot);

    const auto replacement = member(1, 2);
    const auto joined = actor.step(
        {replacement, b},
        {{replacement, 1, 1, 0}, {replacement, 2, 1, 0}}
    );
    EXPECT_EQ(
        joined.results,
        (std::vector{InputStatus::Applied, InputStatus::MovementLimit}
        )
    );
    EXPECT_EQ(joined.snapshot.players[0].x, 1);
}

TEST(
    RoomActorTest, DashSpendsOnceAndUsesAuthoritativeTicksAfterRestore
)
{
    ActorConfig config;
    config.movementBurst = 7;
    config.dashEnabled = true;
    RoomActor actor(RoomId{9}, 1, config);
    const auto player = member(1);
    auto intent = [&](std::uint64_t seq) {
        return Input{player, seq, 1, 0, true};
    };
    auto initial = actor.step({player}, {intent(1)});
    EXPECT_EQ(initial.results[0], InputStatus::MovementLimit);
    EXPECT_EQ(initial.snapshot.players[0].dashUses, 0U);

    auto first = actor.step({player}, {intent(1), intent(1)});
    EXPECT_EQ(
        first.results,
        (std::vector{InputStatus::Applied, InputStatus::Duplicate})
    );
    EXPECT_EQ(first.snapshot.players[0].x, 2);
    EXPECT_EQ(first.snapshot.players[0].dashUses, 1U);
    EXPECT_EQ(
        first.snapshot.players[0].lastDashTick,
        first.snapshot.tick
    );
    EXPECT_EQ(
        actor.step({player}, {{player, 1, 1, 0}}).results[0],
        InputStatus::Conflict
    );
    auto cooling = actor.step({player}, {intent(2)});
    EXPECT_EQ(cooling.results[0], InputStatus::DashCooldown);
    EXPECT_EQ(cooling.snapshot.players[0], first.snapshot.players[0]);

    auto ready = first.snapshot.tick + ActorConfig::dashCooldownTicks;
    while (actor.snapshot().tick + 2 < ready)
        actor.step({player}, {});
    EXPECT_EQ(
        actor.step({player}, {intent(2)}).results[0],
        InputStatus::DashCooldown
    );
    auto recovered = RoomActor::restore(actor.snapshot(), config);
    ASSERT_TRUE(recovered);
    auto second = actor.step({player}, {intent(2)});
    EXPECT_EQ(second.results[0], InputStatus::Applied);
    EXPECT_EQ(second.snapshot.tick, ready);
    EXPECT_EQ(
        (*recovered)->step({player}, {intent(2)}).snapshot,
        second.snapshot
    );
    EXPECT_EQ(second.snapshot.players[0].dashUses, 2U);

    ready = second.snapshot.tick + ActorConfig::dashCooldownTicks;
    while (actor.snapshot().tick + 1 < ready)
        actor.step({player}, {});
    const auto third = actor.step({player}, {intent(3)});
    EXPECT_EQ(third.results[0], InputStatus::Applied);
    EXPECT_EQ(third.snapshot.players[0].x, 6);
    EXPECT_EQ(
        third.snapshot.players[0].dashUses,
        ActorConfig::dashCapacity
    );
    const auto denied = actor.step({player}, {intent(4)});
    EXPECT_EQ(denied.results[0], InputStatus::DashDepleted);
    EXPECT_EQ(denied.snapshot.players[0], third.snapshot.players[0]);
    const auto ordinary = actor.step({player}, {{player, 4, -1, 0}});
    EXPECT_EQ(ordinary.results[0], InputStatus::Applied);
    EXPECT_EQ(
        ordinary.snapshot.players[0].dashUses,
        ActorConfig::dashCapacity
    );

    const auto replay = RoomActor::replay(actor.replayLog());
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, ordinary.snapshot);
    auto impossible = ordinary.snapshot;
    ++impossible.players[0].dashUses;
    EXPECT_FALSE(RoomActor::restore(impossible, config));
}

TEST(RoomActorTest, InvalidControlsAndForeignMembersCannotMoveAPlayer)
{
    RoomActor actor(RoomId{7}, 9);
    auto result = actor.step(
        {member(1)},
        {{member(1), 0, 1, 0},
         {member(1), 1, 2, 0},
         {member(2), 1, 1, 0}}
    );
    EXPECT_EQ(
        result.results,
        (std::vector{
            InputStatus::Invalid,
            InputStatus::Invalid,
            InputStatus::NotMember
        })
    );
    EXPECT_EQ(result.snapshot.players[0].sequence, 0U);
}

TEST(
    RoomActorTest,
    ConflictingGroupsPrecedeValidationWithoutCollapsingMembershipIdentities
)
{
    RoomActor actor(RoomId{7}, 9);
    auto conflicts = actor.step(
        {member(1)},
        {{member(1), 0, 2, 0},
         {member(1), 0, 3, 0},
         {member(2), 1, 1, 0},
         {member(2), 1, 0, 1}}
    );
    EXPECT_EQ(
        conflicts.results,
        std::vector(4, InputStatus::Conflict)
    );
    const auto current = member(1, 2, 200);
    auto separated = actor.step(
        {current},
        {{member(1, 1, 100), 1, 1, 0},
         {current, 1, 0, 1},
         {member(1, 1, 200), 1, -1, 0}}
    );
    EXPECT_EQ(
        separated.results,
        (std::vector{
            InputStatus::NotMember,
            InputStatus::Applied,
            InputStatus::NotMember
        })
    );
    EXPECT_EQ(separated.snapshot.players[0].sequence, 1U);
    EXPECT_EQ(separated.snapshot.players[0].x, 0);
    EXPECT_EQ(separated.snapshot.players[0].y, 1);
}

TEST(
    RoomActorTest,
    ReplayCoversEmptyAndInvalidOnlyTicksAndDetectsIntermediateHashTamper
)
{
    RoomActor actor(RoomId{7}, 9);
    const auto first = actor.step({member(1)}, {}).snapshot;
    const auto second = actor
                            .step({member(1)}, {{member(1), 0, 0, 0}})
                            .snapshot;
    const auto third = actor.step({}, {}).snapshot;
    auto log = actor.replayLog();
    auto replay = RoomActor::replay(log);
    ASSERT_TRUE(replay);
    const std::vector expected{
        referenceChecksum(first, {}),
        referenceChecksum(second, {}),
        referenceChecksum(third, {})
    };
    EXPECT_EQ(replay->checksums, expected);
    log.ticks[1].checksum ^= 1;
    auto tampered = RoomActor::replay(log);
    ASSERT_FALSE(tampered);
    EXPECT_EQ(tampered.error().code, ReplayError::ChecksumMismatch);
}

TEST(
    RoomActorTest,
    ReplayHandlesMaximumSequenceWithoutWrapAndMaximumPositionWithoutOverflow
)
{
    ActorConfig config;
    config.positionLimit = INT32_MAX;
    Snapshot checkpoint{
        RoomId{7},
        9,
        0,
        0,
        {{member(1), INT32_MAX, -INT32_MAX, UINT64_MAX, 1, -1}}
    };
    checkpoint.checksum = referenceChecksum(checkpoint, config);
    auto expected = checkpoint;
    expected.tick = 1;
    expected.checksum = referenceChecksum(expected, config);
    ReplayLog maximumSequence{
        config,
        checkpoint,
        {{1,
          {member(1)},
          {{member(1), 0, 0, 0}, {member(1), UINT64_MAX, 1, -1}},
          expected.checksum}}
    };
    auto unchanged = RoomActor::replay(maximumSequence);
    ASSERT_TRUE(unchanged);
    EXPECT_EQ(unchanged->snapshot, expected);
    checkpoint.players[0].sequence = 1;
    checkpoint.checksum = referenceChecksum(checkpoint, config);
    expected = checkpoint;
    expected.tick = 1;
    expected.players[0].sequence = 2;
    expected.checksum = referenceChecksum(expected, config);
    ReplayLog maximumPosition{
        config,
        checkpoint,
        {{1, {member(1)}, {{member(1), 2, 1, -1}}, expected.checksum}}
    };
    auto clamped = RoomActor::replay(maximumPosition);
    ASSERT_TRUE(clamped);
    EXPECT_EQ(clamped->snapshot, expected);
}

TEST(
    RoomActorTest,
    RollingCheckpointRetainsExactlyBoundedTicksAndDetectsTampering
)
{
    ActorConfig config;
    config.historyTicks = 3;
    RoomActor actor(RoomId{7}, 9, config);
    for (std::uint64_t seq = 1; seq <= 10; ++seq)
        actor.step({member(1)}, {{member(1), seq, 1, 0}});
    const auto log = actor.replayLog();
    ASSERT_EQ(log.ticks.size(), 3U);
    EXPECT_EQ(log.checkpoint.tick, 7U);
    EXPECT_EQ(
        log.checkpoint.checksum,
        referenceChecksum(log.checkpoint, config)
    );
    auto replay = RoomActor::replay(log);
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->snapshot, actor.snapshot());
    ASSERT_EQ(replay->checksums.size(), 3U);
    for (std::size_t index = 0; index < 3; ++index)
        EXPECT_EQ(
            replay->checksums[index],
            log.ticks[index].checksum
        );
    auto tampered = log;
    tampered.ticks.back().inputs[0].dx = -1;
    EXPECT_FALSE(RoomActor::replay(tampered));
    tampered = log;
    tampered.checkpoint.players[0].sequence--;
    EXPECT_FALSE(RoomActor::replay(tampered));
    tampered = log;
    tampered.ticks.erase(tampered.ticks.begin());
    EXPECT_FALSE(RoomActor::replay(tampered));
    tampered = log;
    tampered.ticks[1].tick = tampered.ticks[0].tick;
    EXPECT_FALSE(RoomActor::replay(tampered));
}

TEST(RoomActorTest, ReplayRejectsInvalidCheckpointAndTickOverflow)
{
    RoomActor actor(RoomId{7}, 9);
    auto log = actor.replayLog();
    log.checkpoint.tick = UINT64_MAX;
    log.checkpoint.checksum = referenceChecksum(
        log.checkpoint,
        log.config
    );
    log.ticks.push_back({0, {}, {}, 0});
    EXPECT_FALSE(RoomActor::replay(log));
    log = actor.replayLog();
    log.checkpoint.incarnation = 0;
    log.checkpoint.checksum = referenceChecksum(
        log.checkpoint,
        log.config
    );
    EXPECT_FALSE(RoomActor::replay(log));
    log = actor.replayLog();
    log.checkpoint.players = {{member(1), 1, 0, 0, 0, 0}};
    log.checkpoint.checksum = referenceChecksum(
        log.checkpoint,
        log.config
    );
    EXPECT_FALSE(RoomActor::replay(log));
}

TEST(
    RoomActorTest, TickResultOwnsCanonicalCutoffAfterJournalRollsOver
)
{
    ActorConfig config;
    config.historyTicks = 1;
    RoomActor actor(RoomId{7}, 9, config);
    const auto checkpoint = actor.snapshot();
    auto first = actor.step(
        {member(2), member(1)},
        {{member(2), 0, 2, 0},
         {member(1), 1, -1, 0},
         {member(1), 1, -1, 0}}
    );
    EXPECT_EQ(first.record.tick, first.snapshot.tick);
    EXPECT_EQ(first.record.checksum, first.snapshot.checksum);
    EXPECT_EQ(
        first.record.members,
        (std::vector{member(1), member(2)})
    );
    EXPECT_EQ(
        first.record.inputs,
        (std::vector<Input>{
            {member(1), 1, -1, 0},
            {member(1), 1, -1, 0},
            {member(2), 0, 2, 0}
        })
    );
    actor.step({}, {});
    EXPECT_EQ(actor.replayLog().checkpoint.tick, 1U);
    ReplayLog archived{config, checkpoint, {first.record}};
    auto replayed = RoomActor::replay(archived);
    ASSERT_TRUE(replayed);
    EXPECT_EQ(replayed->snapshot, first.snapshot);
}

TEST(
    RoomActorTest,
    FullArchiveReplaysBeyondRollingHistoryWithEveryTickChecksum
)
{
    ActorConfig config;
    config.historyTicks = 2;
    RoomActor actor(RoomId{7}, 9, config);
    ReplayLog archive{config, actor.snapshot(), {}};
    std::vector<std::uint64_t> expected;
    std::uint64_t sequence = 0;
    for (std::uint64_t tick = 1; tick <= 12; ++tick)
    {
        std::vector<Input> inputs;
        if (tick % 3)
            inputs.push_back({member(1), ++sequence, 1, -1});
        auto result = actor.step({member(1)}, std::move(inputs));
        expected.push_back(result.snapshot.checksum);
        archive.ticks.push_back(std::move(result.record));
    }
    EXPECT_EQ(actor.replayLog().ticks.size(), 2U);
    EXPECT_EQ(actor.replayLog().checkpoint.tick, 10U);
    auto replayed = RoomActor::replay(archive);
    ASSERT_TRUE(replayed);
    EXPECT_EQ(replayed->checksums, expected);
    EXPECT_EQ(replayed->snapshot, actor.snapshot());
}

TEST(RoomActorTest, CheckpointDesyncReportsAbsoluteTickAndBothHashes)
{
    ActorConfig config;
    config.historyTicks = 2;
    RoomActor actor(RoomId{7}, 9, config);
    for (std::uint64_t sequence = 1; sequence <= 5; ++sequence)
        actor.step({member(1)}, {{member(1), sequence, 1, 0}});
    auto log = actor.replayLog();
    ASSERT_EQ(log.checkpoint.tick, 3U);
    const auto actual = log.checkpoint.checksum;
    log.checkpoint.checksum ^= 1;
    auto replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    const auto& failure = replayed.error();
    EXPECT_EQ(failure.code, ReplayError::ChecksumMismatch);
    EXPECT_EQ(failure.tick, 3U);
    EXPECT_EQ(failure.expectedChecksum, log.checkpoint.checksum);
    EXPECT_EQ(failure.actualChecksum, actual);
    EXPECT_NE(failure.reason.find("checkpoint"), std::string::npos);
}

TEST(RoomActorTest, FirstInputDesyncPrecedesLaterMalformedRecord)
{
    ActorConfig config;
    config.historyTicks = 4;
    RoomActor actor(RoomId{7}, 9, config);
    for (std::uint64_t sequence = 1; sequence <= 8; ++sequence)
        actor.step({member(1)}, {{member(1), sequence, 1, 0}});
    auto log = actor.replayLog();
    ASSERT_EQ(log.checkpoint.tick, 4U);
    log.ticks[1].inputs[0].dx = -1;
    log.ticks.back().tick = 0;
    auto expectedActual = log.checkpoint;
    expectedActual.tick = 6;
    expectedActual.players[0].sequence = 6;
    expectedActual.players[0].lastDx = -1;
    // Tick five adds one, then the modified tick six subtracts one.
    expectedActual.checksum = referenceChecksum(
        expectedActual,
        config
    );
    auto replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    const auto& failure = replayed.error();
    EXPECT_EQ(failure.code, ReplayError::ChecksumMismatch);
    EXPECT_EQ(failure.tick, 6U);
    EXPECT_EQ(failure.expectedChecksum, log.ticks[1].checksum);
    EXPECT_EQ(failure.actualChecksum, expectedActual.checksum);
    EXPECT_FALSE(failure.reason.empty());
}

TEST(
    RoomActorTest,
    ZeroExpectedHashIsPresentAndLocatesFirstMismatchedTick
)
{
    RoomActor actor(RoomId{7}, 9);
    actor.step({member(1)}, {});
    actor.step({member(1)}, {{member(1), 0, 0, 0}});
    actor.step({}, {});
    auto log = actor.replayLog();
    const auto actual = log.ticks[1].checksum;
    log.ticks[1].checksum = 0;
    log.ticks[2].checksum ^= 1;
    auto replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    const auto& failure = replayed.error();
    EXPECT_EQ(failure.code, ReplayError::ChecksumMismatch);
    EXPECT_EQ(failure.tick, 2U);
    ASSERT_TRUE(failure.expectedChecksum);
    EXPECT_EQ(*failure.expectedChecksum, 0U);
    EXPECT_EQ(failure.actualChecksum, actual);
}

TEST(RoomActorTest, InvalidConfigAndCheckpointAreNotReportedAsDesync)
{
    ActorConfig config;
    config.historyTicks = 1;
    RoomActor actor(RoomId{7}, 9, config);
    actor.step({member(1)}, {});
    actor.step({member(1)}, {});
    auto log = actor.replayLog();
    ASSERT_EQ(log.checkpoint.tick, 1U);
    log.config.positionLimit = 0;
    auto replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 1U);
    EXPECT_FALSE(replayed.error().expectedChecksum);
    EXPECT_FALSE(replayed.error().actualChecksum);
    EXPECT_FALSE(replayed.error().reason.empty());
    log = actor.replayLog();
    log.checkpoint.players[0].x = config.positionLimit + 1;
    replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 1U);
    EXPECT_FALSE(replayed.error().expectedChecksum);
    EXPECT_FALSE(replayed.error().actualChecksum);
}

TEST(
    RoomActorTest,
    MalformedTickUsesExpectedAbsoluteTickWithoutHashValues
)
{
    ActorConfig config;
    config.historyTicks = 2;
    RoomActor actor(RoomId{7}, 9, config);
    for (std::uint64_t tick = 0; tick < 6; ++tick)
        actor.step({}, {});
    auto log = actor.replayLog();
    ASSERT_EQ(log.checkpoint.tick, 4U);
    log.ticks[1].tick = 900;
    auto replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 6U);
    EXPECT_FALSE(replayed.error().expectedChecksum);
    EXPECT_FALSE(replayed.error().actualChecksum);
    EXPECT_FALSE(replayed.error().reason.empty());
    log = actor.replayLog();
    log.checkpoint.tick = UINT64_MAX;
    log.checkpoint.checksum = referenceChecksum(
        log.checkpoint,
        config
    );
    log.ticks = {{0, {}, {}, 0}};
    replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, UINT64_MAX);
}

TEST(RoomActorTest, MalformedCanonicalRecordWinsOverItsHashMismatch)
{
    RoomActor actor(RoomId{7}, 9);
    actor.step({member(1), member(2)}, {});
    actor.step(
        {member(1), member(2)},
        {{member(1), 1, 1, 0}, {member(2), 1, 0, 1}}
    );
    auto original = actor.replayLog();
    auto log = original;
    std::reverse(
        log.ticks[1].inputs.begin(),
        log.ticks[1].inputs.end()
    );
    log.ticks[1].checksum ^= 1;
    auto replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 2U);
    EXPECT_FALSE(replayed.error().expectedChecksum);
    EXPECT_FALSE(replayed.error().actualChecksum);
    log = original;
    log.ticks[1].members[1] = log.ticks[1].members[0];
    replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 2U);
    log = original;
    log.config.maxInputsPerTick = 1;
    replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 2U);
    log = original;
    log.config.maxMembers = 1;
    log.checkpoint.checksum = referenceChecksum(
        log.checkpoint,
        log.config
    );
    replayed = RoomActor::replay(log);
    ASSERT_FALSE(replayed);
    EXPECT_EQ(replayed.error().code, ReplayError::InvalidLog);
    EXPECT_EQ(replayed.error().tick, 1U);
}

TEST(RoomActorTest, ForeignOwnerAccessRejectsBeforeMutation)
{
    RoomActor actor(RoomId{7}, 9);
    std::thread foreign(
        [&]
        {
            EXPECT_THROW(actor.snapshot(), std::logic_error);
            EXPECT_THROW(actor.replayLog(), std::logic_error);
            EXPECT_THROW(actor.step({}, {}), std::logic_error);
        }
    );
    foreign.join();
    EXPECT_EQ(actor.snapshot().tick, 0U);
}

TEST(
    RoomActorPropertyTest,
    FixedSeedLogsMatchIndependentModelAcrossRosterAndArrivalPermutations
)
{
    for (std::uint32_t seed = 0; seed < 32; ++seed)
    {
        SCOPED_TRACE(testing::Message() << "seed=" << seed);
        ActorConfig config;
        config.historyTicks = 7;
        config.positionLimit = 4;
        RoomActor actor(RoomId{7}, 9, config),
            permuted(RoomId{7}, 9, config);
        ReferenceRoom oracle;
        std::mt19937 random(0x2000U + seed);
        std::map<std::uint64_t, std::uint64_t> epochs{
            {1, 1},
            {2, 1},
            {3, 1},
            {4, 1}
        };
        for (std::uint64_t tick = 1; tick <= 1000; ++tick)
        {
            SCOPED_TRACE(testing::Message() << "tick=" << tick);
            std::vector<Member> roster;
            for (std::uint64_t p = 1; p <= 4; ++p)
            {
                if (random() % 31 == 0)
                    ++epochs[p];
                if (random() % 9 != 0)
                    roster.push_back(member(p, epochs[p]));
            }
            std::vector<Input> inputs;
            for (const auto& m : roster)
            {
                const auto old = oracle.players.find(
                    m.playerId.value()
                );
                const auto sequence = old != oracle.players.end() &&
                                              old->second.member == m
                                          ? old->second.sequence
                                          : 0;
                const auto next = sequence + 1;
                const auto dx = static_cast<std::int32_t>(
                                    random() % 3
                                ) -
                                1;
                const auto dy = static_cast<std::int32_t>(
                                    random() % 3
                                ) -
                                1;
                inputs.push_back({m, next, dx, dy});
                if (random() % 3 == 0)
                    inputs.push_back(inputs.back());
                if (random() % 5 == 0)
                    inputs.push_back({m, next, dx == 1 ? -1 : 1, dy});
                if (random() % 3 == 0)
                    inputs.push_back({m, next + 1, 0, 1});
                if (random() % 7 == 0)
                    inputs.push_back({m, next + 3, 1, 0});
            }
            auto expected = oracle.step(roster, inputs, config, tick);
            auto result = actor.step(roster, inputs);
            std::shuffle(roster.begin(), roster.end(), random);
            std::shuffle(inputs.begin(), inputs.end(), random);
            auto reordered = permuted.step(roster, inputs);
            EXPECT_EQ(result.snapshot, expected);
            EXPECT_EQ(reordered.snapshot, expected);
            const auto log = actor.replayLog();
            EXPECT_LE(log.ticks.size(), config.historyTicks);
            if (tick % 37 == 0)
            {
                auto replay = RoomActor::replay(log);
                ASSERT_TRUE(replay);
                EXPECT_EQ(replay->snapshot, expected);
            }
        }
    }
}
} // namespace
