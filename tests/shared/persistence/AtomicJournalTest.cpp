#include "persistence/AtomicJournal.h"

#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <charconv>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <future>
#include <optional>
#include <span>
#include <stdexcept>
#include <string_view>
#include <thread>
#include <vector>

#include <boost/asio/executor_work_guard.hpp>
#include <boost/asio/io_context.hpp>
#include <boost/asio/post.hpp>
#include <gtest/gtest.h>

namespace
{
std::atomic<bool> failNextWalSync{false};
std::atomic<bool> holdNextWalSync{false}, walSyncHeld{false},
    releaseWalSync{true};
std::atomic<unsigned> injectedSyncFailures{0};
std::atomic<bool> failNextCheckpointSync{false};
std::atomic<bool> failNextDirectorySync{false};
std::atomic<int> checkpointPausePhase{0};
int checkpointSignal = -1;

std::atomic<bool> observeWalWriter{false};
std::atomic<int> walWriterThread{0};

std::atomic<bool> observeNormalSyncs{false};
std::atomic<std::uint64_t> normalFileSyncs{0},
    normalDirectorySyncs{0};

/** @brief Counts only successful real sync calls in a healthy test.
 */
int observeCompletedSync(int result, bool directory = false) noexcept
{
    if (result == 0 && observeNormalSyncs.load())
    {
        if (directory)
            ++normalDirectorySyncs;
        else
            ++normalFileSyncs;
    }
    return result;
}

/** @brief Observes only explicitly watched non-SSO map value buffers.
 */
struct DeleteObservation
{
    std::atomic<const void*> pointer{nullptr};
    std::atomic<int> thread{0};
    std::atomic<unsigned> calls{0};
    std::atomic<bool> entered{false}, resume{true}, returned{false};
};
std::array<DeleteObservation, 16> deleteObservations;
std::atomic<unsigned> activeDeleteObservations{0};

std::atomic<bool> failQueueAllocation{false};
std::atomic<int> queueAllocationThread{0};
std::atomic<unsigned> queueAllocationFailures{0};
std::atomic<std::size_t> queueAllocationBytes{0};

int currentThread() noexcept
{
    const auto saved = errno;
    const auto result = static_cast<int>(::syscall(SYS_gettid));
    errno = saved;
    return result;
}
DeleteObservation* beginObservedDelete(void* pointer) noexcept
{
    if (!pointer ||
        !activeDeleteObservations.load(std::memory_order_acquire))
        return nullptr;
    for (auto& observed : deleteObservations)
    {
        const void* expected = pointer;
        if (!observed.pointer.compare_exchange_strong(
                expected,
                nullptr,
                std::memory_order_acq_rel
            ))
            continue;
        observed.thread.store(currentThread());
        observed.calls.fetch_add(1);
        observed.entered.store(true, std::memory_order_release);
        while (!observed.resume.load(std::memory_order_acquire))
            std::this_thread::sleep_for(std::chrono::milliseconds(1));
        return &observed;
    }
    return nullptr;
}

bool checkpointDescriptor(int descriptor)
{
    std::array<char, 4096> path{};
    const auto length = ::readlink(
        ("/proc/self/fd/" + std::to_string(descriptor)).c_str(),
        path.data(),
        path.size()
    );
    return length > 0 && std::string_view(
                             path.data(),
                             static_cast<std::size_t>(length)
                         )
                             .ends_with("/.authority.compact");
}

void checkpointPause(int phase)
{
    if (checkpointPausePhase.load() != phase)
        return;
    const char signal = static_cast<char>('0' + phase);
    if (::write(checkpointSignal, &signal, 1) != 1)
        ::_exit(91);
    for (;;)
        ::pause();
}
} // namespace

// Only arena_lobby_state_tests links --wrap=fdatasync. The journal
// still writes real bytes; this injection removes exactly one
// durability acknowledgement.
extern "C" int __real_fdatasync(int descriptor);
extern "C" int __wrap_fdatasync(int descriptor)
{
    if (checkpointDescriptor(descriptor))
    {
        if (failNextCheckpointSync.exchange(false))
        {
            errno = EIO;
            return -1;
        }
        const auto result = observeCompletedSync(
            __real_fdatasync(descriptor)
        );
        if (result == 0)
            checkpointPause(1);
        return result;
    }
    if (failNextWalSync.load() || holdNextWalSync.load() ||
        observeWalWriter.load())
    {
        std::array<char, 4096> path{};
        const auto link = "/proc/self/fd/" +
                          std::to_string(descriptor);
        const auto length = ::readlink(
            link.c_str(),
            path.data(),
            path.size()
        );
        if (length > 0 && std::string_view(
                              path.data(),
                              static_cast<std::size_t>(length)
                          )
                              .ends_with("/authority.wal"))
        {
            if (observeWalWriter.load() || holdNextWalSync.load())
                walWriterThread.store(currentThread());
            if (holdNextWalSync.exchange(false))
            {
                walSyncHeld = true;
                while (!releaseWalSync.load())
                    std::this_thread::sleep_for(
                        std::chrono::milliseconds(1)
                    );
            }
            if (failNextWalSync.exchange(false))
            {
                ++injectedSyncFailures;
                errno = EIO;
                return -1;
            }
        }
    }
    return observeCompletedSync(__real_fdatasync(descriptor));
}

extern "C" int __real_fsync(int descriptor);
extern "C" int __wrap_fsync(int descriptor)
{
    struct stat info
    {
    };
    if (failNextDirectorySync.load() &&
        ::fstat(descriptor, &info) == 0 && S_ISDIR(info.st_mode) &&
        failNextDirectorySync.exchange(false))
    {
        errno = EIO;
        return -1;
    }
    return observeCompletedSync(__real_fsync(descriptor), true);
}

extern "C" int __real_renameat(int, const char*, int, const char*);
extern "C" int
__wrap_renameat(int a, const char* b, int c, const char* d)
{
    const auto result = __real_renameat(a, b, c, d);
    if (result == 0 && std::string_view(b) == ".authority.compact" &&
        std::string_view(d) == "authority.wal")
        checkpointPause(2);
    return result;
}

// The selected commit call has already constructed all retained
// inputs. Only a real deque node/map allocation fits this range on
// this target; smaller validation set nodes cannot consume the
// one-shot fault.
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t size)
{
    if (size >= 256 && size <= 8192 && failQueueAllocation.load() &&
        currentThread() == queueAllocationThread.load() &&
        failQueueAllocation.exchange(false))
    {
        queueAllocationBytes = size;
        ++queueAllocationFailures;
        std::array<char, 128> output{};
        constexpr std::string_view
            prefix = "[TEST-FAULT] journal queue allocation bytes=";
        auto* next = std::copy(
            prefix.begin(),
            prefix.end(),
            output.data()
        );
        next = std::to_chars(
                   next,
                   output.data() + output.size(),
                   size
        )
                   .ptr;
        constexpr std::string_view middle = " tid=";
        next = std::copy(middle.begin(), middle.end(), next);
        next = std::to_chars(
                   next,
                   output.data() + output.size(),
                   currentThread()
        )
                   .ptr;
        *next++ = '\n';
        const auto ignored = ::write(
            STDERR_FILENO,
            output.data(),
            next - output.data()
        );
        (void)ignored;
        throw std::bad_alloc();
    }
    return __real__Znwm(size);
}

// libstdc++ allocator deallocation can use either global delete form.
// Matching a real string allocation avoids observing unrelated test
// frees.
extern "C" void __real__ZdlPv(void*) noexcept;
extern "C" void __real__ZdlPvm(void*, std::size_t) noexcept;
extern "C" void __wrap__ZdlPv(void* pointer) noexcept
{
    auto* observed = beginObservedDelete(pointer);
    __real__ZdlPv(pointer);
    if (observed)
        observed->returned.store(true, std::memory_order_release);
}
extern "C" void
__wrap__ZdlPvm(void* pointer, std::size_t size) noexcept
{
    auto* observed = beginObservedDelete(pointer);
    __real__ZdlPvm(pointer, size);
    if (observed)
        observed->returned.store(true, std::memory_order_release);
}

