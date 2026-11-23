/** @file
 * @brief Publishes Lobby transactions only after their complete
 * journal batch is synced.
 */
#pragma once

#include <array>
#include <atomic>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <span>
#include <string>
#include <vector>

#include <boost/asio/any_io_executor.hpp>
#include <boost/container/flat_map.hpp>

#include "authority_meta.pb.h"
#include "envelope.pb.h"
#include "lobby/AuthorityCodec.h"
#include "lobby/ReplayArchiveView.h"
#include "lobby/RoomMigration.h"
#include "persistence/AtomicJournal.h"
#include "persistence/DurationStats.h"
#include "room/RoomRuntime.h"

namespace arena::runtime
{
class ConfigStore;
}

namespace arena::internal_rpc
{
class ResultAdmission;
}

namespace service::lobby
{
using arena::persistence::AtomicJournal;
/** @brief Serializes isolated business candidates and one physical
 * WAL write. The supplied executor must keep pumping until
 * stats().stopped. Mutable models exist only inside one owner
 * callback and never enter publication.
 */
class LobbyAuthority final
{
    struct State;

public:
    using Clock = arena::runtime::OwnerClock;
    using Reply = std::expected<
        arena::protocol::Envelope,
        arena::protocol::ErrorCode>;
    using Capture = std::function<void(Reply)>;
    using Cancellation = std::function<void()>;

    /** @brief Borrows one current-instance automatic canonical ACK.
     * The event is valid only during the observer call. After a real
     * warmup ACK, (Authority instance, room, firstDue) identifies the
     * measured schedule generation. It does not distinguish every
     * reconstruction before that first ACK.
     */
    struct AutoAckObservation
    {
        /// Exact durable room incarnation.
        RoomIdentity room;
        /// Original automatic ordinal, independent of manual logical
        /// ticks.
        std::uint64_t ordinal;
        /// Existing absolute origin of this room's automatic
        /// schedule.
        Clock::time_point firstDue;
        /// Original steady due of the acknowledged automatic cutoff.
        Clock::time_point due;
        /// Real steady time after canonical WAL proof and
        /// publication.
        Clock::time_point acknowledged;
    };

    /** @brief Selects a deterministic cohort from the server-assigned
     * incarnation and returns its saved movement capacity. */
    static std::uint32_t roomMovementBurst(
        std::uint64_t incarnation, std::uint32_t percent
    ) noexcept;

    struct RoomRollout
    {
        /// Share of newly reserved room incarnations using tick
        /// credit.
        std::uint32_t movementPercent{0};
        /// Share of matched rooms also eligible for the finite dash
        /// ability.
        std::uint32_t dashPercent{0};
    };

