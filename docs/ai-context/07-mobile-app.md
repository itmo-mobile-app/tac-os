# Mobile application

Status: draft

This document describes the current client-side application model of `tac-os`.

The user interacts with one Tactical App.

Internally, the application is split into separate processes so that IPC is used in a real application scenario.

## Process model

The current model uses at least two application processes:

```text
Tactical App
├── Analyzer process
└── Map process
```

Each process runs its own VM instance and Runtime state.

Conceptually:

```text
Analyzer process
└── VM
    └── Runtime

Map process
└── VM
    └── Runtime
```

The two processes communicate through the project's IPC mechanism.

## Analyzer process

The Analyzer is responsible for producing local target observations.

Its responsibilities include:

- calling `camera.detectMarkers()` through Runtime for ArUco marker ids, angles, and distances;
- consuming a separate, host-authorized still-image vision result for the required demonstration
  (#141 provides the Runtime interface; #179 integrates it; real-provider acceptance is #142);
- reading device position and orientation through Runtime;
- deriving observation confidence; the policy is proposed in `spec/analyzer-observation.md` and not yet agreed;
- calculating global coordinates from device position, heading, detection angle, and distance;
- creating an `Observation`;
- sending observations to Map over the separate application IPC.

Camera capture and ArUco recognition are delegated to a private Go helper process behind the
C++ Runtime Camera API. It is not a third application process and does not replace Analyzer.
Its outputs are camera-relative; Analyzer calculates global coordinates and builds observations.
The initial VM call is `camera.detectMarkers() -> String`, returning a JSON
array of detections; a full typed `Detection[]` interface is deferred until
native collections are available. The private helper wire protocol is
specified in `spec/camera-detector-protocol.md` and is not accessible from
`.tc` code. The Camera API and deterministic helper contract are implemented.

### AI recognition requirement and existing marker detector

The October 2026 instructor update requires actual AI-based recognition of visible people.
OpenRouter is the recorded NFR-1/C-8 demonstration exception. PR #174 implements
`vision.recognize()` and `vision.status(result)` for owner review; the standalone
`vision_tc_e2e` exercises the deterministic helper. PR #179 calls the same API
from the actual Analyzer after attempting local IPC delivery, and extends
`analyzer_tc_live_e2e` with deterministic vision statuses and fallback.
Real-provider acceptance remains tracked in #142.

The Go/OpenCV detector continues to supply marker identity and geometry through
the unchanged `DETECT` contract. The AI result supplies a separate presence status
and optional image region, never a marker ID or world coordinates. Local operation
does not require the cloud. Live frame ownership, consent and temporal alignment
remain open. See [vision verification](../vision/openrouter-integration.md).

Analyzer does not own shared aggregation or system-wide target probability.

## Map process

The Map process owns the main application UI.

Its responsibilities include:

- displaying a simple 2D tactical map;
- displaying target markers;
- displaying target probability;
- receiving local observations from Analyzer through IPC;
- publishing observations to the central system;
- receiving aggregated target updates;
- updating the visible map state.

The configured `.tc` Map owns the UI, including team classification, probability,
confidence, age and the offline banner. The Go Map is retained for regression.

### Coordinate-only .tc increment (#109)

`app/map/tc/projection.tc` contains a first coordinate calculation on the custom language
using the Float contract #106. It applies both map projection formulas, checks inclusive geographic
bounds, clamps the east/south edges to the last pixel position as Float, and self-checks center,
corners, fractional coordinates and outside points. Integer rounding/conversion is deferred.

The required CTest `map_tc_projection_e2e` runs the real Compiler and VM and compares output
with the expected fixture labels. It was verified on Linux on 2026-11-04 against Compiler PR #120 and VM PR #116.
Both Float implementations have since been merged into `main`.
This source does not draw windows, use Broker or replace the Go Map. See `app/map/tc/README.md`
for exact revisions, verification results and outstanding dependency checks. The independent #99
Broker integration and Runtime-to-WM contracts are unchanged.

### Analyzer coordinate calculation on .tc (#138)

`app/analyzer/tc/observation.tc` implements the calculation in
`spec/analyzer-observation.md`, including trigonometry and the 16 reference vectors.
PR #169 added actual Observation construction and IPC; #172 added the configured
Runtime camera/pose path; #176 adds independent formula and bounded failure tests
with deterministic camera input. See [Analyzer verification](../../app/analyzer/tc/README.md).

### First .tc Map screen (#139)

The unconfigured `map.tc` entry remains the fixed-window regression fixture.
The configured entry now receives real IPC and Broker messages, uses the
existing WM commands and renders local and remote state (#172/#175).
`map_tc_window_e2e`, `map_tc_client_e2e` and `tactical_system_e2e` cover
different levels of verification; the native Linux report is linked from
[Map client](../../app/map/tc/CLIENT.md).

## IPC scenario

The primary local IPC scenario is:

```text
Analyzer
   ↓
OBSERVATION (finished geographic coordinates)
   ↓
IPC
   ↓
Map
```

`spec/ipc.md` defines the `"OBSERVATION"` message, a Unix-domain stream
socket, newline-delimited JSON and at-most-once delivery. Map does not compute
coordinates; it forwards the same six-field `Observation` to Broker without
the IPC `type` field.

The purpose of this split is to demonstrate communication between separate processes of one application.

## Central communication

The Map process currently acts as the client-side integration point with the central system.

Conceptually:

```text
Analyzer
   ↓ IPC
Map
   ↓ publish Observation
Broker
```

Aggregated target updates return through:

```text
Broker
   ↓ TargetUpdated
Map
   ↓
2D map
```

The TCP Broker protocol is fixed in `spec/broker-protocol.md`; the actual topics
are `observations` and `targets.updated`.

## Target coordinates

The client calculates target coordinates using:

- current device coordinates;
- device orientation;
- target direction relative to the device/camera;
- estimated target distance.

The intended project scenario uses relatively short distances, so the coordinate calculation may remain intentionally simple.

The implemented local approximation and confidence policy are documented in
`spec/analyzer-observation.md`; field calibration is still open.

## Target identification

Targets are expected to have recognizable markers or identifiers.

The initial design avoids complex target matching.

If multiple clients detect the same target identifier, the central system treats the reports as observations of the same physical target.

## UI

The UI is intended to remain minimal.

The main required visual feature is a simple 2D tactical map containing target markers.

The current Map uses native WM drawing. The following WebView idea remains
unimplemented and is not required by the current native demonstration.

Possible model:

```text
.tc application logic
   ↓
Runtime WebView API
   ↓
WebView bridge
   ↓
HTML / CSS / JavaScript
   ↓
2D map UI
```

The exact WebView implementation is not fixed yet.

## Activity model

Concrete Activities belong to application code.

Possible Activities include:

- Map Activity;
- Analyzer Activity or Analyzer-related UI.

The actual camera analysis may continue in the separate Analyzer process regardless of which Activity is currently visible.

The minimal lifecycle and native close handling are documented in
`spec/activity-lifecycle.md` and verified by #173. Multiple Activities and
general navigation are still open.

## Local and shared target state

The application may temporarily display a locally detected target before the central system responds.

The shared authoritative state is produced by the Target Service and returned as aggregated `Target` updates.

This distinction allows:

- immediate local feedback;
- later replacement or correction using shared state.

The configured Map implements local-first rendering and distinguishes local
confidence from aggregated probability. See `app/map/tc/CLIENT.md`.

## Failure handling

- Broker transport loss retains accepted Map state, displays a stale banner,
  and keeps the window closeable. Automatic reconnection and replay are absent.
- Invalid IPC/Target input is rejected without stopping the configured Map.
- Missing device pose prevents Observation creation. A camera Runtime error
  ends Analyzer with a controlled nonzero status; automatic supervision is absent.
- A silent Target Service behind a connected Broker cannot be distinguished
  from an idle one using the current protocol.
- Real sensors, frame alignment, long-running resource budgets and general
  exception handling remain open.

## Design rules

- Analyzer and Map are processes of one application, not separate products.
- Analyzer produces observations; it does not own shared target state.
- Map owns the user-facing tactical view.
- Shared probability is calculated by the central Target Service.
- IPC is used for local process-to-process communication.
- Broker communication is used for client-to-central-system messaging.
- UI implementation should remain minimal.
- Do not add complex map, navigation, background-service, or offline-sync behavior unless required by the project scenario.

## Tactical Map client (#143)

`app/map/tc/map.tc` now extends the #172 configured event loop with explicit
`ownTeam` (0..5), green own/red opponent centers independent of message origin,
blue pending-local rings, separate confidence/probability labels and per-target
age refreshed while idle/offline. A visible stale banner retains accepted state
on Broker failure. Invalid Target payloads are validated before getters; older
records cannot roll newer state backwards. Bounded canonical per-marker state
and the #139 unconfigured regression entry remain.

This increment depends on PR #172 revision `a9888f26`, which supplies IPC polling,
launch configuration and the initial two-client scenario; it does not duplicate
those platform changes. `CLIENT.md` documents the app configuration, limits,
required `map_tc_client_e2e` plus system E2E and real Linux SDL2/X11 evidence.
The shared wire formats and Runtime/WM APIs are unchanged by #143.
