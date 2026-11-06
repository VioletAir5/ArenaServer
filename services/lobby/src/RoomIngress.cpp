/** @file
 * @brief Shares authenticated Input/Ready mutation rules and bounded
 * room admission.
 */
#include "RoomIngress.h"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

#include "lobby/Protocol.h"
#include "room/RoomWire.h"

namespace service::lobby::detail
{
namespace wire = arena::protocol;
namespace meta = arena::lobby_meta;
using Snapshot = Authority::Snapshot;
using Work = Authority::WorkingState;
using Clock = Authority::Clock;

int transport(
    const meta::Metadata& values,
    std::string_view instance,
    std::uint64_t connection
)
{
    for (int i = 0; i != values.transports_size(); ++i)
        if (values.transports(i).gateway_instance() == instance &&
            values.transports(i).connection_id() == connection)
            return i;
    return -1;
}
namespace
{
std::int64_t nanos(Clock::time_point value)
{
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
               value.time_since_epoch()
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
const RoomRouteRecord* resolveRoute(
    const Snapshot& snapshot,
    const OnlineSnapshot& caller,
    const wire::Envelope* message
)
{
    if (!snapshot.directory)
        return nullptr;
    const RoomRouteRecord* retained = nullptr;
    for (const auto& [id, image] : snapshot.roomImages)
    {
        const auto* route = snapshot.directory->find(id);
        if (!route || route->lifecycle != RoomRouteLifecycle::Active)
            continue;
        if (message && message->has_settlement_request())
        {
            if (image->managed &&
                image->managed->allocation.matchId ==
                    message->settlement_request().match_id())
                return route;
            continue;
        }
        if (caller.roomId && caller.roomId->value() == id.room)
            return route;
        if (message && message->has_room_status_request() &&
            image->managed)
            for (const auto& member :
                 image->managed->allocation.members)
                if (member.playerId == caller.playerId &&
                    member.sessionId == caller.sessionId &&
                    (!retained ||
                     id.incarnation > retained->identity.incarnation))
                    retained = route;
    }
    return retained;
}
/** @brief Reserves the exact ingress slot and its future cutoff
 * credit. Same-batch accepts are counted before exposing a numeric
 * operation key. */
std::expected<std::uint64_t, wire::ErrorCode> appendRoomCommand(
    const Snapshot& base,
    std::vector<RoomDirectoryCommand>& changes,
    const RoomRouteRecord& route,
    const service::room::RuntimeCommand& command,
    const RoomDirectoryLimits& limits,
    std::string stableKey
)
{
    const auto image = base.roomImages.find(route.identity);
    if (image == base.roomImages.end() ||
        route.lifecycle != RoomRouteLifecycle::Active ||
        changes.size() >= limits.maxCommands)
        return std::unexpected(wire::ERR_UNAVAILABLE);
    if (!stableKey.empty() && route.receipts.contains(stableKey))
        return route.receipts.at(stableKey).sequence;
    std::size_t staged = 0, tail = 0;
    for (const auto& input : route.inbox)
        if (input.operation.kind == RoomIngressKind::Tick)
            tail = 0;
        else
            ++tail;
    for (const auto& change : changes)
        if (const auto* accept = std::get_if<RoomAccept>(&change);
            accept && accept->room == route.identity)
        {
            if (!stableKey.empty() &&
                accept->operation.id == stableKey)
                return route.nextSequence + staged;
            ++staged;
            if (accept->operation.kind == RoomIngressKind::Tick)
                tail = 0;
            else
                ++tail;
        }
    if (tail >= image->second->policy.maxCommands ||
        route.inbox.size() + staged + 1 >= limits.maxInbox ||
        route.receipts.size() + staged + 1 >= limits.maxReceipts ||
        staged >= UINT64_MAX - route.nextSequence)
        return std::unexpected(wire::ERR_UNAVAILABLE);
    const auto sequence = route.nextSequence + staged;
    auto bytes = service::room::wire::encodeCommand(command);
    if (!bytes || bytes->size() > limits.maxOperationBytes)
        return std::unexpected(wire::ERR_INVALID_REQUEST);
    RoomIngressKind kind = RoomIngressKind::Input;
    if (command.kind == service::room::RuntimeCommandKind::Ready)
        kind = RoomIngressKind::Ready;
    else if (command.kind == service::room::RuntimeCommandKind::SettlementAck)
        kind = RoomIngressKind::Settlement;
    changes.emplace_back(RoomAccept{
        route.identity,
        route.ownerEpoch,
        {stableKey.empty() ? std::to_string(sequence)
                           : std::move(stableKey),
         kind,
         0,
         std::move(*bytes)}});
    return sequence;
}

RoomIngressOutcome failed(wire::ErrorCode error)
{
    return {std::unexpected(error), {}, false};
}
/** @brief Shares one rule order; only caller-state resolution
 * differs. Registry pruning is performed exclusively by the full
 * authorizer. */
template <class Authorize>
RoomIngressOutcome interpret(
    const Authority::RoomIngress& ingress,
    const Snapshot& base,
    meta::Metadata& metadata,
    std::vector<RoomDirectoryCommand>& changes,
    const RoomCheckpoint& legacy,
    Clock::time_point now,
    const RoomDirectoryLimits& limits,
    Clock::time_point deadline,
    bool cancelled,
    Authorize authorize
)
{
    if (cancelled || now >= deadline)
        return failed(wire::ERR_TIMEOUT);
    const auto index = transport(
        metadata,
        ingress.gatewayInstance,
        ingress.externalConnection
    );
    if (index < 0 ||
        metadata.transports(index).player_id() != ingress.player ||
        metadata.transports(index).epoch() != ingress.sessionEpoch)
        return failed(wire::ERR_UNAUTHENTICATED);
    const auto& binding = metadata.transports(index);
    const SessionBinding session{
        arena::domain::PlayerId{binding.player_id()},
        binding.handle(),
        binding.epoch()};
    auto authorized = authorize(session);
    if (!authorized)
        return failed(routeError(authorized.error()));
    // Exactly as the full mutation: renew after session
    // authorization, before command validation and all business
    // errors. Do not use queryCaller.
    metadata.mutable_transports(index)->set_lease_deadline_nanos(
        expiry(now, ingress.transportLease)
    );
    service::room::RuntimeCommand command;
    command.caller = service::room::RuntimeAuthorization{
        {authorized->playerId,
         authorized->sessionId,
         authorized->roomEpoch},
        session.epoch,
        session.connectionId,
        true};
    if (ingress.kind == Authority::RoomIngress::Kind::Ready)
    {
        if (!ingress.actorIncarnation || !ingress.membershipEpoch)
            return failed(wire::ERR_INVALID_REQUEST);
        command.kind = service::room::RuntimeCommandKind::Ready;
        command.incarnation = ingress.actorIncarnation;
        command.caller->member.epoch = ingress.membershipEpoch;
        command.ready = ingress.ready;
    }
    else if (ingress.kind == Authority::RoomIngress::Kind::Input)
    {
        if (!ingress.actorIncarnation || !ingress.membershipEpoch ||
            !ingress.sequence || ingress.dx < -1 || ingress.dx > 1 ||
            ingress.dy < -1 || ingress.dy > 1)
            return failed(wire::ERR_INVALID_REQUEST);
        command.kind = service::room::RuntimeCommandKind::Input;
        command.incarnation = ingress.actorIncarnation;
        command.caller->member.epoch = ingress.membershipEpoch;
        command.sequence = ingress.sequence;
        command.dx = ingress.dx;
        command.dy = ingress.dy;
    }
    else
        return failed(wire::ERR_INVALID_REQUEST);
    const auto* route = resolveRoute(base, *authorized, nullptr);
    if (!route)
    {
        bool recovering = false;
        if (authorized->roomId)
        {
            const auto room = authorized->roomId->value();
            recovering = std::any_of(
                             metadata.pending_rooms().begin(),
                             metadata.pending_rooms().end(),
                             [room](const auto& pending)
                             { return pending.room_id() == room; }
                         ) ||
                         std::any_of(
                             legacy.actors.begin(),
                             legacy.actors.end(),
                             [room](const auto& actor)
                             { return actor.roomId.value() == room; }
                         );
        }
        return failed(
            recovering ? wire::ERR_UNAVAILABLE
                       : wire::ERR_BUSINESS_FAILURE
        );
    }
    const auto sequence = appendRoomCommand(
        base,
        changes,
        *route,
        command,
        limits,
        {}
    );
    if (!sequence)
        return failed(sequence.error());
    wire::Envelope reply;
    reply.set_msg_id(wire::MSG_PONG);
    reply.mutable_pong();
    return {
        std::move(reply),
        Authority::RoomIngressReceipt{route->identity, *sequence},
        false};
}
} // namespace

const RoomRouteRecord* roomRoute(
    const Snapshot& snapshot,
    const OnlineSnapshot& caller,
    const wire::Envelope& message
)
{
    return resolveRoute(snapshot, caller, &message);
}
std::expected<std::uint64_t, wire::ErrorCode> acceptRoomCommand(
    Work& work,
    const RoomRouteRecord& route,
    const service::room::RuntimeCommand& command,
    const RoomDirectoryLimits& limits,
    std::string stableKey
)
{
    return appendRoomCommand(
        *work.base,
        work.roomChanges,
        route,
        command,
        limits,
        std::move(stableKey)
    );
}
RoomIngressOutcome processRoomIngress(
    const Authority::RoomIngress& ingress,
    Work& work,
    const RoomDirectoryLimits& limits,
    Clock::time_point deadline,
    bool cancelled
)
{
    return interpret(
        ingress,
        *work.base,
        work.meta,
        work.roomChanges,
        work.legacyRooms,
        work.now,
        limits,
        deadline,
        cancelled,
        [&work](SessionBinding binding
        ) -> std::expected<OnlineSnapshot, OnlineError>
        {
            auto authorized = work.online->state(binding);
            if (!authorized)
                return std::unexpected(authorized.error());
            return authorized->session;
        }
    );
}
RoomIngressOutcome planRoomIngress(
    const Authority::RoomIngress& ingress,
    const Snapshot& source,
    meta::Metadata& metadata,
    std::vector<RoomDirectoryCommand>& changes,
    Clock::time_point now,
    std::int64_t wall,
    const RoomDirectoryLimits& limits,
    Clock::time_point deadline,
    bool cancelled
)
{
    // Authority has proved global maintenance/expiry effects absent.
    // Recheck exact caller and room members without constructing
    // mutable registry leases.
    bool needsFull = false, authorizationConfirmed = false;
    auto result = interpret(
        ingress,
        source,
        metadata,
        changes,
        source.core.rooms,
        now,
        limits,
        deadline,
        cancelled,
        [&](SessionBinding binding
        ) -> std::expected<OnlineSnapshot, OnlineError>
        {
            const auto& registry = source.core.registry;
            const auto found = std::find_if(
                registry.entries.begin(),
                registry.entries.end(),
                [&](const auto& entry) {
                    return entry.snapshot.playerId ==
                           binding.playerId;
                }
            );
            if (registry.stopped || wall < 0 ||
                found == registry.entries.end())
                return std::unexpected(OnlineError::NotCurrent);
            const auto current =
                [&](const RegistryEntryCheckpoint& entry)
            {
                return entry.expiresAt > wall &&
                       (!entry.snapshot.graceDeadline ||
                        now < *entry.snapshot.graceDeadline);
            };
            if (!current(*found))
            {
                needsFull = true;
                return std::unexpected(OnlineError::NotCurrent);
            }
            if (found->binding.playerId != binding.playerId ||
                found->binding.connectionId != binding.connectionId ||
                found->binding.epoch != binding.epoch ||
                found->snapshot.presence != Presence::Online ||
                !found->leaseValid ||
                found->snapshot.connectionId !=
                    binding.connectionId ||
                found->snapshot.epoch != binding.epoch)
                return std::unexpected(OnlineError::NotCurrent);
            if (found->snapshot.roomId)
                for (const auto& entry : registry.entries)
                    if (entry.snapshot.roomId ==
                            found->snapshot.roomId &&
                        !current(entry))
                    {
                        needsFull = true;
                        return std::unexpected(OnlineError::NotCurrent
                        );
                    }
            authorizationConfirmed = true;
            return found->snapshot;
        }
    );
    // Under Authority's global proof, errors after exact
    // authorization retain the lease setter and the same metadata WAL
    // boundary. Earlier rejection, cancellation and authorizer
    // failure still replay in full.
    result.needsFull = needsFull || !authorizationConfirmed;
    return result;
}
} // namespace service::lobby::detail
