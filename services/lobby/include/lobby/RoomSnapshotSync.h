/** @file
 * @brief Bounded baseline selection and client application for room
 * snapshots.
 */
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>

#include "envelope.pb.h"

namespace service::lobby
{
/** @brief Identifies the room, route and recipient generation of an
 * ACK. */
struct RoomSnapshotStream
{
    std::uint64_t roomId;
    std::uint64_t incarnation;
    std::uint64_t routeEpoch;
    std::uint64_t sessionEpoch;
    std::uint64_t membershipEpoch;
    bool operator==(const RoomSnapshotStream&) const = default;
};

/** @brief Retains a fixed number of serialized snapshots on the Lobby
 * strand. */
class RoomSnapshotSync final
{
public:
    static constexpr std::size_t maxBytes = 16 * 1024;
    static constexpr std::size_t maxMembers = 256;
    static constexpr std::size_t historyEntries = 128;
    static constexpr std::uint32_t maxAoiRadius = 256;

    RoomSnapshotSync();
    ~RoomSnapshotSync();
    /** @brief Uses a retained, recipient-fenced ACK or returns a full
     * snapshot. */
    std::optional<arena::protocol::RoomSnapshotUpdate>
    update(const RoomSnapshotStream&, arena::protocol::RoomSnapshot, const arena::protocol::RoomSnapshotSyncRequest&);

    /** @brief Projects an authenticated observer's AOI from committed
     * room frames. */
    std::optional<arena::protocol::RoomAoiUpdate>
    updateAoi(const RoomSnapshotStream&, const arena::protocol::RoomSnapshot&, std::uint64_t observer, const arena::protocol::RoomAoiRequest&);

private:
    struct Entry;
    Entry* find(const arena::protocol::RoomSnapshotVersion&) noexcept;
    Entry*
    remember(const arena::protocol::RoomSnapshotVersion&, const arena::protocol::RoomSnapshot&);
    /// Allocates only after the first opted-in snapshot request.
    std::unique_ptr<Entry[]> m_history;
    /// The next bounded history slot to replace.
    std::size_t m_next{0};
};

enum class RoomSnapshotApply
{
    Applied,
    Ignored,
    NeedsFull
};

/** @brief Commits validated state and retains one ACK for the
 * expected stream. */
class RoomSnapshotReplica final
{
public:
    /** @brief Clears the old baseline when trusted connection or room
     * state changes. */
    void bind(RoomSnapshotStream);
    /** @brief Validates the target and checksum before replacing the
     * current snapshot. */
    RoomSnapshotApply
    apply(const arena::protocol::RoomSnapshotUpdate&);
    const arena::protocol::RoomSnapshot* state() const noexcept;
    /** @brief Returns an ACK only for an applied snapshot. */
    arena::protocol::RoomSnapshotSyncRequest request() const;

private:
    /// Expected identity established by the caller's current
    /// authenticated room binding.
    std::optional<RoomSnapshotStream> m_stream;
    /// Owns the last committed snapshot, independent of the receive
    /// buffer.
    std::optional<arena::protocol::RoomSnapshot> m_state;
    /// Requests a full snapshot without discarding display state.
    bool m_needsFull{false};
};
} // namespace service::lobby
