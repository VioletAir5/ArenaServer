#include "lobby/ReplayArchiveView.h"

#include <dlfcn.h>
#include <execinfo.h>
#include <fcntl.h>
#include <spawn.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <cerrno>
#include <chrono>
#include <condition_variable>
#include <cstring>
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

extern char** environ;
namespace
{
using namespace service::lobby;
using namespace service::room;
using namespace std::chrono_literals;
namespace rw = service::room::wire;
using Store = ReplayArchiveStore;
using Reader = ReplayArchiveViewReader;
std::atomic<pid_t> allocationThread{0};
std::atomic<bool> allocationArmed{false}, allocationFailed{false};
std::atomic<unsigned> allocationConsumed{0}, fallbackAllocations{0};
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
    void addRoom(
        RoomIdentity id, unsigned ticks = 3, unsigned initialTick = 0
    )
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
        std::vector<AtomicJournal::Mutation> legacy;
        if (!initialTick)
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
            if (n <= initialTick)
            {
                auto encoded = service::lobby::encodeReplayLog(
                    {previous.policy.actor,
                     previous.actor,
                     {*stepped->replay}}
                );
                if (!encoded)
                    throw std::runtime_error(
                        "legacy fixture encoding failed"
                    );
                legacy.push_back(
                    {"replay/" + std::to_string(id.room) + "/" +
                         std::to_string(id.incarnation) + "/" +
                         std::to_string(n),
                     *encoded}
                );
                model.image = std::move(stepped->image);
                if (n == initialTick)
                {
                    if (!raw(std::move(legacy)))
                        throw std::runtime_error("legacy WAL failed");
                    auto loaded = migration->load(*journal);
                    if (!loaded)
                        throw std::runtime_error(
                            "legacy boundary load failed"
                        );
                    committed = *loaded;
                    commit({RoomCreate{id, "room-a", image(model)}});
                }
                continue;
            }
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

