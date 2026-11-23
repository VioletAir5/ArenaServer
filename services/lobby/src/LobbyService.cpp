/** @file
 * @brief Keeps all external effects outside durable owner mutations.
 */
#include "lobby/LobbyService.h"

#include <algorithm>
#include <atomic>
#include <charconv>
#include <filesystem>
#include <limits>
#include <map>
#include <mutex>
#include <set>
#include <stdexcept>
#include <string_view>
#include <type_traits>
#include <utility>
#include <vector>

#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>
#include <spdlog/spdlog.h>

#include "HotOfferAudit.h"
#include "HotReceiptSweep.h"
#include "MetadataFirstIndex.h"
#include "NormalAckObserver.h"
#include "RoomCapacityPlan.h"
#include "RoomIngress.h"
#include "lobby/Protocol.h"
#include "lobby/RoomCoordinator.h"
#include "lobby/RoomSnapshotSync.h"
#include "logging/StructuredLog.h"
#include "room/RoomQuery.h"
#include "room/RoomWire.h"
#include "security/SecureErase.h"

namespace service::lobby
{
namespace
{
using namespace std::chrono_literals;
namespace wire = arena::protocol;
namespace rpc = arena::rpc;
namespace meta = arena::lobby_meta;
using Clock = LobbyAuthority::Clock;
using Context = arena::internal_rpc::Context;
using Envelope = wire::Envelope;
using Capture = LobbyAuthority::Capture;
using Work = LobbyAuthority::WorkingState;
using Snapshot = LobbyAuthority::Snapshot;
using detail::acceptRoomCommand;
using detail::roomRoute;
using detail::transport;

/** @brief Gives static endpoints a nonzero identity and discovery
 * probes their captured version. */
std::uint64_t runtimeVersion(
    const std::shared_ptr<arena::runtime::ConfigStore>& runtime
) noexcept
{
    return runtime ? runtime->snapshot()->version() : 1;
}
/** @brief Accepts a positive observation only for the current
 * complete discovery view. */
bool readyForRuntime(
    const std::atomic<std::uint64_t>& observed,
    const std::shared_ptr<arena::runtime::ConfigStore>& runtime
) noexcept
{
    return observed.load(std::memory_order_acquire) ==
           runtimeVersion(runtime);
}
std::int64_t nanos(Clock::time_point time)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               time.time_since_epoch()
    )
        .count();
}
std::int64_t
expiry(Clock::time_point now, std::chrono::milliseconds duration)
{
    const auto value = nanos(now);
    const auto
        delta = std::chrono::duration_cast<std::chrono::nanoseconds>(
                    duration
        )
                    .count();
    if (value > INT64_MAX - delta)
        throw std::overflow_error("Lobby deadline exhausted");
    return value + delta;
}
bool gateway(std::string_view value)
{
    return value.size() == 32 &&
           std::all_of(
               value.begin(),
               value.end(),
               [](char c) {
                   return (c >= '0' && c <= '9') ||
                          (c >= 'a' && c <= 'f');
               }
           );
}
Envelope internalReply()
{
    Envelope reply;
    reply.set_msg_id(wire::MSG_PONG);
    reply.mutable_pong();
    return reply;
}
Envelope failure(std::uint64_t request, wire::ErrorCode code)
{
    Envelope reply;
    reply.set_request_id(request);
    reply.set_msg_id(wire::MSG_ERROR);
    reply.mutable_error()->set_code(code);
    reply.mutable_error()->set_message("request failed");
    return reply;
}
rpc::Status authorityError(LobbyAuthority::Error error)
{
    switch (error)
    {
    case LobbyAuthority::Error::Cancelled:
        return rpc::CANCELLED;
    case LobbyAuthority::Error::Capacity:
        return rpc::OVERLOADED;
    case LobbyAuthority::Error::OutcomeUnknown:
        return rpc::OUTCOME_UNKNOWN;
    case LobbyAuthority::Error::Unavailable:
        return rpc::UNAVAILABLE;
    case LobbyAuthority::Error::InvalidState:
        return rpc::INTERNAL;
    }
    return rpc::INTERNAL;
}
int receipt(const meta::Metadata& values, std::string_view key)
{
    for (int i = 0; i != values.receipts_size(); ++i)
        if (values.receipts(i).key() == key)
            return i;
    return -1;
}
int delivery(const meta::Metadata& values, std::uint64_t id)
{
    for (int i = 0; i != values.settlements_size(); ++i)
        if (values.settlements(i).match_id() == id)
            return i;
    return -1;
}
const RegistryEntryCheckpoint*
player(const Snapshot& snapshot, std::uint64_t id)
{
    const auto& entries = snapshot.core.registry.entries;
    const auto found = std::find_if(
        entries.begin(),
        entries.end(),
        [id](const auto& e)
        { return e.snapshot.playerId.value() == id; }
    );
    return found == entries.end() ? nullptr : &*found;
}
bool executeShape(const arena::lobby::ExecuteRequest& request)
{
    if (!gateway(request.gateway_instance()) ||
        !request.connection_id() || !request.has_message() ||
        !request.message().request_id() ||
        request.ByteSizeLong() > 16384)
        return false;
    const auto& message = request.message();
    const auto payload = static_cast<std::uint32_t>(
        message.payload_case()
    );
    if (message.msg_id() && message.msg_id() != payload)
        return false;
    switch (payload)
    {
    case wire::MSG_LOGIN_REQUEST:
    {
        const auto& login = message.login_request();
        if (login.client_version().size() > 64 ||
            (!login.operation_key().empty() &&
             (login.operation_key().size() < 16 ||
              login.operation_key().size() > 64 ||
              !std::all_of(
                  login.operation_key().begin(),
                  login.operation_key().end(),
                  [](unsigned char c)
                  {
                      return (c >= 'a' && c <= 'z') ||
                             (c >= 'A' && c <= 'Z') ||
                             (c >= '0' && c <= '9') || c == '_' ||
                             c == '-';
                  }
              ))))
            return false;
        if (login.credential_kind() == wire::CREDENTIAL_JWT)
            return login.account().empty() &&
                   !login.credential().empty() &&
                   login.credential().size() <= 4096;
        return login.credential_kind() == wire::CREDENTIAL_PASSWORD &&
               !login.account().empty() &&
               login.account().size() <= 128 &&
               !login.credential().empty() &&
               login.credential().size() <= 1024 &&
               std::all_of(
                   login.account().begin(),
                   login.account().end(),
                   [](unsigned char c) { return c >= 32 && c <= 126; }
               );
    }
    case wire::MSG_PING:
    case wire::MSG_SESSION_STATE_REQUEST:
    case wire::MSG_ROOM_JOIN_REQUEST:
    case wire::MSG_ROOM_LEAVE_REQUEST:
    case wire::MSG_MATCH_JOIN_REQUEST:
    case wire::MSG_MATCH_CANCEL_REQUEST:
    case wire::MSG_MATCH_STATUS_REQUEST:
    case wire::MSG_ROOM_INPUT_REQUEST:
    case wire::MSG_ROOM_SNAPSHOT_REQUEST:
    case wire::MSG_ROOM_READY_REQUEST:
    case wire::MSG_ROOM_STATUS_REQUEST:
    case wire::MSG_SETTLEMENT_REQUEST:
    case wire::MSG_CHAT_SEND_REQUEST:
    case wire::MSG_CHAT_POLL_REQUEST:
        return request.player_id() && request.session_epoch();
    default:
        return false;
    }
}

LobbyService::Config validated(LobbyService::Config config)
{
    const bool profileValid = config.rooms.workerProfiles.empty() ||
                              (detail::CapacityPlan::derive(
                                   config.rooms.workerProfiles,
                                   config.authority.directoryLimits
                                       .maxCommands,
                                   config.coordinatorDataBytes
                               )
                                   .has_value() &&
                               detail::CapacityPlan::matches(
                                   config.rooms.workerProfiles,
                                   config.rooms.nodes
                               ));
    if ((config.hotOfferObservation && !config.normalAckObservation
        ) ||
        !config.hotOfferPollBudget ||
        config.hotOfferPollBudget > detail::HotOfferAudit::slots ||
        !profileValid || config.authority.archiveStore ||
        !config.coordinatorDataBytes ||
        config.coordinatorDataBytes >
            detail::CapacityPlan::maxDataBytes ||
        !config.maxJobs || config.maxJobs > 4096 ||
        (config.reservedRoomInputJobs &&
         config.reservedRoomInputJobs >= config.maxJobs) ||
        config.transportLease < 100ms ||
        config.transportLease > 30s || config.receiptRetention < 1s ||
        config.receiptRetention > 1h ||
        !config.settlementMaxAttempts ||
        config.settlementMaxAttempts > 64 ||
        config.settlementMaxElapsed < 1s ||
        config.settlementMaxElapsed > 1h || config.retryBase < 1ms ||
        config.retryMax < config.retryBase || config.retryMax > 30s ||
        config.pollInterval < 1ms || config.pollInterval > 1000ms)
    {
        arena::security::eraseSecret(config.auth.token);
        arena::security::eraseSecret(config.storage.token);
        arena::security::eraseSecret(config.rooms.token);
        throw std::invalid_argument(
            "invalid Lobby service configuration"
        );
    }
    return config;
}

std::int64_t hotNanos(Clock::time_point value) noexcept
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               value.time_since_epoch()
    )
        .count();
}

using HotAudit = detail::HotOfferAudit;
/** @brief Owns one audit without retaining Service, Jobs or
 * snapshots. */
struct HotOfferControl
{
    HotAudit audit;
    std::optional<HotOfferReport> report;
    HotOfferIdentity identity;
    std::uint64_t otherPlayer{0};
    std::array<HotOfferBracket, 128> bracketSamples{};
    std::array<std::uint64_t, 2> bracketSeen{};
    /// Sampled timings for rejected and accepted offers, owned by the
    /// Lobby strand.
    struct AdmissionTiming
    {
        std::array<arena::persistence::DurationStats, 4> stages{};
        std::array<std::uint64_t, 4> totalNanos{};
    };
    std::array<AdmissionTiming, 2> admissionTimings{};
    std::uint64_t bracketCount{0}, peakSlots{0}, peakAwaiting{0};
    std::atomic<bool> pending{false}, reportReady{false};
    std::atomic<std::uint64_t> cancelledCommand{0},
        physicalCaptures{0}, peakCaptures{0};
    std::atomic<bool> captureOverflow{false};
    std::uint64_t nextCommand{0};
    bool begun{false}, stopped{false}, finalized{false},
        walClosed{false};
    std::chrono::steady_clock::time_point start{}, end{};
    std::weak_ptr<const RoomRouteRecord> record;
    std::uint64_t lastWal{0}, turns{0}, lookups{0}, skips{0},
        changes{0}, callExceptions{0};
    detail::HotReceiptSweep sweep;
    std::string key;
    wire::Envelope decoded;

    static void add(std::uint64_t& value, HotAudit& audit) noexcept
    {
        if (value == UINT64_MAX)
            audit.exception();
        else
            ++value;
    }
    HotOfferStatus status() const noexcept
    {
        HotOfferStatus result;
        result.enabled = true;
        result.begun = begun;
        result.stopRequested = stopped;
        result.finalized = finalized;
        result.authorityWalClosed = walClosed;
        result.auditResolved = !audit.counts().callbacksPending &&
                               !audit.liveSlots() &&
                               !audit.awaitingCount();
        result.conservation = audit.conservation();
        result.originalHotGate = audit.originalHotGate() &&
                                 !captureOverflow.load(
                                     std::memory_order_acquire
                                 );
        result.start = start;
        result.end = end;
        result.observerErrors = audit.errors();
        const auto& value = audit.counts();
        auto& counts = result.counts;
        counts.offered = value.offered;
        counts.uniqueOffered = value.uniqueOffered;
        counts.apiAccepted = value.apiAccepted;
        counts.apiRejected = value.apiRejected;
        counts.confirmedInWindow = value.confirmedInWindow;
        counts.boundaryUnknown = value.boundaryUnknown;
        counts.outsideWindow = value.outsideWindow;
        counts.binBoundaryUnknown = value.binBoundaryUnknown;
        counts.walAdmitted = value.walAdmitted;
        counts.ingressRejected = value.ingressRejected;
        counts.completionRejected = value.completionRejected;
        counts.outcomeUnknown = value.outcomeUnknown;
        counts.unknown = value.unknown;
        counts.unknownReceipts = value.unknownReceipts;
        counts.applied = value.applied;
        counts.gap = value.gap;
        counts.duplicate = value.duplicate;
        counts.stale = value.stale;
        counts.conflict = value.conflict;
        counts.notMember = value.notMember;
        counts.invalid = value.invalid;
        counts.domainReject = value.domainReject;
        counts.workerOverload = value.workerOverload;
        counts.malformedReceipt = value.malformedReceipt;
        counts.callbacksPending = value.callbacksPending;
        counts.peakPending = value.peakPending;
        counts.auditOverflow = value.auditOverflow;
        counts.unresolved = value.unresolved;
        counts.generatorMissed = value.generatorMissed;
        counts.maxOfferLatenessNanos = value.maxOfferLatenessNanos;
        counts.lastOfferedMono = value.lastOfferedMono;
        counts.apiErrors = value.apiErrors;
        counts.completionErrors = value.completionErrors;
        counts.preAhFailures = value.preAhFailures;
        result.physicalCaptures = physicalCaptures.load(
            std::memory_order_acquire
        );
        result.peakPhysicalCaptures = peakCaptures.load(
            std::memory_order_acquire
        );
        result.liveSlots = audit.liveSlots();
        result.awaitingReceipts = audit.awaitingCount();
        result.peakSlots = peakSlots;
        result.peakAwaitingReceipts = peakAwaiting;
        result.pollTurns = turns;
        result.receiptLookups = lookups;
        result.unchangedSkips = skips;
        result.recordChanges = changes;
        result.exceptionalApiCalls = callExceptions;
        result.bracketSampleCount = bracketCount;
        result.bracketSampleSeen = bracketSeen;
        return result;
    }
    bool selected(const arena::lobby::ExecuteRequest& request
    ) const noexcept
    {
        if (!begun || !request.has_message() ||
            (!request.message().has_room_input_request() &&
             !request.message().has_room_ready_request()))
            return false;
        return request.player_id() == identity.player ||
               request.player_id() == otherPlayer ||
               (request.connection_id() ==
                    identity.externalConnection &&
                request.gateway_instance() ==
                    std::string_view(
                        identity.gateway.data(),
                        identity.gatewayLength
                    ));
    }
    HotAudit::Token prepare(const LobbyAuthority::RoomIngress& intent
    ) noexcept
    {
        HotAudit::Identity actual;
        actual.room = {identity.room.room, intent.actorIncarnation};
        actual.player = intent.player;
        actual.externalConnection = intent.externalConnection;
        actual.sessionEpoch = intent.sessionEpoch;
        actual.membershipEpoch = intent.membershipEpoch;
        actual.member = intent.player == otherPlayer ? 1 : 0;
        if (intent.gatewayInstance.size() <= actual.gateway.size())
        {
            actual.gatewayLength = static_cast<std::uint16_t>(
                intent.gatewayInstance.size()
            );
            std::copy(
                intent.gatewayInstance.begin(),
                intent.gatewayInstance.end(),
                actual.gateway.begin()
            );
        }
        auto token = audit.prepare(
            actual,
            intent.sequence,
            intent.dx,
            intent.dy
        );
        peakSlots = std::max<std::uint64_t>(
            peakSlots,
            audit.liveSlots()
        );
        return token;
    }
    void recordAdmissionTiming(
        bool accepted,
        std::int64_t admitted,
        std::int64_t owner,
        std::int64_t before,
        std::int64_t after,
        std::int64_t handedOff
    ) noexcept
    {
        if (admitted < hotNanos(start) ||
            handedOff >= hotNanos(end) || admitted > owner ||
            owner > before || before > after || after > handedOff)
            return;
        auto& timing = admissionTimings[accepted];
        const std::array elapsed{
            owner - admitted,
            before - owner,
            after - before,
            handedOff - after};
        for (std::size_t stage = 0; stage < elapsed.size(); ++stage)
        {
            timing.stages[stage].record(
                std::chrono::nanoseconds(elapsed[stage])
            );
            auto& total = timing.totalNanos[stage];
            const auto amount = static_cast<std::uint64_t>(
                elapsed[stage]
            );
            total += std::min(amount, UINT64_MAX - total);
        }
    }
    void logAdmissionTimings() const noexcept
    {
        constexpr std::array names{
            "owner_queue",
            "prepare",
            "authority_call",
            "decision_handoff"};
        try
        {
            for (std::size_t outcome = 0;
                 outcome < admissionTimings.size();
                 ++outcome)
            {
                const auto& timing = admissionTimings[outcome];
                for (std::size_t stage = 0; stage < names.size();
                     ++stage)
                {
                    const auto& value = timing.stages[stage];
                    spdlog::info(
                        "event=hot_offer_timing outcome={} stage={} "
                        "samples={} "
                        "total_ns={} max_ns={} within_1ms={} "
                        "within_5ms={}",
                        outcome ? "accepted" : "rejected",
                        names[stage],
                        value.count,
                        timing.totalNanos[stage],
                        value.maxNanos,
                        value.buckets[0],
                        value.buckets[0] + value.buckets[1]
                    );
                }
            }
        }
        catch (...)
        {
        }
    }
    void recordBracket(
        std::uint64_t sequence,
        std::int64_t before,
        std::int64_t after
    ) noexcept
    {
        std::size_t index = bracketSamples.size();
        if (sequence && sequence <= 64)
            index = static_cast<std::size_t>(sequence - 1);
        else if (sequence >= HotAudit::offers - 63 && sequence <= HotAudit::offers)
            index = static_cast<std::size_t>(
                64 + sequence - (HotAudit::offers - 63)
            );
        if (index == bracketSamples.size())
            return;
        const auto mask = std::uint64_t{1} << (index % 64);
        if (bracketSeen[index / 64] & mask)
        {
            audit.exception();
            return;
        }
        bracketSeen[index / 64] |= mask;
        ++bracketCount;
        const auto origin = std::chrono::duration_cast<
                                std::chrono::nanoseconds>(
                                start.time_since_epoch()
        )
                                .count();
        bracketSamples[index] = {
            origin + static_cast<std::int64_t>(sequence - 1) *
                         HotAudit::periodNanos,
            before,
            after};
    }
    void committed(
        HotAudit::Token token,
        const std::expected<
            LobbyAuthority::IngressCommit,
            LobbyAuthority::Error>& value
    ) noexcept
    {
        if (!value)
        {
            audit.completeIngress(
                token,
                {HotAudit::Completion::Failed, value.error()}
            );
            return;
        }
        if (!value->commit.reply)
        {
            audit.completeIngress(
                token,
                {HotAudit::Completion::IngressRejected}
            );
            return;
        }
        audit.completeIngress(
            token,
            {HotAudit::Completion::WalAdmitted,
             LobbyAuthority::Error::InvalidState,
             value->receipt ? value->receipt->room : RoomIdentity{},
             value->receipt ? value->receipt->sequence : 0}
        );
        peakAwaiting = std::max<std::uint64_t>(
            peakAwaiting,
            audit.awaitingCount()
        );
    }
    HotAudit::Receipt classify(const RoomReceipt& receipt)
    {
        if (!receipt.applied)
            return HotAudit::Receipt::Pending;
        if (receipt.response.size() > 32 * 1024 ||
            !decoded.ParseFromString(receipt.response))
            return HotAudit::Receipt::Malformed;
        if (decoded.has_room_input_response())
        {
            switch (decoded.room_input_response().result())
            {
            case wire::ROOM_INPUT_APPLIED:
                return HotAudit::Receipt::Applied;
            case wire::ROOM_INPUT_GAP:
                return HotAudit::Receipt::Gap;
            case wire::ROOM_INPUT_DUPLICATE:
                return HotAudit::Receipt::Duplicate;
            case wire::ROOM_INPUT_STALE:
                return HotAudit::Receipt::Stale;
            case wire::ROOM_INPUT_CONFLICT:
                return HotAudit::Receipt::Conflict;
            case wire::ROOM_INPUT_NOT_MEMBER:
                return HotAudit::Receipt::NotMember;
            case wire::ROOM_INPUT_INVALID:
                return HotAudit::Receipt::Invalid;
            case wire::ROOM_INPUT_MOVEMENT_LIMIT:
            case wire::ROOM_INPUT_DASH_COOLDOWN:
            case wire::ROOM_INPUT_DASH_DEPLETED:
                return HotAudit::Receipt::DomainReject;
            default:
                return HotAudit::Receipt::Malformed;
            }
        }
        if (decoded.has_error())
            return decoded.error().code() == wire::ERR_UNAVAILABLE
                       ? HotAudit::Receipt::WorkerOverload
                       : HotAudit::Receipt::DomainReject;
        return HotAudit::Receipt::Malformed;
    }
    /** @brief Scans bounded independent WAL selectors, never public
     * Job state. */
    void poll(
        const std::shared_ptr<const Snapshot>& snapshot,
        std::size_t budget
    ) noexcept
    {
        if (!begun || finalized || !snapshot ||
            !snapshot->directory || !audit.awaitingCount())
            return;
        try
        {
            add(turns, audit);
            auto current = snapshot->directory->weakRecord(
                identity.room
            );
            const bool changed = record.owner_before(current) ||
                                 current.owner_before(record);
            const auto wal = audit.counts().walAdmitted;
            if (changed || wal != lastWal)
            {
                if (changed)
                    add(changes, audit);
                record = current;
                lastWal = wal;
                sweep.begin(audit.awaitingCount());
            }
            if (!sweep.pending())
            {
                add(skips, audit);
                return;
            }
            const auto* route = snapshot->directory->find(
                identity.room
            );
            for (std::size_t checked = 0;
                 checked < budget && sweep.pending() &&
                 audit.awaitingCount();
                 ++checked)
            {
                const auto position = sweep.next(audit.awaitingCount()
                );
                const auto selected = position
                                          ? audit.awaiting(*position)
                                          : std::nullopt;
                if (!selected)
                {
                    audit.exception();
                    return;
                }
                auto result = HotAudit::Receipt::Missing;
                if (route)
                {
                    std::array<char, 20> digits{};
                    const auto encoded = std::to_chars(
                        digits.data(),
                        digits.data() + digits.size(),
                        selected->operationSequence
                    );
                    if (encoded.ec != std::errc{})
                    {
                        audit.exception();
                        return;
                    }
                    key.assign(
                        digits.data(),
                        static_cast<std::size_t>(
                            encoded.ptr - digits.data()
                        )
                    );
                    const auto found = route->receipts.find(key);
                    add(lookups, audit);
                    if (found != route->receipts.end())
                    {
                        if (found->second.sequence !=
                            selected->operationSequence)
                        {
                            audit.exception();
                            return;
                        }
                        result = classify(found->second);
                    }
                }
                const auto count = audit.awaitingCount();
                audit.observeReceipt(
                    selected->token,
                    selected->room,
                    selected->operationSequence,
                    result
                );
                sweep.observed(count, audit.awaitingCount());
            }
        }
        catch (...)
        {
            audit.exception(
            ); // Observation must not fail business polling.
        }
    }
    void finalize(const LobbyAuthority::Stats& source) noexcept
    {
        if (!begun || finalized ||
            physicalCaptures.load(std::memory_order_acquire) ||
            !source.stopped || source.writeInFlight ||
            source.pending || source.roomPending ||
            !source.journal.closed || !source.journal.writerStopped ||
            source.journal.pending ||
            source.journal.deliveryFailures ||
            source.journal.reclaimPending)
            return;
        walClosed = true;
        if (captureOverflow.load(std::memory_order_acquire))
            audit.exception();
        audit.producerDone();
        audit.stop();
        audit.finalize(true);
        finalized = true;
        logAdmissionTimings();
        const auto view = audit.exportFinal();
        if (!view)
            return;
        report.emplace(HotOfferReport{
            status(),
            identity,
            view->uniqueness,
            view->offersPer10ms,
            view->apiAcceptedPer10ms,
            bracketSamples});
        // The alias borrows inline arrays, never parser/key/route
        // state.
        {
            wire::Envelope retired;
            decoded.Swap(&retired);
        }
        std::string{}.swap(key);
        record.reset();
        reportReady.store(true, std::memory_order_release);
    }
};
static_assert(sizeof(HotOfferReport) <= 1024);
// Layout only: parser, allocator, commands and framework tails
// require accounting.
static_assert(sizeof(HotOfferControl) < 1024 * 1024);

