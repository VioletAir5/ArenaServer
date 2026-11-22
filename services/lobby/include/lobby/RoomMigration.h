/** @file
 * @brief Plans owner-epoch transitions for the existing single
 * journal writer.
 */
#pragma once

#include <expected>
#include <span>
#include <utility>
#include <variant>

#include "lobby/RoomDirectory.h"

namespace service::lobby
{
using arena::persistence::AtomicJournal;
/** @brief Describes one opaque replay extent produced and validated
 * by a worker. */
struct RoomReplayExtent
{
    std::uint64_t firstTick{0};
    std::uint64_t lastTick{0};
    std::string bytes;
    bool operator==(const RoomReplayExtent&) const = default;
};
struct RoomAppliedReply
{
    std::uint64_t sequence{0};
    std::string response;
};
struct RoomCreate
{
    RoomIdentity room;
    std::string owner;
    RoomWorkerImage image;
    /// Original managed cohort in the same order as its reservation.
    std::array<arena::logging::TraceId, 2> matchJoinTraces{};
    /// W3C contexts from the same reservation.
    std::array<std::optional<arena::tracing::TraceParent>, 2>
        matchJoinTraceParents{};
};
struct RoomAccept
{
    RoomIdentity room;
    std::uint64_t epoch{0};
    RoomOperation operation;
};
struct RoomApply
{
    RoomIdentity room;
    std::string owner;
    std::uint64_t epoch{0};
    RoomWorkerImage image;
    std::vector<RoomAppliedReply> replies;
    std::optional<RoomReplayExtent> replay;
};
struct RoomPrepare
{
    RoomIdentity room;
    std::uint64_t epoch{0};
    std::uint64_t migration{0};
    std::string target;
    std::int64_t deadline{0};
};
struct RoomFreeze
{
    RoomIdentity room;
    std::uint64_t migration{0};
    /// On source failure, fence new proposals and use only its last
    /// durable image. Unapplied ordered ingress remains queued for
    /// the target; no tick is invented.
    bool recoverCommittedImage{false};
};
struct RoomFrozen
{
    RoomIdentity room;
    std::uint64_t migration{0};
    std::string fingerprint;
};
struct RoomTransferred
{
    RoomIdentity room;
    std::uint64_t migration{0};
    std::string target;
    std::uint64_t epoch{0};
    std::string fingerprint; ///< Authenticated target's durable Stage
                             ///< receipt.
};
struct RoomCommit
{
    RoomIdentity room;
    std::uint64_t migration{0};
};
struct RoomAbort
{
    RoomIdentity room;
    std::uint64_t migration{0};
};
/** @brief Fences new ingress using the exact committed worker image.
 */
struct RoomRetire
{
    RoomIdentity room;
    std::string owner;
    std::uint64_t epoch{0};
    std::uint64_t cursor{0};
    std::string fingerprint;
};
struct RoomPruneReceipts
{
    RoomIdentity room;
};
/** @brief Publishes one already durable raw archive group and removes
 * exact WAL keys.
 *
 * The planner requires previously ACK-committed canonical source
 * records and verifies their current writes-first view. The
 * controller retains both archive and journal locks and unresolved
 * file leases. This command performs neither file I/O nor simulation.
 */
struct RoomArchivePublish
{
    /// Stable lifetime whose live replay tail is shortened.
    RoomIdentity room;
    /// Exact prior head; missing only for the first archived range.
    std::optional<RoomArchiveHead> priorHead;
    /// Private durable witness from the currently configured healthy
    /// store.
    std::shared_ptr<const ReplayArchiveStore::Receipt> receipt;
    /// Group index in the receipt's immutable raw pack.
    std::uint32_t group{0};
};
using RoomDirectoryCommand = std::variant<
    RoomCreate,
    RoomAccept,
    RoomApply,
    RoomPrepare,
    RoomFreeze,
    RoomFrozen,
    RoomTransferred,
    RoomCommit,
    RoomAbort,
    RoomRetire,
    RoomPruneReceipts,
    RoomArchivePublish>;

/** @brief Uses value candidates, never a second writer, executor or
 * simulation.
 *
 * The authority validates/authenticates worker messages before
 * planning. Opaque checkpoint/replay bytes are not semantically
 * verified here. The authority combines mutations with its registry
 * metadata in ONE AtomicJournal CAS. Only publish(), after real
 * journal ACK, exposes the resulting route/receipt.
 */
class RoomMigration final
{
public:
    using Error = RoomDirectoryError;
    struct ArchiveBudget
    {
        /// Pack-format bounds; selection visits a finite room slice.
        std::size_t maxGroups{64}, maxRecords{4096};
        std::size_t maxWireBytes{1024 * 1024};
        /// One backlogged room cannot consume the full record budget.
        std::size_t maxRecordsPerRoom{64}, maxVisitedRooms{128};
    };
    struct ArchiveSelection
    {
        /// Exact ACK-committed bytes, ready for Store::write.
        std::vector<ReplayArchiveStore::Group> groups;
        /// Exact prior heads at the corresponding group indices.
        std::vector<std::optional<RoomArchiveHead>> priorHeads;
        /// Last completed room visit; a room deferred by pack space
        /// starts next.
        std::optional<RoomIdentity> after;
        /// Exact pack framing and digest size; zero for an empty
        /// pack.
        std::size_t wireBytes{0}, records{0}, sourceBytes{0};
        /// Wide extents and individually oversized records stay in
        /// WAL.
        std::size_t visitedRooms{0}, blockedRooms{0};
    };
    class Candidate final
    {
    public:
        Candidate(Candidate&&) noexcept = default;
        Candidate& operator=(Candidate&&) noexcept = default;
        Candidate(const Candidate&) = delete;
        std::uint64_t expectedRevision() const noexcept;
        const std::vector<AtomicJournal::Mutation>&
        mutations() const noexcept;
        /** @brief Borrows uncommitted values until this candidate is
         * consumed or destroyed. No mutable shared ownership escapes.
         */
        const RoomDirectory& planned() const noexcept;

