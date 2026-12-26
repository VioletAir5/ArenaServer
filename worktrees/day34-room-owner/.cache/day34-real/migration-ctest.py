from pathlib import Path
p=Path('services/lobby/README.md');s=p.read_text()
s=s.replace('''compute room state at durable 50 ms cutoffs. Production `ArenaServer ... handshake` forwards the existing
public envelopes''','''compute room state at durable 50 ms cutoffs. Production `ArenaServer ... handshake`
forwards the existing public envelopes''')
s=s.replace('''disk I/O; orchestration installs committed images and submits isolated proposals. Canonical MMR comes from Storage, not from the public match
request.''','''disk I/O; orchestration installs committed images and submits isolated proposals.
Canonical MMR comes from Storage, not from the public match request.''')
s=s.replace('''writer; no worker owns a second copy of session authority. It freezes clocks once, gathers results and callback effects, then
writes''','''writer; no worker owns a second copy of session authority. Authority freezes clocks
once, gathers results and callback effects, then writes''')
s=s.replace('''Each cutoff reserves mailbox capacity and never exceeds the worker command bound. The complete checkpoint retains room incarnation, roster,''','''Each cutoff reserves mailbox capacity and never exceeds the worker command bound.
The complete checkpoint retains room incarnation, roster,''')
s=s.replace('''outside candidates and returns to the
owner for the final generation check.''','''outside candidates and return to the owner for the final generation check.''')
s=s.replace('''real-socket tests cover them. Full six-process business validation, 1000 distinct
Room migrations, migration P99, delayed old replies, phase crash recovery and
physical cache cleanup remain acceptance work; these results are not implied by
component test success.''','''real-socket tests cover them. A real six-process business journey also verifies
Lobby/Gateway restart, reconnect, PostgreSQL settlement and offline replay. A
single-room diagnostic migration verifies the operator contract and replay, but
does not satisfy the 1000-room gate. The 1000 distinct Room migrations, migration
P99, delayed old replies, phase crash recovery and physical cache cleanup remain
acceptance work; component test success does not establish these results.''')
p.write_text(s)
p=Path('tests/lobby/CMakeLists.txt');s=p.read_text()
anchor='''    set_tests_properties(LobbyProcessAcceptance PROPERTIES TIMEOUT 180 RUN_SERIAL TRUE
        LABELS "integration;lobby;rpc;postgresql;process;recovery")'''
assert anchor in s
s=s.replace(anchor,anchor+'''
    set(room_migration_process_arguments --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>"
        --room "$<TARGET_FILE:ArenaRoom>" --gateway "$<TARGET_FILE:ArenaServer>"
        --replay "$<TARGET_FILE:arena_replay>" --replay-export "$<TARGET_FILE:arena_replay_export>"
        --pg-bin "${lobby_process_pg_bin}"
        --report "${CMAKE_CURRENT_BINARY_DIR}/room-migration-process-report.json")
    if(ARENA_POSTGRES_SHARE)
        list(APPEND room_migration_process_arguments --pg-share "${ARENA_POSTGRES_SHARE}")
    endif()
    add_test(NAME RoomMigrationProcessAcceptance COMMAND ${lobby_process_clock}
        "${lobby_process_python}" "${CMAKE_CURRENT_SOURCE_DIR}/RoomMigrationProcessTest.py"
        ${room_migration_process_arguments})
    set_tests_properties(RoomMigrationProcessAcceptance PROPERTIES TIMEOUT 1400 RUN_SERIAL TRUE
        LABELS "integration;room;migration;rpc;postgresql;process;recovery")''')
p.write_text(s)
print('documented verified six-process scope; registered full 1000-room normal CTest')