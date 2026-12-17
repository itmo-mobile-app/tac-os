#pragma once

#include <string>

namespace tacos::runtime::detail {

std::string vision_recognize();
std::string vision_error();
std::string vision_status(const std::string& reply);
std::string vision_team_color(const std::string& reply);
std::string vision_bbox(const std::string& reply);

} // namespace tacos::runtime::detail
