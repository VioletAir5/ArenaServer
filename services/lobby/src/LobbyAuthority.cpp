/** @file
 * @brief Syncs complete disposable Lobby candidates before
 * publication and replies.
 */
#include "lobby/LobbyAuthority.h"
#include "runtime/TimerCancellation.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <deque>
#include <iterator>
#include <limits>
#include <map>
#include <mutex>
#include <set>
#include <span>
#include <stdexcept>
#include <tuple>
#include <type_traits>
#include <utility>
#include <vector>

#include <boost/asio/post.hpp>
#include <boost/asio/steady_timer.hpp>
#include <boost/asio/strand.hpp>
#include <google/protobuf/message.h>
#include <google/protobuf/unknown_field_set.h>
#include <spdlog/spdlog.h>

#include "CutoffBudget.h"
#include "IngressQos.h"
#include "MetadataFirstIndex.h"
#include "RoomIngress.h"
#include "lobby/LegacyRoomImport.h"
#include "lobby/ReplayArchive.h"
#include "logging/StructuredLog.h"
#include "room/RoomWire.h"
#include "rpc/Client.h"
#include "runtime/RuntimeConfig.h"
#include "storage.pb.h"

namespace service::lobby
{
namespace
{
/** @brief Selects the stable cohort of a server-reserved incarnation.
 */
bool inRoomCohort(
    std::uint64_t incarnation, std::uint32_t percent
) noexcept
{
    return ((incarnation % 100) * 61) % 100 < percent;
}

using Clock = LobbyAuthority::Clock;
using Error = LobbyAuthority::Error;
constexpr std::string_view coreKey = "authority/core";
constexpr std::string_view metadataKey = "authority/meta";
constexpr std::uint64_t idCeiling = std::uint64_t{1} << 63;

bool known(const google::protobuf::Message& message)
{
    return message.GetReflection()->GetUnknownFields(message).empty();
}
/** @brief Views optional validated context as its durable spelling.
 */
std::string_view traceParentValue(
    const std::optional<arena::tracing::TraceParent>& parent
) noexcept
{
    return parent ? parent->view() : std::string_view{};
}
bool validOptionalTraceParent(std::string_view value) noexcept
{
    return value.empty() ||
           arena::tracing::parseTraceParent(value).has_value();
}
std::int64_t nanos(Clock::time_point point) noexcept
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               point.time_since_epoch()
    )
        .count();
}
bool elapsed(
    Clock::time_point now,
    Clock::time_point before,
    std::chrono::milliseconds duration
) noexcept
{
    if (now < before)
        return false;
    const auto ticks = static_cast<std::uint64_t>(
                           now.time_since_epoch().count()
                       ) -
                       static_cast<std::uint64_t>(
                           before.time_since_epoch().count()
                       );
    return std::chrono::duration_cast<
               std::chrono::duration<std::uint64_t, std::milli>>(
               std::chrono::duration<std::uint64_t, Clock::period>{
                   ticks}
           )
               .count() >=
           static_cast<std::uint64_t>(duration.count());
}

bool pendingSettlementAck(
    const RoomDirectory& directory,
    RoomIdentity id,
    std::uint64_t matchId
)
{
    const auto* route = directory.find(id);
    if (!route)
        return false;
    for (const auto& input : route->inbox)
    {
        if (input.operation.kind != RoomIngressKind::Settlement)
            continue;
        const auto command = service::room::wire::decodeCommand(
            input.operation.payload
        );
        if (command &&
            command->kind ==
                service::room::RuntimeCommandKind::SettlementAck &&
            !command->caller && command->matchId == matchId &&
            command->committed)
            return true;
    }
    return false;
}
bool validMetadata(
    const LobbyAuthority::Snapshot& saved,
    const LobbyAuthority::Config& config,
    const RoomDirectory* prepared = nullptr
)
{
    const auto& meta = saved.meta;
    if (!known(meta) || meta.version() != 1 ||
        meta.boot_id() != config.bootId ||
        meta.reserved_epoch() < saved.core.registry.epochWatermark ||
        meta.incarnation_high_water() <
            saved.core.rooms.incarnationHighWater ||
        meta.transports_size() >
            static_cast<std::int64_t>(config.registry.maxPlayers) ||
        meta.receipts_size() >
            static_cast<std::int64_t>(config.maxReceipts) ||
        static_cast<std::size_t>(meta.transports_size()) +
                meta.receipts_size() + meta.settlements_size() +
                meta.pending_rooms_size() >
            authorityCodecMaxItems ||
        static_cast<std::size_t>(meta.settlements_size()) >
            std::min(
                config.rooms.maxRooms,
                authorityCodecMaxItems / 2
            ) * 2 ||
        meta.ByteSizeLong() > authorityCodecMaxBytes)
        return false;
    const auto next = meta.ticket_next(), last = meta.ticket_last();
    if ((next == 0) != (last == 0) || last >= idCeiling ||
        (next && (next > last + 1 ||
                  next <= saved.core.queue.lastDurableId)) ||
        saved.core.queue.lastDurableId > last ||
        !saved.core.queue.externalIds)
        return false;
    const detail::MetadataFirstIndex<RegistryEntryCheckpoint> entries(
        saved.core.registry.entries,
        [](const auto& entry)
        { return entry.snapshot.playerId.value(); }
    );
    const detail::MetadataFirstIndex<RegistryRoomCheckpoint>
        allocations(
            saved.core.registry.rooms,
            [](const auto& room) { return room.roomId.value(); }
        );
    if (saved.core.distributedRooms &&
        (!saved.core.rooms.actors.empty() ||
         !saved.core.rooms.matches.empty() ||
         !saved.core.rooms.roomCounters.empty()))
        return false;
    std::set<std::uint64_t> roomIds, incarnations, matchIds;
    for (const auto& actor : saved.core.rooms.actors)
        if (!roomIds.insert(actor.roomId.value()).second ||
            !actor.incarnation ||
            actor.incarnation > meta.incarnation_high_water() ||
            !incarnations.insert(actor.incarnation).second)
            return false;
    for (const auto& match : saved.core.rooms.matches)
    {
        if (!matchIds.insert(match.allocation.matchId).second)
            return false;
        const auto found = allocations.find(
            match.allocation.roomId.value()
        );
        const auto* allocation = found == allocations.end()
                                     ? nullptr
                                     : found->second;
        if (match.phase == RoomPhase::Finished)
        {
            if (allocation != nullptr)
                return false;
        }
        else if (
            allocation == nullptr ||
            !allocation->managed ||
            allocation->managed->matchId !=
                match.allocation.matchId ||
            allocation->managed->members != match.allocation.members
        )
            return false;
    }
    const auto* directory = prepared ? prepared
                                     : saved.directory.get();
    if (!directory)
        return false;
    for (const auto id : directory->ids())
    {
        if (roomIds.contains(id.room) || !id.incarnation ||
            id.incarnation > meta.incarnation_high_water() ||
            !incarnations.insert(id.incarnation).second)
            return false;
        const auto* route = directory->find(id);
        if (!route)
            return false;
        const auto view = saved.roomImages.find(id);
        if ((route->lifecycle != RoomRouteLifecycle::Retired) !=
                (view != saved.roomImages.end()) ||
            (view != saved.roomImages.end() && view->second &&
             !view->second->managed &&
             (route->matchJoinTraceParents[0] ||
              route->matchJoinTraceParents[1])))
            return false;
    }
    for (const auto& [id, image] : saved.roomImages)
    {
        if (!image || image->actor.roomId.value() != id.room ||
            image->actor.incarnation != id.incarnation ||
            !roomIds.insert(id.room).second)
            return false;
        if (!image->managed)
            continue;
        const auto& managed = *image->managed;
        if (!matchIds.insert(managed.allocation.matchId).second)
            return false;
        const auto found = allocations.find(id.room);
        const auto* allocation = found == allocations.end()
                                     ? nullptr
                                     : found->second;
        if (managed.phase == service::room::RuntimePhase::Finished)
        {
            if (allocation != nullptr)
                return false;
        }
        else
        {
            if (allocation == nullptr || !allocation->managed ||
                allocation->managed->matchId !=
                    managed.allocation.matchId)
                return false;
            for (std::size_t i = 0; i != 2; ++i)
            {
                const auto& member = allocation->managed->members[i];
                if (service::room::Member{
                        member.playerId,
                        member.sessionId,
                        member.roomEpoch} !=
                        managed.allocation.members[i] ||
                    member.initialMmr !=
                        managed.allocation.initialMmr[i])
                    return false;
            }
        }
    }
    std::set<std::uint64_t> pendingRooms;
    std::size_t pendingWithoutImage = 0;
    for (const auto& pending : meta.pending_rooms())
    {
        const RoomIdentity id{
            pending.room_id(),
            pending.incarnation()};
        const auto live = saved.roomImages.find(id);
        const bool stagedManual = !pending.match_id() &&
                                  live != saved.roomImages.end() &&
                                  !live->second->managed;
        if (stagedManual &&
            std::any_of(
                saved.core.registry.entries.begin(),
                saved.core.registry.entries.end(),
                [&](const auto& entry)
                {
                    return entry.snapshot.roomId &&
                           entry.snapshot.roomId->value() == id.room;
                }
            ))
            return false;
        if (!known(pending) || !pending.room_id() ||
            !pending.incarnation() || !pending.created_unix_ms() ||
            pending.deadline_nanos() <= 0 ||
            pending.movement_burst() >
                room::ActorConfig::maxMovementBurst ||
            (pending.dash_enabled() &&
             (!pending.match_id() ||
              pending.movement_burst() <
                  room::ActorConfig::dashDistance)) ||
            (stagedManual &&
             live->second->policy.actor.movementBurst !=
                 pending.movement_burst()) ||
            pending.incarnation() > meta.incarnation_high_water() ||
            !pendingRooms.insert(pending.room_id()).second ||
            (roomIds.contains(pending.room_id()) && !stagedManual) ||
            (!stagedManual &&
             !incarnations.insert(pending.incarnation()).second))
            return false;
        pendingWithoutImage += !stagedManual;
        const auto& firstTrace = pending.first_join_trace_id();
        const auto& secondTrace = pending.second_join_trace_id();
        const auto& firstParent = pending.first_join_traceparent();
        const auto& secondParent = pending.second_join_traceparent();
        if ((!firstTrace.empty() &&
             !arena::logging::readTraceId(firstTrace)) ||
            (!secondTrace.empty() &&
             !arena::logging::readTraceId(secondTrace)) ||
            !validOptionalTraceParent(firstParent) ||
            !validOptionalTraceParent(secondParent) ||
            (!pending.match_id() &&
             (!firstTrace.empty() || !secondTrace.empty() ||
              !firstParent.empty() || !secondParent.empty())))
            return false;
        if (pending.match_id())
        {
            if (pending.match_id() >= idCeiling ||
                pending.room_id() !=
                    (idCeiling | pending.match_id()) ||
                !matchIds.insert(pending.match_id()).second)
                return false;
            const auto found = allocations.find(pending.room_id());
            const auto* allocation = found == allocations.end()
                                         ? nullptr
                                         : found->second;
            if (allocation == nullptr || !allocation->managed ||
                allocation->managed->matchId != pending.match_id())
                return false;
            using Source = std::
                pair<std::string_view, std::string_view>;
            std::array<Source, 2> sources{};
            std::size_t pins = 0;
            for (const auto& ticket : saved.core.queue.entries)
                if (ticket.matchId == pending.match_id() &&
                    ticket.active && !ticket.reclaimFrom &&
                    !ticket.roomId)
                {
                    if (pins == sources.size())
                        return false;
                    sources[pins++] = {
                        ticket.joinTrace.view(),
                        traceParentValue(ticket.joinTraceParent)};
                }
            const Source first{firstTrace, firstParent};
            const Source second{secondTrace, secondParent};
            if (pins != sources.size() ||
                !((first == sources[0] && second == sources[1]) ||
                  (first == sources[1] && second == sources[0])))
                return false;
        }
        else if (pending.room_id() >= idCeiling)
            return false;
    }
    if (roomIds.size() + pendingWithoutImage > config.rooms.maxRooms)
        return false;
    for (const auto& allocation : saved.core.registry.rooms)
        if (allocation.managed &&
            !matchIds.contains(allocation.managed->matchId))
            return false;
    std::set<std::uint64_t> handles, players;
    std::set<std::pair<std::string, std::uint64_t>> external;
    for (const auto& transport : meta.transports())
    {
        const auto entry = entries.find(transport.player_id());
        if (!known(transport) ||
            transport.gateway_instance().empty() ||
            transport.gateway_instance().size() > 128 ||
            !transport.connection_id() || !transport.handle() ||
            transport.handle() > meta.transport_high_water() ||
            !transport.player_id() || !transport.epoch() ||
            transport.epoch() > meta.reserved_epoch() ||
            transport.token_expires_at_unix() <= 0 ||
            !handles.insert(transport.handle()).second ||
            !players.insert(transport.player_id()).second ||
            !external
                 .emplace(
                     transport.gateway_instance(),
                     transport.connection_id()
                 )
                 .second ||
            entry == entries.end())
            return false;
        const auto& current = *entry->second;
        if (current.snapshot.presence != Presence::Online ||
            current.snapshot.connectionId != transport.handle() ||
            current.snapshot.epoch != transport.epoch() ||
            current.expiresAt != transport.token_expires_at_unix())
            return false;
    }
    for (const auto& entry : saved.core.registry.entries)
        if (entry.snapshot.presence == Presence::Online &&
            !players.contains(entry.snapshot.playerId.value()))
            return false;
    std::set<std::string> receipts;
    for (const auto& receipt : meta.receipts())
    {
        arena::protocol::Envelope reply;
        if (!known(receipt) || receipt.key().empty() ||
            receipt.key().size() > 256 ||
            !receipts.insert(receipt.key()).second ||
            !receipt.method() ||
            receipt.request_fingerprint().empty() ||
            receipt.request_fingerprint().size() > 64 ||
            !receipt.player_id() || !receipt.session_id() ||
            receipt.session_id() >
                saved.core.registry.sessionWatermark ||
            !receipt.epoch() ||
            receipt.epoch() > meta.reserved_epoch() ||
            receipt.account().size() > 128 ||
            receipt.credential_kind() > 1 ||
            receipt.reply().empty() ||
            receipt.reply().size() > authorityCodecMaxBytes ||
            !reply.ParseFromString(receipt.reply()) ||
            reply.payload_case() ==
                arena::protocol::Envelope::PAYLOAD_NOT_SET ||
            reply.has_login_request())
            return false;
        if ((!receipt.prior_epoch()) !=
                (!receipt.prior_expires_at_unix()) ||
            receipt.prior_expires_at_unix() < 0 ||
            receipt.prior_epoch() > meta.reserved_epoch())
            return false;
    }
    std::set<std::uint64_t> settlements;
    for (const auto& delivery : meta.settlements())
    {
        arena::storage::SaveResultRequest request;
        const auto& first = delivery.first_join_trace_id();
        const auto& second = delivery.second_join_trace_id();
        const auto& firstParent = delivery.first_join_traceparent();
        const auto& secondParent = delivery.second_join_traceparent();
        const auto& primary = first.empty() ? second : first;
        if ((!first.empty() && !arena::logging::readTraceId(first)) ||
            (!second.empty() && !arena::logging::readTraceId(second)
            ) ||
            !validOptionalTraceParent(firstParent) ||
            !validOptionalTraceParent(secondParent) ||
            (delivery.attempts() && !primary.empty() &&
             delivery.trace_id() != primary))
            return false;
        if (!known(delivery) || !delivery.match_id() ||
            !settlements.insert(delivery.match_id()).second ||
            delivery.stable_idempotency_key().empty() ||
            delivery.stable_idempotency_key().size() > 256 ||
            delivery.max_attempts() == 0 ||
            delivery.max_attempts() > 64 ||
            delivery.attempts() > delivery.max_attempts() ||
            (!delivery.trace_id().empty() &&
             (!delivery.attempts() ||
              !arena::logging::readTraceId(delivery.trace_id()))) ||
            delivery.phase() <
                arena::lobby_meta::SettlementDelivery::PENDING ||
            delivery.phase() >
                arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED ||
            delivery.retry_base_ms() == 0 ||
            delivery.retry_base_ms() > delivery.retry_max_ms() ||
            delivery.retry_max_ms() > 30000 ||
            delivery.deadline_nanos() <=
                delivery.first_attempt_nanos() ||
            static_cast<std::uint64_t>(delivery.deadline_nanos()) -
                    static_cast<std::uint64_t>(
                        delivery.first_attempt_nanos()
                    ) >
                3600000000000ULL ||
            delivery.next_attempt_nanos() <
                delivery.first_attempt_nanos() ||
            delivery.next_attempt_nanos() >
                delivery.deadline_nanos() ||
            ((delivery.phase() ==
                  arena::lobby_meta::SettlementDelivery::IN_FLIGHT ||
              delivery.phase() ==
                  arena::lobby_meta::SettlementDelivery::
                      OUTCOME_UNKNOWN ||
              delivery.phase() ==
                  arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED
             ) &&
             !delivery.attempts()) ||
            delivery.request().empty() ||
            delivery.request().size() > authorityCodecMaxBytes ||
            !request.ParseFromString(delivery.request()) ||
            !known(request) || !request.has_match() ||
            !known(request.match()) ||
            request.match().match_id() != delivery.match_id() ||
            !request.match().room_id() ||
            request.match().participants_size() != 2 ||
            request.match().result_version() != 1 ||
            (request.match().state() != "completed" &&
             request.match().state() != "aborted"))
            return false;
        const auto& record = request.match();
        if (record.room_id() !=
                ((std::uint64_t{1} << 63) | record.match_id()) ||
            record.match_id() >= idCeiling)
            return false;
        for (int index = 0; index < record.participants_size();
             ++index)
        {
            const auto& member = record.participants(index);
            if (!known(member) || !member.player_id() ||
                !member.session_id() || !member.membership_epoch() ||
                member.session_id() >
                    saved.core.registry.sessionWatermark ||
                member.slot() != static_cast<unsigned>(index + 1) ||
                member.initial_mmr() > 10000 ||
                member.last_dx() < -1 || member.last_dx() > 1 ||
                member.last_dy() < -1 || member.last_dy() > 1 ||
                member.final_x() <
                    -config.rooms.actor.positionLimit ||
                member.final_x() > config.rooms.actor.positionLimit ||
                member.final_y() <
                    -config.rooms.actor.positionLimit ||
                member.final_y() > config.rooms.actor.positionLimit ||
                (index && record.participants(index - 1).player_id(
                          ) >= member.player_id()))
                return false;
        }
        const auto match = std::find_if(
            saved.core.rooms.matches.begin(),
            saved.core.rooms.matches.end(),
            [&](const auto& value) {
                return value.allocation.matchId ==
                       delivery.match_id();
            }
        );
        if (match == saved.core.rooms.matches.end())
        {
            const service::room::RuntimeManaged* managed = nullptr;
            RoomIdentity managedId;
            for (const auto& [id, image] : saved.roomImages)
            {
                if (image->managed &&
                    image->managed->allocation.matchId ==
                        delivery.match_id())
                {
                    managed = &*image->managed;
                    managedId = id;
                }
            }
            if (!managed)
            {
                if (delivery.phase() !=
                    arena::lobby_meta::SettlementDelivery::
                        ACKNOWLEDGED)
                    return false;
            }
            else
            {
                const auto* route = directory->find(managedId);
                if (!route ||
                    route->matchJoinTraces[0].view() != first ||
                    route->matchJoinTraces[1].view() != second ||
                    traceParentValue(route->matchJoinTraceParents[0]
                    ) != firstParent ||
                    traceParentValue(route->matchJoinTraceParents[1]
                    ) != secondParent ||
                    !managed->result ||
                    managed->result->finalTick !=
                        record.final_tick() ||
                    managed->result->finalChecksum !=
                        record.final_checksum() ||
                    managed->result->roomId.value() !=
                        record.room_id() ||
                    (delivery.phase() ==
                         arena::lobby_meta::SettlementDelivery::
                             ACKNOWLEDGED &&
                     managed->phase !=
                         service::room::RuntimePhase::Finished &&
                     !(managed->phase ==
                           service::room::RuntimePhase::Settling &&
                       pendingSettlementAck(
                           *directory,
                           managedId,
                           delivery.match_id()
                       ))))
                    return false;
                for (std::size_t i = 0; i != 2; ++i)
                {
                    const auto& member = managed->allocation
                                             .members[i];
                    const auto& stored = record.participants(
                        static_cast<int>(i)
                    );
                    if (member.playerId.value() !=
                            stored.player_id() ||
                        member.sessionId.value() !=
                            stored.session_id() ||
                        member.epoch != stored.membership_epoch() ||
                        managed->allocation.initialMmr[i] !=
                            stored.initial_mmr())
                        return false;
                }
            }
        }
        else
        {
            if (!match->result ||
                match->result->finalTick != record.final_tick() ||
                match->result->finalChecksum !=
                    record.final_checksum() ||
                match->allocation.roomId.value() !=
                    record.room_id() ||
                (delivery.phase() ==
                     arena::lobby_meta::SettlementDelivery::
                         ACKNOWLEDGED &&
                 match->phase != RoomPhase::Finished))
                return false;
            for (std::size_t index = 0;
                 index < match->allocation.members.size();
                 ++index)
            {
                const auto& member = match->allocation.members[index];
                const auto& stored = record.participants(
                    static_cast<int>(index)
                );
                if (member.playerId.value() != stored.player_id() ||
                    member.sessionId.value() != stored.session_id() ||
                    member.roomEpoch != stored.membership_epoch() ||
                    member.initialMmr != stored.initial_mmr())
                    return false;
            }
        }
    }
    return true;
}
Error mapError(AtomicJournal::Error error) noexcept
{
    switch (error)
    {
    case AtomicJournal::Error::Capacity:
        return Error::Capacity;
    case AtomicJournal::Error::OutcomeUnknown:
        return Error::OutcomeUnknown;
    case AtomicJournal::Error::Conflict:
        return Error::InvalidState;
    case AtomicJournal::Error::Unavailable:
        return Error::Unavailable;
    }
    return Error::Unavailable;
}
using Images = LobbyAuthority::Snapshot::RoomImages;
constexpr std::array<std::uint64_t RoomMetrics::*, 11> roomCounters{
    &RoomMetrics::ticks,
    &RoomMetrics::applied,
    &RoomMetrics::rejected,
    &RoomMetrics::duplicates,
    &RoomMetrics::battlesStarted,
    &RoomMetrics::battlesCompleted,
    &RoomMetrics::battlesAborted,
    &RoomMetrics::persistenceSubmitted,
    &RoomMetrics::persistenceRejected,
    &RoomMetrics::persistenceFailed,
    &RoomMetrics::persistenceCommitted};
