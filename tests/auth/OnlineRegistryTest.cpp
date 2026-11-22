#include "lobby/OnlineRegistry.h"

#include <atomic>
#include <barrier>
#include <chrono>
#include <limits>
#include <memory>
#include <stdexcept>
#include <thread>

#include <gtest/gtest.h>

namespace service::gateway
{
namespace
{
using namespace std::chrono_literals;
using arena::domain::PlayerId;
using arena::domain::RoomId;
using service::auth::AuthError;
using service::auth::JwtConfig;
using service::auth::JwtTokens;
using service::auth::TokenClaims;

class OnlineRegistryPresenceTest : public ::testing::Test
{
protected:
    std::atomic<std::int64_t> steadyMilliseconds{0};
    std::atomic<std::int64_t> wallSeconds{1700000000};
    std::shared_ptr<service::lobby::OnlineRegistry> registry;
    std::unique_ptr<JwtTokens> tokens;

    service::lobby::OnlineRegistryConfig configuration()
    {
        service::lobby::OnlineRegistryConfig config;
        config.grace = 100ms;
        config.now = [this]
        {
            return std::chrono::steady_clock::time_point{} +
                   std::chrono::milliseconds(
                       steadyMilliseconds.load()
                   );
        };
        return config;
    }

    JwtConfig tokenConfiguration()
    {
        JwtConfig config;
        config.key = "0123456789abcdef0123456789abcdef";
        config.now = [this] { return wallSeconds.load(); };
        return config;
    }

    void SetUp() override
    {
        tokens = std::make_unique<JwtTokens>(tokenConfiguration());
        registry = std::make_shared<service::lobby::OnlineRegistry>(
            configuration()
        );
    }

    void TearDown() override
    {
        registry->shutdown();
    }

    std::expected<service::lobby::SessionGrant, AuthError> login(
        std::uint64_t player = 1,
        std::uint64_t connection = 1,
        std::function<void()> kick = [] {}
    )
    {
        return registry->install(
            PlayerId{player},
            connection,
            {},
            *tokens,
            std::move(kick)
        );
    }

