from pathlib import Path
p=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner/services/lobby/src/LobbyAuthority.cpp')
s=p.read_text()
s=s.replace('''        if (current.core.queue.metrics.queued)
            return true;''','''        if (current.core.queue.metrics.queued || !current.roomImages.empty())
            return true;''',1)
anchor='''    void advance(WorkingState& candidate)
    {'''
assert anchor in s
helper='''    void appendRoomCutoffs(WorkingState& candidate)
    {
        if (!candidate.base || candidate.base->roomImages.empty() ||
            candidate.roomChanges.size() >= config.directoryLimits.maxCommands)
            return;
        const auto registry = candidate.online->checkpoint();
        std::map<std::uint64_t, const OnlineSnapshot*> current;
        for (const auto& entry : registry.entries)
            current.emplace(entry.snapshot.playerId.value(), &entry.snapshot);
        const auto authorization = [](const OnlineSnapshot& value)
        {
            return service::room::RuntimeAuthorization{
                {value.playerId, value.sessionId, value.roomEpoch}, value.epoch,
                value.connectionId, value.presence == Presence::Online};
        };
        const auto& views = candidate.base->roomImages;
        auto first = cutoffAfter ? views.upper_bound(*cutoffAfter) : views.begin();
        if (first == views.end()) first = views.begin();
        auto position = first;
        do
        {
            const auto id = position->first;
            if (++position == views.end()) position = views.begin();
            const auto* route = candidate.base->directory->find(id);
            if (!route || route->lifecycle == RoomRouteLifecycle::Retired ||
                route->admittedTick == UINT64_MAX ||
                route->nextSequence == UINT64_MAX ||
                route->inbox.size() >= config.directoryLimits.maxInbox ||
                route->receipts.size() >= config.directoryLimits.maxReceipts)
                continue;
            if (route->handoff && route->handoff->phase != RoomMigrationPhase::Preparing &&
                route->handoff->phase != RoomMigrationPhase::Committed &&
                route->handoff->phase != RoomMigrationPhase::Aborted)
                continue;
            bool hasTick = false, changed = false;
            std::vector<const RoomOperation*> pending;
            for (const auto& ingress : route->inbox)
                pending.push_back(&ingress.operation);
            for (const auto& change : candidate.roomChanges)
            {
                if (const auto* accepted = std::get_if<RoomAccept>(&change))
                {
                    if (accepted->room == id)
                        pending.push_back(&accepted->operation);
                }
                else
                    std::visit([&](const auto& value)
                    { changed = changed || value.room == id; }, change);
            }
            // A same-batch owner/lifecycle/image transition gets its next cutoff
            // from the following owner turn, after its actual route is committed.
            if (changed || pending.size() >= config.directoryLimits.maxInbox ||
                route->receipts.size() + pending.size() - route->inbox.size() >=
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
                const auto command = service::room::wire::decodeCommand(operation->payload);
                if (!command)
                    throw std::invalid_argument("invalid committed room command payload");
                if (command->caller)
                    callers.insert(command->caller->member.playerId.value());
            }
            if (hasTick || (route->lifecycle == RoomRouteLifecycle::Closing && pending.empty()))
                continue;
            service::room::RuntimeCutoff cutoff;
            cutoff.nowNanos = nanos(candidate.now);
            cutoff.wallMillis = static_cast<std::uint64_t>(candidate.wallNow) * 1000;
            for (const auto& entry : registry.entries)
                if (entry.snapshot.roomId && entry.snapshot.roomId->value() == id.room)
                {
                    cutoff.roster.push_back(authorization(entry.snapshot));
                    callers.insert(entry.snapshot.playerId.value());
                }
            for (const auto player : callers)
                if (const auto entry = current.find(player); entry != current.end())
                    cutoff.currentAuthorizations.push_back(authorization(*entry->second));
            const auto encoded = service::room::wire::encodeCutoff(cutoff);
            if (!encoded || encoded->size() > config.directoryLimits.maxOperationBytes)
                throw std::invalid_argument("room cutoff exceeds wire or operation bounds");
            const auto logical = route->admittedTick + 1;
            candidate.roomChanges.push_back(RoomAccept{id, route->ownerEpoch,
                {"tick/" + std::to_string(logical), RoomIngressKind::Tick, logical, *encoded}});
            cutoffAfter = id;
            if (candidate.roomChanges.size() == config.directoryLimits.maxCommands)
                break;
        } while (position != first);
    }
'''
s=s.replace(anchor,helper+anchor,1)
anchor='''            // queue.release().
        }
    }
    std::shared_ptr<Snapshot> freeze'''
assert anchor in s
s=s.replace(anchor,'''            // queue.release().
        }
        appendRoomCutoffs(candidate);
    }
    std::shared_ptr<Snapshot> freeze''',1)
anchor='''    RoomMigration migration;'''
assert anchor in s
s=s.replace(anchor,'''    RoomMigration migration;
    /// Owner-local round robin prevents one bounded cutoff batch starving later rooms.
    std::optional<RoomIdentity> cutoffAfter;''',1)
# Validate new historical routes too; Create+Retire must not bypass source provenance.
old='''            for (const auto& [id, image] : result->roomImages)
            {
                if (previous->roomImages.contains(id))
                    continue;
                const auto legacy'''
new='''            for (const auto id : planned->planned().ids())
            {
                if (baseDirectory->find(id))
                    continue;
                const auto live = result->roomImages.find(id);
                const auto image = live != result->roomImages.end() ? live->second :
                    decodeProjection(id, planned->planned().find(id)->image);
                const auto legacy'''
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
print('Pure-value cutoffs and complete new-route provenance implemented')