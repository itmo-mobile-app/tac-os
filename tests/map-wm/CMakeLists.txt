set(WINDOW_RUNTIME_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/window-manager.tc")
set(WINDOW_RUNTIME_BYTECODE "${CMAKE_CURRENT_BINARY_DIR}/window-manager.bc")

add_custom_command(
    OUTPUT "${WINDOW_RUNTIME_BYTECODE}"
    COMMAND "${TACOS_TACC}" "${WINDOW_RUNTIME_SOURCE}" "${WINDOW_RUNTIME_BYTECODE}"
    DEPENDS "${WINDOW_RUNTIME_SOURCE}"
    COMMENT "Compiling Window Manager .tc integration scenario"
    VERBATIM)

add_custom_target(window_runtime_bytecode
    DEPENDS "${WINDOW_RUNTIME_BYTECODE}")

add_executable(window_runtime_runner runtime_runner.cpp)
target_link_libraries(window_runtime_runner PRIVATE tacos_vm)
add_dependencies(window_runtime_runner window_runtime_bytecode)

add_test(NAME map_wm_e2e
    COMMAND "${CMAKE_COMMAND}" -E env
        "GOWORK=off"
        "${TACOS_GO_EXECUTABLE}" test -count=1
        -run "^TestMapClientWindowManagerE2E$" ./backend/headless)
set_tests_properties(map_wm_e2e PROPERTIES
    WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}/window-manager"
    TIMEOUT 120)

add_test(NAME map_broker_wm_e2e
    COMMAND "${CMAKE_COMMAND}" -E env
        "GOWORK=off"
        "${TACOS_GO_EXECUTABLE}" test -count=1
        -run "^TestMapBrokerWindowManagerE2E$" ./backend/headless)
set_tests_properties(map_broker_wm_e2e PROPERTIES
    WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}/window-manager"
    TIMEOUT 180)

add_test(NAME map_runtime_wm_e2e
    COMMAND "${CMAKE_COMMAND}" -E env
        "GOWORK=off"
        "TACOS_RUNTIME_E2E_RUNNER=$<TARGET_FILE:window_runtime_runner>"
        "TACOS_RUNTIME_E2E_BYTECODE=${WINDOW_RUNTIME_BYTECODE}"
        "${TACOS_GO_EXECUTABLE}" test -count=1
        -run "^TestRuntimeWindow(ManagerE2E|CloseDuringFrame)$" ./backend/headless)
set_tests_properties(map_runtime_wm_e2e PROPERTIES
    WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}/window-manager"
    TIMEOUT 60)

# Issue #146: WM failure and bounded-timeout regression.
add_test(NAME map_runtime_wm_failures_e2e
    COMMAND python3
        "${CMAKE_CURRENT_SOURCE_DIR}/test_wm_failures.py"
        "$<TARGET_FILE:window_runtime_runner>"
        "${WINDOW_RUNTIME_BYTECODE}")

set_tests_properties(map_runtime_wm_failures_e2e PROPERTIES TIMEOUT 20)

add_test(NAME map_local_background_two_clients
    COMMAND "${CMAKE_COMMAND}" -E env
        "GOWORK=off"
        "TACOS_BACKGROUND_TACC=${TACOS_TACC}"
        "TACOS_BACKGROUND_VM=$<TARGET_FILE:tacvm>"
        "TACOS_BACKGROUND_SOURCE=${CMAKE_CURRENT_SOURCE_DIR}/local-background.tc"
        "${TACOS_GO_EXECUTABLE}" test -count=1
        -run "^TestLocalBackgroundTwoClients$" ./backend/headless)
set_tests_properties(map_local_background_two_clients PROPERTIES
    WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}/window-manager"
    TIMEOUT 120)

if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    find_package(Python3 REQUIRED COMPONENTS Interpreter)
    add_test(NAME map_auto_background
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_auto_background.py")
    set_tests_properties(map_auto_background PROPERTIES TIMEOUT 20)
    add_test(NAME map_session_image_inputs
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_session_images.py")
    add_test(NAME map_session_settings_panel
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_settings_panel.py")
    add_test(NAME map_broker_link
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_broker_link.py")
    add_test(NAME map_viewport
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_viewport.py")
    add_test(NAME map_session_phone_camera
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_phone_camera.py")
    set_tests_properties(map_session_phone_camera PROPERTIES TIMEOUT 20)
    add_test(NAME map_session_desktop_analyzer
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_desktop_analyzer.py")
    set_tests_properties(map_session_desktop_analyzer PROPERTIES TIMEOUT 60)
    find_program(TACOS_JWM jwm)
    if(TACOS_PREVIEW_WM AND TACOS_XVFB_RUN AND TACOS_JWM)
        foreach(view IN ITEMS settings camera broker navigation)
            add_test(NAME map_${view}_window_x11
                COMMAND "${TACOS_XVFB_RUN}" -a -s "-screen 0 1280x800x24 -nolisten tcp"
                    "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/in_window_${view}_x11.py"
                    "${TACOS_PREVIEW_WM}" "$<TARGET_FILE:tacvm>"
                    "${CMAKE_BINARY_DIR}/tests/map-tc/map.bc")
            set_tests_properties(map_${view}_window_x11 PROPERTIES
                ENVIRONMENT "SDL_VIDEODRIVER=x11;LC_ALL=C" TIMEOUT 60)
        endforeach()
    endif()
    if(TACOS_PREVIEW_WM AND TACOS_XVFB_RUN)
        add_test(NAME map_local_clients_x11
            COMMAND "${TACOS_XVFB_RUN}" -a -s "-screen 0 1280x800x24 -nolisten tcp"
                "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/local_clients_x11.py"
                "${CMAKE_BINARY_DIR}" "${TACOS_PREVIEW_WM}")
        set_tests_properties(map_local_clients_x11 PROPERTIES ENVIRONMENT "LC_ALL=C" TIMEOUT 60)
    endif()
    add_test(NAME map_session_ip_position
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_ip_position.py")
    add_test(NAME map_session_phone_position
        COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/test_phone_position.py")
    set_tests_properties(map_session_phone_position PROPERTIES TIMEOUT 20)
    find_program(TACOS_NODE_EXECUTABLE NAMES node nodejs)
    if(TACOS_NODE_EXECUTABLE)
        add_test(NAME map_session_phone_page
            COMMAND "${TACOS_NODE_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/test_phone_position_page.mjs")
    endif()
    add_test(NAME map_session_background_two_clients
        COMMAND "${CMAKE_COMMAND}" -E env
            "GOWORK=off"
            "TACOS_SESSION_BACKGROUND_ROOT=${CMAKE_SOURCE_DIR}"
            "TACOS_SESSION_PYTHON=${Python3_EXECUTABLE}"
            "TACOS_BACKGROUND_TACC=${TACOS_TACC}"
            "TACOS_BACKGROUND_VM=$<TARGET_FILE:tacvm>"
            "${TACOS_GO_EXECUTABLE}" test -race -count=1
            -run "^TestSessionBackgroundTwoClients$" ./backend/headless)
    set_tests_properties(map_session_background_two_clients PROPERTIES
        WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}/window-manager"
        TIMEOUT 180)
endif()