    TokenClaims claims(const service::lobby::SessionGrant& grant)
    {
        return tokens->verify(grant.token).value();
    }
};

TEST_F(OnlineRegistryPresenceTest, RejectsInvalidConfiguration)
{
    auto config = configuration();
    config.maxPlayers = 0;
    EXPECT_THROW(
        service::lobby::OnlineRegistry{config},
        std::invalid_argument
    );
    config = configuration();
    config.maxRooms = 0;
    EXPECT_THROW(
        service::lobby::OnlineRegistry{config},
        std::invalid_argument
    );
    config = configuration();
    config.maxRoomMembers = 0;
    EXPECT_THROW(
        service::lobby::OnlineRegistry{config},
        std::invalid_argument
    );
    for (const auto grace :
         {0ms,
          -1ms,
          std::chrono::duration_cast<std::chrono::milliseconds>(1h) +
              1ms})
    {
        config = configuration();
        config.grace = grace;
        EXPECT_THROW(
            service::lobby::OnlineRegistry{config},
            std::invalid_argument
        );
    }
    config = configuration();
    config.now = {};
    EXPECT_THROW(
        service::lobby::OnlineRegistry{config},
        std::invalid_argument
    );
}

TEST_F(
    OnlineRegistryPresenceTest,
    JwtRecoveryPreservesSessionAndRoomButRotatesEpoch
)
{
    auto original = login();
    ASSERT_TRUE(original);
    ASSERT_TRUE(
        registry->joinRoom(original->lease->binding, RoomId{42})
    );
    const auto oldClaims = claims(*original);
    original->lease->release();
    steadyMilliseconds = 99;
    auto resumed = registry->install(
        PlayerId{1},
        2,
        oldClaims,
        *tokens,
        [] {}
    );
    ASSERT_TRUE(resumed);
    EXPECT_TRUE(resumed->resumed);
    EXPECT_EQ(
        resumed->snapshot.sessionId,
        original->snapshot.sessionId
    );
    EXPECT_EQ(resumed->snapshot.roomId, RoomId{42});
    EXPECT_EQ(
        resumed->snapshot.presence,
        service::lobby::Presence::Online
    );
    EXPECT_EQ(resumed->snapshot.connectionId, 2u);
    EXPECT_FALSE(resumed->snapshot.graceDeadline);
    EXPECT_GT(resumed->snapshot.epoch, original->snapshot.epoch);
    EXPECT_NE(resumed->token, original->token);
    EXPECT_FALSE(original->lease->current());
    original->lease->release();
    steadyMilliseconds = 200;
    EXPECT_EQ(registry->sweep(), 0u);
    ASSERT_EQ(registry->roomMembers(RoomId{42}).size(), 1u);
    EXPECT_TRUE(resumed->lease->current());
    EXPECT_EQ(registry->activeCount(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    OnlineTakeoverPreservesLogicalSessionAndKicksUnlocked
)
{
    bool kicked = false;
    auto first = login(
        1,
        1,
        [&]
        {
            kicked = true;
            EXPECT_EQ(registry->retainedCount(), 1u);
        }
    );
    ASSERT_TRUE(first);
    ASSERT_TRUE(registry->joinRoom(first->lease->binding, RoomId{7}));
    auto second = registry->install(
        PlayerId{1},
        2,
        claims(*first),
        *tokens,
        [] {}
    );
    ASSERT_TRUE(second);
    EXPECT_TRUE(kicked);
    EXPECT_EQ(second->snapshot.sessionId, first->snapshot.sessionId);
    EXPECT_EQ(second->snapshot.roomId, RoomId{7});
    EXPECT_FALSE(first->lease->current());
    first->lease->release();
    EXPECT_EQ(registry->activeCount(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    RoomEpochFencesReentryButSurvivesJwtRecovery
)
{
    auto original = login();
    ASSERT_TRUE(original);
    EXPECT_EQ(original->snapshot.roomEpoch, 0u);
    const auto binding = original->lease->binding;
    auto joined = registry->joinRoom(binding, RoomId{7});
    ASSERT_TRUE(joined);
    EXPECT_EQ(joined->session.roomEpoch, 1u);
    const auto epoch = [](const auto& result)
    {
        EXPECT_TRUE(result);
        return result ? result->session.roomEpoch : 0;
    };
    EXPECT_EQ(epoch(registry->joinRoom(binding, RoomId{7})), 1u);
    EXPECT_EQ(epoch(registry->joinRoom(binding, RoomId{8})), 2u);
    EXPECT_EQ(epoch(registry->leaveRoom(binding)), 3u);
    EXPECT_EQ(epoch(registry->leaveRoom(binding)), 3u);
    EXPECT_EQ(epoch(registry->joinRoom(binding, RoomId{7})), 4u);
    original->lease->release();
    const auto detached = registry->snapshot(PlayerId{1});
    ASSERT_TRUE(detached);
    EXPECT_EQ(detached->roomEpoch, 4u);
    auto recovered = registry->install(
        PlayerId{1},
        2,
        claims(*original),
        *tokens,
        [] {}
    );
    ASSERT_TRUE(recovered);
    EXPECT_EQ(
        recovered->snapshot.sessionId,
        original->snapshot.sessionId
    );
    EXPECT_EQ(recovered->snapshot.roomId, RoomId{7});
    EXPECT_EQ(recovered->snapshot.roomEpoch, 4u);
    original->lease->release();
    const auto current = registry->snapshot(PlayerId{1});
    ASSERT_TRUE(current);
    EXPECT_EQ(current->roomEpoch, 4u);
    auto replaced = login(1, 3);
    ASSERT_TRUE(replaced);
    EXPECT_NE(
        replaced->snapshot.sessionId,
        recovered->snapshot.sessionId
    );
    EXPECT_FALSE(replaced->snapshot.roomId);
    EXPECT_EQ(replaced->snapshot.roomEpoch, 0u);
    EXPECT_EQ(
        epoch(
            registry->joinRoom(replaced->lease->binding, RoomId{7})
        ),
        1u
    );
}

TEST_F(
    OnlineRegistryPresenceTest, DetachIsVisibleAndRetainsItsRoomSlot
)
{
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{7}));
    alice->lease->release();
    const auto aliceState = registry->snapshot(PlayerId{1});
    ASSERT_TRUE(aliceState);
    EXPECT_EQ(
        aliceState->presence,
        service::lobby::Presence::Detached
    );
    EXPECT_EQ(aliceState->connectionId, 0u);
    ASSERT_TRUE(aliceState->graceDeadline);
    EXPECT_EQ(
        *aliceState->graceDeadline,
        std::chrono::steady_clock::time_point{} + 100ms
    );
    const auto state = registry->state(bob->lease->binding);
    ASSERT_TRUE(state);
    ASSERT_EQ(state->members.size(), 2u);
    EXPECT_EQ(
        state->members[0].presence,
        service::lobby::Presence::Detached
    );
    EXPECT_EQ(
        state->members[1].presence,
        service::lobby::Presence::Online
    );
    EXPECT_EQ(registry->activeCount(), 1u);
    EXPECT_EQ(registry->retainedCount(), 2u);
    EXPECT_EQ(
        registry->state(alice->lease->binding).error(),
        service::lobby::OnlineError::NotCurrent
    );
}

TEST_F(OnlineRegistryPresenceTest, RepeatedDetachNeverExtendsGrace)
{
    auto grant = login();
    ASSERT_TRUE(grant);
    grant->lease->release();
    const auto deadline = registry->snapshot(PlayerId{1})
                              ->graceDeadline;
    steadyMilliseconds = 75;
    grant->lease->release();
    registry->detach(grant->lease->binding);
    EXPECT_EQ(
        registry->snapshot(PlayerId{1})->graceDeadline,
        deadline
    );
    steadyMilliseconds = 100;
    EXPECT_EQ(registry->retainedCount(), 1u);
    EXPECT_EQ(registry->sweep(), 1u);
    EXPECT_EQ(registry->retainedCount(), 0u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    ExactGraceDeadlineRejectsResumeBeforeMaintenance
)
{
    auto grant = login();
    ASSERT_TRUE(grant);
    const auto credential = claims(*grant);
    ASSERT_TRUE(registry->joinRoom(grant->lease->binding, RoomId{7}));
    grant->lease->release();
    steadyMilliseconds = 100;
    auto resumed = registry->install(
        PlayerId{1},
        2,
        credential,
        *tokens,
        [] {}
    );
    ASSERT_FALSE(resumed);
    EXPECT_EQ(resumed.error(), AuthError::Superseded);
    EXPECT_EQ(registry->retainedCount(), 0u);
    EXPECT_EQ(registry->roomCount(), 0u);
    EXPECT_TRUE(registry->roomMembers(RoomId{7}).empty());
}

TEST_F(
    OnlineRegistryPresenceTest,
    SweepReclaimsWithoutAnyNetworkQueryOrNewLogin
)
{
    auto grant = login();
    ASSERT_TRUE(grant);
    ASSERT_TRUE(registry->joinRoom(grant->lease->binding, RoomId{7}));
    grant->lease->release();
    steadyMilliseconds = 101;
    EXPECT_EQ(registry->retainedCount(), 1u);
    EXPECT_EQ(registry->roomCount(), 1u);
    EXPECT_EQ(registry->sweep(), 1u);
    EXPECT_EQ(registry->retainedCount(), 0u);
    EXPECT_EQ(registry->roomCount(), 0u);
    EXPECT_EQ(registry->sweep(), 0u);
    grant->lease->release();
    EXPECT_EQ(registry->retainedCount(), 0u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    ExpiredQueriesNeverExposeOrAuthorizeDanglingMembers
)
{
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{7}));
    alice->lease->release();
    steadyMilliseconds = 100;
    auto observed = registry->state(bob->lease->binding);
    ASSERT_TRUE(observed);
    ASSERT_EQ(observed->members.size(), 1u);
    EXPECT_EQ(observed->members[0].playerId, PlayerId{2});
    EXPECT_FALSE(registry->snapshot(PlayerId{1}));
    EXPECT_EQ(
        registry->joinRoom(alice->lease->binding, RoomId{8}).error(),
        service::lobby::OnlineError::NotCurrent
    );
    EXPECT_EQ(registry->retainedCount(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    PlayerQueriesDoNotSweepUnrelatedExpiredRooms
)
{
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{8}));
    bob->lease->release();
    steadyMilliseconds = 100;
    ASSERT_TRUE(registry->snapshot(PlayerId{1}));
    ASSERT_TRUE(registry->state(alice->lease->binding));
    EXPECT_EQ(registry->roomMembers(RoomId{7}).size(), 1u);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{9}));
    ASSERT_TRUE(registry->leaveRoom(alice->lease->binding));
    auto charlie = login(3, 3);
    ASSERT_TRUE(charlie);
    EXPECT_EQ(registry->retainedCount(), 3u);
    EXPECT_EQ(registry->roomCount(), 1u);
    EXPECT_EQ(registry->sweep(), 1u);
    EXPECT_EQ(registry->retainedCount(), 2u);
    EXPECT_EQ(registry->roomCount(), 0u);
}

TEST_F(
    OnlineRegistryPresenceTest, HotPathsNeverReadUnrelatedPlayerClocks
)
{
    std::size_t unrelatedReads = 0;
    auto config = tokenConfiguration();
    config.now = [&]
    {
        ++unrelatedReads;
        return wallSeconds.load();
    };
    const JwtTokens otherTokens(config);
    auto alice = login(1, 1);
    auto bob = registry
                   ->install(PlayerId{2}, 2, {}, otherTokens, [] {});
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{8}));
    unrelatedReads = 0;
    EXPECT_TRUE(registry->snapshot(PlayerId{1}));
    EXPECT_TRUE(registry->state(alice->lease->binding));
    EXPECT_EQ(registry->roomMembers(RoomId{7}).size(), 1u);
    EXPECT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{9}));
    EXPECT_TRUE(registry->leaveRoom(alice->lease->binding));
    EXPECT_TRUE(login(3, 3));
    EXPECT_EQ(unrelatedReads, 0u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    RelevantRosterExpiryReclaimsCapacityBeforeJoin
)
{
    auto config = configuration();
    config.maxRooms = 1;
    config.maxRoomMembers = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        config
    );
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{7}));
    bob->lease->release();
    steadyMilliseconds = 100;
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    EXPECT_EQ(registry->retainedCount(), 1u);
    EXPECT_EQ(registry->roomCount(), 1u);
    ASSERT_EQ(registry->roomMembers(RoomId{7}).size(), 1u);
    EXPECT_EQ(
        registry->roomMembers(RoomId{7})[0].playerId,
        PlayerId{1}
    );
}

