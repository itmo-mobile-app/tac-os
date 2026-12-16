# Proposed OpenRouter vision integration and evaluation

Status: #104/#129 PoC accepted for the demonstration. The #141 still-image
Runtime interface is implemented and approved in
[Runtime API](../../spec/runtime-api.md#still-image-vision-api-141-approved).
The configured `.tc` Analyzer calls it once per frame before local IPC
delivery and derives the person's position from the box (#142, #187).
Real-provider acceptance through the actual Analyzer remains a manual
verification.

## Goal and evaluation boundary

Show **real** model-based visual detection of any visible person, including
ordinary players wearing casual clothes, T-shirts or sportswear without
uniforms or airsoft markers. The chosen model receives an authorized still
image and may state whether a person is visible, optionally provide a
region within the image and report the color of a visible team bracelet.
This is intentionally **not** automatic personal identification, distance
estimation, geographic localization or proof of target identity. Analyzer
derives the angle and distance from the region (`spec/analyzer-observation.md`).

The demonstration uses `nvidia/nemotron-3.5-super-vl:free`, selected after the
operator's image tests reported in [#104](https://github.com/itmo-mobile-app/tac-os/issues/104#issuecomment-7008487952).

## External API interaction (implemented PoC)

The CLI `tools/openrouter-vision/` sends a single
`POST https://openrouter.ai/api/v1/chat/completions` request:

- `Authorization: Bearer $OPENROUTER_API_KEY` (environment only);
- `model` from `OPENROUTER_MODEL` or explicit CLI argument;
- another OpenAI-compatible provider replaces OpenRouter through
  `TACOS_VISION_API_URL` and `TACOS_VISION_API_KEY`, and the Runtime's model
  through `TACOS_VISION_MODEL` (#197). Its terms and data handling need the
  same review as OpenRouter's before real frames are sent;
- one `messages[0].content` array with `text` and
  `image_url.url = data:<mime>;base64,<bytes>`;
- `temperature = 0` and `max_tokens = 220` by default; for the
  tested free NVIDIA Nemotron 3.5 Super VL endpoint, the CLI requests
  `max_tokens = 1024`, `reasoning.enabled = false` and
  `response_format.type = "json_object"` to avoid empty completions.
  Other models do not automatically receive the NVIDIA-specific fields.
  These settings do not promise deterministic behavior or fixed costs.

The CLI requires an explicit `-send-image` consent switch; local input
is a regular JPEG/PNG/WebP file up to 2 MiB, timeout is 15 seconds by
default (max 60s), and there is no automatic retry. Every failed or
invalid response is treated as a failure, **not** as "no player".

OpenRouter documents the multimodal Chat Completions input shape at:
[OpenRouter multimodal image tutorial](https://openrouter.ai/blog/tutorials/send-image-to-llm/)

## Result schema

The validated PoC output is delivered to `.tc` as a String in #141.

```json
{"status":"present","bbox":{"x":0.10,"y":0.20,"w":0.30,"h":0.40},"teamColor":"blue"}
```

| Field | Meaning |
| --- | --- |
| `status` | Required enum `present` / `absent` / `uncertain` |
| `bbox` | Required field, `null` unless status is `present`; for `present` it may still be `null` |
| `bbox.x/y/w/h` | If present: finite normalized image coordinates, `w/h > 0`, rectangle within the image bounds |
| `teamColor` | Required field (#187): `red` or `blue` for a visible team bracelet or armband on the person's wrist or arm; `null` when no band is visible, its color or owner is unclear, and always for `absent` / `uncertain`. Clothing and objects of those colors are ignored |

Extra keys, text outside the JSON object, unexpected enum values, impossible
boxes, missing completion content or provider errors are rejected. The
PoC returns only the normalized validated result to stdout; it does
not dump raw model answers or image bytes.

**No model-generated confidence enters `Observation.confidence`.**
The current Analyzer confidence is a geometric heuristic in
`spec/analyzer-observation.md`, and the aggregated Target probability
belongs to Target Service. A `present` result without a `bbox` is *not
sufficient* to construct an Observation: the box is the only source of the
angle and distance.

## Ownership and separation of concerns

| Owner | Responsibility |
| --- | --- |
| @TheGeniusOfEternity (#129) | OpenRouter account/configuration, PoC CLI, cost/privacy constraints, proposed handoff and agreement with Analyzer |
| @slutswarming (#104, #142) | Evaluate real image examples, define acceptance, consume approved AI result in the `.tc` Analyzer, own `Observation` coordinates |
| @pateWY (#141) | Decide and implement the **new** VM-facing camera/vision Runtime API, error semantics and ownership of frame capture |
| @m4shustik-s / @pypynyaa | Approve any new `.tc` return type / ABI before compiler or VM implementation |
| Instructor | Resolve explicitly whether the cloud AI demo is an allowed exception to NFR-1/C-8 |

Still-image flow implemented for #141:

```text
Authorized JPEG / PNG / WebP → Go vision helper → OpenRouter
                                  ↓ validated status, optional bbox, team band color
                            Runtime → vision.recognize() → .tc
```

The ArUco detector, `camera.detectMarkers()` and its private `DETECT`
protocol were removed in #187. The helper captures nothing itself: in the
desktop session the Map launcher sets `TACOS_VISION_IMAGE` to the latest
preview frame of the USB phone camera
([tactical marks](../../spec/map-rendering.md#tactical-marks-in-the-desktop-map)).

Since #187 the six-field `Observation` and `Target` (`spec/data-model.md`)
carry `team`; Analyzer takes it from `teamColor`. The box and the rest of
the AI result are not written into Broker/DBMS.

## Real-image evaluation protocol and initial operator results

Use the **same authorized images** for every candidate vision model.
Record only fixture IDs, expected labels, normalized result, latency,
HTTP status and observed provider cost (if supplied), **not the image or
raw model text**. The file paths/rights and test results should be kept
in the local evaluation sheet, not committed unless redistribution is
explicitly permitted.

| Case ID | Ground truth | Purpose |
| --- | --- | --- |
| P1 | One visible player with marker | Positive detection |
| P2 | Player far away / small in frame | Weak positive |
| P3 | Partially occluded player | Ambiguous or positive depending on agreed annotation |
| N1 | Empty field or background | Negative detection |
| N2 | Marker/equipment with no person | Prevent hallucinated player |
| N3 | Person-like silhouette / background object | False positive control |

For each candidate record:
`model slug`, date, provider, fixture ID, expected status, returned status,
bbox if any, format validity, timeout/HTTP errors, latency and approximate
cost. Evaluate class errors **and** inability to return strict JSON; do not
choose a model from a single positive example. A provisional gate is:
all six requests complete; no malformed results; zero false positives
on N1/N2; at least P1 succeeds. The final accuracy threshold and P3's
label are for @slutswarming and the project lead to approve.

**Initial operator-reported results (19 November 2026):** a local Mac user
tested `nvidia/nemotron-3.5-super-vl:free` via the Go CLI after adding
`reasoning.enabled=false` and expanding the output token limit. The
following statuses and normalized boxes were reported directly in the
project conversation; the photos themselves were not committed or
independently inspected, and bbox placement has not been audited.

| Image | Result status | Returned bbox (x, y, w, h) | Observation |
| --- | --- | --- | --- |
| P1 | `present` | 0.29, 0.43, 0.51, 0.22 | Positive sample |
| P2 | `present` | 0.03, 0.46, 0.25, 0.50 | Positive sample |
| P3 | `present` | 0.10, 0.15, 0.75, 0.85 | Positive sample |
| N1 | `absent` | null | Empty woodland/background |
| N2 | `absent` | null | Equipment without a person |
| N3 | `present` | 0.18, 0.03, 0.52, 0.97 | Mannequin; project coordinator accepts this false positive for initial PoC |

All six reported requests returned strictly parsable result JSON. This is
**not a measured accuracy rate** or proof of the quality of the returned boxes.
The results were obtained with the former airsoft-oriented prompt, **before**
the updated casual-clothing detection wording; re-run the model on
authorized photos of people in everyday clothing. A mannequin result
must not be confused with proof of a living person's identity.

## Errors and offline behavior

- Provider 401/403, rate limit 429, 5xx, timeout, network unavailable,
  invalid JSON and absent image are distinct operational failure classes.
  The CLI emits sanitized errors and exits nonzero, never `status=absent`
  for a failed request.
- Actual OpenRouter recognition **requires internet**. Under FR-2 the
  configured Analyzer suppresses Observations about other players while
  vision is unavailable, so offline it sends nothing.
- Account budget/price cap must be configured outside code; the PoC
  limits each invocation to one request and the requested output tokens,
  but cannot guarantee a fixed price across models/providers.
- Do not log API keys, raw model replies, private images, GPS, user IDs
  or provider payloads. Only consented test images may be uploaded.

## Runtime verification (#141)

On Linux, build the compiler, VM and helper from the repository root:

```sh
(cd compiler && bash gradlew --no-daemon installDist)
cmake -S . -B build
cmake --build build --parallel
(cd tools/openrouter-vision && go build -o ../../build/openrouter-vision .)
ctest --test-dir build -R '^(vision_tc_e2e|camera_.*_contract)$' --output-on-failure
```

The CTest vision path uses a deterministic helper without credentials or network.
For joint validation with the Analyzer owner and project coordinator, use the
real helper with `OPENROUTER_API_KEY` already in the environment. The operator
must approve each image for external processing before enabling upload. Use an
authorized positive photo with faces and other personal data removed locally.
The free endpoint excludes confidential and personal data.
[NVIDIA endpoint terms on OpenRouter](https://openrouter.ai/nvidia/nemotron-3.5-super-vl:free).

```sh
compiler/build/install/tacc/bin/tacc tests/vision/recognition.tc build/vision.bc
export TACOS_VISION_HELPER="$PWD/build/openrouter-vision"
export TACOS_VISION_ALLOW_UPLOAD=1
TACOS_VISION_IMAGE="${APPROVED_POSITIVE_IMAGE:?set a permitted positive image}" build/vm/tacvm build/vision.bc
TACOS_VISION_IMAGE="$PWD/tools/openrouter-vision/testdata/photos/N1.webp" build/vm/tacvm build/vision.bc
```

Check for `present` on the approved positive and `absent` on N1. `.tc` prints the status,
the team color (`team-unknown` when none), the box height (`box-none` without a box), the
normalized result and `analyzer-continues`; `vision-unavailable` indicates a failed call.
Include an approved everyday-clothing case in the joint run. Record
only fixture IDs, normalized results and overall pass/fail. The operator's
earlier results apply to the original sample set, so the new fixtures and
the placement of `bbox` still require a live check.

## Cloud demonstration exception

On 19 November 2026 the project coordinator recorded permission to use
OpenRouter for demonstration vision inference under NFR-1/C-8. The record
relays the coordinator's account of the approval. Internet access is required
for this call. The platform continues to work in the local network, but under
FR-2 the Analyzer sends no Observation about another player without this call.
[Coordinator decision in #104](https://github.com/itmo-mobile-app/tac-os/issues/104#issuecomment-7008487952).

## Analyzer acceptance (#142)

Compile `app/analyzer/tc/observation.tc` and use the configured Linux Analyzer
launch from its [README](../../app/analyzer/tc/README.md). The host must supply a
valid observer ID and device pose. Set the same permitted image, helper and
consent environment variables used above. Expect `analyzer-sent 1` for
`present` with a box within 100 m while Map listens (`analyzer-sent -1` without
Map, `analyzer-rejected distance` beyond 100 m), `analyzer-rejected no-box`
without a box, or `analyzer-suppressed absent|uncertain` (#187, FR-2).
Use an approved positive and negative image; record fixture ID and status.
Without consent or on provider failure the result is
`analyzer-suppressed unavailable: <code>` (for example `upload-not-authorized` or `http-429`)
and nothing is sent. No live frame
alignment or model accuracy is established by `analyzer_tc_live_e2e`.
The desktop session runs the same Analyzer on the phone camera with
`--observer-id`; see the [Map acceptance guide](../testing/desktop-map-acceptance.md#6-check-tactical-marks).
