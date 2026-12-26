cmake_minimum_required(VERSION 3.23)
project(Day35CapacityFormal LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(ARENA_ENABLE_UBSAN OFF CACHE BOOL "" FORCE)
set(FETCHCONTENT_SOURCE_DIR_GOOGLETEST "/home/wzt/ArenaServer/build/_deps/googletest-src" CACHE PATH "" FORCE)
set(FETCHCONTENT_FULLY_DISCONNECTED ON CACHE BOOL "" FORCE)
add_subdirectory("/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness" arena EXCLUDE_FROM_ALL)
add_executable(managed-entry "../managed-hot-entry.cpp")
target_compile_definitions(managed-entry PRIVATE ARENA_FORMAL_ENTRY=1)
target_include_directories(managed-entry PRIVATE
    "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/services/lobby/src"
    "/home/wzt/ArenaServer/.cache/worktrees/day35-room-fairness/.cache/day35-observability/due-cohort-collector")
target_link_libraries(managed-entry PRIVATE
    arena_room_worker arena_lobby_auth arena_lobby_storage
    arena_lobby_room_coordinator arena_lobby_replay_archiver)
target_compile_options(managed-entry PRIVATE -Wall -Wextra -Wpedantic)
target_link_options(managed-entry PRIVATE -no-pie "-Wl,-Map=${CMAKE_BINARY_DIR}/managed.map")
