# Analyzer observation specification

Status: approved on 16 December 2026: proposed in issue #98 (Sprint 3) and revised for the
bracelet-color scenario of #187, including the local confidence policy.

This specification defines how Analyzer turns one AI recognition result for a camera frame and the
device pose into an `Observation` from `spec/data-model.md`: the camera geometry, the coordinate
calculation, the local `Observation.confidence` policy and the team. Like
`spec/target-aggregation.md`, it is a small, deterministic heuristic for an airsoft map, **not** a
calibrated measurement model. It may be refined after field tests.

## Ownership and interfaces

- Analyzer (`.tc` code) performs the calculation and assigns `Observation.team` and
  `Observation.confidence`.
- The Runtime vision API (`vision.recognize`, `vision.status`, `vision.bbox`, `vision.teamColor`;
  [`runtime-api.md`](runtime-api.md#still-image-vision-api-141-approved)) supplies
  the model's answer for one authorized image. The model never calculates coordinates or confidence.
- Map forwards the six `Observation` fields unchanged; Target Service assigns them to targets and
  aggregates them (`spec/ipc.md`, `spec/target-aggregation.md`). Analyzer does not choose a
  `targetId`: the bracelet gives the team, not the identity of the player.

## Inputs

For every analyzed frame Analyzer needs the following values.

| Input | Unit and range | Source |
| --- | --- | --- |
| `status` | `present`, `absent` or `uncertain` | `vision.status(result)` |
| `bbox` `x`, `y`, `w`, `h` | Normalized to the image, `0..1`; `x`, `y` is the top-left corner, `w`, `h` are greater than 0, and the box lies inside the image | `vision.bbox(result)`; may be absent even for `present` |
| `teamColor` | `red`, `blue` or none | `vision.teamColor(result)` |
| device `latitude`, `longitude` | WGS84 degrees | Runtime location API, or the launcher (see "Configured loop") |
| device `heading` | Degrees in `[0, 360)`, measured **clockwise from true north**; the direction in which the **camera looks** | Runtime orientation API, or the launcher |
| `timestamp` | Unix time in milliseconds, read after the pose and before the vision call | `time.nowMs()` |
| `observerId` | Device identifier | Launch configuration |

The analyzed image is the operator's phone camera, connected to the laptop by USB. The phone's
heading describes only that camera, so no other camera may be used for the Analyzer (#187).

Assumptions of the calculation:

- the image is landscape and upright with a `16:9` aspect, and the camera is held roughly level,
  so pitch and roll are ignored;
- the box contains one whole standing person. A frame with several people is described by the
  model's single box;
- `heading` is the direction of the camera axis and refers to true north. A declination
  correction belongs to the source of the heading, not to Analyzer.

## Calculation

The axes match the Map: north is up, east is right (`spec/map-rendering.md`). Angles grow clockwise.

Constants:

| Name | Value | Meaning |
| --- | --- | --- |
| `EARTH_RADIUS_M` | `6371000` | The radius also used by `spec/target-aggregation.md` |
| `MAX_RANGE_M` | `100` | Largest accepted `distance`; also the limit of the approximation below |
| `MAX_ABS_LATITUDE` | `80` | Largest accepted `abs(latitude)` of the device |
| `CAMERA_HFOV_DEG` | `70` | Horizontal field of view of the phone camera |
| `IMAGE_ASPECT` | `16:9` | Width to height of the image |
| `PERSON_HEIGHT_M` | `1.7` | Assumed height of a player |

The camera is a pinhole camera. With `tanHalfHfov = tan(CAMERA_HFOV_DEG / 2)` and
`tanHalfVfov = tanHalfHfov * 9 / 16`, all angles in degrees and converted to radians for `sin` and
`cos`:

```text
relativeAngle = atan((2 * x + w - 1) * tanHalfHfov)       -- degrees, positive to the right
depth         = PERSON_HEIGHT_M / (2 * h * tanHalfVfov)   -- meters along the camera axis
distance      = depth / cos(relativeAngle)                -- meters from the camera
bearing       = (heading + relativeAngle) mod 360         -- degrees clockwise from true north
north         = distance * cos(bearing)                   -- meters
east          = distance * sin(bearing)                   -- meters
latitude      = deviceLatitude  + degrees(north / EARTH_RADIUS_M)
longitude     = deviceLongitude + degrees(east / (EARTH_RADIUS_M * cos(deviceLatitude)))
```

`2 * x + w - 1` is the horizontal position of the box center in `[-1, 1]`, so `abs(relativeAngle)`
is at most `CAMERA_HFOV_DEG / 2`. `.tc` has no `atan`: Analyzer sums the first 61 terms of its
Maclaurin series, which converges well inside the accepted range (`abs(t) <= 0.71`). The vertical
position `y` of the box is not used.

This is the local tangent plane approximation. For `distance <= MAX_RANGE_M` it differs from the
exact great-circle destination by about `distance^2 / (2 * EARTH_RADIUS_M)`, that is at most one
millimeter, which is irrelevant next to the errors below.

Accuracy: the result is only as good as its inputs. Device GPS error is typically several meters.
A heading error of 5 degrees moves the target by about 1.7 m at 20 m. The distance depends on the
uncalibrated field of view and on the assumed height: a 1.5 m player or a box that misses the feet
makes the distance too large by 10 to 20 percent or more. No accuracy better than meters may be
claimed for an `Observation`.

Precision: arithmetic uses `Float` (IEEE 754 binary64). `latitude` and `longitude` must keep at least
six decimal places (about 0.1 m) when they are serialized; rounding to fewer places is not allowed.

## Validation

Analyzer creates **no** `Observation` for a frame that breaks a rule. It never guesses a missing
value; it reports the problem locally with `runtime.log` and goes on with the next frame. Rules are
checked in this order; the first failing rule names the reason.

| Reason | Rule |
| --- | --- |
| `INVALID_POSITION` | Device position unavailable, not finite, `abs(latitude) > MAX_ABS_LATITUDE`, or `longitude` outside `[-180, 180]` |
| `INVALID_HEADING` | Device heading unavailable, not finite, or outside `[0, 360)` |
| `NOT_CONFIRMED` | `status` is not `present`, or vision is unavailable |
| `NO_BOX` | `present` without a box |
| `INVALID_DISTANCE` | `distance` not finite, `<= 0`, or `> MAX_RANGE_M` |
| `INVALID_RESULT` | The calculated `longitude` is outside `[-180, 180]` (the antimeridian is not supported) |

The reason names only label the cases in the test vectors; they are not a wire value. A frame with
an unusable pose makes no vision call, so no image is uploaded for it.

## Observation assembly

For a valid frame Analyzer creates one `Observation` with exactly the six fields of
`spec/data-model.md`:

| Field | Value |
| --- | --- |
| `observerId` | The device identifier |
| `team` | `teamColor` if it is `red` or `blue`, otherwise `unknown` |
| `latitude`, `longitude` | The result of "Calculation" |
| `confidence` | The local confidence below |
| `timestamp` | The `timestamp` input |

Analyzer then sends the `Observation` to Map as specified in `spec/ipc.md`.

## Local confidence policy

`Observation.confidence` is the reliability of **one local report of the target location**. The
model gives no score, so a `present` answer with a box is treated as a reliable recognition, and the
uncertainty comes from the geometry. It is different from `Target.probability`, which Target Service
computes from several observations.

```text
confidence = CONFIDENCE_MAX / (1 + distance / CONFIDENCE_DISTANCE_SCALE_M)
```

| Name | Value | Meaning |
| --- | --- | --- |
| `CONFIDENCE_MAX` | `0.9` | Upper bound: GPS and heading errors always remain, so the value is never `1.0` |
| `CONFIDENCE_DISTANCE_SCALE_M` | `25` | The distance at which the confidence has fallen to half of `CONFIDENCE_MAX` |

| `distance` (m) | 2 | 10 | 25 | 50 | 100 |
| --- | --- | --- | --- | --- | --- |
| `confidence` | 0.8333 | 0.6429 | 0.45 | 0.3 | 0.18 |

Reasons for this shape:

- the position error caused by heading and box errors grows with the distance, so a farther target
  is less reliable;
- the value stays above 0 for every accepted frame, because a `confidence` of 0 carries no evidence
  in `spec/target-aggregation.md`;
- one scale constant keeps the policy easy to explain and to tune.

For example, one observation at 10 m gives a target probability of 0.6429 in Target Service, and two
independent observers at 10 m give `1 - (1 - 0.6429)^2 = 0.8724`.

The constants are initial prototype choices to be tuned in field tests, not measured accuracy. The
same constants must be used in tests.

## AI recognition boundary

The instructor requires a demonstration of AI-based recognition of players and targets (C-13,
FR-2). #104/#129 selected OpenRouter for the demonstration. The recorded NFR-1/C-8 exception
is described in `docs/requirements.md`.

1. An Observation about another player is sent only after a `present` result with a box. For
   `absent`, `uncertain` or unavailable vision (no opt-in, image, credentials or helper, a provider
   or network error including HTTP 429, a timeout or an invalid result) the frame is suppressed.
2. The model reports presence, the box and the bracelet color. Analyzer alone turns them into
   world coordinates and confidence.
3. Target Service keeps the assignment to targets and the aggregation, and Map keeps the display.

Vision is called once per frame, before IPC delivery, because the decision gates the delivery.
Cloud latency (at most 16 seconds) therefore delays local feedback. The model's color describes
the person in the box; the prompt tells it to ignore clothing and objects of the team colors.

### Configured loop

With a VM launch config, the Analyzer reads these `app` keys:

| Key | Value |
| --- | --- |
| `observerId` | Required String of 1–64 UTF-8 bytes ([`data-model.md`](data-model.md)); a missing or empty value logs `analyzer-missing-observer`, a longer one `analyzer-invalid-observer` |
| `cycles` | Optional frame count, default `1`; `0` runs until the process is stopped; a negative value logs `analyzer-invalid-cycles` |
| `poseSource` | Optional `runtime` (default: Runtime location and orientation) or `host`; otherwise `analyzer-invalid-pose-source` |
| `statsIntervalMs` | Optional period of the frame summary, default `60000`; a value of `0` or less logs `analyzer-invalid-stats-interval` |
| `team` | Optional `red` or `blue` tagged by the operator (#199): every Observation carries it instead of the AI's bracelet color; any other value logs `analyzer-invalid-team` |

The starts of two frames are at least `4000` ms apart: after a quick frame Analyzer waits with
`time.sleep` for the rest of the interval, and a slow vision call needs no wait. Four seconds keep
one client under the free OpenRouter model's limit of about 20 requests a minute (#191).
These keys hold a String or an Int; a value of another JSON type stops the Analyzer with a
Runtime error.

With `poseSource` set to `host`, the pose comes from the launcher's host update channel
(`runtime.pollHostUpdate()`). Each packet is a flat JSON object; `status` is a String and
`latitude`, `longitude` and `headingDeg` are numbers. Any other JSON type stops the Analyzer with
a Runtime error. The latest packet wins. A usable pose is
`{"status":"fix","latitude":..,"longitude":..,"headingDeg":..}`, where `headingDeg` is the
bearing of the phone's rear camera ([`map-rendering.md`](map-rendering.md)). Any other status,
a position out of range, or a missing or out-of-range `headingDeg` makes the frame report
`analyzer-location-unavailable` or `analyzer-heading-unavailable` until the next packet.

Each frame logs one line:

| Line | Meaning |
| --- | --- |
| `analyzer-sent 1` | The Observation was delivered to Map |
| `analyzer-sent -1` | Map is absent; the Observation was not delivered |
| `analyzer-suppressed <absent\|uncertain>` | `NOT_CONFIRMED` |
| `analyzer-suppressed unavailable: <code>` | `NOT_CONFIRMED`: vision failed with the `vision.error()` code ([`runtime-api.md`](runtime-api.md#still-image-vision-api-141-approved)), for example `http-429` |
| `analyzer-rejected no-box` | `NO_BOX` |
| `analyzer-rejected distance` | `INVALID_DISTANCE` |
| `analyzer-rejected result` | `INVALID_RESULT` |
| `analyzer-location-unavailable`, `analyzer-heading-unavailable` | Unusable pose |

A repeated state without a delivery is logged once; every delivery is logged.

Before a frame, once at least `statsIntervalMs` have passed since the previous summary (or the
start) and at least one frame ran, the Analyzer logs the frames of that period (#194):

```text
analyzer-stats frames=N sent=N suppressed=N unavailable=N rejected=N no-pose=N
```

`sent` counts deliveries (including `analyzer-sent -1`), `suppressed` the `absent` and
`uncertain` results, `unavailable` failed vision calls, `rejected` the `analyzer-rejected` lines
and `no-pose` the frames without a usable position or heading. The counts then restart from zero.

## Implementation status

The calculation and all 14 reference vectors execute in the real `app/analyzer/tc/observation.tc`.
It serializes Observations with the approved #127 JSON/String helpers and sends them via
`runtime.ipc_send`. `analyzer_tc_ipc_e2e` checks the delivery to a separate `.tc` listener, and
`analyzer_tc_live_e2e` runs the configured loop with the fake vision helper. `.tc` has no
trigonometry in the Runtime; `sinDeg`, `cosDeg` and `atanDeg` remain in the Analyzer source.

## Test vectors

`spec/analyzer-observation-vectors.json` (version 2) holds the vectors. Each one has an `input`
(observer id, timestamp, device position, device heading and the `vision` result) and the
`expected` result: the list of `Observation` objects and the rejected reasons. A position or heading
that is `null` means "unavailable". Floating-point values are compared within `1e-9`, as in
`spec/target-aggregation.md`. Every expected `Observation` has exactly the six fields of
`spec/data-model.md` and is valid for `spec/ipc.md` after adding `"type":"OBSERVATION"`.

| Vector | Expected |
| --- | --- |
| `absent` | `NOT_CONFIRMED` |
| `uncertain` | `NOT_CONFIRMED` |
| `center-east` | One red `Observation`: a box in the center, 10.79 m east of the device |
| `right-of-center-heading-wraps` | One blue `Observation`; heading 350 wraps the bearing |
| `southwest-in-southern-western-hemisphere` | One `unknown` `Observation`; checks the signs of latitude and longitude |
| `left-edge-far` | One `Observation` at the left edge of the image, 86.7 m away |
| `position-unavailable` | `INVALID_POSITION` |
| `latitude-out-of-range` | `INVALID_POSITION` (latitude 91) |
| `latitude-beyond-supported` | `INVALID_POSITION` (latitude 80.5) |
| `heading-unavailable` | `INVALID_HEADING` |
| `heading-360` | `INVALID_HEADING` |
| `present-without-box` | `NO_BOX` |
| `beyond-maximum-range` | `INVALID_DISTANCE` |
| `antimeridian` | `INVALID_RESULT` |

For example, the vector `center-east`:

```json
{
  "input": {
    "observerId": "device-1",
    "timestamp": 1800000000300,
    "position": {"latitude": 59.9505, "longitude": 30.311},
    "heading": 90.0,
    "vision": {"status": "present", "bbox": {"x": 0.45, "y": 0.3, "w": 0.1, "h": 0.2},
               "teamColor": "red"}
  },
  "expected": {
    "observations": [
      {"observerId": "device-1", "team": "red", "latitude": 59.9505,
       "longitude": 30.311193791811, "confidence": 0.628659292914, "timestamp": 1800000000300}
    ],
    "rejected": []
  }
}
```

The expected values were calculated with the formulas above in binary64 with the library `atan`,
independently of the `.tc` series.

## Open questions

Not decided here; see `docs/ai-context/02-open-questions.md`:

- calibration of the field of view, the assumed player height and the confidence constants with
  field measurements;
- frames with several players, and portrait or tilted images;
- true versus magnetic north of the phone heading;
- the device identifier format.
