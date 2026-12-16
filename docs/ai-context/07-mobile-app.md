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

- calling `vision.recognize()` through Runtime for the presence, image box and bracelet color of a
  player in the latest frame of the USB phone camera, using the selected OpenRouter provider;
- reading device position and camera heading through Runtime or from the desktop launcher;
- applying the team classification requirement in FR-6: the bracelet color gives `red` or `blue`,
  otherwise `unknown`;
- deriving observation confidence by the policy in `spec/analyzer-observation.md`;
- calculating global coordinates from device position, heading and the angle and distance derived
  from the image box;
- creating an `Observation`;
- sending observations to Map over the separate application IPC.

The ArUco marker detector and `camera.detectMarkers()` were removed in #187. Runtime passes the
authorized still image to a separate helper executable (`openrouter-vision`). It is not a third
application process and does not replace Analyzer. The vision result is a JSON String read with
`vision.status`, `vision.bbox` and `vision.teamColor`; Analyzer calculates global coordinates and
builds observations.

### AI recognition requirement

As of the October 2026 instructor update, the final demonstration must include real
AI-based recognition of players/targets from camera imagery. OpenRouter is the
selected provider under the NFR-1/C-8 exception recorded on 19 November 2026.
Since #187 the model's image box is the only source of the camera-relative angle and
distance, and the bracelet color the only source of the team.
AI inference must not be presented as providing stable player IDs, calibrated
distances or geolocation unless those capabilities are separately validated.

The December sprint defines the publication and failure requirements in FR-2.
In the desktop session the launcher supplies the latest USB phone frame
(`spec/map-rendering.md` → "Tactical marks in the desktop Map"). The proposed
Runtime interface still requires review.
See `docs/ai-context/02-open-questions.md` → "AI target recognition".

The Analyzer should not contain shared target aggregation logic.

It should not calculate the final system-wide target probability.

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

The exact UI structure is not fixed yet.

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

`app/analyzer/tc/observation.tc` implements the calculation of `spec/analyzer-observation.md` in the
custom language: angle and distance from the image box, bearing, target latitude and longitude, the
validation rules, the team and the local confidence. `sin`, `cos` and `atan` are written in `.tc`
source. The program checks itself against the 14 vectors of `spec/analyzer-observation-vectors.json`;
the required CTest `analyzer_tc_observation_e2e` runs the real Compiler and VM.

With a launch configuration it runs the frame loop (device pose, vision result, `Observation`, IPC
delivery) and sends the Observations to Map. See `app/analyzer/tc/README.md`.

### First .tc Map screen (#139)

`app/map/tc/map.tc` renders one fixed Target through the Window Runtime from #136.
Projection, inclusive geographic bounds, nonnegative nearest-pixel rounding/clamping and marker
opacity are calculated in `.tc`, using existing scalar operations. No Float cast or new Runtime
math API is added. The required `map_tc_window_e2e` checks real WM/headless frame pixels,
outside-target omission, native/explicit closure and repeated launches.

This increment depends on the merged Window Runtime PR #156 and its owner review; it does not
assert that the proposed #128 interface is approved. Target data is a five-field scalar fixture,
not JSON parsed through the pending #127/#132/#133 APIs. Broker/IPC reception on `.tc` belongs to
the next increment; the working Go Map (#99) and coordinate regression (#109) remain available.
See `app/map/tc/WINDOW.md` for the dependency revision, Linux commands and verification evidence.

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

The exact network transport and Broker protocol are not fixed yet.

## Target coordinates

The client calculates target coordinates using:

- current device coordinates;
- device orientation;
- target direction relative to the device/camera;
- estimated target distance.

The direction and distance are estimated from the player's image box, the camera's field of view
and an assumed player height (FR-3).

The intended project scenario uses relatively short distances, so the coordinate calculation may remain intentionally simple.

The calculation is defined in `spec/analyzer-observation.md`.

## Target identification

Players wear a bracelet in their team color. It gives the team, not the identity of a player, so
the client does not identify targets.

Target Service assigns each observation to the nearest active target of the same team within 20 m
or starts a new target with a server-assigned `targetId` (FR-15, `spec/target-aggregation.md`).

## UI

The UI is intended to remain minimal.

The main required visual feature is a simple 2D tactical map containing target markers.

A WebView may be used to simplify implementation.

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

The exact Activity lifecycle and navigation model are not fixed yet.

## Local and shared target state

The application may temporarily display a locally detected target before the central system responds.

The shared authoritative state is produced by the Target Service and returned as aggregated `Target` updates.

This distinction allows:

- immediate local feedback;
- later replacement or correction using shared state.

The exact behavior is not fixed yet.

## Failure handling

Behavior for the following cases is still open:

- Broker unavailable;
- Target Service unavailable;
- Analyzer process unavailable;
- Map process restarted;
- IPC connection lost;
- stale target data;
- missing camera or location data.

These cases should remain simple unless the final project scenario requires more robust handling.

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

`app/map/tc/map.tc` now extends the #172 configured event loop with an explicit
`teamColor` (`red` or `blue`), green own/red opponent centers independent of message origin
(gray with `?` for the `unknown` team, #187), blue pending-local rings, separate
confidence/probability labels and per-target age refreshed while idle/offline. A visible stale
banner retains accepted state on Broker failure. Invalid Target payloads are validated before
getters; older records cannot roll newer state backwards. Bounded canonical state (one pending
local mark per team, cleared by a nearby Target of that team; one server mark per `targetId`,
removed at probability 0) and the #139 unconfigured regression entry remain.

This increment depends on PR #172 revision `a9888f26`, which supplies IPC polling,
launch configuration and the initial two-client scenario; it does not duplicate
those platform changes. `CLIENT.md` documents the app configuration, limits,
required `map_tc_client_e2e` plus system E2E and real Linux SDL2/X11 evidence.
The shared wire formats and Runtime/WM APIs are unchanged by #143.

## Following a live phone beyond the local background (#192)

The optional `--auto-background` desktop flag follows fresh phone fixes outside
the current saved bounds. `app/map/auto_background.py` calculates a bounded
Static API v1 request, validates its PNG and prepares the same approximate local
metre footprint around the fix. Downloads/rectification run in one worker; the
host loop saves via `LocalBackground.apply`, resets only the local viewport and
redraws the existing `.tc` window. Provider failure, malformed images or profile
write failure keep the old state and start a monotonic 60-second retry delay.
Stale/absent fixes and no-flag launches never start a request. A manual selection
or newer incompatible fix discards old responses. Retained provider notices,
key handling and open terms are documented in `spec/map-rendering.md` and
`docs/testing/auto-background.md`. Live hardware/provider acceptance is separate
from the offline synthetic E2E.
