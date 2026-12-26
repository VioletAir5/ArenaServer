from pathlib import Path
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
p=root/'services/lobby/src/LobbyAuthority.cpp'
s=p.read_text()
old='''    std::set<std::uint64_t> pendingRooms;
    for (const auto& pending : meta.pending_rooms())
    {
        if (!known(pending)'''
new='''    std::set<std::uint64_t> pendingRooms;
    std::size_t pendingWithoutImage = 0;
    for (const auto& pending : meta.pending_rooms())
    {
        const RoomIdentity id{pending.room_id(), pending.incarnation()};
        const auto live = saved.roomImages.find(id);
        const bool stagedManual = !pending.match_id() && live != saved.roomImages.end() &&
            !live->second->managed;
        if (stagedManual && std::any_of(saved.core.registry.entries.begin(),
                saved.core.registry.entries.end(), [&](const auto& entry)
                { return entry.snapshot.roomId && entry.snapshot.roomId->value() == id.room; }))
            return false;
        if (!known(pending)'''
assert old in s
s=s.replace(old,new,1)
old='''            !pendingRooms.insert(pending.room_id()).second ||
            roomIds.contains(pending.room_id()) ||
            !incarnations.insert(pending.incarnation()).second)'''
new='''            !pendingRooms.insert(pending.room_id()).second ||
            (roomIds.contains(pending.room_id()) && !stagedManual) ||
            (!stagedManual && !incarnations.insert(pending.incarnation()).second))'''
assert old in s
s=s.replace(old,new,1)
old='''        if (pending.match_id())
        {'''
new='''        pendingWithoutImage += !stagedManual;
        if (pending.match_id())
        {'''
assert old in s
s=s.replace(old,new,1)
s=s.replace('''    if (roomIds.size() + pendingRooms.size() > config.rooms.maxRooms)''','''    if (roomIds.size() + pendingWithoutImage > config.rooms.maxRooms)''',1)
old='''            const auto* route = candidate.base->directory->find(id);
            if (!route ||'''
new='''            const bool manualPending = std::any_of(candidate.meta.pending_rooms().begin(),
                candidate.meta.pending_rooms().end(), [&](const auto& pending)
                { return !pending.match_id() && pending.room_id() == id.room && pending.incarnation() == id.incarnation; });
            if (manualPending) continue;
            const auto* route = candidate.base->directory->find(id);
            if (!route ||'''
assert old in s
s=s.replace(old,new,1)
p.write_text(s)
p=root/'tests/lobby/AuthorityCodecTest.cpp'
s=p.read_text().replace('''    EXPECT_EQ(decoded->rooms.policy.actor, policy.actor);''','''    EXPECT_EQ(decoded->rooms.policy.actor.maxMembers, policy.actor.maxMembers);
    EXPECT_EQ(decoded->rooms.policy.actor.maxInputsPerTick, policy.actor.maxInputsPerTick);
    EXPECT_EQ(decoded->rooms.policy.actor.historyTicks, policy.actor.historyTicks);
    EXPECT_EQ(decoded->rooms.policy.actor.positionLimit, policy.actor.positionLimit);''')
p.write_text(s)
print('Manual staged reservation fence and codec fixture comparisons updated')