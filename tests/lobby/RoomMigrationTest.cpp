#include "lobby/RoomMigration.h"

#include <unistd.h>

#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <filesystem>
#include <limits>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "lobby_state.pb.h"
#include "room/RoomRuntime.h"
#include "room/RoomWire.h"

namespace
{
std::atomic<bool> holdSync{false}, enteredSync{false},
    failSync{false};
std::mutex syncMutex;
std::condition_variable syncChanged;
std::atomic<unsigned> directoryId{0};
} // namespace
extern "C" int __real_fdatasync(int);
extern "C" int __wrap_fdatasync(int fd)
{
    if (holdSync.load())
    {
        enteredSync.store(true);
        std::unique_lock lock(syncMutex);
        syncChanged.wait(lock, [] { return !holdSync.load(); });
    }
    if (failSync.exchange(false))
    {
        errno = EIO;
        return -1;
    }
    return __real_fdatasync(fd);
}

namespace
{
using namespace service::lobby;
using Error = RoomDirectoryError;
using namespace std::chrono_literals;
class RoomMigrationTest : public ::testing::Test
{
protected:
    boost::asio::io_context io;
    AtomicJournal::Config config;
    RoomDirectoryLimits limits;
    std::unique_ptr<AtomicJournal> store;
    std::unique_ptr<RoomMigration> migration;
    std::shared_ptr<const RoomDirectory> committed;
    RoomIdentity key{7, 19};

    void wait(const std::function<bool()>& predicate)
    {
        const auto deadline = std::chrono::steady_clock::now() + 5s;
        while (!predicate() &&
               std::chrono::steady_clock::now() < deadline)
        {
            io.restart();
            io.poll();
            std::this_thread::sleep_for(1ms);
        }
        if (!predicate())
            throw std::runtime_error(
                "physical journal completion timed out"
            );
    }
    void SetUp() override
    {
        holdSync = false;
        enteredSync = false;
        failSync = false;
        config.directory = std::filesystem::temp_directory_path() /
                           ("arena-room-migration-" +
                            std::to_string(::getpid()) + "-" +
                            std::to_string(++directoryId));
        std::filesystem::create_directories(config.directory);
        migration = std::make_unique<RoomMigration>(
            limits,
            "same-boot"
        );
        open();
    }
    void open()
    {
        store = std::make_unique<AtomicJournal>(
            io.get_executor(),
            config
        );
        auto loaded = migration->load(*store);
        if (!loaded)
            throw std::runtime_error(
                "room directory recovery rejected"
            );
        committed = *loaded;
    }
    void close()
    {
        if (!store)
            return;
        holdSync = false;
        syncChanged.notify_all();
        store->stop();
        wait([&] { return store->stats().closed; });
        store.reset();
    }
    void reopen()
    {
        close();
        open();
    }
    void TearDown() override
    {
        holdSync = false;
        failSync = false;
        syncChanged.notify_all();
        close();
        std::filesystem::remove_all(config.directory);
    }
    RoomWorkerImage
    image(std::uint64_t tick = 0, std::uint64_t cursor = 0)
    {
        // The coordinator intentionally treats these bytes as opaque.
        // Real RoomActor/checkpoint validation belongs to the worker
        // RPC boundary.
        return {
            tick,
            1000 + tick,
            cursor,
            "worker-image/" + std::to_string(tick) + "/" +
                std::to_string(cursor),
            tick};
    }
    RoomOperation input(std::string id)
    {
        return {std::move(id), RoomIngressKind::Input, 0, "axis"};
    }
    RoomOperation tick(std::uint64_t n)
    {
        return {
            "tick/" + std::to_string(n),
            RoomIngressKind::Tick,
            n,
            {}};
    }
    RoomMigration::Candidate plan(
        std::vector<RoomDirectoryCommand> commands,
        std::int64_t now = 1
    )
    {
        auto planned = migration->plan(*committed, commands, now);
        if (!planned)
            throw std::runtime_error(
                "unexpected rejected room candidate " +
                std::to_string(static_cast<int>(planned.error()))
            );
        return std::move(*planned);
    }
    AtomicJournal::Result write(
        std::uint64_t revision,
        std::vector<AtomicJournal::Mutation> mutations
    )
    {
        auto reply = std::make_shared<
            std::optional<AtomicJournal::Result>>();
        if (!store->commit(
                revision,
                std::move(mutations),
                [reply](auto r) { *reply = r; }
            ))
            return std::unexpected(AtomicJournal::Error::Capacity);
        wait([&] { return reply->has_value(); });
        return **reply;
    }
    void commit(
        std::vector<RoomDirectoryCommand> commands,
        std::int64_t now = 1
    )
    {
        auto candidate = plan(std::move(commands), now);
        std::uint64_t acknowledged = candidate.expectedRevision();
        if (!candidate.mutations().empty())
        {
            const auto result = write(
                candidate.expectedRevision(),
                candidate.mutations()
            );
            if (!result)
                throw std::runtime_error("journal commit rejected");
            acknowledged = *result;
        }
        const auto published = migration->publish(
            std::move(candidate),
            *store,
            acknowledged
        );
        if (!published)
            throw std::runtime_error(
                "durable room publication rejected"
            );
        committed = *published;
    }
    const RoomRouteRecord& room()
    {
        return *committed->find(key);
    }
    void create()
    {
        commit({RoomCreate{key, "source", image()}});
    }
    RoomPrepare prepare()
    {
        return {
            key,
            room().ownerEpoch,
            room().migrationWatermark + 1,
            "target",
            9'000'000'001};
    }
    RoomApply apply(
        std::string owner,
        std::uint64_t epoch,
        std::uint64_t n,
        std::uint64_t cursor,
        std::vector<RoomAppliedReply> replies
    )
    {
        return {
            key,
            std::move(owner),
            epoch,
            image(n, cursor),
            std::move(replies),
            RoomReplayExtent{
                room().image.tick + 1,
                n,
                "opaque-ordered-replay/" + std::to_string(n)}};
    }
    std::string roomStorageKey()
    {
        return "room-directory/room/" + std::to_string(key.room) +
               "/" + std::to_string(key.incarnation);
    }
};

TEST_F(
    RoomMigrationTest,
    PublicationWaitsForPhysicalSyncAndComposesAuthorityValues
)
{
    auto candidate = plan({RoomCreate{key, "source", image()}});
    auto mutations = candidate.mutations();
    mutations.push_back({"authority/other", "same-batch"});
    auto result = std::make_shared<
        std::optional<AtomicJournal::Result>>();
    holdSync = true;
    ASSERT_TRUE(store->commit(
        candidate.expectedRevision(),
        mutations,
        [result](auto r) { *result = r; }
    ));
    wait([] { return enteredSync.load(); });
    EXPECT_EQ(committed->size(), 0u);
    EXPECT_EQ(store->snapshot()->revision, 0u);
    auto early = migration->publish(std::move(candidate), *store, 1);
    ASSERT_FALSE(early);
    EXPECT_EQ(early.error(), Error::NotDurable);
    EXPECT_FALSE(result->has_value());
    holdSync = false;
    syncChanged.notify_all();
    wait([&] { return result->has_value(); });
    ASSERT_TRUE(**result);
    auto published = migration->publish(
        std::move(candidate),
        *store,
        ***result
    );
    ASSERT_TRUE(published);
    const auto consumed = migration->publish(
        std::move(candidate),
        *store,
        ***result
    );
    ASSERT_FALSE(consumed);
    EXPECT_EQ(consumed.error(), Error::Invalid);
    EXPECT_EQ((*published)->find(key)->owner, "source");
    EXPECT_EQ(
        store->snapshot()->values.at("authority/other"),
        "same-batch"
    );
    EXPECT_EQ(committed->size(), 0u);
}

TEST_F(
    RoomMigrationTest,
    NormalHandoffKeepsCutoffBuffersIngressAndFencesOldWorker
)
{
    create();
    commit(
        {RoomAccept{key, 1, input("first")},
         RoomAccept{key, 1, tick(1)}}
    );
    const auto p = prepare();
    commit({p, RoomFreeze{key, p.migration}});
    EXPECT_EQ(room().handoff->cutoff, 2u);
    commit(
        {RoomAccept{key, 1, input("after-freeze")},
         RoomFreeze{key, p.migration}}
    );
    EXPECT_EQ(room().handoff->cutoff, 2u);
    commit({apply("source", 1, 1, 2, {{1, "accepted"}, {2, {}}})});
    const auto fingerprint = roomImageFingerprint(key, room().image);
    commit(
        {RoomFrozen{key, p.migration, fingerprint},
         RoomTransferred{key, p.migration, "target", 2, fingerprint},
         RoomCommit{key, p.migration}}
    );
    EXPECT_EQ(room().owner, "target");
    EXPECT_EQ(room().ownerEpoch, 2u);
    ASSERT_EQ(room().inbox.size(), 1u);
    EXPECT_EQ(room().inbox.front().sequence, 3u);
    auto stale = migration->plan(
        *committed,
        {RoomAccept{key, 1, input("stale")}},
        1
    );
    ASSERT_FALSE(stale);
    EXPECT_EQ(stale.error(), Error::StaleEpoch);
    commit(
        {RoomAccept{key, 2, tick(2)},
         apply("target", 2, 2, 4, {{3, "accepted"}, {4, {}}})}
    );
    EXPECT_EQ(room().image.cursor, 4u);
    EXPECT_TRUE(room().inbox.empty());
    EXPECT_TRUE(room().receipts.at("first").applied);
    EXPECT_TRUE(room().receipts.at("after-freeze").applied);
    const auto saved = room();
    reopen();
    EXPECT_EQ(room(), saved);
}

TEST_F(
    RoomMigrationTest, EveryPreCommitAbortFencesBothProspectiveOwners
)
{
    create();
    for (int phase = 0; phase < 4; ++phase)
    {
        const auto p = prepare();
        const auto oldEpoch = room().ownerEpoch;
        commit({p});
        if (phase >= 1)
            commit({RoomFreeze{key, p.migration}});
        const auto hash = roomImageFingerprint(key, room().image);
        if (phase >= 2)
            commit({RoomFrozen{key, p.migration, hash}});
        if (phase >= 3)
            commit({RoomTransferred{
                key,
                p.migration,
                "target",
                oldEpoch + 1,
                hash}});
        commit({RoomAbort{key, p.migration}});
        EXPECT_EQ(room().ownerEpoch, oldEpoch + 2);
        EXPECT_EQ(room().owner, "source");
        for (const auto epoch : {oldEpoch, oldEpoch + 1})
        {
            auto stale = migration->plan(
                *committed,
                {RoomAccept{key, epoch, input("old")}},
                1
            );
            ASSERT_FALSE(stale);
            EXPECT_EQ(stale.error(), Error::StaleEpoch);
        }
        const auto revision = committed->revision();
        commit({RoomAbort{key, p.migration}});
        EXPECT_EQ(committed->revision(), revision);
        reopen();
    }
}

TEST_F(
    RoomMigrationTest,
    CommittedMigrationRepeatsExactlyAndCannotBeAborted
)
{
    create();
    const auto p = prepare();
    const auto hash = roomImageFingerprint(key, room().image);
    commit(
        {p,
         RoomFreeze{key, p.migration, true},
         RoomTransferred{key, p.migration, "target", 2, hash},
         RoomCommit{key, p.migration}}
    );
    const auto revision = committed->revision();
    commit(
        {p,
         RoomFrozen{key, p.migration, hash},
         RoomTransferred{key, p.migration, "target", 2, hash},
         RoomCommit{key, p.migration}}
    );
    EXPECT_EQ(committed->revision(), revision);
    auto changed = p;
    ++changed.deadline;
    auto conflict = migration->plan(*committed, {changed}, 1);
    ASSERT_FALSE(conflict);
    EXPECT_EQ(conflict.error(), Error::Conflict);
    auto abort = migration->plan(
        *committed,
        {RoomAbort{key, p.migration}},
        1
    );
    ASSERT_FALSE(abort);
    EXPECT_EQ(abort.error(), Error::Phase);
    auto badProof = migration->plan(
        *committed,
        {RoomFrozen{key, p.migration, "different"}},
        1
    );
    ASSERT_FALSE(badProof);
    EXPECT_EQ(badProof.error(), Error::Conflict);
}

TEST_F(
    RoomMigrationTest,
    SourceFailureRestoresLastCommittedImageAndKeepsEveryPendingInput
)
{
    create();
    commit(
        {RoomAccept{key, 1, input("move")},
         RoomAccept{key, 1, tick(1)}}
    );
    const auto p = prepare();
    commit({p, RoomFreeze{key, p.migration}});
    reopen();
    // No source proposal was acknowledged. Recovery cannot invent its
    // progress.
    commit({RoomFreeze{key, p.migration, true}});
    EXPECT_EQ(room().handoff->cutoff, 0u);
    EXPECT_EQ(room().image.tick, 0u);
    ASSERT_EQ(room().inbox.size(), 2u);
    const auto hash = roomImageFingerprint(key, room().image);
    commit(
        {RoomTransferred{key, p.migration, "target", 2, hash},
         RoomCommit{key, p.migration}}
    );
    commit({apply("target", 2, 1, 2, {{1, "applied"}, {2, {}}})});
    EXPECT_EQ(room().image.tick, 1u);
    EXPECT_EQ(room().receipts.at("move").response, "applied");
    const auto revision = committed->revision();
    commit({RoomAccept{key, 2, input("move")}});
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(room().nextSequence, 3u);
}

TEST_F(
    RoomMigrationTest,
    RestartAtEveryPhasePreservesBudgetCursorAndImmutableImage
)
{
    create();
    const auto p = prepare();
    commit({p});
    const auto check = [&]
    {
        const auto saved = room();
        const auto revision = committed->revision();
        reopen();
        EXPECT_EQ(room(), saved);
        EXPECT_EQ(committed->revision(), revision);
        EXPECT_EQ(room().handoff->deadline, p.deadline);
    };
    check();
    commit({RoomFreeze{key, p.migration}});
    check();
    const auto hash = roomImageFingerprint(key, room().image);
    commit({RoomFrozen{key, p.migration, hash}});
    check();
    commit({RoomTransferred{key, p.migration, "target", 2, hash}});
    check();
    commit({RoomCommit{key, p.migration}});
    check();
}

TEST_F(
    RoomMigrationTest,
    PendingReceiptCannotExpireAndRetryNeverRenewsItsDeadline
)
{
    close();
    limits.receiptRetentionNanos = 10;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    commit({RoomAccept{key, 1, input("one")}}, 1);
    const auto expires = room().receipts.at("one").expiresAt;
    commit(
        {RoomPruneReceipts{key}, RoomAccept{key, 1, input("one")}},
        100
    );
    EXPECT_EQ(room().receipts.size(), 1u);
    EXPECT_EQ(room().receipts.at("one").expiresAt, expires);
    RoomApply
        applied{key, "source", 1, image(0, 1), {{1, "done"}}, {}};
    commit({applied, RoomPruneReceipts{key}}, 100);
    EXPECT_TRUE(room().receipts.empty());
    EXPECT_EQ(room().image.cursor, 1u);
}

TEST_F(RoomMigrationTest, CapacityAndConflictingDedupAreAtomic)
{
    close();
    limits.maxInbox = 2;
    limits.maxReceipts = 2;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    commit({RoomAccept{key, 1, input("one")}});
    const auto before = room();
    auto full = migration->plan(
        *committed,
        {RoomAccept{key, 1, input("two")},
         RoomAccept{key, 1, input("three")}},
        1
    );
    ASSERT_FALSE(full);
    EXPECT_EQ(full.error(), Error::Capacity);
    EXPECT_EQ(room(), before);
    auto changed = input("one");
    changed.payload = "different";
    auto conflict = migration->plan(
        *committed,
        {RoomAccept{key, 1, changed}},
        1
    );
    ASSERT_FALSE(conflict);
    EXPECT_EQ(conflict.error(), Error::Conflict);
    EXPECT_EQ(store->snapshot()->revision, committed->revision());
}

TEST_F(
    RoomMigrationTest,
    SameRevisionFromAnotherCandidateCannotPublishThisCandidate
)
{
    auto first = plan({RoomCreate{key, "source", image()}});
    auto other = plan({RoomCreate{{8, 19}, "other", image()}});
    auto result = write(other.expectedRevision(), other.mutations());
    ASSERT_TRUE(result);
    auto wrong = migration
                     ->publish(std::move(first), *store, *result);
    ASSERT_FALSE(wrong);
    EXPECT_EQ(wrong.error(), Error::NotDurable);
    auto correct = migration
                       ->publish(std::move(other), *store, *result);
    ASSERT_TRUE(correct);
    EXPECT_FALSE((*correct)->find(key));
}

TEST_F(
    RoomMigrationTest,
    OtherDirectoryWritesCannotHideBehindMatchingCandidateMutations
)
{
    commit(
        {RoomCreate{key, "source", image()},
         RoomCreate{{8, 19}, "source", image()}}
    );
    auto first = plan({RoomAccept{key, 1, input("first")}});
    auto second = plan({RoomAccept{{8, 19}, 1, input("second")}});
    auto mutations = first.mutations();
    mutations.insert(
        mutations.end(),
        second.mutations().begin(),
        second.mutations().end()
    );
    const auto result = write(
        first.expectedRevision(),
        std::move(mutations)
    );
    ASSERT_TRUE(result);
    auto wrong = migration
                     ->publish(std::move(first), *store, *result);
    ASSERT_FALSE(wrong);
    EXPECT_EQ(wrong.error(), Error::NotDurable);
    auto actual = migration->load(*store);
    ASSERT_TRUE(actual);
    EXPECT_EQ((*actual)->find(key)->inbox.size(), 1u);
    EXPECT_EQ((*actual)->find({8, 19})->inbox.size(), 1u);
}

TEST_F(
    RoomMigrationTest, StoreCasConflictDoesNotPublishAnyCandidateState
)
{
    auto candidate = plan({RoomCreate{key, "source", image()}});
    auto result = write(1, candidate.mutations());
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), AtomicJournal::Error::Conflict);
    auto unpublished = migration
                           ->publish(std::move(candidate), *store, 1);
    ASSERT_FALSE(unpublished);
    EXPECT_EQ(committed->size(), 0u);
    EXPECT_EQ(store->snapshot()->revision, 0u);
}

