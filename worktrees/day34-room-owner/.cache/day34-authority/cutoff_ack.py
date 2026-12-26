from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/services/lobby/src/LobbyAuthority.cpp')
s=p.read_text()
anchor='''bool validMetadata(
'''
helper='''bool pendingSettlementAck(const RoomDirectory& directory, RoomIdentity id,
    std::uint64_t matchId)
{
    const auto* route = directory.find(id);
    if (!route) return false;
    for (const auto& input : route->inbox)
    {
        if (input.operation.kind != RoomIngressKind::Settlement) continue;
        const auto command = service::room::wire::decodeCommand(input.operation.payload);
        if (command && command->kind == service::room::RuntimeCommandKind::SettlementAck &&
            !command->caller && command->matchId == matchId && command->committed)
            return true;
    }
    return false;
}
'''
assert anchor in s
s=s.replace(anchor,helper+anchor,1)
old='''                if (!managed->result ||
                    managed->result->finalTick !='''
new='''                const RoomIdentity id{record.room_id(), managed->result ?
                    managed->result->incarnation : 0};
                if (!managed->result ||
                    managed->result->finalTick !='''
# RuntimeSettlement field incarnation exists? Avoid field assumption; use image loop save RoomIdentity.
assert old in s
s=s.replace('''            const service::room::RuntimeManaged* managed = nullptr;
            for (const auto& [id, image] : saved.roomImages)''','''            const service::room::RuntimeManaged* managed = nullptr;
            RoomIdentity managedId;
            for (const auto& [id, image] : saved.roomImages)''',1)
s=s.replace('''                (void)id;
                if (image->managed &&
                    image->managed->allocation.matchId ==
                        delivery.match_id())
                    managed = &*image->managed;''','''                if (image->managed &&
                    image->managed->allocation.matchId ==
                        delivery.match_id())
                {
                    managed = &*image->managed;
                    managedId = id;
                }''',1)
old='''                     managed->phase !=
                         service::room::RuntimePhase::Finished))'''
new='''                     managed->phase != service::room::RuntimePhase::Finished &&
                     !(managed->phase == service::room::RuntimePhase::Settling &&
                       pendingSettlementAck(*directory, managedId, delivery.match_id()))))'''
assert old in s
s=s.replace(old,new,1)
old='''        std::map<std::uint64_t, const OnlineSnapshot*> current;
        for (const auto& entry : registry.entries)
            current.emplace(entry.snapshot.playerId.value(), &entry.snapshot);'''
new='''        std::map<std::uint64_t, const OnlineSnapshot*> current;
        std::map<std::uint64_t, std::vector<const OnlineSnapshot*>> rosters;
        for (const auto& entry : registry.entries)
        {
            current.emplace(entry.snapshot.playerId.value(), &entry.snapshot);
            if (entry.snapshot.roomId)
                rosters[entry.snapshot.roomId->value()].push_back(&entry.snapshot);
        }'''
assert old in s
s=s.replace(old,new,1)
old='''            for (const auto& entry : registry.entries)
                if (entry.snapshot.roomId && entry.snapshot.roomId->value() == id.room)
                {
                    cutoff.roster.push_back(authorization(entry.snapshot));
                    callers.insert(entry.snapshot.playerId.value());
                }'''
new='''            if (const auto roster = rosters.find(id.room); roster != rosters.end())
                for (const auto* member : roster->second)
                {
                    cutoff.roster.push_back(authorization(*member));
                    callers.insert(member->playerId.value());
                }'''
assert old in s
s=s.replace(old,new,1)
old='''            if (!encoded || encoded->size() > config.directoryLimits.maxOperationBytes)
                throw std::invalid_argument("room cutoff exceeds wire or operation bounds");'''
new='''            if (!encoded)
            {
                if (encoded.error() == service::room::wire::CodecError::Capacity) continue;
                throw std::invalid_argument("invalid room cutoff values");
            }
            if (encoded->size() > config.directoryLimits.maxOperationBytes) continue;'''
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
print('ACK inbox fence and indexed cutoff rosters implemented')