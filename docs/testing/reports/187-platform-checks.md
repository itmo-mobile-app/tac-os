# Special sprint platform checks

## Current delivery status

The parent sprint (#126) remains open. The table records the implementation
and the remaining acceptance work for each of its eight issues. See the
[desktop acceptance guide](../desktop-map-acceptance.md) for reproduction steps.

| Issue | Delivered | Outstanding |
| --- | --- | --- |
| #150 | This status record, the local background contract and operator instructions for Map and the camera. | Owner review of the new contracts and final sign-off. |
| #142 | No accepted sprint result. | Automatic player/team recognition from live frames and a physical accuracy trial. |
| #182 | Galaxy S23 rear-camera playback, physical unplug and recovery were verified under UTM. Unplug returned `-1` after the five-second frame timeout. Reassigning the phone to Ubuntu and relaunching restored 1280×720 video. All ten sampled window images differed, and closing the preview returned `0`. The VM accepts fixed position and heading for tests. Map can request a public-IP location estimate at launch. | Measured laptop position and heading still require a physical source, Linux provider support and verification on the laptop. |
| #183 | In-window first-run team selection, profile persistence, a one-launch override and a private own-position symbol under FR-12. | Reconcile the issue's original publication criterion with the operator's local-only GPS requirement. |
| #184 | The existing transport still handles its previous messages. Clients keep images and geographic bounds locally. | Team-aware Observation/Target storage and distribution for real players. |
| #185 | A Galaxy S23 supplied a live position and compass heading while its camera was running in Map. The client also supports an accuracy area, wheel zoom, drag, fit, manual, labelled test and public-IP inputs. | Hardware movement acceptance on the S23, measured laptop position, live player positions and unknown-team observations on the shared field map. |
| #186 | Each client selects its own PNG, JPEG or bundled map and geographic bounds. The choice persists across restarts without the original source files. | Align issue acceptance with the revised local-only requirement. |
| #187 | Full guest regression suite, isolated Ubuntu build and desktop connection checks. | The team's independent clean-guest run and final sprint demonstration. |

## Desktop navigation, USB recovery and installation

The latest complete guest run passed 73 of 73 CTest cases. A private Xvfb
display covered first launch, team changes and restoration, wheel zoom,
dragging, fit and control placement when a point would otherwise be hidden.
The headless rendering test checked the accuracy overlay and compass against
expected pixels. Two independent desktop clients connected to one real
Broker simultaneously. One closed and the other recovered in its original
window after the central node restarted. This used one VM.
The standard `./start-map` launcher also opened with the system PATH and
no build-time library environment. A temporary profile passed team
selection, map display and opening settings in the same window.
The pre-PR run passed all 24 focused checks listed in the acceptance guide.

The guest identified a Galaxy S23 (SM-S911B) through ADB. A private native
Map window displayed its real rear camera beside a labelled test position.
The check counted ten distinct preview samples, terminated only the test's
scrcpy process and observed ten further different samples within 4.71 s
without manually requesting a retry. The window ID stayed the same.
Closing capture released the camera. This exercise interrupted the stream
in software and kept the cable connected. No camera images were retained.

With the Galaxy S23 unlocked and the current sharing tab in the foreground,
Map received a real phone position and compass heading while ten distinct
camera samples appeared in one window. The location fell outside the
operator's saved image bounds. The check used a copy of the local profile
and confirmed the absence of the own-position symbol in that view.

A second run verified the outside-map label against the rendered pixels,
then switched the temporary view to a plain background covering the
phone's first fix. The same window displayed the actual location symbol
and compass. A later phone timestamp confirmed a fresh reading. The fix
was still active after 32 seconds, with 15 distinct preview samples in
the check. The operator's map and bounds were unchanged. Neither test
saved coordinates or frames in the report. The compass reading was for
the top edge of a flat phone. The test did not measure the direction of
the camera or verify movement along a known route.

The browser and receiver tests cover expiry, stationary refresh, heading
updates, optional screen wake lock and stopping when the page is hidden.

Independent review reproduced a timeout before the first position. A quiet
browser watch could leave the page waiting indefinitely. The page now
requests a reading 24 seconds after sharing starts if none has arrived.
The regression test failed before this change and passed afterwards. All
13 browser tests and nine focused CTest cases passed after the fix. The
cause of an earlier missed reading on the physical phone remains
unconfirmed. Android reported a locked screen after that earlier session.

The [Ubuntu setup](../ubuntu-setup.md) tests passed for all three roles.
Each build was exercised with preloaded dependencies. APT accepted the
package sets in simulation. Installing them on a new computer and operating
over a physical LAN were outside this run.

## Earlier desktop network and startup checks

The existing Ubuntu guest passed all 69 CTest cases. A second build used
a clean Ubuntu 26.04 ARM64 user space unpacked from distribution packages
with a fresh home directory, preloaded build tools and dependencies, a
private Xvfb display and loopback networking. All 80 compiler tests and
seven focused CTest cases passed in that environment. The seven covered
the settings panel, network preferences, in-window settings, camera,
Broker connection, independent local profiles and server launcher.

The graphical network test entered a new endpoint, verified every byte
sent to a controlled TCP peer and closed the connection. The only traffic
was a subscription to a fresh diagnostic topic and numbered probes.
The same Map window showed a moving test video and a synthetic local
position before and after the retry. Manual disconnect cancelled retries.
The unit tests also covered a corrupt profile, a non-regular settings file,
late replies, backoff and disconnect when settings cannot be saved.

A separate check ran both [start-server](../server-launch.md) and
[start-map](../session-map.md) with temporary profiles. Stopping the
server changed the badge from green to orange. Restarting it restored
green in the same window in about one second. A new client process
reconnected using the saved preference. These runs used one VM and
did not exercise a second physical computer or a live S23. The connection
indicator verifies the Broker only. It does not show server markers.

## Earlier desktop and phone checks

The Map launcher fetched a live estimate from GeoJS's IPv4 service in the
guest. The SDL window showed a provider-reported radius of 20 km and
identified that the estimate center was outside the bundled map. Closing
the window exited the VM successfully. Physical accuracy requires an
independent position measurement.

For phone location, the guest recognized the S23 over USB and opened an ADB
reverse connection. The two-minute request expired before the guest received
a reading. The Map window and its accuracy label were checked with test
coordinates. The subsequent live phone run is recorded above.

For continuous sharing, a separate check sent successive synthetic phone
updates to one running Map VM. Full-frame comparisons covered 12 states,
including movement, the southeast edge, outside bounds, stale data, loss of
permission, stopping and resuming. The previous dot cleared on each redraw.
The live window also opened on the Ubuntu guest with the S23 attached over USB.
An HTTP client on the S23 followed the short local address to the sharing page
through the ADB reverse connection. A separate end-to-end test supplied two
generated positions through the launcher's real HTTP handler and socket. Both
appeared in the same native SDL window, stopping sharing cleared the marker, and
closing the window released the VM and the test USB mapping. A hardware walk
with location permission enabled has yet to be confirmed.

The desktop Map also displayed a moving test-pattern camera beside the
operator's test point in one SDL window. The X11 check interrupted the video
source, clicked retry, and verified that capture stopped on opening settings
and closing the window. An isolated Wayland check at 2940×1846 and 2× scale
captured three distinct video frames with the map and point visible in
fullscreen. Switching the camera off restored the underlying map. The S23
run above covers in-map video and a software interruption. Removing and
restoring the physical USB cable during in-map playback remains unverified.

The local background check opened two graphical clients in a private X11
display. Each rendered a different image and projected the same test point
using its own bounds. Closing one left the other window usable. Both profiles
restored their respective images and bounds after the original files were
removed. A launch without arguments restored the default profile. The settings
check changed the background inside the existing window. The 20 Map CTests
available in that build and `tactical_system_e2e` passed on the Linux guest. The graphical tests
used Xvfb, and the camera test used generated video.
[Desktop Map runbook](../session-map.md) · [Phone runbook](../linux-guest-webcam.md)

On 8 December 2026, all 80 Kotlin compiler tests passed. The Go tests for Map and the WM server/protocol passed with
the race detector. The two camera-preview checks also passed in a separate
AddressSanitizer and UndefinedBehaviorSanitizer build. The X11 test read
changing pixels directly from the application's window and closed it during
playback. A separate graphical run sampled six different frames in that window
and clicked the desktop close button. The application reported status `0` and
the WM remained available. These camera checks used generated video.

The subsequent own-position check compared four rendered windows against
expected pixels. It covered a test point inside the image, a client with
no point, a manual point at the southeast corner and a test point outside
the map. Initially the guest exposed only QEMU peripherals. A later hardware
run used a Galaxy S23 (SM-S911B, Android 16) attached to the guest through
UTM USB sharing. scrcpy 3.3.4 and v4l2loopback supplied a 1280×720 stream
from the rear camera. TAC-OS displayed the changing image in its 640×480
WM window. Closing the window returned status `0` and a fresh launch again
produced ten distinct samples. Separately, pausing a synthetic V4L2 producer
returned status `-1` after 5.12 seconds. The native USB webcam mode was
outside this run.

## Earlier platform baseline

On 7 December 2026 the platform checks ran on Ubuntu 26.04.1 LTS, aarch64, from
upstream `main` at `a57cc97` plus the changes for #150, #182, #186 and #187.
The shell ran inside a container on a QEMU guest. The toolchain was OpenJDK 17,
Gradle 8.8, GCC 15.2, CMake 4.2.3, Go 1.27.3 and Python 3.14.

| Check | Result |
| --- | --- |
| Kotlin compiler | All 80 Gradle tests passed with zero skips. The installed compiler produced executable bytecode. |
| CTest | All 31 selected tests passed out of 53 registered. This includes DBMS persistence and socket I/O, compiler-to-VM tests, WM failure handling and the local background test below. |
| Go | Broker and DBMS passed their full race-enabled suites. The selected WM and local asset validation tests passed with `-race`. Go vet passed in all four modules listed below. |
| Image validation | The bundled asset passed. The validator rejected a truncated PNG with a valid header, a dimension mismatch, and absent or null bounds. Explicit zero bounds were accepted. |
| Local background | Two separate `tacvm` processes and two production WM servers with headless backends displayed one generated PNG from the local filesystem. Each presented 960×640 RGBA buffer matched the expected pixels. Shifting the drawing by one pixel in a temporary copy of the fixture failed both comparisons. |
| Physical equipment | The process saw zero video, GNSS, USB serial and IIO entries in the hardware inventory. The phone capture and laptop sensor checks require a physical bench. |

The two-client fixture draws only the background and exits. This baseline did
not verify rendering by the full Map application, live inference, the complete
system E2E or physical acceptance.

## Reproduce in a Linux guest

Use a Linux shell with JDK 17, Go 1.22 or later, a C++17 compiler, CMake with
`ctest --test-dir` support and Python 3. The first build needs the Gradle
distribution and compiler dependencies, and the pinned nlohmann/json 3.12.0 source.
This run used a local copy of the CMake dependency. The tests use loopback
and Unix sockets. Run these commands from the repository root.

```sh
(cd compiler && ./gradlew --no-daemon installDist test)
cmake -S . -B build/platform-check
cmake --build build/platform-check --parallel 3 --target \
  tacvm tacos_dbms tacos_dbms_server vm_context_tests vm_value_tests window_runtime_runner runtime_unit_tests
compiler/build/install/tacc/bin/tacc tests/hello/hello.tc build/platform-check/hello.bc
build/platform-check/vm/tacvm build/platform-check/hello.bc
```

The last command prints `hello`. To use an existing nlohmann/json source tree, add
`-DFETCHCONTENT_SOURCE_DIR_NLOHMANN_JSON=/path/to/json-3.12.0` at configure time.

```sh
ctest --test-dir build/platform-check --output-on-failure --no-tests=error \
  -R '^(dbms\..+|hello_vm|hello_e2e|control_flow_e2e|language_example_e2e|vm_instructions|vm_(control-flow|language-example|recursion)_e2e|vm_contexts|vm_value_boundary|runtime_unit|map_runtime_wm(_failures)?_e2e|map_local_background_two_clients)$'

(cd broker && go build -o ../build/platform-check/broker .)
(cd window-manager && go build -o ../build/platform-check/wm-headless ./cmd/wm-server)
for module in broker server/dbms app/map window-manager; do
  (cd "$module" && go vet ./...) || exit 1
done
(cd broker && go test -race -count=1 ./...)
(cd server/dbms && go test -race -count=1 ./...)
(cd app/map && go test -race -count=1 -run '^TestLoadConfig' ./...)
(cd window-manager && go test -race -count=1 \
  -run '^(TestCommandsAndEventsRemainResponsiveToPartialClients|TestDrawingCommands|TestDrawingCommandsRejectInvalidParameters|TestBeginFrameAndPresent|TestDrawCircle.*)$' ./server ./backend/headless)
```

To check only a candidate background and reproduce the two-client fixture, run
the following after building the compiler and VM. The fixture generates an opaque
test pattern and uses a separate temporary pair of WM sockets for each client.

```sh
(cd app/map && go run ./cmd/map-asset-check assets/test-map.json)
ctest --test-dir build/platform-check --output-on-failure --no-tests=error \
  -R '^map_local_background_two_clients$'
```

For the physical bench, follow the [Linux guest webcam check](../linux-guest-webcam.md).
