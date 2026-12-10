# Open questions

Status: active

This document contains architectural and technical decisions that are intentionally not fixed yet.

AI agents must not silently resolve these questions. If implementation work requires one of these decisions, it should be discussed, documented, and then moved to the appropriate architecture or specification file.

## Language

A minimal syntax is defined in `spec/language.md` (reviewed and approved by the Language and
Compiler owner; compilation notes confirmed against `spec/bytecode.md` by the VM Core owner).
Remaining open:

- Type-system additions beyond the proposed minimal Float extension (#106).
- Whether classes are required.
- Whether inheritance is required.
- Exact representation of structs or objects.
- Error handling model.
- Standard library scope.
- Approved issue #127 introduced nine narrow String/JSON helpers and two additional
  domain-schema validators over existing scalar values, not structs or a JSON
  DOM. The validators return `0` for malformed external domain content and
  `1` for valid content. See `spec/runtime-api.md` and
  `docs/data-contract-review.md` for behavior and tests. Extended Map stability
  and live-memory budgets remain as verification work in #143/#145.
  No general exception model is implemented.

## Compiler

- Exact intermediate representation, if any.
- Semantic analysis rules.
- Error reporting format.
- Exact mapping from language constructs to bytecode.

## Bytecode

The file format, constant pool, function representation, minimal instruction set, and encoding of
Runtime calls are defined in `spec/bytecode.md` (approved by the VM Core owner). Remaining open:

- Instructions for heap objects (structs/objects), once the language needs them.
- Metadata format (debug info, source locations).
- Compatibility policy for bytecode versions beyond proposed Float v2.

## VM

- Completed VM #133 adds dedicated Float/String ownership and real data E2E tests from
  PR #164 over the implementation from #165. Recoverable domain JSON validation
  is implemented through narrow Int-returning Runtime calls. Long-running
  live-memory bounds remain to be verified (#143/#145).

- The C++ independent-execution model is defined in `spec/vm-execution.md` (#93).
  The Runtime owner reviewed the resource-isolation restrictions in PR #117;
  shared camera, socket or WM usage remains outside the guaranteed scope.
- Exact execution model beyond independent host-driven invocations.
- Exact stack layout.
- Heap representation.
- Memory management strategy.
- Garbage collection requirements.
- Object representation.
- String interning and string object lifetime.
- Approval of VM error handling (stack limits/underflow, integer overflow and `DIV` by zero):
  issue #62 implements controlled failures; the proposed rules are documented in
  `spec/bytecode.md` and still require Compiler owner review.

## Runtime

The Runtime call ABI and the first function (`runtime.log`) are defined in `spec/runtime-api.md`; the IPC
mechanism and message format for the Analyzer↔Map scenario are defined in `spec/ipc.md` (both approved by
the Runtime owner). Remaining open:

- Device #134, Broker #135 and WM #136 APIs are implemented. The project
  coordinator approved the minimal #128 design without individual owner review.
  The bounded `runtime.ipc_poll`/`runtime.ipc_message` pair is implemented for
  the `.tc` Map event loop and exercised with malformed input in #149. Extended
  stability and live-memory checks remain in #143/#145.
- Linux threading primitive.
- Thread synchronization primitives.
The camera architecture and the **initial** `camera.detectMarkers() -> String`
API are fixed in `spec/runtime-api.md`; the private Unix-domain socket
protocol, timeout and helper lifecycle are fixed in
`spec/camera-detector-protocol.md`. Still unresolved:

- Float is implemented in Compiler #107 and VM #108 and is passed through the
  Runtime Value boundary by #134. There is no new bytecode ABI; VM/Runtime
  validation and generated String ownership have VM/data E2E coverage in #133.
  Native collections/`Detection[]` remain unresolved, and the current
  Camera API continues returning JSON as `String`.
- A general recoverable error mechanism visible to `.tc` beyond the narrow
  nonfatal domain validators and bounded IPC polling.
- Production camera configuration and device-calibration strategy; initial
  defaults are only for the prototype.
- Approval from the course instructor for OpenCV/gocv usage in the detector.
- Review of implemented location, orientation and time calls from #134 / PR #162; Linux test providers are explicit, while production sensor calibration and permitted sample age still need a decision.
- Additional networking API beyond the implemented Broker transport.
- File API.

## Window Manager

- Whether the Window Manager runs permanently as a system service.
- Exact startup mechanism.

## Activity framework

- Exact Activity lifecycle.
- Whether multiple Activities may exist simultaneously.
- Navigation model between Activities.
- State persistence requirements.
- Relationship between Activities and windows.

## WebView

- Exact WebView engine or library.
- WebView initialization model.
- JavaScript bridge API.
- Direction of communication between `.tc` code and JavaScript.
- Whether a future UI scenario beyond the native Tactical Map prototype needs WebView.

## IPC scenario

The intended primary IPC scenario is:

```text
Analyzer process
   ↓
IPC
   ↓
Map process
```

The transport, `OBSERVATION` message (finished coordinates), validation,
and delivery behavior are fixed in `spec/ipc.md`. Still unresolved:

- reconnection behavior after the Map process restarts.

Additional message types are deferred until a concrete scenario requires them.

## Broker

The transport, wire protocol, and command set are defined in `spec/broker-protocol.md` (approved by the
Broker and Target Service owner). Remaining open:

- Reconnection and recovery of application subscriptions. The desktop
  [Broker check](../../spec/map-rendering.md#desktop-broker-connection)
  has independent automatic retries.
- Whether message persistence is required.

The [Broker protocol](../../spec/broker-protocol.md#topics) defines the current topics:

- `observations`;
- `targets.updated`;
- `health.map.<session>` for desktop connectivity checks.

## Target Service

`Observation` and `Target` fields are defined in `spec/data-model.md` (approved by the Broker and Target
Service, Analyzer, and Tactical Map owners). The proposed aggregation, coordinate
selection, probability, time decay, duplicate and stale-handling rules are
specified in `spec/target-aggregation.md` (issue #91, pending PR review).
Remaining open:

- Review the bounded #148 restart policy in `spec/target-aggregation.md`: persisted
  normalized timestamps, single service, legacy schema rejection and the DBMS
  response-size limit. General migration, history cleanup and exactly-once
  delivery remain open.
- Calibration of clustering radius and decay thresholds using field measurements.

## DBMS

The minimal SQL subset is defined in `spec/sql.md` (approved by the SQL DBMS owner). Remaining open:

- Table representation.
- Whether indexes are required.
- Whether transactions are required.
- The client protocol is specified in `spec/dbms-protocol.md`: Unix-domain
  socket, four-byte little-endian length framing, raw UTF-8 SQL requests and
  JSON responses with typed SELECT columns and structured errors. Its network
  server is implemented in `tacdb-server` (#96). Target Service client integration
  is tracked separately in #97.
- How stale Observation records are removed or expired, since `DELETE` is not
  included in the minimal SQL subset.

## AI target recognition (instructor update, October 2026)

The selected OpenRouter model, operator PoC and recorded NFR-1/C-8 exception are documented in
`docs/vision/openrouter-integration.md`. The separate still-image `.tc` call is implemented for
owner review in `spec/runtime-api.md`. Remaining open:

- Confirm the #141 Runtime interface and its failure behavior in a joint Analyzer and project
  coordinator run on approved images. Validate the updated sample set and bbox placement.
- Define ownership, consent and temporal alignment if #142 needs live frames for both AI vision
  and ArUco detection. The existing `DETECT` protocol exchanges only marker detections.

OpenRouter is the selected provider for this sprint. The coordinator excluded YOLO in #170.

## Domain model

- The six-field `Observation` in the current IPC and Broker contracts has no team field.
  The representation of an unknown team under FR-6, compatibility with existing data
  and owner review remain open in #150.

- Exact observation identifier format.
- Device/client identifier format.
- Probability representation.
- Confidence representation: the detector provides no score; the local `Observation.confidence`
  policy is proposed in `spec/analyzer-observation.md` (issue #98, pending review).
- Physical marker size and camera parameters (field of view or calibration) as detector configuration.
- Direction and azimuth calculation, coordinate precision and the AI recognition boundary on the
  Analyzer side are proposed in `spec/analyzer-observation.md` (issue #98, pending review). Not
  covered by it: the heading reference (true or magnetic north) in the Runtime orientation API,
  the Runtime location and time APIs, and field calibration of the confidence constants.

## Application

- Exact "tag"/elimination rule (how many independent observations, within what time, confirm a hit).
- What happens to a player after being tagged (eliminated for the round vs. respawn after a cooldown).
- Whether the match history (who observed whom and when) must be kept and viewable after the match.
- Number of teams in a match and whether each team runs its own central node or all teams share one.
- Exact UI structure.
- Exact division between Analyzer and Map responsibilities.
- Whether Analyzer has its own visible Activity.
- Whether analysis continues while the Map Activity is active.
- Behavior when the central server is unavailable.

FR-23 defines a local background for each client. The operator selects an image
and its bounds in Map. [Local background contract](../../spec/map-rendering.md#local-map-background-186)

The Map prototype's north-up coordinate conversion and PNG/JSON asset format are defined in
`spec/map-rendering.md` and `01-architecture.md` → "Map prototype for Sprint 1". The real playground
image and its geographic calibration still need to be supplied for deployment. Drawing-field
compatibility and native Linux SDL2 integration were verified against WM #80; see
`docs/testing/map-wm.md`. Agreement with the WM owner on the final frame and command fields was
confirmed by the Map owner. WM #80 has been merged.

The Go Map's #99 prototype mode now exchanges Observation/Target messages with the existing Broker
and redraws its current window. On connection failure it keeps the last frame and remains closeable.
It has no automatic reconnect, message replay or offline queue; restart is required to reconnect.
This documents a limited prototype behavior, not a general application recovery policy. See
`app/map/README.md`. The `.tc` coordinate scenario (#109) remains a separate increment.

## Deployment

- The sprint demonstration requires a Linux guest for the client and server processes.
  The hardware combination for acceptance, including the phone webcam and laptop-side
  sources, requires a physical check under #182.
- Startup, supervision and configuration for deployments outside the
  [Linux demonstration launcher](../testing/server-launch.md), which
  defaults to Broker TCP port 8080.
- Packaging format for the application.
- Whether a custom application bundle format is required.

## Testing

The build and the integration test approach for the Compiler, the VM, and the Runtime (Gradle for the
Compiler, CMake for the VM and the Runtime, CTest, comparison of program output with an expected file,
sanitizer build of the C++ code in CI) are described in
`01-architecture.md` → "Implementation and build". Remaining open:

- Unit-test frameworks for components other than DBMS (DBMS uses Go's standard testing package).
- Choice of Go or Rust for the Window Manager, Broker, and Target Service.
  The DBMS uses Go, as documented in `01-architecture.md` → "Implementation and build".
- Whether the compiler must use ANTLR4 (the course stack names "Kotlin (ANTLR4)"; the current compiler has
  a hand-written lexer and parser).

- End-to-end environment.
- Mock strategy for camera, GPS, and network.
- Required CI checks before merge.

## Team process

- Final ownership assignment for all 9 directions.
- Required number of reviewers per Pull Request.
- CODEOWNERS rules.
- Branch protection rules.
- CI requirements for `main`.
