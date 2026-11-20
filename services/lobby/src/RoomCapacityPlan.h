/** @file
 * @brief Computes finite count limits from explicit actual Worker
 * profiles.
 */
#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory>
#include <optional>
#include <span>
#include <stdexcept>
#include <utility>

#include "lobby/RoomClient.h"

namespace service::lobby::detail
{
/** @brief Keeps all capacity arithmetic checked and independent of
 * clocks. */
struct CapacityPlan
{
    /// Absolute derived count ceiling, matching bounded RPC clients.
    static constexpr std::size_t maxInflight = 4096;
    /// Absolute commands per Coordinator submission, before byte
    /// guards.
    static constexpr std::size_t maxBatch = 4096;
    /// Absolute number of retained ordered Coordinator submissions.
    static constexpr std::size_t maxSubmissions = 8;
    /// Existing maximum configured physical node count.
    static constexpr std::size_t maxWorkers = 128;
    /// Absolute application Data reservation ceiling, never whole
    /// RSS.
    static constexpr std::size_t maxDataBytes = std::size_t{1024} *
                                                1024 * 1024;
    /// Existing Worker app encoded-request byte ceiling.
    static constexpr std::size_t maxWorkerBytes = 16 * 1024 * 1024;

    /// Actual summed Worker handler capacity, before lane
    /// multipliers.
    std::size_t inflight{0};
    /// Derived physical and waiting Action limits; submitted jobs are
    /// subsets.
    std::size_t data{0}, control{0}, admin{0};
    /// Per-client physical transport limit, not a CPU throughput
    /// claim.
    std::size_t transports{0};
    /// Command-limited maximum size of one submitted batch.
    std::size_t batch{0};
    /// Bounded ordered submission window, independent of batch size.
    std::size_t submissions{0};
    /// Application retained-capture credit, not a portable RSS limit.
    std::size_t dataBytes{0};

