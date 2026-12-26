#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

namespace arena_day35_match_trace
{
enum class Phase : unsigned
{
    ServiceAdmitted,
    ServiceTurn,
    ServicePostAuthority,
    ServiceAuthorityDone,
    ServiceWaitRoom,
    ServiceRoomCleared,
    ServiceReply,
    ServiceFailure,
    AuthorityEnqueue,
    AuthorityPicked,
    AuthorityExpired,
    AuthorityBuild,
    AuthoritySubmit,
    AuthorityCallback,
    JournalBegin,
    JournalEncoded,
    JournalWrote,
    JournalSynced,
    AuthorityClass,
    ServiceKind,
    ReadyIngressBegin,
    ReadyIngressReturn,
    ReadyIngressCommitted,
    ReadyReceipt,
    ReadyApplied,
    QueryFirstImage,
    QueryDeferred,
    QueryUnblocked,
    QueryRosterSizes,
    QueryPhase,
    AuthorityPublished,
    GeneratedCutoff,
    GeneratedCutoffClock,
    PreparedApply,
    AutoAck,
    AutoAckDue,
    ServicePollRuntime,
    AuthorityPumpRuntime,
    ClockAnchor,
    CoIdentity,
    CoEligible,
    CoBlock,
    CoPick,
    CoPickIncarnation,
    CoPickEpoch,
    CoRpcCall,
    CoRpcAdmission,
    CoRpcReceived,
    CoRpcOwnerDelivery,
    CoActivateBaseRejected,
    CoActionQueued,
    CoActionDeadline,
    CoActionSubmit,
    CoActionAdmission,
    CoActionBuild,
    CoActionBuildRevision,
    CoAuthorityResult,
    CoAuthorityAccepted,
    CoAuthorityStatus,
    CoOwnerComplete,
    CoOwnerStatus,
    CoProposalImage,
    CoProposalShape,
    CoProposalCaptureBytes
};

struct Event
{
    std::atomic<bool> ready{false};
    Phase phase{};
    std::int64_t time{};
    std::uint64_t id{}, first{}, second{};
};

// Independent diagnostic ELF. One finite array, no allocations or IO
// on event recording. Only scalar state is written to the private
// test log.
static_assert(sizeof(Event) == 40);
inline std::atomic<std::uint64_t> next{0};
inline std::atomic<bool> enabled{false};
inline std::array<Event, 131072> events{};
inline thread_local std::uint64_t matchDispatch = 0;
inline std::atomic<std::uint64_t> coSlotsUsed{0}, coCoverageDrops{0},
    coSuppressedBlocks{0};

inline void record(
    Phase phase,
    std::uint64_t id = 0,
    std::uint64_t first = 0,
    std::uint64_t second = 0
) noexcept
{
    if (!enabled.load(std::memory_order_relaxed))
        return;
    const auto index = next.fetch_add(1, std::memory_order_relaxed);
    if (index >= events.size())
        return;
    auto& event = events[index];
    event.time = std::chrono::duration_cast<std::chrono::nanoseconds>(
                     std::chrono::steady_clock::now()
                         .time_since_epoch()
    )
                     .count();
    event.phase = phase;
    event.id = id;
    event.first = first;
    event.second = second;
    event.ready.store(true, std::memory_order_release);
}

inline void dump() noexcept
{
    const auto total = next.load(std::memory_order_relaxed);
    for (std::uint64_t i = 0; i < total && i < events.size(); ++i)
    {
        const auto& event = events[i];
        if (!event.ready.load(std::memory_order_acquire))
            continue;
        std::fprintf(
            stderr,
            "day35_match_stage %llu %u %lld %llu %llu %llu\n",
            static_cast<unsigned long long>(i),
            static_cast<unsigned>(event.phase),
            static_cast<long long>(event.time),
            static_cast<unsigned long long>(event.id),
            static_cast<unsigned long long>(event.first),
            static_cast<unsigned long long>(event.second)
        );
    }
    std::fprintf(
        stderr,
        "day35_co_coverage_end %llu %llu %llu\n",
        static_cast<unsigned long long>(
            coSlotsUsed.load(std::memory_order_relaxed)
        ),
        static_cast<unsigned long long>(
            coCoverageDrops.load(std::memory_order_relaxed)
        ),
        static_cast<unsigned long long>(
            coSuppressedBlocks.load(std::memory_order_relaxed)
        )
    );
    std::fprintf(
        stderr,
        "day35_match_stage_end %llu %zu\n",
        static_cast<unsigned long long>(total),
        events.size()
    );
}

inline std::int64_t nanos() noexcept
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               std::chrono::steady_clock::now().time_since_epoch()
    )
        .count();
}

struct Runtime
{
    Phase phase;
    std::int64_t begin;
    explicit Runtime(Phase value) noexcept
        : phase(value)
        , begin(enabled.load(std::memory_order_relaxed) ? nanos() : 0)
    {
    }
    ~Runtime()
    {
        if (begin)
        {
            const auto elapsed = nanos() - begin;
            if (elapsed >= 1'000'000)
                record(
                    phase,
                    0,
                    static_cast<std::uint64_t>(begin),
                    static_cast<std::uint64_t>(elapsed)
                );
        }
    }
};

inline void start() noexcept
{
    // Only the single Lobby owner admits MatchStatus into this
    // observer.
    if (!enabled.load(std::memory_order_relaxed) &&
        std::atexit(dump) == 0)
    {
        enabled.store(true, std::memory_order_relaxed);
        record(
            Phase::ClockAnchor,
            0,
            static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    std::chrono::system_clock::now().time_since_epoch(
                    )
                )
                    .count()
            )
        );
    }
}

struct Dispatch
{
    explicit Dispatch(std::uint64_t id) noexcept
        : previous(matchDispatch)
    {
        matchDispatch = id;
    }
    ~Dispatch()
    {
        matchDispatch = previous;
    }
    std::uint64_t previous;
};
} // namespace arena_day35_match_trace
