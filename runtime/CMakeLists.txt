# Runtime is linked into the VM executable (docs/ai-context/01-architecture.md).
add_library(tacos_runtime STATIC
    src/runtime.cpp
    src/broker_client.cpp
    src/device_state.cpp
    src/data_helpers.cpp
    src/camera_detector_client.cpp
    src/camera_preview.cpp
    src/vision_client.cpp
    src/window_manager_client.cpp)


include(FetchContent)

FetchContent_Declare(
    nlohmann_json
    URL https://github.com/nlohmann/json/releases/download/v3.12.0/json.tar.xz
)

FetchContent_MakeAvailable(nlohmann_json)

target_link_libraries(
    tacos_runtime
    PRIVATE nlohmann_json::nlohmann_json
)

# The VM can run programs on a headless build machine without a multimedia SDK.
find_package(PkgConfig QUIET)
if(PkgConfig_FOUND)
    pkg_check_modules(GSTREAMER QUIET IMPORTED_TARGET gstreamer-video-1.0)
endif()
if(TARGET PkgConfig::GSTREAMER)
    target_link_libraries(tacos_runtime PRIVATE PkgConfig::GSTREAMER)
    target_compile_definitions(tacos_runtime PRIVATE TACOS_GSTREAMER_PREVIEW)
    message(STATUS "Local camera preview: GStreamer")
else()
    message(STATUS "Local camera preview unavailable (install pkg-config and libgstreamer-plugins-base1.0-dev to enable)")
endif()

target_include_directories(tacos_runtime PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include)

add_executable(runtime_unit_tests
    tests/runtime_tests.cpp
)

target_link_libraries(runtime_unit_tests
    PRIVATE tacos_runtime
)

add_test(
    NAME runtime_unit
    COMMAND runtime_unit_tests
)

find_package(Python3 REQUIRED COMPONENTS Interpreter)
add_test(NAME runtime_window_input
    COMMAND "${Python3_EXECUTABLE}" -B "${CMAKE_CURRENT_SOURCE_DIR}/tests/window_input.py"
        "${TACOS_TACC}" "$<TARGET_FILE:tacvm>")
set_tests_properties(runtime_window_input PROPERTIES TIMEOUT 40)

find_package(Threads REQUIRED)
add_executable(runtime_data_helper_tests
    tests/data_helpers_tests.cpp
)
target_link_libraries(runtime_data_helper_tests
    PRIVATE tacos_runtime Threads::Threads
)
add_test(
    NAME runtime_data_helpers
    COMMAND runtime_data_helper_tests
)

add_subdirectory(tests/camera)
