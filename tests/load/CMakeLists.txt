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

add_test(NAME BusinessCapacityNormal COMMAND "${Python3_EXECUTABLE}"
    -I -B "${CMAKE_CURRENT_SOURCE_DIR}/BusinessCapacityTest.py")
set_tests_properties(BusinessCapacityNormal PROPERTIES TIMEOUT 10
    LABELS "unit;load;normal")

add_test(NAME BusinessCapacityRunNormal COMMAND "${Python3_EXECUTABLE}"
    -I -B "${CMAKE_CURRENT_SOURCE_DIR}/BusinessCapacityRunTest.py")
set_tests_properties(BusinessCapacityRunNormal PROPERTIES TIMEOUT 10
    LABELS "unit;load;normal")

add_test(NAME BusinessCapacityRecoveryNormal COMMAND "${Python3_EXECUTABLE}"
    -I -B "${CMAKE_CURRENT_SOURCE_DIR}/BusinessCapacityRecoveryTest.py")
set_tests_properties(BusinessCapacityRecoveryNormal PROPERTIES TIMEOUT 10
    LABELS "unit;load;normal")
