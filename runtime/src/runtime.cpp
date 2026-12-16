#include "tacos/runtime/runtime.hpp"
#include "broker_client.hpp"
#include "device_state.hpp"
#include "data_helpers.hpp"
#include "window_manager_client.hpp"
#include "camera_preview.hpp"
#include "vision_client.hpp"

#include <ostream>
#include <iostream>
#include <unordered_map>
#include <utility>
#include <cerrno>
#include <cstring>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>
#include <chrono>
#include <thread>
#include <poll.h>
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <limits>
#include <initializer_list>
#include <unordered_set>
#include <nlohmann/json.hpp>


namespace tacos::runtime {

Value Value::int_value_of(std::int64_t value) {
    Value result;
    result.kind = ValueKind::Int;
    result.int_value = value;
    return result;
}

Value Value::string_value_of(std::string value) {
    Value result;
    result.kind = ValueKind::String;
    result.string_value = std::move(value);
    return result;
}

Value Value::float_value_of(double value) {
    if (!std::isfinite(value)) {
        throw RuntimeError("Runtime Float must be finite");
    }
    Value result;
    result.kind = ValueKind::Float;
    result.float_value = value;
    return result;
}

RuntimeError::RuntimeError(const std::string& message)
    : std::runtime_error(message) {}

namespace {


nlohmann::json read_wm_event_json(int fd, std::string &buffer, int timeout_ms) {
  const auto deadline =
      std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);

  while (true) {
    const auto newline = buffer.find('\n');

    if (newline != std::string::npos) {
      std::string line = buffer.substr(0, newline);
      buffer.erase(0, newline + 1);

      try {
        return nlohmann::json::parse(line);
      } catch (const nlohmann::json::exception &) {
        throw RuntimeError("invalid WM event JSON");
      }
    }

    const auto now = std::chrono::steady_clock::now();
    if (timeout_ms > 0 && now >= deadline) {
      return nullptr;
    }

    const auto remaining =
        std::chrono::duration_cast<std::chrono::milliseconds>(deadline - now)
            .count();

    pollfd pfd{};
    pfd.fd = fd;
    pfd.events = POLLIN;

    const int wait_ms =
        timeout_ms == 0
            ? 0
            : static_cast<int>(std::max<std::int64_t>(1, remaining));

    const int result = ::poll(&pfd, 1, wait_ms);

    if (result == 0) {
      return nullptr;
    }

    if (result < 0) {
      if (errno == EINTR) {
        continue;
      }
      throw RuntimeError("WM event poll failed: " +
                         std::string(std::strerror(errno)));
    }

    char chunk[4096];
    const ssize_t count = ::recv(fd, chunk, sizeof(chunk), MSG_DONTWAIT);

    if (count > 0) {
      buffer.append(chunk, static_cast<std::size_t>(count));

      if (buffer.size() > 65536) {
        throw RuntimeError("WM event message too large");
      }
    } else if (count == 0) {
      throw RuntimeError("WM event socket disconnected");
    } else if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
      throw RuntimeError("WM event receive failed: " +
                         std::string(std::strerror(errno)));
    }
  }
}

void validate_observation(const std::string& text) {
    using json = nlohmann::json;

    json message;
    bool duplicate_key = false;
    std::unordered_set<std::string> keys;

    try {
        message = json::parse(
            text,
            [&](int, json::parse_event_t event, json& value) {
                if (event == json::parse_event_t::key) {
                    if (!keys.insert(
                            value.get<std::string>()
                        ).second) {
                        duplicate_key = true;
                    }
                }
                return true;
            }
        );
    } catch (const json::exception&) {
        throw RuntimeError("IPC invalid JSON");
    }

    if (!message.is_object() ||
        duplicate_key ||
        message.size() != 7) {
        throw RuntimeError("IPC invalid Observation fields");
    }

    const char* required[] = {
        "type",
        "observerId",
        "team",
        "latitude",
        "longitude",
        "confidence",
        "timestamp"
    };

    for (const char* field : required) {
        if (!message.contains(field)) {
            throw RuntimeError(
                std::string("IPC missing field: ") + field
            );
        }
    }

    if (!message["type"].is_string() ||
        message["type"] != "OBSERVATION") {
        throw RuntimeError("IPC invalid message type");
    }

    // spec/data-model.md: a nonempty observerId of at most 64 UTF-8 bytes.
    if (!message["observerId"].is_string() ||
        message["observerId"].get<std::string>().empty() ||
        message["observerId"].get<std::string>().size() > 64) {
        throw RuntimeError("IPC invalid observerId");
    }

    const auto& team = message["team"];
    if (!team.is_string() ||
        (team != "red" && team != "blue" && team != "unknown")) {
        throw RuntimeError("IPC invalid team");
    }

    auto valid_number = [&](const char* field,
                            double minimum,
                            double maximum) {
        const auto& value = message[field];

        if (!value.is_number()) {
            return false;
        }

        double number = value.get<double>();

        return std::isfinite(number) &&
               number >= minimum &&
               number <= maximum;
    };

    if (!valid_number("latitude", -90.0, 90.0)) {
        throw RuntimeError("IPC invalid latitude");
    }

    if (!valid_number("longitude", -180.0, 180.0)) {
        throw RuntimeError("IPC invalid longitude");
    }

    if (!valid_number("confidence", 0.0, 1.0)) {
        throw RuntimeError("IPC invalid confidence");
    }

    const auto& timestamp = message["timestamp"];

    if (!timestamp.is_number_integer() ||
        (timestamp.is_number_unsigned() &&
         timestamp.get<std::uint64_t>() >
             static_cast<std::uint64_t>(
                 std::numeric_limits<std::int64_t>::max()
             ))) {
        throw RuntimeError("IPC invalid timestamp");
    }
}