TEST_F(
    RoomMigrationTest, UnknownSyncOutcomeQuarantinesUntilActualReopen
)
{
    create();
    const auto old = committed;
    auto candidate = plan({RoomAccept{key, 1, input("once")}});
    failSync = true;
    const auto result = write(
        candidate.expectedRevision(),
        candidate.mutations()
    );
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), AtomicJournal::Error::OutcomeUnknown);
    EXPECT_TRUE(store->stats().poisoned);
    EXPECT_FALSE(migration->publish(
        std::move(candidate),
        *store,
        candidate.expectedRevision() + 1
    ));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_TRUE(old->find(key)->inbox.empty());
    reopen();
    ASSERT_EQ(room().inbox.size(), 1u);
    const auto revision = committed->revision();
    commit({RoomAccept{key, 1, input("once")}});
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(room().nextSequence, 2u);
}

TEST_F(
    RoomMigrationTest, BootMismatchAndWellFormedCorruptionFailClosed
)
{
    create();
    RoomMigration other(limits, "different-boot");
    auto boot = other.load(*store);
    ASSERT_FALSE(boot);
    EXPECT_EQ(boot.error(), Error::BootMismatch);
    arena::lobby_state::DirectoryRoom record;
    ASSERT_TRUE(record.ParseFromString(
        store->snapshot()->values.at(roomStorageKey())
    ));
    record.set_next_sequence(0);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), record.SerializeAsString()}}
    ));
    const auto bad = migration->load(*store);
    ASSERT_FALSE(bad);
    EXPECT_EQ(bad.error(), Error::Invalid);
    EXPECT_TRUE(committed->find(key));
}

TEST_F(
    RoomMigrationTest,
    MissingReplayExtentAndEpochExhaustionAreRejected
)
{
    create();
    commit({RoomAccept{key, 1, tick(1)}});
    commit({apply("source", 1, 1, 1, {{1, {}}})});
    reopen();
    const auto replay = "room-directory/replay/7/19/1";
    ASSERT_TRUE(
        write(store->snapshot()->revision, {{replay, std::nullopt}})
    );
    EXPECT_FALSE(migration->load(*store));
    // Restore the exact extent; changing only ownership high water is
    // a valid recovery image that must not wrap when Prepare reserves
    // two epochs.
    arena::lobby_state::DirectoryReplay extent;
    extent.set_version(2);
    extent.set_room_id(7);
    extent.set_incarnation(19);
    extent.set_first_tick(1);
    extent.set_last_tick(1);
    extent.set_payload("opaque-ordered-replay/1");
    arena::lobby_state::DirectoryRoom record;
    ASSERT_TRUE(record.ParseFromString(
        store->snapshot()->values.at(roomStorageKey())
    ));
    record.set_owner_epoch(
        std::numeric_limits<std::uint64_t>::max() - 1
    );
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{replay, extent.SerializeAsString()},
         {roomStorageKey(), record.SerializeAsString()}}
    ));
    const auto restored = migration->load(*store);
    ASSERT_TRUE(restored);
    committed = *restored;
    auto exhausted = migration->plan(*committed, {prepare()}, 1);
    ASSERT_FALSE(exhausted);
    EXPECT_EQ(exhausted.error(), Error::Exhausted);
}
TEST(
    RoomMigrationConfigTest,
    FullWireNodeBudgetIncludesPendingReceiptsAndHandoff
)
{
    RoomDirectoryLimits bounds;
    bounds.maxInbox = 16384;
    bounds.maxReceipts = 32765;
    EXPECT_NO_THROW(RoomMigration(bounds, "boot"));
    ++bounds.maxReceipts;
    EXPECT_THROW(
        RoomMigration(bounds, "boot"),
        std::invalid_argument
    );
    bounds.maxInbox = bounds.maxReceipts = 25000;
    EXPECT_THROW(
        RoomMigration(bounds, "boot"),
        std::invalid_argument
    );
}

TEST_F(RoomMigrationTest, OnePublicRoomCannotHaveTwoLiveIncarnations)
{
    auto split = migration->plan(
        *committed,
        {RoomCreate{key, "source", image()},
         RoomCreate{{7, 20}, "other", image()}},
        1
    );
    ASSERT_FALSE(split);
    EXPECT_EQ(split.error(), Error::Conflict);
    EXPECT_EQ(committed->size(), 0u);
    create();
    auto second = migration->plan(
        *committed,
        {RoomCreate{{7, 20}, "other", image()}},
        1
    );
    ASSERT_FALSE(second);
    EXPECT_EQ(second.error(), Error::Conflict);
    arena::lobby_state::DirectoryRoom forged;
    ASSERT_TRUE(forged.ParseFromString(
        store->snapshot()->values.at(roomStorageKey())
    ));
    forged.set_incarnation(20);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{"room-directory/room/7/20", forged.SerializeAsString()}}
    ));
    const auto invalid = migration->load(*store);
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Error::Invalid);
    EXPECT_EQ(committed->size(), 1u);
}

TEST_F(
    RoomMigrationTest,
    NoopSharesExactlyOneAuthorityCasAndConsumesOnlyAfterValidation
)
{
    create();
    const auto before = committed;
    auto candidate = plan({RoomCreate{key, "source", image()}});
    ASSERT_TRUE(candidate.mutations().empty());
    ASSERT_TRUE(write(
        candidate.expectedRevision(),
        {{"authority/metadata", "committed-with-retry"}}
    ));
    const auto revision = store->snapshot()->revision;
    const auto result = migration->publish(
        std::move(candidate),
        *store,
        revision
    );
    ASSERT_TRUE(result);
    EXPECT_EQ((*result)->revision(), revision);
    EXPECT_EQ(before->revision() + 1, revision);
    EXPECT_EQ(before->find(key)->image, (*result)->find(key)->image);
    auto skipped = migration->plan(
        *before,
        {RoomCreate{key, "source", image()}},
        1
    );
    ASSERT_TRUE(skipped);
    ASSERT_TRUE(
        write(revision, {{"authority/metadata", "one-more-revision"}})
    );
    const auto wrong = migration->publish(
        std::move(*skipped),
        *store,
        revision + 1
    );
    ASSERT_FALSE(wrong);
    EXPECT_EQ(wrong.error(), Error::NotDurable);
}

TEST_F(
    RoomMigrationTest,
    ReplayCapacityCannotPersistAStateThatRecoveryRejects
)
{
    close();
    config.maxKeys = 100000;
    open();
    create();
    constexpr std::uint64_t count = 65536;
    for (std::uint64_t start = 1; start <= count; start += count / 2)
    {
        std::vector<AtomicJournal::Mutation> mutations;
        mutations.reserve(count / 2 + 1);
        for (auto n = start; n < start + count / 2; ++n)
        {
            arena::lobby_state::DirectoryReplay replay;
            replay.set_version(2);
            replay.set_room_id(7);
            replay.set_incarnation(19);
            replay.set_first_tick(n);
            replay.set_last_tick(n);
            replay.set_payload("opaque");
            mutations.push_back(
                {"room-directory/replay/7/19/" + std::to_string(n),
                 replay.SerializeAsString()}
            );
        }
        if (start > 1)
        {
            arena::lobby_state::DirectoryRoom record;
            ASSERT_TRUE(record.ParseFromString(
                store->snapshot()->values.at(roomStorageKey())
            ));
            record.set_next_sequence(count + 1);
            record.set_admitted_tick(count);
            record.mutable_image()->set_tick(count);
            record.mutable_image()->set_logical_tick(count);
            record.mutable_image()->set_cursor(count);
            record.mutable_image()->set_checksum(123);
            record.mutable_image()->set_checkpoint(
                "seeded-worker-image"
            );
            mutations.push_back(
                {roomStorageKey(), record.SerializeAsString()}
            );
        }
        ASSERT_TRUE(
            write(store->snapshot()->revision, std::move(mutations))
        );
    }
    auto restored = migration->load(*store);
    ASSERT_TRUE(restored);
    committed = *restored;
    commit({RoomAccept{key, 1, tick(count + 1)}});
    const auto revision = committed->revision();
    const auto over = migration->plan(
        *committed,
        {apply("source", 1, count + 1, count + 1, {{count + 1, {}}})},
        1
    );
    ASSERT_FALSE(over);
    EXPECT_EQ(over.error(), Error::Capacity);
    EXPECT_EQ(store->snapshot()->revision, revision);
    EXPECT_EQ(room().image.tick, count);
    ASSERT_EQ(room().inbox.size(), 1u);
    EXPECT_TRUE(migration->load(*store));
}

namespace runtime = service::room;
namespace roomWire = service::room::wire;

class RuntimeRoomMigrationTest : public RoomMigrationTest
{
protected:
    std::optional<runtime::RuntimeImage> live;

    static runtime::RuntimeAuthorization
    authorization(std::uint64_t player)
    {
        return {
            {runtime::PlayerId{player},
             runtime::SessionId{player + 10},
             player + 99},
            player + 20,
            player + 1000,
            true};
    }
    runtime::RuntimeCommand command(
        runtime::RuntimeCommandKind kind, std::uint64_t player = 1
    )
    {
        runtime::RuntimeCommand out;
        out.kind = kind;
        out.caller = authorization(player);
        out.incarnation = key.incarnation;
        out.matchId = 101;
        return out;
    }
    runtime::RuntimeCutoff cutoff()
    {
        return {
            {authorization(1), authorization(2)},
            {authorization(1), authorization(2)},
            {},
            static_cast<std::int64_t>(
                (live->logicalCutoff + 1) * 50'000'000
            ),
            1'700'000'000'000 + live->logicalCutoff * 50};
    }
    RoomWorkerImage workerImage(
        const runtime::RuntimeImage& source, std::uint64_t cursor
    )
    {
        const auto bytes = roomWire::encodeImage(source);
        if (!bytes)
            throw std::runtime_error("runtime image encoding rejected"
            );
        return {
            source.actor.tick,
            source.actor.checksum,
            cursor,
            *bytes,
            source.logicalCutoff};
    }
    void initialize(std::uint64_t duration = 2)
    {
        key.room = (std::uint64_t{1} << 63) | 101;
        runtime::RuntimePolicy policy;
        policy.battleDurationTicks = duration;
        auto created = runtime::RoomRuntime::create(
            runtime::RoomId{key.room},
            key.incarnation,
            policy,
            runtime::RuntimeAllocation{
                101,
                {authorization(1).member, authorization(2).member},
                {1000, 2000}},
            1'700'000'000'000
        );
        if (!created)
            throw std::runtime_error(
                "managed runtime creation rejected"
            );
        live = std::move(*created);
        commit({RoomCreate{key, "source", workerImage(*live, 0)}});
    }
    runtime::RuntimeProposal advance(runtime::RuntimeCutoff cut)
    {
        const auto logical = live->logicalCutoff + 1;
        auto cursor = room().image.cursor;
        std::vector<RoomDirectoryCommand> accepted;
        std::vector<RoomAppliedReply> replies;
        for (std::size_t i = 0; i < cut.commands.size(); ++i)
        {
            const auto bytes = roomWire::encodeCommand(cut.commands[i]
            );
            if (!bytes)
                throw std::runtime_error(
                    "runtime command encoding rejected"
                );
            const auto
                kind = cut.commands[i].kind ==
                               runtime::RuntimeCommandKind::Input
                           ? RoomIngressKind::Input
                       : cut.commands[i].kind ==
                               runtime::RuntimeCommandKind::Ready
                           ? RoomIngressKind::Ready
                           : RoomIngressKind::Settlement;
            accepted.push_back(RoomAccept{
                key,
                room().ownerEpoch,
                {"command/" + std::to_string(logical) + "/" +
                     std::to_string(i),
                 kind,
                 0,
                 *bytes}});
            replies.push_back({++cursor, {}});
        }
        auto context = cut;
        context.commands.clear();
        const auto bytes = roomWire::encodeCutoff(context);
        if (!bytes)
            throw std::runtime_error(
                "runtime cutoff encoding rejected"
            );
        accepted.push_back(RoomAccept{
            key,
            room().ownerEpoch,
            {"tick/" + std::to_string(logical),
             RoomIngressKind::Tick,
             logical,
             *bytes}});
        replies.push_back({++cursor, {}});
        commit(std::move(accepted), cut.nowNanos);

        auto proposal = runtime::RoomRuntime::step(*live, cut);
        if (!proposal)
            throw std::runtime_error("real runtime cutoff rejected");
        for (std::size_t i = 0; i < proposal->results.size(); ++i)
            replies[i]
                .response = proposal->results[i].error
                                ? "error/" +
                                      std::to_string(static_cast<int>(
                                          *proposal->results[i].error
                                      ))
                                : "ok";
        std::optional<RoomReplayExtent> extent;
        if (proposal->replay)
        {
            const auto encoded = roomWire::encodeReplayLog(
                {live->policy.actor, live->actor, {*proposal->replay}}
            );
            if (!encoded)
                throw std::runtime_error(
                    "real replay encoding rejected"
                );
            const auto replayed = runtime::RoomActor::replay(
                {live->policy.actor, live->actor, {*proposal->replay}}
            );
            if (!replayed ||
                replayed->snapshot != proposal->image.actor)
                throw std::runtime_error("real cutoff replay diverged"
                );
            extent = RoomReplayExtent{
                proposal->replay->tick,
                proposal->replay->tick,
                *encoded};
        }
        commit(
            {RoomApply{
                key,
                room().owner,
                room().ownerEpoch,
                workerImage(proposal->image, cursor),
                std::move(replies),
                std::move(extent)}},
            cut.nowNanos
        );
        live = proposal->image;
        return std::move(*proposal);
    }
    void enterPlaying()
    {
        auto cut = cutoff();
        auto first = command(runtime::RuntimeCommandKind::Ready, 1);
        auto second = command(runtime::RuntimeCommandKind::Ready, 2);
        first.ready = second.ready = true;
        cut.commands = {first, second};
        advance(std::move(cut));
        if (live->managed->phase != runtime::RuntimePhase::Ready)
            throw std::runtime_error("ready phase skipped");
        advance(cutoff());
        if (live->managed->phase != runtime::RuntimePhase::Playing)
            throw std::runtime_error("playing phase missing");
    }
    void restoreRuntime()
    {
        reopen();
        const auto decoded = roomWire::decodeImage(
            room().image.checkpoint
        );
        if (!decoded || !runtime::RoomRuntime::validate(*decoded))
            throw std::runtime_error("recovered worker image invalid"
            );
        EXPECT_EQ(decoded->logicalCutoff, room().image.logicalTick);
        EXPECT_EQ(decoded->actor.tick, room().image.tick);
        EXPECT_EQ(decoded->actor.checksum, room().image.checksum);
        live = *decoded;
    }
};