/** @brief Counts every physical completion copy, including its
 * destructor tail. It owns no Service. Declaring it first makes
 * charged callback payloads die before this lease releases; no owner
 * post or audit mutation occurs here.
 */
struct HotCaptureLease
{
    std::shared_ptr<HotOfferControl> control;
    HotCaptureLease() = default;
    explicit HotCaptureLease(std::shared_ptr<HotOfferControl> value
    ) noexcept
        : control(std::move(value))
    {
        acquire();
    }
    HotCaptureLease(const HotCaptureLease& other) noexcept
        : control(other.control)
    {
        acquire();
    }
    HotCaptureLease(HotCaptureLease&& other) noexcept
        : control(std::move(other.control))
    {
    }
    HotCaptureLease& operator=(const HotCaptureLease&) = delete;
    HotCaptureLease& operator=(HotCaptureLease&&) = delete;
    ~HotCaptureLease()
    {
        if (control)
            control->physicalCaptures.fetch_sub(
                1,
                std::memory_order_release
            );
    }

private:
    void acquire() noexcept
    {
        if (!control)
            return;
        auto previous = control->physicalCaptures.load(
            std::memory_order_relaxed
        );
        while (previous != UINT64_MAX &&
               !control->physicalCaptures.compare_exchange_weak(
                   previous,
                   previous + 1,
                   std::memory_order_acq_rel,
                   std::memory_order_relaxed
               ))
        {
        }
        if (previous == UINT64_MAX)
        {
            control->captureOverflow.store(
                true,
                std::memory_order_release
            );
            control.reset();
            return;
        }
        const auto current = previous + 1;
        auto peak = control->peakCaptures.load(
            std::memory_order_relaxed
        );
        while (peak < current &&
               !control->peakCaptures.compare_exchange_weak(
                   peak,
                   current,
                   std::memory_order_release,
                   std::memory_order_relaxed
               ))
        {
        }
    }
};

struct HotPrepared
{
    HotAudit::Identity identity;
    std::uint64_t otherPlayer;
};
/** @brief Copies member0 from current Playing registry/transport
 * proof. */
std::optional<HotPrepared> prepareHotIdentity(
    const Snapshot& snapshot,
    RoomIdentity hot,
    std::int64_t now,
    std::int64_t wall
)
{
    const auto found = snapshot.roomImages.find(hot);
    if (!snapshot.directory || found == snapshot.roomImages.end() ||
        !found->second->managed ||
        found->second->managed->phase !=
            service::room::RuntimePhase::Playing ||
        found->second->actor.incarnation != hot.incarnation)
        return std::nullopt;
    const auto* route = snapshot.directory->find(hot);
    if (!route || route->lifecycle != RoomRouteLifecycle::Active)
        return std::nullopt;
    const auto& members = found->second->managed->allocation.members;
    const auto& member = members[0];
    const auto entry = std::find_if(
        snapshot.core.registry.entries.begin(),
        snapshot.core.registry.entries.end(),
        [&](const auto& value)
        { return value.snapshot.playerId == member.playerId; }
    );
    if (entry == snapshot.core.registry.entries.end() ||
        entry->snapshot.presence != Presence::Online ||
        !entry->leaseValid || !entry->snapshot.roomId ||
        entry->snapshot.roomId->value() != hot.room ||
        entry->snapshot.sessionId != member.sessionId ||
        entry->snapshot.roomEpoch != member.epoch ||
        entry->binding.playerId != member.playerId ||
        entry->binding.epoch != entry->snapshot.epoch ||
        entry->binding.connectionId != entry->snapshot.connectionId)
        return std::nullopt;
    std::optional<HotPrepared> prepared;
    for (const auto& transport : snapshot.meta.transports())
    {
        if (transport.player_id() != member.playerId.value() ||
            transport.epoch() != entry->snapshot.epoch ||
            transport.handle() != entry->binding.connectionId)
            continue;
        if (prepared || transport.token_expires_at_unix() <= wall ||
            transport.lease_deadline_nanos() <= now)
            return std::nullopt;
        const auto identity = HotAudit::Identity::make(
            hot,
            member.playerId.value(),
            transport.connection_id(),
            entry->snapshot.epoch,
            member.epoch,
            transport.gateway_instance()
        );
        if (!identity)
            return std::nullopt;
        prepared.emplace(
            HotPrepared{*identity, members[1].playerId.value()}
        );
    }
    return prepared;
}

/** @brief Owns no Service or snapshot; the nested Authority strand
 * also enters its parent Service strand before invoking this direct
 * observer. */
struct NormalAckControl
{
    detail::NormalAckObserver observer;
    std::optional<NormalAckReport> report;
    RoomIdentity hot{};
    const LobbyAuthority* source{nullptr};
    std::atomic<bool> pending{false}, reportReady{false};
    /// Admission holds pending exclusively across caller threads;
    /// epochs never wrap.
    std::uint64_t nextCommand{0};
    /// Old cancellation handles can only raise this fence, never
    /// cancel a later epoch.
    std::atomic<std::uint64_t> cancelledCommand{0};

    NormalAckStatus status() const noexcept
    {
        const auto value = observer.status();
        NormalAckStatus result;
        result.enabled = true;
        result.begun = value.begun;
        result.armed = value.armed;
        result.stopRequested = value.stopRequested;
        result.finalized = value.finalized;
        result.cohortComplete = value.cohortComplete;
        result.expectedCount = value.expectedCount;
        result.seen = value.seen;
        result.missing = value.missing;
        result.warmRooms = value.warmRooms;
        result.collectorErrors = value.collectorErrors;
        result.lifecycleErrors = value.lifecycleErrors;
        result.observerFailures = value.observerFailures;
        result.warmStart = value.warmStart;
        result.start = value.start;
        result.end = value.end;
        result.tailDeadline = value.tailDeadline;
        result.p99UpperNanos = value.p99UpperNanos;
        return result;
    }
    void finalize(const LobbyAuthority::Stats& authority) noexcept
    {
        // Journal.closed includes the writer, completion delivery and
        // snapshot reclamation. Logical cancellation/empty Service
        // jobs prove none of it.
        if (reportReady.load(std::memory_order_relaxed) ||
            !authority.stopped || authority.writeInFlight ||
            authority.pending || authority.roomPending ||
            !authority.journal.closed ||
            !authority.journal.writerStopped ||
            authority.journal.pending ||
            authority.journal.deliveryFailures ||
            authority.journal.reclaimPending ||
            !observer.finalize(
                authority.autoAckObservationFailures,
                true
            ))
            return;
        const auto view = observer.exportFinal();
        if (!view)
            return;
        report.emplace(NormalAckReport{
            status(),
            hot,
            true,
            view->bitmap,
            view->rows,
            *view->histogram});
        reportReady.store(true, std::memory_order_release);
    }
};
static_assert(sizeof(NormalAckControl) <= 512 * 1024);
static_assert(
    NormalAckManifest::expected == detail::NormalAckObserver::expected
);
static_assert(
    NormalAckManifest::bitmapWords ==
    detail::NormalAckObserver::bitmapWords
);
LobbyAuthority::Config observedAuthorityConfig(
    const LobbyService::Config& config,
    const std::shared_ptr<NormalAckControl>& control
)
{
    auto result = config.authority;
    if (control)
    {
        result.observeTimings = true;
        result.journal.observeTimings = true;
        result.onAutoAck =
            [control, previous = std::move(result.onAutoAck)](
                const LobbyAuthority::AutoAckObservation& event
            )
        {
            // No post, heap, I/O or lock; the source is bound on the
            // parent strand before begin(), and every callback enters
            // that strand.
            control->observer.observe(control->source, event);
            if (previous)
                previous(event);
        };
    }
    return result;
}
/** @brief Validates a dedicated exact cohort without retaining the
 * snapshot. */
bool normalAckManifestValid(
    const Snapshot& snapshot, const NormalAckManifest& manifest
) noexcept
{
    if (!snapshot.directory || snapshot.roomImages.size() !=
                                   NormalAckManifest::roomCount + 1)
        return false;
    std::array<RoomIdentity, NormalAckManifest::roomCount + 1>
        identities;
    std::copy(
        manifest.normal.begin(),
        manifest.normal.end(),
        identities.begin()
    );
    identities.back() = manifest.hot;
    std::sort(identities.begin(), identities.end());
    for (std::size_t index = 0; index != identities.size(); ++index)
    {
        const auto id = identities[index];
        if (!id.room || !id.incarnation ||
            (index && id == identities[index - 1]))
            return false;
        const auto* route = snapshot.directory->find(id);
        const auto found = snapshot.roomImages.find(id);
        if (!route || route->identity != id ||
            route->lifecycle != RoomRouteLifecycle::Active ||
            route->handoff || found == snapshot.roomImages.end() ||
            !found->second ||
            found->second->actor.roomId.value() != id.room ||
            found->second->actor.incarnation != id.incarnation ||
            !found->second->managed ||
            found->second->managed->phase !=
                service::room::RuntimePhase::Playing)
            return false;
    }
    return true;
}

/** @brief Constructs the unique archive before Authority queues
 * recovery. */
std::shared_ptr<ReplayArchiveStore> openArchive(
    boost::asio::any_io_executor executor,
    LobbyService::Config& config
)
{
    if (!config.archive)
        return {};
    if (config.authority.journal.directory.empty())
        throw std::invalid_argument(
            "archive requires a Lobby journal directory"
        );
    auto options = config.archive->store;
    if (options.directory.empty())
        options.directory = config.authority.journal.directory /
                            "archives";
    // Store itself creates and validates its private 0700 leaf and
    // lock. Only the parent must exist before its openat-based
    // constructor.
    std::filesystem::create_directories(
        std::filesystem::absolute(options.directory).parent_path()
    );
    auto store = std::make_shared<ReplayArchiveStore>(
        executor,
        std::move(options)
    );
    config.authority.archiveStore = store;
    return store;
}
ReplayArchiver::Config
archivePolicy(const LobbyService::Config& config)
{
    auto result = config.archive->archiver;
    result.now = config.authority.now;
    return result;
}

std::expected<arena::lobby::MigrationReply, rpc::Status>
migrationView(
    const std::shared_ptr<const Snapshot>& snapshot,
    RoomIdentity identity,
    std::uint64_t migration
)
{
    if (!snapshot || !snapshot->directory)
        return std::unexpected(rpc::UNAVAILABLE);
    const auto* route = snapshot->directory->find(identity);
    if (!route)
        return std::unexpected(rpc::NOT_FOUND);
    if (migration &&
        (!route->handoff || route->handoff->id != migration))
        return std::unexpected(rpc::CONFLICT);
    arena::lobby::MigrationReply reply;
    reply.set_version(1);
    reply.set_room_id(identity.room);
    reply.set_incarnation(identity.incarnation);
    reply.set_owner(route->owner);
    reply.set_owner_epoch(route->ownerEpoch);
    reply.set_physical_tick(route->image.tick);
    reply.set_logical_tick(route->image.logicalTick);
    reply.set_checksum(route->image.checksum);
    reply.set_cursor(route->image.cursor);
    reply.set_committed_revision(snapshot->revision);
    if (route->handoff)
    {
        const auto& handoff = *route->handoff;
        reply.set_migration_id(handoff.id);
        reply.set_source(handoff.source);
        reply.set_target(handoff.target);
        reply.set_source_epoch(handoff.sourceEpoch);
        reply.set_target_epoch(handoff.targetEpoch);
        reply.set_cutoff(handoff.cutoff);
        reply.set_deadline_nanos(handoff.deadline);
        reply.set_phase(
            static_cast<arena::lobby::MigrationReply::Phase>(
                static_cast<unsigned>(handoff.phase) + 1
            )
        );
    }
    return reply;
}

RoomCoordinator::Config
coordinatorConfig(const LobbyService::Config& config)
{
    RoomCoordinator::Config result;
    result.client = config.rooms;
    result.maxDataBytes = config.coordinatorDataBytes;
    result.maxBatchOverride = config.coordinatorBatch;
    result.policy.actor = config.authority.rooms.actor;
    result.policy.maxCommands = config.authority.rooms
                                    .maxPendingPerRoom;
    result.policy.battleDurationTicks = config.authority.rooms
                                            .battleDurationTicks;
    result.policy.readyTimeoutTicks = config.authority.rooms
                                          .readyTimeoutTicks;
    result.policy.resultRetentionNanos =
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            config.authority.rooms.resultRetention
        )
            .count();
    result.maxBatch = std::max<std::size_t>(
        1,
        std::min(
            detail::CapacityPlan::maxBatch,
            config.authority.directoryLimits.maxCommands / 2
        )
    );
    result.now = config.authority.now;
    result.wallNow = config.authority.wallNow;
    return result;
}
/** @brief Resolves a live physical caller without pruning the
 * committed view. */
const RegistryEntryCheckpoint* queryCaller(
    const Snapshot& snapshot,
    const arena::lobby::ExecuteRequest& request,
    Clock::time_point now,
    std::int64_t wall
)
{
    if (snapshot.core.registry.stopped || wall < 0)
        return nullptr;
    const auto index = transport(
        snapshot.meta,
        request.gateway_instance(),
        request.connection_id()
    );
    if (index < 0)
        return nullptr;
    const auto& binding = snapshot.meta.transports(index);
    const auto* entry = player(snapshot, request.player_id());
    if (!entry || binding.player_id() != request.player_id() ||
        binding.epoch() != request.session_epoch() ||
        binding.lease_deadline_nanos() <= nanos(now) ||
        binding.token_expires_at_unix() <= wall ||
        entry->expiresAt <= wall || !entry->leaseValid ||
        entry->snapshot.presence != Presence::Online ||
        entry->binding.playerId.value() != binding.player_id() ||
        entry->binding.connectionId != binding.handle() ||
        entry->binding.epoch != binding.epoch() ||
        entry->snapshot.connectionId != binding.handle() ||
        entry->snapshot.epoch != binding.epoch())
        return nullptr;
    return entry;
}
service::room::RuntimeAuthorization queryAuthorization(
    const Snapshot& snapshot,
    const RegistryEntryCheckpoint& entry,
    Clock::time_point now
)
{
    bool online = entry.snapshot.presence == Presence::Online &&
                  entry.leaseValid;
    if (online)
    {
        const auto binding = std::find_if(
            snapshot.meta.transports().begin(),
            snapshot.meta.transports().end(),
            [&](const auto& value)
            {
                return value.handle() == entry.binding.connectionId &&
                       value.player_id() ==
                           entry.snapshot.playerId.value() &&
                       value.epoch() == entry.snapshot.epoch;
            }
        );
        online = binding != snapshot.meta.transports().end() &&
                 binding->lease_deadline_nanos() > nanos(now);
    }
    return {
        {entry.snapshot.playerId,
         entry.snapshot.sessionId,
         entry.snapshot.roomEpoch},
        entry.snapshot.epoch,
        online ? entry.snapshot.connectionId : 0,
        online};
}
service::room::RuntimeCutoff queryContext(
    const Snapshot& snapshot,
    const RegistryEntryCheckpoint& caller,
    RoomIdentity room,
    Clock::time_point now,
    std::int64_t wall
)
{
    service::room::RuntimeCutoff result;
    result.nowNanos = nanos(now);
    for (const auto& entry : snapshot.core.registry.entries)
    {
        const auto& member = entry.snapshot;
        if (!member.roomId || member.roomId->value() != room.room ||
            entry.expiresAt <= wall ||
            (member.presence == Presence::Detached &&
             (!member.graceDeadline || now >= *member.graceDeadline)))
            continue;
        result.roster.push_back(
            queryAuthorization(snapshot, entry, now)
        );
    }
    result.currentAuthorizations.push_back(
        queryAuthorization(snapshot, caller, now)
    );
    return result;
}
/** @brief Waits for a real cutoff after membership or presence
 * changes. */
