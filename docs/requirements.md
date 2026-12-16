# Requirements

Status: draft

This is the agent-facing source of truth for requirements. A short human summary in Russian is kept in the root
`README.md` → "Требования"; update it in the same Pull Request when requirements change.

This document describes the problem domain, the stakeholders, and the functional and non-functional
requirements of `tac-os`. Architecture is described in `docs/ai-context/01-architecture.md`; public
contracts are in `spec/`. Decisions that are not made yet are listed in
`docs/ai-context/02-open-questions.md` and are referenced here instead of being invented.

## Problem domain

### Airsoft match

Airsoft is a team game in which players with replica guns try to hit players of the opposing team.
A match is played by two or more teams on a bounded outdoor area (forest, abandoned buildings), usually
without reliable mobile internet.

The hardest part of the game is situational awareness: a player sees an opponent for a moment, but the
rest of the team does not know where that opponent is. `tac-os` gives the whole team a shared picture
of where opponents and teammates were recently seen.

### How the system is used

1. Every player wears a bracelet in their team color, red or blue.
2. A player points the camera of their phone, connected to the laptop by USB, at another player.
   An AI model reports whether a player is in the image, the player's image box and the bracelet
   color. Analyzer combines the box, the camera's field of view and the phone's position and camera
   heading to calculate target coordinates.
3. Analyzer calculates an `Observation` from the local detection, sends it to Map
   via IPC, and Map shows it immediately and publishes it to the central node.
4. The central node combines nearby observations of the same team from several devices into one
   target whose probability grows with fresh, independent observations and decays over time.
5. Every device of the team shows the aggregated targets on a shared 2D map.

### Glossary

| Term | Meaning |
| --- | --- |
| Player | A participant of the match who carries a client device and wears a team-color bracelet |
| Team | A group of players playing together; opponents are players of other teams |
| Organizer | The person who runs the match and the central node on site |
| Bracelet | A band in the team color, red or blue, worn by a player; it gives the team, not the identity |
| Detection | An AI recognition result that confirms a player in one frame, with the player's image box and bracelet color |
| Observation confidence | Reliability assigned by Analyzer to a single local Observation, distinct from aggregated target probability |
| Observation | One device's report about a target with calculated coordinates (`spec/data-model.md`) |
| Target | The aggregated state of one detected player, teammate or opponent: server-assigned ID, team, position, probability, last seen time (`spec/data-model.md`) |
| Probability | The system's confidence that the target is at its current position; decays over time |
| Tag | An opponent confirmed as hit by the game rules (rule not decided yet) |
| Central node | The Linux device on site that runs the Broker, the Target Service, and the DBMS |
| Tactical App | The client app whose `.tc` logic runs in two separate VM processes, Analyzer and Map |
| AI recognition | Vision analysis of an authorized image for visible-person presence, an optional image-region box and the bracelet color |

## Stakeholders

| Stakeholder | Interest | Weight |
| --- | --- | --- |
| Course instructor (Klyuchev A.O., ITMO) | The platform is built from scratch according to the assignment | Hard constraints, not negotiable |
| Players | Fast, simple, reliable picture of where opponents are | Drive functional requirements |
| Organizer | Easy deployment on site without internet, reuse across matches | Drive deployment requirements |
| Development team (10 people, nine core ownership areas) | Small verifiable increments, parallel work, the deadline | Drive process and scope |

When the assignment and the airsoft scenario conflict, the assignment wins: the airsoft scenario gives
content to the requirements but cannot remove a required platform component.

### Course instructor: hard constraints

- C-1. A custom programming language is used for the mobile application; existing languages and
  interpreters are not allowed for it.
- C-2. A custom compiler translates the language into custom bytecode.
- C-3. A custom virtual machine executes the bytecode.
- C-4. The platform provides threads and IPC (an analogue of Android `Intent`).
- C-5. A window manager and an Activity-like lifecycle are part of the platform.
- C-6. A custom SQL DBMS (an analogue of SQLite) with its own parser, executor, and storage.
- C-7. A custom message broker for data exchange between several mobile processes or applications.
- C-8. Missing server components are written by the team; ready-made servers are not allowed.
- C-9. The result is a working mobile application built on this stack, not separate demos.
- C-10. Linux is the base operating system; running on a laptop with Linux is acceptable.
- C-11. Technology stack set by the course: the custom language for the mobile application; C/C++ for the
  virtual machine (a simplified analogue of ART); Kotlin (with ANTLR4) for the compiler; Go or Rust for all
  other components; Markdown or PDF for documentation; git for project management.