    struct Config
    {
        /// Exclusive local journal; opening/recovery precedes
        /// readiness.
        AtomicJournal::Config journal;
        /// Linux boot identity fencing unmapped steady-clock
        /// deadlines.
        std::string bootId;
        OnlineRegistryConfig registry;
        service::match::QueueConfig queue;
        RoomServiceConfig rooms;
        /// Startup cohorts used when the runtime document omits them.
        RoomRollout roomRollout;
        /// Published runtime documents may override the startup
        /// percentage.
        std::shared_ptr<arena::runtime::ConfigStore> runtime;
        /** @brief Reads both cohorts from the same published version.
         */
        RoomRollout currentRoomRollout() const noexcept;
        RoomDirectoryLimits directoryLimits;
        /// Optional shared archive capability. This instance also
        /// authorizes RoomMigration receipts. Authority retains it
        /// through recovery and shutdown but never stops this
        /// externally shared Store. Stop other clients and drain/stop
        /// the Store after Authority is stopped.
        std::shared_ptr<ReplayArchiveStore> archiveStore;
        /// Archived unique pack/group/source/metadata bounds,
        /// independent of the live journal key count. Startup
        /// requires the Store to drain.
        ReplayArchiveViewReader::Limits archiveViewLimits;
        /// Explicit aggregate replay/file policy for archive-backed
        /// startup. Actor bounds are additionally restricted by
        /// rooms.actor; live map cardinality always uses
        /// journal.maxKeys.
        /// Recovery aggregate capacity is independent of the live WAL
        /// budget.
        ReplayArchiveReadLimits archiveReplayLimits{
            .perFile = {},
            .maxTotalTicks = 2000000,
            .maxTotalBytes = 256ULL * 1024 * 1024};
        /// Control jobs, including undelivered completions. Within
        /// this total, min(3, maxPending - 1) slots are reserved from
        /// generic admission for two active Coordinator submissions
        /// and one Archiver publication.
        std::size_t maxPending{128};
        /// Tick jobs, including physical writes and completion
        /// delivery.
        std::size_t maxRoomPending{256};
        /// Retry receipts retained in the same bounded metadata
        /// image.
        std::size_t maxReceipts{4096};
        bool autoTicks{true};
        /// Domain clocks sampled once per candidate, never inside
        /// models.
        std::function<Clock::time_point()> now{Clock::now};
        std::function<std::int64_t()> wallNow;
        /// Post-commit nonblocking revocation notification;
        /// exceptions are isolated.
        std::function<void(SessionBinding)> onRevoked;
        /// Optional nonblocking ACK observer, empty by default. Runs
        /// on the owner outside the Stats mutex and must not
        /// allocate, perform I/O, wait, or recursively drive the
        /// owner. The stack event cannot escape. The published
        /// snapshot is current; same-batch aggregate Stats may still
        /// be old. Exceptions invalidate observation without undoing
        /// ACKs.
        std::function<void(const AutoAckObservation&)> onAutoAck;
        /// Fixed aggregate timing; disabled calls read no observer
        /// clock.
        bool observeTimings{false};
    };
    struct Snapshot
    {
    private:
        struct CoreBacking;
        struct DomainBacking;
        struct ImageBacking;
        struct RoomChanges;
        friend struct State;
        /** @brief Binds views to a retained domain and immutable
         * images.
         * @param[in] domain Nonnull retained domain owner.
         * @param[in] images Nonnull complete image-map owner.
         */
        Snapshot(
            std::shared_ptr<const DomainBacking> domain,
            std::shared_ptr<const ImageBacking> images
        );
        /// Declared before the public references that borrow this
        /// owner.
        std::shared_ptr<const DomainBacking> m_domain;
        /// Standalone immutable map; never retains a parent Snapshot.
        std::shared_ptr<const ImageBacking> m_images;
        std::shared_ptr<const RoomChanges> m_roomChanges;

    public:
        Snapshot(const Snapshot&);
        Snapshot(Snapshot&&) noexcept;
        Snapshot& operator=(const Snapshot&) = delete;
        Snapshot& operator=(Snapshot&&) = delete;
        /**
         * @brief Borrows the sorted room identities changed since the
         * exact preceding publication.
         * @param[in] predecessor Weak identity of the consumer's
         * source.
         * @return An empty span for a proven unchanged directory, or
         * nullopt when the consumer must read the whole directory.
         */
        std::optional<std::span<const RoomIdentity>> roomChangesSince(
            const std::weak_ptr<const Snapshot>& predecessor
        ) const noexcept;
        std::uint64_t revision{0};
        /// Exact validated domain values shared by room-only
        /// publications.
        const CoreCheckpoint& core;
        /// Read-only even through a const Snapshot: never a mutable
        /// reference.
        const arena::lobby_meta::Metadata& meta;
        std::shared_ptr<const RoomDirectory> directory;
        using RoomImages = boost::container::flat_map<
            RoomIdentity,
            std::shared_ptr<const service::room::RuntimeImage>>;
        /// Immutable image-map view retained independently of earlier
        /// Snapshots, including after copying or moving this view.
        const RoomImages& roomImages;
    };
    struct WorkingState
    {
    private:
        struct Auxiliary;
        friend struct State;
        explicit WorkingState(std::shared_ptr<Auxiliary>, std::shared_ptr<const Snapshot>);
        /// Owns the frozen clocks, metadata and disposable effect
        /// collector.
        std::shared_ptr<Auxiliary> m_aux;

