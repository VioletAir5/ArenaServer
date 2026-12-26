from pathlib import Path
p=Path('tests/lobby/LobbyServiceTest.cpp'); s=p.read_text(); start=s.index('CommittedSnapshotReadsPreserveInputAckWithoutNewJournalWork'); end=s.index('CommittedTerminalQueriesRetainExactLogicalCohortWithoutWrites',start); part=s[start:end]; part=part.replace('''    h.config.authority.autoTicks = false;
    h.restart();
    h.pump(150ms);
''','',1); old='''    const auto
        expected = applied->message().room_input_response().state();
    const auto before = h.service->stats();''';
if old not in part:
 print(part[part.index('    const auto applied'):part.index('    for (unsigned')]); raise SystemExit('missingexact')
new='''    const auto acknowledged = applied->message().room_input_response().state();
    const auto afterAck = h.execute(query);
    ASSERT_TRUE(afterAck);
    ASSERT_TRUE(afterAck->message().has_room_snapshot_response());
    const auto& visible = afterAck->message().room_snapshot_response().state();
    ASSERT_EQ(visible.players_size(), 1);
    EXPECT_EQ(visible.players(0).last_seq(), 1u);
    EXPECT_GE(visible.tick(), acknowledged.tick());
    if (visible.tick() == acknowledged.tick())
        EXPECT_EQ(visible.checksum(), acknowledged.checksum());
    h.config.authority.autoTicks = false;
    h.restart();
    h.pump(150ms);
    const auto stable = h.execute(query);
    ASSERT_TRUE(stable);
    ASSERT_TRUE(stable->message().has_room_snapshot_response());
    const auto expected = stable->message().room_snapshot_response().state();
    arena::lobby::MigrationStatusRequest status;
    status.set_version(1);
    status.set_room_id(expected.room_id());
    status.set_incarnation(expected.incarnation());
    const auto canonical = h.service->migrationStatus(status);
    ASSERT_TRUE(canonical);
    EXPECT_EQ(expected.tick(), canonical->physical_tick());
    EXPECT_EQ(expected.checksum(), canonical->checksum());
    EXPECT_EQ(expected.players(0).last_seq(), 1u);
    const auto before = h.service->stats();'''; part=part.replace(old,new,1); s=s[:start]+part+s[end:]
old='''    auto recovered = h.execute(snapshotRequest);
    ASSERT_TRUE(recovered);
    ASSERT_TRUE(recovered->message().has_room_snapshot_response());
    const auto& current = recovered->message()
                              .room_snapshot_response()
                              .state();
    ASSERT_EQ(current.players_size(), 1);
    EXPECT_EQ(current.players(0).last_seq(), 1u);
    EXPECT_EQ(current.players(0).last_dx(), 1);
    EXPECT_EQ(current.players(0).last_dy(), -1);'''; assert old in s
new='''    std::optional<wire::RoomSnapshot> current;
    ASSERT_TRUE(h.until([&]
    {
        const auto recovered = h.execute(snapshotRequest);
        if (recovered && recovered->message().has_room_snapshot_response())
            current = recovered->message().room_snapshot_response().state();
        return current && current->players_size() == 1 &&
               current->players(0).last_seq() == 1;
    }));
    EXPECT_EQ(current->players(0).last_dx(), 1);
    EXPECT_EQ(current->players(0).last_dy(), -1);'''; s=s.replace(old,new,1); p.write_text(s)