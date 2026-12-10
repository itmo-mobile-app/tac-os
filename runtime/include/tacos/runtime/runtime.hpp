
#pragma once

#include <chrono>
#include <cstdint>
#include <iosfwd>
#include <memory>
#include <optional>
#include <stdexcept>
#include <string>
#include <vector>

namespace tacos::runtime {

namespace detail {
class BrokerClient;
class CameraDetectorClient;
class DeviceState;
}

// Host configuration; the VM-facing camera function still has zero arguments.
struct CameraOptions {
    std::string helper_path = "marker-detect";
    std::string fake_mode;
    std::string preview_source{};
};

struct DevicePosition {
    double latitude;
    double longitude;
};

// Explicit, fixed sources selected by the host before running bytecode.
struct DeviceOptions {
    std::optional<DevicePosition> position;
    std::optional<double> heading;
    std::optional<std::int64_t> fixed_now_ms;
    std::chrono::milliseconds position_delay{0};
    std::chrono::milliseconds heading_delay{0};
};

enum class ValueKind {
    Int,
    String,
    Float,
};

struct Value {
    ValueKind kind;
    std::int64_t int_value = 0;
    std::string string_value;
    double float_value = 0;

    static Value int_value_of(std::int64_t value);
    static Value string_value_of(std::string value);
    static Value float_value_of(double value);
};

class RuntimeError : public std::runtime_error {
public:
    explicit RuntimeError(const std::string& message);
};

class Runtime {
public:
    explicit Runtime(
        std::ostream& output,
        std::string wm_socket_path = "/tmp/tacos-wm.sock",
        std::string ipc_socket_path =
            "/tmp/tac-os-analyzer-map.sock"
    );

    Runtime(
        std::ostream& output,
        std::string wm_socket_path,
        std::string ipc_socket_path,
        CameraOptions camera_options
    );

    Runtime(
        std::ostream& output,
        std::string wm_socket_path,
        std::string ipc_socket_path,
        CameraOptions camera_options,
        DeviceOptions device_options
    );

    // Деструктор: освобождает ресурсы сокетов
    ~Runtime();

    // Запрещаем копирование Runtime
    Runtime(const Runtime&) = delete;
    Runtime& operator=(const Runtime&) = delete;

    bool has_function(
        const std::string& name,
        std::uint8_t arg_count
    ) const;

    Value call(
        const std::string& name,
        const std::vector<Value>& args
    );

    const std::string& wm_socket_path() const;
    const std::string& ipc_socket_path() const;

    void set_wm_event_socket_path(std::string path);
    void set_launch_config(std::string config);
    std::string window_poll_event(int timeout_ms);
    void connect_wm_events();
    std::string camera_detect_markers();
    void mark_wm_window_open();
    bool is_wm_window_open() const;
    bool wm_close_received(int timeout_ms);
    void disconnect_wm_events();

    // IPC: Map
    void ipc_listen();
    std::string ipc_receive();
    int ipc_poll(std::int64_t timeout_ms);
    const std::string& ipc_message() const;

    // IPC: Analyzer
    void ipc_send(const std::string& json);


private:
    struct FunctionEntry;
    static const FunctionEntry* find_function(const std::string& name);
    using IpcClock = std::chrono::steady_clock;
    enum class IpcReceiveMode { Unset, Blocking, Polling };
    void set_ipc_receive_mode(IpcReceiveMode mode);
    std::string read_ipc_frame(std::optional<IpcClock::time_point> deadline, bool nonblocking);
    void disconnect_ipc_peer();

    std::ostream& output_;
    std::string wm_socket_path_;
    std::string ipc_socket_path_;
    std::string launch_config_;

    std::string wm_event_socket_path_;
    int wm_event_fd_ = -1;
    std::string wm_event_buffer_;
    bool wm_window_open_ = false;
    bool wm_close_pending_ = false;
    bool wm_pointer_events_ = false;
    bool wm_text_input_ = false;

    // -1 означает, что сокет ещё не открыт.
    int ipc_listen_fd_ = -1;
    int ipc_connection_fd_ = -1;

    // Данные, полученные после очередного '\n'.
    std::string ipc_buffer_;
    std::string ipc_message_;
    IpcReceiveMode ipc_receive_mode_ = IpcReceiveMode::Unset;
    IpcClock::time_point ipc_partial_deadline_{};
    std::string preview_source_;
    std::unique_ptr<detail::CameraDetectorClient> camera_;
    std::unique_ptr<detail::BrokerClient> broker_;
    std::unique_ptr<detail::DeviceState> device_;
};

} // namespace tacos::runtime
