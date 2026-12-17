# Tactical Map client on .tc (#143)

`map.tc` owns the event loop, target state, team classification, projection,
labels and redraws. It is compiled by `tacc` and runs in its own `tacvm`
process. Analyzer is a second independent `.tc`/VM process. Go Map is retained
as a regression prototype; it is not the application implementation here.

## Integration base

This increment is built on PR [#172](https://github.com/itmo-mobile-app/tac-os/pull/172),
revision `a9888f26ea2ace39c71c51afdf94e564478e66ff`, which supplies bounded
IPC, VM launch configuration and the initial two-client integration. That PR
is a dependency, not new #143 work. Apply the #143 files after that revision
(or after its merge into `main`); applying only this patch to the older main
will not provide `runtime.launchConfig` or `runtime.ipc_poll`.

No Compiler, VM, Runtime, Broker, Target Service or production WM implementation
is changed by this increment. Existing `window.*`, `broker.*`, `time.nowMs`,
JSON helpers and bounded IPC APIs are used without new signatures or wire fields.

## Map configuration and display

Run `./start-map` for the desktop view. Each client reads its own local
image and bounds from its profile. On first use it displays the bundled map.
The gear or `--image FILE --bounds SOUTH NORTH WEST EAST` changes the saved
selection. Use `--client-dir DIR` for an independent profile. Each profile
remembers its own team color after the first in-window selection. The Map
toolbar shows the active color. Wheel and drag events adjust a transient
viewport. Phone fixes include an accuracy area. The phone heading is passed
only to the Analyzer for its calculation; Map draws no compass. The USB camera
retries on the same handset after a disconnect. [Desktop controls](../../../docs/testing/session-map.md)
The desktop launcher (`app/map/launch_session.py`) supplies the operator's
team color, UI assets and an initial view. Map draws a settings gear over
the top-left corner of the map. A click sends the `settings` action to the
launcher on the VM's local socket. Map presents the settings panel in its
current window and forwards clicks, typed text and editing keys through
that socket. The launcher prepares the panel bitmap, applies local image
and bounds changes, and handles the phone connection. Returning to the map
shows the latest position and phone status in the same display mode.

The camera button beside the gear opens a live thumbnail over the map.
The host supplies the latest frame on the same local view channel. Map
keeps its geographic projection and moves the thumbnail away from the
operator's marker. Clicking the active button or opening settings stops
the camera. [Desktop camera contract](../../../spec/map-rendering.md#local-camera-in-the-desktop-map)

Connect the S23 from the settings panel or pass `--live-phone-position` at
startup. The phone browser requests location permission when the operator
taps **Start sharing**. The `--manual-position`, `--test-position`,
`--ip-position` and `--phone-position` options supply a static starting
position. The IP option estimates the public IPv4 network exit, and the
one-time phone option requests a single reading from the Android browser.
`--no-settings` retains the launch-only view and its title labels for
one-time positions. [Operator instructions](../../../docs/testing/session-map.md)

The desktop network page optionally enables a Broker connectivity check.
Map uses its existing Runtime socket and a fresh diagnostic topic to verify
each round trip. The desktop launcher saves the endpoint and opt-in per
profile, schedules probes and backs off on failure. The status badge
reflects this check only. No desktop phone fix, camera frame or local map
appears on the wire. [Connection contract](../../../spec/map-rendering.md#desktop-broker-connection)

With `--observer-id ID` the launcher runs the Analyzer while the camera is
live and sets `app.tacticalMarks` and `ipcSocket`. The desktop Map then
draws Analyzer Observations at once, publishes them on `observations` over
the same Broker session and shows Targets from `targets.updated`, like the
configured client. [Tactical marks](../../../spec/map-rendering.md#tactical-marks-in-the-desktop-map)

### Configured Broker client

The existing VM `--config` option supplies these Map-owned fields in `app`:

| Field | Meaning |
| --- | --- |
| `image` | Absolute PNG path accessible to WM; this increment uses the existing 960x640 test area |
| `uiDirectory` | Absolute path to `app/map/assets/map-ui` accessible to WM |
| `brokerHost` | Numeric Broker IP address |
| `brokerPort` | Broker TCP port |
| `teamColor` | The operator's own team, `red` or `blue`; it is not inferred from `observerId` |

Use the existing host fields `ipcSocket`, `wmSocket`, `wmEventSocket` to isolate
clients. Analyzer and Map share only their pair's IPC path. No `app` config
preserves the original #139 fixed-data screen and all of its pixel tests.

- Every Observation and Target carries `team` (`red`, `blue` or `unknown`).
  Centers of the own team are green, of the other team red, regardless of the
  source. An `unknown` team is gray with a `?` glyph.
- A blue outer ring and `C` label identify pending local evidence. `C080%` means
  80% **Observation.confidence**, not server probability. The frame is presented
  before attempting the six-field publication to `observations`.
- A white ring and `P` label identify a server Target. `P090%` means 90%
  **Target.probability**. Map never computes aggregation or time decay. Opacity
  retains `round(255 * (0.25 + 0.75 * value))` from the rendering specification.
- `A0007S` means seven whole seconds since `timestamp` for a local observation,
  or `lastSeenAt` for a Target. Age refreshes while no messages arrive and while
  offline, once per wall-clock second when a frame is available. Clock skew into
  the future displays zero; ages over 9999 seconds display `9999S+`.
- The 960x640 north-up, east-right projection, inclusive bounds and nearest-pixel
  clamping remain those of `spec/map-rendering.md`. Outside markers are omitted.
- Labels and the compact legend are PNG assets passed through `DRAW_IMAGE`;
  there is no new text API. `generate.py` regenerates those assets with Python's
  standard library. Labels are kept inside the window; crowded labels can overlap.

These are app display choices for this increment, not changes to shared
Observation/Target schemas or elimination/match rules.

## State, validation and failures

Map retains at most one network record per server `targetId` and one pending
local record per team, up to 64 of each; a full state drops its record with the
oldest `lastSeenAt` for a newer one and ignores an older one. A Target with
probability 0 (published once when the target goes stale) is removed. Accepted
objects are reserialized to their six canonical state fields before storage;
whitespace-heavy external JSON cannot accumulate inside the JSON arrays. Runtime/VM-owned String lifetimes are used unchanged.

A newer server timestamp replaces its older record. Equal timestamps still
accept probability updates, including decay. An older server record is ignored.
Pending local evidence is cleared only when a server Target of the same team
has a `lastSeenAt` at least its timestamp and lies at most 20 m from it, the
Target Service merge radius. A Target of another player of that team elsewhere
does not clear it, and a local observation older than a nearby Target of its
team is not drawn and removes the older local mark of that team. A later local
observation remains visible over the last network state until confirmed; the two
sources can temporarily have different locations. Older local observations do not roll displayed state backwards.

IPC polling handles one validated Observation per turn and retains partial
frames between bounded calls. Invalid IPC affects only the offending connection;
Map continues polling Broker and window events. Before reading a Broker payload,
Map checks `json.validateTarget`. Invalid domain updates are ignored and logged;
a subsequent valid update on that connection still works.

If Broker is initially unavailable or its transport fails, Map keeps the accepted
state, adds `STALE SERVER OFFLINE / LAST KNOWN TARGETS`, continues aging and
accepting local observations, and remains closeable. Marker probabilities are
not locally decayed or zeroed. No reconnect, resend queue, acknowledgements or
heartbeat is invented. A silent Target Service behind a still-connected Broker
cannot be distinguished from an idle service using the current protocol; age
remains visible in that situation. Restart Map to reconnect.

Window close stops the event loop, calls `broker.close` and `window.close`,
and normal Runtime teardown removes the owned IPC socket. WM stays running.
A window-close event during drawing follows #172's Runtime handling. Blocking
legacy `runtime.ipc_receive` is not used in the configured loop.

## Reproducible Linux verification

Prerequisites: the integration base above, JDK 17, Go 1.22+, CMake, C++17,
Python 3 and the repository's build dependencies. From the repository root:

```sh
(cd compiler && bash ./gradlew --no-daemon installDist test)
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DTACOS_SANITIZE=ON
cmake --build build --parallel 4
ctest --test-dir build --output-on-failure --no-tests=error \
  -R '^(map_tc_client_e2e|tactical_system_e2e|map_tc_window_e2e|map_tc_projection_e2e)$'
```

`map_tc_client_e2e` is a required Linux CTest in the existing Build workflow,
with Go race detection and actual Compiler/VM/Runtime processes. It checks:

- Analyzer -> IPC -> Map -> real Broker, exact six-field Observation publication;
- local display before a server Target, team colors independent of local/network
  origin, probability labels/opacity and age refresh without messages;
- invalid IPC and invalid Target recovery with a positive valid-update control;
- older server updates, retained state, stale banner and continuing age after
  disconnect, initial Broker unavailability and local operation without a server;
- closing while an IPC peer holds an unfinished frame, one window per Map,
  successful VM exit, WM survival and IPC/socket/process cleanup.

The companion `tactical_system_e2e` from #172 remains enabled and checks real
Target Service/DBMS aggregation and recovery with two separate Analyzer/Map
pairs. Map-specific tests publish controlled Targets through real Broker to
isolate UI and invalid-domain cases; that does not substitute for the full
server-chain test. Existing projection, fixed-screen and Go Map tests remain.

### Native SDL2/X11 capture

Install `libsdl2-dev`, `xvfb`, `openbox`, `xdotool`, `imagemagick` and `xauth`
for the virtual-X11 check. Build real native WM and Target Service:

```sh
(cd window-manager && go build -tags sdl -o ../build/wm-sdl ./cmd/wm-server)
(cd target-service && go build -o ../build/target-service .)
```

With no other WM using `/tmp/tacos-wm-events.sock`, on a Linux X11 desktop:

```sh
python3 tests/map-tc/run-native-client.py --build build \
  --wm build/wm-sdl --target-service build/target-service \
  --output /tmp/map-tc-native
```

Or use a virtual display:

```sh
xvfb-run -a -s '-screen 0 1100x800x24 -nolisten tcp' sh -c '
  openbox >/tmp/map-openbox.log 2>&1 & ob=$!
  trap "kill $ob 2>/dev/null || true" EXIT
  sleep 1
  python3 tests/map-tc/run-native-client.py --build build \
    --wm build/wm-sdl --target-service build/target-service \
    --output /tmp/map-tc-native
'
```

The script first runs the actual Analyzer and Map VMs without Target Service,
checks their six-field publications and captures the local screen. It then
starts real DBMS/Target Service and publishes three controlled Observations
through Broker. Target Service produces all three displayed Targets. It waits
until Map has actually presented them, captures the server screen, stops Broker,
captures stale state and closes via X11 Alt+F4. It does not generate a preview
or inject Targets directly into WM. It writes logs, images and a result record.

Images and verification notes of the #143 run, before #187, are in
[`docs/testing/map-tc-client`](../../../docs/testing/map-tc-client/README.md).
Vision input comes from the deterministic fake helper and no internet is
required by these checks. Live
camera/vision integration, eliminated-player rules and offline synchronization
are outside #143.
