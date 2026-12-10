
#include "tacos/runtime/runtime.hpp"

#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <sys/socket.h>
#include <unistd.h>

using tacos::runtime::Runtime;
using tacos::runtime::RuntimeError;
using tacos::runtime::Value;
using tacos::runtime::ValueKind;

void check(bool condition, const char* message) {
    if (!condition) {
        throw std::runtime_error(message);
    }
}

template <typename F>
void expect_runtime_error(F operation) {
    try {
        operation();
    } catch (const RuntimeError&) {
        return;
    }
    throw std::runtime_error("expected RuntimeError");
}

void test_host_updates(Runtime& runtime) {
    const int saved_input = ::dup(STDIN_FILENO);
    check(saved_input >= 0, "save stdin");
    int sockets[2];
    auto connect_input = [&](int type) {
        check(::socketpair(AF_UNIX, type, 0, sockets) == 0, "create update socket pair");
        check(::dup2(sockets[0], STDIN_FILENO) == STDIN_FILENO, "attach update socket");
        ::close(sockets[0]);
    };
    auto send = [&](const std::string& packet) {
        check(::send(sockets[1], packet.data(), packet.size(), 0) ==
              static_cast<ssize_t>(packet.size()), "send update packet");
    };
    auto poll = [&] { return runtime.call("runtime.pollHostUpdate", {}).string_value; };
    auto action = [&](const std::string& name) {
        return runtime.call("runtime.sendHostAction", {Value::string_value_of(name)}).int_value;
    };

    connect_input(SOCK_STREAM);
    expect_runtime_error(poll);
    expect_runtime_error([&] { action("settings"); });
    ::close(sockets[1]);
    connect_input(SOCK_SEQPACKET);
    const std::string name = "settings";
    check(action(name) == 1, "accept a host action");
    char packet[64];
    const ssize_t count = ::recv(sockets[1], packet, sizeof(packet), MSG_DONTWAIT | MSG_TRUNC);
    check(count == static_cast<ssize_t>(name.size()) && std::string(packet, count) == name,
          "send exactly one raw action name, without terminator or quotes");
    expect_runtime_error([&] { action(""); });
    const std::string largest_action(8192, 'x');
    check(action(largest_action) == 1, "accept full-sized host action");
    check(::recv(sockets[1], packet, sizeof(packet), MSG_TRUNC) == 8192, "send full-sized host action");
    expect_runtime_error([&] { action(std::string(8193, 's')); });
    expect_runtime_error([&] { action("settings\n"); });
    expect_runtime_error([&] { action("\xff"); });
    expect_runtime_error([&] { runtime.call("runtime.sendHostAction", {Value::int_value_of(0)}); });
    // Fill the outgoing queue without consuming any pending host updates.
    int small_buffer = 4096;
    check(::setsockopt(STDIN_FILENO, SOL_SOCKET, SO_SNDBUF, &small_buffer, sizeof(small_buffer)) == 0,
          "limit the test send buffer");
    for (int n = 0; action(name) == 1; ++n) check(n < 1024, "host action queue did not fill");
    const auto wait_action = [&](int timeout) {
        return runtime.call("runtime.sendHostActionWait",
                            {Value::string_value_of(name), Value::int_value_of(timeout)}).int_value;
    };
    expect_runtime_error([&] { wait_action(-1); });
    expect_runtime_error([&] { wait_action(1001); });
    check(wait_action(10) == 0, "host action wait must time out on backpressure");
    check(poll().empty(), "idle host channel");
    const std::string exact_limit = std::string(8190, ' ') + "{}";
    send(exact_limit);
    send("[2]");
    check(poll() == exact_limit, "preserve exact packet bytes");
    check(poll() == "[2]", "consume one host update per poll");
    check(poll().empty(), "empty host queue after polling");
    send(exact_limit + " ");
    expect_runtime_error(poll);
    send("invalid JSON");
    expect_runtime_error(poll);
    send(std::string("{}\0x", 4));
    expect_runtime_error(poll);
    send("\"\xFF\"");
    expect_runtime_error(poll);
    send("");
    expect_runtime_error(poll);
    ::close(sockets[1]);
    expect_runtime_error(poll);
    expect_runtime_error([&] { action(name); });
    check(::dup2(saved_input, STDIN_FILENO) == STDIN_FILENO, "restore stdin");
    ::close(saved_input);
}

int main() {
    try {
        std::ostringstream output;
        Runtime runtime(output);

        // 1. Function table lookup.
        check(
            runtime.has_function("runtime.log", 1),
            "runtime.log missing"
        );

        check(
            !runtime.has_function("runtime.log", 0),
            "wrong arity accepted"
        );

        check(
            !runtime.has_function("runtime.missing", 1),
            "unknown name accepted"
        );

        check(runtime.has_function("window.create", 3), "window.create missing");
        check(runtime.has_function("window.show", 0), "window.show missing");
        check(runtime.has_function("window.close", 0), "window.close missing");
        check(runtime.has_function("window.quit", 0), "window.quit missing");

        // 2. runtime.log output.
        const Value result = runtime.call(
            "runtime.log",
            {Value::string_value_of("test message")}
        );

        check(
            output.str() == "test message\n",
            "incorrect output"
        );

        // 3. runtime.log returns Int 0.
        check(
            result.kind == ValueKind::Int &&
            result.int_value == 0,
            "runtime.log must return Int 0"
        );

        // 4. Unknown function.
        expect_runtime_error([&] {
            runtime.call("runtime.missing", {});
        });

        // 5. Wrong argument count.
        expect_runtime_error([&] {
            runtime.call("runtime.log", {});
        });

        // 6. Wrong argument type.
        expect_runtime_error([&] {
            runtime.call(
                "runtime.log",
                {Value::int_value_of(42)}
            );
        });
        expect_runtime_error([&] {
            runtime.call("broker.receive", {Value::string_value_of("100")});
        });

        check(
            output.str() == "test message\n",
            "invalid calls wrote output"
        );

        test_host_updates(runtime);
        std::cout << "Runtime unit tests passed\n";
        return 0;

    } catch (const std::exception& error) {
        std::cerr
            << "Runtime unit tests failed: "
            << error.what() << '\n';
        return 1;
    }
}