namespace arena::persistence
{
namespace
{
using namespace std::chrono_literals;
using Store = AtomicJournal;

struct Directory
{
    Directory()
    {
        std::array<char, 64> path{};
        const std::string
            pattern = "/tmp/arena-authority-test-XXXXXX";
        std::copy(pattern.begin(), pattern.end(), path.begin());
        if (!::mkdtemp(path.data()))
            throw std::runtime_error(
                "temporary journal directory failed"
            );
        root = path.data();
    }
    ~Directory()
    {
        std::error_code ignored;
        std::filesystem::remove_all(root, ignored);
    }
    std::filesystem::path root;
};

std::size_t descriptors()
{
    return static_cast<std::size_t>(std::distance(
        std::filesystem::directory_iterator("/proc/self/fd"),
        std::filesystem::directory_iterator{}
    ));
}

template <class Predicate>
bool until(Predicate predicate, std::chrono::milliseconds budget = 3s)
{
    const auto end = std::chrono::steady_clock::now() + budget;
    while (std::chrono::steady_clock::now() < end)
    {
        if (predicate())
            return true;
        std::this_thread::sleep_for(1ms);
    }
    return predicate();
}

bool readByte(int descriptor, char& value)
{
    const auto deadline = std::chrono::steady_clock::now() + 3s;
    while (std::chrono::steady_clock::now() < deadline)
    {
        pollfd descriptorState{descriptor, POLLIN, 0};
        const auto ready = ::poll(&descriptorState, 1, 100);
        if (ready < 0 && errno == EINTR)
            continue;
        if (ready < 0)
            return false;
        if (ready && (descriptorState.revents & (POLLIN | POLLHUP)))
            return ::read(descriptor, &value, 1) == 1;
    }
    return false;
}

bool reapChild(pid_t child, int& status)
{
    const auto deadline = std::chrono::steady_clock::now() + 5s;
    while (std::chrono::steady_clock::now() < deadline)
    {
        const auto waited = ::waitpid(child, &status, WNOHANG);
        if (waited == child)
            return true;
        if (waited < 0 && errno != EINTR)
            return false;
        std::this_thread::sleep_for(1ms);
    }
    ::kill(child, SIGKILL);
    while (::waitpid(child, &status, 0) < 0 && errno == EINTR)
    {
    }
    return false;
}

struct Harness
{
    explicit Harness(Store::Config config)
        : store(std::make_unique<Store>(
              io.get_executor(), std::move(config)
          ))
        , runner([this] { io.run(); })
    {
    }
    ~Harness()
    {
        store->stop();
        until([&] { return store->stats().closed; });
        io.stop();
        if (runner.joinable())
            runner.join();
        store.reset();
    }
    Store::Result commit(
        std::uint64_t revision, std::vector<Store::Mutation> mutations
    )
    {
        auto result = std::make_shared<std::promise<Store::Result>>();
        auto future = result->get_future();
        if (!store->commit(
                revision,
                std::move(mutations),
                [result](auto value) { result->set_value(value); }
            ))
            throw std::runtime_error("journal test admission rejected"
            );
        if (future.wait_for(3s) != std::future_status::ready)
            throw std::runtime_error(
                "journal owner completion timed out"
            );
        return future.get();
    }
    boost::asio::io_context io;
    std::unique_ptr<Store> store;
    std::thread runner;
};

struct HeldWalSync
{
    HeldWalSync()
    {
        releaseWalSync = false;
        walSyncHeld = false;
        holdNextWalSync = true;
    }
    ~HeldWalSync()
    {
        releaseWalSync = true;
        holdNextWalSync = false;
    }
};

struct WalFrameHeader
{
    std::uint32_t payloadBytes, mutations;
    std::uint64_t revision;
};

// Synthetic test journals only: inspect structural headers and seek
// over every key/value. Reopening separately checks complete
// recovery.
std::vector<WalFrameHeader>
walFrameHeaders(const std::filesystem::path& path)
{
    std::ifstream file(path, std::ios::binary);
    std::array<char, 24> header{};
    file.read(header.data(), 16);
    if (!file || std::string_view(header.data(), 8) != "ARLOBBY1")
        throw std::runtime_error("unexpected test WAL header");
    const auto number = [](const char* data)
    {
        std::uint32_t result = 0;
        for (std::size_t index = 0; index < 4; ++index)
            result = (result << 8) |
                     static_cast<unsigned char>(data[index]);
        return result;
    };
    std::vector<WalFrameHeader> result;
    while (file.peek() != std::char_traits<char>::eof())
    {
        file.read(header.data(), header.size());
        if (!file || std::string_view(header.data(), 4) != "KVTX")
            throw std::runtime_error("invalid test WAL frame");
        WalFrameHeader frame{
            number(header.data() + 4),
            0,
            (std::uint64_t(number(header.data() + 8)) << 32) |
                number(header.data() + 12)};
        file.read(header.data(), 4);
        frame.mutations = number(header.data());
        std::size_t consumed = 4;
        if (!frame.mutations || frame.mutations > 65536)
            throw std::runtime_error("invalid test mutation count");
        for (std::uint32_t index = 0; index < frame.mutations;
             ++index)
        {
            file.read(header.data(), 9);
            const auto key = number(header.data() + 1);
            const auto value = number(header.data() + 5);
            consumed += 9 + key + value;
            file.seekg(
                static_cast<std::streamoff>(key) + value,
                std::ios::cur
            );
        }
        if (!file || consumed != frame.payloadBytes)
            throw std::runtime_error("short test WAL payload");
        result.push_back(frame);
    }
    return result;
}

#ifdef ARENA_ENABLE_JOURNAL_LZ4
TEST(
    AtomicJournalTest,
    CompressedAndLegacyAppendsRecoverWithoutWriterOptIn
)
{
    Directory directory;
    Store::Config config{directory.root};
    const auto wal = directory.root / "authority.wal";
    const auto markerAt = [&](std::uintmax_t offset)
    {
        std::ifstream file(wal, std::ios::binary);
        file.seekg(static_cast<std::streamoff>(offset));
        std::string magic(4, '\0');
        file.read(magic.data(), magic.size());
        return magic;
    };
    const auto prefix = std::string(4096, 'p');
    const auto suffix = std::string(4096, 's');
    const auto before = prefix + std::string(24000, 'a') + suffix;
    const auto after = prefix + std::string(24000, 'b') + suffix;
    const auto extra = std::string(24 * 1024, 'c');
    {
        Harness legacy(config);
        ASSERT_TRUE(legacy.commit(0, {{"room", before}}));
        EXPECT_EQ(markerAt(16), "KVTX");
    }
    const auto originalEnd = std::filesystem::file_size(wal);
    config.compressAppendRecords = true;
    config.splicePutKeys = {"room"};
    {
        Harness writer(config);
        ASSERT_TRUE(writer.commit(1, {{"room", after}}));
        const auto spliceEnd = std::filesystem::file_size(wal);
        EXPECT_EQ(markerAt(originalEnd), "KVLC");
        EXPECT_LT(spliceEnd - originalEnd, 1024U);
        ASSERT_TRUE(writer.commit(2, {{"other", extra}}));
        const auto plainEnd = std::filesystem::file_size(wal);
        EXPECT_EQ(markerAt(spliceEnd), "KVLC");
        EXPECT_LT(plainEnd - spliceEnd, 1024U);
        ASSERT_TRUE(writer.commit(3, {{"tiny", "plain"}}));
        EXPECT_EQ(markerAt(plainEnd), "KVTX");
    }
    config.compressAppendRecords = false;
    {
        Harness recovered(config);
        ASSERT_EQ(recovered.store->snapshot()->revision, 4);
        EXPECT_EQ(
            recovered.store->snapshot()->values.at("room"),
            after
        );
        EXPECT_EQ(
            recovered.store->snapshot()->values.at("other"),
            extra
        );
        EXPECT_EQ(
            recovered.store->snapshot()->values.at("tiny"),
            "plain"
        );
        const auto previousEnd = std::filesystem::file_size(wal);
        ASSERT_TRUE(recovered.commit(4, {{"new", extra}}));
        EXPECT_EQ(markerAt(previousEnd), "KVTX");
    }
    Harness reopened(config);
    EXPECT_EQ(reopened.store->snapshot()->revision, 5);
    EXPECT_EQ(reopened.store->snapshot()->values.at("new"), extra);
}

TEST(AtomicJournalTest, CompressedAppendFollowsCanonicalCheckpoint)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 96 * 1024;
    config.maxRecordBytes = 48 * 1024;
    const auto value = std::string(32 * 1024, 'c');
    {
        Harness legacy(config);
        ASSERT_TRUE(
            legacy.commit(0, {{"room", std::string(32 * 1024, 'a')}})
        );
        ASSERT_TRUE(
            legacy.commit(1, {{"room", std::string(32 * 1024, 'b')}})
        );
    }
    config.compressAppendRecords = true;
    {
        Harness writer(config);
        ASSERT_TRUE(writer.commit(2, {{"room", value}}));
        EXPECT_EQ(writer.store->stats().compactions, 1);
        EXPECT_LT(writer.store->stats().fileBytes, 34 * 1024U);
    }
    std::ifstream file(
        directory.root / "authority.wal",
        std::ios::binary
    );
    const std::string bytes(std::istreambuf_iterator<char>(file), {});
    ASSERT_TRUE(bytes.starts_with("ARLOBBY2"));
    ASSERT_EQ(bytes.substr(28, 4), "KVTX");
    ASSERT_NE(bytes.find("KVLC", 52), std::string::npos);
    config.compressAppendRecords = false;
    Harness recovered(config);
    EXPECT_EQ(recovered.store->snapshot()->revision, 3);
    EXPECT_EQ(recovered.store->snapshot()->values.at("room"), value);
}
#endif

TEST(
    AtomicJournalTest,
    SpliceUsesDurablePredecessorAndReadsWithoutWriterOptIn
)
{
    Directory directory;
    Store::Config config{directory.root};
    const auto path = directory.root / "authority.wal";
    const auto original = std::string(4096, 'x') + "old" +
                          std::string(1024, 'y');
    const auto updated = std::string(4096, 'x') + "replacement" +
                         std::string(1024, 'y');
    {
        Harness legacy(config);
        ASSERT_TRUE(legacy.commit(
            0,
            {{"meta", original}, {"other", "before"}}
        ));
    }
    const auto firstSize = std::filesystem::file_size(path);
    {
        config.splicePutKeys = {"meta"};
        Harness writer(config);
        const auto before = writer.store->snapshot();
        const std::vector<Store::Mutation> changes{
            {"meta", updated},
            {"other", "after"}};
        ASSERT_TRUE(writer.commit(1, changes));
        EXPECT_TRUE(writer.store->snapshot()
                        ->verifiesTransition(*before, changes));
        std::ifstream wal(path, std::ios::binary);
        wal.seekg(static_cast<std::streamoff>(firstSize));
        std::array<char, 4> tag{};
        wal.read(tag.data(), tag.size());
        ASSERT_TRUE(wal);
        EXPECT_EQ(std::string_view(tag.data(), tag.size()), "KVSP");
        EXPECT_LT(std::filesystem::file_size(path) - firstSize, 128);
        ASSERT_TRUE(writer.commit(2, {{"meta", original}}));
    }
    {
        config.splicePutKeys = {};
        Harness reader(config);
        ASSERT_EQ(reader.store->snapshot()->revision, 3);
        EXPECT_EQ(
            reader.store->snapshot()->values.at("meta"),
            original
        );
        EXPECT_EQ(
            reader.store->snapshot()->values.at("other"),
            "after"
        );
        ASSERT_TRUE(reader.commit(3, {{"meta", std::nullopt}}));
    }
    Harness restored(config);
    EXPECT_EQ(restored.store->snapshot()->revision, 4);
    EXPECT_FALSE(restored.store->snapshot()->values.contains("meta"));
}

TEST(
    AtomicJournalTest,
    DetachedIndexesShareOnlyUnchangedImmutableEntries
)
{
    Directory directory;
    Store::Config configuration{directory.root};
    {
        Harness owner(configuration);
        ASSERT_TRUE(owner.commit(
            0,
            {{"m", "before"}, {"z", "stable"}, {"a", "old"}}
        ));
        auto previous = owner.store->snapshot();
        ASSERT_TRUE(owner.commit(
            1,
            {{"m", "after"}, {"a", std::nullopt}, {"b", "new"}}
        ));
        const auto next = owner.store->snapshot();
        ASSERT_EQ(next->values.size(), 3u);
        EXPECT_EQ(next->values.begin()->first, "b");
        ASSERT_NE(next->values.lower_bound("c"), next->values.end());
        EXPECT_EQ(next->values.lower_bound("c")->first, "m");
        EXPECT_EQ(&next->values.at("z"), &previous->values.at("z"));
        EXPECT_NE(&next->values.at("m"), &previous->values.at("m"));
        EXPECT_EQ(previous->values.at("m"), "before");
        EXPECT_EQ(next->values.at("m"), "after");
        EXPECT_TRUE(previous->values.contains("a"));
        EXPECT_FALSE(next->values.contains("a"));
        EXPECT_TRUE(next->verifiesTransition(
            *previous,
            std::vector<Store::Mutation>{
                {"a", std::nullopt},
                {"b", "new"},
                {"m", "after"}}
        ));
    }
    Harness reopened(configuration);
    const auto restored = reopened.store->snapshot();
    EXPECT_EQ(restored->revision, 2u);
    EXPECT_EQ(
        restored->values,
        Store::Values({{"b", "new"}, {"m", "after"}, {"z", "stable"}})
    );
}

TEST(
    AtomicJournalTest,
    RoomNamespaceSplicesRecoverAnUnchangedLogicalBatch
)
{
    Directory directory;
    Store::Config config{directory.root};
    const auto wal = directory.root / "authority.wal";
    const std::string oldRoom(1024, 'r');
    const std::string oldMeta(1024, 'm');
    const std::string newRoom = std::string(8, 'n') + oldRoom;
    const std::string newMeta = oldMeta + "new-meta";
    const std::vector<Store::Mutation> initial{
        {"meta", oldMeta},
        {"other", oldRoom},
        {"room/1", oldRoom},
        {"room/2", oldRoom},
        {"room/3", oldRoom}};
    const std::vector<Store::Mutation> updated{
        {"meta", newMeta},
        {"other", newRoom},
        {"room/1", newRoom},
        {"room/2", newRoom},
        {"room/3", newRoom}};
    std::uintmax_t firstFrame;
    {
        Harness legacy(config);
        ASSERT_TRUE(legacy.commit(0, initial));
        firstFrame = std::filesystem::file_size(wal);
    }
    {
        config.splicePutPrefix = "room/";
        config.splicePutKeys = {"meta"};
        Harness writer(config);
        const auto before = writer.store->snapshot();
        ASSERT_TRUE(writer.commit(1, updated));
        EXPECT_TRUE(writer.store->snapshot()
                        ->verifiesTransition(*before, updated));
    }

    std::ifstream stream(wal, std::ios::binary);
    ASSERT_TRUE(stream.seekg(static_cast<std::streamoff>(firstFrame))
    );
    std::array<char, 4> magic{};
    ASSERT_TRUE(stream.read(magic.data(), magic.size()));
    EXPECT_EQ(std::string_view(magic.data(), magic.size()), "KVMS");
    EXPECT_LT(std::filesystem::file_size(wal) - firstFrame, 1300u);
    stream.close();

    config.splicePutPrefix.clear();
    config.splicePutKeys = {};
    Harness restored(config);
    const auto value = restored.store->snapshot();
    EXPECT_EQ(value->revision, 2);
    ASSERT_EQ(value->values.size(), updated.size());
    for (const auto& operation : updated)
        EXPECT_EQ(value->values.at(operation.key), *operation.value);
    ASSERT_TRUE(restored.commit(2, {{"after-restart", "match"}}));
    EXPECT_EQ(restored.store->snapshot()->revision, 3);
}

TEST(AtomicJournalTest, TwoSplicesShareOneBoundedDurableFrame)
{
    Directory directory;
    Store::Config config{directory.root};
    const auto wal = directory.root / "authority.wal";
    const std::string core(768, 'a');
    const std::string meta(768, 'b');
    const auto nextCore = core + std::string(128, 'c');
    const auto nextMeta = meta + std::string(128, 'd');
    std::uintmax_t seedSize = 0;
    {
        Harness legacy(config);
        ASSERT_TRUE(legacy.commit(0, {{"core", core}, {"meta", meta}})
        );
        seedSize = std::filesystem::file_size(wal);
    }
    {
        config.splicePutKeys = {"core", "meta"};
        Harness writer(config);
        const auto before = writer.store->snapshot();
        const std::vector<Store::Mutation> changes{
            {"core", nextCore},
            {"meta", nextMeta}};
        ASSERT_TRUE(writer.commit(1, changes));
        EXPECT_TRUE(writer.store->snapshot()
                        ->verifiesTransition(*before, changes));
    }
    std::ifstream walInput(wal, std::ios::binary);
    const std::string bytes(
        std::istreambuf_iterator<char>(walInput),
        {}
    );
    ASSERT_GT(bytes.size(), seedSize + 24);
    EXPECT_EQ(bytes.substr(seedSize, 4), "KVDS");
    EXPECT_LT(bytes.size() - seedSize, 350u);
    walInput.close();

    config.splicePutKeys = {};
    {
        Harness reader(config);
        const auto committed = reader.store->snapshot();
        EXPECT_EQ(committed->revision, 2);
        EXPECT_EQ(committed->values.at("core"), nextCore);
        EXPECT_EQ(committed->values.at("meta"), nextMeta);
    }

    // The initial frame and compact append fit; their expanded
    // logical second frame exceeds this limit.
    auto limited = config;
    limited.maxRecordBytes = 1700;
    boost::asio::io_context io;
    EXPECT_THROW(
        Store(io.get_executor(), limited),
        std::runtime_error
    );

    // A torn dual-splice header must discard the whole revision.
    std::filesystem::resize_file(wal, seedSize + 3);
    Harness restored(config);
    const auto predecessor = restored.store->snapshot();
    EXPECT_EQ(predecessor->revision, 1);
    EXPECT_EQ(predecessor->values.at("core"), core);
    EXPECT_EQ(predecessor->values.at("meta"), meta);
    EXPECT_EQ(std::filesystem::file_size(wal), seedSize);
}

TEST(
    AtomicJournalTest, SpliceDoesNotBypassRecoveredLogicalRecordLimit
)
{
    Directory directory;
    Store::Config config{directory.root};
    const auto initial = std::string(509, 'a');
    config.splicePutKeys = {"meta"};
    {
        Harness writer(config);
        ASSERT_TRUE(writer.commit(0, {{"meta", initial}}));
        ASSERT_TRUE(writer.commit(
            1,
            {{"meta", initial + std::string(200, 'b')}}
        ));
    }
    // The seed's 526-byte payload fits 600; the compact splice fits
    // too, but the resulting complete Put has a 726-byte payload.
    config.maxRecordBytes = 600;
    boost::asio::io_context io;
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::runtime_error
    );
}

TEST(
    AtomicJournalTest,
    SpliceAfterCheckpointRejectsCorruptionAndTruncatesPartialTail
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.splicePutKeys = {"meta"};
    config.maxBytes = 2048;
    config.maxRecordBytes = 1400;
    const auto wal = directory.root / "authority.wal";
    std::string value(900, 'a');
    {
        Harness owner(config);
        ASSERT_TRUE(owner.commit(0, {{"meta", value}}));
        for (std::uint64_t revision = 1; revision <= 4; ++revision)
        {
            value[300] = static_cast<char>('a' + revision);
            ASSERT_TRUE(owner.commit(revision, {{"meta", value}}));
        }
        ASSERT_EQ(owner.store->stats().compactions, 1);
    }
    const auto read = [&]
    {
        std::ifstream input(wal, std::ios::binary);
        return std::string(std::istreambuf_iterator<char>(input), {});
    };
    const auto replace = [&](const std::string& data)
    {
        std::ofstream output(wal, std::ios::binary | std::ios::trunc);
        output.write(
            data.data(),
            static_cast<std::streamsize>(data.size())
        );
        return static_cast<bool>(output);
    };
    const auto original = read();
    ASSERT_TRUE(original.starts_with("ARLOBBY2"));
    ASSERT_EQ(original.substr(28, 4), "KVTX");
    const auto append = original.find("KVSP", 28);
    ASSERT_NE(append, std::string::npos);
    {
        Harness reopened(config);
        ASSERT_EQ(reopened.store->snapshot()->revision, 5);
        EXPECT_EQ(
            reopened.store->snapshot()->values.at("meta"),
            value
        );
    }

    auto corrupt = original;
    corrupt.back() ^= 1;
    ASSERT_TRUE(replace(corrupt));
    boost::asio::io_context io;
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::runtime_error
    );
    EXPECT_EQ(read(), corrupt);

    ASSERT_TRUE(replace(original));
    std::filesystem::resize_file(wal, original.size() - 1);
    Harness truncated(config);
    value[300] = 'd';
    EXPECT_EQ(truncated.store->snapshot()->revision, 4);
    EXPECT_EQ(truncated.store->snapshot()->values.at("meta"), value);
    EXPECT_EQ(std::filesystem::file_size(wal), append);
}

