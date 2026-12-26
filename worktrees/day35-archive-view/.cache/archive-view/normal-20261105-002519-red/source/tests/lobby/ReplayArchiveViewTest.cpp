#include "lobby/ReplayArchiveView.h"

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <fstream>
#include <map>
#include <mutex>
#include <optional>
#include <stdexcept>
#include <thread>

#include <boost/asio/io_context.hpp>
#include <gtest/gtest.h>

#include "lobby/AuthorityCodec.h"
#include "lobby/RoomMigration.h"
#include "lobby_state.pb.h"
#include "room/RoomRuntime.h"
#include "room/RoomWire.h"

namespace
{
using namespace service::lobby;
using namespace service::room;
using namespace std::chrono_literals;
namespace rw = service::room::wire;
using Store = ReplayArchiveStore;
using Reader = ReplayArchiveViewReader;
std::atomic<bool> holdRead{false}, readEntered{false};
std::atomic<ino_t> readInode{0};
std::mutex readMutex;
std::condition_variable readWake;
struct ReadGuard
{
    explicit ReadGuard(const std::filesystem::path& path)
    {
        struct stat info{};
        if (::stat(path.c_str(), &info))
            throw std::runtime_error(
                "cannot stat read barrier target"
            );
        readInode = info.st_ino;
        readEntered = false;
        holdRead = true;
    }
    void release()
    {
        holdRead = false;
        readWake.notify_all();
    }
    ~ReadGuard()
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
class ReplayArchiveViewTest : public testing::Test
{
protected:
    struct Model
    {
        RoomIdentity id;
        RuntimeImage image;
        std::uint64_t cursor{0};
    };
    boost::asio::io_context io;
    std::filesystem::path directory;
    std::unique_ptr<AtomicJournal> journal;
    std::unique_ptr<Store> store;
    std::unique_ptr<Reader> reader;
    std::unique_ptr<RoomMigration> migration;
    std::shared_ptr<const RoomDirectory> committed;
    std::vector<Model> models;
    Member alice{PlayerId{1}, SessionId{11}, 1};
    RuntimeAuthorization caller()
    {
        return {alice, 21, 1001, true};
    }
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
        std::array<char, 96> pattern{};
        const std::string name = "/tmp/arena-archive-view-XXXXXX";
        std::copy(name.begin(), name.end(), pattern.begin());
        if (!::mkdtemp(pattern.data()))
            throw std::runtime_error("mkdtemp failed");
        directory = pattern.data();
        store = std::make_unique<Store>(
            io.get_executor(),
            Store::Config{.directory = directory / "archive"}
        );
        reader = std::make_unique<Reader>(*store);
        journal = std::make_unique<AtomicJournal>(
            io.get_executor(),
            AtomicJournal::Config{.directory = directory / "journal"}
        );
        migration = std::make_unique<RoomMigration>(
            RoomDirectoryLimits{},
            "same-boot",
            store.get()
        );
        auto loaded = migration->load(*journal);
        if (!loaded)
            throw std::runtime_error("initial directory rejected");
        committed = *loaded;
    }
    void TearDown() override
    {
        holdRead = false;
        readWake.notify_all();
        if (reader)
        {
            reader->stop();
            EXPECT_TRUE(until([&]
                              { return reader->stats().closed; }));
            reader.reset();
        }
        migration.reset();
        committed.reset();
        if (store)
        {
            store->stop();
            EXPECT_TRUE(until([&] { return store->stats().closed; }));
            store.reset();
        }
        if (journal)
        {
            journal->stop();
            EXPECT_TRUE(until([&]
                              { return journal->stats().closed; }));
            journal.reset();
        }
        io.restart();
        io.poll();
        std::filesystem::remove_all(directory);
    }
    AtomicJournal::Result
    raw(std::vector<AtomicJournal::Mutation> values)
    {
        auto result = std::make_shared<
            std::optional<AtomicJournal::Result>>();
        if (!journal->commit(
                journal->snapshot()->revision,
                std::move(values),
                [result](auto value) { *result = value; }
            ))
            throw std::runtime_error("journal admission rejected");
        if (!until([&] { return result->has_value(); }))
            throw std::runtime_error("journal completion timed out");
        return **result;
    }
    void commit(std::vector<RoomDirectoryCommand> commands)
    {
        auto candidate = migration->plan(*committed, commands, 10);
        if (!candidate)
            throw std::runtime_error("directory plan rejected");
        auto revision = candidate->expectedRevision();
        if (!candidate->mutations().empty())
        {
            auto value = raw(candidate->mutations());
            if (!value)
                throw std::runtime_error("journal rejected");
            revision = *value;
        }
        auto published = migration->publish(
            std::move(*candidate),
            *journal,
            revision
        );
        if (!published)
            throw std::runtime_error(
                "directory publication rejected"
            );
        committed = *published;
    }
    RoomWorkerImage image(const Model& model)
    {
        auto encoded = rw::encodeImage(model.image);
        if (!encoded)
            throw std::runtime_error("image encoding failed");
        return {
            model.image.actor.tick,
            model.image.actor.checksum,
            model.cursor,
            *encoded,
            model.image.logicalCutoff
        };
    }
    void addRoom(RoomIdentity id, unsigned ticks = 3)
    {
        RuntimePolicy policy;
        policy.actor.historyTicks = 8;
        auto initial = RoomRuntime::create(
            RoomId{id.room},
            id.incarnation,
            policy
        );
        if (!initial)
            throw std::runtime_error("runtime create rejected");
        models.push_back({id, *initial, 0});
        auto& model = models.back();
        commit({RoomCreate{id, "room-a", image(model)}});
        for (unsigned n = 1; n <= ticks; ++n)
        {
            RuntimeCommand command;
            command.kind = RuntimeCommandKind::Input;
            command.caller = caller();
            command.incarnation = id.incarnation;
            command.sequence = n;
            command.dx = n % 2 ? 1 : -1;
            command.dy = 1;
            std::vector<RuntimeCommand> attempts{command};
            if (n == 2)
                attempts.push_back(command);
            const auto previous = model.image;
            RuntimeCutoff cutoff{
                {caller()},
                {caller()},
                attempts,
                static_cast<std::int64_t>(n) * 50'000'000,
                100 + n * 50
            };
            auto stepped = RoomRuntime::step(previous, cutoff);
            if (!stepped || !stepped->replay)
                throw std::runtime_error("runtime step rejected");
            std::vector<RoomDirectoryCommand> commands;
            std::vector<RoomAppliedReply> replies;
            for (unsigned index = 0; index < attempts.size(); ++index)
            {
                auto encoded = rw::encodeCommand(attempts[index]);
                if (!encoded)
                    throw std::runtime_error(
                        "command encoding failed"
                    );
                commands.push_back(
                    RoomAccept{
                        id,
                        1,
                        {"input/" + std::to_string(n) + "/" +
                             std::to_string(index),
                         RoomIngressKind::Input,
                         0,
                         *encoded}
                    }
                );
                replies.push_back({++model.cursor, {}});
            }
            commands.push_back(
                RoomAccept{
                    id,
                    1,
                    {"tick/" + std::to_string(n),
                     RoomIngressKind::Tick,
                     n,
                     {}}
                }
            );
            replies.push_back({++model.cursor, {}});
            auto replay = rw::encodeReplayLog(
                {previous.policy.actor,
                 previous.actor,
                 {*stepped->replay}}
            );
            if (!replay)
                throw std::runtime_error("replay encoding failed");
            model.image = std::move(stepped->image);
            commands.push_back(
                RoomApply{
                    id,
                    "room-a",
                    1,
                    image(model),
                    std::move(replies),
                    RoomReplayExtent{n, n, *replay}
                }
            );
            commit(std::move(commands));
        }
    }
    Store::Group
    group(RoomIdentity id, std::uint64_t first, std::uint64_t last)
    {
        Store::Group
            out{id.room, id.incarnation, first, last, {}, {}};
        if (const auto* prior = committed->archive(id))
            out.previous = prior->reference;
        for (auto tick = first; tick <= last; ++tick)
        {
            const auto key = replayKey(id, tick);
            out.records.push_back(
                {tick, key, journal->snapshot()->values.at(key)}
            );
        }
        return out;
    }
    std::shared_ptr<const Store::Receipt>
    persist(std::vector<Store::Group> groups)
    {
        auto result = std::make_shared<
            std::optional<Store::WriteResult>>();
        if (!store->write(
                std::move(groups),
                [result](auto value) { *result = std::move(value); }
            ) ||
            !until([&] { return result->has_value(); }) || !**result)
            throw std::runtime_error("archive persistence failed");
        return ***result;
    }
    std::shared_ptr<const Store::Receipt> prune(
        std::vector<Store::Group> groups,
        std::vector<unsigned> selected = {}
    )
    {
        auto receipt = persist(std::move(groups));
        if (selected.empty())
            for (unsigned index = 0;
                 index < receipt->pack().groups.size();
                 ++index)
                selected.push_back(index);
        std::vector<RoomDirectoryCommand> changes;
        for (auto index : selected)
        {
            const auto& g = receipt->pack().groups[index];
            RoomIdentity id{g.room, g.incarnation};
            const auto* prior = committed->archive(id);
            changes.push_back(
                RoomArchivePublish{
                    id,
                    prior ? std::optional(*prior) : std::nullopt,
                    receipt,
                    index
                }
            );
        }
        commit(std::move(changes));
        return receipt;
    }
    Reader::ViewResult validate()
    {
        auto result = std::make_shared<
            std::optional<Reader::ViewResult>>();
        const auto admitted = reader->validate(
            *journal->snapshot(),
            [result](auto value) { *result = std::move(value); }
        );
        EXPECT_TRUE(admitted);
        if (!admitted)
            return std::unexpected(
                ReplayArchiveError{
                    admitted.error(),
                    "reader admission rejected",
                    {},
                    {},
                    {}
                }
            );
        if (!until([&] { return result->has_value(); }))
            throw std::runtime_error("view validation timed out");
        return std::move(**result);
    }
    Reader::AssembleResult assemble(
        std::shared_ptr<const ReplayArchiveView> view,
        ReplayArchiveReadLimits limits = {}
    )
    {
        auto result = std::make_shared<
            std::optional<Reader::AssembleResult>>();
        const auto admitted = reader->assemble(
            journal->snapshot(),
            std::move(view),
            limits,
            [result](auto value) { *result = std::move(value); }
        );
        if (!admitted)
            return std::unexpected(
                ReplayArchiveError{
                    admitted.error(),
                    "reader admission rejected",
                    {},
                    {},
                    {}
                }
            );
        if (!until([&] { return result->has_value(); }))
            throw std::runtime_error("view assembly timed out");
        return std::move(**result);
    }
    std::string fileBytes(const ReplayLog& log, const char* name)
    {
        const auto path = directory / name;
        auto result = writeReplayFile(path, log);
        if (!result)
            throw std::runtime_error("test replay output failed");
        std::ifstream file(path, std::ios::binary);
        return std::string(
            std::istreambuf_iterator<char>(file),
            std::istreambuf_iterator<char>()
        );
    }
};
TEST_F(
    ReplayArchiveViewTest,
    RealPackWalAndManifestPreserveEveryOrderedInputAndExportByte
)
{
    addRoom({7, 19});
    auto before = assembleReplayArchives(*journal->snapshot());
    ASSERT_TRUE(before);
    prune({group({7, 19}, 1, 2)});
    EXPECT_FALSE(assembleReplayArchives(*journal->snapshot()));
    auto view = validate();
    ASSERT_TRUE(view);
    EXPECT_TRUE((*view)->matches(*journal->snapshot()));
    EXPECT_EQ((*view)->packs(), 1);
    EXPECT_EQ((*view)->groups(), 1);
    auto after = assemble(*view);
    ASSERT_TRUE(after);
    ASSERT_EQ(after->size(), before->size());
    EXPECT_EQ(
        after->front().finalSnapshot,
        before->front().finalSnapshot
    );
    EXPECT_EQ(
        after->front().log.ticks[1].inputs,
        before->front().log.ticks[1].inputs
    );
    EXPECT_EQ(
        fileBytes(before->front().log, "before.arena"),
        fileBytes(after->front().log, "after.arena")
    );
}
TEST_F(
    ReplayArchiveViewTest,
    SharedPackReadsOncePerPassForSixtyFourCanonicalRooms
)
{
    std::vector<Store::Group> groups;
    for (std::uint64_t n = 1; n <= 64; ++n)
    {
        RoomIdentity id{n, 100 + n};
        addRoom(id, 2);
        groups.push_back(group(id, 1, 1));
    }
    prune(std::move(groups));
    const auto before = store->stats().read;
    auto view = validate();
    ASSERT_TRUE(view);
    EXPECT_EQ(store->stats().read - before, 1);
    EXPECT_EQ((*view)->groups(), 64);
    auto result = assemble(*view);
    ASSERT_TRUE(result);
    EXPECT_EQ(result->size(), 64);
    EXPECT_EQ(store->stats().read - before, 2);
}
TEST_F(
    ReplayArchiveViewTest,
    UnpublishedGroupCannotEnterCanonicalHistoryOrFailInnerReplay
)
{
    addRoom({7, 19});
    addRoom({8, 20});
    auto before = assembleReplayArchives(*journal->snapshot());
    ASSERT_TRUE(before);
    auto ignored = group({8, 20}, 1, 2);
    for (auto& record : ignored.records)
    {
        arena::lobby_state::DirectoryReplay value;
        ASSERT_TRUE(value.ParseFromString(record.value));
        value.set_payload("unpublished invalid inner replay");
        record.value = value.SerializeAsString();
    }
    prune({group({7, 19}, 1, 2), ignored}, {0});
    auto view = validate();
    ASSERT_TRUE(view);
    EXPECT_EQ((*view)->groups(), 1);
    auto result = assemble(*view);
    ASSERT_TRUE(result);
    ASSERT_EQ(result->size(), 2);
    for (unsigned index = 0; index < 2; ++index)
        EXPECT_EQ(
            result->at(index).finalSnapshot,
            before->at(index).finalSnapshot
        );
}
TEST_F(
    ReplayArchiveViewTest,
    MultiPackChainsReuseMetadataAndPreserveRoomOrdering
)
{
    addRoom({7, 19}, 4);
    addRoom({8, 20}, 4);
    prune({group({7, 19}, 1, 1), group({8, 20}, 1, 1)});
    prune({group({7, 19}, 2, 3), group({8, 20}, 2, 3)});
    const auto before = store->stats().read;
    auto view = validate();
    ASSERT_TRUE(view);
    EXPECT_EQ((*view)->packs(), 2);
    EXPECT_EQ((*view)->groups(), 4);
    auto result = assemble(*view);
    ASSERT_TRUE(result);
    ASSERT_EQ(result->size(), 2);
    EXPECT_EQ(result->at(0).log.ticks.size(), 4);
    EXPECT_EQ(result->at(1).log.ticks.size(), 4);
    EXPECT_EQ(store->stats().read - before, 4);
}
TEST_F(
    ReplayArchiveViewTest,
    UnrelatedRevisionAdvanceReusesViewButAnyHeadChangeFails
)
{
    addRoom({7, 19});
    prune({group({7, 19}, 1, 2)});
    auto view = validate();
    ASSERT_TRUE(view);
    ASSERT_TRUE(raw({{"unrelated/key", "new revision"}}));
    EXPECT_TRUE((*view)->matches(*journal->snapshot()));
    EXPECT_TRUE(assemble(*view));
    auto values = journal->snapshot()->values.at(headKey({7, 19}));
    arena::lobby_state::DirectoryArchiveHead head;
    ASSERT_TRUE(head.ParseFromString(values));
    head.set_source_bytes(head.source_bytes() + 1);
    ASSERT_TRUE(raw({{headKey({7, 19}), head.SerializeAsString()}}));
    EXPECT_FALSE((*view)->matches(*journal->snapshot()));
    EXPECT_FALSE(assemble(*view));
}
TEST_F(
    ReplayArchiveViewTest,
    MissingCorruptAndTruncatedFilesNeverIssueAView
)
{
    addRoom({7, 19});
    auto receipt = prune({group({7, 19}, 1, 2)});
    const auto path = directory / "archive" /
                      (receipt->pack().digest + ".pack");
    std::filesystem::resize_file(path, 10);
    auto result = validate();
    ASSERT_FALSE(result);
    EXPECT_NE(result.error().code, ReplayArchiveErrorCode::Desync);
}
TEST_F(
    ReplayArchiveViewTest,
    StopDrainsHeldPhysicalReadBeforeCompletingCancellationOnce
)
{
    addRoom({7, 19});
    auto receipt = prune({group({7, 19}, 1, 2)});
    ReadGuard barrier(
        directory / "archive" / (receipt->pack().digest + ".pack")
    );
    auto calls = std::make_shared<unsigned>(0);
    auto result = std::make_shared<
        std::optional<Reader::ViewResult>>();
    ASSERT_TRUE(reader->validate(
        *journal->snapshot(),
        [calls, result](auto value)
        {
            ++*calls;
            *result = std::move(value);
        }
    ));
    ASSERT_TRUE(until([&] { return readEntered.load(); }));
    reader->stop();
    EXPECT_FALSE(reader->stats().closed);
    EXPECT_EQ(*calls, 0);
    EXPECT_GT(store->stats().pendingBytes, 0);
    barrier.release();
    ASSERT_TRUE(until([&] { return reader->stats().closed; }));
    EXPECT_EQ(*calls, 1);
    ASSERT_TRUE(result->has_value());
    ASSERT_FALSE(**result);
    EXPECT_EQ(
        (**result).error().code,
        ReplayArchiveErrorCode::Cancelled
    );
}
} // namespace
extern "C" ssize_t __real_pread(int, void*, std::size_t, off_t);
extern "C" ssize_t
__wrap_pread(int fd, void* bytes, std::size_t size, off_t offset)
{
    struct stat info{};
    if (holdRead.load() && ::fstat(fd, &info) == 0 &&
        info.st_ino == readInode.load())
    {
        readEntered = true;
        std::unique_lock lock(readMutex);
        readWake.wait(lock, [] { return !holdRead.load(); });
    }
    return __real_pread(fd, bytes, size, offset);
}