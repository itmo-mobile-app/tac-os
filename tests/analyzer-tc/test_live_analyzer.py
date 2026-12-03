"""Live Analyzer acceptance test (#142): the real camera -> device -> Observation -> IPC path.

The program under test is the real `observation.tc`, compiled by `tacc` and run by `tacvm
--config` as its own OS process. The detections come from the Runtime camera client talking to
the fake detector helper, the pose and time from the Runtime device providers. The expected
coordinates are computed here with an independent implementation of
`spec/analyzer-observation.md`, not copied from the .tc code.

Failures must stay bounded: no hang, and no Observation for a failed camera, position or
heading. A camera failure is a Runtime error that ends the Analyzer process (`.tc` cannot catch
it), which this test pins down so that the behavior cannot change silently.
"""
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
EARTH_RADIUS_M = 6371000.0
CONFIDENCE_MAX = 0.9
CONFIDENCE_SCALE_M = 25.0
FIELDS = {"type", "targetId", "observerId", "latitude", "longitude", "confidence", "timestamp"}
LAT, LON, HEADING = 59.9505, 30.311, 90.0
# The fixed detections of the fake detector mode "two" (prototypes/marker-detect/ipc/source.go).
TWO = [(17, 12.5, 3.2), (23, -8.4, 5.7)]
BOUND_S = 15


def expected_observation(detection):
    target_id, angle, distance = detection
    bearing = math.radians((HEADING + angle) % 360.0)
    north = distance * math.cos(bearing)
    east = distance * math.sin(bearing)
    latitude = LAT + math.degrees(north / EARTH_RADIUS_M)
    longitude = LON + math.degrees(east / (EARTH_RADIUS_M * math.cos(math.radians(LAT))))
    confidence = CONFIDENCE_MAX / (1.0 + distance / CONFIDENCE_SCALE_M)
    return str(target_id), latitude, longitude, confidence


def compile_tc(tacc, source, output):
    done = subprocess.run([tacc, str(source), str(output)], text=True, capture_output=True,
                          timeout=60)
    assert done.returncode == 0, f"tacc failed for {source}:\n{done.stderr}"


def write_config(directory, name, ipc, camera, mode, observer="phone-A", position=True,
                 heading=True):
    config = {"ipcSocket": str(ipc), "cameraHelper": str(camera), "cameraFakeMode": mode,
              "app": {"observerId": observer}}
    if position:
        config["position"] = {"latitude": LAT, "longitude": LON}
    if heading:
        config["heading"] = HEADING
    path = directory / f"{name}.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def run_analyzer(tacvm, bytecode, config, environment=None):
    started = time.monotonic()
    env = os.environ.copy()
    env.pop("TACOS_VISION_ALLOW_UPLOAD", None)
    env.pop("OPENROUTER_API_KEY", None)
    if environment is not None:
        env.update(environment)
    done = subprocess.run([tacvm, str(bytecode), "--config", str(config)], text=True,
                          env=env, capture_output=True, timeout=BOUND_S + 17)
    return done, time.monotonic() - started


def wait_for_socket(process, path):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.poll() is not None:
            out, err = process.communicate(timeout=2)
            raise AssertionError(f"Map quit before listening: {out}\n{err}")
        try:
            if stat.S_ISSOCK(path.stat().st_mode):
                time.sleep(0.05)
                return
        except FileNotFoundError:
            pass
        time.sleep(0.02)
    raise AssertionError("Map did not create its IPC socket")


