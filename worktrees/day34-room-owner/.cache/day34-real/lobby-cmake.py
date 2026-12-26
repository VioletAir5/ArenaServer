from pathlib import Path
p=Path('services/lobby/src/LobbyService.cpp');s=p.read_text()
s=s.replace('*result.state','result->state').replace('!*result.roomId','!result->roomId').replace('*result.active','result->active')
s=s.replace('''                    encodeTicket(
                        *replay,''','''                    if (replay->state==service::match::TicketState::Matched && !replay->roomId)
                    {capture(std::unexpected(replay->active?wire::ERR_UNAVAILABLE:wire::ERR_BUSINESS_FAILURE));return;}
                    encodeTicket(
                        *replay,''')
p.write_text(s)
p=Path('services/lobby/CMakeLists.txt');s=p.read_text()
s=s.replace('arena_auth arena_match arena_room spdlog::spdlog','arena_auth arena_match arena_room arena_room_wire spdlog::spdlog')
s=s.replace('arena_lobby_replay PUBLIC arena_lobby_codec arena_shared)','arena_lobby_replay PUBLIC arena_lobby_codec arena_shared arena_room_wire)')
s=s.replace('arena_lobby_authority PUBLIC arena_lobby_replay)','arena_lobby_authority PUBLIC arena_lobby_replay arena_lobby_migration arena_lobby_legacy_room_import arena_room_wire)')
s=s.replace('arena_lobby_service PUBLIC arena_lobby_authority arena_lobby_auth arena_lobby_storage)','arena_lobby_service PUBLIC arena_lobby_authority arena_lobby_auth arena_lobby_storage arena_lobby_room_coordinator)')
s+='''
add_library(arena_lobby_room_coordinator src/RoomCoordinator.cpp)
target_link_libraries(arena_lobby_room_coordinator PUBLIC arena_lobby_authority arena_lobby_room_client arena_lobby_legacy_room_import)
target_compile_options(arena_lobby_room_coordinator PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
'''
p.write_text(s)
p=Path('tests/lobby/CMakeLists.txt');s=p.read_text()
s=s.replace('arena_lobby_authority_tests PRIVATE arena_lobby_authority GTest::gtest_main','arena_lobby_authority_tests PRIVATE arena_lobby_authority arena_room_runtime arena_room_wire GTest::gtest_main')
# Add process binaries to each shared argument set, not Python direct defaults.
s=s.replace('--auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>"','--auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>" --room "$<TARGET_FILE:ArenaRoom>"')
p.write_text(s)
for name in ['tests/storage/CMakeLists.txt','tests/runtime/CMakeLists.txt','tests/room/CMakeLists.txt','tests/gateway/net/CMakeLists.txt']:
 p=Path(name);s=p.read_text()
 # Cover all process fixture argument sets carrying Lobby.
 s=s.replace('--lobby "$<TARGET_FILE:ArenaLobby>"','--lobby "$<TARGET_FILE:ArenaLobby>" --room "$<TARGET_FILE:ArenaRoom>"')
 p.write_text(s)
print('CMake dependencies and real process Room arguments added')