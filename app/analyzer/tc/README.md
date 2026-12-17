# Analyzer on the custom language: coordinates, confidence and IPC (#138)

Status: the real `observation.tc` is compiled by `tacc`, executed by `tacvm`
and sends **calculated** seven-field IPC Observations to an independent VM
process. It uses the existing `runtime.ipc_send` and the approved #127
String/JSON helpers, not a prebuilt Observation JSON fixture.

## What the source implements

- The 14 reference vectors of `spec/analyzer-observation-vectors.json`
  exercise the box geometry, coordinate calculation, rejection rules, team
  and local confidence. `sinDeg`, `cosDeg` and `atanDeg` are implemented in
  `.tc` through Maclaurin series; no trigonometry Runtime API was introduced.
- `deliver` takes one vision result (`present` with a box), derives the
  angle and distance of the person from the box, calculates
  latitude/longitude and confidence, assembles exactly six Observation
  fields (with `team` from the bracelet color) plus the IPC `type`, and
  sends the resulting String via `runtime.ipc_send`.
- The fixture delivery exercises an `absent` result, a `present` result
  without a box and three confirmed people with a red, a blue and no
  bracelet color (`unknown`). Only the three people with a box are sent.
  `timestamp` stays an exact Int, even above 2^53; floats use
  `text.fromFloat` without fixed-precision truncation.
- If Map is unavailable, each send returns `-1` without hanging or crashing
  the Analyzer. Successful local sends do not imply Map acknowledgement;
  delivery remains at-most-once.

## Verified boundary

`tests/analyzer-tc/receiver.tc` is a minimal **test Map IPC listener**, not
the final graphical Map. `analyzer_tc_ipc_e2e` starts two separate Linux
`tacvm` processes, receives and checks the three generated Observations, tests
the absent and no-box cases, and verifies socket cleanup. It separately runs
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
position, heading and time through Runtime, asks the vision helper for the
person's box and bracelet color and sends at most one calculated Observation
per frame. The optional `cycles` and `poseSource` keys are described in
[the specification](../../../spec/analyzer-observation.md#configured-loop). The two-client test selects the
deterministic vision helper (`tests/vision/fake_helper.py`) and the device
providers and uses a separate IPC path for each client. See the [Linux system test](../../../tests/system-smoke/README.md#tactical-app-system-acceptance-149).

## Live path acceptance (#142)

`analyzer_tc_live_e2e` runs the real `observation.tc` through `tacc` and
`tacvm --config` against the fake vision helper and fixed device providers,
with a separate minimal `.tc` IPC test receiver, not the graphical Map. It checks
the received Observations against
an independent implementation of `spec/analyzer-observation.md`: coordinates,
confidence, team, exact field set, one Observation per frame, frame starts at
least four seconds apart, failure codes, the `analyzer-stats` summary and socket cleanup.

Failure behavior, each case bounded in time and sending no Observation:

| Situation | Analyzer result |
| --- | --- |
| AI result `absent` or `uncertain` | `analyzer-suppressed absent` / `analyzer-suppressed uncertain`, exit status 0 |
| Vision unavailable (no opt-in, provider error, invalid result) | `analyzer-suppressed unavailable: <code>`, for example `http-429`, exit status 0 |
| `present` without a box | `analyzer-rejected no-box`, exit status 0 |
| Person farther than 100 m | `analyzer-rejected distance`, exit status 0 |
| Map not listening | `analyzer-sent -1`, exit status 0, diagnostic on stderr |
| Position or heading unavailable or out of range | `analyzer-location-unavailable` / `analyzer-heading-unavailable`, exit status 0, no vision call |
| Missing or empty `observerId` | `analyzer-missing-observer`, exit status 0 |
| `observerId` longer than 64 bytes | `analyzer-invalid-observer`, exit status 0 |
| Invalid `cycles`, `poseSource` or `statsIntervalMs` | `analyzer-invalid-cycles` / `analyzer-invalid-pose-source` / `analyzer-invalid-stats-interval`, exit status 0 |

The test also covers repeated cycles (a repeated quiet state is logged once)
and the launcher pose channel (`poseSource: "host"`): the latest packet wins,
and a stale or incomplete pose suppresses the frame without an upload.

A Runtime error still ends the process because `.tc` has no way to catch it
(`spec/runtime-api.md`). A supervisor, not the Analyzer, must restart it: the
desktop launcher reports an unexpected exit once and restarts the Analyzer
with the next camera start.

```bash
ctest --test-dir build -R '^analyzer_tc_(observation|ipc|live)_e2e$' --output-on-failure
```

## Still-image AI recognition in Analyzer (#142, #141, #187)

For each frame with a usable pose, configured Analyzer calls
`vision.recognize()` once, before IPC delivery; the starts of two frames are at
least 1000 ms apart (`time.sleep`). The existing Runtime consent and timeout
rules apply. An Observation is sent only for `present` with a box (FR-2):
`absent`, `uncertain` and unavailable vision suppress the frame, and `present`
without a box is rejected. A frame without a usable pose uploads nothing.

The box gives the angle and distance of the person. The team tagged by the operator in the
`team` launch setting (#199) becomes `Observation.team`; without it, the color from
`vision.teamColor(result)` (the team bracelet or armband) does: `red`, `blue`, or `unknown`
without a color (FR-6). One
frame gives at most one Observation; Target Service assigns its `targetId`.

The extended `analyzer_tc_live_e2e` exercises the real Analyzer with the
deterministic vision helper: opt-in disabled, present/absent/uncertain,
`present` without a box or too far away, provider failure, and invalid and
legacy results. It uses no credentials or network. The graphical Map
integration remains covered separately by `tactical_system_e2e`,
`map_tc_client_e2e`, `map_session_background_two_clients` and
`map_session_desktop_analyzer`.

Real provider acceptance requires the operator's approved image and local
`OPENROUTER_API_KEY`; follow
[Runtime verification](../../../docs/vision/openrouter-integration.md#runtime-verification-141)
and run the actual Analyzer with a valid host configuration. The desktop
session runs it on the USB phone camera with `--observer-id`; see the
[Map acceptance guide](../../../docs/testing/desktop-map-acceptance.md#6-check-tactical-marks).
Do not claim a real model run from deterministic tests.
