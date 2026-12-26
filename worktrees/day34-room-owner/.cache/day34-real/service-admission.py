from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp')
s=p.read_text()
s=s.replace('#include "lobby/Protocol.h"','#include "lobby/Protocol.h"\n#include "lobby/RoomCoordinator.h"\n#include "room/RoomWire.h"')
anchor='/** @brief Constructs one immutable storage intent from the committed\n * managed cohort. */'
assert anchor in s
helpers=r'''/** @brief Selects a committed route without constructing a room actor. */
const RoomRouteRecord* roomRoute(const Snapshot& snapshot,
    const OnlineSnapshot& caller, const Envelope& message)
{
    if (!snapshot.directory) return nullptr;
    const RoomRouteRecord* retained=nullptr;
    for (const auto& [id,image]:snapshot.roomImages)
    {
        const auto* route=snapshot.directory->find(id);
        if (!route || route->lifecycle!=RoomRouteLifecycle::Active) continue;
        if (message.has_settlement_request())
        {
            if (image->managed && image->managed->allocation.matchId==
                message.settlement_request().match_id()) return route;
            continue;
        }
        if (caller.roomId && caller.roomId->value()==id.room) return route;
        if (message.has_room_status_request() && image->managed)
            for (const auto& member:image->managed->allocation.members)
                if (member.playerId==caller.playerId && member.sessionId==caller.sessionId &&
                    (!retained || id.incarnation>retained->identity.incarnation))
                    retained=route;
    }
    return retained;
}

/** @brief Reserves a bounded command slot, including a future cutoff slot.
 * The caller publishes the numeric operation key only after Authority WAL ACK.
 */
std::expected<std::uint64_t,wire::ErrorCode> acceptRoomCommand(
    Work& work, const RoomRouteRecord& route, const service::room::RuntimeCommand& command,
    const RoomDirectoryLimits& limits, std::string stableKey={})
{
    const auto image=work.base->roomImages.find(route.identity);
    if (image==work.base->roomImages.end() || route.lifecycle!=RoomRouteLifecycle::Active ||
        work.roomChanges.size()>=limits.maxCommands)
        return std::unexpected(wire::ERR_UNAVAILABLE);
    if (!stableKey.empty() && route.receipts.contains(stableKey))
        return route.receipts.at(stableKey).sequence;
    std::size_t staged=0,tail=0;
    for (const auto& input:route.inbox)
        if (input.operation.kind==RoomIngressKind::Tick) tail=0;
        else ++tail;
    for (const auto& change:work.roomChanges)
        if (const auto* accept=std::get_if<RoomAccept>(&change);
            accept && accept->room==route.identity)
        {
            if (!stableKey.empty() && accept->operation.id==stableKey)
                return route.nextSequence+staged;
            ++staged;
            if (accept->operation.kind==RoomIngressKind::Tick) tail=0;
            else ++tail;
        }
    if (tail>=image->second->policy.maxCommands ||
        route.inbox.size()+staged+1>=limits.maxInbox ||
        route.receipts.size()+staged+1>=limits.maxReceipts ||
        staged>=UINT64_MAX-route.nextSequence)
        return std::unexpected(wire::ERR_UNAVAILABLE);
    const auto sequence=route.nextSequence+staged;
    auto bytes=service::room::wire::encodeCommand(command);
    if (!bytes || bytes->size()>limits.maxOperationBytes)
        return std::unexpected(wire::ERR_INVALID_REQUEST);
    RoomIngressKind kind=RoomIngressKind::Input;
    if (command.kind==service::room::RuntimeCommandKind::Ready) kind=RoomIngressKind::Ready;
    else if (command.kind==service::room::RuntimeCommandKind::SettlementAck)
        kind=RoomIngressKind::Settlement;
    work.roomChanges.emplace_back(RoomAccept{route.identity,route.ownerEpoch,
        {stableKey.empty()?std::to_string(sequence):std::move(stableKey),kind,0,std::move(*bytes)}});
    return sequence;
}

'''
s=s.replace(anchor,helpers+anchor)
s=s.replace('settlementRequest(const ManagedMatchCheckpoint& match)','settlementRequest(const service::room::RuntimeManaged& match)')
s=s.replace('SettlementReason::Completed','service::room::RuntimeReason::Completed').replace('SettlementReason::ReadyTimeout','service::room::RuntimeReason::ReadyTimeout')
s=s.replace('p->set_initial_mmr(member.initialMmr);','p->set_initial_mmr(match.allocation.initialMmr[i]);')
# Durable admission values are private staging, read only after successful publication.
s=s.replace('        bool hasMmr{false};','''        bool hasMmr{false};
        enum class RoomWait { None, Join, Command } roomWait{RoomWait::None};
        RoomIdentity room;
        std::string operationId;''')