void stripGauges(RoomMetrics& metrics)
{
    metrics.actors = metrics
                         .managedMatches = metrics
                                               .retainedResults = 0;
    metrics.pendingSettlements = metrics.blockedSettlements = 0;
}
RoomCheckpoint
emptyLegacy(const RoomServiceConfig& config, Clock::time_point now)
{
    RoomPolicy policy{
        config.maxRooms,
        config.maxPending,
        config.maxPendingPerRoom,
        config.maxCatchUp,
        config.actor,
        config.battleDurationTicks,
        config.readyTimeoutTicks,
        config.resultRetention,
        config.persistenceAdmissionAttempts,
        config.persistenceRetryBase,
        config.persistenceRetryMax,
        true,
        true,
        false,
        false};
    RoomCheckpoint
        saved{policy, {}, {}, {}, now, true, true, true, 0};
    saved.counterVersion = 1;
    return saved;
}
bool samePolicy(const RoomPolicy& a, const RoomPolicy& b)
{
    const auto fields = [](const RoomPolicy& p)
    {
        return std::tie(
            p.maxRooms,
            p.maxPending,
            p.maxPendingPerRoom,
            p.maxCatchUp,
            p.actor,
            p.battleDurationTicks,
            p.readyTimeoutTicks,
            p.resultRetention,
            p.persistenceAdmissionAttempts,
            p.persistenceRetryBase,
            p.persistenceRetryMax,
            p.externalTicks,
            p.externalSettlement,
            p.callbackSettlement,
            p.archives
        );
    };
    return fields(a) == fields(b);
}
void normalizeLegacy(RoomCheckpoint& saved)
{
    if (!saved.counterVersion)
    {
        if (!saved.roomCounters.empty())
            throw std::invalid_argument(
                "legacy v0 has explicit contributions"
            );
        saved.unattributedCounters = saved.metrics;
        stripGauges(saved.unattributedCounters);
        for (const auto& actor : saved.actors)
            saved.roomCounters.push_back(
                {actor.roomId, actor.tick, false, {}}
            );
        saved.counterVersion = 1;
    }
    if (saved.counterVersion != 1)
        throw std::invalid_argument("unknown room counter schema");
    saved.metrics = saved.unattributedCounters;
    stripGauges(saved.metrics);
    saved.metrics.actors = saved.actors.size();
    for (const auto& contribution : saved.roomCounters)
        for (const auto member : roomCounters)
        {
            if (contribution.counters.*member >
                UINT64_MAX - saved.metrics.*member)
                throw std::invalid_argument(
                    "room counter ledger overflow"
                );
            saved.metrics.*member += contribution.counters.*member;
        }
    for (const auto& match : saved.matches)
    {
        if (match.phase == RoomPhase::Finished)
            ++saved.metrics.retainedResults;
        else
            ++saved.metrics.managedMatches;
        if (match.phase == RoomPhase::Settling)
        {
            ++saved.metrics.pendingSettlements;
            saved.metrics
                .blockedSettlements += match.persistenceBlocked;
        }
    }
}
bool hasDistributedMatch(const Images& images, std::uint64_t match)
{
    return std::any_of(
        images.begin(),
        images.end(),
        [&](const auto& pair)
        {
            return pair.second->managed &&
                   pair.second->managed->allocation.matchId == match;
        }
    );
}
std::shared_ptr<const service::room::RuntimeImage>
decodeProjection(RoomIdentity id, const RoomWorkerImage& value)
{
    auto image = service::room::wire::decodeImage(value.checkpoint);
    if (!image || image->actor.roomId.value() != id.room ||
        image->actor.incarnation != id.incarnation ||
        image->actor.tick != value.tick ||
        image->actor.checksum != value.checksum ||
        image->logicalCutoff != value.logicalTick)
        throw std::invalid_argument(
            "worker image differs from committed route metadata"
        );
    return std::make_shared<const service::room::RuntimeImage>(
        std::move(*image)
    );
}
void addRetiredCounters(
    RoomMetrics& target, const service::room::RuntimeCounters& c
)
{
    RoomMetrics values;
    values.ticks = c.ticks;
    values.applied = c.applied;
    values.rejected = c.rejected;
    values.duplicates = c.duplicates;
    values.battlesStarted = c.battlesStarted;
    values.battlesCompleted = c.battlesCompleted;
    values.battlesAborted = c.battlesAborted;
    values.persistenceSubmitted = c.settlementIntents;
    values.persistenceCommitted = c.settlementsCommitted;
    values.persistenceFailed = c.settlementsFailed;
    for (const auto member : roomCounters)
        if (values.*member > UINT64_MAX - target.*member)
            throw std::invalid_argument("retired room ledger overflow"
            );
    for (const auto member : roomCounters)
        target.*member += values.*member;
}
Images projectImages(
    const RoomDirectory& directory,
    const LobbyAuthority::Snapshot* previous
)
{
    Images images;
    images.reserve(directory.size());
    for (const auto id : directory.ids())
    {
        const auto* route = directory.find(id);
        if (!route || route->lifecycle == RoomRouteLifecycle::Retired)
            continue;
        if (previous && previous->directory)
        {
            const auto* old = previous->directory->find(id);
            const auto image = previous->roomImages.find(id);
            // Shared immutable records already prove the same image.
            if (old && (old == route || old->image == route->image) &&
                image != previous->roomImages.end())
            {
                images.emplace_hint(images.end(), id, image->second);
                continue;
            }
        }
        auto image = service::room::wire::decodeImage(
            route->image.checkpoint
        );
        if (!image || image->actor.roomId.value() != id.room ||
            image->actor.incarnation != id.incarnation ||
            image->actor.tick != route->image.tick ||
            image->actor.checksum != route->image.checksum ||
            image->logicalCutoff != route->image.logicalTick)
            throw std::invalid_argument(
                "worker image metadata differs from directory"
            );
        images.emplace_hint(
            images.end(),
            id,
            std::make_shared<const service::room::RuntimeImage>(
                std::move(*image)
            )
        );
    }
    return images;
}
/** @brief Retains diagnostic values prepared before journal
 * admission. */
struct RoomPublicationEvent
{
    std::shared_ptr<const service::room::RuntimeImage> image;
    bool tick{false}, phase{false}, result{false};
};
std::string_view phaseName(service::room::RuntimePhase phase) noexcept
{
    using Phase = service::room::RuntimePhase;
    switch (phase)
    {
    case Phase::Forming:
        return "Forming";
    case Phase::Ready:
        return "Ready";
    case Phase::Playing:
        return "Playing";
    case Phase::Settling:
        return "Settling";
    case Phase::Finished:
        return "Finished";
    }
    return "Unknown";
}
std::string_view reasonName(service::room::RuntimeReason reason
) noexcept
{
    using Reason = service::room::RuntimeReason;
    switch (reason)
    {
    case Reason::Completed:
        return "Completed";
    case Reason::MemberUnavailable:
        return "MemberUnavailable";
    case Reason::ReadyTimeout:
        return "ReadyTimeout";
    }
    return "Unknown";
}
std::vector<RoomPublicationEvent> roomPublicationEvents(
    const LobbyAuthority::Snapshot& before,
    const LobbyAuthority::Snapshot& after,
    std::span<const RoomIdentity> changedRooms
)
{
    // The same immutable map has identical membership and images, so
    // tick, phase and newly present result predicates are all false.
    // A managed previous image also exists: the legacy-Core branch
    // below is unreachable even when Core/Meta changed independently.
    if (&before.roomImages == &after.roomImages)
        return {};
    std::vector<RoomPublicationEvent> events;
    for (const auto id : changedRooms)
    {
        const auto next = after.roomImages.find(id);
        if (next == after.roomImages.end())
            continue;
        const auto& image = next->second;
        const auto old = before.roomImages.find(id);
        const bool tick = old != before.roomImages.end() &&
                          old->second->actor.tick < image->actor.tick;
        if (!image->managed)
        {
            if (tick)
                events.push_back({image, true, false, false});
            continue;
        }
        const auto* previous = old != before.roomImages.end() &&
                                       old->second->managed
                                   ? &*old->second->managed
                                   : nullptr;
        // Adopting an existing legacy value does not replay its
        // history.
        if (!previous &&
            std::any_of(
                before.core.rooms.matches.begin(),
                before.core.rooms.matches.end(),
                [&](const auto& match)
                {
                    return match.allocation.matchId ==
                           image->managed->allocation.matchId;
                }
            ))
            continue;
        const auto& managed = *image->managed;
        const bool phase = !previous ||
                           previous->phase != managed.phase;
        const bool result = managed.result &&
                            (!previous || !previous->result);
        if (tick || phase || result)
            events.push_back({image, tick, phase, result});
    }
    return events;
}
/** @brief Emits only acknowledged transitions; diagnostics cannot
 * undo publication. */
void logRoomPublications(
    const std::vector<RoomPublicationEvent>& events,
    Clock::time_point acknowledged
) noexcept
{
    for (const auto& event : events)
    {
        const auto& image = *event.image;
        if (event.tick)
            try
            {
                spdlog::info(
                    "event=room_tick room_id={} incarnation={} "
                    "tick={} checksum={} durable_ack_mono_ns={}",
                    image.actor.roomId.value(),
                    image.actor.incarnation,
                    image.actor.tick,
                    image.actor.checksum,
                    nanos(acknowledged)
                );
            }
            catch (...)
            {
            }
        if (!image.managed)
            continue;
        const auto& managed = *image.managed;
        if (event.phase)
            try
            {
                spdlog::info(
                    "event=room_phase match_id={} room_id={} "
                    "phase={} "
                    "tick={} played_ticks={} checksum={}",
                    managed.allocation.matchId,
                    image.actor.roomId.value(),
                    phaseName(managed.phase),
                    image.actor.tick,
                    managed.playedTicks,
                    image.actor.checksum
                );
            }
            catch (...)
            {
            }
        if (event.result)
            try
            {
                const auto& result = *managed.result;
                spdlog::info(
                    "event=room_result result_id={} match_id={} "
                    "room_id={} reason={} final_tick={} checksum={}",
                    result.resultId,
                    managed.allocation.matchId,
                    image.actor.roomId.value(),
                    reasonName(result.reason),
                    result.finalTick,
                    result.finalChecksum
                );
            }
            catch (...)
            {
            }
    }
}
} // namespace

/** @brief Shares validated Core values without retaining a previous
 * domain. */
struct LobbyAuthority::Snapshot::CoreBacking
{
    /// Full validated registry, queue and passive legacy values.
    CoreCheckpoint core;
    /// Exact canonical encoding sealed before publication.
    std::string encodedCore;
    /// Full model projection fixed Registry order and passive counter
    /// normalization.
    bool heartbeatStable{false};
};
/** @brief Owns one metadata generation and an immutable Core leaf. */
struct LobbyAuthority::Snapshot::DomainBacking
{
    /// Flat immutable leaf; never retains an earlier Snapshot or
    /// domain.
    std::shared_ptr<const CoreBacking> core;
    /// This generation's independent transport and receipt metadata.
    arena::lobby_meta::Metadata meta;
    /// Exact metadata bytes sealed before journal admission.
    std::string encodedMeta;
};
/** @brief Owns a complete projection without a parent Snapshot chain.
 */
struct LobbyAuthority::Snapshot::ImageBacking
{
    /// Immutable map values once the constructor returns.
    Images values;
    /** @brief Moves one fully prepared projection into its leaf
     * owner.
     * @param[in] projected Complete decoded or shared-image
     * projection.
     */
    explicit ImageBacking(Images projected)
        : values(std::move(projected))
    {
    }
};
struct LobbyAuthority::Snapshot::RoomChanges
{
    // Weak identity distinguishes a skipped commit without keeping
    // a predecessor snapshot or its values alive.
    std::weak_ptr<const Snapshot> predecessor;
    std::vector<RoomIdentity> rooms;
};
std::optional<std::span<const RoomIdentity>>
LobbyAuthority::Snapshot::roomChangesSince(
    const std::weak_ptr<const Snapshot>& predecessor
) const noexcept
{
    if (!m_roomChanges ||
        m_roomChanges->predecessor.owner_before(predecessor) ||
        predecessor.owner_before(m_roomChanges->predecessor))
        return std::nullopt;
    return m_roomChanges->rooms;
}

LobbyAuthority::Snapshot::Snapshot(
    std::shared_ptr<const DomainBacking> domain,
    std::shared_ptr<const ImageBacking> images
)
    : m_domain(std::move(domain))
    , m_images(std::move(images))
    , core(m_domain->core->core)
    , meta(m_domain->meta)
    , roomImages(m_images->values)
{
}
LobbyAuthority::Snapshot::Snapshot(const Snapshot& other)
    : m_domain(other.m_domain)
    , m_images(other.m_images)
    , m_roomChanges(other.m_roomChanges)
    , revision(other.revision)
    , core(m_domain->core->core)
    , meta(m_domain->meta)
    , directory(other.directory)
    , roomImages(m_images->values)
{
}
LobbyAuthority::Snapshot::Snapshot(Snapshot&& other) noexcept
    : m_domain(other.m_domain)
    , m_images(other.m_images)
    , m_roomChanges(other.m_roomChanges)
    , revision(other.revision)
    , core(m_domain->core->core)
    , meta(m_domain->meta)
    , directory(std::move(other.directory))
    , roomImages(m_images->values)
{
    // Moving a view keeps both domain and image-map references
    // readable.
}

struct LobbyAuthority::WorkingState::Auxiliary
{
    arena::lobby_meta::Metadata meta;
    Clock::time_point now;
    std::int64_t wall;
    bool collect{true};
    std::vector<SessionBinding> revoked;
    std::optional<RoomMigration::Candidate> directoryCandidate;
};
LobbyAuthority::WorkingState::WorkingState(
    std::shared_ptr<Auxiliary> auxiliary,
    std::shared_ptr<const Snapshot> source
)
    : m_aux(std::move(auxiliary))
    , base(std::move(source))
    , meta(m_aux->meta)
    , now(m_aux->now)
    , wallNow(m_aux->wall)
{
}
LobbyAuthority::WorkingState::~WorkingState()
{
    m_aux->collect = false;
    queue.reset();
    online.reset();
}
std::function<std::int64_t()>
LobbyAuthority::WorkingState::leaseClock() const
{
    return [aux = m_aux] { return aux->wall; };
}
OnlineRegistry::KickFactory
LobbyAuthority::WorkingState::kickFactory() const
{
    return [aux = m_aux](SessionBinding binding)
    {
        return [aux, binding]
        {
            if (aux->collect)
                aux->revoked.push_back(binding);
        };
    };
}

std::shared_ptr<arena::lobby_meta::Metadata>
LobbyAuthority::WorkingState::metadataHandle() const
{
    return {m_aux, &m_aux->meta};
}

struct LobbyAuthority::HeartbeatData
{
    HeartbeatIntent intent;
    std::vector<std::uint64_t> revoked;
    std::shared_ptr<const std::atomic<int>> externalCancellation;

    /** @brief Uses the same lease interpreter for closed and full
     * preparation. */
    void
    apply(arena::lobby_meta::Metadata& meta, Clock::time_point now)
    {
        revoked.clear();
        using Key = std::pair<std::string_view, std::uint64_t>;
        const detail::
            MetadataFirstIndex<arena::lobby_meta::Transport, Key>
                transports(
                    meta.transports(),
                    [](const auto& value) -> Key {
                        return {
                            value.gateway_instance(),
                            value.connection_id()};
                    }
                );
        for (const auto id : intent.connections)
        {
            const auto found = transports.find(
                {intent.gatewayInstance, id}
            );
            if (found == transports.end())
                revoked.push_back(id);
            else
            {
                const auto value = nanos(now);
                const auto delta = std::chrono::duration_cast<
                                       std::chrono::nanoseconds>(
                                       intent.transportLease
                )
                                       .count();
                if (value > INT64_MAX - delta)
                    throw std::overflow_error(
                        "Lobby deadline exhausted"
                    );
                meta.mutable_transports(
                        static_cast<int>(found->ordinal)
                )
                    ->set_lease_deadline_nanos(value + delta);
            }
        }
    }
};

struct LobbyAuthority::State : std::enable_shared_from_this<State>
{
    /** @brief Owns one optional wake callback independently of its
     * caller. */
    struct Publication
    {
        /// Immutable callable may be acquired by publication before
        /// cancel.
        const std::function<void()> notify;
        /// Cancellation is nonblocking and fences only this
        /// generation.
        std::atomic<bool> enabled{true};
        explicit Publication(std::function<void()> callback)
            : notify(std::move(callback))
        {
        }
    };
    /** @brief Isolates optional wake failures from already durable
     * state. */
    void notifyPublication(const std::shared_ptr<Publication>& entry
    ) noexcept
    {
        if (!entry || !entry->enabled.load(std::memory_order_acquire))
            return;
        try
        {
            entry->notify();
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            ++counts.callbackFailures;
        }
    }
    /** @brief Acquires both bounded slots before invoking outside the
     * mutex. Queue room reply work before general scheduling work. */
    void notifyPublication(bool roomChanged) noexcept
    {
        std::shared_ptr<Publication> all, room;
        {
            std::lock_guard lock(mutex);
            all = publications[false];
            if (roomChanged)
                room = publications[true];
        }
        notifyPublication(room);
        notifyPublication(all);
    }
    struct CaptureSlot
    {
        std::optional<Reply> reply;
        bool open{true}, invalid{false};
    };
    struct Job
    {
        Mutation mutation;
        Completion complete;
        Clock::time_point deadline;
        std::shared_ptr<std::atomic<bool>> cancelled;
        bool atTick;
        MutationMode mode{MutationMode::Control};
        /// Only submitHeartbeat can construct this private closed
        /// interpreter.
        std::shared_ptr<HeartbeatData> heartbeat{};
        /** @brief Limits this shared draft to authenticated ticket
         * operations. */
        bool batchesMatchControl() const noexcept
        {
            return mode == MutationMode::MatchJoin ||
                   mode == MutationMode::MatchStatus;
        }
        std::uint64_t roomSequence{0};
        RoomBuilder roomBuilder;
        RoomBudget roomBudget;
        /// Closed ingress owns no arbitrary business mutator.
        std::optional<RoomIngress> ingress;
        IngressCompletion ingressComplete;
        /// Candidate-only selector; delivered only with its physical
        /// ACK.
        std::optional<RoomIngressReceipt> ingressReceipt;
        /// A safe alias retains the caller's cancellation storage.
        std::shared_ptr<const std::atomic<int>> externalCancellation;
        /// Exact-generation credit survives the physical callback
        /// body.
        std::optional<detail::IngressQos::Loan> ingressQosLoan;
        Clock::time_point timingQueuedAt{};
        bool timingQueued{false}, timingSelected{false};
    };
    struct ScheduledAdmission
    {
        RoomIdentity room;
        std::uint64_t ordinal, logical;
        Clock::time_point due;
    };
    struct ScheduleCell
    {
        std::optional<Clock::time_point> firstDue;
        std::uint64_t observedDue{0}, admitted{0}, manualTarget{0};
        std::uint64_t blockedRevision{0};
        std::optional<ScheduledAdmission> pending;
    };
    /** @brief Borrows one already validated candidate and its
     * generated Tick suffix until this transaction finishes. */
    struct CutoffRegistryIndex
    {
        std::weak_ptr<const Snapshot::CoreBacking> core;
        std::map<std::uint64_t, const OnlineSnapshot*> players;
        std::map<std::uint64_t, std::vector<const OnlineSnapshot*>>
            rosters;
    };
    const CutoffRegistryIndex& cutoffRegistry(const Snapshot& source)
    {
        const auto& core = source.m_domain->core;
        if (cutoffIndex.core.lock() != core)
        {
            CutoffRegistryIndex next;
            for (const auto& entry : source.core.registry.entries)
            {
                const auto& player = entry.snapshot;
                next.players.emplace(
                    player.playerId.value(),
                    &player
                );
                if (player.roomId)
                    next.rosters[player.roomId->value()].push_back(
                        &player
                    );
            }
            next.core = core;
            cutoffIndex = std::move(next);
        }
        return cutoffIndex;
    }
    struct GeneratedTickSuffixProof
    {
        /// Exact immutable values read by the initial full
        /// validation.
        const RegistryCheckpoint* registry{nullptr};
        const arena::lobby_meta::Metadata* meta{nullptr};
        /// Actual seeded plan and append-only command container.
        const RoomDirectory* seeded{nullptr};
        const std::vector<RoomDirectoryCommand>* commands{nullptr};
        /// Only this generated suffix may extend the validated
        /// prefix.
        std::size_t begin{0}, end{0};
        /// Same once-frozen time used by both directory plans.
        std::int64_t now{0};
        /** @brief Falls back unless every borrowed input and Tick
         * suffix still belongs to this preparation. */
        bool covers(
            const Snapshot& candidate,
            const RoomDirectory& seed,
            const std::vector<RoomDirectoryCommand>& changes,
            std::size_t prefix,
            std::int64_t frozenNow
        ) const noexcept
        {
            if (registry != &candidate.core.registry ||
                meta != &candidate.meta || seeded != &seed ||
                commands != &changes || begin != prefix ||
                end != changes.size() || begin > end ||
                now != frozenNow)
                return false;
            for (auto index = begin; index != end; ++index)
            {
                const auto* accepted = std::get_if<RoomAccept>(
                    &changes[index]
                );
                if (!accepted ||
                    accepted->operation.kind != RoomIngressKind::Tick)
                    return false;
            }
            return true;
        }
    };
    struct FrozenSnapshot
    {
        // Mutable ownership exists only while this unexposed
        // candidate is being validated/encoded. encode() seals it
        // before admission.
        std::shared_ptr<Snapshot::DomainBacking> domain;
        std::shared_ptr<Snapshot> snapshot;
        /// Full freeze alone owns this mutable leaf until encode
        /// seals it.
        std::shared_ptr<Snapshot::CoreBacking> core;
    };
    /** @brief Retains immutable owners before binding public views.
     * @param[in] domain Retained domain owner.
     * @param[in] images Complete image-map owner.
     */
    static std::shared_ptr<Snapshot> makeSnapshot(
        std::shared_ptr<const Snapshot::DomainBacking> domain,
        std::shared_ptr<const Snapshot::ImageBacking> images
    )
    {
        return std::shared_ptr<Snapshot>(
            new Snapshot(std::move(domain), std::move(images))
        );
    }
    /** @brief Reuses only projections preserved by every planned
     * command.
     * @param[in] planned Exact successful directory plan.
     * @param[in] previous Committed source retained by this
     * transaction.
     * @param[in] changes Commands used to produce the successful
     * plan.
     */
    static std::shared_ptr<const Snapshot::ImageBacking> imageBacking(
        const RoomDirectory& planned,
        const Snapshot* previous,
        const std::vector<RoomDirectoryCommand>& changes
    )
    {
        if (previous && previous->directory && previous->m_images &&
            std::all_of(
                changes.begin(),
                changes.end(),
                [](const auto& command)
                {
                    return std::holds_alternative<RoomAccept>(command
                           ) ||
                           std::holds_alternative<RoomPruneReceipts>(
                               command
                           );
                }
            ))
            return previous->m_images;
        if (previous && previous->directory && previous->m_images &&
            previous->directory->size() == planned.size() &&
            std::all_of(
                changes.begin(),
                changes.end(),
                [](const auto& command)
                {
                    return std::holds_alternative<RoomApply>(command
                           ) ||
                           std::holds_alternative<RoomAccept>(command
                           ) ||
                           std::holds_alternative<RoomPruneReceipts>(
                               command
                           );
                }
            ))
        {
            std::vector<RoomIdentity> applied;
            applied.reserve(changes.size());
            for (const auto& command : changes)
                if (const auto* apply = std::get_if<RoomApply>(
                        &command
                    ))
                    applied.push_back(apply->room);
            std::sort(applied.begin(), applied.end());
            applied.erase(
                std::unique(applied.begin(), applied.end()),
                applied.end()
            );
            const bool preserved = std::all_of(
                applied.begin(),
                applied.end(),
                [&](RoomIdentity id)
                {
                    const auto* before = previous->directory->find(id
                    );
                    const auto* after = planned.find(id);
                    return before && after &&
                           before->identity == id &&
                           after->identity == id &&
                           before->lifecycle == after->lifecycle &&
                           after->lifecycle !=
                               RoomRouteLifecycle::Retired &&
                           previous->roomImages.contains(id);
                }
            );
            if (preserved)
            {
                // Copy the contiguous index once. Closed commands
                // preserve identities and lifecycles; only Apply
                // can replace an image.
                auto images = previous->roomImages;
                for (const auto id : applied)
                {
                    const auto* before = previous->directory->find(id
                    );
                    const auto* after = planned.find(id);
                    // Repeated commands use the final planned image,
                    // and a repeated unchanged image keeps its shared
                    // leaf.
                    if (before->image != after->image)
                        images.at(id
                        ) = decodeProjection(id, after->image);
                }
                return std::make_shared<const Snapshot::ImageBacking>(
                    std::move(images)
                );
            }
        }
        return std::make_shared<const Snapshot::ImageBacking>(
            projectImages(planned, previous)
        );
    }
    struct Batch
    {
        std::shared_ptr<Snapshot> snapshot;
        std::optional<RoomMigration::Candidate> directoryCandidate;
        std::vector<std::shared_ptr<Job>> jobs;
        std::vector<CommitReply> replies;
        std::vector<SessionBinding> revoked;
        std::vector<RoomPublicationEvent> roomEvents;
        std::vector<ScheduledAdmission> scheduled;
        std::optional<RoomIdentity> cutoffAfter;
        std::uint64_t maintenanceThrough{0};
        bool roomTurn{false}, bootstrap{false};
        std::shared_ptr<const AtomicJournal::Snapshot> predecessor;
        std::vector<AtomicJournal::Mutation> expectedWrites;
        Clock::time_point timingBuildAt{}, timingSubmittedAt{};
        TimingBatch timingClass{TimingBatch::Generic};
        bool timingActive{false}, timingApplies{false},
            timingCutoffs{false}, timingMaintenance{false};
        bool timingHeartbeat{false}, timingHeartbeatLeaseOnly{false};
    };
    State(boost::asio::any_io_executor executor, Config configured)
        : owner(boost::asio::make_strand(executor))
        , config(std::move(configured))
        , migration(
              config.directoryLimits,
              config.bootId,
              config.archiveStore.get()
          )
        , tickTimer(owner)
        , closeTimer(owner)
        , recoveryTailTimer(owner)
    {
        counts.timing.enabled = config.observeTimings;
    }

