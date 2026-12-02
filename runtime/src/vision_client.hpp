#pragma once

#include <string>

namespace tacos::runtime::detail {

std::string vision_recognize();
std::string vision_status(const std::string& reply);

} // namespace tacos::runtime::detail
