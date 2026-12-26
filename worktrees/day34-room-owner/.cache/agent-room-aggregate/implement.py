from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/include/lobby/RoomService.h'
s=p.read_text()
s=s.replace('    std::uint64_t startedTick{0}, playedTicks{0};\n};',
'''    std::uint64_t startedTick{0}, playedTicks{0};
    bool operator==(const RoomSettlement&) const = default;
};''')
s=s.replace('    int persistenceOutcome;\n};',
'''    int persistenceOutcome;
    bool operator==(const ManagedMatchCheckpoint&) const = default;
};

/** @brief Attributes only explicitly observed cumulative room events. */
struct RoomCounterCheckpoint
{
    arena::domain::RoomId roomId;
    /// Earlier legacy history stays in the partition's unattributed ledger.
    std::uint64_t knownSinceTick{0};
    /// False never means that unknown historical outcomes were zero.
    bool completeHistory{true};
    /// Gauges and skipped wall slots are always zero in a room contribution.
    RoomMetrics counters;
};

/** @brief Copies one room without registry, callback or executor ownership. */
struct RoomAggregate
{
    std::uint32_t version{1};
    RoomPolicy policy;
    service::room::Snapshot actor;
    std::optional<ManagedMatchCheckpoint> managed;
    RoomCounterCheckpoint contribution;
    /// Bounded, self-contained tail whose final snapshot equals actor.
    service::room::ReplayLog replay;
};

enum class RoomAggregateError
{
    Busy,
    NotFound,
    Invalid,
    PolicyMismatch,
    Capacity,
    Conflict
};
enum class RoomImport
{
    Imported,
    AlreadyPresent
};''')
s=s.replace('    std::uint64_t incarnationHighWater;\n};',
'''    std::uint64_t incarnationHighWater;
    /// Zero is the original partition-only schema; one carries explicit coverage.
    std::uint32_t counterVersion{0};
    std::vector<RoomCounterCheckpoint> roomCounters;
    /// Retired rooms, old unattributed history and scheduler-only events.
    RoomMetrics unattributedCounters;
};''')
s=s.replace('    bool advance();',
'''    bool advance();
    /** @brief Copies one quiescent room; does not freeze, retire or detach it. */
    std::expected<RoomAggregate, RoomAggregateError>
    exportRoom(arena::domain::RoomId) const;
    /** @brief Validates and installs one room against an already supplied roster.
     * Exact duplicate content is a no-op; failures never change registry or
     * counters. No clock, ID source or external callback is invoked.
     */
    std::expected<RoomImport, RoomAggregateError>
    importRoom(const RoomAggregate&);''')
p.write_text(s)

p=root/'services/lobby/src/RoomService.cpp'
s=p.read_text()
# Counter helpers are value-only and shared by the batch/aggregate contracts.
anchor='/** @brief Rejects cross-layer contradictions without reading clocks'
at=s.index(anchor)
helpers='''using CounterMember = std::uint64_t RoomMetrics::*;
constexpr std::array<CounterMember, 11> roomCounterMembers{
    &RoomMetrics::ticks, &RoomMetrics::applied, &RoomMetrics::rejected,
    &RoomMetrics::duplicates, &RoomMetrics::battlesStarted,
    &RoomMetrics::battlesCompleted, &RoomMetrics::battlesAborted,
    &RoomMetrics::persistenceSubmitted, &RoomMetrics::persistenceRejected,
    &RoomMetrics::persistenceFailed, &RoomMetrics::persistenceCommitted
};
bool counterValues(const RoomMetrics& value)
{
    return !value.actors && !value.managedMatches && !value.retainedResults &&
           !value.pendingSettlements && !value.blockedSettlements;
}
bool sameCounters(const RoomMetrics& a, const RoomMetrics& b)
{
    return counterValues(a) && counterValues(b) &&
           a.skippedWallSlots == b.skippedWallSlots &&
           std::all_of(roomCounterMembers.begin(), roomCounterMembers.end(),
                       [&](auto member) { return a.*member == b.*member; });
}
bool addCounters(RoomMetrics& target, const RoomMetrics& values)
{
    for (auto member : roomCounterMembers)
        if (target.*member > UINT64_MAX - values.*member)
            return false;
    for (auto member : roomCounterMembers)
        target.*member += values.*member;
    return true;
}
bool sameReplay(const service::room::ReplayLog& a,
                const service::room::ReplayLog& b)
{
    const auto config = [](const auto& c)
    { return std::tie(c.maxMembers,c.maxInputsPerTick,c.historyTicks,c.positionLimit); };
    if (config(a.config) != config(b.config) || a.checkpoint != b.checkpoint ||
        a.ticks.size() != b.ticks.size())
        return false;
    for (std::size_t i=0;i<a.ticks.size();++i)
    {
        const auto& x=a.ticks[i]; const auto& y=b.ticks[i];
        if (x.tick!=y.tick || x.members!=y.members || x.inputs!=y.inputs ||
            x.checksum!=y.checksum)
            return false;
    }
    return true;
}
bool sameAggregate(const RoomAggregate& a, const RoomAggregate& b)
{
    return a.version==b.version && a.policy==b.policy && a.actor==b.actor &&
           a.managed==b.managed &&
           a.contribution.roomId==b.contribution.roomId &&
           a.contribution.knownSinceTick==b.contribution.knownSinceTick &&
           a.contribution.completeHistory==b.contribution.completeHistory &&
           sameCounters(a.contribution.counters,b.contribution.counters) &&
           sameReplay(a.replay,b.replay);
}

'''
s=s[:at]+helpers+s[at:]
# Each global room event has exactly one matching known contribution.
anchor='    bool durableSettlement() const noexcept'
s=s.replace(anchor,'''    void count(arena::domain::RoomId id, CounterMember member)
    {
        ++(counts.*member);
        const auto found = roomCounters.find(id);
        if (found != roomCounters.end())
            ++(found->second.counters.*member);
    }

'''+anchor)
for field in ('persistenceFailed','persistenceSubmitted','persistenceRejected',
              'battlesCompleted','battlesAborted','persistenceCommitted',
              'ticks','applied','duplicates','rejected','battlesStarted'):
    s=s.replace('++counts.'+field+';', 'count(id, &RoomMetrics::'+field+');')
