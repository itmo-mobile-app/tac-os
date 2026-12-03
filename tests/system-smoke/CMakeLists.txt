if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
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
