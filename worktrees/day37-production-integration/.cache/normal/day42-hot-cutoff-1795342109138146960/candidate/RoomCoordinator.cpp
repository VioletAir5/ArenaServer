/** @file
 * @brief Joins exact Room worker proposals to the single Lobby
 * transaction owner.
 */
#include "lobby/RoomCoordinator.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <deque>
#include <iterator>
#include <limits>
#include <map>
#include <mutex>
#include <optional>
#include <set>
#include <stdexcept>
#include <type_traits>
#include <utility>

#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>
#include <openssl/crypto.h>

#include "RoomCapacityPlan.h"
#include "RoomJobIndex.h"
#include "lobby/LegacyRoomImport.h"
#include "lobby/Protocol.h"
#include "logging/StructuredLog.h"
#include "room/RoomWire.h"

namespace service::lobby
{
namespace
{
namespace pb = arena::room;
namespace rw = service::room::wire;
using Authority = LobbyAuthority;
using Status = arena::rpc::Status;
using Clock = RoomCoordinator::Clock;
using Image = service::room::RuntimeImage;
using Work = Authority::WorkingState;
using Mono = std::chrono::steady_clock;
constexpr std::uint64_t probeRoom = (std::uint64_t{1} << 63) | 1001;
void probeHot(RoomIdentity id, const char* stage, std::uint64_t first = 0,
              std::uint64_t second = 0, std::uint64_t third = 0)
{
    if (id.room == probeRoom)
        std::fprintf(stderr, "[PROBE-cutoff] time=%lld stage=%s first=%llu second=%llu third=%llu\n",
            static_cast<long long>(std::chrono::duration_cast<std::chrono::microseconds>(
                Mono::now().time_since_epoch()).count()), stage,
            static_cast<unsigned long long>(first),
            static_cast<unsigned long long>(second),
            static_cast<unsigned long long>(third));
}
constexpr std::int64_t migrationBudget = 8'000'000'000LL;
std::int64_t nanos(Clock::time_point value)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               value.time_since_epoch()
    )
        .count();
}
bool terminal(RoomMigrationPhase phase)
{
    return phase == RoomMigrationPhase::Committed ||
           phase == RoomMigrationPhase::Aborted;
}
Status authorityStatus(Authority::Error error)
{
    switch (error)
    {
    case Authority::Error::Cancelled:
        return arena::rpc::CANCELLED;
    case Authority::Error::Capacity:
        return arena::rpc::OVERLOADED;
    case Authority::Error::OutcomeUnknown:
        return arena::rpc::OUTCOME_UNKNOWN;
    case Authority::Error::InvalidState:
        return arena::rpc::CONFLICT;
    default:
        return arena::rpc::UNAVAILABLE;
    }
}
std::string initialTransfer(RoomIdentity id)
{
    return "initial-" + std::to_string(id.room) + "-" +
           std::to_string(id.incarnation);
}
std::string
migrationTransfer(RoomIdentity id, std::uint64_t migration)
{
    return "migration-" + std::to_string(id.room) + "-" +
           std::to_string(id.incarnation) + "-" +
           std::to_string(migration);
}
pb::Image wireImage(RoomIdentity id, const RoomWorkerImage& image)
{
    pb::Image value;
    value.set_version(1);
    value.set_room_id(id.room);
    value.set_incarnation(id.incarnation);
    value.set_physical_tick(image.tick);
    value.set_checksum(image.checksum);
    value.set_cursor(image.cursor);
    value.set_logical_tick(image.logicalTick);
    value.set_opaque(image.checkpoint);
    value.set_fingerprint(roomImageFingerprint(id, image));
    return value;
}
RoomWorkerImage
directoryImage(const pb::Image& image, std::string checkpoint)
{
    return {
        image.physical_tick(),
        image.checksum(),
        image.cursor(),
        std::move(checkpoint),
        image.logical_tick()};
}
bool sameBase(
    const RoomRouteRecord* current, const RoomRouteRecord& before
)
{
    return current && current->identity == before.identity &&
           current->owner == before.owner &&
           current->ownerEpoch == before.ownerEpoch &&
           current->image == before.image &&
           current->lifecycle == before.lifecycle;
}
/** @brief Prepare fences ownership, not a tick image that may advance
 * in its queue. */
bool samePrepareBase(
    const RoomRouteRecord* current, const RoomRouteRecord& before
)
{
    return current && current->identity == before.identity &&
           current->owner == before.owner &&
           current->ownerEpoch == before.ownerEpoch &&
           current->lifecycle == before.lifecycle &&
           current->handoff == before.handoff &&
           current->migrationWatermark == before.migrationWatermark;
}
bool matchesStart(
    const RoomRouteRecord* route,
    std::uint64_t id,
    std::uint64_t sourceEpoch,
    std::string_view target
)
{
    return route && route->handoff && route->handoff->id == id &&
           route->handoff->sourceEpoch == sourceEpoch &&
           RoomClient::nodeOf(route->handoff->target) ==
               std::optional(std::string(target));
}
bool sameHandoff(
    const RoomRouteRecord* current, const RoomRouteRecord& before
)
{
    return sameBase(current, before) &&
           current->handoff == before.handoff &&
           current->migrationWatermark == before.migrationWatermark;
}
std::optional<ManagedRoom>
managed(const RegistryCheckpoint& registry, std::uint64_t room)
{
    const auto found = std::find_if(
        registry.rooms.begin(),
        registry.rooms.end(),
        [&](const auto& entry)
        { return entry.roomId.value() == room; }
    );
    return found != registry.rooms.end() ? found->managed
                                         : std::nullopt;
}
service::room::RuntimeAllocation allocation(const ManagedRoom& room)
{
    const service::room::Member first{
        room.members[0].playerId,
        room.members[0].sessionId,
        room.members[0].roomEpoch};
    const service::room::Member second{
        room.members[1].playerId,
        room.members[1].sessionId,
        room.members[1].roomEpoch};
    return {
        room.matchId,
        {first, second},
        {room.members[0].initialMmr, room.members[1].initialMmr}};
} /** @brief A stable rendezvous score chooses initial owners, never
     an alternate route. */
std::uint64_t score(RoomIdentity room, std::string_view node)
{
    std::uint64_t hash = 14695981039346656037ULL;
    for (auto value : {room.room, room.incarnation})
        for (unsigned shift = 0; shift < 64; shift += 8)
        {
            hash ^= (value >> shift) & 255;
            hash *= 1099511628211ULL;
        }
    for (unsigned char value : node)
    {
        hash ^= value;
        hash *= 1099511628211ULL;
    }
    return hash;
}
void removePending(Work& work, RoomIdentity id)
{
    auto* entries = work.meta.mutable_pending_rooms();
    for (int index = entries->size(); index-- > 0;)
        if (entries->Get(index).room_id() == id.room &&
            entries->Get(index).incarnation() == id.incarnation)
            entries->DeleteSubrange(index, 1);
}
const arena::lobby_meta::PendingRoom*
pending(const arena::lobby_meta::Metadata& metadata, RoomIdentity id)
{
    for (const auto& entry : metadata.pending_rooms())
        if (entry.room_id() == id.room &&
            entry.incarnation() == id.incarnation)
            return &entry;
    return nullptr;
}
/** @brief Returns a bounded public error without storing a caller
 * request ID. */
std::string publicReply(
    const service::room::RuntimeCommand& command,
    const pb::CommandResult& result,
    const Image& image
)
{
    if (command.kind ==
        service::room::RuntimeCommandKind::SettlementAck)
        return {};
    auto encoded = encodeRoomReply(command, result, image);
    arena::protocol::Envelope reply;
    if (encoded)
        reply = std::move(*encoded);
    else
    {
        reply.set_msg_id(arena::protocol::MSG_ERROR);
        reply.mutable_error()->set_code(encoded.error());
    }
    std::string bytes;
    if (!reply.SerializeToString(&bytes) || bytes.size() > 16 * 1024)
        throw std::invalid_argument("invalid bounded room receipt");
    return bytes;
}
/** @brief Qualifies explicit capacities before any client/resource
 * construction.
 * @param[in] config Caller policy; empty profiles retain legacy
 * counts.
 * @param[in] commands Actual Authority command limit.
 */
RoomCoordinator::Config
capacityConfig(RoomCoordinator::Config config, std::size_t commands)
{
    if (!config.maxDataBytes ||
        config.maxDataBytes > detail::CapacityPlan::maxDataBytes)
        throw std::invalid_argument(
            "invalid Coordinator Data byte budget"
        );
    if (!config.client.workerProfiles.empty())
    {
        const auto plan = detail::CapacityPlan::derive(
            config.client.workerProfiles,
            commands,
            config.maxDataBytes
        );
        if (!plan || !detail::CapacityPlan::matches(
                         config.client.workerProfiles,
                         config.client.nodes
                     ))
            throw std::invalid_argument(
                "invalid Worker capacity profile"
            );
        config.maxInflight = plan->inflight;
        config.maxBatch = plan->batch;
        config.client.maxInflight = plan->transports;
    }
    if (!config.maxInflight ||
        config.maxInflight > detail::CapacityPlan::maxInflight ||
        !config.maxBatch ||
        config.maxBatch > detail::CapacityPlan::maxBatch)
        throw std::invalid_argument("invalid Coordinator count budget"
        );
    if (config.maxBatchOverride)
    {
        const auto limit = detail::CapacityPlan::batchLimit(
            2 * config.maxInflight,
            commands
        );
        if (config.maxBatchOverride > limit)
            throw std::invalid_argument("Coordinator batch exceeds "
                                        "the Data or Authority limit"
            );
        config.maxBatch = config.maxBatchOverride;
    }
    return config;
}
} // namespace

struct RoomCoordinator::State : std::enable_shared_from_this<State>
{
    using Lane = detail::RoomJobLane;
    using JobKey = detail::RoomJobKey;
    using Token = detail::RoomJobIndex::Token;
    /** @brief Restores the exact physical loan across nested
     * continuations. */
    struct JobScope
    {
        State& state;
        Token previous;
        JobScope(State& value, Token token)
            : state(value)
            , previous(value.currentJob)
        {
            state.currentJob = token;
        }
        ~JobScope()
        {
            state.currentJob = previous;
        }
    };
    struct Health
    {
        std::string worker;
        /// Only a positive probe from this discovery version
        /// qualifies.
        std::uint64_t version{0};
        Mono::time_point due{};
        bool ready{false}, probing{false};
    };
    struct Installed
    {
        /// Confirmed process instance; a restart cannot reuse its
        /// grant.
        std::string owner;
        /// Canonical ownership epoch, independent of advancing tick
        /// images.
        std::uint64_t epoch{0};
    };
    /** @brief Retains one ready discovery node's exact probe
     * qualification. */
    struct QualifiedNode
    {
        /// Ready discovery node in its original configured order.
        std::string node;
        /// Exact positive-probe process identity, when qualified.
        std::optional<std::string> worker;
        /// Ready node awaiting a probe for the current runtime
        /// version.
        bool unknown{false};
        bool operator==(const QualifiedNode&) const = default;
    };
    /** @brief Captures one coherent ready-node view for this owner
     * pass. */
    struct QualifiedWorkers
    {
        /// Runtime snapshot version shared by every ready-node row.
        std::uint64_t version{0};
        /// Probe qualification captured once on this owner pass.
        std::vector<QualifiedNode> nodes;
        bool operator==(const QualifiedWorkers&) const = default;
        /** @brief Borrows one captured ready-node row without
         * allocating. */
        const QualifiedNode* find(std::string_view node
        ) const noexcept
        {
            const auto found = std::find_if(
                nodes.begin(),
                nodes.end(),
                [&](const auto& value) { return value.node == node; }
            );
            return found == nodes.end() ? nullptr : &*found;
        }
    };
    /** @brief Preserves the existing per-route control-before-data
     * priority. */
    enum class WorkKind
    {
        Progress, ///< Continue the current durable handoff.
        Recover,  ///< Recover a missing or replaced owner.
        Prune, ///< Remove applied receipts whose retention elapsed.
        Activate, ///< Grant a cold canonical cutoff its ownership.
        Execute   ///< Execute an already installed canonical cutoff.
    };
    /** @brief A bounded advance can release a public room waiter. */
    enum class DispatchAdvance : std::uint8_t
    {
        None,
        FirstRoster,
        Ready
    };
    /** @brief Owns a semantic choice and a non-owning record
     * identity. */
    struct WorkItem
    {
        /// Exact room lifetime selected by the source snapshot.
        RoomIdentity room;
        /// Existing per-route scheduling priority.
        WorkKind kind;
        /// Owned replacement worker only for a recovery action.
        std::string target;
        /// Weak identity cannot keep an old route payload alive.
        std::weak_ptr<const RoomRouteRecord> record;
        /// Whether the pending cutoff can unblock a public reply.
        DispatchAdvance advance{DispatchAdvance::None};
        /// Qualified worker order for Data demand; unused by Control.
        std::size_t workerIndex{0};

        bool isData() const noexcept
        {
            return kind == WorkKind::Activate ||
                   kind == WorkKind::Execute;
        }
    };
    /** @brief Summarizes only applied receipts over one time
     * interval. */
    struct ReceiptMemo
    {
        /// Sorted lifetime identity for linear reuse by the next work
        /// view.
        RoomIdentity room;
        /// Control-block identity prevents ABA without retaining old
        /// payloads.
        std::weak_ptr<const RoomRouteRecord> record;
        /// Clock rollback before this point requires a fresh scan.
        std::int64_t evaluatedAt{0};
        /// Existing expired receipts still require Control pruning.
        bool expired{false};
        /// Strictly future applied expiry; INT64_MAX remains a valid
        /// value.
        std::optional<std::int64_t> nextFuture;
    };
    /** @brief Bounds derived candidates by snapshot, qualification
     * and time. */
    struct WorkView
    {
        /// Coherent Authority snapshot used to classify the work.
        std::uint64_t revision{0};
        /// Exact source control block, without retaining its payload.
        std::weak_ptr<const Authority::Snapshot> source;
        /// Discovery and health facts determining owner
        /// qualification.
        QualifiedWorkers qualified;
        /// Lower time bound; clock rollback requires
        /// reclassification.
        Clock::time_point builtAt;
        /// Only manual reservations can suppress Room work.
        std::vector<RoomIdentity> manualPending;
        /// Earliest strictly future applied receipt expiry, if any.
        std::optional<std::int64_t> nextReceipt;
        /// Sorted semantic candidates; admission and retry remain
        /// live.
        std::vector<WorkItem> items;
        /// Sorted weak summaries contain no prior directory or
        /// snapshot owner.
        std::vector<ReceiptMemo> receipts;
        /// Exact Worker method demand; never cached physical
        /// capacity.
        std::array<std::uint8_t, detail::CapacityPlan::maxWorkers>
            dataMethods{};
        /// Control candidates remain runnable when all Data RPCs are
        /// full.
        bool hasControlWork{false};
        /// An existing Data candidate can unblock projection or
        /// Ready.
        bool hasPriorityWork{false};
    };
    static_assert(
        sizeof(WorkView) <= 384,
        "The fixed semantic WorkView header must remain bounded"
    );
    /** @brief Pre-registers one bounded RPC result for owner
     * delivery. */
    struct RpcDelivery
    {
        /// 0 pending, 1 producer publishing, 2 fully initialized.
        std::atomic<unsigned> state{0};
        /// Only an explicit credits-first payload bundle is captured.
        std::function<void()> consume;
    };
    /** @brief Hands off the original byte charge after every wire
     * capture and native operation for this Data job retires. */
    struct DataWireReservation
    {
        const std::shared_ptr<detail::CapacityCredits::Loan> loan;
        /// Zero preserves the original reservation.
        std::atomic<std::size_t> retainedBytes{0};
        explicit DataWireReservation(
            std::shared_ptr<detail::CapacityCredits::Loan> bytes
        ) noexcept
            : loan(std::move(bytes))
        {
        }
        ~DataWireReservation()
        {
            loan->reduceTo(
                retainedBytes.load(std::memory_order_acquire)
            );
        }
    };
    struct DataReservation
    {
        std::shared_ptr<detail::CapacityCredits::Loan> bytes;
        std::shared_ptr<DataWireReservation> wire;
    };
    struct Action
    {
        /// A conservative Apply charge remains through publication
        /// and the action callback.
        std::shared_ptr<detail::CapacityCredits::Loan> dataLoan;
        RoomIdentity room;
        bool isolated{false};
        /// A validated fresh Worker image is waiting for its first
        /// canonical room publication and assignment release.
        bool finalizesCreate{false};
        /// Only ordinary Apply and receipt Prune may overlap another
        /// batch.
        bool parallelSafe{false};
        std::size_t cost{1};
        Clock::time_point deadline;
        std::function<bool(Work&)> mutate;
        Authority::RoomBudget roomBudget;
        std::function<
            bool(const Authority::Snapshot&, std::vector<RoomDirectoryCommand>&)>
            build;

