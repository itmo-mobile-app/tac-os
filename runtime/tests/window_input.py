"""Check compiled window input and host actions against a local WM fixture."""

from contextlib import ExitStack
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile


def main(compiler, vm):
    with tempfile.TemporaryDirectory(prefix="tac-input-") as temp, ExitStack() as resources:
        root = Path(temp)
        source, program, config = root / "main.tc", root / "main.bc", root / "host.json"
        source.write_text("""fun main() {
            window.create("Input", 40, 30);
            runtime.log(window.pollEvent(1000));
            runtime.log(window.pollEvent(1000));
            runtime.log(window.pollEvent(1000));
            window.enablePointerEvents();
            runtime.log(window.pollEvent(1000));
            runtime.log(window.pollEvent(1000));
            runtime.log(window.pollEvent(1000));
            runtime.log(text.fromInt(runtime.sendHostAction("settings")));
            window.setTextInput(true);
            runtime.log(text.fromInt(runtime.sendHostActionWait(window.pollEvent(1000), 30)));
            runtime.log(window.pollEvent(1000));
            runtime.log(window.pollEvent(1000));
            runtime.log(window.pollEvent(1000));
            window.setTextInput(false);
            runtime.log(window.pollEvent(1000));
            window.beginFrame(0, 0, 0, 255);
            runtime.log(window.pollEvent(1000));
            window.close();
        }""")
        subprocess.run([compiler, source, program], check=True, timeout=30)

        def listener(name):
            sock = resources.enter_context(socket.socket(socket.AF_UNIX, socket.SOCK_STREAM))
            sock.bind(str(root / name))
            sock.listen(1)
            sock.settimeout(4)
            return sock

        commands, events = listener("wm"), listener("events")
        config.write_text(json.dumps({"wmSocket": str(root / "wm"), "wmEventSocket": str(root / "events")}))
        host, stdin = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        resources.enter_context(host)
        resources.enter_context(stdin)
        host.settimeout(4)
        click = {"event": "pointer_click", "x": 0, "y": 12}
        wheel = {"event": "pointer_wheel", "x": 0, "y": 2, "dy": -1}
        drag = {"event": "pointer_drag", "x": 32, "y": 0, "dx": -6, "dy": 0}
        pasted = 'Путь/"карта"\\файл.png' * 3
        text_input = {"event": "text_input", "text": pasted}
        key_press = {"event": "key_press", "key": "enter"}

        def run(invalid=None):
            # A rejected event triggers Runtime's automatic window cleanup.
            tail = ["CLOSE"] if invalid else ["SET_TEXT_INPUT", "SET_TEXT_INPUT", "BEGIN_FRAME"]
            with subprocess.Popen([vm, program, "--config", config], stdin=stdin, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) as proc:
                try:
                    with events.accept()[0] as event_conn:
                        event_conn.sendall(b'{"ok":true,"message":"subscribed"}\n')

                        def send_event(event):
                            packet = {"ok": True, "window_id": "map", **event}
                            event_conn.sendall(json.dumps(packet).encode() + b"\n")

                        for command in ["CREATE", "ENABLE_POINTER_EVENTS", *tail]:
                            with commands.accept()[0] as conn, conn.makefile("rb") as stream:
                                conn.settimeout(4)
                                request = json.loads(stream.readline())
                                assert (request["command"], request["window_id"]) == (command, "map"), request
                                if command == "BEGIN_FRAME":
                                    # A queued click can precede a native close during drawing.
                                    send_event(click)
                                    send_event({"event": "window_close"})
                                    conn.sendall(b'{"ok":false,"message":"no window; send CREATE first"}\n')
                                    continue
                                if command == "ENABLE_POINTER_EVENTS" and invalid:
                                    send_event(invalid)
                                elif command in ("CREATE", "ENABLE_POINTER_EVENTS"):
                                    send_event(click)
                                    send_event({**wheel, "dx": 99})
                                    send_event(drag)
                                elif command == "SET_TEXT_INPUT":
                                    send_event(text_input)
                                    if request["enabled"]:
                                        send_event(key_press)
                                        send_event(wheel)
                                        send_event(drag)
                                conn.sendall(b'{"ok":true}\n')
                        output, error = proc.communicate(timeout=4)
                        return proc.returncode, output, error
                finally:
                    if proc.poll() is None:
                        proc.kill()

        code, output, error = run()
        assert code == 0, error
        assert host.recv(128) == b"settings"
        assert json.loads(host.recv(8192)) == text_input
        (ignored, ignored_wheel, ignored_drag, serialized, scrolled, moved, sent, forwarded,
         key, editing_wheel, editing_drag, ignored_text, close) = output.splitlines()
        assert (ignored, ignored_wheel, ignored_drag) == ("", "", ""), output
        assert (editing_wheel, editing_drag, ignored_text) == ("", "", ""), output
        assert (sent, forwarded, close) == ("1", "1", "window_close"), output
        assert json.loads(serialized) == click, output
        assert json.loads(scrolled) == wheel, output
        assert json.loads(moved) == drag, output
        assert json.loads(key) == key_press, output

        for invalid, expected in (
            ({**wheel, "dy": 2}, "invalid WM pointer_wheel step"),
            ({**wheel, "y": -1}, "invalid WM pointer_wheel coordinates"),
            ({**drag, "dx": 2**63}, "invalid WM pointer_drag field: dx"),
            ({**drag, "dy": 0.5}, "invalid WM pointer_drag field: dy"),
            ({"event": "pointer_drag", "x": 1, "y": 2, "dy": 4}, "invalid WM pointer_drag field: dx"),
        ):
            code, _, error = run(invalid)
            assert code != 0 and expected in error, (invalid, error)


if __name__ == "__main__":
    main(*sys.argv[1:])
