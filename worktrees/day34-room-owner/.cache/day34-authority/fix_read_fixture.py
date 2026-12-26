from pathlib import Path
p=Path('tests/lobby/LobbyServiceTest.cpp'); s=p.read_text(); start=s.index('CommittedReadsCannotRenewExpiredTransportOrJwt'); end=s.index('CommittedSnapshotsConvergeAfterJoinLeaveAndRejoin',start); part=s[start:end]; part=part.replace('        h.config.authority.autoTicks = false;\n        h.config.transportLease = 150ms;','        h.config.transportLease = 150ms;',1); old='''        query.mutable_message()->mutable_room_snapshot_request();
        const auto before = h.service->stats().committedRevision;
        now += 100ms;'''; new='''        query.mutable_message()->mutable_room_snapshot_request();
        const auto seeded = h.execute(query);
        ASSERT_TRUE(seeded);
        ASSERT_TRUE(seeded->message().has_room_snapshot_response());
        ASSERT_EQ(seeded->message().room_snapshot_response().state().players_size(), 1);
        h.config.authority.autoTicks = false;
        h.restart();
        h.pump(150ms);
        const auto before = h.service->stats().committedRevision;
        now += 100ms;'''; assert old in part; part=part.replace(old,new,1); s=s[:start]+part+s[end:]; p.write_text(s)