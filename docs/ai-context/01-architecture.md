# Architecture

Status: draft

## Purpose

This document describes the current high-level architecture of `tac-os`.

It defines component boundaries and the main interaction model.
Implementation details belong in `spec/` or component-specific documentation.

The six SVG diagrams are **different architectural viewpoints**, not one
OSI-like stack. Their computational semantics, physical referents and
ontological distinctions are documented in `docs/architecture/README.md` and
`docs/architecture/ontology.md`. Only the client platform view is a layered
execution stack; do not treat a domain actor or process as a class/function.

## Platform layers

The application execution stack is:

```text
.tc source
 ↓
Compiler
 ↓
.bc bytecode
 ↓
VM
 ↓
Runtime
 ↓
Linux
```

### Compiler

The compiler transforms `.tc` source code into `.bc` bytecode.

The compiler is not required to run on the client device.

### VM

The VM executes `.bc` bytecode.

The VM owns:

- bytecode loading;
- instruction execution;
- instruction pointer;
- operand stack;
- call stack;
- heap;
- function calls;
- branching;
- Runtime calls.

The VM should not implement application business logic or Linux-specific functionality directly.

### Runtime

The Runtime provides high-level APIs to code running inside the VM.

Its role is to abstract Linux facilities and system services.

Expected Runtime areas include:

- threads;
- IPC;
- camera;
- location;
- device orientation;
- networking;
- files;
- time;
- Activity lifecycle;
- WebView bridge;
- access to the Window Manager.

The Runtime may be linked into the VM executable and does not need to run as a separate process.

### Implementation and build

