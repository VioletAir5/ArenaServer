/** @file
 * @brief Fixed storage wire primitives for the external public HOT
 * producer.
 */
#pragma once

#include <array>
#include <bit>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <optional>
#include <span>

namespace service::test::public_hot
{
inline constexpr std::uint32_t totalInputs = 6'000'000;
inline constexpr std::int64_t spacingNanos = 10'000;
/// A full 1 s public request deadline plus 250 ms of transport and
/// scheduling headroom at the unchanged 100,000 requests/s.
inline constexpr std::int64_t pendingBudgetNanos = 1'250'000'000;
inline constexpr std::size_t pendingLimit = std::bit_ceil(
    static_cast<std::size_t>(pendingBudgetNanos / spacingNanos)
);
inline constexpr std::size_t receiveBytes = 4 * 1024 * 1024 + 8;

enum class WireError
{
    Identity,
    Sequence,
    Frame,
    Protobuf,
    Snapshot,
    Capacity,
    Duplicate,
    Correlation
};

/** @brief Keeps the immutable absolute schedule; never samples a
 * clock. */
class OriginalSchedule
{
public:
    static std::optional<OriginalSchedule> at(std::int64_t start
    ) noexcept;
    std::optional<std::int64_t> due(std::uint32_t sequence
    ) const noexcept;
    std::int64_t start() const noexcept
    {
        return m_start;
    }
    std::int64_t end() const noexcept;

private:
    explicit OriginalSchedule(std::int64_t start) noexcept
        : m_start(start)
    {
    }
    std::int64_t m_start;
};

struct InputFrame
{
    /// One complete ordinary PacketCodec frame, never a batch input.
    std::array<std::byte, 64> bytes{};
    std::size_t size{0};
};

/** @brief Encodes original seq/parity controls without a protobuf
 * allocation. */
std::expected<InputFrame, WireError> encodeInput(
    std::uint64_t incarnation,
    std::uint64_t membershipEpoch,
    std::uint32_t sequence
) noexcept;

struct MemberBinding
{
    std::uint64_t player{0}, session{0}, epoch{0};
};

struct ReplyBinding
{
    std::uint64_t room{0}, incarnation{0};
    /// Canonical ascending player order, copied from real setup
    /// replies.
    std::array<MemberBinding, 2> members{};
    std::int32_t positionLimit{0};
};

struct PlayerState
{
    MemberBinding member;
    std::int32_t x{0}, y{0}, dx{0}, dy{0};
    std::uint64_t sequence{0};
};

struct Reply
{
    std::uint32_t sequence{0};
    /// Exactly one of a known public error or typed RoomInputStatus
    /// is set.
    std::uint32_t publicError{0}, inputResult{0};
    std::uint64_t tick{0}, checksum{0};
    std::array<PlayerState, 2> players{};
};

/** @brief Decodes one response with fixed schema bounds and real
 * checksum. Unknown fields, duplicates, recursion and third players
 * are rejected. A valid public error is classified separately from
 * any AH outcome.
 */
std::expected<Reply, WireError> decodeReply(
    std::span<const std::byte> frame, const ReplyBinding& expected
) noexcept;

struct ReadResult
{
    /// Caller advances by consumed and feeds any coalesced suffix
    /// again.
    std::size_t consumed{0};
    std::optional<Reply> reply;
    std::optional<WireError> error;
};

/** @brief Assembles at most one frame in caller-owned receive
 * storage. One IO owner calls feed; errors are terminal. Storage must
 * have exactly receiveBytes bytes and outlive this reader. No
 * per-frame heap is used.
 */
class ReplyReader
{
public:
    ReplyReader(std::span<std::byte>, ReplyBinding) noexcept;
    ReadResult feed(std::span<const std::byte>) noexcept;
    std::size_t pendingBytes() const noexcept
    {
        return m_filled;
    }

private:
    std::span<std::byte> m_storage;
    ReplyBinding m_binding;
    std::size_t m_filled{0}, m_needed{8};
    std::optional<WireError> m_error;
};

/** @brief Correlates at most pendingLimit live public requests on one
 * IO owner. Handles prevent stale slot reuse. Backward-shift deletion
 * keeps the fixed half-full hash table usable without tombstones or
 * periodic allocations. This table counts public requests, never
 * actual AH offers or WAL results.
 */
class PendingRequests
{
public:
    struct Handle
    {
        std::uint32_t sequence{0};
        std::uint32_t slot{0};
        std::uint64_t generation{0};
        bool operator==(const Handle&) const = default;
    };
    PendingRequests() noexcept;
    std::expected<Handle, WireError> reserve(std::uint32_t) noexcept;
    bool markWritten(Handle) noexcept;
    std::expected<Handle, WireError> complete(std::uint32_t) noexcept;
    std::size_t size() const noexcept
    {
        return pendingLimit - m_freeCount;
    }
    /// Only after actual owned FD closure; returns unresolved, not
    /// completed.
    std::size_t retireAfterClose() noexcept;

private:
    struct Slot
    {
        Handle handle;
        bool written{false};
    };
    static constexpr std::size_t tableSize = pendingLimit * 2;
    static std::size_t home(std::uint32_t) noexcept;
    std::size_t find(std::uint32_t) const noexcept;
    void erase(std::size_t) noexcept;
    std::array<Slot, pendingLimit> m_slots{};
    /// Zero means empty; otherwise the value is slot + 1.
    std::array<std::uint32_t, tableSize> m_table{};
    std::array<std::uint32_t, pendingLimit> m_free{};
    std::size_t m_freeCount{pendingLimit};
    std::uint64_t m_generation{0};
    /// Never reset after FD retirement; a wire request ID is never
    /// reused.
    std::uint32_t m_nextSequence{1};
};
} // namespace service::test::public_hot