TEST_F(
    OnlineRegistryPresenceTest,
    RoomAndPlayerCapacityPressureMayRunFullReclamation
)
{
    auto config = configuration();
    config.maxPlayers = 2;
    config.maxRooms = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        config
    );
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{7}));
    bob->lease->release();
    steadyMilliseconds = 100;
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{9}));
    EXPECT_EQ(registry->retainedCount(), 1u);
    EXPECT_TRUE(registry->roomMembers(RoomId{7}).empty());
    auto charlie = login(3, 3);
    ASSERT_TRUE(charlie);
    charlie->lease->release();
    steadyMilliseconds = 200;
    auto david = login(4, 4);
    ASSERT_TRUE(david);
    EXPECT_EQ(registry->retainedCount(), 2u);
    EXPECT_FALSE(registry->snapshot(PlayerId{3}));
}

TEST_F(
    OnlineRegistryPresenceTest,
    AdvancingWallClockDuringRosterPruneCannotReuseErasedEntry
)
{
    std::size_t reads = 0;
    bool advance = false;
    auto config = tokenConfiguration();
    config.now = [&]
    {
        const auto late = advance && ++reads > 2;
        return wallSeconds.load() + (late ? 300 : 0);
    };
    const JwtTokens movingClock(config);
    auto alice = registry->install(
        PlayerId{1},
        1,
        {},
        movingClock,
        [] {}
    );
    ASSERT_TRUE(alice);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    advance = true;
    EXPECT_EQ(
        registry->state(alice->lease->binding).error(),
        service::lobby::OnlineError::NotCurrent
    );
    EXPECT_EQ(registry->retainedCount(), 0u);
    EXPECT_EQ(registry->roomCount(), 0u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    PasswordReplacementCreatesFreshSessionAndRemovesOldRoom
)
{
    auto old = login();
    ASSERT_TRUE(old);
    ASSERT_TRUE(registry->joinRoom(old->lease->binding, RoomId{7}));
    auto replacement = login(1, 2);
    ASSERT_TRUE(replacement);
    EXPECT_FALSE(replacement->resumed);
    EXPECT_NE(
        replacement->snapshot.sessionId,
        old->snapshot.sessionId
    );
    EXPECT_FALSE(replacement->snapshot.roomId);
    EXPECT_EQ(registry->roomCount(), 0u);
    old->lease->release();
    EXPECT_TRUE(replacement->lease->current());
    EXPECT_EQ(registry->activeCount(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    FailedTokenIssuePreservesPreviousValidSessionAndRoom
)
{
    auto old = login();
    ASSERT_TRUE(old);
    ASSERT_TRUE(registry->joinRoom(old->lease->binding, RoomId{7}));
    auto config = tokenConfiguration();
    config.now = [] { return -1; };
    const JwtTokens unavailable(config);
    auto failed = registry->install(
        PlayerId{1},
        2,
        {},
        unavailable,
        [] {}
    );
    ASSERT_FALSE(failed);
    EXPECT_EQ(failed.error(), AuthError::Unavailable);
    EXPECT_TRUE(old->lease->current());
    const auto state = registry->state(old->lease->binding);
    ASSERT_TRUE(state);
    EXPECT_EQ(state->session.sessionId, old->snapshot.sessionId);
    EXPECT_EQ(state->session.roomId, RoomId{7});
    EXPECT_EQ(state->members.size(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    WrongPlayerEpochAndExpiryCannotReplaceCurrentBinding
)
{
    auto grant = login();
    ASSERT_TRUE(grant);
    const auto good = claims(*grant);
    for (const auto bad :
         {TokenClaims{PlayerId{2}, good.epoch, good.expiresAt},
          TokenClaims{PlayerId{1}, good.epoch + 1, good.expiresAt},
          TokenClaims{PlayerId{1}, good.epoch, good.expiresAt + 1}})
    {
        EXPECT_EQ(
            registry->install(PlayerId{1}, 2, bad, *tokens, [] {})
                .error(),
            AuthError::Superseded
        );
        EXPECT_TRUE(grant->lease->current());
    }
    EXPECT_EQ(registry->activeCount(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    ExpiredJwtReclaimsOnlineRoomAndKicksOutsideMutex
)
{
    std::size_t kicks = 0;
    auto grant = login(
        1,
        1,
        [&]
        {
            ++kicks;
            EXPECT_EQ(registry->retainedCount(), 0u);
            EXPECT_EQ(registry->roomCount(), 0u);
        }
    );
    ASSERT_TRUE(grant);
    ASSERT_TRUE(registry->joinRoom(grant->lease->binding, RoomId{7}));
    wallSeconds += 300;
    EXPECT_FALSE(grant->lease->current());
    EXPECT_EQ(registry->activeCount(), 0u);
    EXPECT_EQ(registry->sweep(), 1u);
    EXPECT_EQ(kicks, 1u);
    EXPECT_EQ(registry->retainedCount(), 0u);
    EXPECT_EQ(registry->roomCount(), 0u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    CapacityCountsDetachedPlayersAndRejectedMoveKeepsOldRoom
)
{
    auto config = configuration();
    config.maxPlayers = 2;
    config.maxRooms = 2;
    config.maxRoomMembers = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        config
    );
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{8}));
    alice->lease->release();
    EXPECT_EQ(login(3, 3).error(), AuthError::Unavailable);
    auto resumed = registry->install(
        PlayerId{1},
        3,
        claims(*alice),
        *tokens,
        [] {}
    );
    ASSERT_TRUE(resumed);
    EXPECT_EQ(
        registry->joinRoom(resumed->lease->binding, RoomId{8})
            .error(),
        service::lobby::OnlineError::RoomFull
    );
    EXPECT_EQ(
        registry->state(resumed->lease->binding)->session.roomId,
        RoomId{7}
    );
    EXPECT_EQ(registry->roomMembers(RoomId{7}).size(), 1u);
    EXPECT_EQ(registry->roomMembers(RoomId{8}).size(), 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    RoomMovesAndLeavesPreserveOneAuthoritativeMemberIndex
)
{
    auto config = configuration();
    config.maxRooms = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        config
    );
    auto alice = login(1, 1);
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    EXPECT_EQ(
        registry->joinRoom(bob->lease->binding, RoomId{8}).error(),
        service::lobby::OnlineError::Capacity
    );
    EXPECT_FALSE(
        registry->state(bob->lease->binding)->session.roomId
    );
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{8}));
    EXPECT_TRUE(registry->roomMembers(RoomId{7}).empty());
    EXPECT_EQ(registry->roomCount(), 1u);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{8}));
    EXPECT_EQ(registry->roomMembers(RoomId{8}).size(), 1u);
    ASSERT_TRUE(registry->leaveRoom(alice->lease->binding));
    ASSERT_TRUE(registry->leaveRoom(alice->lease->binding));
    EXPECT_EQ(registry->roomCount(), 0u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    StaleBindingsCannotReadMoveOrRemoveRecoveredMembers
)
{
    auto old = login();
    ASSERT_TRUE(old);
    ASSERT_TRUE(registry->joinRoom(old->lease->binding, RoomId{7}));
    auto resumed = registry->install(
        PlayerId{1},
        2,
        claims(*old),
        *tokens,
        [] {}
    );
    ASSERT_TRUE(resumed);
    EXPECT_EQ(
        registry->state(old->lease->binding).error(),
        service::lobby::OnlineError::NotCurrent
    );
    EXPECT_EQ(
        registry->joinRoom(old->lease->binding, RoomId{8}).error(),
        service::lobby::OnlineError::NotCurrent
    );
    EXPECT_EQ(
        registry->leaveRoom(old->lease->binding).error(),
        service::lobby::OnlineError::NotCurrent
    );
    old->lease->release();
    EXPECT_EQ(
        registry->state(resumed->lease->binding)->session.roomId,
        RoomId{7}
    );
}

TEST_F(
    OnlineRegistryPresenceTest,
    ResumeRacingExpiryCannotLeaveAHangingOrDetachedWinner
)
{
    for (int iteration = 0; iteration != 30; ++iteration)
    {
        steadyMilliseconds = 0;
        auto current = std::make_shared<
            service::lobby::OnlineRegistry>(configuration());
        auto old = current
                       ->install(PlayerId{1}, 1, {}, *tokens, [] {});
        ASSERT_TRUE(old);
        ASSERT_TRUE(
            current->joinRoom(old->lease->binding, RoomId{7})
        );
        const auto credential = claims(*old);
        old->lease->release();
        steadyMilliseconds = 99;
        std::barrier start(2);
        std::expected<service::lobby::SessionGrant, AuthError>
            recovered = std::unexpected(AuthError::Unavailable);
        std::thread resume(
            [&]
            {
                start.arrive_and_wait();
                recovered = current->install(
                    PlayerId{1},
                    2,
                    credential,
                    *tokens,
                    [] {}
                );
            }
        );
        std::thread expire(
            [&]
            {
                start.arrive_and_wait();
                steadyMilliseconds = 100;
                current->sweep();
            }
        );
        resume.join();
        expire.join();
        old->lease->release();
        current->sweep();
        if (recovered)
        {
            EXPECT_EQ(
                recovered->snapshot.sessionId,
                old->snapshot.sessionId
            );
            EXPECT_EQ(recovered->snapshot.roomId, RoomId{7});
            EXPECT_TRUE(recovered->lease->current());
            EXPECT_EQ(current->activeCount(), 1u);
            EXPECT_EQ(current->retainedCount(), 1u);
            EXPECT_EQ(current->roomMembers(RoomId{7}).size(), 1u);
        }
        else
        {
            EXPECT_EQ(recovered.error(), AuthError::Superseded);
            EXPECT_EQ(current->retainedCount(), 0u);
            EXPECT_EQ(current->roomCount(), 0u);
        }
        current->shutdown();
        EXPECT_EQ(current->retainedCount(), 0u);
        EXPECT_EQ(current->roomCount(), 0u);
    }
}

TEST_F(
    OnlineRegistryPresenceTest,
    ShutdownClearsIndexesAndRejectsLateReleaseAndInstall
)
{
    std::size_t kicks = 0;
    auto alice = login(
        1,
        1,
        [&]
        {
            ++kicks;
            EXPECT_EQ(registry->retainedCount(), 0u);
            EXPECT_EQ(registry->roomCount(), 0u);
        }
    );
    auto bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{7}));
    bob->lease->release();
    registry->shutdown();
    EXPECT_EQ(kicks, 1u);
    EXPECT_FALSE(alice->lease->current());
    EXPECT_EQ(registry->retainedCount(), 0u);
    EXPECT_EQ(registry->roomCount(), 0u);
    alice->lease->release();
    bob->lease->release();
    EXPECT_EQ(registry->sweep(), 0u);
    EXPECT_EQ(login(3, 3).error(), AuthError::Unavailable);
    registry->shutdown();
    EXPECT_EQ(kicks, 1u);
}

