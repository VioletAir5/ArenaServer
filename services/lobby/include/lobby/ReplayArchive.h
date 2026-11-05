/** @file
 * @brief Assembles validated durable segments into complete offline
 * replay archives.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <expected>
#include <optional>
#include <string>
#include <vector>

#include "persistence/AtomicJournal.h"
#include "room/ReplayFile.h"

namespace service::lobby
{
using arena::persistence::AtomicJournal;
enum class ReplayArchiveErrorCode
{
    Invalid,
    Desync,
    Capacity,
    Unavailable,
    Cancelled,
    Io
};
struct ReplayArchiveError
{
    ReplayArchiveErrorCode code;
    /// Constant diagnostic text; no metadata, credentials or input
    /// payload is exposed.
    std::string reason;
    std::optional<std::uint64_t> roomId, incarnation, tick;
};
/** @brief Owns one complete actor history and its already verified
 * terminal state. */
struct ReplayArchive
{
    service::room::ReplayLog log;
    service::room::Snapshot finalSnapshot;
    /// Exact bytes produced by the existing version-one replay
    /// writer.
    std::uint64_t fileBytes;
};
/** @brief Reports a structurally linked history without evaluating
 * physics. */
struct ReplayArchiveTail
{
    std::uint64_t roomId{0}, incarnation{0};
    /// Zero for an empty tick-zero actor; otherwise the first
    /// physical record.
    std::uint64_t firstTick{0}, lastTick{0}, checksum{0};
    service::room::ActorConfig config;
};
/** @brief Separates individual replay-file policy from aggregate
 * output limits. */
struct ReplayArchiveReadLimits
{
    /// Independent per-file byte/tick/member/input/history policy.
    service::room::ReplayFileLimits perFile;
    /// Aggregate output ticks, independent of offloaded source
    /// records.
    std::uint64_t maxTotalTicks{1000000};
    /// Aggregate encoded output bytes, not a resident-memory
    /// estimate.
    std::uint64_t maxTotalBytes{64 * 1024 * 1024};
    /// Live canonical map key limit; archived records have a separate
    /// view budget.
    std::size_t maxSnapshotKeys{65536};
};
/** @brief Checks canonical records, physical tick/checksum links and
 * Directory image metadata only. No RoomActor, runtime kernel, clock
 * or file I/O runs. Complete player-state continuity is verified by
 * workers or offline assembly.
 */
std::expected<std::vector<ReplayArchiveTail>, ReplayArchiveError>
inspectReplayArchives(
    const AtomicJournal::Snapshot&,
    service::room::ReplayFileLimits limits = {},
    std::size_t maxRecords = 65536
);
/** @brief Reassembles only canonical replay keys without reading
 * files or clocks.
 *
 * Histories begin at tick zero and join through identical complete
 * checkpoints/configuration. A legacy history may continue exactly
 * once into worker Directory extents; retained routes anchor the
 * final snapshot. Inputs and ticks retain their original order.
 * Limits bound aggregate output bytes/ticks as well as each actor
 * policy; codec limits separately bound each segment. maxRecords
 * bounds the complete source map and must be between one and the
 * durable store's supported maximum of 1,000,000 keys.
 */
std::expected<std::vector<ReplayArchive>, ReplayArchiveError>
assembleReplayArchives(
    const AtomicJournal::Snapshot&,
    service::room::ReplayFileLimits limits = {},
    std::size_t maxRecords = 65536
);
/** @brief Inspects snapshot-only histories with separate per-file and
 * aggregate bounds. Archive heads require a validated View and fail
 * closed through this entrypoint. */
std::expected<std::vector<ReplayArchiveTail>, ReplayArchiveError>
inspectReplayArchivesWithLimits(
    const AtomicJournal::Snapshot&, ReplayArchiveReadLimits
);
/** @brief Assembles snapshot-only histories with explicit independent
 * aggregate bounds; the strict tick-zero and complete anchor rules
 * are identical to assembleReplayArchives(). */
std::expected<std::vector<ReplayArchive>, ReplayArchiveError>
assembleReplayArchivesWithLimits(
    const AtomicJournal::Snapshot&, ReplayArchiveReadLimits
);
} // namespace service::lobby
