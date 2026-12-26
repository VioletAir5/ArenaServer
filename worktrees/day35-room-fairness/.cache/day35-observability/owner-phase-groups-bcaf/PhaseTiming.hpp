/** @file @brief CACHE-ONLY bounded owner CPU timing, never a SLO
 * probe. */
#pragma once
#include <array>
#include <atomic>
#include <cerrno>
#include <cstdint>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <limits>

extern "C" std::uint64_t
day35_authority_phase_variant_marker() noexcept;
extern "C" std::uint64_t
day35_coordinator_phase_variant_marker() noexcept;
extern "C" std::uint64_t day35_worker_owner_groups_variant_marker() noexcept;
extern "C" std::uint64_t day35_archiver_owner_groups_variant_marker() noexcept;
extern "C" std::uint64_t day35_store_owner_groups_variant_marker() noexcept;
namespace arena::day35_phase
{
enum class Phase : unsigned
{
    AuthorityNonRoomTransaction,
    AuthorityRoomTransaction,
    FreezeRooms,
    ProjectImages,
    ValidMetadata,
    CompleteScheduling,
    CoordinatorPass,
    CoordinatorSchedule,
    CoordinatorEligible,
    CoordinatorFlush,
    Count
};
inline constexpr const char* phaseNames[] = {
    "authority.non_room_transaction",
    "authority.room_transaction",
    "authority.freeze_rooms",
    "authority.project_images",
    "authority.valid_metadata",
    "authority.complete_scheduling",
    "coordinator.pass",
    "coordinator.schedule",
    "coordinator.eligible.sampled_1_in_64",
    "coordinator.flush"};
enum class Counter : unsigned
{
    GateEntered,
    Maintenance,
    CorePolicy,
    RegistryDue,
    QueueRetention,
    TransportDue,
    ReceiptDue,
    PendingDue,
    SettlementDue,
    GateAccepted,
    NonTypedJob,
    MaintenanceNoop,
    EligibleDuplicate,
    EligibleCapacity,
    EligibleRetry,
    EligibleToken,
    EligibleAccepted,
    EligibleRunningSum,
    EligibleRunningMax,
    Count
};
inline constexpr const char* counterNames[] = {
    "gate.entered",
    "gate.reject.maintenance",
    "gate.reject.core_policy",
    "gate.reject.registry_expiry_or_grace",
    "gate.reject.queue_retention",
    "gate.reject.transport_due",
    "gate.reject.receipt_due",
    "gate.reject.pending_due",
    "gate.reject.settlement_due",
    "gate.accepted",
    "transaction.non_typed_job",
    "transaction.maintenance_noop",
    "eligible.reject.duplicate",
    "eligible.reject.capacity",
    "eligible.reject.retry",
    "eligible.reject.token",
    "eligible.accepted",
    "eligible.running_size_sum",
    "eligible.running_size_max"};
struct Metrics
{
    std::atomic<std::uint64_t> calls{0}, timedSamples{0}, wall{0},
        cpu{0}, maxWall{0}, maxCpu{0}, clockFailures{0};
};
inline std::array<Metrics, static_cast<unsigned>(Phase::Count)>
    metrics{};
inline std::array<
    std::atomic<std::uint64_t>,
    static_cast<unsigned>(Counter::Count)>
    counters{};
inline std::atomic<std::uint64_t> overflowFlags{0};
/** Data-only boundary probes; enum statuses 0..12 plus OTHER. */
enum class DataStage : unsigned
{
    Admission, Completion, ActionTrue, ActionFalse, Count
};
inline constexpr unsigned dataStatusSlots = 14;
inline constexpr const char* dataStageNames[] = {
    "synchronous_admission", "accepted_rpc_owner_completion",
    "action_complete_true", "action_complete_false"};
inline constexpr const char* dataStatusNames[] = {
    "OK", "INVALID_ARGUMENT", "NOT_FOUND", "UNAVAILABLE", "OVERLOADED",
    "DEADLINE_EXCEEDED", "CANCELLED", "CONFLICT", "INTERNAL",
    "OUTCOME_UNKNOWN", "UNAUTHENTICATED", "INCOMPATIBLE_VERSION",
    "CALL_CYCLE", "OTHER"};
inline std::array<std::array<std::atomic<std::uint64_t>, dataStatusSlots>,
    static_cast<unsigned>(DataStage::Count)> dataStatuses{};
inline std::atomic<std::uint64_t> dataDoneFalse{0};
inline std::uint64_t closedRejected = 0;

inline void
add(std::atomic<std::uint64_t>& target, std::uint64_t value) noexcept
{
    const auto old = target.fetch_add(
        value,
        std::memory_order_relaxed
    );
    if (value > std::numeric_limits<std::uint64_t>::max() - old)
        overflowFlags.store(1, std::memory_order_relaxed);
}
inline void dataStatus(DataStage stage, int status) noexcept
{
    const auto slot = status >= 0 && status <= 12
                          ? static_cast<unsigned>(status) : 13;
    add(dataStatuses[static_cast<unsigned>(stage)][slot], 1);
}
inline void maximum(
    std::atomic<std::uint64_t>& target, std::uint64_t value
) noexcept
{
    auto old = target.load(std::memory_order_relaxed);
    while (old < value && !target.compare_exchange_weak(
                              old,
                              value,
                              std::memory_order_relaxed
                          ))
    {
    }
}
inline void count(Counter id, std::uint64_t value = 1) noexcept
{
    add(counters[static_cast<unsigned>(id)], value);
}
inline bool reject(Counter id, bool value) noexcept
{
    if (value)
        count(id);
    return value;
}
inline bool allTyped(bool value) noexcept
{
    if (!value)
        count(Counter::NonTypedJob);
    return value;
}
inline bool clockNanos(clockid_t id, std::uint64_t& value) noexcept
{
    const int saved = errno;
    timespec t{};
    const auto rc = ::clock_gettime(id, &t);
    errno = saved;
    if (rc || t.tv_sec < 0 || t.tv_nsec < 0 ||
        t.tv_nsec >= 1000000000 ||
        static_cast<std::uint64_t>(t.tv_sec) >
            (std::numeric_limits<std::uint64_t>::max() -
             static_cast<std::uint64_t>(t.tv_nsec)) /
                1000000000ULL)
        return false;
    value = static_cast<std::uint64_t>(t.tv_sec) * 1000000000ULL +
            static_cast<std::uint64_t>(t.tv_nsec);
    return true;
}
/** Inclusive synchronous scope. Eligible clocks only every64th entry;
 * exact calls remain full. */
class Scope
{
    Phase id_;
    std::uint64_t wall_{0}, cpu_{0};
    bool sampled_{true}, valid_{false}, precounted_{false};

public:
    explicit Scope(Phase id) noexcept
        : id_(id)
    {
        if (id == Phase::CoordinatorEligible)
        {
            auto& m = metrics[static_cast<unsigned>(id)];
            const auto sequence = m.calls.fetch_add(
                1,
                std::memory_order_relaxed
            );
            if (sequence == std::numeric_limits<std::uint64_t>::max())
                overflowFlags.store(1, std::memory_order_relaxed);
            precounted_ = true;
            sampled_ = (sequence & 63) == 0;
        }
        if (sampled_)
            valid_ = clockNanos(CLOCK_MONOTONIC, wall_) &&
                     clockNanos(CLOCK_THREAD_CPUTIME_ID, cpu_);
    }
    void reclassify(Phase id) noexcept
    {
        id_ = id;
    }
    ~Scope() noexcept
    {
        auto& m = metrics[static_cast<unsigned>(id_)];
        if (!precounted_)
            add(m.calls, 1);
        if (!sampled_)
            return;
        std::uint64_t wall = 0, cpu = 0;
        const bool good = clockNanos(CLOCK_THREAD_CPUTIME_ID, cpu) &&
                          clockNanos(CLOCK_MONOTONIC, wall);
        if (!valid_ || !good || wall < wall_ || cpu < cpu_)
        {
            add(m.clockFailures, 1);
            return;
        }
        add(m.timedSamples, 1);
        add(m.wall, wall - wall_);
        add(m.cpu, cpu - cpu_);
        maximum(m.maxWall, wall - wall_);
        maximum(m.maxCpu, cpu - cpu_);
    }
};

// Five cache-only owner groups; every entry is counted, only outermost timed.
enum class OwnerGroup : unsigned {
    CoordinatorProposal, WorkerOwner, ArchiverOwner, StoreDelivery,
    HarnessSample, Count
};
inline constexpr const char* ownerGroupNames[] = {
    "coordinator.proposal", "worker.owner", "archiver.owner",
    "archive_store.owner_delivery", "harness.sample"};
struct OwnerGroupMetrics {
    std::atomic<std::uint64_t> entries{0}, rootCalls{0}, wall{0}, cpu{0},
        maxWall{0}, maxCpu{0}, clockFailures{0};
};
inline std::array<OwnerGroupMetrics, static_cast<unsigned>(OwnerGroup::Count)>
    ownerGroups{};
inline thread_local std::array<unsigned, static_cast<unsigned>(OwnerGroup::Count)>
    ownerDepth{};
/** Never survives an async handoff or times the worker compute pool. */
class OwnerScope {
    unsigned id_;
    bool entered_{false}, root_{false}, valid_{false};
    std::uint64_t wall_{0}, cpu_{0};
public:
    explicit OwnerScope(OwnerGroup id) noexcept : id_(static_cast<unsigned>(id)) {
        auto& m = ownerGroups[id_];
        add(m.entries, 1);
        auto& depth = ownerDepth[id_];
        if (depth == std::numeric_limits<unsigned>::max()) {
            overflowFlags.store(1, std::memory_order_relaxed);
            return;
        }
        root_ = depth++ == 0;
        entered_ = true;
        if (root_) {
            add(m.rootCalls, 1);
            valid_ = clockNanos(CLOCK_MONOTONIC, wall_) &&
                     clockNanos(CLOCK_THREAD_CPUTIME_ID, cpu_);
        }
    }
    OwnerScope(const OwnerScope&) = delete;
    OwnerScope& operator=(const OwnerScope&) = delete;
    OwnerScope(OwnerScope&&) = delete;
    OwnerScope& operator=(OwnerScope&&) = delete;
    ~OwnerScope() noexcept {
        if (!entered_) return;
        --ownerDepth[id_];
        if (!root_) return;
        auto& m = ownerGroups[id_];
        std::uint64_t wall = 0, cpu = 0;
        const bool good = clockNanos(CLOCK_THREAD_CPUTIME_ID, cpu) &&
                          clockNanos(CLOCK_MONOTONIC, wall);
        if (!valid_ || !good || wall < wall_ || cpu < cpu_) {
            add(m.clockFailures, 1);
            return;
        }
        add(m.wall, wall-wall_); add(m.cpu, cpu-cpu_);
        maximum(m.maxWall, wall-wall_); maximum(m.maxCpu, cpu-cpu_);
    }
};
struct OwnerPlain {
    std::uint64_t entries = 0, rootCalls = 0, wall = 0, cpu = 0,
                  maxWall = 0, maxCpu = 0, clockFailures = 0;
};

struct Plain
{
    std::uint64_t calls = 0, timedSamples = 0, wall = 0, cpu = 0,
                  maxWall = 0, maxCpu = 0, clockFailures = 0;
};
struct Snapshot
{
    bool filled = false;
    std::uint64_t mono = 0, ownerThreadCpuNs = 0;
    std::array<Plain, static_cast<unsigned>(Phase::Count)> phases{};
    std::array<std::uint64_t, static_cast<unsigned>(Counter::Count)>
        reasons{};
    std::uint64_t overflow = 0;
    std::array<std::array<std::uint64_t, dataStatusSlots>,
        static_cast<unsigned>(DataStage::Count)> dataStatuses{};
    std::uint64_t dataDoneFalse = 0, coordinatorRejected = 0;
    std::array<OwnerPlain, static_cast<unsigned>(OwnerGroup::Count)> ownerGroups{};
};
inline std::array<Snapshot, 3> snapshots{};
inline std::array<std::uint64_t, 3> ownerGroupMarkers{};
inline void groupMarkers(std::uint64_t worker, std::uint64_t archiver,
                         std::uint64_t store) noexcept {
    ownerGroupMarkers = {worker, archiver, store};
}
inline std::uint64_t originalCapture = 0, originalExpectedCapture = 0,
                     markerAuthority = 0, markerCoordinator = 0;
inline void markers(std::uint64_t a, std::uint64_t c) noexcept
{
    markerAuthority = a;
    markerCoordinator = c;
}
inline void
noteCapture(std::uint64_t actual, std::uint64_t expected) noexcept
{
    originalCapture = actual;
    originalExpectedCapture = expected;
}
/** Called outside the single-owner io.run_for and after driver join,
 * never a counter reset. */
inline void snapshot(unsigned slot, std::uint64_t rejected) noexcept
{
    if (slot >= snapshots.size())
        return;
    auto& s = snapshots[slot];
    s.filled = clockNanos(CLOCK_MONOTONIC, s.mono);
    const bool ownerCpuValid = clockNanos(
        CLOCK_THREAD_CPUTIME_ID,
        s.ownerThreadCpuNs
    );
    s.filled = s.filled && ownerCpuValid;
    for (unsigned i = 0; i < s.phases.size(); ++i)
    {
        auto& a = metrics[i];
        auto& b = s.phases[i];
        b = {
            a.calls.load(std::memory_order_relaxed),
            a.timedSamples.load(std::memory_order_relaxed),
            a.wall.load(std::memory_order_relaxed),
            a.cpu.load(std::memory_order_relaxed),
            a.maxWall.load(std::memory_order_relaxed),
            a.maxCpu.load(std::memory_order_relaxed),
            a.clockFailures.load(std::memory_order_relaxed)};
    }
    for (unsigned i = 0; i < s.reasons.size(); ++i)
        s.reasons[i] = counters[i].load(std::memory_order_relaxed);
    s.overflow = overflowFlags.load(std::memory_order_relaxed);
    for (unsigned stage = 0; stage < s.dataStatuses.size(); ++stage)
        for (unsigned status = 0; status < dataStatusSlots; ++status)
            s.dataStatuses[stage][status] = dataStatuses[stage][status].load(
                std::memory_order_relaxed);
    s.dataDoneFalse = dataDoneFalse.load(std::memory_order_relaxed);
    s.coordinatorRejected = rejected;
    for (unsigned i = 0; i < s.ownerGroups.size(); ++i) {
        auto& m = ownerGroups[i];
        s.ownerGroups[i] = {
            m.entries.load(std::memory_order_relaxed),
            m.rootCalls.load(std::memory_order_relaxed),
            m.wall.load(std::memory_order_relaxed),
            m.cpu.load(std::memory_order_relaxed),
            m.maxWall.load(std::memory_order_relaxed),
            m.maxCpu.load(std::memory_order_relaxed),
            m.clockFailures.load(std::memory_order_relaxed)};
    }
}
/** Cold I/O only after all original physical close barriers
 * succeeded. */
inline bool dump(const std::filesystem::path& directory) noexcept
{
    try
    {
        std::ofstream f(directory / "phase-timing.json");
        f << "{\"scope\":\"unscored synchronous CPU; inclusive "
             "parents not additive; eligible sampled totals never "
             "extrapolated\","
          << "\"authority_marker\":" << markerAuthority
          << ",\"coordinator_marker\":" << markerCoordinator
          << ",\"worker_group_marker\":" << ownerGroupMarkers[0]
          << ",\"archiver_group_marker\":" << ownerGroupMarkers[1]
          << ",\"store_group_marker\":" << ownerGroupMarkers[2]
          << ",\"original_driver_capture_mono_ns\":"
          << originalCapture
          << ",\"original_expected_capture_mono_ns\":"
          << originalExpectedCapture << ",\"snapshots\":[";
        for (unsigned k = 0; k < snapshots.size(); ++k)
        {
            const auto& s = snapshots[k];
            if (k)
                f << ',';
            f << "{\"name\":\""
              << (k == 0   ? "pre_measure"
                  : k == 1 ? "post_measure_return"
                           : "physical_closed")
              << "\",\"filled\":" << (s.filled ? "true" : "false")
              << ",\"mono_ns\":" << s.mono
              << ",\"owner_thread_cpu_ns\":" << s.ownerThreadCpuNs
              << ",\"overflow\":" << s.overflow << ",\"phases\":[";
            for (unsigned i = 0; i < s.phases.size(); ++i)
            {
                const auto& v = s.phases[i];
                if (i)
                    f << ',';
                f << "{\"name\":\"" << phaseNames[i]
                  << "\",\"calls\":" << v.calls
                  << ",\"timedSamples\":" << v.timedSamples
                  << ",\"wall_ns\":" << v.wall
                  << ",\"thread_cpu_ns\":" << v.cpu
                  << ",\"max_wall_ns\":" << v.maxWall
                  << ",\"max_thread_cpu_ns\":" << v.maxCpu
                  << ",\"clockFailures\":" << v.clockFailures << '}';
            }
            f << "],\"reasons\":{";
            for (unsigned i = 0; i < s.reasons.size(); ++i)
            {
                if (i)
                    f << ',';
                f << '\"' << counterNames[i] << "\":" << s.reasons[i];
            }
            f << "},\"data_done_false\":" << s.dataDoneFalse
              << ",\"coordinator_rejected\":" << s.coordinatorRejected
              << ",\"data_boundaries\":{";
            for (unsigned stage = 0; stage < s.dataStatuses.size(); ++stage)
            {
                if (stage) f << ',';
                f << '\"' << dataStageNames[stage] << "\":{";
                for (unsigned status = 0; status < dataStatusSlots; ++status)
                {
                    if (status) f << ',';
                    f << '\"' << dataStatusNames[status] << "\":"
                      << s.dataStatuses[stage][status];
                }
                f << '}';
            }
            f << "},\"owner_groups\":[";
            for (unsigned i = 0; i < s.ownerGroups.size(); ++i) {
                if (i) f << ',';
                const auto& v = s.ownerGroups[i];
                f << "{\"name\":\"" << ownerGroupNames[i]
                  << "\",\"entries\":" << v.entries
                  << ",\"outer_root_calls\":" << v.rootCalls
                  << ",\"wall_ns\":" << v.wall
                  << ",\"thread_cpu_ns\":" << v.cpu
                  << ",\"max_wall_ns\":" << v.maxWall
                  << ",\"max_thread_cpu_ns\":" << v.maxCpu
                  << ",\"clockFailures\":" << v.clockFailures << '}';
            }
            f << "]}";
        }
        f << "]}\n";
        f.flush();
        return static_cast<bool>(f);
    }
    catch (...)
    {
        return false;
    }
}
} // namespace arena::day35_phase