TEST(
    AtomicJournalTest, UnchangedPutFilteringIsOptInAndReducesWalBytes
)
{
    std::array<std::uintmax_t, 2> sizes{};
    std::array<std::vector<WalFrameHeader>, 2> headers;
    for (std::size_t enabled = 0; enabled < 2; ++enabled)
    {
        Directory directory;
        Store::Config config{directory.root};
        if (enabled)
            config.unchangedPutKeys = {
                "authority/core",
                "authority/meta"};
        const std::vector<Store::Mutation> initial{
            {"authority/core", std::string(4096, 'c')},
            {"authority/meta", std::string(8192, 'm')},
            {"outside", "old"}};
        auto changed = initial;
        changed.back().value = "new";
        {
            Harness owner(config);
            ASSERT_TRUE(owner.commit(0, initial));
            const auto before = owner.store->snapshot();
            ASSERT_TRUE(owner.commit(1, changed));
            const auto after = owner.store->snapshot();
            EXPECT_TRUE(after->verifiesTransition(*before, changed));
            EXPECT_EQ(after->revision, 2);
            EXPECT_EQ(owner.store->stats().committed, 2);
            headers[enabled] = walFrameHeaders(
                directory.root / "authority.wal"
            );
            sizes[enabled] = std::filesystem::file_size(
                directory.root / "authority.wal"
            );
            EXPECT_EQ(owner.store->stats().fileBytes, sizes[enabled]);
        }
        Harness recovered(config);
        EXPECT_EQ(recovered.store->snapshot()->revision, 2);
        for (const auto& mutation : changed)
            EXPECT_EQ(
                recovered.store->snapshot()->values.at(mutation.key),
                *mutation.value
            );
    }
    ASSERT_EQ(headers[0].size(), 2);
    ASSERT_EQ(headers[1].size(), 2);
    EXPECT_EQ(headers[0][0].payloadBytes, headers[1][0].payloadBytes);
    EXPECT_EQ(headers[0][1].mutations, 3);
    EXPECT_EQ(headers[1][1].mutations, 1);
    EXPECT_EQ(headers[0][1].revision, 2);
    EXPECT_EQ(headers[1][1].revision, 2);
    EXPECT_EQ(sizes[0] - sizes[1], 2 * (9 + 14) + 4096 + 8192);
}

TEST(AtomicJournalTest, UnchangedPutAnchorRetainsCoreAndWaitsForSync)
{
    Directory directory;
    Store::Config config{directory.root};
    config.unchangedPutKeys = {"authority/core", "authority/meta"};
    Harness owner(config);
    const std::vector<Store::Mutation> initial{
        {"authority/core", "stable"},
        {"authority/meta", std::string(2048, 'm')}};
    ASSERT_TRUE(owner.commit(0, initial));
    const auto before = owner.store->snapshot();
    const auto bytesBefore = owner.store->stats().fileBytes;
    auto result = std::make_shared<std::promise<Store::Result>>();
    auto delivered = result->get_future();
    HeldWalSync held;
    // Input order must not select the much larger metadata anchor.
    ASSERT_TRUE(owner.store->commit(
        1,
        {initial[1], initial[0]},
        [result](auto value) { result->set_value(value); }
    ));
    ASSERT_TRUE(until([] { return walSyncHeld.load(); }));
    EXPECT_EQ(owner.store->snapshot(), before);
    EXPECT_EQ(delivered.wait_for(0ms), std::future_status::timeout);
    releaseWalSync = true;
    ASSERT_EQ(delivered.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(delivered.get());
    const auto after = owner.store->snapshot();
    EXPECT_EQ(after->revision, 2);
    EXPECT_TRUE(after->verifiesTransition(*before, initial));
    const auto headers = walFrameHeaders(
        directory.root / "authority.wal"
    );
    ASSERT_EQ(headers.size(), 2);
    EXPECT_EQ(headers.back().mutations, 1);
    EXPECT_EQ(headers.back().payloadBytes, 4 + 9 + 14 + 6);
    EXPECT_EQ(
        owner.store->stats().fileBytes - bytesBefore,
        24 + headers.back().payloadBytes
    );
    // Even an unchanged one-key anchor still needs a real sync ACK.
    failNextWalSync = true;
    const auto failed = owner.commit(2, {initial[0]});
    ASSERT_FALSE(failed);
    EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
    EXPECT_EQ(owner.store->snapshot(), after);
    EXPECT_TRUE(owner.store->stats().poisoned);
}

TEST(AtomicJournalTest, UnchangedPutQueuedRevertUsesSerialPredecessor)
{
    Directory directory;
    Store::Config config{directory.root};
    config.unchangedPutKeys = {"authority/core", "authority/meta"};
    std::vector<std::uint64_t> delivered;
    {
        boost::asio::io_context io;
        Store store(io.get_executor(), config);
        const auto completion = [&](Store::Result result)
        {
            ASSERT_TRUE(result);
            delivered.push_back(*result);
        };
        ASSERT_TRUE(store.commit(
            0,
            {{"authority/core", "original"},
             {"authority/meta", "stable"},
             {"outside", "initial"}},
            completion
        ));
        ASSERT_TRUE(until([&] { return store.stats().committed == 1; }
        ));
        {
            HeldWalSync held;
            ASSERT_TRUE(store.commit(
                1,
                {{"authority/core", "changed"},
                 {"authority/meta", "stable"},
                 {"outside", "changed"}},
                completion
            ));
            ASSERT_TRUE(until([] { return walSyncHeld.load(); }));
            ASSERT_EQ(
                store.snapshot()->values.at("authority/core"),
                "original"
            );
            ASSERT_TRUE(store.commit(
                2,
                {{"authority/core", "original"},
                 {"authority/meta", "stable"},
                 {"outside", "reverted"}},
                completion
            ));
        }
        ASSERT_TRUE(until([&] { return store.stats().committed == 3; }
        ));
        EXPECT_TRUE(delivered.empty());
        EXPECT_EQ(store.stats().pending, 3);
        EXPECT_EQ(
            store.snapshot()->values.at("authority/core"),
            "original"
        );
        const auto headers = walFrameHeaders(
            directory.root / "authority.wal"
        );
        ASSERT_EQ(headers.size(), 3);
        EXPECT_EQ(headers[1].mutations, 2);
        EXPECT_EQ(headers[2].mutations, 2);
        EXPECT_EQ(headers[2].revision, 3);
        store.stop();
        ASSERT_TRUE(until([&] { return store.stats().writerStopped; })
        );
        io.run();
        EXPECT_TRUE(store.stats().closed);
        EXPECT_EQ(store.stats().pendingBytes, 0);
    }
    EXPECT_EQ(delivered, (std::vector<std::uint64_t>{1, 2, 3}));
    Harness recovered(config);
    const auto state = recovered.store->snapshot();
    EXPECT_EQ(state->revision, 3);
    EXPECT_EQ(
        state->values,
        Store::Values(
            {{"authority/core", "original"},
             {"authority/meta", "stable"},
             {"outside", "reverted"}}
        )
    );
}

TEST(AtomicJournalTest, UnchangedPutPreservesOriginalAdmissionBounds)
{
    Directory directory;
    Store::Config config{directory.root};
    config.unchangedPutKeys = {"authority/core", "authority/meta"};
    const std::vector<Store::Mutation> initial{
        {"authority/core", std::string(64, 'c')},
        {"authority/meta", std::string(64, 'm')}};
    {
        Harness owner(config);
        // Keep every seed frame valid under the later 128-byte record
        // bound.
        ASSERT_TRUE(owner.commit(0, {initial[0]}));
        ASSERT_TRUE(owner.commit(1, {initial[1]}));
    }
    std::atomic<unsigned> callbacks{0};
    const auto completion = [&](auto) { ++callbacks; };
    config.maxRecordBytes = 128;
    {
        Harness owner(config);
        const auto bytes = owner.store->stats().fileBytes;
        // The retained core anchor would fit the record bound, but
        // the original two-Put payload must still be rejected.
        EXPECT_FALSE(owner.store->commit(2, initial, completion));
        EXPECT_EQ(owner.store->snapshot()->revision, 2);
        EXPECT_EQ(owner.store->stats().fileBytes, bytes);
    }
    config.maxRecordBytes = 512;
    config.maxPendingBytes = 1024;
    {
        Harness owner(config);
        auto oversized = initial;
        oversized[1].value->reserve(4096);
        EXPECT_FALSE(
            owner.store->commit(2, std::move(oversized), completion)
        );
        EXPECT_EQ(owner.store->snapshot()->revision, 2);
        EXPECT_EQ(owner.store->stats().pendingBytes, 0);
    }
    EXPECT_EQ(callbacks, 0);
}

TEST(AtomicJournalTest, UnchangedPutRetainsOriginalPendingCharge)
{
    std::array<std::size_t, 2> charges{};
    for (std::size_t enabled = 0; enabled < 2; ++enabled)
    {
        Directory directory;
        Store::Config config{directory.root};
        if (enabled)
            config.unchangedPutKeys = {
                "authority/core",
                "authority/meta"};
        boost::asio::io_context io;
        Store store(io.get_executor(), config);
        const auto completion = [](Store::Result result)
        { EXPECT_TRUE(result); };
        const std::vector<Store::Mutation> initial{
            {"authority/core", std::string(4096, 'c')},
            {"authority/meta", std::string(4096, 'm')}};
        ASSERT_TRUE(store.commit(0, initial, completion));
        ASSERT_TRUE(until([&] { return store.stats().committed == 1; }
        ));
        ASSERT_TRUE(until(
            [&]
            {
                io.restart();
                io.poll();
                return store.stats().pendingBytes == 0;
            }
        ));
        ASSERT_TRUE(store.commit(1, initial, completion));
        charges[enabled] = store.stats().pendingBytes;
        ASSERT_TRUE(until([&] { return store.stats().committed == 2; }
        ));
        EXPECT_EQ(store.stats().pendingBytes, charges[enabled]);
        EXPECT_EQ(store.stats().pending, 1);
        store.stop();
        ASSERT_TRUE(until([&] { return store.stats().writerStopped; })
        );
        io.restart();
        io.run();
        EXPECT_EQ(store.stats().pendingBytes, 0);
        EXPECT_TRUE(store.stats().closed);
    }
    EXPECT_EQ(charges[0], charges[1]);
    EXPECT_GT(charges[1], 8192);
}

TEST(
    AtomicJournalTest,
    UnchangedPutCannotBypassOriginalCheckpointCapacity
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 256;
    config.maxRecordBytes = 160;
    config.unchangedPutKeys = {"authority/core", "authority/meta"};
    Harness owner(config);
    std::vector<Store::Mutation> writes{
        {"authority/core", std::string(40, 'c')},
        {"authority/meta", std::string(40, 'm')},
        {"other", "1"}};
    ASSERT_TRUE(owner.commit(0, writes));
    const auto before = owner.store->snapshot();
    const auto bytes = owner.store->stats().fileBytes;
    writes.back().value = "2";
    const auto rejected = owner.commit(1, writes);
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Store::Error::Capacity);
    EXPECT_EQ(owner.store->snapshot(), before);
    EXPECT_EQ(owner.store->stats().compactions, 0);
    EXPECT_EQ(owner.store->stats().fileBytes, bytes);
    EXPECT_EQ(
        std::filesystem::file_size(directory.root / "authority.wal"),
        bytes
    );
    // A filtered single Put would have fit the actual append prefix.
    EXPECT_LE(bytes + 24 + 4 + 9 + 5 + 1, config.maxBytes);
}

TEST(AtomicJournalTest, UnchangedPutRetainsOriginalRolloverDecision)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 512;
    config.maxRecordBytes = 256;
    config.unchangedPutKeys = {"authority/core", "authority/meta"};
    {
        Harness owner(config);
        std::vector<Store::Mutation> writes{
            {"authority/core", std::string(60, 'c')},
            {"authority/meta", std::string(60, 'm')},
            {"other", "0"}};
        ASSERT_TRUE(owner.commit(0, writes));
        const auto originalFrame = owner.store->stats().fileBytes -
                                   16;
        for (std::uint64_t revision = 1; revision < 3; ++revision)
        {
            writes.back().value = std::to_string(revision);
            ASSERT_TRUE(owner.commit(revision, writes));
        }
        ASSERT_EQ(owner.store->stats().compactions, 0);
        const auto before = owner.store->stats().fileBytes;
        const std::size_t reducedFrame = 24 + 4 + 9 + 5 + 1;
        ASSERT_GT(before + originalFrame, config.maxBytes);
        ASSERT_LE(before + reducedFrame, config.maxBytes);
        writes.back().value = "3";
        ASSERT_TRUE(owner.commit(3, writes));
        EXPECT_EQ(owner.store->stats().compactions, 1);
        EXPECT_EQ(
            owner.store->stats().fileBytes,
            28 + originalFrame + reducedFrame
        );
        EXPECT_EQ(owner.store->snapshot()->revision, 4);
    }
    Harness recovered(config);
    EXPECT_EQ(recovered.store->snapshot()->revision, 4);
    EXPECT_EQ(recovered.store->snapshot()->values.at("other"), "3");
    EXPECT_EQ(
        recovered.store->snapshot()->values.at("authority/core"),
        std::string(60, 'c')
    );
    EXPECT_EQ(
        recovered.store->snapshot()->values.at("authority/meta"),
        std::string(60, 'm')
    );
}

