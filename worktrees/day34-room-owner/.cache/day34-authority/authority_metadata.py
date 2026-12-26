from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/LobbyAuthority.cpp';s=p.read_text()
s=s.replace('''    const LobbyAuthority::Config& config
)
{
    const auto& meta''','''    const LobbyAuthority::Config& config,
    const RoomDirectory* prepared = nullptr
)
{
    const auto& meta''',1)
s=s.replace('''meta.receipts_size() + meta.settlements_size() >''','''meta.receipts_size() + meta.settlements_size() + meta.pending_rooms_size() >''',1)
needle='''    std::set<std::uint64_t> handles, players;'''
insert=r'''    if (saved.core.distributedRooms && (!saved.core.rooms.actors.empty() ||
        !saved.core.rooms.matches.empty() || !saved.core.rooms.roomCounters.empty()))
        return false;
    std::set<std::uint64_t> roomIds, incarnations, matchIds;
    for (const auto& actor : saved.core.rooms.actors)
        if (!roomIds.insert(actor.roomId.value()).second || !actor.incarnation ||
            actor.incarnation > meta.incarnation_high_water() || !incarnations.insert(actor.incarnation).second)
            return false;
    for (const auto& match : saved.core.rooms.matches)
        if (!matchIds.insert(match.allocation.matchId).second)
            return false;
    const auto* directory = prepared ? prepared : saved.directory.get();
    if (!directory)
        return false;
    for (const auto id : directory->ids())
    {
        if (roomIds.contains(id.room) || !id.incarnation || id.incarnation > meta.incarnation_high_water() ||
            !incarnations.insert(id.incarnation).second)
            return false;
        const auto* route = directory->find(id);
        if (!route)
            return false;
        const auto view = saved.roomImages.find(id);
        if ((route->lifecycle != RoomRouteLifecycle::Retired) != (view != saved.roomImages.end()))
            return false;
    }
    for (const auto& [id, image] : saved.roomImages)
    {
        if (!image || image->actor.roomId.value() != id.room || image->actor.incarnation != id.incarnation ||
            !roomIds.insert(id.room).second)
            return false;
        if (!image->managed)
            continue;
        const auto& managed = *image->managed;
        if (!matchIds.insert(managed.allocation.matchId).second)
            return false;
        const auto allocation = std::find_if(saved.core.registry.rooms.begin(), saved.core.registry.rooms.end(),
            [&](const auto& room) { return room.roomId.value() == id.room; });
        if (managed.phase == service::room::RuntimePhase::Finished)
        {
            if (allocation != saved.core.registry.rooms.end())
                return false;
        }
        else
        {
            if (allocation == saved.core.registry.rooms.end() || !allocation->managed ||
                allocation->managed->matchId != managed.allocation.matchId)
                return false;
            for (std::size_t i = 0; i != 2; ++i)
            {
                const auto& member = allocation->managed->members[i];
                if (service::room::Member{member.playerId, member.sessionId, member.roomEpoch} !=
                    managed.allocation.members[i] || member.initialMmr != managed.allocation.initialMmr[i])
                    return false;
            }
        }
    }
    std::set<std::uint64_t> pendingRooms;
    for (const auto& pending : meta.pending_rooms())
    {
        if (!known(pending) || !pending.room_id() || !pending.incarnation() ||
            !pending.created_unix_ms() || pending.deadline_nanos() <= 0 ||
            pending.incarnation() > meta.incarnation_high_water() ||
            !pendingRooms.insert(pending.room_id()).second || roomIds.contains(pending.room_id()) ||
            !incarnations.insert(pending.incarnation()).second)
            return false;
        if (pending.match_id())
        {
            if (pending.match_id() >= idCeiling || pending.room_id() != (idCeiling | pending.match_id()) ||
                !matchIds.insert(pending.match_id()).second)
                return false;
            const auto allocation = std::find_if(saved.core.registry.rooms.begin(), saved.core.registry.rooms.end(),
                [&](const auto& room) { return room.roomId.value() == pending.room_id(); });
            if (allocation == saved.core.registry.rooms.end() || !allocation->managed ||
                allocation->managed->matchId != pending.match_id())
                return false;
            const auto pins = std::count_if(saved.core.queue.entries.begin(), saved.core.queue.entries.end(),
                [&](const auto& ticket) { return ticket.matchId == pending.match_id() && ticket.active &&
                    !ticket.reclaimFrom && !ticket.roomId; });
            if (pins != 2)
                return false;
        }
        else if (pending.room_id() >= idCeiling)
            return false;
    }
    if (roomIds.size() + pendingRooms.size() > config.rooms.maxRooms)
        return false;
    std::set<std::uint64_t> handles, players;'''