    public:
        /// Fresh owner-local models; retaining these outside Mutation
        /// is forbidden.
        std::shared_ptr<OnlineRegistry> online;
        std::unique_ptr<service::match::MatchQueue> queue;
        /// Committed routing and worker values; never a local
        /// simulation.
        const std::shared_ptr<const Snapshot> base;
        /// Composed once with registry/queue/metadata in the same WAL
        /// CAS.
        std::vector<RoomDirectoryCommand> roomChanges;
        /// Passive remaining v1 values until their real worker Stage
        /// succeeds.
        RoomCheckpoint legacyRooms;
        arena::lobby_meta::Metadata& meta;
        const Clock::time_point now;
        const std::int64_t wallNow;
        ~WorkingState();
        WorkingState(const WorkingState&) = delete;
        WorkingState& operator=(const WorkingState&) = delete;
        /** @brief Returns a clock that retains only frozen auxiliary
         * values. */
        std::function<std::int64_t()> leaseClock() const;
        /** @brief Returns callbacks collecting candidate-only
         * revocation effects. */
        OnlineRegistry::KickFactory kickFactory() const;
        /** @brief Retains candidate metadata for bounded
         * owner-mailbox callbacks. */
        std::shared_ptr<arena::lobby_meta::Metadata>
        metadataHandle() const;
    };
    /// Mutations perform bounded domain work only: no RPC, disk,
    /// external effects, or escaping references to WorkingState.
    /// Capture must occur once before freeze.
    using Mutation = std::function<void(WorkingState&, Capture)>;
    /** @brief Bounds returned directory commands and encoded payload
     * bytes. These units are not Worker mailbox operations. Encoded
     * bytes include opaque command payloads and the returned
     * Envelope, not arbitrary std::function captures or journal
     * framing.
     */
    struct RoomBudget
    {
        /// Maximum returned RoomDirectoryCommand count, not Worker
        /// operations.
        std::size_t commands{0};
        /// Maximum encoded command strings and Reply Envelope bytes.
        /// No arbitrary callable capture or journal framing is
        /// introspected.
        std::size_t bytes{0};
    };
    struct RoomDelta
    {
        /// Bounded Apply, PruneReceipts or ArchivePublish outputs
        /// only.
        std::vector<RoomDirectoryCommand> commands;
        /// Delivered with the actual committed Snapshot after
        /// physical ACK.
        Reply reply;
    };
    /// Builds only Apply, PruneReceipts or ArchivePublish values from
    /// the current immutable view and the candidate's once-frozen
    /// clocks.
    using RoomBuilder = std::function<
        RoomDelta(const Snapshot&, Clock::time_point, std::int64_t)>;
    enum class Error
    {
        Cancelled,
        Capacity,
        Unavailable,
        OutcomeUnknown,
        InvalidState
    };
    struct CommitReply
    {
        Reply reply;
        std::shared_ptr<const Snapshot> committed;
    };
    using Completion = std::function<
        void(std::expected<CommitReply, Error>)>;
    /** @brief Owns one closed public Input or Ready intent, without
     * transport callbacks or mutable caller borrows. */
    struct RoomIngress
    {
        /// Closed public command family; no generic mutation
        /// callback.
        enum class Kind
        {
            Input,
            Ready
        };
        /// Owning bounded gateway identity from authenticated
        /// routing.
        std::string gatewayInstance;
        /// Exact transport, logical player and current session
        /// binding.
        std::uint64_t externalConnection{0}, player{0},
            sessionEpoch{0};
        /// Selects the original Input or Ready business rules.
        Kind kind{Kind::Input};
        /// Caller-supplied actor lifetime, membership and Input
        /// sequence.
        std::uint64_t actorIncarnation{0}, membershipEpoch{0},
            sequence{0};
        /// Original Input axes, validated by the shared interpreter.
        std::int32_t dx{0}, dy{0};
        /// Original Ready value.
        bool ready{false};
        /// Trusted service policy; never sourced from a public
        /// payload.
        std::chrono::milliseconds transportLease{0};
        /// Original dash intent on Input commands.
        bool dash{false};
    };
    /** @brief Selects the durable receipt awaited by the public
     * caller. */
    struct RoomIngressReceipt
    {
        /// Exact durable room lifetime.
        RoomIdentity room;
        /// Canonical ordered ingress sequence, not the client Input
        /// sequence.
        std::uint64_t sequence{0};
    };
    /** @brief Publishes one closed intent's reply and receipt after
     * WAL ACK. */
    struct IngressCommit
    {
        /// Original business reply and its immutable committed view.
        CommitReply commit;
        /// Present only when the service must await an applied
        /// receipt.
        std::optional<RoomIngressReceipt> receipt;
    };
    using IngressCompletion = std::function<
        void(std::expected<IngressCommit, Error>)>;
    enum class TimingJob : std::uint8_t
    {
        Ready,
        MatchStatus,
        MatchJoin,
        Count
    };
    enum class TimingBatch : std::uint8_t
    {
        RoomIngress,
        RoomBuilder,
        MatchStatus,
        Generic,
        Maintenance,
        MatchControl,
        Count
    };
    struct JobTiming
    {
        /// First successful FIFO admission to first owner selection.
        arena::persistence::DurationStats queuedToSelected;
        /// Actual Cancelled result, including deadline and stop.
        std::uint64_t cancelledOrExpired{0};
    };
    struct BatchTiming
    {
        /// Candidate preparation up to the call into journal.commit.
        arena::persistence::DurationStats build;
        /// Journal submission to Authority callback entry; includes
        /// dispatch.
        arena::persistence::DurationStats journalRoundTrip;
        /// Callback entry through the atomic Authority snapshot
        /// publication.
        arena::persistence::DurationStats publication;
        /// Publication through business callback return, before next
        /// pump. A Service Ready receipt waiter continues
        /// independently.
        arena::persistence::DurationStats callbacks;
        /// Jobs included in these successfully published batches.
        std::uint64_t committedJobs{0};
        /// MatchControl batches containing both request kinds.
        std::uint64_t mixedMatchControl{0};
        /// Subsets of these committed batches, never extra samples.
        std::uint64_t withApplies{0}, withCutoffs{0},
            withMaintenance{0};
    };
    struct Timing
    {
        bool enabled{false};
        /// Successfully published closed and full-fallback Heartbeat
        /// batches.
        std::uint64_t heartbeatLeaseBatches{0},
            heartbeatFallbackBatches{0};
        std::array<
            JobTiming,
            static_cast<std::size_t>(TimingJob::Count)>
            jobs{};
        /// One primary class per committed batch. Optional
        /// cutoff/maintenance suffixes retain their original job
        /// class; empty turns are Maintenance.
        std::array<
            BatchTiming,
            static_cast<std::size_t>(TimingBatch::Count)>
            batches{};
    };
    static_assert(
        sizeof(Timing) <= 4096,
        "Authority timing aggregates must remain fixed and bounded"
    );
    struct Stats
    {
        bool initialized{false}, ready{false}, failed{false},
            stopped{false};
        bool writeInFlight{false};
        std::size_t pending{0}, roomPending{0};
        std::uint64_t committed{0}, rejected{0}, cancelled{0},
            callbackFailures{0};
        /// Pre-admission pressured-member refusals; no callback or
        /// lease.
        std::uint64_t ingressQosRejected{0};
        /// Actual global pressure activated a sustained member quota.
        std::uint64_t ingressQosActivated{0};
        /// Observer exceptions or missing schedule origin. Saturates
        /// without wrapping; any nonzero value invalidates an
        /// observed benchmark.
        std::uint64_t autoAckObservationFailures{0};
        /// Automatic steady-clock due in this process generation.
        /// Admitted counts ingress WAL ACK; applied counts canonical
        /// RoomApply WAL ACK. Unapplied due remains debt on shutdown.
        std::uint64_t autoDue{0}, autoAdmitted{0}, autoApplied{0},
            pendingAutoDebt{0}, maxAutoAckLagNanos{0};
        /// Last automatic canonical ACK sample, in steady
        /// nanoseconds.
        std::uint64_t lastAutoAckDueNanos{0}, lastAutoAckNanos{0};
        AtomicJournal::Stats journal;
        /// Fixed-size aggregates copied under the existing Stats
        /// mutex.
        Timing timing;
    };