s=s.replace('    void poll();','    void poll();\n    void pollRoom(const std::shared_ptr<Job>&);')
s=s.replace('    const auto lease = config.transportLease;\n    const bool tick', '''    const auto lease = config.transportLease;
    const auto limits=config.authority.directoryLimits;
    struct AdmissionValue { Job::RoomWait kind{Job::RoomWait::None}; RoomIdentity room; std::uint64_t sequence{0}; };
    auto admitted=std::make_shared<AdmissionValue>();
    const bool tick''')
s=s.replace('        [job, lease](Work& work, Capture capture)','        [job, lease, limits, admitted](Work& work, Capture capture)')
start=s.index('                auto result = work.online->joinRoom(',s.index('case Envelope::kRoomJoinRequest:',s.index('void LobbyService::State::mutate')))
end=s.index('                if (!result)',start)
old=s[start:end]
new=r'''                const auto roomId=message.room_join_request().room_id();
                const RoomRouteRecord* current=nullptr;
                for (const auto& [id,image]:work.base->roomImages)
                {
                    (void)image;
                    if (id.room!=roomId) continue;
                    const auto* route=work.base->directory->find(id);
                    if (route && route->lifecycle==RoomRouteLifecycle::Active) current=route;
                }
                int pending=-1;
                for (int i=0;i<work.meta.pending_rooms_size();++i)
                    if (work.meta.pending_rooms(i).room_id()==roomId) { pending=i; break; }
                if (!current)
                {
                    if (pending<0)
                    {
                        if (work.meta.incarnation_high_water()==UINT64_MAX ||
                            work.base->directory->size()+static_cast<std::size_t>(work.meta.pending_rooms_size())>=limits.maxRooms)
                        { capture(std::unexpected(wire::ERR_UNAVAILABLE)); return; }
                        work.meta.set_incarnation_high_water(work.meta.incarnation_high_water()+1);
                        auto* reservation=work.meta.add_pending_rooms();
                        reservation->set_room_id(roomId);
                        reservation->set_incarnation(work.meta.incarnation_high_water());
                        reservation->set_match_id(0);
                        reservation->set_created_unix_ms(static_cast<std::uint64_t>(work.wallNow)*1000);
                        reservation->set_deadline_nanos(expiry(work.now,10s));
                    }
                    admitted->kind=Job::RoomWait::Join;
                    capture(internalReply());
                    return;
                }
                if (pending>=0 && (work.meta.pending_rooms(pending).match_id()!=0 ||
                    work.meta.pending_rooms(pending).deadline_nanos()<=nanos(work.now)))
                { capture(std::unexpected(wire::ERR_UNAVAILABLE)); return; }
                auto result=work.online->joinRoom(session,arena::domain::RoomId{roomId});
'''
s=s[:start]+new+s[end:]
# Delete manual reservation only once real registry join succeeded.
needle='''                reply.set_msg_id(wire::MSG_ROOM_JOIN_RESPONSE);'''
s=s.replace(needle,'''                if (pending>=0) work.meta.mutable_pending_rooms()->DeleteSubrange(pending,1);
'''+needle,1)
start=s.index('            const auto limit = work.rooms->positionLimit();',s.index('void LobbyService::State::mutate'))
end=s.index('\n        },\n        [self = shared_from_this(), job](auto committed)',start)
new=r'''            using CommandKind=service::room::RuntimeCommandKind;
            service::room::RuntimeCommand command;
            command.caller=service::room::RuntimeAuthorization{
                {authorized->session.playerId,logical,authorized->session.roomEpoch},
                session.epoch,session.connectionId,true};
            if (message.has_room_snapshot_request()) command.kind=CommandKind::Snapshot;
            else if (message.has_room_status_request()) command.kind=CommandKind::Status;
            else if (message.has_settlement_request())
            {
                command.kind=CommandKind::Settlement;
                command.matchId=message.settlement_request().match_id();
                if (!command.matchId) { capture(std::unexpected(wire::ERR_INVALID_REQUEST)); return; }
            }
            else if (message.has_room_ready_request())
            {
                const auto& value=message.room_ready_request();
                if (!value.actor_incarnation() || !value.membership_epoch())
                { capture(std::unexpected(wire::ERR_INVALID_REQUEST)); return; }
                command.kind=CommandKind::Ready;
                command.incarnation=value.actor_incarnation();
                command.caller->member.epoch=value.membership_epoch();
                command.ready=value.ready();
            }
            else if (message.has_room_input_request())
            {
                const auto& value=message.room_input_request();
                if (!value.actor_incarnation() || !value.membership_epoch() || !value.seq() ||
                    value.dx() < -1 || value.dx()>1 || value.dy() < -1 || value.dy()>1)
                { capture(std::unexpected(wire::ERR_INVALID_REQUEST)); return; }
                command.kind=CommandKind::Input;
                command.incarnation=value.actor_incarnation();
                command.caller->member.epoch=value.membership_epoch();
                command.sequence=value.seq();command.dx=value.dx();command.dy=value.dy();
            }
            else { capture(std::unexpected(wire::ERR_INVALID_REQUEST)); return; }
            const auto* route=roomRoute(*work.base,authorized->session,message);
            if (!route) { capture(std::unexpected(wire::ERR_BUSINESS_FAILURE)); return; }
            const auto sequence=acceptRoomCommand(work,*route,command,limits);
            if (!sequence) { capture(std::unexpected(sequence.error())); return; }
            admitted->kind=Job::RoomWait::Command;
            admitted->room=route->identity;
            admitted->sequence=*sequence;
            capture(internalReply());'''
