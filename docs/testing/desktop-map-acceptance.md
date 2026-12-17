# Desktop Map acceptance guide

Use this guide to reproduce the desktop part of [#187](https://github.com/itmo-mobile-app/tac-os/issues/187).
It covers the Map window opened by `./start-map`. The [test report](reports/187-platform-checks.md)
records what has actually been observed. Keep a separate result for each
machine and identify which runs used a phone.

## What this build demonstrates

| Question | Current behavior in the desktop window |
| --- | --- |
| Does the camera identify people or their teams? | With `--observer-id`, the Analyzer sends a mark only after the AI confirms a person with a box in the frame (FR-2). The team comes from the red or blue bracelet: own team green, opponent red, unknown color gray with `?`. People are not identified. |
| Does a frame supply anyone's position? | With `--observer-id`, a confirmed person becomes one Observation from the phone position, the rear-camera heading and the angle and distance derived from the person's box. |
| Does Map show where the camera points? | No. Map draws no compass. The phone page shows the rear-camera heading, and the Analyzer uses it only for its calculation. Laying the phone flat hides the heading. GPS and video can continue. |
| Does a green network indicator mean that player markers are synchronized? | It confirms a successful round trip to the Broker. With `--observer-id`, Map also publishes its Observations and shows Targets from `targets.updated`. |

Without `--observer-id` the window shows the local preview and diagnostics
only. Do not treat successful hardware checks of sections 1–5 as acceptance
of the tactical marks; record section 6 separately.
The [desktop contract](../../spec/map-rendering.md#tactical-marks-in-the-desktop-map)
describes the marks and the distinction from the separately configured Map client.

## 1. Record the environment and build

Run from the checkout root in an Ubuntu graphical session. Use a normal
account. Keep machine names, phone identifiers, location data and images out
of shared logs.

```sh
git rev-parse HEAD
git status --short
uname -m
grep '^PRETTY_NAME=' /etc/os-release
./tools/setup-ubuntu all --dry-run
```

For one machine, run `./tools/setup-ubuntu all`. For separate machines,
use `./tools/setup-ubuntu server` on the central computer and
`./tools/setup-ubuntu client` on each desktop. With dependencies already
installed, append `--build-only`. The [Ubuntu instructions](ubuntu-setup.md)
explain package installation, build paths and tool versions. The camera
bridge has [additional requirements](linux-guest-webcam.md#galaxy-s23-with-usb-debugging-and-scrcpy).

## 2. Establish an offline baseline

Start with an isolated profile so the test cannot change the operator's
saved map. Keep this terminal open for the next steps.

```sh
profile=$(mktemp -d)
./start-map --client-dir "$profile" --test-position 59.9500 30.3110
```

1. Pick a team. Check the badge, the point near the middle of the bundled
   image and the test label. The network indicator starts disabled.
2. Zoom with the wheel, drag the enlarged background, then fit the map.
   The point should return to the same location on the image.
3. Maximize and restore the window. Press F11 twice. Check the toolbar,
   status row and background after each resize.
4. Open settings using the gear. Load an authorized north-up PNG or JPEG
   and enter its actual boundary coordinates. Apply it, then try inverted
   north and south values. Expect an error and a usable previous map.
5. Close the window and run `./start-map --client-dir "$profile"` again.
   The selected team and valid image should persist. The test point should
   disappear because its command-line option was omitted.

## 3. Check live phone data and local video

Close the previous test window. Attach the unlocked phone to the Ubuntu
guest in the UTM USB menu. Enable USB debugging and accept the prompt
on the phone. For the documented S23 bridge, verify that the video node
exists and is idle before opening the camera.

```sh
adb -d get-state
test -c /dev/video42 && v4l2-ctl -d /dev/video42 --info
./start-map --client-dir "$profile" --live-phone-position
```

1. Expect `device` from ADB. If the device is missing, check UTM USB
   assignment. If it is unauthorized, approve the request on the unlocked
   phone. For the prepared guest's private ADB installation, use the
   [phone instructions](session-map.md#show-your-phones-position-in-this-map-window).
2. Compare the USB port at the top of the new browser tab with the port
   shown by this Map session. Old tabs cannot be reused after closing Map.
   Open the current page again from settings if necessary.
3. Tap **Start sharing**, allow location access and leave the tab visible.
   **Keep screen on while sharing** is optional. Leave settings before
   starting video. Opening settings during a preview stops the camera.
4. Check the reported accuracy. A position outside the image should produce
   an outside-map status without a dot pinned to the edge. For an in-bounds
   check, use a map that actually covers the phone's location. Use fit to
   distinguish a point outside the zoomed view from one outside the image.
5. Hold the phone upright (not flat) with the rear camera facing the scene. If the
   browser supplies absolute orientation, check that the phone page shows a
   heading that follows the camera when you turn. Lay the phone flat and
   verify that the heading disappears while the position remains available.
6. Click the camera button. Confirm that the picture changes in the same
   window and that no separate scrcpy window opens. Keep the page visible
   for at least 35 seconds. A position without a fresh reading must expire.
7. Test a real cable disconnect separately from a software interruption.
   Keep Map open, reconnect the same handset and reassign it in UTM.
   Record whether video returns automatically and whether the browser
   requires another tap on **Start sharing**. Record any manual retry.
8. Tap **Stop sharing**. Verify that the point clears. Stop video and close
   the client. Check that the phone no longer shows camera use by this session.

## 4. Check two clients and one central node

For a loopback check, use independent terminals and fresh profiles. Keep
the server terminal open and use the same temporary database on restart.

```sh
# Server terminal
server_dir=$(mktemp -d)
./start-server --data "$server_dir/tacdb.json"
```

```sh
# First desktop terminal
./start-map --client-dir "$(mktemp -d)" --team-color blue
```

```sh
# Second desktop terminal
./start-map --client-dir "$(mktemp -d)" --team-color red
```

1. Wait for the server readiness message. In each window open the gear,
   select network settings and connect to `127.0.0.1` on port `8080`.
2. Check both indicators. Apply a different local image to one client.
   The other client must retain its own image and team.
3. Close the first client. Stop the server with Ctrl+C. The second client
   should stay responsive and report reconnection attempts.
4. Repeat the server command with the same `server_dir`. Expect the
   remaining window to reconnect without being reopened. Disconnect in
   settings and confirm that automatic retries stop.
5. For a physical LAN test, follow the [server instructions](server-launch.md#start-and-stop).
   Use the server's reachable IPv4 address on a trusted network. Record
   this independently of the loopback result. The Broker uses plain TCP.

## 5. Repeat the automated checks

On the combined build machine, install the graphical test prerequisites
before configuring CMake. Node.js enables the browser logic test. The
graphical tests use private X11 displays and generated video.

```sh
sudo apt install xvfb xauth x11-utils jwm libxtst6 nodejs gstreamer1.0-x
./tools/setup-ubuntu all --build-only
cmake --build build/platform-check --parallel 3
checks='^(runtime_(unit|window_input|data_helpers)|camera_preview_(contract|x11)|map_(local_background_two_clients|session_.+|broker_link|viewport|.+_window_x11|local_clients_x11|clients_server_x11)|ubuntu_setup|server_launcher|data_tc_e2e)$'
ctest --test-dir build/platform-check -N -R "$checks"
ctest --test-dir build/platform-check --output-on-failure --no-tests=error -R "$checks"
```

The reference configuration listed 24 checks; #187 tactical marks add
`map_session_desktop_analyzer`, so expect 25. Investigate missing X11,
phone-page or preview tests before comparing counts. A passing subset
does not establish that the omitted cases ran.

## 6. Check tactical marks

Follow the README section on the
[installation order for tactical marks](../../README.md#тактические-отметки-порядок-установки-и-запуска).
This check needs the client build from section 1, `openrouter-vision` on
`PATH`, the phone connected by USB as in section 3, and a person who agrees
to be photographed wearing a red or blue bracelet. The Analyzer works only
with the USB phone camera (`/dev/video42`), because the phone heading
describes only that camera. While the camera is live, a team button is
pressed and the phone supplies a fix and heading, the latest full frame is
uploaded to OpenRouter, or the provider in `TACOS_VISION_API_URL`, at most
once every four seconds. Use only scenes that are permitted for the provider and keep the API
key out of logs.

```sh
go -C tools/openrouter-vision build -o "$HOME/.local/bin/openrouter-vision" .
export PATH="$HOME/.local/bin:$PATH"
export TACOS_VISION_ALLOW_UPLOAD=1
read -rs OPENROUTER_API_KEY && export OPENROUTER_API_KEY
./start-map --client-dir "$profile" --team-color blue --live-phone-position --observer-id phone-A
```

To use another OpenAI-compatible provider, also export its base URL, key and
model, for example `TACOS_VISION_API_URL=https://api.aitunnel.ru/v1`,
`TACOS_VISION_API_KEY` (read the same way) and
`TACOS_VISION_MODEL=gemini-2.5-flash-lite`
([helper README](../../tools/openrouter-vision/README.md#another-openai-compatible-provider-197)).

1. Start sharing on the phone and hold it in landscape with the rear camera
   facing the scene, so that people look upright in the Map camera tile
   (the Analyzer assumes such a 16:9 frame). Start the camera in Map. The terminal shows one
   Analyzer state at a time, each line prefixed with the local time, for example
   `analyzer-suppressed absent` while nobody is in view. Once a minute it adds an
   `analyzer-stats` line with the counts of that minute's frames. A failed AI call shows its
   reason, for example `analyzer-suppressed unavailable: http-429` for a provider rate limit.
   Frames go to the AI only while the **Красный** or **Синий** button next to the camera
   control is pressed (#199); the terminal shows `Map: tagging red targets`, and every
   Observation then carries that team. Without a fix or heading it shows
   `analyzer-location-unavailable` or `analyzer-heading-unavailable` and
   uploads nothing.
2. Press **Красный** and point the camera at a person, keeping the whole
   person in the frame. Expect `analyzer-sent 1` and a mark with a blue ring
   at the computed position, filled red (opponent of team blue). Press
   **Синий**: new marks are green (teammate). Press **Синий** again: the button
   releases, the terminal shows `Map: tagging stopped` and no more frames are
   uploaded.
3. With a team pressed, point the camera at a scene without a person, for example the bracelet
   alone. Expect `analyzer-suppressed absent` or `uncertain` and no new mark.
4. Unset `TACOS_VISION_ALLOW_UPLOAD` and restart. Expect
   `analyzer-suppressed unavailable: upload-not-authorized` and no upload.
5. Start the server from section 4, or `./start-server --host IP` on a
   separate computer, and a second client with another `--observer-id`, for
   example `phone-B`, and `--team-color red`. Marks are shown only in clients
   started with this option. Connect both windows to the Broker (gear, then
   network settings). A mark from the first client should appear in both
   windows with a white ring after Target Service publishes
   `targets.updated` and replace older blue-ringed marks of the same team.
   The fill follows each window's own team.

## Acceptance record

For each run, record the revision, operating system, architecture, build
role, number of physical computers, input source and observation. Mark
each item **passed**, **failed** or **not run**. Separate real USB
unplugging from stopping a process and stationary GPS refresh from a
physical walk. Record only whether the position was inside the image
and whether it updated. Exclude raw fixes, map files, device serials,
temporary session URLs and camera frames from the PR.