using IpcDeadline =
    std::chrono::steady_clock::time_point;

void wait_ipc_writable(int fd, IpcDeadline deadline) {
    while (true) {
        const auto remaining =
            std::chrono::duration_cast<
                std::chrono::milliseconds
            >(deadline - std::chrono::steady_clock::now());

        if (remaining.count() <= 0) {
            throw RuntimeError("IPC send timeout");
        }

        pollfd pfd{};
        pfd.fd = fd;
        pfd.events = POLLOUT;

        const int result = ::poll(
            &pfd,
            1,
            static_cast<int>(remaining.count())
        );

        if (result > 0) {
            if (pfd.revents & POLLNVAL) {
                throw RuntimeError("Invalid IPC socket");
            }
            return;
        }

        if (result == 0) {
            throw RuntimeError("IPC send timeout");
        }

        if (errno != EINTR) {
            throw RuntimeError(
                std::string("IPC poll failed: ") +
                std::strerror(errno)
            );
        }
    }
}


using Handler = Value (*)(
    Runtime&,
    std::ostream&,
    const std::vector<Value>&
);

Value runtime_log(
    Runtime&,
    std::ostream& output,
    const std::vector<Value>& args
) {
    if (args[0].kind != ValueKind::String) {
        throw RuntimeError(
            "runtime.log expects a String argument"
        );
    }

    // Flush each line: a piped log (`./start-map | tee`) must not lag behind events (#195).
    output << args[0].string_value << '\n' << std::flush;
    return Value::int_value_of(0);
}

void require_host_channel(const char* function) {
    sockaddr_storage address{};
    socklen_t address_size = sizeof(address);
    int type = 0;
    socklen_t type_size = sizeof(type);
    if (::getsockname(STDIN_FILENO, reinterpret_cast<sockaddr*>(&address), &address_size) != 0 ||
        address.ss_family != AF_UNIX ||
        ::getsockopt(STDIN_FILENO, SOL_SOCKET, SO_TYPE, &type, &type_size) != 0 ||
        type != SOCK_SEQPACKET) {
        throw RuntimeError(std::string(function) + " needs a Unix SOCK_SEQPACKET socket on stdin");
    }
}

Value poll_host_update(Runtime&, std::ostream&, const std::vector<Value>&) {
    require_host_channel("runtime.pollHostUpdate");

    // Linux MSG_TRUNC returns the full packet size even when the buffer is smaller.
    char buffer[8192];
    ssize_t size;
    do {
        size = ::recv(STDIN_FILENO, buffer, sizeof(buffer), MSG_DONTWAIT | MSG_TRUNC);
    } while (size < 0 && errno == EINTR);
    if (size < 0) {
        if (errno == EAGAIN || errno == EWOULDBLOCK) return Value::string_value_of("");
        throw RuntimeError(std::string("runtime.pollHostUpdate: ") + std::strerror(errno));
    }
    if (size == 0) throw RuntimeError("runtime.pollHostUpdate: closed peer or empty packet");
    if (size > static_cast<ssize_t>(sizeof(buffer))) {
        throw RuntimeError("runtime.pollHostUpdate: packet exceeds 8192 bytes");
    }
    std::string packet(buffer, static_cast<std::size_t>(size));
    if (packet.find('\0') != std::string::npos || !nlohmann::json::accept(packet)) {
        throw RuntimeError("runtime.pollHostUpdate expects a UTF-8 JSON packet");
    }
    return Value::string_value_of(std::move(packet));
}

Value send_host_action(Runtime&, std::ostream&, const std::vector<Value>& args) {
    const auto& action = args[0].string_value;
    int timeout_ms = 0;
    if (args.size() == 2) {
        if (args[1].kind != ValueKind::Int || args[1].int_value < 0 || args[1].int_value > 1000)
            throw RuntimeError("runtime.sendHostActionWait expects timeout in [0, 1000] ms");
        timeout_ms = static_cast<int>(args[1].int_value);
    }
    if (args[0].kind != ValueKind::String || action.empty() || action.size() > 8192 ||
        std::any_of(action.begin(), action.end(), [](unsigned char c) { return c < 0x20 || c == 0x7f; })) {
        throw RuntimeError("runtime.sendHostAction expects 1 to 8192 bytes without control characters");
    }
    try {
        // The strict JSON serializer validates UTF-8. The wire packet is raw text.
        static_cast<void>(nlohmann::json(action).dump());
    } catch (const nlohmann::json::type_error&) {
        throw RuntimeError("runtime.sendHostAction expects a UTF-8 action");
    }
    require_host_channel("runtime.sendHostAction");
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);
    for (;;) {
        const auto sent = ::send(STDIN_FILENO, action.data(), action.size(), MSG_NOSIGNAL | MSG_DONTWAIT);
        if (sent >= 0) {
            if (static_cast<std::size_t>(sent) != action.size())
                throw RuntimeError("runtime.sendHostAction: incomplete packet");
            return Value::int_value_of(1);
        }
        if (errno == EINTR) continue;
        if (errno != EAGAIN && errno != EWOULDBLOCK)
            throw RuntimeError(std::string("runtime.sendHostAction: ") + std::strerror(errno));
        const auto left = std::chrono::ceil<std::chrono::milliseconds>(deadline - std::chrono::steady_clock::now());
        if (left.count() <= 0) return Value::int_value_of(0);
        pollfd socket{STDIN_FILENO, POLLOUT, 0};
        const auto result = ::poll(&socket, 1, static_cast<int>(left.count()));
        if (result == 0) return Value::int_value_of(0);
        if (result < 0 && errno != EINTR)
            throw RuntimeError(std::string("runtime.sendHostActionWait: ") + std::strerror(errno));
    }
}

