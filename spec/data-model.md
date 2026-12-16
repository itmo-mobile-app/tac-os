# Data model specification

Status: approved by the Broker and Target Service, Analyzer, and Tactical Map owners. The #187
changes (`team`, server-assigned `targetId`, identifier bounds) were approved on 16 December 2026.

This document formalizes the shared structures introduced conceptually in
`docs/ai-context/04-data-model.md`, for use by `spec/ipc.md` and `spec/broker-protocol.md`.

The tables below describe the current wire format. #187 replaced the ArUco marker id with
the team color: Analyzer no longer knows which physical player it sees, so Target Service
assigns target identity (see `spec/target-aggregation.md`). An operator's own GPS point
stays in their local [Map view](map-rendering.md#local-session-settings).

## Observation

Produced by Analyzer, sent to Map over IPC, and published by Map to the Broker.

| Field | Type | Notes |
| --- | --- | --- |
| `observerId` | String | Identifier of the reporting client/device, 1–64 UTF-8 bytes |
| `team` | String | Team color of the observed player: tagged by the operator (#199) or the AI's bracelet color: `red`, `blue`, or `unknown` when the AI saw no clear team band (FR-6) |
| `latitude` | Float | Calculated target latitude |
| `longitude` | Float | Calculated target longitude |
| `confidence` | Float | `0.0`–`1.0`, reliability of this single local Observation |
| `timestamp` | Int | Unix time in milliseconds |

The six fields above are the entire shared `Observation` object. Analyzer-to-Map
IPC adds only an outer `"type":"OBSERVATION"` field; Map publishes the original
six fields to Broker unchanged. See `spec/ipc.md`. The image angle and distance
are not part of this shared object. The coordinate calculation and the local confidence policy
are defined in `spec/analyzer-observation.md`.

## Target

Produced by Target Service, published on `targets.updated`.

| Field | Type | Notes |
| --- | --- | --- |
| `targetId` | String | Identifier assigned by Target Service to a group of nearby observations of one team, 1–128 UTF-8 bytes |
| `team` | String | Team color shared by all observations of the target: `red`, `blue` or `unknown` |
| `latitude` | Float | Aggregated target latitude |
| `longitude` | Float | Aggregated target longitude |
| `probability` | Float | `0.0`–`1.0`, aggregated target-location confidence computed by Target Service |
| `lastSeenAt` | Int | Unix time in milliseconds of the most recent relevant observation |

`Target.probability` is separate from `Observation.confidence` and depends on
evidence from multiple observers, coordinate agreement and freshness. Its calculation, spatial grouping, and time decay are specified in
`spec/target-aggregation.md`.

## JSON encoding

Shared domain objects are single-line JSON objects with exactly their respective
table fields. The Analyzer-to-Map IPC adds only its transport `type` field; the
Broker's payload remains the six-field `Observation` domain object.

Identifier lengths are bounded so that Map's state of at most 64 Targets stays
below the 64 KiB limit of one JSON data-helper call. A server-assigned
`observerId:timestamp[:n]` id of a 64-byte `observerId` fits in 128 bytes.
Runtime, Target Service and the Go Map prototype reject longer identifiers.
Target Service also rejects an `observerId` of only whitespace.

## Open questions

Not decided here; see `docs/ai-context/02-open-questions.md` → "Domain model" and "Target Service":

- device/observer identifier format beyond the length bounds above;
- field calibration of the local confidence constants in `spec/analyzer-observation.md`.

Aggregation, duplicates, and expiry are defined in `spec/target-aggregation.md`.
