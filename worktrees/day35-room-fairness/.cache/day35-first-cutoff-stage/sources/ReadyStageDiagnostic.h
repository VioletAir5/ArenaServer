#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstdint>

namespace arena_day35_ready_trace
{
enum class Phase : unsigned
{
    ServiceAdmitted, ServiceTurn, ServiceIngressBegin, ServiceIngressResult,
    ServiceIngressDone, ServiceReceipt, ServiceApplied, ServiceReply, ServiceFailure,
    AuthorityEnqueue, AuthorityPicked, AuthorityExpired, AuthorityBuild,
    AuthoritySubmit, AuthorityCallback, JournalBegin, JournalEncoded,
    JournalWrote, JournalSynced, WorkerExecute, WorkerProposal,
    ApplyQueued, ApplySubmitted, ApplyComplete, ApplyBuild,
    CoWindowFull, CoHeadBlocked, CoSameRoomBlocked, CoBatchSubmit,
    CoCreditBlocked, AuthorityQueues, EarlyWorkerDispatch, EarlyWorkerReply,
    AuthorityPublished, ServicePollEnter, ServicePollSnapshot, ClockAnchor, FirstCutoffPublished,
    Count
};

struct Event
{
    std::atomic<bool> ready{false};
    Phase phase{};
    std::int64_t time{};
    std::uint64_t id{}, first{}, second{}, third{};
};

// Independent diagnostic ELF. One finite array, no allocations or IO on
// event recording. Only scalar state is written to the private test log.
inline std::atomic<std::uint64_t> next{0};
inline std::atomic<bool> enabled{false};
inline std::array<Event, 262144> events{};
inline thread_local std::uint64_t readyDispatch = 0;

inline void record(Phase phase, std::uint64_t id = 0,
                   std::uint64_t first = 0, std::uint64_t second = 0, std::uint64_t third = 0) noexcept
{
    if (!enabled.load(std::memory_order_relaxed))
        return;
    const auto index = next.fetch_add(1, std::memory_order_relaxed);
    if (index >= events.size())
        return;
    auto& event = events[index];
    event.time = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
    event.phase = phase;
    event.id = id;
    event.first = first;
    event.second = second;
    event.third = third;
    event.ready.store(true, std::memory_order_release);
}

inline void sample(Phase phase, std::uint64_t id = 0, std::uint64_t first = 0,
                   std::uint64_t second = 0, std::uint64_t third = 0) noexcept
{
    if (!enabled.load(std::memory_order_relaxed))
        return;
    thread_local std::array<std::chrono::steady_clock::time_point,
        static_cast<std::size_t>(Phase::Count)> last{};
    const auto now = std::chrono::steady_clock::now();
    auto& current = last[static_cast<std::size_t>(phase)];
    if (now - current >= std::chrono::milliseconds(2))
    {
        current = now;
        record(phase, id, first, second, third);
    }
}
inline void dump() noexcept
{
    const auto total = next.load(std::memory_order_relaxed);
    for (std::uint64_t i = 0; i < total && i < events.size(); ++i)
    {
        const auto& event = events[i];
        if (!event.ready.load(std::memory_order_acquire))
            continue;
        std::fprintf(stderr, "day35_ready_capacity %llu %u %lld %llu %llu %llu %llu\n",
            static_cast<unsigned long long>(i), static_cast<unsigned>(event.phase),
            static_cast<long long>(event.time), static_cast<unsigned long long>(event.id),
            static_cast<unsigned long long>(event.first), static_cast<unsigned long long>(event.second), static_cast<unsigned long long>(event.third));
    }
    std::fprintf(stderr, "day35_ready_capacity_end %llu %zu\n",
                 static_cast<unsigned long long>(total), events.size());
}

inline void start() noexcept
{
    // Only the single Lobby owner admits RoomReady into this observer.
    if (!enabled.load(std::memory_order_relaxed) && std::atexit(dump) == 0)
    {
        enabled.store(true, std::memory_order_relaxed);
        const auto wall = std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::system_clock::now().time_since_epoch()).count();
        record(Phase::ClockAnchor, 0, wall);
    }
}

struct Dispatch
{
    explicit Dispatch(std::uint64_t id) noexcept : previous(readyDispatch)
    {
        readyDispatch = id;
    }
    ~Dispatch() { readyDispatch = previous; }
    std::uint64_t previous;
};
}
