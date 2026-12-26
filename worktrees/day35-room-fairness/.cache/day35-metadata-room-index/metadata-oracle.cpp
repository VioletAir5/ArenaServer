#include <cstdio>
#include <ctime>
#include <random>
#include <stdexcept>

#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/lobby/src/LobbyAuthority.cpp"
#include "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/tests/lobby/LobbyAuthorityTest.cpp"
namespace service::lobby
{
namespace
{
// Owned probe values use the exact production member types; no public
// seam.
struct MetadataOracleView
{
    CoreCheckpoint core;
    arena::lobby_meta::Metadata meta;
    std::shared_ptr<const RoomDirectory> directory;
    decltype(std::declval<LobbyAuthority::Snapshot>().roomImages
    ) roomImages;
};
bool validMetadataOld(
    const MetadataOracleView& saved,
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
    std::map<std::uint64_t, const RegistryEntryCheckpoint*> entries;
    for (const auto& entry : saved.core.registry.entries)
        entries.emplace(entry.snapshot.playerId.value(), &entry);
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
        const auto allocation = std::find_if(
            saved.core.registry.rooms.begin(),
            saved.core.registry.rooms.end(),
            [&](const auto& room)
            { return room.roomId == match.allocation.roomId; }
        );
        if (match.phase == RoomPhase::Finished)
        {
            if (allocation != saved.core.registry.rooms.end())
                return false;
        }
        else if (
            allocation == saved.core.registry.rooms.end() ||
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
            (view != saved.roomImages.end()))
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
        const auto allocation = std::find_if(
            saved.core.registry.rooms.begin(),
            saved.core.registry.rooms.end(),
            [&](const auto& room)
            { return room.roomId.value() == id.room; }
        );
        if (managed.phase == service::room::RuntimePhase::Finished)
        {
            if (allocation != saved.core.registry.rooms.end())
                return false;
        }
        else
        {
            if (allocation == saved.core.registry.rooms.end() ||
                !allocation->managed ||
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
            pending.incarnation() > meta.incarnation_high_water() ||
            !pendingRooms.insert(pending.room_id()).second ||
            (roomIds.contains(pending.room_id()) && !stagedManual) ||
            (!stagedManual &&
             !incarnations.insert(pending.incarnation()).second))
            return false;
        pendingWithoutImage += !stagedManual;
        if (pending.match_id())
        {
            if (pending.match_id() >= idCeiling ||
                pending.room_id() !=
                    (idCeiling | pending.match_id()) ||
                !matchIds.insert(pending.match_id()).second)
                return false;
            const auto allocation = std::find_if(
                saved.core.registry.rooms.begin(),
                saved.core.registry.rooms.end(),
                [&](const auto& room)
                { return room.roomId.value() == pending.room_id(); }
            );
            if (allocation == saved.core.registry.rooms.end() ||
                !allocation->managed ||
                allocation->managed->matchId != pending.match_id())
                return false;
            const auto pins = std::count_if(
                saved.core.queue.entries.begin(),
                saved.core.queue.entries.end(),
                [&](const auto& ticket)
                {
                    return ticket.matchId == pending.match_id() &&
                           ticket.active && !ticket.reclaimFrom &&
                           !ticket.roomId;
                }
            );
            if (pins != 2)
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
        if (!known(delivery) || !delivery.match_id() ||
            !settlements.insert(delivery.match_id()).second ||
            delivery.stable_idempotency_key().empty() ||
            delivery.stable_idempotency_key().size() > 256 ||
            delivery.max_attempts() == 0 ||
            delivery.max_attempts() > 64 ||
            delivery.attempts() > delivery.max_attempts() ||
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
                if (!managed->result ||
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
bool validMetadataNew(
    const MetadataOracleView& saved,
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
    std::map<std::uint64_t, const RegistryEntryCheckpoint*> entries;
    for (const auto& entry : saved.core.registry.entries)
        entries.emplace(entry.snapshot.playerId.value(), &entry);
    std::map<std::uint64_t, const RegistryRoomCheckpoint*>
        allocations;
    for (const auto& room : saved.core.registry.rooms)
        // Keep the first match even for malformed duplicate room IDs.
        allocations.try_emplace(room.roomId.value(), &room);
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
            (view != saved.roomImages.end()))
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
            pending.incarnation() > meta.incarnation_high_water() ||
            !pendingRooms.insert(pending.room_id()).second ||
            (roomIds.contains(pending.room_id()) && !stagedManual) ||
            (!stagedManual &&
             !incarnations.insert(pending.incarnation()).second))
            return false;
        pendingWithoutImage += !stagedManual;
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
            const auto pins = std::count_if(
                saved.core.queue.entries.begin(),
                saved.core.queue.entries.end(),
                [&](const auto& ticket)
                {
                    return ticket.matchId == pending.match_id() &&
                           ticket.active && !ticket.reclaimFrom &&
                           !ticket.roomId;
                }
            );
            if (pins != 2)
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
        if (!known(delivery) || !delivery.match_id() ||
            !settlements.insert(delivery.match_id()).second ||
            delivery.stable_idempotency_key().empty() ||
            delivery.stable_idempotency_key().size() > 256 ||
            delivery.max_attempts() == 0 ||
            delivery.max_attempts() > 64 ||
            delivery.attempts() > delivery.max_attempts() ||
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
                if (!managed->result ||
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
} // namespace
} // namespace service::lobby

namespace
{
class OracleFixture final : public MetadataRoomIndexTest
{
    void TestBody() override
    {
    }

public:
    void start()
    {
        SetUp();
        seedThousand();
    }
    void finish()
    {
        TearDown();
    }
    const Authority::Config& settings() const
    {
        return config;
    }
    std::shared_ptr<const Authority::Snapshot> snapshot() const
    {
        return authority->snapshot();
    }
    std::shared_ptr<const RoomDirectory> emptyDirectory()
    {
        auto policy = config.journal;
        policy.directory = directory / "oracle-empty";
        AtomicJournal journal(context.get_executor(), policy);
        RoomMigration migration(
            config.directoryLimits,
            config.bootId
        );
        auto result = migration.load(journal);
        if (!result)
            throw std::runtime_error("empty directory fixture failed"
            );
        journal.stop();
        if (!until([&] { return journal.stats().closed; }))
            throw std::runtime_error("empty journal close failed");
        return *result;
    }
};
std::uint64_t cpuNanos()
{
    timespec t{};
    if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t))
        throw std::runtime_error("CPU clock failed");
    return std::uint64_t(t.tv_sec) * 1000000000ULL + t.tv_nsec;
}
} // namespace
int main(int argc, char** argv)
{
    ::testing::InitGoogleTest(&argc, argv);
    OracleFixture fixture;
    try
    {
        fixture.start();
        auto snapshot = fixture.snapshot();
        const auto policy = fixture.settings();
        using View = service::lobby::MetadataOracleView;
        const View base{
            snapshot->core,
            snapshot->meta,
            snapshot->directory,
            snapshot->roomImages};
        std::size_t checks = 0;
        auto check =
            [&](const char* name, const View& v, bool expected)
        {
            const auto old = service::lobby::validMetadataOld(
                v,
                policy
            );
            const auto next = service::lobby::validMetadataNew(
                v,
                policy
            );
            std::printf(
                "ORACLE name=%s old=%d new=%d expected=%d\n",
                name,
                int(old),
                int(next),
                int(expected)
            );
            if (old != next || old != expected)
                throw std::runtime_error(name);
            ++checks;
        };
        check("1000-real-canonical", base, true);
        if (service::lobby::validMetadata(*snapshot, policy) !=
            service::lobby::validMetadataNew(base, policy))
            throw std::runtime_error("actual/view agreement");
        auto v = base;
        std::reverse(
            v.core.registry.rooms.begin(),
            v.core.registry.rooms.end()
        );
        check("reverse", v, true);
        v = base;
        std::mt19937 random(0x35);
        std::shuffle(
            v.core.registry.rooms.begin(),
            v.core.registry.rooms.end(),
            random
        );
        check("shuffle", v, true);
        v = base;
        v.core.registry.rooms.pop_back();
        check("last-absent", v, false);
        v = base;
        ++v.core.registry.rooms.back().managed->members[1].initialMmr;
        check("last-mmr", v, false);
        v = base;
        auto& member = v.core.registry.rooms.back()
                           .managed->members[1];
        member.sessionId = arena::domain::SessionId{
            member.sessionId.value() + 1};
        check("last-session", v, false);
        v = base;
        ++v.core.registry.rooms.back().managed->members[1].roomEpoch;
        check("last-membership", v, false);
        v = base;
        v.core.registry.rooms.back().managed.reset();
        check("last-nonmanaged", v, false);
        v = base;
        v.core.registry.rooms.push_back(v.core.registry.rooms.back());
        check("duplicate-identical", v, true);
        v = base;
        auto duplicate = v.core.registry.rooms.back();
        ++duplicate.managed->members[1].initialMmr;
        v.core.registry.rooms.push_back(duplicate);
        check("duplicate-good-first", v, true);
        v = base;
        v.core.registry.rooms.insert(
            v.core.registry.rooms.end() - 1,
            duplicate
        );
        check("duplicate-bad-first", v, false);
        v = base;
        duplicate = v.core.registry.rooms.back();
        duplicate.managed.reset();
        v.core.registry.rooms.push_back(duplicate);
        check("duplicate-nonmanaged-last", v, true);
        v = base;
        v.core.registry.rooms.insert(
            v.core.registry.rooms.end() - 1,
            duplicate
        );
        check("duplicate-nonmanaged-first", v, false);
        v = base;
        duplicate = v.core.registry.rooms.back();
        duplicate.managed->matchId = 999999;
        v.core.registry.rooms.push_back(duplicate);
        check("unscanned-duplicate-must-fail", v, false);
        v = base;
        auto image = std::make_shared<service::room::RuntimeImage>(
            *v.roomImages.rbegin()->second
        );
        image->managed->phase = service::room::RuntimePhase::Finished;
        v.roomImages.rbegin()->second = image;
        check("finished-still-allocated", v, false);
        v.core.registry.rooms.pop_back();
        check("finished-no-allocation-predicate-only", v, true);
        v = base;
        v.meta.mutable_transports(v.meta.transports_size() - 1)
            ->set_epoch(
                v.meta.transports(v.meta.transports_size() - 1)
                    .epoch() -
                1
            );
        check("last-transport-epoch", v, false);
        v = base;
        v.meta.mutable_transports(v.meta.transports_size() - 1)
            ->set_handle(v.meta.transport_high_water() + 1);
        check("last-transport-handle", v, false);
        v = base;
        v.meta.mutable_transports(v.meta.transports_size() - 1)
            ->set_player_id(999999);
        check("last-transport-player", v, false);
        v = base;
        v.meta.mutable_transports()->RemoveLast();
        check("online-without-transport", v, false);
        v = base;
        v.meta.mutable_transports(v.meta.transports_size() - 1)
            ->set_connection_id(v.meta.transports(0).connection_id());
        check("duplicate-external", v, false);
        // The remaining cases exercise predicate paths, not full
        // recovery validity.
        View sparse = base;
        sparse.directory = fixture.emptyDirectory();
        sparse.roomImages.clear();
        sparse.core.registry.entries.clear();
        sparse.meta.clear_transports();
        sparse.core.registry.rooms.erase(
            sparse.core.registry.rooms.begin() + 1,
            sparse.core.registry.rooms.end()
        );
        auto allocation = *sparse.core.registry.rooms.front().managed;
        sparse.core.distributedRooms = false;
        ManagedMatchCheckpoint match{allocation};
        match.phase = RoomPhase::Playing;
        sparse.core.rooms.matches.push_back(match);
        check("legacy-match", sparse, true);
        v = sparse;
        v.core.registry.rooms.clear();
        check("legacy-absent", v, false);
        v = sparse;
        v.core.registry.rooms.push_back(v.core.registry.rooms.front()
        );
        check("legacy-duplicate-first", v, true);
        v = sparse;
        v.core.registry.rooms.front()
            .managed->members[1]
            .initialMmr++;
        check("legacy-cohort", v, false);
        v = sparse;
        v.core.rooms.matches.front().phase = RoomPhase::Finished;
        check("legacy-finished-present", v, false);
        v.core.registry.rooms.clear();
        check("legacy-finished-absent", v, true);
        sparse.core.distributedRooms = true;
        sparse.core.rooms.matches.clear();
        auto* pending = sparse.meta.add_pending_rooms();
        pending->set_room_id(allocation.roomId.value());
        pending->set_incarnation(1);
        pending->set_match_id(allocation.matchId);
        pending->set_created_unix_ms(1);
        pending->set_deadline_nanos(1);
        for (auto& ticket : sparse.core.queue.entries)
        {
            ticket.matchId = allocation.matchId;
            ticket.active = true;
            ticket.reclaimFrom.reset();
            ticket.roomId.reset();
        }
        check("pending-match-pins", sparse, true);
        v = sparse;
        v.core.registry.rooms.clear();
        check("pending-absent", v, false);
        v = sparse;
        v.core.registry.rooms.push_back(v.core.registry.rooms.front()
        );
        check("pending-duplicate-first", v, true);
        v = sparse;
        v.core.registry.rooms.front().managed.reset();
        check("pending-nonmanaged", v, false);
        v = sparse;
        v.core.queue.entries.pop_back();
        check("pending-one-pin", v, false);
        // Same compiled TU/flags/data; setup, I/O and oracle cases
        // stay outside spans.
        using Fn =
            bool (*)(const View&, const Authority::Config&, const RoomDirectory*);
        Fn volatile oldFn = &service::lobby::validMetadataOld,
                    newFn = &service::lobby::validMetadataNew;
        std::uint64_t sink = 0;
        constexpr unsigned rounds = 5, iterations = 32;
        for (unsigned round = 0; round < rounds; ++round)
            for (unsigned order = 0; order < 2; ++order)
            {
                const bool old = ((round + order) % 2) == 0;
                const auto fn = old ? oldFn : newFn;
                const auto begin = cpuNanos();
                for (unsigned i = 0; i < iterations; ++i)
                    sink += fn(base, policy, nullptr);
                const auto duration = cpuNanos() - begin;
                std::printf(
                    "CPU_ROW round=%u implementation=%s rooms=1000 "
                    "calls=%u thread_cpu_ns=%llu\n",
                    round,
                    old ? "old" : "index",
                    iterations,
                    (unsigned long long)duration
                );
            }
        fixture.finish();
        snapshot.reset();
        std::printf(
            "ORACLE_FOOTER checks=%zu mismatches=0 cpu_sink=%llu "
            "cpu_calls=%u physical_closed=1 system_slo=0\n",
            checks,
            (unsigned long long)sink,
            rounds * 2 * iterations
        );
        return 0;
    }
    catch (const std::exception& e)
    {
        std::fprintf(stderr, "ORACLE_ERROR %s\n", e.what());
        fixture.finish();
        return 2;
    }
}
