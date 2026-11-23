# Configures the ArenaServer build and its implemented service targets.
cmake_minimum_required(VERSION 3.23)

project(ArenaServer)

set(CMAKE_CXX_STANDARD 23)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# Keep undefined-behavior checks by default. The TSan preset runs
# separately because UBSan vptr probes race inside the installed runtime.
option(ARENA_ENABLE_UBSAN "Enable undefined-behavior sanitizer" ON)

option(ARENA_USE_HEADER_ONLY_SPDLOG
    "Build spdlog with the same instrumentation as ArenaServer" OFF)

option(BUILD_TESTING "Build the ArenaServer test targets" ON)

if(BUILD_TESTING)
    include(FetchContent)

    FetchContent_Declare(
        googletest
        URL https://github.com/google/googletest/archive/03597a01ee50ed33e9dfd640b249b4be3799d395.zip
        DOWNLOAD_EXTRACT_TIMESTAMP TRUE
    )

    set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)

    FetchContent_MakeAvailable(googletest)

    enable_testing()
endif()

# Keep checkout and build paths out of release compiler output.
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU")
    add_compile_options(
        "$<$<CONFIG:Release>:-ffile-prefix-map=${PROJECT_SOURCE_DIR}=/arena/source>"
        "$<$<CONFIG:Release>:-ffile-prefix-map=${PROJECT_BINARY_DIR}=/arena/build>"
    )
endif()

add_subdirectory(shared)
add_subdirectory(domain)
add_subdirectory(services/auth)
add_subdirectory(services/match)
add_subdirectory(services/room)
add_subdirectory(services/lobby)
add_subdirectory(services/gateway)
if(BUILD_TESTING)
    add_subdirectory(tests)
endif()

install(TARGETS ArenaAuth RUNTIME DESTINATION services/auth COMPONENT Runtime)
install(TARGETS ArenaLobby RUNTIME DESTINATION services/lobby COMPONENT Runtime)
install(TARGETS ArenaRoom RUNTIME DESTINATION services/room/worker COMPONENT Runtime)
install(TARGETS ArenaServer RUNTIME DESTINATION services/gateway/app COMPONENT Runtime)
install(FILES "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        DESTINATION shared/generated COMPONENT Runtime)
