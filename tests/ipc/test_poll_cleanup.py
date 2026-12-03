"""Regression for VM teardown after a Runtime error, using private IPC paths."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

TACC, VM = sys.argv[1:3]


def compile_program(directory, name, source):
    path = directory / (name + ".tc")
    output = directory / (name + ".bc")
    path.write_text(source, encoding="utf-8")
    result = subprocess.run([TACC, str(path), str(output)], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    return output


def execute(program, config):
    result = subprocess.run([VM, str(program), "--config", str(config)],
                            capture_output=True, text=True, timeout=10)
    assert "Sanitizer" not in result.stderr, result.stderr
    assert "runtime error:" not in result.stderr, result.stderr
    return result


def main():
    with tempfile.TemporaryDirectory(prefix="tac145-") as temp:
        directory = Path(temp)
        failure = compile_program(directory, "failure", """
fun main() {
    runtime.ipc_listen();
    if (runtime.ipc_poll(0) == 0) { runtime.log("idle"); }
    runtime.log(runtime.ipc_message());
}
""")
        normal = compile_program(directory, "normal", """
fun main() {
    runtime.ipc_listen();
    if (runtime.ipc_poll(0) == 0) { runtime.log("idle"); }
    runtime.log("normal-exit");
}
""")
        ipc = directory / "owned.sock"
        config = directory / "vm.json"
        config.write_text(json.dumps({"ipcSocket": str(ipc)}), encoding="utf-8")
        for _ in range(3):
            assert not ipc.exists(), "stale listener before launch"
            failed = execute(failure, config)
            assert failed.returncode == 1, failed.stderr
            assert failed.stdout.splitlines() == ["idle"], failed.stdout
            assert "runtime.ipc_message requires a successful poll" in failed.stderr, failed.stderr
            assert not ipc.exists(), "Runtime error leaked the listener path"

            healthy = execute(normal, config)
            assert healthy.returncode == 0, healthy.stderr
            assert healthy.stdout.splitlines() == ["idle", "normal-exit"], healthy.stdout
            assert not ipc.exists(), "normal exit leaked the listener path"
    print("VM IPC failure, cleanup and repeated rebind passed")


if __name__ == "__main__":
    main()
