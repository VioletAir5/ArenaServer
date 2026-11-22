find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_test(NAME BusinessLoadNormal COMMAND "${Python3_EXECUTABLE}"
    -I -B "${CMAKE_CURRENT_SOURCE_DIR}/BusinessLoadTest.py"
    --report "${CMAKE_CURRENT_BINARY_DIR}/business-load-normal.json")
set_tests_properties(BusinessLoadNormal PROPERTIES TIMEOUT 10
    LABELS "unit;load;normal")

add_test(NAME BusinessBaselineNormal COMMAND "${Python3_EXECUTABLE}"
    -I -B "${CMAKE_CURRENT_SOURCE_DIR}/BusinessBaselineTest.py")
set_tests_properties(BusinessBaselineNormal PROPERTIES TIMEOUT 10
    LABELS "unit;load;normal")

add_test(NAME PerfFlameReportNormal COMMAND "${Python3_EXECUTABLE}"
    -I -B "${CMAKE_CURRENT_SOURCE_DIR}/PerfFlameReportTest.py")
set_tests_properties(PerfFlameReportNormal PROPERTIES TIMEOUT 10
    LABELS "unit;perf;normal")

add_executable(arena_packet_protobuf_bench
    "../../tools/load/PacketProtobufBenchmark.cpp")
target_link_libraries(arena_packet_protobuf_bench PRIVATE arena_shared)
add_dependencies(arena_packet_protobuf_bench arena_envelope_proto)
target_compile_options(arena_packet_protobuf_bench PRIVATE -Wall -Wextra -Wpedantic
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
target_link_options(arena_packet_protobuf_bench PRIVATE
    $<$<BOOL:${ARENA_ENABLE_UBSAN}>:-fsanitize=undefined>)
add_test(NAME PacketProtobufBenchmarkNormal COMMAND arena_packet_protobuf_bench --check)
set_tests_properties(PacketProtobufBenchmarkNormal PROPERTIES TIMEOUT 10
    LABELS "unit;load;normal")