- C-12. The map shows both own and enemy targets. Target reliability grows with the number of players who see
  the target and decreases with the time since it was last seen.
- C-13. Updated instructor requirement (October 2026): the demonstration must include AI-based visual
  recognition of players/targets, not just ArUco marker recognition. The ArUco detector was removed in
  #187; the AI recognizes the player and the team bracelet. The coordinator recorded an OpenRouter
  exception for demonstration vision inference under NFR-1/C-8.

### Players

- P-1. I point the camera at an opponent and see them on the map without noticeable delay.
- P-2. I see my own position on the same map as the detected opponents.
- P-3. I see teammates and opponents on the map and can tell them apart.
- P-4. When the connection to the central node is lost, the app keeps working and shows the last known
  state.
- P-5. The interface is one screen with the map; nothing has to be configured during the game.

### Organizer

- O-1. I run the central node on one device on site, without internet.
- O-2. Everything works in the local network of the site (own Wi-Fi or LAN).
- O-3. I connect any number of client devices to a match without configuring each one by hand.
- O-4. I reuse the same setup for several matches in a row without reinstalling.

### Development team

- T-1. Every step is a small verifiable increment (see `AGENTS.md`).
- T-2. The nine areas are isolated by ownership and can be developed in parallel.
- T-3. The original plan targeted early December. The special sprint in #126 has no new deadline.
- T-4. Game rules that are not decided are kept as open questions, not decided implicitly in code.

## Functional requirements