Value window_create(Runtime &runtime, std::ostream &,
                    const std::vector<Value> &args) {
  if (args[0].kind != ValueKind::String) {
    throw RuntimeError("window.create expects title to be a String");
  }

  if (args[1].kind != ValueKind::Int || args[2].kind != ValueKind::Int) {
    throw RuntimeError("window.create expects width and height to be Int");
  }

  if (args[1].int_value <= 0 || args[2].int_value <= 0) {
    throw RuntimeError("window.create expects positive width and height");
  }
  runtime.connect_wm_events();
  detail::send_window_manager_command(runtime.wm_socket_path(), "CREATE", "map",
                                      args[0].string_value, args[1].int_value,
                                      args[2].int_value);
  runtime.mark_wm_window_open();
  return Value::int_value_of(0);
}

Value window_show(Runtime &runtime, std::ostream &,
                  const std::vector<Value> &) {
  detail::send_window_manager_command(runtime.wm_socket_path(), "SHOW", "map");

  return Value::int_value_of(0);
}

Value window_close(Runtime &runtime, std::ostream &,
                   const std::vector<Value> &) {
  if (runtime.is_wm_window_open()) {
    try {
      detail::send_window_manager_command(runtime.wm_socket_path(), "CLOSE", "map");
    } catch (const detail::WmMissingWindow&) {
      if (!runtime.wm_close_received(100)) throw;
    }
  }

  runtime.disconnect_wm_events();

  return Value::int_value_of(0);
}

Value window_quit(Runtime &runtime, std::ostream &,
                  const std::vector<Value> &) {
  detail::send_window_manager_command(runtime.wm_socket_path(), "QUIT");

  runtime.disconnect_wm_events();

  return Value::int_value_of(0);
}

Value window_begin_frame(Runtime &runtime, std::ostream &,
                         const std::vector<Value> &args) {
  for (const auto &arg : args) {
    if (arg.kind != ValueKind::Int || arg.int_value < 0 ||
        arg.int_value > 255) {
      throw RuntimeError(
          "window.beginFrame expects four RGBA integers in [0, 255]");
    }
  }

  detail::send_window_manager_request(runtime.wm_socket_path(),
                                      {{"command", "BEGIN_FRAME"},
                                       {"window_id", "map"},
                                       {"color",
                                        {{"r", args[0].int_value},
                                         {"g", args[1].int_value},
                                         {"b", args[2].int_value},
                                         {"a", args[3].int_value}}}});

  return Value::int_value_of(0);
}

Value window_draw_image(Runtime &runtime, std::ostream &,
                        const std::vector<Value> &args) {
  if (args[0].kind != ValueKind::String) {
    throw RuntimeError("window.drawImage expects an image path String");
  }

  for (std::size_t i = 1; i < args.size(); ++i) {
    if (args[i].kind != ValueKind::Int) {
      throw RuntimeError(
          "window.drawImage expects integer coordinates and dimensions");
    }
  }

  if (args[0].string_value.empty() || args[3].int_value <= 0 ||
      args[4].int_value <= 0) {
    throw RuntimeError(
        "window.drawImage expects a nonempty path and positive dimensions");
  }

  detail::send_window_manager_request(runtime.wm_socket_path(),
                                      {{"command", "DRAW_IMAGE"},
                                       {"window_id", "map"},
                                       {"image_path", args[0].string_value},
                                       {"x", args[1].int_value},
                                       {"y", args[2].int_value},
                                       {"width", args[3].int_value},
                                       {"height", args[4].int_value}});

  return Value::int_value_of(0);
}

Value window_draw_circle(Runtime &runtime, std::ostream &,
                         const std::vector<Value> &args) {
  for (const auto &arg : args) {
    if (arg.kind != ValueKind::Int) {
      throw RuntimeError("window.drawCircle expects seven Int arguments");
    }
  }

  if (args[2].int_value <= 0) {
    throw RuntimeError("window.drawCircle expects a positive radius");
  }

  for (std::size_t i = 3; i < 7; ++i) {
    if (args[i].int_value < 0 || args[i].int_value > 255) {
      throw RuntimeError("window.drawCircle expects RGBA values in [0, 255]");
    }
  }

  detail::send_window_manager_request(runtime.wm_socket_path(),
                                      {{"command", "DRAW_CIRCLE"},
                                       {"window_id", "map"},
                                       {"x", args[0].int_value},
                                       {"y", args[1].int_value},
                                       {"radius", args[2].int_value},
                                       {"color",
                                        {{"r", args[3].int_value},
                                         {"g", args[4].int_value},
                                         {"b", args[5].int_value},
                                         {"a", args[6].int_value}}}});

  return Value::int_value_of(0);
}

Value window_present(Runtime &runtime, std::ostream &,
                     const std::vector<Value> &) {
  detail::send_window_manager_request(
      runtime.wm_socket_path(), {{"command", "PRESENT"}, {"window_id", "map"}});

  return Value::int_value_of(0);
}
Value window_poll_event_handler(Runtime &runtime, std::ostream &,
                        const std::vector<Value> &args) {
  if (args[0].kind != ValueKind::Int || args[0].int_value < 0 ||
      args[0].int_value > 1000) {
    throw RuntimeError("window.pollEvent expects timeout in [0, 1000] ms");
  }

  return Value::string_value_of(
      runtime.window_poll_event(static_cast<int>(args[0].int_value)));
}

