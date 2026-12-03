find_package(Python3 REQUIRED COMPONENTS Interpreter)

add_test(NAME vision_tc_e2e
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/test_vision.py"
        "${TACOS_TACC}" "$<TARGET_FILE:tacvm>")
set_tests_properties(vision_tc_e2e PROPERTIES TIMEOUT 60 LABELS "analyzer;vision")
