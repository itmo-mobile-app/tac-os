"""Live Analyzer acceptance test (#142, #187): the real device -> AI -> Observation -> IPC path.

The program under test is the real `observation.tc`, compiled by `tacc` and run by `tacvm
--config` as its own OS process. The person's box and band color come from the Runtime vision
client talking to a deterministic helper that stands in for OpenRouter, the pose and time from
the Runtime device providers. The expected coordinates are computed here with an independent
implementation of `spec/analyzer-observation.md`, not copied from the .tc code.

Failures must stay bounded: no hang, and no Observation for a missing position or heading.
An Observation is published only after a `present` result with a box (FR-2); every other status
and every provider failure suppresses it. Cycles start at least one second apart.
"""
import json
import math
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
EARTH_RADIUS_M = 6371000.0
CONFIDENCE_MAX = 0.9
CONFIDENCE_SCALE_M = 25.0
TAN_HALF_HFOV = math.tan(math.radians(70.0 / 2))
TAN_HALF_VFOV = TAN_HALF_HFOV * 9.0 / 16.0
PERSON_HEIGHT_M = 1.7
FIELDS = {"type", "observerId", "team", "latitude", "longitude", "confidence", "timestamp"}
LAT, LON, HEADING = 59.9505, 30.311, 90.0
# The box of the fake vision helper mode "present" (tests/vision/fake_helper.py).
BOX = (0.1, 0.3, 0.4)  # x, w, h
BOUND_S = 15


def expected_observation(lat=LAT, lon=LON, heading=HEADING):
    x, w, h = BOX
    angle = math.degrees(math.atan((2 * x + w - 1) * TAN_HALF_HFOV))
    distance = PERSON_HEIGHT_M / (2 * h * TAN_HALF_VFOV) / math.cos(math.radians(angle))
    bearing = math.radians((heading + angle) % 360.0)
    north = distance * math.cos(bearing)
    east = distance * math.sin(bearing)
    latitude = lat + math.degrees(north / EARTH_RADIUS_M)
    longitude = lon + math.degrees(east / (EARTH_RADIUS_M * math.cos(math.radians(lat))))
    confidence = CONFIDENCE_MAX / (1.0 + distance / CONFIDENCE_SCALE_M)
    return latitude, longitude, confidence


def compile_tc(tacc, source, output):
    done = subprocess.run([tacc, str(source), str(output)], text=True, capture_output=True,
                          timeout=60)
    assert done.returncode == 0, f"tacc failed for {source}:\n{done.stderr}"


def write_config(directory, name, ipc, observer="phone-A", position=True, heading=True,
                 latitude=LAT, **app):
    """`observer=None` omits the key; `latitude` overrides the Runtime position."""
    app = app if observer is None else {"observerId": observer, **app}
    config = {"ipcSocket": str(ipc), "app": app}
    if position:
        config["position"] = {"latitude": latitude, "longitude": LON}
    if heading:
        config["heading"] = HEADING
    path = directory / f"{name}.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def run_analyzer(tacvm, bytecode, config, environment=None, packets=None):
    """Run one Analyzer; `packets` are queued on a launcher update socket used as stdin."""
    started = time.monotonic()
    env = os.environ.copy()
    env.pop("TACOS_VISION_ALLOW_UPLOAD", None)
    env.pop("OPENROUTER_API_KEY", None)
    if environment is not None:
        env.update(environment)
    launcher = analyzer_input = None
    if packets is not None:
        launcher, analyzer_input = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        for packet in packets:
            launcher.send(json.dumps(packet).encode())
    try:
        done = subprocess.run([tacvm, str(bytecode), "--config", str(config)], text=True,
                              env=env, capture_output=True, timeout=BOUND_S + 17,
                              stdin=analyzer_input)
    finally:
        for end in (launcher, analyzer_input):
            if end is not None:
                end.close()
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


def check_two_observations(lines, before_ms, after_ms, team, pose=(LAT, LON, HEADING)):
    """Two cycles, one Observation each, with starts at least four seconds apart."""
    messages = [json.loads(line) for line in lines]
    assert len(messages) == 2, messages
    latitude, longitude, confidence = expected_observation(*pose)
    for message in messages:
        assert set(message) == FIELDS, message
        assert message["type"] == "OBSERVATION"
        assert message["team"] == team, message
        assert message["observerId"] == "phone-A"
        assert math.isclose(message["latitude"], latitude, abs_tol=1e-9), message
        assert math.isclose(message["longitude"], longitude, abs_tol=1e-9), message
        assert math.isclose(message["confidence"], confidence, abs_tol=1e-9), message
        assert type(message["timestamp"]) is int, message
        assert before_ms <= message["timestamp"] <= after_ms, message
    assert messages[1]["timestamp"] - messages[0]["timestamp"] >= 3950, messages