TEST_F(
    OnlineRegistryPresenceTest,
    RetainedSnapshotsOwnValuesAndNoTransportLifetime
)
{
    auto grant = login();
    ASSERT_TRUE(grant);
    const auto copied = grant->snapshot;
    registry->shutdown();
    registry.reset();
    EXPECT_FALSE(grant->lease->current());
    EXPECT_NO_THROW(grant->lease->release());
    EXPECT_EQ(copied.playerId, PlayerId{1});
    EXPECT_EQ(copied.presence, service::lobby::Presence::Online);
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        configuration()
    );
}

TEST_F(OnlineRegistryPresenceTest, TransportTupleMustMatchBothFences)
{
    using service::lobby::OnlineError;
    auto alice = login();
    ASSERT_TRUE(alice);
    const auto binding = alice->lease->binding;
    auto wrongConnection = binding;
    ++wrongConnection.connectionId;
    auto wrongEpoch = binding;
    ++wrongEpoch.epoch;
    for (const auto stale : {wrongConnection, wrongEpoch})
    {
        registry->detach(stale);
        const auto state = registry->state(stale);
        ASSERT_FALSE(state);
        EXPECT_EQ(state.error(), OnlineError::NotCurrent);
        const auto join = registry->joinRoom(stale, RoomId{7});
        ASSERT_FALSE(join);
        EXPECT_EQ(join.error(), OnlineError::NotCurrent);
    }
    EXPECT_EQ(
        registry->currentEpoch(binding.playerId),
        binding.epoch
    );
    EXPECT_FALSE(registry->currentEpoch(PlayerId{99}));
    EXPECT_TRUE(alice->lease->current());
    EXPECT_TRUE(registry->state(binding));
}