TEST_F(
    RuntimeRoomMigrationTest,
    SettlingFinishedAndExpiryConsumeCutoffsWithoutInventingReplay
)
{
    initialize();
    enterPlaying();
    auto cut = cutoff();
    auto move = command(runtime::RuntimeCommandKind::Input);
    move.sequence = 1;
    move.dx = 1;
    cut.commands = {move};
    const auto ended = advance(std::move(cut));
    ASSERT_EQ(live->managed->phase, runtime::RuntimePhase::Settling);
    ASSERT_TRUE(ended.replay);
    const auto frozen = live->actor;
    const auto physical = frozen.tick;
    const auto beforeQuery = room().image.cursor;

    cut = cutoff();
    cut.commands = {
        command(runtime::RuntimeCommandKind::Status),
        command(runtime::RuntimeCommandKind::Settlement)};
    const auto queried = advance(std::move(cut));
    EXPECT_FALSE(queried.replay);
    ASSERT_EQ(queried.results.size(), 2u);
    EXPECT_FALSE(queried.results[0].error);
    EXPECT_EQ(
        queried.results[1].error,
        runtime::RuntimeError::Unavailable
    );
    EXPECT_EQ(room().image.cursor, beforeQuery + 3);
    EXPECT_EQ(live->actor, frozen);
    EXPECT_EQ(room().admittedTick, live->logicalCutoff);
    restoreRuntime();

    cut = cutoff();
    runtime::RuntimeCommand ack;
    ack.kind = runtime::RuntimeCommandKind::SettlementAck;
    ack.matchId = 101;
    ack.committed = true;
    cut.commands = {ack};
    const auto finished = advance(std::move(cut));
    EXPECT_FALSE(finished.replay);
    EXPECT_TRUE(finished.releaseMembership);
    ASSERT_EQ(live->managed->phase, runtime::RuntimePhase::Finished);
    EXPECT_EQ(live->actor, frozen);

    cut = cutoff();
    cut.commands = {command(runtime::RuntimeCommandKind::Settlement)};
    const auto result = advance(std::move(cut));
    ASSERT_EQ(result.results.size(), 1u);
    EXPECT_FALSE(result.results[0].error);
    EXPECT_FALSE(result.replay);
    cut = cutoff();
    cut.nowNanos = *live->managed->expiresAtNanos;
    const auto expired = advance(std::move(cut));
    EXPECT_TRUE(expired.retire);
    EXPECT_FALSE(expired.replay);
    EXPECT_EQ(live->actor.tick, physical);
    EXPECT_GT(live->logicalCutoff, physical);
    const auto saved = room();
    restoreRuntime();
    EXPECT_EQ(room(), saved);
    for (const auto& [id, receipt] : room().receipts)
        EXPECT_TRUE(receipt.applied) << id;
    std::size_t extents = 0;
    for (const auto& [name, bytes] : store->snapshot()->values)
        if (name.starts_with("room-directory/replay/"))
        {
            arena::lobby_state::DirectoryReplay extent;
            ASSERT_TRUE(extent.ParseFromString(bytes));
            const auto segment = roomWire::decodeReplayLog(
                extent.payload()
            );
            ASSERT_TRUE(segment);
            ASSERT_EQ(segment->ticks.size(), 1u);
            const auto& record = segment->ticks.front();
            EXPECT_EQ(record.tick, ++extents);
            EXPECT_EQ(extent.first_tick(), record.tick);
            EXPECT_EQ(extent.last_tick(), record.tick);
            EXPECT_EQ(segment->checkpoint.tick + 1, record.tick);
        }
    EXPECT_EQ(extents, physical);
}

TEST_F(
    RuntimeRoomMigrationTest,
    UnavailableMemberAbortsWithoutPhysicsAndMigratesExactLogicalCutoff
)
{
    initialize(20);
    enterPlaying();
    const auto frozen = live->actor;
    auto cut = cutoff();
    cut.roster.pop_back();
    cut.commands = {command(runtime::RuntimeCommandKind::Status)};
    const auto aborted = advance(std::move(cut));
    EXPECT_FALSE(aborted.replay);
    ASSERT_EQ(live->managed->phase, runtime::RuntimePhase::Settling);
    ASSERT_TRUE(live->managed->result);
    EXPECT_EQ(
        live->managed->result->reason,
        runtime::RuntimeReason::MemberUnavailable
    );
    EXPECT_EQ(live->actor, frozen);
    EXPECT_EQ(live->logicalCutoff, frozen.tick + 1);
    restoreRuntime();
    const auto saved = room().image;
    const auto migration = prepare();
    const auto proof = roomImageFingerprint(key, saved);
    commit(
        {migration,
         RoomFreeze{key, migration.migration},
         RoomFrozen{key, migration.migration, proof},
         RoomTransferred{
             key,
             migration.migration,
             "target",
             2,
             proof},
         RoomCommit{key, migration.migration}}
    );
    EXPECT_EQ(room().image, saved);
    restoreRuntime();
    cut = cutoff();
    cut.commands = {command(runtime::RuntimeCommandKind::Status)};
    advance(std::move(cut));
    EXPECT_EQ(room().owner, "target");
    EXPECT_EQ(room().image.tick, frozen.tick);
    EXPECT_EQ(room().image.logicalTick, saved.logicalTick + 1);
    EXPECT_EQ(room().image.cursor, saved.cursor + 2);
}

TEST_F(
    RoomMigrationTest,
    LogicalCutoffRollbackJumpAndFabricatedPhysicsFailAtomically
)
{
    create();
    commit({RoomAccept{key, 1, tick(1)}});
    const auto before = room();
    auto frozen = image(0, 1);
    frozen.logicalTick = 1;
    for (const auto logical : {std::uint64_t{0}, std::uint64_t{2}})
    {
        auto wrong = frozen;
        wrong.logicalTick = logical;
        const auto result = migration->plan(
            *committed,
            {RoomApply{key, "source", 1, wrong, {{1, {}}}, {}}},
            1
        );
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), Error::Invalid);
        EXPECT_EQ(room(), before);
    }
    auto advanced = frozen;
    advanced.tick = 2;
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomApply{
            key,
            "source",
            1,
            advanced,
            {{1, {}}},
            RoomReplayExtent{1, 2, "fake"}}},
        1
    ));
    advanced.tick = 1;
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomApply{key, "source", 1, advanced, {{1, {}}}, {}}},
        1
    ));
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomApply{
            key,
            "source",
            1,
            frozen,
            {{1, {}}},
            RoomReplayExtent{1, 1, "fake"}}},
        1
    ));
    commit({RoomApply{key, "source", 1, frozen, {{1, {}}}, {}}});
    const auto saved = room();
    reopen();
    EXPECT_EQ(room(), saved);
    EXPECT_EQ(room().image.logicalTick, 1u);
    EXPECT_EQ(room().image.tick, 0u);
    EXPECT_TRUE(room().inbox.empty());
}

TEST_F(
    RoomMigrationTest,
    FingerprintUsesSharedV2IdentityIncludingLogicalCutoff
)
{
    const auto original = image();
    auto changed = original;
    ++changed.logicalTick;
    const auto proof = roomImageFingerprint(key, original);
    ASSERT_EQ(proof.size(), 64u);
    const auto shared = roomWire::imageFingerprint(
        {key.room,
         key.incarnation,
         original.tick,
         original.checksum,
         original.cursor,
         original.logicalTick},
        original.checkpoint
    );
    ASSERT_TRUE(shared);
    EXPECT_EQ(proof, *shared);
    EXPECT_NE(proof, roomImageFingerprint(key, changed));
    auto bounds = limits;
    bounds.maxImageBytes = roomWire::kMaxImageBytes + 1;
    EXPECT_THROW(
        RoomMigration(bounds, "boot"),
        std::invalid_argument
    );
}

TEST_F(
    RoomMigrationTest,
    DirectoryVersionOneFailsClosedWithoutChangingCommittedBytes
)
{
    create();
    commit({RoomAccept{key, 1, tick(1)}});
    commit({apply("source", 1, 1, 1, {{1, {}}})});
    const auto saved = room();
    const auto savedRoom = store->snapshot()->values.at(
        roomStorageKey()
    );
    const auto savedMeta = store->snapshot()->values.at(
        "room-directory/meta"
    );
    arena::lobby_state::DirectoryMeta meta;
    ASSERT_TRUE(meta.ParseFromString(savedMeta));
    meta.set_version(1);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{"room-directory/meta", meta.SerializeAsString()}}
    ));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_EQ(room(), saved);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{"room-directory/meta", savedMeta}}
    ));
    arena::lobby_state::DirectoryRoom record;
    ASSERT_TRUE(record.ParseFromString(savedRoom));
    record.set_version(1);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), record.SerializeAsString()}}
    ));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_EQ(
        store->snapshot()->values.at(roomStorageKey()),
        record.SerializeAsString()
    );
    EXPECT_EQ(room(), saved);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), savedRoom}}
    ));
    const auto replayKey = "room-directory/replay/7/19/1";
    arena::lobby_state::DirectoryReplay replay;
    ASSERT_TRUE(replay.ParseFromString(
        store->snapshot()->values.at(replayKey)
    ));
    replay.set_version(1);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{replayKey, replay.SerializeAsString()}}
    ));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_EQ(
        store->snapshot()->values.at(replayKey),
        replay.SerializeAsString()
    );
    EXPECT_EQ(room(), saved);
}

TEST_F(
    RoomMigrationTest,
    EmptyCandidateExposesOnlyBorrowedValuesAndComposesCoreOnlyCas
)
{
    auto candidate = plan({});
    EXPECT_EQ(candidate.expectedRevision(), 0u);
    EXPECT_TRUE(candidate.mutations().empty());
    EXPECT_TRUE(candidate.planned().ids().empty());
    ASSERT_TRUE(write(0, {{"authority/core", "core-only"}}));
    auto published = migration
                         ->publish(std::move(candidate), *store, 1);
    ASSERT_TRUE(published);
    EXPECT_EQ((*published)->revision(), 1u);
    EXPECT_TRUE((*published)->ids().empty());
    EXPECT_EQ(committed->revision(), 0u);
}

TEST_F(
    RoomMigrationTest,
    RetirementDrainsAcceptedIngressThenFencesEveryWriter
)
{
    create();
    commit({RoomAccept{key, 1, input("before-close")}});
    const auto initial = room().image;
    commit({RoomRetire{
        key,
        "source",
        1,
        initial.cursor,
        roomImageFingerprint(key, initial)}});
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Closing);
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomAccept{key, 1, input("late")}},
        1
    ));
    EXPECT_FALSE(migration->plan(*committed, {prepare()}, 1));
    commit({RoomAccept{key, 1, tick(1)}});
    auto drained = image(0, 2);
    drained.logicalTick = 1;
    commit({RoomApply{
        key,
        "source",
        1,
        drained,
        {{1, "closed"}, {2, {}}},
        {}}});
    EXPECT_TRUE(room().inbox.empty());
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Closing);
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomRetire{
            key,
            "source",
            1,
            initial.cursor,
            roomImageFingerprint(key, initial)}},
        1
    ));
    const auto proof = roomImageFingerprint(key, drained);
    commit({RoomRetire{key, "source", 1, drained.cursor, proof}});
    const auto saved = room();
    EXPECT_EQ(saved.lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_EQ(committed->ids(), std::vector<RoomIdentity>{key});
    for (const auto& command : std::vector<RoomDirectoryCommand>{
             RoomAccept{key, 1, tick(2)},
             RoomApply{
                 key,
                 "source",
                 1,
                 drained,
                 {{1, "closed"}, {2, {}}},
                 {}},
             prepare()})
    {
        const auto rejected = migration
                                  ->plan(*committed, {command}, 1);
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), Error::Phase);
    }
    const auto revision = committed->revision();
    commit({RoomRetire{key, "source", 1, drained.cursor, proof}});
    EXPECT_EQ(committed->revision(), revision);
    reopen();
    EXPECT_EQ(room(), saved);
    commit(
        {RoomPruneReceipts{key}},
        limits.receiptRetentionNanos + 2
    );
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_TRUE(room().receipts.empty());
}

TEST_F(
    RoomMigrationTest,
    RetiredLifetimePermitsNewIncarnationButStillConsumesBoundedStorage
)
{
    close();
    limits.maxRooms = 2;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    commit({RoomRetire{
        key,
        "source",
        1,
        0,
        roomImageFingerprint(key, room().image)}});
    const RoomIdentity replacement{key.room, key.incarnation + 1};
    commit({RoomCreate{replacement, "replacement", image()}});
    EXPECT_EQ(committed->size(), 2u);
    EXPECT_EQ(
        committed->ids(),
        (std::vector<RoomIdentity>{key, replacement})
    );
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomCreate{key, "source", image()}},
        1
    ));
    const auto activeConflict = migration->plan(
        *committed,
        {RoomCreate{
            {key.room, key.incarnation + 2},
            "third",
            image()}},
        1
    );
    ASSERT_FALSE(activeConflict);
    EXPECT_EQ(activeConflict.error(), Error::Conflict);
    const auto capacity = migration->plan(
        *committed,
        {RoomCreate{{8, 30}, "other", image()}},
        1
    );
    ASSERT_FALSE(capacity);
    EXPECT_EQ(capacity.error(), Error::Capacity);
    reopen();
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    EXPECT_EQ(
        committed->find(replacement)->lifecycle,
        RoomRouteLifecycle::Active
    );
    arena::lobby_state::DirectoryRoom forged;
    ASSERT_TRUE(forged.ParseFromString(
        store->snapshot()->values.at(roomStorageKey())
    ));
    forged.set_lifecycle(99);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), forged.SerializeAsString()}}
    ));
    EXPECT_FALSE(migration->load(*store));
}

