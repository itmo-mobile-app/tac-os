set(phone_preview_source "${CMAKE_CURRENT_SOURCE_DIR}/phone-preview.tc")
set(phone_preview_bytecode "${CMAKE_CURRENT_BINARY_DIR}/phone-preview.bc")
add_custom_command(OUTPUT "${phone_preview_bytecode}"
    COMMAND "${TACOS_TACC}" "${phone_preview_source}" "${phone_preview_bytecode}"
    DEPENDS "${phone_preview_source}"
    COMMENT "Compiling the local phone camera preview"
    VERBATIM)
add_custom_target(tacos_phone_preview ALL DEPENDS "${phone_preview_bytecode}")