    private:
        friend class RoomMigration;
        Candidate() = default;
        std::shared_ptr<RoomDirectory> m_planned;
        std::vector<AtomicJournal::Mutation> m_mutations;
        std::uint64_t m_expected{0};
        /// Prefix operations already checked against maxCommands.
        std::size_t m_commandCount{0};
        /// One frozen clock shared by the prefix and generated
        /// suffix.
        std::int64_t m_now{0};
    };

    /** @brief Checks finite bounds and the same-Linux-boot identity.
     */
    RoomMigration(
        RoomDirectoryLimits,
        std::string bootId,
        const ReplayArchiveStore* archiveStore = nullptr
    );
    /** @brief Recovers committed routes and archive metadata only.
     * Archive files are not read or verified; unknown schema or boot
     * mismatch fails closed. */
    std::expected<std::shared_ptr<const RoomDirectory>, Error>
    load(const AtomicJournal&) const;
    /** @brief Copies a fair, bounded pack from an ACK-published view.
     *
     * No I/O, simulation or publication occurs. The latest physical
     * replay record stays in WAL. Resume after the returned identity;
     * each room contributes at most maxRecordsPerRoom singletons.
     * Multi-tick legacy extents cannot enter this pack format and are
     * reported as blocked, without dropping them or blocking other
     * rooms. A candidate awaiting WAL ACK is not a committed source.
     */
    std::expected<ArchiveSelection, Error> selectArchives(
        const RoomDirectory&,
        ArchiveBudget,
        std::optional<RoomIdentity> after = {}
    ) const;
    /** @brief Exact final room-write costs from one locally copied
     * record. */
    struct AcceptCost
    {
        /// False for duplicate Accepts; preserve every seeded overlay
        /// charge.
        bool changesRoom{false};
        /// Canonical room key, present even for an idempotent Accept.
        std::string roomKey;
        /// Final put bytes relative to durable state; absent
        /// withdraws this key.
        std::optional<std::size_t> roomValueBytes;
        /// Canonical directory metadata put, when not yet durable.
        std::optional<std::pair<std::string, std::size_t>>
            metadataWrite;
    };
    /** @brief Holds the validated Tick record prepared for the cost
     * gate. The planner may consume it only with the same source,
     * command and time. */
    class PreparedTick final
    {
    public:
        PreparedTick(PreparedTick&&) noexcept = default;
        PreparedTick& operator=(PreparedTick&&) noexcept = default;
        PreparedTick(const PreparedTick&) = delete;
        const AcceptCost& cost() const noexcept
        {
            return m_cost;
        }

    private:
        friend class RoomMigration;
        PreparedTick() = default;
        AcceptCost m_cost;
        std::weak_ptr<const RoomRouteRecord> m_source;
        std::weak_ptr<const AtomicJournal::Snapshot> m_durable;
        std::shared_ptr<RoomRouteRecord> m_room;
        std::int64_t m_now{0};
    };
    /** @brief Measures and retains one closed Tick Accept. */
    std::expected<PreparedTick, Error> prepareTick(
        const RoomDirectory&, const RoomAccept&, std::int64_t nowNanos
    ) const;

    /** @brief Measures an Accept using the planner's interpreter and
     * encoder. The supplied candidate and its durable base remain
     * unchanged. A no-op does not replace or erase any pre-existing
     * candidate mutation.
     */
    std::expected<AcceptCost, Error> acceptCost(
        const RoomDirectory&, const RoomAccept&, std::int64_t nowNanos
    ) const;
    /** @brief Produces a disposable bounded candidate without
     * publishing side effects. */
    std::expected<Candidate, Error> plan(
        const RoomDirectory&,
        const std::vector<RoomDirectoryCommand>&,
        std::int64_t nowNanos
    ) const;
    /** @brief Consumes a validated prefix and interprets only a
     * closed Tick Accept suffix at the same frozen time. The prefix
     * is consumed even on failure; its original durable predecessor,
     * command budget and canonical writes remain authoritative.
     * Retained immutable records are never modified in place.
     */
    std::expected<Candidate, Error> extendTicks(
        Candidate&&,
        std::span<const RoomDirectoryCommand>,
        std::int64_t nowNanos,
        std::span<PreparedTick> prepared = {}
    ) const;
    /** @brief Validates the actual synced version and all owned bytes
     * on the owner. A no-op may share one authority CAS at base + 1.
     * Success consumes the candidate; failure preserves it for
     * revalidation. Publication only transfers preallocated immutable
     * data and cannot allocate.
     */
    std::expected<std::shared_ptr<const RoomDirectory>, Error>
    publish(
        Candidate&&, const AtomicJournal&, std::uint64_t ackRevision
    ) const noexcept;

private:
    std::expected<AcceptCost, Error> acceptCostImpl(
        const RoomDirectory&,
        const RoomAccept&,
        std::int64_t,
        std::shared_ptr<RoomRouteRecord>* prepared
    ) const;
    std::expected<Candidate, Error> planImpl(
        const RoomDirectory&,
        std::span<const RoomDirectoryCommand>,
        std::int64_t,
        Candidate* prefix,
        std::span<PreparedTick> prepared = {}
    ) const;
    RoomDirectoryLimits m_limits;
    std::string m_boot;
    /// Borrowed through this planner lifetime. publish() never
    /// consults it.
    const ReplayArchiveStore* m_archiveStore;
};
} // namespace service::lobby