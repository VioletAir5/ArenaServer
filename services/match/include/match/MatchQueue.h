/** @file
 * @brief Owns bounded, deterministic 1v1 matchmaking on one executor.
 */
#pragma once

#include <array>
#include <chrono>
#include <cstdint>
#include <expected>
#include <functional>
#include <memory>
#include <optional>
#include <vector>

#include "arena/domain/Ticket.h"
#include "logging/StructuredLog.h"
#include "tracing/TraceParent.h"

namespace service::match
{
using Clock = std::chrono::steady_clock;
using PlayerId = arena::domain::PlayerId;
using SessionId = arena::domain::SessionId;
using TicketId = arena::domain::TicketId;
using TicketState = arena::domain::Ticket::State;

enum class Availability
{
    Ready,
    Paused,
    Gone
};
enum class QueueError
{
    InvalidRequest,
    Conflict,
    Capacity,
    NotFound,
    AlreadyAssigned
};

/** @brief Configures one process-local queue; durations use monotonic
 * time. */
struct QueueConfig
{
    /// Initial inclusive MMR difference accepted by each participant.
    std::uint32_t initialWindow{50};
    /// MMR points added after each complete expansion interval.
    std::uint32_t expansionStep{25};
    /// Positive interval between window expansions.
    std::chrono::milliseconds expansionInterval{1000};
    /// Inclusive ceiling for each participant's window.
    std::uint32_t maximumWindow{500};
    /// Exclusive queue deadline, never extended by retries or
    /// recovery.
    std::chrono::milliseconds timeout{30000};
    /// Minimum retry history after cancellation, timeout or
    /// assignment release.
    std::chrono::milliseconds retention{60000};
    /// Total retained records, including pinned assignments and retry
    /// history.
    std::size_t maxTickets{4096};
    /// Maximum waiting players; history consumes a separate total
    /// limit.
    std::size_t maxQueued{1024};
    /// Candidate comparisons allowed per tick; a rotating cursor
    /// prevents starvation.
    std::size_t comparisonsPerTick{8192};
    /// Optional nonblocking owner-only durable ID source. Values must
    /// be positive, strictly increasing and below 2^63; empty means
    /// unavailable. A rejected/throwing source must not reenter this
    /// queue or retain work.
    std::function<std::optional<std::uint64_t>()> ticketIdSource;
};

/** @brief Copies ticket state without exposing mutable domain
 * entities. */
struct TicketSnapshot
{
    /// Authenticated participant owning this admission.
    PlayerId playerId;
    /// Logical session authorized to query or cancel the ticket.
    SessionId sessionId;
    /// Server-allocated identity, independent of the client join key.
    TicketId ticketId;
    /// Client-generated nonzero operation key, scoped to the
    /// authenticated player.
    std::uint64_t joinKey;
    /// Copied domain lifecycle state; Reserved is never exposed
    /// mid-pair.
    TicketState state;
    /// Server rating captured once at initial admission.
    std::uint32_t mmr;
    /// Current inclusive difference, frozen together with terminal
    /// wait.
    std::uint32_t window;
    /// Elapsed wait from admission to observation or terminal
    /// transition.
    std::uint64_t waitedMs;
    /// Remaining queue lifetime, zero outside Queued.
    std::uint64_t remainingMs;
    /// Shared nonzero pair identity after assignment; zero before
    /// assignment.
    std::uint64_t matchId{0};
    /// Assigned peer identity, absent before pairing.
    std::optional<PlayerId> opponent;
    /// Reciprocal peer ticket, retained with assignment history.
    std::optional<TicketId> opponentTicket;
    /// Queued or assigned and not explicitly released by the
    /// allocation owner.
    bool active{true};
    /// Trusted room allocation retained with both assignment
    /// histories.
    std::optional<arena::domain::RoomId> roomId;
    /// Original public admission trace, empty for legacy callers.
    arena::logging::TraceId joinTrace{};
    /// W3C context captured by the same original admission.
    std::optional<arena::tracing::TraceParent> joinTraceParent{};
    bool operator==(const TicketSnapshot&) const = default;
};
using QueueResult = std::expected<TicketSnapshot, QueueError>;

/** @brief Exports each newly committed pair once to its allocation
 * owner. */
struct PairAssignment
{
    /// First participant committed by the deterministic search.
    TicketSnapshot first;
    /// Reciprocal participant; shares the first ticket's match ID.
    TicketSnapshot second;
};

/** @brief Stores cumulative counts and fixed histograms without
 * sample growth. */
struct QueueMetrics
{
    /// Histogram upper bounds; the final bin also contains overflow.
    static constexpr std::array<std::uint64_t, 8> waitBoundsMs{
        100, 500, 1000, 5000, 10000, 30000, 60000, UINT64_MAX
    };
    static constexpr std::array<std::uint64_t, 8> gapBounds{
        0, 25, 50, 100, 200, 300, 500, UINT64_MAX
    };
    /// Saturating cumulative ticket lifecycle event counts.
    std::uint64_t joined{0}, replayed{0}, cancelled{0}, expired{0};
    /// Saturating cumulative assignment, failure and release counts.
    std::uint64_t matchedPairs{0}, rejected{0}, releasedPairs{0};
    /// Physical current gauges, reset when the owning service stops.
    std::size_t queued{0}, assignedPlayers{0}, retained{0};
    /// One observation per assigned player, measured from initial
    /// admission.
    std::array<std::uint64_t, 8> matchedWait{};
    /// One observation per pair; absolute difference of server-owned
    /// MMRs.
    std::array<std::uint64_t, 8> mmrGap{};
    /// Cancellation and expiry wait observations, separate from
    /// successful matches.
    std::array<std::uint64_t, 8> abandonedWait{};
    /// Cumulative sums for mean successful player wait and mean pair
    /// rating gap.
    std::uint64_t totalMatchedWaitMs{0}, totalMmrGap{0};
    bool operator==(const QueueMetrics&) const = default;
};

/** @brief Persists queue policy without retaining executable
 * dependencies. */
struct QueueCheckpointPolicy
{
    /// Initial inclusive MMR window at admission.
    std::uint32_t initialWindow{50};
    /// MMR points added per complete expansion interval.
    std::uint32_t expansionStep{25};
    /// Inclusive ceiling for an expanded MMR window.
    std::uint32_t maximumWindow{500};
    /// Positive duration between window expansions.
    std::chrono::milliseconds expansionInterval{1000};
    /// Exclusive lifetime measured from the original admission.
    std::chrono::milliseconds timeout{30000};
    /// Minimum lifetime of released or terminal retry history.
    std::chrono::milliseconds retention{60000};
    /// Total retained records, including active assignments.
    std::size_t maxTickets{4096};
    /// Maximum waiting players across all logical sessions.
    std::size_t maxQueued{1024};
    /// Maximum candidate comparisons in one upkeep pass.
    std::size_t comparisonsPerTick{8192};
    bool operator==(const QueueCheckpointPolicy&) const = default;
};

/** @brief Captures one retained ticket, including released assignment
 * history. */
struct QueueEntryCheckpoint
{
    /// Immutable server-allocated ticket identity.
    TicketId ticketId;
    /// Authenticated player owning the original admission.
    PlayerId playerId;
    /// Reconnect-stable logical session owning this ticket.
    SessionId sessionId;
    /// Original nonzero client operation key.
    std::uint64_t joinKey;
    /// Server rating captured once at admission.
    std::uint32_t mmr;
    /// Validated domain state and its exact transition revision.
    service::state::Snapshot<TicketState> lifecycle;
    /// Original monotonic admission time, never renewed by recovery.
    Clock::time_point admitted;
    /// Time at which wait and MMR expansion became frozen.
    std::optional<Clock::time_point> finished;
    /// Start of terminal-history retention, absent while assigned and
    /// active.
    std::optional<Clock::time_point> reclaimFrom;
    /// Shared pair identity, zero before assignment.
    std::uint64_t matchId{0};
    /// Peer player retained with assignment history.
    std::optional<PlayerId> opponent;
    /// Peer ticket, which may already have retired after release.
    std::optional<TicketId> opponentTicket;
    /// Whether this ticket still occupies the player's active slot.
    bool active{true};
    /// Trusted allocation retained after assignment release.
    std::optional<arena::domain::RoomId> roomId;
    /// Opaque admission trace retained along with the original key.
    arena::logging::TraceId joinTrace{};
    /// W3C context captured by the same original admission.
    std::optional<arena::tracing::TraceParent> joinTraceParent{};
    bool operator==(const QueueEntryCheckpoint&) const = default;
};

/** @brief Preserves a bounded search even when its candidate was
 * reclaimed. */
struct QueueSearchCheckpoint
{
    /// Anchor identity for an incomplete candidate scan.
    std::optional<std::uint64_t> anchor;
    /// Best compatible peer observed during that scan.
    std::optional<std::uint64_t> bestCandidate;
    /// Exact rating difference for the saved best peer.
    std::uint32_t bestGap{0};
    /// Last completed anchor; removed identities remain valid
    /// cursors.
    std::uint64_t anchorAfter{0};
    /// Last compared ticket in the incomplete scan.
    std::uint64_t candidateAfter{0};
    /// Initial scan ceiling excluding later admissions.
    std::uint64_t ceiling{0};
    /// Original window-sampling time for the incomplete scan.
    Clock::time_point time{};
    bool operator==(const QueueSearchCheckpoint&) const = default;
};

/** @brief Owns a complete queue image; clock mapping belongs to its
 * codec. */
struct QueueCheckpoint
{
    /// Supported in-memory checkpoint schema version.
    std::uint32_t version{1};
    /// Scalar policy that must match the restored queue
    /// configuration.
    QueueCheckpointPolicy policy;
    /// Entries remain in canonical ascending TicketId order.
    std::vector<QueueEntryCheckpoint> entries;
    /// Greatest monotonic command time accepted by the original
    /// owner.
    std::optional<Clock::time_point> lastNow;
    /// Highest ID consumed, including later admission-allocation
    /// failures.
    std::uint64_t lastTicketId{0};
    /// Highest valid ID consumed from the external durable source.
    std::uint64_t lastDurableId{0};
    /// Whether restoration must inject an external durable ID source.
    bool externalIds{false};
    /// Complete resumable nearest-neighbour search state.
    QueueSearchCheckpoint search;
    /// Cumulative counters, histograms and current occupancy gauges.
    QueueMetrics metrics;
    bool operator==(const QueueCheckpoint&) const = default;
};
enum class QueueRecoveryError
{
    InvalidCheckpoint,
    PolicyMismatch,
    Capacity
};
/** @brief Serializes ticket identity, lifecycle, pairing and
 * accounting.
 *
 * Construct, call and destroy on one owner thread. Availability is
 * sampled on that owner and must not reenter this queue. No room
 * allocation is performed.
 */
class MatchQueue final
{
public:
    using Eligibility = std::function<
        Availability(PlayerId, SessionId)>;
    /** @brief Validates limits and captures the current owner thread.
     * @param[in] eligibility Reports current logical session
     * eligibility.
     */
    explicit MatchQueue(
        QueueConfig = {}, Eligibility eligibility = {}
    );
    ~MatchQueue();
    MatchQueue(const MatchQueue&) = delete;
    MatchQueue& operator=(const MatchQueue&) = delete;
    /** @brief Replays a key or returns the player's single active
     * ticket.
     * @param[in] mmr Trusted server rating in [0, 10000].
     * @param[in] now Nondecreasing monotonic time used by every queue
     * operation.
     * @param[in] joinTrace Canonical correlation retained on new
     * admission.
     * @param[in] joinTraceParent Optional W3C context from the
     * original admission.
     */
    QueueResult join(
        PlayerId,
        SessionId,
        std::uint64_t joinKey,
        std::uint32_t mmr,
        Clock::time_point now,
        arena::logging::TraceId joinTrace = {},
        std::optional<arena::tracing::TraceParent> joinTraceParent =
            {}
    );
    /** @brief Recovers an existing operation or active ticket before
     * rating lookup. Returns empty only when a new admission is
     * needed. This owner-only lookup lets gateway retries preserve
     * the original server rating during outages.
     */
    std::optional<TicketSnapshot> replay(
        PlayerId,
        SessionId,
        std::uint64_t joinKey,
        Clock::time_point now
    );
    /** @brief Cancels only the caller's waiting ticket; terminal
     * retries are safe. */
    QueueResult
    cancel(PlayerId, SessionId, TicketId, Clock::time_point now);
    /** @brief Looks up only a ticket belonging to the caller's
     * logical session. */
    QueueResult
    status(PlayerId, SessionId, TicketId, Clock::time_point now);
    /** @brief Expires records and returns newly committed pairs once,
     * within the configured comparison budget. */
    std::vector<PairAssignment> advance(Clock::time_point now);
    /** @brief Releases both assignment fences after the allocation
     * owner finishes. Retry is harmless; assigned history remains for
     * the configured retention. A trusted room value is stored in
     * both released histories without allocating or mutating a room.
     */
    bool release(
        std::uint64_t matchId,
        Clock::time_point now,
        std::optional<arena::domain::RoomId> room = {}
    );
    /** @brief Returns owner-consistent cumulative metrics and
     * physical gauges. */
    QueueMetrics metrics() const;
    /** @brief Copies owner state without maintenance, callbacks or ID
     * allocation. */
    QueueCheckpoint checkpoint() const;
    /** @brief Validates and reconstructs indexes on the current
     * construction owner. Numeric policy must match the checkpoint.
     * Only ticketIdSource and eligibility are supplied by the caller;
     * neither is invoked by recovery.
     */
    static std::expected<
        std::unique_ptr<MatchQueue>,
        QueueRecoveryError>
    restore(const QueueCheckpoint&, QueueConfig, Eligibility = {});

private:
    struct State;
    /// Owner-affine implementation containing domain Tickets and all
    /// indexes.
    std::unique_ptr<State> m_state;
};
} // namespace service::match