TEST_F(
    RoomMigrationTest,
    RetirementChecksExactAuthorityAndRejectsUnresolvedHandoffAtomically
)
{
    create();
    const auto proof = roomImageFingerprint(key, room().image);
    const auto original = room();
    for (const auto& command : std::vector<RoomDirectoryCommand>{
             RoomRetire{key, "other", 1, 0, proof},
             RoomRetire{key, "source", 2, 0, proof},
             RoomRetire{key, "source", 1, 1, proof},
             RoomRetire{key, "source", 1, 0, "wrong"}})
    {
        EXPECT_FALSE(migration->plan(*committed, {command}, 1));
        EXPECT_EQ(room(), original);
    }
    const auto handoff = prepare();
    commit({handoff});
    const auto rejected = migration->plan(
        *committed,
        {RoomRetire{key, "source", 1, 0, proof}},
        1
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::Phase);
    const auto durable = store->snapshot()->values.at(roomStorageKey()
    );
    arena::lobby_state::DirectoryRoom impossible;
    ASSERT_TRUE(impossible.ParseFromString(durable));
    impossible.set_lifecycle(2);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), impossible.SerializeAsString()}}
    ));
    EXPECT_FALSE(migration->load(*store));
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), durable}}
    ));
    const auto recovered = migration->load(*store);
    ASSERT_TRUE(recovered);
    committed = *recovered;
    commit(
        {RoomAbort{key, handoff.migration},
         RoomRetire{key, "source", 3, 0, proof}}
    );
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    const auto revision = committed->revision();
    commit(
        {RoomFreeze{key, handoff.migration},
         RoomAbort{key, handoff.migration}}
    );
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
}
TEST_F(
    RoomMigrationTest,
    OwnedSameValueAndMissingDeletionPreserveResultNamespaceContract
)
{
    commit(
        {RoomCreate{key, "source", image()},
         RoomCreate{{8, 20}, "other", image()}}
    );
    auto candidate = plan({RoomAccept{key, 1, input("accepted")}});
    auto writes = candidate.mutations();
    const std::string other = "room-directory/room/8/20";
    writes.push_back({other, store->snapshot()->values.at(other)});
    writes.push_back({"room-directory/replay/absent", std::nullopt});
    writes.push_back({"authority/core", "unowned-change"});
    auto ack = write(candidate.expectedRevision(), std::move(writes));
    ASSERT_TRUE(ack);
    auto result = migration
                      ->publish(std::move(candidate), *store, *ack);
    ASSERT_TRUE(result);
    EXPECT_EQ((*result)->find(key)->inbox.size(), 1);
    EXPECT_TRUE(migration->load(*store));
}
TEST_F(
    RoomMigrationTest,
    UnexpectedOwnedAdditionCannotHideBehindValidCandidate
)
{
    create();
    auto candidate = plan({RoomAccept{key, 1, input("accepted")}});
    auto writes = candidate.mutations();
    writes.push_back({"room-directory/unplanned", "unexpected"});
    const auto ack = write(
        candidate.expectedRevision(),
        std::move(writes)
    );
    ASSERT_TRUE(ack);
    auto result = migration
                      ->publish(std::move(candidate), *store, *ack);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Error::NotDurable);
    EXPECT_TRUE(room().inbox.empty());
}
TEST_F(
    RoomMigrationTest,
    UnexpectedOwnedDeletionCannotHideBehindValidCandidate
)
{
    commit(
        {RoomCreate{key, "source", image()},
         RoomCreate{{8, 20}, "other", image()}}
    );
    auto candidate = plan({RoomAccept{key, 1, input("accepted")}});
    auto writes = candidate.mutations();
    writes.push_back({"room-directory/room/8/20", std::nullopt});
    const auto ack = write(
        candidate.expectedRevision(),
        std::move(writes)
    );
    ASSERT_TRUE(ack);
    auto result = migration
                      ->publish(std::move(candidate), *store, *ack);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Error::NotDurable);
    EXPECT_NE(committed->find({8, 20}), nullptr);
}
TEST_F(
    RoomMigrationTest,
    SameBytesAndRevisionFromAnotherJournalDoNotProveThisBase
)
{
    create();
    const auto base = store->snapshot();
    auto candidate = plan({RoomAccept{key, 1, input("accepted")}});
    auto otherConfig = config;
    otherConfig.directory = config.directory / "other";
    std::filesystem::create_directories(otherConfig.directory);
    AtomicJournal other(io.get_executor(), otherConfig);
    const auto persist =
        [&](std::vector<AtomicJournal::Mutation> writes)
    {
        auto reply = std::make_shared<
            std::optional<AtomicJournal::Result>>();
        if (!other.commit(
                other.snapshot()->revision,
                std::move(writes),
                [reply](auto result) { *reply = result; }
            ))
            throw std::runtime_error("other journal admission failed"
            );
        wait([&] { return reply->has_value(); });
        if (!**reply)
            throw std::runtime_error("other journal commit failed");
        return ***reply;
    };
    std::vector<AtomicJournal::Mutation> seed;
    for (const auto& [name, value] : base->values)
        seed.push_back({name, value});
    EXPECT_EQ(persist(std::move(seed)), base->revision);
    EXPECT_EQ(other.snapshot()->values, base->values);
    const auto ack = persist(candidate.mutations());
    EXPECT_EQ(ack, candidate.expectedRevision() + 1);
    auto result = migration
                      ->publish(std::move(candidate), other, ack);
    EXPECT_FALSE(result);
    if (!result)
    {
        EXPECT_EQ(result.error(), Error::NotDurable);
    }
    other.stop();
    wait([&] { return other.stats().closed; });
}
TEST_F(
    RoomMigrationTest,
    ReopenFencesOldCandidateButRecoveredBaseSupportsFreshAuthorityCas
)
{
    create();
    const auto revision = committed->revision();
    auto stale = plan({});
    reopen();
    EXPECT_EQ(committed->revision(), revision);
    auto rejected = migration
                        ->publish(std::move(stale), *store, revision);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::NotDurable);
    auto fresh = plan({});
    auto same = migration
                    ->publish(std::move(fresh), *store, revision);
    ASSERT_TRUE(same);
    committed = *same;
    auto next = plan({});
    const auto ack = write(
        revision,
        {{"authority/core", "first-after-recovery"}}
    );
    ASSERT_TRUE(ack);
    EXPECT_TRUE(migration->publish(std::move(next), *store, *ack));
}
TEST_F(
    RoomMigrationTest,
    ReplayCountIncludesLastPlannedExtentAndRetiredHistoryAfterReopen
)
{
    close();
    config.maxKeys = 100000;
    open();
    create();
    constexpr std::uint64_t seeded = 65535;
    for (std::uint64_t start = 1; start <= seeded; start += 32768)
    {
        std::vector<AtomicJournal::Mutation> writes;
        for (auto n = start; n <= seeded && n < start + 32768; ++n)
        {
            arena::lobby_state::DirectoryReplay replay;
            replay.set_version(2);
            replay.set_room_id(key.room);
            replay.set_incarnation(key.incarnation);
            replay.set_first_tick(n);
            replay.set_last_tick(n);
            replay.set_payload("opaque");
            writes.push_back(
                {"room-directory/replay/7/19/" + std::to_string(n),
                 replay.SerializeAsString()}
            );
        }
        if (start > 1)
        {
            arena::lobby_state::DirectoryRoom record;
            ASSERT_TRUE(record.ParseFromString(
                store->snapshot()->values.at(roomStorageKey())
            ));
            record.set_next_sequence(seeded + 1);
            record.set_admitted_tick(seeded);
            record.mutable_image()->set_tick(seeded);
            record.mutable_image()->set_logical_tick(seeded);
            record.mutable_image()->set_cursor(seeded);
            record.mutable_image()->set_checksum(123);
            record.mutable_image()->set_checkpoint(
                "seeded-worker-image"
            );
            writes.push_back(
                {roomStorageKey(), record.SerializeAsString()}
            );
        }
        ASSERT_TRUE(
            write(store->snapshot()->revision, std::move(writes))
        );
    }
    auto loaded = migration->load(*store);
    ASSERT_TRUE(loaded);
    committed = *loaded;
    commit({RoomAccept{key, 1, tick(seeded + 1)}});
    commit({apply(
        "source",
        1,
        seeded + 1,
        seeded + 1,
        {{seeded + 1, {}}}
    )});
    const auto proof = roomImageFingerprint(key, room().image);
    commit({RoomRetire{key, "source", 1, room().image.cursor, proof}}
    );
    const auto retired = key;
    reopen();
    ASSERT_EQ(
        committed->find(retired)->lifecycle,
        RoomRouteLifecycle::Retired
    );
    key = {8, 20};
    create();
    commit({RoomAccept{key, 1, tick(1)}});
    const auto revision = committed->revision();
    const auto overflow = migration->plan(
        *committed,
        {apply("source", 1, 1, 1, {{1, {}}})},
        1
    );
    ASSERT_FALSE(overflow);
    EXPECT_EQ(overflow.error(), Error::Capacity);
    EXPECT_EQ(store->snapshot()->revision, revision);
    EXPECT_EQ(room().image.tick, 0);
    EXPECT_EQ(room().inbox.size(), 1);
    EXPECT_TRUE(migration->load(*store));
}
} // namespace

TEST_F(
    RoomMigrationTest,
    WeakRecordsShareUnchangedRoomsWithoutRetainingPayload
)
{
    create();
    const RoomIdentity other{8, 20};
    commit({RoomCreate{other, "other", image()}});
    auto prior = committed;
    const auto first = committed->weakRecord(key);
    const auto second = committed->weakRecord(other);
    const auto sameOwner = [](const auto& left, const auto& right) {
        return !left.owner_before(right) && !right.owner_before(left);
    };
    ASSERT_FALSE(first.expired());
    ASSERT_FALSE(second.expired());
    EXPECT_TRUE(committed->weakRecord({9999, 1}).expired());
    commit({RoomAccept{other, 1, input("other-input")}});
    EXPECT_TRUE(sameOwner(first, committed->weakRecord(key)));
    EXPECT_FALSE(sameOwner(second, committed->weakRecord(other)));
    EXPECT_FALSE(second.expired());
    prior.reset();
    EXPECT_TRUE(second.expired());
    EXPECT_FALSE(first.expired());
    commit({RoomAccept{key, 1, input("changed")}});
    EXPECT_TRUE(first.expired());
    EXPECT_FALSE(committed->weakRecord(key).expired());
}

TEST_F(RoomMigrationTest, RecoveredWeakRecordHasANewOwnershipIdentity)
{
    create();
    auto prior = committed;
    const auto old = committed->weakRecord(key);
    const auto revision = committed->revision();
    reopen();
    const auto recovered = committed->weakRecord(key);
    ASSERT_FALSE(old.expired());
    ASSERT_FALSE(recovered.expired());
    EXPECT_TRUE(
        old.owner_before(recovered) || recovered.owner_before(old)
    );
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(*prior->find(key), *committed->find(key));
    prior.reset();
    EXPECT_TRUE(old.expired());
    EXPECT_FALSE(recovered.expired());
}

TEST_F(
    RoomMigrationTest,
    LargeInterleavedBatchKeepsBaseAndOtherCandidatesIsolated
)
{
    create();
    const RoomIdentity other{8, 20}, untouched{9, 21};
    commit(
        {RoomCreate{other, "other", image()},
         RoomCreate{untouched, "untouched", image()}}
    );
    const auto base = committed;
    const auto original = *base->find(key);
    const auto otherOriginal = *base->find(other);
    const auto untouchedOwner = base->weakRecord(untouched);
    std::vector<RoomDirectoryCommand> commands;
    std::vector<RoomAppliedReply> replies;
    for (std::uint64_t n = 1; n <= 64; ++n)
    {
        commands.emplace_back(
            RoomAccept{key, 1, input("input/" + std::to_string(n))}
        );
        replies.push_back({n, "reply/" + std::to_string(n)});
    }
    commands.emplace_back(RoomAccept{other, 1, input("other-input")});
    commands.emplace_back(RoomAccept{key, 1, tick(1)});
    replies.push_back({65, {}});
    const auto applied = apply("source", 1, 1, 65, replies);
    commands.emplace_back(applied);
    commands.emplace_back(RoomPruneReceipts{key});
    commands.emplace_back(applied
    ); // Same-batch exact Apply/replay retry.
    commands.emplace_back(RoomAccept{key, 1, input("tail")});
    auto candidate = plan(std::move(commands));
    const auto final = *candidate.planned().find(key);
    EXPECT_EQ(final.image, applied.image);
    ASSERT_EQ(final.inbox.size(), 1U);
    EXPECT_EQ(final.inbox.front().sequence, 66U);
    EXPECT_EQ(final.inbox.front().operation.id, "tail");
    ASSERT_EQ(final.receipts.size(), 66U);
    EXPECT_TRUE(final.receipts.at("input/1").applied);
    EXPECT_EQ(final.receipts.at("input/1").response, "reply/1");
    EXPECT_EQ(final.receipts.at("input/64").response, "reply/64");
    EXPECT_FALSE(final.receipts.at("tail").applied);
    EXPECT_EQ(*base->find(key), original);
    EXPECT_EQ(*base->find(other), otherOriginal);
    auto sibling = plan({RoomAccept{key, 1, input("sibling")}});
    EXPECT_EQ(sibling.planned().find(key)->inbox.size(), 1U);
    EXPECT_EQ(sibling.planned().find(key)->nextSequence, 2U);
    EXPECT_EQ(*candidate.planned().find(key), final);
    const auto siblingFinal = *sibling.planned().find(key);
    const auto ack = write(
        candidate.expectedRevision(),
        candidate.mutations()
    );
    ASSERT_TRUE(ack);
    auto published = migration->publish(
        std::move(candidate),
        *store,
        *ack
    );
    ASSERT_TRUE(published);
    committed = *published;
    EXPECT_EQ(room(), final);
    EXPECT_EQ(*base->find(key), original);
    EXPECT_EQ(*sibling.planned().find(key), siblingFinal);
    const auto currentUntouched = committed->weakRecord(untouched);
    EXPECT_FALSE(untouchedOwner.owner_before(currentUntouched));
    EXPECT_FALSE(currentUntouched.owner_before(untouchedOwner));
    const auto otherFinal = *committed->find(other);
    reopen();
    EXPECT_EQ(room(), final);
    EXPECT_EQ(*committed->find(other), otherFinal);
}

TEST_F(
    RoomMigrationTest,
    CreatedRoomRetainsOrderedOwnerFencesAcrossOneBatch
)
{
    const auto base = committed;
    const RoomPrepare first{key, 1, 1, "target", 1000};
    const RoomPrepare second{key, 3, 2, "next-target", 2000};
    const std::vector<RoomDirectoryCommand> prefix{
        RoomCreate{key, "source", image()},
        RoomAccept{key, 1, input("before")},
        RoomAccept{key, 1, input("before")},
        first,
        RoomFreeze{key, 1},
        RoomAbort{key, 1}};
    auto staleCommands = prefix;
    staleCommands.emplace_back(RoomAccept{key, 1, input("stale")});
    staleCommands.emplace_back(RoomAccept{key, 3, input("after")});
    const auto stale = migration->plan(*base, staleCommands, 1);
    ASSERT_FALSE(stale);
    EXPECT_EQ(stale.error(), Error::StaleEpoch);
    EXPECT_EQ(base->size(), 0U);
    EXPECT_EQ(store->snapshot()->revision, base->revision());
    auto commands = prefix;
    commands.emplace_back(RoomAccept{key, 3, input("after")});
    commands.emplace_back(second);
    commit(std::move(commands));
    EXPECT_EQ(base->size(), 0U);
    EXPECT_EQ(room().owner, "source");
    EXPECT_EQ(room().ownerEpoch, 3U);
    ASSERT_EQ(room().inbox.size(), 2U);
    EXPECT_EQ(room().inbox[0].operation.id, "before");
    EXPECT_EQ(room().inbox[1].operation.id, "after");
    EXPECT_EQ(room().inbox[1].sequence, 2U);
    EXPECT_EQ(room().migrationWatermark, 2U);
    ASSERT_TRUE(room().handoff);
    EXPECT_EQ(room().handoff->phase, RoomMigrationPhase::Preparing);
    EXPECT_EQ(room().handoff->sourceEpoch, 3U);
    const auto saved = room();
    reopen();
    EXPECT_EQ(room(), saved);
}

TEST_F(
    RoomMigrationTest,
    InvalidIntermediateApplyCannotBeRepairedByALaterCommand
)
{
    create();
    const RoomIdentity other{8, 20};
    commit(
        {RoomCreate{other, "other", image()},
         RoomAccept{key, 1, input("committed")}}
    );
    const auto original = room();
    const auto otherOriginal = *committed->find(other);
    const auto durable = store->snapshot();
    auto sibling = plan({RoomAccept{key, 1, input("sibling")}});
    const auto siblingOriginal = *sibling.planned().find(key);
    const RoomApply invalid{
        key,
        "source",
        1,
        image(0, 2),
        {{1, "must-not-leak"}, {999, {}}},
        {}};
    const RoomApply repaired{
        key,
        "source",
        1,
        image(0, 2),
        {{1, "ok"}, {2, "ok"}},
        {}};
    const auto rejected = migration->plan(
        *committed,
        {RoomAccept{key, 1, input("staged")},
         RoomAccept{other, 1, input("other-staged")},
         invalid,
         repaired},
        1
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::Invalid);
    EXPECT_EQ(room(), original);
    EXPECT_EQ(*committed->find(other), otherOriginal);
    EXPECT_EQ(*sibling.planned().find(key), siblingOriginal);
    EXPECT_EQ(store->snapshot(), durable);
    EXPECT_FALSE(room().receipts.at("committed").applied);
    EXPECT_TRUE(room().receipts.at("committed").response.empty());
    // Error priority remains the first command's epoch fence.
    const auto stale = migration->plan(
        *committed,
        {RoomAccept{key, 0, input("stale")}, invalid, repaired},
        1
    );
    ASSERT_FALSE(stale);
    EXPECT_EQ(stale.error(), Error::StaleEpoch);
}

TEST_F(
    RoomMigrationTest,
    IntermediateReceiptCapacityStillRejectsBeforeLaterPruning
)
{
    close();
    limits.maxInbox = 2;
    limits.maxReceipts = 2;
    limits.receiptRetentionNanos = 10;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    commit({RoomAccept{key, 1, input("old")}});
    commit(
        {RoomApply{key, "source", 1, image(0, 1), {{1, "done"}}, {}}}
    );
    const auto original = room();
    const auto revision = committed->revision();
    const auto rejected = migration->plan(
        *committed,
        {RoomAccept{key, 1, input("new")},
         RoomAccept{key, 1, input("overflow")},
         RoomPruneReceipts{key}},
        100
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::Capacity);
    EXPECT_EQ(room(), original);
    EXPECT_EQ(store->snapshot()->revision, revision);
    // The same operations in valid order preserve the existing
    // policy.
    commit(
        {RoomPruneReceipts{key},
         RoomAccept{key, 1, input("new")},
         RoomAccept{key, 1, input("overflow")}},
        100
    );
    EXPECT_EQ(room().receipts.size(), 2U);
    EXPECT_FALSE(room().receipts.contains("old"));
}