bool queryImageCurrent(
    const service::room::RuntimeImage& image,
    const service::room::RuntimeCutoff& context
)
{
    using Phase = service::room::RuntimePhase;
    if (image.managed && (image.managed->phase == Phase::Settling ||
                          image.managed->phase == Phase::Finished))
        return true;
    if (image.actor.players.size() != context.roster.size())
        return false;
    for (std::size_t i = 0; i < context.roster.size(); ++i)
        if (image.actor.players[i].member != context.roster[i].member)
            return false;
    if (image.managed)
        for (std::size_t i = 0;
             i < image.managed->allocation.members.size();
             ++i)
        {
            const auto& member = image.managed->allocation.members[i];
            const auto current = std::find_if(
                context.roster.begin(),
                context.roster.end(),
                [&](const auto& value)
                { return value.member == member; }
            );
            const bool online = current != context.roster.end() &&
                                current->online;
            if (image.managed->online[i] != online)
                return false;
        }
    return true;
}

/** @brief Constructs one immutable storage intent from the committed
 * managed cohort. */
arena::storage::SaveResultRequest
settlementRequest(const service::room::RuntimeManaged& match)
{
    arena::storage::SaveResultRequest request;
    auto* record = request.mutable_match();
    const auto& result = *match.result;
    record->set_match_id(result.matchId);
    record->set_room_id(result.roomId.value());
    record->set_state(
        result.reason == service::room::RuntimeReason::Completed
            ? "completed"
            : "aborted"
    );
    record->set_result_version(1);
    record->set_winner_player_id(result.winnerPlayerId);
    record->set_final_tick(result.finalTick);
    record->set_final_checksum(result.finalChecksum);
    record->set_finish_reason(
        result.reason == service::room::RuntimeReason::Completed
            ? "completed"
        : result.reason == service::room::RuntimeReason::ReadyTimeout
            ? "ready_timeout"
            : "member_unavailable"
    );
    record->set_created_unix_ms(result.createdUnixMs);
    record->set_started_unix_ms(result.startedUnixMs);
    record->set_finished_unix_ms(result.finishedUnixMs);
    for (std::size_t i = 0; i != match.allocation.members.size(); ++i)
    {
        const auto& member = match.allocation.members[i];
        const auto found = std::find_if(
            result.players.begin(),
            result.players.end(),
            [&](const auto& p)
            { return p.member.playerId == member.playerId; }
        );
        if (found == result.players.end())
            throw std::logic_error("incomplete settlement cohort");
        auto* p = record->add_participants();
        p->set_player_id(member.playerId.value());
        p->set_slot(static_cast<std::uint32_t>(i + 1));
        p->set_session_id(member.sessionId.value());
        p->set_membership_epoch(member.epoch);
        p->set_initial_mmr(match.allocation.initialMmr[i]);
        p->set_last_input_seq(found->sequence);
        p->set_final_x(found->x);
        p->set_final_y(found->y);
        p->set_last_dx(found->lastDx);
        p->set_last_dy(found->lastDy);
    }
    return request;
}
} // namespace