TEST_F(OnlineRegistryPresenceTest, ExpiredTransportReleaseSkipsGrace)
{
    const auto kicks = std::make_shared<unsigned>(0);
    auto alice = login(1, 1, [kicks] { ++*kicks; });
    ASSERT_TRUE(alice);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    const auto original = claims(*alice);

    wallSeconds = original.expiresAt;
    EXPECT_EQ(registry->activeCount(), 0U);
    EXPECT_EQ(registry->retainedCount(), 1U);
    alice->lease->release();
    EXPECT_FALSE(alice->lease->current());
    EXPECT_EQ(registry->retainedCount(), 0U);
    EXPECT_EQ(registry->roomCount(), 0U);
    EXPECT_EQ(*kicks, 0U);
    const auto resume = registry->install(
        PlayerId{1},
        2,
        original,
        *tokens,
        [] {}
    );
    ASSERT_FALSE(resume);
    EXPECT_EQ(resume.error(), AuthError::Superseded);
}

TEST_F(OnlineRegistryPresenceTest, GraceSaturatesAtSteadyClockMaximum)
{
    using Clock = std::chrono::steady_clock;
    const auto now = std::make_shared<Clock::time_point>(
        Clock::time_point::max() - 50ms
    );
    auto config = configuration();
    config.now = [now] { return *now; };
    registry = std::make_shared<service::lobby::OnlineRegistry>(config
    );
    auto alice = login();
    ASSERT_TRUE(alice);
    alice->lease->release();
    const auto detached = registry->snapshot(PlayerId{1});
    ASSERT_TRUE(detached);
    EXPECT_EQ(detached->graceDeadline, Clock::time_point::max());
    *now = Clock::time_point::max() - Clock::duration{1};
    EXPECT_EQ(registry->sweep(), 0U);
    *now = Clock::time_point::max();
    EXPECT_EQ(registry->sweep(), 1U);
    EXPECT_FALSE(registry->snapshot(PlayerId{1}));
}

TEST_F(
    OnlineRegistryPresenceTest, ExpiryCallbackCannotUndoRoomCleanup
)
{
    const auto closes = std::make_shared<unsigned>(0);
    auto alice = login(
        1,
        1,
        [this, closes]
        {
            ++*closes;
            EXPECT_EQ(registry->roomCount(), 0U);
            throw std::runtime_error(
                "transport owner can no longer post"
            );
        }
    );
    ASSERT_TRUE(alice);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    wallSeconds = claims(*alice).expiresAt;

    EXPECT_TRUE(registry->roomMembers(RoomId{7}).empty());
    EXPECT_FALSE(alice->lease->current());
    EXPECT_EQ(registry->retainedCount(), 0U);
    EXPECT_EQ(*closes, 1U);
    EXPECT_EQ(registry->sweep(), 0U);
    EXPECT_EQ(*closes, 1U);
}

TEST_F(OnlineRegistryPresenceTest, MovingSoleMemberReusesFullRoomSlot)
{
    auto config = configuration();
    config.maxRooms = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(config
    );
    auto alice = login();
    ASSERT_TRUE(alice);
    const auto binding = alice->lease->binding;
    const auto joined = registry->joinRoom(binding, RoomId{7});
    ASSERT_TRUE(joined);
    const auto previousEpoch = joined->session.roomEpoch;
    const auto bob = login(2, 2);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(registry->joinRoom(bob->lease->binding, RoomId{7}));
    const auto blocked = registry->joinRoom(binding, RoomId{8});
    ASSERT_FALSE(blocked);
    EXPECT_EQ(blocked.error(), service::lobby::OnlineError::Capacity);
    EXPECT_EQ(registry->roomMembers(RoomId{7}).size(), 2U);
    const auto unchanged = registry->state(binding);
    ASSERT_TRUE(unchanged);
    EXPECT_EQ(unchanged->session.roomEpoch, previousEpoch);
    ASSERT_TRUE(registry->leaveRoom(bob->lease->binding));

    EXPECT_FALSE(registry->finishMatch(RoomId{7}, 7));
    EXPECT_EQ(registry->roomMembers(RoomId{7}).size(), 1U);
    const auto moved = registry->joinRoom(binding, RoomId{8});
    ASSERT_TRUE(moved);
    EXPECT_EQ(moved->session.roomEpoch, previousEpoch + 1);
    EXPECT_EQ(moved->session.roomId, RoomId{8});
    EXPECT_EQ(registry->roomCount(), 1U);
    EXPECT_TRUE(registry->roomMembers(RoomId{7}).empty());
    EXPECT_EQ(registry->roomMembers(RoomId{8}).size(), 1U);
}

TEST_F(
    OnlineRegistryPresenceTest,
    InvalidVerifiedGrantPreservesLiveBinding
)
{
    auto alice = login();
    ASSERT_TRUE(alice);
    const auto original = tokens->issue(
        PlayerId{1},
        alice->snapshot.epoch + 1
    );
    ASSERT_TRUE(original);
    const auto rejected = [&](service::auth::IssuedToken grant,
                              std::function<std::int64_t()> clock)
    {
        const auto result = registry->installVerified(
            std::move(grant),
            2,
            {},
            std::move(clock),
            [] {}
        );
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), AuthError::InvalidCredentials);
        EXPECT_EQ(
            registry->currentEpoch(PlayerId{1}),
            alice->snapshot.epoch
        );
        EXPECT_TRUE(alice->lease->current());
    };
    const auto wall = [this] { return wallSeconds.load(); };
    auto invalid = *original;
    invalid.claims.epoch = 0;
    rejected(invalid, wall);
    invalid = *original;
    invalid.encoded.clear();
    rejected(invalid, wall);
    invalid = *original;
    invalid.encoded.resize(4097, 'x');
    rejected(invalid, wall);
    rejected(*original, {});

    const auto expires = original->claims.expiresAt;
    unsigned clockReads = 0;
    rejected(
        *original,
        [&] { return ++clockReads == 1 ? expires - 1 : expires; }
    );
    EXPECT_EQ(clockReads, 2U);
}

