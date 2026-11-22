find_package(Threads REQUIRED)
add_executable(arena_domain_tests LifecycleTest.cpp)
target_link_libraries(arena_domain_tests PRIVATE
    arena_domain
    GTest::gtest_main
    Threads::Threads
)
target_compile_options(arena_domain_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>
)
target_link_options(arena_domain_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>
    -no-pie
)
include(GoogleTest)
gtest_discover_tests(arena_domain_tests)

# This opt-in target runs the model tests without starting transport hosts.
add_executable(arena_domain_policy_tests EXCLUDE_FROM_ALL
    ../match/MatchQueueTest.cpp
    ../auth/OnlineRegistryTest.cpp
)
target_link_libraries(arena_domain_policy_tests PRIVATE
    arena_match
    arena_lobby_core
    GTest::gtest_main
)
target_compile_options(arena_domain_policy_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>
)
target_link_options(arena_domain_policy_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>
    -no-pie
)

add_custom_target(arena_deterministic_domain_tests)
add_dependencies(arena_deterministic_domain_tests
    arena_domain_tests
    arena_domain_policy_tests
    arena_match_recovery_tests
    arena_room_runtime_tests
)
