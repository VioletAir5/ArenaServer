from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/RoomService.cpp'
s=p.read_text()
anchor='bool sameReplay(const service::room::ReplayLog& a,'
helper='''bool validContribution(const RoomCounterCheckpoint& value,
                       const service::room::Snapshot& actor,
                       const ManagedMatchCheckpoint* managed,
                       const RoomPolicy& limits)
{
    const auto& c=value.counters;
    if (value.roomId!=actor.roomId || !counterValues(c) ||
        c.skippedWallSlots || value.knownSinceTick>actor.tick ||
        (value.completeHistory && value.knownSinceTick) ||
        c.ticks!=actor.tick-value.knownSinceTick)
        return false;
    const auto capacity=c.ticks>UINT64_MAX/limits.actor.maxInputsPerTick
        ? UINT64_MAX : c.ticks*limits.actor.maxInputsPerTick;
    if (c.applied>capacity || c.duplicates>capacity-c.applied ||
        c.rejected>capacity-c.applied-c.duplicates ||
        c.battlesStarted>1 || c.battlesCompleted>1 || c.battlesAborted>1 ||
        c.battlesCompleted+c.battlesAborted>1 ||
        c.persistenceSubmitted>1 || c.persistenceCommitted>1 ||
        c.persistenceFailed>1)
        return false;
    if (!managed)
        return !c.battlesStarted && !c.battlesCompleted && !c.battlesAborted &&
               !c.persistenceSubmitted && !c.persistenceRejected &&
               !c.persistenceFailed && !c.persistenceCommitted;
    if (c.persistenceRejected>managed->admissionAttempts)
        return false;
    if (!value.completeHistory)
        return true;
    const bool durable=limits.externalSettlement || limits.callbackSettlement;
    const bool terminal=managed->result &&
        (!durable || managed->phase==RoomPhase::Finished);
    return c.battlesStarted==std::uint64_t(managed->playedTicks!=0) &&
        c.battlesCompleted==std::uint64_t(terminal &&
            managed->result->reason==SettlementReason::Completed) &&
        c.battlesAborted==std::uint64_t(terminal &&
            managed->result->reason!=SettlementReason::Completed) &&
        c.persistenceSubmitted==std::uint64_t(managed->persistenceAccepted) &&
        c.persistenceRejected==managed->admissionAttempts-
            std::uint64_t(managed->persistenceAccepted) &&
        c.persistenceFailed==std::uint64_t(managed->persistenceBlocked) &&
        c.persistenceCommitted==std::uint64_t(durable &&
            managed->phase==RoomPhase::Finished);
}
'''
assert anchor in s
s=s.replace(anchor,helper+anchor)
# Already checked policies enforce a positive input bound.
s=s.replace('''    if (contribution.roomId!=saved.actor.roomId ||
        !counterValues(contribution.counters) || contribution.counters.skippedWallSlots ||
        contribution.knownSinceTick>saved.actor.tick ||
        (contribution.completeHistory && contribution.knownSinceTick) ||
        contribution.counters.ticks!=saved.actor.tick-contribution.knownSinceTick ||
        saved.replay.ticks.size()>state.config.actor.historyTicks)''',
'''    if (!validContribution(contribution,saved.actor,
                           saved.managed ? &*saved.managed : nullptr,saved.policy) ||
        saved.replay.ticks.size()>state.config.actor.historyTicks)''')
# No leaked resident actor on a throwing counter-node allocation.
s=s.replace('''        actors.emplace(allocation.roomId, std::move(actor));
        roomCounters.emplace(allocation.roomId,
            RoomCounterCheckpoint{allocation.roomId,0,true,{}});
        try
        {
            matches.emplace''',
'''        actors.emplace(allocation.roomId, std::move(actor));
        try
        {
            roomCounters.emplace(allocation.roomId,
                RoomCounterCheckpoint{allocation.roomId,0,true,{}});
            matches.emplace''')
# Validate exact room accounting in batch recovery, including known partial ledgers.
anchor='''                previous=value.roomId.value();
                roomCounters.emplace(value.roomId,value);'''
replacement='''                const auto managed=std::find_if(saved.matches.begin(),saved.matches.end(),
                    [&](const auto& match){return match.allocation.roomId==value.roomId;});
                if (!validContribution(value,actor->second->snapshot(),
                    managed==saved.matches.end() ? nullptr : &*managed,saved.policy))
                    return std::unexpected(RoomRecoveryError::Invalid);
                previous=value.roomId.value();
                roomCounters.emplace(value.roomId,value);'''
assert anchor in s
s=s.replace(anchor,replacement)
p.write_text(s)

p=root/'tests/lobby/RoomAggregateTest.cpp'
s=p.read_text().replace('corruption<5','corruption<7')
s=s.replace('''        if(corruption==4)bad.managed->room.revision=UINT64_MAX;''',
'''        if(corruption==4)bad.managed->room.revision=UINT64_MAX;
        if(corruption==5)bad.contribution.counters.applied=UINT64_MAX;
        if(corruption==6)bad.contribution.counters.battlesStarted=0;''')
p.write_text(s)
print('Contribution bounds and lifecycle attribution validated')