        std::function<void(bool, Status)> complete;
    };
    /** @brief Retains one ordered submission until owner callbacks
     * return. */
    struct Submission
    {
        /// Prepared Action captures retain their original physical
        /// job tokens.
        std::vector<std::shared_ptr<Action>> actions;
        /// Authority writes these flags before publishing the result
        /// state.
        std::vector<bool> accepted;
        /// Reservations cover room lifetimes across every submitted
        /// slot.
        std::set<RoomIdentity> rooms;
        /// False only when every producer explicitly permits parallel
        /// submission.
        bool exclusive{true};
        /// Every action attempts to publish a Worker-validated
        /// Create.
        bool publishesCreates{false};
        /// 0 pending, 1 publishing scalar result, 2 ready for owner
        /// delivery.
        std::atomic<unsigned> resultState{0};
        /// Published with release/acquire; never changed by the
        /// owner.
        bool committed{false};
        /// Definitive Authority admission or completion status.
        Status status{arena::rpc::INTERNAL};

        /** @brief Publishes one scalar result without touching owner
         * containers.
         * @param[in] ok Whether the Authority committed the
         * candidate.
         * @param[in] value Exact mapped completion or admission
         * status.
         */
        void receive(bool ok, Status value) noexcept
        {
            unsigned pending = 0;
            if (!resultState.compare_exchange_strong(
                    pending,
                    1,
                    std::memory_order_relaxed
                ))
                return;
            committed = ok;
            status = value;
            resultState.store(2, std::memory_order_release);
        }
    };
    struct Admin
    {
        RoomIdentity room;
        std::uint64_t epoch{0}, migration{0};
        std::string target;
        Clock::time_point deadline;
        MigrationCompletion completion;
        std::atomic<bool> cancelled{false};
        bool finished{false};
    };
    State(
        boost::asio::any_io_executor executor,
        std::shared_ptr<Authority> owner,
        Config value
    )
        : authority(std::move(owner))
        , config(capacityConfig(
              std::move(value),
              authority ? authority->roomBudgetLimits().commands
                        : throw std::invalid_argument(
                              "missing Room Authority"
                          )
          ))
        , submissionLimit(
              config.client.workerProfiles.empty()
                  ? 2
                  : detail::CapacityPlan::submissionWindow(
                        config.maxInflight
                    )
          )
        , strand(boost::asio::make_strand(executor))
        , timer(strand)
        , dataCredits(std::make_shared<detail::CapacityCredits>(
              config.maxDataBytes
          ))
        , rpcTails(std::make_shared<detail::CapacityCredits>(
              rpcTailLimit(config)
          ))
        , client(executor, config.client)
        , controlClient(executor, config.client)
        , hintClient(executor, config.client)
    {
        if (!executor || !config.now || !config.wallNow ||
            !config.maxInflight ||
            config.maxInflight > detail::CapacityPlan::maxInflight ||
            !config.maxBatch ||
            config.maxBatch > detail::CapacityPlan::maxBatch ||
            config.poll < std::chrono::milliseconds(1) ||
            config.poll > std::chrono::milliseconds(100) ||
            config.probe < std::chrono::milliseconds(10) ||
            config.probe > std::chrono::milliseconds(1000))
            throw std::invalid_argument(
                "invalid Room coordinator configuration"
            );
    }
    ~State()
    {
        std::fprintf(stderr, "[PROBE-transport] checks=%llu starts=%llu\n", transportChecks, dataStarts);
        std::fprintf(stderr, "[PROBE-schedule] plans=%llu visited=%llu saturated=%llu eligible=%llu no_transport=%llu busy=%llu pending=%llu restarts=%llu\n",
            hotPlans, hotVisits, hotSaturated, hotEligibility, hotNoTransport, hotBusy, hotPending, hotRestarts);
        if (!config.client.token.empty())
            OPENSSL_cleanse(
                config.client.token.data(),
                config.client.token.size()
            );
    }
    std::vector<std::string> configured() const
    {
        std::vector<std::string> result;
        if (config.client.runtime)
        {
            for (const auto& node :
                 config.client.runtime->snapshot()->nodes())
                if (node.service == "room")
                    result.push_back(node.id);
        }
        else
            for (const auto& node : config.client.nodes)
                result.push_back(node.id);
        std::sort(result.begin(), result.end());
        result.erase(
            std::unique(result.begin(), result.end()),
            result.end()
        );
        return result;
    }
    std::uint64_t runtimeVersion() const noexcept
    {
        return config.client.runtime
                   ? config.client.runtime->snapshot()->version()
                   : 1;
    }
    std::optional<std::string> worker(std::string_view node) const
    {
        const auto found = health.find(std::string(node));
        if (found == health.end() || !found->second.ready ||
            found->second.version != runtimeVersion())
            return {};
        const auto allowed = client.nodes();
        if (std::find(allowed.begin(), allowed.end(), node) ==
            allowed.end())
            return {};
        return found->second.worker;
    }
    std::optional<std::string> initialOwner(RoomIdentity id) const
    {
        const auto nodes = client.nodes();
        std::optional<std::string> selected;
        std::uint64_t highest = 0;
        for (const auto& node : nodes)
            if (const auto live = worker(node))
            {
                const auto candidate = score(id, node);
                if (!selected || candidate > highest)
                {
                    selected = live;
                    highest = candidate;
                }
            }
        return selected;
    }
    /** @brief Captures ready discovery and current probe
     * qualification once. Configuration order remains the rendezvous
     * tie-break order.
     */
    QualifiedWorkers qualifiedWorkers() const
    {
        QualifiedWorkers result;
        const auto runtime = config.client.runtime
                                 ? config.client.runtime->snapshot()
                                 : nullptr;
        result.version = runtime ? runtime->version() : 1;
        const auto append = [&](const std::string& node)
        {
            const auto observed = health.find(node);
            const bool unknown = observed == health.end() ||
                                 observed->second.version !=
                                     result.version;
            QualifiedNode item{node, std::nullopt, unknown};
            if (!unknown && observed->second.ready)
                item.worker = observed->second.worker;
            result.nodes.push_back(std::move(item));
        };
        if (runtime)
        {
            for (const auto& node : runtime->nodes())
                if (node.service == "room" && node.ready)
                    append(node.id);
        }
        else
            for (const auto& node : config.client.nodes)
                append(node.id);
        return result;
    }
    /** @brief Bounds a derived plan by its exact source, discovery
     * and time.
     * @param[in] view Derived semantic work.
     * @param[in] snapshot Strong source already held by this pass.
     * @param[in] now Current domain time.
     */
    bool currentWorkView(
        const WorkView& view,
        const std::shared_ptr<const Authority::Snapshot>& snapshot,
        Clock::time_point now
    ) const
    {
        return snapshot && workView.get() == &view &&
               reclassifyGrants.empty() &&
               view.revision == snapshot->revision &&
               !view.source.owner_before(snapshot) &&
               !snapshot.owner_before(view.source) &&
               view.qualified.version == runtimeVersion() &&
               now >= view.builtAt &&
               (!view.nextReceipt || nanos(now) < *view.nextReceipt);
    }
    /** @brief Reuses semantic work only; physical quotas/retries stay
     * live. */
    std::shared_ptr<const WorkView> schedulingWork(
        const std::shared_ptr<const Authority::Snapshot>& snapshot
    )
    {
        const auto now = config.now();
        auto qualified = qualifiedWorkers();
        if (qualified.version != runtimeVersion())
        {
            requestPass();
            return {};
        }
        if (workView && workView->revision == snapshot->revision &&
            workView->qualified == qualified &&
            currentWorkView(*workView, snapshot, now))
            return workView;
        const auto previous = workView;
        auto next = std::make_shared<WorkView>();
        next->revision = snapshot->revision;
        next->source = snapshot;
        next->qualified = std::move(qualified);
        next->builtAt = now;
        for (const auto& pending : snapshot->meta.pending_rooms())
            if (!pending.match_id())
                next->manualPending.push_back(
                    {pending.room_id(), pending.incarnation()}
                );
        std::sort(
            next->manualPending.begin(),
            next->manualPending.end()
        );
        if (snapshot->roomImages.size() > next->items.max_size() / 2)
            throw std::length_error("room work item bound exhausted");
        next->items.reserve(2 * snapshot->roomImages.size());
        next->receipts.reserve(snapshot->roomImages.size());
        std::size_t previousReceipt = 0;
        const auto nowNanos = nanos(now);
        const auto classify = [&](RoomIdentity id)
        {
            const auto record = snapshot->directory->weakRecord(id);
            const auto route = record.lock();
            if (!route ||
                route->lifecycle == RoomRouteLifecycle::Retired ||
                std::binary_search(
                    next->manualPending.begin(),
                    next->manualPending.end(),
                    id
                ))
                return;
            if (route->handoff && !terminal(route->handoff->phase))
            {
                next->items.push_back(
                    {id, WorkKind::Progress, {}, record}
                );
                return;
            }
            const auto node = RoomClient::nodeOf(route->owner);
            const auto* observed = node ? next->qualified.find(*node)
                                        : nullptr;
            if (!observed || !observed->worker)
            {
                // Ready discovery with no current probe is unknown,
                // not dead.
                if (observed && observed->unknown)
                    return;
                std::optional<std::string> target;
                std::uint64_t best = 0;
                for (const auto& candidate : next->qualified.nodes)
                    if (candidate.worker &&
                        *candidate.worker != route->owner)
                    {
                        const auto weight = score(id, candidate.node);
                        if (!target || weight > best)
                        {
                            target = candidate.worker;
                            best = weight;
                        }
                    }
                if (target)
                {
                    next->items.push_back(
                        {id,
                         WorkKind::Recover,
                         std::move(*target),
                         record}
                    );
                }
                return;
            }
            if (*observed->worker != route->owner)
            {
                next->items.push_back(
                    {id, WorkKind::Recover, *observed->worker, record}
                );
                return;
            }
            ReceiptMemo memo{id, record, nowNanos, false, {}};
            const ReceiptMemo* cached = nullptr;
            if (previous)
            {
                while (previousReceipt < previous->receipts.size() &&
                       previous->receipts[previousReceipt].room < id)
                    ++previousReceipt;
                if (previousReceipt < previous->receipts.size() &&
                    previous->receipts[previousReceipt].room == id)
                    cached = &previous->receipts[previousReceipt];
            }
            const bool reusable = cached &&
                                  !cached->record.owner_before(record
                                  ) &&
                                  !record.owner_before(cached->record
                                  ) &&
                                  nowNanos >= cached->evaluatedAt &&
                                  (!cached->nextFuture ||
                                   nowNanos < *cached->nextFuture);
            if (reusable)
                memo = *cached;
            else
                for (const auto& [key, receipt] : route->receipts)
                {
                    (void)key;
                    if (!receipt.applied)
                        continue;
                    if (receipt.expiresAt <= nowNanos)
                        memo.expired = true;
                    else if (!memo.nextFuture || receipt.expiresAt < *memo.nextFuture)
                        memo.nextFuture = receipt.expiresAt;
                }
            const bool expired = memo.expired;
            next->receipts.push_back(std::move(memo));
            if (expired)
            {
                next->items.push_back(
                    {id, WorkKind::Prune, {}, record}
                );
            }
            // Pruning and Data own independent loans. A busy or
            // cooling Control job must not hide this room's pending
            // cutoff.
            if (std::any_of(
                    route->inbox.begin(),
                    route->inbox.end(),
                    [](const auto& input) {
                        return input.operation.kind ==
                               RoomIngressKind::Tick;
                    }
                ))
            {
                const auto grant = installed.find(id);
                const bool active = grant != installed.end() &&
                                    grant->second.owner ==
                                        route->owner &&
                                    grant->second.epoch ==
                                        route->ownerEpoch;
                // Keep due same-room Control work in its normal
                // order. A first roster still needs the original
                // activation and Execute. A later Ready may wait
                // behind its cutoff.
                auto advance = DispatchAdvance::None;
                if (!expired)
                {
                    if (!route->image.logicalTick &&
                        route->lifecycle ==
                            RoomRouteLifecycle::Active)
                        advance = DispatchAdvance::FirstRoster;
                    else if (active && std::any_of(
                        route->inbox.begin(), route->inbox.end(),
                        [](const auto& input)
                        { return input.operation.kind == RoomIngressKind::Ready; }
                    ))
                        advance = DispatchAdvance::Ready;
                }
                if (id.room == probeRoom) ++hotPlans;
                next->items.push_back(
                    {id,
                     active ? WorkKind::Execute : WorkKind::Activate,
                     {},
                     record,
                     advance,
                     static_cast<std::size_t>(
                         observed - next->qualified.nodes.data()
                     )}
                );
            }
        };
        std::optional<std::span<const RoomIdentity>> changed;
        if (previous && previous->qualified == next->qualified &&
            previous->manualPending == next->manualPending &&
            now >= previous->builtAt)
        {
            if (!previous->source.owner_before(snapshot) &&
                !snapshot.owner_before(previous->source))
                changed = std::span<const RoomIdentity>{};
            else
                changed = snapshot->roomChangesSince(previous->source
                );
        }

        if (changed)
        {
            std::vector<RoomIdentity> reclassify(
                changed->begin(),
                changed->end()
            );
            reclassify.insert(
                reclassify.end(),
                reclassifyGrants.begin(),
                reclassifyGrants.end()
            );
            if (previous->nextReceipt &&
                *previous->nextReceipt <= nowNanos)
                for (const auto& receipt : previous->receipts)
                    if (receipt.nextFuture &&
                        *receipt.nextFuture <= nowNanos)
                        reclassify.push_back(receipt.room);
            std::sort(reclassify.begin(), reclassify.end());
            reclassify.erase(
                std::unique(reclassify.begin(), reclassify.end()),
                reclassify.end()
            );

            // Both old vectors and the refreshed identities are
            // sorted. Copy untouched ranges without consulting their
            // route or worker.
            auto item = previous->items.begin();
            auto receipt = previous->receipts.begin();
            const auto copyUntil = [](auto& destination,
                                      auto& cursor,
                                      auto end,
                                      RoomIdentity room)
            {
                const auto first = std::lower_bound(
                    cursor,
                    end,
                    room,
                    [](const auto& entry, RoomIdentity id)
                    { return entry.room < id; }
                );
                destination.insert(destination.end(), cursor, first);
                cursor = first;
                while (cursor != end && cursor->room == room)
                    ++cursor;
            };
            for (const auto room : reclassify)
            {
                copyUntil(
                    next->items,
                    item,
                    previous->items.end(),
                    room
                );
                copyUntil(
                    next->receipts,
                    receipt,
                    previous->receipts.end(),
                    room
                );
                if (snapshot->roomImages.contains(room))
                    classify(room);
            }
            next->items.insert(
                next->items.end(),
                item,
                previous->items.end()
            );
            next->receipts.insert(
                next->receipts.end(),
                receipt,
                previous->receipts.end()
            );
        }
        else
            for (const auto& [id, image] : snapshot->roomImages)
            {
                (void)image;
                classify(id);
            }

        for (const auto& receipt : next->receipts)
            if (receipt.nextFuture &&
                (!next->nextReceipt ||
                 *receipt.nextFuture < *next->nextReceipt))
                next->nextReceipt = receipt.nextFuture;
        for (const auto& item : next->items)
        {
            next->hasControlWork |= !item.isData();
            next->hasPriorityWork |= item.advance !=
                                     DispatchAdvance::None;
            if (item.isData() &&
                item.workerIndex < next->dataMethods.size())
                next->dataMethods[item.workerIndex] |=
                    item.kind == WorkKind::Execute ? 1 : 2;
        }
        // Publish only a complete plan. A pass retains its own
        // immutable view across the existing synchronous
        // post-allocation fallback.
        reclassifyGrants.clear();
        workView = std::move(next);
        return workView;
    }
    arena::internal_rpc::Context
    context(std::string_view traceId = {}) const
    {
        const auto deadline = Mono::now() + config.client.timeout;
        if (!traceId.empty())
            return {deadline, std::string(traceId), {"lobby"}};
        // A coordinator RPC starts from a published room work item.
        // Give that work a local root so both physical ends agree.
        if (config.client.diagnostics)
        {
            const auto trace = arena::logging::processTraceSource()
                                   .next();
            if (trace)
                return {
                    deadline,
                    std::string(trace->view()),
                    {"lobby"}};
        }
        return {deadline, "lobby-room-coordinator", {"lobby"}};
    }
    bool refreshRpc(Stats& target) const
    {
        const auto data = client.stats();
        const auto control = controlClient.stats();
        const auto hint = hintClient.stats();
        target.rpcInflight = data.inflight + control.inflight +
                             hint.inflight;
        target.rpcPhysicalCalls = data.physicalCalls +
                                  control.physicalCalls +
                                  hint.physicalCalls;
        target.rpcIdleConnections = data.idleConnections +
                                    control.idleConnections +
                                    hint.idleConnections;
        target.rpcPhysicalConnections = data.physicalConnections +
                                        control.physicalConnections +
                                        hint.physicalConnections;
        target.rpcPendingIdleHandlers = data.pendingIdleHandlers +
                                        control.pendingIdleHandlers +
                                        hint.pendingIdleHandlers;
        return data.stopped && control.stopped && hint.stopped;
    }
    void refresh()
    {
        auto snapshot = authority->snapshot();
        const auto version = runtimeVersion();
        std::size_t healthy = 0;
        for (const auto& [node, value] : health)
        {
            if (value.ready && worker(node))
                ++healthy;
        }
        std::lock_guard lock(mutex);
        const auto rpcStopped = refreshRpc(counts);
        counts.inflight = running.size() + transports;
        counts.walInflight = submissionCount;
        counts.dataBytes = dataCredits->used();
        counts.dataBytesPeak = dataCredits->peak();
        counts.dataByteRejected = dataCredits->rejected();
        counts.readyDispatchAdvances = readyDispatchAdvances;
        counts.firstRosterDispatchAdvances =
            firstRosterDispatchAdvances;
        counts.cacheHintPending = pendingHints.size();
        counts.cacheHintInflight = hintTransports;
        counts.healthyWorkers = healthy;
        countsVersion = version;
        counts.stopping = stopping.load();
        counts.ready = !counts.stopping && healthy && snapshot &&
                       snapshot->core.rooms.actors.empty() &&
                       authority->ready();
        counts.stopped = counts.stopping && stopEntered &&
                         !timerPending && !submissionCount &&
                         dataActions.empty() &&
                         controlActions.empty() &&
                         createActions.empty() && running.empty() &&
                         !transports && !counts.migrations &&
                         !wakePosted.load() && !dataCredits->used() &&
                         rpcDeliveries.empty() &&
                         !workerRpcPending() && !rpcTails->used() &&
                         rpcStopped;
        // A wake can be admitted between the earlier arm() and this
        // seal. Install a poll before unlocking, even if its post
        // subsequently fails.
        if (counts.stopping && !counts.stopped && !timerPending)
            arm(true);
    }
    void done(RoomIdentity id, bool success = false)
    {
        probeHot(id, "done", success, currentJob);
        auto key = running.release(currentJob, id);
        if (!key)
            return;
        dataLoans.erase(currentJob);
        if (!success)
        {
            try
            {
                retry.insert_or_assign(
                    std::move(*key),
                    Mono::now() + config.probe
                );
            }
            catch (const std::bad_alloc&)
            {
                // Retry bookkeeping cannot retain a completed
                // physical loan.
            }
            std::lock_guard lock(mutex);
            ++counts.rejected;
        }
    }
    using RpcClass = detail::WorkerRpcClass;
    using RpcPermit = detail::WorkerRpcCredits::Permit;
    struct RpcAdmission
    {
        /// All physical callback copies share this first-declared
        /// tail reservation.
        std::shared_ptr<detail::CapacityCredits::Loan> tail;
        /// Legacy callers and probes need no Worker method
        /// reservation.
        bool allowed{false};
        /// One joint/method reservation, never retained by a WAL
        /// Action.
        std::shared_ptr<RpcPermit> permit;
    };
    /** @brief Bounds callback tails, including health and legacy
     * RPCs.
     * @param[in] value Scheduling and native-client counts.
     */
    static std::size_t rpcTailLimit(const Config& value)
    {
        using Plan = detail::CapacityPlan;
        if (!value.maxInflight ||
            value.maxInflight > Plan::maxInflight ||
            !value.client.maxInflight ||
            value.client.maxInflight > Plan::maxInflight)
            throw std::invalid_argument(
                "invalid Coordinator callback capacity"
            );
        const auto jobs = Plan::multiply(value.maxInflight, 4);
        const auto clients = Plan::multiply(
            value.client.maxInflight,
            2
        );
        const auto both = jobs && clients ? Plan::add(*jobs, *clients)
                                          : std::nullopt;
        const auto total = both ? Plan::add(*both, 16) : std::nullopt;
        if (!total)
            throw std::invalid_argument(
                "Coordinator callback capacity overflow"
            );
        return *total;
    }
    /** @brief Peeks at an existing instance without creating a ledger
     * or loan.
     * @param[in] owner Exact process instance.
     * @param[in] kind Actual Worker method selected for this Data
     * job.
     */
    bool rpcAvailable(const std::string& owner, RpcClass kind)
        const noexcept
    {
        if (kind == RpcClass::Probe ||
            config.client.workerProfiles.empty())
            return true;
        const auto found = workerRpcCredits.find(owner);
        return found == workerRpcCredits.end() ||
               found->second->canAcquire(kind);
    }
    /** @brief Peeks only at the native client used by Data work.
     * The final native admission remains authoritative. A stats-lock
     * exception follows pass()'s existing retry path.
     */
    bool dataClientAvailable() const
    {
        ++transportChecks;
        const auto observed = client.stats();
        return !observed.stopping &&
               observed.inflight < config.client.maxInflight &&
               (!config.client.cache.maxIdleConnections ||
                observed.physicalCalls < config.client.maxInflight);
    }
    /** @brief Defers Stage before encoding when its native client is
     * full. A stats failure must also release the already selected
     * Control job.
     */
    bool controlClientAvailable() const noexcept
    {
        try
        {
            const auto observed = controlClient.stats();
            return !observed.stopping &&
                   observed.inflight < config.client.maxInflight &&
                   (!config.client.cache.maxIdleConnections ||
                    observed.physicalCalls < config.client.maxInflight
                   );
        }
        catch (...)
        {
            return false;
        }
    }
    /** @brief Reads this pass's live capacity for the complete
     * semantic demand.
     * @param[in] view Exact source and installation-qualified method
     * choices.
     */
    bool dataRpcAvailable(const WorkView& view) const
    {
        if (!dataClientAvailable())
            return false;
        if (config.client.workerProfiles.empty() ||
            view.qualified.nodes.size() > view.dataMethods.size())
            return true;
        for (std::size_t index = 0;
             index < view.qualified.nodes.size();
             ++index)
        {
            const auto methods = view.dataMethods[index];
            const auto& worker = view.qualified.nodes[index].worker;
            if (worker &&
                (((methods & 1) &&
                  rpcAvailable(*worker, RpcClass::Execute)) ||
                 ((methods & 2) &&
                  rpcAvailable(*worker, RpcClass::Control))))
                return true;
        }
        return false;
    }
    /** @brief Reserves before copying a source or constructing an RPC
     * payload.
     * @param[in] owner Exact canonical worker instance; probes
     * instead use their node.
     * @param[in] kind Actual Worker method, independent of
     * Coordinator job lane.
     */
    RpcAdmission reserveRpc(const std::string& owner, RpcClass kind)
    {
        try
        {
            if (kind == RpcClass::Probe ||
                config.client.workerProfiles.empty())
            {
                auto tail = rpcTails->acquire(1);
                if (!tail)
                    return {};
                return {std::move(tail), true, {}};
            }
            auto found = workerRpcCredits.find(owner);
            if (found == workerRpcCredits.end())
            {
                const auto node = RoomClient::nodeOf(owner);
                if (!node)
                    return {};
                const auto profile = std::find_if(
                    config.client.workerProfiles.begin(),
                    config.client.workerProfiles.end(),
                    [&](const auto& value)
                    { return value.nodeId == *node; }
                );
                if (profile == config.client.workerProfiles.end())
                    return {};
                pruneWorkerRpcBudgets();
                auto ledger = std::make_shared<
                    detail::WorkerRpcCredits>(profile->maxInflight);
                found = workerRpcCredits
                            .emplace(owner, std::move(ledger))
                            .first;
            }
            auto permit = found->second->acquire(kind);
            if (!permit)
                return {};
            auto tail = rpcTails->acquire(1);
            if (!tail)
                return {};
            return {std::move(tail), true, std::move(permit)};
        }
        catch (...)
        {
            // Preparation owns no RPC or deferred callable. The
            // normal poll retries.
            return {};
        }
    }
    /** @brief Releases only the exact job; durable work remains
     * eligible without backoff.
     * @param[in] id Exact room lifetime belonging to the current
     * token.
     */
    void deferRpc(RoomIdentity id)
    {
        probeHot(id, "deferred", currentJob);
        if (running.release(currentJob, id))
            dataLoans.erase(currentJob);
    }
    /** @brief Includes Control-only callback tails after mailbox
     * delivery ended. */
    bool workerRpcPending() const noexcept
    {
        return std::any_of(
            workerRpcCredits.begin(),
            workerRpcCredits.end(),
            [](const auto& entry)
            { return entry.second->jointUsed() != 0; }
        );
    }
    /** @brief Collects idle retired instances without touching
     * physical loans. */
    void pruneWorkerRpcBudgets()
    {
        for (auto it = workerRpcCredits.begin();
             it != workerRpcCredits.end();)
        {
            const bool current = std::any_of(
                health.begin(),
                health.end(),
                [&](const auto& value)
                { return value.second.worker == it->first; }
            );
            if (!it->second->jointUsed() &&
                (!current || stopping.load()))
                it = workerRpcCredits.erase(it);
            else
                ++it;
        }
    }
    RoomClient& jobClient()
    {
        const auto* found = running.find(currentJob);
        return found && found->lane == Lane::Data ? client
                                                  : controlClient;
    }
    /** @brief Keeps credits until the owned RPC payload is destroyed.
     */
    template <class Reply, class Start, class Completion>
    void
    rpc(RoomIdentity id,
        RpcAdmission admission,
        Start start,
        Completion completion)
    {
        const auto token = currentJob;
        const auto foundLoan = dataLoans.find(token);
        const auto wire = foundLoan == dataLoans.end()
                              ? std::shared_ptr<DataWireReservation>{}
                              : foundLoan->second.wire;
        /** @brief Reverse member destruction releases credits last.
         */
        struct Capture
        {
            /// These declarations precede every charged owning
            /// payload.
            /// Released after payload, owner, Worker permit and Data
            /// reservation.
            const std::shared_ptr<detail::CapacityCredits::Loan>
                tailLoan;
            const std::shared_ptr<DataWireReservation> dataWire;
            /// Its joint loan is released after its method loan.
            const std::shared_ptr<RpcPermit> rpcPermit;
            const std::shared_ptr<State> owner;
            const RoomIdentity room;
            const Token token;
            /// Handler and result die before either credit can be
            /// returned.
            Completion handler;
            std::optional<RoomClient::Result<Reply>> result;
            /** @brief Builds one explicit credit-last callback owner.
             * @param[in] tail Lifetime reservation for every actual
             * RPC class.
             * @param[in] bytes Data charge through this capture's
             * physical wire lifetime.
             * @param[in] transport Independent Worker RPC slot.
             * @param[in] state Original Coordinator owner.
             * @param[in] id Exact room lifetime.
             * @param[in] job Original nonreused job token.
             * @param[in] fn Owning continuation, destroyed before
             * credits.
             */
            Capture(
                std::shared_ptr<detail::CapacityCredits::Loan> tail,
                std::shared_ptr<DataWireReservation> bytes,
                std::shared_ptr<RpcPermit> transport,
                std::shared_ptr<State> state,
                RoomIdentity id,
                Token job,
                Completion fn
            )
                : tailLoan(std::move(tail))
                , dataWire(std::move(bytes))
                , rpcPermit(std::move(transport))
                , owner(std::move(state))
                , room(id)
                , token(job)
                , handler(std::move(fn))
            {
            }
        };
        static_assert(
            2 * sizeof(Capture) + sizeof(Action) +
                    2 * sizeof(RpcDelivery) +
                    sizeof(DataReservation) +
                    sizeof(DataWireReservation) <=
                4096,
            "Data fixed capture reservation must be increased"
        );
        auto capture = std::make_shared<Capture>(
            std::move(admission.tail),
            wire,
            std::move(admission.permit),
            shared_from_this(),
            id,
            token,
            std::move(completion)
        );
        if (nextRpcDelivery == UINT64_MAX)
        {
            JobScope scope(*this, token);
            try
            {
                capture->handler(RoomClient::Result<Reply>(
                    std::unexpected(arena::rpc::INTERNAL)
                ));
            }
            catch (...)
            {
                done(id);
            }
            return;
        }
        auto delivery = std::make_shared<RpcDelivery>();
        delivery->consume = [capture]() noexcept
        {
            auto self = capture->owner;
            JobScope scope(*self, capture->token);
            --self->transports;
            try
            {
                capture->handler(std::move(*capture->result));
            }
            catch (...)
            {
                try
                {
                    self->done(capture->room);
                }
                catch (...)
                {
                }
            }
            self->requestPass();
        };
        const auto serial = ++nextRpcDelivery;
        rpcDeliveries.emplace(serial, delivery);
        ++transports;
        auto received =
            [capture, delivery](RoomClient::Result<Reply> result
            ) mutable noexcept
        {
            unsigned expected = 0;
            if (!delivery->state.compare_exchange_strong(
                    expected,
                    1,
                    std::memory_order_acq_rel
                ))
                return;
            try
            {
                capture->result.emplace(std::move(result));
            }
            catch (...)
            {
                static_assert(std::is_nothrow_constructible_v<
                              RoomClient::Result<Reply>,
                              std::unexpected<Status>>);
                capture->result.emplace(
                    std::unexpected(arena::rpc::INTERNAL)
                );
            }
            delivery->state.store(2, std::memory_order_release);
            // Failed posting leaves a complete registered result for
            // the poll.
            capture->owner->requestPass();
        };
        RoomClient::Admission admitted = std::unexpected(
            arena::rpc::INTERNAL
        );
        try
        {
            admitted = start(received);
        }
        catch (...)
        {
            admitted = std::unexpected(arena::rpc::INTERNAL);
        }
        if (!admitted)
        {
            // Synthetic and real results use the same
            // claim-before-write gate.
            received(RoomClient::Result<Reply>(
                std::unexpected(admitted.error())
            ));
            consumeRpcDelivery(serial);
        }
    }
    /** @brief Runs a published result on owner exactly once.
     * @param[in] serial Nonreused private RPC completion identity.
     */
    void consumeRpcDelivery(std::uint64_t serial) noexcept
    {
        const auto found = rpcDeliveries.find(serial);
        if (found == rpcDeliveries.end() ||
            found->second->state.load(std::memory_order_acquire) != 2)
            return;
        const auto delivery = found->second;
        rpcDeliveries.erase(found);
        try
        {
            delivery->consume();
        }
        catch (...)
        {
        }
        // The local delivery keeps its bundle alive through the
        // callback.
    }
    /** @brief Skips unrelated pending RPCs while delivering ready
     * results. */
    void drainRpcDeliveries() noexcept
    {
        for (auto it = rpcDeliveries.begin();
             it != rpcDeliveries.end();)
        {
            const auto current = it++;
            if (current->second->state.load(std::memory_order_acquire
                ) == 2)
                consumeRpcDelivery(current->first);
        }
    }
    /** @brief Publishes only queued Actions, before completion can
     * reenter. */
    void refreshQueuedActions()
    {
        std::lock_guard lock(mutex);
        counts.queuedDataActions = dataActions.size();
        counts.queuedControlActions = controlActions.size() +
                                      createActions.size();
    }
    void enqueue(std::shared_ptr<Action> action)
    {
        if (const auto loan = dataLoans.find(currentJob);
            loan != dataLoans.end())
            action->dataLoan = loan->second.bytes;
        auto completion = std::move(action->complete);
        action->complete = [self = shared_from_this(),
                            token = currentJob,
                            completion = std::move(completion
                            )](bool ok, Status status)
        {
            JobScope scope(*self, token);
            completion(ok, status);
        };

        if (stopping.load())
        {
            action->complete(false, arena::rpc::UNAVAILABLE);
            return;
        }
        // The restored token owns its original lane, including an old
        // worker generation. Unindexed migration callers use Control.
        const auto* job = running.find(currentJob);
        const bool data = job && job->lane == Lane::Data;
        auto& actions = data                      ? dataActions
                        : action->finalizesCreate ? createActions
                                                  : controlActions;
        const auto pending = data ? dataActions.size()
                                  : controlActions.size() +
                                        createActions.size();
        const auto limit = data ? 2 * config.maxInflight
                                : config.maxInflight;
        if (pending >= limit)
        {
            action->complete(false, arena::rpc::OVERLOADED);
            return;
        }
        actions.push_back(std::move(action));
        refreshQueuedActions();
    }
    /** @brief Charges the owned source record and, when present,
     * the retained Apply. The Apply budget includes a bounded
     * builder copy while the action still owns its source. */
    static std::optional<std::size_t> retainedDataCharge(
        const RoomRouteRecord& route, const RoomApply* apply = nullptr
    ) noexcept
    {
        using Plan = detail::CapacityPlan;
        auto total = Plan::add(sizeof(RoomRouteRecord), 4096);
        const auto add = [&](std::size_t amount)
        { total = total ? Plan::add(*total, amount) : std::nullopt; };
        const auto text = [&](const std::string& value)
        {
            const auto capacity = Plan::add(value.capacity(), 1);
            if (!capacity)
                total.reset();
            else
                add(*capacity);
        };
        text(route.owner);
        text(route.image.checkpoint);
        const auto inbox = Plan::multiply(
            route.inbox.capacity(),
            sizeof(RoomOrderedInput)
        );
        if (!inbox)
            return {};
        add(*inbox);
        for (const auto& input : route.inbox)
        {
            text(input.operation.id);
            text(input.operation.payload);
        }
        const auto receipts = Plan::multiply(
            route.receipts.capacity(),
            sizeof(decltype(route.receipts)::value_type)
        );
        if (!receipts)
            return {};
        add(*receipts);
        for (const auto& [key, receipt] : route.receipts)
        {
            text(key);
            text(receipt.response);
        }
        if (route.handoff)
        {
            text(route.handoff->source);
            text(route.handoff->target);
            text(route.handoff->frozenFingerprint);
        }
        if (apply)
        {
            const auto start = total;
            text(apply->owner);
            text(apply->image.checkpoint);
            const auto replies = Plan::multiply(
                apply->replies.capacity(),
                sizeof(RoomAppliedReply)
            );
            if (!replies)
                return {};
            add(*replies);
            for (const auto& reply : apply->replies)
                text(reply.response);
            if (apply->replay)
                text(apply->replay->bytes);
            if (!start || !total)
                return {};
            add(*total - *start);
        }
        return total;
    }

