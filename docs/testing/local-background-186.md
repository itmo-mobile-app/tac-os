# Local background acceptance (#186)

## Agreed scope

On 17 December 2026 the Map owner confirmed that the independent local
backgrounds implemented in PR [#188](https://github.com/itmo-mobile-app/tac-os/pull/188)
are the agreed direction. This record follows that clarification. It does not
claim that the original server-upload acceptance text in #186/#150 has already
been edited on GitHub.

Each client selects and saves its own background. The image and geographic
bounds are not uploaded to the central node. Clients can display identical
backgrounds by selecting the same permitted image and bounds, but the platform
does not enforce a common image for a network session. Different local selections
are supported. There is no mandatory mapping API or online image download.

The implementation belongs to PR #188, revision
`4c42c421c5c810b5ceef1545cf867ec31a6012c2`. This follow-up adds the simultaneous
same-image acceptance case and this runbook; it does not duplicate that PR's
launcher, image preparation, settings, Runtime or WM changes.

## Format and default selection

Use the [local background contract](../../spec/map-rendering.md#local-map-background-186):

- Direct image input accepts a single-frame PNG or JPEG up to 24 MiB,
  16 million pixels and 8192 pixels on either side. JPEG orientation is applied;
  the saved local copy is a PNG. The whole image fills the 960x640 logical map
  area, with stretching for aspect ratios other than 3:2.
- Direct image input requires all four WGS84 bounds in south, north, west, east
  order. A screenshot's bounds must be independently supplied; they are not
  inferred from the file or a map provider.
- `--map FILE.json` uses the existing version-1 descriptor and matching,
  completely decodable 960x640 PNG. Unsupported versions, dimensions, missing
  fields, invalid ranges, extra fields and broken files are rejected explicitly.
- An existing profile restores its saved image and bounds. An empty profile
  uses the bundled test image. `--default-background` explicitly restores that
  bundled selection. A failed replacement retains the last valid selection.
- Only use images the operator is permitted to use. The automated test creates
  its own patterned PNG; it does not download or redistribute map-provider images.

## Launch two clients with the same background

Use a Linux checkout containing #188 and the build/setup steps in
[session-map.md](session-map.md). In two terminals, from the repository root:

```sh
./start-map --client-dir /tmp/map-client-a --team-color red \
  --image app/map/assets/test-map.png \
  --bounds 59.9490 59.9510 30.3080 30.3140
```

```sh
./start-map --client-dir /tmp/map-client-b --team-color blue \
  --image app/map/assets/test-map.png \
  --bounds 59.9490 59.9510 30.3080 30.3140
```

Both windows should display the same background. Each profile saves its own
copy and may be closed/reopened independently. Toolbar/team state is local and
may differ; this does not change background pixels or geographic bounds.
Start either command without `--image`/`--bounds` to restore its saved selection.
Use a new empty profile to check the bundled default. Broker need not be running
for any of these background operations.

For a user-provided screenshot, replace the image path **and all four bounds**.
Do not reuse the example coordinates unless they actually describe the image.
The [desktop instructions](session-map.md) cover in-window background replacement.

## Automated acceptance

After building the compiler and VM with the repository's normal dependencies:

```sh
(cd compiler && ./gradlew --no-daemon installDist)
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DTACOS_SANITIZE=ON
cmake --build build --parallel 4 --target tacvm tacos_map_tc
ctest --test-dir build --output-on-failure --verbose --no-tests=error \
  -R '^(map_session_image_inputs|map_session_background_two_clients)$'
```

Python must provide Pillow as documented in #188. The CTest group is already
part of Linux Build CI; the new subcase runs inside its existing required test.

`map_session_image_inputs` checks PNG/JPEG preparation, orientation, size limits,
malformed/animated/unsupported images, metadata validation, failed replacement,
independent saved profiles, source-file removal and the bundled default. Local
selection tests reject any unexpected network access.

The new `same image in two simultaneous local clients` subcase of
`TestSessionBackgroundTwoClients` starts two actual launcher/VM processes and
keeps both windows open simultaneously. One uses a version-1 descriptor and the
other direct image/bounds arguments, with separate profile and WM socket paths.
Both use the real `.tc` Map compiled by `tacc`, Runtime and production WM server
and headless renderer. The test compares the complete presented background
buffers to the known test image and to each other, checks both are visible, and
uses normal window-close cleanup. A wrong image, preview-only path or a missing
second client cannot satisfy those assertions.

The rest of the existing group retains projection, bounds, saved-background,
window-event and configured Map regression coverage. Synthetic phone/network
fixtures in its other subcases are not evidence of live hardware or server
upload. The agreed local scope has no server-upload test or shared-session
consensus claim.

## Verification record: 17 December 2026

On Debian 12 Linux/arm64, the existing Compiler distribution was built with
JDK 17 and used by Linux Java. The real VM/Runtime were compiled with GCC 12.2,
CMake 3.25.1 and ASan/UBSan. Go 1.22.12 ran the headless acceptance group with
`-race`. Python 3.11.2 used Debian's Pillow 9.4 for this check; the upstream
runbook continues to specify Pillow 12.1.1 for the supported desktop setup.
External container networking was disconnected before building/running the
Linux scenarios. No mapping API or Broker server was needed for background
selection and rendering.

Both required CTest checks passed: all 13 image/settings tests and the whole
session-background E2E group, including the added simultaneous-client case.
Compiler `installDist`, Go formatting, Markdownlint and `git diff --check`
also passed. This is a targeted background verification, not a claim that the
entire platform CI or live-camera acceptance was rerun.

A preliminary macOS run exposed the existing tests' assumptions about canonical
`/var` versus `/private/var` temporary paths. Those tests are registered on Linux;
no product behavior was changed to conceal that host-only difference. The Linux
run above is the acceptance result for the project's target platform.

The existing `local_clients_x11.py` graphical check also passed against the real
SDL2 WM on Xvfb/Openbox. It opens two independent profiles with different
images/bounds, checks rendered screen pixels, closes them independently, removes
the source files and reopens both saved profiles, including a no-image-argument
launch. This complements the identical-background headless check above; it is
not a claim that two different backgrounds are a single shared server asset.
