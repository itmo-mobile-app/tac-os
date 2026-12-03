# Analyzer on the custom language: coordinates, confidence and IPC (#138)

Status: the real `observation.tc` is compiled by `tacc`, executed by `tacvm`
and sends **calculated** seven-field IPC Observations to an independent VM
process. It uses the existing `runtime.ipc_send` and the approved #127
String/JSON helpers, not a prebuilt Observation JSON fixture.

## What the source implements

- The 16 reference vectors of `spec/analyzer-observation-vectors.json` still
  exercise coordinate geometry, rejection rules and local confidence. The
  `sinDeg`/`cosDeg` functions remain implemented in `.tc` through the
  12-term Maclaurin series; no trigonometry Runtime API was introduced.
- `transmitDetections` decodes a JSON detection array, validates each
  candidate using the same `.tc` rules, calculates latitude/longitude and
  confidence, assembles exactly six Observation fields plus the IPC `type`,
  and sends the resulting String via `runtime.ipc_send`.
- The fixture delivery exercises 0, 1 and 2 valid detections and a mixed
  invalid+valid batch. An invalid detection does not suppress a valid one.
  `timestamp` stays an exact Int, even above 2^53; floats use
  `text.fromFloat` without fixed-precision truncation.
- If Map is unavailable, each send returns `-1` without hanging or crashing
  the Analyzer. Successful local sends do not imply Map acknowledgement;
  delivery remains at-most-once.

## Verified boundary

`tests/analyzer-tc/receiver.tc` is a minimal **test Map IPC listener**, not
the final graphical Map. `analyzer_tc_ipc_e2e` starts two separate Linux
`tacvm` processes, receives and checks the four generated Observations, tests
the empty and invalid cases, and verifies socket cleanup. It separately runs
the same Analyzer without Map and checks bounded failure. Both it and
`analyzer_tc_observation_e2e` share the IPC socket resource lock.

## Linux acceptance commands

From the repository root (JDK 17, CMake, C++17, Python 3 required):

```bash
(cd compiler && bash ./gradlew --no-daemon installDist)
cmake -S . -B build
cmake --build build --parallel
ctest --test-dir build -R '^analyzer_tc_(observation|ipc)_e2e$' --output-on-failure
```

The original vector test compares stdout to
`tests/analyzer-tc/expected.txt`, which now includes the expected
`analyzer-ipc-unavailable` when Map is absent. The IPC test checks actual
messages received over the Unix socket and `analyzer-ipc-sent` when Map exists.

## Configured Analyzer in the two-client system test (#149)

With `tacvm --config` set for the app, Analyzer reads its `observerId`, samples
position, heading, camera detections and time through Runtime, and sends one
batch of calculated observations. The two-client test selects the existing
synthetic detector and device providers and uses a separate IPC path for
each client. See the [Linux system test](../../../tests/system-smoke/README.md#tactical-app-system-acceptance-149).

## Live path acceptance (#142)

`analyzer_tc_live_e2e` runs the real `observation.tc` through `tacc` and
`tacvm --config` against the fake detector helper and fixed device providers,
with a separate minimal `.tc` IPC test receiver, not the graphical Map. It checks
the received Observations against
an independent implementation of `spec/analyzer-observation.md`: coordinates,
confidence, exact field set, one shared timestamp per frame and socket cleanup.

Failure behavior, each case bounded in time and sending no Observation:

| Situation | Analyzer result |
| --- | --- |
| Empty detector frame | `analyzer-sent 0`, exit status 0 |
| Map not listening | `analyzer-sent -1`, exit status 0, diagnostic on stderr |
| Position or heading unavailable | `analyzer-location-unavailable` / `analyzer-heading-unavailable`, exit status 0 |
| Empty `observerId` | `analyzer-missing-observer`, exit status 0 |
| Camera error (`CAMERA_UNAVAILABLE`, `DETECTION_FAILED`) | Runtime error, the Analyzer process ends with a nonzero status |

A camera failure ends the process because `.tc` has no way to catch a Runtime
error (`spec/runtime-api.md`). A supervisor, not the Analyzer, must restart it.
Surviving a camera failure inside one process needs a language/VM decision.

```bash
ctest --test-dir build -R '^analyzer_tc_(observation|ipc|live)_e2e$' --output-on-failure
```

## Still-image AI recognition in Analyzer (#142, #141)

After sending the calculated ArUco observations, configured Analyzer calls
`vision.recognize()` and `vision.status(result)` once. The existing Runtime
consent and timeout rules apply. Valid status and normalized JSON are reported
as `analyzer-vision` and `analyzer-vision-result`; unavailable vision is
reported as `analyzer-vision-unavailable`. This does not change Observation
fields, IDs, geometry or confidence. An empty marker frame still creates no
Observation even if the image contains a person. Local IPC delivery does not
wait for the cloud call. An earlier fatal camera error still ends the process.

The extended `analyzer_tc_live_e2e` exercises the real Analyzer with the
existing deterministic vision helper: opt-in disabled, present/absent/uncertain
and provider failure alongside valid ArUco observations. It uses no credentials
or network. The graphical Map integration remains covered separately by
`tactical_system_e2e` and `map_tc_client_e2e`.

Real provider acceptance requires the operator's approved image and local
`OPENROUTER_API_KEY`; follow
[Runtime verification](../../../docs/vision/openrouter-integration.md#runtime-verification-141)
and run the actual Analyzer with a valid host configuration. The still-image
handoff does not establish synchronization with live ArUco frames. Do not
claim a real model run from deterministic tests.