    void closeStorage()
    {
        reader->stop();
        if (!until([&] { return reader->stats().closed; }))
            throw std::runtime_error("reader drain failed");
        reader.reset();
        migration.reset();
        committed.reset();
        store->stop();
        if (!until([&] { return store->stats().closed; }))
            throw std::runtime_error("archive drain failed");
        store.reset();
        journal->stop();
        if (!until([&] { return journal->stats().closed; }))
            throw std::runtime_error("journal drain failed");
        journal.reset();
        io.restart();
        io.poll();
    }
    void reopenStorage()
    {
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
            throw std::runtime_error("export reopen failed");
        committed = *loaded;
    }
    struct CliResult
    {
        int status;
        std::string output;
    };
    CliResult cli(std::vector<std::string> options)
    {
        // Every Store is physically closed before posix_spawn; the
        // child acquires its own real journal/archive locks, with no
        // test mocks.
        if (store || journal || reader)
            throw std::runtime_error("CLI fixture still owns stores");
        std::vector<std::string> values{
            ARENA_REPLAY_EXPORT_PATH,
            "--state-dir",
            (directory / "journal").string()
        };
        for (auto& option : options)
            values.push_back(std::move(option));
        std::vector<char*> arguments;
        for (auto& value : values)
            arguments.push_back(value.data());
        arguments.push_back(nullptr);
        const auto log = directory / "cli.log";
        const auto fd = ::open(
            log.c_str(),
            O_CREAT | O_TRUNC | O_WRONLY | O_CLOEXEC,
            0600
        );
        if (fd < 0)
            throw std::runtime_error("CLI capture open failed");
        posix_spawn_file_actions_t actions;
        if (::posix_spawn_file_actions_init(&actions))
        {
            ::close(fd);
            throw std::runtime_error("spawn actions failed");
        }
        const auto out = ::posix_spawn_file_actions_adddup2(
            &actions,
            fd,
            STDOUT_FILENO
        );
        const auto err = ::posix_spawn_file_actions_adddup2(
            &actions,
            fd,
            STDERR_FILENO
        );
        pid_t child = -1;
        const auto spawned = (out || err)
                                 ? EINVAL
                                 : ::posix_spawn(
                                       &child,
                                       ARENA_REPLAY_EXPORT_PATH,
                                       &actions,
                                       nullptr,
                                       arguments.data(),
                                       environ
                                   );
        ::posix_spawn_file_actions_destroy(&actions);
        ::close(fd);
        if (spawned)
            throw std::runtime_error(
                "actual replay export spawn failed"
            );
        int status = 0;
        pid_t result;
        do
        {
            result = ::waitpid(child, &status, 0);
        } while (result < 0 && errno == EINTR);
        if (result != child || !WIFEXITED(status))
            throw std::runtime_error(
                "actual replay export did not exit normally"
            );
        std::ifstream file(log, std::ios::binary);
        return {
            WEXITSTATUS(status),
            std::string(std::istreambuf_iterator<char>(file), {})
        };
    }
    std::string readBytes(const std::filesystem::path& path)
    {
        std::ifstream file(path, std::ios::binary);
        if (!file)
            throw std::runtime_error("export output missing");
        return std::string(std::istreambuf_iterator<char>(file), {});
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
TEST_F(ReplayArchiveViewTest, TruncatedFileNeverIssuesAView)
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

TEST_F(ReplayArchiveViewTest, MissingFileNeverIssuesAView)
{
    addRoom({7, 19});
    auto receipt = prune({group({7, 19}, 1, 2)});
    ASSERT_TRUE(
        std::filesystem::remove(
            directory / "archive" / (receipt->pack().digest + ".pack")
        )
    );
    auto result = validate();
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error().code, ReplayArchiveErrorCode::Io);
}
TEST_F(ReplayArchiveViewTest, SameSizeCorruptionNeverIssuesAView)
{
    addRoom({7, 19});
    auto receipt = prune({group({7, 19}, 1, 2)});
    std::fstream file(
        directory / "archive" / (receipt->pack().digest + ".pack"),
        std::ios::in | std::ios::out | std::ios::binary
    );
    ASSERT_TRUE(file);
    char byte = 0;
    file.read(&byte, 1);
    byte ^= 1;
    file.seekp(0);
    file.write(&byte, 1);
    file.close();
    auto result = validate();
    ASSERT_FALSE(result);
    EXPECT_EQ(result.error().code, ReplayArchiveErrorCode::Invalid);
}
TEST_F(
    ReplayArchiveViewTest, WrongGroupAndExactSourceTotalsFailClosed
)
{
    addRoom({7, 19});
    prune({group({7, 19}, 1, 2)});
    const auto original = journal->snapshot()->values.at(
        headKey({7, 19})
    );
    arena::lobby_state::DirectoryArchiveHead head;
    ASSERT_TRUE(head.ParseFromString(original));
    head.set_pack_group(63);
    ASSERT_TRUE(raw({{headKey({7, 19}), head.SerializeAsString()}}));
    EXPECT_FALSE(validate());
    ASSERT_TRUE(head.ParseFromString(original));
    head.set_source_bytes(head.source_bytes() + 1);
    ASSERT_TRUE(raw({{headKey({7, 19}), head.SerializeAsString()}}));
    auto wrong = validate();
    ASSERT_FALSE(wrong);
    EXPECT_EQ(wrong.error().code, ReplayArchiveErrorCode::Invalid);
}
TEST_F(
    ReplayArchiveViewTest,
    SourcePackGroupAndMetadataBudgetsAreIndependent
)
{
    addRoom({7, 19}, 4);
    addRoom({8, 20}, 4);
    prune({group({7, 19}, 1, 1), group({8, 20}, 1, 1)});
    prune({group({7, 19}, 2, 3), group({8, 20}, 2, 3)});
    const auto check = [&](Reader::Limits limits)
    {
        reader = std::make_unique<Reader>(*store, limits);
        auto result = validate();
        EXPECT_FALSE(result);
        if (!result)
            EXPECT_EQ(
                result.error().code,
                ReplayArchiveErrorCode::Capacity
            );
        EXPECT_EQ(reader->stats().pending, 0);
    };
    check(Reader::Limits{.maxHeads = 1});
    check(Reader::Limits{.maxPacks = 1});
    check(Reader::Limits{.maxGroups = 1});
    check(Reader::Limits{.maxSourceRecords = 1});
    check(Reader::Limits{.maxSourceBytes = 1});
    check(Reader::Limits{.maxMetadataBytes = 1024});
    reader = std::make_unique<Reader>(*store);
    EXPECT_TRUE(validate());
}
TEST_F(
    ReplayArchiveViewTest,
    SnapshotOnlyAggregateAndPerFileBudgetsRemainIndependent
)
{
    addRoom({7, 19});
    addRoom({8, 20});
    auto limits = ReplayArchiveReadLimits{};
    limits.maxTotalTicks = 6;
    limits.perFile.maxTicks = 3;
    auto result = assembleReplayArchivesWithLimits(
        *journal->snapshot(),
        limits
    );
    ASSERT_TRUE(result);
    ASSERT_EQ(result->size(), 2);
    const auto bytes = result->at(0).fileBytes +
                       result->at(1).fileBytes;
    const auto largest = std::max(
        result->at(0).fileBytes,
        result->at(1).fileBytes
    );
    limits.maxTotalBytes = bytes;
    limits.perFile.maxFileBytes = largest;
    EXPECT_TRUE(
        assembleReplayArchivesWithLimits(*journal->snapshot(), limits)
    );
    limits.maxTotalTicks = 5;
    EXPECT_FALSE(
        assembleReplayArchivesWithLimits(*journal->snapshot(), limits)
    );
    limits.maxTotalTicks = 6;
    limits.perFile.maxTicks = 2;
    EXPECT_FALSE(
        assembleReplayArchivesWithLimits(*journal->snapshot(), limits)
    );
    limits.perFile.maxTicks = 3;
    limits.maxTotalBytes = bytes - 1;
    EXPECT_FALSE(
        inspectReplayArchivesWithLimits(*journal->snapshot(), limits)
    );
    limits.maxTotalBytes = bytes;
    limits.perFile.maxFileBytes = largest - 1;
    EXPECT_FALSE(
        inspectReplayArchivesWithLimits(*journal->snapshot(), limits)
    );
    service::room::ReplayFileLimits old;
    old.maxTicks = 3;
    EXPECT_FALSE(assembleReplayArchives(*journal->snapshot(), old));
}
TEST_F(
    ReplayArchiveViewTest,
    ArchiveAggregateAndPerFileBudgetsRemainIndependent
)
{
    addRoom({7, 19});
    addRoom({8, 20});
    prune({group({7, 19}, 1, 2), group({8, 20}, 1, 2)});
    auto view = validate();
    ASSERT_TRUE(view);
    ReplayArchiveReadLimits limits;
    limits.maxTotalTicks = 6;
    limits.perFile.maxTicks = 3;
    EXPECT_TRUE(assemble(*view, limits));
    limits.maxTotalTicks = 5;
    EXPECT_FALSE(assemble(*view, limits));
    limits.maxTotalTicks = 6;
    limits.perFile.maxTicks = 2;
    EXPECT_FALSE(assemble(*view, limits));
}
TEST_F(
    ReplayArchiveViewTest,
    RealLegacyPrefixJoinsNonzeroArchiveAnchorAndLiveTail
)
{
    addRoom({7, 19}, 5, 2);
    auto before = assembleReplayArchives(*journal->snapshot());
    ASSERT_TRUE(before);
    prune({group({7, 19}, 3, 4)});
    auto view = validate();
    ASSERT_TRUE(view);
    auto after = assemble(*view);
    ASSERT_TRUE(after);
    ASSERT_EQ(after->size(), 1);
    EXPECT_EQ(after->front().log.ticks.size(), 5);
    EXPECT_EQ(
        fileBytes(before->front().log, "legacy-before"),
        fileBytes(after->front().log, "legacy-after")
    );
    ASSERT_TRUE(raw(
        {{"replay/7/19/1", std::nullopt},
         {"replay/7/19/2", std::nullopt}}
    ));
    EXPECT_TRUE((*view)->matches(*journal->snapshot()));
    auto missing = assemble(*view);
    ASSERT_FALSE(missing);
    EXPECT_EQ(missing.error().code, ReplayArchiveErrorCode::Invalid);
}
TEST_F(
    ReplayArchiveViewTest,
    InlineCompletionRetainsBusyThroughReentryAndContainsCallbackException
)
{
    unsigned calls = 0;
    ASSERT_TRUE(reader->validate(
        *journal->snapshot(),
        [&](auto result)
        {
            ASSERT_TRUE(result);
            ++calls;
            const auto nested = reader->validate(
                *journal->snapshot(),
                [](auto) {}
            );
            EXPECT_FALSE(nested);
            if (!nested)
                EXPECT_EQ(
                    nested.error(),
                    ReplayArchiveErrorCode::Capacity
                );
            throw std::runtime_error(
                "intentional user callback failure"
            );
        }
    ));
    EXPECT_EQ(calls, 1);
    EXPECT_EQ(reader->stats().pending, 0);
    EXPECT_EQ(reader->stats().callbackFailures, 1);
    EXPECT_TRUE(validate());
}
TEST_F(
    ReplayArchiveViewTest, ForeignReaderCannotUseValidatedCapability
)
{
    addRoom({7, 19});
    prune({group({7, 19}, 1, 2)});
    auto view = validate();
    ASSERT_TRUE(view);
    reader = std::make_unique<Reader>(*store);
    EXPECT_FALSE(assemble(*view));
}

TEST_F(
    ReplayArchiveViewTest,
    ActualCliExportsIdenticalBytesBeforeAndAfterRealWalPruning
)
{
    addRoom({7, 19});
    closeStorage();
    const auto before = cli(
        {"--output-dir", (directory / "before-export").string()}
    );
    ASSERT_EQ(before.status, 0) << before.output;
    reopenStorage();
    prune({group({7, 19}, 1, 2)});
    closeStorage();
    const auto after = cli(
        {"--output-dir",
         (directory / "after-export").string(),
         "--archive-dir",
         (directory / "archive").string(),
         "--max-state-bytes",
         "268435456",
         "--max-keys",
         "1000000",
         "--max-total-ticks",
         "2000000",
         "--max-total-bytes",
         "268435456",
         "--archive-max-files",
         "4096",
         "--archive-max-bytes",
         "1073741824"}
    );
    ASSERT_EQ(after.status, 0) << after.output;
    EXPECT_NE(
        after.output.find("\"max_total_ticks\":\"2000000\""),
        std::string::npos
    );
    const auto name = "room-7-incarnation-19.arena";
    EXPECT_EQ(
        readBytes(directory / "before-export" / name),
        readBytes(directory / "after-export" / name)
    );
    const auto replay = readReplayFile(
        directory / "after-export" / name
    );
    ASSERT_TRUE(replay);
    EXPECT_EQ(replay->ticks.size(), 3);
}
TEST_F(
    ReplayArchiveViewTest,
    ActualCliWithoutArchiveCapabilityFailsClosedBeforeCreatingOutput
)
{
    addRoom({7, 19});
    prune({group({7, 19}, 1, 2)});
    closeStorage();
    const auto result = cli(
        {"--output-dir", (directory / "blocked").string()}
    );
    EXPECT_EQ(result.status, 2);
    EXPECT_NE(result.output.find("--archive-dir"), std::string::npos);
    EXPECT_FALSE(std::filesystem::exists(directory / "blocked"));
}
TEST_F(
    ReplayArchiveViewTest,
    ActualCliRejectsMissingPackWithoutPublishingPartialOutput
)
{
    addRoom({7, 19});
    auto receipt = prune({group({7, 19}, 1, 2)});
    const auto path = directory / "archive" /
                      (receipt->pack().digest + ".pack");
    closeStorage();
    ASSERT_TRUE(std::filesystem::remove(path));
    const auto result = cli(
        {"--output-dir",
         (directory / "missing").string(),
         "--archive-dir",
         (directory / "archive").string()}
    );
    EXPECT_EQ(result.status, 2);
    EXPECT_FALSE(std::filesystem::exists(directory / "missing"));
}
TEST_F(
    ReplayArchiveViewTest,
    ActualCliKeepsPerFileLimitSeparateFromAggregateOutput
)
{
    addRoom({7, 19});
    addRoom({8, 20});
    closeStorage();
    const auto good = cli(
        {"--output-dir",
         (directory / "aggregate-ok").string(),
         "--max-total-ticks",
         "6",
         "--max-file-ticks",
         "3"}
    );
    EXPECT_EQ(good.status, 0) << good.output;
    const auto total = cli(
        {"--output-dir",
         (directory / "aggregate-fail").string(),
         "--max-total-ticks",
         "5",
         "--max-file-ticks",
         "3"}
    );
    EXPECT_EQ(total.status, 2);
    EXPECT_FALSE(
        std::filesystem::exists(directory / "aggregate-fail")
    );
    const auto file = cli(
        {"--output-dir",
         (directory / "file-fail").string(),
         "--max-total-ticks",
         "6",
         "--max-file-ticks",
         "2"}
    );
    EXPECT_EQ(file.status, 2);
    EXPECT_FALSE(std::filesystem::exists(directory / "file-fail"));
    const auto invalid = cli(
        {"--output-dir",
         (directory / "invalid").string(),
         "--max-total-ticks",
         "2000001"}
    );
    EXPECT_EQ(invalid.status, 2);
    EXPECT_FALSE(std::filesystem::exists(directory / "invalid"));
}
TEST_F(
    ReplayArchiveViewTest,
    AllocationFailureFallbackDoesNotAllocateOrLoseAcceptedCompletion
)
{
    // Only copyHeads' real allocation on this caller can arm
    // persistent allocation rejection. The callback disables it
    // before observing results.
    void* frames[32];
    ::backtrace(frames, 32);
    auto result = std::make_shared<
        std::optional<Reader::ViewResult>>();
    unsigned calls = 0;
    allocationThread = static_cast<pid_t>(::syscall(SYS_gettid));
    allocationConsumed = 0;
    fallbackAllocations = 0;
    allocationFailed = false;
    allocationArmed = true;
    const auto admission = reader->validate(
        *journal->snapshot(),
        [&](auto value)
        {
            allocationArmed = false;
            ++calls;
            *result = std::move(value);
        }
    );
    allocationArmed = false;
    ASSERT_TRUE(admission);
    ASSERT_EQ(allocationConsumed.load(), 1);
    EXPECT_EQ(fallbackAllocations.load(), 0);
    ASSERT_EQ(calls, 1);
    ASSERT_TRUE(result->has_value());
    ASSERT_FALSE(**result);
    EXPECT_EQ(
        (**result).error().code,
        ReplayArchiveErrorCode::Capacity
    );
    EXPECT_TRUE((**result).error().reason.empty());
    EXPECT_EQ(reader->stats().pending, 0);
    EXPECT_TRUE(validate());
}

TEST_F(
    ReplayArchiveViewTest,
    DestroyedReaderRetainsHeldPhysicalReadUntilSingleCancellation
)
{
    addRoom({7, 19});
    auto receipt = prune({group({7, 19}, 1, 2)});
    ReadGuard barrier(
        directory / "archive" / (receipt->pack().digest + ".pack")
    );
    auto result = std::make_shared<
        std::optional<Reader::ViewResult>>();
    auto calls = std::make_shared<unsigned>(0);
    ASSERT_TRUE(reader->validate(
        *journal->snapshot(),
        [result, calls](auto value)
        {
            ++*calls;
            *result = std::move(value);
        }
    ));
    ASSERT_TRUE(until([&] { return readEntered.load(); }));
    reader.reset();
    EXPECT_EQ(*calls, 0);
    EXPECT_GT(store->stats().pendingBytes, 0);
    barrier.release();
    ASSERT_TRUE(until(
        [&]
        { return result->has_value() && store->stats().pending == 0; }
    ));
    EXPECT_EQ(*calls, 1);
    ASSERT_FALSE(**result);
    EXPECT_EQ(
        (**result).error().code,
        ReplayArchiveErrorCode::Cancelled
    );
    EXPECT_EQ(store->stats().pendingBytes, 0);
    reader = std::make_unique<Reader>(*store);
    EXPECT_TRUE(validate());
}
TEST_F(
    ReplayArchiveViewTest,
    CorruptInnerChecksumKeepsAbsoluteArchivedTickInPhysicsReport
)
{
    addRoom({7, 19});
    auto selected = group({7, 19}, 1, 2);
    auto& record = selected.records.back();
    arena::lobby_state::DirectoryReplay outer;
    ASSERT_TRUE(outer.ParseFromString(record.value));
    auto replay = rw::decodeReplayLog(outer.payload());
    ASSERT_TRUE(replay);
    replay->ticks.front().checksum ^= 1;
    auto payload = rw::encodeReplayLog(*replay);
    ASSERT_TRUE(payload);
    outer.set_payload(*payload);
    record.value = outer.SerializeAsString();
    // Create a real durable pack and a raw corrupted canonical
    // history. The planner would correctly reject deleting bytes
    // different from WAL.
    auto receipt = persist({selected});
    arena::lobby_state::DirectoryArchiveHead head;
    head.set_version(1);
    head.set_room_id(7);
    head.set_incarnation(19);
    head.set_pack_digest(receipt->pack().digest);
    head.set_pack_group(0);
    head.set_initial_tick(0);
    head.set_archived_through(2);
    head.set_record_count(2);
    std::uint64_t bytes = 0;
    for (const auto& value : selected.records)
        bytes += value.key.size() + value.value.size();
    head.set_source_bytes(bytes);
    ASSERT_TRUE(raw(
        {{headKey({7, 19}), head.SerializeAsString()},
         {replayKey({7, 19}, 1), std::nullopt},
         {replayKey({7, 19}, 2), std::nullopt}}
    ));
    auto view = validate();
    ASSERT_TRUE(view);
    auto inspected = std::make_shared<
        std::optional<Reader::InspectResult>>();
    ASSERT_TRUE(reader->inspect(
        journal->snapshot(),
        *view,
        {},
        [inspected](auto value) { *inspected = std::move(value); }
    ));
    ASSERT_TRUE(until([&] { return inspected->has_value(); }));
    EXPECT_FALSE(**inspected);
    // The later tick's original checkpoint must link to the changed
    // checksum; structural continuity can also detect this corruption
    // before physics.
    auto physics = assemble(*view);
    ASSERT_FALSE(physics);
    EXPECT_EQ(physics.error().code, ReplayArchiveErrorCode::Desync);
    EXPECT_EQ(physics.error().tick, 2);
}
} // namespace
static void awaitArchiveRead(int fd)
{
    struct stat info{};
    if (holdRead.load() && ::fstat(fd, &info) == 0 &&
        info.st_ino == readInode.load())
    {
        readEntered = true;
        std::unique_lock lock(readMutex);
        readWake.wait(lock, [] { return !holdRead.load(); });
    }
}
extern "C" ssize_t __real_pread(int, void*, std::size_t, off_t);
extern "C" ssize_t
__wrap_pread(int fd, void* bytes, std::size_t size, off_t offset)
{
    awaitArchiveRead(fd);
    return __real_pread(fd, bytes, size, offset);
}