struct LobbyService::State : std::enable_shared_from_this<State>
{
    /** @brief Counts physical job ownership beyond map removal. */
    struct JobCredits
    {
        std::atomic<std::size_t> ordinary{0}, phased{0};
    };
    struct JobLoan
    {
        std::shared_ptr<JobCredits> credits;
        const bool phased;
        JobLoan(std::shared_ptr<JobCredits> owner, bool roomInput)
            : credits(std::move(owner))
            , phased(roomInput)
        {
            ++(phased ? credits->phased : credits->ordinary);
        }
        ~JobLoan()
        {
            --(phased ? credits->phased : credits->ordinary);
        }
    };
    struct Job
    {
        // Declared first: return job credit after every owned
        // capture.
        std::shared_ptr<JobLoan> physical;
        enum class Kind
        {
            Execute,
            Detach,
            Heartbeat
        } kind;
        std::uint64_t id{0};
        Context context;
        arena::lobby::ExecuteRequest execute;
        arena::lobby::DetachRequest detach;
        arena::lobby::HeartbeatRequest heartbeat;
        Completion<arena::lobby::ExecuteReply> executeComplete;
        Completion<arena::lobby::DetachReply> detachComplete;
        Completion<arena::lobby::HeartbeatReply> heartbeatComplete;
        std::atomic<int> cancelled{0};
        /// Optional hot-offer sample across the Lobby owner handoff.
        std::int64_t offerAdmittedNanos{0}, offerOwnerNanos{0};
        bool notified{false};
        arena::internal_rpc::Call child;
        LobbyAuthority::Cancellation transaction;
        std::uint64_t reserved{0};
        arena::auth::AuthenticateReply authenticated;
        std::string receiptKey;
        std::uint64_t proofEpoch{0};
        std::int64_t proofExpiry{0};
        bool receiptResume{false};
        std::uint64_t receiptEpoch{0}, receiptSession{0};
        std::uint32_t mmr{0};
        bool hasMmr{false};
        enum class RoomWait
        {
            None,
            Join,
            Match,
            Command,
            Query
        } roomWait{RoomWait::None};
        RoomIdentity room;
        std::string operationId;
        /// Owner-only start for the applied Ready receipt waiter.
        std::optional<Clock::time_point> readyWaitStarted;
        /// Owner-only identity of the image that could not yet
        /// project this query's roster. No old image is retained.
        std::weak_ptr<const service::room::RuntimeImage> queryImage;
        /// Frozen ticket fields from the first durable Status.
        std::unique_ptr<service::match::TicketSnapshot> waitingStatus;
        /// Owner-only membership in the weak publication index.
        bool publicationWatched{false};
        std::vector<std::uint64_t> revoked;
        ~Job()
        {
            if (execute.has_message() &&
                execute.message().has_login_request())
                arena::security::eraseSecret(
                    *execute.mutable_message()
                         ->mutable_login_request()
                         ->mutable_credential()
                );
            arena::security::eraseSecret(
                *authenticated.mutable_session_token()
            );
        }
    };
    State(
        boost::asio::any_io_executor executor,
        Config options,
        boost::asio::any_io_executor roomExecutor
    )
        : strand(boost::asio::make_strand(executor))
        , config(validated(std::move(options)))
        , jobCredits(
              config.reservedRoomInputJobs
                  ? std::make_shared<JobCredits>()
                  : nullptr
          )
        , auth(strand, config.auth)
        , storage(strand, config.storage)
        , archive(openArchive(strand, config))
        , normalAck(
              config.normalAckObservation
                  ? std::make_shared<NormalAckControl>()
                  : nullptr
          )
        , hotOffers(
              config.hotOfferObservation
                  ? std::make_shared<HotOfferControl>()
                  : nullptr
          )
        , authority(std::make_shared<LobbyAuthority>(
              strand, observedAuthorityConfig(config, normalAck)
          ))
        , coordinator(
              roomExecutor ? std::move(roomExecutor)
                           : boost::asio::any_io_executor(strand),
              authority,
              coordinatorConfig(config)
          )
        , timer(strand)
    {
        if (config.chatAudit)
            chat.emplace(
                RoomChat::Limits{},
                std::move(config.chatAudit)
            );
    }
    ~State()
    {
        arena::security::eraseSecret(config.auth.token);
        arena::security::eraseSecret(config.storage.token);
        arena::security::eraseSecret(config.rooms.token);
    }
    void start()
    {
        keepAlive = shared_from_this();
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    try
                    {
                        // No borrowed Authority exists until this
                        // posted owner has a strong Service State
                        // lifetime.
                        if (self->archive && !self->stopping.load())
                        {
                            self->archiver = std::make_unique<
                                ReplayArchiver>(
                                self->strand,
                                *self->authority,
                                self->archive,
                                archivePolicy(self->config)
                            );
                            self->archiveObserver.store(
                                self->archiver.get(),
                                std::memory_order_release
                            );
                        }
                    }
                    catch (...)
                    {
                        self->fatal = true;
                        self->stopping = true;
                        self->stopOwners();
                    }
                    if (!self->stopping.load())
                        self->subscribeRoomReplies();
                    self->poll();
                }
            );
        }
        catch (...)
        {
            // The initial post accepted nothing; Archiver has not
            // been constructed and cannot retain a borrowed
            // Authority.
            keepAlive.reset();
            throw;
        }
    }
    rpc::Status abandoned(const std::shared_ptr<Job>& job) const
    {
        const auto reason = job->cancelled.load();
        if (reason)
            return static_cast<rpc::Status>(reason);
        if (Clock::now() >= job->context.deadline)
            return rpc::DEADLINE_EXCEEDED;
        if (stopping.load())
            return rpc::CANCELLED;
        return rpc::OK;
    }
    void notify(const std::shared_ptr<Job>& job, rpc::Status status)
    {
        if (job->notified)
            return;
        job->notified = true;
        try
        {
            if (job->executeComplete)
                job->executeComplete(std::unexpected(status));
            else if (job->detachComplete)
                job->detachComplete(std::unexpected(status));
            else
                job->heartbeatComplete(std::unexpected(status));
        }
        catch (...)
        {
        }
        job->executeComplete = {};
        job->detachComplete = {};
        job->heartbeatComplete = {};
    }
    void retire(const std::shared_ptr<Job>& job, rpc::Status status)
    {
        if (status != rpc::OK)
            notify(job, status);
        unwatchRoomPublication(*job);
        std::lock_guard lock(mutex);
        if (job->readyWaitStarted)
        {
            auto& timing = status == rpc::OK ? readyWaitCompleted
                                             : readyWaitAbandoned;
            timing.record(Clock::now() - *job->readyWaitStarted);
            job->readyWaitStarted.reset();
        }
        jobs.erase(job->id);
        active = jobs.size();
    }
    template <class Reply>
    void done(const std::shared_ptr<Job>& job, Reply reply)
    {
        const auto status = abandoned(job);
        if (status != rpc::OK)
        {
            retire(job, status);
            return;
        }
        if (!job->notified)
        {
            job->notified = true;
            try
            {
                if constexpr (std::is_same_v<
                                  Reply,
                                  arena::lobby::ExecuteReply>)
                    job->executeComplete(std::move(reply));
                else if constexpr (std::is_same_v<
                                       Reply,
                                       arena::lobby::DetachReply>)
                    job->detachComplete(std::move(reply));
                else
                    job->heartbeatComplete(std::move(reply));
            }
            catch (...)
            {
            }
        }
        retire(job, rpc::OK);
    }
    template <class Function>
    auto guarded(const std::shared_ptr<Job>& job, Function function)
    {
        return [self = shared_from_this(),
                job,
                function = std::move(function)](auto result
               ) mutable noexcept
        {
            try
            {
                function(std::move(result));
            }
            catch (...)
            {
                self->retire(job, rpc::INTERNAL);
            }
        };
    }
    template <class Function> auto backgroundGuard(Function function)
    {
        return [self = shared_from_this(),
                function = std::move(function)](auto result
               ) mutable noexcept
        {
            try
            {
                function(std::move(result));
            }
            catch (...)
            {
                self->fatal = true;
                self->stopping = true;
                try
                {
                    self->beginStop();
                }
                catch (...)
                {
                }
                self->stopOwners();
            }
        };
    }
    std::size_t physicalJobs() const noexcept
    {
        return jobCredits ? jobCredits->ordinary.load() +
                                jobCredits->phased.load()
                          : active.load();
    }
    Admission admit(std::shared_ptr<Job> job)
    {
        const auto now = Clock::now();
        if (job->context.deadline <= now)
            return std::unexpected(rpc::DEADLINE_EXCEEDED);
        if (hotOffers && job->context.resultAdmission &&
            job->execute.message().has_room_input_request() &&
            job->execute.message().room_input_request().seq() % 257 ==
                1)
            job->offerAdmittedNanos = hotNanos(now);
        {
            std::lock_guard lock(mutex);
            if (stopping.load())
                return std::unexpected(rpc::UNAVAILABLE);
            const bool phased = jobCredits &&
                                job->context.resultAdmission &&
                                job->kind == Job::Kind::Execute &&
                                job->execute.message()
                                    .has_room_input_request();
            const bool full =
                jobCredits
                    ? (phased ? jobCredits->phased.load() >=
                                    config.reservedRoomInputJobs
                              : jobCredits->ordinary.load() >=
                                    config.maxJobs -
                                        config.reservedRoomInputJobs)
                    : jobs.size() >= config.maxJobs;
            if (full)
            {
                if (job->kind == Job::Kind::Execute &&
                    job->execute.message().has_room_input_request())
                {
                    // Writers already hold mutex; relaxed observation
                    // adds no synchronization to successful input.
                    const auto
                        count = roomInputServiceOverloaded.load(
                            std::memory_order_relaxed
                        );
                    if (count != UINT64_MAX)
                        roomInputServiceOverloaded.store(
                            count + 1,
                            std::memory_order_relaxed
                        );
                }
                return std::unexpected(rpc::OVERLOADED);
            }
            if (nextJob == UINT64_MAX)
                return std::unexpected(rpc::OVERLOADED);
            if (jobCredits)
                job->physical = std::make_shared<JobLoan>(
                    jobCredits,
                    phased
                );
            job->id = ++nextJob;
            jobs.emplace(job->id, job);
            active = jobs.size();
        }
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this(), job]
                {
                    if (job->offerAdmittedNanos)
                        job->offerOwnerNanos = hotNanos(Clock::now());
                    try
                    {
                        const auto status = self->abandoned(job);
                        if (status != rpc::OK)
                        {
                            if (self->hotOffers &&
                                self->hotOffers->selected(job->execute
                                ))
                                self->hotOffers->audit.preAhFailure(
                                    HotAudit::PreAhFailure::Rpc
                                );
                            self->retire(job, status);
                            return;
                        }
                        if (!self->authority->ready())
                        {
                            if (self->hotOffers &&
                                self->hotOffers->selected(job->execute
                                ))
                                self->hotOffers->audit.preAhFailure(
                                    HotAudit::PreAhFailure::Readiness
                                );
                            self->retire(job, rpc::UNAVAILABLE);
                            return;
                        }
                        if (job->kind == Job::Kind::Execute &&
                            job->execute.message().has_login_request(
                            ))
                            self->reserveLogin(job);
                        else if (
                            job->kind == Job::Kind::Execute &&
                            job->execute.message()
                                .has_match_join_request()
                        )
                            self->prepareMatch(job);
                        else if (
                            job->kind == Job::Kind::Execute &&
                            (job->execute.message()
                                 .has_room_snapshot_request() ||
                             job->execute.message()
                                 .has_room_status_request() ||
                             job->execute.message()
                                 .has_settlement_request())
                        )
                            self->readRoom(job);
                        else if (
                            job->kind == Job::Kind::Execute &&
                            (job->execute.message().has_chat_send_request() ||
                             job->execute.message().has_chat_poll_request()))
                            self->handleChat(job);
                        else
                            self->mutate(job);
                    }
                    catch (...)
                    {
                        self->retire(job, rpc::INTERNAL);
                    }
                }
            );
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            jobs.erase(job->id);
            active = jobs.size();
            return std::unexpected(rpc::OVERLOADED);
        }
        return Cancellation(
            [weak = weak_from_this(), held = std::weak_ptr<Job>(job)]
            {
                const auto job = held.lock();
                if (!job)
                    return;
                job->cancelled.store(rpc::CANCELLED);
                if (auto self = weak.lock())
                    try
                    {
                        boost::asio::post(
                            self->strand,
                            [self, job]
                            {
                                self->notify(job, rpc::CANCELLED);
                                job->child.cancel();
                                if (job->transaction)
                                    job->transaction();
                            }
                        );
                    }
                    catch (...)
                    {
                    }
            }
        );
    }
    struct NormalCommand
    {
        // First member is destroyed last, after the user callback and
        // payload. A reentrant callback therefore cannot admit a
        // second command yet.
        struct Loan
        {
            std::shared_ptr<NormalAckControl> control;
            ~Loan()
            {
                control->pending.store(
                    false,
                    std::memory_order_release
                );
            }
        } loan;
        enum class Kind
        {
            Arm,
            Status,
            Stop
        } kind;
        std::optional<NormalAckManifest> manifest;
        Completion<NormalAckStatus> complete;
        NormalCommand(
            std::shared_ptr<NormalAckControl> control,
            Kind operation,
            std::optional<NormalAckManifest> value,
            Completion<NormalAckStatus> callback
        ) noexcept
            : loan{std::move(control)}
            , kind(operation)
            , manifest(std::move(value))
            , complete(std::move(callback))
        {
        }
    };
    // Fixed payload bound only. Arbitrary caller std::function
    // captures and retained cancellation handles are not included in
    // a whole-heap claim.
    static_assert(
        sizeof(NormalAckControl) + sizeof(NormalCommand) <=
        detail::completeObserverHeapBudget
    );
    /** @brief Makes the entire completion payload credit-last, not a
     * nested guard. */
    struct HotIngressCompletion
    {
        HotCaptureLease lease;
        std::shared_ptr<State> self;
        std::shared_ptr<Job> job;
        HotAudit::Token token;
        void operator()(std::expected<
                        LobbyAuthority::IngressCommit,
                        LobbyAuthority::Error> result) noexcept
        {
            // AH is a nested strand of this Service owner; this runs
            // directly.
            self->hotOffers->committed(token, result);
            try
            {
                self->completeIngressBusiness(job, std::move(result));
            }
            catch (...)
            {
                try
                {
                    self->retire(job, rpc::INTERNAL);
                }
                catch (...)
                {
                }
            }
        }
    };
    std::optional<HotPrepared>
    prepareHotPair(const Snapshot& snapshot, RoomIdentity id) noexcept
    {
        try
        {
            if (config.authority.directoryLimits.maxOperationBytes >
                32 * 1024)
                return std::nullopt;
            auto value = prepareHotIdentity(
                snapshot,
                id,
                hotNanos(Clock::now()),
                config.authority.wallNow()
            );
            if (!value)
                return std::nullopt;
            hotOffers->key.reserve(20);
            if (hotOffers->key.capacity() > 64)
                return std::nullopt;
            return value;
        }
        catch (...)
        {
            return std::nullopt;
        }
    }
    bool beginHotPair(
        const HotPrepared& prepared, const NormalAckStatus& normal
    ) noexcept
    {
        auto& hot = *hotOffers;
        hot.begun = true;
        hot.start = normal.start;
        hot.end = normal.end;
        hot.identity.room = prepared.identity.room;
        hot.identity.player = prepared.identity.player;
        hot.identity.externalConnection = prepared.identity
                                              .externalConnection;
        hot.identity.sessionEpoch = prepared.identity.sessionEpoch;
        hot.identity.membershipEpoch = prepared.identity
                                           .membershipEpoch;
        hot.identity.gateway = prepared.identity.gateway;
        hot.identity.gatewayLength = prepared.identity.gatewayLength;
        hot.otherPlayer = prepared.otherPlayer;
        if (normal.end - normal.start != 60s ||
            !hot.audit
                 .begin(prepared.identity, hotNanos(normal.start)))
        {
            hot.audit.exception();
            hot.stopped = true;
            return false;
        }
        return true;
    }

    Admission normalCommand(
        NormalCommand::Kind kind,
        std::optional<NormalAckManifest> manifest,
        Completion<NormalAckStatus> complete
    )
    {
        if (!complete)
            return std::unexpected(rpc::INVALID_ARGUMENT);
        if (!normalAck || stopping.load(std::memory_order_acquire))
            return std::unexpected(rpc::UNAVAILABLE);
        bool idle = false;
        if (!normalAck->pending.compare_exchange_strong(
                idle,
                true,
                std::memory_order_acq_rel
            ))
            return std::unexpected(rpc::OVERLOADED);
        if (normalAck->nextCommand == UINT64_MAX)
        {
            normalAck->pending.store(
                false,
                std::memory_order_release
            );
            return std::unexpected(rpc::OVERLOADED);
        }
        const auto generation = ++normalAck->nextCommand;
        std::unique_ptr<NormalCommand> command;
        bool commandOwnsSlot = false;
        try
        {
            command = std::make_unique<NormalCommand>(
                normalAck,
                kind,
                std::move(manifest),
                std::move(complete)
            );
            commandOwnsSlot = true;
            // Construct cancellation before post so an allocation
            // failure cannot report rejected admission after a
            // command was already accepted.
            Cancellation cancellation =
                [weak = std::weak_ptr<NormalAckControl>(normalAck),
                 generation]
            {
                if (auto held = weak.lock())
                {
                    auto previous = held->cancelledCommand.load(
                        std::memory_order_relaxed
                    );
                    while (
                        previous < generation &&
                        !held->cancelledCommand.compare_exchange_weak(
                            previous,
                            generation,
                            std::memory_order_release,
                            std::memory_order_relaxed
                        )
                    )
                    {
                    }
                }
            };
            boost::asio::post(
                strand,
                [self = shared_from_this(),
                 command = std::move(command),
                 generation]
                {
                    Result<NormalAckStatus> result = std::unexpected(
                        rpc::UNAVAILABLE
                    );
                    if (self->normalAck->cancelledCommand.load(
                            std::memory_order_acquire
                        ) == generation)
                        result = std::unexpected(rpc::CANCELLED);
                    else if (!self->stopping.load(
                                 std::memory_order_acquire
                             ))
                    {
                        auto& control = *self->normalAck;
                        const auto progress = control.observer.status(
                        );
                        if (command->kind == NormalCommand::Kind::Arm)
                        {
                            const auto snapshot = self->authority
                                                      ->snapshot();
                            std::optional<HotPrepared> hotPrepared;
                            if (progress.begun ||
                                progress.stopRequested)
                                result = std::unexpected(rpc::CONFLICT
                                );
                            else if (!self->authority->ready() || !snapshot)
                                result = std::unexpected(
                                    rpc::UNAVAILABLE
                                );
                            else if (!command->manifest ||
                                 !normalAckManifestValid(*snapshot, *command->manifest))
                                result = std::unexpected(
                                    rpc::INVALID_ARGUMENT
                                );
                            else if (self->hotOffers &&
                                     !(hotPrepared = self->prepareHotPair(*snapshot, command->manifest->hot)))
                                result = std::unexpected(
                                    rpc::INVALID_ARGUMENT
                                );
                            else
                            {
                                control.source = self->authority.get(
                                );
                                control.hot = command->manifest->hot;
                                if (control.observer.begin(
                                        control.source,
                                        command->manifest->normal,
                                        command->manifest->hot
                                    ))
                                {
                                    if (self->hotOffers &&
                                        !self->beginHotPair(
                                            *hotPrepared,
                                            control.status()
                                        ))
                                        result = std::unexpected(
                                            rpc::INTERNAL
                                        );
                                    else
                                        result = control.status();
                                }
                                else
                                    result = std::unexpected(
                                        rpc::INTERNAL
                                    );
                            }
                        }
                        else
                        {
                            if (command->kind ==
                                NormalCommand::Kind::Stop)
                                control.observer.requestStop();
                            result = control.status();
                        }
                    }
                    try
                    {
                        command->complete(std::move(result));
                    }
                    catch (...)
                    {
                    }
                }
            );
            return std::move(cancellation);
        }
        catch (...)
        {
            if (!commandOwnsSlot)
                normalAck->pending.store(
                    false,
                    std::memory_order_release
                );
            return std::unexpected(rpc::OVERLOADED);
        }
    }
    void transact(
        const std::shared_ptr<Job>& job,
        LobbyAuthority::Mutation mutation,
        std::function<void(LobbyAuthority::CommitReply)> complete,
        bool tick = false
    )
    {
        const auto status = abandoned(job);
        if (status != rpc::OK)
        {
            retire(job, status);
            return;
        }
        auto checked = [job,
                        mutation = std::move(mutation
                        )](Work& work, Capture capture) mutable
        {
            if (job->cancelled.load() ||
                work.now >= job->context.deadline)
            {
                capture(std::unexpected(wire::ERR_TIMEOUT));
                return;
            }
            mutation(work, std::move(capture));
        };
        auto mode = tick ? LobbyAuthority::MutationMode::Tick
                         : LobbyAuthority::MutationMode::Control;
        if (!tick && job->kind == Job::Kind::Execute)
        {
            const auto& message = job->execute.message();
            if (message.has_match_status_request())
                mode = LobbyAuthority::MutationMode::MatchStatus;
            else if (message.has_match_join_request())
                mode = LobbyAuthority::MutationMode::MatchJoin;
        }
        LobbyAuthority::Completion committed = guarded(
            job,
            [self = shared_from_this(),
             job,
             complete = std::move(complete)](auto result) mutable
            {
                job->transaction = {};
                if (!result)
                {
                    self->retire(job, authorityError(result.error()));
                    return;
                }
                const auto status = self->abandoned(job);
                if (status != rpc::OK)
                {
                    self->retire(job, status);
                    return;
                }
                complete(std::move(*result));
            }
        );
        std::expected<
            LobbyAuthority::Cancellation,
            LobbyAuthority::Error>
            accepted;
        if (job->kind == Job::Kind::Heartbeat)
        {
            LobbyAuthority::HeartbeatIntent intent;
            intent.gatewayInstance = job->heartbeat.gateway_instance(
            );
            intent.connections.assign(
                job->heartbeat.connection_ids().begin(),
                job->heartbeat.connection_ids().end()
            );
            intent.transportLease = config.transportLease;
            accepted = authority->submitHeartbeat(
                std::move(intent),
                job->context.deadline,
                [job, committed = std::move(committed)](auto result
                ) mutable
                {
                    if (!result)
                        committed(std::unexpected(result.error()));
                    else
                    {
                        job->revoked = std::move(result->revoked);
                        committed(std::move(result->commit));
                    }
                },
                std::shared_ptr<const std::atomic<int>>(
                    job,
                    &job->cancelled
                )
            );
        }
        else
            accepted = authority->submitMutation(
                std::move(checked),
                job->context.deadline,
                std::move(committed),
                mode
            );
        if (!accepted)
        {
            retire(job, authorityError(accepted.error()));
            return;
        }
        job->transaction = std::move(*accepted);
    }
    void executeReply(
        const std::shared_ptr<Job>& job,
        LobbyAuthority::CommitReply committed
    )
    {
        arena::lobby::ExecuteReply reply;
        if (committed.reply)
            *reply.mutable_message() = std::move(*committed.reply);
        else
            *reply.mutable_message() = failure(
                job->execute.message().request_id(),
                committed.reply.error()
            );
        reply.mutable_message()->set_request_id(
            job->execute.message().request_id()
        );
        if (config.roomInputSignals &&
            job->execute.message().has_room_input_request())
            config.roomInputSignals->observe(
                job->execute.message().room_input_request(),
                reply.message()
            );
        reply.set_committed_revision(committed.committed->revision);
        const auto index = transport(
            committed.committed->meta,
            job->execute.gateway_instance(),
            job->execute.connection_id()
        );
        if (index >= 0)
        {
            const auto& binding = committed.committed->meta
                                      .transports(index);
            const auto* entry = player(
                *committed.committed,
                binding.player_id()
            );
            if (entry && entry->snapshot.epoch == binding.epoch())
            {
                auto* projection = reply.mutable_session();
                projection->set_player_id(binding.player_id());
                projection->set_epoch(binding.epoch());
                projection->set_expires_at_unix(
                    binding.token_expires_at_unix()
                );
                projection->set_session_id(
                    entry->snapshot.sessionId.value()
                );
            }
        }
        done(job, std::move(reply));
    }

    void handleChat(const std::shared_ptr<Job>&);
    void reserveLogin(const std::shared_ptr<Job>&);
    void authenticate(
        const std::shared_ptr<Job>&, std::string currentToken = {}
    );
    void afterIdentity(const std::shared_ptr<Job>&);
    void installLogin(const std::shared_ptr<Job>&);
    void prepareMatch(const std::shared_ptr<Job>&);
    void reject(const std::shared_ptr<Job>&, wire::ErrorCode);
    void
    completeIngressBusiness(const std::shared_ptr<Job>&, std::expected<LobbyAuthority::IngressCommit, LobbyAuthority::Error>);
    void ingress(const std::shared_ptr<Job>&);
    void mutate(const std::shared_ptr<Job>&);
    void poll();
    void pollRoom(
        const std::shared_ptr<Job>&, bool fromPublication = false
    );
    void pollMatchStatus(
        const std::shared_ptr<Job>&,
        const std::shared_ptr<const Snapshot>&,
        bool fromPublication
    );
    bool completeReleasedMatchStatus(
        const std::shared_ptr<Job>&,
        const std::shared_ptr<const Snapshot>&,
        const service::match::QueueEntryCheckpoint&,
        bool fromPublication
    );
    void subscribeRoomReplies() noexcept;
    void wakeRoomReplies() noexcept;
    void readRoom(
        const std::shared_ptr<Job>&, bool fromPublication = false
    );
    /** @brief Indexes an existing Input, Ready or Query job without
     * owning its lifetime; periodic polling remains the fallback.
     */
    void watchRoomPublication(const std::shared_ptr<Job>& job
    ) noexcept
    {
        if (!roomPublication || job->publicationWatched)
            return;
        try
        {
            roomPublicationWaiters.try_emplace(job->id, job);
            job->publicationWatched = true;
            hasRoomPublicationWaiters.store(
                true,
                std::memory_order_release
            );
        }
        catch (...)
        {
        }
    }
    void unwatchRoomPublication(Job& job) noexcept
    {
        if (!job.publicationWatched)
            return;
        job.publicationWatched = false;
        roomPublicationWaiters.erase(job.id);
        if (roomPublicationWaiters.empty())
            hasRoomPublicationWaiters.store(
                false,
                std::memory_order_release
            );
    }
    void probes();
    void reserveIds();
    void settlements();
    void sendSettlement(std::uint64_t, bool);
    void recordSettlement(
        std::uint64_t, rpc::Status, bool acknowledged = false
    );
    /** @brief Advances a monotonic drain barrier on the owner strand.
     */
    void drainArchive() noexcept
    {
        if (archiver)
            archiver->stop();
        // A physical manifest completion still borrows Authority.
        if (!archiver || archiver->stats().stopped)
            authority->stop();
        if (archive && authority->stats().stopped)
            archive->stop();
    }
    /** @brief Stops children without bypassing physical archive
     * publication. */
    void stopOwners() noexcept
    {
        if (auto cancel = std::exchange(roomPublication, {}))
            cancel();
        roomPublicationWaiters.clear();
        hasRoomPublicationWaiters.store(
            false,
            std::memory_order_release
        );
        try
        {
            auth.stop();
        }
        catch (...)
        {
        }
        try
        {
            storage.stop();
        }
        catch (...)
        {
        }
        coordinator.stop();
        drainArchive();
    }
    void beginStop()
    {
        if (stopApplied)
            return;
        stopApplied = true;
        if (normalAck)
            normalAck->observer.requestStop();
        if (hotOffers)
            hotOffers->stopped = true;
        std::vector<std::shared_ptr<Job>> pending;
        {
            std::lock_guard lock(mutex);
            for (const auto& [id, job] : jobs)
            {
                (void)id;
                pending.push_back(job);
            }
        }
        for (auto& job : pending)
        {
            job->cancelled.store(rpc::CANCELLED);
            notify(job, rpc::CANCELLED);
            try
            {
                job->child.cancel();
            }
            catch (...)
            {
            }
            try
            {
                if (job->transaction)
                    job->transaction();
            }
            catch (...)
            {
            }
        }
        stopOwners();
    }
    void stop()
    {
        if (stopping.exchange(true))
            return;
        try
        {
            boost::asio::post(
                strand,
                [self = shared_from_this()]
                {
                    try
                    {
                        self->beginStop();
                    }
                    catch (...)
                    {
                        self->fatal = true;
                        self->stopOwners();
                    }
                }
            );
        }
        catch (...)
        {
        } // The already armed owner poll observes stopping.
    }
    /// All mutable orchestration below is strand-owned unless atomic
    /// or mutex-protected.
    boost::asio::strand<boost::asio::any_io_executor> strand;
    Config config;
    std::optional<RoomChat> chat;
    const std::shared_ptr<JobCredits> jobCredits;
    AuthClient auth;
    StorageClient storage;
    /// Constructed before Authority, destroyed after it; shared by
    /// all archive users.
    std::shared_ptr<ReplayArchiveStore> archive;
    /// Shared by the ACK callback without owning this State or a
    /// snapshot.
    std::shared_ptr<NormalAckControl> normalAck;
    /// Fixed HOT audit arrays are independent of public Job lifetime.
    std::shared_ptr<HotOfferControl> hotOffers;
    const std::shared_ptr<LobbyAuthority> authority;
    RoomCoordinator coordinator;
    /// Opt-in read history, confined to the Lobby strand.
    RoomSnapshotSync roomSnapshotSync;
    /// Borrows the value member Authority until its physical pipeline
    /// stops.
    std::unique_ptr<ReplayArchiver> archiver;
    /// Published once after construction. Stats acquires this pointer
    /// while retaining State; the owner never resets Archiver early.
    std::atomic<const ReplayArchiver*> archiveObserver{nullptr};
    boost::asio::steady_timer timer;
    std::shared_ptr<State> keepAlive;
    std::mutex mutex;
    /// Updated on the service strand and copied under the job mutex.
    arena::persistence::DurationStats readyWaitCompleted,
        readyWaitAbandoned;
    std::map<std::uint64_t, std::shared_ptr<Job>> jobs;
    /// Ready, room Query and MatchStatus waiters; non-owning index
    /// bounded by the same admitted jobs.
    std::map<std::uint64_t, std::weak_ptr<Job>>
        roomPublicationWaiters;
    LobbyAuthority::Cancellation roomPublication;
    /// Cross-strand callback coalesces one wake without accessing
    /// jobs.
    std::atomic<bool> hasRoomPublicationWaiters{false},
        roomWakePosted{false};
    std::atomic<std::uint64_t> readyReceiptsOnPublication{0};
    std::atomic<std::uint64_t> roomInputsOnPublication{0};
    std::atomic<std::uint64_t> roomQueriesOnPublication{0},
        matchStatusesOnPublication{0};
    /// Only maxJobs refusals mutate this counter, under mutex.
    std::atomic<std::uint64_t> roomInputServiceOverloaded{0};
    std::uint64_t nextJob{0};
    std::atomic<std::size_t> active{0}, background{0};
    std::atomic<bool> stopping{false}, stopped{false}, fatal{false};
    /// One atomic value publishes result and configuration identity
    /// together; zero rejects readiness.
    std::atomic<std::uint64_t> authReadyVersion{0},
        storageReadyVersion{0};
    bool stopApplied{false};
    bool authProbe{false}, storageProbe{false}, idPending{false},
        settlementPending{false};
    Clock::time_point nextAuth{}, nextStorage{}, nextIds{};
    std::uint32_t idFailures{0};
};
void LobbyService::State::reserveLogin(const std::shared_ptr<Job>& job
)
{
    transact(
        job,
        [](Work& work, Capture capture)
        {
            if (work.meta.reserved_epoch() == UINT64_MAX)
            {
                capture(std::unexpected(wire::ERR_UNAVAILABLE));
                return;
            }
            work.meta.set_reserved_epoch(
                work.meta.reserved_epoch() + 1
            );
            auto reply = internalReply();
            reply.mutable_pong()->set_nonce(work.meta.reserved_epoch()
            );
            capture(std::move(reply));
        },
        [self = shared_from_this(), job](auto committed)
        {
            if (!committed.reply)
            {
                self->executeReply(job, std::move(committed));
                return;
            }
            job->reserved = committed.reply->pong().nonce();
            self->authenticate(job);
        }
    );
}
void LobbyService::State::authenticate(
    const std::shared_ptr<Job>& job, std::string currentToken
)
{
    const auto status = abandoned(job);
    if (status != rpc::OK)
    {
        arena::security::eraseSecret(currentToken);
        retire(job, status);
        return;
    }
    const bool renewing = !currentToken.empty();
    const auto expectedPlayer = job->authenticated.player_id();
    const auto& login = job->execute.message().login_request();
    arena::auth::AuthenticateRequest request;
    request.set_proposed_epoch(job->reserved);
    request.set_credential_kind(
        renewing || login.credential_kind() == wire::CREDENTIAL_JWT
            ? arena::auth::AuthenticateRequest::JWT
            : arena::auth::AuthenticateRequest::PASSWORD
    );
    if (renewing)
        request.set_credential(std::move(currentToken));
    else
    {
        request.set_account(login.account());
        request.set_credential(login.credential());
    }
    auto accepted = auth.authenticate(
        std::move(request),
        job->context,
        guarded(
            job,
            [self = shared_from_this(),
             job,
             renewing,
             expectedPlayer](auto result)
            {
                struct Cleanup
                {
                    AuthClient::Result& value;
                    ~Cleanup()
                    {
                        if (value)
                            arena::security::eraseSecret(
                                *value->mutable_session_token()
                            );
                    }
                } cleanup{result};
                job->child = {};
                const auto status = self->abandoned(job);
                if (status != rpc::OK)
                {
                    self->retire(job, status);
                    return;
                }
                if (!result)
                {
                    self->retire(job, result.error());
                    return;
                }
                if (renewing && result->player_id() != expectedPlayer)
                {
                    self->retire(job, rpc::INTERNAL);
                    return;
                }
                arena::security::eraseSecret(
                    *job->authenticated.mutable_session_token()
                );
                job->authenticated = std::move(*result);
                if (renewing)
                {
                    self->installLogin(job);
                    return;
                }
                job->proofEpoch = job->authenticated.previous_epoch();
                job->proofExpiry = job->authenticated
                                       .previous_expires_at_unix();
                arena::security::eraseSecret(
                    *job->execute.mutable_message()
                         ->mutable_login_request()
                         ->mutable_credential()
                );
                self->afterIdentity(job);
            }
        )
    );
    if (!accepted)
    {
        retire(job, accepted.error());
        return;
    }
    job->child = std::move(*accepted);
}
void LobbyService::State::afterIdentity(
    const std::shared_ptr<Job>& job
)
{
    arena::storage::PlayerGetRequest request;
    request.set_player_id(job->authenticated.player_id());
    auto accepted = storage.player(
        std::move(request),
        job->context,
        guarded(
            job,
            [self = shared_from_this(), job](auto result)
            {
                job->child = {};
                const auto status = self->abandoned(job);
                if (status != rpc::OK)
                {
                    self->retire(job, status);
                    return;
                }
                if (!result)
                {
                    self->retire(job, result.error());
                    return;
                }
                const auto& login = job->execute.message()
                                        .login_request();
                job->receiptKey =
                    "login/" +
                    std::to_string(job->authenticated.player_id()) +
                    "/" +
                    (login.operation_key().empty()
                         ? job->execute.gateway_instance() + "/" +
                               std::to_string(
                                   job->execute.connection_id()
                               ) +
                               "/" +
                               std::to_string(
                                   job->execute.message().request_id()
                               )
                         : login.operation_key());
                const auto snapshot = self->authority->snapshot();
                const auto index = receipt(
                    snapshot->meta,
                    job->receiptKey
                );
                if (index < 0)
                {
                    self->installLogin(job);
                    return;
                }
                const auto& saved = snapshot->meta.receipts(index);
                if (saved.expires_nanos() <=
                    nanos(self->config.authority.now()))
                {
                    // The candidate rechecks its frozen cutoff.
                    // Expired receipts never supply a bearer token
                    // for a second Auth call.
                    self->installLogin(job);
                    return;
                }
                const auto* current = player(
                    *snapshot,
                    job->authenticated.player_id()
                );
                if (saved.credential_kind() !=
                        static_cast<std::uint32_t>(
                            login.credential_kind()
                        ) ||
                    saved.account() != login.account() ||
                    saved.prior_epoch() != job->proofEpoch ||
                    saved.prior_expires_at_unix() !=
                        job->proofExpiry ||
                    !current ||
                    current->snapshot.epoch != saved.epoch() ||
                    current->snapshot.sessionId.value() !=
                        saved.session_id())
                {
                    self->reject(job, wire::ERR_UNAUTHENTICATED);
                    return;
                }
                const auto physical = transport(
                    snapshot->meta,
                    job->execute.gateway_instance(),
                    job->execute.connection_id()
                );
                if (physical >= 0 &&
                    snapshot->meta.transports(physical).player_id() ==
                        saved.player_id() &&
                    snapshot->meta.transports(physical).epoch() ==
                        saved.epoch())
                {
                    self->installLogin(job);
                    return;
                }
                Envelope original;
                if (!original.ParseFromString(saved.reply()) ||
                    !original.has_login_response() ||
                    !original.login_response().accepted() ||
                    original.login_response().player_id() !=
                        saved.player_id() ||
                    original.login_response().session_id() !=
                        saved.session_id() ||
                    original.login_response().session_epoch() !=
                        saved.epoch() ||
                    original.login_response().session_token().empty(
                    ) ||
                    original.login_response().session_token().size() >
                        4096)
                {
                    self->retire(job, rpc::INTERNAL);
                    return;
                }
                job->receiptResume = true;
                job->receiptEpoch = saved.epoch();
                job->receiptSession = saved.session_id();
                auto token = std::move(
                    *original.mutable_login_response()
                         ->mutable_session_token()
                );
                self->authenticate(job, std::move(token));
            }
        )
    );
    if (!accepted)
    {
        retire(job, accepted.error());
        return;
    }
    job->child = std::move(*accepted);
}
void LobbyService::State::installLogin(const std::shared_ptr<Job>& job
)
{
    const auto lease = config.transportLease;
    const auto retention = config.receiptRetention;
    const auto capacity = config.authority.maxReceipts;
    transact(
        job,
        [job, lease, retention, capacity](Work& work, Capture capture)
        {
            const auto& login = job->execute.message().login_request(
            );
            const auto id = job->authenticated.player_id();
            const auto savedIndex = receipt(
                work.meta,
                job->receiptKey
            );
            const auto current = work.online->snapshot(
                arena::domain::PlayerId{id}
            );
            if (savedIndex >= 0)
            {
                const auto& saved = work.meta.receipts(savedIndex);
                if (saved.expires_nanos() <= nanos(work.now))
                {
                    capture(std::unexpected(wire::ERR_UNAUTHENTICATED)
                    );
                    return;
                }
                if (saved.player_id() != id ||
                    saved.credential_kind() !=
                        static_cast<std::uint32_t>(
                            login.credential_kind()
                        ) ||
                    saved.account() != login.account() ||
                    saved.prior_epoch() != job->proofEpoch ||
                    saved.prior_expires_at_unix() !=
                        job->proofExpiry ||
                    !current || current->epoch != saved.epoch() ||
                    current->sessionId.value() != saved.session_id())
                {
                    capture(std::unexpected(wire::ERR_UNAUTHENTICATED)
                    );
                    return;
                }
                const auto physical = transport(
                    work.meta,
                    job->execute.gateway_instance(),
                    job->execute.connection_id()
                );
                if (!job->receiptResume && physical >= 0 &&
                    work.meta.transports(physical).player_id() ==
                        id &&
                    work.meta.transports(physical).epoch() ==
                        saved.epoch())
                {
                    Envelope previous;
                    if (!previous.ParseFromString(saved.reply()) ||
                        !previous.has_login_response() ||
                        !previous.login_response().accepted() ||
                        previous.login_response().player_id() != id ||
                        previous.login_response().session_epoch() !=
                            saved.epoch() ||
                        previous.login_response().session_id() !=
                            saved.session_id())
                    {
                        capture(std::unexpected(wire::ERR_INTERNAL));
                        return;
                    }
                    work.meta.mutable_transports(physical)
                        ->set_lease_deadline_nanos(
                            expiry(work.now, lease)
                        );
                    previous.set_request_id(
                        job->execute.message().request_id()
                    );
                    capture(std::move(previous));
                    return;
                }
                if (!job->receiptResume ||
                    saved.epoch() != job->receiptEpoch ||
                    saved.session_id() != job->receiptSession ||
                    job->authenticated.previous_epoch() !=
                        current->epoch)
                {
                    capture(std::unexpected(wire::ERR_UNAUTHENTICATED)
                    );
                    return;
                }
            }
            else if (job->receiptResume)
            {
                capture(std::unexpected(wire::ERR_UNAUTHENTICATED));
                return;
            }
            else if (static_cast<std::size_t>(work.meta.receipts_size()) >= capacity)
            {
                capture(std::unexpected(wire::ERR_TOO_MANY_REQUESTS));
                return;
            }
            if (work.meta.transport_high_water() == UINT64_MAX)
            {
                capture(std::unexpected(wire::ERR_UNAVAILABLE));
                return;
            }
            const auto handle = work.meta.transport_high_water() + 1;
            std::optional<service::auth::TokenClaims> resume;
            if (job->receiptResume ||
                login.credential_kind() == wire::CREDENTIAL_JWT)
                resume = service::auth::TokenClaims{
                    arena::domain::PlayerId{id},
                    job->authenticated.previous_epoch(),
                    job->authenticated.previous_expires_at_unix()};
            service::auth::IssuedToken signedCandidate{
                job->authenticated.session_token(),
                {arena::domain::PlayerId{id},
                 job->authenticated.epoch(),
                 job->authenticated.expires_at_unix()}};
            auto installed = work.online->installVerified(
                std::move(signedCandidate),
                handle,
                resume,
                work.leaseClock(),
                work.kickFactory()(SessionBinding{
                    arena::domain::PlayerId{id},
                    handle,
                    job->authenticated.epoch()})
            );
            if (!installed)
            {
                capture(std::unexpected(
                    installed.error() ==
                            service::auth::AuthError::Unavailable
                        ? wire::ERR_UNAVAILABLE
                        : wire::ERR_UNAUTHENTICATED
                ));
                return;
            }
            work.meta.set_transport_high_water(handle);
            for (int i = work.meta.transports_size(); i-- > 0;)
            {
                const auto previous = work.meta.transports(i);
                const bool
                    physical = previous.gateway_instance() ==
                                   job->execute.gateway_instance() &&
                               previous.connection_id() ==
                                   job->execute.connection_id();
                if (previous.player_id() == id || physical)
                {
                    if (physical && previous.player_id() != id)
                        work.online->detach(
                            {arena::domain::PlayerId{
                                 previous.player_id()},
                             previous.handle(),
                             previous.epoch()}
                        );
                    work.meta.mutable_transports()->DeleteSubrange(
                        i,
                        1
                    );
                }
            }
            auto* binding = work.meta.add_transports();
            binding->set_gateway_instance(
                job->execute.gateway_instance()
            );
            binding->set_connection_id(job->execute.connection_id());
            binding->set_handle(handle);
            binding->set_player_id(id);
            binding->set_epoch(installed->snapshot.epoch);
            binding->set_token_expires_at_unix(
                job->authenticated.expires_at_unix()
            );
            binding->set_lease_deadline_nanos(expiry(work.now, lease)
            );
            Envelope reply;
            reply.set_request_id(job->execute.message().request_id());
            reply.set_msg_id(wire::MSG_LOGIN_RESPONSE);
            auto* accepted = reply.mutable_login_response();
            accepted->set_accepted(true);
            accepted->set_session_token(installed->token);
            arena::security::eraseSecret(installed->token);
            accepted->set_player_id(id);
            accepted->set_session_epoch(installed->snapshot.epoch);
            accepted->set_session_id(
                installed->snapshot.sessionId.value()
            );
            accepted->set_room_id(
                installed->snapshot.roomId
                    ? installed->snapshot.roomId->value()
                    : 0
            );
            accepted->set_resumed(installed->resumed);
            auto* saved = savedIndex >= 0
                              ? work.meta.mutable_receipts(savedIndex)
                              : work.meta.add_receipts();
            if (savedIndex < 0)
                saved->set_expires_nanos(expiry(work.now, retention));
            saved->set_key(job->receiptKey);
            saved->set_method(wire::MSG_LOGIN_REQUEST);
            saved->set_request_fingerprint("login-v1");
            saved->set_player_id(id);
            saved->set_session_id(installed->snapshot.sessionId.value(
            ));
            saved->set_epoch(installed->snapshot.epoch);
            saved->set_prior_epoch(job->proofEpoch);
            saved->set_prior_expires_at_unix(job->proofExpiry);
            saved->set_credential_kind(
                static_cast<std::uint32_t>(login.credential_kind())
            );
            saved->set_account(login.account());
            reply.SerializeToString(saved->mutable_reply());
            capture(std::move(reply));
        },
        [self = shared_from_this(), job](auto committed)
        { self->executeReply(job, std::move(committed)); }
    );
}
void LobbyService::State::prepareMatch(const std::shared_ptr<Job>& job
)
{
    const auto snapshot = authority->snapshot();
    const auto& request = job->execute;
    const auto index = transport(
        snapshot->meta,
        request.gateway_instance(),
        request.connection_id()
    );
    if (index < 0 ||
        snapshot->meta.transports(index).player_id() !=
            request.player_id() ||
        snapshot->meta.transports(index).epoch() !=
            request.session_epoch())
    {
        reject(job, wire::ERR_UNAUTHENTICATED);
        return;
    }
    if (!request.message().match_join_request().join_key())
    {
        reject(job, wire::ERR_INVALID_REQUEST);
        return;
    }
    const auto* entry = player(*snapshot, request.player_id());
    if (!entry)
    {
        reject(job, wire::ERR_UNAUTHENTICATED);
        return;
    }
    const auto key = request.message().match_join_request().join_key(
    );
    const auto& tickets = snapshot->core.queue.entries;
    const bool replay = std::any_of(
        tickets.begin(),
        tickets.end(),
        [&](const auto& ticket)
        {
            return ticket.playerId.value() == request.player_id() &&
                   ticket.sessionId == entry->snapshot.sessionId &&
                   (ticket.joinKey == key || ticket.active);
        }
    );
    if (replay)
    {
        mutate(job);
        return;
    }
    arena::storage::PlayerGetRequest lookup;
    lookup.set_player_id(request.player_id());
    auto accepted = storage.player(
        std::move(lookup),
        job->context,
        guarded(
            job,
            [self = shared_from_this(), job](auto result)
            {
                job->child = {};
                const auto status = self->abandoned(job);
                if (status != rpc::OK)
                {
                    self->retire(job, status);
                    return;
                }
                if (!result)
                {
                    self->retire(job, result.error());
                    return;
                }
                job->mmr = result->player().mmr();
                job->hasMmr = true;
                self->mutate(job);
            }
        )
    );
    if (!accepted)
    {
        retire(job, accepted.error());
        return;
    }
    job->child = std::move(*accepted);
}
void LobbyService::State::reject(
    const std::shared_ptr<Job>& job, wire::ErrorCode code
)
{
    transact(
        job,
        [code](Work&, Capture capture)
        { capture(std::unexpected(code)); },
        [self = shared_from_this(), job](auto committed)
        { self->executeReply(job, std::move(committed)); }
    );
}
void LobbyService::State::completeIngressBusiness(
    const std::shared_ptr<Job>& job,
    std::expected<
        LobbyAuthority::IngressCommit,
        LobbyAuthority::Error> result
)
{
    job->transaction = {};
    if (!result)
    {
        retire(job, authorityError(result.error()));
        return;
    }
    const auto status = abandoned(job);
    if (status != rpc::OK)
    {
        retire(job, status);
        return;
    }
    auto committed = std::move(result->commit);
    if (committed.reply && result->receipt)
    {
        job->roomWait = Job::RoomWait::Command;
        job->room = result->receipt->room;
        job->operationId = std::to_string(result->receipt->sequence);
        if (job->execute.message().has_room_ready_request())
        {
            if (normalAck)
                job->readyWaitStarted = Clock::now();
        }
        // Both commands wait for their actual applied receipt.
        // Register before the immediate poll so an already-published
        // ACK is covered without a new timer or publication
        // subscriber.
        watchRoomPublication(job);
        coordinator.wake();
        pollRoom(job);
        return;
    }
    executeReply(job, std::move(committed));
}
void LobbyService::State::ingress(const std::shared_ptr<Job>& job)
{
    const auto selected = hotOffers &&
                          hotOffers->selected(job->execute);
    const auto status = abandoned(job);
    if (status != rpc::OK)
    {
        if (selected)
            hotOffers->audit.preAhFailure(HotAudit::PreAhFailure::Rpc
            );
        retire(job, status);
        return;
    }
    const auto& request = job->execute;
    const auto& message = request.message();
    LobbyAuthority::RoomIngress intent;
    intent.gatewayInstance = request.gateway_instance();
    intent.externalConnection = request.connection_id();
    intent.player = request.player_id();
    intent.sessionEpoch = request.session_epoch();
    intent.transportLease = config.transportLease;
    if (message.has_room_ready_request())
    {
        const auto& value = message.room_ready_request();
        intent.kind = LobbyAuthority::RoomIngress::Kind::Ready;
        intent.actorIncarnation = value.actor_incarnation();
        intent.membershipEpoch = value.membership_epoch();
        intent.ready = value.ready();
    }
    else
    {
        const auto& value = message.room_input_request();
        intent.kind = LobbyAuthority::RoomIngress::Kind::Input;
        intent.actorIncarnation = value.actor_incarnation();
        intent.membershipEpoch = value.membership_epoch();
        intent.sequence = value.seq();
        intent.dx = value.dx();
        intent.dy = value.dy();
        intent.dash = value.dash();
    }
    // Original cancellation alias and deadline are prepared before
    // the bracket.
    auto cancelled = std::shared_ptr<const std::atomic<int>>(
        job,
        &job->cancelled
    );
    const auto deadline = job->context.deadline;
    HotAudit::Token token;
    LobbyAuthority::IngressCompletion complete;
    if (selected)
    {
        token = hotOffers->prepare(intent);
        try
        {
            complete = HotIngressCompletion{
                HotCaptureLease{hotOffers},
                shared_from_this(),
                job,
                token};
        }
        catch (...)
        {
            // Losing audit correlation cannot gate the original
            // business call.
            hotOffers->audit.abandonBeforeCall(token);
            hotOffers->audit.exception();
        }
    }
    if (!complete)
        complete = guarded(
            job,
            [self = shared_from_this(), job](auto result)
            { self->completeIngressBusiness(job, std::move(result)); }
        );
    std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
        accepted;
    const auto before = selected ? hotNanos(Clock::now()) : 0;
    try
    {
        accepted = authority->submitIngress(
            std::move(intent),
            deadline,
            std::move(complete),
            std::move(cancelled),
            job->context.resultAdmission.get()
        );
    }
    catch (...)
    {
        if (selected)
        {
            // As in the original helper, an unreturned API result is
            // unknown, never a synthetic accepted/rejected result or
            // successful offer.
            HotOfferControl::add(
                hotOffers->callExceptions,
                hotOffers->audit
            );
            hotOffers->audit.abandonBeforeCall(token);
            hotOffers->audit.exception();
        }
        throw;
    }
    const auto after = selected ? hotNanos(Clock::now()) : 0;
    if (selected)
    {
        hotOffers->recordBracket(token.sequence, before, after);
        hotOffers->audit.finishOffer(
            token,
            before,
            after,
            accepted ? std::optional<LobbyAuthority::Error>{}
                     : std::optional<LobbyAuthority::Error>(
                           accepted.error()
                       )
        );
    }
    if (!accepted)
        retire(job, authorityError(accepted.error()));
    else
    {
        job->transaction = std::move(*accepted);
        if (const auto& admission = job->context.resultAdmission)
            admission->accepted();
    }
    if (selected && job->offerAdmittedNanos)
        hotOffers->recordAdmissionTiming(
            accepted.has_value(),
            job->offerAdmittedNanos,
            job->offerOwnerNanos,
            before,
            after,
            hotNanos(Clock::now())
        );
}

