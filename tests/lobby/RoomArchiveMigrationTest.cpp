#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <filesystem>
#include <functional>
#include <memory>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "lobby/ReplayArchive.h"
#include "lobby/RoomMigration.h"
#include "lobby_state.pb.h"

namespace
{
using namespace service::lobby;
using namespace std::chrono_literals;
using Store = ReplayArchiveStore;
using Error = RoomDirectoryError;
std::atomic<bool> holdSync{false}, enteredSync{false},
    failSync{false};
std::mutex syncMutex;
std::condition_variable syncWake;
struct SyncGuard
{
    SyncGuard()
    {
        enteredSync = false;
        holdSync = true;
    }
    void release()
    {
        holdSync = false;
        syncWake.notify_all();
    }
    ~SyncGuard()
    {
        release();
    }
};
std::string replayKey(RoomIdentity id, std::uint64_t tick)
{
    return "room-directory/replay/" + std::to_string(id.room) + "/" +
           std::to_string(id.incarnation) + "/" +
           std::to_string(tick);
}
std::string headKey(RoomIdentity id)
{
    return "room-directory/archive/" + std::to_string(id.room) + "/" +
           std::to_string(id.incarnation);
}
std::string
replayValue(RoomIdentity id, std::uint64_t tick, std::string payload)
{
    arena::lobby_state::DirectoryReplay row;
    row.set_version(2);
    row.set_room_id(id.room);
    row.set_incarnation(id.incarnation);
    row.set_first_tick(tick);
    row.set_last_tick(tick);
    row.set_payload(std::move(payload));
    return row.SerializeAsString();
}
class RoomArchiveMigrationTest : public testing::Test
{
protected:
    boost::asio::io_context io;
    std::filesystem::path directory;
    AtomicJournal::Config config;
    RoomDirectoryLimits limits;
    std::unique_ptr<Store> archives;
    std::unique_ptr<AtomicJournal> journal;
    std::unique_ptr<RoomMigration> migration;
    std::shared_ptr<const RoomDirectory> committed;
    const RoomIdentity room{7, 19};
    bool until(const std::function<bool()>& condition)
    {
        const auto end = std::chrono::steady_clock::now() + 5s;
        while (!condition() && std::chrono::steady_clock::now() < end)
        {
            io.restart();
            io.run_for(2ms);
            std::this_thread::yield();
        }
        return condition();
    }
    void SetUp() override
    {
        holdSync = enteredSync = failSync = false;
        std::array<char, 96> pattern{};
        const std::string
            path = "/tmp/arena-archive-migration-XXXXXX";
        std::copy(path.begin(), path.end(), pattern.begin());
        if (!::mkdtemp(pattern.data()))
            throw std::runtime_error("mkdtemp failed");
        directory = pattern.data();
        archives = std::make_unique<Store>(
            io.get_executor(),
            Store::Config{.directory = directory / "archive"}
        );
        config.directory = directory / "journal";
        migration = std::make_unique<RoomMigration>(
            limits,
            "same-boot",
            archives.get()
        );
        reopen();
    }
    void TearDown() override
    {
        holdSync = failSync = false;
        syncWake.notify_all();
        if (journal)
        {
            journal->stop();
            EXPECT_TRUE(until([&] { return journal->stats().closed; })
            );
            journal.reset();
        }
        migration.reset();
        committed.reset();
        if (archives)
        {
            archives->stop();
            EXPECT_TRUE(until([&] { return archives->stats().closed; }
            ));
            archives.reset();
        }
        io.restart();
        io.poll();
        std::filesystem::remove_all(directory);
    }
    void reopen()
    {
        if (journal)
        {
            journal->stop();
            if (!until([&] { return journal->stats().closed; }))
                throw std::runtime_error("journal close timed out");
            journal.reset();
        }
        journal = std::make_unique<AtomicJournal>(
            io.get_executor(),
            config
        );
        auto loaded = migration->load(*journal);
        if (!loaded)
            throw std::runtime_error("directory load rejected");
        committed = *loaded;
    }
    AtomicJournal::Result
    raw(std::vector<AtomicJournal::Mutation> mutations)
    {
        auto result = std::make_shared<
            std::optional<AtomicJournal::Result>>();
        if (!journal->commit(
                journal->snapshot()->revision,
                std::move(mutations),
                [result](auto value) { *result = value; }
            ))
            return std::unexpected(AtomicJournal::Error::Capacity);
        if (!until([&] { return result->has_value(); }))
            throw std::runtime_error("journal commit timed out");
        return **result;
    }
    void commit(std::vector<RoomDirectoryCommand> commands)
    {
        auto candidate = migration->plan(*committed, commands, 10);
        if (!candidate)
            throw std::runtime_error(
                "candidate rejected: " +
                std::to_string(static_cast<int>(candidate.error()))
            );
        auto revision = candidate->expectedRevision();
        if (!candidate->mutations().empty())
        {
            auto reply = raw(candidate->mutations());
            if (!reply)
                throw std::runtime_error("WAL rejected");
            revision = *reply;
        }
        auto result = migration->publish(
            std::move(*candidate),
            *journal,
            revision
        );
        if (!result)
            throw std::runtime_error("publication rejected");
        committed = *result;
    }
    RoomWorkerImage image(std::uint64_t tick, std::uint64_t cursor)
    {
        return {
            tick,
            1000 + tick,
            cursor,
            "opaque-image/" + std::to_string(tick),
            tick};
    }
    RoomAccept accept(std::uint64_t tick)
    {
        return {
            room,
            1,
            {"tick/" + std::to_string(tick),
             RoomIngressKind::Tick,
             tick,
             {}}};
    }
    RoomApply apply(std::uint64_t tick, std::uint64_t cursor)
    {
        return {
            room,
            "source",
            1,
            image(tick, cursor),
            {{cursor, {}}},
            RoomReplayExtent{
                tick,
                tick,
                "opaque-inputs/" + std::to_string(tick)}};
    }
    void history(std::uint64_t initial = 0, std::uint64_t count = 3)
    {
        commit({RoomCreate{room, "source", image(initial, 0)}});
        for (std::uint64_t n = 1; n <= count; ++n)
            commit({accept(initial + n), apply(initial + n, n)});
    }
    Store::Group group(
        std::uint64_t first,
        std::uint64_t last,
        std::optional<Store::Reference> previous = {}
    )
    {
        Store::Group group{
            room.room,
            room.incarnation,
            first,
            last,
            std::move(previous),
            {}};
        const auto snapshot = journal->snapshot();
        for (auto tick = first; tick <= last; ++tick)
        {
            const auto key = replayKey(room, tick);
            group.records.push_back(
                {tick, key, snapshot->values.at(key)}
            );
        }
        return group;
    }
    std::shared_ptr<const Store::Receipt>
    persist(Store::Group group, Store* writer = nullptr)
    {
        if (!writer)
            writer = archives.get();
        auto result = std::make_shared<
            std::optional<Store::WriteResult>>();
        if (!writer->write(
                {std::move(group)},
                [result](auto value) { *result = std::move(value); }
            ))
            throw std::runtime_error("archive admission rejected");
        if (!until([&] { return result->has_value(); }) || !**result)
            throw std::runtime_error("archive durability rejected");
        return ***result;
    }
    RoomArchivePublish command(
        std::uint64_t first,
        std::uint64_t last,
        std::optional<RoomArchiveHead> prior = {}
    )
    {
        return {
            room,
            prior,
            persist(group(
                first,
                last,
                prior ? std::optional(prior->reference) : std::nullopt
            )),
            0};
    }
};
TEST_F(
    RoomArchiveMigrationTest,
    RealWalAckPublishesHeadAndDeletesOnlyStrictlyOlderExactKeys
)
{
    history();
    const auto before = *committed->find(room);
    const auto control = committed->controlRevision();
    const auto selected = command(1, 2);
    auto candidate = migration->plan(*committed, {selected}, 10);
    ASSERT_TRUE(candidate);
    ASSERT_TRUE(candidate->planned().archive(room));
    EXPECT_FALSE(committed->hasArchives());
    auto ack = std::make_shared<std::optional<AtomicJournal::Result>>(
    );
    {
        SyncGuard barrier;
        ASSERT_TRUE(journal->commit(
            candidate->expectedRevision(),
            candidate->mutations(),
            [ack](auto value) { *ack = value; }
        ));
        ASSERT_TRUE(until([&] { return enteredSync.load(); }));
        EXPECT_FALSE(committed->archive(room));
        EXPECT_TRUE(
            journal->snapshot()->values.contains(replayKey(room, 1))
        );
        EXPECT_FALSE(ack->has_value());
        barrier.release();
        ASSERT_TRUE(until([&] { return ack->has_value(); }));
    }
    ASSERT_TRUE(**ack);
    auto published = migration->publish(
        std::move(*candidate),
        *journal,
        ***ack
    );
    ASSERT_TRUE(published);
    committed = *published;
    const auto* head = committed->archive(room);
    ASSERT_NE(head, nullptr);
    EXPECT_EQ(
        head->reference,
        (Store::Reference{selected.receipt->pack().digest, 0})
    );
    EXPECT_EQ(head->initialTick, 0);
    EXPECT_EQ(head->archivedThrough, 2);
    EXPECT_EQ(head->recordCount, 2);
    EXPECT_EQ(*committed->find(room), before);
    EXPECT_EQ(committed->controlRevision(), control);
    EXPECT_FALSE(
        journal->snapshot()->values.contains(replayKey(room, 1))
    );
    EXPECT_FALSE(
        journal->snapshot()->values.contains(replayKey(room, 2))
    );
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(room, 3))
    );
    EXPECT_TRUE(journal->snapshot()->values.contains(headKey(room)));
    reopen();
    ASSERT_TRUE(committed->archive(room));
    EXPECT_EQ(committed->archive(room)->archivedThrough, 2);
    EXPECT_EQ(*committed->find(room), before);
}
TEST_F(
    RoomArchiveMigrationTest,
    ReceiptMustBelongToConfiguredHealthyOpenStore
)
{
    history();
    auto selected = command(1, 1);
    RoomMigration without(limits, "same-boot");
    auto result = without.plan(*committed, {selected}, 10);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Error::NotDurable);
    Store foreign(
        io.get_executor(),
        Store::Config{.directory = directory / "foreign"}
    );
    selected.receipt = persist(group(1, 1), &foreign);
    result = migration->plan(*committed, {selected}, 10);
    EXPECT_FALSE(result);
    foreign.stop();
    ASSERT_TRUE(until([&] { return foreign.stats().closed; }));
    selected = command(1, 1);
    archives->stop();
    result = migration->plan(*committed, {selected}, 10);
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), Error::NotDurable);
    EXPECT_FALSE(committed->hasArchives());
}
TEST_F(
    RoomArchiveMigrationTest,
    RawMismatchWrongGroupAndCurrentPhysicalTickAreRejected
)
{
    history();
    const auto original = journal->snapshot();
    auto altered = group(1, 1);
    altered.records[0]
        .value = replayValue(room, 1, "different-opaque-replay");
    auto result = migration->plan(
        *committed,
        {RoomArchivePublish{room, {}, persist(altered), 0}},
        10
    );
    EXPECT_FALSE(result);
    auto selected = command(1, 1);
    selected.group = 64;
    EXPECT_FALSE(migration->plan(*committed, {selected}, 10));
    selected = command(1, 3);
    EXPECT_FALSE(migration->plan(*committed, {selected}, 10));
    auto different = group(1, 1);
    different.room = 8;
    selected = {room, {}, persist(different), 0};
    EXPECT_FALSE(migration->plan(*committed, {selected}, 10));
    EXPECT_EQ(journal->snapshot().get(), original.get());
    EXPECT_FALSE(committed->hasArchives());
}
TEST_F(
    RoomArchiveMigrationTest,
    SameHeadIsIdempotentAndWrongPreviousHeadCannotAppend
)
{
    history(0, 4);
    auto first = command(1, 1);
    commit({first});
    const auto prior = *committed->archive(room);
    const auto revision = committed->revision();
    auto repeat = migration->plan(*committed, {first}, 10);
    ASSERT_TRUE(repeat);
    EXPECT_TRUE(repeat->mutations().empty());
    commit({first});
    EXPECT_EQ(committed->revision(), revision);
    auto second = command(2, 2, prior);
    commit({second});
    EXPECT_EQ(committed->archive(room)->recordCount, 2);
    auto repeated = migration->plan(*committed, {second}, 10);
    ASSERT_TRUE(repeated);
    EXPECT_TRUE(repeated->mutations().empty());
    auto stale = command(3, 3, prior);
    EXPECT_FALSE(migration->plan(*committed, {stale}, 10));
    auto malformed = group(3, 3);
    malformed.previous = Store::Reference{std::string(64, '0'), 0};
    const auto current = *committed->archive(room);
    EXPECT_FALSE(migration->plan(
        *committed,
        {RoomArchivePublish{room, current, persist(malformed), 0}},
        10
    ));
}
TEST_F(
    RoomArchiveMigrationTest,
    OneBatchChainsHeadsAndPreservesLatestRoomApplyLostAck
)
{
    history();
    auto first = command(1, 1);
    RoomArchiveHead head{
        room,
        {first.receipt->pack().digest, 0},
        0,
        1,
        1,
        first.receipt->pack().groups[0].records[0].key.size() +
            first.receipt->pack().groups[0].records[0].value.size()};
    auto second = command(2, 2, head);
    const auto before = *committed->find(room);
    commit({first, first, second, second, apply(3, 3)});
    ASSERT_TRUE(committed->archive(room));
    EXPECT_EQ(committed->archive(room)->recordCount, 2);
    EXPECT_EQ(committed->archive(room)->archivedThrough, 2);
    EXPECT_EQ(*committed->find(room), before);
    commit({apply(3, 3)});
    auto forged = apply(3, 3);
    forged.replay->bytes += "altered";
    EXPECT_FALSE(migration->plan(*committed, {forged}, 10));
}
TEST_F(
    RoomArchiveMigrationTest,
    OnlyPreviouslyCanonicalSourcesCanBeArchivedInSameBatch
)
{
    history(0, 1);
    auto future = group(1, 1);
    future.lastTick = 2;
    future.records.push_back(
        {2,
         replayKey(room, 2),
         replayValue(room, 2, "opaque-inputs/2")}
    );
    auto selected = RoomArchivePublish{room, {}, persist(future), 0};
    const auto old = journal->snapshot();
    const auto rejected = migration->plan(
        *committed,
        {accept(2), apply(2, 2), accept(3), apply(3, 3), selected},
        10
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(journal->snapshot().get(), old.get());
    EXPECT_EQ(committed->find(room)->image.tick, 1);
    commit({accept(2), apply(2, 2), accept(3), apply(3, 3)});
    const auto canonical = command(1, 2);
    commit({accept(4), apply(4, 4), canonical});
    EXPECT_EQ(committed->archive(room)->archivedThrough, 2);
    EXPECT_EQ(committed->find(room)->image.tick, 4);
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(room, 3))
    );
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(room, 4))
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    UnrelatedCanonicalRevisionAdvanceDoesNotInvalidateSelection
)
{
    history();
    const auto selected = command(1, 2);
    ASSERT_TRUE(raw({{"unrelated/key", "next"}}));
    auto loaded = migration->load(*journal);
    ASSERT_TRUE(loaded);
    committed = *loaded;
    commit({selected});
    ASSERT_TRUE(committed->archive(room));
    EXPECT_EQ(committed->archive(room)->archivedThrough, 2);
    EXPECT_EQ(
        journal->snapshot()->values.at("unrelated/key"),
        "next"
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    RecoveryRejectsMalformedHeadAndNoncontiguousLiveTail
)
{
    history();
    commit({command(1, 2)});
    const auto valid = journal->snapshot()->values.at(headKey(room));
    for (int change = 0; change < 9; ++change)
    {
        arena::lobby_state::DirectoryArchiveHead head;
        ASSERT_TRUE(head.ParseFromString(valid));
        switch (change)
        {
        case 0:
            head.set_version(2);
            break;
        case 1:
            head.set_pack_digest("../escape");
            break;
        case 2:
            head.set_pack_group(64);
            break;
        case 3:
            head.set_initial_tick(1);
            break;
        case 4:
            head.set_archived_through(3);
            break;
        case 5:
            head.set_record_count(1);
            break;
        case 6:
            head.set_source_bytes(0);
            break;
        case 7:
            head.set_incarnation(20);
            break;
        case 8:
            head.set_source_bytes(UINT64_MAX);
            break;
        }
        ASSERT_TRUE(raw({{headKey(room), head.SerializeAsString()}}));
        EXPECT_FALSE(migration->load(*journal));
        ASSERT_TRUE(raw({{headKey(room), valid}}));
    }
    const auto tail = journal->snapshot()->values.at(
        replayKey(room, 3)
    );
    ASSERT_TRUE(raw({{replayKey(room, 3), std::nullopt}}));
    EXPECT_FALSE(migration->load(*journal));
    ASSERT_TRUE(raw({{replayKey(room, 3), tail}}));
    EXPECT_TRUE(migration->load(*journal));
}
TEST_F(
    RoomArchiveMigrationTest,
    NonzeroInitialTickKeepsTheCorrectArchiveAnchor
)
{
    history(5);
    commit({command(6, 7)});
    ASSERT_TRUE(committed->archive(room));
    EXPECT_EQ(committed->archive(room)->initialTick, 5);
    EXPECT_EQ(committed->archive(room)->recordCount, 2);
    reopen();
    EXPECT_EQ(committed->archive(room)->archivedThrough, 7);
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(room, 8))
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    OutcomeUnknownDoesNotPublishAndReopenReconcilesRealWal
)
{
    history();
    auto selected = command(1, 2);
    auto candidate = migration->plan(*committed, {selected}, 10);
    ASSERT_TRUE(candidate);
    failSync = true;
    const auto result = raw(candidate->mutations());
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error(), AtomicJournal::Error::OutcomeUnknown);
    EXPECT_FALSE(migration->publish(
        std::move(*candidate),
        *journal,
        committed->revision() + 1
    ));
    EXPECT_FALSE(committed->archive(room));
    reopen();
    ASSERT_TRUE(committed->archive(room));
    EXPECT_EQ(committed->archive(room)->archivedThrough, 2);
}
TEST_F(
    RoomArchiveMigrationTest,
    RealAcknowledgedCandidateStillPublishesAfterArchiveStop
)
{
    history();
    auto candidate = migration->plan(*committed, {command(1, 2)}, 10);
    ASSERT_TRUE(candidate);
    const auto result = raw(candidate->mutations());
    ASSERT_TRUE(result);
    archives->stop();
    const auto published = migration->publish(
        std::move(*candidate),
        *journal,
        *result
    );
    ASSERT_TRUE(published);
    EXPECT_EQ((*published)->archive(room)->archivedThrough, 2);
}
TEST_F(
    RoomArchiveMigrationTest,
    SnapshotOnlyStartupAndExportReadersFailClosedOnArchiveHeads
)
{
    history();
    commit({command(1, 2)});
    const auto inspected = inspectReplayArchives(*journal->snapshot()
    );
    ASSERT_FALSE(inspected);
    EXPECT_EQ(
        inspected.error().reason,
        "unknown directory archive record"
    );
    const auto exported = assembleReplayArchives(*journal->snapshot()
    );
    ASSERT_FALSE(exported);
    EXPECT_EQ(
        exported.error().reason,
        "unknown directory archive record"
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    AckCannotPublishAnUnplannedArchiveNamespaceMutation
)
{
    history();
    auto candidate = migration->plan(*committed, {command(1, 2)}, 10);
    ASSERT_TRUE(candidate);
    auto mutations = candidate->mutations();
    mutations.push_back({"room-directory/archive/8/20", "not-planned"}
    );
    const auto result = raw(std::move(mutations));
    ASSERT_TRUE(result);
    const auto rejected = migration->publish(
        std::move(*candidate),
        *journal,
        *result
    );
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Error::NotDurable);
    EXPECT_FALSE(committed->archive(room));
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionCopiesAckBytesAndKeepsLatestReplay
)
{
    history(0, 4);
    const auto before = *committed->find(room);
    const auto control = committed->controlRevision();
    const auto original = journal->snapshot();
    auto selected = migration->selectArchives(*committed, {});
    ASSERT_TRUE(selected);
    ASSERT_EQ(selected->groups.size(), 1);
    ASSERT_EQ(selected->priorHeads.size(), 1);
    EXPECT_FALSE(selected->priorHeads[0]);
    EXPECT_EQ(selected->records, 3);
    EXPECT_EQ(selected->visitedRooms, 1);
    EXPECT_EQ(selected->blockedRooms, 0);
    EXPECT_EQ(selected->after, room);
    const auto& group = selected->groups[0];
    EXPECT_EQ(group.firstTick, 1);
    EXPECT_EQ(group.lastTick, 3);
    std::size_t bytes = 0;
    for (const auto& record : group.records)
    {
        EXPECT_EQ(record.key, replayKey(room, record.tick));
        EXPECT_EQ(record.value, original->values.at(record.key));
        bytes += record.key.size() + record.value.size();
    }
    EXPECT_EQ(selected->sourceBytes, bytes);
    EXPECT_EQ(selected->wireBytes, 48 + 40 + 3 * 16 + bytes);
    EXPECT_EQ(journal->snapshot().get(), original.get());
    auto receipt = persist(group);
    EXPECT_EQ(archives->stats().fileBytes, selected->wireBytes);
    commit({RoomArchivePublish{
        room,
        selected->priorHeads[0],
        receipt,
        0}});
    EXPECT_EQ(*committed->find(room), before);
    EXPECT_EQ(committed->controlRevision(), control);
    EXPECT_EQ(committed->archive(room)->archivedThrough, 3);
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(room, 4))
    );
    for (unsigned tick = 1; tick < 4; ++tick)
        EXPECT_FALSE(journal->snapshot()->values.contains(
            replayKey(room, tick)
        ));
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionRejectsUnacknowledgedDirectoryCandidate
)
{
    history();
    auto candidate = migration->plan(
        *committed,
        {accept(4), apply(4, 4)},
        10
    );
    ASSERT_TRUE(candidate);
    const auto selected = migration->selectArchives(
        candidate->planned(),
        {}
    );
    ASSERT_FALSE(selected);
    EXPECT_EQ(selected.error(), Error::NotDurable);
    EXPECT_FALSE(
        journal->snapshot()->values.contains(replayKey(room, 4))
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionResumesExactPriorHeadWithoutRearchiving
)
{
    history(0, 4);
    commit({command(1, 2)});
    const auto prior = *committed->archive(room);
    auto selected = migration->selectArchives(*committed, {});
    ASSERT_TRUE(selected);
    ASSERT_EQ(selected->groups.size(), 1);
    EXPECT_EQ(selected->groups[0].firstTick, 3);
    EXPECT_EQ(selected->groups[0].lastTick, 3);
    EXPECT_EQ(selected->groups[0].previous, prior.reference);
    ASSERT_EQ(selected->priorHeads.size(), 1);
    EXPECT_EQ(selected->priorHeads[0], prior);
    const auto& record = selected->groups[0].records[0];
    EXPECT_EQ(
        selected->wireBytes,
        48 + 108 + 16 + record.key.size() + record.value.size()
    );
    auto receipt = persist(selected->groups[0]);
    commit({RoomArchivePublish{
        room,
        selected->priorHeads[0],
        receipt,
        0}});
    auto empty = migration->selectArchives(*committed, {});
    ASSERT_TRUE(empty);
    EXPECT_TRUE(empty->groups.empty());
    EXPECT_EQ(empty->wireBytes, 0);
    EXPECT_EQ(empty->visitedRooms, 1);
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionEnforcesExactWireAndRecordBounds
)
{
    history(0, 5);
    const auto first = journal->snapshot()->values.at(
        replayKey(room, 1)
    );
    RoomMigration::ArchiveBudget budget;
    budget.maxWireBytes = 48 + 40 + 16 + replayKey(room, 1).size() +
                          first.size();
    auto exact = migration->selectArchives(*committed, budget);
    ASSERT_TRUE(exact);
    ASSERT_EQ(exact->groups.size(), 1);
    EXPECT_EQ(exact->records, 1);
    EXPECT_EQ(exact->wireBytes, budget.maxWireBytes);
    --budget.maxWireBytes;
    auto tooSmall = migration->selectArchives(*committed, budget);
    ASSERT_TRUE(tooSmall);
    EXPECT_TRUE(tooSmall->groups.empty());
    EXPECT_EQ(tooSmall->blockedRooms, 1);
    EXPECT_EQ(tooSmall->after, room);
    budget = {};
    budget.maxRecords = 2;
    auto count = migration->selectArchives(*committed, budget);
    ASSERT_TRUE(count);
    ASSERT_EQ(count->groups.size(), 1);
    EXPECT_EQ(count->groups[0].lastTick, 2);
    EXPECT_EQ(count->records, 2);
    budget = {};
    budget.maxRecordsPerRoom = 1;
    auto perRoom = migration->selectArchives(*committed, budget);
    ASSERT_TRUE(perRoom);
    EXPECT_EQ(perRoom->records, 1);
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionRotatesRoomVisitsAndNeverStarvesLaterIdentities
)
{
    const std::array<RoomIdentity, 3> ids{{{1, 2}, room, {11, 30}}};
    for (const auto id : ids)
    {
        commit({RoomCreate{id, "source", image(0, 0)}});
        for (unsigned tick = 1; tick <= 3; ++tick)
        {
            auto ingress = accept(tick);
            ingress.room = id;
            auto applied = apply(tick, tick);
            applied.room = id;
            commit({ingress, applied});
        }
    }
    RoomMigration::ArchiveBudget budget;
    budget.maxGroups = budget.maxRecords = budget
                                               .maxRecordsPerRoom = 1;
    budget.maxVisitedRooms = 2;
    std::optional<RoomIdentity> after;
    for (unsigned round = 0; round < 6; ++round)
    {
        auto selected = migration->selectArchives(
            *committed,
            budget,
            after
        );
        ASSERT_TRUE(selected);
        ASSERT_EQ(selected->groups.size(), 1);
        const auto id = ids[round % ids.size()];
        EXPECT_EQ(selected->groups[0].room, id.room);
        EXPECT_EQ(selected->groups[0].incarnation, id.incarnation);
        EXPECT_EQ(
            selected->groups[0].firstTick,
            1 + round / ids.size()
        );
        EXPECT_LE(selected->visitedRooms, budget.maxVisitedRooms);
        after = selected->after;
        auto receipt = persist(selected->groups[0]);
        commit({RoomArchivePublish{
            id,
            selected->priorHeads[0],
            receipt,
            0}});
    }
    auto empty = migration->selectArchives(*committed, budget, after);
    ASSERT_TRUE(empty);
    EXPECT_TRUE(empty->groups.empty());
    EXPECT_EQ(empty->visitedRooms, 2);
    EXPECT_NE(empty->after, after);
    for (const auto id : ids)
        EXPECT_TRUE(
            journal->snapshot()->values.contains(replayKey(id, 3))
        );
}
TEST_F(RoomArchiveMigrationTest, SelectionPreservesNonzeroInitialTick)
{
    history(5, 4);
    auto selected = migration->selectArchives(*committed, {});
    ASSERT_TRUE(selected);
    ASSERT_EQ(selected->groups.size(), 1);
    EXPECT_EQ(selected->groups[0].firstTick, 6);
    EXPECT_EQ(selected->groups[0].lastTick, 8);
    auto receipt = persist(selected->groups[0]);
    commit({RoomArchivePublish{
        room,
        selected->priorHeads[0],
        receipt,
        0}});
    EXPECT_EQ(committed->archive(room)->initialTick, 5);
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(room, 9))
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionReportsWideLegacyExtentsWithoutDroppingHistory
)
{
    history();
    arena::lobby_state::DirectoryReplay wide;
    wide.set_version(2);
    wide.set_room_id(room.room);
    wide.set_incarnation(room.incarnation);
    wide.set_first_tick(1);
    wide.set_last_tick(2);
    wide.set_payload("opaque-wide-inputs");
    ASSERT_TRUE(raw(
        {{replayKey(room, 1), wide.SerializeAsString()},
         {replayKey(room, 2), std::nullopt}}
    ));
    const auto loaded = migration->load(*journal);
    ASSERT_TRUE(loaded);
    committed = *loaded;
    const auto durable = journal->snapshot();
    auto selected = migration->selectArchives(*committed, {});
    ASSERT_TRUE(selected);
    EXPECT_TRUE(selected->groups.empty());
    EXPECT_EQ(selected->blockedRooms, 1);
    EXPECT_EQ(selected->visitedRooms, 1);
    EXPECT_EQ(journal->snapshot().get(), durable.get());
    EXPECT_EQ(
        durable->values.at(replayKey(room, 1)),
        wide.SerializeAsString()
    );
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionValidatesBudgetsBeforeAnEmptySource
)
{
    auto selected = migration->selectArchives(*committed, {});
    ASSERT_TRUE(selected);
    EXPECT_TRUE(selected->groups.empty());
    EXPECT_EQ(selected->wireBytes, 0);
    const std::array<RoomMigration::ArchiveBudget, 6> invalid{
        {{.maxGroups = 0},
         {.maxGroups = 65},
         {.maxRecords = 4097},
         {.maxWireBytes = 1024 * 1024 + 1},
         {.maxRecordsPerRoom = 0},
         {.maxVisitedRooms = 0}}};
    for (const auto budget : invalid)
    {
        auto rejected = migration->selectArchives(*committed, budget);
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), Error::Invalid);
    }
}
TEST_F(
    RoomArchiveMigrationTest,
    SelectionByteLimitedPackResumesBeforeDeferredEligibleRoom
)
{
    const std::array<RoomIdentity, 2> ids{{{1, 2}, room}};
    for (const auto id : ids)
    {
        commit({RoomCreate{id, "source", image(0, 0)}});
        const auto ticks = id == ids[0] ? 3U : 5U;
        for (unsigned tick = 1; tick <= ticks; ++tick)
        {
            auto ingress = accept(tick);
            ingress.room = id;
            auto applied = apply(tick, tick);
            applied.room = id;
            commit({ingress, applied});
        }
        const auto key = replayKey(id, 1);
        auto receipt = persist(Store::Group{
            id.room,
            id.incarnation,
            1,
            1,
            {},
            {{1, key, journal->snapshot()->values.at(key)}}});
        commit({RoomArchivePublish{id, {}, receipt, 0}});
    }
    RoomMigration::ArchiveBudget budget;
    budget.maxWireBytes = 0;
    for (const auto id : ids)
    {
        const auto key = replayKey(id, 2);
        budget.maxWireBytes = std::max(
            budget.maxWireBytes,
            std::size_t{48 + 108 + 16} + key.size() +
                journal->snapshot()->values.at(key).size()
        );
    }
    auto first = migration->selectArchives(*committed, budget);
    ASSERT_TRUE(first);
    ASSERT_EQ(first->groups.size(), 1);
    EXPECT_EQ(first->groups[0].room, ids[0].room);
    EXPECT_EQ(first->groups[0].firstTick, 2);
    EXPECT_EQ(first->groups[0].lastTick, 2);
    EXPECT_EQ(first->after, ids[0]);
    EXPECT_EQ(first->blockedRooms, 0);
    EXPECT_EQ(first->visitedRooms, 2);
    auto receipt = persist(first->groups[0]);
    commit(
        {RoomArchivePublish{ids[0], first->priorHeads[0], receipt, 0}}
    );
    auto ingress = accept(4);
    ingress.room = ids[0];
    auto applied = apply(4, 4);
    applied.room = ids[0];
    commit({ingress, applied});
    auto second = migration->selectArchives(
        *committed,
        budget,
        first->after
    );
    ASSERT_TRUE(second);
    ASSERT_EQ(second->groups.size(), 1);
    EXPECT_EQ(second->groups[0].room, ids[1].room);
    EXPECT_EQ(second->groups[0].firstTick, 2);
    EXPECT_EQ(second->blockedRooms, 0);
    EXPECT_TRUE(
        journal->snapshot()->values.contains(replayKey(ids[0], 3))
    );
}
} // namespace
extern "C" int __real_fdatasync(int);
extern "C" int __wrap_fdatasync(int fd)
{
    if (holdSync.load())
    {
        enteredSync = true;
        std::unique_lock lock(syncMutex);
        syncWake.wait(lock, [] { return !holdSync.load(); });
    }
    if (failSync.exchange(false))
    {
        errno = EIO;
        return -1;
    }
    return __real_fdatasync(fd);
}