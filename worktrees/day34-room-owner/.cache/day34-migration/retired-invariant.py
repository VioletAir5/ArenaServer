from pathlib import Path
p=Path('services/lobby/src/RoomMigration.cpp')
s=p.read_text()
a='''    if (!room.handoff)
        return room.migrationWatermark == 0;
    const auto& h = *room.handoff;'''
b='''    if (!room.handoff)
        return room.migrationWatermark == 0;
    const auto& h = *room.handoff;
    if (room.lifecycle != RoomRouteLifecycle::Active && !terminal(h.phase))
        return false;'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)
p=Path('tests/lobby/RoomMigrationTest.cpp')
s=p.read_text()
a='''    EXPECT_EQ(rejected.error(), Error::Phase);
    commit(
        {RoomAbort{key, handoff.migration},
         RoomRetire{key, "source", 3, 0, proof}}
    );'''
b='''    EXPECT_EQ(rejected.error(), Error::Phase);
    const auto durable = store->snapshot()->values.at(roomStorageKey());
    arena::lobby_state::DirectoryRoom impossible;
    ASSERT_TRUE(impossible.ParseFromString(durable));
    impossible.set_lifecycle(2);
    ASSERT_TRUE(write(store->snapshot()->revision, {{roomStorageKey(), impossible.SerializeAsString()}}));
    EXPECT_FALSE(migration->load(*store));
    ASSERT_TRUE(write(store->snapshot()->revision, {{roomStorageKey(), durable}}));
    const auto recovered = migration->load(*store);
    ASSERT_TRUE(recovered);
    committed = *recovered;
    commit(
        {RoomAbort{key, handoff.migration},
         RoomRetire{key, "source", 3, 0, proof}}
    );'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)