void LobbyService::State::mutate(const std::shared_ptr<Job>& job)
{
    if (job->kind == Job::Kind::Execute &&
        (job->execute.message().has_room_input_request() ||
         job->execute.message().has_room_ready_request()))
    {
        ingress(job);
        return;
    }
    const auto lease = config.transportLease;
    const auto limits = config.authority.directoryLimits;
    const auto maxRooms = config.authority.rooms.maxRooms;
    const auto movementPercent = job->kind == Job::Kind::Execute &&
                                         job->execute.message()
                                             .has_room_join_request()
                                     ? config.authority
                                           .currentRoomRollout()
                                           .movementPercent
                                     : 0;
    struct AdmissionValue
    {
        Job::RoomWait kind{Job::RoomWait::None};
        RoomIdentity room;
        std::uint64_t sequence{0};
        std::unique_ptr<service::match::TicketSnapshot> matchStatus;
    };
    auto admitted = std::make_shared<AdmissionValue>();
    const bool tick = job->kind == Job::Kind::Execute &&
                      static_cast<unsigned>(
                          job->execute.message().payload_case()
                      ) >= 50;
    transact(
        job,
        [job, lease, limits, admitted, maxRooms, movementPercent](
            Work& work,
            Capture capture
        )
        {
            // A cancelled peer can make Authority replay this
            // mutation from the previous committed snapshot.
            admitted->kind = Job::RoomWait::None;
            admitted->matchStatus.reset();
            if (job->kind == Job::Kind::Detach)
            {
                const auto& request = job->detach;
                const auto index = transport(
                    work.meta,
                    request.gateway_instance(),
                    request.connection_id()
                );
                if (index >= 0)
                {
                    const auto old = work.meta.transports(index);
                    if (old.player_id() == request.player_id() &&
                        old.epoch() == request.session_epoch())
                    {
                        work.online->detach(
                            {arena::domain::PlayerId{old.player_id()},
                             old.handle(),
                             old.epoch()}
                        );
                        work.meta.mutable_transports()
                            ->DeleteSubrange(index, 1);
                    }
                }
                capture(internalReply());
                return;
            }
            const auto& request = job->execute;
            const auto index = transport(
                work.meta,
                request.gateway_instance(),
                request.connection_id()
            );
            if (index < 0 ||
                work.meta.transports(index).player_id() !=
                    request.player_id() ||
                work.meta.transports(index).epoch() !=
                    request.session_epoch())
            {
                capture(std::unexpected(wire::ERR_UNAUTHENTICATED));
                return;
            }
            const auto binding = work.meta.transports(index);
            const SessionBinding session{
                arena::domain::PlayerId{binding.player_id()},
                binding.handle(),
                binding.epoch()};
            auto authorized = work.online->state(session);
            if (!authorized)
            {
                capture(std::unexpected(routeError(authorized.error())
                ));
                return;
            }
            work.meta.mutable_transports(index)
                ->set_lease_deadline_nanos(expiry(work.now, lease));
            const auto logical = authorized->session.sessionId;
            const auto& message = request.message();
            Envelope reply;
            reply.set_request_id(message.request_id());
            switch (message.payload_case())
            {
            case Envelope::kPing:
                reply.set_msg_id(wire::MSG_PONG);
                reply.mutable_pong()->set_nonce(message.ping().nonce()
                );
                capture(std::move(reply));
                return;
            case Envelope::kSessionStateRequest:
                reply.set_msg_id(wire::MSG_SESSION_STATE_RESPONSE);
                encodeState(
                    *authorized,
                    *reply.mutable_session_state_response()
                );
                capture(std::move(reply));
                return;
            case Envelope::kRoomJoinRequest:
            {
                if (!message.room_join_request().room_id())
                {
                    capture(std::unexpected(wire::ERR_INVALID_REQUEST)
                    );
                    return;
                }
                const auto roomId = message.room_join_request()
                                        .room_id();
                // Reject managed-room transitions before reserving a
                // worker.
                if ((roomId & (std::uint64_t{1} << 63)) ||
                    (authorized->session.roomId &&
                     work.online->managedRoom(
                         *authorized->session.roomId
                     )))
                {
                    capture(std::unexpected(wire::ERR_BUSINESS_FAILURE
                    ));
                    return;
                }
                const RoomRouteRecord* current = nullptr;
                for (const auto& [id, image] : work.base->roomImages)
                {
                    (void)image;
                    if (id.room != roomId)
                        continue;
                    const auto* route = work.base->directory->find(id
                    );
                    if (route && route->lifecycle ==
                                     RoomRouteLifecycle::Active)
                        current = route;
                }
                int pending = -1;
                for (int i = 0; i < work.meta.pending_rooms_size();
                     ++i)
                    if (work.meta.pending_rooms(i).room_id() ==
                        roomId)
                    {
                        pending = i;
                        break;
                    }
                if (!current)
                {
                    if (pending < 0)
                    {
                        if (work.meta.incarnation_high_water() ==
                                UINT64_MAX ||
                            work.base->roomImages.size() +
                                    work.legacyRooms.actors.size() +
                                    static_cast<std::size_t>(
                                        work.meta.pending_rooms_size()
                                    ) >=
                                maxRooms ||
                            work.base->directory->size() +
                                    static_cast<std::size_t>(
                                        work.meta.pending_rooms_size()
                                    ) >=
                                limits.maxRooms)
                        {
                            capture(
                                std::unexpected(wire::ERR_UNAVAILABLE)
                            );
                            return;
                        }
                        work.meta.set_incarnation_high_water(
                            work.meta.incarnation_high_water() + 1
                        );
                        auto* reservation = work.meta
                                                .add_pending_rooms();
                        reservation->set_room_id(roomId);
                        reservation->set_incarnation(
                            work.meta.incarnation_high_water()
                        );
                        reservation->set_match_id(0);
                        reservation->set_movement_burst(
                            LobbyAuthority::roomMovementBurst(
                                reservation->incarnation(),
                                movementPercent
                            )
                        );
                        reservation->set_created_unix_ms(
                            static_cast<std::uint64_t>(work.wallNow) *
                            1000
                        );
                        reservation->set_deadline_nanos(
                            expiry(work.now, 10s)
                        );
                    }
                    admitted->kind = Job::RoomWait::Join;
                    capture(internalReply());
                    return;
                }
                if (pending >= 0 &&
                    (work.meta.pending_rooms(pending).match_id() !=
                         0 ||
                     work.meta.pending_rooms(pending).deadline_nanos(
                     ) <= nanos(work.now)))
                {
                    capture(std::unexpected(wire::ERR_UNAVAILABLE));
                    return;
                }
                auto result = work.online->joinRoom(
                    session,
                    arena::domain::RoomId{roomId}
                );
                if (!result)
                {
                    capture(std::unexpected(routeError(result.error())
                    ));
                    return;
                }
                if (pending >= 0)
                    work.meta.mutable_pending_rooms()->DeleteSubrange(
                        pending,
                        1
                    );
                reply.set_msg_id(wire::MSG_ROOM_JOIN_RESPONSE);
                encodeState(
                    *result,
                    *reply.mutable_room_join_response()
                         ->mutable_state()
                );
                capture(std::move(reply));
                return;
            }
            case Envelope::kRoomLeaveRequest:
            {
                auto result = work.online->leaveRoom(session);
                if (!result)
                {
                    capture(std::unexpected(routeError(result.error())
                    ));
                    return;
                }
                reply.set_msg_id(wire::MSG_ROOM_LEAVE_RESPONSE);
                encodeState(
                    *result,
                    *reply.mutable_room_leave_response()
                         ->mutable_state()
                );
                capture(std::move(reply));
                return;
            }
            case Envelope::kMatchJoinRequest:
            {
                const auto key = message.match_join_request()
                                     .join_key();
                if (!key)
                {
                    capture(std::unexpected(wire::ERR_INVALID_REQUEST)
                    );
                    return;
                }
                const auto replay = work.queue->replay(
                    session.playerId,
                    logical,
                    key,
                    work.now
                );
                if (replay)
                {
                    reply.set_msg_id(wire::MSG_MATCH_JOIN_RESPONSE);
                    if (replay->state ==
                            service::match::TicketState::Assigned &&
                        !replay->roomId)
                    {
                        if (replay->active)
                        {
                            admitted->kind = Job::RoomWait::Match;
                            capture(internalReply());
                        }
                        else
                            capture(std::unexpected(
                                wire::ERR_BUSINESS_FAILURE
                            ));
                        return;
                    }
                    encodeTicket(
                        *replay,
                        *reply.mutable_match_join_response()
                             ->mutable_state()
                    );
                    capture(std::move(reply));
                    return;
                }
                if (!job->hasMmr)
                {
                    capture(std::unexpected(wire::ERR_UNAVAILABLE));
                    return;
                }
                const auto trace = arena::logging::readTraceId(
                    job->context.correlationId
                );
                auto result = work.queue->join(
                    session.playerId,
                    logical,
                    key,
                    job->mmr,
                    work.now,
                    trace.value_or(arena::logging::TraceId{}),
                    job->context.traceParent
                );
                if (!result)
                {
                    capture(std::unexpected(queueError(result.error())
                    ));
                    return;
                }
                reply.set_msg_id(wire::MSG_MATCH_JOIN_RESPONSE);
                if (result->state ==
                        service::match::TicketState::Assigned &&
                    !result->roomId)
                {
                    if (result->active)
                    {
                        admitted->kind = Job::RoomWait::Match;
                        capture(internalReply());
                    }
                    else
                        capture(std::unexpected(
                            wire::ERR_BUSINESS_FAILURE
                        ));
                    return;
                }
                encodeTicket(
                    *result,
                    *reply.mutable_match_join_response()
                         ->mutable_state()
                );
                capture(std::move(reply));
                return;
            }
            case Envelope::kMatchCancelRequest:
            case Envelope::kMatchStatusRequest:
            {
                const bool cancel = message.has_match_cancel_request(
                );
                const auto id = cancel
                                    ? message.match_cancel_request()
                                          .ticket_id()
                                    : message.match_status_request()
                                          .ticket_id();
                if (!id)
                {
                    capture(std::unexpected(wire::ERR_INVALID_REQUEST)
                    );
                    return;
                }
                auto result = cancel
                                  ? work.queue->cancel(
                                        session.playerId,
                                        logical,
                                        arena::domain::TicketId{id},
                                        work.now
                                    )
                                  : work.queue->status(
                                        session.playerId,
                                        logical,
                                        arena::domain::TicketId{id},
                                        work.now
                                    );
                if (!result)
                {
                    capture(std::unexpected(queueError(result.error())
                    ));
                    return;
                }
                reply.set_msg_id(
                    cancel ? wire::MSG_MATCH_CANCEL_RESPONSE
                           : wire::MSG_MATCH_STATUS_RESPONSE
                );
                if (result->state ==
                        service::match::TicketState::Assigned &&
                    !result->roomId)
                {
                    if (result->active)
                    {
                        admitted->kind = Job::RoomWait::Match;
                        if (!cancel)
                            admitted->matchStatus = std::make_unique<
                                service::match::TicketSnapshot>(
                                *result
                            );
                        capture(internalReply());
                    }
                    else
                        capture(std::unexpected(
                            wire::ERR_BUSINESS_FAILURE
                        ));
                    return;
                }
                encodeTicket(
                    *result,
                    cancel ? *reply.mutable_match_cancel_response()
                                  ->mutable_state()
                           : *reply.mutable_match_status_response()
                                  ->mutable_state()
                );
                capture(std::move(reply));
                return;
            }
            default:
                break;
            }
            capture(std::unexpected(wire::ERR_INVALID_REQUEST));
        },
        [self = shared_from_this(), job, admitted](auto committed)
        {
            if (committed.reply &&
                admitted->kind != Job::RoomWait::None)
            {
                job->roomWait = admitted->kind;
                job->room = admitted->room;
                job->operationId = std::to_string(admitted->sequence);
                if (admitted->matchStatus)
                {
                    job->waitingStatus = std::move(
                        admitted->matchStatus
                    );
                    self->watchRoomPublication(job);
                }
                // Read immediately after registration to cover an
                // already-published Create.
                self->coordinator.wake();
                self->pollRoom(job);
                return;
            }
            if (job->kind == Job::Kind::Execute)
            {
                self->executeReply(job, std::move(committed));
                return;
            }
            if (job->kind == Job::Kind::Detach)
            {
                arena::lobby::DetachReply reply;
                reply.set_committed_revision(
                    committed.committed->revision
                );
                self->done(job, std::move(reply));
            }
            else
            {
                arena::lobby::HeartbeatReply reply;
                reply.set_committed_revision(
                    committed.committed->revision
                );
                for (const auto id : job->revoked)
                    reply.add_revoked_connection_ids(id);
                self->done(job, std::move(reply));
            }
        },
        tick
    );
}
/** @brief Reads one coherent published image; gateway heartbeats own
 * lease renewal. */