TEST(
    AtomicJournalTest,
    UnchangedPutPreservesEraseAndDuplicateValidation
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.unchangedPutKeys = {"authority/core", "authority/meta"};
    {
        Harness owner(config);
        const std::vector<Store::Mutation> initial{
            {"authority/core", "stable"},
            {"authority/meta", ""},
            {"outside", "same"}};
        ASSERT_TRUE(owner.commit(0, initial));
        std::atomic<unsigned> callbacks{0};
        const auto completion = [&](auto) { ++callbacks; };
        EXPECT_FALSE(owner.store->commit(
            1,
            {{"authority/core", "stable"},
             {"authority/core", "stable"}},
            completion
        ));
        EXPECT_FALSE(owner.store->commit(
            1,
            {{"authority/meta", ""},
             {"authority/meta", std::nullopt}},
            completion
        ));
        EXPECT_FALSE(
            owner.store->commit(1, {{"", "stable"}}, completion)
        );
        EXPECT_EQ(callbacks, 0);
        ASSERT_TRUE(owner.commit(1, initial));
        ASSERT_TRUE(owner.commit(
            2,
            {{"authority/core", std::nullopt},
             {"authority/meta", std::nullopt}}
        ));
        const auto headers = walFrameHeaders(
            directory.root / "authority.wal"
        );
        ASSERT_EQ(headers.size(), 3);
        EXPECT_EQ(
            headers[1].mutations,
            1
        ); // Unconfigured same-value Put stays.
        EXPECT_EQ(headers[2].mutations, 2); // Erases always stay.
        ASSERT_TRUE(owner.commit(
            3,
            {{"authority/core", ""}, {"authority/meta", ""}}
        ));
    }
    Harness recovered(config);
    EXPECT_EQ(recovered.store->snapshot()->revision, 4);
    EXPECT_EQ(
        recovered.store->snapshot()->values.at("authority/core"),
        ""
    );
    EXPECT_EQ(
        recovered.store->snapshot()->values.at("authority/meta"),
        ""
    );
    EXPECT_EQ(
        recovered.store->snapshot()->values.at("outside"),
        "same"
    );
}

TEST(
    AtomicJournalTest,
    UnchangedPutConfigurationOwnsOnlyBoundedUniqueKeys
)
{
    Directory directory;
    boost::asio::io_context io;
    Store::Config config{directory.root};
    config.unchangedPutKeys[0] = std::string(257, 'k');
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::invalid_argument
    );
    config.unchangedPutKeys = {"same", "same"};
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::invalid_argument
    );
    config.unchangedPutKeys = {"core", ""};
    config.unchangedPutKeys[0].reserve(4096);
    EXPECT_THROW(
        Store(io.get_executor(), std::move(config)),
        std::invalid_argument
    );
}

TEST(AtomicJournalTest, WholeProofRejectsForeignChangedNamespaces)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(
        0,
        {{"authority/core", "stable"},
         {"room-directory/a", "old"},
         {"unknown/removed", "old"}}
    ));
    const auto base = owner.store->snapshot();
    ASSERT_TRUE(owner.commit(
        base->revision,
        {{"authority/core", "changed"},
         {"room-directory/a", "new"},
         {"unknown/added", "new"},
         {"unknown/removed", std::nullopt}}
    ));
    const auto current = owner.store->snapshot();
    const std::vector<Store::Mutation> room{
        {"room-directory/a", "new"}};
    EXPECT_TRUE(current->verifiesNamespaceTransition(
        *base,
        "room-directory/",
        room
    ));
    EXPECT_FALSE(current->verifiesTransition(*base, room));
    const std::vector<Store::Mutation> complete{
        {"authority/core", "changed"},
        {"room-directory/a", "new"},
        {"unknown/added", "new"},
        {"unknown/removed", std::nullopt}};
    EXPECT_TRUE(current->verifiesTransition(*base, complete));
    EXPECT_FALSE(current->verifiesTransition(*base, {}));
}

TEST(
    AtomicJournalTest, WholeProofRequiresActualIdentityAndPredecessor
)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"key", "old"}}));
    const auto base = owner.store->snapshot();
    const std::vector<Store::Mutation> expected{{"key", "new"}};
    ASSERT_TRUE(owner.commit(base->revision, expected));
    const auto current = owner.store->snapshot();
    ASSERT_TRUE(current->verifiesTransition(*base, expected));
    Store::Snapshot copied = *current;
    EXPECT_FALSE(copied.verifiesTransition(*base, expected));
    copied.values.insert_or_assign("foreign", "forged");
    EXPECT_FALSE(copied.verifiesTransition(*base, expected));
    Store::Snapshot detached{base->revision, base->values};
    EXPECT_FALSE(current->verifiesTransition(detached, expected));
    detached.revision = UINT64_MAX;
    EXPECT_FALSE(current->verifiesTransition(detached, expected));
    const std::vector<Store::Mutation> duplicate{
        {"key", "new"},
        {"key", "new"}};
    const std::vector<Store::Mutation> unsorted{
        {"key", "new"},
        {"a", std::nullopt}};
    const std::vector<Store::Mutation> emptyKey{{"", std::nullopt}};
    EXPECT_FALSE(current->verifiesTransition(*base, duplicate));
    EXPECT_FALSE(current->verifiesTransition(*base, unsorted));
    EXPECT_FALSE(current->verifiesTransition(*base, emptyKey));
}

TEST(AtomicJournalTest, WholeProofNoopStillWaitsForPhysicalSync)
{
    Directory directory;
    Harness owner({directory.root});
    const std::vector<Store::Mutation> anchor{
        {"authority/core", "stable"}};
    ASSERT_TRUE(owner.commit(0, anchor));
    auto base = owner.store->snapshot();
    const std::weak_ptr<const Store::Snapshot> weak = base;
    auto result = std::make_shared<std::promise<Store::Result>>();
    auto delivered = result->get_future();
    HeldWalSync held;
    ASSERT_TRUE(owner.store->commit(
        base->revision,
        anchor,
        [result](auto value) { result->set_value(value); }
    ));
    ASSERT_TRUE(until([] { return walSyncHeld.load(); }));
    EXPECT_EQ(owner.store->snapshot(), base);
    EXPECT_FALSE(base->verifiesTransition(*base, anchor));
    EXPECT_TRUE(base->verifiesTransition(*base, {}));
    EXPECT_EQ(delivered.wait_for(0ms), std::future_status::timeout);
    releaseWalSync = true;
    ASSERT_EQ(delivered.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(delivered.get());
    const auto current = owner.store->snapshot();
    EXPECT_EQ(current->revision, base->revision + 1);
    EXPECT_TRUE(current->verifiesTransition(*base, anchor));
    EXPECT_TRUE(current->verifiesTransition(*base, {}));
    EXPECT_FALSE(current->verifiesTransition(*current, anchor));
    base.reset();
    EXPECT_TRUE(until([&] { return weak.expired(); }));
}

TEST(
    AtomicJournalTest,
    NamespaceProofWaitsForRealSyncAndDoesNotRetainItsBase
)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(
        owner.commit(0, {{"room/a", "old"}, {"core/a", "old"}})
    );
    auto base = owner.store->snapshot();
    const std::weak_ptr<const Store::Snapshot> weak = base;
    const std::vector<Store::Mutation> expected{
        {"room/a", "new"},
        {"room/b", "added"}};
    auto result = std::make_shared<std::promise<Store::Result>>();
    auto delivered = result->get_future();
    HeldWalSync held;
    ASSERT_TRUE(owner.store->commit(
        base->revision,
        {{"core/a", "new"}, {"room/a", "new"}, {"room/b", "added"}},
        [result](auto value) { result->set_value(value); }
    ));
    ASSERT_TRUE(until([] { return walSyncHeld.load(); }));
    EXPECT_EQ(owner.store->snapshot(), base);
    EXPECT_EQ(delivered.wait_for(0ms), std::future_status::timeout);
    EXPECT_FALSE(
        base->verifiesNamespaceTransition(*base, "room/", expected)
    );
    EXPECT_TRUE(base->verifiesNamespaceTransition(*base, "room/", {})
    );
    releaseWalSync = true;
    ASSERT_EQ(delivered.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(delivered.get());
    const auto current = owner.store->snapshot();
    ASSERT_EQ(current->revision, base->revision + 1);
    EXPECT_TRUE(
        current->verifiesNamespaceTransition(*base, "room/", expected)
    );
    const Store::Snapshot detached{base->revision, base->values};
    EXPECT_FALSE(current->verifiesNamespaceTransition(
        detached,
        "room/",
        expected
    ));
    base.reset();
    EXPECT_TRUE(until([&] { return weak.expired(); }));
    EXPECT_EQ(current->values.at("room/b"), "added");
}

TEST(
    AtomicJournalTest,
    NamespaceProofRejectsCopiedTargetWithUnmentionedValueChanges
)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(
        owner.commit(0, {{"room/a", "old"}, {"room/b", "preserved"}})
    );
    const auto base = owner.store->snapshot();
    const std::vector<Store::Mutation> expected{{"room/a", "new"}};
    ASSERT_TRUE(owner.commit(base->revision, expected));
    const auto acknowledged = owner.store->snapshot();
    ASSERT_TRUE(acknowledged->verifiesNamespaceTransition(
        *base,
        "room/",
        expected
    ));
    auto detached = *acknowledged;
    detached.values.insert_or_assign("room/b", "not-acknowledged");
    EXPECT_FALSE(
        detached.verifiesNamespaceTransition(*base, "room/", expected)
    );
    EXPECT_EQ(acknowledged->values.at("room/b"), "preserved");
    EXPECT_TRUE(acknowledged->verifiesNamespaceTransition(
        *base,
        "room/",
        expected
    ));
}

TEST(
    AtomicJournalTest,
    NamespaceProofRejectsCopiedCoreOnlyTargetWithOwnedAddsOrDeletes
)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.commit(0, {{"room/existing", "preserved"}}));
    const auto base = owner.store->snapshot();
    ASSERT_TRUE(
        owner.commit(base->revision, {{"core/revision", "new"}})
    );
    const auto acknowledged = owner.store->snapshot();
    ASSERT_TRUE(
        acknowledged->verifiesNamespaceTransition(*base, "room/", {})
    );
    auto added = *acknowledged;
    added.values.emplace("room/forged", "not-acknowledged");
    EXPECT_FALSE(added.verifiesNamespaceTransition(*base, "room/", {})
    );
    auto deleted = *acknowledged;
    deleted.values.erase("room/existing");
    EXPECT_FALSE(
        deleted.verifiesNamespaceTransition(*base, "room/", {})
    );
    EXPECT_EQ(acknowledged->values.at("room/existing"), "preserved");
    EXPECT_FALSE(acknowledged->values.contains("room/forged"));
    EXPECT_TRUE(
        acknowledged->verifiesNamespaceTransition(*base, "room/", {})
    );
}

TEST(
    AtomicJournalTest,
    NamespaceProofChecksEffectiveChangesAndRejectsMalformedCandidates
)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(
        owner.commit(0, {{"room/a", "one"}, {"room/b", "two"}})
    );
    const auto base = owner.store->snapshot();
    ASSERT_TRUE(owner.commit(
        1,
        {{"core/a", "other"},
         {"room/a", "one"},
         {"room/missing", std::nullopt},
         {"roomish/a", "outside"}}
    ));
    const auto same = owner.store->snapshot();
    EXPECT_TRUE(same->verifiesNamespaceTransition(*base, "room/", {})
    );
    const std::vector<Store::Mutation> noop{
        {"room/a", "one"},
        {"room/missing", std::nullopt}};
    EXPECT_TRUE(
        same->verifiesNamespaceTransition(*base, "room/", noop)
    );
    EXPECT_FALSE(
        same->verifiesNamespaceTransition(*same, "room/", noop)
    );
    const std::vector<Store::Mutation> foreign{{"core/a", "other"}};
    const std::vector<Store::Mutation> duplicates{
        {"room/a", "one"},
        {"room/a", "one"}};
    const std::vector<Store::Mutation> unsorted{
        {"room/b", "two"},
        {"room/a", "one"}};
    EXPECT_FALSE(
        same->verifiesNamespaceTransition(*base, "room/", foreign)
    );
    EXPECT_FALSE(
        same->verifiesNamespaceTransition(*base, "room/", duplicates)
    );
    EXPECT_FALSE(
        same->verifiesNamespaceTransition(*base, "room/", unsorted)
    );
    ASSERT_TRUE(owner.commit(
        2,
        {{"room/a", "changed"},
         {"room/b", std::nullopt},
         {"room/c", "new"}}
    ));
    const auto changed = owner.store->snapshot();
    const std::vector<Store::Mutation> complete{
        {"room/a", "changed"},
        {"room/b", std::nullopt},
        {"room/c", "new"}};
    EXPECT_TRUE(
        changed->verifiesNamespaceTransition(*same, "room/", complete)
    );
    const std::vector<Store::Mutation> onlyChanged{
        {"room/a", "changed"}};
    const std::vector<Store::Mutation> missingDelete{
        {"room/a", "changed"},
        {"room/c", "new"}};
    const std::vector<Store::Mutation> missingAdd{
        {"room/a", "changed"},
        {"room/b", std::nullopt}};
    const std::vector<Store::Mutation> wrongValue{
        {"room/a", "wrong"},
        {"room/b", std::nullopt},
        {"room/c", "new"}};
    EXPECT_FALSE(changed->verifiesNamespaceTransition(
        *same,
        "room/",
        onlyChanged
    ));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(
        *same,
        "room/",
        missingDelete
    ));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(
        *same,
        "room/",
        missingAdd
    ));
    EXPECT_FALSE(changed->verifiesNamespaceTransition(
        *same,
        "room/",
        wrongValue
    ));
    EXPECT_FALSE(
        changed->verifiesNamespaceTransition(*same, "room/", {})
    );
}

TEST(
    AtomicJournalTest,
    NamespaceProofRejectsOtherStoresSkippedRevisionsAndRecovery
)
{
    Directory first, second;
    std::shared_ptr<const Store::Snapshot> oldBase;
    const std::vector<Store::Mutation> two{{"room/a", "two"}};
    {
        Harness owner({first.root}), other({second.root});
        ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}}));
        ASSERT_TRUE(other.commit(0, {{"room/a", "one"}}));
        oldBase = owner.store->snapshot();
        const auto unrelated = other.store->snapshot();
        ASSERT_TRUE(owner.commit(1, two));
        const auto middle = owner.store->snapshot();
        EXPECT_TRUE(middle->verifiesNamespaceTransition(
            *oldBase,
            "room/",
            two
        ));
        EXPECT_FALSE(middle->verifiesNamespaceTransition(
            *unrelated,
            "room/",
            two
        ));
        const std::vector<Store::Mutation> three{{"room/a", "three"}};
        ASSERT_TRUE(owner.commit(2, three));
        const auto latest = owner.store->snapshot();
        EXPECT_TRUE(latest->verifiesNamespaceTransition(
            *middle,
            "room/",
            three
        ));
        EXPECT_FALSE(latest->verifiesNamespaceTransition(
            *oldBase,
            "room/",
            three
        ));
    }
    Harness reopened({first.root});
    const auto recovered = reopened.store->snapshot();
    EXPECT_EQ(recovered->revision, 3u);
    const std::vector<Store::Mutation> three{{"room/a", "three"}};
    EXPECT_FALSE(recovered->verifiesNamespaceTransition(
        *oldBase,
        "room/",
        three
    ));
    EXPECT_FALSE(
        recovered->verifiesNamespaceTransition(*oldBase, "room/", {})
    );
    EXPECT_TRUE(recovered->verifiesNamespaceTransition(
        *recovered,
        "room/",
        {}
    ));
    const std::vector<Store::Mutation> four{{"room/a", "four"}};
    ASSERT_TRUE(reopened.commit(recovered->revision, four));
    EXPECT_TRUE(
        reopened.store->snapshot()
            ->verifiesNamespaceTransition(*recovered, "room/", four)
    );
}

