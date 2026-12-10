# Data model specification

Status: approved by the Broker and Target Service, Analyzer, and Tactical Map owners.

This document formalizes the shared structures introduced conceptually in
`docs/ai-context/04-data-model.md`, for use by `spec/ipc.md` and `spec/broker-protocol.md`.

The approved tables below describe the current wire format. A compatible representation
of an unknown team and owner review are pending in #150. An operator's own GPS point
stays in their local [Map view](map-rendering.md#local-session-settings).

## Observation

Produced by Analyzer, sent to Map over IPC, and published by Map to the Broker.

| Field | Type | Notes |
| --- | --- | --- |
| `targetId` | String | Identifier of the observed target: the marker id as a decimal string, e.g. `"17"` |
| `observerId` | String | Identifier of the reporting client/device |
| `latitude` | Float | Calculated target latitude |
| `longitude` | Float | Calculated target longitude |
| `confidence` | Float | `0.0`–`1.0`, reliability of this single local Observation |
| `timestamp` | Int | Unix time in milliseconds |

The six fields above are the entire shared `Observation` object. Analyzer-to-Map
IPC adds only an outer `"type":"OBSERVATION"` field; Map publishes the original
six fields to Broker unchanged. See `spec/ipc.md`. Detector angles and distances
are not part of this shared object. The coordinate calculation and the local confidence policy
are proposed in `spec/analyzer-observation.md` (issue #98, pending review).

## Target

Produced by Target Service, published on `targets.updated`.

| Field | Type | Notes |
| --- | --- | --- |
| `targetId` | String | Stable identifier of the physical target |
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

## Open questions

Not decided here; see `docs/ai-context/02-open-questions.md` → "Domain model" and "Target Service":

- device/observer identifier format;
- Analyzer's local confidence estimation policy (proposed in `spec/analyzer-observation.md`, pending review).

Aggregation, duplicates, and expiry are defined in `spec/target-aggregation.md`.
