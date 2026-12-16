# Target aggregation specification

Status: approved on 16 December 2026: proposed in issue #91 (Sprint 3), extended by the #148 restart
policy and the #187 team-based target assignment.

This specification defines how Target Service derives the six-field `Target` from
six-field `Observation` messages in `spec/data-model.md`. The algorithm is a
small, deterministic heuristic for an airsoft map, **not** a statistically
calibrated posterior probability. It may be refined after field measurements.

## Ownership and interfaces

- Analyzer assigns `Observation.team`, `confidence` and geographic coordinates.
  The method for assigning local confidence is a separate decision (#98).
- Map forwards the six Observation fields unchanged to Broker topic
  `observations`; Broker transports messages without interpreting them.
- Target Service validates observations, assigns each one to a target
  (`targetId`), aggregates them per assigned `targetId`, computes
  `Target.probability`, `latitude`, `longitude`, and `lastSeenAt`, and
  publishes the six-field Target on `targets.updated`.
- DBMS executes SQL and stores data without knowing the aggregation formula.
  No new fields or topics are introduced by this specification.

## Initial constants

| Name | Value | Meaning |
| --- | --- | --- |
| `HALF_LIFE_MS` | `30000` | A local observation loses half of its weight every 30 seconds |
| `MAX_AGE_MS` | `120000` | Evidence expires at age >= 120 seconds |
| `FUTURE_TOLERANCE_MS` | `5000` | Maximum allowed device clock lead on arrival |
| `CLUSTER_RADIUS_M` | `20.0` | Maximum distance from a candidate anchor to a group member, and from an Observation to the target it joins |
| `RECALC_INTERVAL_MS` | `5000` | Recalculate active targets for time decay |

Constants are initial prototype choices, not measured GPS/camera accuracy
guarantees. The same constants must be used in tests.

## Validation and per-observer state

On receiving a message at server time `nowMs`:

1. Parse exactly the six `Observation` fields from `spec/data-model.md`.
   Require a non-blank `observerId` of at most 64 UTF-8 bytes, `team` equal
   to `red`, `blue` or `unknown` (case-sensitive), finite numeric coordinates
   (`-90 <= latitude <= 90`, `-180 <= longitude <= 180`), and finite
   `0 <= confidence <= 1`. `timestamp` must be an integer Unix millisecond
   value representable by signed 64-bit integer. Reject malformed values.
2. Reject `timestamp > nowMs + FUTURE_TOLERANCE_MS`. Set the internal
   normalized observation time to `min(timestamp, nowMs)`. This avoids
   negative ages for small clock skew; it does not rewrite the wire message.
3. Reject a message if its normalized age is >= `MAX_AGE_MS`.
4. Assign the observation to a target as described in
   [Target assignment](#target-assignment).
5. Keep one latest accepted observation per pair
   `(targetId, observerId)` of the assigned `targetId`. If the incoming
   normalized timestamp is less than or **equal to** the stored timestamp,
   ignore it, even when its coordinates or confidence differ. Otherwise
   replace the old value.
   Thus one device never counts as several independent confirmations.
6. Discard expired entries from active in-memory state during processing and
   periodic recalculation. `confidence = 0` is valid but carries no evidence.

Server time is the trusted clock for decay; `lastSeenAt` comes from accepted
normalized observation timestamps. Messages dropped by Broker are not retried
by this algorithm. Observer IDs identify devices only; true statistical
independence and clock synchronization are assumptions, not guaranteed here.

## Target assignment

Analyzer reports the team color, not the identity of the player it sees (#187),
so Target Service groups observations into targets itself. For a valid
observation at server time `nowMs`:

1. Candidates are the existing targets of the same `team`. `unknown` is a
   team of its own: it merges only with `unknown`.
2. A candidate is active if it still has positive-weight evidence that is
   unexpired at `nowMs` (step 6 above). Its current position is the winning
   group's weighted mean from
   [Coordinate agreement and group selection](#coordinate-agreement-and-group-selection),
   with weights evaluated at the observation's normalized time.
3. Choose the active candidate whose current position is nearest to the
   observation, if that great-circle distance is <= `CLUSTER_RADIUS_M`. For
   equal distances prefer the later `lastSeenAt` of the current group, then
   the lexicographically smaller `targetId` (bytewise UTF-8 order).
4. Otherwise create a new target with
   `targetId = observerId + ":" + timestamp`, using the decimal wire
   `timestamp`, e.g. `devA:1800000000000`. If that `targetId` is already
   known to Target Service, append `:2`, `:3`, ... until it is unique. Known
   ids include stale targets and every `target_id` restored after a restart.
5. The new target takes the observation's `team`; all observations of one
   target have the same team, and the published Target carries it.

An assignment is final: it is stored with the observation and never
recomputed, even when the target's group or position changes later. A stale
target is not active, so new evidence near it starts a new target. A player
who moves farther than `CLUSTER_RADIUS_M` from the current position also
starts a new target, and the old one decays and becomes stale.

Duplicates are detected per assigned `(targetId, observerId)` pair. A replay
that is assigned to a different target, for example after its first target
became stale, is not recognized as a duplicate.

## Time decay and independent evidence

For each unexpired observation `i` at server time `t`:

```text
ageMs = max(0, t - normalizedTimestamp_i)
weight_i = confidence_i * 2^(-ageMs / HALF_LIFE_MS)
```

Exclude weight-zero records from candidate groups and from location estimates.
For a group `G` containing distinct observers, compute:

```text
probability(G) = 1 - product(1 - weight_i for i in G)
```

The result is in `[0, 1]`. Do **not** sum confidences or count repeated
reports from the same `observerId`. In particular, two colocated observations
with confidence 0.8 and 0.6 yield `1 - (0.2 * 0.4) = 0.92`, not 1.4.

These inputs are heuristic confidence scores: `Target.probability` expresses
relative trust in the **reported location**, not a calibrated probability that
a particular enemy exists or a proof of observer independence.

## Coordinate agreement and group selection

Use great-circle distance in meters (haversine, Earth radius `6371000` m)
between latitude/longitude pairs. Do not compare raw degree differences to a
threshold in meters.

For a given `targetId`, after filtering expired and zero-weight records:

1. Treat every remaining observation as a candidate anchor.
2. For each anchor, form a candidate group with all active observations no
   farther than `CLUSTER_RADIUS_M` from that anchor (including the anchor).
   This is **anchor-radius** grouping; two members may be up to 40 m apart.
3. Score each candidate using `probability(G)`; choose the largest score.
   For exact score ties, prefer the group whose maximum normalized timestamp
   is later; if still tied, choose the lexicographically smallest
   `observerId` of its anchor (bytewise UTF-8 order). Evaluate anchors in
   sorted observer ID order for reproducibility.
4. Compute the selected group's latitude and longitude using weighted
   arithmetic means, `sum(weight_i * coordinate_i) / sum(weight_i)`.
   This approximation is intended for a small local map away from the
   antimeridian and poles; it is not a global geodesic estimator.
5. Set `lastSeenAt` to the greatest normalized timestamp among **contributing**
   observations in the selected group, not the recalculation time.
6. Publish a Target with the winning group's location and probability.

A geographically incompatible observation does not increase the probability
of the winning group. No motion tracking, Kalman filtering, per-target
multi-cluster history or observer reputation is included in this increment.
Within `CLUSTER_RADIUS_M`, a moving target may temporarily retain an older,
more strongly supported position until fresh evidence outweighs it.

## Periodic refresh, expiry, and persistence

Recompute active targets every `RECALC_INTERVAL_MS`, even if no message arrives,
so their published probability can decrease. Publish the updated Target with
the existing six fields. When all positive-weight observations expire, keep
the last published coordinates and `lastSeenAt` and publish **one** transition
to `probability = 0.0` (stale); do not emit repeated zero updates until new
evidence arrives. A target never observed with positive weight need not be
published. No extra `expired` field is introduced.

The calculation and deduplication state may initially be kept in Target
Service memory. Once its DBMS client is available, Target records can be
stored through the already specified SQL interface.

### Bounded restart policy (#148, approved)

Target Service uses two internal SQL tables:

```text
observations(target_id TEXT, observer_id TEXT, team TEXT, latitude REAL,
             longitude REAL, confidence REAL, timestamp INTEGER,
             normalized_timestamp INTEGER)
targets(target_id TEXT, team TEXT, latitude REAL, longitude REAL,
        probability REAL, last_seen_at INTEGER)
```

One INSERT stores the assigned `target_id`, the six wire fields and the
normalized timestamp. The `target_id` and `normalized_timestamp` columns of
`observations` are not part of any application, IPC or Broker message. Raw and
normalized times are both strictly newer for a given assigned
`(target_id, observer_id)` pair; replay of the same raw timestamp to the same
target cannot gain freshness by arriving again.

A single Target Service restores validated committed rows before subscribing.
It keeps every stored assignment instead of assigning rows again, retains the
latest timestamps for deduplication and every known `target_id`, restores only
unexpired latest evidence, and seeds the last Target/stale flag from persisted
Targets. Normal periodic recomputation uses the original normalized timestamps
and the current server clock; it never replays an unknown SQL write. An
Observation committed before an interrupted Target write can be reconciled by
recomputation.
A persisted Target row does not prove delivery, so exactly-once publication is
not guaranteed, including stale updates across crashes.

The existing DBMS response limit (1 MiB per SELECT) bounds this recovery.
Incompatible legacy schemas (including the layouts without `team` from before
#187), invalid rows, observations of one `target_id` with different teams, a
Target whose team differs from its observations, partial nonempty schemas,
oversized history and a clock behind persisted normalized times fail
explicitly without deleting data. Use a new snapshot or agree on a migration.
SQL cleanup, schema migration, automatic reconnection and transactions remain
out of scope.

## Deterministic acceptance vectors

Each row starts with empty active state unless it explicitly says otherwise.
Use `t0 = 1800000000000` milliseconds. All test coordinates are in degrees.
`A`, `B` and `C` are distinct `observerId` values reporting `team = "red"`
unless a row names another team. `A:t0` is the `targetId`
`A:1800000000000` that the first observation of `A` creates.
Unless specified, the coordinates are `(0.0, 0.0)` and the observation time
is `t0`. Latitude `0.00009` is about 10 m and `0.00027` about 30 m from
`(0,0)`. Compare floating-point results within `1e-9`.

| Scenario | Observations / evaluation time | Expected |
| --- | --- | --- |
| One observer | A: 0.8; at t0 | Target A:t0, team red; P = 0.8, lat/lon = 0, lastSeenAt = t0 |
| Two independent observers | A: 0.8, B: 0.6; at t0 | B joins A:t0; P = 0.92, lat/lon = 0, lastSeenAt = t0 |
| Duplicate | Previous pair, replay A with the same timestamp; at t0 | P still 0.92, no extra evidence |
| Older report | A: 0.8 at t0, then A: 0.9 at t0 - 1; at t0 | Joins A:t0 and is ignored; P still 0.8 |
| Newer replacement | A: 0.8 at t0, then A: 0.5 at t0 + 1000; evaluate at t0 + 1000 | A:t0; P = 0.5, lastSeenAt = t0 + 1000 |
| Half-life | A: 0.8, B: 0.6 at t0; evaluate at t0 + 30000 | A:t0; weights 0.4 and 0.3; P = 0.58, lastSeenAt = t0 |
| Conflicting location | A: 0.8, B: 0.6 at (0,0), C: 0.9 at (0,0.001); at t0 | C starts C:t0 with P = 0.9 at (0,0.001); A:t0 keeps P = 0.92 at (0,0) |
| Same team, 10 m | A: 0.8 at (0,0), B: 0.6 at (0.00009,0); at t0 | One target A:t0; P = 0.92, lat = 0.6 * 0.00009 / 1.4, lon = 0 |
| Different team | A: 0.8 red, B: 0.6 blue, both at (0,0); at t0 | Two targets: A:t0 red with P = 0.8, B:t0 blue with P = 0.6 |
| Unknown team | A: 0.8 unknown, B: 0.6 red, C: 0.6 unknown; at t0 | A:t0 unknown with A and C, P = 0.92; B:t0 red with P = 0.6 |
| Same team, 30 m | A: 0.8 at (0,0), B: 0.6 at (0.00027,0); at t0 | Two targets: A:t0 with P = 0.8, B:t0 with P = 0.6 at (0.00027,0) |
| Id collision | A: 0.8 at (0,0), then A: 0.6 at (0.00027,0), both at t0 | The second starts A:t0:2 with P = 0.6; a third at (0.00054,0) starts A:t0:3 |
| Expired | A: 0.8, B: 0.6 at t0; evaluate at t0 + 120000 | A:t0 P = 0; keep last position and lastSeenAt = t0 |
| Stale target | A: 0.8 at t0 is stale at t0 + 120000, then B: 0.6 at t0 + 120001 | B starts B:1800000120001 with P = 0.6; A:t0 is not updated again |
| Invalid confidence | A: 1.2 at t0 | Rejected; no Target emitted |
| Invalid team | A: 0.8 with team `green` at t0 | Rejected; no Target emitted |
| Future timestamp | A: 0.8 at t0 + 5001; received at t0 | Rejected; no Target emitted |

Also cover zero confidence (does not increase P, and a target with only
zero-weight evidence is not active), out-of-range coordinates, non-finite
numbers, malformed JSON, the removed `targetId` Observation field, and stable
deterministic tie breaking of both group selection and target assignment.

## Reproduction

The Go implementation in Target Service should provide a deterministic pure
aggregation function accepting observations and `nowMs`; no wall-clock reads
inside it. Target assignment is part of the same deterministic core. A
table-driven `go test` using the vectors above is the acceptance test when
implementation is added. Until then this document is a reviewed
design contract, **not** evidence that aggregation or DBMS persistence has
already been implemented.
