add_executable(arena_rpc_client_tests RpcClientTest.cpp)
target_link_libraries(arena_rpc_client_tests PRIVATE arena_shared GTest::gtest_main)
target_compile_options(arena_rpc_client_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_rpc_client_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
include(GoogleTest)
gtest_discover_tests(arena_rpc_client_tests)
option(ARENA_ENABLE_RPC_TESTS "Run internal RPC integration tests" OFF)
set(ARENA_RUNTIME_TEST_PYTHON "" CACHE FILEPATH "Python with shared/runtime requirements installed")
if(ARENA_ENABLE_RPC_TESTS)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    set(rpc_python "${Python3_EXECUTABLE}")
    if(ARENA_RUNTIME_TEST_PYTHON)
        set(rpc_python "${ARENA_RUNTIME_TEST_PYTHON}")
    endif()
    execute_process(COMMAND "${rpc_python}" -c
        "import google.protobuf; assert google.protobuf.__version__ == '5.29.5'"
        RESULT_VARIABLE rpc_driver_status ERROR_VARIABLE rpc_driver_error)
    if(NOT rpc_driver_status STREQUAL "0")
        message(FATAL_ERROR "Install shared/runtime/requirements.txt and set ARENA_RUNTIME_TEST_PYTHON. ${rpc_driver_error}")
    endif()
    add_test(NAME InternalRpcBoundary COMMAND "${rpc_python}"
        "${CMAKE_CURRENT_SOURCE_DIR}/RpcTest.py"
        --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --report "${CMAKE_CURRENT_BINARY_DIR}/rpc-report.json")
    set_tests_properties(InternalRpcBoundary PROPERTIES TIMEOUT 60 LABELS "integration;rpc")
    add_test(NAME ServiceRpcMetadata COMMAND "${rpc_python}"
        "${CMAKE_CURRENT_SOURCE_DIR}/ServiceMetadataTest.py"
        --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --report "${CMAKE_CURRENT_BINARY_DIR}/service-metadata-report.json")
    set_tests_properties(ServiceRpcMetadata PROPERTIES TIMEOUT 45 LABELS "integration;rpc;contract")
endif()

add_executable(arena_storage_probe StorageProbe.cpp)
target_link_libraries(arena_storage_probe PRIVATE arena_shared)
target_link_options(arena_storage_probe PRIVATE $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)

add_executable(arena_rpc_server_tests RpcServerTest.cpp)
target_link_libraries(arena_rpc_server_tests PRIVATE arena_shared GTest::gtest_main)
target_compile_options(arena_rpc_server_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_rpc_server_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
gtest_discover_tests(arena_rpc_server_tests)

# One full C++ run produces the independently checked trace witness.
add_executable(arena_rpc_trace_tests RpcTraceTest.cpp)
target_link_libraries(arena_rpc_trace_tests PRIVATE
    arena_shared GTest::gtest_main)
target_compile_options(arena_rpc_trace_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_rpc_trace_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
set(rpc_trace_xml "${CMAKE_CURRENT_BINARY_DIR}/rpc-trace.xml")
add_test(NAME RpcTraceCpp COMMAND arena_rpc_trace_tests
    "--gtest_output=xml:${rpc_trace_xml}")
set_tests_properties(RpcTraceCpp PROPERTIES TIMEOUT 30
    FIXTURES_SETUP rpc_trace_xml LABELS "unit;rpc;logging")
if(ARENA_ENABLE_RPC_TESTS)
    add_test(NAME RpcTracePython COMMAND "${rpc_python}"
        "${CMAKE_CURRENT_SOURCE_DIR}/RpcDiagnosticsTest.py"
        --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --cpp-xml "${rpc_trace_xml}"
        --report "${CMAKE_CURRENT_BINARY_DIR}/rpc-diagnostics-report.json")
    set_tests_properties(RpcTracePython PROPERTIES TIMEOUT 45
        FIXTURES_REQUIRED rpc_trace_xml LABELS "integration;rpc;logging")
endif()

# This target does not inherit arena_tests' production executable dependencies.
add_executable(arena_rpc_business_trace_probe EXCLUDE_FROM_ALL BusinessTraceProbe.cpp)
target_link_libraries(arena_rpc_business_trace_probe PRIVATE
    arena_gateway arena_lobby_service arena_room_worker)
target_compile_options(arena_rpc_business_trace_probe PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_rpc_business_trace_probe PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
option(ARENA_ENABLE_BUSINESS_TRACE_TESTS "Run actual Gateway/Lobby to private-PG Storage trace fixture" OFF)
set(ARENA_BUSINESS_TRACE_POSTGRES_LIB "" CACHE PATH "Optional relocated PostgreSQL runtime library directory")
if(ARENA_ENABLE_BUSINESS_TRACE_TESTS)
    if(NOT UNIX OR NOT ARENA_ENABLE_RPC_TESTS OR NOT ARENA_ENABLE_POSTGRES_TESTS)
        message(FATAL_ERROR "Business trace fixture requires Linux/WSL, ARENA_ENABLE_RPC_TESTS and ARENA_ENABLE_POSTGRES_TESTS")
    endif()
    set(business_trace_python "${rpc_python}")
    if(ARENA_POSTGRES_TEST_PYTHON)
        set(business_trace_python "${ARENA_POSTGRES_TEST_PYTHON}")
    endif()
    set(business_trace_args --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --probe "$<TARGET_FILE:arena_rpc_business_trace_probe>"
        --pg-bin "${ARENA_POSTGRES_BIN}"
        --out-root "${CMAKE_CURRENT_BINARY_DIR}/business-trace-runs")
    if(ARENA_POSTGRES_SHARE)
        list(APPEND business_trace_args --pg-share "${ARENA_POSTGRES_SHARE}")
    endif()
    if(ARENA_BUSINESS_TRACE_POSTGRES_LIB)
        list(APPEND business_trace_args --pg-lib "${ARENA_BUSINESS_TRACE_POSTGRES_LIB}")
    endif()
    add_test(NAME BusinessRpcTrace COMMAND "${business_trace_python}"
        "${CMAKE_CURRENT_SOURCE_DIR}/BusinessTraceIntegrationTest.py" ${business_trace_args})
    set_tests_properties(BusinessRpcTrace PROPERTIES TIMEOUT 420 RUN_SERIAL TRUE
        LABELS "integration;rpc;logging;storage;postgresql")
endif()
