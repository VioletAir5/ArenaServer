/** @file
 * @brief Defines committed routing, ordered ingress and opaque room
 * images.
 */
#pragma once

#include <array>
#include <compare>
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <boost/container/flat_map.hpp>

#include "lobby/ReplayArchiveStore.h"
#include "logging/StructuredLog.h"
#include "persistence/AtomicJournal.h"
#include "tracing/TraceParent.h"

namespace service::lobby
{
using arena::persistence::AtomicJournal;
/// Existing durable key prefix for encoded room route records.
inline constexpr std::string_view
    roomRecordKeyPrefix = "room-directory/room/";
/** @brief Identifies one room lifetime independently of its owner. */
struct RoomIdentity
{
    std::uint64_t room{0};        ///< Stable public room identity.
    std::uint64_t incarnation{0}; ///< Never reused actor lifetime.
    auto operator<=>(const RoomIdentity&) const = default;
};
/** @brief Contains worker-produced bytes without hosting a
 * simulation. */
struct RoomWorkerImage
{
    std::uint64_t tick{
        0}; ///< Last committed physical simulation tick.
    std::uint64_t checksum{
        0}; ///< Worker-reported canonical checksum.
    std::uint64_t cursor{
        0};                 ///< Last consumed ordered ingress record.
    std::string checkpoint; ///< Opaque canonical worker checkpoint.
    /// Every committed 50ms cutoff, including Settling and Finished.
    std::uint64_t logicalTick{0};
    bool operator==(const RoomWorkerImage&) const = default;
};
enum class RoomIngressKind : std::uint8_t
{
    Input,
    Ready,
    Tick,
    Settlement,
    Membership
};
/** @brief Captures one logical operation, independent of a socket
 * callback. */
struct RoomOperation
{
    std::string id; ///< Stable caller operation key, never a
                    ///< transport pointer.
    RoomIngressKind kind{RoomIngressKind::Input};
    std::uint64_t tick{
        0}; ///< Nonzero only for a logical Tick operation.
    std::string payload; ///< Validated public/domain command bytes;
                         ///< no credentials.
    bool operator==(const RoomOperation&) const = default;
};
struct RoomOrderedInput
{
    std::uint64_t sequence{
        0}; ///< Contiguous per-room acceptance cursor.
    RoomOperation operation;
    bool operator==(const RoomOrderedInput&) const = default;
};
/** @brief Preserves pending and applied results within a bounded
 * retry horizon. */
struct RoomReceipt
{
    using Fingerprint = std::array<char, 32>;

