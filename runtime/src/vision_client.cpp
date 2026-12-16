#include "vision_client.hpp"

#include <nlohmann/json.hpp>

#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <spawn.h>
#include <sys/wait.h>
#include <unistd.h>

#include <cctype>
#include <cerrno>
#include <chrono>
#include <cstdlib>
#include <string_view>

extern char** environ;

namespace tacos::runtime::detail {
namespace {

using Clock = std::chrono::steady_clock;
using Json = nlohmann::ordered_json;
constexpr auto helper_timeout = std::chrono::seconds(16);
constexpr std::size_t max_reply_bytes = 1024;
constexpr std::size_t max_diagnostic_bytes = 512;

// Reason of the last failed vision_recognize(); empty after a valid result.
std::string last_error;

struct PipeEnd {
    int fd;
    ~PipeEnd() { close(); }
    void close() {
        if (fd >= 0) {
            ::close(fd);
            fd = -1;
        }
    }
};

class HelperProcess {
public:
    explicit HelperProcess(pid_t pid) : pid_(pid) {}
    ~HelperProcess() {
        if (pid_ > 0) {
            ::kill(pid_, SIGKILL);
            while (::waitpid(pid_, nullptr, 0) < 0 && errno == EINTR) {}
        }
    }

    bool running() const { return pid_ > 0; }