assert needle in s;s=s.replace(needle,insert,1)
start=s.index('''        if (match == saved.core.rooms.matches.end())''')
end=s.index('''        else
        {
            if (!match->result''',start)
s=s[:start]+r'''        if (match == saved.core.rooms.matches.end())
        {
            const service::room::RuntimeManaged* managed = nullptr;
            for (const auto& [id, image] : saved.roomImages)
            {
                (void)id;
                if (image->managed && image->managed->allocation.matchId == delivery.match_id())
                    managed = &*image->managed;
            }
            if (!managed)
            {
                if (delivery.phase() != arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED)
                    return false;
            }
            else
            {
                if (!managed->result || managed->result->finalTick != record.final_tick() ||
                    managed->result->finalChecksum != record.final_checksum() ||
                    managed->result->roomId.value() != record.room_id() ||
                    (delivery.phase() == arena::lobby_meta::SettlementDelivery::ACKNOWLEDGED &&
                     managed->phase != service::room::RuntimePhase::Finished))
                    return false;
                for (std::size_t i = 0; i != 2; ++i)
                {
                    const auto& member = managed->allocation.members[i];
                    const auto& stored = record.participants(static_cast<int>(i));
                    if (member.playerId.value() != stored.player_id() || member.sessionId.value() != stored.session_id() ||
                        member.epoch != stored.membership_epoch() || managed->allocation.initialMmr[i] != stored.initial_mmr())
                        return false;
                }
            }
        }
'''+s[end:]
# Metadata sees the planned routes without publishing the private candidate.
s=s.replace('''if (!validMetadata(*result, config))''','''if (!validMetadata(*result, config, &candidate.m_aux->directoryCandidate->planned()))''',1)
# Return immutable projections for historical Retire accounting as well as live routes.
marker='''Images projectImages(const RoomDirectory& directory, const LobbyAuthority::Snapshot* previous)'''
extra=r'''std::shared_ptr<const service::room::RuntimeImage> decodeProjection(RoomIdentity id, const RoomWorkerImage& value)
{
    auto image = service::room::wire::decodeImage(value.checkpoint);
    if (!image || image->actor.roomId.value() != id.room || image->actor.incarnation != id.incarnation ||
        image->actor.tick != value.tick || image->actor.checksum != value.checksum || image->logicalCutoff != value.logicalTick)
        throw std::invalid_argument("worker image differs from committed route metadata");
    return std::make_shared<const service::room::RuntimeImage>(std::move(*image));
}
void addRetiredCounters(RoomMetrics& target, const service::room::RuntimeCounters& c)
{
    RoomMetrics values;
    values.ticks = c.ticks; values.applied = c.applied; values.rejected = c.rejected; values.duplicates = c.duplicates;
    values.battlesStarted = c.battlesStarted; values.battlesCompleted = c.battlesCompleted; values.battlesAborted = c.battlesAborted;
    values.persistenceSubmitted = c.settlementIntents; values.persistenceCommitted = c.settlementsCommitted;
    values.persistenceFailed = c.settlementsFailed;
    for (const auto member : roomCounters)
        if (values.*member > UINT64_MAX - target.*member)
            throw std::invalid_argument("retired room ledger overflow");
    for (const auto member : roomCounters)
        target.*member += values.*member;
}
'''
assert marker in s;s=s.replace(marker,extra+marker,1)
# Room-retirement accounting consumes FINAL image, even Apply+Retire in the same CAS.
needle='''        result->directory = baseDirectory; // Bound to the actual synced directory after ACK.
        result->roomImages = projectImages'''
replacement=r'''        for (const auto id : planned->planned().ids())
        {
            const auto* final = planned->planned().find(id);
            const auto* before = baseDirectory->find(id);
            if (final->lifecycle == RoomRouteLifecycle::Retired &&
                (!before || before->lifecycle != RoomRouteLifecycle::Retired))
                addRetiredCounters(candidate.legacyRooms.unattributedCounters, decodeProjection(id, final->image)->counters);
        }
        normalizeLegacy(candidate.legacyRooms);
        result->core.rooms = candidate.legacyRooms;
        result->directory = baseDirectory; // Bound to the actual synced directory after ACK.
        result->roomImages = projectImages'''
assert needle in s;s=s.replace(needle,replacement,1)
p.write_text(s)
print('Cross-boundary metadata and final-image retirement ledger enforcement written')