    std::uint64_t sequence{0};
    Fingerprint
        fingerprint{}; ///< SHA-256 of the full logical operation.
    std::int64_t expiresAt{0}; ///< Same-boot monotonic nanoseconds.
    bool applied{
        false}; ///< Pending receipts cannot be garbage-collected.
    std::string response; ///< Immutable worker result, empty for
                          ///< internal ticks.
    bool operator==(const RoomReceipt&) const = default;
};
enum class RoomMigrationPhase : std::uint8_t
{
    Preparing,
    Freezing,
    Frozen,
    Transferred,
    Committed,
    Aborted
};
/** @brief Records the durable handoff and both prospective fencing
 * epochs. */
struct RoomHandoff
{
    std::uint64_t id{
        0}; ///< Strictly increasing within this room lifetime.
    std::string source;
    std::string target;
    std::uint64_t sourceEpoch{0};
    std::uint64_t targetEpoch{
        0}; ///< sourceEpoch + 1, checked before Prepare.
    std::uint64_t abortEpoch{
        0}; ///< sourceEpoch + 2 fences both old workers.
    std::uint64_t cutoff{
        0}; ///< Source may consume only through this cursor.
    std::int64_t deadline{
        0}; ///< Persisted recovery budget, never renewed on load.
    RoomMigrationPhase phase{RoomMigrationPhase::Preparing};
    std::string
        frozenFingerprint; ///< Full image and identity digest.
    bool operator==(const RoomHandoff&) const = default;
};
/** @brief Fences ingress independently of retained actor history. */
enum class RoomRouteLifecycle : std::uint8_t
{
    Active,
    Closing,
    Retired
};
/** @brief Is immutable after publication; it contains no actor or
 * live callbacks. */
struct RoomRouteRecord
{
    RoomIdentity identity;
    std::string owner; ///< Explicit process/worker identity, resolved
                       ///< by the caller.
    std::uint64_t ownerEpoch{
        1}; ///< Required by ingress and every worker proposal.
    RoomWorkerImage image;
    std::uint64_t nextSequence{1};
    std::uint64_t admittedTick{
        0}; ///< Includes durable logical cutoffs not yet applied.
    std::uint64_t initialTick{
        0}; ///< First opaque replay-history anchor.
    std::vector<RoomOrderedInput> inbox;
    /// Sorted contiguous storage for small per-room retry histories.
    boost::container::flat_map<std::string, RoomReceipt> receipts;
    std::uint64_t migrationWatermark{0};
    std::optional<RoomHandoff> handoff;
    /// Retired routes remain bounded fencing and archive anchors.
    RoomRouteLifecycle lifecycle{RoomRouteLifecycle::Active};
    /// Original admission correlations for the managed cohort.
    std::array<arena::logging::TraceId, 2> matchJoinTraces{};
    /// Original W3C contexts in managed cohort admission order.
    std::array<std::optional<arena::tracing::TraceParent>, 2>
        matchJoinTraceParents{};
    bool operator==(const RoomRouteRecord&) const = default;
};
/** @brief Anchors an immutable file chain while keeping only its live
 * WAL tail.
 *
 * Counts cover singleton source records and original key/value byte
 * sizes, excluding file framing. Metadata validation does not verify
 * archive files.
 */
struct RoomArchiveHead
{
    /// Stable lifetime owning this archive chain.
    RoomIdentity identity;
    /// Most recent immutable pack group; earlier references live in
    /// that pack.
    ReplayArchiveStore::Reference reference;
    /// Physical anchor before the first directory replay record.
    std::uint64_t initialTick{0};
    /// Inclusive last archived tick, strictly below the current
    /// physical image.
    std::uint64_t archivedThrough{0};
    /// Cumulative original singleton count, equal to through minus
    /// initialTick.
    std::uint64_t recordCount{0};
    /// Cumulative original canonical key/value bytes; no digest
    /// replaces them.
    std::uint64_t sourceBytes{0};
    bool operator==(const RoomArchiveHead&) const = default;
};
struct RoomDirectoryLimits
{
    /// Total retained routes, including Closing and Retired
    /// lifetimes.
    std::size_t maxRooms{4096};
    std::size_t maxInbox{512};
    std::size_t maxReceipts{2048};
    std::size_t maxOperationBytes{32 * 1024};
    std::size_t maxImageBytes{128 * 1024};
    std::size_t maxReplayBytes{1024 * 1024};
    std::size_t maxCommands{128};
    std::int64_t receiptRetentionNanos{10'000'000'000};
    bool operator==(const RoomDirectoryLimits&) const = default;
};
enum class RoomDirectoryError
{
    Invalid,
    Capacity,
    NotFound,
    StaleEpoch,
    Conflict,
    Phase,
    Exhausted,
    NotDurable,
    BootMismatch
};
class RoomMigration;
/** @brief Exposes only state reconstructed from the real durable
 * store. */
class RoomDirectory final
{
public:
    std::uint64_t revision() const noexcept;
    /** @brief Last local revision changing owner, lifecycle or
     * handoff facts. */
    std::uint64_t controlRevision() const noexcept
    {
        return m_controlRevision;
    }
    std::size_t size() const noexcept;
    const RoomRouteRecord* find(RoomIdentity) const noexcept;
    /** @brief Observes immutable record ownership without retaining
     * payload. Unchanged records share this control-block identity
     * across directories. A changed or recovered record has a new
     * identity. The weak handle owns neither a directory nor its
     * durable journal snapshot.
     */
    std::weak_ptr<const RoomRouteRecord> weakRecord(RoomIdentity
    ) const noexcept;
    /** @brief Borrows committed archive metadata while this directory
     * is retained. File contents and chain durability are not
     * verified by this observation. */
    const RoomArchiveHead* archive(RoomIdentity) const noexcept;
    /** @brief Reports whether full recovery/export needs an archive
     * file view. */
    bool hasArchives() const noexcept;
    /** @brief Lists all retained identities, including retired
     * lifetimes. */
    std::vector<RoomIdentity> ids() const;

private:
    friend class RoomMigration;
    using Routes = boost::container::flat_map<
        RoomIdentity,
        std::shared_ptr<const RoomRouteRecord>>;
    explicit RoomDirectory(std::shared_ptr<const Routes> rooms)
        : m_rooms(std::move(rooms))
    {
    }
    std::uint64_t m_revision{0};
    /// Ephemeral scheduling index rebuilt from the durable revision
    /// on load.
    std::uint64_t m_controlRevision{0};
    std::string m_boot;
    RoomDirectoryLimits m_limits;
    /// Domain-only commits share this immutable index. A room plan
    /// copies its contiguous entries before the first replacement.
    std::shared_ptr<const Routes> m_rooms;
    /// One fixed-size head per room lifetime; no growing file list is
    /// retained.
    using ArchiveHeads = std::map<RoomIdentity, RoomArchiveHead>;
    /// Immutable shared heads; ordinary room candidates do not copy
    /// this map.
    std::shared_ptr<const ArchiveHeads> m_archives;
    /// Exact persisted replay-key count, including retired room
    /// history.
    std::size_t m_replayRecords{0};
    std::shared_ptr<const AtomicJournal::Snapshot> m_durable;
};
/** @brief Hashes metadata and opaque image bytes; it does not verify
 * gameplay. */
std::string
roomImageFingerprint(RoomIdentity, const RoomWorkerImage&);
} // namespace service::lobby