def vision_env(directory, mode, color=""):
    """Consented deterministic vision helper; `started` records each helper launch."""
    helper = directory / "vision-helper"
    if not helper.exists():
        helper.write_text((HERE.parent / "vision" / "fake_helper.py").read_text(encoding="utf-8"),
                          encoding="utf-8")
        helper.chmod(0o700)
    started = directory / "vision.pid"
    started.unlink(missing_ok=True)
    return {"TACOS_VISION_HELPER": str(helper),
            "TACOS_VISION_IMAGE": str(directory / "consented-fixture.png"),
            "TACOS_VISION_ALLOW_UPLOAD": "1",
            "TACOS_TEST_VISION_STARTED": str(started),
            "TACOS_TEST_VISION_MODE": mode,
            "TACOS_TEST_VISION_COLOR": color}, started


def case_two_cycles(tacvm, analyzer, receiver, directory, name="two", expected="red", **app):
    """`team` in `app` is the operator's tag (#199): it replaces the AI's red bracelet."""
    ipc = directory / f"{name}.sock"
    config = write_config(directory, name, ipc, cycles=2, **app)
    env, started = vision_env(directory, "present", "red")
    map_process = start_map(tacvm, receiver, directory, ipc)
    try:
        before = int(time.time() * 1000)
        done, _ = run_analyzer(tacvm, analyzer, config, env)
        after = int(time.time() * 1000)
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines() == ["analyzer-sent 1", "analyzer-sent 1"], done.stdout
        out, err = map_process.communicate(timeout=BOUND_S)
        assert map_process.returncode == 0, err
        check_two_observations(out.splitlines(), before, after, expected)
    finally:
        if map_process.poll() is None:
            map_process.kill()
            map_process.communicate(timeout=3)
    assert started.exists(), "present result must come from the vision helper"
    assert not ipc.exists(), "Map must remove its IPC socket after a normal shutdown"


def case_suppressed(tacvm, analyzer, directory):
    """FR-2: without a `present` result with a box nothing is sent, so the absent Map is never
    contacted."""
    config = write_config(directory, "suppressed", directory / "suppressed.sock")
    cases = [("absent", "analyzer-suppressed absent"),
             ("uncertain", "analyzer-suppressed uncertain"),
             ("present-no-box", "analyzer-rejected no-box"),
             ("present-far", "analyzer-rejected distance")]
    cases += [("api-error", "analyzer-suppressed unavailable: helper-failed"),
              ("http-429", "analyzer-suppressed unavailable: http-429")]
    cases += [(mode, "analyzer-suppressed unavailable: invalid-result")
              for mode in ("invalid", "legacy-schema", "invalid-color", "empty")]
    for mode, expected in cases:
        env, started = vision_env(directory, mode, "red")
        done, elapsed = run_analyzer(tacvm, analyzer, config, env)
        assert done.returncode == 0, f"{mode}: {done.stderr}"
        assert done.stdout.splitlines() == [expected], f"{mode}: {done.stdout}"
        assert "IPC Map unavailable" not in done.stderr, f"{mode}: an Observation was sent"
        assert started.exists(), f"{mode}: the vision helper was not consulted"
        assert elapsed < BOUND_S
    env, started = vision_env(directory, "present")
    env.pop("TACOS_VISION_ALLOW_UPLOAD")
    done, _ = run_analyzer(tacvm, analyzer, config, env)
    assert done.stdout.splitlines() == ["analyzer-suppressed unavailable: upload-not-authorized"], done.stdout
    assert not started.exists(), "Helper started without consent"


