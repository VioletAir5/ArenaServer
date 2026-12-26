from pathlib import Path
p=Path('services/lobby/src/RoomCoordinator.cpp');s=p.read_text();i=s.index('bool sameHandoff(')
s=s[:i]+'''/** @brief Prepare fences ownership, not a tick image that may advance in its queue. */
bool samePrepareBase(const RoomRouteRecord* current,const RoomRouteRecord& before)
{
    return current && current->identity==before.identity && current->owner==before.owner &&
        current->ownerEpoch==before.ownerEpoch && current->lifecycle==before.lifecycle &&
        current->handoff==before.handoff && current->migrationWatermark==before.migrationWatermark;
}
bool matchesStart(const RoomRouteRecord* route, std::uint64_t id,std::uint64_t sourceEpoch,std::string_view target)
{
    return route && route->handoff && route->handoff->id==id &&
        route->handoff->sourceEpoch==sourceEpoch && RoomClient::nodeOf(route->handoff->target)==std::optional(std::string(target));
}
'''+s[i:]
a=s.index('    void prepare(');b=s.index('    void createRoom(',a);x=s[a:b]
x=x.replace('''            if (admin->cancelled.load() ||
                work.now >= admin->deadline ||
                !sameHandoff(
                    work.base->directory->find(before.identity),
                    before
                ))
                return false;''','''            if (admin->cancelled.load() || work.now >= admin->deadline)
                return false;
            const auto* current=work.base->directory->find(before.identity);
            // A duplicate queued behind the first durable Prepare keeps its
            // original target instance and deadline, including after Commit.
            if(matchesStart(current,admin->migration,admin->epoch,admin->target))
                return true;
            if(!samePrepareBase(current,before)) return false;''')
x=x.replace('''            if (ok && route && route->handoff &&
                route->handoff->id == admin->migration)''','''            if (matchesStart(route,admin->migration,admin->epoch,admin->target))''')
x=x.replace('''             admin](bool ok, Status status)''','''             admin](bool, Status status)''')
s=s[:a]+x+s[b:]
a=s.index('        std::erase_if(\n            retry,');b=s.index('\n    }\n    struct Hint',a);block=s[a:b];s=s[:a]+s[b:];pos=s.index('        for (const auto& reservation : snapshot->meta.pending_rooms())');s=s[:pos]+block+'\n'+s[pos:];p.write_text(s)
p=Path('tests/lobby/RoomCoordinatorTest.cpp');s=p.read_text();old='''    proxy.release();
    EXPECT_TRUE(s.until(
        [&]
        {
            return s.authority->snapshot()
                       ->directory->find(id)
                       ->ownerEpoch == 2;
        }
    ));''';new='''    if(**first && **duplicate)
    {
        EXPECT_EQ((***first).deadline,(***duplicate).deadline);
        EXPECT_EQ((***first).source,(***duplicate).source);
        EXPECT_EQ((***first).target,(***duplicate).target);
        EXPECT_EQ((***first).id,(***duplicate).id);
    }
'''+old;assert old in s;s=s.replace(old,new);p.write_text(s)
p=Path('.cache/coordinator_build.py');s=p.read_text().replace('prepare-red-build','prepare-green-build');p.write_text(s)