TEST(
    AtomicJournalTest,
    NamespaceProofIsNotPublishedOnCapacityOrSyncFailure
)
{
    {
        Directory directory;
        Store::Config config{directory.root};
        config.maxKeys = 1;
        Harness owner(config);
        ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}}));
        const auto base = owner.store->snapshot();
        const std::vector<Store::Mutation> extra{{"room/b", "two"}};
        const auto rejected = owner.commit(base->revision, extra);
        ASSERT_FALSE(rejected);
        EXPECT_EQ(rejected.error(), Store::Error::Capacity);
        EXPECT_EQ(owner.store->snapshot(), base);
        EXPECT_FALSE(
            base->verifiesNamespaceTransition(*base, "room/", extra)
        );
        EXPECT_EQ(owner.store->stats().committed, 1u);
    }
    Directory directory;
    std::shared_ptr<const Store::Snapshot> base;
    const std::vector<Store::Mutation> uncertain{
        {"room/a", "uncertain"}};
    {
        Harness owner({directory.root});
        ASSERT_TRUE(owner.commit(0, {{"room/a", "one"}}));
        base = owner.store->snapshot();
        failNextWalSync = true;
        const auto failed = owner.commit(base->revision, uncertain);
        ASSERT_FALSE(failed);
        EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
        EXPECT_EQ(owner.store->snapshot(), base);
        EXPECT_FALSE(base->verifiesNamespaceTransition(
            *base,
            "room/",
            uncertain
        ));
        EXPECT_TRUE(owner.store->stats().poisoned);
    }
    Harness recovered({directory.root});
    EXPECT_FALSE(
        recovered.store->snapshot()
            ->verifiesNamespaceTransition(*base, "room/", uncertain)
    );
}

TEST(
    AtomicJournalTest,
    DirectorySyncLossAfterRenameQuarantinesAndRecoversCheckpoint
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 384;
    config.maxRecordBytes = 128;
    const auto baseline = descriptors();
    {
        Harness owner(config);
        for (std::uint64_t revision = 0; revision < 3; ++revision)
            ASSERT_TRUE(owner.commit(
                revision,
                {{"data", std::string(80, '0' + revision)}}
            ));
        failNextDirectorySync = true;
        const auto failed = owner.commit(
            3,
            {{"data", std::string(80, '3')}}
        );
        ASSERT_FALSE(failed);
        EXPECT_FALSE(failNextDirectorySync.load());
        EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
        EXPECT_EQ(owner.store->snapshot()->revision, 3);
        EXPECT_EQ(
            owner.store->snapshot()->values.at("data"),
            std::string(80, '2')
        );
        EXPECT_TRUE(owner.store->stats().poisoned);
        EXPECT_FALSE(owner.store->commit(
            3,
            {{"data", "rejected"}},
            [](auto) {}
        ));
        owner.store->stop();
        ASSERT_TRUE(until([&] { return owner.store->stats().closed; })
        );
        EXPECT_EQ(owner.store->stats().pending, 0);
        EXPECT_EQ(owner.store->stats().pendingBytes, 0);
    }
    {
        std::ifstream input(
            directory.root / "authority.wal",
            std::ios::binary
        );
        std::string magic(8, '\0');
        input.read(magic.data(), 8);
        EXPECT_EQ(magic, "ARLOBBY2");
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 3);
        EXPECT_EQ(
            restored.store->snapshot()->values.at("data"),
            std::string(80, '2')
        );
        ASSERT_TRUE(
            restored.commit(3, {{"data", std::string(80, '3')}})
        );
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 4);
        EXPECT_EQ(
            restored.store->snapshot()->values.at("data"),
            std::string(80, '3')
        );
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    AtomicJournalTest,
    CheckpointSyncLossLeavesAcknowledgedPrefixAndReusesStaleTemp
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 384;
    config.maxRecordBytes = 128;
    const auto baseline = descriptors();
    {
        Harness owner(config);
        for (std::uint64_t revision = 0; revision < 3; ++revision)
            ASSERT_TRUE(owner.commit(
                revision,
                {{"data", std::string(80, '0' + revision)}}
            ));
        failNextCheckpointSync = true;
        const auto failed = owner.commit(
            3,
            {{"data", std::string(80, '3')}}
        );
        ASSERT_FALSE(failed);
        EXPECT_FALSE(failNextCheckpointSync.load());
        EXPECT_EQ(failed.error(), Store::Error::OutcomeUnknown);
        EXPECT_TRUE(owner.store->stats().poisoned);
        EXPECT_EQ(owner.store->snapshot()->revision, 3);
        EXPECT_EQ(
            owner.store->snapshot()->values.at("data"),
            std::string(80, '2')
        );
    }
    EXPECT_TRUE(
        std::filesystem::exists(directory.root / ".authority.compact")
    );
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 3);
        ASSERT_TRUE(
            restored.commit(3, {{"data", std::string(80, '3')}})
        );
        EXPECT_EQ(restored.store->stats().compactions, 1);
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 4);
        EXPECT_EQ(
            restored.store->snapshot()->values.at("data"),
            std::string(80, '3')
        );
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    AtomicJournalTest,
    KillBeforeAndAfterRenameRecoversSamePrefixAndNewWriter
)
{
    for (const int phase : {1, 2})
    {
        Directory directory;
        Store::Config config{directory.root};
        config.maxBytes = 384;
        config.maxRecordBytes = 128;
        {
            Harness owner(config);
            for (std::uint64_t revision = 0; revision < 3; ++revision)
                ASSERT_TRUE(owner.commit(
                    revision,
                    {{"data", std::string(80, '0' + revision)}}
                ));
        }
        const auto baseline = descriptors();
        std::array<int, 2> channel{};
        ASSERT_EQ(::pipe(channel.data()), 0);
        const auto child = ::fork();
        ASSERT_GE(child, 0);
        if (child == 0)
        {
            ::close(channel[0]);
            checkpointSignal = channel[1];
            checkpointPausePhase = phase;
            try
            {
                Harness owner(config);
                owner.commit(3, {{"data", std::string(80, '3')}});
            }
            catch (...)
            {
                ::_exit(92);
            }
            ::_exit(93);
        }
        ::close(channel[1]);
        char observed = 0;
        const bool reached = readByte(channel[0], observed);
        ::close(channel[0]);
        const auto killed = ::kill(child, SIGKILL);
        int status = 0;
        const bool reaped = reapChild(child, status);
        ASSERT_TRUE(reached) << phase;
        EXPECT_EQ(observed, '0' + phase);
        EXPECT_EQ(killed, 0);
        ASSERT_TRUE(reaped);
        EXPECT_TRUE(WIFSIGNALED(status));
        EXPECT_EQ(WTERMSIG(status), SIGKILL);
        {
            Harness restored(config);
            EXPECT_EQ(restored.store->snapshot()->revision, 3);
            EXPECT_EQ(
                restored.store->snapshot()->values.at("data"),
                std::string(80, '2')
            );
            ASSERT_TRUE(
                restored.commit(3, {{"data", std::string(80, '3')}})
            );
        }
        {
            Harness restored(config);
            EXPECT_EQ(restored.store->snapshot()->revision, 4);
            EXPECT_EQ(
                restored.store->snapshot()->values.at("data"),
                std::string(80, '3')
            );
        }
        EXPECT_EQ(descriptors(), baseline);
    }
}

TEST(
    AtomicJournalTest,
    CompactedEmptyStateRetainsRevisionAndRejectsIncompleteCheckpoint
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 384;
    config.maxRecordBytes = 128;
    {
        Harness owner(config);
        for (std::uint64_t revision = 0; revision < 3; ++revision)
            ASSERT_TRUE(owner.commit(
                revision,
                {{"data", std::string(80, '0')}}
            ));
        ASSERT_TRUE(owner.commit(3, {{"data", std::nullopt}}));
        ASSERT_TRUE(owner.commit(4, {{"again", std::string(80, 'x')}})
        );
        EXPECT_GT(owner.store->stats().compactions, 0);
    }
    const auto journal = directory.root / "authority.wal";
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 5);
        EXPECT_FALSE(
            restored.store->snapshot()->values.contains("data")
        );
        EXPECT_EQ(
            restored.store->snapshot()->values.at("again"),
            std::string(80, 'x')
        );
        for (std::uint64_t revision = 5; revision < 12; ++revision)
            ASSERT_TRUE(restored.commit(
                revision,
                {{"again", std::string(80, 'y')}}
            ));
    }
    std::ifstream input(journal, std::ios::binary);
    const std::string bytes(
        (std::istreambuf_iterator<char>(input)),
        {}
    );
    input.close();
    ASSERT_EQ(bytes.substr(0, 8), "ARLOBBY2");
    const auto baseline = descriptors();
    // Header declares a mandatory checkpoint frame. This partial body
    // must fail closed instead of returning an empty state at the
    // base revision.
    std::filesystem::resize_file(journal, 30);
    boost::asio::io_context io;
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::runtime_error
    );
    EXPECT_EQ(std::filesystem::file_size(journal), 30);
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    AtomicJournalTest,
    RewritesCompactBoundedMultiFrameStateAndPreserveCas
)
{
    Directory directory;
    const auto baseline = descriptors();
    Store::Config config{directory.root};
    config.maxBytes = 1024;
    config.maxRecordBytes = 128;
    std::shared_ptr<const Store::Snapshot> old;
    {
        Harness owner(config);
        ASSERT_TRUE(owner.commit(0, {{"left", std::string(80, 'a')}})
        );
        ASSERT_TRUE(owner.commit(1, {{"right", std::string(80, 'b')}})
        );
        ASSERT_TRUE(
            owner.commit(2, {{"stable", std::string(80, 'c')}})
        );
        old = owner.store->snapshot();
        for (std::uint64_t revision = 3; revision < 1000; ++revision)
        {
            const auto result = owner.commit(
                revision,
                {{"left", std::to_string(revision)}}
            );
            ASSERT_TRUE(result) << revision;
            EXPECT_EQ(*result, revision + 1);
            EXPECT_LE(
                owner.store->stats().fileBytes,
                config.maxBytes
            );
        }
        EXPECT_GT(owner.store->stats().compactions, 0);
        const auto stale = owner.commit(2, {{"left", "stale"}});
        ASSERT_FALSE(stale);
        EXPECT_EQ(stale.error(), Store::Error::Conflict);
        EXPECT_EQ(old->values.at("left"), std::string(80, 'a'));
    }
    {
        Harness restored(config);
        EXPECT_EQ(restored.store->snapshot()->revision, 1000);
        EXPECT_EQ(
            restored.store->snapshot()->values.at("left"),
            "999"
        );
        EXPECT_EQ(
            restored.store->snapshot()->values.at("right"),
            std::string(80, 'b')
        );
        ASSERT_TRUE(restored.commit(1000, {{"right", std::nullopt}}));
    }
    EXPECT_EQ(descriptors(), baseline);
}

TEST(
    AtomicJournalTest,
    OptInTimingsObserveRealAppendCompactionAndOwnerDelivery
)
{
    struct SyncObservation
    {
        SyncObservation()
        {
            normalFileSyncs = 0;
            normalDirectorySyncs = 0;
            observeNormalSyncs = true;
        }
        ~SyncObservation()
        {
            observeNormalSyncs = false;
        }
    };
    const auto expectSamples =
        [](const auto& stage, std::uint64_t expected)
    {
        EXPECT_EQ(stage.count, expected);
        std::uint64_t samples = 0;
        for (const auto bucket : stage.buckets)
            samples += bucket;
        EXPECT_EQ(samples, expected);
        if (!expected)
            EXPECT_EQ(stage.maxNanos, 0);
    };
    EXPECT_FALSE(Store::Config{}.observeTimings);
    for (const bool enabled : {false, true})
    {
        Directory directory;
        Store::Config config{directory.root};
        config.maxBytes = 384;
        config.maxRecordBytes = 128;
        config.observeTimings = enabled;
        {
            Harness owner(config);
            // Arm after open/recovery sync: only commit I/O counts.
            SyncObservation observation;
            for (std::uint64_t revision = 0; revision < 8; ++revision)
                ASSERT_EQ(
                    owner.commit(
                        revision,
                        {{"key",
                          std::string(
                              80,
                              static_cast<char>('a' + revision)
                          )}}
                    ),
                    revision + 1
                );
            ASSERT_TRUE(
                until([&] { return !owner.store->stats().pending; })
            );
            const auto stats = owner.store->stats();
            EXPECT_EQ(stats.committed, 8);
            EXPECT_GT(stats.compactions, 0);
            EXPECT_EQ(
                normalFileSyncs.load(),
                stats.committed + stats.compactions
            );
            EXPECT_EQ(normalDirectorySyncs.load(), stats.compactions);
            const auto appendSamples = enabled ? 8U : 0U;
            expectSamples(stats.timing.workerQueue, appendSamples);
            expectSamples(
                stats.timing.writerPreparation,
                appendSamples
            );
            expectSamples(stats.timing.appendWrite, appendSamples);
            expectSamples(
                stats.timing.appendSync,
                enabled ? normalFileSyncs.load() -
                              normalDirectorySyncs.load()
                        : 0
            );
            expectSamples(
                stats.timing.checkpoint,
                enabled ? normalDirectorySyncs.load() : 0
            );
            expectSamples(stats.timing.ownerDelivery, appendSamples);
            EXPECT_FALSE(stats.poisoned);
            EXPECT_LE(stats.fileBytes, config.maxBytes);
        }
        Harness reopened(config);
        EXPECT_EQ(reopened.store->snapshot()->revision, 8);
        EXPECT_EQ(
            reopened.store->snapshot()->values.at("key"),
            std::string(80, 'h')
        );
        const auto timing = reopened.store->stats().timing;
        expectSamples(timing.workerQueue, 0);
        expectSamples(timing.writerPreparation, 0);
        expectSamples(timing.appendWrite, 0);
        expectSamples(timing.appendSync, 0);
        expectSamples(timing.checkpoint, 0);
        expectSamples(timing.ownerDelivery, 0);
    }
}

