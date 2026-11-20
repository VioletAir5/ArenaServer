add_executable(arena_metrics_tests RegistryTest.cpp)
target_link_libraries(arena_metrics_tests PRIVATE
    arena_shared GTest::gtest_main)
target_compile_options(arena_metrics_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_metrics_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
set(metrics_xml "${CMAKE_CURRENT_BINARY_DIR}/service-metrics.xml")
add_test(NAME ServiceMetricsCpp COMMAND arena_metrics_tests
    "--gtest_output=xml:${metrics_xml}")
set_tests_properties(ServiceMetricsCpp PROPERTIES TIMEOUT 20
    FIXTURES_SETUP service_metrics_cpp_xml LABELS "unit;metrics")

if(ARENA_ENABLE_RPC_TESTS)
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    set(metrics_python "${Python3_EXECUTABLE}")
    if(ARENA_RUNTIME_TEST_PYTHON)
        set(metrics_python "${ARENA_RUNTIME_TEST_PYTHON}")
    endif()
    add_test(NAME ServiceMetricsPython COMMAND "${metrics_python}" -B
        "${CMAKE_CURRENT_SOURCE_DIR}/../runtime/MetricsTest.py"
        --repository-root "${PROJECT_SOURCE_DIR}"
        --descriptor "${PROJECT_BINARY_DIR}/shared/generated/rpc.desc"
        --report "${CMAKE_CURRENT_BINARY_DIR}/service-metrics-python.json")
    set_tests_properties(ServiceMetricsPython PROPERTIES TIMEOUT 30
        LABELS "unit;metrics;rpc")
endif()
