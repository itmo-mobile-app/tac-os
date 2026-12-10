cmake_minimum_required(VERSION 3.16)
project(tac-os LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(TACOS_SANITIZE "Build with AddressSanitizer and UndefinedBehaviorSanitizer" OFF)
option(TACOS_THREAD_SANITIZE "Build with ThreadSanitizer for isolated VM contexts" OFF)
if(TACOS_SANITIZE AND TACOS_THREAD_SANITIZE)
    message(FATAL_ERROR "Use separate builds for ASan/UBSan and ThreadSanitizer")
endif()

# The compiler is a Kotlin project built by Gradle (compiler/); tests call its launcher.
set(TACOS_TACC "${CMAKE_SOURCE_DIR}/compiler/build/install/tacc/bin/tacc"
    CACHE FILEPATH "Path to the tacc compiler launcher (built with ./gradlew installDist)")

add_compile_options(-Wall -Wextra -Wpedantic)

if(TACOS_SANITIZE)
    add_compile_options(-fsanitize=address,undefined -fno-omit-frame-pointer)
    add_link_options(-fsanitize=address,undefined)
endif()

if(TACOS_THREAD_SANITIZE)
    add_compile_options(-fsanitize=thread -fno-omit-frame-pointer)
    add_link_options(-fsanitize=thread)
endif()

enable_testing()

add_subdirectory(runtime)
add_subdirectory(vm)
add_subdirectory(server/dbms)
if(CMAKE_SYSTEM_NAME STREQUAL "Linux")
    # Keep the three executables expected by start-server in the same build tree.
    foreach(service IN ITEMS broker target-service)
        file(GLOB_RECURSE service_sources CONFIGURE_DEPENDS "${CMAKE_SOURCE_DIR}/${service}/*.go")
        add_custom_command(OUTPUT "${CMAKE_BINARY_DIR}/${service}"
            COMMAND "${CMAKE_COMMAND}" -E env "GOWORK=off"
                "${TACOS_GO_EXECUTABLE}" build -buildvcs=false -o "${CMAKE_BINARY_DIR}/${service}" .
            WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}/${service}"
            DEPENDS ${service_sources} "${CMAKE_SOURCE_DIR}/${service}/go.mod"
            VERBATIM)
    endforeach()
    add_custom_target(tacos_server ALL
        DEPENDS "${CMAKE_BINARY_DIR}/broker" "${CMAKE_BINARY_DIR}/target-service")
    add_dependencies(tacos_server tacos_dbms_server)
endif()
add_subdirectory(app/map)
add_subdirectory(app/diagnostics)
add_subdirectory(tests)