    /** @brief Queues startup recovery; listeners must wait for
     * initialized/ready. */
    LobbyAuthority(boost::asio::any_io_executor, Config);
    ~LobbyAuthority() noexcept;
    LobbyAuthority(const LobbyAuthority&) = delete;
    LobbyAuthority& operator=(const LobbyAuthority&) = delete;
    /** @brief Returns detached immutable committed data from any
     * thread. */
    std::shared_ptr<const Snapshot> snapshot() const noexcept;
    /** @brief Borrows the optional all-publications wake slot.
     * A ready snapshot causes an immediate catch-up outside the
     * mutex; otherwise recovery notifies when ready. Successful WAL
     * publications notify after their complete proof. The callback
     * may run on the registering thread or owner and must only
     * request nonblocking work. Exceptions cannot undo publication.
     * Capacity preserves an existing subscriber; callers may keep
     * polling and retry later. Cancellation disables only this entry
     * and releases its stored callback. A callback already acquired
     * by a publisher may finish later, so external state requires
     * weak or otherwise safe ownership.
     */
    std::expected<Cancellation, Error>
    subscribePublications(std::function<void()> notify);
    /** @brief Borrows the independent room-directory wake slot.
     * Uses the same lifetime and catch-up contract. A later commit
     * notifies this slot when it changed the durable room directory.
     */
    std::expected<Cancellation, Error>
    subscribeRoomPublications(std::function<void()> notify);
    /** @brief Admits one bounded transaction; synchronous rejection
     * never calls back. Cancellation/deadline before WAL admission
     * excludes the mutation. After admission, publication and exactly
     * one physical completion still occur.
     */
    std::expected<Cancellation, Error> submit(
        Mutation,
        Clock::time_point deadline,
        Completion,
        bool atTick = false
    );
    /** @brief Queues closed public ingress in the original tick FIFO.
     * Results and receipt selectors escape only after canonical WAL
     * ACK. The optional read-only cancellation token preserves the
     * caller's business timeout check and does not replace local
     * cancellation. */
    std::expected<Cancellation, Error> submitIngress(
        RoomIngress,
        Clock::time_point deadline,
        IngressCompletion,
        std::shared_ptr<const std::atomic<int>> externalCancellation =
            {}
    );
    /** @brief Reserves a deferred result only at real ingress
     * admission. The capability is borrowed for this synchronous
     * call. A failed reservation is a real Capacity rejection and
     * queues no work. */
    std::expected<Cancellation, Error> submitIngress(
        RoomIngress,
        Clock::time_point deadline,
        IngressCompletion,
        std::shared_ptr<const std::atomic<int>> externalCancellation,
        arena::internal_rpc::ResultAdmission* resultAdmission
    );
    /** @brief Returns immutable per-job typed admission limits.
     * Active queue occupancy may still cause a transient Capacity
     * rejection. */
    RoomBudget roomBudgetLimits() const noexcept;
    /** @brief Copies a bounded fair archive pack from one immutable
     * ACK-published directory. NotDurable rejects recovery, failure
     * or stop. The result retains raw selected records and prior
     * heads, never the complete Authority snapshot. This entry
     * performs no I/O or physics. */
    std::expected<RoomMigration::ArchiveSelection, RoomDirectoryError>
    selectArchives(
        RoomMigration::ArchiveBudget,
        std::optional<RoomIdentity> after = {}
    ) const;
    /** @brief Admits bounded room-local work with the same
     * cancellation and physical completion contract as submit(). This
     * entry cannot authorize public inputs or change
     * membership/retirement state.
     */
    std::expected<Cancellation, Error> submitRooms(
        RoomBudget,
        RoomBuilder,
        Clock::time_point deadline,
        Completion
    );
    /** @brief Coalesces one logical round over the currently eligible
     * rooms, including in manual mode. Finite WAL batches continue
     * that round; an already pending tick satisfies its room target.
     * An unadmitted pulse is not a durable restart obligation. */
    void requestTick() noexcept;
    /** @brief Closes admission and drains physical I/O without
     * blocking its caller. */
    void stop() noexcept;
    /** @brief Reads admission readiness from any thread. */
    bool ready() const noexcept;
    Stats stats() const noexcept;

private:
    std::expected<Cancellation, Error> subscribePublications(
        std::function<void()> notify, bool roomOnly
    );
    friend class LobbyService;
    struct HeartbeatIntent
    {
        std::string gatewayInstance;
        std::vector<std::uint64_t> connections;
        std::chrono::milliseconds transportLease{0};
    };
    struct HeartbeatCommit
    {
        CommitReply commit;
        std::vector<std::uint64_t> revoked;
    };
    using HeartbeatCompletion = std::function<
        void(std::expected<HeartbeatCommit, Error>)>;
    struct HeartbeatData;
    /** @brief Owns a closed lease-only intent in the unchanged
     * control FIFO. */
    std::expected<Cancellation, Error> submitHeartbeat(
        HeartbeatIntent,
        Clock::time_point,
        HeartbeatCompletion,
        std::shared_ptr<const std::atomic<int>> externalCancellation
    );
    enum class MutationMode : std::uint8_t
    {
        Control,
        Tick,
        MatchStatus,
        MatchJoin
    };
    /** @brief Allows adjacent service MatchJoin and MatchStatus
     * mutations to share a bounded FIFO transaction. A mutation may
     * run again from committed state after a sibling cancels. */
    std::expected<Cancellation, Error> submitMutation(
        Mutation,
        Clock::time_point,
        Completion,
        MutationMode,
        std::shared_ptr<HeartbeatData> heartbeat = {}
    );
    /// Owner posts and real journal completions retain shutdown
    /// state.
    std::shared_ptr<State> m_state;
};
} // namespace service::lobby
