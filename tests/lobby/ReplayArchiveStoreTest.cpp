#include "lobby/ReplayArchiveStore.h"

#include <dlfcn.h>
#include <execinfo.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <new>
#include <string_view>
#include <thread>

#include <boost/asio/io_context.hpp>
#include <boost/asio/steady_timer.hpp>
#include <gtest/gtest.h>

namespace
{
using Store = service::lobby::ReplayArchiveStore;
using namespace std::chrono_literals;
std::atomic<int> fault{0}, consumed{0};
std::atomic<pid_t> writerTid{0}, admitTid{0};
std::atomic<std::size_t> allocationBytes{0};
std::mutex faultMutex;
std::condition_variable faultWake;
bool released = true;
int intercept(int kind)
{
    int expected = kind;
    if (!fault.compare_exchange_strong(expected, 0))
        return 0;
    ++consumed;
    if (kind >= 10)
    {
        std::unique_lock lock(faultMutex);
        faultWake.wait(lock, [] { return released; });
        return 0;
    }
    errno = EIO;
    return -1;
}
struct FaultGuard
{
    explicit FaultGuard(int kind)
    {
        consumed = 0;
        std::lock_guard lock(faultMutex);
        released = false;
        fault = kind;
    }
    void release()
    {
        std::lock_guard lock(faultMutex);
        released = true;
        faultWake.notify_all();
    }
    ~FaultGuard()
    {
        fault = 0;
        release();
    }
};
Store::Group group(std::uint64_t room = 7)
{
    return {
        room,
        9,
        1,
        2,
        {},
        {{1, "raw/key/1", std::string("a\0b", 3)},
         {2, "raw/key/2", "second"}}
    };
}
class ReplayArchiveStoreTest : public testing::Test
{
protected:
    boost::asio::io_context io;
    std::filesystem::path directory;
    std::unique_ptr<Store> store;
    void SetUp() override
    {
        std::array<char, 80> name{};
        const std::string pattern = "/tmp/arena-replay-store-XXXXXX";
        std::copy(pattern.begin(), pattern.end(), name.begin());
        if (!::mkdtemp(name.data()))
            throw std::runtime_error("mkdtemp failed");
        directory = name.data();
    }
    void TearDown() override
    {
        fault = 0;
        {
            std::lock_guard lock(faultMutex);
            released = true;
        }
        faultWake.notify_all();
        if (store)
        {
            store->stop();
            until([&] { return store->stats().closed; });
            store.reset();
        }
        io.restart();
        io.poll();
        std::filesystem::remove_all(directory);
    }
    bool until(const std::function<bool()>& predicate)
    {
        const auto end = std::chrono::steady_clock::now() + 3s;
        while (!predicate() && std::chrono::steady_clock::now() < end)
        {
            io.restart();
            io.run_for(2ms);
            std::this_thread::yield();
        }
        return predicate();
    }
    void open(Store::Config config = {})
    {
        config.directory = directory;
        store = std::make_unique<Store>(io.get_executor(), config);
    }
    std::shared_ptr<const Store::Receipt>
    persist(std::vector<Store::Group> groups = {group()})
    {
        auto result = std::make_shared<
            std::shared_ptr<const Store::Receipt>>();
        auto done = std::make_shared<bool>(false);
        const auto accepted = store->write(
            std::move(groups),
            [result, done](Store::WriteResult value)
            {
                if (value)
                    *result = *value;
                *done = true;
            }
        );
        EXPECT_TRUE(accepted);
        if (accepted)
        {
            EXPECT_TRUE(until([&] { return *done; }));
        }
        return *result;
    }
};
TEST_F(
    ReplayArchiveStoreTest,
    DurableRoundTripPreservesExactBinaryRecordsAndPreviousReference
)
{
    open();
    auto receipt = persist();
    ASSERT_TRUE(receipt);
    EXPECT_TRUE(store->owns(*receipt));
    EXPECT_EQ(
        receipt->pack().groups,
        std::vector<Store::Group>{group()}
    );
    auto next = group();
    next.firstTick = next.lastTick = 3;
    next.records = {{3, "raw/key/3", "third"}};
    next.previous = Store::Reference{receipt->pack().digest, 0};
    auto second = persist({next});
    ASSERT_TRUE(second);
    auto read = std::make_shared<Store::ReadResult>(
        std::unexpected(Store::Error::Io)
    );
    auto done = std::make_shared<bool>(false);
    ASSERT_TRUE(store->read(
        second->pack().digest,
        [=](auto value)
        {
            *read = std::move(value);
            *done = true;
        }
    ));
    ASSERT_TRUE(until([&] { return *done; }));
    ASSERT_TRUE(*read);
    EXPECT_EQ((**read)->groups, std::vector<Store::Group>{next});
    EXPECT_EQ(store->stats().written, 2);
}
TEST_F(
    ReplayArchiveStoreTest, ReceiptIsScopedToOpenInstanceAndDirectory
)
{
    open();
    auto receipt = persist();
    ASSERT_TRUE(receipt);
    const auto other = directory / "other";
    Store foreign(
        io.get_executor(),
        Store::Config{.directory = other}
    );
    EXPECT_FALSE(foreign.owns(*receipt));
    foreign.stop();
    ASSERT_TRUE(until([&] { return foreign.stats().closed; }));
    {
        FaultGuard physicalWrite(11);
        ASSERT_TRUE(store->write(
            {group(8)},
            [](auto result) { EXPECT_TRUE(result); }
        ));
        ASSERT_TRUE(until([&] { return consumed == 1; }));
        store->stop();
        EXPECT_FALSE(store->owns(*receipt));
        physicalWrite.release();
        ASSERT_TRUE(until([&] { return store->stats().closed; }));
    }
    store.reset();
    std::filesystem::remove_all(other);
    open();
    EXPECT_FALSE(store->owns(*receipt));
    EXPECT_EQ(store->stats().files, 2);
}
TEST_F(ReplayArchiveStoreTest, ExclusiveLockAndUnsafeFilesAreRejected)
{
    open();
    EXPECT_THROW(
        Store(
            io.get_executor(),
            Store::Config{.directory = directory}
        ),
        std::runtime_error
    );
    store->stop();
    ASSERT_TRUE(until([&] { return store->stats().closed; }));
    store.reset();
    std::ofstream(directory / "unexpected") << "x";
    EXPECT_THROW(
        Store(
            io.get_executor(),
            Store::Config{.directory = directory}
        ),
        std::runtime_error
    );
}
TEST_F(ReplayArchiveStoreTest, SymlinkDirectoryIsRejected)
{
    const auto alias = directory.string() + "-link";
    std::filesystem::create_directory_symlink(directory, alias);
    EXPECT_THROW(
        Store(io.get_executor(), Store::Config{.directory = alias}),
        std::runtime_error
    );
    std::filesystem::remove(alias);
}
TEST_F(ReplayArchiveStoreTest, FileSyncPrecedesPublishAndReceipt)
{
    open();
    FaultGuard barrier(11);
    auto done = std::make_shared<bool>(false);
    ASSERT_TRUE(store->write(
        {group()},
        [=](auto value)
        {
            EXPECT_TRUE(value);
            *done = true;
        }
    ));
    ASSERT_TRUE(until([&] { return consumed == 1; }));
    EXPECT_FALSE(*done);
    EXPECT_EQ(store->stats().pending, 1);
    EXPECT_GT(store->stats().pendingBytes, 0);
    for (const auto& entry :
         std::filesystem::directory_iterator(directory))
        EXPECT_NE(entry.path().extension(), ".pack");
    barrier.release();
    ASSERT_TRUE(until([&] { return *done; }));
    EXPECT_EQ(consumed, 1);
}
TEST_F(
    ReplayArchiveStoreTest,
    DirectorySyncPrecedesReceiptAndStopDrainsPhysicalWork
)
{
    open();
    FaultGuard barrier(12);
    auto done = std::make_shared<bool>(false);
    ASSERT_TRUE(store->write(
        {group()},
        [=](auto value)
        {
            EXPECT_TRUE(value);
            *done = true;
        }
    ));
    ASSERT_TRUE(until([&] { return consumed == 1; }));
    store->stop();
    EXPECT_FALSE(store->stats().closed);
    EXPECT_FALSE(*done);
    EXPECT_FALSE(store->write({group()}, [](auto) {}));
    barrier.release();
    ASSERT_TRUE(until([&] { return store->stats().closed; }));
    EXPECT_TRUE(*done);
    EXPECT_EQ(store->stats().pendingBytes, 0);
}
TEST_F(
    ReplayArchiveStoreTest,
    SyncFailureQuarantinesWriterAndRetainsOrphanBudget
)
{
    open();
    FaultGuard failure(1);
    auto done = std::make_shared<bool>(false);
    auto result = std::make_shared<Store::WriteResult>(
        std::unexpected(Store::Error::Io)
    );
    ASSERT_TRUE(store->write(
        {group()},
        [=](auto value)
        {
            *result = std::move(value);
            *done = true;
        }
    ));
    ASSERT_TRUE(until([&] { return *done; }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), Store::Error::OutcomeUnknown);
    EXPECT_EQ(consumed, 1);
    EXPECT_TRUE(store->stats().poisoned);
    EXPECT_FALSE(store->write({group()}, [](auto) {}));
    EXPECT_EQ(store->stats().files, 1);
    EXPECT_GT(store->stats().fileBytes, 0);
    store->stop();
    ASSERT_TRUE(until([&] { return store->stats().closed; }));
    const auto bytes = store->stats().fileBytes;
    store.reset();
    open();
    EXPECT_EQ(store->stats().fileBytes, bytes);
    EXPECT_EQ(store->stats().files, 1);
}
TEST_F(
    ReplayArchiveStoreTest,
    DirectorySyncAndPublishFailuresNeverMintReceipts
)
{
    for (const int kind : {2, 3})
    {
        open();
        FaultGuard failure(kind);
        auto done = std::make_shared<bool>(false);
        auto result = std::make_shared<Store::WriteResult>(
            std::unexpected(Store::Error::Io)
        );
        ASSERT_TRUE(store->write(
            {group()},
            [=](auto value)
            {
                *result = std::move(value);
                *done = true;
            }
        ));
        ASSERT_TRUE(until([&] { return *done; }));
        ASSERT_FALSE(*result);
        EXPECT_EQ(result->error(), Store::Error::OutcomeUnknown);
        EXPECT_EQ(consumed, 1);
        store->stop();
        ASSERT_TRUE(until([&] { return store->stats().closed; }));
        store.reset();
        for (const auto& entry :
             std::filesystem::directory_iterator(directory))
            std::filesystem::remove(entry.path());
    }
}
TEST_F(ReplayArchiveStoreTest, CreditRemainsUntilOwnerDelivery)
{
    Store::Config config;
    config.maxPending = 1;
    open(config);
    auto done = std::make_shared<bool>(false);
    ASSERT_TRUE(store->write(
        {group()},
        [=](auto value)
        {
            EXPECT_TRUE(value);
            *done = true;
        }
    ));
    const auto end = std::chrono::steady_clock::now() + 3s;
    while (!store->stats().written &&
           std::chrono::steady_clock::now() < end)
        std::this_thread::yield();
    ASSERT_EQ(store->stats().written, 1);
    EXPECT_FALSE(*done);
    EXPECT_EQ(store->stats().pending, 1);
    EXPECT_FALSE(store->write({group()}, [](auto) {}));
    ASSERT_TRUE(until([&] { return *done; }));
    EXPECT_EQ(store->stats().pending, 0);
    EXPECT_EQ(store->stats().pendingBytes, 0);
}
TEST_F(
    ReplayArchiveStoreTest,
    ContentAddressIsIdempotentAndTamperingIsDetected
)
{
    open();
    auto first = persist();
    ASSERT_TRUE(first);
    auto duplicate = persist();
    ASSERT_TRUE(duplicate);
    EXPECT_EQ(first->pack().digest, duplicate->pack().digest);
    EXPECT_EQ(store->stats().files, 1);
    const auto file = directory / (first->pack().digest + ".pack");
    const int fd = ::open(file.c_str(), O_WRONLY);
    ASSERT_GE(fd, 0);
    const char corrupt = 'X';
    EXPECT_EQ(::pwrite(fd, &corrupt, 1, 0), 1);
    ::close(fd);
    auto done = std::make_shared<bool>(false);
    auto result = std::make_shared<Store::ReadResult>(
        std::unexpected(Store::Error::Io)
    );
    ASSERT_TRUE(store->read(
        first->pack().digest,
        [=](auto value)
        {
            *result = std::move(value);
            *done = true;
        }
    ));
    ASSERT_TRUE(until([&] { return *done; }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), Store::Error::Corrupt);
    EXPECT_FALSE(store->owns(*first));
}
TEST_F(
    ReplayArchiveStoreTest,
    DuplicateReadAllocationFailureIsCapacityAndDoesNotQuarantine
)
{
    open();
    auto receipt = persist();
    ASSERT_TRUE(receipt);
    ASSERT_GT(writerTid.load(), 0);
    const auto originalBytes = store->stats().fileBytes;
    allocationBytes = originalBytes + 1;
    auto done = std::make_shared<bool>(false);
    auto result = std::make_shared<Store::WriteResult>(
        std::unexpected(Store::Error::Io)
    );
    {
        FaultGuard allocation(4);
        ASSERT_TRUE(store->write(
            {group()},
            [=](auto value)
            {
                *result = std::move(value);
                *done = true;
            }
        ));
        ASSERT_TRUE(until([&] { return *done; }));
        ASSERT_EQ(consumed, 1);
        ASSERT_FALSE(*result);
        EXPECT_EQ(result->error(), Store::Error::Capacity);
        EXPECT_FALSE(store->stats().poisoned);
        EXPECT_TRUE(store->stats().accepting);
        EXPECT_EQ(store->stats().fileBytes, originalBytes);
        EXPECT_EQ(store->stats().files, 1);
    }
    *done = false;
    auto read = std::make_shared<Store::ReadResult>(
        std::unexpected(Store::Error::Io)
    );
    ASSERT_TRUE(store->read(
        receipt->pack().digest,
        [=](auto value)
        {
            *read = std::move(value);
            *done = true;
        }
    ));
    ASSERT_TRUE(until([&] { return *done; }));
    ASSERT_TRUE(*read);
    EXPECT_EQ((**read)->groups, std::vector<Store::Group>{group()});
    EXPECT_TRUE(persist());
    std::fprintf(
        stderr,
        "[TEST-FAULT] duplicate read allocation consumed=1, "
        "writer_tid=%ld, bytes=%zu\n",
        static_cast<long>(writerTid.load()),
        allocationBytes.load()
    );
}
TEST_F(
    ReplayArchiveStoreTest,
    RejectedQueueAllocationReleasesPayloadWithoutOwnerPump
)
{
    Store::Config config;
    config.maxPending = 64;
    open(config);
    std::array<void*, 32> warm{};
    ::backtrace(warm.data(), static_cast<int>(warm.size()));
    admitTid = static_cast<pid_t>(::syscall(SYS_gettid));
    FaultGuard physicalWrite(11);
    ASSERT_TRUE(store->write(
        {group()},
        [](auto result) { EXPECT_TRUE(result); }
    ));
    ASSERT_TRUE(until([&] { return consumed == 1; }));
    consumed = 0;
    fault = 5;
    bool hit = false;
    for (std::uint64_t room = 100; room < 148; ++room)
    {
        auto sentinel = std::make_shared<int>(1);
        std::weak_ptr<int> observer = sentinel;
        const auto before = store->stats();
        const auto admission = store->write(
            {group(room)},
            [sentinel](auto result) { EXPECT_TRUE(result); }
        );
        sentinel.reset();
        if (!admission)
        {
            ASSERT_EQ(consumed, 1);
            EXPECT_EQ(admission.error(), Store::Error::Capacity);
            EXPECT_TRUE(observer.expired());
            EXPECT_EQ(store->stats().pending, before.pending);
            EXPECT_EQ(
                store->stats().pendingBytes,
                before.pendingBytes
            );
            hit = true;
            break;
        }
    }
    ASSERT_TRUE(hit);
    // The failing deque boundary stays in place: retries must not
    // retain rejected payload or callbacks while the completion
    // executor is paused.
    for (int attempt = 0; attempt < 2; ++attempt)
    {
        auto sentinel = std::make_shared<int>(1);
        std::weak_ptr<int> observer = sentinel;
        const auto before = store->stats();
        consumed = 0;
        fault = 5;
        const auto admission = store->write(
            {group(200 + attempt)},
            [sentinel](auto result) { EXPECT_TRUE(result); }
        );
        sentinel.reset();
        ASSERT_FALSE(admission);
        ASSERT_EQ(consumed, 1);
        EXPECT_EQ(admission.error(), Store::Error::Capacity);
        EXPECT_TRUE(observer.expired());
        EXPECT_EQ(store->stats().pending, before.pending);
        EXPECT_EQ(store->stats().pendingBytes, before.pendingBytes);
    }
    physicalWrite.release();
    store->stop();
    ASSERT_TRUE(until([&] { return store->stats().closed; }));
    EXPECT_EQ(store->stats().pending, 0);
    EXPECT_EQ(store->stats().pendingBytes, 0);
    std::fprintf(
        stderr,
        "[TEST-FAULT] three exact deque-node failures; all rejected "
        "callback sentinels checked without owner pump\n"
    );
}
TEST_F(
    ReplayArchiveStoreTest,
    WaitRegistrationFailureRollsBackQueueAndPayloadWithoutOwnerPump
)
{
    open();
    std::array<void*, 32> warm{};
    ::backtrace(warm.data(), static_cast<int>(warm.size()));
    admitTid = static_cast<pid_t>(::syscall(SYS_gettid));
    auto sentinel = std::make_shared<int>(1);
    std::weak_ptr<int> observer = sentinel;
    auto calls = std::make_shared<int>(0);
    {
        FaultGuard allocation(6);
        const auto admission = store->write(
            {group()},
            [sentinel, calls](auto) { ++*calls; }
        );
        sentinel.reset();
        ASSERT_EQ(consumed, 1);
        ASSERT_FALSE(admission);
        EXPECT_EQ(admission.error(), Store::Error::Capacity);
        EXPECT_TRUE(observer.expired());
        EXPECT_EQ(*calls, 0);
        EXPECT_EQ(store->stats().pending, 0);
        EXPECT_EQ(store->stats().pendingBytes, 0);
        EXPECT_EQ(store->stats().reservedBytes, 0);
        EXPECT_EQ(store->stats().reservedFiles, 0);
    }
    EXPECT_TRUE(persist());
    EXPECT_EQ(*calls, 0);
    store->stop();
    ASSERT_TRUE(until([&] { return store->stats().closed; }));
    EXPECT_EQ(store->stats().deliveryFailures, 0);
    std::fprintf(
        stderr,
        "[TEST-FAULT] exact timer heap allocation consumed=1; "
        "provisional queue and callback released without owner pump\n"
    );
}
TEST_F(
    ReplayArchiveStoreTest,
    InvalidRangesDuplicatesAndCollectionBoundsAreRejected
)
{
    open();
    auto invalid = group();
    invalid.lastTick = 3;
    EXPECT_FALSE(store->write({invalid}, [](auto) {}));
    EXPECT_FALSE(store->write({group(), group()}, [](auto) {}));
    std::vector<Store::Group> many(65, group());
    EXPECT_FALSE(store->write(std::move(many), [](auto) {}));
    auto large = group();
    large.records[0].value.assign(1024 * 1024, 'x');
    EXPECT_FALSE(store->write({large}, [](auto) {}));
    auto badPrevious = group();
    badPrevious.previous = Store::Reference{"../escape", 0};
    EXPECT_FALSE(store->write({badPrevious}, [](auto) {}));
    EXPECT_FALSE(store->read("../escape", [](auto) {}));
    EXPECT_EQ(store->stats().pending, 0);
}
TEST_F(
    ReplayArchiveStoreTest,
    RetainedStringAndVectorCapacitiesAreCharged
)
{
    Store::Config config;
    config.maxPendingBytes = 64 * 1024;
    open(config);
    std::vector<Store::Group> raw;
    raw.push_back(group());
    raw.front().records.front().value.reserve(128 * 1024);
    auto admission = store->write(std::move(raw), [](auto) {});
    ASSERT_FALSE(admission);
    EXPECT_EQ(admission.error(), Store::Error::Capacity);
    std::vector<Store::Group> vectors;
    vectors.push_back(group());
    vectors.front().records.reserve(2048);
    admission = store->write(std::move(vectors), [](auto) {});
    ASSERT_FALSE(admission);
    EXPECT_EQ(admission.error(), Store::Error::Capacity);
}
TEST_F(ReplayArchiveStoreTest, MaximumGroupsAndRecordCountAreAccepted)
{
    open();
    std::vector<Store::Group> groups;
    for (std::uint64_t room = 1; room <= 64; ++room)
    {
        auto value = group(room);
        value.records[0].key += "/" + std::to_string(room);
        value.records[1].key += "/" + std::to_string(room);
        groups.push_back(std::move(value));
    }
    auto receipt = persist(std::move(groups));
    ASSERT_TRUE(receipt);
    EXPECT_EQ(receipt->pack().groups.size(), 64);
    auto records = group();
    records.lastTick = 4096;
    records.records.clear();
    for (std::uint64_t tick = 1; tick <= 4096; ++tick)
        records.records.push_back(
            {tick, "record/" + std::to_string(tick), "v"}
        );
    receipt = persist({records});
    ASSERT_TRUE(receipt);
    EXPECT_EQ(receipt->pack().groups.front().records.size(), 4096);
    records.lastTick = 4097;
    records.records.push_back({4097, "record/4097", "v"});
    const auto admission = store->write({records}, [](auto) {});
    ASSERT_FALSE(admission);
    EXPECT_EQ(admission.error(), Store::Error::Invalid);
}
TEST_F(
    ReplayArchiveStoreTest,
    RejectionsArePerJobAndMissingReadsCompleteOnce
)
{
    Store::Config config;
    config.maxPending = 1;
    open(config);
    const auto invalid = store->write({}, [](auto) {});
    ASSERT_FALSE(invalid);
    EXPECT_EQ(invalid.error(), Store::Error::Invalid);
    auto calls = std::make_shared<int>(0);
    auto result = std::make_shared<Store::ReadResult>(
        std::unexpected(Store::Error::Io)
    );
    ASSERT_TRUE(store->read(
        std::string(64, '0'),
        [=](auto value)
        {
            *result = std::move(value);
            ++*calls;
        }
    ));
    const auto capacity = store->read(
        std::string(64, '1'),
        [](auto) {}
    );
    ASSERT_FALSE(capacity);
    EXPECT_EQ(capacity.error(), Store::Error::Capacity);
    ASSERT_TRUE(until([&] { return *calls == 1; }));
    ASSERT_FALSE(*result);
    EXPECT_EQ(result->error(), Store::Error::NotFound);
    store->stop();
    const auto unavailable = store->read(
        std::string(64, '1'),
        [](auto) {}
    );
    ASSERT_FALSE(unavailable);
    EXPECT_EQ(unavailable.error(), Store::Error::Unavailable);
}
TEST_F(
    ReplayArchiveStoreTest, FileAndByteBudgetsIncludeUnreferencedPacks
)
{
    Store::Config config;
    config.maxFiles = 1;
    open(config);
    auto receipt = persist();
    ASSERT_TRUE(receipt);
    EXPECT_FALSE(store->write({group(8)}, [](auto) {}));
    const auto duplicate = store->write({group()}, [](auto) {});
    ASSERT_FALSE(duplicate);
    EXPECT_EQ(duplicate.error(), Store::Error::Capacity);
    const auto bytes = store->stats().fileBytes;
    store->stop();
    ASSERT_TRUE(until([&] { return store->stats().closed; }));
    store.reset();
    config.maxBytes = bytes;
    open(config);
    EXPECT_EQ(store->stats().files, 1);
    EXPECT_FALSE(store->write({group(8)}, [](auto) {}));
}
TEST_F(
    ReplayArchiveStoreTest,
    DestroyDuringAcceptedWorkPreservesDeliveryAndClosesDescriptors
)
{
    std::thread([] {}).join();
    {
        boost::asio::steady_timer warm(io);
        warm.expires_at(std::chrono::steady_clock::time_point::max());
        warm.async_wait([](auto) {});
        warm.cancel();
        io.restart();
        io.poll();
    }
    const auto count = [](const char* path)
    {
        return std::distance(
            std::filesystem::directory_iterator(path),
            std::filesystem::directory_iterator{}
        );
    };
    const auto descriptors = count("/proc/self/fd");
    const auto threads = count("/proc/self/task");
    RecordProperty("descriptors_before", descriptors);
    RecordProperty("threads_before", threads);
    open();
    auto done = std::make_shared<bool>(false);
    ASSERT_TRUE(store->write(
        {group()},
        [=](auto value)
        {
            EXPECT_TRUE(value);
            *done = true;
        }
    ));
    store.reset();
    ASSERT_TRUE(until([&] { return *done; }));
    std::fprintf(
        stderr,
        "[TEST-CLOSE] fd %ld -> %ld; threads %ld -> %ld\n",
        static_cast<long>(descriptors),
        static_cast<long>(count("/proc/self/fd")),
        static_cast<long>(threads),
        static_cast<long>(count("/proc/self/task"))
    );
    RecordProperty("descriptors_after", count("/proc/self/fd"));
    RecordProperty("threads_after", count("/proc/self/task"));
    EXPECT_EQ(count("/proc/self/fd"), descriptors);
    EXPECT_EQ(count("/proc/self/task"), threads);
    open();
    EXPECT_EQ(store->stats().files, 1);
}
} // namespace
extern "C" int __real_fdatasync(int);
extern "C" int __real_fsync(int);
extern "C" int
__real_renameat2(int, const char*, int, const char*, unsigned int);
extern "C" int __wrap_fdatasync(int fd)
{
    writerTid = static_cast<pid_t>(::syscall(SYS_gettid));
    if (intercept(1) || intercept(11))
        return -1;
    return __real_fdatasync(fd);
}
extern "C" int __wrap_fsync(int fd)
{
    if (intercept(2) || intercept(12))
        return -1;
    return __real_fsync(fd);
}
extern "C" int __wrap_renameat2(
    int from,
    const char* source,
    int to,
    const char* target,
    unsigned int flags
)
{
    if (intercept(3))
        return -1;
    return __real_renameat2(from, source, to, target, flags);
}
extern "C" void* __real__Znwm(std::size_t);
extern "C" void* __wrap__Znwm(std::size_t bytes)
{
    if (fault.load(std::memory_order_relaxed) == 5 && bytes == 512 &&
        static_cast<pid_t>(::syscall(SYS_gettid)) ==
            admitTid.load(std::memory_order_relaxed))
    {
        std::array<void*, 32> frames{};
        const auto size = ::backtrace(
            frames.data(),
            static_cast<int>(frames.size())
        );
        bool exactQueue = false;
        for (int index = 0; index < size; ++index)
        {
            Dl_info info{};
            if (::dladdr(frames[index], &info) && info.dli_sname)
            {
                const std::string_view name(info.dli_sname);
                exactQueue = exactQueue ||
                             (name.find("_M_push_back_aux") !=
                                  std::string_view::npos &&
                              name.find("ReplayArchiveStore") !=
                                  std::string_view::npos);
            }
        }
        // Release can inline deque growth into admit. A timer
        // heap allocation of the same size has a different caller.
        Dl_info caller{};
        const void* returnAddress = __builtin_extract_return_addr(
            __builtin_return_address(0)
        );
        constexpr std::string_view admitSymbol =
            "_ZN7service5lobby18ReplayArchiveStore5State5admit";
        const bool inlinedQueue = ::dladdr(returnAddress, &caller) &&
                                  caller.dli_sname &&
                                  std::string_view(caller.dli_sname)
                                      .starts_with(admitSymbol);
        int expected = 5;
        if ((exactQueue || inlinedQueue) &&
            fault.compare_exchange_strong(expected, 0))
        {
            ++consumed;
            constexpr char
                proof[] = "[TEST-FAULT] exact archive Job deque node "
                          "allocation failed once\n";
            ::write(STDERR_FILENO, proof, sizeof(proof) - 1);
            throw std::bad_alloc{};
        }
    }
    if (fault.load(std::memory_order_relaxed) == 6 &&
        static_cast<pid_t>(::syscall(SYS_gettid)) ==
            admitTid.load(std::memory_order_relaxed))
    {
        std::array<void*, 32> frames{};
        const auto size = ::backtrace(
            frames.data(),
            static_cast<int>(frames.size())
        );
        bool exactHeap = false;
        for (int index = 0; index < size; ++index)
        {
            Dl_info info{};
            if (::dladdr(frames[index], &info) && info.dli_sname)
            {
                const std::string_view name(info.dli_sname);
                const bool heapGrowth = name.contains("heap_entry") &&
                                        name.contains(
                                            "_M_realloc_append"
                                        );
                // The reactor can inline the heap growth into its
                // steady timer registration.
                const bool inlinedHeapGrowth =
                    name.contains("epoll_reactor14schedule_timer") &&
                    name.contains("steady_clock");
                exactHeap |= heapGrowth || inlinedHeapGrowth;
            }
        }
        int expected = 6;
        if (exactHeap && fault.compare_exchange_strong(expected, 0))
        {
            ++consumed;
            constexpr char
                proof[] = "[TEST-FAULT] exact timer heap-entry "
                          "vector allocation failed once\n";
            ::write(STDERR_FILENO, proof, sizeof(proof) - 1);
            throw std::bad_alloc{};
        }
    }
    if (bytes == allocationBytes.load(std::memory_order_relaxed) &&
        static_cast<pid_t>(::syscall(SYS_gettid)) ==
            writerTid.load(std::memory_order_relaxed))
    {
        int expected = 4;
        if (fault.compare_exchange_strong(expected, 0))
        {
            ++consumed;
            constexpr char
                proof[] = "[TEST-FAULT] exact writer readAll "
                          "allocation failed once\n";
            ::write(STDERR_FILENO, proof, sizeof(proof) - 1);
            throw std::bad_alloc{};
        }
    }
    return __real__Znwm(bytes);
}