s=s.replace('++state.counts.persistenceFailed;', 'state.count(id, &RoomMetrics::persistenceFailed);')
s=s.replace('    RoomMetrics counts;',
'''    RoomMetrics counts;
    /// Only resident contributions; retirement leaves totals unattributed.
    std::map<arena::domain::RoomId, RoomCounterCheckpoint, RoomLess> roomCounters;''')
# Source uses a local map alias comparator; RoomLess already exists.
s=s.replace('        actors.emplace(allocation.roomId, std::move(actor));',
'''        actors.emplace(allocation.roomId, std::move(actor));
        roomCounters.emplace(allocation.roomId,
            RoomCounterCheckpoint{allocation.roomId,0,true,{}});''')
# Any actor removal also removes its resident contribution, leaving global totals.
s=s.replace('actors.erase(it->first);', 'roomCounters.erase(it->first);\n                    actors.erase(it->first);')
s=s.replace('actors.erase(allocation.roomId);', 'roomCounters.erase(allocation.roomId);\n            actors.erase(allocation.roomId);')
# Manual room erasure is handled below after inspecting exact creation code.
s=s.replace('        actors.clear();', '        actors.clear();\n        roomCounters.clear();')
# Keep existing batch field order and append the versioned ledger.
s=s.replace('    return saved;\n}\n\nstd::expected<std::unique_ptr<RoomService>', '''    saved.counterVersion = 1;
    saved.unattributedCounters = state.counts;
    saved.unattributedCounters.actors = saved.unattributedCounters.managedMatches =
        saved.unattributedCounters.retainedResults = 0;
    saved.unattributedCounters.pendingSettlements =
        saved.unattributedCounters.blockedSettlements = 0;
    for (const auto& [id, contribution] : state.roomCounters)
        if (state.actors.contains(id))
        {
            saved.roomCounters.push_back(contribution);
            for (auto member : roomCounterMembers)
                saved.unattributedCounters.*member -= contribution.counters.*member;
        }
    return saved;
}

std::expected<std::unique_ptr<RoomService>''')
# Legacy snapshots continue through their original metric guards.
s=s.replace('            saved.metrics.ticks < value.tick)', '            (!saved.counterVersion && saved.metrics.ticks < value.tick))')
old='''            counters.battlesStarted < started ||
            counters.battlesCompleted < completed ||
            counters.battlesAborted < aborted ||
            counters.persistenceSubmitted < submitted ||
            counters.persistenceCommitted < committed ||
            counters.persistenceFailed < failed)'''
new='''            (!saved.counterVersion &&
             (counters.battlesStarted < started ||
              counters.battlesCompleted < completed ||
              counters.battlesAborted < aborted ||
              counters.persistenceSubmitted < submitted ||
              counters.persistenceCommitted < committed ||
              counters.persistenceFailed < failed)))'''
assert old in s
s=s.replace(old,new)
anchor='''        // No operation after publication can fail or invoke a runtime
        // binding.'''
ledger='''        decltype(state.roomCounters) roomCounters;
        if (saved.counterVersion > 1 ||
            (!saved.counterVersion && !saved.roomCounters.empty()))
            return std::unexpected(RoomRecoveryError::Invalid);
        if (!saved.counterVersion)
        {
            // Legacy partition totals remain intact and unattributed; no
            // duplicate/rejected history can be inferred from a kernel tick.
            for (const auto& value : saved.actors)
                roomCounters.emplace(value.roomId,
                    RoomCounterCheckpoint{value.roomId,value.tick,false,{}});
        }
        else
        {
            auto sum = saved.unattributedCounters;
            if (!counterValues(sum) ||
                sum.skippedWallSlots != counters.skippedWallSlots ||
                saved.roomCounters.size() != actors.size())
                return std::unexpected(RoomRecoveryError::Invalid);
            std::uint64_t previous=0;
            for (const auto& value : saved.roomCounters)
            {
                const auto actor=actors.find(value.roomId);
                if (value.roomId.value()<=previous || actor==actors.end() ||
                    !counterValues(value.counters) || value.counters.skippedWallSlots ||
                    value.knownSinceTick>actor->second->snapshot().tick ||
                    (value.completeHistory && value.knownSinceTick) ||
                    value.counters.ticks != actor->second->snapshot().tick-value.knownSinceTick ||
                    !addCounters(sum,value.counters))
                    return std::unexpected(RoomRecoveryError::Invalid);
                previous=value.roomId.value();
                roomCounters.emplace(value.roomId,value);
            }
            RoomMetrics expected=counters;
            expected.actors=expected.managedMatches=expected.retainedResults=0;
            expected.pendingSettlements=expected.blockedSettlements=0;
            if (!sameCounters(sum,expected))
                return std::unexpected(RoomRecoveryError::Invalid);
        }
        state.roomCounters=std::move(roomCounters);
'''
assert anchor in s
s=s.replace(anchor,ledger+anchor)
p.write_text(s)
print('Header and per-room ledger instrumentation written; aggregate implementation pending')
