if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_test(NAME ubuntu_setup
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_SOURCE_DIR}/tools/test_setup_ubuntu.py")
    if(TACOS_PREVIEW_WM AND TACOS_XVFB_RUN)
        add_test(NAME map_clients_server_x11
            COMMAND "${TACOS_XVFB_RUN}" -a -s "-screen 0 2048x800x24 -nolisten tcp"
                "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/map_clients_x11.py"
                "${CMAKE_BINARY_DIR}" "${TACOS_PREVIEW_WM}")
        set_tests_properties(map_clients_server_x11 PROPERTIES ENVIRONMENT "LC_ALL=C" TIMEOUT 60 LABELS "linux;system")
    endif()
    add_test(NAME server_launcher
        COMMAND "${CMAKE_COMMAND}" -E env "TACOS_BUILD_DIR=${CMAKE_BINARY_DIR}"
            "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_server_launcher.py")
    set_tests_properties(server_launcher PROPERTIES TIMEOUT 90 LABELS "linux;system")

    add_test(NAME map_tc_client_e2e
        COMMAND "${CMAKE_COMMAND}" -E env
            "TACOS_TACC=${TACOS_TACC}"
            "TACOS_TACVM=$<TARGET_FILE:tacvm>"
            "TACOS_CAMERA_HELPER=${CMAKE_BINARY_DIR}/runtime/tests/camera/marker-detect"
            "GOWORK=off" "GOPROXY=off" "GOSUMDB=off" "GOTOOLCHAIN=local"
            "${TACOS_GO_EXECUTABLE}" test -mod=readonly -tags server_e2e -race
            -count=1 -v -timeout 3m -run "^TestMapTcClientE2E$" .)
    set_tests_properties(map_tc_client_e2e PROPERTIES
        WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
        TIMEOUT 210
        LABELS "linux;map;tc")
    add_test(NAME tactical_system_e2e
        COMMAND "${CMAKE_COMMAND}" -E env
            "TACOS_TACC=${TACOS_TACC}"
            "TACOS_TACVM=$<TARGET_FILE:tacvm>"
            "TACOS_CAMERA_HELPER=${CMAKE_BINARY_DIR}/runtime/tests/camera/marker-detect"
            "GOWORK=off" "GOPROXY=off" "GOSUMDB=off" "GOTOOLCHAIN=local"
            "${TACOS_GO_EXECUTABLE}" test -mod=readonly -tags server_e2e -race
            -count=1 -v -timeout 3m -run "^TestTacticalE2E$" .)
    set_tests_properties(tactical_system_e2e PROPERTIES
        WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
        TIMEOUT 210
        LABELS "linux;system;tc")
endif()
