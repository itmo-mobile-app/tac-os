#pragma once

#include <string>

#include "tacos/runtime/runtime.hpp"

namespace tacos::runtime::detail {

int camera_preview(Runtime& runtime, const std::string& source);

} // namespace tacos::runtime::detail
