# Optional automatic Map background (#192)

## Behavior and prerequisites

This opt-in extends the desktop launcher from PR #188, revision
`4c42c421c5c810b5ceef1545cf867ec31a6012c2`. It does not replace the `.tc` Map,
Runtime, WM or local profile format. It is stacked on the Map owner's PR #200,
revision `459dda4b1d2d379f4cf3f2c9c085a50df09b57d7`, to preserve the existing
simultaneous-client background acceptance rather than overwrite it. It needs no new Python dependency beyond
the Pillow already required for local backgrounds.

Without `--auto-background`, background loading remains entirely local. With
the flag, a fresh live phone `fix` outside the saved full-image bounds schedules
one Yandex Static API v1 request off the UI loop. The original ground width and
height are retained approximately using the local EPSG:3395 scale. The downloaded
raster is rectified to the existing Map latitude/longitude formulas. A successful
result is saved through the same `LocalBackground.apply` path as a manual image
selection, resets the viewport and updates the existing window. Other clients'
profiles are not affected.

Waiting/stale/unavailable fixes, test/manual/IP positions and zoom-only changes
do not start a request. Manual background changes supersede in-flight responses;
settings editing defers applying them. A response no longer covering the newest
phone fix is discarded. Network/PNG/geometry/save errors keep the previous
background and suppress attempts for at least 60 seconds, measured monotonically.
The error is printed without URL, API key or response body. The original outside
map indication remains visible until a valid new map covers the phone.

Get an entitled Static API key through the provider's developer console. The
operator must resolve the [open provider terms](../ai-context/02-open-questions.md#optional-yandex-static-api-backgrounds-192)
before a real deployment, including storage, reuse and transformations. No key,
real provider image or actual phone coordinates are included in these tests.
The response notice strip is retained, not removed with the geographic crop;
its placement and assumed 30-pixel height still need a permitted live-response
review. This implementation does not claim legal approval or live validation.

## Manual Linux VM check (not executed here)

Build the existing desktop stack following [session-map.md](session-map.md).
Run with an authorized key in the **Linux guest**, not in a checked-in file:

```sh
export YANDEX_STATIC_API_KEY='your-Static-API-key'
./start-map --live-phone-position --auto-background
```

The flag can also be used without `--live-phone-position`: connect the phone
later using the normal Map controls. It requires the desktop session; the
headless `--no-settings` launcher mode rejects it explicitly.

1. Select an initial background whose bounds do not include the current phone
   position, or move the phone outside the existing bounds. Start sharing its
   live position and grant the existing phone page permission.
2. Expect the new map around the phone in the same window. Zoom should reset,
   own-position and tactical marks should be projected using the new bounds.
   Check visible labels/landmarks against the actual location, image orientation,
   metre coverage and attribution. An older moving fix must not overwrite a
   later manual selection.
3. Close and reopen the same profile without the flag. The saved PNG and bounds
   should restore without any Static API request.
4. Disable guest internet or provide an invalid key. The previous map must stay
   visible and usable. Check one sanitized diagnostic and no retry before a full
   minute after the failure. Closing Map must not wait for the worker.
5. Start with no flag and move outside the bounds. Expect the existing outside
   map behavior and no background API traffic.

A live guest/phone/key was unavailable in this run; the user requested offline
verification. This checklist is pending and is not reported as a successful
hardware/provider demonstration. The auto flag is not persisted across launches.

## Offline automated checks

```sh
python3 -B tests/map-wm/test_auto_background.py
```

These tests inject a fake provider and clock: known EPSG:3395 coordinates and
round trips, footprint preservation across latitudes, zoom/crop bounds, request
center offset for the notice strip, retained notices, corrupt images, request
shape/key isolation, eligibility, one worker, UI responsiveness, full-minute
retry delay, failed save, manual selection, stale/newer fixes, close and profile
restoration. No test contacts a map provider.

Build and run the real application E2E on Linux:

```sh
(cd compiler && ./gradlew --no-daemon installDist)
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DTACOS_SANITIZE=ON
cmake --build build --parallel 4 --target tacvm tacos_map_tc
ctest --test-dir build --output-on-failure --verbose --no-tests=error \
  -R '^(map_auto_background|map_session_background_two_clients|map_session_image_inputs|map_broker_link|map_viewport)$'
```

`map_auto_background` is required in Linux CTest. The added subcase of
`map_session_background_two_clients` runs the actual desktop launcher, compiled
`.tc` Map, VM, Runtime and production WM/headless renderer. Only the live phone
input and Static API transport response are synthetic. It checks new presented
pixels, retained provider-notice pixels, own-position at the new center and
saved bounds after a fix outside the old map. Normal native-close injection and
socket/process cleanup still run. The old local-background, settings, Broker and
viewport checks remain enabled. The existing Build workflow runs these CTests;
no remote CI outcome is claimed for unpublished changes.

## Verification record (17 December 2026)

The Linux check used Debian 12 arm64, GCC 12.2 with ASan/UBSan, Java 17,
Go 1.22.12 with the race detector, Python 3.11.2 and Debian Pillow 9.4. The
upstream setup continues to pin Pillow 12.1.1. Container internet networking was
disconnected before building/running tests. Only synthetic provider/phone inputs
were used, with a test that rejects an unexpected external HTTP request.

All 16 automatic-background unit tests passed. The five-case CTest group above
passed; settings-panel, camera ownership/retry, desktop Analyzer host controls,
IP-position and phone-position regression checks also passed. After preserving
PR #200 as the base, the combined session-background group was rechecked with
both its simultaneous-client case and the new automatic-background case.
Compiler/VM/Map builds, Go formatting/vet, Markdownlint, shell syntax and Python
syntax checks passed. The updated process SVG was rendered and inspected.
This is not a full-platform CI result or a live Static API/phone demonstration.