- The VM and the Runtime are written in C++17 and built with CMake (`CMakeLists.txt` at the root). The
  build produces `tacvm`, the VM with the Runtime linked in. It accepts a
  bytecode path and optional `--config FILE` for per-process Runtime settings
  (see [the VM specification](../../spec/vm-execution.md#configured-cli-execution)).
- The `tacos_vm` library exposes isolated host-driven executions for C++ tests.
  The `tacvm` executable remains its command-line entry point; no new OS process
  or `.tc` threading API is introduced. See `spec/vm-execution.md` for restrictions.
- The Compiler is written in Kotlin (JVM 17) and built with Gradle in `compiler/`. `./gradlew installDist`
  produces the `tacc` launcher: `tacc <input.tc> <output.bc>`.
- The DBMS is written in Go (1.22+) in `server/dbms/`, matching the course stack. It uses
  only the standard library. `go build ./cmd/tacdb` builds its CLI; `go test ./...` runs
  its unit tests. CMake also builds this executable and registers DBMS tests with CTest.
  The in-memory executor and `tacdb-server` Unix-socket entry point (#96) implement
  `spec/dbms-protocol.md`. File storage is enabled with `tacdb-server -data PATH` (#131).
- The Window Manager, Broker, Target Service, and DBMS are written in Go or Rust, as required by the course
  technology stack (`docs/requirements.md`, C-11). Each component owner picks one of the two; the choice is
  recorded here.
- Integration tests live in `tests/` and run through CTest: a test runs a program and compares its
  standard output with an expected file.
- On every Pull Request, CI builds the Compiler with Gradle, builds the VM and the Runtime with
  AddressSanitizer and UndefinedBehaviorSanitizer (these sanitizers apply only to the C++ code), and runs
  CTest. CI also checks Go formatting, runs `go vet`, and tests the DBMS with the Go race detector.
- The vision helper `tools/openrouter-vision` is a standalone Go CLI built with plain `go build`;
  Runtime runs it once per analyzed frame.

## Client application

The user interacts with a single Tactical App.

Internally, the application is split into at least two processes:

```text
Tactical App
├── Analyzer process
└── Map process
```

Each process runs its own VM instance.

### Analyzer process

Responsible for:

- requesting AI recognition of the latest authorized camera frame through the Runtime vision API,
  at most once per second;
- deriving the camera-relative angle and distance from the player's image box, and observation
  confidence, using `spec/analyzer-observation.md`;
- reading device position and camera heading through Runtime APIs or the desktop launcher;
- calculating target coordinates;
- creating an `Observation` with the team from the bracelet color;
- sending local results to the Map process through IPC.

### Map process

Responsible for:

- displaying the application UI;
- displaying a simple 2D tactical map;
- displaying local and remote targets, colored by team relative to the operator's own team;
- displaying target probability;
- receiving local observations from Analyzer through IPC;
- receiving aggregated target updates from the central system.

In the Broker-connected view, the running Map client redraws markers as
updates arrive. In the desktop view, the operator can display
their own phone moving in one window. The user starts location sharing
in the phone browser. On a desktop, the Map bytecode draws the settings gear
and shows settings inside its existing WM window. Runtime delivers clicks,
text and editing keys to Map. The guest launcher handles the local form,
file selection and USB connection, and supplies the panel image and current
view over the VM's private socket. Closing settings restores the map in the
same window and display mode. The local profile stores the team color
selected on first use. Mouse navigation changes only the visible area.
The launcher supplies the visible bounds and scaled image rectangle to
Map. Map projects the operator's position and displays the phone's
accuracy area. The phone's camera heading goes only to the Analyzer; Map
draws no compass. Neither sensor is shared with the central node. [Map client behavior](../../app/map/tc/CLIENT.md)

With `--observer-id` (#187) the launcher also runs the Analyzer while the camera
preview is live and forwards the phone position and rear-camera bearing to it.
Analyzer sends its Observations to this Map over the usual IPC socket. Map shows
them and publishes them through its Broker session, and shows Targets from
`targets.updated`. Only these Observations leave the client; the raw sensor
values and images stay local, apart from the consented still-image upload to
the vision provider. [Tactical marks](../../spec/map-rendering.md#tactical-marks-in-the-desktop-map)

Desktop network settings are optional and local to each profile. The launcher
stores the Broker endpoint and whether to connect, and schedules retries.
Map uses the existing Runtime TCP client to check message delivery through
the Broker. Its health messages contain a sequence number only. Connection
status appears in the footer and settings. The check is independent of
the configured client's domain subscriptions; with `--observer-id` the same
session also carries the tactical marks.
[Desktop connection contract](../../spec/map-rendering.md#desktop-broker-connection)

### Map prototype for Sprint 1

The Map owner selected native rendering for #35. `app/map/` is a standalone Go prototype outside the
VM; the final Map application remains `.tc` code using Runtime. The prototype converts a hardcoded
list of `Target` records into drawing commands for the existing Go/SDL2 Window Manager.
WM receives image and circle commands, never geographic coordinates or target business logic.
The drawing commands in `spec/map-rendering.md` match the WM implementation in #80. Cross-component
headless tests and an actual Linux SDL2/X11 capture are documented in `docs/testing/map-wm.md`.
Agreement with the WM owner on the final frame and command fields was confirmed by the Map owner;
WM #80 has been merged. Existing lifecycle commands are unchanged.

The prototype uses a local 960x640 PNG and a version-1 JSON metadata file containing the image path,
dimensions and latitude/longitude bounds. North is up and east is right. For the small test rectangle,
coordinates are interpolated linearly, rounded to integer pixels, with inside east/south boundary
points placed in the last column/row. Outside targets are omitted. Geographic assumptions, formulas
and the asset format are specified in `spec/map-rendering.md`.

Under FR-23, each desktop starts its local WM and Map VM. The launcher
loads the image and geographic bounds from the user's local profile or
opens the bundled map on first use. The operator can select a local image
and enter its bounds in the same window or pass them at launch. A profile
stores its own PNG and bounds across restarts. The central node has no role
in background selection or storage. WM draws the PNG through its regular
image command. The client can also mark a manually entered position, a labelled
test point, a GeoJS estimate for its public IPv4 address or a position
explicitly shared from the operator's USB-connected Android phone. The
phone browser supplies one reading or successive fixes over ADB reverse,
depending on the chosen mode. The Map window identifies the source and
shows the phone's reported accuracy in meters or the IP provider's
radius in kilometers when available.
The point is local to that window. In the desktop session, the operator can
also open the phone camera as a tile over the map. The launcher manages
the USB camera bridge and supplies the latest preview image through the
existing local view channel. Map composes it with the background and its
own position in one WM window. [Session setup](../testing/session-map.md)

Probability affects marker opacity; it is not calculated by Map. `spec/data-model.md` is already
approved by the Tactical Map and Analyzer owners and remains unchanged.
The offline prototype has no Analyzer IPC, WebView or `.tc` code. Its existing PNG
preview and coordinate/frame tests are supplemented by a real Map CLI to WM/headless E2E test and
recorded Linux SDL2 display/close verification; the PNG preview alone is not native evidence.

### Map and Broker integration for Sprint 3 (#99)

The optional `-broker host:port` mode in the existing Go Map uses the approved TCP protocol to
publish six-field Observation objects and subscribe to `targets.updated`. A JSONL fixture supplied
with `-observations` is a one-shot prototype input; it does not implement Analyzer IPC. Incoming
individual Target objects replace state by targetId and redraw the existing WM window with the same
drawing commands. No target probability is calculated in Map. Broker connection failure leaves the
last frame visible and the window closeable; there is no automatic reconnect, queue or replay.
These client limitations do not resolve the general Broker reconnection design question.

`TestMapBrokerWindowManagerE2E` connects the actual Broker and Map executables with the production
WM/headless server and verifies message delivery, front-buffer pixels, redraws without window
recreation, validation and disconnect/close behavior. See `app/map/README.md` for one-command tests
and manual Linux SDL2 steps. This increment does not implement #109 or any Runtime-to-WM API.

## AI target recognition requirement

An October 2026 instructor update requires a demonstration of AI-based visual
recognition of players/targets from camera imagery. OpenRouter is the documented
demonstration exception to NFR-1/C-8. Runtime invokes the standalone Go helper
with an authorized still image, and `.tc` receives the validated result through
the approved [#141 interface](../../spec/runtime-api.md#still-image-vision-api-141-approved).
See the open questions document and `docs/requirements.md` (C-13, FR-2, NFR-1).

## Player recognition

**Architecture decision for #187:** the ArUco marker detector of #34 is removed. The AI model
recognizes a player on the operator's camera frame, and the color of the player's bracelet gives
the team, not the identity. The model supplies presence, the player's image box and the color.
Analyzer turns the box into a camera-relative angle and distance with a pinhole camera model,
computes the world coordinates and builds the `Observation`. Target Service assigns observations
to targets by team and distance, so no client chooses a `targetId`.

```text
USB phone camera -> desktop launcher (latest preview PNG, phone position and camera heading)
                         |
                         | consented still image
                         v
            Runtime vision API (C++) -> openrouter-vision helper -> OpenRouter
                         |
                         | vision.status / vision.bbox / vision.teamColor
                         v
                  Analyzer (.tc / VM), at most one frame per second
                         |
                         | computes coordinates, team and confidence; builds Observation
                         v
                  Map (.tc / VM) via application IPC
```

The phone heading describes only the phone's camera, so the Analyzer accepts only that camera.
The heading is used for the calculation only; Map draws no compass. The geometry, validation and
constants are in `spec/analyzer-observation.md`; the assignment to targets is in
`spec/target-aggregation.md`.

## IPC

IPC is used for communication between separate application processes.

Primary local scenario:

```text
Analyzer process
   ↓
Runtime IPC API
   ↓
Linux IPC mechanism
   ↓
Runtime IPC API
   ↓
Map process
```

The Analyzer-to-Map contract is a Unix-domain stream socket carrying
newline-delimited JSON `OBSERVATION` messages with completed geographic
coordinates. Map forwards their six domain fields to Broker without the
IPC `type` envelope. See `spec/ipc.md` and `spec/data-model.md`.

## Threads

Threads are exposed through the Runtime.

They are used for concurrent work inside a single process and are distinct from IPC.

The Runtime maps the project threading API to Linux threading facilities.

## Window Manager

An application that needs a local phone preview opens a normal WM window.
Runtime can then display the operator-selected USB camera in that window.
On SDL/X11 the WM supplies its native drawing surface, while Runtime owns
the capture stream and returns a status to the application when the window
closes or the source fails. [Local USB preview](../../spec/runtime-api.md#local-usb-preview-182)

The Window Manager

The Window Manager is a separate system component running on the client system.

It is responsible for:

- creating windows;
- showing and hiding windows;
- closing windows and releasing their resources;
- dispatching supported window events to applications through Runtime communication channels.

Applications do not access Linux windowing facilities directly. They access the Window Manager through Runtime APIs.

The Window Manager is implemented in Go and runs as a separate Linux process. Runtime communicates with it through local Unix-domain sockets.

SDL2 is the agreed windowing library for the Window Manager. X11 and Wayland are native Linux window-system options, while SDL2 provides a higher-level API that can use the available system backend. This avoids tying the Window Manager directly to a single window-system protocol and provides a common interface for window creation, display, closure, and native window events.

The Window Manager supports one window per process. The logical drawing area defaults to 960 × 640 pixels.
The desktop positions the resizable window and provides maximize and restore controls in its title bar.
The SDL backend scales the complete logical frame to fit the available space, including the status line
when the app requests one.

Runtime receives a notification when the user requests that the window be closed through its native close control.
The Window Manager handles the fullscreen shortcuts locally. F11 toggles desktop fullscreen and Esc leaves it.
Window size and mode changes preserve the application's drawing coordinates.
An application may opt in to primary-button clicks, drags and wheel events
in logical drawing coordinates. It handles the gestures and controls.
During text editing, gestures are suppressed. General mouse and keyboard
event forwarding, multiple simultaneous windows per process,
Activity lifecycle management, and WebView integration are outside the scope of the initial implementation.

The Runtime–Window Manager protocol is documented in `spec/window-manager.md`.

## Activity model

The Activity mechanism belongs to the Runtime/framework layer.

The Runtime is responsible for lifecycle behavior such as:

- creating an Activity;
- activating it;
- hiding it;
- destroying it.

Concrete Activities belong to application code written in the custom language.

The exact Activity lifecycle is intentionally minimal and is not fixed yet.

## WebView

WebView may be used as the rendering layer for the mobile UI.

The Tactical Map prototype uses native drawing commands, not WebView. The WebView model below remains
an option for a future concrete UI scenario; it is not a dependency of #35.

The intended model is:

```text
.tc application code
   ↓
VM
   ↓
Runtime WebView API
   ↓
WebView bridge
   ↓
HTML / CSS / JavaScript
```

WebView is intended to reduce the amount of custom UI rendering code.

The exact WebView engine and bridge API are not fixed yet.

## Central node

The distributed deployment runs the central server on a separate Linux device in the same local network.

For special-sprint acceptance, both the client and central-node processes must
also run in a single Linux guest. The phone can supply webcam input and,
on request, its own location for the local Map window. The physical
guest peripherals require separate verification under #182.

Its main components are:

```text
Broker
   ↓
Target Service
   ↓
DBMS
   ↓
Database
```

The components are architecturally separate even if multiple components are owned by the same developer.

The [Linux launcher](../testing/server-launch.md) starts DBMS, Broker and
Target Service in that order. It waits for readiness and stops the remaining
processes if a child exits. Only the Broker needs an address reachable from
other computers. The launcher binds it to loopback by default and accepts
an explicit local IPv4 address for a trusted LAN.

## Broker

The Broker implements publish/subscribe message delivery.

The initial application topics are

- `observations`;
- `targets.updated`.

The desktop Map checks its optional connection on a temporary
`health.map.<session>` topic. The Broker delivers those messages using the
same rules as any other topic. See [Broker topics](../../spec/broker-protocol.md#topics).

The Broker does not:

- calculate target probability;
- understand target business rules;
- execute SQL;
- directly manage database storage.

## Target Service

The Target Service contains application backend logic.

It is responsible for:

- consuming `Observation` messages;
- grouping observations by target identifier;
- aggregating observations from multiple clients;
- calculating or updating target coordinates;
- calculating target probability;
- applying time-based probability decay;
- reading and writing data through the DBMS;
- publishing `Target` updates through the Broker.

The Target Service runs as its own process on the central node. It is a client of the DBMS process.

## DBMS

The DBMS is a custom minimal SQL database management system.

It is responsible for:

- parsing the supported SQL subset;
- executing queries;
- managing tables;
- persistent storage.

The DBMS does not understand the target domain and does not interact with the Broker directly.

The DBMS runs as a separate server process on the central node. Target Service
connects over a local Unix-domain stream socket, sends length-prefixed plain
UTF-8 SQL statements, and receives length-prefixed JSON query results/errors.
The framing is a four-byte little-endian payload length followed by the payload;
see `spec/dbms-protocol.md`. No ORM or remote DBMS TCP port is required.

With `-data PATH`, `tacdb-server` loads a versioned snapshot before listening and
replaces it after each successful SQL write. The storage format and failure
semantics are documented in `server/dbms/README.md`. The Unix-socket wire contract
and SQL types are unchanged.

## Database

The Database is the persistent data managed by the DBMS.

It is not a separate business service.

Expected domain entities include:

- `Observation`;
- `Target`.

The exact schema is defined separately and is not fixed in this document.

## Main data flow

A typical target update flow is:

```text
Analyzer
   ↓ local IPC
Map / client-side logic
   ↓ publish Observation
Broker
   ↓
Target Service
   ↓ SQL
DBMS
   ↓
Database
```

After processing:

```text
Target Service
   ↓ publish TargetUpdated
Broker
   ↓
Clients
   ↓
Map
```

## Architectural principles

- Keep components minimal.
- Keep component responsibilities narrow.
- Do not merge components only because one person owns both.
- Do not add functionality without a concrete application scenario.
- Keep VM logic independent from Linux-specific implementation details.
- Keep DBMS logic independent from target-domain business logic.
- Keep Broker logic independent from message payload semantics.
- Document public interfaces before dependent components diverge.

## Optional automatic desktop background (#192)

`start-map --auto-background` opts the local desktop launcher into Yandex Static
API v1. A single daemon worker fetches and prepares a PNG after a fresh phone
`fix` exits the saved full-image bounds. It uses WGS84 ellipsoidal Mercator
(EPSG:3395), retains approximate local ground coverage in metres and rectifies
the raster for the existing linear-latitude `.tc` projection. UI/VM execution
continues during requests. The main host loop accepts only a still-relevant
result and calls the existing `LocalBackground.apply` path; manual changes or
obsolete phone fixes supersede pending results. Settings editing defers applying
results. Failures retain the profile and suppress attempts for at least 60 seconds.

The central Broker/Target Service has no role in this optional download. The
existing host view, Runtime/WM APIs and local save format are unchanged. Without
the flag no provider worker is created. Terms/layout and the live phone/API
check remain explicit acceptance questions; see `02-open-questions.md` and
`../testing/auto-background.md`.