TEST_F(
    OnlineRegistryPresenceTest,
    SaturatedDirectoryAllowsExistingMatchRetry
)
{
    using service::lobby::OnlineError;
    auto config = configuration();
    config.maxRooms = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(config
    );
    auto alice = login(1, 1), bob = login(2, 2);
    ASSERT_TRUE(alice && bob);
    const std::array<service::lobby::MatchParticipant, 2>
        participants{
            {{PlayerId{1}, alice->snapshot.sessionId},
             {PlayerId{2}, bob->snapshot.sessionId}}};
    const auto rejected =
        [&](std::uint64_t id, auto members, OnlineError error)
    {
        const auto result = registry->allocateMatch(id, members);
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), error);
    };
    rejected(0, participants, OnlineError::InvalidRoom);
    auto duplicate = participants;
    duplicate[1] = duplicate[0];
    rejected(1, duplicate, OnlineError::InvalidRoom);
    auto invalidFirstRating = participants;
    invalidFirstRating[0].initialMmr = 10001;
    rejected(1, invalidFirstRating, OnlineError::InvalidRoom);
    rejected(
        UINT64_C(1) << 63,
        participants,
        OnlineError::InvalidRoom
    );
    const auto room = registry->allocateMatch(1, participants);
    ASSERT_TRUE(room);
    const auto retry = registry->allocateMatch(1, participants);
    ASSERT_TRUE(retry);
    EXPECT_EQ(retry->members, room->members);

    auto invalidRating = participants;
    invalidRating[1].initialMmr = 10001;
    rejected(1, invalidRating, OnlineError::InvalidRoom);
    registry->shutdown();
    rejected(1, participants, OnlineError::NotCurrent);
}

TEST_F(
    OnlineRegistryPresenceTest,
    MatchAllocationAtomicallyBindsSortedCohortAndRetries
)
{
    auto alice = login(1, 1), bob = login(2, 2),
         outsider = login(3, 3);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(outsider);
    const std::array<service::lobby::MatchParticipant, 2>
        participants{
            {{bob->snapshot.playerId, bob->snapshot.sessionId, 1480},
             {alice->snapshot.playerId,
              alice->snapshot.sessionId,
              1440}}
        };
    auto allocated = registry->allocateMatch(17, participants);
    ASSERT_TRUE(allocated);
    EXPECT_EQ(allocated->members[0].playerId, PlayerId{1});
    EXPECT_EQ(allocated->members[1].playerId, PlayerId{2});
    EXPECT_EQ(allocated->members[0].roomEpoch, 1U);
    EXPECT_EQ(allocated->members[0].initialMmr, 1440U);
    EXPECT_EQ(allocated->members[1].initialMmr, 1480U);
    EXPECT_NE(allocated->roomId.value() & (UINT64_C(1) << 63), 0U);
    for (const auto& grant : {alice.value(), bob.value()})
    {
        const auto state = registry->state(grant.lease->binding);
        ASSERT_TRUE(state);
        EXPECT_EQ(state->session.roomId, allocated->roomId);
        EXPECT_EQ(state->members.size(), 2U);
    }
    auto reversed = participants;
    std::swap(reversed[0], reversed[1]);
    auto retry = registry->allocateMatch(17, reversed);
    ASSERT_TRUE(retry);
    EXPECT_EQ(retry->roomId, allocated->roomId);
    EXPECT_EQ(retry->members, allocated->members);
    auto changedRating = reversed;
    changedRating[0].initialMmr += 1;
    EXPECT_FALSE(registry->allocateMatch(17, changedRating));
    auto invalidRating = reversed;
    invalidRating[0].initialMmr = 10001;
    EXPECT_FALSE(registry->allocateMatch(17, invalidRating));
    EXPECT_EQ(registry->roomCount(), 1U);
    EXPECT_FALSE(registry->allocateMatch(
        17,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{3}, outsider->snapshot.sessionId}}}
    ));
    EXPECT_FALSE(registry->snapshot(PlayerId{3})->roomId);
}

TEST_F(
    OnlineRegistryPresenceTest,
    ClientCannotReserveHijackOrEscapeManagedRoom
)
{
    auto alice = login(1, 1), bob = login(2, 2),
         outsider = login(3, 3);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(outsider);
    const auto future = registry->joinRoom(
        outsider->lease->binding,
        RoomId{(UINT64_C(1) << 63) | 45}
    );
    ASSERT_FALSE(future);
    EXPECT_EQ(
        future.error(),
        service::lobby::OnlineError::InvalidRoom
    );
    auto room = registry->allocateMatch(
        45,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    );
    ASSERT_TRUE(room);
    for (const auto& binding :
         {alice->lease->binding, outsider->lease->binding})
    {
        const auto joined = registry->joinRoom(binding, room->roomId);
        ASSERT_FALSE(joined);
        EXPECT_EQ(
            joined.error(),
            service::lobby::OnlineError::InvalidRoom
        );
    }
    EXPECT_EQ(
        registry->leaveRoom(alice->lease->binding).error(),
        service::lobby::OnlineError::InvalidRoom
    );
    EXPECT_EQ(
        registry->joinRoom(alice->lease->binding, RoomId{7}).error(),
        service::lobby::OnlineError::InvalidRoom
    );
    EXPECT_EQ(registry->roomMembers(room->roomId).size(), 2U);
    EXPECT_FALSE(registry->snapshot(PlayerId{3})->roomId);
    EXPECT_FALSE(registry->finishMatch(room->roomId, 46));
    EXPECT_TRUE(registry->finishMatch(room->roomId, 45));
    EXPECT_FALSE(registry->finishMatch(room->roomId, 45));
    EXPECT_EQ(registry->snapshot(PlayerId{1})->roomEpoch, 2U);
    EXPECT_FALSE(registry->snapshot(PlayerId{1})->roomId);
    EXPECT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
}

TEST_F(
    OnlineRegistryPresenceTest,
    DetachedCohortResumesSameAllocatedMembership
)
{
    auto alice = login(1, 1), bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    const auto resume = claims(*alice);
    alice->lease->release();
    auto room = registry->allocateMatch(
        11,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    );
    ASSERT_TRUE(room);
    EXPECT_EQ(
        registry->roomMembers(room->roomId)[0].presence,
        service::lobby::Presence::Detached
    );
    auto recovered = registry->install(
        PlayerId{1},
        3,
        resume,
        *tokens,
        [] {}
    );
    ASSERT_TRUE(recovered);
    EXPECT_EQ(
        recovered->snapshot.sessionId,
        alice->snapshot.sessionId
    );
    EXPECT_EQ(recovered->snapshot.roomId, room->roomId);
    EXPECT_EQ(
        recovered->snapshot.roomEpoch,
        room->members[0].roomEpoch
    );
    EXPECT_EQ(
        registry->managedRoom(room->roomId)->members,
        room->members
    );
}

TEST_F(
    OnlineRegistryPresenceTest,
    ExpiredParticipantCannotPartiallyBindPeer
)
{
    auto alice = login(1, 1), bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    alice->lease->release();
    steadyMilliseconds = 100;
    const auto result = registry->allocateMatch(
        12,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    );
    ASSERT_FALSE(result);
    EXPECT_EQ(
        result.error(),
        service::lobby::OnlineError::NotCurrent
    );
    EXPECT_FALSE(registry->snapshot(PlayerId{1}));
    EXPECT_FALSE(registry->snapshot(PlayerId{2})->roomId);
    EXPECT_EQ(registry->roomCount(), 0U);
}

