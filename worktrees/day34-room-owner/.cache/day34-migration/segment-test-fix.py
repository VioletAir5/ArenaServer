from pathlib import Path
p=Path('tests/lobby/RoomMigrationTest.cpp')
s=p.read_text()
a='''            const auto encoded = roomWire::encodeTick(
                *proposal->replay
            );'''
if a not in s:
    print('no exact encoded stanza'); print(s[s.index('if (proposal->replay)'):s.index('if (proposal->replay)')+400]); raise SystemExit(1)
b='''            const auto encoded = roomWire::encodeReplayLog(
                {live->policy.actor, live->actor, {*proposal->replay}}
            );'''
s=s.replace(a,b,1)
a='''            const auto record = roomWire::decodeTick(
                extent.payload()
            );
            ASSERT_TRUE(record);
            EXPECT_EQ(record->tick, ++extents);
            EXPECT_EQ(extent.first_tick(), record->tick);
            EXPECT_EQ(extent.last_tick(), record->tick);'''
b='''            const auto segment = roomWire::decodeReplayLog(extent.payload());
            ASSERT_TRUE(segment);
            ASSERT_EQ(segment->ticks.size(), 1u);
            const auto& record = segment->ticks.front();
            EXPECT_EQ(record.tick, ++extents);
            EXPECT_EQ(extent.first_tick(), record.tick);
            EXPECT_EQ(extent.last_tick(), record.tick);
            EXPECT_EQ(segment->checkpoint.tick + 1, record.tick);'''
assert s.count(a)==1
s=s.replace(a,b)
p.write_text(s)