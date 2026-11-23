include(GoogleTest)

add_executable(arena_verified_session_tests VerifiedSessionTest.cpp)
target_link_libraries(arena_verified_session_tests PRIVATE arena_lobby_core GTest::gtest_main)
target_compile_options(arena_verified_session_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_verified_session_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_verified_session_tests)

add_executable(arena_lobby_auth_tests AuthClientTest.cpp)
target_link_libraries(arena_lobby_auth_tests PRIVATE arena_lobby_auth GTest::gtest_main)
target_compile_options(arena_lobby_auth_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_auth_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_auth_tests)

target_sources(arena_verified_session_tests PRIVATE OnlineRegistryRecoveryTest.cpp RoomSnapshotSyncTest.cpp RoomChatTest.cpp ActivityConfigTest.cpp)

add_executable(arena_room_service_recovery_tests RoomServiceRecoveryTest.cpp)
target_link_libraries(arena_room_service_recovery_tests PRIVATE arena_lobby_core GTest::gtest_main)
target_compile_options(arena_room_service_recovery_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_room_service_recovery_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_room_service_recovery_tests)

add_executable(arena_lobby_codec_tests AuthorityCodecTest.cpp)
target_link_libraries(arena_lobby_codec_tests PRIVATE arena_lobby_codec GTest::gtest_main)
target_compile_options(arena_lobby_codec_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_codec_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_codec_tests)

add_executable(arena_lobby_storage_tests StorageClientTest.cpp)
target_link_libraries(arena_lobby_storage_tests PRIVATE arena_lobby_storage GTest::gtest_main)
target_compile_options(arena_lobby_storage_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_storage_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_storage_tests)

if(ARENA_ENABLE_POSTGRES_TESTS)
    set(lobby_process_python "${Python3_EXECUTABLE}")
    if(ARENA_POSTGRES_TEST_PYTHON)
        set(lobby_process_python "${ARENA_POSTGRES_TEST_PYTHON}")
    endif()
    set(lobby_process_pg_bin "${ARENA_POSTGRES_BIN}")
    if(NOT lobby_process_pg_bin)
        find_program(ARENA_LOBBY_PG_CONFIG pg_config REQUIRED)
        execute_process(COMMAND "${ARENA_LOBBY_PG_CONFIG}" --bindir
            OUTPUT_VARIABLE lobby_process_pg_bin OUTPUT_STRIP_TRAILING_WHITESPACE
            COMMAND_ERROR_IS_FATAL ANY)
    endif()
    set(lobby_process_arguments --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>" --room "$<TARGET_FILE:ArenaRoom>"
        --gateway "$<TARGET_FILE:ArenaServer>"
        --replay "$<TARGET_FILE:arena_replay>" --replay-export "$<TARGET_FILE:arena_replay_export>" --pg-bin "${lobby_process_pg_bin}"
        --report "${CMAKE_CURRENT_BINARY_DIR}/lobby-process-report.json")
    if(ARENA_POSTGRES_SHARE)
        list(APPEND lobby_process_arguments --pg-share "${ARENA_POSTGRES_SHARE}")
    endif()
    set(lobby_process_clock)
    if(TARGET arena_test_clock)
        list(APPEND lobby_process_clock "${lobby_process_python}"
            "${PROJECT_SOURCE_DIR}/tests/shared/clock/RunWithClock.py"
            --clock-shim "$<TARGET_FILE:arena_test_clock>"
            --sanitizer-binary "$<TARGET_FILE:ArenaLobby>" --)
        add_dependencies(ArenaLobby arena_test_clock)
    endif()
    add_test(NAME LobbyProcessAcceptance COMMAND ${lobby_process_clock}
        "${lobby_process_python}" "${CMAKE_CURRENT_SOURCE_DIR}/LobbyProcessIntegrationTest.py"
        ${lobby_process_arguments})
    set_tests_properties(LobbyProcessAcceptance PROPERTIES TIMEOUT 180 RUN_SERIAL TRUE
        LABELS "integration;lobby;rpc;postgresql;process;recovery")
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
        LABELS "integration;room;migration;rpc;postgresql;process;recovery")
    if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
        # The fixture gates real WAL synchronization only in selected test children.
        add_library(arena_room_fsync_fault SHARED support/RoomFsyncFaultShim.c)
        target_compile_features(arena_room_fsync_fault PRIVATE c_std_11)
        target_compile_options(arena_room_fsync_fault PRIVATE -Wall -Wextra -Wpedantic)
        target_link_libraries(arena_room_fsync_fault PRIVATE ${CMAKE_DL_LIBS})
        string(REPLACE "room-migration-process-report.json" "room-migration-fault-report.json"
            room_migration_fault_arguments "${room_migration_process_arguments}")
        add_test(NAME RoomMigrationFaultAcceptance COMMAND ${lobby_process_clock}
            "${lobby_process_python}" "${CMAKE_CURRENT_SOURCE_DIR}/RoomMigrationFaultTest.py"
            ${room_migration_fault_arguments}
            --fsync-shim "$<TARGET_FILE:arena_room_fsync_fault>"
            --total-timeout 600)
        set_tests_properties(RoomMigrationFaultAcceptance PROPERTIES TIMEOUT 680 RUN_SERIAL TRUE
            LABELS "integration;room;migration;fault;rpc;postgresql;process;recovery")
    endif()