TEST_F(
    RoomMigrationTest,
    RepeatedNoopsKeepTouchedAndUntouchedWeakOwnershipContracts
)
{
    create();
    const RoomIdentity untouched{8, 20};
    commit(
        {RoomCreate{untouched, "other", image()},
         RoomAccept{key, 1, input("once")}}
    );
    const auto base = committed;
    const auto oldTouched = base->weakRecord(key);
    const auto oldUntouched = base->weakRecord(untouched);
    const auto durable = store->snapshot();
    auto candidate = plan(
        {RoomAccept{key, 1, input("once")},
         RoomPruneReceipts{key},
         RoomAccept{key, 1, input("once")}}
    );
    EXPECT_TRUE(candidate.mutations().empty());
    EXPECT_EQ(*candidate.planned().find(key), *base->find(key));
    const auto newTouched = candidate.planned().weakRecord(key);
    const auto newUntouched = candidate.planned().weakRecord(untouched
    );
    // Existing behavior: a touched no-op gets a private record
    // identity; only rooms absent from the command stream retain the
    // base identity.
    EXPECT_TRUE(
        oldTouched.owner_before(newTouched) ||
        newTouched.owner_before(oldTouched)
    );
    EXPECT_FALSE(oldUntouched.owner_before(newUntouched));
    EXPECT_FALSE(newUntouched.owner_before(oldUntouched));
    auto published = migration->publish(
        std::move(candidate),
        *store,
        base->revision()
    );
    ASSERT_TRUE(published);
    committed = *published;
    EXPECT_EQ(committed->revision(), base->revision());
    EXPECT_EQ(store->snapshot(), durable);
    EXPECT_EQ(*committed->find(key), *base->find(key));
    const auto publishedTouched = committed->weakRecord(key);
    EXPECT_FALSE(newTouched.owner_before(publishedTouched));
    EXPECT_FALSE(publishedTouched.owner_before(newTouched));
}

class RoomEncodingScratchTest : public RoomMigrationTest
{
protected:
    void compareBatchAndSequential(
        const std::vector<RoomDirectoryCommand>& commands,
        std::int64_t now
    )
    {
        const auto initial = store->snapshot();
        const auto batchStart = initial->revision;
        auto candidate = plan(commands, now);
        const bool batchWrites = !candidate.mutations().empty();
        std::uint64_t ack = candidate.expectedRevision();
        if (batchWrites)
        {
            const auto written = write(ack, candidate.mutations());
            ASSERT_TRUE(written);
            ack = *written;
        }
        const auto published = migration->publish(
            std::move(candidate),
            *store,
            ack
        );
        ASSERT_TRUE(published);
        committed = *published;
        const auto batchDirectory = committed;
        const auto batchDurable = store->snapshot();
        EXPECT_EQ(
            batchDurable->revision,
            batchStart + (batchWrites ? 1U : 0U)
        );
        reopen();
        EXPECT_EQ(store->snapshot()->values, batchDurable->values);
        for (const auto id : batchDirectory->ids())
            EXPECT_EQ(
                *committed->find(id),
                *batchDirectory->find(id)
            );

        close();
        struct RestoreDirectory
        {
            std::filesystem::path& current;
            std::filesystem::path original;
            ~RestoreDirectory()
            {
                current = original;
            }
        } restore{config.directory, config.directory};
        config.directory /= "sequential";
        std::filesystem::create_directories(config.directory);
        open();
        // Seed complete durable values without requiring the
        // aggregate initial state to fit one four-MiB WAL
        // transaction.
        for (const auto& [name, value] : initial->values)
            ASSERT_TRUE(
                write(store->snapshot()->revision, {{name, value}})
            );
        reopen();
        EXPECT_EQ(store->snapshot()->values, initial->values);
        const auto sequentialStart = store->snapshot()->revision;
        std::uint64_t sequentialWrites = 0;
        for (const auto& command : commands)
        {
            const auto before = store->snapshot()->revision;
            commit({command}, now);
            const auto after = store->snapshot()->revision;
            EXPECT_TRUE(after == before || after == before + 1);
            sequentialWrites += after - before;
        }
        EXPECT_EQ(
            store->snapshot()->revision,
            sequentialStart + sequentialWrites
        );
        // DirectoryMeta contains version/boot, not a transaction
        // revision. Compare complete stored bytes; journal revision
        // counts are above.
        EXPECT_EQ(store->snapshot()->values, batchDurable->values);
        for (const auto id : batchDirectory->ids())
            EXPECT_EQ(
                *committed->find(id),
                *batchDirectory->find(id)
            );
        reopen();
        EXPECT_EQ(store->snapshot()->values, batchDurable->values);
        for (const auto id : batchDirectory->ids())
            EXPECT_EQ(
                *committed->find(id),
                *batchDirectory->find(id)
            );
    }
};

TEST_F(
    RoomEncodingScratchTest,
    CrossRoomCapacityHighWaterKeepsCanonicalBytesAndClearsOptionalFields
)
{
    close();
    limits.maxInbox = 512;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    const std::vector<RoomIdentity> largeRooms{
        key,
        RoomIdentity{8, 20},
        RoomIdentity{9, 21}};
    const RoomIdentity small{10, 22}, empty{11, 23};
    std::vector<RoomDirectoryCommand> creates;
    for (std::size_t n = 0; n < largeRooms.size(); ++n)
    {
        auto value = image();
        value.checkpoint = std::string((n + 1) * 1024, 'i');
        creates.emplace_back(RoomCreate{
            largeRooms[n],
            std::string(n + 1, 's'),
            std::move(value)});
    }
    auto tiny = image();
    tiny.checkpoint = "z";
    creates.emplace_back(RoomCreate{small, "s", tiny});
    creates.emplace_back(RoomCreate{empty, "e", tiny});
    commit(std::move(creates));
    for (std::size_t roomIndex = 0; roomIndex < largeRooms.size();
         ++roomIndex)
    {
        std::vector<RoomAppliedReply> replies;
        for (unsigned block = 0; block < 3; ++block)
        {
            std::vector<RoomDirectoryCommand> accepts;
            for (unsigned n = block * 100; n < (block + 1) * 100; ++n)
            {
                const auto id = "receipt/" + std::to_string(1000 + n);
                accepts.emplace_back(
                    RoomAccept{largeRooms[roomIndex], 1, input(id)}
                );
                replies.push_back(
                    {n + 1,
                     n / 100 == roomIndex
                         ? std::string(28 * 1024, 'r')
                         : std::string{}}
                );
            }
            commit(std::move(accepts));
        }
        auto value = image(0, 300);
        value.checkpoint = std::string((roomIndex + 1) * 1024, 'i');
        commit({RoomApply{
            largeRooms[roomIndex],
            std::string(roomIndex + 1, 's'),
            1,
            std::move(value),
            std::move(replies),
            {}}});
    }
    commit({RoomPrepare{key, 1, 1, std::string(80, 't'), 1000}});
    const auto base = committed;
    const auto original = *base->find(key);
    auto sibling = plan({RoomPruneReceipts{key}}, 2);
    const auto siblingOriginal = *sibling.planned().find(key);
    const auto smallInput = RoomOperation{
        "pending",
        RoomIngressKind::Input,
        0,
        "x"};
    // Distinct rows retain their response capacities after Clear.
    // These three valid records put large responses at disjoint
    // receipt indices; no-op encoding must not grow the retained
    // scratch without a bound.
    compareBatchAndSequential(
        {RoomPruneReceipts{largeRooms[0]},
         RoomPruneReceipts{largeRooms[1]},
         RoomPruneReceipts{largeRooms[2]},
         RoomAccept{small, 1, smallInput},
         RoomPruneReceipts{empty}},
        2
    );
    EXPECT_EQ(*base->find(key), original);
    EXPECT_EQ(*sibling.planned().find(key), siblingOriginal);
    const auto durable = store->snapshot();
    const auto stored = [&](RoomIdentity id) -> const std::string&
    {
        return durable->values.at(
            "room-directory/room/" + std::to_string(id.room) + "/" +
            std::to_string(id.incarnation)
        );
    };
    arena::lobby_state::DirectoryRoom first, second, pending, vacant;
    ASSERT_TRUE(first.ParseFromString(stored(largeRooms[0])));
    ASSERT_TRUE(second.ParseFromString(stored(largeRooms[1])));
    ASSERT_TRUE(pending.ParseFromString(stored(small)));
    ASSERT_TRUE(vacant.ParseFromString(stored(empty)));
    EXPECT_TRUE(first.has_handoff());
    EXPECT_FALSE(second.has_handoff());
    EXPECT_FALSE(pending.has_handoff());
    ASSERT_EQ(pending.receipts_size(), 1);
    EXPECT_FALSE(pending.receipts(0).applied());
    EXPECT_TRUE(pending.receipts(0).response().empty());
    EXPECT_EQ(pending.inbox_size(), 1);
    EXPECT_FALSE(vacant.has_handoff());
    EXPECT_EQ(vacant.receipts_size(), 0);
    EXPECT_EQ(vacant.inbox_size(), 0);
    EXPECT_EQ(vacant.image().checkpoint(), "z");
}

TEST_F(
    RoomEncodingScratchTest,
    ShrinkingReceiptsImagesAndResponsesMatchSequentialDurability
)
{
    close();
    limits.receiptRetentionNanos = 10;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    std::vector<RoomDirectoryCommand> accepts;
    std::vector<RoomAppliedReply> replies;
    for (unsigned n = 1; n <= 16; ++n)
    {
        auto operation = input("old/" + std::to_string(n));
        operation.payload = std::string(1024, 'p');
        accepts.emplace_back(RoomAccept{key, 1, std::move(operation)}
        );
        replies.push_back({n, std::string(2048, 'r')});
    }
    commit(std::move(accepts));
    auto large = image(0, 16);
    large.checkpoint = std::string(48 * 1024, 'i');
    commit(
        {RoomApply{key, "source", 1, large, std::move(replies), {}}}
    );
    const auto base = committed;
    const auto original = room();
    auto sibling = plan({RoomAccept{key, 1, input("sibling")}}, 2);
    const auto siblingOriginal = *sibling.planned().find(key);
    auto tiny = image(0, 17);
    tiny.checkpoint = "z";
    compareBatchAndSequential(
        {RoomPruneReceipts{key},
         RoomAccept{key, 1, input("new")},
         RoomApply{key, "source", 1, tiny, {{17, {}}}, {}},
         RoomAccept{key, 1, input("tail")}},
        100
    );
    EXPECT_EQ(*base->find(key), original);
    EXPECT_EQ(*sibling.planned().find(key), siblingOriginal);
    EXPECT_EQ(room().image, tiny);
    ASSERT_EQ(room().receipts.size(), 2U);
    EXPECT_TRUE(room().receipts.at("new").applied);
    EXPECT_TRUE(room().receipts.at("new").response.empty());
    EXPECT_FALSE(room().receipts.at("tail").applied);
    EXPECT_TRUE(room().receipts.at("tail").response.empty());
    ASSERT_EQ(room().inbox.size(), 1U);
    EXPECT_EQ(room().inbox.front().operation.id, "tail");
}

TEST_F(
    RoomMigrationTest,
    SparseUnorderedReceiptSequencesRemainCanonicalNearExhaustion
)
{
    create();
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    arena::lobby_state::DirectoryRoom record;
    ASSERT_TRUE(record.ParseFromString(
        store->snapshot()->values.at(roomStorageKey())
    ));
    record.mutable_image()->set_cursor(maximum - 2);
    record.mutable_image()->set_checkpoint("opaque-near-maximum");
    record.set_next_sequence(maximum - 1);
    const std::vector<std::pair<std::string, std::uint64_t>> receipts{
        {"a-high", maximum - 3},
        {"b-low", 3},
        {"c-middle", maximum / 2},
        {"d-near", maximum - 9}};
    for (const auto& [id, sequence] : receipts)
    {
        auto* row = record.add_receipts();
        row->set_id(id);
        row->set_sequence(sequence);
        row->set_fingerprint(std::string(32, 'f'));
        row->set_expires_at(1000);
        row->set_applied(true);
        row->set_response("durable-result");
    }
    const auto canonical = record.SerializeAsString();
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), canonical}}
    ));
    auto loaded = migration->load(*store);
    ASSERT_TRUE(loaded);
    committed = *loaded;
    EXPECT_EQ(room().receipts.size(), receipts.size());
    const auto revision = committed->revision();
    commit({RoomPruneReceipts{key}}, 1);
    EXPECT_EQ(committed->revision(), revision);
    EXPECT_EQ(
        store->snapshot()->values.at(roomStorageKey()),
        canonical
    );
    const auto last = input("last-available");
    commit({RoomAccept{key, 1, last}}, 1);
    EXPECT_EQ(room().nextSequence, maximum);
    ASSERT_EQ(room().inbox.size(), 1U);
    EXPECT_EQ(room().inbox.front().sequence, maximum - 1);
    const auto accepted = room();
    const auto acceptedRevision = committed->revision();
    // A retry is checked before exhaustion and must remain an exact
    // no-op.
    commit({RoomAccept{key, 1, last}}, 1);
    EXPECT_EQ(committed->revision(), acceptedRevision);
    EXPECT_EQ(room(), accepted);
    const auto exhausted = migration->plan(
        *committed,
        {RoomAccept{key, 1, input("fresh-after-maximum")}},
        1
    );
    ASSERT_FALSE(exhausted);
    EXPECT_EQ(exhausted.error(), Error::Exhausted);
    EXPECT_EQ(room(), accepted);
    EXPECT_EQ(store->snapshot()->revision, acceptedRevision);
    reopen();
    EXPECT_EQ(room(), accepted);
}

TEST_F(
    RoomMigrationTest,
    DuplicateReceiptSequencesFailCanonicalLoadAndRepairExactly
)
{
    create();
    const auto originalBytes = store->snapshot()->values.at(
        roomStorageKey()
    );
    const std::vector<std::vector<std::uint64_t>> duplicatePatterns{
        {7, 7, 47, 91},
        {7, 31, 47, 7}};
    for (const auto& sequences : duplicatePatterns)
    {
        arena::lobby_state::DirectoryRoom record;
        ASSERT_TRUE(record.ParseFromString(originalBytes));
        record.mutable_image()->set_cursor(100);
        record.set_next_sequence(101);
        // Keep repeated rows in canonical ID order. Only the sequence
        // uniqueness invariant is violated, at adjacent or distant
        // rows.
        for (std::size_t n = 0; n < sequences.size(); ++n)
        {
            auto* row = record.add_receipts();
            row->set_id(std::string(1, static_cast<char>('a' + n)));
            row->set_sequence(sequences[n]);
            row->set_fingerprint(std::string(32, 'f'));
            row->set_expires_at(1000);
            row->set_applied(true);
            row->set_response("saved");
        }
        const auto prior = committed;
        const auto priorRoom = room();
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), record.SerializeAsString()}}
        ));
        const auto invalid = migration->load(*store);
        ASSERT_FALSE(invalid);
        EXPECT_EQ(invalid.error(), Error::Invalid);
        EXPECT_EQ(committed, prior);
        EXPECT_EQ(room(), priorRoom);
        record.mutable_receipts(1)->set_sequence(31);
        record.mutable_receipts(3)->set_sequence(91);
        const auto repaired = record.SerializeAsString();
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), repaired}}
        ));
        const auto recovered = migration->load(*store);
        ASSERT_TRUE(recovered);
        committed = *recovered;
        ASSERT_EQ(room().receipts.size(), 4U);
        EXPECT_EQ(room().receipts.at("a").sequence, 7U);
        EXPECT_EQ(room().receipts.at("b").sequence, 31U);
        EXPECT_EQ(room().receipts.at("c").sequence, 47U);
        EXPECT_EQ(room().receipts.at("d").sequence, 91U);
        const auto revision = committed->revision();
        commit({RoomPruneReceipts{key}}, 1);
        EXPECT_EQ(committed->revision(), revision);
        EXPECT_EQ(
            store->snapshot()->values.at(roomStorageKey()),
            repaired
        );
        const auto saved = room();
        reopen();
        EXPECT_EQ(room(), saved);
    }
}