void LobbyService::State::handleChat(const std::shared_ptr<Job>& job)
{
    const auto snapshot = authority->snapshot();
    if (!snapshot || !chat)
    {
        retire(job, rpc::UNAVAILABLE);
        return;
    }
    const auto now = config.authority.now();
    const auto wall = config.authority.wallNow();
    const auto*
        caller = queryCaller(*snapshot, job->execute, now, wall);
    if (!caller)
    {
        arena::lobby::ExecuteReply reply;
        *reply.mutable_message() = failure(
            job->execute.message().request_id(),
            wire::ERR_UNAUTHENTICATED
        );
        reply.set_committed_revision(snapshot->revision);
        done(job, std::move(reply));
        return;
    }
    const auto asPeer = [](const auto& value, bool online)
    {
        return ChatPeer{
            value.playerId.value(),
            value.epoch,
            value.roomId ? value.roomId->value() : 0,
            value.roomEpoch,
            online};
    };
    const auto actor = asPeer(caller->snapshot, true);
    const auto& message = job->execute.message();
    Envelope reply;
    if (message.has_chat_poll_request())
    {
        reply.set_msg_id(wire::MSG_CHAT_POLL_RESPONSE);
        auto& response = *reply.mutable_chat_poll_response();
        for (const auto& item : chat->poll(actor, now))
        {
            auto& delivery = *response.add_messages();
            delivery.set_event_id(item->event);
            delivery.set_sender(item->actor);
            if (item->scope == ChatScope::Room)
                delivery.set_room(item->target);
            else
                delivery.set_recipient(item->target);
            delivery.set_body(item->body);
        }
        executeReply(job, {std::move(reply), snapshot});
        return;
    }

    const auto& request = message.chat_send_request();
    const auto scope = request.room() ? ChatScope::Room
                                      : ChatScope::Direct;
    const auto target = scope == ChatScope::Room
                            ? actor.room
                            : request.recipient();
    using arena::domain::PlayerId;
    std::vector<ChatPeer> peers;
    const auto addPeer = [&](PlayerId id)
    {
        const auto* peer = player(*snapshot, id.value());
        if (peer &&
            peer->snapshot.roomId == caller->snapshot.roomId &&
            peer->expiresAt > wall &&
            queryAuthorization(*snapshot, *peer, now).online)
            peers.push_back(asPeer(peer->snapshot, true));
    };
    if (actor.room && target && scope == ChatScope::Direct)
        addPeer(PlayerId(target));
    else if (actor.room && scope == ChatScope::Room)
    {
        const auto& rooms = snapshot->core.registry.rooms;
        const auto room = std::lower_bound(
            rooms.begin(),
            rooms.end(),
            *caller->snapshot.roomId,
            [](const auto& entry, auto id)
            { return entry.roomId.value() < id.value(); }
        );
        if (room != rooms.end() &&
            room->roomId == *caller->snapshot.roomId)
        {
            for (const auto id : room->players)
                if (id.value() != actor.player)
                    addPeer(id);
        }
    }
    const auto receipt = chat->send(
        actor,
        scope,
        target,
        request.body(),
        peers,
        now
    );
    using enum ChatStatus;
    const auto outcome = [&]
    {
        switch (receipt.status)
        {
        case Accepted:
            return wire::CHAT_ACCEPTED;
        case Invalid:
            return wire::CHAT_INVALID;
        case Forbidden:
            return wire::CHAT_FORBIDDEN;
        case Offline:
            return wire::CHAT_OFFLINE;
        case RateLimited:
            return wire::CHAT_RATE_LIMITED;
        case Full:
            return wire::CHAT_FULL;
        case AuditUnavailable:
            return wire::CHAT_AUDIT_UNAVAILABLE;
        }
        return wire::CHAT_OUTCOME_UNSPECIFIED;
    }();
    reply.set_msg_id(wire::MSG_CHAT_SEND_RESPONSE);
    auto& response = *reply.mutable_chat_send_response();
    response.set_outcome(outcome);
    response.set_event_id(receipt.event);
    executeReply(job, {std::move(reply), snapshot});
}

void LobbyService::State::readRoom(
    const std::shared_ptr<Job>& job, bool fromPublication
)
{
    const auto status = abandoned(job);
    if (status != rpc::OK)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, status);
        return;
    }
    if (!authority->ready())
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::UNAVAILABLE);
        return;
    }
    const auto snapshot = authority->snapshot();
    if (!snapshot || !snapshot->directory)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::UNAVAILABLE);
        return;
    }
    const auto now = config.authority.now();
    const auto wall = config.authority.wallNow();
    const auto*
        caller = queryCaller(*snapshot, job->execute, now, wall);
    if (!caller)
    {
        // Failed authorization never projects another generation's
        // session.
        arena::lobby::ExecuteReply reply;
        *reply.mutable_message() = failure(
            job->execute.message().request_id(),
            wire::ERR_UNAUTHENTICATED
        );
        reply.set_committed_revision(snapshot->revision);
        job->roomWait = Job::RoomWait::None;
        done(job, std::move(reply));
        return;
    }
    const auto& message = job->execute.message();
    const auto finish =
        [&](std::expected<Envelope, wire::ErrorCode> reply)
    {
        job->roomWait = Job::RoomWait::None;
        executeReply(job, {std::move(reply), snapshot});
    };
    using Kind = service::room::RuntimeCommandKind;
    service::room::RuntimeCommand command;
    command.kind = message.has_room_snapshot_request()
                       ? Kind::Snapshot
                   : message.has_room_status_request()
                       ? Kind::Status
                       : Kind::Settlement;
    command.caller = queryAuthorization(*snapshot, *caller, now);
    if (command.kind == Kind::Settlement)
    {
        command.matchId = message.settlement_request().match_id();
        if (!command.matchId)
        {
            finish(std::unexpected(wire::ERR_INVALID_REQUEST));
            return;
        }
    }
    const auto* route = roomRoute(
        *snapshot,
        caller->snapshot,
        message
    );
    if (!route)
    {
        const bool
            recovering = caller->snapshot.roomId &&
                         (std::any_of(
                              snapshot->meta.pending_rooms().begin(),
                              snapshot->meta.pending_rooms().end(),
                              [&](const auto& value) {
                                  return value.room_id() ==
                                         caller->snapshot.roomId
                                             ->value();
                              }
                          ) ||
                          std::any_of(
                              snapshot->core.rooms.actors.begin(),
                              snapshot->core.rooms.actors.end(),
                              [&](const auto& value) {
                                  return value.roomId ==
                                         caller->snapshot.roomId;
                              }
                          ));
        finish(std::unexpected(
            recovering ? wire::ERR_UNAVAILABLE
                       : wire::ERR_BUSINESS_FAILURE
        ));
        return;
    }
    const auto image = snapshot->roomImages.find(route->identity);
    if (image == snapshot->roomImages.end())
    {
        finish(std::unexpected(wire::ERR_UNAVAILABLE));
        return;
    }
    auto context = queryContext(
        *snapshot,
        *caller,
        route->identity,
        now,
        wall
    );
    arena::room::CommandResult result;
    const auto permitted = service::room::authorizeRoomQuery(
        *image->second,
        command,
        context
    );
    if (!permitted)
        result.set_error(
            static_cast<arena::room::RuntimeError>(permitted.error())
        );
    else if (!queryImageCurrent(*image->second, context))
    {
        job->roomWait = Job::RoomWait::Query;
        job->room = route->identity;
        job->queryImage = image->second;
        watchRoomPublication(job);
        // Publication may have raced the initial read before this
        // job became visible to the wake callback.
        const auto current = authority->snapshot();
        if (current)
        {
            const auto latest = current->roomImages.find(job->room);
            if (latest == current->roomImages.end() ||
                job->queryImage.owner_before(latest->second) ||
                latest->second.owner_before(job->queryImage))
                wakeRoomReplies();
        }
        coordinator.wake();
        return;
    }
    auto reply = encodeRoomReply(command, result, *image->second);
    const auto& requestedView = message.room_snapshot_request();
    if (reply && command.kind == Kind::Snapshot &&
        (requestedView.has_sync() || requestedView.has_aoi()))
    {
        if (requestedView.has_aoi() &&
            (requestedView.has_sync() ||
             requestedView.aoi().radius() >
                 RoomSnapshotSync::maxAoiRadius))
        {
            finish(std::unexpected(wire::ERR_INVALID_REQUEST));
            return;
        }
        auto& response = *reply->mutable_room_snapshot_response();
        const RoomSnapshotStream stream{
            route->identity.room,
            route->identity.incarnation,
            route->ownerEpoch,
            caller->snapshot.epoch,
            caller->snapshot.roomEpoch};
        if (requestedView.has_aoi())
        {
            auto update = roomSnapshotSync.updateAoi(
                stream,
                response.state(),
                caller->snapshot.playerId.value(),
                requestedView.aoi()
            );
            if (!update)
            {
                finish(std::unexpected(wire::ERR_UNAVAILABLE));
                return;
            }
            *response.mutable_aoi() = std::move(*update);
        }
        else
        {
            auto update = roomSnapshotSync.update(
                stream,
                std::move(*response.mutable_state()),
                requestedView.sync()
            );
            if (!update)
            {
                finish(std::unexpected(wire::ERR_UNAVAILABLE));
                return;
            }
            *response.mutable_update() = std::move(*update);
        }
        response.clear_state();
    }
    if (fromPublication && permitted && reply && !reply->has_error())
        ++roomQueriesOnPublication;
    finish(std::move(reply));
}
void LobbyService::State::subscribeRoomReplies() noexcept
{
    try
    {
        auto registered = authority->subscribeRoomPublications(
            [weak = weak_from_this()]
            {
                if (const auto self = weak.lock())
                    self->wakeRoomReplies();
            }
        );
        if (registered)
            roomPublication = std::move(*registered);
    }
    catch (...)
    {
        // The periodic owner poll supplies the same response path.
    }
}

void LobbyService::State::wakeRoomReplies() noexcept
{
    if (stopping.load() ||
        !hasRoomPublicationWaiters.load(std::memory_order_acquire) ||
        roomWakePosted.exchange(true))
        return;
    try
    {
        boost::asio::post(
            strand,
            [weak = weak_from_this()]
            {
                const auto self = weak.lock();
                if (!self)
                    return;
                self->roomWakePosted.store(false);
                if (self->stopping.load())
                    return;
                const auto snapshot = self->authority->snapshot();
                auto& waiting = self->roomPublicationWaiters;
                for (auto it = waiting.begin(); it != waiting.end();)
                {
                    // pollRoom may retire the current job.
                    const auto current = it++;
                    const auto job = current->second.lock();
                    if (!job)
                    {
                        waiting.erase(current);
                        continue;
                    }
                    try
                    {
                        if (job->roomWait == Job::RoomWait::Query &&
                            snapshot &&
                            self->abandoned(job) == rpc::OK)
                        {
                            const auto image = snapshot->roomImages
                                                   .find(job->room);
                            if (image != snapshot->roomImages.end() &&
                                !job->queryImage.owner_before(
                                    image->second
                                ) &&
                                !image->second.owner_before(
                                    job->queryImage
                                ))
                                continue;
                        }
                        self->pollRoom(job, true);
                    }
                    catch (...)
                    {
                        self->retire(job, rpc::INTERNAL);
                    }
                }
                self->hasRoomPublicationWaiters.store(
                    !waiting.empty(),
                    std::memory_order_release
                );
            }
        );
    }
    catch (...)
    {
        roomWakePosted.store(false);
    }
}

