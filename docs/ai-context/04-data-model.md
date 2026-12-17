# Data model

Status: draft

This document describes the current shared domain model used by the `tac-os` application and server components.

The exact field types and serialization formats are not fixed here unless explicitly stated.
Formal shared structures should later be defined in `spec/data-model.md`.

## AI recognition result

The AI recognition result describes one frame of the operator's USB phone camera. It is
returned by the Runtime vision API (`vision.recognize()`, `spec/runtime-api.md`) and
converted by Analyzer into a shared `Observation`.

Analyzer reads from it:

- `status` — `present`, `absent` or `uncertain`;
- `bbox` — the normalized image box of the person, possibly absent;
- `teamColor` — `red` or `blue` for the player's team bracelet, or none.

The model does not return `confidence`, an identity, a distance or coordinates. Analyzer derives
the camera-relative angle and distance from the box, supplies `Observation.confidence` according
to the policy in `spec/analyzer-observation.md`, and creates the
observation timestamp.

A recognition result is local to the client and does not represent the final shared target state.

## Observation

`Observation` represents a single client's report about a target.

It is produced after combining a local AI recognition result with device position and orientation.

Conceptually it contains:

- `observerId` — identifier of the client/device that created the observation;
- `team` — team color of the observed player: `red`, `blue` or `unknown`;
- `latitude` — calculated target latitude;
- `longitude` — calculated target longitude;
- `confidence` — confidence of the local detection;
- `timestamp` — observation time.

The exact field set is already defined in `spec/data-model.md`.

## Target

`Target` represents the aggregated shared state of a physical target.

Conceptually it contains:

- `targetId` — identifier assigned by Target Service to a group of nearby observations of one team;
- `team` — team color shared by all observations of the target;
- `latitude` — aggregated target latitude;
- `longitude` — aggregated target longitude;
- `probability` — system confidence that the target is currently at the reported location;
- `lastSeenAt` — time of the most recent relevant observation.

`Target` is calculated from one or more `Observation` records.

## Target identity

Players wear a bracelet in their team color. It gives the team, not the identity of a player,
so Analyzer does not choose a `targetId` (#187).

Target Service assigns it: an observation joins the nearest active target of the same team within
20 m; otherwise it starts a new target with `targetId = observerId + ":" + timestamp`. `unknown`
merges only with `unknown`. The rules are defined in `spec/target-aggregation.md` →
"Target assignment".

## Probability

`probability` and local detection `confidence` are different concepts.

### Detection confidence

Represents the reliability of one local Observation, assigned by Analyzer; it is not an aggregated score across devices. Its initial heuristic is defined in `spec/analyzer-observation.md`; it is not measured sensor accuracy.

### Target probability

Represents how confident the whole system is in the current shared target state.

The intended behavior is:

- fresh observations increase target probability;
- observations from multiple independent clients increase confidence more than repeated observations from one client;
- old observations lose weight over time;
- probability decreases when no fresh confirmations arrive.

The initial probability formula and spatial grouping rules are defined in
`spec/target-aggregation.md`.

## Time decay

Target confidence must decrease over time when no new observations are received.

The initial half-life, expiry, timestamp and duplicate rules are defined in
`spec/target-aggregation.md`.

## Data flow

The intended flow is:

```text
Camera frame of the USB phone
   ↓ Runtime vision API (OpenRouter)
AI recognition result: presence, box, bracelet color
   ↓
Analyzer: device position + camera heading
   ↓ compute global coordinates
Observation
   ↓ IPC
Map
   ↓ publish Observation
Broker
   ↓
Target Service: assign to a target
   ↓
Target
```

The resulting `Target` state is persisted through the DBMS and published back to clients.

## Ownership of data

### Runtime vision API

Returns the AI recognition result for one authorized image; it does not calculate coordinates or
confidence.

### Analyzer

Consumes AI recognition results through Runtime and creates `Observation` records, including
their `team`.

### Map

Consumes:

- local observations through IPC;
- aggregated `Target` updates from the central system.

### Target Service

Consumes:

- `Observation`.

Produces:

- `targetId` assignments;
- aggregated `Target`.

### DBMS

Stores domain data but does not interpret its business meaning.

## Rules

- Shared structures must not be changed silently.
- When exact fields are fixed, move the formal contract into `spec/data-model.md`.
- If a field is added because one component needs it, update every affected producer and consumer.
- Do not add fields for hypothetical future use.
- Keep `confidence` and `probability` semantically distinct.
