// Cache-only unscored counters. Never installed in production
// headers/ELFs.
#pragma once
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <string_view>
namespace day35_flow_diag
{
using U = std::uint64_t;
enum Phase : unsigned
{
    Start,
    Admit,
    SyncRejected,
    RealDone,
    SyntheticDone,
    WorkerAdmit,
    WorkerFinish,
    Phases
};
enum Method : unsigned
{
    Probe,
    Stage,
    Activate,
    Execute,
    Other,
    Methods
};
enum Hot : unsigned
{
    ViewSeen,
    Progress,
    Recover,
    Prune,
    Cold,
    Active,
    Candidate,
    DataFull,
    Running,
    Retry,
    LaneFull,
    ActivateStale,
    Installed,
    ExecuteNoTick,
    ExecuteEncodeFail,
    Proposal,
    ProposalBad,
    ApplyQueued,
    ApplyBuild,
    ApplyBaseBad,
    ApplyPrefixBad,
    ApplyBuilt,
    ApplyDoneOk,
    ApplyDoneBad,
    WorkerStage,
    WorkerActivate,
    WorkerCompute,
    ViewRebuild,
    Pass,
    PassRequested,
    HotCount
};
struct Meta
{
    std::uint8_t method{Other}, node{2};
    bool selected{false}, synthetic{false};
};
struct Event
{
    U nanos{}, code{}, method{}, node{}, status{}, room{},
        incarnation{}, a{}, b{};
};
struct Slot
{
    std::atomic<unsigned> ready{0};
    Event value;
};
inline std::atomic<bool> enabled{false};
inline std::atomic<U> targetRoom{0}, targetInc{0};
inline std::atomic<U> counts[3][Methods][Phases][14]{};
inline std::atomic<U> hotCounts[HotCount]{};
inline std::atomic<U> health
    [2][4]{}; // probesFalse,ready->false,false->ready,workerChanged
inline std::atomic<U> native
    [3][5]{}; // peeks,logicalFull,physicalFull,maxLogical,maxPhysical
inline std::atomic<U>
    stageEncoding[3]{}; // attempts,logicalFull,physicalAtN
inline std::atomic<U> workers
    [2]
    [4]{}; // maxPhysicalJobs,maxPhysicalPeers,atPhysicalCap,healthCalls
inline std::array<Slot, 64> events{};
inline std::atomic<U>
    eventNext[3]{}; // first16 probe,first16 recovery,first32 HOT
inline thread_local unsigned probeNode = 2;
inline thread_local unsigned destinationNode = 2;
inline unsigned node(std::string_view owner) noexcept
{
    return owner == "room-a" || owner.starts_with("room-a:")   ? 0
           : owner == "room-b" || owner.starts_with("room-b:") ? 1
                                                               : 2;
}
inline unsigned method(std::string_view value) noexcept
{
    return value == "health.ready"    ? Probe
           : value == "room.stage"    ? Stage
           : value == "room.activate" ? Activate
           : value == "room.execute"  ? Execute
                                      : Other;
}
struct Destination
{
    unsigned previous;
    explicit Destination(std::string_view owner) noexcept
        : previous(destinationNode)
    {
        destinationNode = node(owner);
    }
    ~Destination()
    {
        destinationNode = previous;
    }
};
inline bool selected(U room, U inc) noexcept
{
    return enabled.load(std::memory_order_relaxed) &&
           targetRoom.load() == room && targetInc.load() == inc;
}
inline void maximum(std::atomic<U>& out, U value) noexcept
{
    auto old = out.load();
    while (old < value && !out.compare_exchange_weak(old, value))
    {
    };
}
inline void event(
    unsigned group,
    U code,
    U method = Other,
    U n = 2,
    U status = 0,
    U a = 0,
    U b = 0,
    U room = 0,
    U inc = 0
) noexcept
{
    if (!enabled.load())
        return;
    const auto local = eventNext[group].fetch_add(1);
    const U limit = group == 2 ? 32 : 16;
    if (local >= limit)
        return;
    const auto index = (group == 0   ? 0
                        : group == 1 ? 16
                                     : 32) +
                       local;
    auto& slot = events[index];
    slot.value = {
        static_cast<U>(
            std::chrono::duration_cast<std::chrono::nanoseconds>(
                std::chrono::steady_clock::now().time_since_epoch()
            )
                .count()
        ),
        code,
        method,
        n,
        status,
        room ? room : targetRoom.load(),
        inc ? inc : targetInc.load(),
        a,
        b};
    slot.ready.store(2, std::memory_order_release);
}
inline void
hot(unsigned which, U room, U inc, U a = 0, U b = 0) noexcept
{
    if (selected(room, inc))
    {
        hotCounts[which].fetch_add(1);
        event(2, 100 + which, Other, 2, 0, a, b, room, inc);
    }
}
inline void
record(Meta meta, unsigned phase, unsigned status = 0) noexcept
{
    if (!enabled.load())
        return;
    const auto s = status < 13 ? status : 13;
    counts[meta.node < 3 ? meta.node : 2]
          [meta.method < Methods ? meta.method : Other][phase][s]
              .fetch_add(1);
    if (meta.selected)
        event(2, 10 + phase, meta.method, meta.node, status);
}
inline void
peek(unsigned lane, U logical, U physical, U limit) noexcept
{
    if (!enabled.load())
        return;
    native[lane][0].fetch_add(1);
    if (logical >= limit)
        native[lane][1].fetch_add(1);
    if (physical >= limit)
        native[lane][2].fetch_add(1);
    maximum(native[lane][3], logical);
    maximum(native[lane][4], physical);
}
inline void stagePeek(U logical, U physical, U limit) noexcept
{
    if (!enabled.load())
        return;
    stageEncoding[0].fetch_add(1);
    if (logical >= limit)
        stageEncoding[1].fetch_add(1);
    if (physical >= limit)
        stageEncoding[2].fetch_add(1);
}
inline void probe(
    unsigned n, bool before, bool after, bool changed, unsigned status
) noexcept
{
    if (!enabled.load() || n >= 2)
        return;
    if (!after)
        health[n][0].fetch_add(1);
    if (before && !after)
        health[n][1].fetch_add(1);
    if (!before && after)
        health[n][2].fetch_add(1);
    if (changed)
        health[n][3].fetch_add(1);
    if (before != after || status || changed)
        event(0, 1, Probe, n, status, before, after);
}
inline void worker(unsigned n, U jobs, U peers, U cap) noexcept
{
    if (!enabled.load() || n >= 2)
        return;
    maximum(workers[n][0], jobs);
    maximum(workers[n][1], peers);
    if (jobs >= cap)
        workers[n][2].fetch_add(1);
}
inline bool reset(U room, U inc) noexcept
{
    // Caller must be outside io.run, after drained seed, before
    // second Service start. Only one reset per selected diagnostic
    // process avoids reset races.
    if (enabled.load() || !room || !inc)
        return false;
    targetRoom.store(room);
    targetInc.store(inc);
    enabled.store(true);
    return true;
}
inline void dump(const char* phase) noexcept
{
    std::fprintf(
        stderr,
        "FLOW_PHASE %s hot=%llu/%llu\n",
        phase,
        (unsigned long long)targetRoom.load(),
        (unsigned long long)targetInc.load()
    );
    for (unsigned n = 0; n < 3; ++n)
        for (unsigned m = 0; m < Methods; ++m)
            for (unsigned p = 0; p < Phases; ++p)
                for (unsigned s = 0; s < 14; ++s)
                {
                    const auto v = counts[n][m][p][s].load();
                    if (v)
                        std::fprintf(
                            stderr,
                            "FLOW_RPC n=%u m=%u p=%u s=%u "
                            "count=%llu\n",
                            n,
                            m,
                            p,
                            s,
                            (unsigned long long)v
                        );
                }
    for (unsigned i = 0; i < HotCount; ++i)
        if (const auto v = hotCounts[i].load())
            std::fprintf(
                stderr,
                "FLOW_HOT code=%u count=%llu\n",
                i,
                (unsigned long long)v
            );
    for (unsigned n = 0; n < 2; ++n)
        std::fprintf(
            stderr,
            "FLOW_HEALTH n=%u false=%llu down=%llu up=%llu "
            "changed=%llu physicalJobsPeak=%llu "
            "physicalPeersPeak=%llu fullSamples=%llu "
            "healthHandlerCalls=%llu\n",
            n,
            (unsigned long long)health[n][0].load(),
            (unsigned long long)health[n][1].load(),
            (unsigned long long)health[n][2].load(),
            (unsigned long long)health[n][3].load(),
            (unsigned long long)workers[n][0].load(),
            (unsigned long long)workers[n][1].load(),
            (unsigned long long)workers[n][2].load(),
            (unsigned long long)workers[n][3].load()
        );
    for (unsigned n = 0; n < 3; ++n)
        std::fprintf(
            stderr,
            "FLOW_NATIVE lane=%u peeks=%llu logicalFull=%llu "
            "physicalFull=%llu maxLogical=%llu maxPhysical=%llu\n",
            n,
            (unsigned long long)native[n][0].load(),
            (unsigned long long)native[n][1].load(),
            (unsigned long long)native[n][2].load(),
            (unsigned long long)native[n][3].load(),
            (unsigned long long)native[n][4].load()
        );
    std::fprintf(
        stderr,
        "FLOW_STAGE beforeEncode=%llu logicalFull=%llu "
        "physicalAtN=%llu\n",
        (unsigned long long)stageEncoding[0].load(),
        (unsigned long long)stageEncoding[1].load(),
        (unsigned long long)stageEncoding[2].load()
    );
    for (unsigned i = 0; i < events.size(); ++i)
        if (events[i].ready.load(std::memory_order_acquire) == 2)
        {
            const auto& e = events[i].value;
            std::fprintf(
                stderr,
                "FLOW_EVENT slot=%u mono=%llu code=%llu method=%llu "
                "node=%llu status=%llu room=%llu/%llu a=%llu "
                "b=%llu\n",
                i,
                (unsigned long long)e.nanos,
                (unsigned long long)e.code,
                (unsigned long long)e.method,
                (unsigned long long)e.node,
                (unsigned long long)e.status,
                (unsigned long long)e.room,
                (unsigned long long)e.incarnation,
                (unsigned long long)e.a,
                (unsigned long long)e.b
            );
        }
}
} // namespace day35_flow_diag
extern "C" inline int ArenaDay35FlowReset(
    std::uint64_t room, std::uint64_t incarnation
) noexcept
{
    return day35_flow_diag::reset(room, incarnation);
}
extern "C" inline void ArenaDay35FlowRead(const char* phase) noexcept
{
    day35_flow_diag::dump(phase);
}