endif()

add_executable(arena_lobby_authority_tests LobbyAuthorityTest.cpp)
target_link_libraries(arena_lobby_authority_tests PRIVATE arena_lobby_authority arena_lobby_replay_archiver arena_room_runtime arena_room_wire GTest::gtest_main)
target_compile_options(arena_lobby_authority_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_authority_tests PRIVATE -Wl,--wrap=fdatasync -Wl,--wrap=pread -Wl,--wrap=__pread_chk
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_authority_tests)

add_executable(arena_lobby_service_tests LobbyServiceTest.cpp)
target_link_libraries(arena_lobby_service_tests PRIVATE arena_lobby_service arena_room_worker GTest::gtest_main)
target_compile_options(arena_lobby_service_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_service_tests PRIVATE -Wl,--wrap=fdatasync
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_service_tests)

add_executable(arena_lobby_replay_tests ReplayArchiveTest.cpp)
target_link_libraries(arena_lobby_replay_tests PRIVATE arena_lobby_replay arena_room_runtime GTest::gtest_main)
target_compile_options(arena_lobby_replay_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_replay_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_replay_tests)

if(UNIX)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_test(NAME ServiceSupervisorAcceptance COMMAND "${Python3_EXECUTABLE}"
        "${CMAKE_CURRENT_SOURCE_DIR}/ServiceSupervisorTest.py" --repo-root "${PROJECT_SOURCE_DIR}")
    set_tests_properties(ServiceSupervisorAcceptance PROPERTIES TIMEOUT 90 RUN_SERIAL TRUE
        LABELS "integration;runtime;supervisor;lifecycle")
endif()

if(ARENA_ENABLE_POSTGRES_TESTS)
    set(lobby_restart_arguments --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>" --room "$<TARGET_FILE:ArenaRoom>"
        --gateway "$<TARGET_FILE:ArenaServer>" --pg-bin "${lobby_process_pg_bin}"
        --report "${CMAKE_CURRENT_BINARY_DIR}/service-restart-report.json")
    set(supervised_process_arguments --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>" --room "$<TARGET_FILE:ArenaRoom>"
        --gateway "$<TARGET_FILE:ArenaServer>" --pg-bin "${lobby_process_pg_bin}")
    if(ARENA_POSTGRES_SHARE)
        list(APPEND lobby_restart_arguments --pg-share "${ARENA_POSTGRES_SHARE}")
        list(APPEND supervised_process_arguments --pg-share "${ARENA_POSTGRES_SHARE}")
    endif()
    add_test(NAME ServiceRestartAcceptance COMMAND ${lobby_process_clock}
        "${lobby_process_python}" "${CMAKE_CURRENT_SOURCE_DIR}/ServiceRestartAcceptanceTest.py"
        ${lobby_restart_arguments})
    set_tests_properties(ServiceRestartAcceptance PROPERTIES TIMEOUT 600 RUN_SERIAL TRUE
        LABELS "integration;process;recovery;postgresql;restart")
    # Exercise the production supervisor's explicit environment isolation under
    # the same host clock as its actual service children.
    add_test(NAME SupervisedProcessAcceptance COMMAND "${lobby_process_python}"
        "${CMAKE_CURRENT_SOURCE_DIR}/SupervisedProcessIntegrationTest.py" ${supervised_process_arguments}
        --report "${CMAKE_CURRENT_BINARY_DIR}/supervised-process-report.json")
    set_tests_properties(SupervisedProcessAcceptance PROPERTIES TIMEOUT 120 RUN_SERIAL TRUE
        LABELS "integration;process;supervisor;postgresql;recovery")

    add_test(NAME SupervisedPlannedRestartAcceptance COMMAND "${lobby_process_python}"
        "${CMAKE_CURRENT_SOURCE_DIR}/SupervisedProcessIntegrationTest.py" ${supervised_process_arguments}
        --planned-restarts
        --report "${CMAKE_CURRENT_BINARY_DIR}/supervised-planned-restart-report.json")
    set_tests_properties(SupervisedPlannedRestartAcceptance PROPERTIES TIMEOUT 120 RUN_SERIAL TRUE
        LABELS "integration;process;supervisor;postgresql;recovery;normal")