/** @brief Completes a waiting Status from the durable room release
 * and a current, live authorization. The first Status already
 * renewed the transport; this same request needs no second renewal.
 */
bool LobbyService::State::completeReleasedMatchStatus(
    const std::shared_ptr<Job>& job,
    const std::shared_ptr<const Snapshot>& snapshot,
    const service::match::QueueEntryCheckpoint& entry,
    bool fromPublication
)
{
    using service::match::TicketState;
    const auto& frozen = *job->waitingStatus;
    if (entry.lifecycle.state != TicketState::Assigned ||
        entry.active || !entry.roomId || !entry.finished ||
        !entry.reclaimFrom || *entry.reclaimFrom < *entry.finished ||
        !entry.matchId || entry.matchId != frozen.matchId ||
        entry.playerId != frozen.playerId ||
        entry.sessionId != frozen.sessionId ||
        entry.joinKey != frozen.joinKey || entry.mmr != frozen.mmr ||
        entry.opponent != frozen.opponent ||
        entry.opponentTicket != frozen.opponentTicket)
        return false;
    const auto now = config.authority.now();
    const auto& queue = snapshot->core.queue;
    if (!queue.lastNow || now < *queue.lastNow ||
        *entry.reclaimFrom > now ||
        *entry.reclaimFrom < Clock::time_point{} ||
        now - *entry.reclaimFrom >= queue.policy.retention ||
        !authority->ready())
        return false;
    const auto wall = config.authority.wallNow();
    const auto*
        caller = queryCaller(*snapshot, job->execute, now, wall);
    if (!caller || caller->snapshot.sessionId != entry.sessionId ||
        caller->snapshot.roomId != entry.roomId)
        return false;
    const auto image = snapshot->roomImages.lower_bound(
        {entry.roomId->value(), 0}
    );
    if (image == snapshot->roomImages.end() ||
        image->first.room != entry.roomId->value() ||
        !image->second->managed ||
        image->second->managed->allocation.matchId != entry.matchId)
        return false;
    const auto* route = snapshot->directory->find(image->first);
    if (!route || route->lifecycle != RoomRouteLifecycle::Active)
        return false;
    // Decline the shortcut if normal registry state would need to
    // prune a cohort member, or the exact membership has changed.
    const auto& members = image->second->managed->allocation.members;
    if (std::none_of(
            members.begin(),
            members.end(),
            [&](const auto& member)
            {
                return member.playerId == entry.playerId &&
                       member.sessionId == entry.sessionId;
            }
        ) ||
        !std::all_of(
            members.begin(),
            members.end(),
            [&](const auto& member)
            {
                const auto* peer = player(
                    *snapshot,
                    member.playerId.value()
                );
                return peer && peer->leaseValid &&
                       peer->expiresAt > wall &&
                       peer->snapshot.presence == Presence::Online &&
                       peer->snapshot.roomId == entry.roomId &&
                       peer->snapshot.sessionId == member.sessionId &&
                       peer->snapshot.roomEpoch == member.epoch;
            }
        ))
        return false;
    auto released = frozen;
    released.active = false;
    released.roomId = entry.roomId;
    Envelope reply;
    reply.set_msg_id(wire::MSG_MATCH_STATUS_RESPONSE);
    encodeTicket(
        released,
        *reply.mutable_match_status_response()->mutable_state()
    );
    if (fromPublication && abandoned(job) == rpc::OK)
        ++matchStatusesOnPublication;
    executeReply(job, {std::move(reply), snapshot});
    return true;
}
void LobbyService::State::pollMatchStatus(
    const std::shared_ptr<Job>& job,
    const std::shared_ptr<const Snapshot>& snapshot,
    bool fromPublication
)
{
    using service::match::TicketState;
    const auto& frozen = *job->waitingStatus;
    // Queue checkpoints retain canonical ascending ticket order.
    const auto& tickets = snapshot->core.queue.entries;
    const auto entry = std::lower_bound(
        tickets.begin(),
        tickets.end(),
        frozen.ticketId.value(),
        [](const auto& value, std::uint64_t id)
        { return value.ticketId.value() < id; }
    );
    if (entry != tickets.end() && entry->ticketId == frozen.ticketId)
    {
        if (entry->lifecycle.state == TicketState::Assigned &&
            entry->active && !entry->roomId &&
            entry->matchId == frozen.matchId &&
            entry->sessionId == frozen.sessionId &&
            entry->playerId == frozen.playerId)
            return;
        if (completeReleasedMatchStatus(
                job,
                snapshot,
                *entry,
                fromPublication
            ))
            return;
    }
    unwatchRoomPublication(*job);
    job->waitingStatus.reset();
    job->roomWait = Job::RoomWait::None;
    mutate(job);
}
void LobbyService::State::pollRoom(
    const std::shared_ptr<Job>& job, bool fromPublication
)
{
    if (job->roomWait == Job::RoomWait::None)
        return;
    if (job->roomWait == Job::RoomWait::Query)
    {
        readRoom(job, fromPublication);
        return;
    }
    const auto status = abandoned(job);
    if (status != rpc::OK)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, status);
        return;
    }
    const auto snapshot = authority->snapshot();
    if (!snapshot || !snapshot->directory)
        return;
    if (job->roomWait == Job::RoomWait::Match)
    {
        if (job->waitingStatus)
        {
            pollMatchStatus(job, snapshot, fromPublication);
            return;
        }
        const auto& request = job->execute;
        const auto& message = request.message();
        const auto found = std::find_if(
            snapshot->core.queue.entries.begin(),
            snapshot->core.queue.entries.end(),
            [&](const auto& ticket)
            {
                if (ticket.playerId.value() != request.player_id())
                    return false;
                return message.has_match_join_request()
                           ? ticket.joinKey ==
                                 message.match_join_request()
                                     .join_key()
                           : ticket.ticketId.value() ==
                                 message.match_status_request()
                                     .ticket_id();
            }
        );
        if (found != snapshot->core.queue.entries.end() &&
            found->lifecycle.state ==
                service::match::TicketState::Assigned &&
            found->active && !found->roomId)
            return;
        job->roomWait = Job::RoomWait::None;
        mutate(job);
        return;
    }
    if (job->roomWait == Job::RoomWait::Join)
    {
        const auto roomId = job->execute.message()
                                .room_join_request()
                                .room_id();
        bool found = false;
        for (const auto& [id, image] : snapshot->roomImages)
        {
            (void)image;
            const auto* route = snapshot->directory->find(id);
            if (id.room == roomId && route &&
                route->lifecycle == RoomRouteLifecycle::Active)
                found = true;
        }
        if (found)
        {
            job->roomWait = Job::RoomWait::None;
            mutate(job);
        }
        return;
    }
    const auto* route = snapshot->directory->find(job->room);
    if (!route)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::INTERNAL);
        return;
    }
    const auto receipt = route->receipts.find(job->operationId);
    if (receipt == route->receipts.end())
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::INTERNAL);
        return;
    }
    if (!receipt->second.applied)
        return;
    Envelope reply;
    if (!reply.ParseFromString(receipt->second.response) ||
        reply.payload_case() == Envelope::PAYLOAD_NOT_SET)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::INTERNAL);
        return;
    }
    job->roomWait = Job::RoomWait::None;
    if (fromPublication)
    {
        if (job->execute.message().has_room_ready_request())
            ++readyReceiptsOnPublication;
        else if (job->execute.message().has_room_input_request())
            ++roomInputsOnPublication;
    }
    executeReply(
        job,
        LobbyAuthority::CommitReply{std::move(reply), snapshot}
    );
}
void LobbyService::State::poll()
{
    try
    {
        if (normalAck)
        {
            auto& observer = normalAck->observer;
            observer.checkDeadlines();
            const auto progress = observer.status();
            if (progress.begun && !progress.armed &&
                !progress.stopRequested &&
                !progress.collectorErrors &&
                !progress.lifecycleErrors &&
                progress.warmRooms == NormalAckManifest::roomCount)
                observer.arm();
        }
        if (hotOffers)
            hotOffers->poll(
                authority->snapshot(),
                config.hotOfferPollBudget
            );
        if ((archiver && archiver->stats().failed) ||
            (archive && archive->stats().poisoned))
        {
            fatal = true;
            stopping = true;
        }
        if (stopping.load())
        {
            beginStop();
            drainArchive();
        }
        std::vector<std::shared_ptr<Job>> pending;
        {
            std::lock_guard lock(mutex);
            for (const auto& [id, job] : jobs)
            {
                (void)id;
                pending.push_back(job);
            }
        }
        for (auto& job : pending)
        {
            if (job->roomWait != Job::RoomWait::None)
            {
                pollRoom(job);
                continue;
            }
            const auto status = abandoned(job);
            if (status != rpc::OK)
            {
                job->cancelled.store(status);
                notify(job, status);
                job->child.cancel();
                if (job->transaction)
                    job->transaction();
            }
        }
        if (!stopping.load())
        {
            probes();
            if (authority->ready())
            {
                reserveIds();
                settlements();
            }
        }
        else if (
            !auth.inflight() && !storage.inflight() &&
            coordinator.stats().stopped && authority->stats().stopped &&
            (!archiver || archiver->stats().stopped) &&
            (!archive || archive->stats().closed)
        )
        {
            if (fatal.load())
            {
                for (const auto& job : pending)
                    notify(job, rpc::INTERNAL);
                std::lock_guard lock(mutex);
                jobs.clear();
                active = 0;
                background = 0;
            }
            if (!active.load() && !physicalJobs() &&
                !background.load() &&
                (!normalAck ||
                 !normalAck->pending.load(std::memory_order_acquire)
                ) &&
                (!hotOffers || !hotOffers->physicalCaptures.load(
                                   std::memory_order_acquire
                               )))
            {
                if (normalAck)
                    normalAck->finalize(authority->stats());
                if (hotOffers)
                {
                    hotOffers->poll(
                        authority->snapshot(),
                        HotAudit::slots
                    );
                    hotOffers->finalize(authority->stats());
                }
                stopped = true;
                keepAlive.reset();
                return;
            }
        }
    }
    catch (...)
    {
        fatal = true;
        stopping = true;
        try
        {
            beginStop();
        }
        catch (...)
        {
        }
        stopOwners();
    }
    timer.expires_after(config.pollInterval);
    timer.async_wait(
        [self = shared_from_this()](auto error)
        {
            if (!error)
                self->poll();
        }
    );
}
void LobbyService::State::probes()
{
    const auto now = Clock::now();
    if (!authProbe && now >= nextAuth)
    {
        authProbe = true;
        const auto version = runtimeVersion(config.auth.runtime);
        ++background;
        auto accepted = auth.probe(
            {now + 300ms, "lobby-auth-probe", {"lobby"}},
            backgroundGuard(
                [self = shared_from_this(), version](auto result)
                {
                    self->authReadyVersion.store(
                        result ? version : 0,
                        std::memory_order_release
                    );
                    self->authProbe = false;
                    --self->background;
                    self->nextAuth = Clock::now() + 250ms;
                }
            )
        );
        if (!accepted)
        {
            authReadyVersion.store(0, std::memory_order_release);
            authProbe = false;
            --background;
            nextAuth = now + 250ms;
        }
    }
    if (!storageProbe && now >= nextStorage)
    {
        storageProbe = true;
        const auto version = runtimeVersion(config.storage.runtime);
        ++background;
        auto accepted = storage.probe(
            {now + 300ms, "lobby-storage-probe", {"lobby"}},
            backgroundGuard(
                [self = shared_from_this(), version](auto result)
                {
                    self->storageReadyVersion.store(
                        result ? version : 0,
                        std::memory_order_release
                    );
                    self->storageProbe = false;
                    --self->background;
                    self->nextStorage = Clock::now() + 250ms;
                }
            )
        );
        if (!accepted)
        {
            storageReadyVersion.store(0, std::memory_order_release);
            storageProbe = false;
            --background;
            nextStorage = now + 250ms;
        }
    }
}
void LobbyService::State::reserveIds()
{
    const auto snapshot = authority->snapshot();
    const auto& values = snapshot->meta;
    constexpr std::uint32_t blockSize = 256;
    constexpr auto refillAt = blockSize / 4;
    const auto next = values.ticket_next(),
               currentLast = values.ticket_last();
    // Leave a runway for Storage RPC and the canonical WAL commit.
    if (idPending ||
        !readyForRuntime(
            storageReadyVersion,
            config.storage.runtime
        ) ||
        Clock::now() < nextIds ||
        (next && next <= currentLast && currentLast - next >= refillAt
        ))
        return;
    idPending = true;
    ++background;
    arena::storage::AllocateIdsRequest request;
    request.set_count(blockSize);
    auto finish = [self = shared_from_this()](bool success)
    {
        self->idPending = false;
        --self->background;
        if (success)
            self->idFailures = 0;
        else
            self->idFailures = std::min<std::uint32_t>(
                self->idFailures + 1,
                8
            );
        const auto delay = success ? 100u
                                   : std::min(
                                         5000u,
                                         100u << self->idFailures
                                     );
        self->nextIds = Clock::now() +
                        std::chrono::milliseconds(
                            delay + (self->idFailures * 37u) % 97u
                        );
    };
    auto accepted = storage.allocateIds(
        std::move(request),
        {Clock::now() + 1000ms, "lobby-id-block", {"lobby"}},
        backgroundGuard(
            [self = shared_from_this(),
             finish,
             currentLast](auto result)
            {
                if (!result || self->stopping.load())
                {
                    finish(false);
                    return;
                }
                const auto first = result->first(),
                           last = result->last();
                auto accepted = self->authority->submit(
                    [first,
                     last,
                     currentLast](Work& work, Capture capture)
                    {
                        if (work.meta.ticket_last() != currentLast)
                        {
                            capture(internalReply());
                            return;
                        }
                        const auto highWater = std::max(
                            currentLast,
                            work.queue->checkpoint().lastDurableId
                        );
                        if (first <= highWater)
                        {
                            capture(std::unexpected(
                                wire::ERR_BUSINESS_FAILURE
                            ));
                            return;
                        }
                        // A contiguous range extends the remaining
                        // runway. A gap advances to the new
                        // reservation without reusing IDs.
                        if (!work.meta.ticket_next() ||
                            first - 1 != currentLast)
                            work.meta.set_ticket_next(first);
                        work.meta.set_ticket_last(last);
                        capture(internalReply());
                    },
                    Clock::now() + 1000ms,
                    [finish](auto committed) {
                        finish(
                            committed && committed->reply.has_value()
                        );
                    }
                );
                if (!accepted)
                    finish(false);
            }
        )
    );
    if (!accepted)
        finish(false);
}
namespace
{
/** @brief Allocates an opaque settlement trace without making
 * telemetry a prerequisite for storing a result. */
std::optional<arena::logging::TraceId> newSettlementTrace() noexcept
{
    try
    {
        if (auto trace = arena::logging::processTraceSource().next())
            return *trace;
    }
    catch (...)
    {
        // The trace nonce may be unavailable during initialization.
    }
    return std::nullopt;
}
} // namespace

