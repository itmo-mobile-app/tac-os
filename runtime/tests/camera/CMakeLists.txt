find_package(Python3 REQUIRED COMPONENTS Interpreter)

add_test(NAME camera_preview_contract
    COMMAND "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/preview_test.py"
        "${TACOS_TACC}" "$<TARGET_FILE:tacvm>")
set(TACOS_PREVIEW_WM "" CACHE FILEPATH "SDL-enabled wm-server for the optional X11 preview check")
if(TARGET PkgConfig::GSTREAMER AND TACOS_PREVIEW_WM)
    find_program(TACOS_XVFB_RUN xvfb-run)
    if(TACOS_XVFB_RUN)
        add_test(NAME camera_preview_x11
            COMMAND "${TACOS_XVFB_RUN}" -a -s "-screen 0 640x480x24 -nolisten tcp"
                "${Python3_EXECUTABLE}" "${CMAKE_CURRENT_SOURCE_DIR}/preview_test.py"
                "${TACOS_TACC}" "$<TARGET_FILE:tacvm>" "${TACOS_PREVIEW_WM}")
        set_tests_properties(camera_preview_x11 PROPERTIES TIMEOUT 45 SKIP_RETURN_CODE 77)
    endif()
endif()