endif()

if(ARENA_ENABLE_POSTGRES_TESTS)
    set(service_boundary_arguments --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --auth "$<TARGET_FILE:ArenaAuth>" --lobby "$<TARGET_FILE:ArenaLobby>" --room "$<TARGET_FILE:ArenaRoom>"
        --gateway "$<TARGET_FILE:ArenaServer>" --pg-bin "${lobby_process_pg_bin}"
        --report "${CMAKE_CURRENT_BINARY_DIR}/service-boundary-report.json")
    if(ARENA_POSTGRES_SHARE)
        list(APPEND service_boundary_arguments --pg-share "${ARENA_POSTGRES_SHARE}")
    endif()
    add_test(NAME ServiceBoundaryProcessAcceptance COMMAND ${lobby_process_clock}
        "${lobby_process_python}" "${CMAKE_CURRENT_SOURCE_DIR}/ServiceBoundaryProcessTest.py"
        ${service_boundary_arguments})
    set_tests_properties(ServiceBoundaryProcessAcceptance PROPERTIES TIMEOUT 120 RUN_SERIAL TRUE
        LABELS "integration;process;contract;rpc;postgresql;deadline")
    add_test(NAME RoomSnapshotSyncProcessNormal COMMAND ${lobby_process_clock}
        "${lobby_process_python}" "${CMAKE_CURRENT_SOURCE_DIR}/RoomSnapshotSyncProcessTest.py"
        ${supervised_process_arguments}
        --report "${CMAKE_CURRENT_BINARY_DIR}/room-snapshot-sync-report.json")
    set_tests_properties(RoomSnapshotSyncProcessNormal PROPERTIES TIMEOUT 120 RUN_SERIAL TRUE
        LABELS "integration;process;snapshot;postgresql;normal")
endif()

add_executable(arena_room_aggregate_tests RoomAggregateTest.cpp)
target_link_libraries(arena_room_aggregate_tests PRIVATE arena_lobby_codec GTest::gtest_main)
target_compile_options(arena_room_aggregate_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_room_aggregate_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_room_aggregate_tests)

add_executable(arena_room_migration_tests RoomMigrationTest.cpp)

target_link_libraries(arena_room_migration_tests PRIVATE arena_lobby_migration arena_room_runtime GTest::gtest_main)