    static std::size_t encodedRoomBytes(const RoomDelta& delta)
    {
        std::size_t bytes = delta.reply ? delta.reply->ByteSizeLong()
                                        : 0;
        const auto add = [&](std::size_t amount)
        {
            if (amount >
                std::numeric_limits<std::size_t>::max() - bytes)
                throw std::bad_alloc();
            bytes += amount;
        };
        for (const auto& command : delta.commands)
            std::visit(
                [&](const auto& value)
                {
                    using T = std::decay_t<decltype(value)>;
                    if constexpr (std::is_same_v<T, RoomApply>)
                    {
                        add(value.owner.size());
                        add(value.image.checkpoint.size());
                        for (const auto& reply : value.replies)
                            add(reply.response.size());
                        if (value.replay)
                            add(value.replay->bytes.size());
                    }
                    else if constexpr (std::is_same_v<
                                           T,
                                           RoomArchivePublish>)
                    {
                        if (!value.receipt ||
                            value.group >=
                                value.receipt->pack().groups.size())
                            throw std::invalid_argument(
                                "invalid archive group"
                            );
                        const auto& pack = value.receipt->pack();
                        add(pack.digest.size());
                        const auto& group = pack.groups[value.group];
                        if (group.previous)
                            add(group.previous->digest.size());
                        for (const auto& record : group.records)
                        {
                            add(record.key.size());
                            add(record.value.size());
                        }
                        if (value.priorHead)
                            add(value.priorHead->reference.digest
                                    .size());
                    }
                    else if constexpr (!std::is_same_v<
                                           T,
                                           RoomPruneReceipts>)
                        throw std::invalid_argument(
                            "not a public room-local command"
                        );
                },
                command
            );
        return bytes;
    }
    static void validateDelta(
        const Job& job, const RoomDelta& delta, const Snapshot& source
    )
    {
        const auto bytes = encodedRoomBytes(delta);
        for (const auto& command : delta.commands)
            if (const auto* apply = std::get_if<RoomApply>(&command))
            {
                const auto before = source.roomImages.find(apply->room
                );
                const auto* route = source.directory->find(apply->room
                );
                const auto image = service::room::wire::decodeImage(
                    apply->image.checkpoint
                );
                if (!route || before == source.roomImages.end() ||
                    !image ||
                    route->lifecycle == RoomRouteLifecycle::Retired ||
                    image->actor.roomId.value() != apply->room.room ||
                    image->actor.incarnation !=
                        apply->room.incarnation ||
                    bool(image->managed) !=
                        bool(before->second->managed) ||
                    (image->managed &&
                     (image->managed->phase ==
                          service::room::RuntimePhase::Finished ||
                      image->managed->allocation !=
                          before->second->managed->allocation)) ||
                    (!image->managed &&
                     (image->actor.players.empty() ||
                      apply->image.tick <= route->image.tick)))
                    throw std::invalid_argument(
                        "room apply requires full lifecycle effects"
                    );
            }

        if (delta.commands.size() > job.roomBudget.commands ||
            bytes > job.roomBudget.bytes)
            throw std::bad_alloc();
    }
    /** @brief Checks whether a candidate can retain immutable Core.
     * @param[in] allowPendingMaintenance Preserves maintenance debt
     * for the next tick while admitting a pure control batch.
     * @param[in] allowQueueReclaim Requires real maintenance for
     * due inactive tickets in this candidate.
     */
    bool canUseRoomOnly(
        const Snapshot& current,
        Clock::time_point now,
        std::int64_t wall,
        bool allowPendingMaintenance = false,
        bool allowQueueReclaim = false
    ) const
    {
        if ((!allowPendingMaintenance &&
             maintenanceRequested != maintenanceCommitted) ||
            !current.m_domain || !current.core.distributedRooms ||
            !current.core.rooms.actors.empty() ||
            !current.core.rooms.matches.empty() ||
            (current.core.queue.lastNow &&
             now < *current.core.queue.lastNow))
            return false;
        for (const auto& entry : current.core.registry.entries)
            if (entry.expiresAt <= wall ||
                (entry.snapshot.graceDeadline &&
                 now >= *entry.snapshot.graceDeadline))
                return false;
        for (const auto& entry : current.core.queue.entries)
            if (entry.reclaimFrom &&
                (!allowQueueReclaim || entry.active) &&
                elapsed(
                    now,
                    *entry.reclaimFrom,
                    config.queue.retention
                ))
                return false;
        for (const auto& transport : current.meta.transports())
            if (transport.lease_deadline_nanos() <= nanos(now))
                return false;
        for (const auto& receipt : current.meta.receipts())
            if (receipt.expires_nanos() <= nanos(now))
                return false;
        for (const auto& pending : current.meta.pending_rooms())
            if (pending.deadline_nanos() <= nanos(now))
                return false;
        for (const auto& delivery : current.meta.settlements())
            if (delivery.phase() ==
                    arena::lobby_meta::SettlementDelivery::
                        ACKNOWLEDGED &&
                delivery.retention_deadline_nanos() <= nanos(now))
                return false;
        return true;
    }
    /** @brief Copies only lease scalars on one previously validated
     * domain. */
    std::shared_ptr<Snapshot> freezeHeartbeat(
        const std::shared_ptr<const Snapshot>& source,
        const std::shared_ptr<const Snapshot::DomainBacking>& domain,
        Clock::time_point now,
        std::optional<RoomMigration::Candidate>& directoryCandidate
    )
    {
        auto planned = migration
                           .plan(*source->directory, {}, nanos(now));
        if (!planned)
            throw std::invalid_argument(
                "heartbeat directory candidate rejected"
            );
        auto result = makeSnapshot(domain, source->m_images);
        result->revision = source->revision + 1;
        result->directory = source->directory;
        // The private interpreter changes only lease_deadline_nanos.
        // Metadata identity, witnesses, watermarks and every
        // cross-model link are inherited. Serialization below still
        // enforces the complete metadata byte bound.
        directoryCandidate.emplace(std::move(*planned));
        return result;
    }
    std::shared_ptr<Snapshot> freezeRooms(
        const std::shared_ptr<const Snapshot>& source,
        const std::vector<RoomDirectoryCommand>& changes,
        Clock::time_point now,
        std::optional<RoomMigration::Candidate>& directoryCandidate,
        std::shared_ptr<const Snapshot::DomainBacking> domain = {}
    )
    {
        auto planned = migration.plan(
            *source->directory,
            changes,
            nanos(now)
        );
        if (!planned)
            throw std::invalid_argument(
                "room-only directory candidate rejected"
            );
        auto result = makeSnapshot(
            domain ? std::move(domain) : source->m_domain,
            imageBacking(planned->planned(), source.get(), changes)
        );
        result->revision = source->revision + 1;
        result->directory = source->directory;
        // The exact published source already satisfies validMetadata.
        // Accept/Prune preserve pending settlement witnesses. An
        // Apply without an old or new result cannot affect a
        // delivery: every delivery with an existing managed image
        // requires its result. All other changes retain the complete
        // metadata validation.
        const bool inheritsMetadata =
            result->m_domain == source->m_domain &&
            result->roomImages.size() == source->roomImages.size() &&
            std::all_of(
                changes.begin(),
                changes.end(),
                [&](const auto& command)
                {
                    if (std::holds_alternative<RoomAccept>(command) ||
                        std::holds_alternative<RoomPruneReceipts>(
                            command
                        ))
                        return true;
                    const auto* apply = std::get_if<RoomApply>(
                        &command
                    );
                    if (!apply)
                        return false;
                    const auto* before = source->directory->find(
                        apply->room
                    );
                    const auto* after = planned->planned().find(
                        apply->room
                    );
                    const auto oldImage = source->roomImages.find(
                        apply->room
                    );
                    const auto newImage = result->roomImages.find(
                        apply->room
                    );
                    if (!before || !after ||
                        before->identity != after->identity ||
                        before->identity != apply->room ||
                        before->lifecycle != after->lifecycle ||
                        oldImage == source->roomImages.end() ||
                        newImage == result->roomImages.end() ||
                        !oldImage->second || !newImage->second)
                        return false;
                    const auto& old = *oldImage->second;
                    const auto& next = *newImage->second;
                    if (old.actor.roomId.value() !=
                            apply->room.room ||
                        next.actor.roomId.value() !=
                            apply->room.room ||
                        old.actor.incarnation !=
                            apply->room.incarnation ||
                        next.actor.incarnation !=
                            apply->room.incarnation ||
                        bool(old.managed) != bool(next.managed))
                        return false;
                    if (!old.managed)
                        return true;
                    const auto safe = [](const auto& managed)
                    {
                        return !managed.result &&
                               managed.phase !=
                                   service::room::RuntimePhase::
                                       Settling &&
                               managed.phase !=
                                   service::room::RuntimePhase::
                                       Finished;
                    };
                    return old.managed->allocation ==
                               next.managed->allocation &&
                           safe(*old.managed) && safe(*next.managed);
                }
            );
        if (!inheritsMetadata &&
            !validMetadata(*result, config, &planned->planned()))
            throw std::invalid_argument(
                "invalid room-only authority metadata"
            );
        directoryCandidate.emplace(std::move(*planned));
        return result;
    }
    /** @brief Preserves ticket allocation configuration for every
     * queue candidate.
     * @param[in] auxiliary Owns the candidate's ticket watermark
     * metadata.
     */
    service::match::QueueConfig queueConfiguration(
        const std::shared_ptr<WorkingState::Auxiliary>& auxiliary
    )
    {
        auto queueConfig = config.queue;
        queueConfig.ticketIdSource =
            [auxiliary]() -> std::optional<std::uint64_t>
        {
            const auto value = auxiliary->meta.ticket_next();
            if (!value || value > auxiliary->meta.ticket_last() ||
                value >= idCeiling)
                return {};
            auxiliary->meta.set_ticket_next(value + 1);
            return value;
        };
        return queueConfig;
    }
    /** @brief Shares the exact queue restoration configuration and
     * eligibility. */
    std::unique_ptr<service::match::MatchQueue> makeQueue(
        const service::match::QueueCheckpoint* checkpoint,
        std::shared_ptr<OnlineRegistry> registry,
        const std::shared_ptr<WorkingState::Auxiliary>& auxiliary
    )
    {
        auto queueConfig = queueConfiguration(auxiliary);
        auto eligibility = [registry = std::move(registry
                            )](auto player, auto session)
        {
            const auto current = registry->snapshot(player);
            if (!current || current->sessionId != session ||
                current->roomId)
                return service::match::Availability::Gone;
            return current->presence == Presence::Online
                       ? service::match::Availability::Ready
                       : service::match::Availability::Paused;
        };
        if (!checkpoint)
            return std::make_unique<service::match::MatchQueue>(
                queueConfig,
                std::move(eligibility)
            );
        auto queue = service::match::MatchQueue::restore(
            *checkpoint,
            std::move(queueConfig),
            std::move(eligibility)
        );
        if (!queue)
            throw std::invalid_argument("invalid queue checkpoint");
        return std::move(*queue);
    }
    /** @brief Advances an eligible queue while retaining validated
     * registry values.
     *
     * The room-only preflight permits due inactive tickets and
     * checks other domain expiry. The real queue updates retention,
     * time and accounting. Any queued ticket, eligibility check or
     * new assignment requires full preparation.
     * @param[in] source Validated immutable committed values.
     * @param[in,out] domain Owns the disposable metadata and
     * resulting Core leaf.
     * @param[in] now Once-frozen monotonic maintenance time.
     * @param[in] wall Once-frozen token expiry time.
     */
    void prepareQueueMaintenance(
        const Snapshot& source,
        Snapshot::DomainBacking& domain,
        Clock::time_point now,
        std::int64_t wall
    )
    {
        auto auxiliary = std::make_shared<WorkingState::Auxiliary>();
        auxiliary->now = now;
        auxiliary->wall = wall;
        auxiliary->meta = std::move(domain.meta);
        bool eligibilityUsed = false;
        auto eligibility = [&eligibilityUsed](auto, auto)
        {
            eligibilityUsed = true;
            return service::match::Availability::Paused;
        };
        auto queue = service::match::MatchQueue::restore(
            source.core.queue,
            queueConfiguration(auxiliary),
            eligibility
        );
        if (!queue || source.core.queue.metrics.queued ||
            !(*queue)->advance(now).empty() || eligibilityUsed)
            throw std::invalid_argument(
                "queue maintenance requires full state"
            );
        auto core = std::make_shared<Snapshot::CoreBacking>();
        core->core.registry = source.core.registry;
        // Recovery permits unordered checkpoints; preserve
        // checkpoint() ordering.
        std::sort(
            core->core.registry.entries.begin(),
            core->core.registry.entries.end(),
            [](const auto& left, const auto& right)
            {
                return left.snapshot.playerId.value() <
                       right.snapshot.playerId.value();
            }
        );
        std::sort(
            core->core.registry.rooms.begin(),
            core->core.registry.rooms.end(),
            [](const auto& left, const auto& right)
            { return left.roomId.value() < right.roomId.value(); }
        );
        for (auto& room : core->core.registry.rooms)
            std::sort(
                room.players.begin(),
                room.players.end(),
                [](auto left, auto right)
                { return left.value() < right.value(); }
            );
        core->core.queue = (*queue)->checkpoint();
        core->core.rooms = source.core.rooms;
        // Match the full freeze even for older recovered passive
        // ledgers.
        core->core.rooms
            .incarnationHighWater = auxiliary->meta
                                        .incarnation_high_water();
        normalizeLegacy(core->core.rooms);
        if (!splitLegacyRooms(core->core.rooms))
            throw std::invalid_argument(
                "invalid maintained legacy checkpoint"
            );
        core->core.distributedRooms = source.core.distributedRooms;
        // Keep the complete final queue FSM/accounting validation.
        auto validated = service::match::MatchQueue::restore(
            core->core.queue,
            queueConfiguration(auxiliary),
            eligibility
        );
        if (!validated || eligibilityUsed)
            throw std::invalid_argument(
                "invalid maintained queue checkpoint"
            );
        auto encoded = encodeCoreCheckpoint(core->core);
        if (!encoded)
            throw std::invalid_argument(
                "maintained core encoding failed"
            );
        core->encodedCore = std::move(*encoded);
        core->heartbeatStable = true;
        domain.meta = std::move(auxiliary->meta);
        // No mutable Core owner escapes preparation.
        domain.core = std::move(core);
    }
    /** @brief Proves frozen recovery values without constructing a
     * second registry. */
    void validateFrozen(
        const Snapshot& saved, const WorkingState& candidate
    )
    {
        auto registryConfig = config.registry;
        registryConfig.now = [auxiliary = candidate.m_aux]
        { return auxiliary->now; };
        if (!OnlineRegistry::validateCheckpoint(
                saved.core.registry,
                registryConfig
            ))
            throw std::invalid_argument("invalid registry checkpoint"
            );
        // Queue restoration still checks its complete FSM and
        // accounting rules.
        auto validatedQueue = makeQueue(
            &saved.core.queue,
            candidate.online,
            candidate.m_aux
        );
        if (!samePolicy(
                saved.core.rooms.policy,
                emptyLegacy(config.rooms, candidate.now).policy
            ))
            throw std::invalid_argument(
                "passive legacy room policy changed"
            );
        if (!splitLegacyRooms(saved.core.rooms))
            throw std::invalid_argument(
                "invalid passive legacy room checkpoint"
            );
    }
    std::unique_ptr<WorkingState> working(
        std::shared_ptr<const Snapshot> source,
        const WorkingState::Auxiliary* frozen = nullptr
    )
    {
        auto aux = std::make_shared<WorkingState::Auxiliary>();
        aux->now = frozen ? frozen->now : config.now();
        aux->wall = frozen ? frozen->wall : config.wallNow();
        if (aux->wall < 0 ||
            aux->wall >
                std::chrono::duration_cast<std::chrono::seconds>(
                    std::chrono::system_clock::duration::max()
                )
                    .count())
            throw std::invalid_argument("invalid authority wall clock"
            );
        if (source)
            aux->meta = source->meta;
        else
        {
            aux->meta.set_version(1);
            aux->meta.set_boot_id(config.bootId);
        }
        auto candidate = std::unique_ptr<WorkingState>(
            new WorkingState(aux, source)
        );
        auto registryConfig = config.registry;
        registryConfig.now = [aux] { return aux->now; };
        if (source)
        {
            auto registry = OnlineRegistry::restore(
                source->core.registry,
                registryConfig,
                candidate->leaseClock(),
                candidate->kickFactory()
            );
            if (!registry)
                throw std::invalid_argument(
                    "invalid registry checkpoint"
                );
            candidate->online = std::move(*registry);
        }
        else
        {
            candidate->online = std::make_shared<OnlineRegistry>(
                registryConfig
            );
            aux->meta.set_reserved_epoch(
                candidate->online->epochWatermark()
            );
        }
        candidate->queue = makeQueue(
            source ? &source->core.queue : nullptr,
            candidate->online,
            aux
        );
        candidate->legacyRooms = source ? source->core.rooms
                                        : emptyLegacy(
                                              config.rooms,
                                              candidate->now
                                          );
        if (!samePolicy(
                candidate->legacyRooms.policy,
                emptyLegacy(config.rooms, candidate->now).policy
            ))
            throw std::invalid_argument(
                "passive legacy room policy changed"
            );
        if (source && !splitLegacyRooms(candidate->legacyRooms))
            throw std::invalid_argument(
                "invalid stored legacy room ledger"
            );
        normalizeLegacy(candidate->legacyRooms);
        if (!splitLegacyRooms(candidate->legacyRooms))
            throw std::invalid_argument(
                "invalid passive legacy room checkpoint"
            );
        return candidate;
    }
    void
    closeSlots(const std::vector<std::shared_ptr<CaptureSlot>>& slots
    ) noexcept
    {
        for (const auto& slot : slots)
            slot->open = false;
    }
    static std::optional<TimingJob> timingJob(const Job& job) noexcept
    {
        if (job.ingress &&
            job.ingress->kind == RoomIngress::Kind::Ready)
            return TimingJob::Ready;
        if (job.mode == MutationMode::MatchStatus)
            return TimingJob::MatchStatus;
        if (job.mode == MutationMode::MatchJoin)
            return TimingJob::MatchJoin;
        return {};
    }
    static void incrementTiming(std::uint64_t& count) noexcept
    {
        if (count != UINT64_MAX)
            ++count;
    }
    void selectedTiming(const std::vector<std::shared_ptr<Job>>& jobs)
    {
        if (!config.observeTimings || jobs.empty())
            return;
        const auto selected = Clock::now();
        std::lock_guard lock(mutex);
        for (const auto& job : jobs)
            if (const auto category = timingJob(*job);
                category && job->timingQueued && !job->timingSelected)
            {
                counts.timing
                    .jobs[static_cast<std::size_t>(*category)]
                    .queuedToSelected.record(
                        selected - job->timingQueuedAt
                    );
                job->timingSelected = true;
            }
    }
    void completedTiming(
        const Batch& batch,
        Clock::time_point callbackAt,
        Clock::time_point publishedAt
    )
    {
        if (!batch.timingActive)
            return;
        const auto drainedAt = Clock::now();
        std::lock_guard lock(mutex);
        if (batch.timingHeartbeat)
            incrementTiming(
                batch.timingHeartbeatLeaseOnly
                    ? counts.timing.heartbeatLeaseBatches
                    : counts.timing.heartbeatFallbackBatches
            );
        auto& timing = counts.timing.batches[static_cast<std::size_t>(
            batch.timingClass
        )];
        timing.build.record(
            batch.timingSubmittedAt - batch.timingBuildAt
        );
        timing.journalRoundTrip.record(
            callbackAt - batch.timingSubmittedAt
        );
        timing.publication.record(publishedAt - callbackAt);
        timing.callbacks.record(drainedAt - publishedAt);
        timing.committedJobs += std::min(
            UINT64_MAX - timing.committedJobs,
            static_cast<std::uint64_t>(batch.jobs.size())
        );
        if (batch.timingClass == TimingBatch::MatchControl &&
            std::any_of(
                batch.jobs.begin(),
                batch.jobs.end(),
                [](const auto& job)
                { return job->mode == MutationMode::MatchStatus; }
            ))
            incrementTiming(timing.mixedMatchControl);
        if (batch.timingApplies)
            incrementTiming(timing.withApplies);
        if (batch.timingCutoffs)
            incrementTiming(timing.withCutoffs);
        if (batch.timingMaintenance)
            incrementTiming(timing.withMaintenance);
    }
    void deliver(
        const std::shared_ptr<Job>& job,
        std::expected<CommitReply, Error> result
    ) noexcept
    {
        const bool cancelled = config.observeTimings && !result &&
                               result.error() == Error::Cancelled;
        try
        {
            if (job->ingress)
            {
                if (result)
                    job->ingressComplete(IngressCommit{
                        std::move(*result),
                        job->ingressReceipt});
                else
                    job->ingressComplete(std::unexpected(result.error(
                    )));
            }
            else
                job->complete(std::move(result));
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            ++counts.callbackFailures;
        }
        std::lock_guard lock(mutex);
        if (job->ingressQosLoan)
            ingressQos.release(*job->ingressQosLoan);
        --counts.pending;
        if (cancelled)
            if (const auto category = timingJob(*job))
                incrementTiming(
                    counts.timing
                        .jobs[static_cast<std::size_t>(*category)]
                        .cancelledOrExpired
                );
        if (job->roomBuilder)
        {
            --pendingTyped;
            pendingRoomBytes -= job->roomBudget.bytes;
        }
        if (job->atTick)
            --counts.roomPending;
    }
    void failJobs(
        const std::vector<std::shared_ptr<Job>>& jobs, Error error
    ) noexcept
    {
        for (const auto& job : jobs)
            deliver(job, std::unexpected(error));
    }
    bool expired(const Job& job) const noexcept
    {
        return job.cancelled->load(std::memory_order_acquire) ||
               Clock::now() >= job.deadline;
    }
    void scheduleLocked()
    {
        if (wakeQueued)
            return;
        wakeQueued = true;
        try
        {
            boost::asio::post(
                owner,
                [self = shared_from_this()]
                {
                    {
                        std::lock_guard lock(self->mutex);
                        self->wakeQueued = false;
                    }
                    self->pump();
                }
            );
        }
        catch (...)
        {
            wakeQueued = false;
            throw;
        }
    }
    void schedule()
    {
        std::lock_guard lock(mutex);
        scheduleLocked();
    }
    void resume() noexcept
    {
        try
        {
            schedule();
        }
        catch (...)
        {
            fail();
        }
    }
    static constexpr auto tickPeriod = std::chrono::milliseconds(50);
    static void addCounter(std::uint64_t& value, std::uint64_t amount)
    {
        if (amount > UINT64_MAX - value)
            throw std::overflow_error(
                "authority schedule counter exhausted"
            );
        value += amount;
    }
    static Clock::time_point
    nextDueAfter(Clock::time_point origin, Clock::time_point now)
    {
        if (now < origin)
            throw std::overflow_error(
                "authority steady clock regressed"
            );
        const auto periods = (now - origin) / tickPeriod;
        const auto available = (Clock::time_point::max() - origin) /
                               tickPeriod;
        if (periods >= available)
            throw std::overflow_error(
                "authority schedule time exhausted"
            );
        return origin + tickPeriod * (periods + 1);
    }
    static std::uint64_t
    dueOrdinalAt(Clock::time_point first, Clock::time_point now)
    {
        if (now < first)
            return 0;
        return static_cast<std::uint64_t>(
                   (now - first) / tickPeriod
               ) +
               1;
    }
    static Clock::time_point
    dueAt(Clock::time_point first, std::uint64_t ordinal)
    {
        const auto available = (Clock::time_point::max() - first) /
                               tickPeriod;
        if (!ordinal ||
            ordinal - 1 > static_cast<std::uint64_t>(available))
            throw std::overflow_error(
                "authority schedule ordinal exhausted"
            );
        return first + tickPeriod * (ordinal - 1);
    }
    static bool pendingTick(const RoomRouteRecord& route)
    {
        return std::any_of(
            route.inbox.begin(),
            route.inbox.end(),
            [](const auto& input)
            { return input.operation.kind == RoomIngressKind::Tick; }
        );
    }
    static bool manualPending(const Snapshot& source, RoomIdentity id)
    {
        return std::any_of(
            source.meta.pending_rooms().begin(),
            source.meta.pending_rooms().end(),
            [id](const auto& pending)
            {
                return !pending.match_id() &&
                       pending.room_id() == id.room &&
                       pending.incarnation() == id.incarnation;
            }
        );
    }
    void
    refreshSchedules(const Snapshot& source, Clock::time_point now)
    {
        // All automatic deadlines use the same 50 ms grid. In one
        // period, only directory control or manual room creation can
        // change the set of schedules or their due ordinals.
        const auto control = source.directory->controlRevision();
        const auto period = scheduleOrigin
                                ? dueOrdinalAt(*scheduleOrigin, now)
                                : 0;
        const auto key = std::pair{control, period};
        const auto pendingRooms = !source.meta.pending_rooms().empty(
        );
        if (!pendingRooms && lastScheduleRefresh == key)
            return;

        for (auto it = schedules.begin(); it != schedules.end();)
            if (!source.roomImages.contains(it->first) ||
                manualPending(source, it->first))
                it = schedules.erase(it);
            else
                ++it;
        std::uint64_t newlyDue = 0;
        for (const auto& [id, image] : source.roomImages)
        {
            if (manualPending(source, id))
                continue;
            auto [position, inserted] = schedules.try_emplace(id);
            auto& cell = position->second;
            const auto* route = source.directory->find(id);
            if (scheduleOrigin && image->managed &&
                image->managed->phase ==
                    service::room::RuntimePhase::Finished)
            {
                // The frozen result needs only an expiry cutoff or
                // an inbox drain. Any durable pending Tick keeps its
                // original ACK provenance.
                cell.observedDue = cell.admitted;
                if (route && !pendingTick(*route) &&
                    (!route->inbox.empty() ||
                     (image->managed->expiresAtNanos &&
                      *image->managed->expiresAtNanos <=
                          nanos(config.now()))))
                {
                    if (route->admittedTick == UINT64_MAX)
                        throw std::overflow_error(
                            "authority logical cutoff exhausted"
                        );
                    cell.manualTarget = route->admittedTick + 1;
                }
                continue;
            }
            if (inserted && scheduleOrigin)
                cell.firstDue = nextDueAfter(*scheduleOrigin, now);
            if (cell.firstDue && route &&
                route->lifecycle == RoomRouteLifecycle::Active)
            {
                const auto target = dueOrdinalAt(*cell.firstDue, now);
                if (target < cell.observedDue)
                    throw std::overflow_error(
                        "authority steady clock regressed"
                    );
                addCounter(newlyDue, target - cell.observedDue);
                cell.observedDue = target;
            }
        }
        std::lock_guard lock(mutex);
        addCounter(counts.autoDue, newlyDue);
        counts.pendingAutoDebt = counts.autoDue - counts.autoApplied;
        if (pendingRooms)
            lastScheduleRefresh.reset();
        else
            lastScheduleRefresh = key;
    }
    void signalRound(bool manual)
    {
        addCounter(maintenanceRequested, 1);
        schedulingBlockedRevision = 0;
        {
            std::lock_guard lock(mutex);
            roomDueThrough = lastRoomSequence;
        }
        const auto source = published.load(std::memory_order_acquire);
        if (!source)
            return;
        refreshSchedules(*source, Clock::now());
        for (auto& [id, cell] : schedules)
        {
            cell.blockedRevision = 0;
            if (!manual)
                continue;
            const auto* route = source->directory->find(id);
            if (!route)
                continue;
            // An already durable pending tick satisfies this pulse.
            if (pendingTick(*route))
                continue;
            if (route->admittedTick == UINT64_MAX)
                throw std::overflow_error(
                    "authority logical cutoff exhausted"
                );
            cell.manualTarget = std::max(
                cell.manualTarget,
                route->admittedTick + 1
            );
        }
    }
    bool scheduledCutoffWork(
        const Snapshot& source, bool allowPendingApply = false
    ) const
    {
        for (const auto& [id, cell] : schedules)
        {
            const auto* route = source.directory->find(id);
            if (route && cell.blockedRevision != source.revision &&
                (cell.manualTarget > route->admittedTick ||
                 cell.observedDue > cell.admitted) &&
                (!pendingTick(*route) ||
                 (allowPendingApply && cell.pending &&
                  cell.observedDue > cell.admitted)))
                return true;
        }
        return false;
    }
    bool completeScheduling(
        const Batch& batch, Clock::time_point acknowledged
    ) noexcept
    {
        for (const auto& admitted : batch.scheduled)
        {
            const auto found = schedules.find(admitted.room);
            if (found == schedules.end() ||
                found->second.admitted == UINT64_MAX ||
                admitted.ordinal != found->second.admitted + 1)
                return false;
            // A combined Apply must durably finish the old cutoff
            // before this room can acquire its next pending ordinal.
            if (found->second.pending)
            {
                const auto* route = batch.snapshot->directory->find(
                    admitted.room
                );
                if (!route ||
                    route->image.logicalTick <
                        found->second.pending->logical ||
                    acknowledged < found->second.pending->due)
                    return false;
            }
        }
        std::uint64_t applied = 0, maximumLag = 0, lastDue = 0;
        std::uint64_t observationFailures = 0;
        // Only a validated room mutation can move a published
        // route past its tracked manual or automatic tick.
        const auto
            changedRooms = batch.snapshot->m_roomChanges
                               ? std::span<const RoomIdentity>(
                                     batch.snapshot->m_roomChanges
                                         ->rooms
                                 )
                               : std::span<const RoomIdentity>{};
        for (const auto id : changedRooms)
        {
            const auto found = schedules.find(id);
            const auto* route = batch.snapshot->directory->find(id);
            if (found == schedules.end() || !route)
                continue;
            auto& cell = found->second;
            if (cell.manualTarget <= route->admittedTick)
                cell.manualTarget = 0;
            if (!cell.pending ||
                route->image.logicalTick < cell.pending->logical)
                continue;
            if (acknowledged < cell.pending->due)
                return false;
            const auto lag = std::chrono::duration_cast<
                                 std::chrono::nanoseconds>(
                                 acknowledged - cell.pending->due
            )
                                 .count();
            maximumLag = std::max(
                maximumLag,
                static_cast<std::uint64_t>(lag)
            );
            lastDue = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    cell.pending->due.time_since_epoch()
                )
                    .count()
            );
            ++applied;
            if (config.onAutoAck && cell.firstDue)
            {
                const AutoAckObservation observation{
                    id,
                    cell.pending->ordinal,
                    *cell.firstDue,
                    cell.pending->due,
                    acknowledged};
                cell.pending.reset();
                try
                {
                    config.onAutoAck(observation);
                }
                catch (...)
                {
                    // Observation cannot undo an already published
                    // ACK.
                    ++observationFailures;
                }
            }
            else
            {
                if (config.onAutoAck)
                    ++observationFailures;
                cell.pending.reset();
            }
        }
        // New cutoffs remain pending even when their predecessor's
        // Apply and their own acceptance shared this physical ACK.
        for (const auto& admitted : batch.scheduled)
        {
            auto& cell = schedules.find(admitted.room)->second;
            cell.admitted = admitted.ordinal;
            cell.pending = admitted;
        }
        if (batch.cutoffAfter)
            cutoffAfter = batch.cutoffAfter;
        maintenanceCommitted = std::max(
            maintenanceCommitted,
            batch.maintenanceThrough
        );
        std::lock_guard lock(mutex);
        if (batch.scheduled.size() >
                UINT64_MAX - counts.autoAdmitted ||
            applied > UINT64_MAX - counts.autoApplied)
            return false;
        counts.autoAdmitted += batch.scheduled.size();
        counts.autoApplied += applied;
        const auto observationRoom = UINT64_MAX -
                                     counts
                                         .autoAckObservationFailures;
        counts.autoAckObservationFailures += std::min(
            observationRoom,
            observationFailures
        );
        counts.pendingAutoDebt = counts.autoDue - counts.autoApplied;
        counts.maxAutoAckLagNanos = std::max(
            counts.maxAutoAckLagNanos,
            maximumLag
        );
        if (applied)
        {
            counts.lastAutoAckDueNanos = lastDue;
            counts.lastAutoAckNanos = static_cast<std::uint64_t>(
                std::chrono::duration_cast<std::chrono::nanoseconds>(
                    acknowledged.time_since_epoch()
                )
                    .count()
            );
        }
        return true;
    }
    void armTick()
    {
        if (!config.autoTicks || stopping.load())
            return;
        const auto now = Clock::now();
        if (!scheduleOrigin)
            scheduleOrigin = now;
        tickTimer.expires_at(nextDueAfter(*scheduleOrigin, now));
        tickTimer.async_wait(
            [self = shared_from_this()](auto error)
            {
                if (error || self->stopping.load())
                    return;
                try
                {
                    self->signalRound(false);
                    self->armTick();
                    self->pump();
                }
                catch (...)
                {
                    self->fail();
                }
            }
        );
    }
    bool tickWork(
        const Snapshot& current,
        Clock::time_point now,
        std::int64_t wall
    ) const
    {
        if (current.core.queue.metrics.queued ||
            !current.roomImages.empty())
            return true;
        for (const auto& entry : current.core.registry.entries)
            if (entry.expiresAt <= wall ||
                (entry.snapshot.graceDeadline &&
                 now >= *entry.snapshot.graceDeadline))
                return true;
        for (const auto& entry : current.core.queue.entries)
            if (entry.reclaimFrom && elapsed(
                                         now,
                                         *entry.reclaimFrom,
                                         config.queue.retention
                                     ))
                return true;
        for (const auto& transport : current.meta.transports())
            if (transport.lease_deadline_nanos() <= nanos(now))
                return true;
        for (const auto& receipt : current.meta.receipts())
            if (receipt.expires_nanos() <= nanos(now))
                return true;
        for (const auto& delivery : current.meta.settlements())
            if (delivery.phase() ==
                    arena::lobby_meta::SettlementDelivery::
                        ACKNOWLEDGED &&
                delivery.retention_deadline_nanos() <= nanos(now) &&
                std::none_of(
                    current.core.rooms.matches.begin(),
                    current.core.rooms.matches.end(),
                    [&](const auto& match) {
                        return match.allocation.matchId ==
                               delivery.match_id();
                    }
                ) &&
                !hasDistributedMatch(
                    current.roomImages,
                    delivery.match_id()
                ))
                return true;
        return false;
    }
    void expireMetadata(WorkingState& candidate)
    {
        auto* transports = candidate.meta.mutable_transports();
        for (int index = transports->size(); index-- > 0;)
        {
            const auto& transport = transports->Get(index);
            if (transport.lease_deadline_nanos() <=
                nanos(candidate.now))
            {
                candidate.online->detach(
                    {arena::domain::PlayerId{transport.player_id()},
                     transport.handle(),
                     transport.epoch()}
                );
                transports->DeleteSubrange(index, 1);
            }
        }
        auto* receipts = candidate.meta.mutable_receipts();
        for (int index = receipts->size(); index-- > 0;)
            if (receipts->Get(index).expires_nanos() <=
                nanos(candidate.now))
                receipts->DeleteSubrange(index, 1);
    }
    void reconcileTransports(
        WorkingState& candidate, const RegistryCheckpoint& registry
    )
    {
        std::map<std::uint64_t, const RegistryEntryCheckpoint*>
            entries;
        for (const auto& entry : registry.entries)
            entries.emplace(entry.snapshot.playerId.value(), &entry);
        auto* transports = candidate.meta.mutable_transports();
        for (int index = transports->size(); index-- > 0;)
        {
            const auto& transport = transports->Get(index);
            const auto found = entries.find(transport.player_id());
            if (found == entries.end() ||
                found->second->snapshot.presence !=
                    Presence::Online ||
                found->second->snapshot.connectionId !=
                    transport.handle() ||
                found->second->snapshot.epoch != transport.epoch())
                transports->DeleteSubrange(index, 1);
        }
        auto* settlements = candidate.meta.mutable_settlements();
        for (int index = settlements->size(); index-- > 0;)
        {
            const auto& delivery = settlements->Get(index);
            if (delivery.phase() ==
                    arena::lobby_meta::SettlementDelivery::
                        ACKNOWLEDGED &&
                delivery.retention_deadline_nanos() <=
                    nanos(candidate.now) &&
                std::none_of(
                    candidate.legacyRooms.matches.begin(),
                    candidate.legacyRooms.matches.end(),
                    [&](const auto& match) {
                        return match.allocation.matchId ==
                               delivery.match_id();
                    }
                ) &&
                !hasDistributedMatch(
                    candidate.base->roomImages,
                    delivery.match_id()
                ))
                settlements->DeleteSubrange(index, 1);
        }
    }
    GeneratedTickSuffixProof appendRoomCutoffs(
        const std::shared_ptr<const Snapshot>& base,
        const Snapshot& candidate,
        Clock::time_point now,
        std::int64_t wall,
        std::vector<RoomDirectoryCommand>& roomChanges,
        std::vector<ScheduledAdmission>& scheduled,
        std::vector<RoomIdentity>& blocked,
        std::optional<RoomIdentity>& after,
        const RoomDirectory& seeded,
        std::vector<RoomMigration::PreparedTick>& preparedTicks,
        detail::CutoffBudget& budget,
        std::span<const std::uint64_t> dueIngressRooms,
        bool readySuccessorsOnly
    )
    {
        const auto prefix = roomChanges.size();
        if (!base || base->roomImages.empty() ||
            roomChanges.size() >= config.directoryLimits.maxCommands)
            return {};
        // Older ingress was fenced against the published registry.
        // A candidate with different membership must take its own
        // turn.
        if (!dueIngressRooms.empty() &&
            base->m_domain->core != candidate.m_domain->core)
            return {};

        // Keep offsets into the existing prefix because appending
        // cutoffs may reallocate roomChanges. Sort by identity and
        // offset to preserve each room's original command order.
        std::vector<std::pair<RoomIdentity, std::size_t>>
            prefixByRoom;
        prefixByRoom.reserve(prefix);
        for (std::size_t i = 0; i != prefix; ++i)
            std::visit(
                [&](const auto& value)
                {
                    if constexpr (!std::is_same_v<
                                      std::decay_t<decltype(value)>,
                                      RoomArchivePublish>)
                        prefixByRoom.emplace_back(value.room, i);
                },
                roomChanges[i]
            );
        std::sort(prefixByRoom.begin(), prefixByRoom.end());

        const auto& index = cutoffRegistry(candidate);
        const auto& meta = candidate.meta;
        const auto authorization = [](const OnlineSnapshot& value)
        {
            return service::room::RuntimeAuthorization{
                {value.playerId, value.sessionId, value.roomEpoch},
                value.epoch,
                value.connectionId,
                value.presence == Presence::Online};
        };
        const bool hasManualPending = std::any_of(
            meta.pending_rooms().begin(),
            meta.pending_rooms().end(),
            [](const auto& pending) { return !pending.match_id(); }
        );
        const auto& views = base->roomImages;
        auto first = cutoffAfter ? views.upper_bound(*cutoffAfter)
                                 : views.begin();
        if (first == views.end())
            first = views.begin();
        auto position = first;
        do
        {
            const auto id = position->first;
            if (++position == views.end())
                position = views.begin();
            if (std::binary_search(
                    dueIngressRooms.begin(),
                    dueIngressRooms.end(),
                    id.room
                ))
                continue;
            auto selected = schedules.find(id);
            if (selected == schedules.end())
                continue;
            auto& cell = selected->second;
            const auto* admittedRoute = base->directory->find(id);
            if (!admittedRoute ||
                cell.blockedRevision == base->revision ||
                (cell.manualTarget <= admittedRoute->admittedTick &&
                 cell.observedDue <= cell.admitted))
                continue;
            // Qualification belongs to this disposable candidate.
            blocked.push_back(id);
            const bool
                manualPending = hasManualPending &&
                                std::any_of(
                                    meta.pending_rooms().begin(),
                                    meta.pending_rooms().end(),
                                    [&](const auto& pending)
                                    {
                                        return !pending.match_id() &&
                                               pending.room_id() ==
                                                   id.room &&
                                               pending.incarnation(
                                               ) == id.incarnation;
                                    }
                                );
            if (manualPending)
                continue;
            bool applied = false, changed = false;
            bool acceptedHere = false;
            std::vector<const RoomOperation*> pending;
            for (auto entry = std::lower_bound(
                     prefixByRoom.begin(),
                     prefixByRoom.end(),
                     std::pair{id, std::size_t{0}}
                 );
                 entry != prefixByRoom.end() && entry->first == id;
                 ++entry)
                std::visit(
                    [&](const auto& value)
                    {
                        using T = std::decay_t<decltype(value)>;
                        if constexpr (std::is_same_v<
                                          T,
                                          RoomArchivePublish>)
                            return;
                        else if constexpr (std::is_same_v<
                                               T,
                                               RoomApply>)
                        {
                            changed = changed || applied;
                            applied = true;
                        }
                        else if constexpr (std::is_same_v<
                                               T,
                                               RoomAccept>)
                        {
                            acceptedHere = true;
                            pending.push_back(&value.operation);
                        }
                        else
                            changed = true;
                    },
                    roomChanges[entry->second]
                );
            // An older intake turn or a folded reclaim can share only
            // a successor of a predecessor Apply in this same batch.
            if ((readySuccessorsOnly || !dueIngressRooms.empty()) &&
                !applied)
                continue;
            const auto* route = admittedRoute;
            if (applied && !changed)
            {
                const auto* planned = seeded.find(id);
                // Only a validated ordinary Apply can consume the
                // outstanding cutoff. Preserve every ownership fence
                // and use its actual remaining inbox, including late
                // Ready/Input commands, for the already-due
                // successor.
                if (!cell.pending || !cell.firstDue ||
                    cell.pending->ordinal != cell.admitted ||
                    cell.pending->logical !=
                        admittedRoute->admittedTick ||
                    cell.pending->due !=
                        dueAt(*cell.firstDue, cell.admitted) ||
                    cell.observedDue <= cell.admitted ||
                    admittedRoute->lifecycle !=
                        RoomRouteLifecycle::Active ||
                    !pendingTick(*admittedRoute) || !planned ||
                    planned->lifecycle != admittedRoute->lifecycle ||
                    planned->owner != admittedRoute->owner ||
                    planned->ownerEpoch !=
                        admittedRoute->ownerEpoch ||
                    planned->handoff != admittedRoute->handoff ||
                    planned->admittedTick !=
                        admittedRoute->admittedTick ||
                    planned->image.logicalTick !=
                        planned->admittedTick ||
                    admittedRoute->image.logicalTick == UINT64_MAX ||
                    planned->image.logicalTick !=
                        admittedRoute->image.logicalTick + 1 ||
                    pendingTick(*planned))
                    continue;
                // Mixed same-room Accept/Apply ordering is left to
                // the original following-turn path.
                if (acceptedHere)
                    continue;
                if (readySuccessorsOnly &&
                    std::none_of(
                        planned->inbox.begin(),
                        planned->inbox.end(),
                        [](const auto& input) {
                            return input.operation.kind ==
                                   RoomIngressKind::Ready;
                        }
                    ))
                    continue;
                route = planned;
            }
            else if (changed || applied)
                continue;
            if (route->lifecycle == RoomRouteLifecycle::Retired ||
                route->admittedTick == UINT64_MAX ||
                route->nextSequence == UINT64_MAX ||
                route->inbox.size() >=
                    config.directoryLimits.maxInbox ||
                route->receipts.size() >=
                    config.directoryLimits.maxReceipts)
                continue;
            if (route->handoff &&
                route->handoff->phase !=
                    RoomMigrationPhase::Preparing &&
                route->handoff->phase !=
                    RoomMigrationPhase::Committed &&
                route->handoff->phase != RoomMigrationPhase::Aborted)
                continue;
            if (!route->inbox.empty() &&
                route->inbox.front().operation.kind ==
                    RoomIngressKind::Tick)
                continue;
            // This scratch only gathers authorization callers;
            // actual input ordering remains in the validated plan.
            for (const auto& ingress : route->inbox)
                pending.push_back(&ingress.operation);
            bool hasTick = false;
            if (pending.size() >= config.directoryLimits.maxInbox ||
                route->receipts.size() + pending.size() -
                        route->inbox.size() >=
                    config.directoryLimits.maxReceipts)
                continue;
            std::set<std::uint64_t> callers;
            for (const auto* operation : pending)
            {
                if (operation->kind == RoomIngressKind::Tick)
                {
                    hasTick = true;
                    break;
                }
                const auto
                    command = service::room::wire::decodeCommand(
                        operation->payload
                    );
                if (!command)
                    throw std::invalid_argument(
                        "invalid committed room command payload"
                    );
                if (command->caller)
                    callers.insert(
                        command->caller->member.playerId.value()
                    );
            }
            if (hasTick ||
                (route->lifecycle == RoomRouteLifecycle::Closing &&
                 pending.empty()))
                continue;
            service::room::RuntimeCutoff cutoff;
            cutoff.nowNanos = nanos(now);
            cutoff.wallMillis = static_cast<std::uint64_t>(wall) *
                                1000;
            if (const auto roster = index.rosters.find(id.room);
                roster != index.rosters.end())
                for (const auto* member : roster->second)
                {
                    cutoff.roster.push_back(authorization(*member));
                    callers.insert(member->playerId.value());
                }
            for (const auto player : callers)
                if (const auto entry = index.players.find(player);
                    entry != index.players.end())
                    cutoff.currentAuthorizations.push_back(
                        authorization(*entry->second)
                    );
            const auto encoded = service::room::wire::encodeCutoff(
                cutoff
            );
            if (!encoded)
            {
                if (encoded.error() ==
                    service::room::wire::CodecError::Capacity)
                    continue;
                throw std::invalid_argument(
                    "invalid room cutoff values"
                );
            }
            if (encoded->size() >
                config.directoryLimits.maxOperationBytes)
                continue;
            const auto logical = route->admittedTick + 1;
            RoomAccept accepted{
                id,
                route->ownerEpoch,
                {"tick/" + std::to_string(logical),
                 RoomIngressKind::Tick,
                 logical,
                 *encoded}};
            auto prepared = migration.prepareTick(
                seeded,
                accepted,
                nanos(now)
            );
            if (!prepared)
            {
                if (prepared.error() ==
                    RoomMigration::Error::Capacity)
                    continue;
                throw std::invalid_argument(
                    "room cutoff cost rejected"
                );
            }
            // No ordinal, pending admission or cursor is consumed
            // until this exact room-local replacement fits both final
            // encoders.
            if (!budget.tryAccept(prepared->cost()))
                continue;
            roomChanges.push_back(std::move(accepted));
            preparedTicks.push_back(std::move(*prepared));
            if (cell.observedDue > cell.admitted)
                scheduled.push_back(
                    {id,
                     cell.admitted + 1,
                     logical,
                     dueAt(*cell.firstDue, cell.admitted + 1)}
                );
            blocked.pop_back();
            after = id;
            if (roomChanges.size() ==
                config.directoryLimits.maxCommands)
                break;
        } while (position != first);
        return {
            &candidate.core.registry,
            &meta,
            &seeded,
            &roomChanges,
            prefix,
            roomChanges.size(),
            nanos(now)};
    }
    void advance(WorkingState& candidate)
    {
        expireMetadata(candidate);
        candidate.online->sweep();
        const auto pairs = candidate.queue->advance(candidate.now);
        if (pairs.empty())
            return;
        const auto rollout = config.currentRoomRollout();
        for (const auto& pair : pairs)
        {
            auto room = candidate.online->allocateMatch(
                pair.first.matchId,
                {{{pair.first.playerId,
                   pair.first.sessionId,
                   pair.first.mmr},
                  {pair.second.playerId,
                   pair.second.sessionId,
                   pair.second.mmr}}}
            );
            const auto used = candidate.legacyRooms.actors.size() +
                              candidate.base->roomImages.size() +
                              candidate.meta.pending_rooms_size();
            const auto now = nanos(candidate.now);
            if (!room || used >= config.rooms.maxRooms ||
                candidate.meta.incarnation_high_water() ==
                    UINT64_MAX ||
                now < 0 ||
                now > std::numeric_limits<std::int64_t>::max() -
                          10'000'000'000LL)
            {
                if (room)
                    candidate.online->finishMatch(
                        room->roomId,
                        room->matchId
                    );
                candidate.queue->release(
                    pair.first.matchId,
                    candidate.now
                );
                continue;
            }
            auto* pending = candidate.meta.add_pending_rooms();
            pending->set_room_id(room->roomId.value());
            pending->set_incarnation(
                candidate.meta.incarnation_high_water() + 1
            );
            candidate.meta.set_incarnation_high_water(
                pending->incarnation()
            );
            pending->set_match_id(room->matchId);
            const auto movementBurst = roomMovementBurst(
                pending->incarnation(),
                rollout.movementPercent
            );
            const bool dashEnabled = movementBurst &&
                                     inRoomCohort(
                                         pending->incarnation(),
                                         rollout.dashPercent
                                     );
            // The cooldown admits at most one dash per 300 ms.
            // Reserve its extra grid step without changing refill.
            pending->set_movement_burst(
                movementBurst +
                (dashEnabled ? room::ActorConfig::dashDistance - 1 : 0
                )
            );
            pending->set_dash_enabled(dashEnabled);
            if (const auto trace = pair.first.joinTrace.view();
                !trace.empty())
                pending->set_first_join_trace_id(
                    trace.data(),
                    trace.size()
                );
            if (const auto trace = pair.second.joinTrace.view();
                !trace.empty())
                pending->set_second_join_trace_id(
                    trace.data(),
                    trace.size()
                );
            if (pair.first.joinTraceParent)
            {
                const auto parent = pair.first.joinTraceParent->view(
                );
                pending->set_first_join_traceparent(
                    parent.data(),
                    parent.size()
                );
            }
            if (pair.second.joinTraceParent)
            {
                const auto parent = pair.second.joinTraceParent->view(
                );
                pending->set_second_join_traceparent(
                    parent.data(),
                    parent.size()
                );
            }
            pending->set_created_unix_ms(std::max<std::uint64_t>(
                1,
                static_cast<std::uint64_t>(candidate.wallNow) * 1000
            ));
            pending->set_deadline_nanos(now + 10'000'000'000LL);
            // The existing active assignment is its durable pin. Only
            // the remote create result or bounded abort may call
            // queue.release().
        }
    }
    FrozenSnapshot freeze(
        WorkingState& candidate,
        RegistryCheckpoint registry,
        std::uint64_t revision,
        const Snapshot* previous = nullptr
    )
    {
        auto core = std::make_shared<Snapshot::CoreBacking>();
        auto domain = std::make_shared<Snapshot::DomainBacking>();
        domain->core = core;
        core->core.registry = std::move(registry);
        core->core.queue = candidate.queue->checkpoint();
        candidate.legacyRooms
            .incarnationHighWater = candidate.meta
                                        .incarnation_high_water();
        normalizeLegacy(candidate.legacyRooms);
        if (!splitLegacyRooms(candidate.legacyRooms))
            throw std::invalid_argument(
                "invalid remaining legacy values"
            );
        core->core.rooms = candidate.legacyRooms;
        core->core.distributedRooms = core->core.rooms.actors.empty();
        const auto baseDirectory = candidate.base
                                       ? candidate.base->directory
                                       : initialDirectory;
        auto planned = migration.plan(
            *baseDirectory,
            candidate.roomChanges,
            nanos(candidate.now)
        );
        if (!planned)
            throw std::invalid_argument(
                "room directory candidate rejected"
            );
        for (const auto id : planned->planned().ids())
        {
            const auto* final = planned->planned().find(id);
            const auto* before = baseDirectory->find(id);
            if (final->lifecycle == RoomRouteLifecycle::Retired &&
                (!before ||
                 before->lifecycle != RoomRouteLifecycle::Retired))
            {
                const auto image = decodeProjection(id, final->image);
                if (image->managed)
                {
                    if (image->managed->phase !=
                            service::room::RuntimePhase::Finished ||
                        std::any_of(
                            core->core.registry.rooms.begin(),
                            core->core.registry.rooms.end(),
                            [&](const auto& room)
                            { return room.roomId.value() == id.room; }
                        ))
                        throw std::invalid_argument(
                            "managed room retired before membership "
                            "release"
                        );
                }
                else if (std::any_of(
                             core->core.registry.entries.begin(),
                             core->core.registry.entries.end(),
                             [&](const auto& entry)
                             {
                                 return entry.snapshot.roomId &&
                                        entry.snapshot.roomId->value(
                                        ) == id.room;
                             }
                         ))
                    throw std::invalid_argument(
                        "manual room retired with bound players"
                    );
                addRetiredCounters(
                    candidate.legacyRooms.unattributedCounters,
                    image->counters
                );
            }
        }
        normalizeLegacy(candidate.legacyRooms);
        core->core.rooms = candidate.legacyRooms;
        auto images = candidate.roomChanges.empty()
                          ? imageBacking(
                                planned->planned(),
                                candidate.base.get(),
                                candidate.roomChanges
                            )
                          : std::make_shared<
                                const Snapshot::ImageBacking>(
                                projectImages(
                                    planned->planned(),
                                    candidate.base.get()
                                )
                            );
        auto result = makeSnapshot(domain, std::move(images));
        result->revision = revision;
        // Bound to the actual synced directory after ACK.
        result->directory = baseDirectory;
        if (previous)
        {
            for (const auto id : planned->planned().ids())
            {
                if (baseDirectory->find(id))
                    continue;
                const auto live = result->roomImages.find(id);
                const auto image = live != result->roomImages.end()
                                       ? live->second
                                       : decodeProjection(
                                             id,
                                             planned->planned()
                                                 .find(id)
                                                 ->image
                                         );
                const auto legacy = std::find_if(
                    previous->core.rooms.actors.begin(),
                    previous->core.rooms.actors.end(),
                    [&](const auto& actor)
                    {
                        return actor.roomId.value() == id.room &&
                               actor.incarnation == id.incarnation;
                    }
                );
                if (legacy != previous->core.rooms.actors.end())
                {
                    auto values = previous->core.rooms;
                    normalizeLegacy(values);
                    auto imported = splitLegacyRooms(values);
                    if (!imported)
                        throw std::invalid_argument(
                            "legacy adoption source is invalid"
                        );
                    const auto expected = std::find_if(
                        imported->images.begin(),
                        imported->images.end(),
                        [&](const auto& value)
                        {
                            return value.actor.roomId.value() ==
                                       id.room &&
                                   value.actor.incarnation ==
                                       id.incarnation;
                        }
                    );
                    const auto bytes =
                        expected == imported->images.end()
                            ? std::expected<
                                  std::string,
                                  service::room::wire::CodecError>(
                                  std::unexpected(
                                      service::room::wire::
                                          CodecError::Invalid
                                  )
                              )
                            : service::room::wire::encodeImage(
                                  *expected
                              );
                    if (!bytes || *bytes != planned->planned()
                                                .find(id)
                                                ->image.checkpoint)
                        throw std::invalid_argument(
                            "worker adoption changed a committed "
                            "legacy value"
                        );
                }
                else
                {
                    const auto reservation = std::find_if(
                        previous->meta.pending_rooms().begin(),
                        previous->meta.pending_rooms().end(),
                        [&](const auto& pending)
                        {
                            return pending.room_id() == id.room &&
                                   pending.incarnation() ==
                                       id.incarnation;
                        }
                    );
                    const auto* route = planned->planned().find(id);
                    if (reservation ==
                            previous->meta.pending_rooms().end() ||
                        reservation->deadline_nanos() <=
                            nanos(candidate.now) ||
                        !route ||
                        image->policy.actor.movementBurst !=
                            reservation->movement_burst() ||
                        image->policy.actor.dashEnabled !=
                            reservation->dash_enabled() ||
                        route->matchJoinTraces[0].view() !=
                            reservation->first_join_trace_id() ||
                        route->matchJoinTraces[1].view() !=
                            reservation->second_join_trace_id() ||
                        traceParentValue(
                            route->matchJoinTraceParents[0]
                        ) != reservation->first_join_traceparent() ||
                        traceParentValue(
                            route->matchJoinTraceParents[1]
                        ) != reservation->second_join_traceparent() ||
                        (image->managed
                             ? image->managed->allocation.matchId !=
                                       reservation->match_id() ||
                                   image->managed->createdUnixMs !=
                                       reservation->created_unix_ms()
                             : reservation->match_id() != 0))
                        throw std::invalid_argument(
                            "worker create has no live durable "
                            "reservation"
                        );
                }
            }
            for (const auto& actor : previous->core.rooms.actors)
                if (std::none_of(
                        core->core.rooms.actors.begin(),
                        core->core.rooms.actors.end(),
                        [&](const auto& retained)
                        { return retained.roomId == actor.roomId; }
                    ) &&
                    !planned->planned().find(
                        {actor.roomId.value(), actor.incarnation}
                    ))
                    throw std::invalid_argument(
                        "legacy room removed before worker adoption"
                    );
        }
        candidate.m_aux->directoryCandidate.emplace(std::move(*planned
        ));
        domain->meta = candidate.meta;
        if (!validMetadata(
                *result,
                config,
                &candidate.m_aux->directoryCandidate->planned()
            ))
            throw std::invalid_argument("invalid authority metadata");
        if (previous)
        {
            const auto& old = previous->meta;
            if (domain->meta.reserved_epoch() <
                    old.reserved_epoch() ||
                domain->meta.transport_high_water() <
                    old.transport_high_water() ||
                domain->meta.incarnation_high_water() <
                    old.incarnation_high_water() ||
                domain->meta.ticket_last() < old.ticket_last() ||
                domain->meta.ticket_next() < old.ticket_next() ||
                core->core.registry.epochWatermark <
                    previous->core.registry.epochWatermark ||
                core->core.registry.sessionWatermark <
                    previous->core.registry.sessionWatermark ||
                core->core.queue.lastTicketId <
                    previous->core.queue.lastTicketId ||
                core->core.queue.lastDurableId <
                    previous->core.queue.lastDurableId ||
                core->core.rooms.incarnationHighWater <
                    previous->core.rooms.incarnationHighWater)
                throw std::invalid_argument(
                    "authority watermarks cannot decrease"
                );
            for (const auto& pending : domain->meta.pending_rooms())
            {
                const auto prior = std::find_if(
                    old.pending_rooms().begin(),
                    old.pending_rooms().end(),
                    [&](const auto& value)
                    { return value.room_id() == pending.room_id(); }
                );
                if (prior != old.pending_rooms().end() &&
                    prior->incarnation() == pending.incarnation())
                {
                    if (prior->SerializeAsString() !=
                        pending.SerializeAsString())
                        throw std::invalid_argument(
                            "pending room budget or identity was "
                            "renewed"
                        );
                }
                else if (
                    pending.incarnation() <=
                        old.incarnation_high_water() ||
                    pending.deadline_nanos() <=
                        nanos(candidate.now) ||
                    static_cast<std::uint64_t>(
                        pending.deadline_nanos()
                    ) -
                            static_cast<std::uint64_t>(
                                nanos(candidate.now)
                            ) >
                        10'000'000'000ULL ||
                    (prior != old.pending_rooms().end() &&
                     prior->deadline_nanos() > nanos(candidate.now))
                )
                    throw std::invalid_argument(
                        "invalid new room reservation"
                    );
            }
            // Borrow only this fully validated candidate's immutable
            // keys. Repeated linear lookup made retained login
            // receipts quadratic.
            const detail::MetadataFirstIndex<
                arena::lobby_meta::Receipt,
                std::string_view>
                receipts(
                    domain->meta.receipts(),
                    [](const auto& value) -> std::string_view
                    { return value.key(); }
                );
            for (const auto& receipt : old.receipts())
            {
                const auto found = receipts.find(receipt.key());
                if (found != receipts.end() &&
                    found->second->expires_nanos() !=
                        receipt.expires_nanos())
                    throw std::invalid_argument(
                        "receipt retention cannot be renewed"
                    );
            }
            for (const auto& delivery : old.settlements())
            {
                const auto found = std::find_if(
                    domain->meta.settlements().begin(),
                    domain->meta.settlements().end(),
                    [&](const auto& value) {
                        return value.match_id() ==
                               delivery.match_id();
                    }
                );
                if (found == domain->meta.settlements().end())
                {
                    if (delivery.phase() !=
                            arena::lobby_meta::SettlementDelivery::
                                ACKNOWLEDGED ||
                        delivery.retention_deadline_nanos() >
                            nanos(candidate.now) ||
                        std::any_of(
                            core->core.rooms.matches.begin(),
                            core->core.rooms.matches.end(),
                            [&](const auto& match) {
                                return match.allocation.matchId ==
                                       delivery.match_id();
                            }
                        ) ||
                        hasDistributedMatch(
                            result->roomImages,
                            delivery.match_id()
                        ))
                        throw std::invalid_argument(
                            "unacknowledged settlement intent cannot "
                            "be discarded"
                        );
                }
                else if (
                    found->stable_idempotency_key() !=
                        delivery.stable_idempotency_key() ||
                    found->request() != delivery.request() ||
                    found->first_join_trace_id() != delivery.first_join_trace_id() ||
                    found->second_join_trace_id() != delivery.second_join_trace_id() ||
                    found->first_join_traceparent() != delivery.first_join_traceparent() ||
                    found->second_join_traceparent() != delivery.second_join_traceparent() ||
                    (!delivery.trace_id().empty() &&
                     found->trace_id() != delivery.trace_id()) ||
                    (delivery.trace_id().empty() &&
                     !found->trace_id().empty() &&
                     found->attempts() == delivery.attempts()) ||
                    found->max_attempts() !=
                        delivery.max_attempts() ||
                    found->first_attempt_nanos() !=
                        delivery.first_attempt_nanos() ||
                    found->deadline_nanos() !=
                        delivery.deadline_nanos() ||
                    found->retry_base_ms() !=
                        delivery.retry_base_ms() ||
                    found->retry_max_ms() !=
                        delivery.retry_max_ms() ||
                    found->attempts() < delivery.attempts() ||
                    found->attempts() - delivery.attempts() > 1 ||
                    (delivery.phase() ==
                         arena::lobby_meta::SettlementDelivery::
                             ACKNOWLEDGED &&
                     (found->phase() != delivery.phase() ||
                      found->retention_deadline_nanos() !=
                          delivery.retention_deadline_nanos()))
                )
                    throw std::invalid_argument(
                        "settlement retry budget cannot be reset"
                    );
            }
        }
        validateFrozen(*result, candidate);
        core->heartbeatStable = true;
        return {
            std::move(domain),
            std::move(result),
            std::move(core)};
    }
    std::vector<AtomicJournal::Mutation>
    encode(FrozenSnapshot& frozen, WorkingState* candidate)
    {
        const auto& next = *frozen.snapshot;
        auto core = encodeCoreCheckpoint(next.core);
        std::string metadata;
        if (!core || !next.meta.SerializeToString(&metadata) ||
            metadata.size() > authorityCodecMaxBytes)
            throw std::invalid_argument("authority encoding failed");
        frozen.core->encodedCore = *core;
        frozen.domain->encodedMeta = metadata;
        std::vector<AtomicJournal::Mutation> mutations;
        const auto& changes = candidate->m_aux->directoryCandidate
                                  ->mutations();
        mutations.reserve(changes.size() + 2);
        mutations.push_back({std::string(coreKey), std::move(*core)});
        mutations.push_back(
            {std::string(metadataKey), std::move(metadata)}
        );
        mutations
            .insert(mutations.end(), changes.begin(), changes.end());
        frozen.domain.reset();
        frozen.core.reset(); // No mutable backing survives admission.
        return mutations;
    }

    void admit(
        std::shared_ptr<Batch> batch,
        std::vector<AtomicJournal::Mutation> mutations
    )
    try
    {
        writing = true;
        {
            std::lock_guard lock(mutex);
            counts.writeInFlight = true;
        }
        if (batch->bootstrap && !stopping.load())
            armTick(); // Allocate the initial timer before journal
                       // admission.
        batch->predecessor = store->snapshot();
        if (batch->predecessor->revision !=
            batch->snapshot->revision - 1)
        {
            writing = false;
            {
                std::lock_guard lock(mutex);
                counts.writeInFlight = false;
            }
            failJobs(batch->jobs, Error::OutcomeUnknown);
            fail();
            return;
        }
        std::size_t proofBytes = 4;
        for (const auto& mutation : mutations)
        {
            const auto bytes = mutation.key.size() +
                               (mutation.value
                                    ? mutation.value->size()
                                    : 0) +
                               9;
            if (bytes > config.journal.maxRecordBytes ||
                proofBytes > config.journal.maxRecordBytes - bytes)
                throw std::bad_alloc();
            proofBytes += bytes;
        }
        batch->expectedWrites = mutations;
        std::sort(
            batch->expectedWrites.begin(),
            batch->expectedWrites.end(),
            [](const auto& a, const auto& b) { return a.key < b.key; }
        );
        if (batch->timingActive)
            batch->timingSubmittedAt = Clock::now();
        const auto accepted = store->commit(
            batch->snapshot->revision - 1,
            std::move(mutations),
            [self = shared_from_this(),
             batch](AtomicJournal::Result result)
            {
                const auto callbackAt = batch->timingActive
                                            ? Clock::now()
                                            : Clock::time_point{};
                Clock::time_point publishedAt{};
                self->writing = false;
                {
                    std::lock_guard lock(self->mutex);
                    self->counts.writeInFlight = false;
                }
                if (result && *result == batch->snapshot->revision)
                {
                    const auto durable = self->store->snapshot();
                    if (durable->revision !=
                            batch->snapshot->revision ||
                        !durable->verifiesTransition(
                            *batch->predecessor,
                            batch->expectedWrites
                        ))
                    {
                        self->failJobs(
                            batch->jobs,
                            Error::OutcomeUnknown
                        );
                        self->fail();
                        return;
                    }
                    const bool roomChanged = batch->bootstrap ||
                                             !batch
                                                  ->directoryCandidate
                                                  ->mutations()
                                                  .empty();
                    auto directory = self->migration.publish(
                        std::move(*batch->directoryCandidate),
                        *self->store,
                        *result
                    );
                    if (!directory)
                    {
                        self->failJobs(
                            batch->jobs,
                            Error::OutcomeUnknown
                        );
                        self->fail();
                        return;
                    }
                    batch->snapshot->directory = std::move(*directory
                    );
                    self->published.store(
                        batch->snapshot,
                        std::memory_order_release
                    );
                    if (batch->timingActive)
                        publishedAt = Clock::now();
                    {
                        std::lock_guard lock(self->mutex);
                        ++self->counts.committed;
                        if (batch->bootstrap)
                        {
                            self->counts.initialized = true;
                            self->counts.ready = !self->stopping.load(
                            );
                        }
                    }
                    const auto acknowledged = Clock::now();
                    if (!self->completeScheduling(
                            *batch,
                            acknowledged
                        ))
                    {
                        self->failJobs(
                            batch->jobs,
                            Error::OutcomeUnknown
                        );
                        self->fail();
                        return;
                    }
                    self->notifyPublication(roomChanged);
                    logRoomPublications(
                        batch->roomEvents,
                        acknowledged
                    );
                    for (const auto binding : batch->revoked)
                        if (self->config.onRevoked)
                            try
                            {
                                self->config.onRevoked(binding);
                            }
                            catch (...)
                            {
                                std::lock_guard lock(self->mutex);
                                ++self->counts.callbackFailures;
                            }
                    for (std::size_t i = 0; i < batch->jobs.size();
                         ++i)
                        self->deliver(
                            batch->jobs[i],
                            std::move(batch->replies[i])
                        );
                    // The next pump can synchronously prepare another
                    // batch.
                    self->completedTiming(
                        *batch,
                        callbackAt,
                        publishedAt
                    );
                }
                else
                {
                    const auto error = result
                                           ? Error::OutcomeUnknown
                                           : mapError(result.error());
                    self->failJobs(batch->jobs, error);
                    if (batch->roomTurn)
                        self->schedulingBlockedRevision =
                            batch->snapshot->revision - 1;
                    if (batch->bootstrap ||
                        error == Error::OutcomeUnknown ||
                        error == Error::Unavailable ||
                        error == Error::InvalidState)
                        self->fail();
                }
                self->pump();
            }
        );
        if (!accepted)
        {
            if (batch->roomTurn)
                schedulingBlockedRevision = batch->snapshot
                                                ->revision -
                                            1;
            writing = false;
            {
                std::lock_guard lock(mutex);
                counts.writeInFlight = false;
            }
            failJobs(
                batch->jobs,
                store->stats().poisoned ? Error::OutcomeUnknown
                                        : Error::Capacity
            );
            if (batch->bootstrap || store->stats().poisoned)
                fail();
            else
                resume();
        }
    }
    catch (...)
    {
        if (batch->roomTurn)
            schedulingBlockedRevision = batch->snapshot->revision - 1;
        writing = false;
        {
            std::lock_guard lock(mutex);
            counts.writeInFlight = false;
        }
        failJobs(batch->jobs, Error::Capacity);
        if (batch->bootstrap)
            fail();
        else
            resume();
    }
    void transact(
        std::vector<std::shared_ptr<Job>> jobs,
        bool tick,
        bool shareCutoffs,
        std::span<const std::uint64_t> dueIngressRooms,
        Clock::time_point timingBuildAt = {}
    )
    {
        if (config.observeTimings &&
            timingBuildAt == Clock::time_point{})
            timingBuildAt = Clock::now();
        struct ReclaimDoesNotShare
        {
        };
        const auto maintenanceThrough = tick ? maintenanceRequested
                                             : 0;
        const bool maintenance = tick && maintenanceThrough >
                                             maintenanceCommitted;
        std::vector<std::shared_ptr<CaptureSlot>> slots;
        try
        {
            const auto source = published.load(
                std::memory_order_acquire
            );
            if (!source || source->revision == UINT64_MAX)
                throw std::invalid_argument(
                    "authority revision exhausted"
                );
            WorkingState::Auxiliary frozen;
            frozen.now = config.now();
            frozen.wall = config.wallNow();
            if (maintenance && jobs.empty() &&
                !tickWork(*source, frozen.now, frozen.wall))
            {
                maintenanceCommitted = maintenanceThrough;
                resume();
                return;
            }
            if (frozen.wall < 0 ||
                frozen.wall >
                    std::chrono::duration_cast<std::chrono::seconds>(
                        std::chrono::system_clock::duration::max()
                    )
                        .count())
                throw std::invalid_argument(
                    "invalid authority wall clock"
                );
            const bool heartbeatOnly =
                !tick && !shareCutoffs && dueIngressRooms.empty() &&
                jobs.size() == 1 && jobs.front()->heartbeat &&
                source->m_domain &&
                source->m_domain->core->heartbeatStable &&
                !jobs.front()->heartbeat->externalCancellation->load(
                    std::memory_order_acquire
                ) &&
                frozen.now < jobs.front()->deadline &&
                canUseRoomOnly(
                    *source,
                    frozen.now,
                    frozen.wall,
                    true
                );
            const bool queuedTickets = source->core.queue.metrics
                                           .queued != 0;
            const bool allRoomBuilders = std::all_of(
                jobs.begin(),
                jobs.end(),
                [](const auto& job) { return bool(job->roomBuilder); }
            );
            const bool roomBuildersOnly = (!tick || !queuedTickets) &&
                                          allRoomBuilders &&
                                          canUseRoomOnly(
                                              *source,
                                              frozen.now,
                                              frozen.wall,
                                              !tick && !jobs.empty()
                                          );

            // Fold terminal-ticket expiry when every other domain
            // fact is still valid. The ACK covers the real queue
            // maintenance prepared at this transaction's clock.
            const bool
                reclaimForReadySuccessor = !tick && shareCutoffs &&
                                           !jobs.empty() &&
                                           allRoomBuilders &&
                                           !queuedTickets &&
                                           !roomBuildersOnly &&
                                           maintenanceRequested !=
                                               maintenanceCommitted &&
                                           canUseRoomOnly(
                                               *source,
                                               frozen.now,
                                               frozen.wall,
                                               true,
                                               true
                                           );
            // Share a real empty-queue clock advance with an already
            // selected typed Apply and its due successor. Equal-clock
            // turns keep the original immutable Core backing.
            const bool
                ordinaryMaintenance = !tick && shareCutoffs &&
                                      !jobs.empty() &&
                                      roomBuildersOnly &&
                                      !queuedTickets &&
                                      maintenanceRequested !=
                                          maintenanceCommitted &&
                                      (!source->core.queue.lastNow ||
                                       *source->core.queue.lastNow <
                                           frozen.now);
            const bool ingressBatch = !jobs.empty() &&
                                      std::all_of(
                                          jobs.begin(),
                                          jobs.end(),
                                          [](const auto& job) {
                                              return bool(job->ingress
                                              );
                                          }
                                      );
            const bool
                tryQueueLocalMaintenance = ordinaryMaintenance ||
                                           reclaimForReadySuccessor ||
                                           (tick && maintenance &&
                                            !queuedTickets &&
                                            (jobs.empty() ||
                                             ingressBatch) &&
                                            canUseRoomOnly(
                                                *source,
                                                frozen.now,
                                                frozen.wall,
                                                true,
                                                true
                                            ));
            bool queueLocalMaintenance = tryQueueLocalMaintenance;
            bool ingressOnly = ingressBatch && !queuedTickets &&
                               (queueLocalMaintenance ||
                                canUseRoomOnly(
                                    *source,
                                    frozen.now,
                                    frozen.wall
                                ));
            std::shared_ptr<Snapshot::DomainBacking> ingressDomain;
            std::vector<detail::RoomIngressOutcome> ingressOutcomes;
            std::vector<RoomDirectoryCommand> roomChanges;
            if (ingressOnly || queueLocalMaintenance || heartbeatOnly)
            {
                try
                {
                    ingressDomain = std::make_shared<
                        Snapshot::DomainBacking>();
                    ingressDomain->core = source->m_domain->core;
                    ingressDomain->meta = source->meta;
                    if (heartbeatOnly)
                        jobs.front()->heartbeat->apply(
                            ingressDomain->meta,
                            frozen.now
                        );
                    if (ingressBatch)
                    {
                        ingressOutcomes.reserve(jobs.size());
                        std::optional<detail::RoomIngressLookup>
                            ingressLookup;
                        try
                        {
                            std::vector<const RoomIngress*> requests;
                            requests.reserve(jobs.size());
                            for (const auto& job : jobs)
                                requests.push_back(&*job->ingress);
                            ingressLookup.emplace(
                                source->core.registry,
                                ingressDomain->meta,
                                requests
                            );
                        }
                        catch (...)
                        {
                            // An optional index cannot change the
                            // linear interpreter.
                            ingressLookup.reset();
                        }
                        for (const auto& job : jobs)
                        {
                            const bool cancelled =
                                job->externalCancellation &&
                                job->externalCancellation->load(
                                    std::memory_order_acquire
                                );
                            auto outcome = detail::planRoomIngress(
                                *job->ingress,
                                *source,
                                ingressDomain->meta,
                                roomChanges,
                                frozen.now,
                                frozen.wall,
                                config.directoryLimits,
                                job->deadline,
                                cancelled,
                                ingressLookup ? &*ingressLookup
                                              : nullptr
                            );
                            if (outcome.needsFull)
                            {
                                // No external callback ran. Replay
                                // only these closed intents through
                                // the original full interpreter.
                                ingressOnly = false;
                                queueLocalMaintenance = false;
                                break;
                            }
                            // A proven post-authorization business
                            // rejection is still a durable result of
                            // this metadata candidate.
                            ingressOutcomes.push_back(
                                std::move(outcome)
                            );
                        }
                        // Release positions before queue preparation
                        // moves metadata.
                        ingressLookup.reset();
                    }
                    if (queueLocalMaintenance)
                        prepareQueueMaintenance(
                            *source,
                            *ingressDomain,
                            frozen.now,
                            frozen.wall
                        );
                }
                catch (...)
                {
                    if (!tryQueueLocalMaintenance)
                        throw;
                    // Only private closed drafts exist: replay from
                    // the same frozen clocks before any reply slot or
                    // callback escapes.
                    ingressOnly = false;
                    queueLocalMaintenance = false;
                }
                if (!ingressOnly && !queueLocalMaintenance &&
                    !heartbeatOnly)
                {
                    ingressOutcomes.clear();
                    roomChanges.clear();
                    ingressDomain.reset();
                }
            }
            const bool roomOnly = roomBuildersOnly || ingressOnly ||
                                  queueLocalMaintenance ||
                                  heartbeatOnly;
            const bool sharedReclaim = (reclaimForReadySuccessor ||
                                        ordinaryMaintenance) &&
                                       queueLocalMaintenance;
            const bool appendCutoffs = tick ||
                                       (shareCutoffs &&
                                        (roomBuildersOnly ||
                                         sharedReclaim) &&
                                        (!queuedTickets ||
                                         maintenanceRequested ==
                                             maintenanceCommitted));
            std::unique_ptr<WorkingState> candidate;
            if (!roomOnly)
                candidate = working(source, &frozen);
            auto& changes = roomOnly ? roomChanges
                                     : candidate->roomChanges;
            std::set<RoomIdentity> selectedRooms;
            slots.reserve(jobs.size());
            for (std::size_t index = 0; index < jobs.size(); ++index)
            {
                const auto& job = jobs[index];
                auto slot = std::make_shared<CaptureSlot>();
                slots.push_back(slot);
                job->ingressReceipt.reset();
                if (heartbeatOnly)
                {
                    Reply reply;
                    reply->set_msg_id(arena::protocol::MSG_PONG);
                    slot->reply.emplace(std::move(reply));
                }
                else if (ingressOnly)
                {
                    auto& outcome = ingressOutcomes[index];
                    job->ingressReceipt = std::move(outcome.receipt);
                    slot->reply.emplace(std::move(outcome.reply));
                }
                else if (job->ingress)
                {
                    const bool
                        cancelled = job->externalCancellation &&
                                    job->externalCancellation->load(
                                        std::memory_order_acquire
                                    );
                    auto outcome = detail::processRoomIngress(
                        *job->ingress,
                        *candidate,
                        config.directoryLimits,
                        job->deadline,
                        cancelled
                    );
                    if (outcome.needsFull)
                        throw std::invalid_argument(
                            "full ingress interpreter deferred"
                        );
                    job->ingressReceipt = std::move(outcome.receipt);
                    slot->reply.emplace(std::move(outcome.reply));
                }
                else if (job->roomBuilder)
                {
                    auto delta = job->roomBuilder(
                        *source,
                        frozen.now,
                        frozen.wall
                    );
                    validateDelta(*job, delta, *source);
                    std::set<RoomIdentity> rooms;
                    for (const auto& command : delta.commands)
                        rooms.insert(std::visit(
                            [](const auto& value)
                            { return value.room; },
                            command
                        ));
                    const bool overlap = std::any_of(
                        rooms.begin(),
                        rooms.end(),
                        [&](const auto& id)
                        { return selectedRooms.contains(id); }
                    );
                    if (overlap)
                    {
                        // A later builder must observe the first
                        // room's ACK. Put its FIFO suffix back before
                        // any candidate state or scheduling admission
                        // has escaped this turn.
                        std::lock_guard lock(mutex);
                        auto prepared = controlJobs;
                        for (auto it = jobs.rbegin();
                             it != std::make_reverse_iterator(
                                       jobs.begin() + index
                                   );
                             ++it)
                            prepared.push_front(*it);
                        controlJobs.swap(prepared);
                        jobs.resize(index);
                        slots.pop_back();
                        break;
                    }
                    selectedRooms.insert(rooms.begin(), rooms.end());
                    changes.insert(
                        changes.end(),
                        std::make_move_iterator(delta.commands.begin()
                        ),
                        std::make_move_iterator(delta.commands.end())
                    );
                    slot->reply.emplace(std::move(delta.reply));
                }
                else
                    job->mutation(
                        *candidate,
                        [slot](Reply reply)
                        {
                            if (!slot->open)
                                return;
                            if (slot->reply)
                                slot->invalid = true;
                            else
                                slot->reply.emplace(std::move(reply));
                        }
                    );
            }
            std::vector<ScheduledAdmission> scheduled;
            std::vector<RoomIdentity> blocked;
            std::optional<RoomIdentity> after;
            bool timingCutoffs = false;
            if (appendCutoffs)
            {
                scheduled.reserve(config.directoryLimits.maxCommands);
                blocked.reserve(schedules.size());
            }
            if (maintenance && !queueLocalMaintenance)
                advance(*candidate);
            std::optional<RegistryCheckpoint> capturedRegistry;
            if (!roomOnly)
                capturedRegistry = candidate->online->checkpoint();
            const auto& registry = queueLocalMaintenance
                                       ? ingressDomain->core->core
                                             .registry
                                       : (roomOnly
                                              ? source->core.registry
                                              : *capturedRegistry);
            if (!roomOnly)
                reconcileTransports(*candidate, registry);
            for (const auto& slot : slots)
                if (!slot->reply || slot->invalid ||
                    (slot->reply->has_value() &&
                     slot->reply->value().ByteSizeLong() >
                         authorityCodecMaxBytes))
                    throw std::invalid_argument(
                        "mutation did not capture exactly one "
                        "bounded reply"
                    );
            std::optional<RoomMigration::Candidate>
                roomDirectoryCandidate;
            std::shared_ptr<Snapshot> next;
            std::vector<AtomicJournal::Mutation> mutations;
            if (roomOnly)
            {
                next = heartbeatOnly ? freezeHeartbeat(
                                           source,
                                           ingressDomain,
                                           frozen.now,
                                           roomDirectoryCandidate
                                       )
                                     : freezeRooms(
                                           source,
                                           changes,
                                           frozen.now,
                                           roomDirectoryCandidate,
                                           ingressDomain
                                       );
                if (queueLocalMaintenance || heartbeatOnly)
                {
                    mutations.reserve(
                        roomDirectoryCandidate->mutations().size() + 2
                    );
                    mutations.push_back(
                        {std::string(coreKey),
                         ingressDomain->core->encodedCore}
                    );
                }
                else
                    mutations = roomDirectoryCandidate->mutations();
                if (ingressOnly || queueLocalMaintenance ||
                    heartbeatOnly)
                {
                    if (!ingressDomain->meta.SerializeToString(
                            &ingressDomain->encodedMeta
                        ) ||
                        ingressDomain->encodedMeta.size() >
                            authorityCodecMaxBytes)
                        throw std::invalid_argument(
                            "ingress metadata encoding failed"
                        );
                    mutations.push_back(
                        {std::string(metadataKey),
                         ingressDomain->encodedMeta}
                    );
                    ingressDomain.reset();
                }
                if (queueLocalMaintenance || heartbeatOnly)
                {
                    const auto& roomWrites = roomDirectoryCandidate
                                                 ->mutations();
                    mutations.insert(
                        mutations.end(),
                        roomWrites.begin(),
                        roomWrites.end()
                    );
                }
            }
            else
            {
                auto frozenView = freeze(
                    *candidate,
                    std::move(*capturedRegistry),
                    source->revision + 1,
                    source.get()
                );
                mutations = encode(frozenView, candidate.get());
                next = std::move(frozenView.snapshot);
            }
            if (appendCutoffs)
            {
                // Freeze and encode the existing overlay exactly
                // once. Tick Accepts alter only directory
                // inbox/receipt facts, so the prepared Core/Meta and
                // image projections remain reusable.
                auto& preparedDirectory =
                    roomOnly ? roomDirectoryCandidate
                             : candidate->m_aux->directoryCandidate;
                detail::CutoffBudget budget(
                    mutations,
                    config.journal.maxRecordBytes
                );
                if (sharedReclaim &&
                    (budget.journalBytes() >
                         config.journal.maxRecordBytes ||
                     (ordinaryMaintenance &&
                      std::none_of(
                          changes.begin(),
                          changes.end(),
                          [](const auto& change) {
                              return std::holds_alternative<
                                  RoomApply>(change);
                          }
                      ))))
                    throw ReclaimDoesNotShare{};
                const auto priorChanges = changes.size();
                const auto* validatedSnapshot = next.get();
                const auto* validatedDomain = next->m_domain.get();
                const auto* validatedImages = &next->roomImages;
                std::vector<RoomMigration::PreparedTick>
                    preparedTicks;
                const auto generated = appendRoomCutoffs(
                    source,
                    *next,
                    frozen.now,
                    frozen.wall,
                    changes,
                    scheduled,
                    blocked,
                    after,
                    preparedDirectory->planned(),
                    preparedTicks,
                    budget,
                    dueIngressRooms,
                    reclaimForReadySuccessor && queueLocalMaintenance
                );
                timingCutoffs = changes.size() != priorChanges;
                if (sharedReclaim && changes.size() == priorChanges)
                    throw ReclaimDoesNotShare{};
                if (!maintenance && jobs.empty() && changes.empty())
                {
                    for (const auto id : blocked)
                        if (auto found = schedules.find(id);
                            found != schedules.end())
                            found->second
                                .blockedRevision = source->revision;
                    resume();
                    return;
                }
                if (changes.size() != priorChanges)
                {
                    // Check the borrowed proof before consuming its
                    // immutable prefix candidate.
                    // Both freeze paths established metadata
                    // validity, by full validation or the closed
                    // inherited proof. Generated Tick Accepts only
                    // append inbox/receipt facts; they preserve
                    // directory identities/lifecycles and
                    // Settlement-kind inputs read by validMetadata.
                    // No callback or candidate mutation occurs
                    // between these plans.
                    const bool reuse = next.get() ==
                                           validatedSnapshot &&
                                       next->m_domain.get() ==
                                           validatedDomain &&
                                       &next->roomImages ==
                                           validatedImages &&
                                       generated.covers(
                                           *next,
                                           preparedDirectory->planned(
                                           ),
                                           changes,
                                           priorChanges,
                                           nanos(frozen.now)
                                       );
                    auto finalDirectory = [&]
                    {
                        if (reuse)
                        {
                            auto extended = migration.extendTicks(
                                std::move(*preparedDirectory),
                                std::span(changes).subspan(
                                    priorChanges
                                ),
                                nanos(frozen.now),
                                preparedTicks
                            );
                            if (extended)
                                return extended;
                        }
                        preparedTicks.clear();
                        return migration.plan(
                            *source->directory,
                            changes,
                            nanos(frozen.now)
                        );
                    }();
                    if (!finalDirectory ||
                        (!reuse && !validMetadata(
                                       *next,
                                       config,
                                       &finalDirectory->planned()
                                   )))
                        throw std::invalid_argument(
                            "final cutoff directory rejected"
                        );
                    std::erase_if(
                        mutations,
                        [](const auto& mutation)
                        {
                            return std::string_view(mutation.key)
                                .starts_with("room-directory/");
                        }
                    );
                    const auto& roomWrites = finalDirectory
                                                 ->mutations();
                    mutations.insert(
                        roomOnly && !queueLocalMaintenance
                            ? mutations.begin()
                            : mutations.end(),
                        roomWrites.begin(),
                        roomWrites.end()
                    );
                    preparedDirectory.emplace(
                        std::move(*finalDirectory)
                    );
                }
            }
            if (mutations.empty())
                mutations.push_back(
                    {std::string(coreKey),
                     source->m_domain->core->encodedCore}
                );
            auto batch = std::make_shared<Batch>();
            if (config.observeTimings)
            {
                batch->timingActive = true;
                batch->timingBuildAt = timingBuildAt;
                if (jobs.empty())
                    batch->timingClass = TimingBatch::Maintenance;
                else if (std::all_of(
                             jobs.begin(),
                             jobs.end(),
                             [](const auto& job)
                             { return bool(job->ingress); }
                         ))
                    batch->timingClass = TimingBatch::RoomIngress;
                else if (std::all_of(
                             jobs.begin(),
                             jobs.end(),
                             [](const auto& job)
                             { return bool(job->roomBuilder); }
                         ))
                    batch->timingClass = TimingBatch::RoomBuilder;
                else if (std::all_of(
                             jobs.begin(),
                             jobs.end(),
                             [](const auto& job) {
                                 return job->mode ==
                                        MutationMode::MatchStatus;
                             }
                         ))
                    batch->timingClass = TimingBatch::MatchStatus;
                else if (std::all_of(
                             jobs.begin(),
                             jobs.end(),
                             [](const auto& job)
                             { return job->batchesMatchControl(); }
                         ))
                    batch->timingClass = TimingBatch::MatchControl;
                batch->timingApplies = std::any_of(
                    changes.begin(),
                    changes.end(),
                    [](const auto& change) {
                        return std::holds_alternative<RoomApply>(
                            change
                        );
                    }
                );
                batch->timingCutoffs = timingCutoffs;
            }
            batch->timingHeartbeat = batch->timingActive &&
                                     jobs.size() == 1 &&
                                     bool(jobs.front()->heartbeat);
            batch->timingHeartbeatLeaseOnly = heartbeatOnly;
            batch->snapshot = next;
            batch->scheduled = std::move(scheduled);
            batch->cutoffAfter = after;
            batch->maintenanceThrough = sharedReclaim
                                            ? maintenanceRequested
                                            : maintenanceThrough;
            batch->timingMaintenance = batch->timingActive &&
                                       batch->maintenanceThrough >
                                           maintenanceCommitted;
            batch->roomTurn = tick;
            std::vector<RoomIdentity> changedRooms;
            changedRooms.reserve(changes.size());
            for (const auto& change : changes)
                changedRooms.push_back(std::visit(
                    [](const auto& command) { return command.room; },
                    change
                ));
            std::sort(changedRooms.begin(), changedRooms.end());
            changedRooms.erase(
                std::unique(changedRooms.begin(), changedRooms.end()),
                changedRooms.end()
            );
            batch->roomEvents = roomPublicationEvents(
                *source,
                *next,
                changedRooms
            );
            next->m_roomChanges = std::make_shared<
                const Snapshot::RoomChanges>(
                Snapshot::RoomChanges{source, std::move(changedRooms)}
            );
            batch->directoryCandidate =
                roomOnly
                    ? std::move(roomDirectoryCandidate)
                    : std::move(candidate->m_aux->directoryCandidate);
            batch->jobs = jobs;
            batch->replies.reserve(jobs.size());
            for (auto& slot : slots)
                batch->replies.push_back(
                    {std::move(*slot->reply), next}
                );
            if (candidate)
                batch->revoked = candidate->m_aux->revoked;
            closeSlots(slots);
            candidate.reset();
            if (stopping.load())
            {
                failJobs(jobs, Error::Cancelled);
                resume();
                return;
            }
            // Rebuild surviving jobs from committed state if a caller
            // cancelled during CPU preparation. No partial candidate
            // is ever written.
            std::vector<std::shared_ptr<Job>> cancelled;
            cancelled.reserve(jobs.size());
            for (const auto& job : jobs)
                if (expired(*job))
                    cancelled.push_back(job);
            if (!cancelled.empty())
            {
                {
                    std::lock_guard lock(mutex);
                    auto& target = tick ? roomJobs : controlJobs;
                    auto prepared = target;
                    for (auto it = jobs.rbegin(); it != jobs.rend();
                         ++it)
                        if (std::find(
                                cancelled.begin(),
                                cancelled.end(),
                                *it
                            ) == cancelled.end())
                            prepared.push_front(*it);
                    target.swap(prepared);
                }
                failJobs(cancelled, Error::Cancelled);
                resume();
                return;
            }
            admit(std::move(batch), std::move(mutations));
        }
        catch (const std::overflow_error&)
        {
            closeSlots(slots);
            failJobs(jobs, Error::InvalidState);
            fail();
        }
        catch (const ReclaimDoesNotShare&)
        {
            // No successor fit. Drop all private queue work and
            // rebuild the pure typed prefix with its original budget.
            closeSlots(slots);
            slots.clear();
            transact(std::move(jobs), tick, false, {}, timingBuildAt);
        }
        catch (const std::bad_alloc&)
        {
            closeSlots(slots);
            failJobs(jobs, Error::Capacity);
            if (tick)
                if (auto current = published.load())
                    schedulingBlockedRevision = current->revision;
            resume();
        }
        catch (...)
        {
            closeSlots(slots);
            failJobs(jobs, Error::InvalidState);
            if (tick && jobs.empty())
                if (auto current = published.load())
                    schedulingBlockedRevision = current->revision;
            resume();
        }
    }
    void pump()
    try
    {
        if (writing)
            return;
        if (stopping.load())
        {
            close();
            return;
        }
        const auto source = published.load(std::memory_order_acquire);
        if (!source)
            return;
        refreshSchedules(*source, Clock::now());
        if (tickRequested.exchange(false))
            signalRound(true);
        const bool schedulingOpen = schedulingBlockedRevision !=
                                    source->revision;
        const bool cutoffWork = schedulingOpen &&
                                scheduledCutoffWork(*source);
        const bool roomWork = schedulingOpen &&
                              (maintenanceRequested !=
                                   maintenanceCommitted ||
                               cutoffWork);
        std::vector<std::shared_ptr<Job>> jobs;
        bool tick = false;
        bool shareCutoffs = false;
        std::vector<std::uint64_t> dueIngressRooms;
        {
            std::lock_guard lock(mutex);
            if (!counts.ready)
                return;
            const bool eligibleJobs = !roomJobs.empty() &&
                                      roomJobs.front()
                                              ->roomSequence <=
                                          roomDueThrough &&
                                      schedulingOpen;
            if ((roomWork || eligibleJobs) &&
                (controlJobs.empty() || !lastWasTick))
            {
                const auto batchLimit = std::max<std::size_t>(
                    1,
                    std::min(
                        config.maxRoomPending,
                        config.directoryLimits.maxCommands / 2
                    )
                );
                std::size_t count = 0;
                while (count < roomJobs.size() &&
                       count < batchLimit &&
                       roomJobs[count]->roomSequence <= roomDueThrough
                )
                    ++count;
                jobs.reserve(count);
                const auto end = roomJobs.begin() +
                                 static_cast<std::ptrdiff_t>(count);
                jobs.assign(roomJobs.begin(), end);
                roomJobs.erase(roomJobs.begin(), end);
                tick = true;
            }
            else if (!controlJobs.empty())
            {
                if (controlJobs.front()->batchesMatchControl())
                {
                    // Revalidate each request against the same draft.
                    // Other controls remain FIFO barriers.
                    constexpr std::size_t matchBatchLimit = 4;
                    jobs.reserve(
                        std::min(matchBatchLimit, controlJobs.size())
                    );
                    while (jobs.size() < matchBatchLimit &&
                           !controlJobs.empty() &&
                           controlJobs.front()->batchesMatchControl())
                    {
                        jobs.push_back(std::move(controlJobs.front())
                        );
                        controlJobs.pop_front();
                    }
                }
                else if (!controlJobs.front()->roomBuilder)
                {
                    jobs.reserve(1);
                    jobs.push_back(std::move(controlJobs.front()));
                    controlJobs.pop_front();
                }
                else
                {
                    std::size_t commands = 0, bytes = 0;
                    const auto limit = std::max<std::size_t>(
                        1,
                        std::min(
                            config.maxPending,
                            config.directoryLimits.maxCommands
                        )
                    );
                    jobs.reserve(std::min(limit, controlJobs.size()));
                    while (!controlJobs.empty() &&
                           jobs.size() < limit &&
                           controlJobs.front()->roomBuilder)
                    {
                        const auto& budget = controlJobs.front()
                                                 ->roomBudget;
                        if (budget.commands >
                                config.directoryLimits.maxCommands -
                                    commands ||
                            budget.bytes >
                                config.journal.maxRecordBytes - bytes)
                            break;
                        commands += budget.commands;
                        bytes += budget.bytes;
                        jobs.push_back(std::move(controlJobs.front())
                        );
                        controlJobs.pop_front();
                    }
                    shareCutoffs = schedulingOpen &&
                                   scheduledCutoffWork(*source, true);
                    if (shareCutoffs && eligibleJobs)
                    {
                        // An older ingress resolves from committed
                        // membership. Its payload may name a stale
                        // incarnation. Fence all lifetimes of its
                        // actual room or defer the optional batching.
                        try
                        {
                            for (const auto& job : roomJobs)
                            {
                                if (job->roomSequence >
                                    roomDueThrough)
                                    break;
                                if (!job->ingress ||
                                    !job->ingress->actorIncarnation)
                                {
                                    shareCutoffs = false;
                                    dueIngressRooms.clear();
                                    break;
                                }
                                const auto
                                    room = ingressQos.pendingRoom(
                                        source,
                                        job->ingress->player
                                    );
                                if (!room)
                                {
                                    shareCutoffs = false;
                                    dueIngressRooms.clear();
                                    break;
                                }
                                dueIngressRooms.push_back(*room);
                            }
                        }
                        catch (const std::bad_alloc&)
                        {
                            // The selected control jobs must still
                            // commit if optional cutoff work cannot
                            // be prepared.
                            shareCutoffs = false;
                            dueIngressRooms.clear();
                        }
                    }
                }
            }
        }
        lastWasTick = tick;
        selectedTiming(jobs);
        for (auto it = jobs.begin(); it != jobs.end();)
            if (expired(**it))
            {
                auto job = *it;
                it = jobs.erase(it);
                {
                    std::lock_guard lock(mutex);
                    ++counts.cancelled;
                }
                deliver(job, std::unexpected(Error::Cancelled));
            }
            else
                ++it;
        if (jobs.empty())
        {
            if (!tick)
            {
                bool more;
                {
                    std::lock_guard lock(mutex);
                    more = !controlJobs.empty();
                }
                if (more)
                    resume();
                return;
            }
        }
        std::sort(dueIngressRooms.begin(), dueIngressRooms.end());
        dueIngressRooms.erase(
            std::unique(
                dueIngressRooms.begin(),
                dueIngressRooms.end()
            ),
            dueIngressRooms.end()
        );
        transact(
            std::move(jobs),
            tick,
            shareCutoffs,
            dueIngressRooms
        );
    }
    catch (...)
    {
        fail();
    }

    void validateReplays(
        const AtomicJournal::Snapshot& durable,
        const Snapshot& current,
        const std::vector<ReplayArchiveTail>* validated = nullptr
    )
    {
        for (const auto& [key, value] : durable.values)
        {
            (void)value;
            if (key != coreKey && key != metadataKey &&
                !key.starts_with("replay/") &&
                !key.starts_with("room-directory/"))
                throw std::invalid_argument(
                    "unknown authority journal key"
                );
        }
        const auto multiply =
            [](std::uint64_t left, std::uint64_t right)
        {
            return right && left > UINT64_MAX / right ? UINT64_MAX
                                                      : left * right;
        };
        const auto add = [](std::uint64_t left, std::uint64_t right) {
            return right > UINT64_MAX - left ? UINT64_MAX
                                             : left + right;
        };
        service::room::ReplayFileLimits limits;
        limits.maxMembers = config.rooms.actor.maxMembers;
        limits.maxInputsPerTick = config.rooms.actor.maxInputsPerTick;
        limits.maxHistoryTicks = config.rooms.actor.historyTicks;
        // Each encoded logical component consumes at least one byte.
        // The largest expanded file component is a 48-byte
        // PlayerState; each complete archive additionally owns its
        // 104-byte header/footer. These are conservative bounds on
        // already admitted journal state, not the offline export
        // tool's default file/tick policy.
        limits.maxFileBytes = add(
            multiply(config.journal.maxStateBytes, 48),
            multiply(config.journal.maxKeys, 104)
        );
        limits.maxTicks = std::min<std::uint64_t>(
            config.journal.maxStateBytes,
            multiply(config.journal.maxKeys, authorityCodecMaxItems)
        );
        std::optional<std::vector<ReplayArchiveTail>> local;
        if (!validated)
        {
            auto archives = inspectReplayArchives(
                durable,
                limits,
                config.journal.maxKeys
            );
            if (!archives)
                throw std::invalid_argument(
                    "committed replay archive is invalid"
                );
            local.emplace(std::move(*archives));
            validated = &*local;
        }
        using Identity = std::pair<std::uint64_t, std::uint64_t>;
        std::map<Identity, const service::room::Snapshot*> actors;
        for (const auto& actor : current.core.rooms.actors)
            actors.emplace(
                Identity{actor.roomId.value(), actor.incarnation},
                &actor
            );
        std::set<Identity> histories;
        for (const auto& archive : *validated)
        {
            if (archive.incarnation >
                current.meta.incarnation_high_water())
                throw std::invalid_argument(
                    "committed replay exceeds incarnation watermark"
                );
            const Identity identity{
                archive.roomId,
                archive.incarnation};
            histories.insert(identity);
            const auto actor = actors.find(identity);
            if (actor != actors.end() &&
                (actor->second->tick != archive.lastTick ||
                 actor->second->checksum != archive.checksum))
                throw std::invalid_argument(
                    "legacy replay tail differs from committed actor "
                    "metadata"
                );
        }
        for (const auto& [identity, actor] : actors)
            if (actor->tick && !histories.contains(identity))
                throw std::invalid_argument(
                    "committed legacy actor has no input history"
                );
        for (const auto id : current.directory->ids())
        {
            const auto* route = current.directory->find(id);
            if (route && route->image.tick &&
                !histories.contains({id.room, id.incarnation}))
                throw std::invalid_argument(
                    "committed worker image has no physical replay "
                    "history"
                );
        }
    }
    struct Recovery
    {
        using Reader = ReplayArchiveViewReader;
        static_assert(std::is_nothrow_move_constructible_v<
                      Reader::ViewResult>);
        static_assert(std::is_nothrow_move_constructible_v<
                      Reader::InspectResult>);
        /// Only the owner changes stage and notification admission.
        /// Store callback writes one result, publishes ready, then
        /// only cancels wake.
        bool inspecting{false}, waiting{false}, rejected{false};
        /// Release/acquire publication from the Store callback to the
        /// owner.
        std::atomic<bool> ready{false};
        /// First-stage chain proof, consumed only after producer
        /// delivery ends.
        std::optional<Reader::ViewResult> viewResult;
        /// Structural ordered history tails, without evaluating room
        /// physics.
        std::optional<Reader::InspectResult> inspectResult;
        /// Private read capability matching exactly the startup head
        /// set.
        std::shared_ptr<const ReplayArchiveView> view;
        /// Exact retained source and unexposed candidate through
        /// physical drain.
        std::shared_ptr<const AtomicJournal::Snapshot> durable;
        std::shared_ptr<Snapshot> snapshot;
        /// Concrete consumer borrows the Store retained by immutable
        /// Config.
        std::shared_ptr<Reader> reader;
        /// Prepared before admission; reused only after the callback
        /// returns.
        boost::asio::steady_timer wake;
        Recovery(
            boost::asio::any_io_executor owner,
            std::shared_ptr<const AtomicJournal::Snapshot> source,
            std::shared_ptr<Snapshot> candidate,
            std::shared_ptr<Reader> consumer
        )
            : durable(std::move(source))
            , snapshot(std::move(candidate))
            , reader(std::move(consumer))
            , wake(owner)
        {
        }
    };
    /** @brief Publishes a completely validated startup candidate on
     * its owner. */
    void publishRecovered(std::shared_ptr<Snapshot> snapshot)
    {
        if (stopping.load())
        {
            close();
            return;
        }
        armTick();
        published.store(
            std::move(snapshot),
            std::memory_order_release
        );
        {
            std::lock_guard lock(mutex);
            counts.initialized = true;
            counts.ready = !stopping.load();
        }
        notifyPublication(true);
        if (stopping.load())
            close();
        else
            pump();
    }
    /** @brief Prepares an owner notification or an independent
     * delivery-tail poll. */
    void armRecovery(
        const std::shared_ptr<Recovery>& job, bool tail = false
    )
    {
        auto& timer = tail ? recoveryTailTimer : job->wake;
        if (tail)
            timer.expires_after(std::chrono::milliseconds(5));
        else
            timer.expires_at(
                std::chrono::steady_clock::time_point::max()
            );
        timer.async_wait(
            [self = shared_from_this(), job](auto error)
            {
                job->waiting = false;
                if (self->recovery != job)
                    return;
                if (error &&
                    error != boost::asio::error::operation_aborted)
                {
                    self->fail();
                    return;
                }
                self->advanceRecovery(job);
            }
        );
        job->waiting = true;
    }
    /** @brief Registers notification before admitting one concrete
     * Reader stage. */
    void launchRecovery(const std::shared_ptr<Recovery>& job)
    {
        job->ready.store(false, std::memory_order_relaxed);
        job->rejected = false;
        if (!job->inspecting)
        {
            Recovery::Reader::ViewCompletion completed =
                [job](auto result) noexcept
            {
                job->viewResult.emplace(std::move(result));
                job->ready.store(true, std::memory_order_release);
                boost::system::error_code ignored;
                arena::runtime::cancelTimer(job->wake, ignored);
            };
            armRecovery(job);
            try
            {
                job->rejected = !job->reader->validate(
                    *job->durable,
                    std::move(completed)
                );
            }
            catch (...)
            {
                job->rejected = true;
            }
        }
        else
        {
            auto limits = config.archiveReplayLimits;
            limits.maxSnapshotKeys = config.journal.maxKeys;
            limits.perFile.maxMembers = std::min(
                limits.perFile.maxMembers,
                static_cast<std::uint64_t>(
                    config.rooms.actor.maxMembers
                )
            );
            limits.perFile.maxInputsPerTick = std::min(
                limits.perFile.maxInputsPerTick,
                static_cast<std::uint64_t>(
                    config.rooms.actor.maxInputsPerTick
                )
            );
            limits.perFile.maxHistoryTicks = std::min(
                limits.perFile.maxHistoryTicks,
                static_cast<std::uint64_t>(
                    config.rooms.actor.historyTicks
                )
            );
            Recovery::Reader::InspectCompletion completed =
                [job](auto result) noexcept
            {
                job->inspectResult.emplace(std::move(result));
                job->ready.store(true, std::memory_order_release);
                boost::system::error_code ignored;
                arena::runtime::cancelTimer(job->wake, ignored);
            };
            armRecovery(job);
            try
            {
                job->rejected = !job->reader->inspect(
                    job->durable,
                    job->view,
                    limits,
                    std::move(completed)
                );
            }
            catch (...)
            {
                job->rejected = true;
            }
        }
        if (job->rejected)
        {
            job->ready.store(true, std::memory_order_release);
            boost::system::error_code ignored;
            arena::runtime::cancelTimer(job->wake, ignored);
        }
    }
    /** @brief Consumes one signaled stage after its real producer
     * delivery drains. */
    void advanceRecovery(const std::shared_ptr<Recovery>& job
    ) noexcept
    {
        try
        {
            if (!job->ready.load(std::memory_order_acquire))
                throw std::invalid_argument(
                    "unexpected archive recovery notification"
                );
            // A different io_context thread may deliver this wake
            // before the Reader callback and Store delivery tail have
            // returned. No new operation may race the Reader's
            // still-busy completion boundary.
            const auto storage = config.archiveStore->stats();
            if (job->reader->stats().pending || storage.pending)
            {
                armRecovery(job, true);
                return;
            }
            if (stopping.load())
            {
                close();
                return;
            }
            if (!storage.accepting || storage.poisoned ||
                storage.writerStopped)
                throw std::invalid_argument(
                    "archive Store closed during startup"
                );
            if (job->rejected)
                throw std::invalid_argument(
                    "archive recovery admission rejected"
                );
            if (!job->inspecting)
            {
                if (!job->viewResult || !*job->viewResult)
                    throw std::invalid_argument(
                        "archive chain recovery failed"
                    );
                job->view = std::move(**job->viewResult);
                job->viewResult.reset();
                job->inspecting = true;
                launchRecovery(job);
                return;
            }
            if (!job->inspectResult || !*job->inspectResult)
                throw std::invalid_argument(
                    "archive replay recovery failed"
                );
            validateReplays(
                *job->durable,
                *job->snapshot,
                &**job->inspectResult
            );
            auto candidate = std::move(job->snapshot);
            job->durable.reset();
            recovery.reset();
            publishRecovered(std::move(candidate));
        }
        catch (...)
        {
            fail();
        }
    }
    /** @brief Retains exact startup source and unexposed state across
     * both reads. */
    void recoverArchives(
        std::shared_ptr<const AtomicJournal::Snapshot> durable,
        std::shared_ptr<Snapshot> snapshot
    )
    {
        if (!config.archiveStore)
            throw std::invalid_argument(
                "archive Store required for startup"
            );
        auto consumer = std::make_shared<ReplayArchiveViewReader>(
            *config.archiveStore,
            config.archiveViewLimits
        );
        auto job = std::make_shared<Recovery>(
            owner,
            std::move(durable),
            std::move(snapshot),
            std::move(consumer)
        );
        recovery = job;
        launchRecovery(job);
    }
    /** @brief Releases recovery only after its prepared wait and
     * Store loans drain. */
    bool recoveryDrained() noexcept
    {
        if (!recovery)
            return true;
        recovery->reader->stop();
        if (recovery->waiting || recovery->reader->stats().pending ||
            config.archiveStore->stats().pending)
            return false;
        recovery.reset();
        return true;
    }
    void bootstrap()
    {
        try
        {
            if (stopping.load())
            {
                close();
                return;
            }
            auto journalConfig = config.journal;
            journalConfig.unchangedPutKeys = {
                std::string(coreKey),
                std::string(metadataKey)};
            journalConfig.splicePutKeys = {
                std::string(coreKey),
                std::string(metadataKey)};
            journalConfig.splicePutPrefix = roomRecordKeyPrefix;
            auto opened = std::make_shared<AtomicJournal>(
                owner,
                std::move(journalConfig)
            );
            {
                std::lock_guard lock(mutex);
                store = opened;
            }
            if (stopping.load())
            {
                close();
                return;
            }
            const auto durable = store->snapshot();
            auto directory = migration.load(*store);
            if (!directory)
                throw std::invalid_argument(
                    "room directory recovery failed"
                );
            initialDirectory = *directory;
            if (durable->values.empty())
            {
                if (durable->revision)
                    throw std::invalid_argument(
                        "nonzero authority revision has no core"
                    );
                auto candidate = working(nullptr);
                auto frozenView = freeze(
                    *candidate,
                    candidate->online->checkpoint(),
                    1
                );
                auto mutations = encode(frozenView, candidate.get());
                auto snapshot = std::move(frozenView.snapshot);
                auto batch = std::make_shared<Batch>();
                batch->snapshot = snapshot;
                batch->directoryCandidate = std::move(
                    candidate->m_aux->directoryCandidate
                );
                batch->bootstrap = true;
                candidate.reset();
                admit(std::move(batch), std::move(mutations));
                return;
            }
            const auto core = durable->values.find(std::string(coreKey
            ));
            const auto metadata = durable->values.find(
                std::string(metadataKey)
            );
            if (core == durable->values.end() ||
                metadata == durable->values.end() ||
                !durable->revision ||
                metadata->second.size() > authorityCodecMaxBytes)
                throw std::invalid_argument(
                    "incomplete authority checkpoint"
                );
            auto decoded = decodeCoreCheckpoint(core->second);
            auto
                coreBacking = std::make_shared<Snapshot::CoreBacking>(
                );
            auto domain = std::make_shared<Snapshot::DomainBacking>();
            domain->core = coreBacking;
            if (!decoded ||
                !domain->meta.ParseFromString(metadata->second))
                throw std::invalid_argument(
                    "authority decoding failed"
                );
            coreBacking->core = std::move(*decoded);
            coreBacking->encodedCore = core->second;
            coreBacking.reset();
            domain->encodedMeta = metadata->second;
            auto snapshot = makeSnapshot(
                domain,
                std::make_shared<const Snapshot::ImageBacking>(
                    projectImages(**directory, nullptr)
                )
            );
            snapshot->revision = durable->revision;
            snapshot->directory = *directory;
            if (!validMetadata(*snapshot, config))
                throw std::invalid_argument(
                    "authority metadata or boot identity mismatch"
                );
            auto validated = working(snapshot);
            const auto first = durable->values.lower_bound(
                "room-directory/archive/"
            );
            const bool heads = first != durable->values.end() &&
                               first->first.starts_with(
                                   "room-directory/archive/"
                               );
            if (heads)
            {
                validated.reset();
                domain.reset();
                recoverArchives(durable, std::move(snapshot));
                return;
            }
            validateReplays(*durable, *snapshot);
            validated.reset();
            domain.reset();
            publishRecovered(std::move(snapshot));
        }
        catch (...)
        {
            fail();
        }
    }
    void fail() noexcept
    {
        {
            std::lock_guard lock(mutex);
            counts.initialized = true;
            counts.ready = false;
            counts.failed = true;
        }
        stopping.store(true, std::memory_order_release);
        close();
    }
    void close() noexcept
    {
        if (writing)
            return;
        {
            std::lock_guard lock(mutex);
            counts.ready = false;
            counts.initialized = true;
        }
        for (;;)
        {
            std::shared_ptr<Job> job;
            {
                std::lock_guard lock(mutex);
                auto* queue = !controlJobs.empty() ? &controlJobs
                                                   : &roomJobs;
                if (queue->empty())
                    break;
                job = std::move(queue->front());
                queue->pop_front();
            }
            deliver(job, std::unexpected(Error::Cancelled));
        }
        boost::system::error_code ignored;
        arena::runtime::cancelTimer(tickTimer, ignored);
        recoveryDrained();
        if (!store)
        {
            std::lock_guard lock(mutex);
            counts.stopped = true;
            return;
        }
        store->stop();
        pollClosed();
    }
    void pollClosed() noexcept
    {
        const bool recovered = recoveryDrained();
        if (store->stats().closed && recovered)
        {
            std::lock_guard lock(mutex);
            counts.stopped = true;
            return;
        }
        try
        {
            closeTimer.expires_after(std::chrono::milliseconds(5));
            closeTimer.async_wait(
                [self = shared_from_this()](auto error)
                {
                    if (!error)
                        self->pollClosed();
                }
            );
        }
        catch (...)
        {
            std::lock_guard lock(mutex);
            counts.failed = true;
        }
    }

    /// One serialized executor owns models, candidates and
    /// publication order.
    boost::asio::strand<boost::asio::any_io_executor> owner;
    const Config config;
    RoomMigration migration;
    /// Owner owns recovery and its prepared notification; callback
    /// retains only Recovery. Config keeps the shared Store wrapper
    /// alive throughout.
    std::shared_ptr<Recovery> recovery;
    /// Owner-local round robin prevents one bounded cutoff batch
    /// starving later rooms.
    std::optional<RoomIdentity> cutoffAfter;
    // Rebuilt after recovery: unadmitted old-generation due is not
    // durable.
    std::optional<Clock::time_point> scheduleOrigin;
    std::map<RoomIdentity, ScheduleCell> schedules;
    std::optional<std::pair<std::uint64_t, std::uint64_t>>
        lastScheduleRefresh;
    /// The source Snapshot keeps indexed players alive during
    /// selection.
    CutoffRegistryIndex cutoffIndex;
    std::uint64_t maintenanceRequested{0}, maintenanceCommitted{0},
        schedulingBlockedRevision{0};
    std::shared_ptr<const RoomDirectory> initialDirectory;
    /// External admission and accounting; never held over client
    /// callbacks.
    mutable std::mutex mutex;
    Stats counts;
    /// One fixed slot each for all commits and changed directories.
    /// Cancellation and replacement use entry identity.
    std::array<std::shared_ptr<Publication>, 2> publications;
    std::shared_ptr<AtomicJournal> store;
    std::atomic<std::shared_ptr<const Snapshot>> published;
    std::deque<std::shared_ptr<Job>> controlJobs, roomJobs;
    /// Mutex-protected encoded-payload credit through completion
    /// delivery.
    std::size_t pendingRoomBytes{0};
    /// Typed control credit, including physical writes and callback
    /// delivery. Protected by mutex just like counts.pending.
    std::size_t pendingTyped{0};
    std::uint64_t lastRoomSequence{0}, roomDueThrough{0};
    std::atomic<bool> stopping{false}, tickRequested{false};
    /// Admission-mutex-owned identity quotas and physical Job loans.
    detail::IngressQos ingressQos;
    bool writing{false}, wakeQueued{false}, lastWasTick{false};
    boost::asio::steady_timer tickTimer, closeTimer;
    /// Only the owner rearms this timer; it never races Store
    /// cancel(wake).
    boost::asio::steady_timer recoveryTailTimer;
};

LobbyAuthority::RoomRollout
LobbyAuthority::Config::currentRoomRollout() const noexcept
{
    if (!runtime)
        return roomRollout;
    const auto snapshot = runtime->snapshot();
    return {
        snapshot->roomMovementPercent().value_or(
            roomRollout.movementPercent
        ),
        snapshot->roomDashPercent().value_or(roomRollout.dashPercent
        )};
}

std::uint32_t LobbyAuthority::roomMovementBurst(
    std::uint64_t incarnation, std::uint32_t percent
) noexcept
{
    // Seven steps cover 300 ms plus the current tick.
    constexpr std::uint32_t burst = 7;
    return inRoomCohort(incarnation, percent) ? burst : 0;
}

LobbyAuthority::LobbyAuthority(
    boost::asio::any_io_executor executor, Config config
)
{
    if (config.bootId.empty() || config.bootId.size() > 128 ||
        !config.maxPending || !config.maxRoomPending ||
        !config.maxReceipts ||
        config.roomRollout.movementPercent > 100 ||
        config.roomRollout.dashPercent > 100 ||
        config.maxPending > authorityCodecMaxItems ||
        config.maxRoomPending > authorityCodecMaxItems ||
        config.maxReceipts > authorityCodecMaxItems || !config.now)
        throw std::invalid_argument(
            "invalid Lobby authority configuration"
        );
    if (!config.wallNow)
        config.wallNow = []
        {
            return std::chrono::duration_cast<std::chrono::seconds>(
                       std::chrono::system_clock::now()
                           .time_since_epoch()
            )
                .count();
        };
    m_state = std::make_shared<State>(executor, std::move(config));
    boost::asio::post(
        m_state->owner,
        [state = m_state] { state->bootstrap(); }
    );
}
LobbyAuthority::~LobbyAuthority() noexcept
{
    stop();
}
std::shared_ptr<const LobbyAuthority::Snapshot>
LobbyAuthority::snapshot() const noexcept
{
    return m_state->published.load(std::memory_order_acquire);
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::subscribePublications(std::function<void()> notify)
{
    return subscribePublications(std::move(notify), false);
}

std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::subscribeRoomPublications(std::function<void()> notify
)
{
    return subscribePublications(std::move(notify), true);
}

std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::subscribePublications(
    std::function<void()> notify, bool roomOnly
)
try
{
    if (!notify)
        return std::unexpected(Error::InvalidState);
    const auto state = m_state;
    auto entry = std::make_shared<State::Publication>(std::move(notify
    ));
    Cancellation cancel =
        [weakState = std::weak_ptr<State>(state),
         weakEntry = std::weak_ptr<State::Publication>(entry),
         roomOnly]() noexcept
    {
        if (const auto current = weakEntry.lock())
        {
            current->enabled.store(false, std::memory_order_release);
            if (const auto owner = weakState.lock())
            {
                std::lock_guard lock(owner->mutex);
                auto& slot = owner->publications[roomOnly];
                if (slot == current)
                    slot.reset();
            }
            // current keeps arbitrary callback destruction outside
            // the mutex.
        }
    };
    bool catchUp = false;
    {
        std::lock_guard lock(state->mutex);
        if (state->stopping.load() || state->counts.failed)
            return std::unexpected(Error::Unavailable);
        auto& slot = state->publications[roomOnly];
        if (slot && slot->enabled.load())
            return std::unexpected(Error::Capacity);
        slot = entry;
        catchUp = state->counts.ready && state->published.load();
    }
    if (catchUp)
        state->notifyPublication(entry);
    return std::expected<Cancellation, Error>(
        std::in_place,
        std::move(cancel)
    );
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submit(
    Mutation mutation,
    Clock::time_point deadline,
    Completion completion,
    bool atTick
)
{
    return submitMutation(
        std::move(mutation),
        deadline,
        std::move(completion),
        atTick ? MutationMode::Tick : MutationMode::Control
    );
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitHeartbeat(
    HeartbeatIntent intent,
    Clock::time_point deadline,
    HeartbeatCompletion complete,
    std::shared_ptr<const std::atomic<int>> externalCancellation
)
try
{
    if (!complete || !externalCancellation ||
        intent.gatewayInstance.size() != 32 ||
        intent.connections.size() > 512 ||
        intent.transportLease < std::chrono::milliseconds(100) ||
        intent.transportLease > std::chrono::seconds(30) ||
        !std::all_of(
            intent.gatewayInstance.begin(),
            intent.gatewayInstance.end(),
            [](char value)
            {
                return (value >= '0' && value <= '9') ||
                       (value >= 'a' && value <= 'f');
            }
        ))
        return std::unexpected(Error::InvalidState);
    std::array<std::uint64_t, 512> distinct{};
    std::copy(
        intent.connections.begin(),
        intent.connections.end(),
        distinct.begin()
    );
    auto identities = std::span(distinct).first(
        intent.connections.size()
    );
    std::sort(identities.begin(), identities.end());
    if ((!identities.empty() && !identities.front()) ||
        std::adjacent_find(identities.begin(), identities.end()) !=
            identities.end())
        return std::unexpected(Error::InvalidState);
    auto heartbeat = std::make_shared<HeartbeatData>();
    heartbeat->intent = std::move(intent);
    heartbeat->externalCancellation = std::move(externalCancellation);
    Mutation fallback =
        [heartbeat, deadline](WorkingState& work, Capture capture)
    {
        heartbeat->revoked.clear();
        if (heartbeat->externalCancellation->load(
                std::memory_order_acquire
            ) ||
            work.now >= deadline)
        {
            capture(std::unexpected(arena::protocol::ERR_TIMEOUT));
            return;
        }
        heartbeat->apply(work.meta, work.now);
        arena::protocol::Envelope reply;
        reply.set_msg_id(arena::protocol::MSG_PONG);
        capture(std::move(reply));
    };
    Completion completion =
        [heartbeat,
         complete = std::move(complete)](auto result) mutable
    {
        if (!result)
            complete(std::unexpected(result.error()));
        else
            complete(HeartbeatCommit{
                std::move(*result),
                std::move(heartbeat->revoked)});
    };
    return submitMutation(
        std::move(fallback),
        deadline,
        std::move(completion),
        MutationMode::Control,
        std::move(heartbeat)
    );
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitMutation(
    Mutation mutation,
    Clock::time_point deadline,
    Completion completion,
    MutationMode mode,
    std::shared_ptr<HeartbeatData> heartbeat
)
try
{
    if (!mutation || !completion)
        return std::unexpected(Error::InvalidState);
    auto cancelled = std::make_shared<std::atomic<bool>>(false);
    auto job = std::make_shared<State::Job>(State::Job{
        std::move(mutation),
        std::move(completion),
        deadline,
        cancelled,
        mode == MutationMode::Tick,
        mode});
    job->heartbeat = std::move(heartbeat);
    const bool atTick = job->atTick;
    Cancellation cancel = [cancelled]
    { cancelled->store(true, std::memory_order_release); };
    auto state = m_state;
    {
        std::lock_guard lock(state->mutex);
        if (!state->counts.ready || state->stopping.load())
            return std::unexpected(Error::Unavailable);
        const auto controls = state->counts.pending -
                              state->counts.roomPending;
        // Reserve progress credit for two active Coordinator
        // submissions and one Archiver publication inside the
        // existing control bound. A one-slot configuration retains
        // its policy. All admitted controls retain the same shared
        // FIFO and callback-return charge.
        const auto reserved = std::min<std::size_t>(
            3,
            state->config.maxPending - 1
        );
        const auto genericLimit = state->config.maxPending - reserved;
        if ((atTick && state->counts.roomPending >=
                           state->config.maxRoomPending) ||
            (!atTick &&
             (controls >= state->config.maxPending ||
              controls - state->pendingTyped >= genericLimit)))
        {
            ++state->counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        if (atTick)
        {
            if (state->lastRoomSequence == UINT64_MAX)
                return std::unexpected(Error::Capacity);
            job->roomSequence = state->lastRoomSequence + 1;
        }
        if (state->config.observeTimings && State::timingJob(*job))
        {
            job->timingQueuedAt = Clock::now();
            job->timingQueued = true;
        }
        (atTick ? state->roomJobs : state->controlJobs)
            .push_back(job);
        if (atTick)
            state->lastRoomSequence = job->roomSequence;
        ++state->counts.pending;
        if (atTick)
            ++state->counts.roomPending;
        try
        {
            state->scheduleLocked();
        }
        catch (...)
        {
            (atTick ? state->roomJobs : state->controlJobs)
                .pop_back();
            --state->counts.pending;
            if (atTick)
                --state->counts.roomPending;
            return std::unexpected(Error::Capacity);
        }
    }
    return cancel;
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitIngress(
    RoomIngress ingress,
    Clock::time_point deadline,
    IngressCompletion completion,
    std::shared_ptr<const std::atomic<int>> externalCancellation
)
{
    return submitIngress(
        std::move(ingress),
        deadline,
        std::move(completion),
        std::move(externalCancellation),
        nullptr
    );
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitIngress(
    RoomIngress ingress,
    Clock::time_point deadline,
    IngressCompletion completion,
    std::shared_ptr<const std::atomic<int>> externalCancellation,
    arena::internal_rpc::ResultAdmission* resultAdmission
)
try
{
    if (!completion || ingress.gatewayInstance.size() > 128 ||
        ingress.transportLease < std::chrono::milliseconds(100) ||
        ingress.transportLease > std::chrono::seconds(30) ||
        (ingress.kind != RoomIngress::Kind::Input &&
         ingress.kind != RoomIngress::Kind::Ready))
        return std::unexpected(Error::InvalidState);
    // A failed admission must release captured callbacks after the
    // admission mutex unlocks.
    std::shared_ptr<State::Job> job;
    Cancellation cancel;
    const auto state = m_state;
    {
        std::lock_guard lock(state->mutex);
        if (!state->counts.ready || state->stopping.load())
            return std::unexpected(Error::Unavailable);
        const bool full = state->counts.roomPending >=
                          state->config.maxRoomPending;
        const auto decision = state->ingressQos.admit(
            state->published.load(std::memory_order_acquire),
            ingress,
            full,
            Clock::now()
        );
        if (decision.activated &&
            state->counts.ingressQosActivated != UINT64_MAX)
            ++state->counts.ingressQosActivated;
        if (decision.rejected || full)
        {
            if (decision.rejected &&
                state->counts.ingressQosRejected != UINT64_MAX)
                ++state->counts.ingressQosRejected;
            ++state->counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        const auto rollback = [&]
        {
            if (decision.loan)
                state->ingressQos.release(*decision.loan, true);
        };
        if (state->lastRoomSequence == UINT64_MAX)
        {
            rollback();
            return std::unexpected(Error::Capacity);
        }
        if (resultAdmission && !resultAdmission->reserve())
        {
            rollback();
            ++state->counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        try
        {
            // Copy only admitted identities to avoid retaining spare
            // capacity supplied by direct callers.
            ingress.gatewayInstance = std::string(
                ingress.gatewayInstance
            );
            auto cancelled = std::make_shared<std::atomic<bool>>(false
            );
            cancel = [cancelled]
            { cancelled->store(true, std::memory_order_release); };
            job = std::make_shared<State::Job>();
            job->deadline = deadline;
            job->cancelled = std::move(cancelled);
            job->atTick = true;
            job->ingress = std::move(ingress);
            job->ingressComplete = std::move(completion);
            job->externalCancellation = std::move(externalCancellation
            );
            job->ingressQosLoan = decision.loan;
            job->roomSequence = state->lastRoomSequence + 1;
            if (state->config.observeTimings &&
                State::timingJob(*job))
            {
                job->timingQueuedAt = Clock::now();
                job->timingQueued = true;
            }
            state->roomJobs.push_back(job);
        }
        catch (...)
        {
            rollback();
            throw;
        }
        state->lastRoomSequence = job->roomSequence;
        ++state->counts.pending;
        ++state->counts.roomPending;
        try
        {
            state->scheduleLocked();
        }
        catch (...)
        {
            state->roomJobs.pop_back();
            --state->counts.pending;
            --state->counts.roomPending;
            rollback();
            return std::unexpected(Error::Capacity);
        }
    }
    return cancel;
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
LobbyAuthority::RoomBudget
LobbyAuthority::roomBudgetLimits() const noexcept
{
    return {
        m_state->config.directoryLimits.maxCommands,
        std::min(
            m_state->config.journal.maxRecordBytes,
            m_state->config.journal.maxPendingBytes
        )};
}
std::expected<LobbyAuthority::Cancellation, LobbyAuthority::Error>
LobbyAuthority::submitRooms(
    RoomBudget budget,
    RoomBuilder builder,
    Clock::time_point deadline,
    Completion completion
)
try
{
    if (!builder || !completion || !budget.commands || !budget.bytes)
        return std::unexpected(Error::InvalidState);
    auto state = m_state;
    if (budget.commands > state->config.directoryLimits.maxCommands ||
        budget.bytes > state->config.journal.maxRecordBytes ||
        budget.bytes > state->config.journal.maxPendingBytes)
        return std::unexpected(Error::Capacity);
    auto cancelled = std::make_shared<std::atomic<bool>>(false);
    auto job = std::make_shared<State::Job>();
    job->complete = std::move(completion);
    job->deadline = deadline;
    job->cancelled = cancelled;
    job->atTick = false;
    job->roomBuilder = std::move(builder);
    job->roomBudget = budget;
    Cancellation cancel = [cancelled]
    { cancelled->store(true, std::memory_order_release); };
    {
        std::lock_guard lock(state->mutex);
        if (!state->counts.ready || state->stopping.load())
            return std::unexpected(Error::Unavailable);
        const auto controls = state->counts.pending -
                              state->counts.roomPending;
        if (controls >= state->config.maxPending ||
            budget.bytes > state->config.journal.maxPendingBytes -
                               state->pendingRoomBytes)
        {
            ++state->counts.rejected;
            return std::unexpected(Error::Capacity);
        }
        state->controlJobs.push_back(job);
        ++state->counts.pending;
        ++state->pendingTyped;
        state->pendingRoomBytes += budget.bytes;
        try
        {
            state->scheduleLocked();
        }
        catch (...)
        {
            state->controlJobs.pop_back();
            --state->counts.pending;
            --state->pendingTyped;
            state->pendingRoomBytes -= budget.bytes;
            return std::unexpected(Error::Capacity);
        }
    }
    return cancel;
}
catch (const std::bad_alloc&)
{
    return std::unexpected(Error::Capacity);
}
void LobbyAuthority::requestTick() noexcept
{
    const auto state = m_state;
    if (state->stopping.load())
        return;
    state->tickRequested.store(true, std::memory_order_release);
    try
    {
        state->schedule();
    }
    catch (...)
    {
    }
}
void LobbyAuthority::stop() noexcept
{
    const auto state = m_state;
    if (!state)
        return;
    state->stopping.store(true, std::memory_order_release);
    {
        std::lock_guard lock(state->mutex);
        state->counts.ready = false;
    }
    try
    {
        state->schedule();
    }
    catch (...)
    {
        std::lock_guard lock(state->mutex);
        state->counts.failed = true;
        if (state->store)
            state->store->stop();
    }
}
std::expected<RoomMigration::ArchiveSelection, RoomDirectoryError>
LobbyAuthority::selectArchives(
    RoomMigration::ArchiveBudget budget,
    std::optional<RoomIdentity> after
) const
{
    const auto state = m_state;
    {
        std::lock_guard lock(state->mutex);
        if (!state->counts.ready || state->counts.failed ||
            state->stopping.load())
            return std::unexpected(RoomDirectoryError::NotDurable);
    }
    auto source = state->published.load(std::memory_order_acquire);
    if (!source || !source->directory)
        return std::unexpected(RoomDirectoryError::NotDurable);
    return state->migration
        .selectArchives(*source->directory, budget, after);
}
bool LobbyAuthority::ready() const noexcept
{
    std::lock_guard lock(m_state->mutex);
    return m_state->counts.ready;
}
LobbyAuthority::Stats LobbyAuthority::stats() const noexcept
{
    std::lock_guard lock(m_state->mutex);
    auto result = m_state->counts;
    if (m_state->store)
        result.journal = m_state->store->stats();
    return result;
}
} // namespace service::lobby
