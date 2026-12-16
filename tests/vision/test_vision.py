"""Compile a .tc consumer and run it in tacvm without network or credentials."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
UNAVAILABLE = ["vision-unavailable", "analyzer-continues"]


def run(tacvm, bytecode, environment, case):
    result = subprocess.run(
        [tacvm, str(bytecode)], env=environment, capture_output=True, text=True, timeout=22
    )
    assert result.returncode == 0, f"{case}: tacvm failed with {result.returncode}"
    assert not result.stderr, f"{case}: unexpected stderr"
    return result.stdout.splitlines()


def main(tacc, tacvm):
    with tempfile.TemporaryDirectory() as work_dir:
        work = Path(work_dir)
        bytecode = work / "vision.bc"
        subprocess.run([tacc, str(HERE / "recognition.tc"), str(bytecode)], check=True, timeout=15)
        helper = work / "fake helper"
        helper.write_text((HERE / "fake_helper.py").read_text(encoding="utf-8"), encoding="utf-8")
        helper.chmod(0o700)
        started = work / "helper.pid"
        env = os.environ.copy()
        env.pop("OPENROUTER_API_KEY", None)
        env.update(
            TACOS_VISION_HELPER=str(helper),
            TACOS_VISION_IMAGE=str(work / "consented image.png"),
            TACOS_TEST_VISION_STARTED=str(started),
            TACOS_TEST_VISION_MODE="present",
        )
        env.pop("TACOS_VISION_ALLOW_UPLOAD", None)
        assert run(tacvm, bytecode, env, "disabled") == UNAVAILABLE
        assert not started.exists(), "vision helper started without opt-in"
        env["TACOS_VISION_ALLOW_UPLOAD"] = "1"
        cases = [("present", "red"), ("present", "blue"), ("present", ""),
                 ("absent", "red"), ("uncertain", "blue")]
        for status, color in cases:
            case = dict(env, TACOS_TEST_VISION_MODE=status, TACOS_TEST_VISION_COLOR=color)
            lines = run(tacvm, bytecode, case, f"{status}-{color}")
            assert len(lines) == 5 and lines[0] == status and lines[4] == "analyzer-continues", lines
            # The fake reports a color only for a confirmed person.
            reported = color if status == "present" and color else None
            assert lines[1] == (reported or "team-unknown"), lines
            box = {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4} if status == "present" else None
            assert lines[2] == ("0.4" if box else "box-none"), lines
            assert json.loads(lines[3]) == {"status": status, "bbox": box, "teamColor": reported}
        for mode in ("empty", "invalid", "invalid-schema", "legacy-schema", "invalid-color",
                     "color-without-player", "oversize", "api-error", "stall-after-output"):
            assert run(tacvm, bytecode, dict(env, TACOS_TEST_VISION_MODE=mode), mode) == UNAVAILABLE, mode
        pid = started.read_text(encoding="ascii")
        assert not Path(f"/proc/{pid}").exists(), "timed-out helper was not reaped"
        missing = dict(env, TACOS_VISION_HELPER=str(work / "missing helper"))
        assert run(tacvm, bytecode, missing, "missing helper") == UNAVAILABLE


if __name__ == "__main__":
    main(*sys.argv[1:])