TEST_F(
    OnlineRegistryPresenceTest,
    ManagedCohortOutlivesPresenceUntilOwnerCleanup
)
{
    auto alice = login(1, 1), bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    auto room = registry->allocateMatch(
        13,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    );
    ASSERT_TRUE(room);
    alice->lease->release();
    bob->lease->release();
    steadyMilliseconds = 100;
    EXPECT_EQ(registry->sweep(), 2U);
    EXPECT_TRUE(registry->roomMembers(room->roomId).empty());
    EXPECT_EQ(registry->roomCount(), 1U);
    const auto metadata = registry->managedRoom(room->roomId);
    ASSERT_TRUE(metadata);
    EXPECT_EQ(metadata->members, room->members);
    EXPECT_TRUE(registry->finishMatch(room->roomId, room->matchId));
    EXPECT_EQ(registry->roomCount(), 0U);
    EXPECT_FALSE(registry->managedRoom(room->roomId));
}

TEST_F(
    OnlineRegistryPresenceTest,
    OldMatchCleanupCannotClearReplacementSessionRoom
)
{
    auto alice = login(1, 1), bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    auto room = registry->allocateMatch(
        14,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    );
    ASSERT_TRUE(room);
    auto replacement = login(1, 3);
    ASSERT_TRUE(replacement);
    ASSERT_TRUE(
        registry->joinRoom(replacement->lease->binding, RoomId{7})
    );
    const auto retried = registry->allocateMatch(
        room->matchId,
        {{{PlayerId{1}, replacement->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    );
    ASSERT_FALSE(retried);
    EXPECT_EQ(
        retried.error(),
        service::lobby::OnlineError::InvalidRoom
    );
    EXPECT_TRUE(registry->finishMatch(room->roomId, room->matchId));
    EXPECT_EQ(registry->snapshot(PlayerId{1})->roomId, RoomId{7});
    EXPECT_FALSE(registry->snapshot(PlayerId{2})->roomId);
    EXPECT_EQ(registry->roomCount(), 1U);
    EXPECT_FALSE(registry->allocateMatch(
        15,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    ));
}

TEST_F(
    OnlineRegistryPresenceTest,
    RoomAndMemberLimitsRejectWholeMatchWithoutMutation
)
{
    auto settings = configuration();
    settings.maxRoomMembers = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        settings
    );
    auto alice = login(1, 1), bob = login(2, 2);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    EXPECT_EQ(
        registry
            ->allocateMatch(
                16,
                {{{PlayerId{1}, alice->snapshot.sessionId},
                  {PlayerId{2}, bob->snapshot.sessionId}}}
            )
            .error(),
        service::lobby::OnlineError::RoomFull
    );
    EXPECT_FALSE(registry->snapshot(PlayerId{1})->roomId);
    EXPECT_FALSE(registry->snapshot(PlayerId{2})->roomId);
    settings = configuration();
    settings.maxRooms = 1;
    registry = std::make_shared<service::lobby::OnlineRegistry>(
        settings
    );
    alice = login(1, 1);
    bob = login(2, 2);
    auto third = login(3, 3);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(third);
    ASSERT_TRUE(registry->joinRoom(third->lease->binding, RoomId{7}));
    EXPECT_EQ(
        registry
            ->allocateMatch(
                16,
                {{{PlayerId{1}, alice->snapshot.sessionId},
                  {PlayerId{2}, bob->snapshot.sessionId}}}
            )
            .error(),
        service::lobby::OnlineError::Capacity
    );
    EXPECT_FALSE(registry->snapshot(PlayerId{1})->roomId);
    EXPECT_FALSE(registry->snapshot(PlayerId{2})->roomId);
    ASSERT_TRUE(registry->leaveRoom(third->lease->binding));
    EXPECT_TRUE(registry->allocateMatch(
        16,
        {{{PlayerId{1}, alice->snapshot.sessionId},
          {PlayerId{2}, bob->snapshot.sessionId}}}
    ));
}

TEST_F(
    OnlineRegistryPresenceTest,
    CompetingAllocationsCannotSplitOneParticipant
)
{
    auto alice = login(1, 1), bob = login(2, 2),
         charlie = login(3, 3);
    ASSERT_TRUE(alice);
    ASSERT_TRUE(bob);
    ASSERT_TRUE(charlie);
    std::barrier gate(3);
    std::optional<std::expected<
        service::lobby::ManagedRoom,
        service::lobby::OnlineError>>
        first, second;
    std::thread left(
        [&]
        {
            gate.arrive_and_wait();
            first.emplace(registry->allocateMatch(
                21,
                {{{PlayerId{1}, alice->snapshot.sessionId},
                  {PlayerId{2}, bob->snapshot.sessionId}}}
            ));
        }
    );
    std::thread right(
        [&]
        {
            gate.arrive_and_wait();
            second.emplace(registry->allocateMatch(
                22,
                {{{PlayerId{1}, alice->snapshot.sessionId},
                  {PlayerId{3}, charlie->snapshot.sessionId}}}
            ));
        }
    );
    gate.arrive_and_wait();
    left.join();
    right.join();
    ASSERT_TRUE(first);
    ASSERT_TRUE(second);
    ASSERT_NE(first->has_value(), second->has_value());
    const auto& winner = first->has_value() ? first->value()
                                            : second->value();
    EXPECT_EQ(registry->roomMembers(winner.roomId).size(), 2U);
    EXPECT_EQ(registry->snapshot(PlayerId{1})->roomId, winner.roomId);
    EXPECT_EQ(registry->roomCount(), 1U);
    EXPECT_TRUE(registry->finishMatch(winner.roomId, winner.matchId));
    for (const auto id : {1, 2, 3})
        EXPECT_FALSE(
            registry
                ->snapshot(PlayerId{static_cast<std::uint64_t>(id)})
                ->roomId
        );
}

TEST_F(
    OnlineRegistryPresenceTest, InstallRequiresUsableTransportOwner
)
{
    EXPECT_THROW(login(1, 0), std::invalid_argument);
    EXPECT_THROW(login(1, 1, {}), std::invalid_argument);
    service::lobby::OnlineRegistry unowned(configuration());
    EXPECT_THROW(
        unowned.install(PlayerId{1}, 1, {}, *tokens, [] {}),
        std::invalid_argument
    );
    EXPECT_EQ(unowned.retainedCount(), 0U);
    EXPECT_EQ(registry->retainedCount(), 0U);
    EXPECT_TRUE(login());
}

TEST_F(
    OnlineRegistryPresenceTest,
    FailedGraceClockRemovesClosedTransportAndRoom
)
{
    const auto clockUnavailable = std::make_shared<bool>(false);
    auto config = configuration();
    const auto manualClock = config.now;
    config.now = [clockUnavailable, manualClock]
    {
        if (*clockUnavailable)
            throw std::runtime_error(
                "grace clock temporarily unavailable"
            );
        return manualClock();
    };
    registry = std::make_shared<service::lobby::OnlineRegistry>(config
    );
    const auto alice = login();
    ASSERT_TRUE(alice);
    ASSERT_TRUE(registry->joinRoom(alice->lease->binding, RoomId{7}));
    const auto resume = claims(*alice);
    *clockUnavailable = true;
    alice->lease->release();
    EXPECT_FALSE(alice->lease->current());
    EXPECT_EQ(registry->retainedCount(), 0U);
    EXPECT_EQ(registry->roomCount(), 0U);

    *clockUnavailable = false;
    const auto result = registry->install(
        PlayerId{1},
        2,
        resume,
        *tokens,
        [] {}
    );
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), AuthError::Superseded);
    EXPECT_TRUE(login(1, 2));
}