Value ipc_listen_handler(
    Runtime& runtime,
    std::ostream&,
    const std::vector<Value>&
) {
    runtime.ipc_listen();
    return Value::int_value_of(0);
}

Value ipc_receive_handler(
    Runtime& runtime,
    std::ostream&,
    const std::vector<Value>&
) {
    return Value::string_value_of(
        runtime.ipc_receive()
    );
}

Value ipc_send_handler(
    Runtime& runtime,
    std::ostream&,
    const std::vector<Value>& args
) {
    if (args[0].kind != ValueKind::String) {
        throw RuntimeError(
            "runtime.ipc_send expects a String argument"
        );
    }

    try {
        runtime.ipc_send(args[0].string_value);
    } catch (const RuntimeError& error) {
        // Sending is best-effort: .tc can inspect the status and keep running.
        std::cerr << "runtime.ipc_send: " << error.what() << '\n';
        return Value::int_value_of(-1);
    }
    return Value::int_value_of(0);
}


void check_broker_arguments(const char* function, const std::vector<Value>& args,
                            std::initializer_list<ValueKind> expected) {
    if (!std::equal(expected.begin(), expected.end(), args.begin(), args.end(),
                    [](ValueKind kind, const Value& arg) { return kind == arg.kind; })) {
        throw RuntimeError(std::string(function) + ": invalid argument types");
    }
}

std::int64_t device_timeout(const char* function, const Value& value) {
    if (value.kind != ValueKind::Int) {
        throw RuntimeError(std::string(function) + " expects an Int timeout");
    }
    return value.int_value;
}

} // namespace

struct Runtime::FunctionEntry {
    std::uint8_t arg_count;
    Handler handler;
};

const Runtime::FunctionEntry* Runtime::find_function(const std::string& name) {
    using Kind = ValueKind;
    static const std::unordered_map<std::string, FunctionEntry> table = {
        {"runtime.log", {1, &runtime_log}},
        {"runtime.pollHostUpdate", {0, &poll_host_update}},
        {"runtime.sendHostAction", {1, &send_host_action}},
        {"runtime.sendHostActionWait", {2, &send_host_action}},
        {"runtime.launchConfig", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::string_value_of(runtime.launch_config_);
        }}},
        {"camera.preview", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::int_value_of(detail::camera_preview(runtime, runtime.preview_source_));
        }}},
        {"vision.recognize", {0, [](Runtime&, std::ostream&, const std::vector<Value>&) {
            return Value::string_value_of(detail::vision_recognize());
        }}},
        {"vision.error", {0, [](Runtime&, std::ostream&, const std::vector<Value>&) {
            return Value::string_value_of(detail::vision_error());
        }}},
        {"vision.status", {1, [](Runtime&, std::ostream&, const std::vector<Value>& args) {
            if (args[0].kind != ValueKind::String) {
                throw RuntimeError("vision.status: argument must be a String");
            }
            return Value::string_value_of(detail::vision_status(args[0].string_value));
        }}},
        {"vision.teamColor", {1, [](Runtime&, std::ostream&, const std::vector<Value>& args) {
            if (args[0].kind != ValueKind::String) {
                throw RuntimeError("vision.teamColor: argument must be a String");
            }
            return Value::string_value_of(detail::vision_team_color(args[0].string_value));
        }}},
        {"vision.bbox", {1, [](Runtime&, std::ostream&, const std::vector<Value>& args) {
            if (args[0].kind != ValueKind::String) {
                throw RuntimeError("vision.bbox: argument must be a String");
            }
            return Value::string_value_of(detail::vision_bbox(args[0].string_value));
        }}},
        {"window.create", {3, &window_create}},
        {"window.beginFrame", {4, &window_begin_frame}},
        {"window.drawImage", {5, &window_draw_image}},
        {"window.drawCircle", {7, &window_draw_circle}},
        {"window.present", {0, &window_present}},
        {"window.pollEvent", {1, &window_poll_event_handler}},
        {"window.enablePointerEvents", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            detail::send_window_manager_command(runtime.wm_socket_path_, "ENABLE_POINTER_EVENTS", "map");
            runtime.wm_pointer_events_ = true;
            return Value::int_value_of(0);
        }}},
        {"window.setTextInput", {1, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            if (args[0].kind != ValueKind::Int || (args[0].int_value != 0 && args[0].int_value != 1)) {
                throw RuntimeError("window.setTextInput expects a Bool");
            }
            const bool enabled = args[0].int_value != 0;
            detail::send_window_manager_request(runtime.wm_socket_path_,
                {{"command", "SET_TEXT_INPUT"}, {"window_id", "map"}, {"enabled", enabled}});
            runtime.wm_text_input_ = enabled;
            return Value::int_value_of(0);
        }}},
        {"window.show", {0, &window_show}},
        {"window.close", {0, &window_close}},
        {"window.quit", {0, &window_quit}},
        {"runtime.ipc_listen", {0, &ipc_listen_handler}},
        {"runtime.ipc_receive", {0, &ipc_receive_handler}},
        {"runtime.ipc_poll", {1, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            return Value::int_value_of(runtime.ipc_poll(device_timeout("runtime.ipc_poll", args[0])));
        }}},
        {"runtime.ipc_message", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::string_value_of(runtime.ipc_message());
        }}},
        {"runtime.ipc_send", {1, &ipc_send_handler}},
        {"broker.connect", {3, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            check_broker_arguments("broker.connect", args, {Kind::String, Kind::Int, Kind::Int});
            return Value::int_value_of(runtime.broker_->connect(
                args[0].string_value, args[1].int_value, args[2].int_value));
        }}},
        {"broker.subscribe", {1, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            check_broker_arguments("broker.subscribe", args, {Kind::String});
            return Value::int_value_of(runtime.broker_->subscribe(args[0].string_value));
        }}},
        {"broker.publish", {2, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            check_broker_arguments("broker.publish", args, {Kind::String, Kind::String});
            return Value::int_value_of(runtime.broker_->publish(args[0].string_value, args[1].string_value));
        }}},
        {"broker.receive", {1, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            check_broker_arguments("broker.receive", args, {Kind::Int});
            return Value::int_value_of(runtime.broker_->receive(args[0].int_value));
        }}},
        {"broker.topic", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::string_value_of(runtime.broker_->topic());
        }}},
        {"broker.payload", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::string_value_of(runtime.broker_->payload());
        }}},
        {"broker.close", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            runtime.broker_->close();
            return Value::int_value_of(0);
        }}},
        {"location.read", {1, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            const auto timeout = device_timeout("location.read", args[0]);
            return Value::int_value_of(runtime.device_->read_position(timeout));
        }}},
        {"location.latitude", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::float_value_of(runtime.device_->position().latitude);
        }}},
        {"location.longitude", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::float_value_of(runtime.device_->position().longitude);
        }}},
        {"orientation.read", {1, [](Runtime& runtime, std::ostream&, const std::vector<Value>& args) {
            const auto timeout = device_timeout("orientation.read", args[0]);
            return Value::int_value_of(runtime.device_->read_heading(timeout));
        }}},
        {"orientation.heading", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::float_value_of(runtime.device_->heading());
        }}},
        {"time.nowMs", {0, [](Runtime& runtime, std::ostream&, const std::vector<Value>&) {
            return Value::int_value_of(runtime.device_->now_ms());
        }}},
        {"time.sleep", {1, [](Runtime&, std::ostream&, const std::vector<Value>& args) {
            if (args[0].kind != ValueKind::Int || args[0].int_value < 0 || args[0].int_value > 60000) {
                throw RuntimeError("time.sleep: duration must be an Int from 0 to 60000 ms");
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(args[0].int_value));
            return Value::int_value_of(0);
        }}},
        {"json.arrayLength", {1, &detail::json_array_length}},
        {"json.arrayObject", {2, &detail::json_array_object}},
        {"json.hasKey", {2, &detail::json_has_key}},
        {"json.getInt", {2, &detail::json_get_int}},
        {"json.getFloat", {2, &detail::json_get_float}},
        {"json.getString", {2, &detail::json_get_string}},
        {"json.validateObservation", {2, &detail::json_validate_observation}},
        {"json.validateTarget", {1, &detail::json_validate_target}},
        {"json.quote", {1, &detail::json_quote}},
        {"text.concat", {2, &detail::text_concat}},
        {"text.fromInt", {1, &detail::text_from_int}},
        {"text.fromFloat", {1, &detail::text_from_float}},
    };
    const auto it = table.find(name);
    return it == table.end() ? nullptr : &it->second;
}

