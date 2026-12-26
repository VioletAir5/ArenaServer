from pathlib import Path
p=Path('tests/lobby/RoomMigrationTest.cpp')
s=p.read_text()
a='''            const auto kind = cut.commands[i].kind == runtime::RuntimeCommandKind::Ready
                                  ? RoomIngressKind::Ready : RoomIngressKind::Settlement;'''
b='''            const auto kind = cut.commands[i].kind == runtime::RuntimeCommandKind::Input
                                  ? RoomIngressKind::Input
                                  : cut.commands[i].kind == runtime::RuntimeCommandKind::Ready
                                        ? RoomIngressKind::Ready : RoomIngressKind::Settlement;'''
assert s.count(a)==1
s=s.replace(a,b)
a='''TEST_F(RoomMigrationTest, DirectoryVersionOneFailsClosedWithoutChangingCommittedBytes)
{
    create();
    const auto saved = room();'''
b='''TEST_F(RoomMigrationTest, DirectoryVersionOneFailsClosedWithoutChangingCommittedBytes)
{
    create();
    commit({RoomAccept{key, 1, tick(1)}});
    commit({apply("source", 1, 1, 1, {{1, {}}})});
    const auto saved = room();'''
assert s.count(a)==1
s=s.replace(a,b)
a='''    EXPECT_EQ(store->snapshot()->values.at(roomStorageKey()), record.SerializeAsString());
    EXPECT_EQ(room(), saved);
}
} // namespace'''
b='''    EXPECT_EQ(store->snapshot()->values.at(roomStorageKey()), record.SerializeAsString());
    EXPECT_EQ(room(), saved);
    ASSERT_TRUE(write(store->snapshot()->revision, {{roomStorageKey(), savedRoom}}));
    const auto replayKey = "room-directory/replay/7/19/1";
    arena::lobby_state::DirectoryReplay replay;
    ASSERT_TRUE(replay.ParseFromString(store->snapshot()->values.at(replayKey)));
    replay.set_version(1);
    ASSERT_TRUE(write(store->snapshot()->revision, {{replayKey, replay.SerializeAsString()}}));
    EXPECT_FALSE(migration->load(*store));
    EXPECT_EQ(store->snapshot()->values.at(replayKey), replay.SerializeAsString());
    EXPECT_EQ(room(), saved);
}
} // namespace'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)