TEST(
    AtomicJournalTest,
    AtomicBatchesRetainSnapshotsAndReopenCompleteState
)
{
    Directory directory;
    const auto baseline = descriptors();
    std::shared_ptr<const Store::Snapshot> old;
    {
        Harness owner({directory.root});
        ASSERT_EQ(owner.store->snapshot()->revision, 0);
        const auto first = owner.commit(
            0,
            {{"session/42", "epoch-1"}, {"room/7", "42,43"}}
        );
        ASSERT_TRUE(first);
        EXPECT_EQ(*first, 1);
        old = owner.store->snapshot();
        const auto next = owner.commit(
            1,
            {{"session/42", "epoch-2"},
             {"room/7", std::nullopt},
             {"empty", ""}}
        );
        ASSERT_TRUE(next);
        EXPECT_EQ(*next, 2);
        EXPECT_EQ(old->values.at("session/42"), "epoch-1");
        EXPECT_TRUE(old->values.contains("room/7"));
        EXPECT_FALSE(owner.store->snapshot()->values.contains("room/7"
        ));
    }
    {
        Harness restored({directory.root});
        const auto state = restored.store->snapshot();
        EXPECT_EQ(state->revision, 2);
        EXPECT_EQ(state->values.at("session/42"), "epoch-2");
        EXPECT_EQ(state->values.at("empty"), "");
        EXPECT_FALSE(state->values.contains("room/7"));
    }
    EXPECT_EQ(old->values.at("session/42"), "epoch-1");
    EXPECT_EQ(descriptors(), baseline);
}

TEST(AtomicJournalTest, ConcurrentCompareAndSwapHasExactlyOneWinner)
{
    Directory directory;
    Harness owner({directory.root});
    std::array<std::future<Store::Result>, 16> results;
    std::vector<std::thread> callers;
    std::atomic<unsigned> rejected{0};
    for (unsigned index = 0; index < results.size(); ++index)
    {
        auto promise = std::make_shared<std::promise<Store::Result>>(
        );
        results[index] = promise->get_future();
        callers.emplace_back(
            [&, index, promise]
            {
                if (!owner.store->commit(
                        0,
                        {{"candidate", std::to_string(index)}},
                        [promise](auto value)
                        { promise->set_value(value); }
                    ))
                {
                    ++rejected;
                    promise->set_value(
                        std::unexpected(Store::Error::Unavailable)
                    );
                }
            }
        );
    }
    for (auto& caller : callers)
        caller.join();
    unsigned winners = 0, conflicts = 0;
    for (auto& future : results)
    {
        ASSERT_EQ(future.wait_for(3s), std::future_status::ready);
        const auto result = future.get();
        if (result)
        {
            ++winners;
            EXPECT_EQ(*result, 1);
        }
        else if (result.error() == Store::Error::Conflict)
            ++conflicts;
    }
    EXPECT_EQ(rejected, 0);
    EXPECT_EQ(winners, 1);
    EXPECT_EQ(conflicts, 15);
    EXPECT_EQ(owner.store->snapshot()->revision, 1);
    EXPECT_EQ(owner.store->snapshot()->values.size(), 1);
    EXPECT_TRUE(until([&]
                      { return owner.store->stats().pending == 0; }));
}

TEST(
    AtomicJournalTest,
    UnpumpedOwnerKeepsPendingAdmissionBoundedAndStopDrains
)
{
    Directory directory;
    boost::asio::io_context io;
    Store::Config config{directory.root};
    config.maxPending = 2;
    config.maxPendingBytes = 4096;
    config.maxRecordBytes = 128;
    Store store(io.get_executor(), config);
    std::vector<std::uint64_t> delivered;
    const auto completion = [&](Store::Result value)
    {
        ASSERT_TRUE(value);
        delivered.push_back(*value);
    };
    ASSERT_TRUE(store.commit(0, {{"a", "1"}}, completion));
    ASSERT_TRUE(store.commit(1, {{"b", "2"}}, completion));
    ASSERT_TRUE(until([&] { return store.stats().committed == 2; }));
    EXPECT_EQ(store.stats().pending, 2);
    EXPECT_TRUE(delivered.empty());
    EXPECT_FALSE(store.commit(2, {{"c", "3"}}, completion));
    EXPECT_EQ(store.stats().pending, 2);
    const auto started = std::chrono::steady_clock::now();
    store.stop();
    store.stop();
    EXPECT_LT(std::chrono::steady_clock::now() - started, 100ms);
    ASSERT_TRUE(until([&] { return store.stats().writerStopped; }));
    EXPECT_FALSE(store.stats().closed);
    io.run();
    EXPECT_EQ(delivered, (std::vector<std::uint64_t>{1, 2}));
    EXPECT_TRUE(store.stats().closed);
    EXPECT_EQ(store.stats().pendingBytes, 0);
    EXPECT_FALSE(store.commit(2, {{"c", "3"}}, completion));
}

TEST(
    AtomicJournalTest,
    InvalidCapacityAndStateLimitsNeverPartiallyWrite
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxBytes = 128;
    config.maxRecordBytes = 64;
    config.maxPendingBytes = 4096;
    Harness owner(config);
    std::atomic<unsigned> unexpected{0};
    const auto callback = [&](auto) { ++unexpected; };
    EXPECT_FALSE(owner.store->commit(0, {}, callback));
    EXPECT_FALSE(owner.store->commit(0, {{"", "x"}}, callback));
    EXPECT_FALSE(
        owner.store->commit(0, {{"x", "1"}, {"x", "2"}}, callback)
    );
    EXPECT_FALSE(owner.store->commit(
        0,
        {{"x", std::string(100, 'x')}},
        callback
    ));
    std::string retained(1, 'x');
    retained.reserve(8192);
    std::vector<Store::Mutation> reserved;
    reserved.push_back({"x", std::move(retained)});
    EXPECT_FALSE(owner.store->commit(0, std::move(reserved), callback)
    );
    EXPECT_EQ(unexpected, 0);
    ASSERT_TRUE(owner.commit(0, {{"a", "12345678"}}));
    ASSERT_TRUE(owner.commit(1, {{"b", "12345678"}}));
    const auto bytes = std::filesystem::file_size(
        directory.root / "authority.wal"
    );
    const auto full = owner.commit(2, {{"c", "12345678"}});
    ASSERT_FALSE(full);
    EXPECT_EQ(full.error(), Store::Error::Capacity);
    EXPECT_EQ(owner.store->snapshot()->revision, 2);
    EXPECT_FALSE(owner.store->snapshot()->values.contains("c"));
    EXPECT_EQ(
        std::filesystem::file_size(directory.root / "authority.wal"),
        bytes
    );
    EXPECT_FALSE(owner.store->stats().poisoned);
    Directory second;
    config = Store::Config{second.root};
    config.maxKeys = 1;
    Harness bounded(config);
    const auto rejected = bounded.commit(0, {{"a", "1"}, {"b", "2"}});
    ASSERT_FALSE(rejected);
    EXPECT_EQ(rejected.error(), Store::Error::Capacity);
    EXPECT_EQ(bounded.store->snapshot()->revision, 0);
    EXPECT_TRUE(bounded.store->snapshot()->values.empty());
    EXPECT_EQ(
        std::filesystem::file_size(second.root / "authority.wal"),
        16
    );
}

TEST(AtomicJournalTest, RecoveryTruncatesOnlyIncompleteFinalFrame)
{
    Directory directory;
    std::uintmax_t prefix;
    {
        Harness owner({directory.root});
        ASSERT_TRUE(owner.commit(0, {{"session", "valid-prefix"}}));
        prefix = std::filesystem::file_size(
            directory.root / "authority.wal"
        );
        ASSERT_TRUE(
            owner.commit(1, {{"session", "unacknowledged-tail"}})
        );
    }
    const auto journal = directory.root / "authority.wal";
    const auto complete = std::filesystem::file_size(journal);
    std::filesystem::resize_file(journal, complete - 3);
    {
        Harness owner({directory.root});
        EXPECT_EQ(owner.store->snapshot()->revision, 1);
        EXPECT_EQ(
            owner.store->snapshot()->values.at("session"),
            "valid-prefix"
        );
        EXPECT_EQ(std::filesystem::file_size(journal), prefix);
        ASSERT_TRUE(owner.commit(1, {{"session", "new-tail"}}));
    }
    {
        Harness owner({directory.root});
        EXPECT_EQ(owner.store->snapshot()->revision, 2);
        EXPECT_EQ(
            owner.store->snapshot()->values.at("session"),
            "new-tail"
        );
    }
}

TEST(
    AtomicJournalTest,
    CompleteCorruptionAndUnsupportedHeaderFailClosedWithoutFdLeaks
)
{
    Directory directory;
    {
        Harness owner({directory.root});
        ASSERT_TRUE(owner.commit(0, {{"key", "payload"}}));
    }
    const auto journal = directory.root / "authority.wal";
    std::ifstream input(journal, std::ios::binary);
    const std::string original(
        (std::istreambuf_iterator<char>(input)),
        {}
    );
    input.close();
    const auto baseline = descriptors();
    for (const auto index : {original.size() - 1, std::size_t{11}})
    {
        auto corrupt = original;
        corrupt[index] ^= 1;
        std::ofstream output(
            journal,
            std::ios::binary | std::ios::trunc
        );
        output.write(
            corrupt.data(),
            static_cast<std::streamsize>(corrupt.size())
        );
        output.close();
        boost::asio::io_context io;
        EXPECT_THROW(
            Store(io.get_executor(), {directory.root}),
            std::runtime_error
        );
        EXPECT_EQ(
            std::filesystem::file_size(journal),
            corrupt.size()
        );
        EXPECT_EQ(descriptors(), baseline);
    }
}

TEST(
    AtomicJournalTest, ExclusiveLockSymlinkAndSpecialFilesAreRejected
)
{
    Directory directory;
    {
        Harness owner({directory.root});
        boost::asio::io_context io;
        const auto baseline = descriptors();
        EXPECT_THROW(
            Store(io.get_executor(), {directory.root}),
            std::runtime_error
        );
        EXPECT_EQ(descriptors(), baseline);
    }
    Directory link;
    const auto outside = link.root / "outside";
    {
        std::ofstream file(outside);
        file << "unchanged";
    }
    std::filesystem::create_symlink(
        outside,
        link.root / "authority.wal"
    );
    {
        boost::asio::io_context io;
        EXPECT_THROW(
            Store(io.get_executor(), {link.root}),
            std::runtime_error
        );
    }
    std::ifstream external(outside);
    std::string bytes;
    external >> bytes;
    EXPECT_EQ(bytes, "unchanged");
    Directory fifo;
    ASSERT_EQ(
        ::mkfifo((fifo.root / "authority.wal").c_str(), 0600),
        0
    );
    boost::asio::io_context io;
    const auto started = std::chrono::steady_clock::now();
    EXPECT_THROW(
        Store(io.get_executor(), {fifo.root}),
        std::runtime_error
    );
    EXPECT_LT(std::chrono::steady_clock::now() - started, 1s);
}

TEST(
    AtomicJournalTest,
    SyncFailureQuarantinesWriterAndReopenResolvesUnknownOutcome
)
{
    Directory directory;
    const auto before = injectedSyncFailures.load();
    {
        Harness owner({directory.root});
        failNextWalSync = true;
        const auto result = owner.commit(
            0,
            {{"receipt", "possibly-durable"}}
        );
        ASSERT_FALSE(result);
        EXPECT_EQ(result.error(), Store::Error::OutcomeUnknown);
        EXPECT_EQ(owner.store->snapshot()->revision, 0);
        EXPECT_TRUE(owner.store->stats().poisoned);
        EXPECT_FALSE(
            owner.store->commit(0, {{"other", "x"}}, [](auto) {})
        );
        EXPECT_TRUE(until([&] { return owner.store->stats().closed; })
        );
        EXPECT_EQ(owner.store->stats().ioFailures, 1);
    }
    EXPECT_EQ(injectedSyncFailures.load(), before + 1);
    {
        // This is a real reopen in the same kernel, not a simulated
        // power-loss claim.
        Harness recovered({directory.root});
        EXPECT_EQ(recovered.store->snapshot()->revision, 1);
        EXPECT_EQ(
            recovered.store->snapshot()->values.at("receipt"),
            "possibly-durable"
        );
        EXPECT_TRUE(recovered.commit(1, {{"resolved", "yes"}}));
    }
}

TEST(
    AtomicJournalTest,
    CallbackFailureCannotUndoCommitAndClosedWaitsForDelivery
)
{
    Directory directory;
    Harness owner({directory.root});
    ASSERT_TRUE(owner.store->commit(
        0,
        {{"first", "saved"}},
        [](auto) { throw std::runtime_error("test callback"); }
    ));
    ASSERT_TRUE(until(
        [&] { return owner.store->stats().callbackFailures == 1; }
    ));
    EXPECT_EQ(owner.store->snapshot()->revision, 1);
    auto entered = std::make_shared<std::promise<void>>();
    auto enteredFuture = entered->get_future();
    auto release = std::make_shared<std::promise<void>>();
    auto released = release->get_future().share();
    ASSERT_TRUE(owner.store->commit(
        1,
        {{"second", "saved"}},
        [entered, released](auto result)
        {
            EXPECT_TRUE(result);
            entered->set_value();
            released.wait_for(3s);
        }
    ));
    ASSERT_EQ(enteredFuture.wait_for(3s), std::future_status::ready);
    owner.store->stop();
    ASSERT_TRUE(
        until([&] { return owner.store->stats().writerStopped; })
    );
    EXPECT_FALSE(owner.store->stats().closed);
    EXPECT_EQ(owner.store->stats().pending, 1);
    release->set_value();
    EXPECT_TRUE(until([&] { return owner.store->stats().closed; }));
    EXPECT_EQ(owner.store->snapshot()->revision, 2);
}

/** Runs before this test starts any parent thread. The child owns
 * every writer. */