TEST_F(
    RoomMigrationTest,
    IntermediateWireLimitIsExactAndCannotBeRepairedByLaterPruning
)
{
    close();
    limits.receiptRetentionNanos = 10;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    std::vector<RoomDirectoryCommand> accepts;
    std::vector<RoomAppliedReply> replies;
    for (std::uint64_t n = 1; n <= 128; ++n)
    {
        accepts.emplace_back(RoomAccept{
            key,
            1,
            input("input/" + std::to_string(1000 + n))});
        replies.push_back({n, std::string(32 * 1024, 'r')});
    }
    commit(std::move(accepts), 1);
    const auto base = committed;
    const auto before = room();
    const auto durable = store->snapshot();
    auto sibling = plan({RoomPruneReceipts{key}}, 100);
    const auto siblingBefore = *sibling.planned().find(key);
    const auto appliedImage = image(0, 128);
    arena::lobby_state::DirectoryRoom oracle;
    ASSERT_TRUE(
        oracle.ParseFromString(durable->values.at(roomStorageKey()))
    );
    oracle.clear_inbox();
    oracle.mutable_image()->set_cursor(appliedImage.cursor);
    oracle.mutable_image()->set_checkpoint(appliedImage.checkpoint);
    for (auto& receipt : *oracle.mutable_receipts())
    {
        receipt.set_applied(true);
        receipt.set_response(std::string(32 * 1024, 'r'));
    }
    constexpr std::size_t boundary = 4 * 1024 * 1024;
    // Let the actual generated protobuf oracle tune the last
    // response; this does not duplicate the production wire-size
    // calculation.
    for (unsigned attempt = 0; attempt < 8; ++attempt)
    {
        const auto size = oracle.ByteSizeLong();
        if (size == boundary)
            break;
        auto* last = oracle.mutable_receipts(127);
        const auto length = last->response().size();
        if (size > boundary)
        {
            ASSERT_LE(size - boundary, length);
            last->set_response(
                std::string(length - (size - boundary), 'r')
            );
        }
        else
        {
            ASSERT_LE(
                length + (boundary - size),
                limits.maxOperationBytes
            );
            last->set_response(
                std::string(length + (boundary - size), 'r')
            );
        }
    }
    ASSERT_EQ(oracle.ByteSizeLong(), boundary);
    ASSERT_EQ(oracle.SerializeAsString().size(), boundary);
    replies.back().response = oracle.receipts(127).response();
    const RoomApply
        exact{key, "source", 1, appliedImage, replies, {}};
    auto over = exact;
    over.replies.back().response.push_back('x');
    auto overOracle = oracle;
    overOracle.mutable_receipts(127)->mutable_response()->push_back(
        'x'
    );
    ASSERT_EQ(overOracle.SerializeAsString().size(), boundary + 1);
    const auto rejected = migration->plan(
        *base,
        {over,
         RoomPruneReceipts{key},
         RoomAccept{key, 0, input("later-invalid")}},
        100
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::Capacity);
    EXPECT_EQ(room(), before);
    EXPECT_EQ(*sibling.planned().find(key), siblingBefore);
    EXPECT_EQ(store->snapshot(), durable);
    // Exactly four MiB passes the room gate, but alone cannot fit the
    // final transaction once its storage key and framing are
    // included.
    const auto aggregate = migration->plan(*base, {exact}, 100);
    ASSERT_FALSE(aggregate);
    EXPECT_EQ(aggregate.error(), Error::Capacity);
    commit({exact, RoomPruneReceipts{key}}, 100);
    EXPECT_EQ(committed->revision(), base->revision() + 1);
    EXPECT_EQ(room().image, appliedImage);
    EXPECT_TRUE(room().inbox.empty());
    EXPECT_TRUE(room().receipts.empty());
    EXPECT_EQ(*base->find(key), before);
    EXPECT_EQ(*sibling.planned().find(key), siblingBefore);
    oracle.clear_receipts();
    EXPECT_EQ(
        store->snapshot()->values.at(roomStorageKey()),
        oracle.SerializeAsString()
    );
    const auto saved = room();
    reopen();
    EXPECT_EQ(room(), saved);
    EXPECT_EQ(
        store->snapshot()->values.at(roomStorageKey()),
        oracle.SerializeAsString()
    );
}

TEST_F(
    RoomEncodingScratchTest,
    WireBoundariesMatchBatchedAndSequentialCanonicalDurability
)
{
    close();
    limits.receiptRetentionNanos = 63;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    const RoomIdentity other{128, 16384};
    const auto ownerA = std::string(127, 'a');
    const auto ownerB = std::string(128, 'b');
    auto imageA = image(), imageB = image();
    imageA.checksum = 127;
    imageB.checksum = 128;
    imageA.checkpoint = std::string(127, 'i');
    imageB.checkpoint = std::string(128, 'j');
    commit(
        {RoomCreate{key, ownerA, imageA},
         RoomCreate{other, ownerB, imageB}},
        0
    );
    const auto oldA = std::string(127, 'o'),
               oldB = std::string(128, 'p');
    commit(
        {RoomAccept{
             key,
             1,
             {oldA,
              RoomIngressKind::Input,
              0,
              std::string(127, 'x')}},
         RoomAccept{
             other,
             1,
             {oldB,
              RoomIngressKind::Input,
              0,
              std::string(128, 'y')}}},
        0
    );
    imageA.cursor = imageB.cursor = 1;
    commit(
        {RoomApply{
             key,
             ownerA,
             1,
             imageA,
             {{1, std::string(127, 'r')}},
             {}},
         RoomApply{
             other,
             ownerB,
             1,
             imageB,
             {{1, std::string(128, 's')}},
             {}}},
        0
    );
    // Sparse applied history is legal after pruning. Seed exact
    // canonical cursors so new inputs cross both uint64 varint
    // boundaries.
    std::vector<AtomicJournal::Mutation> seeded;
    for (const auto id : {key, other})
    {
        const auto name = "room-directory/room/" +
                          std::to_string(id.room) + "/" +
                          std::to_string(id.incarnation);
        arena::lobby_state::DirectoryRoom row;
        ASSERT_TRUE(
            row.ParseFromString(store->snapshot()->values.at(name))
        );
        const auto next = id == key ? 16383U : 127U;
        row.mutable_image()->set_cursor(next - 1);
        row.set_next_sequence(next);
        seeded.push_back({name, row.SerializeAsString()});
    }
    ASSERT_TRUE(write(store->snapshot()->revision, std::move(seeded))
    );
    reopen();
    const auto base = committed;
    const auto before = room();
    const auto newA = std::string(128, 'q'),
               newB = std::string(127, 'r');
    compareBatchAndSequential(
        {RoomAccept{
             key,
             1,
             {newA,
              RoomIngressKind::Input,
              0,
              std::string(128, 'u')}},
         RoomAccept{
             other,
             1,
             {newB,
              RoomIngressKind::Input,
              0,
              std::string(127, 'v')}},
         RoomAccept{
             key,
             1,
             {"tail-a",
              RoomIngressKind::Input,
              0,
              std::string(16383, 'x')}},
         RoomAccept{
             other,
             1,
             {"tail-b",
              RoomIngressKind::Input,
              0,
              std::string(16384, 'y')}},
         RoomPrepare{key, 1, 1, std::string(127, 't'), 63},
         RoomPrepare{other, 1, 1, std::string(128, 'z'), 64},
         RoomPruneReceipts{key}},
        1
    );
    EXPECT_EQ(*base->find(key), before);
    EXPECT_EQ(room().receipts.at(oldA).expiresAt, 63);
    EXPECT_EQ(room().receipts.at(newA).expiresAt, 64);
    EXPECT_EQ(room().receipts.at(newA).sequence, 16383U);
    EXPECT_EQ(room().receipts.at("tail-a").sequence, 16384U);
    const auto* second = committed->find(other);
    ASSERT_TRUE(second);
    EXPECT_EQ(second->receipts.at(newB).sequence, 127U);
    EXPECT_EQ(second->receipts.at("tail-b").sequence, 128U);
    ASSERT_TRUE(room().handoff);
    ASSERT_TRUE(second->handoff);
    EXPECT_EQ(room().handoff->deadline, 63);
    EXPECT_EQ(second->handoff->deadline, 64);
}

TEST_F(
    RoomEncodingScratchTest,
    InterleavedRoomsAndIncarnationsKeepIndependentOperationDigests
)
{
    create();
    const RoomIdentity other{8, 20},
        replacement{key.room, key.incarnation + 1};
    commit({RoomCreate{other, "other", image()}});
    const auto base = committed;
    const auto before = room();
    const RoomOperation left{
        "same-id",
        RoomIngressKind::Input,
        0,
        "left"};
    const RoomOperation right{
        "same-id",
        RoomIngressKind::Input,
        0,
        "right"};
    const RoomOperation fresh{
        "same-id",
        RoomIngressKind::Input,
        0,
        "new-life"};
    const auto appliedImage = image(0, 1);
    compareBatchAndSequential(
        {RoomAccept{key, 1, left},
         RoomAccept{other, 1, right},
         RoomPruneReceipts{key},
         RoomPruneReceipts{other},
         RoomPruneReceipts{key},
         RoomApply{key, "source", 1, appliedImage, {{1, "done"}}, {}},
         RoomRetire{
             key,
             "source",
             1,
             1,
             roomImageFingerprint(key, appliedImage)},
         RoomCreate{replacement, "replacement", image()},
         RoomAccept{replacement, 1, fresh},
         RoomPruneReceipts{other},
         RoomPruneReceipts{replacement}},
        1
    );
    EXPECT_EQ(*base->find(key), before);
    EXPECT_EQ(room().lifecycle, RoomRouteLifecycle::Retired);
    const auto* peer = committed->find(other);
    const auto* next = committed->find(replacement);
    ASSERT_TRUE(peer);
    ASSERT_TRUE(next);
    ASSERT_EQ(peer->inbox.size(), 1U);
    ASSERT_EQ(next->inbox.size(), 1U);
    EXPECT_EQ(peer->inbox.front().sequence, 1U);
    EXPECT_EQ(next->inbox.front().sequence, 1U);
    EXPECT_EQ(peer->inbox.front().operation, right);
    EXPECT_EQ(next->inbox.front().operation, fresh);
}

TEST_F(
    RoomEncodingScratchTest,
    PrunedOperationIdCanReturnWithNewSequenceAndPayload
)
{
    close();
    limits.receiptRetentionNanos = 10;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    const RoomOperation old{
        "reused",
        RoomIngressKind::Input,
        0,
        "old"};
    const RoomOperation fresh{
        "reused",
        RoomIngressKind::Input,
        0,
        "new"};
    commit({RoomAccept{key, 1, old}}, 1);
    const auto base = committed;
    const auto before = room();
    const auto conflict = migration->plan(
        *base,
        {RoomPruneReceipts{key}, RoomAccept{key, 1, fresh}},
        100
    );
    ASSERT_FALSE(conflict);
    EXPECT_EQ(conflict.error(), Error::Conflict);
    EXPECT_EQ(room(), before);
    compareBatchAndSequential(
        {RoomPruneReceipts{key},
         RoomApply{key, "source", 1, image(0, 1), {{1, "done"}}, {}},
         RoomPruneReceipts{key},
         RoomAccept{key, 1, fresh},
         RoomPruneReceipts{key},
         RoomAccept{key, 1, fresh}},
        100
    );
    EXPECT_EQ(*base->find(key), before);
    ASSERT_EQ(room().inbox.size(), 1U);
    EXPECT_EQ(room().inbox.front().sequence, 2U);
    EXPECT_EQ(room().inbox.front().operation, fresh);
    ASSERT_EQ(room().receipts.size(), 1U);
    EXPECT_EQ(room().receipts.at("reused").sequence, 2U);
    EXPECT_FALSE(room().receipts.at("reused").applied);
}

TEST_F(
    RoomMigrationTest,
    NearMaximumCachedSequencesSurvivePrefixApplyAndExhaustion
)
{
    create();
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    arena::lobby_state::DirectoryRoom record;
    ASSERT_TRUE(record.ParseFromString(
        store->snapshot()->values.at(roomStorageKey())
    ));
    record.mutable_image()->set_cursor(maximum - 3);
    record.set_next_sequence(maximum - 2);
    ASSERT_TRUE(write(
        store->snapshot()->revision,
        {{roomStorageKey(), record.SerializeAsString()}}
    ));
    reopen();
    const RoomOperation first{
        "first",
        RoomIngressKind::Input,
        0,
        "a"};
    const RoomOperation last{"last", RoomIngressKind::Input, 0, "b"};
    const auto applied = image(0, maximum - 2);
    commit(
        {RoomAccept{key, 1, first},
         RoomAccept{key, 1, last},
         RoomPruneReceipts{key},
         RoomApply{
             key,
             "source",
             1,
             applied,
             {{maximum - 2, "ok"}},
             {}},
         RoomPruneReceipts{key},
         RoomAccept{key, 1, last},
         RoomPruneReceipts{key}},
        1
    );
    EXPECT_EQ(room().nextSequence, maximum);
    EXPECT_EQ(room().image.cursor, maximum - 2);
    ASSERT_EQ(room().inbox.size(), 1U);
    EXPECT_EQ(room().inbox.front().sequence, maximum - 1);
    EXPECT_EQ(room().inbox.front().operation, last);
    EXPECT_TRUE(room().receipts.at("first").applied);
    EXPECT_FALSE(room().receipts.at("last").applied);
    const auto saved = room();
    const auto revision = committed->revision();
    commit({RoomPruneReceipts{key}, RoomAccept{key, 1, last}}, 1);
    EXPECT_EQ(committed->revision(), revision);
    const auto exhausted = migration->plan(
        *committed,
        {RoomPruneReceipts{key},
         RoomAccept{key, 1, input("fresh-after-maximum")}},
        1
    );
    ASSERT_FALSE(exhausted);
    EXPECT_EQ(exhausted.error(), Error::Exhausted);
    EXPECT_EQ(room(), saved);
    EXPECT_EQ(store->snapshot()->revision, revision);
    reopen();
    EXPECT_EQ(room(), saved);
}

TEST_F(
    RoomMigrationTest,
    FailedPlanDigestHistoryCannotEscapeOrHideCorruptRecovery
)
{
    create();
    const auto base = committed;
    const auto before = room();
    const auto durable = store->snapshot();
    const RoomOperation abandoned{
        "same",
        RoomIngressKind::Input,
        0,
        "abandoned"};
    const RoomOperation fresh{
        "same",
        RoomIngressKind::Input,
        0,
        "fresh"};
    const RoomOperation siblingInput{
        "same",
        RoomIngressKind::Input,
        0,
        "sibling"};
    auto sibling = plan({RoomAccept{key, 1, siblingInput}}, 1);
    const auto siblingBefore = *sibling.planned().find(key);
    const auto failed = migration->plan(
        *base,
        {RoomAccept{key, 1, abandoned},
         RoomPruneReceipts{key},
         RoomApply{
             key,
             "source",
             1,
             image(0, 1),
             {{999, "invalid"}},
             {}}},
        1
    );
    ASSERT_FALSE(failed);
    EXPECT_EQ(failed.error(), Error::Invalid);
    EXPECT_EQ(room(), before);
    EXPECT_EQ(*sibling.planned().find(key), siblingBefore);
    EXPECT_EQ(store->snapshot(), durable);
    commit({RoomAccept{key, 1, fresh}, RoomPruneReceipts{key}}, 1);
    ASSERT_EQ(room().inbox.size(), 1U);
    EXPECT_EQ(room().inbox.front().sequence, 1U);
    EXPECT_EQ(room().inbox.front().operation, fresh);
    EXPECT_EQ(*base->find(key), before);
    EXPECT_EQ(*sibling.planned().find(key), siblingBefore);
    const auto saved = room();
    const auto bytes = store->snapshot()->values.at(roomStorageKey());
    for (unsigned damage = 0; damage < 2; ++damage)
    {
        const auto good = committed;
        arena::lobby_state::DirectoryRoom corrupted;
        ASSERT_TRUE(corrupted.ParseFromString(bytes));
        ASSERT_EQ(corrupted.inbox_size(), 1);
        ASSERT_EQ(corrupted.receipts_size(), 1);
        if (damage == 0)
        {
            // The old digest no longer describes the operation on
            // disk.
            corrupted.mutable_inbox(0)
                ->mutable_operation()
                ->set_payload("changed-after-plan");
        }
        else
        {
            auto digest = corrupted.receipts(0).fingerprint();
            ASSERT_EQ(digest.size(), 32U);
            digest[0] = static_cast<char>(
                static_cast<unsigned char>(digest[0]) ^ 1U
            );
            corrupted.mutable_receipts(0)->set_fingerprint(digest);
        }
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), corrupted.SerializeAsString()}}
        ));
        const auto invalid = migration->load(*store);
        ASSERT_FALSE(invalid);
        EXPECT_EQ(invalid.error(), Error::Invalid);
        EXPECT_EQ(committed, good);
        EXPECT_EQ(room(), saved);
        EXPECT_EQ(*sibling.planned().find(key), siblingBefore);
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), bytes}}
        ));
        reopen();
        EXPECT_EQ(room(), saved);
    }
}

