from pathlib import Path
root=Path('/home/wzt/ArenaServer')
def edit(name,pairs):
 p=root/name;s=p.read_text()
 for a,b in pairs:
  assert a in s,(name,a)
  s=s.replace(a,b)
 p.write_text(s)
edit('services/gateway/include/net/OnlineRegistry.h',[
 ('arena::domain::SessionId sessionId;\n    bool operator==(const MatchParticipant&)', 'arena::domain::SessionId sessionId;\n    /// Server rating captured by this ticket, never re-read at settlement.\n    std::uint32_t initialMmr{1500};\n    bool operator==(const MatchParticipant&)'),
 ('std::uint64_t roomEpoch;\n    bool operator==(const MatchRoomMember&)', 'std::uint64_t roomEpoch;\n    /// Immutable rating belonging to this allocation cohort.\n    std::uint32_t initialMmr{1500};\n    bool operator==(const MatchRoomMember&)')])
edit('services/gateway/src/net/OnlineRegistry.cpp',[
 ('participants[0].playerId == participants[1].playerId)', 'participants[0].playerId == participants[1].playerId ||\n        participants[0].initialMmr > 10000 || participants[1].initialMmr > 10000)'),
 ('member.sessionId != participants[index].sessionId ||', 'member.sessionId != participants[index].sessionId ||\n                member.initialMmr != participants[index].initialMmr ||'),
 ('entries[0]->snapshot.roomEpoch + 1}', 'entries[0]->snapshot.roomEpoch + 1, participants[0].initialMmr}'),
 ('entries[1]->snapshot.roomEpoch + 1}', 'entries[1]->snapshot.roomEpoch + 1, participants[1].initialMmr}')])
edit('services/gateway/src/net/MatchmakingService.cpp',[
 ('pair.first.sessionId},', 'pair.first.sessionId, pair.first.mmr},'),
 ('pair.second.sessionId}}}', 'pair.second.sessionId, pair.second.mmr}}}')])
edit('tests/auth/OnlineRegistryTest.cpp',[
 ('{{bob->snapshot.playerId, bob->snapshot.sessionId},\n         {alice->snapshot.playerId, alice->snapshot.sessionId}}', '{{bob->snapshot.playerId, bob->snapshot.sessionId, 1480},\n         {alice->snapshot.playerId, alice->snapshot.sessionId, 1440}}'),
 ('EXPECT_EQ(allocated->members[0].roomEpoch, 1U);', 'EXPECT_EQ(allocated->members[0].roomEpoch, 1U);\n    EXPECT_EQ(allocated->members[0].initialMmr, 1440U);\n    EXPECT_EQ(allocated->members[1].initialMmr, 1480U);'),
 ('EXPECT_EQ(retry->members, allocated->members);', 'EXPECT_EQ(retry->members, allocated->members);\n    auto changedRating = reversed;\n    changedRating[0].initialMmr += 1;\n    EXPECT_FALSE(registry->allocateMatch(17, changedRating));\n    auto invalidRating = reversed;\n    invalidRating[0].initialMmr = 10001;\n    EXPECT_FALSE(registry->allocateMatch(17, invalidRating));')])
edit('shared/proto/storage.proto', [('  sint32 final_y = 8;', '  sint32 final_y = 8;\n  sint32 last_dx = 9;\n  sint32 last_dy = 10;')])
edit('services/storage/repositories.py',[
 ('    final_y: int = 0', '    final_y: int = 0\n    last_dx: int = 0\n    last_dy: int = 0'),
 ('        _integer(value.final_y, _INT32_MIN, _INT32_MAX)', '        _integer(value.final_y, _INT32_MIN, _INT32_MAX)\n        _integer(value.last_dx, -1, 1)\n        _integer(value.last_dy, -1, 1)'),
 ('last_input_seq, final_x, final_y FROM arena.match_player', 'last_input_seq, final_x, final_y, last_dx, last_dy FROM arena.match_player'),
 ('"initial_mmr, last_input_seq, final_x, final_y) "\n                               "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)"', '"initial_mmr, last_input_seq, final_x, final_y, last_dx, last_dy) "\n                               "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"'),
 ('member.last_input_seq, member.final_x, member.final_y))', 'member.last_input_seq, member.final_x, member.final_y,\n                                member.last_dx, member.last_dy))')])
edit('services/storage/server.py',[
 ('last_input_seq=p.last_input_seq, final_x=p.final_x, final_y=p.final_y)', 'last_input_seq=p.last_input_seq, final_x=p.final_x, final_y=p.final_y,\n                last_dx=p.last_dx, last_dy=p.last_dy)'),
 ('p.last_input_seq, p.final_x, p.final_y) for p in value.participants)', 'p.last_input_seq, p.final_x, p.final_y, p.last_dx, p.last_dy) for p in value.participants)')])
edit('services/storage/migrate.py', [('(4, "004_runtime_ids"))', '(4, "004_runtime_ids"), (5, "005_result_controls"))'), ('001 through 004', '001 through 005')])
(root/'services/storage/migrations/005_result_controls.up.sql').write_text('''-- Preserve the sequence replay fence together with the last accepted control.
ALTER TABLE arena.match_player
    ADD COLUMN last_dx smallint NOT NULL DEFAULT 0,
    ADD COLUMN last_dy smallint NOT NULL DEFAULT 0,
    ADD CONSTRAINT match_player_control_ck CHECK (last_dx BETWEEN -1 AND 1 AND last_dy BETWEEN -1 AND 1);
''')
(root/'services/storage/migrations/005_result_controls.down.sql').write_text('''ALTER TABLE arena.match_player
    DROP CONSTRAINT match_player_control_ck,
    DROP COLUMN last_dy,
    DROP COLUMN last_dx;
''')