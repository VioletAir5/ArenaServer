/** @file
 * @brief Measures one actual Boost timer heap without an executor or
 * resources.
 */
#include <dlfcn.h>
#include <malloc.h>

#include <array>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <memory>
#include <new>
#include <ratio>
#include <type_traits>

#include <boost/asio/detail/chrono_time_traits.hpp>
#include <boost/asio/detail/op_queue.hpp>
#include <boost/asio/detail/timer_queue.hpp>
#include <boost/asio/detail/wait_op.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/wait_traits.hpp>

#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observer-allocation-probe-v2/allocation_probe.h"

namespace
{
using Clock = std::chrono::steady_clock;
using Timer = boost::asio::steady_timer;
using Traits = boost::asio::detail::
    chrono_time_traits<Clock, Timer::traits_type>;
using Queue = boost::asio::detail::timer_queue<Traits>;
using Entry = Queue::heap_entry;
using Data = Queue::per_timer_data;
using WaitOp = boost::asio::detail::wait_op;
using Operation = boost::asio::detail::operation;
using Pending = boost::asio::detail::op_queue<Operation>;

static_assert(std::is_same_v<Timer::clock_type, Clock>);
static_assert(std::is_same_v<
              Timer::traits_type,
              boost::asio::wait_traits<Clock>>);
static_assert(std::is_same_v<Timer::time_point, Traits::time_type>);
static_assert(std::ratio_equal_v<Clock::period, std::nano>);
static_assert(sizeof(Clock::time_point) == 8);
static_assert(sizeof(void*) == 8);
static_assert(sizeof(Entry) == 16);
static_assert(alignof(Entry) == 8);
static_assert(sizeof(WaitOp) % alignof(WaitOp) == 0);

constexpr std::size_t baseline = 2048, privateTimers = 5;
constexpr std::size_t maximum = 2719, rowLimit = 32;
constexpr std::uint32_t heapTag = 1;

/// The actual Boost objects occupy fixed instrumentation storage,
/// never heap.
std::array<Data, maximum> timerData;
alignas(WaitOp
) std::array<std::byte, sizeof(WaitOp) * maximum> waitStorage;
std::array<bool, maximum> constructed{}, destroyed{}, enqueued{};
std::size_t constructions{}, queued{}, destructions{},
    orphanDestructions{};
unsigned failures{};

struct Api
{
    decltype(&arena_probe_reset) reset{};
    decltype(&arena_probe_enable) enable{};
    decltype(&arena_probe_tag) tag{};
    decltype(&arena_probe_snapshot) snapshot{};
    decltype(&arena_probe_containing) containing{};
    decltype(&arena_probe_id_live) idLive{};
} api;

struct Row
{
    const char* phase{};
    std::size_t entries{}, capacity{}, destroyedOps{};
    ArenaProbeAllocation allocation{};
    std::uint64_t previousId{};
    bool previousFreed{};
    ArenaProbeSnapshot snapshot{};
};
std::array<Row, rowLimit> rows;
std::size_t rowCount{};

void check(bool value) noexcept
{
    if (!value)
        ++failures;
}

WaitOp* operationAt(std::size_t index) noexcept
{
    return std::launder(reinterpret_cast<WaitOp*>(
        waitStorage.data() + index * sizeof(WaitOp)
    ));
}

/** @brief Destroys only an actual placement-constructed wait_op in
 * BSS. */
void destroyWait(
    void* owner,
    Operation* operation,
    const boost::system::error_code& error,
    std::size_t bytes
) noexcept
{
    check(!owner && !error && !bytes);
    auto* wait = static_cast<WaitOp*>(operation);
    const auto begin = reinterpret_cast<std::uintptr_t>(
        waitStorage.data()
    );
    const auto address = reinterpret_cast<std::uintptr_t>(wait);
    if (address < begin || address - begin >= waitStorage.size() ||
        (address - begin) % sizeof(WaitOp))
    {
        check(false);
        return;
    }
    const auto index = (address - begin) / sizeof(WaitOp);
    if (!constructed[index] || destroyed[index])
    {
        check(false);
        return;
    }
    check(!wait->ec_);
    destroyed[index] = true;
    ++destructions;
    // No delete/free: this is the real Boost type in fixed BSS
    // storage.
    wait->~wait_op();
}

void record(
    const char* phase,
    const Queue* queue,
    const ArenaProbeAllocation& allocation = {},
    std::uint64_t previous = 0,
    bool previousFreed = false
) noexcept
{
    if (rowCount == rows.size())
    {
        check(false);
        return;
    }
    auto& row = rows[rowCount++];
    row.phase = phase;
    row.entries = queue ? queue->heap_.size() : 0;
    row.capacity = queue ? queue->heap_.capacity() : 0;
    row.destroyedOps = destructions;
    row.allocation = allocation;
    row.previousId = previous;
    row.previousFreed = previousFreed;
    api.snapshot(&row.snapshot);
    check(!row.snapshot.flags);
}

ArenaProbeAllocation allocationOf(const Queue& queue) noexcept
{
    ArenaProbeAllocation result{};
    check(!queue.heap_.empty() && queue.heap_.data());
    if (!api.containing(queue.heap_.data(), &result))
    {
        check(false);
        return result;
    }
    check(
        result.base ==
            reinterpret_cast<std::uintptr_t>(queue.heap_.data()) &&
        result.requested == queue.heap_.capacity() * sizeof(Entry) &&
        result.tag == heapTag && result.usable >= result.requested &&
        result.usable ==
            ::malloc_usable_size(reinterpret_cast<void*>(result.base))
    );
    return result;
}

bool load() noexcept
{
#define LOAD(field, name)                                            \
    api.field = reinterpret_cast<decltype(api.field)>(               \
        ::dlsym(RTLD_DEFAULT, name)                                  \
    )
    LOAD(reset, "arena_probe_reset");
    LOAD(enable, "arena_probe_enable");
    LOAD(tag, "arena_probe_tag");
    LOAD(snapshot, "arena_probe_snapshot");
    LOAD(containing, "arena_probe_containing");
    LOAD(idLive, "arena_probe_id_live");
#undef LOAD
    return api.reset && api.enable && api.tag && api.snapshot &&
           api.containing && api.idLive;
}

/** @brief Empties the real queue and destroys every queued operation
 * once. */
void drain(Queue& queue) noexcept
{
    Pending pending;
    queue.get_all_timers(pending);
    check(queue.empty() && queue.heap_.empty());
    while (auto* operation = pending.front())
    {
        pending.pop();
        operation->destroy();
    }
    // An allocation failure may leave the last constructed operation
    // unqueued.
    for (std::size_t index = 0; index < constructions; ++index)
        if (!destroyed[index])
        {
            check(!enqueued[index]);
            ++orphanDestructions;
            operationAt(index)->destroy();
        }
    check(destructions == constructions);
}

void run() noexcept
{
    ArenaProbeAllocation last{};
    {
        Queue queue;
        record("empty", &queue);
        try
        {
            check(
                Traits::add(
                    Clock::time_point::max(),
                    Clock::duration{1}
                ) == Clock::time_point::max()
            );
            for (std::size_t index = 0; index < maximum; ++index)
            {
                auto* operation = ::new (static_cast<void*>(
                    waitStorage.data() + index * sizeof(WaitOp)
                )) WaitOp(&destroyWait);
                constructed[index] = true;
                ++constructions;
                const auto oldCapacity = queue.heap_.capacity();
                queue.enqueue_timer(
                    Clock::time_point::max(),
                    timerData[index],
                    operation
                );
                enqueued[index] = true;
                ++queued;
                const auto count = index + 1;
                check(queue.heap_.size() == count);
                const bool growth = queue.heap_.capacity() !=
                                    oldCapacity;
                const bool selected = count == baseline ||
                                      (count > baseline &&
                                       count <= baseline +
                                                    privateTimers) ||
                                      count ==
                                          maximum - privateTimers ||
                                      count == maximum;
                if (!growth && !selected)
                    continue;
                const auto previous = last.id;
                const auto next = allocationOf(queue);
                const bool freed = previous && growth &&
                                   !api.idLive(previous);
                if (growth)
                {
                    check(
                        queue.heap_.capacity() ==
                        (oldCapacity ? oldCapacity * 2 : 1)
                    );
                    check(next.id != previous);
                    if (previous)
                        check(freed);
                }
                else
                    check(next.id == previous);
                last = next;
                record(
                    count == baseline ? "baseline-2048"
                    : count > baseline &&
                            count <= baseline + privateTimers
                        ? "private-added"
                    : count == maximum - privateTimers
                        ? "max-main-2714"
                    : count == maximum ? "max-total-2719"
                                       : "capacity-growth",
                    &queue,
                    next,
                    previous,
                    freed
                );
                const auto& snapshot = rows[rowCount - 1].snapshot;
                check(snapshot.total.count_live == 1);
                check(
                    snapshot.total.requested_live == next.requested
                );
                check(snapshot.total.usable_live == next.usable);
                if (count == baseline)
                    check(
                        next.requested == 32768 &&
                        queue.heap_.capacity() == 2048
                    );
                if (count == baseline + 1)
                    check(
                        next.requested == 65536 &&
                        queue.heap_.capacity() == 4096
                    );
            }
            check(
                queued == maximum && queue.heap_.capacity() == 4096
            );
        }
        catch (...)
        {
            check(false);
        }
        drain(queue);
        record("drained-vector-retained", &queue, last);
        check(api.idLive(last.id));
        check(queued == maximum && !orphanDestructions);
    }
    record("queue-destroyed", nullptr);
    const auto& end = rows[rowCount - 1].snapshot;
    check(
        !end.total.count_live && !end.total.requested_live &&
        !end.total.usable_live && !api.idLive(last.id)
    );
    check(end.total.requested_peak == 98304);
    check(end.total.allocations == 13 && end.total.frees == 13);
    check(constructions == maximum && destructions == maximum);
}

void output() noexcept
{
    Dl_info tracer{};
    check(
        ::dladdr(reinterpret_cast<void*>(api.reset), &tracer) &&
        tracer.dli_fname
    );
    std::printf(
        "{\"scope\":\"actual Boost timer_queue unit only\","
        "\"failures\":%u,\"heap_entry_bytes\":%zu,"
        "\"wait_op_bytes\":%zu,\"per_timer_data_bytes\":%zu,"
        "\"constructed\":%zu,\"queued\":%zu,\"destroyed\":%zu,"
        "\"orphan_destroyed\":%zu,\"timer_storage_bss_bytes\":%zu,"
        "\"wait_storage_bss_bytes\":%zu,\"rows_bss_bytes\":%zu,"
        "\"tracer_dso\":\"%s\",\"combined_2MiB_verdict\":null}\n",
        failures,
        sizeof(Entry),
        sizeof(WaitOp),
        sizeof(Data),
        constructions,
        queued,
        destructions,
        orphanDestructions,
        sizeof(timerData),
        sizeof(waitStorage),
        sizeof(rows),
        tracer.dli_fname ? tracer.dli_fname : "MISSING"
    );
    for (std::size_t index = 0; index < rowCount; ++index)
    {
        const auto& row = rows[index];
        std::printf(
            "{\"phase\":\"%s\",\"entries\":%zu,\"capacity\":%zu,"
            "\"allocation_id\":%llu,\"requested\":%llu,\"usable\":%"
            "llu,"
            "\"previous_id\":%llu,\"previous_freed\":%s,"
            "\"destroyed_ops\":%zu,\"flags\":%llu,"
            "\"live_allocations\":%llu,\"requested_live\":%llu,"
            "\"usable_live\":%llu,\"requested_peak\":%llu,"
            "\"usable_peak\":%llu}\n",
            row.phase,
            row.entries,
            row.capacity,
            (unsigned long long)row.allocation.id,
            (unsigned long long)row.allocation.requested,
            (unsigned long long)row.allocation.usable,
            (unsigned long long)row.previousId,
            row.previousFreed ? "true" : "false",
            row.destroyedOps,
            (unsigned long long)row.snapshot.flags,
            (unsigned long long)row.snapshot.total.count_live,
            (unsigned long long)row.snapshot.total.requested_live,
            (unsigned long long)row.snapshot.total.usable_live,
            (unsigned long long)row.snapshot.total.requested_peak,
            (unsigned long long)row.snapshot.total.usable_peak
        );
    }
}
} // namespace

int main()
{
    if (!load())
        return 2;
    ArenaProbeSnapshot bootstrap{};
    api.snapshot(&bootstrap);
    check(
        bootstrap.version == 1 && !bootstrap.enabled &&
        !bootstrap.flags &&
        bootstrap.registry_capacity == ARENA_PROBE_RECORDS
    );
    if (!api.reset())
        return 2;
    api.tag(heapTag);
    api.enable(1);
    run();
    api.enable(0);
    output();
    return failures ? 1 : 0;
}