def start_map(tacvm, bytecode, directory, ipc):
    config = directory / "map.json"
    config.write_text(json.dumps({"ipcSocket": str(ipc)}), encoding="utf-8")
    process = subprocess.Popen([tacvm, str(bytecode), "--config", str(config)],
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for_socket(process, ipc)
    except BaseException:
        if process.poll() is None:
            process.kill()
        process.communicate(timeout=3)
        raise
    return process


def check_two_observations(lines, before_ms, after_ms):
    messages = [json.loads(line) for line in lines]
    assert len(messages) == 2, messages
    for message, detection in zip(messages, TWO):
        target_id, latitude, longitude, confidence = expected_observation(detection)
        assert set(message) == FIELDS, message
        assert message["type"] == "OBSERVATION"
        assert message["targetId"] == target_id
        assert message["observerId"] == "phone-A"
        assert math.isclose(message["latitude"], latitude, abs_tol=1e-9), message
        assert math.isclose(message["longitude"], longitude, abs_tol=1e-9), message
        assert math.isclose(message["confidence"], confidence, abs_tol=1e-9), message
        assert type(message["timestamp"]) is int, message
        assert before_ms <= message["timestamp"] <= after_ms, message
    # One frame: both Observations carry the same timestamp.
    assert messages[0]["timestamp"] == messages[1]["timestamp"]


def case_two_detections(tacvm, analyzer, receiver, camera, directory, environment=None):
    ipc = directory / "two.sock"
    config = write_config(directory, "two", ipc, camera, "two")
    map_process = start_map(tacvm, receiver, directory, ipc)
    try:
        before = int(time.time() * 1000)
        done, _ = run_analyzer(tacvm, analyzer, config, environment)
        after = int(time.time() * 1000)
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines() == ["analyzer-sent 2", "analyzer-vision-unavailable"], done.stdout
        out, err = map_process.communicate(timeout=BOUND_S)
        assert map_process.returncode == 0, err
        check_two_observations(out.splitlines(), before, after)
    finally:
        if map_process.poll() is None:
            map_process.kill()
            map_process.communicate(timeout=3)
    assert not ipc.exists(), "Map must remove its IPC socket after a normal shutdown"


def case_empty_frame(tacvm, analyzer, camera, directory):
    config = write_config(directory, "empty", directory / "empty.sock", camera, "empty")
    done, _ = run_analyzer(tacvm, analyzer, config)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["analyzer-sent 0", "analyzer-vision-unavailable"], done.stdout


def case_map_absent(tacvm, analyzer, camera, directory):
    config = write_config(directory, "absent", directory / "absent.sock", camera, "two")
    done, elapsed = run_analyzer(tacvm, analyzer, config)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["analyzer-sent -1", "analyzer-vision-unavailable"], done.stdout
    assert "IPC Map unavailable" in done.stderr, done.stderr
    assert elapsed < BOUND_S


def case_camera_failure(tacvm, analyzer, camera, directory, mode, code):
    ipc = directory / f"{mode}.sock"
    config = write_config(directory, mode, ipc, camera, mode)
    done, elapsed = run_analyzer(tacvm, analyzer, config)
    assert done.returncode != 0, f"{mode}: the Analyzer must not report success"
    assert "analyzer-sent" not in done.stdout, done.stdout
    assert code in done.stderr, done.stderr
    assert elapsed < BOUND_S
    assert not ipc.exists()


def case_missing_sensor(tacvm, analyzer, camera, directory, name, message, **missing):
    config = write_config(directory, name, directory / f"{name}.sock", camera, "two", **missing)
    done, _ = run_analyzer(tacvm, analyzer, config)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [message], done.stdout


def case_vision(tacvm, analyzer, receiver, camera, directory):
    helper = directory / "vision-helper"
    helper.write_text((HERE.parent / "vision" / "fake_helper.py").read_text(encoding="utf-8"),
                      encoding="utf-8")
    helper.chmod(0o700)
    started = directory / "vision.pid"
    env = {"TACOS_VISION_HELPER": str(helper),
           "TACOS_VISION_IMAGE": str(directory / "consented-fixture.png"),
           "TACOS_TEST_VISION_STARTED": str(started),
           "TACOS_TEST_VISION_MODE": "present"}
    config = write_config(directory, "vision", directory / "vision.sock", camera, "empty")
    disabled, _ = run_analyzer(tacvm, analyzer, config, env)
    assert disabled.returncode == 0, disabled.stderr
    assert disabled.stdout.splitlines() == ["analyzer-sent 0", "analyzer-vision-unavailable"]
    assert not started.exists(), "Helper started without consent"
    env["TACOS_VISION_ALLOW_UPLOAD"] = "1"
    for status in ("present", "absent", "uncertain"):
        result, _ = run_analyzer(tacvm, analyzer, config, dict(env, TACOS_TEST_VISION_MODE=status))
        assert result.returncode == 0, result.stderr
        lines = result.stdout.splitlines()
        assert lines[:2] == ["analyzer-sent 0", "analyzer-vision " + status], lines
        assert len(lines) == 3 and lines[2].startswith("analyzer-vision-result "), lines
        parsed = json.loads(lines[2].split(" ", 1)[1])
        assert parsed["status"] == status, parsed
    # Failed cloud request cannot suppress the independently calculated IPC observations.
    case_two_detections(tacvm, analyzer, receiver, camera, directory,
                        dict(env, TACOS_TEST_VISION_MODE="api-error"))
    assert started.exists()


def main():
    tacc, tacvm, source, camera = sys.argv[1:]
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        analyzer, receiver = directory / "analyzer.bc", directory / "receiver2.bc"
        compile_tc(tacc, Path(source), analyzer)
        compile_tc(tacc, HERE / "receiver2.tc", receiver)

        case_two_detections(tacvm, analyzer, receiver, camera, directory)
        case_empty_frame(tacvm, analyzer, camera, directory)
        case_vision(tacvm, analyzer, receiver, camera, directory)
        case_map_absent(tacvm, analyzer, camera, directory)
        case_camera_failure(tacvm, analyzer, camera, directory, "camera-unavailable",
                            "CAMERA_UNAVAILABLE")
        case_camera_failure(tacvm, analyzer, camera, directory, "detection-failed",
                            "DETECTION_FAILED")
        case_missing_sensor(tacvm, analyzer, camera, directory, "no-position",
                            "analyzer-location-unavailable", position=False)
        case_missing_sensor(tacvm, analyzer, camera, directory, "no-heading",
                            "analyzer-heading-unavailable", heading=False)
        case_missing_sensor(tacvm, analyzer, camera, directory, "no-observer",
                            "analyzer-missing-observer", observer="")
    print("analyzer_tc_live_e2e passed: 0/2 detections, absent Map, camera, position, "
          "heading and observer failures, separate vision statuses and fallback")


if __name__ == "__main__":
    main()
