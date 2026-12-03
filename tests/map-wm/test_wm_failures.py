"""Window Manager failure and timeout regression tests for Issue #146."""
import contextlib
import os
import socket
import subprocess
import sys
import tempfile

RUNNER, BYTECODE = sys.argv[1:3]


def check_failure(mode, expected_error):
    with tempfile.TemporaryDirectory(prefix="tac-wm146-") as directory:
        with contextlib.ExitStack() as resources:
            command_path = os.path.join(directory, "commands.sock")
            event_path = os.path.join(directory, "events.sock")

            def listen(path):
                server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                resources.callback(server.close)
                server.bind(path)
                server.listen(1)
                server.settimeout(3)
                return server

            events = None
            commands = None

            if mode != "wm-absent":
                events = listen(event_path)

            if mode == "command-timeout":
                commands = listen(command_path)

            process = subprocess.Popen(
                [RUNNER, BYTECODE, command_path, event_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )

            try:
                if events is not None:
                    connection, _ = events.accept()
                    resources.callback(connection.close)

                    if mode == "command-timeout":
                        connection.sendall(
                            b'{"ok":true,"message":"subscribed"}\n'
                        )

                if commands is not None:
                    connection, _ = commands.accept()
                    resources.callback(connection.close)
                    # Keep connection open, but deliberately never reply.

                output, error = process.communicate(timeout=5)

            except Exception:
                process.kill()
                process.communicate()
                raise

            if process.returncode != 1 or expected_error not in error:
                raise AssertionError(
                    f"{mode}: exit={process.returncode}\n"
                    f"stdout={output}\nstderr={error}"
                )

            print(f"PASS {mode}: Runtime exited with the expected error")


check_failure("wm-absent", "cannot connect to WM event socket")
check_failure("subscription-timeout", "WM event subscription was not confirmed")
check_failure("command-timeout", "WM command timed out after 1000 ms")
