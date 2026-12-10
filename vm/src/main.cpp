#include "tacos/vm/vm.hpp"

#include <exception>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <utility>
#include <nlohmann/json.hpp>

namespace {

using nlohmann::json;

json read_config(const char* path) {
    constexpr std::size_t limit = 64 * 1024;
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        throw std::runtime_error(std::string("cannot open VM launch config: ") + path);
    }
    std::string contents(limit + 1, '\0');
    input.read(contents.data(), contents.size());
    if (input.bad() || input.gcount() > static_cast<std::streamsize>(limit)) {
        throw std::runtime_error("cannot read VM launch config (maximum 64 KiB)");
    }
    contents.resize(static_cast<std::size_t>(input.gcount()));
    auto config = json::parse(contents);
    if (!config.is_object()) {
        throw std::runtime_error("VM launch config must be a JSON object");
    }
    return config;
}

void run_configured(const char* program, const json& config) {
    using namespace tacos::runtime;
    CameraOptions camera;
    camera.helper_path = config.value("cameraHelper", camera.helper_path);
    camera.fake_mode = config.value("cameraFakeMode", camera.fake_mode);
    camera.preview_source = config.value("cameraPreviewSource", std::string{});

    DeviceOptions device;
    if (config.contains("position")) {
        const auto& position = config.at("position");
        device.position = DevicePosition{position.at("latitude").get<double>(),
                                         position.at("longitude").get<double>()};
    }
    if (config.contains("heading")) {
        device.heading = config.at("heading").get<double>();
    }

    Runtime runtime(std::cout, config.value("wmSocket", std::string("/tmp/tacos-wm.sock")),
                    config.value("ipcSocket", std::string("/tmp/tac-os-analyzer-map.sock")),
                    std::move(camera), device);
    if (config.contains("wmEventSocket")) {
        runtime.set_wm_event_socket_path(config.at("wmEventSocket").get<std::string>());
    }
    if (config.contains("app")) {
        const auto& app = config.at("app");
        if (!app.is_object()) {
            throw std::runtime_error("VM launch config app must be a JSON object");
        }
        runtime.set_launch_config(app.dump());
    }
    (void)tacos::vm::run_file(program, runtime);
}

} // namespace

int main(int argc, char** argv) {
    const bool configured = argc == 4 && std::string_view(argv[2]) == "--config";
    if (argc != 2 && !configured) {
        std::cerr << "usage: " << argv[0] << " <program.bc> [--config FILE]\n";
        return 2;
    }

    try {
        if (configured) {
            std::cout << std::unitbuf;
            run_configured(argv[1], read_config(argv[3]));
        } else {
            tacos::runtime::Runtime runtime(std::cout);
            (void)tacos::vm::run_file(argv[1], runtime);
        }
        return 0;
    } catch (const std::exception& error) {
        std::cerr << "tacvm: " << error.what() << '\n';
        return 1;
    }
}