Runtime::Runtime(
    std::ostream& output,
    std::string wm_socket_path,
    std::string ipc_socket_path
)
    : Runtime(output, std::move(wm_socket_path), std::move(ipc_socket_path), CameraOptions{}) {}

Runtime::Runtime(
    std::ostream& output,
    std::string wm_socket_path,
    std::string ipc_socket_path,
    CameraOptions camera_options
)
    : Runtime(output, std::move(wm_socket_path), std::move(ipc_socket_path),
              std::move(camera_options), DeviceOptions{}) {}

Runtime::Runtime(
    std::ostream& output,
    std::string wm_socket_path,
    std::string ipc_socket_path,
    CameraOptions camera_options,
    DeviceOptions device_options
)
    : output_(output),
      wm_socket_path_(std::move(wm_socket_path)),
      ipc_socket_path_(std::move(ipc_socket_path)),
      preview_source_(std::move(camera_options.preview_source)),
      broker_(std::make_unique<detail::BrokerClient>()),
      device_(std::make_unique<detail::DeviceState>(std::move(device_options))) {}


Runtime::~Runtime() {
  if (wm_window_open_) {
    try {
      detail::send_window_manager_command(wm_socket_path_, "CLOSE", "map");
    } catch (...) {
      // Cleanup must not throw if WM is unavailable or already closed.
    }
  }

  disconnect_wm_events();

  if (ipc_connection_fd_ != -1) {
    ::close(ipc_connection_fd_);
  }

  if (ipc_listen_fd_ != -1) {
    ::close(ipc_listen_fd_);
    ::unlink(ipc_socket_path_.c_str());
  }
}

void Runtime::set_launch_config(std::string config) {
    launch_config_ = std::move(config);
}

bool Runtime::has_function(
    const std::string& name,
    std::uint8_t arg_count
) const {
    const auto* entry = find_function(name);
    return entry != nullptr && entry->arg_count == arg_count;
}

Value Runtime::call(
    const std::string& name,
    const std::vector<Value>& args
) {
    const auto* entry = find_function(name);
    if (entry == nullptr) {
        throw RuntimeError(
            "unknown runtime function: " + name
        );
    }

    if (args.size() != entry->arg_count) {
        throw RuntimeError(
            "wrong argument count for runtime function: " + name
        );
    }

    try {
        return entry->handler(*this, output_, args);
    } catch (const detail::WmMissingWindow&) {
        const bool updating_window = name == "window.beginFrame" || name == "window.drawImage" ||
                                     name == "window.drawCircle" || name == "window.present" ||
                                     name == "window.show" || name == "window.enablePointerEvents" ||
                                     name == "window.setTextInput";
        if (!updating_window) {
            throw;
        }
        // WM sends the native-close event before rejecting the next draw.
        // Preserve that event for the application's normal poll.
        if (!wm_close_pending_) {
            if (!wm_window_open_ || !wm_close_received(0)) {
                throw;
            }
        }
        return Value::int_value_of(0);
    }
}