#if defined(__GLIBC__)
extern "C" ssize_t
__real___pread_chk(int, void*, std::size_t, off_t, std::size_t);
extern "C" ssize_t __wrap___pread_chk(
    int fd,
    void* bytes,
    std::size_t size,
    off_t offset,
    std::size_t capacity
)
{
    awaitArchiveRead(fd);
    return __real___pread_chk(fd, bytes, size, offset, capacity);
}
#endif
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t size)
{
    if (allocationArmed.load() &&
        allocationThread.load() ==
            static_cast<pid_t>(::syscall(SYS_gettid)))
    {
        if (allocationFailed.load())
        {
            ++fallbackAllocations;
            constexpr char marker[] =
                "[TEST-FAULT] fallback allocation rejected\n";
            ::write(STDERR_FILENO, marker, sizeof(marker) - 1);
            throw std::bad_alloc();
        }
        void* frames[32];
        const auto count = ::backtrace(frames, 32);
        for (int index = 0; index < count; ++index)
        {
            Dl_info info{};
            if (::dladdr(frames[index], &info) && info.dli_sname &&
                std::strstr(info.dli_sname, "copyHeads"))
            {
                ++allocationConsumed;
                constexpr char marker[] =
                    "[TEST-FAULT] copyHeads allocation rejected\n";
                ::write(STDERR_FILENO, marker, sizeof(marker) - 1);
                allocationFailed = true;
                throw std::bad_alloc();
            }
        }
    }
    return __real__Znwm(size);
}