#include <algorithm>

#include "../../services/lobby/src/CutoffBudget.h"

class TickPlanReuseTest : public RoomMigrationTest
{
protected:
    static void sameCandidate(
        const RoomMigration::Candidate& actual,
        const RoomMigration::Candidate& reference
    )
    {
        EXPECT_EQ(
            actual.expectedRevision(),
            reference.expectedRevision()
        );
        EXPECT_EQ(
            actual.planned().revision(),
            reference.planned().revision()
        );
        EXPECT_EQ(
            actual.planned().controlRevision(),
            reference.planned().controlRevision()
        );
        ASSERT_EQ(
            actual.mutations().size(),
            reference.mutations().size()
        );
        for (std::size_t n = 0; n < actual.mutations().size(); ++n)
        {
            EXPECT_EQ(
                actual.mutations()[n].key,
                reference.mutations()[n].key
            );
            EXPECT_EQ(
                actual.mutations()[n].value,
                reference.mutations()[n].value
            );
        }
        ASSERT_EQ(actual.planned().ids(), reference.planned().ids());
        for (const auto id : actual.planned().ids())
            EXPECT_EQ(
                *actual.planned().find(id),
                *reference.planned().find(id)
            );
    }

    std::expected<RoomMigration::Candidate, Error> extend(
        const std::vector<RoomDirectoryCommand>& prefix,
        const std::vector<RoomDirectoryCommand>& suffix,
        std::int64_t now = 7
    )
    {
        auto seed = migration->plan(*committed, prefix, now);
        if (!seed)
            return std::unexpected(seed.error());
        return migration->extendTicks(std::move(*seed), suffix, now);
    }
};

TEST_F(
    TickPlanReuseTest,
    SameRoomPrefixKeepsCanonicalBytesAndRealWalFence
)
{
    create();
    const auto base = committed;
    const std::vector<RoomDirectoryCommand> prefix{
        RoomAccept{key, 1, input("first")}};
    const std::vector<RoomDirectoryCommand> suffix{
        RoomAccept{key, 1, tick(1)}};
    auto all = prefix;
    all.insert(all.end(), suffix.begin(), suffix.end());
    auto reference = migration->plan(*base, all, 7);
    auto seed = migration->plan(*base, prefix, 7);
    ASSERT_TRUE(reference);
    ASSERT_TRUE(seed);
    const auto prefixRecord = seed->planned().weakRecord(key).lock();
    ASSERT_TRUE(prefixRecord);
    const auto prefixValue = *prefixRecord;
    auto actual = migration->extendTicks(std::move(*seed), suffix, 7);
    ASSERT_TRUE(actual);
    sameCandidate(*actual, *reference);
    EXPECT_EQ(*prefixRecord, prefixValue);
    EXPECT_TRUE(base->find(key)->inbox.empty());
    ASSERT_EQ(actual->planned().find(key)->inbox.size(), 2u);

    auto result = std::make_shared<
        std::optional<AtomicJournal::Result>>();
    holdSync = true;
    ASSERT_TRUE(store->commit(
        actual->expectedRevision(),
        actual->mutations(),
        [result](auto value) { result->emplace(std::move(value)); }
    ));
    wait([] { return enteredSync.load(); });
    EXPECT_FALSE(result->has_value());
    EXPECT_EQ(store->snapshot()->revision, base->revision());
    const auto early = migration->publish(
        std::move(*actual),
        *store,
        base->revision() + 1
    );
    ASSERT_FALSE(early);
    EXPECT_EQ(early.error(), Error::NotDurable);
    holdSync = false;
    syncChanged.notify_all();
    wait([&] { return result->has_value(); });
    ASSERT_TRUE(**result);
    auto published = migration->publish(
        std::move(*actual),
        *store,
        ***result
    );
    ASSERT_TRUE(published);
    committed = *published;
    EXPECT_EQ(*committed->find(key), *reference->planned().find(key));
    const auto final = *committed->find(key);
    reopen();
    EXPECT_EQ(room(), final);
    EXPECT_EQ(*prefixRecord, prefixValue);
    EXPECT_TRUE(base->find(key)->inbox.empty());
}

TEST_F(
    TickPlanReuseTest, ReplayAndControlPrefixShareOnlyOneDurableCas
)
{
    create();
    const RoomIdentity other{8, 20};
    commit({RoomCreate{other, "other", image()}});
    commit({RoomAccept{key, 1, tick(1)}});
    const auto base = committed;
    const auto original = *base->find(key);
    const std::vector<RoomDirectoryCommand> prefix{
        apply("source", 1, 1, 1, {{1, {}}}),
        RoomPrepare{other, 1, 1, "target", 1000}};
    const std::vector<RoomDirectoryCommand> suffix{
        RoomAccept{other, 1, tick(1)}};
    auto all = prefix;
    all.insert(all.end(), suffix.begin(), suffix.end());
    auto reference = migration->plan(*base, all, 7);
    auto actual = extend(prefix, suffix);
    ASSERT_TRUE(reference);
    ASSERT_TRUE(actual);
    sameCandidate(*actual, *reference);
    EXPECT_EQ(
        actual->planned().controlRevision(),
        base->revision() + 1
    );
    EXPECT_EQ(actual->expectedRevision(), base->revision());
    const auto ack = write(
        actual->expectedRevision(),
        actual->mutations()
    );
    ASSERT_TRUE(ack);
    ASSERT_EQ(*ack, base->revision() + 1);
    auto published = migration
                         ->publish(std::move(*actual), *store, *ack);
    ASSERT_TRUE(published);
    committed = *published;
    const auto first = *committed->find(key);
    const auto second = *committed->find(other);
    EXPECT_EQ(*base->find(key), original);
    EXPECT_EQ(base->find(key)->image.tick, 0u);
    reopen();
    EXPECT_EQ(room(), first);
    EXPECT_EQ(*committed->find(other), second);
}

TEST_F(
    TickPlanReuseTest,
    DifferentialPropertiesCoverPrefixOverlaysAndTickFailures
)
{
    create();
    const std::array rooms{
        key,
        RoomIdentity{8, 20},
        RoomIdentity{9, 21}};
    commit(
        {RoomCreate{rooms[1], "other", image()},
         RoomCreate{rooms[2], "third", image()}}
    );
    const auto base = committed;
    std::uint64_t random = 0x8b73d9a45ULL;
    const auto next = [&]()
    {
        random = random * 6364136223846793005ULL +
                 1442695040888963407ULL;
        return random;
    };
    for (unsigned trial = 0; trial != 48; ++trial)
    {
        SCOPED_TRACE(trial);
        std::vector<RoomDirectoryCommand> prefix, suffix;
        const auto count = next() % 17;
        for (std::size_t n = 0; n < count; ++n)
        {
            const auto id = rooms[next() % rooms.size()];
            if (next() % 4 == 0)
                prefix.emplace_back(RoomPruneReceipts{id});
            else
            {
                auto operation = input(
                    "case/" + std::to_string(trial) + "/" +
                    std::to_string(n)
                );
                const std::array<std::size_t, 5> sizes{
                    1,
                    127,
                    128,
                    1024,
                    16383};
                operation.payload.assign(
                    sizes[next() % sizes.size()],
                    'x'
                );
                prefix.emplace_back(
                    RoomAccept{id, 1, std::move(operation)}
                );
                if (next() % 3 == 0)
                    prefix.push_back(prefix.back());
            }
        }
        for (const auto id : rooms)
            if (next() % 2)
                suffix.emplace_back(RoomAccept{id, 1, tick(1)});
        if (suffix.empty())
            suffix.emplace_back(RoomAccept{key, 1, tick(1)});
        if (trial % 7 == 0)
            std::get<RoomAccept>(suffix.front()).epoch = 2;
        if (trial % 5 == 0)
            suffix.push_back(suffix.back());
        auto all = prefix;
        all.insert(all.end(), suffix.begin(), suffix.end());
        auto reference = migration->plan(*base, all, 7);
        auto actual = extend(prefix, suffix);
        ASSERT_EQ(bool(actual), bool(reference));
        if (reference)
            sameCandidate(*actual, *reference);
        else
            EXPECT_EQ(actual.error(), reference.error());
        EXPECT_EQ(committed, base);
        for (const auto id : rooms)
            EXPECT_TRUE(base->find(id)->inbox.empty());
    }
}

TEST_F(
    TickPlanReuseTest,
    ClosedSuffixKeepsOriginalCommandAndRoomCapacityErrors
)
{
    close();
    limits.maxCommands = 2;
    limits.maxInbox = 2;
    limits.maxReceipts = 2;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    open();
    create();
    const auto base = committed;
    const std::vector<RoomDirectoryCommand> prefix{
        RoomAccept{key, 1, input("first")}};
    const auto compareFailure =
        [&](std::vector<RoomDirectoryCommand> suffix)
    {
        auto all = prefix;
        all.insert(all.end(), suffix.begin(), suffix.end());
        auto reference = migration->plan(*base, all, 7);
        auto actual = extend(prefix, suffix);
        ASSERT_FALSE(reference);
        ASSERT_FALSE(actual);
        EXPECT_EQ(actual.error(), reference.error());
        EXPECT_EQ(committed, base);
        EXPECT_TRUE(base->find(key)->inbox.empty());
    };
    compareFailure(
        {RoomAccept{key, 1, tick(1)}, RoomAccept{key, 1, tick(1)}}
    );
    compareFailure({RoomAccept{key, 9, tick(1)}});
    commit({RoomAccept{key, 1, input("retained")}});
    auto seed = plan(prefix, 7);
    const std::vector<RoomDirectoryCommand> suffix{
        RoomAccept{key, 1, tick(1)}};
    auto all = prefix;
    all.insert(all.end(), suffix.begin(), suffix.end());
    auto reference = migration->plan(*committed, all, 7);
    auto actual = migration->extendTicks(std::move(seed), suffix, 7);
    ASSERT_FALSE(reference);
    ASSERT_FALSE(actual);
    EXPECT_EQ(reference.error(), Error::Capacity);
    EXPECT_EQ(actual.error(), reference.error());
}

TEST_F(
    TickPlanReuseTest,
    RefusesDifferentClockOrNonTickAndNeverPublishesPrefix
)
{
    create();
    const auto base = committed;
    const std::vector<RoomDirectoryCommand> prefix{
        RoomAccept{key, 1, input("prefix")}};
    {
        auto seed = plan(prefix, 7);
        const std::vector<RoomDirectoryCommand> suffix{
            RoomAccept{key, 1, tick(1)}};
        auto actual = migration
                          ->extendTicks(std::move(seed), suffix, 8);
        ASSERT_FALSE(actual);
        EXPECT_EQ(actual.error(), Error::Invalid);
        EXPECT_FALSE(migration->publish(
            std::move(seed),
            *store,
            base->revision()
        ));
    }
    {
        auto seed = plan(prefix, 7);
        const std::vector<RoomDirectoryCommand> suffix{
            RoomAccept{key, 1, input("not-a-cutoff")}};
        auto actual = migration
                          ->extendTicks(std::move(seed), suffix, 7);
        ASSERT_FALSE(actual);
        EXPECT_EQ(actual.error(), Error::Invalid);
    }
    EXPECT_EQ(store->snapshot()->revision, base->revision());
    EXPECT_TRUE(base->find(key)->inbox.empty());
    auto seed = plan(prefix, 7);
    const std::vector<RoomDirectoryCommand> empty;
    auto actual = migration->extendTicks(std::move(seed), empty, 7);
    auto reference = migration->plan(*base, prefix, 7);
    ASSERT_TRUE(actual);
    ASSERT_TRUE(reference);
    sameCandidate(*actual, *reference);
}

TEST_F(TickPlanReuseTest, StaleCasCannotPublishReusedPrefix)
{
    create();
    const auto base = committed;
    const std::vector<RoomDirectoryCommand> prefix{
        RoomAccept{key, 1, input("prefix")}};
    const std::vector<RoomDirectoryCommand> suffix{
        RoomAccept{key, 1, tick(1)}};
    auto stale = extend(prefix, suffix);
    ASSERT_TRUE(stale);
    ASSERT_TRUE(
        write(base->revision(), {{"authority/other", "advanced"}})
    );
    const auto rejected = write(
        stale->expectedRevision(),
        stale->mutations()
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), AtomicJournal::Error::Conflict);
    EXPECT_FALSE(migration->publish(
        std::move(*stale),
        *store,
        store->snapshot()->revision
    ));
    EXPECT_TRUE(base->find(key)->inbox.empty());
    reopen();
    auto actual = extend(prefix, suffix);
    ASSERT_TRUE(actual);
    const auto accepted = write(
        actual->expectedRevision(),
        actual->mutations()
    );
    ASSERT_TRUE(accepted);
    auto published = migration->publish(
        std::move(*actual),
        *store,
        *accepted
    );
    ASSERT_TRUE(published);
    committed = *published;
    const auto final = room();
    reopen();
    EXPECT_EQ(room(), final);
    EXPECT_TRUE(base->find(key)->inbox.empty());
}

