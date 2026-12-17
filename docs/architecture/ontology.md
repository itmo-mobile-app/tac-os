# TAC OS domain and system ontology

Status: descriptive model for architecture review (#123), **not** a new wire contract.
The current schemas in `spec/data-model.md`, `spec/ipc.md`, and the existing
component specifications remain authoritative. This model describes the system
at several different viewpoints without treating a class, an OS process,
an event and a physical object as equivalent kinds of thing.

## Scope, identity and interpretation

The subject is one outdoor airsoft game, its client devices, the team's local
network and the Linux platform. The model deliberately does not attempt to
represent weapon hits, authentication, every real-world person or every
physical signal inside a sensor. Names on diagrams are **model terms**;
a box does not become an autonomous running process merely because it is drawn.

| Term | Kind | Identity / lifetime | Meaning and ownership |
| --- | --- | --- | --- |
| Player | Physical person in a match | Physical continuity of a person; match membership may change | Wears a bracelet in the team color; is not the same thing as the Target data record |
| Team | Social role / grouping | Match-scoped membership | `red` or `blue` from the bracelet color; `unknown` when the color is not determined (FR-6) |
| Bracelet | Physical object worn by a player | Team color `red` or `blue`; the same color for every player of the team | Recognized by the AI vision model; gives the team, **not** the identity of a player |
| Client device | Physical computing device | Device identity/observerId is not yet specified; exists independently of the app | Camera, position, heading and Linux OS; user-facing client |
| Camera frame | Captured measurement / image value | One exposure or supplied test image; transient | Visual evidence, not a target or an observation; may contain several people |
| AI recognition result | Model output, not verified fact | One model request/response per frame; may be missing or invalid | Candidate presence, one image box and a bracelet color from the vision model; no confidence; cannot invent a `targetId`, distance or world position |
| Observation | Timestamped reported **event/fact** | Event is fixed once reported; Target Service keeps the latest one per assigned `(targetId, observerId)` pair, but it has no independently allocated event ID | Six-field report from Analyzer, forwarded through Map; carries `team`; `confidence` is local estimate |
| Target | **Derived state** for a group of nearby observations of one team, not a player instance | Keyed by the `targetId` that Target Service assigns; rebuilt as observations arrive/expire | Team, aggregated coordinates, `probability`, `lastSeenAt` computed by Target Service |
| Message | Transmitted serialized value | One attempted delivery; no durable message ID in v1 | `OBSERVATION` IPC or Broker payload; at-most-once, no implied acknowledgement |
| Coordinate / confidence / probability | Values, not entities | Equal values have no separate identity | WGS84 degrees / finite bounded numbers; local confidence differs from aggregate probability |
| Activity | Application lifecycle role / state model | Per running app/window, not the physical player | Starts, shows and closes a window via Runtime/WM; minimal contract only |
| OS process | Linux execution instance | PID/lifetime on a particular machine | Separate `tacvm` instances for Analyzer and Map; WM, helper, Broker, Target Service, DBMS |
| VM execution context | In-memory execution state | Lifetime of a `run_file` call, not an OS process by definition | Instruction pointer, stack, frames, locals; independent contexts can run in host threads |
| Program/source file | Formal description / artifact | Repository path and content revision | `.tc` denotes intended behavior, `.bc` encodes it; neither executes itself |
| Component / function | Designed unit / implementation construct | Identified by an interface/code definition | Compiler, VM, Runtime, Broker etc. are responsibilities; an instance may run inside a process |

A user can observe a physical player while the model reports a recognition
result for a frame, Analyzer synthesizes an `Observation` and Target Service
derives a `Target`. These objects are related, **not interchangeable**.
A `Target` may become stale without any change in the physical player's
existence.

### Relationships and invariants

1. One physical player wears a bracelet of their team color for a given
   demo; the bracelet gives the team, so the design does not identify players.
2. A camera frame produces at most one AI recognition result: presence, one
   image box and one bracelet color. The model never supplies a `targetId`,
   bearing offset, distance or coordinates.
3. Analyzer combines a `present` result that has a box with device pose to
   create one `Observation`; it owns the angle and distance derived from the
   box, global coordinate calculations, the `team` and local confidence.
4. Map receives local `Observation` via IPC and forwards the unchanged
   six-field domain object to the Broker; Broker only routes messages.
5. Target Service assigns each observation to the nearest active target of
   its team within 20 m or to a new `targetId`, deduplicates observations from
   one observer, groups compatible coordinates and computes the six-field
   `Target` including time decay.
6. DBMS stores SQL data; it does not interpret player identity or confidence.
7. A code component is a static responsibility, while an OS process is one
   deployment/runtime instance. In particular, Runtime is linked into each
   `tacvm` process and is **not** its own operating-system process.

Observer ID allocation and physical sensor calibration remain open. The coordinator
approved the OpenRouter demonstration exception on 19 November 2026. See
the [requirements](../requirements.md) and [open questions](../ai-context/02-open-questions.md).

## Correspondence with the real world

| Phenomenon in the game / on hardware | Computational observation or abstraction | Information deliberately lost |
| --- | --- | --- |
| Light reflected by a player and their bracelet enters the phone camera | Camera frame; Analyzer derives angle and distance from the AI box with an assumed field of view and player height | Lens distortion, lighting, bracelet occlusion, the player's real height and unmeasured uncertainty |
| A physical person is present in a scene | AI model's candidate presence, region and bracelet color | Stable human identity and ground-truth reliability are not guaranteed |
| Device is at a location and points in a direction | Latitude/longitude, true-north heading, timestamp from Runtime | GPS error, magnetic declination correction details, full 3D pose |
| Physical player moves between sightings | A time series of `Observation` reports | Continuous trajectory and exact movement are not modeled |
| Devices exchange radio/electrical signals | Linux TCP/Unix streams and message contracts | Retransmissions, electromagnetic propagation, dropped packets and transport timings |
| Participants form a team and report sightings | Broker pub/sub and Target Service evidence model | Actual statistical independence and every game rule |
| The screen displays targets | WM window with drawn markers | Physical display latency and subjective interpretation by a player |

The prediction/uncertainty represented by `Target.probability` is a
**heuristic trust in a reported location**, not a calibrated posterior
probability of a human being present. Spatial grouping and decay parameters
are documented in `spec/target-aggregation.md`.

## Three distinct notions of level

- **Level of abstraction:** the same subject described with fewer or more
  details (e.g. "Tactical App" then "Analyzer/Map" then VM calls).
- **Architecture layer:** a responsibility/dependency boundary, e.g.
  `.tc` application → VM → Runtime → Linux. This is not a taxonomy of
  physical entities, and does not put every server into a single stack.
- **Viewpoint / cut:** another question asked of the same system: business
  workflow, logical data exchange, process deployment, platform dependencies,
  build transformation, source/runtime internals. The six drawings are
  **different viewpoints**, not a universal linear ordering from 1 to 6.

Different models of computation apply **within** these views:
a VM interpreter has a sequential imperative transition model; independently
scheduled Linux processes communicate over streams; Broker distributes
messages asynchronously with at-most-once delivery; the Target Service also
has a periodic time-decay trigger. A static graph of boxes alone does not
define timing, determinism or delivery guarantees.

For per-diagram semantics, physical correspondence and local legend, see
`docs/architecture/README.md` and the legends **inside** each SVG. The
overview `docs/architecture/viewpoints.svg` is a map of viewpoints, not an
execution flow or deployment diagram.

## Model boundaries and known discrepancies

- `1-business.svg` shows a game narrative, not the real execution order.
- `2-logical.svg` intentionally omits the Broker (transport mediator) and
  VM/Runtime. Its direct arrows denote **logical** information exchange,
  not physical direct connections.
- `3-processes.svg` is a **planned deployment topology**. Some executable
  components are already prototyped, while the final .tc Analyzer/Map and
  end-to-end integration are not yet complete.
- `4-platform.svg` uses VM/Runtime **inside** each client process; WM and
  the vision helper are separate Linux processes.
- `5-build.svg` depicts an example compiling and running `hello.tc`.
  A source artifact is not a running actor.
- `6-code.svg` shows a synchronous VM/Runtime call path within one process,
  not every VM feature or the complete application event loop.
- Several prose descriptions still say "six levels like OSI"; the corrected
  interpretation is six views, with a **layered platform view only**.
  See the root README updated under #123.

## Reading and validating the model

When editing a diagram, state: **what does each node mean, what does an edge
mean, what is its model of computation, which physical phenomena are abstracted,
and which details are excluded?** Verify claims against current `spec/`
contracts and repository code. Do not turn unexplained assumptions into
wire-protocol changes or new components merely to make a diagram look neat.