    bool wait_for_success(Clock::time_point deadline) {
        while (Clock::now() < deadline) {
            int status = 0;
            const auto result = ::waitpid(pid_, &status, WNOHANG);
            if (result > 0) {
                pid_ = -1;
                return WIFEXITED(status) && WEXITSTATUS(status) == 0;
            }
            if (result < 0 && errno != EINTR) {
                if (errno == ECHILD) pid_ = -1;
                return false;
            }
            ::poll(nullptr, 0, 5);
        }
        return false;
    }

private:
    pid_t pid_;
};

pid_t start_helper(const char* executable, const char* image, int output_fd, int error_fd) {
    // The host may pick another model of its provider (#197).
    const char* model = std::getenv("TACOS_VISION_MODEL");
    if (!model || !*model) model = "nvidia/nemotron-3.5-super-vl:free";
    const char* argv[] = {executable, "-image", image, "-send-image", "-model",
                          model, "-timeout", "15s", nullptr};
    posix_spawn_file_actions_t actions;
    if (::posix_spawn_file_actions_init(&actions) != 0) return -1;

    int error = ::posix_spawn_file_actions_adddup2(&actions, output_fd, STDOUT_FILENO);
    if (error == 0) {
        error = ::posix_spawn_file_actions_addopen(&actions, STDIN_FILENO, "/dev/null", O_RDONLY, 0);
    }
    if (error == 0) {
        error = ::posix_spawn_file_actions_adddup2(&actions, error_fd, STDERR_FILENO);
    }
    pid_t pid = -1;
    if (error == 0) {
        error = ::posix_spawnp(&pid, executable, &actions, nullptr,
                               const_cast<char* const*>(argv), environ);
    }
    ::posix_spawn_file_actions_destroy(&actions);
    return error == 0 ? pid : -1;
}

std::string read_reply(int fd, Clock::time_point deadline) {
    std::string reply;
    char buffer[256];
    for (;;) {
        const auto remaining = std::chrono::ceil<std::chrono::milliseconds>(deadline - Clock::now());
        if (remaining.count() <= 0) break;
        pollfd pipe{fd, POLLIN, 0};
        const auto ready = ::poll(&pipe, 1, static_cast<int>(remaining.count()));
        if (ready < 0 && errno == EINTR) continue;
        if (ready <= 0) break;

        const auto received = ::read(fd, buffer, sizeof(buffer));
        if (received == 0) return reply;
        if (received < 0 && errno == EINTR) continue;
        if (received < 0 || reply.size() + static_cast<std::size_t>(received) > max_reply_bytes) break;
        reply.append(buffer, static_cast<std::size_t>(received));
    }
    return {};
}

// Maps the helper's diagnostic to a fixed code. Its text never leaves the Runtime: a substitute
// helper may print provider output there.
std::string failure_code(int fd) {
    std::string text;
    char buffer[256];
    while (text.size() < max_diagnostic_bytes) {
        const auto received = ::read(fd, buffer, sizeof(buffer));
        if (received < 0 && errno == EINTR) continue;
        if (received <= 0) break;
        text.append(buffer, static_cast<std::size_t>(received));
    }
    constexpr std::string_view http = "returned HTTP ";
    const auto at = text.find(http);
    if (at != std::string::npos && at + http.size() + 3 <= text.size()) {
        const auto code = text.substr(at + http.size(), 3);
        const bool digits = std::isdigit(static_cast<unsigned char>(code[0])) &&
                            std::isdigit(static_cast<unsigned char>(code[1])) &&
                            std::isdigit(static_cast<unsigned char>(code[2]));
        if (digits) return "http-" + code;
    }
    if (text.find("timed out") != std::string::npos) return "timeout";
    if (text.find("empty content") != std::string::npos) return "empty-content";
    return "helper-failed";
}

Json validated_reply(const std::string& reply) {
    if (reply.empty() || reply.size() > max_reply_bytes) return {};
    auto value = Json::parse(reply, nullptr, false);
    if (!value.is_object() || value.size() != 3 || !value.contains("status") ||
        !value["status"].is_string() || !value.contains("bbox") ||
        !value.contains("teamColor")) return {};

    const auto& status = value["status"];
    const auto& box = value["bbox"];
    const auto& color = value["teamColor"];
    if (status != "present" && status != "absent" && status != "uncertain") return {};
    if (!color.is_null() && (status != "present" || (color != "red" && color != "blue"))) return {};
    if (box.is_null()) return value;
    if (status != "present" || !box.is_object() || box.size() != 4) return {};
    for (const auto* key : {"x", "y", "w", "h"}) {
        if (!box.contains(key) || !box[key].is_number() || box[key] < 0 || box[key] > 1) return {};
    }
    const auto x = box["x"].get<double>();
    const auto y = box["y"].get<double>();
    const auto w = box["w"].get<double>();
    const auto h = box["h"].get<double>();
    if (w <= 0 || h <= 0 || x + w > 1.000000001 || y + h > 1.000000001) return {};
    return value;
}

} // namespace

std::string vision_recognize() {
    const char* image = std::getenv("TACOS_VISION_IMAGE");
    const char* consent = std::getenv("TACOS_VISION_ALLOW_UPLOAD");
    if (!consent || std::string_view(consent) != "1") {
        last_error = "upload-not-authorized";
        return {};
    }
    if (!image || !*image) {
        last_error = "no-image";
        return {};
    }

    const char* helper = std::getenv("TACOS_VISION_HELPER");
    if (!helper || !*helper) helper = "openrouter-vision";

    last_error = "helper-unavailable";
    int fds[2];
    if (::pipe2(fds, O_CLOEXEC) != 0) return {};
    PipeEnd input{fds[0]};
    PipeEnd output{fds[1]};
    // Non-blocking: a stray descendant holding the write end must not stall the read.
    if (::pipe2(fds, O_CLOEXEC | O_NONBLOCK) != 0) return {};
    PipeEnd diagnostics{fds[0]};
    PipeEnd diagnostics_output{fds[1]};
    const auto deadline = Clock::now() + helper_timeout;
    const auto pid = start_helper(helper, image, output.fd, diagnostics_output.fd);
    if (pid < 0) return {};
    HelperProcess process(pid);
    output.close();
    diagnostics_output.close();

    const auto reply = read_reply(input.fd, deadline);
    if (!process.wait_for_success(deadline)) {
        last_error = process.running() ? "timeout" : failure_code(diagnostics.fd);
        return {};
    }
    const auto result = reply.empty() ? Json{} : validated_reply(reply);
    if (result.is_null()) {
        last_error = "invalid-result";
        return {};
    }
    last_error.clear();
    return result.dump();
}

std::string vision_error() {
    return last_error;
}

std::string vision_status(const std::string& reply) {
    const auto result = validated_reply(reply);
    return result.is_null() ? std::string{} : result["status"].get<std::string>();
}

// The box as a flat JSON object, readable with the `.tc` JSON helpers; empty when absent.
std::string vision_bbox(const std::string& reply) {
    const auto result = validated_reply(reply);
    if (result.is_null() || result["bbox"].is_null()) return {};
    return result["bbox"].dump();
}

std::string vision_team_color(const std::string& reply) {
    const auto result = validated_reply(reply);
    if (result.is_null() || result["teamColor"].is_null()) return {};
    return result["teamColor"].get<std::string>();
}

} // namespace tacos::runtime::detail