def case_map_absent(tacvm, analyzer, directory):
    config = write_config(directory, "absent", directory / "absent.sock")
    env, _ = vision_env(directory, "present")
    done, elapsed = run_analyzer(tacvm, analyzer, config, env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["analyzer-sent -1"], done.stdout
    assert "IPC Map unavailable" in done.stderr, done.stderr
    assert elapsed < BOUND_S


def case_repeated_cycles(tacvm, analyzer, directory):
    """A continuous run reports a repeated quiet state once instead of once per frame, and
    waits four seconds between the starts of two cycles."""
    quiet = write_config(directory, "quiet", directory / "quiet.sock", cycles=3)
    env, _ = vision_env(directory, "absent")
    done, elapsed = run_analyzer(tacvm, analyzer, quiet, env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["analyzer-suppressed absent"], done.stdout
    assert 8.0 <= elapsed < BOUND_S, elapsed

    # A summary of the frames since the previous one starts each later cycle (#194).
    stats = write_config(directory, "stats", directory / "stats.sock", cycles=3, statsIntervalMs=1)
    done, _ = run_analyzer(tacvm, analyzer, stats, env)
    summary = "analyzer-stats frames=1 sent=0 suppressed=1 unavailable=0 rejected=0 no-pose=0"
    assert done.stdout.splitlines() == ["analyzer-suppressed absent", summary, summary], done.stdout

    env, _ = vision_env(directory, "present-no-box")
    no_box = write_config(directory, "repeat", directory / "repeat.sock", cycles=2)
    done, _ = run_analyzer(tacvm, analyzer, no_box, env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == ["analyzer-rejected no-box"], done.stdout


def case_host_pose(tacvm, analyzer, receiver, directory):
    """The desktop launcher supplies the phone fix and the rear camera bearing (poseSource host).
    Without a band color the team is unknown."""
    pose = (59.9512, 30.3125, 135.0)
    fix = {"status": "fix", "latitude": pose[0], "longitude": pose[1], "accuracyM": 8,
           "headingDeg": 135}
    ipc = directory / "host.sock"
    config = write_config(directory, "host", ipc, position=False, heading=False,
                          poseSource="host", cycles=2)
    env, _ = vision_env(directory, "present")
    map_process = start_map(tacvm, receiver, directory, ipc)
    try:
        before = int(time.time() * 1000)
        # Only the newest packet counts, however long the queue grew during a vision call.
        done, _ = run_analyzer(tacvm, analyzer, config, env, [{"status": "stale"}] * 20 + [fix])
        after = int(time.time() * 1000)
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines() == ["analyzer-sent 1", "analyzer-sent 1"], done.stdout
        out, err = map_process.communicate(timeout=BOUND_S)
        assert map_process.returncode == 0, err
        check_two_observations(out.splitlines(), before, after, "unknown", pose)
    finally:
        if map_process.poll() is None:
            map_process.kill()
            map_process.communicate(timeout=3)

    missing = [([], "analyzer-location-unavailable"),
               ([{"status": "stale"}], "analyzer-location-unavailable"),
               ([dict(fix, latitude=85.0)], "analyzer-location-unavailable"),
               ([{k: v for k, v in fix.items() if k != "headingDeg"}], "analyzer-heading-unavailable"),
               ([fix, {"status": "stopped"}], "analyzer-location-unavailable"),
               ([fix] * 20 + [{"status": "stale"}], "analyzer-location-unavailable")]
    single = write_config(directory, "host-single", ipc, position=False, heading=False,
                          poseSource="host")
    for packets, expected in missing:
        env, started = vision_env(directory, "present")
        done, _ = run_analyzer(tacvm, analyzer, single, env, packets)
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines() == [expected], (packets, done.stdout)
        assert not started.exists(), "no image may be uploaded without a pose"


def case_invalid_config(tacvm, analyzer, directory, name, message, **missing):
    config = write_config(directory, name, directory / f"{name}.sock", **missing)
    env, started = vision_env(directory, "present")
    done, _ = run_analyzer(tacvm, analyzer, config, env)
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines() == [message], done.stdout
    assert not started.exists(), f"{name}: no image may be uploaded"


def main():
    tacc, tacvm, source = sys.argv[1:]
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)
        analyzer, receiver = directory / "analyzer.bc", directory / "receiver2.bc"
        compile_tc(tacc, Path(source), analyzer)
        compile_tc(tacc, HERE / "receiver2.tc", receiver)

        case_two_cycles(tacvm, analyzer, receiver, directory)
        case_two_cycles(tacvm, analyzer, receiver, directory, "tagged", "blue", team="blue")
        case_suppressed(tacvm, analyzer, directory)
        case_map_absent(tacvm, analyzer, directory)
        case_repeated_cycles(tacvm, analyzer, directory)
        case_host_pose(tacvm, analyzer, receiver, directory)
        case_invalid_config(tacvm, analyzer, directory, "no-position",
                            "analyzer-location-unavailable", position=False)
        case_invalid_config(tacvm, analyzer, directory, "far-north",
                            "analyzer-location-unavailable", latitude=85.0)
        case_invalid_config(tacvm, analyzer, directory, "no-heading",
                            "analyzer-heading-unavailable", heading=False)
        case_invalid_config(tacvm, analyzer, directory, "empty-observer",
                            "analyzer-missing-observer", observer="")
        case_invalid_config(tacvm, analyzer, directory, "no-observer",
                            "analyzer-missing-observer", observer=None)
        case_invalid_config(tacvm, analyzer, directory, "long-observer",
                            "analyzer-invalid-observer", observer="o" * 65)
        case_invalid_config(tacvm, analyzer, directory, "bad-cycles",
                            "analyzer-invalid-cycles", cycles=-1)
        case_invalid_config(tacvm, analyzer, directory, "bad-pose-source",
                            "analyzer-invalid-pose-source", poseSource="phone")
        case_invalid_config(tacvm, analyzer, directory, "bad-stats",
                            "analyzer-invalid-stats-interval", statsIntervalMs=0)
        case_invalid_config(tacvm, analyzer, directory, "bad-team",
                            "analyzer-invalid-team", team="unknown")
    print("analyzer_tc_live_e2e passed: AI-gated cycles four seconds apart, team, suppression, "
          "failure codes, stats, operator team, absent Map, launcher pose, position, heading and configuration failures")


if __name__ == "__main__":
    main()