target_compile_options(arena_room_migration_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

target_link_options(arena_room_migration_tests PRIVATE -Wl,--wrap=fdatasync
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)

gtest_discover_tests(arena_room_migration_tests)
add_executable(arena_lobby_room_client_tests RoomClientTest.cpp)
target_link_libraries(arena_lobby_room_client_tests PRIVATE arena_lobby_room_client arena_room_worker GTest::gtest_main)
target_compile_options(arena_lobby_room_client_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_room_client_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_room_client_tests)

add_executable(arena_legacy_room_import_tests LegacyRoomImportTest.cpp)
target_link_libraries(arena_legacy_room_import_tests PRIVATE arena_lobby_legacy_room_import
    arena_lobby_core arena_room_runtime GTest::gtest_main)
target_compile_options(arena_legacy_room_import_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_legacy_room_import_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_legacy_room_import_tests)

add_executable(arena_lobby_room_coordinator_tests RoomCoordinatorTest.cpp)
target_link_libraries(arena_lobby_room_coordinator_tests PRIVATE arena_lobby_room_coordinator arena_room_worker GTest::gtest_main)
target_compile_options(arena_lobby_room_coordinator_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_room_coordinator_tests PRIVATE
    -Wl,--wrap=fdatasync
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_room_coordinator_tests)

add_executable(arena_lobby_replay_store_tests ReplayArchiveStoreTest.cpp)
target_link_libraries(arena_lobby_replay_store_tests PRIVATE arena_lobby_replay_store GTest::gtest_main ${CMAKE_DL_LIBS})
target_compile_options(arena_lobby_replay_store_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_replay_store_tests PRIVATE -Wl,--wrap=fdatasync -Wl,--wrap=fsync -Wl,--wrap=renameat2 -Wl,--wrap=_Znwm -rdynamic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_replay_store_tests)
add_executable(arena_room_archive_migration_tests RoomArchiveMigrationTest.cpp)
target_link_libraries(arena_room_archive_migration_tests PRIVATE
    arena_lobby_migration arena_lobby_replay GTest::gtest_main)
target_compile_options(arena_room_archive_migration_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_room_archive_migration_tests PRIVATE -Wl,--wrap=fdatasync
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_room_archive_migration_tests)
add_executable(arena_lobby_archive_view_tests ReplayArchiveViewTest.cpp)
target_link_libraries(arena_lobby_archive_view_tests PRIVATE
    arena_lobby_replay arena_lobby_migration arena_room_runtime GTest::gtest_main ${CMAKE_DL_LIBS})
target_compile_options(arena_lobby_archive_view_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_archive_view_tests PRIVATE -Wl,--wrap=pread -Wl,--wrap=__pread_chk -Wl,--wrap=_Znwm -rdynamic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_archive_view_tests)
add_dependencies(arena_lobby_archive_view_tests arena_replay_export)
target_compile_definitions(arena_lobby_archive_view_tests PRIVATE
    ARENA_REPLAY_EXPORT_PATH="$<TARGET_FILE:arena_replay_export>")
add_executable(arena_capacity_plan_tests RoomCapacityPlanTest.cpp)
target_link_libraries(arena_capacity_plan_tests PRIVATE
    arena_lobby_room_client GTest::gtest_main)
target_compile_options(arena_capacity_plan_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_capacity_plan_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
add_test(NAME RoomCapacityPlanCpp COMMAND arena_capacity_plan_tests)
set_tests_properties(RoomCapacityPlanCpp PROPERTIES TIMEOUT 20 LABELS "unit;lobby;capacity")

# Standalone fixed-cohort tests keep the allocation probe out of other targets.
add_executable(arena_normal_ack_observer_tests NormalAckObserverTest.cpp)
target_link_libraries(arena_normal_ack_observer_tests PRIVATE
    arena_lobby_authority GTest::gtest_main)
target_compile_options(arena_normal_ack_observer_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_normal_ack_observer_tests PRIVATE
    -Wl,--wrap=_Znwm
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_normal_ack_observer_tests)

# Pure fixed-storage HOT classification is independent of process/load acceptance.
add_executable(arena_hot_offer_audit_tests HotOfferAuditTest.cpp)
target_link_libraries(arena_hot_offer_audit_tests PRIVATE
    arena_lobby_authority GTest::gtest_main)
target_compile_options(arena_hot_offer_audit_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_hot_offer_audit_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_hot_offer_audit_tests)

if(UNIX)
    add_test(NAME PublicProcessFixtureUnit COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/PublicProcessFixtureTest.py")
    set_tests_properties(PublicProcessFixtureUnit PROPERTIES TIMEOUT 30
        LABELS "unit;lobby;fixture")
endif()

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(arena_normal_ack_operations_tests NormalAckOperationsTest.cpp
        "${PROJECT_SOURCE_DIR}/services/lobby/app/NormalAckOperations.cpp")
    target_link_libraries(arena_normal_ack_operations_tests PRIVATE
        arena_lobby_service GTest::gtest_main)
    target_compile_options(arena_normal_ack_operations_tests PRIVATE
        -Wall -Wextra -Wpedantic
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
    target_link_options(arena_normal_ack_operations_tests PRIVATE
        -Wl,--wrap=write -Wl,--wrap=fsync -Wl,--wrap=close -Wl,--wrap=renameat2
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
    gtest_discover_tests(arena_normal_ack_operations_tests)
endif()

add_executable(arena_public_hot_wire_tests PublicHotWireTest.cpp support/PublicHotWire.cpp)
target_link_libraries(arena_public_hot_wire_tests PRIVATE arena_shared GTest::gtest_main)
target_compile_options(arena_public_hot_wire_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_public_hot_wire_tests PRIVATE
    -Wl,--wrap=_Znwm
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_public_hot_wire_tests)

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    add_executable(arena_normal_ack_operations_server_tests NormalAckOperationsServerTest.cpp
        "${PROJECT_SOURCE_DIR}/services/lobby/app/NormalAckOperationsServer.cpp"
        "${PROJECT_SOURCE_DIR}/services/lobby/app/NormalAckOperations.cpp"
        "${PROJECT_SOURCE_DIR}/services/lobby/app/HotOfferOperations.cpp")
    target_link_libraries(arena_normal_ack_operations_server_tests PRIVATE
        arena_lobby_service GTest::gtest_main)
    target_compile_options(arena_normal_ack_operations_server_tests PRIVATE
        -Wall -Wextra -Wpedantic
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
    target_link_options(arena_normal_ack_operations_server_tests PRIVATE
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
    gtest_discover_tests(arena_normal_ack_operations_server_tests)
endif()

if(UNIX)
    add_test(NAME PublicCohortUnit COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/PublicCohortTest.py")
    set_tests_properties(PublicCohortUnit PROPERTIES TIMEOUT 45 RUN_SERIAL TRUE
        LABELS "unit;lobby;public-cohort")
endif()

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(Threads REQUIRED)
    add_executable(arena_public_hot_producer PublicHotProducerMain.cpp
        support/PublicHotProducer.cpp support/PublicHotWire.cpp)
    target_link_libraries(arena_public_hot_producer PRIVATE Threads::Threads)
    target_compile_options(arena_public_hot_producer PRIVATE
        -Wall -Wextra -Wpedantic
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
    target_link_options(arena_public_hot_producer PRIVATE
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
    add_executable(arena_public_hot_producer_tests PublicHotProducerTest.cpp
        support/PublicHotProducer.cpp support/PublicHotWire.cpp)
    target_link_libraries(arena_public_hot_producer_tests PRIVATE
        GTest::gtest_main Threads::Threads)
    target_compile_options(arena_public_hot_producer_tests PRIVATE
        -Wall -Wextra -Wpedantic
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
    target_link_options(arena_public_hot_producer_tests PRIVATE -Wl,--wrap=send
        $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
    gtest_discover_tests(arena_public_hot_producer_tests)
endif()

if(UNIX)
    add_test(NAME PublicProducerControlUnit COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/PublicProducerControlTest.py")
    set_tests_properties(PublicProducerControlUnit PROPERTIES TIMEOUT 45 RUN_SERIAL TRUE
        LABELS "unit;lobby;public-producer")
endif()

add_executable(arena_hot_offer_service_tests HotOfferServiceTest.cpp)
target_link_libraries(arena_hot_offer_service_tests PRIVATE
    arena_lobby_service arena_room_worker GTest::gtest_main)
target_compile_options(arena_hot_offer_service_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_hot_offer_service_tests PRIVATE -Wl,--wrap=fdatasync
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_hot_offer_service_tests)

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
endif()

if(UNIX)
    add_test(NAME PublicFairnessControllerUnit COMMAND "${Python3_EXECUTABLE}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/PublicFairnessControllerTest.py")
    set_tests_properties(PublicFairnessControllerUnit PROPERTIES TIMEOUT 45 RUN_SERIAL TRUE
        LABELS "unit;lobby;public-fairness")
endif()

add_executable(arena_lobby_activity_admin_tests ActivityAdminTest.cpp)
target_link_libraries(arena_lobby_activity_admin_tests PRIVATE arena_lobby_activity_admin GTest::gtest_main)
target_compile_options(arena_lobby_activity_admin_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_lobby_activity_admin_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_lobby_activity_admin_tests)
