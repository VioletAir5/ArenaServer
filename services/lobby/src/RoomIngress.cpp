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
#include "room/ControlShape.h"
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
std::size_t
RoomIngressLookup::GatewayHash::operator()(std::string_view gateway
) const noexcept
{
    return std::hash<std::string_view>{}(gateway);
}
RoomIngressLookup::RoomIngressLookup(
    const RegistryCheckpoint& registry,
    const meta::Metadata& metadata,
    std::span<const Authority::RoomIngress* const> requests
)
{
    if (requests.empty())
        return;
    const auto missing = std::numeric_limits<std::size_t>::max();
    m_transports.reserve(requests.size());
    m_players.reserve(requests.size());
    m_roomPeers.reserve(requests.size());
    for (const auto* request : requests)
    {
        if (!request)
            throw std::invalid_argument(
                "missing closed ingress request"
            );
        m_transports[request->gatewayInstance].try_emplace(
            request->externalConnection,
            -1
        );
        m_players.try_emplace(request->player, missing);
    }
    for (int index = 0; index != metadata.transports_size(); ++index)
    {
        const auto& value = metadata.transports(index);
        const auto gateway = m_transports.find(value.gateway_instance(
        ));
        if (gateway == m_transports.end())
            continue;
        const auto connection = gateway->second.find(
            value.connection_id()
        );
        if (connection != gateway->second.end() &&
            connection->second < 0)
            connection->second = index;
    }
    for (std::size_t index = 0; index != registry.entries.size();
         ++index)
    {
        const auto& value = registry.entries[index].snapshot;
        const auto player = m_players.find(value.playerId.value());
        if (player == m_players.end() || player->second != missing)
            continue;
        player->second = index;
        if (value.roomId)
            m_roomPeers.try_emplace(value.roomId->value());
    }
    for (std::size_t index = 0; index != registry.entries.size();
         ++index)
    {
        const auto& value = registry.entries[index].snapshot;
        if (!value.roomId)
            continue;
        if (const auto room = m_roomPeers.find(value.roomId->value());
            room != m_roomPeers.end())
            room->second.push_back(index);
    }
}
int RoomIngressLookup::findTransport(
    const meta::Metadata& metadata,
    std::string_view instance,
    std::uint64_t connection
) const
{
    const auto gateway = m_transports.find(instance);
    if (gateway != m_transports.end())
        if (const auto found = gateway->second.find(connection);
            found != gateway->second.end())
            return found->second;
    return transport(metadata, instance, connection);
}
const RegistryEntryCheckpoint* RoomIngressLookup::findPlayer(
    const RegistryCheckpoint& registry, std::uint64_t player
) const
{
    if (const auto found = m_players.find(player);
        found != m_players.end())
    {
        if (found->second == std::numeric_limits<std::size_t>::max())
            return nullptr;
        return &registry.entries.at(found->second);
    }
    const auto found = std::find_if(
        registry.entries.begin(),
        registry.entries.end(),
        [player](const auto& entry)
        { return entry.snapshot.playerId.value() == player; }
    );
    return found == registry.entries.end() ? nullptr : &*found;
}
const std::vector<std::size_t>*
RoomIngressLookup::roomPeers(std::uint64_t room) const
{
    const auto found = m_roomPeers.find(room);
    return found == m_roomPeers.end() ? nullptr : &found->second;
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
    const bool settlement = message &&
                            message->has_settlement_request();
    if (!settlement && caller.roomId)
    {
        const auto room = caller.roomId->value();
        for (auto entry =
                 snapshot.roomImages.lower_bound(RoomIdentity{room, 0}
                 );
             entry != snapshot.roomImages.end() &&
             entry->first.room == room;
             ++entry)
        {
            const auto* route = snapshot.directory->find(entry->first
            );
            if (route &&
                route->lifecycle == RoomRouteLifecycle::Active)
                return route;
        }
    }
    if (!message ||
        (!settlement && !message->has_room_status_request()))
        return nullptr;

    const RoomRouteRecord* retained = nullptr;
    for (const auto& [id, image] : snapshot.roomImages)
    {
        const auto* route = snapshot.directory->find(id);
        if (!route || route->lifecycle != RoomRouteLifecycle::Active)
            continue;
        if (settlement)
        {
            if (image->managed &&
                image->managed->allocation.matchId ==
                    message->settlement_request().match_id())
                return route;
            continue;
        }
        if (image->managed)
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
    Authorize authorize,
    const RoomIngressLookup* lookup
)
{
    if (cancelled || now >= deadline)
        return failed(wire::ERR_TIMEOUT);
    const auto index = lookup ? lookup->findTransport(
                                    metadata,
                                    ingress.gatewayInstance,
                                    ingress.externalConnection
                                )
                              : transport(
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
            room::classifyControl(
                ingress.sequence,
                ingress.dx,
                ingress.dy
            ) != room::ControlShape::Valid)
            return failed(wire::ERR_INVALID_REQUEST);
        command.kind = service::room::RuntimeCommandKind::Input;
        command.incarnation = ingress.actorIncarnation;
        command.caller->member.epoch = ingress.membershipEpoch;
        command.sequence = ingress.sequence;
        command.dx = ingress.dx;
        command.dy = ingress.dy;
        command.dash = ingress.dash;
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
        },
        nullptr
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
    bool cancelled,
    const RoomIngressLookup* lookup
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
            const RegistryEntryCheckpoint* found = nullptr;
            if (lookup)
                found = lookup->findPlayer(
                    registry,
                    binding.playerId.value()
                );
            else
            {
                const auto entry = std::find_if(
                    registry.entries.begin(),
                    registry.entries.end(),
                    [&](const auto& value) {
                        return value.snapshot.playerId ==
                               binding.playerId;
                    }
                );
                if (entry != registry.entries.end())
                    found = &*entry;
            }
            if (registry.stopped || wall < 0 || !found)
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
            {
                const auto stalePeer = [&](const auto& entry)
                {
                    return entry.snapshot.roomId ==
                               found->snapshot.roomId &&
                           !current(entry);
                };
                const auto* peers = lookup ? lookup->roomPeers(
                                                 found->snapshot
                                                     .roomId->value()
                                             )
                                           : nullptr;
                const bool stale = peers
                                       ? std::any_of(
                                             peers->begin(),
                                             peers->end(),
                                             [&](std::size_t index) {
                                                 return stalePeer(
                                                     registry.entries
                                                         .at(index)
                                                 );
                                             }
                                         )
                                       : std::any_of(
                                             registry.entries.begin(),
                                             registry.entries.end(),
                                             stalePeer
                                         );
                if (stale)
                {
                    needsFull = true;
                    return std::unexpected(OnlineError::NotCurrent);
                }
            }
            authorizationConfirmed = true;
            return found->snapshot;
        },
        lookup
    );
    // Under Authority's global proof, errors after exact
    // authorization retain the lease setter and the same metadata WAL
    // boundary. Earlier rejection, cancellation and authorizer
    // failure still replay in full.
    result.needsFull = needsFull || !authorizationConfirmed;
    return result;
}
} // namespace service::lobby::detail