TEST(AtomicJournalTest, AbruptWriterDeathPreservesAcknowledgedPrefix)
{
    Directory directory;
    std::array<int, 2> acknowledgements{}, commands{};
    ASSERT_EQ(::pipe2(acknowledgements.data(), O_CLOEXEC), 0);
    ASSERT_EQ(::pipe2(commands.data(), O_CLOEXEC), 0);
    const auto child = ::fork();
    ASSERT_GE(child, 0);
    if (child == 0)
    {
        ::close(acknowledgements[0]);
        ::close(commands[1]);
        try
        {
            Harness owner({directory.root});
            for (unsigned index = 0; index < 5; ++index)
            {
                if (!owner.commit(
                        index,
                        {{"key/" + std::to_string(index),
                          "acknowledged"}}
                    ))
                    ::_exit(11);
                const char ack = 'A';
                if (::write(acknowledgements[1], &ack, 1) != 1)
                    ::_exit(12);
                char proceed;
                if (::read(commands[0], &proceed, 1) != 1)
                    ::_exit(13);
            }
            if (!owner.store->commit(
                    5,
                    {{"unacknowledged", std::string(65536, 'x')}},
                    [](auto) {}
                ))
                ::_exit(14);
            const char admitted = 'P';
            ::write(acknowledgements[1], &admitted, 1);
            for (;;)
                ::pause();
        }
        catch (...)
        {
            ::_exit(15);
        }
    }
    ::close(acknowledgements[1]);
    ::close(commands[0]);
    bool passed = true;
    for (unsigned index = 0; index < 5; ++index)
    {
        char ack;
        if (!readByte(acknowledgements[0], ack) || ack != 'A')
        {
            passed = false;
            break;
        }
        const char proceed = 'C';
        if (::write(commands[1], &proceed, 1) != 1)
        {
            passed = false;
            break;
        }
    }
    char marker;
    if (passed)
        passed = readByte(acknowledgements[0], marker) &&
                 marker == 'P';
    EXPECT_EQ(::kill(child, SIGKILL), 0);
    int status{};
    EXPECT_TRUE(reapChild(child, status));
    ::close(acknowledgements[0]);
    ::close(commands[1]);
    ASSERT_TRUE(passed);
    ASSERT_TRUE(WIFSIGNALED(status));
    EXPECT_EQ(WTERMSIG(status), SIGKILL);
    Harness restored({directory.root});
    const auto state = restored.store->snapshot();
    EXPECT_GE(state->revision, 5);
    EXPECT_LE(state->revision, 6);
    for (unsigned index = 0; index < 5; ++index)
        EXPECT_EQ(
            state->values.at("key/" + std::to_string(index)),
            "acknowledged"
        );
}

TEST(
    AtomicJournalTest,
    RealPartialWriteFailureReturnsUnknownAndRecoversPreviousPrefix
)
{
    Directory directory;
    const auto child = ::fork();
    ASSERT_GE(child, 0);
    if (child == 0)
    {
        ::signal(SIGXFSZ, SIG_IGN);
        try
        {
            Harness owner({directory.root});
            if (!owner.commit(0, {{"prefix", "preserved"}}))
                ::_exit(21);
            const auto limit = std::filesystem::file_size(
                                   directory.root / "authority.wal"
                               ) +
                               8;
            const rlimit ceiling{limit, limit};
            if (::setrlimit(RLIMIT_FSIZE, &ceiling) != 0)
                ::_exit(22);
            const auto failure = owner.commit(
                1,
                {{"next", std::string(1024, 'x')}}
            );
            if (failure ||
                failure.error() != Store::Error::OutcomeUnknown ||
                !owner.store->stats().poisoned)
                ::_exit(23);
            if (!until([&] { return owner.store->stats().closed; }))
                ::_exit(24);
            ::_exit(0);
        }
        catch (...)
        {
            ::_exit(25);
        }
    }
    int status{};
    ASSERT_TRUE(reapChild(child, status));
    ASSERT_TRUE(WIFEXITED(status));
    ASSERT_EQ(WEXITSTATUS(status), 0);
    Harness owner({directory.root});
    EXPECT_EQ(owner.store->snapshot()->revision, 1);
    EXPECT_EQ(
        owner.store->snapshot()->values.at("prefix"),
        "preserved"
    );
    EXPECT_FALSE(owner.store->snapshot()->values.contains("next"));
}

/** @brief Captures the real WAL writer without changing its sync
 * result. */
struct ObserveWalWriter
{
    ObserveWalWriter()
    {
        walWriterThread = 0;
        observeWalWriter = true;
    }
    ~ObserveWalWriter()
    {
        observeWalWriter = false;
    }
};

/** @brief Releases a delete barrier even when a test assertion
 * returns. */
struct ValueDeletionWatch
{
    ValueDeletionWatch(
        std::size_t slot,
        const Store::Snapshot& snapshot,
        bool pause = false
    )
        : observed(deleteObservations.at(slot))
    {
        const auto& value = snapshot.values.at("reclaim-value");
        if (value.size() <= 128 || observed.pointer.load())
            throw std::runtime_error("invalid deletion watch");
        observed.thread = 0;
        observed.calls = 0;
        observed.entered = false;
        observed.returned = false;
        observed.resume = !pause;
        observed.pointer.store(
            value.data(),
            std::memory_order_release
        );
        activeDeleteObservations.fetch_add(
            1,
            std::memory_order_release
        );
    }
    ~ValueDeletionWatch()
    {
        release();
        if (observed.entered.load())
            until([&] { return observed.returned.load(); });
        observed.pointer.store(nullptr, std::memory_order_release);
        activeDeleteObservations.fetch_sub(
            1,
            std::memory_order_release
        );
    }
    ValueDeletionWatch(const ValueDeletionWatch&) = delete;
    ValueDeletionWatch& operator=(const ValueDeletionWatch&) = delete;
    void release()
    {
        observed.resume.store(true, std::memory_order_release);
    }
    DeleteObservation& observed;
};

std::shared_ptr<const Store::Snapshot> appendReclaimValue(
    Harness& owner, std::uint64_t& revision, char value
)
{
    const auto result = owner.commit(
        revision,
        {{"reclaim-value", std::string(8192, value)}}
    );
    if (!result)
        throw std::runtime_error("reclamation seed commit failed");
    revision = *result;
    return owner.store->snapshot();
}

std::future<std::pair<std::size_t, int>> releaseOnOwner(
    Harness& owner, std::shared_ptr<const Store::Snapshot> reader
)
{
    auto result = std::make_shared<
        std::promise<std::pair<std::size_t, int>>>();
    auto future = result->get_future();
    boost::asio::post(
        owner.io,
        [reader = std::move(reader), result]() mutable
        {
            const auto owners = reader.use_count();
            const auto thread = currentThread();
            reader.reset();
            result->set_value({owners, thread});
        }
    );
    return future;
}

std::future<Store::Result>
beginHeldCommit(Harness& owner, std::uint64_t revision)
{
    auto result = std::make_shared<std::promise<Store::Result>>();
    auto future = result->get_future();
    if (!owner.store->commit(
            revision,
            {{"writer-held", "real WAL bytes"}},
            [result](auto value) { result->set_value(value); }
        ))
        throw std::runtime_error("held WAL commit admission failed");
    return future;
}

TEST(
    AtomicJournalTest, LastOwnerReaderDeletesItsDetachedMapOnTheWriter
)
{
    Directory directory;
    Harness owner({directory.root});
    ObserveWalWriter observe;
    std::uint64_t revision = 0;
    auto reader = appendReclaimValue(owner, revision, 'a');
    std::weak_ptr<const Store::Snapshot> weak = reader;
    appendReclaimValue(owner, revision, 'b');
    ASSERT_TRUE(
        until([&] { return !owner.store->stats().reclaimPending; })
    );
    ValueDeletionWatch watched(0, *reader);
    HeldWalSync held;
    auto committed = beginHeldCommit(owner, revision);
    ASSERT_TRUE(until([&] { return walSyncHeld.load(); }));
    const auto writer = walWriterThread.load();
    ASSERT_GT(writer, 0);
    auto released = releaseOnOwner(owner, std::move(reader));
    ASSERT_EQ(released.wait_for(3s), std::future_status::ready);
    const auto [owners, ownerThread] = released.get();
    EXPECT_EQ(owners, 1);
    EXPECT_TRUE(weak.expired());
    // Weak provenance must expire before physical map reclamation.
    EXPECT_EQ(watched.observed.calls.load(), 0);
    EXPECT_EQ(owner.store->stats().reclaimPending, 1);
    releaseWalSync = true;
    ASSERT_EQ(committed.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(committed.get());
    ASSERT_TRUE(until([&] { return watched.observed.returned.load(); }
    ));
    EXPECT_EQ(watched.observed.calls.load(), 1);
    EXPECT_EQ(watched.observed.thread.load(), writer);
    EXPECT_NE(watched.observed.thread.load(), ownerThread);
    EXPECT_TRUE(
        until([&] { return !owner.store->stats().reclaimPending; })
    );
}

TEST(
    AtomicJournalTest,
    ReclaimCountBoundFallsBackInlineWithoutChangingWal
)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxReclaimSnapshots = 1;
    config.maxReclaimBytes = 1024 * 1024;
    Harness owner(config);
    ObserveWalWriter observe;
    std::uint64_t revision = 0;
    auto first = appendReclaimValue(owner, revision, 'a');
    auto second = appendReclaimValue(owner, revision, 'b');
    appendReclaimValue(owner, revision, 'c');
    ASSERT_TRUE(
        until([&] { return !owner.store->stats().reclaimPending; })
    );
    const auto baseline = owner.store->stats();
    ValueDeletionWatch queued(0, *first), fallback(1, *second);
    HeldWalSync held;
    auto committed = beginHeldCommit(owner, revision);
    ASSERT_TRUE(until([&] { return walSyncHeld.load(); }));
    auto releaseFirst = releaseOnOwner(owner, std::move(first));
    ASSERT_EQ(releaseFirst.wait_for(3s), std::future_status::ready);
    EXPECT_EQ(releaseFirst.get().first, 1);
    EXPECT_EQ(owner.store->stats().reclaimPending, 1);
    EXPECT_LE(
        owner.store->stats().reclaimBytes,
        config.maxReclaimBytes
    );
    EXPECT_EQ(queued.observed.calls.load(), 0);
    auto releaseSecond = releaseOnOwner(owner, std::move(second));
    ASSERT_EQ(releaseSecond.wait_for(3s), std::future_status::ready);
    const auto [owners, ownerThread] = releaseSecond.get();
    EXPECT_EQ(owners, 1);
    EXPECT_EQ(fallback.observed.calls.load(), 1);
    EXPECT_TRUE(fallback.observed.returned.load());
    EXPECT_EQ(fallback.observed.thread.load(), ownerThread);
    EXPECT_EQ(
        owner.store->stats().reclaimFallbacks,
        baseline.reclaimFallbacks + 1
    );
    EXPECT_EQ(owner.store->stats().reclaimPending, 1);
    releaseWalSync = true;
    ASSERT_EQ(committed.wait_for(3s), std::future_status::ready);
    const auto result = committed.get();
    ASSERT_TRUE(result);
    EXPECT_EQ(*result, revision + 1);
    ASSERT_TRUE(until([&] { return queued.observed.returned.load(); })
    );
    EXPECT_EQ(queued.observed.thread.load(), walWriterThread.load());
    EXPECT_EQ(queued.observed.calls.load(), 1);
    ASSERT_TRUE(
        until([&] { return !owner.store->stats().reclaimPending; })
    );
    EXPECT_EQ(owner.store->stats().reclaimBytes, 0);
    EXPECT_EQ(
        owner.store->stats().reclaimedSnapshots,
        baseline.reclaimedSnapshots + 1
    );
}

TEST(AtomicJournalTest, ReclaimByteBoundFallsBackBeforeTheCountBound)
{
    Directory directory;
    Store::Config config{directory.root};
    config.maxReclaimSnapshots = 16;
    config.maxReclaimBytes = 32 * 1024;
    Harness owner(config);
    ObserveWalWriter observe;
    std::uint64_t revision = 0;
    std::array<std::shared_ptr<const Store::Snapshot>, 8> readers;
    for (std::size_t i = 0; i < readers.size(); ++i)
        readers[i] = appendReclaimValue(
            owner,
            revision,
            static_cast<char>('a' + i)
        );
    appendReclaimValue(owner, revision, 'z');
    ASSERT_TRUE(
        until([&] { return !owner.store->stats().reclaimPending; })
    );
    const auto baseline = owner.store->stats();
    std::array<std::optional<ValueDeletionWatch>, 8> watched;
    for (std::size_t i = 0; i < readers.size(); ++i)
        watched[i].emplace(i, *readers[i]);
    HeldWalSync held;
    auto committed = beginHeldCommit(owner, revision);
    ASSERT_TRUE(until([&] { return walSyncHeld.load(); }));
    int ownerThread = 0;
    for (auto& reader : readers)
    {
        auto released = releaseOnOwner(owner, std::move(reader));
        ASSERT_EQ(released.wait_for(3s), std::future_status::ready);
        const auto result = released.get();
        EXPECT_EQ(result.first, 1);
        ownerThread = result.second;
        const auto stats = owner.store->stats();
        EXPECT_LE(stats.reclaimPending, readers.size());
        EXPECT_LT(stats.reclaimPending, config.maxReclaimSnapshots);
        EXPECT_LE(stats.reclaimBytes, config.maxReclaimBytes);
    }
    const auto queued = owner.store->stats().reclaimPending;
    EXPECT_GT(queued, 0);
    EXPECT_LT(queued, readers.size());
    EXPECT_EQ(
        owner.store->stats().reclaimFallbacks -
            baseline.reclaimFallbacks,
        readers.size() - queued
    );
    std::size_t observedInline = 0;
    for (auto& watch : watched)
        if (watch->observed.returned.load())
        {
            ++observedInline;
            EXPECT_EQ(watch->observed.calls.load(), 1);
            EXPECT_EQ(watch->observed.thread.load(), ownerThread);
        }
    EXPECT_EQ(observedInline, readers.size() - queued);
    releaseWalSync = true;
    ASSERT_EQ(committed.wait_for(3s), std::future_status::ready);
    ASSERT_TRUE(committed.get());
    for (auto& watch : watched)
    {
        ASSERT_TRUE(
            until([&] { return watch->observed.returned.load(); })
        );
        EXPECT_EQ(watch->observed.calls.load(), 1);
        EXPECT_TRUE(
            watch->observed.thread.load() == ownerThread ||
            watch->observed.thread.load() == walWriterThread.load()
        );
    }
    ASSERT_TRUE(
        until([&] { return !owner.store->stats().reclaimPending; })
    );
    EXPECT_EQ(owner.store->stats().reclaimBytes, 0);
    EXPECT_EQ(
        owner.store->stats().reclaimedSnapshots -
            baseline.reclaimedSnapshots,
        queued
    );
}