    /** @brief Bounds retained submissions without changing job
     * capacity.
     * @param[in] inflight Normalized actual Worker handler capacity.
     */
    static constexpr std::size_t submissionWindow(std::size_t inflight
    ) noexcept
    {
        return std::clamp(inflight, std::size_t{2}, maxSubmissions);
    }
    /** @brief Bounds a batch by retained Data slots and Authority
     * commands. */
    static constexpr std::size_t
    batchLimit(std::size_t dataSlots, std::size_t commands) noexcept
    {
        return std::min(
            {dataSlots,
             std::max<std::size_t>(1, commands / 2),
             maxBatch}
        );
    }
    /** @brief Checks addition without exposing a wrapped partial
     * result.
     * @param[in] left First bounded term.
     * @param[in] right Second bounded term.
     */
    static std::optional<std::size_t>
    add(std::size_t left, std::size_t right) noexcept
    {
        if (right > std::numeric_limits<std::size_t>::max() - left)
            return {};
        return left + right;
    }
    /** @brief Checks multiplication before use in a count or charge.
     * @param[in] left First bounded factor.
     * @param[in] right Second bounded factor.
     */
    static std::optional<std::size_t>
    multiply(std::size_t left, std::size_t right) noexcept
    {
        if (left &&
            right > std::numeric_limits<std::size_t>::max() / left)
            return {};
        return left * right;
    }
    /** @brief Validates existing Worker app ceilings, without new
     * cross-limits.
     * @param[in] value Actual same-deployment Worker settings.
     */
    static bool valid(const RoomClient::WorkerProfile& value) noexcept
    {
        return !value.nodeId.empty() && value.nodeId.size() <= 64 &&
               value.nodeId.front() >= 'a' &&
               value.nodeId.front() <= 'z' &&
               std::all_of(
                   value.nodeId.begin(),
                   value.nodeId.end(),
                   [](unsigned char c)
                   {
                       return (c >= 'a' && c <= 'z') ||
                              (c >= '0' && c <= '9') || c == '_' ||
                              c == '-';
                   }
               ) &&
               value.maxInflight && value.maxInflight <= 256 &&
               value.computeThreads >= 2 &&
               value.computeThreads <= 32 && value.maxPendingBytes &&
               value.maxPendingBytes <= maxWorkerBytes &&
               value.maxPendingOperations &&
               value.maxPendingOperations <= 65536 &&
               value.maxRoomJobs && value.maxRoomJobs <= 256 &&
               value.maxRoomPendingBytes &&
               value.maxRoomPendingBytes <= maxWorkerBytes &&
               value.maxRoomPendingOperations &&
               value.maxRoomPendingOperations <= 65536 &&
               value.messageBudget && value.messageBudget <= 257;
    }
    /** @brief Requires the exact configured node set without
     * reordering it.
     * @param[in] workers Unique explicit profiles.
     * @param[in] nodes Existing configured physical endpoints.
     */
    static bool matches(
        std::span<const RoomClient::WorkerProfile> workers,
        std::span<const RoomClient::Node> nodes
    ) noexcept
    {
        if (workers.size() != nodes.size())
            return false;
        for (std::size_t i = 0; i < nodes.size(); ++i)
        {
            for (std::size_t before = 0; before < i; ++before)
                if (nodes[before].id == nodes[i].id)
                    return false;
            if (std::count_if(
                    workers.begin(),
                    workers.end(),
                    [&](const auto& value)
                    { return value.nodeId == nodes[i].id; }
                ) != 1)
                return false;
        }
        return true;
    }
    /** @brief Derives counts without changing Worker admission
     * predicates.
     * @param[in] workers Nonempty, unique exact actual Worker
     * profiles.
     * @param[in] commands Actual Authority command limit, including
     * C=1.
     * @param[in] bytes Explicit bounded Data capture-credit budget.
     */
    static std::optional<CapacityPlan> derive(
        std::span<const RoomClient::WorkerProfile> workers,
        std::size_t commands,
        std::size_t bytes
    ) noexcept
    {
        if (workers.empty() || workers.size() > maxWorkers ||
            !commands || commands > 65536 || !bytes ||
            bytes > maxDataBytes)
            return {};
        CapacityPlan plan;
        for (std::size_t i = 0; i < workers.size(); ++i)
        {
            if (!valid(workers[i]))
                return {};
            for (std::size_t before = 0; before < i; ++before)
                if (workers[before].nodeId == workers[i].nodeId)
                    return {};
            const auto sum = add(
                plan.inflight,
                workers[i].maxInflight
            );
            if (!sum || *sum > maxInflight)
                return {};
            plan.inflight = *sum;
        }
        const auto twice = multiply(plan.inflight, 2);
        if (!twice)
            return {};
        plan.data = *twice;
        plan.control = plan.admin = plan.transports = plan.inflight;
        plan.submissions = submissionWindow(plan.inflight);
        // Preserve the existing degenerate C=1 single-command
        // progress path.
        plan.batch = std::min(
            plan.inflight,
            batchLimit(plan.data, commands)
        );
        plan.dataBytes = bytes;
        return plan;
    }
};
/** @brief Retains one scalar reservation until its last physical
 * capture dies. Atomic release permits the last RPC callback capture
 * to die off-owner. Independent instances count Data bytes or
 * Worker-RPC slots, never both. This ledger owns no Coordinator or
 * callback and cannot form an owner cycle.
 */
class CapacityCredits
    : public std::enable_shared_from_this<CapacityCredits>
{
public:
    struct Loan
    {
        /// Shared scalar ledger, never a Coordinator container.
        const std::shared_ptr<CapacityCredits> ledger;
        /** @brief Retains reserved units until all owning captures
         * die.
         * @param[in] owner Shared scalar ledger, without Coordinator
         * ownership.
         * @param[in] amount Pre-reserved immutable units.
         */
        Loan(
            std::shared_ptr<CapacityCredits> owner, std::size_t amount
        ) noexcept
            : ledger(std::move(owner))
            , m_amount(amount)
        {
        }
        ~Loan() noexcept
        {
            ledger->m_used.fetch_sub(
                amount(),
                std::memory_order_release
            );
        }
        Loan(const Loan&) = delete;
        Loan& operator=(const Loan&) = delete;
        std::size_t amount() const noexcept
        {
            return m_amount.load(std::memory_order_relaxed);
        }
        /** @brief Releases units whose physical owners have retired.
         * A zero or larger request leaves the reservation unchanged.
         */
        void reduceTo(std::size_t retained) noexcept
        {
            auto before = amount();
            while (retained && retained < before)
                if (m_amount.compare_exchange_weak(
                        before,
                        retained,
                        std::memory_order_relaxed
                    ))
                {
                    ledger->m_used.fetch_sub(
                        before - retained,
                        std::memory_order_release
                    );
                    return;
                }
        }

    private:
        /// Only decreases after the owner proves a smaller physical
        /// payload lifetime.
        std::atomic<std::size_t> m_amount;
    };
    /** @brief Owns a validated application scalar-credit ceiling.
     * @param[in] limit Positive ceiling no greater than one GiB.
     */
    explicit CapacityCredits(std::size_t limit)
        : m_limit(limit)
    {
        if (!limit || limit > CapacityPlan::maxDataBytes)
            throw std::invalid_argument("invalid Data capture budget"
            );
    }
    /** @brief Reserves before source copying; allocation failure
     * rolls back.
     * @param[in] bytes Full retained-capture and future-wire
     * reservation.
     */
    std::shared_ptr<Loan> acquire(std::size_t bytes) noexcept
    {
        auto before = m_used.load(std::memory_order_relaxed);
        for (;;)
        {
            if (!bytes || before > m_limit ||
                bytes > m_limit - before)
            {
                reject();
                return {};
            }
            if (m_used.compare_exchange_weak(
                    before,
                    before + bytes,
                    std::memory_order_acquire,
                    std::memory_order_relaxed
                ))
                break;
        }
        auto peak = m_peak.load(std::memory_order_relaxed);
        while (peak < before + bytes && !m_peak.compare_exchange_weak(
                                            peak,
                                            before + bytes,
                                            std::memory_order_relaxed
                                        ))
        {
        }
        try
        {
            return std::make_shared<Loan>(shared_from_this(), bytes);
        }
        catch (...)
        {
            m_used.fetch_sub(bytes, std::memory_order_relaxed);
            reject();
            return {};
        }
    }
    /** @brief Counts an explicit charge overflow/refusal, saturating.
     */
    void reject() noexcept
    {
        auto before = m_rejected.load(std::memory_order_relaxed);
        while (before != std::numeric_limits<std::uint64_t>::max() &&
               !m_rejected.compare_exchange_weak(
                   before,
                   before + 1,
                   std::memory_order_relaxed
               ))
        {
        }
    }
    /** @brief Returns the immutable application credit ceiling. */
    std::size_t limit() const noexcept
    {
        return m_limit;
    }
    /** @brief Reads currently retained reservation units. */
    std::size_t used() const noexcept
    {
        return m_used.load(std::memory_order_acquire);
    }
    /** @brief Reads the maximum reserved units, including rollback
     * attempts. */
    std::size_t peak() const noexcept
    {
        return m_peak.load(std::memory_order_relaxed);
    }
    /** @brief Reads saturated reservation refusals. */
    std::uint64_t rejected() const noexcept
    {
        return m_rejected.load(std::memory_order_relaxed);
    }

private:
    /// Caller-defined scalar bound; byte units never imply a raw RSS
    /// limit.
    const std::size_t m_limit;
    /// Actual reservations, including callback-only captures.
    std::atomic<std::size_t> m_used{0}, m_peak{0};
    /// Fixed-cardinality explicit refusal count.
    std::atomic<std::uint64_t> m_rejected{0};
};

/** @brief Classifies actual Worker handlers, independently of
 * Coordinator jobs. */
enum class WorkerRpcClass
{
    Execute,
    Control,
    Probe
};
/** @brief Bounds exact-instance physical RPC captures jointly and by
 * Worker method. */
class WorkerRpcCredits
{
public:
    struct Permit
    {
        /// Declared first so the joint reservation is returned last.
        const std::shared_ptr<CapacityCredits::Loan> joint;
        /// Execute or Control method reservation; never a WAL Action
        /// loan.
        const std::shared_ptr<CapacityCredits::Loan> method;
        /** @brief Owns both scalar loans as one indivisible capture.
         * @param[in] all Joint reservation.
         * @param[in] lane Actual Worker method reservation.
         */
        Permit(
            std::shared_ptr<CapacityCredits::Loan> all,
            std::shared_ptr<CapacityCredits::Loan> lane
        ) noexcept
            : joint(std::move(all))
            , method(std::move(lane))
        {
        }
    };
    /** @brief Validates the actual Worker count before constructing
     * ledgers.
     * @param[in] jobs Same-deployment Worker maxInflight,
     * within 1..256.
     */
    explicit WorkerRpcCredits(std::size_t jobs)
        : m_joint(std::make_shared<CapacityCredits>(checkedJoint(jobs)
          ))
        , m_data(std::make_shared<CapacityCredits>(
              jobs > 2 ? jobs - 2 : 1
          ))
        , m_control(std::make_shared<CapacityCredits>(
              jobs / 2 > 1 ? jobs / 2 - 1 : 1
          ))
    {
    }
    /** @brief Observes capacity without reserving or allocating.
     * @param[in] kind Actual Worker class; probes use a separate
     * path.
     * @return Advisory capacity only; acquire still performs both CAS
     * reservations.
     */
    bool canAcquire(WorkerRpcClass kind) const noexcept
    {
        if (kind == WorkerRpcClass::Probe)
            return false;
        const auto& lane = kind == WorkerRpcClass::Execute
                               ? m_data
                               : m_control;
        return m_joint->used() < m_joint->limit() &&
               lane->used() < lane->limit();
    }
    /** @brief Reserves without starting RPC or retaining deferred
     * work.
     * @param[in] kind Actual Worker handler class; probes use a
     * separate bounded path.
     */
    std::shared_ptr<Permit> acquire(WorkerRpcClass kind) noexcept
    {
        if (!canAcquire(kind))
            return {};
        const auto& lane = kind == WorkerRpcClass::Execute
                               ? m_data
                               : m_control;
        auto joint = m_joint->acquire(1);
        if (!joint)
            return {};
        auto method = lane->acquire(1);
        if (!method)
            return {};
        try
        {
            return std::make_shared<Permit>(
                std::move(joint),
                std::move(method)
            );
        }
        catch (...)
        {
            return {};
        }
    }
    /** @brief Counts every retained actual-method permit, including
     * callback tails. */
    std::size_t jointUsed() const noexcept
    {
        return m_joint->used();
    }
    /** @brief Counts retained Execute permits. */
    std::size_t dataUsed() const noexcept
    {
        return m_data->used();
    }
    /** @brief Counts retained Control permits. */
    std::size_t controlUsed() const noexcept
    {
        return m_control->used();
    }
    /** @brief Returns the conservative joint ceiling. */
    std::size_t jointLimit() const noexcept
    {
        return m_joint->limit();
    }
    /** @brief Returns the conservative Execute ceiling. */
    std::size_t dataLimit() const noexcept
    {
        return m_data->limit();
    }
    /** @brief Returns the conservative Control ceiling. */
    std::size_t controlLimit() const noexcept
    {
        return m_control->limit();
    }

private:
    /** @brief Checks the profile before the first allocation.
     * @param[in] jobs Actual Worker handler capacity.
     */
    static std::size_t checkedJoint(std::size_t jobs)
    {
        if (!jobs || jobs > 256)
            throw std::invalid_argument("invalid Worker RPC capacity"
            );
        return jobs > 1 ? jobs - 1 : 1;
    }
    /// Shared scalar owners contain no Coordinator, callback or
    /// request.
    const std::shared_ptr<CapacityCredits> m_joint, m_data, m_control;
};
} // namespace service::lobby::detail
