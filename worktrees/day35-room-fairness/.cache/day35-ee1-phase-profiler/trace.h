#pragma once
// Private diagnostic only: no production header or public object
// layout changes.
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

#include <array>
#include <atomic>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <limits>
#include <string_view>

namespace day35trace
{
constexpr std::uint32_t capacity = 524288;
constexpr std::uint32_t invalidIndex = UINT32_MAX;
enum Kind : std::uint64_t
{
    AhWhole = 1,
    AhMode,
    AhShape,
    AhScheduled,
    AhWorking,
    AhBuilders,
    AhAdvanceCutoffs,
    AhFreeze,
    AhEncode,
    AhAdmit,
    AhCallback,
    AhOutcome,
    AhContext,
    AhStore,
    AhCallbackTail,
    AhAfterCanonicalSchedule,
    AhJobKinds,
    AhMaintenance,
    AhEligibility,
    AhBytes,
    AhCandidateShape,
    AhCoreEncode,
    AhMetaEncode,
    AhIngressPlan,
    AhWrittenDomainBytes,
    JournalEnqueue = 30,
    JournalQueue,
    JournalPrepare,
    JournalWrite,
    JournalSync,
    JournalPublish,
    JournalDeliveryQueue,
    JournalDeliver,
    JournalOutcome,
    JournalCompact,
    AhQueueMaintenance = 41,
    AhEligibilityCall,
    AhMigrationPlan,
    AhImageProjection,
    AhMetadataValidation
};
struct Stamp
{
    std::uint64_t wall{}, cpu{};
};
struct Row
{
    std::uint64_t kind{}, transaction{}, journal{}, job{}, revision{};
    std::uint64_t wallBegin{}, wallEnd{}, cpuBegin{}, cpuEnd{}, pid{},
        tid{};
    std::uint64_t arg0{}, arg1{};
};
static_assert(sizeof(Row) == 13 * sizeof(std::uint64_t));
struct Instance
{
    std::atomic<bool> ready{false}, closed{false};
    std::uint64_t id{}, api{}, state{};
    char directory[512]{};
    std::atomic<std::uint64_t> conflicts{0}, rejected{0},
        ioFailures{0};
};
struct Storage
{
    std::array<Row, capacity> rows{};
    std::array<std::atomic<bool>, capacity> ready{};
    std::array<Instance, 32> instances{};
    std::atomic<std::uint64_t> used{0}, overflow{0}, errors{0};
    std::atomic<std::uint64_t> nextTransaction{0}, nextJob{0},
        instanceCount{0};
    std::atomic<std::uint64_t> linkCollisions{0};
    std::atomic<bool> barrierSeen{false}, physicalClosed{false};
    ~Storage() noexcept;
};
inline Storage storage;
static_assert(sizeof(Storage) < 64ULL * 1024 * 1024);
struct Thread
{
    std::uint64_t pid{static_cast<std::uint64_t>(::getpid())};
    std::uint64_t tid{
        static_cast<std::uint64_t>(::syscall(SYS_gettid))};
    std::uint64_t transaction{}, depth{}, entered{};
};
inline thread_local Thread thread;
inline Stamp stamp() noexcept
{
    timespec wall{}, cpu{};
    if (::clock_gettime(CLOCK_MONOTONIC, &wall) != 0 ||
        ::clock_gettime(CLOCK_THREAD_CPUTIME_ID, &cpu) != 0)
        storage.errors.fetch_add(1, std::memory_order_relaxed);
    return {
        static_cast<std::uint64_t>(wall.tv_sec) * 1000000000ULL +
            static_cast<std::uint64_t>(wall.tv_nsec),
        static_cast<std::uint64_t>(cpu.tv_sec) * 1000000000ULL +
            static_cast<std::uint64_t>(cpu.tv_nsec)};
}
inline std::uint32_t emit(Row row) noexcept
{
    row.pid = thread.pid;
    row.tid = thread.tid;
    const auto index = storage.used.fetch_add(
        1,
        std::memory_order_relaxed
    );
    if (index >= capacity)
    {
        storage.overflow.fetch_add(1, std::memory_order_relaxed);
        return invalidIndex;
    }
    storage.rows[index] = row;
    storage.ready[index].store(true, std::memory_order_release);
    return static_cast<std::uint32_t>(index);
}
inline void point(
    Kind kind,
    std::uint64_t transaction,
    std::uint64_t revision = 0,
    std::uint64_t arg0 = 0,
    std::uint64_t arg1 = 0
) noexcept
{
    const auto now = stamp();
    emit(
        {kind,
         transaction,
         0,
         0,
         revision,
         now.wall,
         now.wall,
         now.cpu,
         now.cpu,
         0,
         0,
         arg0,
         arg1}
    );
}
inline std::uint64_t newTransaction() noexcept
{
    return storage.nextTransaction.fetch_add(
               1,
               std::memory_order_relaxed
           ) +
           1;
}
struct Context
{
    std::uint64_t previous{}, transaction{}, depth{};
    explicit Context(std::uint64_t id) noexcept
        : previous(thread.transaction)
        , transaction(id)
        , depth(thread.depth)
    {
        ++thread.entered;
        ++thread.depth;
        thread.transaction = id;
        point(AhContext, id, 0, previous, thread.depth);
    }
    ~Context() noexcept
    {
        thread.transaction = previous;
        thread.depth = depth;
    }
};
struct EligibilityCall
{
    std::uint64_t transaction{}, revision{}, allowPending{};
    const std::uint64_t& reason;
    ~EligibilityCall() noexcept
    {
        point(
            AhEligibilityCall,
            transaction,
            revision,
            allowPending,
            reason
        );
    }
};
struct Span
{
    Kind kind{};
    std::uint64_t transaction{}, journal{}, job{}, revision{};
    std::uint64_t arg{}, entered{};
    Stamp begin{};
    bool active{false};
    Span() noexcept = default;
    Span(
        Kind k,
        std::uint64_t tx,
        std::uint64_t rev = 0,
        std::uint64_t j = 0,
        std::uint64_t work = 0,
        std::uint64_t a = 0
    ) noexcept
    {
        start(k, tx, rev, j, work, a);
    }
    void start(
        Kind k,
        std::uint64_t tx,
        std::uint64_t rev = 0,
        std::uint64_t j = 0,
        std::uint64_t work = 0,
        std::uint64_t a = 0
    ) noexcept
    {
        finish();
        if (!tx && (k < JournalEnqueue || k > JournalCompact))
            return;
        kind = k;
        transaction = tx;
        revision = rev;
        journal = j;
        job = work;
        arg = a;
        entered = thread.entered;
        begin = stamp();
        active = true;
    }
    void finish() noexcept
    {
        if (!active)
            return;
        const auto end = stamp();
        active = false;
        if (end.wall < begin.wall || end.cpu < begin.cpu)
            storage.errors.fetch_add(1, std::memory_order_relaxed);
        emit(
            {kind,
             transaction,
             journal,
             job,
             revision,
             begin.wall,
             end.wall,
             begin.cpu,
             end.cpu,
             0,
             0,
             arg,
             thread.entered - entered}
        );
    }
    ~Span() noexcept
    {
        finish();
    }
};
inline void markPhysicalClosed(bool value) noexcept
{
    storage.physicalClosed.store(value, std::memory_order_release);
    storage.barrierSeen.store(true, std::memory_order_release);
}
inline std::uint64_t registerJournal(
    const void* api,
    const void* state,
    std::string_view directory,
    std::size_t maxPending
) noexcept
{
    const auto index = storage.instanceCount.fetch_add(
        1,
        std::memory_order_relaxed
    );
    if (index >= storage.instances.size())
    {
        storage.errors.fetch_add(1, std::memory_order_relaxed);
        return 0;
    }
    auto& value = storage.instances[index];
    value.id = index + 1;
    value.api = reinterpret_cast<std::uintptr_t>(api);
    value.state = reinterpret_cast<std::uintptr_t>(state);
    if (directory.size() >= sizeof(value.directory) ||
        maxPending > 4096)
        storage.errors.fetch_add(1, std::memory_order_relaxed);
    const auto length = directory.size() < sizeof(value.directory) - 1
                            ? directory.size()
                            : sizeof(value.directory) - 1;
    std::memcpy(value.directory, directory.data(), length);
    value.directory[length] = '\0';
    value.ready.store(true, std::memory_order_release);
    return value.id;
}
inline Instance* instance(std::uint64_t id) noexcept
{
    if (!id || id > storage.instances.size())
    {
        storage.errors.fetch_add(1, std::memory_order_relaxed);
        return nullptr;
    }
    return &storage.instances[id - 1];
}
inline void
journalIncrement(std::uint64_t id, unsigned counter) noexcept
{
    if (auto* value = instance(id))
    {
        auto& selected = counter == 0   ? value->conflicts
                         : counter == 1 ? value->rejected
                                        : value->ioFailures;
        selected.fetch_add(1, std::memory_order_relaxed);
    }
}
inline void journalClosed(
    std::uint64_t id,
    std::uint64_t conflicts,
    std::uint64_t rejected,
    std::uint64_t ioFailures
) noexcept
{
    if (auto* value = instance(id))
    {
        value->conflicts.store(conflicts, std::memory_order_relaxed);
        value->rejected.store(rejected, std::memory_order_relaxed);
        value->ioFailures.store(
            ioFailures,
            std::memory_order_relaxed
        );
        value->closed.store(true, std::memory_order_release);
    }
}
struct JobInfo
{
    std::uint64_t transaction{}, journal{}, job{}, revision{},
        enqueue{};
    std::uint32_t index{invalidIndex};
};
inline JobInfo jobInfo(std::uint32_t index) noexcept
{
    if (index == invalidIndex)
        return {};
    if (index >= capacity ||
        !storage.ready[index].load(std::memory_order_acquire))
    {
        storage.errors.fetch_add(1, std::memory_order_relaxed);
        return {};
    }
    const auto& row = storage.rows[index];
    if (row.kind != JournalEnqueue)
    {
        storage.errors.fetch_add(1, std::memory_order_relaxed);
        return {};
    }
    return {
        row.transaction,
        row.journal,
        row.job,
        row.revision,
        row.wallEnd,
        index};
}
struct QueueLinks
{
    std::array<std::uint32_t, 4096> rows{};
    std::size_t head{}, size{};
    bool disabled{false};
    void push(std::uint64_t journal, std::uint64_t revision) noexcept
    {
        // Called only after the actual queue push succeeded, under
        // its gate.
        if (disabled)
            return;
        if (size == rows.size())
        {
            disabled = true;
            size = 0;
            storage.linkCollisions.fetch_add(
                1,
                std::memory_order_relaxed
            );
            storage.errors.fetch_add(1, std::memory_order_relaxed);
            return;
        }
        const auto now = stamp();
        const auto job = storage.nextJob.fetch_add(
                             1,
                             std::memory_order_relaxed
                         ) +
                         1;
        rows[(head + size) % rows.size()] = emit(
            {JournalEnqueue,
             thread.transaction,
             journal,
             job,
             revision,
             now.wall,
             now.wall,
             now.cpu,
             now.cpu,
             0,
             0,
             revision == UINT64_MAX ? UINT64_MAX : revision + 1,
             0}
        );
        ++size;
    }
    JobInfo pop() noexcept
    {
        if (disabled)
            return {};
        if (!size)
        {
            disabled = true;
            storage.linkCollisions.fetch_add(
                1,
                std::memory_order_relaxed
            );
            storage.errors.fetch_add(1, std::memory_order_relaxed);
            return {};
        }
        const auto index = rows[head];
        head = (head + 1) % rows.size();
        --size;
        return jobInfo(index);
    }
};
// At most 32 registered live instances, each with 4096 pending
// deliveries. The two extra scalar post captures plus each fixed FIFO
// also fit this bound.
static_assert(
    sizeof(Storage) + 32ULL * (sizeof(QueueLinks) + 4096ULL * 16) <
    64ULL * 1024 * 1024
);
inline void
waitRow(Kind kind, const JobInfo& info, std::uint64_t start) noexcept
{
    const auto now = stamp();
    emit(
        {kind,
         info.transaction,
         info.journal,
         info.job,
         info.revision,
         start,
         now.wall,
         0,
         0,
         0,
         0,
         0,
         0}
    );
}
inline void
jobOutcome(const JobInfo& info, std::uint64_t result) noexcept
{
    const auto now = stamp();
    emit(
        {JournalOutcome,
         info.transaction,
         info.journal,
         info.job,
         info.revision,
         now.wall,
         now.wall,
         now.cpu,
         now.cpu,
         0,
         0,
         result,
         0}
    );
}
template <class Writes>
inline void candidateBytes(
    std::uint64_t tx,
    std::uint64_t revision,
    std::size_t core,
    std::size_t meta,
    const Writes& writes
) noexcept
{
    std::uint64_t bytes = 4, coreWritten = 0, metaWritten = 0;
    for (const auto& value : writes)
    {
        const auto amount = std::uint64_t{9} + value.key.size() +
                            (value.value ? value.value->size() : 0);
        if (amount > UINT64_MAX - bytes)
        {
            storage.errors.fetch_add(1, std::memory_order_relaxed);
            bytes = UINT64_MAX;
            break;
        }
        bytes += amount;
        if (value.value && value.key == "authority/core")
            coreWritten = value.value->size();
        if (value.value && value.key == "authority/meta")
            metaWritten = value.value->size();
    }
    point(
        AhWrittenDomainBytes,
        tx,
        revision,
        coreWritten,
        metaWritten
    );
    point(AhBytes, tx, revision, core, meta);
    point(AhCandidateShape, tx, revision, writes.size(), bytes);
}
inline Storage::~Storage() noexcept
{
    const auto count = used.load(std::memory_order_acquire);
    const auto limit = count < capacity ? count : capacity;
    std::uint64_t unready = 0, unclosed = 0;
    for (std::uint64_t i = 0; i < limit; ++i)
        if (!ready[i].load(std::memory_order_acquire))
            ++unready;
    std::fprintf(
        stderr,
        "[DEBUG-DAY35-EE1] D35_TRACE_HEADER schema=3 row_fields=15 "
        "numeric_fields=13 memory_bytes=%zu capacity=%u\n",
        sizeof(Storage),
        capacity
    );
    for (const auto& value : instances)
        if (value.ready.load(std::memory_order_acquire))
        {
            if (!value.closed.load(std::memory_order_acquire))
                ++unclosed;
            std::fprintf(
                stderr,
                "[DEBUG-DAY35-EE1] D35_JOURNAL %llu %llu %llu %u "
                "%llu %llu %llu %s\n",
                (unsigned long long)value.id,
                (unsigned long long)value.api,
                (unsigned long long)value.state,
                (unsigned)value.closed.load(),
                (unsigned long long)value.conflicts.load(),
                (unsigned long long)value.rejected.load(),
                (unsigned long long)value.ioFailures.load(),
                value.directory
            );
        }
    for (std::uint64_t i = 0; i < limit; ++i)
        if (ready[i].load(std::memory_order_acquire))
        {
            const auto& r = rows[i];
            std::fprintf(
                stderr,
                "[DEBUG-DAY35-EE1] D35_ROW %llu %llu %llu %llu %llu "
                "%llu %llu %llu %llu %llu %llu %llu %llu\n",
                (unsigned long long)r.kind,
                (unsigned long long)r.transaction,
                (unsigned long long)r.journal,
                (unsigned long long)r.job,
                (unsigned long long)r.revision,
                (unsigned long long)r.wallBegin,
                (unsigned long long)r.wallEnd,
                (unsigned long long)r.cpuBegin,
                (unsigned long long)r.cpuEnd,
                (unsigned long long)r.pid,
                (unsigned long long)r.tid,
                (unsigned long long)r.arg0,
                (unsigned long long)r.arg1
            );
        }
    std::fprintf(
        stderr,
        "[DEBUG-DAY35-EE1] D35_TRACE_FOOTER schema=3 rows=%llu "
        "overflow=%llu errors=%llu unready=%llu unclosed=%llu "
        "link_collision=%llu helper_barrier_hook=UNAVAILABLE "
        "external_barrier_required=1 pid=%llu tid=%llu\n",
        (unsigned long long)limit,
        (unsigned long long)overflow.load(),
        (unsigned long long)errors.load(),
        (unsigned long long)unready,
        (unsigned long long)unclosed,
        (unsigned long long)linkCollisions.load(),
        (unsigned long long)thread.pid,
        (unsigned long long)thread.tid
    );
}
} // namespace day35trace
