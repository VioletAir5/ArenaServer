from pathlib import Path
p=Path('tests/lobby/CMakeLists.txt');s=p.read_text()
s=s.replace('target_link_options(arena_lobby_service_tests PRIVATE\n','target_link_options(arena_lobby_service_tests PRIVATE -Wl,--wrap=fdatasync\n')
if 'add_executable(arena_lobby_room_coordinator_tests' not in s:
 s+='''
add_executable(arena_lobby_room_coordinator_tests RoomCoordinatorTest.cpp)
target_link_libraries(arena_lobby_room_coordinator_tests PRIVATE arena_lobby_room_coordinator arena_room_worker GTest::gtest_main)
target_compile_options(arena_lobby_room_coordinator_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_room_coordinator_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_room_coordinator_tests)
'''
p.write_text(s)
print('real coordinator tests target and service fdatasync barrier linked')