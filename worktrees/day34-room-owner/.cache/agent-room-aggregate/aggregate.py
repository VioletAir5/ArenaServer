from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/RoomService.cpp'
s=p.read_text()
s=s.replace('''            if (found != actors.end())
                actors.erase(found);''','''            if (found != actors.end())
            {
                roomCounters.erase(id);
                actors.erase(found);
            }''')
s=s.replace('''                            .first;
                if (config.replays)''','''                            .first;
                roomCounters.emplace(id,RoomCounterCheckpoint{id,0,true,{}});
                if (config.replays)''')
# Share lifecycle capture without constructing a filtered partition snapshot.
start=s.index('        const auto& m = *value;',s.index('RoomService::checkpoint() const'))
end=s.index('\n    }\n    saved.counterVersion',start)
capture=s[start:end]
capture=capture.replace('        const auto& m = *value;\n','')
capture=capture.replace('return std::unexpected(RoomRecoveryError::Busy);',
                        'return std::unexpected(RoomRecoveryError::Busy);')
capture=capture.replace('!state.config.externalSettlement', '!config.externalSettlement')
capture=capture.replace('''        saved.matches.push_back(
            {m.allocation,''','''        return ManagedMatchCheckpoint{m.allocation,''')
capture=capture.replace('''             outcome}
        );''','''             outcome};''')
anchor='    void count(arena::domain::RoomId id, CounterMember member)'
helper='''    std::expected<ManagedMatchCheckpoint, RoomRecoveryError>
    managedCheckpoint(const ManagedMatch& m) const
    {
'''+capture+'''
    }

'''
s=s.replace(anchor,helper+anchor)
start=s.index('        const auto& m = *value;',s.index('RoomService::checkpoint() const'))
end=s.index('\n    }\n    saved.counterVersion',start)
s=s[:start]+'''        auto match = state.managedCheckpoint(*value);
        if (!match)
            return std::unexpected(match.error());
        saved.matches.push_back(std::move(*match));'''+s[end:]
# Aggregate public methods.
anchor='std::expected<std::unique_ptr<RoomService>, RoomRecoveryError>\nRoomService::restore('
methods='''std::expected<RoomAggregate, RoomAggregateError>
RoomService::exportRoom(arena::domain::RoomId id) const
{
    auto& state=*m_state;
    state.requireOwner();
    std::lock_guard lock(state.mutex);
    if (state.processing || !state.pending.empty() ||
        !state.recordings.empty() || state.persistenceWakePending)
        return std::unexpected(RoomAggregateError::Busy);
    const auto actor=state.actors.find(id);
    if (actor==state.actors.end())
        return std::unexpected(RoomAggregateError::NotFound);
    const auto counters=state.roomCounters.find(id);
    if (counters==state.roomCounters.end())
        return std::unexpected(RoomAggregateError::Invalid);
    RoomAggregate saved{1,policy(state.config),actor->second->snapshot(),
                        {},counters->second,actor->second->replayLog()};
    if (const auto found=state.matches.find(id);found!=state.matches.end())
    {
        auto match=state.managedCheckpoint(*found->second);
        if (!match)
            return std::unexpected(match.error()==RoomRecoveryError::Busy
                ? RoomAggregateError::Busy : RoomAggregateError::Invalid);
        saved.managed=std::move(*match);
    }
    return saved;
}

std::expected<RoomImport, RoomAggregateError>
RoomService::importRoom(const RoomAggregate& saved)
{
    auto& state=*m_state;
    state.requireOwner();
    // A duplicate must not replay a kernel, read clocks or touch counters.
    if (state.actors.contains(saved.actor.roomId))
    {
        auto existing=exportRoom(saved.actor.roomId);
        if (!existing)
            return std::unexpected(existing.error());
        return sameAggregate(*existing,saved)
            ? std::expected<RoomImport,RoomAggregateError>{RoomImport::AlreadyPresent}
            : std::unexpected(RoomAggregateError::Conflict);
    }
    std::lock_guard lock(state.mutex);
    if (state.processing || !state.pending.empty() ||
        !state.recordings.empty() || state.persistenceWakePending ||
        !state.running || !state.accepting)
        return std::unexpected(RoomAggregateError::Busy);
    if (saved.version!=1)
        return std::unexpected(RoomAggregateError::Invalid);
    if (!(saved.policy==policy(state.config)))
        return std::unexpected(RoomAggregateError::PolicyMismatch);
    if (state.actors.size()>=state.config.maxRooms)
        return std::unexpected(RoomAggregateError::Capacity);
    const auto& contribution=saved.contribution;
    if (contribution.roomId!=saved.actor.roomId ||
        !counterValues(contribution.counters) || contribution.counters.skippedWallSlots ||
        contribution.knownSinceTick>saved.actor.tick ||
        (contribution.completeHistory && contribution.knownSinceTick) ||
        contribution.counters.ticks!=saved.actor.tick-contribution.knownSinceTick ||
        saved.replay.ticks.size()>state.config.actor.historyTicks)
        return std::unexpected(RoomAggregateError::Invalid);
    for (const auto& [id,actor]:state.actors)
    {
        (void)id;
        if (actor->snapshot().incarnation==saved.actor.incarnation)
            return std::unexpected(RoomAggregateError::Conflict);
    }
    try
    {
        auto actor=service::room::RoomActor::restore(saved.replay.checkpoint,state.config.actor);
        if (!actor)
            return std::unexpected(RoomAggregateError::Invalid);
        for (const auto& tick:saved.replay.ticks)
        {
            auto result=(*actor)->step(tick.members,tick.inputs);
            if (result.snapshot.tick!=tick.tick || result.snapshot.checksum!=tick.checksum)
                return std::unexpected(RoomAggregateError::Invalid);
        }
        if ((*actor)->snapshot()!=saved.actor ||
            !sameReplay((*actor)->replayLog(),saved.replay))
            return std::unexpected(RoomAggregateError::Invalid);
        // Only the required historical managed cohort is copied locally.
        // No current player directory, transport lease or callback is imported.
        RegistryCheckpoint registry{};
        const auto allocation=state.online->managedRoom(saved.actor.roomId);
        if (allocation)
            registry.rooms.push_back({saved.actor.roomId,{},allocation});
        if (saved.managed)
        {
            if (!validMatch(*saved.managed,saved.actor,saved.policy,registry) ||
                saved.managed->allocation.roomId!=saved.actor.roomId ||
                (saved.policy.callbackSettlement &&
                 saved.managed->phase==RoomPhase::Settling &&
                 saved.managed->persistenceAccepted && !saved.managed->persistenceOutcome))
                return std::unexpected(RoomAggregateError::Invalid);
            for (const auto& [id,match]:state.matches)
            {
                (void)id;
                if (match->allocation.matchId==saved.managed->allocation.matchId)
                    return std::unexpected(RoomAggregateError::Conflict);
            }
        }
        else if (allocation || (saved.actor.roomId.value() & (std::uint64_t{1}<<63)))
            return std::unexpected(RoomAggregateError::Invalid);
        auto totals=state.counts;
        if (!addCounters(totals,contribution.counters))
            return std::unexpected(RoomAggregateError::Capacity);
        decltype(state.actors) actors;
        decltype(state.matches) matches;
        decltype(state.roomCounters) contributions;
        actors.emplace(saved.actor.roomId,std::move(*actor));
        if (saved.managed)
            matches.emplace(saved.actor.roomId,std::make_unique<State::ManagedMatch>(*saved.managed));
        contributions.emplace(saved.actor.roomId,contribution);
        // Every throwing allocation/validation precedes publication.
        state.actors.merge(actors);
        state.matches.merge(matches);
        state.roomCounters.merge(contributions);
        state.counts=totals;
        state.incarnationHighWater=std::max(state.incarnationHighWater,saved.actor.incarnation);
        return RoomImport::Imported;
    }
    catch (...)
    {
        return std::unexpected(RoomAggregateError::Invalid);
    }
}

'''
assert anchor in s
s=s.replace(anchor,methods+anchor)
p.write_text(s)

