from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
s=s.replace('#include "room/RoomWire.h"','#include "room/RoomWire.h"\n#include "room/RoomQuery.h"',1)
anchor='''/** @brief Reserves a bounded command slot, including a future cutoff'''
insert='''/** @brief Resolves a live physical caller without pruning the committed view. */
const RegistryEntryCheckpoint* queryCaller(
    const Snapshot& snapshot, const arena::lobby::ExecuteRequest& request,
    Clock::time_point now, std::int64_t wall)
{
    if (snapshot.core.registry.stopped || wall < 0)
        return nullptr;
    const auto index = transport(snapshot.meta, request.gateway_instance(), request.connection_id());
    if (index < 0)
        return nullptr;
    const auto& binding = snapshot.meta.transports(index);
    const auto* entry = player(snapshot, request.player_id());
    if (!entry || binding.player_id() != request.player_id() ||
        binding.epoch() != request.session_epoch() ||
        binding.lease_deadline_nanos() <= nanos(now) ||
        binding.token_expires_at_unix() <= wall || entry->expiresAt <= wall ||
        !entry->leaseValid || entry->snapshot.presence != Presence::Online ||
        entry->binding.playerId.value() != binding.player_id() ||
        entry->binding.connectionId != binding.handle() ||
        entry->binding.epoch != binding.epoch() ||
        entry->snapshot.connectionId != binding.handle() ||
        entry->snapshot.epoch != binding.epoch())
        return nullptr;
    return entry;
}
service::room::RuntimeAuthorization queryAuthorization(
    const Snapshot& snapshot, const RegistryEntryCheckpoint& entry,
    Clock::time_point now)
{
    bool online = entry.snapshot.presence == Presence::Online && entry.leaseValid;
    if (online)
    {
        const auto binding = std::find_if(snapshot.meta.transports().begin(),
            snapshot.meta.transports().end(), [&](const auto& value)
            { return value.handle() == entry.binding.connectionId &&
                     value.player_id() == entry.snapshot.playerId.value() &&
                     value.epoch() == entry.snapshot.epoch; });
        online = binding != snapshot.meta.transports().end() &&
                 binding->lease_deadline_nanos() > nanos(now);
    }
    return {{entry.snapshot.playerId, entry.snapshot.sessionId, entry.snapshot.roomEpoch},
        entry.snapshot.epoch, online ? entry.snapshot.connectionId : 0, online};
}
service::room::RuntimeCutoff queryContext(
    const Snapshot& snapshot, const RegistryEntryCheckpoint& caller,
    RoomIdentity room, Clock::time_point now, std::int64_t wall)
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
        result.roster.push_back(queryAuthorization(snapshot, entry, now));
    }
    result.currentAuthorizations.push_back(queryAuthorization(snapshot, caller, now));
    return result;
}
/** @brief Waits for a real cutoff after membership or presence changes. */
bool queryImageCurrent(const service::room::RuntimeImage& image,
    const service::room::RuntimeCutoff& context)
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
        for (std::size_t i = 0; i < image.managed->allocation.members.size(); ++i)
        {
            const auto& member = image.managed->allocation.members[i];
            const auto current = std::find_if(context.roster.begin(), context.roster.end(),
                [&](const auto& value) { return value.member == member; });
            const bool online = current != context.roster.end() && current->online;
            if (image.managed->online[i] != online)
                return false;
        }
    return true;
}

'''
assert anchor in s;s=s.replace(anchor,insert+anchor,1)
s=s.replace('''            Match,
            Command
''','''            Match,
            Command,
            Query
''',1)
anchor='''                        else
                            self->mutate(job);
'''
repl='''                        else if (job->kind == Job::Kind::Execute &&
                            (job->execute.message().has_room_snapshot_request() ||
                             job->execute.message().has_room_status_request() ||
                             job->execute.message().has_settlement_request()))
                            self->readRoom(job);
                        else
                            self->mutate(job);
'''
assert anchor in s;s=s.replace(anchor,repl,1)
anchor='''    void pollRoom(const std::shared_ptr<Job>&);'''
assert anchor in s;s=s.replace(anchor,anchor+'\n    void readRoom(const std::shared_ptr<Job>&);',1)
anchor='''void LobbyService::State::pollRoom(const std::shared_ptr<Job>& job)
'''
insert='''/** @brief Reads one coherent published image; gateway heartbeats own lease renewal. */
void LobbyService::State::readRoom(const std::shared_ptr<Job>& job)
{
    const auto status = abandoned(job);
    if (status != rpc::OK)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, status);
        return;
    }
    if (!authority.stats().ready)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::UNAVAILABLE);
        return;
    }
    const auto snapshot = authority.snapshot();
    if (!snapshot || !snapshot->directory)
    {
        job->roomWait = Job::RoomWait::None;
        retire(job, rpc::UNAVAILABLE);
        return;
    }
    const auto now = config.authority.now();
    const auto wall = config.authority.wallNow();
    const auto* caller = queryCaller(*snapshot, job->execute, now, wall);
    if (!caller)
    {
        // Failed authorization never projects another generation's session.
        arena::lobby::ExecuteReply reply;
        *reply.mutable_message() = failure(job->execute.message().request_id(), wire::ERR_UNAUTHENTICATED);
        reply.set_committed_revision(snapshot->revision);
        job->roomWait = Job::RoomWait::None;
        done(job, std::move(reply));
        return;
    }
    const auto& message = job->execute.message();
    const auto finish = [&](std::expected<Envelope, wire::ErrorCode> reply)
    {
        job->roomWait = Job::RoomWait::None;
        executeReply(job, {std::move(reply), snapshot});
    };
    using Kind = service::room::RuntimeCommandKind;
    service::room::RuntimeCommand command;
    command.kind = message.has_room_snapshot_request() ? Kind::Snapshot :
                   message.has_room_status_request() ? Kind::Status : Kind::Settlement;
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
    const auto* route = roomRoute(*snapshot, caller->snapshot, message);
    if (!route)
    {
        const bool recovering = caller->snapshot.roomId &&
            (std::any_of(snapshot->meta.pending_rooms().begin(), snapshot->meta.pending_rooms().end(),
                [&](const auto& value) { return value.room_id() == caller->snapshot.roomId->value(); }) ||
             std::any_of(snapshot->core.rooms.actors.begin(), snapshot->core.rooms.actors.end(),
                [&](const auto& value) { return value.roomId == caller->snapshot.roomId; }));
        finish(std::unexpected(recovering ? wire::ERR_UNAVAILABLE : wire::ERR_BUSINESS_FAILURE));
        return;
    }
    const auto image = snapshot->roomImages.find(route->identity);
    if (image == snapshot->roomImages.end())
    {
        finish(std::unexpected(wire::ERR_UNAVAILABLE));
        return;
    }
    auto context = queryContext(*snapshot, *caller, route->identity, now, wall);
    if (!queryImageCurrent(*image->second, context))
    {
        job->roomWait = Job::RoomWait::Query;
        coordinator.wake();
        return;
    }
    service::room::RuntimeCommandResult result;
    const auto permitted = service::room::authorizeRoomQuery(*image->second, command, context);
    if (!permitted)
        result.error = permitted.error();
    finish(encodeRoomReply(command, result, *image->second));
}
'''
assert anchor in s;s=s.replace(anchor,insert+anchor,1)
anchor='''    if (job->roomWait == Job::RoomWait::None)
        return;
    const auto status = abandoned(job);'''
repl='''    if (job->roomWait == Job::RoomWait::None)
        return;
    if (job->roomWait == Job::RoomWait::Query)
    {
        readRoom(job);
        return;
    }
    const auto status = abandoned(job);'''
assert anchor in s;s=s.replace(anchor,repl,1)
p.write_text(s)
print('committed Room read path written; builds/tests pending')