const std::string &Runtime::wm_socket_path() const { return wm_socket_path_; }
void Runtime::set_wm_event_socket_path(std::string path) {
  if (wm_event_fd_ != -1) {
    throw RuntimeError("cannot change WM event socket path while connected");
  }

  if (path.empty()) {
    throw RuntimeError("WM event socket path cannot be empty");
  }

  wm_event_socket_path_ = std::move(path);
}

void Runtime::connect_wm_events() {
  if (wm_event_fd_ != -1) {
    return;
  }

  const std::string path = wm_event_socket_path_.empty()
                               ? "/tmp/tacos-wm-events.sock"
                               : wm_event_socket_path_;

  if (path.size() >= sizeof(sockaddr_un::sun_path)) {
    throw RuntimeError("WM event socket path is too long");
  }

  int fd = ::socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
  if (fd < 0) {
    throw RuntimeError("cannot create WM event socket: " +
                       std::string(std::strerror(errno)));
  }

  sockaddr_un addr{};
  addr.sun_family = AF_UNIX;
  std::memcpy(addr.sun_path, path.c_str(), path.size() + 1);

  if (::connect(fd, reinterpret_cast<sockaddr *>(&addr), sizeof(addr)) != 0) {
    const std::string error = std::strerror(errno);
    ::close(fd);
    throw RuntimeError("cannot connect to WM event socket: " + error);
  }

  try {
    const auto response = read_wm_event_json(fd, wm_event_buffer_, 1000);

    if (!response.is_object() || !response.value("ok", false) ||
        response.value("message", std::string{}) != "subscribed") {
      throw RuntimeError("WM event subscription was not confirmed");
    }

    wm_event_fd_ = fd;
  } catch (...) {
    ::close(fd);
    wm_event_buffer_.clear();
    throw;
  }
}

std::string Runtime::window_poll_event(int timeout_ms) {
  if (wm_event_fd_ == -1) {
    throw RuntimeError("WM event socket is not connected");
  }

  if (timeout_ms < 0 || timeout_ms > 1000) {
    throw RuntimeError("invalid WM event timeout");
  }

  if (std::exchange(wm_close_pending_, false)) {
    return "window_close";
  }

  const auto event =
      read_wm_event_json(wm_event_fd_, wm_event_buffer_, timeout_ms);

  if (event.is_null()) {
    return "";
  }

  if (!event.is_object()) {
    throw RuntimeError("invalid WM event response");
  }

  const std::string name = event.value("event", std::string{});

  const std::string window_id = event.value("window_id", std::string{});

  if (name == "window_close" && window_id == "map") {
    wm_window_open_ = false;
    return "window_close";
  }

  const bool gesture = !wm_text_input_ && (name == "pointer_wheel" || name == "pointer_drag");
  if (wm_pointer_events_ && window_id == "map" && (name == "pointer_click" || gesture)) {
    const auto integer = [&](const char* field) {
      const auto value = event.find(field);
      if (value == event.end() || !value->is_number_integer() ||
          (value->is_number_unsigned() && value->get<std::uint64_t>() >
              static_cast<std::uint64_t>(std::numeric_limits<std::int64_t>::max()))) {
        throw RuntimeError("invalid WM " + name + " field: " + field);
      }
      return value->get<std::int64_t>();
    };
    const auto x = integer("x"), y = integer("y");
    if (x < 0 || y < 0) throw RuntimeError("invalid WM " + name + " coordinates");
    nlohmann::json result = {{"event", name}, {"x", x}, {"y", y}};
    if (gesture) {
      const auto dy = integer("dy");
      if (name == "pointer_wheel" && dy != 1 && dy != -1) {
        throw RuntimeError("invalid WM pointer_wheel step");
      }
      result["dy"] = dy;
      if (name == "pointer_drag") result["dx"] = integer("dx");
    }
    return result.dump();
  }

  if (wm_text_input_ && window_id == "map" && (name == "text_input" || name == "key_press")) {
    const char* field = name == "text_input" ? "text" : "key";
    const auto value = event.find(field);
    if (value == event.end() || !value->is_string()) throw RuntimeError("invalid WM editing event");
    const auto& text = value->get_ref<const std::string&>();
    if (text.empty() || text.size() > 2048 ||
        std::any_of(text.begin(), text.end(), [](unsigned char c) { return c < 0x20 || c == 0x7f; })) {
      throw RuntimeError("invalid WM editing event value");
    }
    return nlohmann::json({{"event", name}, {field, text}}).dump();
  }

  return "";
}

void Runtime::mark_wm_window_open() {
    wm_window_open_ = true;
    wm_pointer_events_ = false;
    wm_text_input_ = false;
}

bool Runtime::is_wm_window_open() const { return wm_window_open_; }

bool Runtime::wm_close_received(int timeout_ms) {
    if (wm_close_pending_) return true;
    // Input events queued just before close or preview acquisition can precede
    // window_close on the same event stream.
    auto event = window_poll_event(timeout_ms);
    while (!event.empty() && event != "window_close") event = window_poll_event(0);
    if (event != "window_close") return false;
    wm_close_pending_ = true; // Preserve the close notification for the application.
    return true;
}