s=s[:start]+new+s[end:]
s=s.replace('''        [self = shared_from_this(), job](auto committed)
        {
            if (job->kind == Job::Kind::Execute)
            {
                self->executeReply''','''        [self = shared_from_this(), job, admitted](auto committed)
        {
            if (committed.reply && admitted->kind!=Job::RoomWait::None)
            {
                job->roomWait=admitted->kind;
                job->room=admitted->room;
                job->operationId=std::to_string(admitted->sequence);
                self->coordinator.wake();
                self->pollRoom(job);
                return;
            }
            if (job->kind == Job::Kind::Execute)
            {
                self->executeReply''',1)
anchor='void LobbyService::State::poll()\n'
assert anchor in s
s=s.replace(anchor,r'''void LobbyService::State::pollRoom(const std::shared_ptr<Job>& job)
{
    if (job->roomWait==Job::RoomWait::None) return;
    const auto status=abandoned(job);
    if (status!=rpc::OK)
    {
        job->roomWait=Job::RoomWait::None;
        retire(job,status);
        return;
    }
    const auto snapshot=authority.snapshot();
    if (!snapshot || !snapshot->directory) return;
    if (job->roomWait==Job::RoomWait::Join)
    {
        const auto roomId=job->execute.message().room_join_request().room_id();
        bool found=false;
        for (const auto& [id,image]:snapshot->roomImages)
        {
            (void)image;
            const auto* route=snapshot->directory->find(id);
            if (id.room==roomId && route && route->lifecycle==RoomRouteLifecycle::Active)
                found=true;
        }
        if (found)
        {
            job->roomWait=Job::RoomWait::None;
            mutate(job);
        }
        return;
    }
    const auto* route=snapshot->directory->find(job->room);
    if (!route) { job->roomWait=Job::RoomWait::None; retire(job,rpc::INTERNAL); return; }
    const auto receipt=route->receipts.find(job->operationId);
    if (receipt==route->receipts.end())
    { job->roomWait=Job::RoomWait::None; retire(job,rpc::INTERNAL); return; }
    if (!receipt->second.applied) return;
    Envelope reply;
    if (!reply.ParseFromString(receipt->second.response) || !reply.has_payload())
    { job->roomWait=Job::RoomWait::None; retire(job,rpc::INTERNAL); return; }
    job->roomWait=Job::RoomWait::None;
    executeReply(job,LobbyAuthority::CommitReply{std::move(reply),snapshot});
}
'''+anchor)
# has_payload() is not generated for oneof; use its case.
s=s.replace('!reply.has_payload()','reply.payload_case()==Envelope::PAYLOAD_NOT_SET')
# Polling waiters retain no foreground child or transaction after durable acceptance.
s=s.replace('''        for (auto& job : pending)
        {
            const auto status = abandoned(job);''','''        for (auto& job : pending)
        {
            if (job->roomWait!=Job::RoomWait::None)
            {
                pollRoom(job);
                continue;
            }
            const auto status = abandoned(job);''',1)
# Write stage; coordinator wiring and settlement edits follow in next script.
p.write_text(s)
p=Path('services/lobby/include/lobby/RoomDirectory.h')
s=p.read_text().replace('maxOperationBytes{16 * 1024}','maxOperationBytes{32 * 1024}')
p.write_text(s)
print('room command admission and durable response waiters written')