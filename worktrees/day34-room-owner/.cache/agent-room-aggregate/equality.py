from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/include/lobby/RoomService.h'
s=p.read_text().replace('bool operator==(const ManagedMatchCheckpoint&) const = default;',
                       'bool operator==(const ManagedMatchCheckpoint&) const;')
s=s.replace('std::vector<RoomCounterCheckpoint> roomCounters;',
            'std::vector<RoomCounterCheckpoint> roomCounters{};')
s=s.replace('RoomMetrics unattributedCounters;', 'RoomMetrics unattributedCounters{};')
p.write_text(s)
p=root/'services/lobby/src/RoomService.cpp'
s=p.read_text()
at=s.index('\nnamespace\n{\nusing CounterMember')
fn='''
bool ManagedMatchCheckpoint::operator==(const ManagedMatchCheckpoint& other) const
{
    const auto values=[](const ManagedMatchCheckpoint& m)
    {
        return std::tie(m.allocation.matchId,m.allocation.roomId,m.allocation.members,
            m.room,m.battle,m.phase,m.ready,m.presence,m.createdUnixMs,m.startedUnixMs,
            m.waitedTicks,m.startedTick,m.finishedTick,m.playedTicks,m.result,m.expires,
            m.retryAt,m.admissionAttempts,m.persistenceAccepted,m.persistenceBlocked,
            m.persistenceOutcome);
    };
    return values(*this)==values(other);
}
'''
s=s[:at]+fn+s[at:]
p.write_text(s)
