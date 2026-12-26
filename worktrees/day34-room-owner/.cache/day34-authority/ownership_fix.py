from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/LobbyAuthority.cpp'
s=p.read_text()
old='''    for (const auto& match : saved.core.rooms.matches)
        if (!matchIds.insert(match.allocation.matchId).second)
            return false;'''
new='''    for (const auto& match : saved.core.rooms.matches)
    {
        if (!matchIds.insert(match.allocation.matchId).second)
            return false;
        const auto allocation = std::find_if(saved.core.registry.rooms.begin(),
            saved.core.registry.rooms.end(), [&](const auto& room)
            { return room.roomId == match.allocation.roomId; });
        if (match.phase == RoomPhase::Finished)
        {
            if (allocation != saved.core.registry.rooms.end()) return false;
        }
        else if (allocation == saved.core.registry.rooms.end() || !allocation->managed ||
            allocation->managed->matchId != match.allocation.matchId ||
            allocation->managed->members != match.allocation.members)
            return false;
    }'''
assert old in s
s=s.replace(old,new,1)
old='''    if (roomIds.size() + pendingWithoutImage > config.rooms.maxRooms)
        return false;'''
new=old+'''
    for (const auto& allocation : saved.core.registry.rooms)
        if (allocation.managed && !matchIds.contains(allocation.managed->matchId))
            return false;'''
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
p=root/'tests/lobby/LobbyAuthorityTest.cpp'
s=p.read_text()
a=s.index('    open();',s.index('InvalidCandidatesAndDuplicateTransportsCannotPublish'))
b=s.index('\nTEST_F(',a)
section=s[a:b]
section=section.replace('    login(7);','    login(7);\n    login(8);',1)
end='''    EXPECT_EQ(authority->snapshot(), old);
}'''
assert section.endswith(end+'\n') or section.endswith(end)
last=section.rfind(end)
new='''    EXPECT_EQ(authority->snapshot(), old);
    auto orphan = submit([](auto& candidate, auto capture)
    {
        const auto a = candidate.online->snapshot(PlayerId{7});
        const auto b = candidate.online->snapshot(PlayerId{8});
        if (!a || !b || !candidate.online->allocateMatch(77,
                {{{a->playerId, a->sessionId, 1500}, {b->playerId, b->sessionId, 1500}}}))
            throw std::runtime_error("allocation fixture failed");
        capture(pong());
    });
    EXPECT_FALSE(await(orphan));
    EXPECT_EQ(authority->snapshot(), old);
}'''
section=section[:last]+new+section[last+len(end):]
s=s[:a]+section+s[b:]
p.write_text(s)
print('Restored forward legacy cohort and reverse managed ownership invariants')