void Runtime::disconnect_wm_events() {
  if (wm_event_fd_ != -1) {
    ::close(wm_event_fd_);
    wm_event_fd_ = -1;
  }

  wm_event_buffer_.clear();
  wm_window_open_ = false;
  wm_close_pending_ = false;
  wm_pointer_events_ = false;
  wm_text_input_ = false;
}

const std::string& Runtime::ipc_socket_path() const {
    return ipc_socket_path_;
}


void Runtime::ipc_listen() {
    if (ipc_listen_fd_ != -1) {
        throw RuntimeError("IPC listener already started");
    }

    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;

    if (ipc_socket_path_.empty() ||
        ipc_socket_path_.size() >= sizeof(addr.sun_path) ||
        ipc_socket_path_.find('\0') != std::string::npos) {
        throw RuntimeError("Invalid IPC socket path");
    }

    std::memcpy(
        addr.sun_path,
        ipc_socket_path_.c_str(),
        ipc_socket_path_.size() + 1
    );

    // Проверяем, существует ли уже socket-файл.
    struct stat info{};
    if (::lstat(ipc_socket_path_.c_str(), &info) == 0) {
        if (!S_ISSOCK(info.st_mode)) {
            throw RuntimeError(
                "IPC path exists and is not a socket"
            );
        }

        // Не удаляем сокет работающего Map.
        int probe = ::socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        if (probe == -1) {
            throw RuntimeError("IPC probe socket failed");
        }

        int result = ::connect(
            probe,
            reinterpret_cast<sockaddr*>(&addr),
            sizeof(addr)
        );
        int connect_error = errno;
        ::close(probe);

        if (result == 0 || connect_error != ECONNREFUSED) {
            throw RuntimeError(
                "IPC socket is already in use"
            );
        }

        // Старый сокет остался после завершения Map.
        if (::unlink(ipc_socket_path_.c_str()) == -1) {
            throw RuntimeError(
                "Cannot remove stale IPC socket"
            );
        }
    } else if (errno != ENOENT) {
        throw RuntimeError("Cannot inspect IPC socket path");
    }

    int fd = ::socket(
        AF_UNIX,
        SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK,
        0
    );

    if (fd == -1) {
        throw RuntimeError(
            std::string("IPC socket failed: ") +
            std::strerror(errno)
        );
    }

    if (::bind(
            fd,
            reinterpret_cast<sockaddr*>(&addr),
            sizeof(addr)
        ) == -1) {
        int error = errno;
        ::close(fd);

        throw RuntimeError(
            std::string("IPC bind failed: ") +
            std::strerror(error)
        );
    }

    if (::listen(fd, 1) == -1) {
        int error = errno;
        ::close(fd);
        ::unlink(ipc_socket_path_.c_str());

        throw RuntimeError(
            std::string("IPC listen failed: ") +
            std::strerror(error)
        );
    }

    ipc_listen_fd_ = fd;
}


void Runtime::ipc_send(const std::string& json) {
    // Одно сообщение = одна строка JSON.
    if (json.empty() ||
        json.find('\n') != std::string::npos ||
        json.find('\r') != std::string::npos ||
        json.find('\0') != std::string::npos) {
        throw RuntimeError("Invalid IPC message framing");
    }

    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;

    if (ipc_socket_path_.empty() ||
        ipc_socket_path_.size() >= sizeof(addr.sun_path) ||
        ipc_socket_path_.find('\0') != std::string::npos) {
        throw RuntimeError("Invalid IPC socket path");
    }

    std::memcpy(
        addr.sun_path,
        ipc_socket_path_.c_str(),
        ipc_socket_path_.size() + 1
    );

    // Общее ограничение на подключение и отправку.
    const auto deadline =
        std::chrono::steady_clock::now() +
        std::chrono::milliseconds(1000);

    // Подключаемся только при первом вызове.
    if (ipc_connection_fd_ == -1) {
        int fd = ::socket(
            AF_UNIX,
            SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK,
            0
        );

        if (fd == -1) {
            throw RuntimeError(
                std::string("IPC socket failed: ") +
                std::strerror(errno)
            );
        }

        try {
            int result = ::connect(
                fd,
                reinterpret_cast<sockaddr*>(&addr),
                sizeof(addr)
            );

            if (result == -1) {
                if (errno != EINPROGRESS) {
                    throw RuntimeError(
                        std::string("IPC Map unavailable: ") +
                        std::strerror(errno)
                    );
                }

                wait_ipc_writable(fd, deadline);

                int socket_error = 0;
                socklen_t error_size = sizeof(socket_error);

                if (::getsockopt(
                        fd, SOL_SOCKET, SO_ERROR,
                        &socket_error, &error_size
                    ) == -1) {
                    throw RuntimeError(
                        "IPC connection check failed"
                    );
                }

                if (socket_error != 0) {
                    throw RuntimeError(
                        std::string("IPC Map unavailable: ") +
                        std::strerror(socket_error)
                    );
                }
            }

            ipc_connection_fd_ = fd;
        } catch (...) {
            ::close(fd);
            throw;
        }
    }

    // Добавляем разделитель сообщений.
    const std::string message = json + '\n';
    std::size_t sent = 0;

    try {
        while (sent < message.size()) {
            ssize_t count = ::send(
                ipc_connection_fd_,
                message.data() + sent,
                message.size() - sent,
                MSG_NOSIGNAL
            );

            if (count > 0) {
                sent += static_cast<std::size_t>(count);
                continue;
            }

            if (count == -1 && errno == EINTR) {
                continue;
            }

            if (count == -1 &&
                (errno == EAGAIN || errno == EWOULDBLOCK)) {
                wait_ipc_writable(
                    ipc_connection_fd_, deadline
                );
                continue;
            }

            throw RuntimeError(
                count == 0
                    ? "IPC connection closed during send"
                    : std::string("IPC send failed: ") +
                      std::strerror(errno)
            );
        }
    } catch (...) {
        ::close(ipc_connection_fd_);
        ipc_connection_fd_ = -1;
        throw;
    }
}