void LobbyService::State::settlements()
{
    if (settlementPending)
        return;
    const auto snapshot = authority->snapshot();
    const auto now = nanos(config.authority.now());
    for (const auto& [identity, image] : snapshot->roomImages)
        if (image->managed &&
            image->managed->phase ==
                service::room::RuntimePhase::Settling &&
            image->managed->result &&
            delivery(
                snapshot->meta,
                image->managed->allocation.matchId
            ) < 0)
        {
            settlementPending = true;
            ++background;
            const auto id = image->managed->allocation.matchId;
            const auto limit = config.settlementMaxAttempts;
            const auto elapsed = config.settlementMaxElapsed;
            const auto base = config.retryBase;
            const auto maximum = config.retryMax;
            auto accepted = authority->submit(
                [identity, id, limit, elapsed, base, maximum](
                    Work& work,
                    Capture capture
                )
                {
                    if (delivery(work.meta, id) >= 0)
                    {
                        capture(internalReply());
                        return;
                    }
                    const auto* route = work.base->directory->find(
                        identity
                    );
                    const auto found = work.base->roomImages.find(
                        identity
                    );
                    if (!route ||
                        found == work.base->roomImages.end() ||
                        !found->second->managed ||
                        found->second->managed->allocation.matchId !=
                            id ||
                        !found->second->managed->result ||
                        found->second->managed->phase !=
                            service::room::RuntimePhase::Settling)
                    {
                        capture(std::unexpected(
                            wire::ERR_BUSINESS_FAILURE
                        ));
                        return;
                    }
                    auto* intent = work.meta.add_settlements();
                    intent->set_match_id(id);
                    const auto first = route->matchJoinTraces[0].view(
                    );
                    const auto second = route->matchJoinTraces[1]
                                            .view();
                    if (!first.empty())
                        intent->set_first_join_trace_id(
                            first.data(),
                            first.size()
                        );
                    if (!second.empty())
                        intent->set_second_join_trace_id(
                            second.data(),
                            second.size()
                        );
                    if (route->matchJoinTraceParents[0])
                    {
                        const auto
                            parent = route->matchJoinTraceParents[0]
                                         ->view();
                        intent->set_first_join_traceparent(
                            parent.data(),
                            parent.size()
                        );
                    }
                    if (route->matchJoinTraceParents[1])
                    {
                        const auto
                            parent = route->matchJoinTraceParents[1]
                                         ->view();
                        intent->set_second_join_traceparent(
                            parent.data(),
                            parent.size()
                        );
                    }
                    intent->set_stable_idempotency_key(
                        "lobby-settlement/" + std::to_string(id)
                    );
                    intent->set_max_attempts(limit);
                    intent->set_first_attempt_nanos(nanos(work.now));
                    intent->set_deadline_nanos(
                        expiry(work.now, elapsed)
                    );
                    intent->set_next_attempt_nanos(nanos(work.now));
                    intent->set_retry_base_ms(
                        static_cast<std::uint32_t>(base.count())
                    );
                    intent->set_retry_max_ms(
                        static_cast<std::uint32_t>(maximum.count())
                    );
                    intent->set_phase(
                        meta::SettlementDelivery::PENDING
                    );
                    if (!settlementRequest(*found->second->managed)
                             .SerializeToString(
                                 intent->mutable_request()
                             ))
                        throw std::runtime_error(
                            "settlement encoding failed"
                        );
                    capture(internalReply());
                },
                Clock::now() + 1000ms,
                backgroundGuard(
                    [self = shared_from_this()](auto)
                    {
                        self->settlementPending = false;
                        --self->background;
                    }
                )
            );
            if (!accepted)
            {
                settlementPending = false;
                --background;
            }
            return;
        }
    for (const auto& intent : snapshot->meta.settlements())
    {
        if (intent.phase() ==
                meta::SettlementDelivery::ACKNOWLEDGED ||
            intent.phase() == meta::SettlementDelivery::BLOCKED ||
            intent.next_attempt_nanos() > now)
            continue;
        settlementPending = true;
        ++background;
        const auto id = intent.match_id();
        if (intent.attempts() >= intent.max_attempts() ||
            now >= intent.deadline_nanos())
        {
            recordSettlement(id, rpc::DEADLINE_EXCEEDED);
            return;
        }
        if (!readyForRuntime(
                storageReadyVersion,
                config.storage.runtime
            ))
        {
            settlementPending = false;
            --background;
            return;
        }
        const bool
            reconcile = intent.phase() ==
                            meta::SettlementDelivery::IN_FLIGHT ||
                        intent.phase() ==
                            meta::SettlementDelivery::OUTCOME_UNKNOWN;
        const auto
            trace = intent.trace_id().empty() &&
                            intent.first_join_trace_id().empty() &&
                            intent.second_join_trace_id().empty()
                        ? newSettlementTrace()
                        : std::nullopt;
        auto accepted = authority->submit(
            [id, trace](Work& work, Capture capture)
            {
                const auto index = delivery(work.meta, id);
                if (index < 0)
                {
                    capture(std::unexpected(wire::ERR_BUSINESS_FAILURE
                    ));
                    return;
                }
                auto* current = work.meta.mutable_settlements(index);
                if (current->phase() ==
                        meta::SettlementDelivery::BLOCKED ||
                    current->phase() ==
                        meta::SettlementDelivery::ACKNOWLEDGED ||
                    current->attempts() >= current->max_attempts() ||
                    nanos(work.now) >= current->deadline_nanos())
                {
                    capture(std::unexpected(wire::ERR_UNAVAILABLE));
                    return;
                }
                // Store the root before any RPC can leave this
                // process.
                if (current->trace_id().empty())
                {
                    const auto& primary =
                        current->first_join_trace_id().empty()
                            ? current->second_join_trace_id()
                            : current->first_join_trace_id();
                    if (!primary.empty())
                        current->set_trace_id(primary);
                    else if (trace)
                        current->set_trace_id(
                            trace->view().data(),
                            trace->view().size()
                        );
                }
                current->set_attempts(current->attempts() + 1);
                current->set_phase(meta::SettlementDelivery::IN_FLIGHT
                );
                capture(internalReply());
            },
            Clock::now() + 1000ms,
            backgroundGuard(
                [self = shared_from_this(),
                 id,
                 reconcile](auto committed)
                {
                    if (!committed || !committed->reply ||
                        self->stopping.load())
                    {
                        self->settlementPending = false;
                        --self->background;
                        return;
                    }
                    self->sendSettlement(id, reconcile);
                }
            )
        );
        if (!accepted)
        {
            settlementPending = false;
            --background;
        }
        return;
    }
}
void LobbyService::State::sendSettlement(
    std::uint64_t id, bool reconcile
)
{
    const auto snapshot = authority->snapshot();
    const auto index = delivery(snapshot->meta, id);
    arena::storage::SaveResultRequest request;
    if (index < 0)
    {
        recordSettlement(id, rpc::INTERNAL);
        return;
    }
    const auto& intent = snapshot->meta.settlements(index);
    if (!request.ParseFromString(intent.request()))
    {
        recordSettlement(id, rpc::INTERNAL);
        return;
    }
    const auto& parent = intent.first_join_traceparent().empty()
                             ? intent.second_join_traceparent()
                             : intent.first_join_traceparent();
    const auto context = Context{
        Clock::now() + 1000ms,
        intent.trace_id().empty() ? "lobby-settlement"
                                  : intent.trace_id(),
        {"lobby"},
        {},
        arena::tracing::parseTraceParent(parent)};
    if (!reconcile)
    {
        auto accepted = storage.saveResult(
            std::move(request),
            context,
            intent.stable_idempotency_key(),
            backgroundGuard(
                [self = shared_from_this(), id](auto result)
                {
                    self->recordSettlement(
                        id,
                        result ? rpc::OK : result.error(),
                        result.has_value()
                    );
                }
            )
        );
        if (!accepted)
            recordSettlement(id, accepted.error());
        return;
    }
    arena::storage::MatchGetRequest lookup;
    lookup.set_match_id(id);
    auto accepted = storage.match(
        std::move(lookup),
        context,
        backgroundGuard(
            [self = shared_from_this(),
             id,
             expected = std::move(*request.mutable_match()),
             context](auto result) mutable
            {
                if (!result)
                {
                    self->recordSettlement(id, result.error());
                    return;
                }
                auto actual = result->match();
                actual.DiscardUnknownFields();
                expected.DiscardUnknownFields();
                if (!expected.created_unix_ms())
                    actual.set_created_unix_ms(0);
                if (!expected.started_unix_ms())
                    actual.set_started_unix_ms(0);
                if (!expected.finished_unix_ms())
                    actual.set_finished_unix_ms(0);
                if (actual.SerializeAsString() !=
                    expected.SerializeAsString())
                {
                    self->recordSettlement(id, rpc::CONFLICT);
                    return;
                }
                arena::storage::SettlementGetRequest receipt;
                receipt.set_settlement_id(id);
                auto accepted = self->storage.getSettlement(
                    std::move(receipt),
                    context,
                    self->backgroundGuard(
                        [self, id](auto result)
                        {
                            self->recordSettlement(
                                id,
                                result
                                    ? (result->settlement().match_id(
                                       ) == id
                                           ? rpc::OK
                                           : rpc::CONFLICT)
                                    : result.error(),
                                result &&
                                    result->settlement().match_id() ==
                                        id
                            );
                        }
                    )
                );
                if (!accepted)
                    self->recordSettlement(id, accepted.error());
            }
        )
    );
    if (!accepted)
        recordSettlement(id, accepted.error());
}
void LobbyService::State::recordSettlement(
    std::uint64_t id, rpc::Status status, bool acknowledged
)
{
    if (stopping.load())
    {
        settlementPending = false;
        --background;
        return;
    }
    const auto retention = config.authority.rooms.resultRetention;
    const auto limits = config.authority.directoryLimits;
    auto accepted = authority->submit(
        [id, status, acknowledged, retention, limits](
            Work& work,
            Capture capture
        )
        {
            const auto index = delivery(work.meta, id);
            if (index < 0)
            {
                capture(std::unexpected(wire::ERR_INTERNAL));
                return;
            }
            auto* intent = work.meta.mutable_settlements(index);
            intent->set_last_status(static_cast<std::uint32_t>(status)
            );
            const auto acknowledge = [&](bool committed)
            {
                for (const auto& [identity, image] :
                     work.base->roomImages)
                    if (image->managed &&
                        image->managed->allocation.matchId == id)
                    {
                        const auto* route = work.base->directory
                                                ->find(identity);
                        if (!route)
                            return false;
                        service::room::RuntimeCommand command;
                        command.kind = service::room::
                            RuntimeCommandKind::SettlementAck;
                        command.matchId = id;
                        command.committed = committed;
                        return acceptRoomCommand(
                                   work,
                                   *route,
                                   command,
                                   limits,
                                   "settlement/" +
                                       std::to_string(id) +
                                       (committed ? "/ack"
                                                  : "/blocked")
                        )
                            .has_value();
                    }
                return false;
            };
            if (acknowledged)
            {
                if (!acknowledge(true))
                {
                    capture(std::unexpected(wire::ERR_INTERNAL));
                    return;
                }
                intent->set_phase(
                    meta::SettlementDelivery::ACKNOWLEDGED
                );
                intent->set_retention_deadline_nanos(
                    expiry(work.now, retention)
                );
                capture(internalReply());
                return;
            }
            const bool exhausted = intent->attempts() >=
                                       intent->max_attempts() ||
                                   nanos(work.now) >=
                                       intent->deadline_nanos();
            if (exhausted || status == rpc::CONFLICT ||
                status == rpc::INVALID_ARGUMENT ||
                status == rpc::INTERNAL)
            {
                if (!acknowledge(false))
                {
                    capture(std::unexpected(wire::ERR_INTERNAL));
                    return;
                }
                intent->set_phase(meta::SettlementDelivery::BLOCKED);
            }
            else
            {
                intent->set_phase(
                    status == rpc::NOT_FOUND
                        ? meta::SettlementDelivery::PENDING
                        : meta::SettlementDelivery::OUTCOME_UNKNOWN
                );
                std::uint64_t delay = intent->retry_base_ms();
                for (std::uint32_t i = 1;
                     i < intent->attempts() &&
                     delay < intent->retry_max_ms();
                     ++i)
                    delay = std::min<std::uint64_t>(
                        intent->retry_max_ms(),
                        delay * 2
                    );
                const auto jitter = (id * 6364136223846793005ULL +
                                     intent->attempts() *
                                         1442695040888963407ULL) %
                                    (delay / 4 + 1);
                const auto next = expiry(
                    work.now,
                    std::chrono::milliseconds(delay + jitter)
                );
                intent->set_next_attempt_nanos(
                    std::min(next, intent->deadline_nanos())
                );
            }
            capture(internalReply());
        },
        Clock::now() + 1000ms,
        [self = shared_from_this()](auto)
        {
            self->settlementPending = false;
            --self->background;
        }
    );
    if (!accepted)
    {
        settlementPending = false;
        --background;
    }
}

LobbyService::LobbyService(
    boost::asio::any_io_executor executor,
    Config config,
    boost::asio::any_io_executor roomExecutor
)
    : m_state(std::make_shared<State>(
          std::move(executor),
          std::move(config),
          std::move(roomExecutor)
      ))
{
    m_state->start();
}
LobbyService::~LobbyService() noexcept
{
    stop();
}
LobbyService::Admission LobbyService::execute(
    arena::lobby::ExecuteRequest request,
    Context context,
    Completion<arena::lobby::ExecuteReply> complete
)
{
    if (!complete || !executeShape(request))
    {
        if (request.has_message() &&
            request.message().has_login_request())
            arena::security::eraseSecret(*request.mutable_message()
                                              ->mutable_login_request(
                                              )
                                              ->mutable_credential());
        return std::unexpected(rpc::INVALID_ARGUMENT);
    }
    auto job = std::make_shared<State::Job>();
    job->kind = State::Job::Kind::Execute;
    job->execute = std::move(request);
    job->context = std::move(context);
    job->executeComplete = std::move(complete);
    return m_state->admit(std::move(job));
}
LobbyService::Admission LobbyService::detach(
    arena::lobby::DetachRequest request,
    Context context,
    Completion<arena::lobby::DetachReply> complete
)
{
    if (!complete || !gateway(request.gateway_instance()) ||
        !request.connection_id() || !request.player_id() ||
        !request.session_epoch())
        return std::unexpected(rpc::INVALID_ARGUMENT);
    auto job = std::make_shared<State::Job>();
    job->kind = State::Job::Kind::Detach;
    job->detach = std::move(request);
    job->context = std::move(context);
    job->detachComplete = std::move(complete);
    return m_state->admit(std::move(job));
}
LobbyService::Admission LobbyService::heartbeat(
    arena::lobby::HeartbeatRequest request,
    Context context,
    Completion<arena::lobby::HeartbeatReply> complete
)
{
    if (!complete || !gateway(request.gateway_instance()) ||
        request.connection_ids_size() > 512)
        return std::unexpected(rpc::INVALID_ARGUMENT);
    std::set<std::uint64_t> distinct;
    for (const auto id : request.connection_ids())
        if (!id || !distinct.insert(id).second)
            return std::unexpected(rpc::INVALID_ARGUMENT);
    auto job = std::make_shared<State::Job>();
    job->kind = State::Job::Kind::Heartbeat;
    job->heartbeat = std::move(request);
    job->context = std::move(context);
    job->heartbeatComplete = std::move(complete);
    return m_state->admit(std::move(job));
}
LobbyService::Admission LobbyService::migrate(
    arena::lobby::MigrationRequest request,
    Context context,
    Completion<arena::lobby::MigrationReply> complete
)
{
    if (!complete || request.version() != 1 || !request.room_id() ||
        !request.incarnation() || !request.owner_epoch() ||
        !request.migration_id() || request.target_node().empty() ||
        request.target_node().size() > 64 ||
        request.GetReflection()
            ->GetUnknownFields(request)
            .field_count())
        return std::unexpected(rpc::INVALID_ARGUMENT);
    if (context.deadline <= Clock::now())
        return std::unexpected(rpc::DEADLINE_EXCEEDED);
    const RoomIdentity room{request.room_id(), request.incarnation()};
    const auto migration = request.migration_id();
    return m_state->coordinator.startMigration(
        room,
        request.owner_epoch(),
        migration,
        std::move(*request.mutable_target_node()),
        context.deadline,
        [state = m_state,
         room,
         migration,
         complete = std::move(complete)](auto result) mutable
        {
            if (!result)
                complete(std::unexpected(result.error()));
            else
                complete(migrationView(
                    state->authority->snapshot(),
                    room,
                    migration
                ));
        }
    );
}
LobbyService::Result<arena::lobby::MigrationReply>
LobbyService::migrationStatus(
    arena::lobby::MigrationStatusRequest request
) const
{
    if (request.version() != 1 || !request.room_id() ||
        !request.incarnation() ||
        request.GetReflection()
            ->GetUnknownFields(request)
            .field_count())
        return std::unexpected(rpc::INVALID_ARGUMENT);
    return migrationView(
        m_state->authority->snapshot(),
        {request.room_id(), request.incarnation()},
        request.migration_id()
    );
}
LobbyService::Admission LobbyService::armNormalAck(
    NormalAckManifest manifest, Completion<NormalAckStatus> complete
)
{
    return m_state->normalCommand(
        State::NormalCommand::Kind::Arm,
        std::move(manifest),
        std::move(complete)
    );
}
LobbyService::Admission
LobbyService::normalAckStatus(Completion<NormalAckStatus> complete)
{
    return m_state->normalCommand(
        State::NormalCommand::Kind::Status,
        std::nullopt,
        std::move(complete)
    );
}
LobbyService::Admission
LobbyService::stopNormalAck(Completion<NormalAckStatus> complete)
{
    return m_state->normalCommand(
        State::NormalCommand::Kind::Stop,
        std::nullopt,
        std::move(complete)
    );
}
std::shared_ptr<const NormalAckReport>
LobbyService::finalNormalAckReport() const noexcept
{
    const auto control = m_state->normalAck;
    if (!control ||
        !control->reportReady.load(std::memory_order_acquire))
        return {};
    return {control, &*control->report};
}
LobbyService::Admission
LobbyService::hotOfferStatus(Completion<HotOfferStatus> complete)
{
    if (!complete)
        return std::unexpected(rpc::INVALID_ARGUMENT);
    if (!m_state->hotOffers)
        return std::unexpected(rpc::UNAVAILABLE);
    return m_state->normalCommand(
        State::NormalCommand::Kind::Status,
        std::nullopt,
        [weak = std::weak_ptr<State>(m_state),
         complete = std::move(complete)](Result<NormalAckStatus> value
        ) mutable
        {
            if (!value)
            {
                complete(std::unexpected(value.error()));
                return;
            }
            const auto state = weak.lock();
            if (!state)
            {
                complete(std::unexpected(rpc::UNAVAILABLE));
                return;
            }
            auto status = state->hotOffers->status();
            status.stopRequested = status.stopRequested ||
                                   value->stopRequested;
            complete(std::move(status));
        }
    );
}
std::shared_ptr<const HotOfferReport>
LobbyService::finalHotOfferReport() const noexcept
{
    const auto control = m_state->hotOffers;
    if (!control ||
        !control->reportReady.load(std::memory_order_acquire))
        return {};
    return {control, &*control->report};
}
void LobbyService::stop() noexcept
{
    try
    {
        m_state->stop();
    }
    catch (...)
    {
    }
}
LobbyService::QueueMetrics LobbyService::queueMetrics() const
{
    const auto state = m_state;
    const auto authority = state->authority->stats();
    const auto rooms = state->coordinator.stats();
    return {
        state->active.load(),
        authority.pending,
        rooms.queuedDataActions,
        rooms.queuedControlActions};
}
LobbyService::Stats LobbyService::stats() const noexcept
{
    const auto state = m_state;
    const auto observedArchiver = state->archiveObserver.load(
        std::memory_order_acquire
    );
    const auto authVersion = runtimeVersion(state->config.auth.runtime
    );
    const auto storageVersion = runtimeVersion(
        state->config.storage.runtime
    );
    const auto roomVersion = runtimeVersion(
        state->config.rooms.runtime
    );
    Stats result;
    result.authority = state->authority->stats();
    result.initialized = result.authority.initialized;
    result.archiveEnabled = bool(state->archive);
    if (observedArchiver)
        result.archiver = observedArchiver->stats();
    else
        result.archiver.stopped = !result.archiveEnabled ||
                                  state->stopped.load();
    if (state->archive)
        result.archive = state->archive->stats();
    else
    {
        result.archive.accepting = false;
        result.archive.writerStopped = result.archive.closed = true;
    }
    result.failed = result.authority.failed || state->fatal.load() ||
                    result.archiver.failed || result.archive.poisoned;
    result.stopping = state->stopping.load();
    result.stopped = state->stopped.load();
    result.readyReceiptsOnPublication =
        state->readyReceiptsOnPublication.load();
    result.roomInputsOnPublication = state->roomInputsOnPublication
                                         .load();
    result.roomQueriesOnPublication = state->roomQueriesOnPublication
                                          .load();
    result.matchStatusesOnPublication =
        state->matchStatusesOnPublication.load();
    result.roomInputServiceOverloaded =
        state->roomInputServiceOverloaded.load(
            std::memory_order_relaxed
        );
    result.authInflight = state->auth.inflight();
    result.storageInflight = state->storage.inflight();
    const auto rooms = state->coordinator.stats();
    result.roomInflight = rooms.rpcInflight;
    result.roomDataBytes = rooms.dataBytes;
    result.roomDataBytesPeak = rooms.dataBytesPeak;
    result.roomDataByteRejected = rooms.dataByteRejected;
    result.readyDispatchAdvances = rooms.readyDispatchAdvances;
    result.firstRosterDispatchAdvances =
        rooms.firstRosterDispatchAdvances;
    if (state->normalAck)
    {
        std::lock_guard lock(state->mutex);
        result.readyWaitCompleted = state->readyWaitCompleted;
        result.readyWaitAbandoned = state->readyWaitAbandoned;
    }
    result.coordinatorPending = rooms.inflight + rooms.walInflight +
                                rooms.migrations;
    result.active = state->physicalJobs() + state->background.load() +
                    result.coordinatorPending +
                    result.archiver.pending + result.archive.pending +
                    (state->normalAck &&
                             state->normalAck->pending.load(
                                 std::memory_order_acquire
                             )
                         ? 1
                         : 0);
    const auto snapshot = state->authority->snapshot();
    if (snapshot)
    {
        result.committedRevision = snapshot->revision;
        result.onlineRetained = snapshot->core.registry.entries.size(
        );
        for (const auto& entry : snapshot->core.registry.entries)
            if (entry.snapshot.presence == Presence::Online &&
                entry.leaseValid)
                ++result.onlineActive;
        result.roomIndexes = snapshot->core.registry.rooms.size();
        result.transports = snapshot->meta.transports_size();
        result.receipts = snapshot->meta.receipts_size();
        result.queued = snapshot->core.queue.metrics.queued;
        result.matchedPairs = snapshot->core.queue.metrics
                                  .matchedPairs;
        result.roomActors = snapshot->core.rooms.metrics.actors;
        result.roomTicks = snapshot->core.rooms.metrics.ticks;
        result.settlementsCommitted = snapshot->core.rooms.metrics
                                          .persistenceCommitted;
        result.settlementsBlocked = snapshot->core.rooms.metrics
                                        .blockedSettlements;
        const auto addCounter =
            [](std::uint64_t& total, std::uint64_t value)
        { total += std::min(value, UINT64_MAX - total); };
        // Retirement atomically moves these counters into the legacy
        // ledger.
        for (const auto& [id, image] : snapshot->roomImages)
        {
            (void)id;
            ++result.roomActors;
            addCounter(result.roomTicks, image->counters.ticks);
            addCounter(
                result.settlementsCommitted,
                image->counters.settlementsCommitted
            );
            if (image->managed && image->managed->persistenceBlocked)
                ++result.settlementsBlocked;
        }
        result.ready = (!result.archiveEnabled || observedArchiver) &&
                       !result.failed && !result.stopping &&
                       result.authority.ready &&
                       state->authReadyVersion.load(
                           std::memory_order_acquire
                       ) == authVersion &&
                       state->storageReadyVersion.load(
                           std::memory_order_acquire
                       ) == storageVersion &&
                       rooms.ready && snapshot->meta.ticket_next() &&
                       snapshot->meta.ticket_next() <=
                           snapshot->meta.ticket_last();
    }
    // Monotonic versions prevent a reload between independent
    // dependency reads from combining successful observations
    // belonging to different views.
    result.ready = result.ready &&
                   authVersion ==
                       runtimeVersion(state->config.auth.runtime) &&
                   storageVersion ==
                       runtimeVersion(state->config.storage.runtime
                       ) &&
                   roomVersion ==
                       runtimeVersion(state->config.rooms.runtime);
    return result;
}
} // namespace service::lobby
