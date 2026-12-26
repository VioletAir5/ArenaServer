from pathlib import Path
import subprocess,json
root=Path('/home/wzt/ArenaServer/.cache/worktrees/day34-room-owner')
matches=subprocess.check_output(['git','grep','-l','DurableStateStore'],cwd=root,text=True).splitlines()
changed=[]
for relative in matches:
    p=root/relative
    if p.suffix not in ('.h','.cpp','.py'):continue
    s=p.read_text().replace('lobby/DurableStateStore.h','persistence/AtomicJournal.h').replace('DurableStateStore','AtomicJournal')
    if relative in ('services/lobby/include/lobby/LobbyAuthority.h','services/lobby/include/lobby/ReplayArchive.h','services/lobby/include/lobby/RoomDirectory.h','services/lobby/include/lobby/RoomMigration.h'):
        marker='namespace service::lobby\n{';assert marker in s
        s=s.replace(marker,marker+'\nusing arena::persistence::AtomicJournal;',1)
    if relative in ('services/lobby/include/lobby/DurableStateStore.h','services/lobby/src/DurableStateStore.cpp','tests/lobby/DurableStateStoreTest.cpp'):
        s=s.replace('namespace service::lobby','namespace arena::persistence')
    if relative=='services/lobby/src/DurableStateStore.cpp':
        s=s.replace('invalid or unavailable authority journal','invalid or unavailable atomic journal')
    p.write_text(s);changed.append(relative)
moves={
'services/lobby/include/lobby/DurableStateStore.h':'shared/include/persistence/AtomicJournal.h',
'services/lobby/src/DurableStateStore.cpp':'shared/src/persistence/AtomicJournal.cpp',
'tests/lobby/DurableStateStoreTest.cpp':'tests/shared/persistence/AtomicJournalTest.cpp'}
for source,dest in moves.items():
    a=(root/source).resolve();b=(root/dest).resolve();assert a.is_relative_to(root.resolve()) and b.is_relative_to(root.resolve())
    assert a.is_file() and not b.exists();b.parent.mkdir(parents=True,exist_ok=True);a.rename(b)
p=root/'services/lobby/CMakeLists.txt';s=p.read_text();a=s.index('add_library(arena_lobby_state ');b=s.index('add_library(arena_lobby_auth ',a);s=s[:a]+s[b:];s=s.replace('arena_lobby_state','arena_shared');p.write_text(s)
p=root/'shared/CMakeLists.txt';s=p.read_text();anchor='add_subdirectory(src/os)';assert anchor in s;s=s.replace(anchor,'target_sources(arena_shared PRIVATE src/persistence/AtomicJournal.cpp)\n\n'+anchor);p.write_text(s)
p=root/'tests/lobby/CMakeLists.txt';s=p.read_text();a=s.index('add_executable(arena_lobby_state_tests');b=s.index('include(GoogleTest)',a);s=s[:a]+s[b:];s=s.replace('\ngtest_discover_tests(arena_lobby_state_tests)\n','\n');p.write_text(s)
p=root/'tests/CMakeLists.txt';s=p.read_text();anchor='add_subdirectory(shared/os)';assert anchor in s;s=s.replace(anchor,'add_subdirectory(shared/persistence)\n'+anchor);p.write_text(s)
p=root/'tests/shared/persistence/CMakeLists.txt';assert not p.exists();p.write_text('''add_executable(arena_atomic_journal_tests AtomicJournalTest.cpp)
target_link_libraries(arena_atomic_journal_tests PRIVATE arena_shared GTest::gtest_main)
target_compile_options(arena_atomic_journal_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_atomic_journal_tests PRIVATE
    -Wl,--wrap=fdatasync -Wl,--wrap=renameat -Wl,--wrap=fsync
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
include(GoogleTest)
gtest_discover_tests(arena_atomic_journal_tests)
''')
# The disk magic and filenames intentionally keep the released format.
assert 'ARLOBBY1' in (root/'shared/src/persistence/AtomicJournal.cpp').read_text()
evidence=dict(status='mechanical-move-complete-not-yet-built',moves=moves,changed=changed,oldAliasKept=False,diskFormatChanged=False)
(root/'.cache/day34-real/journal-move.json').write_text(json.dumps(evidence,indent=2)+'\n')
print(json.dumps(evidence))