    /** @brief Reserves the original pre-copy charge, including
     * native frames and worst-case public replies. */
    static std::optional<std::size_t>
    dataCharge(const RoomRouteRecord& route) noexcept
    {
        using Plan = detail::CapacityPlan;
        auto total = retainedDataCharge(route);
        if (!total)
            return {};
        total = Plan::add(
            *total,
            4 * arena::internal_rpc::Client::maxFrame
        );
        const auto add = [&](std::size_t amount)
        { total = total ? Plan::add(*total, amount) : std::nullopt; };
        std::size_t replies = 0;
        for (const auto& input : route.inbox)
        {
            if (input.operation.kind == RoomIngressKind::Tick)
                break;
            ++replies;
        }
        // publicReply already rejects above 16KiB. Reserve capacity
        // growth and result-vector slots before any response is
        // built.
        const auto responses = Plan::multiply(replies, 2 * 16 * 1024);
        const auto replyCount = Plan::add(replies, 1);
        const auto
            replySlots = replyCount
                             ? Plan::multiply(
                                   *replyCount,
                                   2 * sizeof(
                                           decltype(RoomApply::replies
                                           )::value_type
                                       )
                               )
                             : std::nullopt;
        if (!responses || !replySlots)
            return {};
        add(*responses);
        add(*replySlots);
        return total;
    }
    static std::size_t
    applyBudget(const RoomRouteRecord& before, const RoomApply& apply)
    {
        std::size_t bytes = 128;
        const auto add = [&](std::size_t amount)
        {
            if (amount >
                std::numeric_limits<std::size_t>::max() - bytes)
                throw std::bad_alloc();
            bytes += amount;
        };
        // The producer knows these retained values. This deliberately
        // over-reserves encoded payload bytes; it is not
        // introspection of an arbitrary builder's external captures.
        add(before.owner.capacity());
        add(before.image.checkpoint.capacity());
        const auto inboxBytes = detail::CapacityPlan::multiply(
            before.inbox.capacity(),
            sizeof(RoomOrderedInput)
        );
        if (!inboxBytes)
            throw std::bad_alloc();
        add(*inboxBytes);
        for (const auto& input : before.inbox)
        {
            add(input.operation.id.capacity());
            add(input.operation.payload.capacity());
        }
        for (const auto& [key, receipt] : before.receipts)
        {
            add(sizeof(RoomReceipt));
            add(key.capacity());
            add(receipt.fingerprint.size());
            add(receipt.response.capacity());
        }
        add(apply.owner.capacity());
        add(apply.image.checkpoint.capacity());
        for (const auto& reply : apply.replies)
            add(reply.response.capacity());
        if (apply.replay)
            add(apply.replay->bytes.capacity());
        return bytes;
    }
    /** @brief Tests room reservations without allocating or borrowing
     * generations.
     * @param[in] room Exact room lifetime to protect across
     * submissions.
     */
    bool submittedRoom(RoomIdentity room) const
    {
        for (std::size_t index = 0; index < submissionCount; ++index)
            if (submissions
                    [(submissionHead + index) % submissionLimit]
                        ->rooms.contains(room))
                return true;
        return false;
    }
    /** @brief Delivers only the oldest ready submission on the
     * Coordinator owner. */
    void drainSubmissions() noexcept
    {
        while (submissionCount)
        {
            const auto batch = submissions[submissionHead];
            if (batch->resultState.load(std::memory_order_acquire) !=
                2)
                return;
            for (std::size_t index = 0; index < batch->actions.size();
                 ++index)
                try
                {
                    batch->actions[index]->complete(
                        batch->committed && batch->accepted[index],
                        batch->status
                    );
                }
                catch (...)
                {
                }
            // All callback bodies have returned. The next owner pass
            // may now reuse these room reservations.
            submissions[submissionHead].reset();
            submissionHead = (submissionHead + 1) % submissionLimit;
            --submissionCount;
        }
    }
    /** @brief Prepares bounded independent batches before removing
     * any FIFO item. */
    void flush()
    {
        auto* control = nextControlCreates ? &createActions
                                           : &controlActions;
        if (control->empty())
            control = nextControlCreates ? &controlActions
                                         : &createActions;
        if (submissionCount == submissionLimit ||
            (dataActions.empty() && control->empty()))
            return;
        auto* selected = nextActionLane == Lane::Data ? &dataActions
                                                      : control;
        if (selected->empty())
            selected = selected == &dataActions ? control
                                                : &dataActions;
        const auto safe = [](const auto& action)
        {
            return action->parallelSafe && action->build &&
                   !action->isolated;
        };
        const auto maySubmit = [&](const auto* queue)
        {
            if (!submissionCount)
                return true;
            const auto& oldest = *submissions[submissionHead];
            // A disjoint typed Apply can queue behind Create and
            // build on the later committed snapshot.
            return safe(queue->front()) &&
                   (!oldest.exclusive || (queue == &dataActions &&
                                          oldest.publishesCreates));
        };
        bool bypassedControl = false;
        if (!maySubmit(selected))
        {
            // Let one Data batch use the blocked turn. Holding this
            // allowance until Control submits lets its predecessors
            // drain even when Data arrives continuously.
            if (selected == &dataActions || !controlMayYield ||
                dataActions.empty() || !maySubmit(&dataActions))
                return;
            selected = &dataActions;
            bypassedControl = true;
        }
        const bool data = selected == &dataActions;
        auto& actions = *selected;
        auto first = actions.begin();
        const bool blockedHead = submittedRoom((*first)->room);
        if (blockedHead)
        {
            // Keep reserved rooms queued and stop at the first action
            // that needs exclusive access to Authority.
            do
            {
                ++first;
                if (first == actions.end() || !safe(*first))
                    return;
            } while (submittedRoom((*first)->room));
        }
        if (!blockedHead && data && mayAdvanceApply &&
            actions.size() > 1 && safe(*first))
        {
            // The first Apply projects membership for RoomStatus.
            // A committed Ready may also wait behind an already
            // dispatched cutoff. Both share one bounded advance.
            const auto snapshot = authority->snapshot();
            const auto awaitingProjection = [&](const auto& action)
            {
                const auto* route = snapshot && snapshot->directory
                                        ? snapshot->directory->find(
                                              action->room
                                          )
                                        : nullptr;
                return route &&
                       (!route->image.logicalTick ||
                        std::any_of(
                            route->inbox.begin(),
                            route->inbox.end(),
                            [](const auto& input) {
                                return input.operation.kind ==
                                       RoomIngressKind::Ready;
                            }
                        ));
            };
            if (!awaitingProjection(*first))
            {
                for (auto it = std::next(first); it != actions.end();
                     ++it)
                {
                    if (!safe(*it) || submittedRoom((*it)->room))
                        break;
                    if (awaitingProjection(*it))
                    {
                        first = it;
                        break;
                    }
                }
            }
        }
        const bool advances = !blockedHead &&
                              first != actions.begin();
        const auto recordTurn =
            [this, selected, data, advances, bypassedControl]
        {
            nextActionLane = data ? Lane::Control : Lane::Data;
            if (data)
            {
                mayAdvanceApply = !advances;
                if (bypassedControl)
                    controlMayYield = false;
            }
            else
            {
                nextControlCreates = selected == &controlActions;
                controlMayYield = true;
            }
        };
        auto batch = std::make_shared<Submission>();
        batch->actions.reserve(
            std::min(actions.size(), config.maxBatch)
        );
        std::size_t cost = 0;
        auto deadline = config.now() + std::chrono::seconds(1);
        const bool isolated = (*first)->isolated;
        const bool roomOnly = bool((*first)->build);
        const auto limits = authority->roomBudgetLimits();
        std::size_t roomCommands = 0, roomBytes = 0;
        bool parallel = true;
        auto next = advances ? actions.begin() : first;
        for (auto it = first; it != actions.end();)
        {
            const auto& action = *it;
            if (action->cost > config.maxBatch - cost ||
                batch->rooms.contains(action->room) ||
                submittedRoom(action->room) ||
                bool(action->build) != roomOnly ||
                (submissionCount && !safe(action)) ||
                (roomOnly && (action->roomBudget.commands >
                                  limits.commands - roomCommands ||
                              action->roomBudget.bytes >
                                  limits.bytes - roomBytes)) ||
                (!batch->actions.empty() &&
                 (isolated || action->isolated)))
                break;
            batch->rooms.insert(action->room);
            batch->actions.push_back(action);
            parallel = parallel && safe(action);
            cost += action->cost;
            if (roomOnly)
            {
                roomCommands += action->roomBudget.commands;
                roomBytes += action->roomBudget.bytes;
            }
            deadline = std::min(deadline, action->deadline);
            // Visit the promoted Apply once. Keep FIFO order for
            // the remaining portion of this batch.
            if (next == first)
                ++next;
            it = next;
            if (next != actions.end())
                ++next;
        }
        if (batch->actions.empty())
        {
            // Preserve the former single-submit rejection order as
            // well.
            if (submissionCount)
                return;
            // An Apply promotion only considers safe actions that
            // fit alone. This branch handles the unpromoted head.
            auto item = actions.front();
            actions.pop_front();
            recordTurn();
            refreshQueuedActions();
            item->complete(false, arena::rpc::OVERLOADED);
            return;
        }
        batch->exclusive = !parallel;
        batch->publishesCreates = selected == &createActions;
        batch->accepted.resize(batch->actions.size(), false);
        Authority::Completion completion =
            [self = shared_from_this(), batch](auto result)
        {
            // This may run on the Authority strand. Publish only
            // scalars; the armed owner poll also observes them if
            // posting a wake fails.
            batch->receive(
                bool(result),
                result ? arena::rpc::OK
                       : authorityStatus(result.error())
            );
            self->requestPass();
        };
        Authority::RoomBuilder builder;
        Authority::Mutation mutation;
        if (roomOnly)
            builder = [batch](
                          const Authority::Snapshot& snapshot,
                          auto,
                          auto
                      )
            {
                Authority::RoomDelta delta;
                std::fill(
                    batch->accepted.begin(),
                    batch->accepted.end(),
                    false
                );
                for (std::size_t index = 0;
                     index < batch->actions.size();
                     ++index)
                    batch->accepted[index] = batch->actions[index]
                                                 ->build(
                                                     snapshot,
                                                     delta.commands
                                                 );
                arena::protocol::Envelope reply;
                reply.set_msg_id(arena::protocol::MSG_PONG);
                reply.mutable_pong();
                delta.reply = std::move(reply);
                return delta;
            };
        else
            mutation = [batch](Work& work, Authority::Capture capture)
            {
                std::fill(
                    batch->accepted.begin(),
                    batch->accepted.end(),
                    false
                );
                for (std::size_t index = 0;
                     index < batch->actions.size();
                     ++index)
                    batch->accepted[index] = batch->actions[index]
                                                 ->mutate(work);
                arena::protocol::Envelope reply;
                reply.set_msg_id(arena::protocol::MSG_PONG);
                reply.mutable_pong();
                capture(std::move(reply));
            };
        // Timer and all captures/reservations are allocated before
        // FIFO removal. Its polling fallback remains live until all
        // submitted slots drain.
        arm();
        if (stopping.load())
            return;
        submissions
            [(submissionHead + submissionCount) %
             submissionLimit] = batch;
        ++submissionCount;
        // Retire the prepared range while preserving the order of
        // the reserved actions still waiting in the queue.
        if (blockedHead)
            std::rotate(
                actions.begin(),
                first,
                std::next(
                    first,
                    static_cast<std::ptrdiff_t>(batch->actions.size())
                )
            );
        else if (advances)
            std::rotate(actions.begin(), first, std::next(first));
        for (std::size_t index = 0; index < batch->actions.size();
             ++index)
            actions.pop_front();
        recordTurn();
        refreshQueuedActions();
        bool admissionFailed = false;
        try
        {
            auto submitted = roomOnly ? authority->submitRooms(
                                            {roomCommands, roomBytes},
                                            std::move(builder),
                                            deadline,
                                            std::move(completion)
                                        )
                                      : authority->submit(
                                            std::move(mutation),
                                            deadline,
                                            std::move(completion)
                                        );
            if (!submitted)
            {
                admissionFailed = true;
                batch->receive(
                    false,
                    authorityStatus(submitted.error())
                );
            }
        }
        catch (const std::bad_alloc&)
        {
            admissionFailed = true;
            batch->receive(false, arena::rpc::OVERLOADED);
        }
        catch (...)
        {
            admissionFailed = true;
            batch->receive(false, arena::rpc::INTERNAL);
        }
        if (admissionFailed)
            requestPass();
    }
    void change(
        RoomRouteRecord route,
        RoomDirectoryCommand command,
        std::function<void(bool, Status)> completed = {}
    )
    {
        const auto id = route.identity;
        auto action = std::make_shared<Action>();
        action->room = id;
        action->deadline = config.now() + std::chrono::seconds(1);
        if (std::holds_alternative<RoomPruneReceipts>(command))
        {
            action->parallelSafe = true;
            action->roomBudget = {1, 64};
            action->build =
                [route = std::move(route),
                 command = std::move(command
                 )](const Authority::Snapshot& snapshot,
                    std::vector<RoomDirectoryCommand>& changes)
            {
                // Prune evaluates current receipts at transaction
                // time; unrelated image progress must not invalidate
                // this intent.
                if (!samePrepareBase(
                        snapshot.directory->find(route.identity),
                        route
                    ))
                    return false;
                changes.push_back(command);
                return true;
            };
        }
        else
        {
            action->mutate =
                [route = std::move(route),
                 command = std::move(command)](Work& work)
            {
                if (!sameHandoff(
                        work.base->directory->find(route.identity),
                        route
                    ))
                    return false;
                work.roomChanges.push_back(command);
                return true;
            };
        }
        action->complete =
            [self = shared_from_this(),
             id,
             completed = std::move(completed)](bool ok, Status status)
        {
            self->done(id, ok);
            if (completed)
                completed(ok, status);
        };
        enqueue(std::move(action));
    }
    void probeNodes()
    {
        const auto version = runtimeVersion();
        const auto nodes = configured();
        std::erase_if(
            health,
            [&](const auto& entry)
            {
                return !entry.second.probing && std::find(
                                                    nodes.begin(),
                                                    nodes.end(),
                                                    entry.first
                                                ) == nodes.end();
            }
        );
        for (const auto& node : nodes)
        {
            auto& current = health[node];
            if (current.probing || Mono::now() < current.due ||
                controlClient.inflight() >= config.client.maxInflight)
                continue;
            auto admission = reserveRpc(node, RpcClass::Probe);
            if (!admission.allowed)
                continue;
            current.probing = true;
            current.due = Mono::now() + config.probe;
            rpc<pb::HealthReply>(
                {},
                std::move(admission),
                [&](auto cb) {
                    return jobClient()
                        .probe(node, context(), std::move(cb));
                },
                [self = shared_from_this(), node, version](auto result
                )
                {
                    const auto found = self->health.find(node);
                    if (found == self->health.end())
                        return;
                    auto& state = found->second;
                    state.probing = false;
                    state.ready = result && result->ready() &&
                                  version == self->runtimeVersion();
                    state.version = version;
                    if (state.ready)
                        state.worker = result->worker_id();
                }
            );
        }
    }
    void completeAdmin(
        const std::shared_ptr<Admin>& admin,
        std::expected<RoomHandoff, Status> result
    )
    {
        if (admin->finished)
            return;
        admin->finished = true;
        {
            std::lock_guard lock(mutex);
            --counts.migrations;
        }
        auto completion = std::move(admin->completion);
        try
        {
            completion(std::move(result));
        }
        catch (...)
        {
        }
    }
    void prepare(const std::shared_ptr<Admin>& admin)
    {
        if (stopping.load() || admin->cancelled.load())
        {
            completeAdmin(
                admin,
                std::unexpected(arena::rpc::CANCELLED)
            );
            return;
        }
        if (config.now() >= admin->deadline)
        {
            completeAdmin(
                admin,
                std::unexpected(arena::rpc::DEADLINE_EXCEEDED)
            );
            return;
        }
        const auto snapshot = authority->snapshot();
        const auto* route = snapshot && snapshot->directory
                                ? snapshot->directory->find(
                                      admin->room
                                  )
                                : nullptr;
        if (!route || route->lifecycle != RoomRouteLifecycle::Active)
        {
            completeAdmin(
                admin,
                std::unexpected(arena::rpc::NOT_FOUND)
            );
            return;
        }
        if (route->handoff && route->handoff->id == admin->migration)
        {
            const auto& h = *route->handoff;
            if (h.sourceEpoch != admin->epoch ||
                RoomClient::nodeOf(h.target) !=
                    std::optional(admin->target))
                completeAdmin(
                    admin,
                    std::unexpected(arena::rpc::CONFLICT)
                );
            else
                completeAdmin(admin, h);
            return;
        }
        const auto target = worker(admin->target);
        if (!target)
        {
            completeAdmin(
                admin,
                std::unexpected(arena::rpc::UNAVAILABLE)
            );
            return;
        }
        if (route->ownerEpoch != admin->epoch ||
            route->owner == *target ||
            route->migrationWatermark >= admin->migration ||
            (route->handoff && !terminal(route->handoff->phase)))
        {
            completeAdmin(
                admin,
                std::unexpected(arena::rpc::CONFLICT)
            );
            return;
        }
        const auto now = nanos(config.now());
        if (now < 0 || now > INT64_MAX - migrationBudget)
        {
            completeAdmin(
                admin,
                std::unexpected(arena::rpc::OVERLOADED)
            );
            return;
        }
        auto action = std::make_shared<Action>();
        action->room = admin->room;
        action->isolated = true;
        action->deadline = admin->deadline;
        const auto before = *route;
        const auto cutoff = now + migrationBudget;
        action->mutate =
            [admin, before, target = *target, cutoff](Work& work)
        {
            if (admin->cancelled.load() ||
                work.now >= admin->deadline)
                return false;
            const auto* current = work.base->directory->find(
                before.identity
            );
            // A duplicate queued behind the first durable Prepare
            // keeps its original target instance and deadline,
            // including after Commit.
            if (matchesStart(
                    current,
                    admin->migration,
                    admin->epoch,
                    admin->target
                ))
                return true;
            if (!samePrepareBase(current, before))
                return false;
            work.roomChanges.push_back(RoomPrepare{
                before.identity,
                admin->epoch,
                admin->migration,
                target,
                cutoff});
            return true;
        };
        action->complete =
            [self = shared_from_this(), admin](bool, Status status)
        {
            auto snapshot = self->authority->snapshot();
            auto* route = snapshot
                              ? snapshot->directory->find(admin->room)
                              : nullptr;
            if (matchesStart(
                    route,
                    admin->migration,
                    admin->epoch,
                    admin->target
                ))
                self->completeAdmin(admin, *route->handoff);
            else
                self->completeAdmin(
                    admin,
                    std::unexpected(
                        status == arena::rpc::OK
                            ? (admin->cancelled.load()
                                   ? arena::rpc::CANCELLED
                                   : arena::rpc::CONFLICT)
                            : status
                    )
                );
        };
        enqueue(std::move(action));
    } /** @brief Publishes only worker-validated state with its
         original reservation. */
    void createRoom(
        const arena::lobby_meta::PendingRoom& reservation,
        const std::string& owner
    )
    {
        const RoomIdentity id{
            reservation.room_id(),
            reservation.incarnation()};
        auto admission = reserveRpc(owner, RpcClass::Control);
        if (!admission.allowed)
        {
            deferRpc(id);
            return;
        }
        const auto snapshot = authority->snapshot();
        pb::CreateRequest request;
        request.set_version(1);
        request.set_worker_id(owner);
        request.set_room_id(id.room);
        request.set_incarnation(id.incarnation);
        auto policy = rw::packPolicy(config.policy);
        if (!policy)
        {
            done(id);
            return;
        }
        *request.mutable_policy() = std::move(*policy);
        request.set_created_wall_millis(reservation.created_unix_ms()
        );
        std::optional<ManagedRoom> cohort;
        if (reservation.match_id())
        {
            cohort = managed(snapshot->core.registry, id.room);
            if (!cohort || cohort->matchId != reservation.match_id())
            {
                done(id);
                return;
            }
            auto value = rw::packAllocation(allocation(*cohort));
            if (!value)
            {
                done(id);
                return;
            }
            *request.mutable_allocation() = std::move(*value);
        }
        rpc<pb::CreateReply>(
            id,
            std::move(admission),
            [&](auto cb)
            {
                const auto&
                    trace = reservation.first_join_trace_id().empty()
                                ? reservation.second_join_trace_id()
                                : reservation.first_join_trace_id();
                const auto& parent =
                    reservation.first_join_traceparent().empty()
                        ? reservation.second_join_traceparent()
                        : reservation.first_join_traceparent();
                auto rpcContext = context(trace);
                rpcContext
                    .traceParent = arena::tracing::parseTraceParent(
                    parent
                );
                return jobClient()
                    .create(request, rpcContext, std::move(cb));
            },
            [self = shared_from_this(),
             id,
             reservation,
             owner,
             cohort](auto result)
            {
                if (!result || self->stopping.load())
                {
                    self->done(id);
                    return;
                }
                // No worker cache is needed until Lobby durably owns
                // this image. Expired reservations therefore leave no
                // private Stage behind.
                auto action = std::make_shared<Action>();
                action->room = id;
                action->finalizesCreate = true;
                action->deadline = self->config.now() +
                                   std::chrono::seconds(1);
                action->mutate = [id,
                                  reservation,
                                  owner,
                                  cohort,
                                  image = result->image()](Work& work)
                {
                    const auto* current = pending(work.meta, id);
                    if (!current ||
                        current->SerializeAsString() !=
                            reservation.SerializeAsString() ||
                        current->deadline_nanos() <=
                            nanos(work.now) ||
                        work.base->directory->find(id))
                        return false;
                    if (cohort)
                    {
                        const auto actual = work.online->managedRoom(
                            arena::domain::RoomId{id.room}
                        );
                        if (!actual ||
                            actual->matchId != cohort->matchId ||
                            actual->roomId != cohort->roomId ||
                            actual->members != cohort->members)
                            return false;
                    }
                    work.roomChanges.push_back(RoomCreate{
                        id,
                        owner,
                        directoryImage(image, image.opaque()),
                        {arena::logging::readTraceId(
                             reservation.first_join_trace_id()
                         )
                             .value_or(arena::logging::TraceId{}),
                         arena::logging::readTraceId(
                             reservation.second_join_trace_id()
                         )
                             .value_or(arena::logging::TraceId{})},
                        {arena::tracing::parseTraceParent(
                             reservation.first_join_traceparent()
                         ),
                         arena::tracing::parseTraceParent(
                             reservation.second_join_traceparent()
                         )}});
                    if (reservation.match_id())
                    {
                        work.queue->release(
                            reservation.match_id(),
                            work.now,
                            arena::domain::RoomId{id.room}
                        );
                        removePending(work, id);
                    }
                    return true;
                };
                action->complete = [self, id](bool ok, Status)
                {
                    self->done(id, ok);
                    if (ok)
                    {
                        std::lock_guard lock(self->mutex);
                        ++self->counts.created;
                    }
                };
                self->enqueue(std::move(action));
            }
        );
    }
    /** @brief Validates an already durable legacy value on its worker
     * before adoption. */
    void stageInitial(
        RoomIdentity id,
        const std::string& owner,
        const pb::Image& image,
        RpcAdmission admission,
        std::function<void(bool)> complete
    )
    {
        if (stopping.load())
        {
            complete(false);
            return;
        }
        pb::StageRequest request;
        request.set_version(1);
        request.set_worker_id(owner);
        request.set_owner_epoch(1);
        request.set_transfer_id(initialTransfer(id));
        *request.mutable_image() = image;
        rpc<pb::StageReceipt>(
            id,
            std::move(admission),
            [&](auto cb) {
                return jobClient()
                    .stage(request, context(), std::move(cb));
            },
            [complete = std::move(complete)](auto result)
            { complete(bool(result)); }
        );
    }
    void adopt(const Image& image, const std::string& owner)
    {
        const RoomIdentity id{
            image.actor.roomId.value(),
            image.actor.incarnation};
        if (!controlClientAvailable())
        {
            deferRpc(id);
            return;
        }
        auto admission = reserveRpc(owner, RpcClass::Control);
        if (!admission.allowed)
        {
            deferRpc(id);
            return;
        }
        auto encoded = rw::packImage(image, 0);
        if (!encoded)
        {
            done(id);
            return;
        }
        const auto bytes = encoded->opaque();
        stageInitial(
            id,
            owner,
            *encoded,
            std::move(admission),
            [self = shared_from_this(),
             id,
             owner,
             encoded = *encoded,
             bytes](bool ok)
            {
                if (!ok)
                {
                    self->done(id);
                    return;
                }
                auto action = std::make_shared<Action>();
                action->room = id;
                action->deadline = self->config.now() +
                                   std::chrono::seconds(1);
                action->mutate =
                    [id, owner, encoded, bytes](Work& work)
                {
                    if (work.base->directory->find(id))
                        return false;
                    const auto values = splitLegacyRooms(
                        work.legacyRooms
                    );
                    if (!values)
                        return false;
                    const auto found = std::find_if(
                        values->images.begin(),
                        values->images.end(),
                        [&](const auto& value)
                        {
                            return value.actor.roomId.value() ==
                                       id.room &&
                                   value.actor.incarnation ==
                                       id.incarnation;
                        }
                    );
                    if (found == values->images.end())
                        return false;
                    const auto current = rw::encodeImage(*found);
                    if (!current || *current != bytes)
                        return false;
                    for (const auto& contribution :
                         work.legacyRooms.roomCounters)
                        if (contribution.roomId.value() == id.room)
                        {
                            const auto
                                count = contribution.counters
                                            .persistenceRejected;
                            if (count >
                                UINT64_MAX - work.legacyRooms
                                                 .unattributedCounters
                                                 .persistenceRejected)
                                return false;
                            work.legacyRooms.unattributedCounters
                                .persistenceRejected += count;
                        }
                    std::erase_if(
                        work.legacyRooms.actors,
                        [&](const auto& value)
                        { return value.roomId.value() == id.room; }
                    );
                    std::erase_if(
                        work.legacyRooms.matches,
                        [&](const auto& value) {
                            return value.allocation.roomId.value() ==
                                   id.room;
                        }
                    );
                    std::erase_if(
                        work.legacyRooms.roomCounters,
                        [&](const auto& value)
                        { return value.roomId.value() == id.room; }
                    );
                    work.roomChanges.push_back(RoomCreate{
                        id,
                        owner,
                        directoryImage(encoded, encoded.opaque())});
                    return true;
                };
                action->complete = [self, id](bool applied, Status)
                {
                    self->done(id, applied);
                    if (applied)
                    {
                        std::lock_guard lock(self->mutex);
                        ++self->counts.created;
                    }
                };
                self->enqueue(std::move(action));
            }
        );
    }
    void expire(arena::lobby_meta::PendingRoom reservation)
    {
        const RoomIdentity id{
            reservation.room_id(),
            reservation.incarnation()};
        auto action = std::make_shared<Action>();
        action->room = id;
        action->deadline = config.now() + std::chrono::seconds(1);
        action->mutate = [id, reservation](Work& work)
        {
            const auto* current = pending(work.meta, id);
            if (!current ||
                current->SerializeAsString() !=
                    reservation.SerializeAsString() ||
                current->deadline_nanos() > nanos(work.now))
                return false;
            if (reservation.match_id())
            {
                work.online->finishMatch(
                    arena::domain::RoomId{id.room},
                    reservation.match_id()
                );
                work.queue->release(reservation.match_id(), work.now);
            }
            else if (const auto* route = work.base->directory->find(id))
            {
                const auto registry = work.online->checkpoint();
                const bool bound = std::any_of(
                    registry.entries.begin(),
                    registry.entries.end(),
                    [&](const auto& entry)
                    {
                        return entry.snapshot.roomId &&
                               entry.snapshot.roomId->value() ==
                                   id.room;
                    }
                );
                if (!bound &&
                    route->lifecycle != RoomRouteLifecycle::Retired)
                    work.roomChanges.push_back(RoomRetire{
                        id,
                        route->owner,
                        route->ownerEpoch,
                        route->image.cursor,
                        roomImageFingerprint(id, route->image)});
            }
            removePending(work, id);
            return true;
        };
        action->complete =
            [self = shared_from_this(), id](bool ok, Status)
        { self->done(id, ok); };
        enqueue(std::move(action));
    } /** @brief Confirms one cache grant per worker instance and
         ownership epoch. */
    void
    run(std::shared_ptr<const RoomRouteRecord> record,
        std::uint64_t revision,
        RpcAdmission admission,
        bool active)
    {
        const auto& route = *record;
        const auto id = route.identity;
        probeHot(id, "run", active, route.image.cursor, route.admittedTick);
        if (active)
        {
            // Execute carries the current canonical base; advancing
            // an image does not grant ownership again. UUID/epoch
            // changes still activate.
            execute(std::move(record), std::move(admission));
            return;
        }
        const auto wire = dataLoans.at(currentJob).wire;
        pb::ActivateRequest request;
        request.set_version(1);
        request.set_worker_id(route.owner);
        request.set_owner_epoch(route.ownerEpoch);
        request.set_directory_revision(revision);
        *request.mutable_image() = wireImage(id, route.image);
        if (route.handoff &&
            route.handoff->phase == RoomMigrationPhase::Committed &&
            route.owner == route.handoff->target &&
            route.ownerEpoch == route.handoff->targetEpoch)
            request.set_transfer_id(
                migrationTransfer(id, route.handoff->id)
            );
        rpc<pb::CacheReceipt>(
            id,
            std::move(admission),
            [&](auto cb)
            {
                return jobClient().activate(
                    std::move(request),
                    context(),
                    std::move(cb),
                    wire
                );
            },
            [self = shared_from_this(),
             record = std::move(record)](auto result) mutable
            {
                const auto& route = *record;
                probeHot(route.identity, "activateReply", result ? 0 : result.error(), self->stopping.load());
                if (!result || self->stopping.load())
                {
                    self->done(route.identity);
                    return;
                }
                const auto snapshot = self->authority->snapshot();
                if (!snapshot ||
                    !sameBase(
                        snapshot->directory->find(route.identity),
                        route
                    ))
                {
                    self->done(route.identity, true);
                    return;
                }
                // Record the refresh before mutating the grant.
                // Other rooms keep their existing classifications.
                self->reclassifyGrants.push_back(route.identity);
                self->installed[route.identity] = {
                    route.owner,
                    route.ownerEpoch};
                auto next = self->reserveRpc(
                    route.owner,
                    RpcClass::Execute
                );
                if (!next.allowed)
                {
                    self->deferRpc(route.identity);
                    return;
                }
                self->execute(std::move(record), std::move(next));
            }
        );
    }
    void execute(
        std::shared_ptr<const RoomRouteRecord> record,
        RpcAdmission admission
    )
    {
        const auto& route = *record;
        const auto id = route.identity;
        if (stopping.load())
        {
            done(id);
            return;
        }
        const auto final = std::find_if(
            route.inbox.begin(),
            route.inbox.end(),
            [](const auto& value)
            { return value.operation.kind == RoomIngressKind::Tick; }
        );
        if (final == route.inbox.end())
        {
            done(id, true);
            return;
        }
        const auto wire = dataLoans.at(currentJob).wire;
        pb::ExecuteRequest request;
        request.set_version(1);
        request.set_worker_id(route.owner);
        request.set_owner_epoch(route.ownerEpoch);
        *request.mutable_base() = wireImage(id, route.image);
        const auto count = static_cast<std::size_t>(std::distance(
                               route.inbox.begin(),
                               final
                           )) +
                           1;
        probeHot(id, "execute", final->sequence, count, route.image.cursor);
        if (count > rw::kMaxOperations)
        {
            done(id);
            return;
        }
        std::vector<service::room::RuntimeCommand> commands;
        commands.reserve(count - 1);
        for (std::size_t index = 0; index < count; ++index)
        {
            const auto& input = route.inbox[index];
            auto& operation = *request.add_operations();
            operation.set_cursor(input.sequence);
            operation.set_logical_tick(input.operation.tick);
            operation.set_payload(input.operation.payload);
            if (input.operation.kind == RoomIngressKind::Tick)
                operation.set_kind(pb::OP_TICK);
            else
            {
                operation.set_kind(pb::OP_COMMAND);
                auto command = rw::decodeCommand(
                    input.operation.payload
                );
                if (!command)
                {
                    done(id);
                    return;
                }
                commands.push_back(std::move(*command));
            }
        }
        rpc<pb::ExecuteReply>(
            id,
            std::move(admission),
            [&](auto cb)
            {
                return jobClient().execute(
                    std::move(request),
                    context(),
                    std::move(cb),
                    wire
                );
            },
            [self = shared_from_this(),
             record = std::move(record),
             commands = std::move(commands),
             count](auto result) mutable
            {
                probeHot(record->identity, "executeReply", result ? 0 : result.error(), self->stopping.load());
                if (!result || self->stopping.load())
                {
                    self->done(record->identity);
                    return;
                }
                self->proposal(
                    std::move(record),
                    std::move(commands),
                    count,
                    std::move(*result)
                );
            }
        );
    }
    void proposal(
        std::shared_ptr<const RoomRouteRecord> record,
        std::vector<service::room::RuntimeCommand> commands,
        std::size_t count,
        pb::ExecuteReply reply
    )
    {
        const auto& before = *record;
        const auto id = before.identity;
        probeHot(id, "proposal", reply.image().cursor(), count, before.image.cursor);
        auto image = rw::unpackImage(reply.image());
        if (!image ||
            reply.results_size() != static_cast<int>(commands.size()))
        {
            done(id);
            return;
        }
        auto& encoded = *reply.mutable_image();
        RoomApply apply{
            id,
            before.owner,
            before.ownerEpoch,
            directoryImage(
                encoded,
                std::move(*encoded.mutable_opaque())
            ),
            {},
            std::nullopt};
        for (std::size_t index = 0; index < commands.size(); ++index)
            apply.replies.push_back(
                {before.inbox[index].sequence,
                 publicReply(
                     commands[index],
                     reply.results(static_cast<int>(index)),
                     *image
                 )}
            );
        apply.replies.push_back({before.inbox[count - 1].sequence, {}}
        );
        if (reply.has_replay())
        {
            auto tick = rw::decodeTick(reply.replay());
            auto previous = rw::decodeImage(before.image.checkpoint);
            if (!tick || !previous)
            {
                done(id);
                return;
            }
            auto segment = rw::encodeReplayLog(
                {previous->policy.actor, previous->actor, {*tick}}
            );
            if (!segment)
            {
                done(id);
                return;
            }
            apply.replay = RoomReplayExtent{
                tick->tick,
                tick->tick,
                std::move(*segment)};
        }
        const bool release = reply.release_membership(),
                   retire = reply.retire();
        const auto proof = encoded.fingerprint();
        auto action = std::make_shared<Action>();
        action->cost = retire ? 2 : 1;
        action->room = id;
        action->deadline = config.now() + std::chrono::seconds(1);
        const bool
            localApply = !release && !retire &&
                         (!image->managed ||
                          image->managed->phase !=
                              service::room::RuntimePhase::Finished
                         ) &&
                         (image->managed ||
                          apply.image.tick > before.image.tick);
        const auto captureBytes = applyBudget(before, apply);
        const auto loan = dataLoans.find(currentJob);
        if (loan != dataLoans.end() &&
            captureBytes > loan->second.bytes->amount())
        {
            // Decode expansion is separate. No oversized retained
            // Action escapes this pre-copy application reservation.
            dataCredits->reject();
            done(id);
            return;
        }
        const auto reservedBytes = localApply ? captureBytes : 0;
        // Retained receipts may over-reserve a valid encoded Apply.
        // Preserve the bounded full path instead of rejecting the
        // room on every retry; its journal framing limit still
        // applies.
        const auto limits = authority->roomBudgetLimits();
        if (localApply && limits.commands >= 1 &&
            reservedBytes <= limits.bytes)
        {
            const auto retained = retainedDataCharge(before, &apply);
            action->parallelSafe = true;
            action->roomBudget = {1, reservedBytes};
            action->build =
                [record = std::move(record),
                 apply = std::move(apply),
                 count](
                    const Authority::Snapshot& snapshot,
                    std::vector<RoomDirectoryCommand>& changes
                )
            {
                const auto& before = *record;
                const auto* current = snapshot.directory->find(
                    before.identity
                );
                if (!sameBase(current, before) ||
                    current->inbox.size() < count ||
                    (current->handoff &&
                     !terminal(current->handoff->phase) &&
                     current->handoff->phase !=
                         RoomMigrationPhase::Preparing))
                    return false;
                for (std::size_t index = 0; index < count; ++index)
                    if (current->inbox[index] != before.inbox[index])
                        return false;
                changes.push_back(apply);
                return true;
            };
            if (loan != dataLoans.end() && loan->second.wire &&
                retained && *retained < loan->second.bytes->amount())
            {
                // The RPC callback and native operation each keep
                // this charge alive until their own payloads die.
                // Only the retained Apply then owns the smaller loan.
                loan->second.wire->retainedBytes.store(
                    *retained,
                    std::memory_order_release
                );
                loan->second.wire.reset();
            }
        }
        else
        {
            action->mutate = [record = std::move(record),
                              apply = std::move(apply),
                              count,
                              release,
                              retire,
                              proof,
                              image = std::move(*image)](Work& work)
            {
                const auto& before = *record;
                const auto* current = work.base->directory->find(
                    before.identity
                );
                if (!sameBase(current, before) ||
                    current->inbox.size() < count ||
                    (current->handoff &&
                     !terminal(current->handoff->phase) &&
                     current->handoff->phase !=
                         RoomMigrationPhase::Preparing))
                    return false;
                for (std::size_t index = 0; index < count; ++index)
                    if (current->inbox[index] != before.inbox[index])
                        return false;
                if (release)
                {
                    if (!image.managed)
                        return false;
                    const auto match = image.managed->allocation
                                           .matchId;
                    const auto
                        currentCohort = work.online->managedRoom(
                            arena::domain::RoomId{
                                before.identity.room}
                        );
                    if (currentCohort &&
                        currentCohort->matchId != match)
                        return false;
                    work.online->finishMatch(
                        arena::domain::RoomId{before.identity.room},
                        match
                    );
                }
                work.roomChanges.push_back(apply);
                if (retire &&
                    (image.managed ||
                     work.online
                         ->roomMembers(arena::domain::RoomId{
                             before.identity.room})
                         .empty()))
                    work.roomChanges.push_back(RoomRetire{
                        before.identity,
                        before.owner,
                        before.ownerEpoch,
                        apply.image.cursor,
                        proof});
                return true;
            };
        }
        action->complete =
            [self = shared_from_this(), id](bool ok, Status)
        {
            self->done(id, ok);
            if (ok)
            {
                std::lock_guard lock(self->mutex);
                ++self->counts.applied;
            }
        };
        probeHot(id, "applyEnqueue", static_cast<bool>(action->build));
        if (id.room == probeRoom)
        {
            auto prior = std::move(action->complete);
            action->complete = [prior = std::move(prior), id](bool applied, Status status)
            {
                probeHot(id, "applyReply", applied, status);
                prior(applied, status);
            };
        }
        enqueue(std::move(action));
    }
    void progress(const RoomRouteRecord& route)
    {
        const auto id = route.identity;
        const auto& h = *route.handoff;
        if (nanos(config.now()) >= h.deadline)
        {
            change(std::move(route), RoomAbort{id, h.id});
            return;
        }
        switch (h.phase)
        {
        case RoomMigrationPhase::Preparing:
        case RoomMigrationPhase::Freezing:
            change(std::move(route), RoomFreeze{id, h.id, true});
            return;
        case RoomMigrationPhase::Frozen:
        {
            const auto node = RoomClient::nodeOf(h.target);
            const auto live = node ? worker(*node) : std::nullopt;
            if (!live || *live != h.target)
            {
                done(id);
                return;
            }
            if (!controlClientAvailable())
            {
                deferRpc(id);
                return;
            }
            auto admission = reserveRpc(h.target, RpcClass::Control);
            if (!admission.allowed)
            {
                deferRpc(id);
                return;
            }
            pb::StageRequest request;
            request.set_version(1);
            request.set_worker_id(h.target);
            request.set_owner_epoch(h.targetEpoch);
            request.set_transfer_id(migrationTransfer(id, h.id));
            *request.mutable_image() = wireImage(id, route.image);
            rpc<pb::StageReceipt>(
                id,
                std::move(admission),
                [&](auto cb) {
                    return jobClient()
                        .stage(request, context(), std::move(cb));
                },
                [self = shared_from_this(), route = route, h, id](
                    auto result
                ) mutable
                {
                    if (!result || self->stopping.load())
                    {
                        self->done(id);
                        return;
                    }
                    self->change(
                        std::move(route),
                        RoomTransferred{
                            id,
                            h.id,
                            h.target,
                            h.targetEpoch,
                            result->fingerprint()}
                    );
                }
            );
            return;
        }
        case RoomMigrationPhase::Transferred:
            change(
                std::move(route),
                RoomCommit{id, h.id},
                [self = shared_from_this()](bool ok, Status)
                {
                    if (ok)
                    {
                        std::lock_guard lock(self->mutex);
                        ++self->counts.migrated;
                    }
                }
            );
            return;
        default:
            done(id, true);
            return;
        }
    }
    void
    recoverOwner(RoomRouteRecord route, const std::string& target)
    {
        if (route.migrationWatermark == UINT64_MAX ||
            route.ownerEpoch > UINT64_MAX - 2)
        {
            done(route.identity);
            return;
        }
        const auto now = nanos(config.now());
        if (now < 0 || now > INT64_MAX - migrationBudget)
        {
            done(route.identity);
            return;
        }
        change(
            route,
            RoomPrepare{
                route.identity,
                route.ownerEpoch,
                route.migrationWatermark + 1,
                target,
                now + migrationBudget}
        );
    }
    /** @brief Checks physical eligibility without acquiring or
     * copying a key.
     * @param[in] key Borrow valid only throughout this synchronous
     * lookup.
     */
    bool available(detail::RoomJobKeyView key) const noexcept
    {
        if (running.contains(key))
            return false;
        if (running.size(key.lane) >= (key.lane == Lane::Data
                                           ? 2 * config.maxInflight
                                           : config.maxInflight))
            return false;
        const auto found = retry.find(key);
        if (found != retry.end() && Mono::now() < found->second)
            return false;
        return nextToken != UINT64_MAX;
    }
    bool eligible(
        RoomIdentity id,
        Lane lane = Lane::Control,
        std::string owner = {},
        std::uint64_t epoch = 0
    )
    {
        if (lane == Lane::Control && owner.empty())
        {
            const auto snapshot = authority->snapshot();
            const auto* route = snapshot && snapshot->directory
                                    ? snapshot->directory->find(id)
                                    : nullptr;
            if (route)
            {
                owner = route->owner;
                epoch = route->ownerEpoch;
            }
        }
        JobKey key{id, std::move(owner), epoch, lane};
        if (!available({key.room, key.owner, key.epoch, key.lane}))
            return false;
        const auto token = nextToken + 1;
        if (!running.insert(token, std::move(key)))
            return false;
        // All allocation has succeeded before qualification is
        // consumed.
        retry.erase(*running.find(token));
        currentJob = nextToken = token;
        return true;
    }
    /** @brief Admits a cutoff through the original shared worker,
     * capture and Data job limits. A promoted dispatch keeps the
     * regular cursor intact.
     */
    bool dispatchData(
        const WorkItem& item,
        std::shared_ptr<const RoomRouteRecord> record,
        std::uint64_t revision,
        bool promoted
    )
    {
        const auto& route = *record;
        const bool active = item.kind == WorkKind::Execute;
        const auto method = active ? RpcClass::Execute
                                   : RpcClass::Control;
        if (item.room.room == probeRoom)
        {
            if (!rpcAvailable(route.owner, method)) ++hotBusy;
            if (!available({item.room, route.owner, route.ownerEpoch, Lane::Data})) ++hotPending;
        }
        if (!rpcAvailable(route.owner, method) ||
            !available(
                {item.room, route.owner, route.ownerEpoch, Lane::Data}
            ))
            return false;
        auto admission = reserveRpc(route.owner, method);
        if (!admission.allowed)
            return false;
        // A local byte refusal owns no job and installs no retry.
        const auto charge = dataCharge(route);
        if (!charge)
        {
            dataCredits->reject();
            return false;
        }
        auto loan = dataCredits->acquire(*charge);
        if (!loan || !eligible(
                         item.room,
                         Lane::Data,
                         route.owner,
                         route.ownerEpoch
                     ))
            return false;
        ++dataStarts;
        try
        {
            auto wire = std::make_shared<DataWireReservation>(loan);
            dataLoans.emplace(
                currentJob,
                DataReservation{std::move(loan), std::move(wire)}
            );
        }
        catch (...)
        {
            done(item.room);
            return false;
        }
        if (promoted)
        {
            priorityAfter = item.room;
            mayAdvancePriorityDispatch = false;
            auto& advances = item.advance ==
                                     DispatchAdvance::FirstRoster
                                 ? firstRosterDispatchAdvances
                                 : readyDispatchAdvances;
            if (advances != UINT64_MAX)
                ++advances;
        }
        else
        {
            routeAfter = item.room;
            mayAdvancePriorityDispatch = true;
        }
        try
        {
            // The data loan still charges this immutable room record
            // until the RPC and any retained Apply release it.
            run(std::move(record),
                revision,
                std::move(admission),
                active);
        }
        catch (...)
        {
            done(item.room);
        }
        return true;
    }
    void schedule(
        const std::shared_ptr<const Authority::Snapshot>& snapshot
    )
    {
        if (!snapshot || !snapshot->directory)
            return;
        std::erase_if(
            retry,
            [&](const auto& entry)
            {
                const auto* route = snapshot->directory->find(
                    entry.first.room
                );
                return Mono::now() >= entry.second ||
                       (!route &&
                        !pending(snapshot->meta, entry.first.room)) ||
                       (route && entry.first.lane == Lane::Data &&
                        (route->owner != entry.first.owner ||
                         route->ownerEpoch != entry.first.epoch));
            }
        );
        for (const auto& reservation : snapshot->meta.pending_rooms())
        {
            const RoomIdentity id{
                reservation.room_id(),
                reservation.incarnation()};
            if (nanos(config.now()) >= reservation.deadline_nanos())
            {
                if (eligible(id))
                    expire(reservation);
                continue;
            }
            if (snapshot->directory->find(id))
                continue;
            auto owner = initialOwner(id);
            if (owner && eligible(id))
                createRoom(reservation, std::move(*owner));
        }
        if (!snapshot->core.rooms.actors.empty())
        {
            const auto legacy = splitLegacyRooms(snapshot->core.rooms
            );
            if (legacy)
                for (const auto& image : legacy->images)
                {
                    const RoomIdentity id{
                        image.actor.roomId.value(),
                        image.actor.incarnation};
                    auto owner = initialOwner(id);
                    if (owner && eligible(id))
                        adopt(image, std::move(*owner));
                }
        }
        const auto controlRevision = snapshot->directory
                                         ->controlRevision();
        if (!installedRevision ||
            *installedRevision != controlRevision)
        {
            workView.reset();
            std::erase_if(
                installed,
                [&](const auto& entry)
                {
                    const auto* route = snapshot->directory->find(
                        entry.first
                    );
                    return !route || route->lifecycle ==
                                         RoomRouteLifecycle::Retired;
                }
            );
            installedRevision = controlRevision;
        }
        const auto view = schedulingWork(snapshot);
        if (!view)
            return;
        const auto invalidate = [&]
        {
            // A nested fallback may already have published a fresher
            // view. Keep a grant-invalidated view for incremental
            // refresh.
            if (workView == view && reclassifyGrants.empty())
                workView.reset();
            requestPass();
        };
        const auto& items = view->items;
        bool dataAvailable = dataRpcAvailable(*view);
        if (!items.empty() && (dataAvailable || view->hasControlWork))
        {
            const auto walk = [&](std::optional<RoomIdentity> after,
                                  bool priorityOnly)
            {
                auto start = after ? std::upper_bound(
                                         items.begin(),
                                         items.end(),
                                         *after,
                                         [](RoomIdentity id,
                                            const WorkItem& item)
                                         { return id < item.room; }
                                     )
                                   : items.begin();
                if (start == items.end())
                    start = items.begin();
                auto current = start;
                do
                {
                    const auto& item = *current;
                    if (++current == items.end())
                        current = items.begin();
                    if (priorityOnly &&
                        item.advance == DispatchAdvance::None)
                        continue;
                    const bool data = item.isData();
                    const auto lane = data ? Lane::Data
                                           : Lane::Control;
                    const auto limit = data ? 2 * config.maxInflight
                                            : config.maxInflight;
                    if (running.size(lane) >= limit)
                        continue;
                    // Once the native client fills, its owner wake or
                    // the next poll can recheck capacity. Continue
                    // this pass only for remaining Control work.
                    if (data && dataAvailable)
                        dataAvailable = dataClientAvailable();
                    if (data && !dataAvailable)
                    {
                        if (priorityOnly || !view->hasControlWork)
                            return true;
                        continue;
                    }
                    // Admission still uses this pass's coherent view.
                    // An expiry or runtime change can invalidate it.
                    if (!currentWorkView(
                            *view,
                            snapshot,
                            config.now()
                        ))
                        return false;
                    auto route = item.record.lock();
                    if (!route || route->identity != item.room)
                        return false;
                    switch (item.kind)
                    {
                    case WorkKind::Progress:
                        if (eligible(item.room))
                            progress(*route);
                        break;
                    case WorkKind::Recover:
                        if (eligible(item.room))
                            recoverOwner(*route, item.target);
                        break;
                    case WorkKind::Prune:
                        if (eligible(item.room))
                            change(
                                *route,
                                RoomPruneReceipts{item.room}
                            );
                        break;
                    case WorkKind::Activate:
                    case WorkKind::Execute:
                        if (dispatchData(
                                item,
                                std::move(route),
                                snapshot->revision,
                                priorityOnly
                            ) &&
                            priorityOnly)
                            return true;
                        break;
                    }
                } while (current != start);
                return true;
            };
            const bool advance = dataAvailable &&
                                 mayAdvancePriorityDispatch &&
                                 view->hasPriorityWork;
            if ((advance && !walk(priorityAfter, true)) ||
                !walk(routeAfter, false))
            {
                ++hotRestarts;
                invalidate();
                return;
            }
        }
        // Full Data lanes must not hide newly due Control pruning
        // work.
        if (!currentWorkView(*view, snapshot, config.now()))
            invalidate();
    }
    using HintKey = std::pair<RoomIdentity, std::string>;
    struct Hint
    {
        std::uint64_t epoch{0};
        bool retire{false}, inflight{false}, finished{false},
            wanted{true};
        unsigned attempts{0};
        Mono::time_point due{};
    };
    /** @brief Rebuilds intents only when published owner control
     * facts change. */
    void reconcileHints(const Authority::Snapshot& snapshot)
    {
        if (hintControlRevision ==
            snapshot.directory->controlRevision())
            return;
        std::map<HintKey, std::pair<std::uint64_t, bool>> desired;
        for (const auto id : snapshot.directory->ids())
        {
            const auto& route = *snapshot.directory->find(id);
            if (route.lifecycle == RoomRouteLifecycle::Retired)
                desired[{id, route.owner}] = {route.ownerEpoch, true};
            if (route.handoff)
            {
                const auto& h = *route.handoff;
                if (h.phase == RoomMigrationPhase::Frozen ||
                    h.phase == RoomMigrationPhase::Transferred ||
                    h.phase == RoomMigrationPhase::Committed)
                    desired[{id, h.source}] = {
                        h.sourceEpoch,
                        h.phase == RoomMigrationPhase::Committed};
                if (h.phase == RoomMigrationPhase::Aborted)
                    desired[{id, h.target}] = {h.targetEpoch, true};
            }
        }
        for (auto& [key, hint] : hints)
            hint.wanted = false;
        for (const auto& [key, value] : desired)
        {
            auto& hint = hints[key];
            hint.wanted = true;
            if (hint.epoch != value.first ||
                hint.retire != value.second)
            {
                const bool inflight = hint.inflight;
                hint = Hint{value.first, value.second, inflight};
            }
            if (!hint.finished && !hint.inflight)
                pendingHints.insert(key);
        }
        for (auto it = hints.begin(); it != hints.end();)
        {
            if (!it->second.wanted)
            {
                pendingHints.erase(it->first);
                if (!it->second.inflight)
                {
                    it = hints.erase(it);
                    continue;
                }
            }
            ++it;
        }
        hintControlRevision = snapshot.directory->controlRevision();
        std::lock_guard lock(mutex);
        ++counts.cacheReconciliations;
    }
    /** @brief Dispatches only unfinished intents, with independent
     * finite loans. */
    void cleanup(const Authority::Snapshot& snapshot)
    {
        reconcileHints(snapshot);
        for (auto pending = pendingHints.begin();
             pending != pendingHints.end() && hintTransports < 16;)
        {
            const auto key = *pending++;
            const auto found = hints.find(key);
            if (found == hints.end())
            {
                pendingHints.erase(key);
                continue;
            }
            auto& hint = found->second;
            if (!hint.wanted || hint.finished || hint.inflight)
            {
                pendingHints.erase(key);
                continue;
            }
            if (Mono::now() < hint.due)
                continue;
            const auto node = RoomClient::nodeOf(key.second);
            const auto live = node ? worker(*node) : std::nullopt;
            // A restarted process has already invalidated recovered
            // active caches.
            if (live && *live != key.second)
            {
                hint.finished = true;
                pendingHints.erase(key);
                continue;
            }
            if (!live)
                continue;
            auto admission = reserveRpc(
                key.second,
                RpcClass::Control
            );
            if (!admission.allowed)
                continue;
            pb::HintRequest request;
            request.set_version(1);
            request.set_worker_id(key.second);
            request.set_owner_epoch(hint.epoch);
            request.set_directory_revision(snapshot.revision);
            request.set_room_id(key.first.room);
            request.set_incarnation(key.first.incarnation);
            pendingHints.erase(key);
            hint.inflight = true;
            ++hint.attempts;
            ++hintTransports;
            const auto expected = std::pair{hint.epoch, hint.retire};
            rpc<pb::CacheReceipt>(
                {},
                std::move(admission),
                [&](auto cb)
                {
                    return hint.retire ? hintClient.retire(
                                             request,
                                             context(),
                                             std::move(cb)
                                         )
                                       : hintClient.freeze(
                                             request,
                                             context(),
                                             std::move(cb)
                                         );
                },
                [self = shared_from_this(), key, expected](auto result
                )
                {
                    --self->hintTransports;
                    const auto found = self->hints.find(key);
                    if (found == self->hints.end())
                        return;
                    auto& hint = found->second;
                    hint.inflight = false;
                    if (!hint.wanted)
                    {
                        self->pendingHints.erase(key);
                        self->hints.erase(found);
                        return;
                    }
                    // An old physical loan cannot resolve a newer
                    // desired epoch or kind.
                    if (std::pair{hint.epoch, hint.retire} !=
                        expected)
                    {
                        self->pendingHints.insert(key);
                        return;
                    }
                    hint.finished = bool(result) ||
                                    (!result &&
                                     (result.error() ==
                                          arena::rpc::NOT_FOUND ||
                                      result.error() ==
                                          arena::rpc::CONFLICT)) ||
                                    hint.attempts >= 3;
                    hint.due = Mono::now() + self->config.probe;
                    if (!hint.finished)
                        self->pendingHints.insert(key);
                }
            );
        }
    }
    void arm(bool force = false)
    {
        if (timerPending ||
            (!force && stopping.load() && stopEntered &&
             !wakePosted.load() && !submissionCount &&
             !dataCredits->used() && rpcDeliveries.empty() &&
             !workerRpcPending() && !rpcTails->used()))
            return;
        timer.expires_after(config.poll);
        timer.async_wait(
            [self = shared_from_this()](auto error)
            {
                self->timerPending = false;
                if (!error || self->stopping.load())
                    self->pass();
                else
                    self->refresh();
            }
        );
        timerPending = true;
    }
    /** @brief Applies external wake admission to publication
     * notifications. */
    void publicationWake() noexcept
    {
        requestPass(true);
    }
    /** @brief Retries the optional slot only from an accepted owner
     * pass. */
    void watchPublications()
    {
        {
            std::lock_guard lock(mutex);
            if (publicationCancellation || stopping.load())
                return;
        }
        std::expected<Authority::Cancellation, Authority::Error>
            registered;
        try
        {
            registered = authority->subscribePublications(
                [weak = weak_from_this()]
                {
                    if (const auto state = weak.lock())
                        state->publicationWake();
                }
            );
        }
        catch (const std::bad_alloc&)
        {
            return; // Optional callable construction must not skip
                    // this pass.
        }
        if (!registered)
            return; // An occupied slot or allocation failure
                    // preserves polling.
        Authority::Cancellation cancel;
        {
            std::lock_guard lock(mutex);
            if (stopping.load())
                cancel = std::move(*registered);
            else
                publicationCancellation = std::move(*registered);
        }
        if (cancel)
            cancel();
    }
    /** @brief Admits one tracked owner wake through the same gate as
     * the final seal.
     * @param[in] external Public/publication wakes are refused once
     * stop begins.
     */
    void requestPass(bool external = false) noexcept
    {
        {
            std::lock_guard lock(mutex);
            if (counts.stopped || (external && stopping.load()) ||
                wakePosted.exchange(true))
                return;
        }
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    {
                        std::lock_guard lock(self->mutex);
                        self->wakePosted.store(false);
                    }
                    self->pass();
                }
            );
        }
        catch (...)
        {
            {
                std::lock_guard lock(mutex);
                wakePosted.store(false);
            }
            // Never enter the owner while holding its admission/seal
            // mutex.
            if (!external && strand.running_in_this_thread())
                pass();
        }
    }
    void pass() noexcept
    {
        {
            std::lock_guard lock(mutex);
            if (counts.stopped)
                return;
        }
        if (passing)
            return;
        passing = true;
        /** @brief Keeps callback-driven fallback from reentering this
         * pass. */
        struct PassExit
        {
            /// Owner-only pass admission, released after every
            /// callback body.
            bool& active;
            ~PassExit()
            {
                active = false;
            }
        } passExit{passing};
        try
        {
            if (stopping.load() &&
                stopPrepared.load(std::memory_order_acquire) &&
                !stopEntered)
            {
                stopEntered = true;
                boost::system::error_code ignored;
                // Pending remains true until the real cancellation
                // handler runs.
                timer.cancel(ignored);
            }
            drainRpcDeliveries();
            drainSubmissions();
            pruneWorkerRpcBudgets();
            if (stopping.load())
            {
                for (auto* actions :
                     {&dataActions, &controlActions, &createActions})
                    while (!actions->empty())
                    {
                        auto action = std::move(actions->front());
                        actions->pop_front();
                        refreshQueuedActions();
                        try
                        {
                            action->complete(
                                false,
                                arena::rpc::UNAVAILABLE
                            );
                        }
                        catch (...)
                        {
                        }
                    }
                arm();
                refresh();
                return;
            }
            watchPublications();
            JobScope scope(*this, 0);
            probeNodes();
            const auto snapshot = authority->snapshot();
            if (authority->ready())
                schedule(snapshot);
            if (snapshot && snapshot->directory)
            {
                JobScope scope(*this, 0);
                cleanup(*snapshot);
            }
            // The fixed policy bounds each pass without adding job,
            // RPC, command or byte credits.
            for (std::size_t index = 0; index < submissionLimit;
                 ++index)
                flush();
            arm();
            refresh();
        }
        catch (...)
        {
            try
            {
                arm();
                refresh();
            }
            catch (...)
            {
            }
        }
    }
    /// Keeps Authority alive for callbacks queued on either executor.
    const std::shared_ptr<Authority> authority;
    Config config;
    /// Explicit Worker profiles opt into a bounded derived window;
    /// legacy callers retain two submissions.
    const std::size_t submissionLimit;
    boost::asio::strand<boost::asio::any_io_executor> strand;
    boost::asio::steady_timer timer;
    /// Scalar accounting may outlive owner callbacks without
    /// retaining State.
    const std::shared_ptr<detail::CapacityCredits> dataCredits;
    /// Includes Probe/legacy callback tails after transport/mailbox
    /// counters drain.
    const std::shared_ptr<detail::CapacityCredits> rpcTails;
    /// Owner-only exact-token anchors; RPC/Action copies retain final
    /// callbacks.
    std::map<Token, DataReservation> dataLoans;
    /// Owner-only registry; producers publish no container mutations.
    std::map<std::uint64_t, std::shared_ptr<RpcDelivery>>
        rpcDeliveries;
    /// Private completion serial, never a client or protocol request
    /// identity.
    std::uint64_t nextRpcDelivery{0};
    /// Separate per-instance RPC slot ledgers, retained only through
    /// RPC callbacks.
    std::map<std::string, std::shared_ptr<detail::WorkerRpcCredits>>
        workerRpcCredits;
    RoomClient client, controlClient, hintClient;
    std::map<std::string, Health> health;
    std::map<RoomIdentity, Installed> installed;
    /// Pruning grants depends only on durable directory control
    /// facts.
    std::optional<std::uint64_t> installedRevision;
    /// Derived semantic work; weak identities retain no route payload
    /// or physical loan.
    mutable unsigned long long transportChecks{0};
    unsigned long long dataStarts{0};
    std::shared_ptr<const WorkView> workView;
    unsigned long long hotPlans{0}, hotVisits{0}, hotSaturated{0},
        hotEligibility{0}, hotNoTransport{0}, hotBusy{0}, hotPending{0}, hotRestarts{0};
    /// Activation acknowledgements that this view has yet to
    /// classify.
    std::vector<RoomIdentity> reclassifyGrants;
    std::map<JobKey, Mono::time_point, detail::RoomJobKeyLess> retry;
    detail::RoomJobIndex running;
    Token currentJob{0}, nextToken{0};
    std::optional<RoomIdentity> routeAfter, priorityAfter;
    /// First roster and Ready share one advance between ordinary Data
    /// admissions.
    bool mayAdvancePriorityDispatch{true};
    std::uint64_t readyDispatchAdvances{0},
        firstRosterDispatchAdvances{0};
    /// Pending Data publications retain at most the existing 2I Data
    /// loans.
    std::deque<std::shared_ptr<Action>> dataActions;
    /// At most one out-of-order Ready per two Data submissions.
    bool mayAdvanceApply{true};
    /// One Data batch may use a blocked Control turn until Control
    /// consumes its next turn.
    bool controlMayYield{true};
    /// Room creation and other Control work share I queued slots.
    /// Alternate between these two FIFO queues on Control turns.
    std::deque<std::shared_ptr<Action>> controlActions, createActions;
    bool nextControlCreates{true};
    /// A consumed batch yields its next choice to the other nonempty
    /// lane.
    Lane nextActionLane{Lane::Data};
    std::map<HintKey, Hint> hints;
    std::set<HintKey> pendingHints;
    std::optional<std::uint64_t> hintControlRevision;
    std::size_t transports{0}, hintTransports{0};
    /// Fixed ordered window; no new job, queue or command credits.
    std::array<
        std::shared_ptr<Submission>,
        detail::CapacityPlan::maxSubmissions>
        submissions;
    /// Owner-only ring indices retain ready results behind earlier
    /// submissions.
    std::size_t submissionHead{0}, submissionCount{0};
    /// Prevents synchronous post-failure reentry during callbacks or
    /// submission.
    bool passing{false}, timerPending{false};
    /// Owner-only stop entry follows all external Client-stop
    /// attempts.
    bool stopEntered{false};
    /// Published only after external cancellation preparation; no
    /// separate stop post.
    std::atomic<bool> stopPrepared{false};
    std::atomic<bool> stopping{false}, wakePosted{false};
    mutable std::mutex mutex;
    /// Protected with stop/post admission; the callable owns no
    /// Coordinator.
    Authority::Cancellation publicationCancellation;
    /// Guards the published statistics' discovery provenance with
    /// counts.
    std::uint64_t countsVersion{0};
    Stats counts;
};
RoomCoordinator::RoomCoordinator(
    boost::asio::any_io_executor executor,
    std::shared_ptr<LobbyAuthority> authority,
    Config config
)
    : m_state(std::make_shared<State>(
          executor, std::move(authority), std::move(config)
      ))
{
    boost::asio::post(
        m_state->strand,
        [state = m_state] { state->pass(); }
    );
}
RoomCoordinator::~RoomCoordinator() noexcept
{
    stop();
}
void RoomCoordinator::wake() noexcept
{
    const auto state = m_state;
    state->requestPass(true);
}
std::expected<RoomCoordinator::Cancellation, Status>
RoomCoordinator::startMigration(
    RoomIdentity room,
    std::uint64_t epoch,
    std::uint64_t migration,
    std::string target,
    Clock::time_point deadline,
    MigrationCompletion completion
)
{
    const auto state = m_state;
    if (!room.room || !room.incarnation || !epoch || !migration ||
        !completion ||
        !RoomClient::nodeOf(
            target + ":00000000000000000000000000000000"
        ))
        return std::unexpected(arena::rpc::INVALID_ARGUMENT);
    if (deadline <= state->config.now())
        return std::unexpected(arena::rpc::DEADLINE_EXCEEDED);
    auto admin = std::make_shared<State::Admin>();
    admin->room = room;
    admin->epoch = epoch;
    admin->migration = migration;
    admin->target = std::move(target);
    admin->deadline = deadline;
    admin->completion = std::move(completion);
    {
        std::lock_guard lock(state->mutex);
        if (state->stopping.load())
            return std::unexpected(arena::rpc::UNAVAILABLE);
        if (state->counts.migrations >= state->config.maxInflight)
            return std::unexpected(arena::rpc::OVERLOADED);
        ++state->counts.migrations;
        state->counts.stopped = false;
    }
    try
    {
        boost::asio::post(
            state->strand,
            [state, admin]
            {
                try
                {
                    state->prepare(admin);
                }
                catch (...)
                {
                    state->completeAdmin(
                        admin,
                        std::unexpected(arena::rpc::INTERNAL)
                    );
                }
                state->pass();
            }
        );
    }
    catch (...)
    {
        std::lock_guard lock(state->mutex);
        --state->counts.migrations;
        return std::unexpected(arena::rpc::OVERLOADED);
    }
    return Cancellation(
        [weak = std::weak_ptr<State::Admin>(admin)]
        {
            if (auto admin = weak.lock())
                admin->cancelled.store(true);
        }
    );
}
RoomCoordinator::Stats RoomCoordinator::stats() const
{
    auto state = m_state;
    std::lock_guard lock(state->mutex);
    auto stats = state->counts;
    stats.dataBytes = state->dataCredits->used();
    stats.dataBytesPeak = std::max(
        stats.dataBytes,
        state->dataCredits->peak()
    );
    stats.dataByteRejected = state->dataCredits->rejected();
    state->refreshRpc(stats);
    stats.stopping = state->stopping.load();
    if (state->countsVersion != state->runtimeVersion())
    {
        stats.healthyWorkers = 0;
        stats.ready = false;
    }
    stats.ready = stats.ready && !stats.stopping;
    return stats;
}
void RoomCoordinator::stop() noexcept
{
    const auto state = m_state;
    Authority::Cancellation cancel;
    {
        std::lock_guard lock(state->mutex);
        if (state->stopping.exchange(true))
            return;
        cancel = std::move(state->publicationCancellation);
    }
    try
    {
        if (cancel)
            cancel();
    }
    catch (...)
    {
        // Stopping already fences new publication wakes.
    }
    for (auto* client :
         {&state->client, &state->controlClient, &state->hintClient})
    {
        try
        {
            client->stop();
        }
        catch (...)
        {
            // Try every Client even if one cancellation post cannot
            // allocate. Its existing physical operations remain
            // visible until completion.
        }
    }
    state->stopPrepared.store(true, std::memory_order_release);
    state->requestPass();
}
} // namespace service::lobby
