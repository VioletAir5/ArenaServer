add_executable(arena_logging_tests StructuredLogTest.cpp)
target_link_libraries(arena_logging_tests PRIVATE arena_logging GTest::gtest_main)
target_compile_options(arena_logging_tests PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_logging_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
find_package(Python3 REQUIRED COMPONENTS Interpreter)
set(logging_xml "${CMAKE_CURRENT_BINARY_DIR}/structured-log.xml")
add_test(NAME StructuredLogCpp COMMAND arena_logging_tests
    "--gtest_output=xml:${logging_xml}")
set_tests_properties(StructuredLogCpp PROPERTIES TIMEOUT 20
    FIXTURES_SETUP structured_log_xml LABELS "unit;logging")
add_test(NAME StructuredLogSchema COMMAND "${Python3_EXECUTABLE}"
    "${CMAKE_CURRENT_SOURCE_DIR}/StructuredLogSchemaTest.py"
    --repository-root "${PROJECT_SOURCE_DIR}" --xml "${logging_xml}"
    --report "${CMAKE_CURRENT_BINARY_DIR}/structured-log-report.json")
set_tests_properties(StructuredLogSchema PROPERTIES TIMEOUT 20
    FIXTURES_REQUIRED structured_log_xml LABELS "unit;logging;contract")

add_executable(arena_logging_sink_tests UnixDatagramSinkTest.cpp)
target_link_libraries(arena_logging_sink_tests PRIVATE
    arena_shared GTest::gtest_main)
target_compile_options(arena_logging_sink_tests PRIVATE
    -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_logging_sink_tests PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined> -no-pie)
add_test(NAME StructuredLogUnixDatagram COMMAND arena_logging_sink_tests)
set_tests_properties(StructuredLogUnixDatagram PROPERTIES
    TIMEOUT 20 LABELS "unit;logging;transport")

add_test(NAME ProcessStructuredLogPython COMMAND "${Python3_EXECUTABLE}"
    "${CMAKE_CURRENT_SOURCE_DIR}/ProcessStructuredLogTest.py"
    --repository-root "${PROJECT_SOURCE_DIR}"
    --report "${CMAKE_CURRENT_BINARY_DIR}/process-structured-log-report.json")
set_tests_properties(ProcessStructuredLogPython PROPERTIES
    TIMEOUT 20 LABELS "unit;logging;transport")