TEST_F(
    RoomMigrationTest,
    AcceptCostMatchesFullPlannerAndNeverChangesItsSeed
)
{
    create();
    const auto revision = store->snapshot()->revision;
    const auto charge = [](const auto& mutations, bool directoryOnly)
    {
        std::size_t bytes = directoryOnly ? 0 : 4;
        for (const auto& mutation : mutations)
            if (!directoryOnly ||
                mutation.key.starts_with("room-directory/"))
                bytes += mutation.key.size() +
                         (mutation.value ? mutation.value->size() : 0
                         ) +
                         (directoryOnly ? 32 : 9);
        return bytes;
    };
    for (const std::size_t size :
         {1u, 127u, 128u, 16383u, 16384u, 32768u})
    {
        SCOPED_TRACE(size);
        const RoomAccept first{key, 1, input("seed")};
        auto seed = plan({first});
        const auto original = *seed.planned().find(key);
        RoomAccept next{key, 1, input("next")};
        next.operation.payload.assign(size, 'x');
        const auto measured = migration->acceptCost(
            seed.planned(),
            next,
            1
        );
        ASSERT_TRUE(measured);
        ASSERT_TRUE(measured->changesRoom);
        EXPECT_EQ(measured->roomKey, roomStorageKey());
        auto final = migration->plan(*committed, {first, next}, 1);
        ASSERT_TRUE(final);
        const auto value = std::find_if(
            final->mutations().begin(),
            final->mutations().end(),
            [&](const auto& mutation)
            { return mutation.key == measured->roomKey; }
        );
        ASSERT_NE(value, final->mutations().end());
        ASSERT_TRUE(value->value);
        EXPECT_EQ(measured->roomValueBytes, value->value->size());
        auto seedWrites = seed.mutations();
        seedWrites.push_back({"authority/meta", std::string(73, 'm')}
        );
        service::lobby::detail::CutoffBudget budget(
            seedWrites,
            config.maxRecordBytes
        );
        ASSERT_TRUE(budget.tryAccept(*measured));
        auto finalWrites = final->mutations();
        finalWrites.push_back({"authority/meta", std::string(73, 'm')}
        );
        EXPECT_EQ(budget.journalBytes(), charge(finalWrites, false));
        EXPECT_EQ(budget.directoryBytes(), charge(finalWrites, true));
        const auto journal = budget.journalBytes(),
                   directory = budget.directoryBytes();
        const auto duplicate = migration->acceptCost(
            seed.planned(),
            first,
            1
        );
        ASSERT_TRUE(duplicate);
        EXPECT_FALSE(duplicate->changesRoom);
        ASSERT_TRUE(budget.tryAccept(*duplicate));
        EXPECT_EQ(budget.journalBytes(), journal);
        EXPECT_EQ(budget.directoryBytes(), directory);
        EXPECT_EQ(*seed.planned().find(key), original);
        EXPECT_TRUE(room().inbox.empty());
        EXPECT_EQ(store->snapshot()->revision, revision);
        auto conflict = first;
        conflict.operation.payload = "different";
        const auto rejected = migration->acceptCost(
            seed.planned(),
            conflict,
            1
        );
        const auto reference = migration->plan(
            *committed,
            {first, conflict},
            1
        );
        ASSERT_FALSE(rejected);
        ASSERT_FALSE(reference);
        EXPECT_EQ(rejected.error(), reference.error());
    }
    // Applied sparse history is valid after pruning; recover
    // canonical rows so the next accepted sequence crosses the actual
    // uint64 wire boundary.
    for (const std::uint64_t sequence : {127u, 16383u})
    {
        arena::lobby_state::DirectoryRoom row;
        ASSERT_TRUE(row.ParseFromString(
            store->snapshot()->values.at(roomStorageKey())
        ));
        row.mutable_image()->set_cursor(sequence - 1);
        row.set_next_sequence(sequence);
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), row.SerializeAsString()}}
        ));
        reopen();
        const RoomAccept accepted{
            key,
            room().ownerEpoch,
            input("sequence-boundary")};
        const auto measured = migration->acceptCost(
            *committed,
            accepted,
            1
        );
        const auto reference = migration
                                   ->plan(*committed, {accepted}, 1);
        ASSERT_TRUE(measured);
        ASSERT_TRUE(reference);
        EXPECT_EQ(
            reference->planned().find(key)->nextSequence,
            sequence + 1
        );
        const auto value = std::find_if(
            reference->mutations().begin(),
            reference->mutations().end(),
            [&](const auto& mutation)
            { return mutation.key == measured->roomKey; }
        );
        ASSERT_NE(value, reference->mutations().end());
        ASSERT_TRUE(value->value);
        EXPECT_EQ(measured->roomValueBytes, value->value->size());
        EXPECT_EQ(room().nextSequence, sequence);
        EXPECT_TRUE(room().inbox.empty());
    }
    const auto sameFailure = [&](const RoomAccept& operation)
    {
        const auto measured = migration->acceptCost(
            *committed,
            operation,
            1
        );
        const auto reference = migration
                                   ->plan(*committed, {operation}, 1);
        ASSERT_FALSE(measured);
        ASSERT_FALSE(reference);
        EXPECT_EQ(measured.error(), reference.error());
    };
    sameFailure(RoomAccept{{999, 1000}, 1, input("unknown")});
    commit({RoomRetire{
        key,
        room().owner,
        room().ownerEpoch,
        room().image.cursor,
        roomImageFingerprint(key, room().image)}});
    sameFailure(RoomAccept{key, room().ownerEpoch, input("retired")});
}

TEST_F(
    RoomMigrationTest,
    AcceptCostProjectsTickAndInputAcrossWireBoundaries
)
{
    limits.maxInbox = 2;
    limits.maxReceipts = 3;
    limits.receiptRetentionNanos = 1;
    migration = std::make_unique<RoomMigration>(limits, "same-boot");
    const auto empty = migration->load(*store);
    ASSERT_TRUE(empty);
    committed = *empty;
    create();
    const auto pristine = store->snapshot()->values.at(roomStorageKey(
    ));
    struct Boundary
    {
        std::uint64_t sequence, logical;
        std::int64_t expiry;
        std::size_t payload;
    };
    const auto maximum = std::numeric_limits<std::uint64_t>::max();
    const std::array boundaries{
        Boundary{1, 0, 63, 1},
        Boundary{127, 126, 63, 127},
        Boundary{128, 127, 64, 128},
        Boundary{16383, 16382, 8191, 16383},
        Boundary{16384, 16383, 8192, 16384},
        Boundary{2097151, 2097150, 1048575, 32768},
        Boundary{2097152, 2097151, 1048576, 1},
        Boundary{maximum - 1, maximum - 2, 64, 128}};
    const auto charge = [](const auto& writes, bool directoryOnly)
    {
        std::size_t bytes = directoryOnly ? 0 : 4;
        for (const auto& value : writes)
            if (!directoryOnly ||
                value.key.starts_with("room-directory/"))
                bytes += value.key.size() +
                         (value.value ? value.value->size() : 0) +
                         (directoryOnly ? 32 : 9);
        return bytes;
    };
    for (const auto& boundary : boundaries)
    {
        SCOPED_TRACE(boundary.sequence);
        SCOPED_TRACE(boundary.logical);
        SCOPED_TRACE(boundary.expiry);
        arena::lobby_state::DirectoryRoom row;
        ASSERT_TRUE(row.ParseFromString(pristine));
        row.mutable_image()->set_cursor(boundary.sequence - 1);
        row.mutable_image()->set_logical_tick(boundary.logical);
        row.set_next_sequence(boundary.sequence);
        row.set_admitted_tick(boundary.logical);
        if (boundary.sequence > 1)
        {
            auto* receipt = row.add_receipts();
            receipt->set_id("applied-history");
            receipt->set_sequence(1);
            receipt->set_fingerprint(std::string(32, 'f'));
            receipt->set_expires_at(0);
            receipt->set_applied(true);
            receipt->set_response(std::string(127, 'r'));
        }
        ASSERT_TRUE(write(
            store->snapshot()->revision,
            {{roomStorageKey(), row.SerializeAsString()}}
        ));
        reopen();
        const auto base = committed;
        const auto saved = room();
        const auto durable = store->snapshot();
        const auto bytes = durable->values.at(roomStorageKey());
        for (const auto kind :
             {RoomIngressKind::Tick, RoomIngressKind::Input})
        {
            SCOPED_TRACE(static_cast<unsigned>(kind));
            const auto now = boundary.expiry -
                             limits.receiptRetentionNanos;
            const RoomAccept accepted{
                key,
                saved.ownerEpoch,
                {"projected",
                 kind,
                 kind == RoomIngressKind::Tick ? boundary.logical + 1
                                               : 0,
                 std::string(boundary.payload, 'x')}};
            const auto measured = migration->acceptCost(
                *base,
                accepted,
                now
            );
            const auto reference = migration
                                       ->plan(*base, {accepted}, now);
            ASSERT_TRUE(measured);
            ASSERT_TRUE(reference);
            ASSERT_TRUE(measured->changesRoom);
            ASSERT_TRUE(measured->roomValueBytes);
            EXPECT_EQ(measured->roomKey, roomStorageKey());
            EXPECT_FALSE(measured->metadataWrite);
            const auto mutation = std::find_if(
                reference->mutations().begin(),
                reference->mutations().end(),
                [&](const auto& value)
                { return value.key == roomStorageKey(); }
            );
            ASSERT_NE(mutation, reference->mutations().end());
            ASSERT_TRUE(mutation->value);
            EXPECT_EQ(
                *measured->roomValueBytes,
                mutation->value->size()
            );
            arena::lobby_state::DirectoryRoom encoded;
            ASSERT_TRUE(encoded.ParseFromString(*mutation->value));
            EXPECT_EQ(encoded.next_sequence(), boundary.sequence + 1);
            EXPECT_EQ(
                encoded.admitted_tick(),
                boundary.logical +
                    (kind == RoomIngressKind::Tick ? 1 : 0)
            );
            ASSERT_EQ(encoded.inbox_size(), 1);
            EXPECT_EQ(encoded.inbox(0).sequence(), boundary.sequence);
            EXPECT_EQ(
                reference->planned()
                    .find(key)
                    ->receipts.at("projected")
                    .expiresAt,
                boundary.expiry
            );

            const std::vector<AtomicJournal::Mutation> seedWrites{
                {"authority/meta", std::string(73, 'm')}};
            auto fullWrites = reference->mutations();
            fullWrites.insert(
                fullWrites.end(),
                seedWrites.begin(),
                seedWrites.end()
            );
            const auto journal = charge(fullWrites, false);
            const auto directory = charge(fullWrites, true);
            service::lobby::detail::CutoffBudget exact(
                seedWrites,
                journal,
                directory
            );
            ASSERT_TRUE(exact.tryAccept(*measured));
            EXPECT_EQ(exact.journalBytes(), journal);
            EXPECT_EQ(exact.directoryBytes(), directory);
            // Each bound rejects atomically even when the other fits.
            for (const bool shortJournal : {false, true})
            {
                service::lobby::detail::CutoffBudget shortBudget(
                    seedWrites,
                    journal - (shortJournal ? 1 : 0),
                    directory - (shortJournal ? 0 : 1)
                );
                const auto oldJournal = shortBudget.journalBytes();
                const auto oldDirectory = shortBudget.directoryBytes(
                );
                EXPECT_FALSE(shortBudget.tryAccept(*measured));
                EXPECT_EQ(shortBudget.journalBytes(), oldJournal);
                EXPECT_EQ(shortBudget.directoryBytes(), oldDirectory);
            }

            // A duplicate is resolved before both sequence exhaustion
            // and expiry arithmetic; it preserves the existing
            // overlay.
            const auto appended = *reference->planned().find(key);
            const auto duplicate = migration->acceptCost(
                reference->planned(),
                accepted,
                std::numeric_limits<std::int64_t>::max()
            );
            const auto duplicateReference = migration->plan(
                reference->planned(),
                {accepted},
                std::numeric_limits<std::int64_t>::max()
            );
            ASSERT_TRUE(duplicate);
            ASSERT_TRUE(duplicateReference);
            EXPECT_FALSE(duplicate->changesRoom);
            EXPECT_FALSE(duplicate->roomValueBytes);
            EXPECT_EQ(
                *duplicateReference->planned().find(key),
                appended
            );
            ASSERT_EQ(
                duplicateReference->mutations().size(),
                reference->mutations().size()
            );
            for (std::size_t i = 0; i < reference->mutations().size();
                 ++i)
            {
                EXPECT_EQ(
                    duplicateReference->mutations()[i].key,
                    reference->mutations()[i].key
                );
                EXPECT_EQ(
                    duplicateReference->mutations()[i].value,
                    reference->mutations()[i].value
                );
            }
            ASSERT_TRUE(exact.tryAccept(*duplicate));
            EXPECT_EQ(exact.journalBytes(), journal);
            EXPECT_EQ(exact.directoryBytes(), directory);
            EXPECT_EQ(*reference->planned().find(key), appended);

            const auto sameError = [&](const RoomDirectory& seed,
                                       const RoomAccept& command,
                                       std::int64_t time,
                                       Error expected)
            {
                const auto cost = migration->acceptCost(
                    seed,
                    command,
                    time
                );
                const auto full = migration
                                      ->plan(seed, {command}, time);
                ASSERT_FALSE(cost);
                ASSERT_FALSE(full);
                EXPECT_EQ(cost.error(), expected);
                EXPECT_EQ(cost.error(), full.error());
            };
            auto conflict = accepted;
            conflict.operation.payload.front() = 'y';
            sameError(
                reference->planned(),
                conflict,
                now,
                Error::Conflict
            );
            auto stale = accepted;
            ++stale.epoch;
            sameError(*base, stale, now, Error::StaleEpoch);
            auto emptyId = accepted;
            emptyId.operation.id.clear();
            sameError(*base, emptyId, now, Error::Invalid);
            sameError(
                *base,
                accepted,
                std::numeric_limits<std::int64_t>::max(),
                Error::Exhausted
            );

            if (boundary.sequence < maximum - 1)
            {
                const RoomAccept second{
                    key,
                    saved.ownerEpoch,
                    input("second")};
                const auto fullSeed = migration->plan(
                    *base,
                    {accepted, second},
                    now
                );
                ASSERT_TRUE(fullSeed);
                const auto fullSaved = *fullSeed->planned().find(key);
                const RoomAccept third{
                    key,
                    saved.ownerEpoch,
                    input("over-capacity")};
                sameError(
                    fullSeed->planned(),
                    third,
                    now,
                    Error::Capacity
                );
                const auto
                    duplicateAtCapacity = migration->acceptCost(
                        fullSeed->planned(),
                        accepted,
                        std::numeric_limits<std::int64_t>::max()
                    );
                ASSERT_TRUE(duplicateAtCapacity);
                EXPECT_FALSE(duplicateAtCapacity->changesRoom);
                EXPECT_EQ(*fullSeed->planned().find(key), fullSaved);
            }
            else
            {
                const RoomAccept exhausted{
                    key,
                    saved.ownerEpoch,
                    input("after-maximum")};
                sameError(
                    reference->planned(),
                    exhausted,
                    now,
                    Error::Exhausted
                );
            }
            EXPECT_EQ(*base->find(key), saved);
            EXPECT_EQ(committed, base);
            EXPECT_EQ(room(), saved);
            EXPECT_EQ(store->snapshot(), durable);
            EXPECT_EQ(
                store->snapshot()->values.at(roomStorageKey()),
                bytes
            );
        }
    }
}


TEST(
    CutoffBudget,
    ExactDualBoundsAreAtomicAndDuplicateOrWithdrawalPreservesOverlay
)
{
    using Budget = service::lobby::detail::CutoffBudget;
    using Cost = RoomMigration::AcceptCost;
    const std::string room = "room-directory/room/7/19",
                      head = "room-directory/head";
    const std::vector<AtomicJournal::Mutation> seed{
        {"authority/meta", std::string(73, 'm')},
        {room, std::string(11, 'r')}};
    const auto charge = [](const auto& mutations, bool directoryOnly)
    {
        std::size_t bytes = directoryOnly ? 0 : 4;
        for (const auto& mutation : mutations)
            if (!directoryOnly ||
                mutation.key.starts_with("room-directory/"))
                bytes += mutation.key.size() +
                         (mutation.value ? mutation.value->size() : 0
                         ) +
                         (directoryOnly ? 32 : 9);
        return bytes;
    };
    const std::vector<AtomicJournal::Mutation> final{
        {"authority/meta", std::string(73, 'm')},
        {room, std::string(129, 'r')},
        {head, std::string(128, 'h')}};
    const auto journal = charge(final, false),
               directory = charge(final, true);
    Cost growth;
    growth.changesRoom = true;
    growth.roomKey = room;
    growth.roomValueBytes = 129;
    growth.metadataWrite = std::pair(head, std::size_t{128});
    Budget exact(seed, journal, directory);
    ASSERT_TRUE(exact.tryAccept(growth));
    EXPECT_EQ(exact.journalBytes(), journal);
    EXPECT_EQ(exact.directoryBytes(), directory);
    const Cost duplicate;
    ASSERT_TRUE(exact.tryAccept(duplicate));
    EXPECT_EQ(exact.journalBytes(), journal);
    EXPECT_EQ(exact.directoryBytes(), directory);
    for (const bool constrainJournal : {false, true})
    {
        Budget shortOne(
            seed,
            journal - (constrainJournal ? 1 : 0),
            directory - (constrainJournal ? 0 : 1)
        );
        const auto oldJournal = shortOne.journalBytes(),
                   oldDirectory = shortOne.directoryBytes();
        EXPECT_FALSE(shortOne.tryAccept(growth));
        EXPECT_EQ(shortOne.journalBytes(), oldJournal);
        EXPECT_EQ(shortOne.directoryBytes(), oldDirectory);
        auto overflow = growth;
        overflow
            .roomValueBytes = std::numeric_limits<std::size_t>::max();
        EXPECT_FALSE(shortOne.tryAccept(overflow));
        EXPECT_EQ(shortOne.journalBytes(), oldJournal);
        EXPECT_EQ(shortOne.directoryBytes(), oldDirectory);
    }
    Cost withdraw;
    withdraw.changesRoom = true;
    withdraw.roomKey = room;
    ASSERT_TRUE(exact.tryAccept(withdraw));
    const std::vector<AtomicJournal::Mutation> withoutRoom{
        {"authority/meta", std::string(73, 'm')},
        {head, std::string(128, 'h')}};
    EXPECT_EQ(exact.journalBytes(), charge(withoutRoom, false));
    EXPECT_EQ(exact.directoryBytes(), charge(withoutRoom, true));
    // Existing over-budget seed still reaches the original
    // cancellation gate.
    Budget existingOver(seed, charge(seed, false) - 1);
    EXPECT_GT(existingOver.journalBytes(), charge(seed, false) - 1);
    EXPECT_TRUE(existingOver.tryAccept(duplicate));
    EXPECT_EQ(existingOver.journalBytes(), charge(seed, false));
}
