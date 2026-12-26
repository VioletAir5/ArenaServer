if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(arena_hot_offer_operations_tests HotOfferOperationsTest.cpp
        "${PROJECT_SOURCE_DIR}/services/lobby/app/HotOfferOperations.cpp"
        "${PROJECT_SOURCE_DIR}/services/lobby/app/NormalAckOperations.cpp"
        "${PROJECT_SOURCE_DIR}/services/lobby/app/NormalAckOperationsServer.cpp")
    target_link_libraries(arena_hot_offer_operations_tests PRIVATE
        arena_lobby_service GTest::gtest_main)
    target_compile_options(arena_hot_offer_operations_tests PRIVATE
        -Wall -Wextra -Wpedantic
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
    target_link_options(arena_hot_offer_operations_tests PRIVATE
        -Wl,--wrap=write -Wl,--wrap=fsync -Wl,--wrap=close -Wl,--wrap=renameat2
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
    gtest_discover_tests(arena_hot_offer_operations_tests)

    # Existing13-case target now needs the separate HOT codec referenced by its Server.
    target_sources(arena_normal_ack_operations_server_tests PRIVATE
        "${PROJECT_SOURCE_DIR}/services/lobby/app/HotOfferOperations.cpp")
endif()