TEST_F(
    OnlineRegistryPresenceTest,
    ResumeRefusesExpirySeenByNewTransportClock
)
{
    const auto old = login();
    ASSERT_TRUE(old);
    const auto expired = claims(*old);
    wallSeconds += 1;
    const auto later = tokens->issue(PlayerId{1}, expired.epoch + 1);
    ASSERT_TRUE(later);
    ASSERT_GT(later->claims.expiresAt, expired.expiresAt);
    const auto rejectedResume = registry->installVerified(
        *later,
        2,
        expired,
        [expired] { return expired.expiresAt; },
        [] {}
    );
    ASSERT_FALSE(rejectedResume);
    EXPECT_EQ(rejectedResume.error(), AuthError::Superseded);
    EXPECT_EQ(registry->currentEpoch(PlayerId{1}), expired.epoch);
    EXPECT_TRUE(old->lease->current());
}

TEST_F(
    OnlineRegistryPresenceTest,
    JoinRechecksCallerAfterDestinationAndCapacityPrune
)
{
    using service::lobby::OnlineError;
    for (const auto destination : {RoomId{7}, RoomId{8}})
    {
        SCOPED_TRACE(destination.value());
        auto config = configuration();
        config.maxRooms = 1;
        registry = std::make_shared<service::lobby::OnlineRegistry>(
            config
        );
        wallSeconds = 1700000000;
        const auto alice = login(1, 1);
        ASSERT_TRUE(alice);
        const auto aliceExpiry = claims(*alice).expiresAt;
        const auto bob = tokens->issue(
            PlayerId{2},
            alice->snapshot.epoch + 1
        );
        ASSERT_TRUE(bob);
        const auto bobWall = wallSeconds.load();
        const auto advance = std::make_shared<bool>(false);
        const auto peer = registry->installVerified(
            *bob,
            2,
            {},
            [this, advance, aliceExpiry, bobWall]
            {
                if (*advance)
                    wallSeconds = aliceExpiry;
                return bobWall;
            },
            [] {}
        );
        ASSERT_TRUE(peer);
        ASSERT_TRUE(
            registry->joinRoom(peer->lease->binding, RoomId{7})
        );
        *advance = true;

        const auto refused = registry->joinRoom(
            alice->lease->binding,
            destination
        );
        ASSERT_FALSE(refused);
        EXPECT_EQ(refused.error(), OnlineError::NotCurrent);
        EXPECT_EQ(registry->roomCount(), 1U);
        const auto retained = registry->roomMembers(RoomId{7});
        ASSERT_EQ(retained.size(), 1U);
        EXPECT_EQ(retained[0].playerId, PlayerId{2});
        EXPECT_FALSE(registry->snapshot(PlayerId{1}));
        EXPECT_TRUE(peer->lease->current());
    }
}

TEST_F(
    OnlineRegistryPresenceTest,
    MatchRechecksSignedExpiryAndLeaseBeforeBinding
)
{
    using service::lobby::OnlineError;
    for (const auto readsBeforeExpiry : {1U, 2U})
    {
        SCOPED_TRACE(readsBeforeExpiry);
        const auto alice = login(1, 1);
        ASSERT_TRUE(alice);
        const auto bob = tokens->issue(
            PlayerId{2},
            alice->snapshot.epoch + 1
        );
        ASSERT_TRUE(bob);
        struct ClockObservation
        {
            bool observing{false};
            unsigned reads{0};
        };
        const auto observation = std::make_shared<ClockObservation>();
        const auto bobWall = wallSeconds.load();
        const auto bobExpiry = bob->claims.expiresAt;
        const auto peer = registry->installVerified(
            *bob,
            2,
            {},
            [observation, readsBeforeExpiry, bobWall, bobExpiry]
            {
                const bool expired = observation->observing &&
                                     observation->reads++ >=
                                         readsBeforeExpiry;
                return expired ? bobExpiry : bobWall;
            },
            [] {}
        );
        ASSERT_TRUE(peer);
        observation->observing = true;
        const auto refused = registry->allocateMatch(
            31,
            {{
                {PlayerId{1}, alice->snapshot.sessionId},
                {PlayerId{2}, peer->snapshot.sessionId},
            }}
        );
        ASSERT_FALSE(refused);
        EXPECT_EQ(refused.error(), OnlineError::NotCurrent);
        EXPECT_FALSE(registry->snapshot(PlayerId{1})->roomId);
        EXPECT_EQ(registry->roomCount(), 0U);
        EXPECT_FALSE(peer->lease->current());
        EXPECT_EQ(registry->sweep(), 1U);
        EXPECT_TRUE(alice->lease->current());
        registry = std::make_shared<service::lobby::OnlineRegistry>(
            configuration()
        );
    }
}

TEST_F(
    OnlineRegistryPresenceTest,
    ActiveCountExcludesLeaseExpiringDuringQuery
)
{
    const auto grant = tokens->issue(
        PlayerId{1},
        registry->epochWatermark() + 1
    );
    ASSERT_TRUE(grant);
    const auto baseline = wallSeconds.load();
    const auto expiry = grant->claims.expiresAt;
    const auto nextWall = std::make_shared<std::int64_t>(baseline);
    const auto advance = std::make_shared<bool>(false);
    auto installed = registry->installVerified(
        *grant,
        1,
        {},
        [nextWall, advance, expiry]
        {
            const auto observed = *nextWall;
            if (*advance)
                *nextWall = expiry;
            return observed;
        },
        [] {}
    );
    ASSERT_TRUE(installed);
    EXPECT_EQ(registry->activeCount(), 1U);
    *advance = true;
    EXPECT_EQ(registry->activeCount(), 0U);
    EXPECT_EQ(registry->retainedCount(), 1U);
    EXPECT_EQ(registry->sweep(), 1U);
    EXPECT_FALSE(installed->lease->current());
}

} // namespace
} // namespace service::gateway