Each requirement lists the responsible components. The December special sprint
in [#126](https://github.com/itmo-mobile-app/tac-os/issues/126) defines the
acceptance criteria. The new requirements below are pending system acceptance in #187.

### Detection (client)

| ID | Requirement | Components |
| --- | --- | --- |
| FR-1 | The Analyzer analyzes the latest frame of the operator's phone camera, connected by USB, once per second | Analyzer, Runtime |
| FR-2 | An observation about another player requires an OpenRouter `present` result with the player's image box on an authorized image. Suppress publication for `absent`, `uncertain`, a missing box, HTTP 429, timeout, network failure or invalid response. | Analyzer, Runtime |
| FR-3 | The Analyzer estimates the camera-relative angle and distance to the player from the image box, the camera's field of view and an assumed player height | Analyzer (`spec/analyzer-observation.md`) |
| FR-4 | The operator's phone supplies the position and the heading of its camera. The heading is used only for the Analyzer's calculation; the Map shows no compass. The operator can share one position from their own connected phone or watch it move in their local Map window. The window identifies the source and reports the phone's accuracy in meters. Fixed test input must be labelled. | Analyzer, Runtime, Map |
| FR-5 | The app calculates the target coordinates and creates an `Observation` with a confidence value | Analyzer (`spec/analyzer-observation.md`) |
| FR-6 | For a confirmed player, team membership comes from the player's bracelet color. Ignore color on unrelated objects. Every `Observation` and `Target` carries `team`: `red`, `blue`, or `unknown` when the color is not determined. The Map shows `unknown` as `?`. | Analyzer, Map, Target Service |

### Map (client)

| ID | Requirement | Components |
| --- | --- | --- |
| FR-7 | The Analyzer passes every new observation to the Map process over IPC (`spec/ipc.md`) | Analyzer, Map, Runtime |
| FR-8 | The Map shows a local observation immediately, before any answer from the central node | Map |
| FR-9 | The Map publishes observations to the central node (`observations` topic) | Map, Broker |
| FR-10 | The Map subscribes to aggregated targets (`targets.updated` topic) and updates the map | Map, Broker |
| FR-11 | The Map shows every target with its probability and how long ago it was seen | Map, Window Manager |
| FR-12 | At launch the user selects their team color. Their own GPS fix stays on their client and appears as a distinct symbol in their Map window, independently of camera or AI availability. | Tactical App, Runtime |
| FR-13 | When the central node is unavailable, the Map keeps the last known targets and shows that the data is stale | Map (behavior not decided, see open questions → "Application") |

### Central node

| ID | Requirement | Components |
| --- | --- | --- |
| FR-14 | The Broker delivers messages by topic between any number of publishers and subscribers (`spec/broker-protocol.md`) | Broker |
| FR-15 | The Target Service consumes observations and assigns each one to a target: an observation joins the nearest active target of the same team within 20 m, otherwise it starts a new target with a server-assigned `targetId`. It aggregates the observations of one target into one `Target`. | Target Service (`spec/target-aggregation.md`) |
| FR-16 | Fresh independent observations increase target probability; probability decays over time | Target Service (`spec/target-aggregation.md`) |
| FR-17 | The Target Service stores targets and observations in the DBMS and publishes every target update | Target Service, DBMS, Broker |
| FR-18 | The DBMS runs as a separate process, executes the SQL subset in `spec/sql.md` received from the Target Service, and keeps data in a file between restarts | DBMS, Target Service |

### Platform

| ID | Requirement | Components |
| --- | --- | --- |
| FR-19 | `.tc` programs are compiled to `.bc` and executed by the VM (`spec/language.md`, `spec/bytecode.md`) | Compiler, VM |
| FR-20 | Programs call platform functions through the Runtime API (`spec/runtime-api.md`) | VM, Runtime |
| FR-21 | Applications create and show windows and receive input through the Window Manager | Window Manager, Runtime |
| FR-22 | Applications have an Activity-like lifecycle | Runtime, Window Manager |

### Local map background

| ID | Requirement | Components |
| --- | --- | --- |
| FR-23 | Each client lets its user select a licensed or user-owned image and geographic bounds at launch or in Map settings. The client stores and restores this pair locally. It works offline and keeps the image and bounds on that client. | Map, Window Manager |
| FR-24 | With explicit `--auto-background`, a desktop Map obtains a Yandex Static API v1 map when a fresh live phone fix leaves the saved geographic bounds, preserving its local coverage in metres and saving the new PNG/bounds in that profile. Downloads run off the UI loop. Failure keeps the prior background and delays retries by at least 60 seconds. Without the flag, background handling stays local/offline. Provider terms remain an open acceptance question. | Map launcher, Window Manager |

## Non-functional requirements

| ID | Requirement |
| --- | --- |
| NFR-1 | Local platform services work on the LAN during an internet outage. FR-2 publication requires the approved OpenRouter exception below; optional FR-24 background refresh also requires internet. |
| NFR-2 | A local detection appears on the player's own map within about one second |
| NFR-3 | An aggregated target update reaches all connected clients within a few seconds |
| NFR-4 | Every platform component is implemented by the team (constraints C-1 to C-8) |
| NFR-5 | The entire demonstration platform builds and runs inside a Linux guest. The phone can supply webcam input and share its location and camera heading with the operator's local Map window on request. Hardware acceptance records the guest, hypervisor and devices actually tested. |
| NFR-6 | Losing the connection to the central node does not crash the client (P-4) |
| NFR-7 | Implementation languages follow C-11: the VM and the Runtime in C++17, the compiler in Kotlin, the Window Manager, Broker, Target Service, and DBMS in Go or Rust |
| NFR-8 | Every pull request is checked by CI: build, integration tests, Markdown lint |

**Demonstration exception to NFR-1/C-8:** on 19 November 2026 the project coordinator recorded
permission to use OpenRouter for the vision demonstration. This approval is documented through
the coordinator's account. The cloud call requires internet access. NFR-1 and C-8 continue to
apply to the rest of the platform. The 1-second local feedback
goal has no agreed measurement interval for the cloud-dependent scenario. Timing acceptance
for FR-2 remains open.
[Decision in #104](https://github.com/itmo-mobile-app/tac-os/issues/104#issuecomment-7008487952).

## Out of scope

- Own kernel, drivers, or TCP/IP stack.
- Running the Tactical App on a phone. The phone only supplies camera frames, position and
  camera heading to the laptop.
- Hit detection by the replica guns themselves; "tag" is a game rule on top of observations.
- Accounts, authentication, and security of the local network.
- Mandatory map services, general online tile browsing and cloud storage. FR-23 accepts a
  permitted local image; the explicit FR-24 Yandex Static API mode is the limited optional
  exception for automatic backgrounds, with provider terms tracked as an open question.

## Not decided yet

These questions affect the requirements above and are tracked in
`docs/ai-context/02-open-questions.md`:

- whether a match can have more than the two bracelet colors `red` and `blue` (FR-6);
- the tag rule and what happens to a tagged player ("Application");
- the client behavior when the central node is unavailable, FR-13 ("Application");
- calibration of the initial probability and decay parameters after field testing ("Target Service");
- whether the match history (who saw whom and when) must be kept after the match ("Application");
- the number of teams in a match and whether every team runs its own central node ("Application");
- ownership, consent and timing of live vision frames ("AI target recognition").
