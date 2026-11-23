add_library(arena_lobby_contract INTERFACE)
target_include_directories(arena_lobby_contract INTERFACE
    ${CMAKE_CURRENT_SOURCE_DIR}/api/include)
target_link_libraries(arena_lobby_contract INTERFACE arena_domain)

add_library(arena_lobby_auth src/AuthClient.cpp)
target_include_directories(arena_lobby_auth PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(arena_lobby_auth PUBLIC arena_shared)
target_compile_options(arena_lobby_auth PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_core
    src/OnlineRegistry.cpp
    src/RoomService.cpp
    src/MatchmakingService.cpp)
target_include_directories(arena_lobby_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(arena_lobby_core PUBLIC
    arena_lobby_contract arena_shared arena_auth arena_match arena_room arena_room_wire arena_spdlog)
target_compile_options(arena_lobby_core PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

target_sources(arena_lobby_core PRIVATE src/Protocol.cpp src/RoomSnapshotSync.cpp src/RoomChat.cpp src/ActivityConfig.cpp)

find_package(Protobuf REQUIRED)
set(lobby_proto_out "${CMAKE_CURRENT_BINARY_DIR}/generated")
add_custom_command(
    OUTPUT "${lobby_proto_out}/lobby_state.pb.cc" "${lobby_proto_out}/lobby_state.pb.h"
           "${lobby_proto_out}/authority_meta.pb.cc" "${lobby_proto_out}/authority_meta.pb.h"
           "${lobby_proto_out}/lobby-private.desc"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${lobby_proto_out}"
    COMMAND ${Protobuf_PROTOC_EXECUTABLE} --experimental_allow_proto3_optional --cpp_out "${lobby_proto_out}"
        --descriptor_set_out "${lobby_proto_out}/lobby-private.desc"
        --proto_path "${CMAKE_CURRENT_SOURCE_DIR}/proto"
        "${CMAKE_CURRENT_SOURCE_DIR}/proto/lobby_state.proto"
        "${CMAKE_CURRENT_SOURCE_DIR}/proto/authority_meta.proto"
    DEPENDS proto/lobby_state.proto proto/authority_meta.proto VERBATIM)
add_library(arena_lobby_codec src/AuthorityCodec.cpp
    "${lobby_proto_out}/lobby_state.pb.cc" "${lobby_proto_out}/authority_meta.pb.cc")
target_include_directories(arena_lobby_codec PUBLIC "${lobby_proto_out}")
target_link_libraries(arena_lobby_codec PUBLIC arena_lobby_core protobuf::libprotobuf)
target_compile_options(arena_lobby_codec PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_storage src/StorageClient.cpp)
target_include_directories(arena_lobby_storage PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(arena_lobby_storage PUBLIC arena_shared)
target_compile_options(arena_lobby_storage PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_replay src/ReplayArchive.cpp)
target_link_libraries(arena_lobby_replay PUBLIC arena_lobby_codec arena_shared arena_room_wire)
target_compile_options(arena_lobby_replay PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_authority src/LobbyAuthority.cpp src/RoomIngress.cpp)
target_link_libraries(arena_lobby_authority PUBLIC arena_lobby_replay arena_lobby_migration arena_lobby_legacy_room_import arena_room_wire)
target_compile_options(arena_lobby_authority PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_service
    src/LobbyRpcHandlers.cpp
    src/LobbyService.cpp
    src/RoomInputSignals.cpp
)
target_link_libraries(arena_lobby_service PUBLIC arena_lobby_authority arena_lobby_auth arena_lobby_storage arena_lobby_room_coordinator arena_room_query)
target_compile_options(arena_lobby_service PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_executable(ArenaLobby app/main.cpp
    app/RoomInputMultiplexListener.cpp
    app/NormalAckOperations.cpp app/NormalAckOperationsServer.cpp
    app/HotOfferOperations.cpp)
target_link_libraries(ArenaLobby PRIVATE arena_lobby_service)
target_compile_options(ArenaLobby PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(ArenaLobby PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)

add_executable(arena_replay_export tools/ReplayExport.cpp)
target_link_libraries(arena_replay_export PRIVATE arena_lobby_replay)
target_compile_options(arena_replay_export PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_replay_export PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)

find_package(OpenSSL REQUIRED)
add_custom_command(
    OUTPUT "${lobby_proto_out}/activity_admin.pb.cc" "${lobby_proto_out}/activity_admin.pb.h"
    COMMAND ${CMAKE_COMMAND} -E make_directory "${lobby_proto_out}"
    COMMAND ${Protobuf_PROTOC_EXECUTABLE} --cpp_out "${lobby_proto_out}"
        --proto_path "${CMAKE_CURRENT_SOURCE_DIR}/proto" "${CMAKE_CURRENT_SOURCE_DIR}/proto/activity_admin.proto"
    DEPENDS proto/activity_admin.proto VERBATIM)
add_library(arena_lobby_activity_admin src/ActivityAdmin.cpp src/ActivityAdminReply.cpp "${lobby_proto_out}/activity_admin.pb.cc")
target_include_directories(arena_lobby_activity_admin PUBLIC "${lobby_proto_out}")
target_link_libraries(arena_lobby_activity_admin PUBLIC arena_lobby_core protobuf::libprotobuf PRIVATE OpenSSL::Crypto)
target_compile_options(arena_lobby_activity_admin PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_libraries(ArenaLobby PRIVATE arena_lobby_activity_admin)
add_library(arena_lobby_migration src/RoomDirectory.cpp src/RoomMigration.cpp)

target_link_libraries(arena_lobby_migration PUBLIC arena_lobby_codec arena_shared arena_room_wire
    PRIVATE OpenSSL::Crypto)

target_compile_options(arena_lobby_migration PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
add_library(arena_lobby_room_client src/RoomClient.cpp)
target_include_directories(arena_lobby_room_client PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(arena_lobby_room_client PUBLIC arena_room_wire arena_shared)
target_compile_options(arena_lobby_room_client PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_legacy_room_import src/LegacyRoomImport.cpp)
target_link_libraries(arena_lobby_legacy_room_import PUBLIC arena_lobby_codec)
target_compile_options(arena_lobby_legacy_room_import PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_library(arena_lobby_room_coordinator src/RoomCoordinator.cpp)
target_link_libraries(arena_lobby_room_coordinator PUBLIC arena_lobby_authority arena_lobby_room_client arena_lobby_legacy_room_import)
target_compile_options(arena_lobby_room_coordinator PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

# Standalone storage slice; canonical pruning integration is separate.
add_library(arena_lobby_replay_store src/ReplayArchiveStore.cpp)
target_include_directories(arena_lobby_replay_store PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(arena_lobby_replay_store PUBLIC arena_shared PRIVATE OpenSSL::Crypto)
target_compile_options(arena_lobby_replay_store PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_libraries(arena_lobby_migration PUBLIC arena_lobby_replay_store)
target_sources(arena_lobby_replay PRIVATE src/ReplayArchiveView.cpp)
target_link_libraries(arena_lobby_replay PUBLIC arena_lobby_replay_store)
add_library(arena_lobby_replay_archiver src/ReplayArchiver.cpp)
target_link_libraries(arena_lobby_replay_archiver PUBLIC arena_lobby_authority arena_lobby_replay_store)
target_compile_options(arena_lobby_replay_archiver PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_libraries(arena_lobby_service PUBLIC arena_lobby_replay_archiver)
