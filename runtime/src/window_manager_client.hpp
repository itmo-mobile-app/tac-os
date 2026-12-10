
#pragma once

#include "tacos/runtime/runtime.hpp"

#include <cstdint>
#include <nlohmann/json.hpp>
#include <string>

namespace tacos::runtime::detail {

class WmMissingWindow : public RuntimeError {
public:
  using RuntimeError::RuntimeError;
};

// Commands with a standard acknowledgment, such as CREATE, SHOW or CLOSE.
void send_window_manager_command(const std::string &socket_path,
                                 const std::string &command,
                                 const std::string &window_id = "",
                                 const std::string &title = "",
                                 std::int64_t width = 0,
                                 std::int64_t height = 0);

// Commands with additional request or response fields.
nlohmann::json send_window_manager_request(const std::string &socket_path,
                                           const nlohmann::json &request);

} // namespace tacos::runtime::detail