void Runtime::set_ipc_receive_mode(IpcReceiveMode mode) {
    if (ipc_listen_fd_ == -1) {
        throw RuntimeError("IPC listener is not started");
    }
    if (ipc_receive_mode_ != IpcReceiveMode::Unset && ipc_receive_mode_ != mode) {
        throw RuntimeError("IPC blocking receive and polling cannot share a listener");
    }
    ipc_receive_mode_ = mode;
}

std::string Runtime::ipc_receive() {
    set_ipc_receive_mode(IpcReceiveMode::Blocking);
    try {
        return read_ipc_frame(std::nullopt, false);
    } catch (const RuntimeError&) {
        disconnect_ipc_peer();
        throw;
    }
}

int Runtime::ipc_poll(std::int64_t timeout_ms) {
    set_ipc_receive_mode(IpcReceiveMode::Polling);
    if (timeout_ms < 0 || timeout_ms > 1000) {
        throw RuntimeError("runtime.ipc_poll timeout must be in 0..1000 ms");
    }
    ipc_message_.clear();
    try {
        ipc_message_ = read_ipc_frame(IpcClock::now() + std::chrono::milliseconds(timeout_ms),
                                      timeout_ms == 0);
        return ipc_message_.empty() ? 0 : 1;
    } catch (const RuntimeError& error) {
        disconnect_ipc_peer();
        std::cerr << "runtime.ipc_poll: " << error.what() << '\n';
        return -3;
    }
}

const std::string& Runtime::ipc_message() const {
    if (ipc_message_.empty()) {
        throw RuntimeError("runtime.ipc_message requires a successful poll");
    }
    return ipc_message_;
}

void Runtime::disconnect_ipc_peer() {
    if (ipc_connection_fd_ != -1) {
        ::close(ipc_connection_fd_);
        ipc_connection_fd_ = -1;
    }
    ipc_buffer_.clear();
}

std::string Runtime::read_ipc_frame(std::optional<IpcClock::time_point> deadline,
                                   bool nonblocking) {
    constexpr std::size_t max_message_size = 64 * 1024;
    // Bound a zero-timeout poll even if peers continuously connect and close.
    int immediate_attempts = 20;
    while (true) {
        const auto newline = ipc_buffer_.find('\n');
        if (newline != std::string::npos) {
            if (newline > max_message_size) {
                throw RuntimeError("IPC message too large");
            }
            std::string message = ipc_buffer_.substr(0, newline);
            ipc_buffer_.erase(0, newline + 1);
            if (message.empty() || message.find('\r') != std::string::npos ||
                message.find('\0') != std::string::npos) {
                throw RuntimeError("Invalid IPC message framing");
            }
            validate_observation(message);
            return message;
        }
        if (ipc_buffer_.size() > max_message_size) {
            throw RuntimeError("IPC message too large");
        }

        const auto now = IpcClock::now();
        if (!ipc_buffer_.empty() && now >= ipc_partial_deadline_) {
            throw RuntimeError("IPC receive timeout");
        }
        int timeout = -1;
        if (nonblocking) {
            if (immediate_attempts-- == 0) {
                return {};
            }
            timeout = 0;
        } else {
            auto wait_until = deadline;
            if (!ipc_buffer_.empty() && (!wait_until || ipc_partial_deadline_ < *wait_until)) {
                wait_until = ipc_partial_deadline_;
            }
            if (deadline && now >= *deadline) {
                return {};
            }
            if (wait_until) {
                timeout = static_cast<int>(std::chrono::ceil<std::chrono::milliseconds>(
                    *wait_until - now).count());
            }
        }

        const bool accepting = ipc_connection_fd_ == -1;
        pollfd pfd{accepting ? ipc_listen_fd_ : ipc_connection_fd_, POLLIN, 0};
        const int ready = ::poll(&pfd, 1, timeout);
        if (ready == 0) {
            if (nonblocking) {
                return {};
            }
            continue;
        }
        if (ready == -1) {
            if (errno == EINTR) {
                continue;
            }
            throw RuntimeError(std::string("IPC poll failed: ") + std::strerror(errno));
        }

        if (accepting) {
            const int fd = ::accept4(ipc_listen_fd_, nullptr, nullptr, SOCK_CLOEXEC);
            if (fd >= 0) {
                ipc_connection_fd_ = fd;
                continue;
            }
            if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
                throw RuntimeError(std::string("IPC accept failed: ") + std::strerror(errno));
            }
            continue;
        }

        char buffer[4096];
        const ssize_t count = ::recv(ipc_connection_fd_, buffer, sizeof(buffer), MSG_DONTWAIT);
        if (count > 0) {
            ipc_buffer_.append(buffer, static_cast<std::size_t>(count));
            ipc_partial_deadline_ = IpcClock::now() + std::chrono::seconds(5);
        } else if (count == 0) {
            if (!ipc_buffer_.empty()) {
                throw RuntimeError("IPC Analyzer disconnected during a message");
            }
            disconnect_ipc_peer();
        } else if (errno != EINTR && errno != EAGAIN && errno != EWOULDBLOCK) {
            throw RuntimeError(std::string("IPC recv failed: ") + std::strerror(errno));
        }
    }
}


} // namespace tacos::runtime