TEST(
    AtomicJournalTest,
    StoppedReclamationAllowsReadersToOutliveTheJournal
)
{
    Directory directory;
    std::shared_ptr<const Store::Snapshot> outside;
    std::weak_ptr<const Store::Snapshot> weak;
    std::optional<ValueDeletionWatch> afterDestruction;
    {
        Harness owner({directory.root});
        // closed may end the journal's own executor work guard. Keep
        // this test owner running for the post-stop reader release.
        auto ownerWork = boost::asio::make_work_guard(owner.io);
        ObserveWalWriter observe;
        std::uint64_t revision = 0;
        outside = appendReclaimValue(owner, revision, 'a');
        weak = outside;
        auto stoppedReader = appendReclaimValue(owner, revision, 'b');
        appendReclaimValue(owner, revision, 'c');
        ASSERT_TRUE(until(
            [&] { return !owner.store->stats().reclaimPending; }
        ));
        afterDestruction.emplace(0, *outside);
        ValueDeletionWatch afterStop(1, *stoppedReader);
        owner.store->stop();
        ASSERT_TRUE(until([&] { return owner.store->stats().closed; })
        );
        const auto baseline = owner.store->stats();
        auto released = releaseOnOwner(
            owner,
            std::move(stoppedReader)
        );
        ASSERT_EQ(released.wait_for(3s), std::future_status::ready);
        const auto [owners, ownerThread] = released.get();
        EXPECT_EQ(owners, 1);
        EXPECT_EQ(afterStop.observed.calls.load(), 1);
        EXPECT_EQ(afterStop.observed.thread.load(), ownerThread);
        EXPECT_EQ(
            owner.store->stats().reclaimFallbacks,
            baseline.reclaimFallbacks + 1
        );
        EXPECT_EQ(owner.store->stats().reclaimPending, 0);
        EXPECT_EQ(owner.store->stats().reclaimBytes, 0);
        EXPECT_FALSE(weak.expired());
    }
    ASSERT_TRUE(outside);
    EXPECT_EQ(
        outside->values.at("reclaim-value"),
        std::string(8192, 'a')
    );
    const auto readerThread = currentThread();
    outside.reset();
    EXPECT_TRUE(weak.expired());
    EXPECT_EQ(afterDestruction->observed.calls.load(), 1);
    EXPECT_TRUE(afterDestruction->observed.returned.load());
    EXPECT_EQ(afterDestruction->observed.thread.load(), readerThread);
}

TEST(
    AtomicJournalTest,
    ReclaimCreditsAndStopWaitForTheActualValueDelete
)
{
    Directory directory;
    Harness owner({directory.root});
    ObserveWalWriter observe;
    std::uint64_t revision = 0;
    auto reader = appendReclaimValue(owner, revision, 'a');
    std::weak_ptr<const Store::Snapshot> weak = reader;
    appendReclaimValue(owner, revision, 'b');
    ASSERT_TRUE(until(
        [&]
        {
            const auto stats = owner.store->stats();
            return !stats.pending && !stats.reclaimPending;
        }
    ));
    const auto baseline = owner.store->stats();
    const auto writer = walWriterThread.load();
    ASSERT_GT(writer, 0);
    ValueDeletionWatch paused(0, *reader, true);
    auto released = releaseOnOwner(owner, std::move(reader));
    ASSERT_TRUE(until([&] { return paused.observed.entered.load(); })
    );
    ASSERT_EQ(released.wait_for(3s), std::future_status::ready);
    const auto [owners, ownerThread] = released.get();
    EXPECT_EQ(owners, 1);
    EXPECT_TRUE(weak.expired());
    EXPECT_EQ(paused.observed.thread.load(), writer);
    EXPECT_NE(paused.observed.thread.load(), ownerThread);
    EXPECT_FALSE(paused.observed.returned.load());
    const auto deleting = owner.store->stats();
    EXPECT_EQ(deleting.reclaimPending, 1);
    EXPECT_GT(deleting.reclaimBytes, 0);
    EXPECT_EQ(
        deleting.reclaimedSnapshots,
        baseline.reclaimedSnapshots
    );
    owner.store->stop();
    EXPECT_FALSE(owner.store->stats().writerStopped);
    EXPECT_FALSE(owner.store->stats().closed);
    auto heartbeat = std::make_shared<std::promise<void>>();
    auto alive = heartbeat->get_future();
    boost::asio::post(
        owner.io,
        [heartbeat] { heartbeat->set_value(); }
    );
    EXPECT_EQ(alive.wait_for(3s), std::future_status::ready);
    // There are no undelivered WAL jobs. Retiring an already accepted
    // map must not need the callback executor to remain available.
    EXPECT_EQ(owner.store->stats().pending, 0);
    owner.io.stop();
    paused.release();
    ASSERT_TRUE(until([&] { return paused.observed.returned.load(); })
    );
    ASSERT_TRUE(until([&] { return owner.store->stats().closed; }));
    EXPECT_EQ(paused.observed.calls.load(), 1);
    EXPECT_EQ(owner.store->stats().reclaimPending, 0);
    EXPECT_EQ(owner.store->stats().reclaimBytes, 0);
    EXPECT_EQ(
        owner.store->stats().reclaimedSnapshots,
        baseline.reclaimedSnapshots + 1
    );
}

/** @brief Never leaves the global allocation fault armed during
 * cleanup. */
struct QueueAllocationFailure
{
    QueueAllocationFailure()
    {
        queueAllocationFailures = 0;
        queueAllocationBytes = 0;
        queueAllocationThread = currentThread();
        failQueueAllocation = true;
    }
    ~QueueAllocationFailure()
    {
        failQueueAllocation = false;
    }
    void disarm()
    {
        failQueueAllocation = false;
    }
};

/** @brief Runs only in a child created before any journal threads
 * exist. */
int runQueueAllocationReentrancy(
    const std::filesystem::path& directory
)
{
    Store::Config config{directory};
    config.maxPending = 64;
    Harness owner(config);
    std::uint64_t revision = 0;
    constexpr std::size_t attempts = 32;
    std::array<std::shared_ptr<const Store::Snapshot>, attempts>
        readers;
    std::array<std::weak_ptr<const Store::Snapshot>, attempts> weak;
    for (std::size_t i = 0; i < attempts; ++i)
    {
        readers[i] = appendReclaimValue(
            owner,
            revision,
            static_cast<char>('a' + i % 26)
        );
        weak[i] = readers[i];
    }
    appendReclaimValue(owner, revision, 'z');
    if (!until([&] { return !owner.store->stats().reclaimPending; }))
        return 61;
    auto callbacks = std::make_shared<
        std::array<std::atomic<bool>, attempts>>();
    std::array<std::vector<Store::Mutation>, attempts> mutations;
    std::array<Store::Completion, attempts> completions;
    std::array<bool, attempts> admitted{};
    for (std::size_t i = 0; i < attempts; ++i)
    {
        mutations[i].push_back(
            {"queued-oom-" + std::to_string(i), "prepared"}
        );
        completions[i] =
            [reader = std::move(readers[i]), callbacks, i](auto)
        {
            (void)reader;
            (*callbacks)[i] = true;
        };
        if (weak[i].use_count() != 1)
            return 62;
    }
    HeldWalSync held;
    auto committed = beginHeldCommit(owner, revision);
    if (!until([&] { return walSyncHeld.load(); }))
        return 63;
    std::size_t rejected = attempts;
    QueueAllocationFailure fault;
    for (std::size_t i = 0; i < attempts; ++i)
    {
        // Do not allocate assertions or diagnostics inside this gate.
        admitted[i] = owner.store->commit(
            revision + 1,
            std::move(mutations[i]),
            std::move(completions[i])
        );
        if (queueAllocationFailures.load())
        {
            fault.disarm();
            rejected = i;
            if (admitted[i] || queueAllocationFailures.load() != 1 ||
                queueAllocationBytes.load() < 256 ||
                queueAllocationBytes.load() > 8192 ||
                !weak[i].expired() || (*callbacks)[i].load())
                return 64;
            break;
        }
        if (!admitted[i])
            return 65; // Ordinary capacity rejection is not this
                       // fault.
    }
    fault.disarm();
    if (rejected == attempts || queueAllocationFailures.load() != 1)
        return 66;
    releaseWalSync = true;
    if (committed.wait_for(3s) != std::future_status::ready ||
        !committed.get())
        return 67;
    owner.store->stop();
    if (!until([&] { return owner.store->stats().closed; }))
        return 68;
    for (std::size_t i = 0; i < attempts; ++i)
        if ((*callbacks)[i].load() != admitted[i])
            return 69;
    if (!weak[rejected].expired() ||
        owner.store->stats().reclaimPending ||
        owner.store->stats().reclaimBytes)
        return 70;
    return 0;
}

TEST(
    AtomicJournalTest,
    QueueAllocationFailureReleasesItsLastReaderOutsideTheGate
)
{
    Directory directory;
    // This fork precedes constructing Harness or any journal thread.
    const auto child = ::fork();
    ASSERT_GE(child, 0);
    if (!child)
    {
        ::alarm(4);
        try
        {
            const auto result = runQueueAllocationReentrancy(
                directory.root
            );
            ::alarm(0);
            ::_exit(result);
        }
        catch (...)
        {
            ::_exit(71);
        }
    }
    int status{};
    ASSERT_TRUE(reapChild(child, status));
    ASSERT_TRUE(WIFEXITED(status)) << "child status=" << status;
    EXPECT_EQ(WEXITSTATUS(status), 0);
}

} // namespace
} // namespace arena::persistence

namespace arena::persistence
{
namespace
{
TEST(
    AtomicJournalTest,
    RecoveryPreservesOverwriteDeleteNoopAndReinsertFrames
)
{
    Directory directory;
    Store::Config config{directory.root};
    std::uintmax_t completeBytes = 0;
    {
        Harness owner(config);
        std::atomic<unsigned> unexpected{0};
        const auto initialBytes = std::filesystem::file_size(
            directory.root / "authority.wal"
        );
        EXPECT_FALSE(owner.store->commit(
            0,
            {{"same", "first"}, {"same", "second"}},
            [&](auto) { ++unexpected; }
        ));
        EXPECT_EQ(unexpected.load(), 0u);
        EXPECT_EQ(owner.store->snapshot()->revision, 0u);
        EXPECT_EQ(
            std::filesystem::file_size(
                directory.root / "authority.wal"
            ),
            initialBytes
        );
        ASSERT_TRUE(
            owner.commit(0, {{"value", "small"}, {"empty", ""}})
        );
        ASSERT_TRUE(
            owner.commit(1, {{"value", std::string(65536, 'g')}})
        );
        ASSERT_TRUE(owner.commit(2, {{"value", "x"}}));
        ASSERT_TRUE(owner.commit(
            3,
            {{"value", "x"}, {"absent", std::nullopt}}
        ));
        ASSERT_TRUE(owner.commit(4, {{"value", std::nullopt}}));
        ASSERT_TRUE(
            owner.commit(5, {{"value", std::string(8192, 'r')}})
        );
        completeBytes = std::filesystem::file_size(
            directory.root / "authority.wal"
        );
    }
    {
        Harness restored(config);
        const auto recovered = restored.store->snapshot();
        ASSERT_EQ(recovered->revision, 6u);
        ASSERT_EQ(recovered->values.size(), 2u);
        EXPECT_EQ(
            recovered->values.at("value"),
            std::string(8192, 'r')
        );
        EXPECT_EQ(recovered->values.at("empty"), "");
        EXPECT_FALSE(recovered->values.contains("absent"));
        EXPECT_EQ(
            std::filesystem::file_size(
                directory.root / "authority.wal"
            ),
            completeBytes
        );
        ASSERT_TRUE(restored.commit(6, {{"empty", "after-recovery"}})
        );
    }
    {
        Harness reopened(config);
        EXPECT_EQ(reopened.store->snapshot()->revision, 7u);
        EXPECT_EQ(
            reopened.store->snapshot()->values.at("empty"),
            "after-recovery"
        );
        EXPECT_EQ(
            reopened.store->snapshot()->values.at("value"),
            std::string(8192, 'r')
        );
    }
}

TEST(
    AtomicJournalTest,
    RecoveryChecksExactCapacityAndKeysAfterEveryCompleteFrame
)
{
    Directory directory;
    Store::Config config{directory.root};
    {
        Harness owner(config);
        ASSERT_TRUE(
            owner.commit(0, {{"retained", std::string(4096, 'a')}})
        );
        ASSERT_TRUE(owner.commit(
            1,
            {{"retained", "x"}, {"later", std::string(4096, 'b')}}
        ));
    }
    std::size_t exactBytes = 0;
    {
        Harness recoveredPrefix(config);
        const auto prefix = recoveredPrefix.store->snapshot();
        ASSERT_EQ(prefix->revision, 2u);
        ASSERT_EQ(prefix->values.size(), 2u);
        for (const auto& [key, value] : prefix->values)
            exactBytes += key.capacity() + value.capacity() + 128;
        ASSERT_GE(exactBytes, 128u);
        // A new key arrives before both old keys are deleted. Neither
        // temporary key count nor temporary retained bytes is a frame
        // limit.
        ASSERT_TRUE(recoveredPrefix.commit(
            2,
            {{"replacement", std::string(4096, 'c')},
             {"retained", std::nullopt},
             {"later", std::nullopt}}
        ));
    }
    RecordProperty(
        "recovery_exact_capacity_bytes",
        std::to_string(exactBytes)
    );
    config.maxStateBytes = exactBytes;
    config.maxKeys = 2;
    {
        Harness exact(config);
        const auto final = exact.store->snapshot();
        ASSERT_EQ(final->revision, 3u);
        ASSERT_EQ(final->values.size(), 1u);
        EXPECT_EQ(
            final->values.at("replacement"),
            std::string(4096, 'c')
        );
        std::size_t finalBytes = 0;
        for (const auto& [key, value] : final->values)
            finalBytes += key.capacity() + value.capacity() + 128;
        ASSERT_LT(finalBytes, exactBytes);
    }
    const auto journal = directory.root / "authority.wal";
    const auto completeBytes = std::filesystem::file_size(journal);
    boost::asio::io_context io;
    const auto baseline = descriptors();
    // Final state fits both smaller limits. The complete second frame
    // must still reject recovery rather than validate only the final
    // map.
    --config.maxStateBytes;
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::runtime_error
    );
    EXPECT_EQ(std::filesystem::file_size(journal), completeBytes);
    EXPECT_EQ(descriptors(), baseline);
    config.maxStateBytes = exactBytes;
    config.maxKeys = 1;
    EXPECT_THROW(
        Store(io.get_executor(), config),
        std::runtime_error
    );
    EXPECT_EQ(std::filesystem::file_size(journal), completeBytes);
    EXPECT_EQ(descriptors(), baseline);
}
} // namespace
} // namespace arena::persistence
