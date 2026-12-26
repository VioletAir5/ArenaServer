cmake_minimum_required(VERSION 3.23)
project(ArenaInputLogFocused LANGUAGES CXX)
set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
add_subdirectory("/home/wzt/ArenaServer/.cache/worktrees/day37-overload-log-volume" arena EXCLUDE_FROM_ALL)
add_executable(arena_input_log_focused
    "/home/wzt/ArenaServer/.cache/worktrees/day37-overload-log-volume/tests/gateway/net/RoomInputLogTest.cpp"
    "/home/wzt/ArenaServer/.cache/worktrees/day37-overload-log-volume/tests/gateway/net/MessageDispatchTest.cpp")
target_link_libraries(arena_input_log_focused PRIVATE arena_gateway GTest::gtest_main)
target_compile_options(arena_input_log_focused PRIVATE -Wall -Wextra -Wpedantic)
target_link_options(arena_input_log_focused PRIVATE -no-pie)
