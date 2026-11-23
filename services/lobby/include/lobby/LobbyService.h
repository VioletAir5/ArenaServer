/** @file
 * @brief Runs remote identity and persistence effects around durable
 * Lobby candidates.
 */
#pragma once
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <expected>
#include <functional>
#include <memory>
#include <optional>

#include <boost/asio/any_io_executor.hpp>

#include "lobby.pb.h"
#include "lobby/AuthClient.h"
#include "lobby/HotOfferControl.h"
#include "lobby/LobbyAuthority.h"
#include "lobby/NormalAckControl.h"
#include "lobby/ReplayArchiver.h"
#include "lobby/RoomChat.h"
#include "lobby/RoomClient.h"
#include "lobby/RoomInputSignals.h"
#include "lobby/StorageClient.h"
#include "persistence/DurationStats.h"

namespace service::lobby
{
/** @brief Owns bounded asynchronous orchestration; Authority alone
 * owns business state. The external executor must pump through
 * stopped before destroying the owner. Cancellation can report
 * promptly while an admitted WAL write still drains; only the
 * physical completion releases its admission slot.
 */
class LobbyService final
{
public:
    struct ArchiveConfig
    {
        /// Private bounded file store, owned by this Service
        /// instance.
        ReplayArchiveStore::Config store;
        /// Fair bounded publication policy; Authority supplies its
        /// clock.
        ReplayArchiver::Config archiver;
    };
    struct Config
    {
        /// Opt-in fixed NORMAL observation; absent leaves the ACK
        /// path unchanged.
        bool normalAckObservation{false};
        /// Complete durable business policy and journal bindings.
        LobbyAuthority::Config authority;
        /// Absent preserves programmatic callers without an archive
        /// store. Service is the sole archive owner; do not inject
        /// authority.archiveStore.
        std::optional<ArchiveConfig> archive;
        /// Independent role-bound remote dependencies.
        AuthClient::Config auth;
        StorageClient::Config storage;
        /// Exact Room nodes; private worker journals remain separate.
        RoomClient::Config rooms;
        /// Explicit Coordinator Data capture budget, at most one GiB.
        std::size_t coordinatorDataBytes{512 * 1024 * 1024};
        /// Optional override within the Coordinator's derived command
        /// and Data limits.
        std::size_t coordinatorBatch{0};
        /// Business jobs, including cancelled physical operations
        /// awaiting cleanup.
        std::size_t maxJobs{128};
        /// Gateway heartbeat lease, separate from token expiry and
        /// reconnect grace.
        std::chrono::milliseconds transportLease{1000};
        /// Retry receipt lifetime, never renewed by same-connection
        /// replay.
        std::chrono::milliseconds receiptRetention{60000};
        /// Frozen finite external-settlement policy; recovery
        /// preserves each budget.
        std::uint32_t settlementMaxAttempts{8};
        std::chrono::milliseconds settlementMaxElapsed{60000};
        std::chrono::milliseconds retryBase{100}, retryMax{5000};
        /// Paired opt-in HOT observation, requiring NORMAL
        /// observation.
        bool hotOfferObservation{false};
        /// Maximum independent receipt lookups per existing owner
        /// poll.
        std::size_t hotOfferPollBudget{64};
        /// Periodic fallback for background work and room waiters.
        std::chrono::milliseconds pollInterval{25};
        /// Optional physical job partition for phased RoomInput RPCs.
        /// Zero preserves the original shared job admission path.
        std::size_t reservedRoomInputJobs{0};
        /// Authenticated chat is available when a metadata audit sink
        /// is bound.
        RoomChat::Audit chatAudit;
        /// Optional fixed counters for authoritative Room input
        /// results.
        std::shared_ptr<RoomInputSignals> roomInputSignals;
    };
    template <class Reply>
    using Result = std::expected<Reply, arena::rpc::Status>;
    template <class Reply>
    using Completion = std::function<void(Result<Reply>)>;
    using Cancellation = std::function<void()>;
    using Admission = std::expected<Cancellation, arena::rpc::Status>;
    struct Stats
    {
        bool initialized{false}, ready{false}, failed{false},
            stopping{false}, stopped{false};
        /// Includes fixed bounded background loans as well as
        /// business jobs.
        std::size_t active{0}, authInflight{0}, storageInflight{0},
            roomInflight{0}, coordinatorPending{0};
        /// Last committed gauges; observations never prune or mutate
        /// authority.
        std::size_t onlineActive{0}, onlineRetained{0},
            roomIndexes{0}, transports{0}, receipts{0};
        std::size_t queued{0}, roomActors{0};
        std::uint64_t matchedPairs{0}, roomTicks{0},
            settlementsCommitted{0}, settlementsBlocked{0};
        std::uint64_t committedRevision{0};
        /// Applied Ready receipts selected by a directory wake.
        std::uint64_t readyReceiptsOnPublication{0};
        /// Applied Input receipts selected by a directory wake.
        std::uint64_t roomInputsOnPublication{0};
        /// Successful current-image queries selected by a directory
        /// publication wake.
        std::uint64_t roomQueriesOnPublication{0};
        /// Waiting MatchStatus replies selected by durable release.
        std::uint64_t matchStatusesOnPublication{0};
        /// Shape-valid RoomInput calls refused by the Service job
        /// budget; excludes Server, ID, posting and Authority
        /// refusals.
        std::uint64_t roomInputServiceOverloaded{0};
        /// Coordinator Data capture-credit usage and pre-copy
        /// refusals.
        std::size_t roomDataBytes{0}, roomDataBytesPeak{0};
        std::uint64_t roomDataByteRejected{0};
        /// Ready-associated warm cutoff admissions advanced by the
        /// coordinator.
        std::uint64_t readyDispatchAdvances{0};
        /// First-roster cutoff admissions advanced by Coordinator.
        std::uint64_t firstRosterDispatchAdvances{0};
        /// From first durable Ready receipt observed by Lobby through
        /// the final reply callback or abandonment on the service
        /// strand.
        arena::persistence::DurationStats readyWaitCompleted,
            readyWaitAbandoned;
        LobbyAuthority::Stats authority;
        /// Controller retention and Store disk loans are distinct
        /// gauges.
        bool archiveEnabled{false};
        ReplayArchiver::Stats archiver;
        ReplayArchiveStore::Stats archive;
    };
    /** @brief Starts asynchronous recovery and real dependency
     * probes. Invalid archive controller policy reports failed on the
     * owner; Store construction and base configuration may throw.
     * @param[in] roomExecutor Optional executor for Room RPC and
     * coordination. Keep it running until stopped. An empty executor
     * uses the Service strand.
     */
    LobbyService(
        boost::asio::any_io_executor,
        Config,
        boost::asio::any_io_executor roomExecutor = {}
    );
    ~LobbyService() noexcept;
    LobbyService(const LobbyService&) = delete;
    LobbyService& operator=(const LobbyService&) = delete;
    /** @brief Executes one unchanged public request under a trusted
     * physical identity. */
    Admission
        execute(arena::lobby::ExecuteRequest, arena::internal_rpc::Context, Completion<arena::lobby::ExecuteReply>);
    /** @brief Detaches only the exact retained physical and authority
     * generation. */
    Admission
        detach(arena::lobby::DetachRequest, arena::internal_rpc::Context, Completion<arena::lobby::DetachReply>);
    /** @brief Refreshes current leases and returns unknown or stale
     * physical IDs. */
    Admission
        heartbeat(arena::lobby::HeartbeatRequest, arena::internal_rpc::Context, Completion<arena::lobby::HeartbeatReply>);
    /** @brief Starts an operations-authorized handoff and returns
     * durable Prepare. */
    Admission
        migrate(arena::lobby::MigrationRequest, arena::internal_rpc::Context, Completion<arena::lobby::MigrationReply>);
    /** @brief Reads immutable migration facts without changing room
     * state. */
    Result<arena::lobby::MigrationReply>
        migrationStatus(arena::lobby::MigrationStatusRequest) const;
    /** @brief Begins one fixed NORMAL observation lifetime on the
     * owner. Validates all exact current Playing routes before
     * freezing the original 10s warmup, 60s due window and 30s tail.
     * Natural warm ACKs trigger arming; no schedule is retimed. One
     * arm/status/stop command may be pending.
     */
    Admission
        armNormalAck(NormalAckManifest, Completion<NormalAckStatus>);
    /** @brief Reads scalar observer progress on the same owner as ACK
     * delivery. */
    Admission normalAckStatus(Completion<NormalAckStatus>);
    /** @brief Closes new arming while retaining selected ACK tails.
     * Does not stop business service; finalization awaits the
     * existing stop().
     */
    Admission stopNormalAck(Completion<NormalAckStatus>);
    /** @brief Borrows immutable final data after actual
     * Authority/Journal drain. The shared report remains valid after
     * this Service wrapper is destroyed. No report exists when
     * observation is disabled or never began.
     */
    std::shared_ptr<const NormalAckReport>
    finalNormalAckReport() const noexcept;
    /** @brief Reads bounded HOT progress on the same serialized
     * owner. */
    Admission hotOfferStatus(Completion<HotOfferStatus>);
    /** @brief Borrows the sole final HOT arrays after actual WAL and
     * selected completion-capture destruction. Empty when disabled or
     * never begun. */
    std::shared_ptr<const HotOfferReport>
    finalHotOfferReport() const noexcept;
    /** @brief Fences admission and drains actual child/WAL work
     * without blocking. */
    void stop() noexcept;
    /** @brief Observes published readiness and physical work from any
     * thread. */
    Stats stats() const noexcept;
    struct QueueMetrics
    {
        std::size_t activeRequests{0}, authorityPending{0};
        std::size_t queuedDataActions{0}, queuedControlActions{0};
    };
    /** @brief Samples bounded work counters without scanning room
     * images. */
    QueueMetrics queueMetrics() const;

private:
    struct State;
    /// Self-retained until every accepted physical operation has
    /// completed.
    std::shared_ptr<State> m_state;
};
} // namespace service::lobby
