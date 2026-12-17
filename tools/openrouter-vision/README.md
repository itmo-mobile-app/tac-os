# OpenRouter vision PoC (#129)

A **standalone Go CLI** for detecting visible people in a consented test
image through OpenRouter. It also serves as the still-image helper for the
proposed #141 Runtime interface.

## Before running

1. Obtain an OpenRouter API key and configure the account's spending limit.
2. Choose a vision model whose supported input modalities include `image`.
   OpenRouter's catalog supports filtering by image input:
   `GET https://openrouter.ai/api/v1/models?input_modalities=image`.
3. Use only a test image you own or have explicit permission to send to
   the external model provider. The image leaves the offline local network.
4. The project coordinator recorded a C-8/NFR-1 exception for demonstration
   vision inference. See the [decision and Runtime instructions](../../docs/vision/openrouter-integration.md).

The model is configurable and deliberately **not hard-coded**. A model can
produce fluent text yet fail localization or strict JSON output; select it
using the same test cases as the alternatives.

## Running one consented image

Use Go 1.22+ and no additional Go modules. From this directory:

```sh
export OPENROUTER_API_KEY='...'
export OPENROUTER_MODEL='nvidia/nemotron-3.5-super-vl:free'
go run . -image /path/to/approved-test-image.jpg -send-image -timeout 60s
```

The `-send-image` switch means the caller confirms permission for upload.
Without it the command fails **before any network request**.

The #141 Runtime uses the free NVIDIA model shown above. The standalone CLI
requires the caller to select a model.
It gets 1,024 max output tokens, `reasoning.enabled=false` and
`response_format=json_object` automatically. These settings addressed the
empty `message.content` observed during real Mac testing; no manual editing
of `main.go` is needed. Other model slugs keep the original 220-token request
without NVIDIA-specific settings.

Optional `-timeout 20s` (15s by default, maximum 60s) and
`-model other-provider/vision-model` override.

### Another OpenAI-compatible provider (#197)

`TACOS_VISION_API_URL` replaces OpenRouter with any OpenAI-compatible API, given
as an `https` base URL; the helper appends `/chat/completions`. Its key goes in
`TACOS_VISION_API_KEY`, which takes precedence over `OPENROUTER_API_KEY`. For
example, for AITUNNEL (payment from Russia):

```sh
export TACOS_VISION_API_URL='https://api.aitunnel.ru/v1'
read -rs TACOS_VISION_API_KEY && export TACOS_VISION_API_KEY
export OPENROUTER_MODEL='gemini-2.5-flash-lite'
go run . -image /path/to/approved-test-image.jpg -send-image
```

Model names follow the provider's catalog. The Runtime takes its model from
`TACOS_VISION_MODEL` instead of `OPENROUTER_MODEL`. The API key must be provided
through the environment, never in a command argument or checked-in file.
Do **not** put real keys in this README, screenshots, test logs or issues.

Possible sanitized output:

```json
{"status":"present","bbox":{"x":0.1,"y":0.2,"w":0.3,"h":0.4},"teamColor":"red"}
```

This is a **format example, not a real model result**. The application
accepts only `present`, `absent` or `uncertain`. Bounding box values
are normalized to the image and can be `null` even for `present`.
`teamColor` (#187) is `red` or `blue` when the person wears a team bracelet
or armband of that color, and `null` when no band is visible, its color or
owner is unclear, or the status is not `present`. The prompt tells the
model to ignore clothing and objects of those colors. A reply without the
key or with another value is rejected.

On error it exits nonzero and prints a sanitized error. It does not echo
the image, raw model reply, authentication token, or detailed provider error.
One invocation performs **at most one** external API request; there are
no automatic retries. It sends up to 2 MiB JPEG/PNG/WebP and requests a
maximum of 1,024 output tokens for the free NVIDIA model, or 220 for other
models. These are token limits, **not** cost guarantees. Whether a model is
free, available or rate-limited depends on its live provider/account settings.
The CLI does not print raw model content, keys or submitted image bytes.
An empty model completion is reported as an error, never as `absent`.

## Offline unit tests (no OpenRouter credentials)

```sh
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -race -count=1 ./...
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go vet ./...
test -z "$(gofmt -l .)"
```

Tests use `httptest` and a generated two-pixel PNG. They check request
shape, exact image bytes, general-vs-NVIDIA model settings, the prompt for
ordinary people in casual clothes and team bands, success/negative result
decoding, team color validation, empty
completions, malformed responses, 401/402/429, timeouts and upload consent. **Passing
these tests does not prove any real model can detect a player.** A verified
image test needs the approved external image set and an API key.

## Evaluation and handoff to the Analyzer

See [integration and verification](../../docs/vision/openrouter-integration.md)
for the result schema, test matrix, the boundary with the Analyzer and failure handling.

OpenRouter references: [Chat Completions API](https://openrouter.ai/docs/api/api-reference/chat/send-chat-completion-request)
and [multimodal image tutorial](https://openrouter.ai/blog/tutorials/send-image-to-llm/)

## Safety and current limits

- The code never sends player identity, distance or GPS to a model. It
  requests **only** visible-person presence, an optional image region and the
  color of a visible team band.
- No camera capture is implemented. The helper sends the **still image** it
  is given; in the desktop session the Map launcher selects the latest frame
  of the USB phone camera ([tactical marks](../../spec/map-rendering.md#tactical-marks-in-the-desktop-map)).
- The `.tc` ABI belongs to Runtime. This helper processes one still image per invocation.

## Committed real-image test fixtures

Seven licensed real photographs are now versioned under testdata/photos/:
three airsoft positives, one ordinary-clothes positive, and three negatives.
Their exact Git blob hashes, original sources and attribution are in
testdata/README.md and testdata/expected.json.

No fetch command or Wikimedia download is required. From this directory:

```sh
python3 testdata/vision_samples.py check
python3 testdata/vision_samples.py run --ids P1,C1,N1 --send-images
```

The first command validates local files without any network. The second
performs one external OpenRouter request per selected photo and requires
the API key and model set in the environment. Only run it when the
provider permits processing those particular photographs.

## Suggested verification images

Run approved photos of: one clearly visible casual-clothes player, a group
in everyday sportswear, a distant/partly obscured person, empty woodland,
a field with only equipment, and a humanlike mannequin. In this PoC the
mannequin false-positive is acceptable as a limitation, not proof that the
model distinguishes real people from props. Check returned bbox visually;
a valid normalized rectangle does not guarantee correct localization.

Initial operator-reported real OpenRouter testing (19 November 2026) returned
valid JSON on P1–P3 (present), N1/N2 (absent), and N3 mannequin (present),
after disabling NVIDIA reasoning locally. These were **before** the updated
casual-clothing prompt and need retesting; the images and bbox placement
have not been independently audited. See the evaluation record in
`docs/vision/openrouter-integration.md`.