p=root/'services/lobby/proto/lobby_state.proto'
s=p.read_text()
s=s.replace('message RoomCheckpoint\n{','''// Version-one coverage; missing fields retain the original partition-only format.
message RoomCounterCheckpoint
{
    uint64 room_id = 1;
    uint64 known_since_tick = 2;
    bool complete_history = 3;
    RoomMetrics counters = 4;
}
message RoomCheckpoint
{''')
s=s.replace('    uint64 incarnation_high_water = 9;\n}',
'''    uint64 incarnation_high_water = 9;
    uint32 counter_version = 10;
    repeated RoomCounterCheckpoint room_counters = 11;
    RoomMetrics unattributed_counters = 12;
}''')
p.write_text(s)

p=root/'services/lobby/src/AuthorityCodec.cpp'
s=p.read_text()
needle='''    w->set_incarnation_high_water(v.incarnationHighWater);
}
RoomCheckpoint decode'''
replace='''    w->set_incarnation_high_water(v.incarnationHighWater);
    w->set_counter_version(v.counterVersion);
    budget.collection(v.roomCounters.size());
    for (const auto& item:v.roomCounters)
    {
        auto* value=w->add_room_counters();
        value->set_room_id(item.roomId.value());
        value->set_known_since_tick(item.knownSinceTick);
        value->set_complete_history(item.completeHistory);
        encode(item.counters,value->mutable_counters(),budget);
    }
    if (v.counterVersion)
        encode(v.unattributedCounters,w->mutable_unattributed_counters(),budget);
}
RoomCheckpoint decode'''
assert needle in s
s=s.replace(needle,replace)
needle='''    for (const auto& m : w.matches())
        v.matches.push_back(decode(m, budget));
    return v;'''
replace='''    for (const auto& m : w.matches())
        v.matches.push_back(decode(m, budget));
    require(w.counter_version()<=1);
    v.counterVersion=w.counter_version();
    budget.collection(w.room_counters_size());
    if (v.counterVersion)
    {
        require(w.has_unattributed_counters());
        v.unattributedCounters=decode(w.unattributed_counters(),budget);
    }
    else
        require(!w.room_counters_size() && !w.has_unattributed_counters());
    for (const auto& item:w.room_counters())
    {
        require(item.has_counters());
        v.roomCounters.push_back({room(item.room_id()),item.known_since_tick(),
                                 item.complete_history(),decode(item.counters(),budget)});
    }
    return v;'''
assert needle in s
s=s.replace(needle,replace)
p.write_text(s)
print('Aggregate and versioned coverage codec written')
