
#include "tacos/runtime/runtime.hpp"

#include <chrono>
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

// `time.sleep` paces the Analyzer loop; it accepts only 0..60000 ms.
void test_sleep(Runtime& runtime) {
    const auto started = std::chrono::steady_clock::now();
    const Value result = runtime.call("time.sleep", {Value::int_value_of(20)});
    check(result.kind == ValueKind::Int && result.int_value == 0, "time.sleep returns Int 0");
    check(std::chrono::steady_clock::now() - started >= std::chrono::milliseconds(20),
          "time.sleep waited");
    expect_runtime_error([&] { runtime.call("time.sleep", {Value::int_value_of(-1)}); });
    expect_runtime_error([&] { runtime.call("time.sleep", {Value::int_value_of(60001)}); });
    expect_runtime_error([&] { runtime.call("time.sleep", {Value::string_value_of("1")}); });
}

// The pure vision accessors validate the whole helper result before reading it (FR-2, FR-6).
void test_vision_result_accessors(Runtime& runtime) {
    auto read = [&](const char* name, const std::string& reply) {
        return runtime.call(name, {Value::string_value_of(reply)}).string_value;
    };
    struct Case {
        const char* reply;
        const char* status;
        const char* color;
        const char* bbox;
    };
    const Case cases[] = {
        {R"({"status":"present","bbox":null,"teamColor":"red"})", "present", "red", ""},
        {R"({"status":"present","bbox":{"x":0.1,"y":0.2,"w":0.3,"h":0.4},"teamColor":"blue"})",
         "present", "blue", R"({"x":0.1,"y":0.2,"w":0.3,"h":0.4})"},
        {R"({"status":"present","bbox":{"x":0,"y":0,"w":1,"h":1},"teamColor":null})",
         "present", "", R"({"x":0,"y":0,"w":1,"h":1})"},
        {R"({"status":"present","bbox":null,"teamColor":null})", "present", "", ""},
        {R"({"status":"absent","bbox":null,"teamColor":null})", "absent", "", ""},
        {R"({"status":"uncertain","bbox":null,"teamColor":null})", "uncertain", "", ""},
        // Invalid results expose neither a status, a color nor a box.
        {R"({"status":"present","bbox":null})", "", "", ""},
        {R"({"status":"present","bbox":null,"teamColor":"green"})", "", "", ""},
        {R"({"status":"present","bbox":null,"teamColor":"Red"})", "", "", ""},
        {R"({"status":"present","bbox":null,"teamColor":1})", "", "", ""},
        {R"({"status":"absent","bbox":null,"teamColor":"red"})", "", "", ""},
        {R"({"status":"uncertain","bbox":null,"teamColor":"blue"})", "", "", ""},
        {R"({"status":"present","bbox":null,"teamColor":"red","id":17})", "", "", ""},
        {R"({"status":"absent","bbox":{"x":0.1,"y":0.2,"w":0.3,"h":0.4},"teamColor":null})", "", "", ""},
        {R"({"status":"present","bbox":{"x":0.8,"y":0.2,"w":0.3,"h":0.4},"teamColor":"red"})", "", "", ""},
        {R"({"status":"present","bbox":{"x":0.1,"y":0.2,"w":0.3,"h":0},"teamColor":"red"})", "", "", ""},
        {"", "", "", ""},
        {"not json", "", "", ""},
    };
    for (const auto& item : cases) {
        check(read("vision.status", item.reply) == item.status, item.reply);
        check(read("vision.teamColor", item.reply) == item.color, item.reply);
        check(read("vision.bbox", item.reply) == item.bbox, item.reply);
    }
    check(runtime.has_function("vision.bbox", 1), "vision.bbox missing");
    check(runtime.has_function("vision.error", 0), "vision.error missing");
    expect_runtime_error([&] { runtime.call("vision.bbox", {Value::int_value_of(0)}); });
    check(runtime.has_function("vision.teamColor", 1), "vision.teamColor missing");
    expect_runtime_error([&] { runtime.call("vision.teamColor", {Value::int_value_of(0)}); });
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
        test_vision_result_accessors(runtime);
        test_sleep(runtime);
        std::cout << "Runtime unit tests passed\n";
        return 0;

    } catch (const std::exception& error) {
        std::cerr
            << "Runtime unit tests failed: "
            << error.what() << '\n';
        return 1;
    }
}
