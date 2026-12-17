# Set up a local Map on each desktop

Each client chooses an image and four geographic bounds on its own computer.
New profiles start offline. Map restores the local selection on subsequent launches.
The operator's phone camera and GPS controls belong to that Map window.

## Build the desktop client

On Ubuntu, run `./tools/setup-ubuntu client` from the checkout. See the
[setup instructions](ubuntu-setup.md) for server and combined builds.
The manual build below is also available.

Use JDK 17, Go 1.22+, a C++17 toolchain, CMake and Python 3.10 or later.
Install SDL2 development files and pkg-config. The initial build needs the
repository's pinned dependencies. Pillow prepares images and draws the
settings panel. Install the regular and bold DejaVu Sans fonts
(`fonts-dejavu-core` on Ubuntu) for its Cyrillic labels.

On Ubuntu 26.04, install the build dependencies and local video plugins
before configuring CMake. The [phone setup](linux-guest-webcam.md) covers
USB access and the camera bridge separately.

```sh
sudo apt install build-essential cmake pkg-config openjdk-17-jdk golang-go \
  python3-venv fonts-dejavu-core libsdl2-dev libgstreamer-plugins-base1.0-dev \
  gstreamer1.0-tools gstreamer1.0-plugins-base gstreamer1.0-plugins-good
```

From the repository root, build the compiler, Map and the SDL window manager.

```sh
(cd compiler && ./gradlew --no-daemon installDist)
python3 -m venv build/map-image-env
. build/map-image-env/bin/activate
python3 -m pip install Pillow==12.1.1
cmake -S . -B build/platform-check -DPython3_EXECUTABLE="$(command -v python3)"
cmake --build build/platform-check --parallel 3 --target tacvm tacos_map_tc tacos_analyzer_tc
(cd window-manager && go build -tags sdl -o ../build/platform-check/wm-server-sdl ./cmd/wm-server)
```

## Open Map and choose a background

In a graphical Linux session, run this command from the root of the checkout.
The launcher uses `build/map-image-env/bin/python3` when present, otherwise
`python3` on PATH. Set `TACOS_PYTHON` to select another interpreter.

```sh
./start-map
```

The launcher starts a local SDL window manager and Map VM. Closing the
window ends both processes. Each launch has its own pair of WM sockets.
Choose your team on first launch using the mouse or the arrow keys and
Enter. Map saves that choice in `local-settings/team.json`. The top bar
shows the active color. Open the gear and select the team button to change
it. The bundled map appears when the profile has no saved image.

1. Click the gear in the top-left corner and browse for a north-up PNG or JPEG.
2. Enter the latitudes of the top and bottom edges and the longitudes of the
   left and right edges in decimal degrees. Use the actual image boundaries.
3. Apply the background. Map redraws the image and reprojects the current
   position in the same window. Press Escape to leave the picker or settings.
   F11 toggles fullscreen.

Zoom with the mouse wheel at the cursor. Hold the primary button and drag
the enlarged map to pan. The left-side plus and minus controls zoom around
the center. The four corners below them fit the entire image. Zoom stops
at 8×. Fitting also brings an offscreen point back into view if the phone
is inside the image. Navigation never changes the saved bounds.

The profile defaults to `${XDG_DATA_HOME:-$HOME/.local/share}/tac-os/map`.
Map stores an orientation-corrected PNG at full resolution and a
`local-settings/settings.json` record with the matching bounds. The saved
copy works even after the original is moved. If you have a profile from an
earlier build, point `--client-dir` at the directory containing
`local-settings` to reuse it. The launcher checks the most recent valid
legacy selection when the new settings file is absent.

## Choose a local image at launch

The command line can also set the saved selection. For example, use the
bundled PNG as a local file with explicit **south, north, west, east** bounds.

```sh
./start-map --image app/map/assets/test-map.png \
  --bounds 59.9490 59.9510 30.3080 30.3140
```

Direct images may be up to 24 MiB, 16 million pixels and 8192 pixels per
side. The entire image fills a 3:2 area. For a prepared version-1 JSON
descriptor and 960×640 PNG, use `./start-map --map /path/to/map.json`.
Use `./start-map --default-background` to restore the bundled selection.
[Local map format](../../spec/map-rendering.md#local-map-background-186)

To use two different profiles on the same desktop, run the following
commands in separate terminals. Each profile remembers its own selection.
The explicit color overrides the saved preference for this launch only.

```sh
./start-map --client-dir "$HOME/map-a" --team-color blue
./start-map --client-dir "$HOME/map-b" --team-color red
```

## Check the connection to the Broker

Start the [central node](server-launch.md) on one computer. On each Map,
click the gear and open the network page at the top. Enter the server's
numeric IPv4 address and TCP port (default 8080). Use `127.0.0.1` only if
the Broker is on the same computer as Map. Click connect once. Escape
returns to the main settings page, then to the map. The lower-right
indicator and the network page show the same status.

| Indicator | Meaning |
| --- | --- |
| Gray | Disabled. This profile will stay offline until you click connect. |
| Blue | Waiting for the first successful check. |
| Green | The Broker returned the current check message. |
| Orange | Connection lost or unavailable. Map retries automatically. |

Map remembers the address, port and connection preference in
`<client-dir>/local-settings/broker.json`. Disconnect stops retries and
disables automatic connection on restart. A failed edit leaves the last
valid settings intact. If the profile cannot be written, disconnect still
stops the current session. The warning means the next launch may use the
previous saved preference. A server outage leaves the local map usable.

To test recovery, stop the server with Ctrl+C, keep Map open and restart
the server on the same address. Expect orange, then green without opening
another window. A silent connection can take up to about eight seconds to
expire. The delay between retries increases to eight seconds. Only Broker
connectivity is checked. The desktop map exchanges a sequence number on a
temporary health topic, without phone fixes, video, map data or application
markers. With `--observer-id` the same session also carries the
[tactical marks](../../spec/map-rendering.md#tactical-marks-in-the-desktop-map).
[Desktop connection contract](../../spec/map-rendering.md#desktop-broker-connection)

## View the phone camera alongside the map

Attach the S23 to Ubuntu through the UTM USB menu and authorize USB
debugging. The prepared guest uses the rear camera through scrcpy and its
idle `/dev/video42` loopback device. On a new guest install the USB tools
and configure the loopback once. The preview also needs `gst-launch-1.0`
and the GStreamer base and good plugins. [S23 USB setup](linux-guest-webcam.md#galaxy-s23-with-usb-debugging-and-scrcpy)

Click the **camera button beside the gear** in the open desktop Map. The
live picture appears in the upper-right corner. When the tile would cover
your position, it moves to the lower right. F11 works with the camera on.
Location permission is only needed to display your phone's GPS point.

Click the active camera button to stop the video. Opening Map settings
also stops capture. If the cable comes loose, reattach the same S23 in UTM.
The bridge retries automatically after 1, 2, 4 and then 8 seconds. Click
retry to start immediately. If no phone was identified on the initial
attempt, authorize USB debugging first and click retry. The Map window stays open.

For a native USB webcam, set the top-level `cameraPreviewSource` in the
client's WM host JSON to the phone's V4L2 capture node. For an offline UI
check use `"cameraPreviewSource": "test-pattern"`. Both sources start only
when the operator clicks the camera button.

On a build configured with the SDL WM, Xvfb and JWM, run the bridge and
one-window preview checks with
`ctest --test-dir build/platform-check --output-on-failure -R '^map_(session_phone_camera|camera_window_x11)$'`.

## Show your phone's position in this Map window

Connect the unlocked Galaxy S23 to the guest by USB and enable Android
Location and USB debugging. Select the Samsung device in UTM's USB menu
and approve the debugging prompt on the phone. The guest needs `adb` on
`PATH` (Ubuntu package `adb`). From the repository root, users of the
prepared ARM64 guest can use its unpacked copy:

```sh
export PATH="$PWD/build/s23-tools/root/usr/bin:$PATH"
export LD_LIBRARY_PATH="$PWD/build/s23-tools/root/usr/lib/aarch64-linux-gnu/android${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
```

Run `adb -d get-state` in the guest. It should print `device`.
If it reports `unauthorized`, unlock the phone and approve USB debugging.
If it finds no device, check that the cable carries data and UTM has
assigned the phone to Ubuntu. [Galaxy S23 USB setup](linux-guest-webcam.md#galaxy-s23-with-usb-debugging-and-scrcpy)

In the open Map, choose an image whose bounds include your location. Open
the gear and click the connect button in the USB phone section. You can also
request that connection at startup with `--live-phone-position`.

The launcher opens **Live phone position** in the phone browser over USB.
The panel shows the current phone address and connection status. Use its
open-on-phone button to reopen the page for this session. The USB port
at the top of the page must match the one in Map. A different port means
the tab belongs to another connection. On the S23,
tap **Start sharing**, allow location access,
and keep the tab visible. Optionally select **Keep screen on while sharing**.
The [browser wake lock](https://developer.mozilla.org/en-US/docs/Web/API/Screen_Wake_Lock_API)
is released on stop, hiding the page or losing the connection. Android may
decline the request. This feature does not change screen lock settings.
Android supplies readings as the phone moves. After 24 seconds without a
reading, including a timeout before the first fix, the page requests a
fresh reading automatically. The previous location
still expires after 30 seconds if a new reading does not arrive.
The Map window replaces the previous point and shows the reported radius
in meters beneath the image. A translucent area around the point scales
with zoom and the geographic span of each axis. The phone page also shows
the compass bearing of the rear camera. Map draws no compass: the launcher
sends the bearing with the fix only to the Analyzer of a session started
with `--observer-id`.
Hold the phone upright with the rear camera facing the scene. Pointing the
camera more than 30° above or below the horizon, or losing absolute
orientation for five seconds, drops the bearing.
Location sharing continues without it. An outside-map status means the fix lies
beyond the image bounds. [Browser geolocation](https://developer.mozilla.org/en-US/docs/Web/API/Geolocation/watchPosition)

To let the map follow the phone, add `--auto-background`, for example
`./start-map --live-phone-position --auto-background`. When a fix lies outside
the image and the gear is closed, the launcher downloads a Yandex static map of
the same scale around the phone, saves it in the profile and shows it. The guest
needs internet access for this. The terminal prints
`Map: moved the background to the phone's position`, or
`Map: automatic background unavailable` with the reason and retries a minute
later. [Automatic background](../../spec/map-rendering.md#automatic-background-192)

`./start-map` prefixes every line of its terminal output with the local time
(`HH:MM:SS`), including the lines of Map, the Analyzer and the window manager
(#195). Compare them with the server log, where Target Service reports each
accepted Observation as `observation processed observer="ID" team=TEAM
target="ID" created|updated probability=P` (#196).

Click the maximize button in the Map title bar to fill the desktop work area.
Click the same button to restore the previous size. Press **F11** for
fullscreen with the title bar hidden. **Esc** or **F11** leaves fullscreen.
The map and its status line scale together while phone updates continue.

Tap **Stop sharing** to clear the point. Hiding the page also stops sharing.
Return to the page and tap **Start sharing** to resume. The disconnect button
in Map settings releases the USB tunnel and restores the startup position
source or the plain background. Closing Map also releases the tunnel.
If location is denied, check the Android and browser site
permissions. If the USB link goes silent or readings expire, Map removes
the old point and displays its status.

If USB disconnects, leave Map open. Reconnect the same phone to the guest
through UTM and keep the sharing tab visible. The launcher restores the
USB tunnel on the original phone port and the page retries. If the tab
was hidden or you tapped **Stop sharing**, tap **Start sharing** on the
same page to resume. The guest terminal prints the current address when the
phone connects.

To display one fix instead, use `--phone-position` and tap **Share my
location once** within two minutes. The desktop view reports the radius in
meters beneath the image.
Both modes measure the phone's position. Place it beside the laptop if the
point should also represent the laptop. Only live sharing sends the
rear-camera bearing. It describes the phone's camera, independent of the laptop.

## Other ways to mark your position

If you know your location, add `--manual-position LATITUDE LONGITUDE` to
this client's launch command. For a demonstration using the bundled map,
add `--test-position 59.9500 30.3110` to show a fixed example at its center.

For an estimate from the guest's internet connection, add `--ip-position`
to the launch command. The launcher makes one HTTPS request to
`https://ipv4.geojs.io/v1/ip/geo.json` at startup.
The guest needs a route to the IPv4 service, either directly or
through address translation. The request needs no API key or connected phone.
GeoJS estimates the location of the public IPv4 address it sees. Behind NAT
or a VPN, the estimate may be in the city of a shared gateway or VPN exit.
Heading requires a separate source. If the lookup fails, the launcher reports
the error. To use the map offline, rerun the command without `--ip-position`.
[GeoJS IPv4 service](https://www.geojs.io/docs/general/) · [GeoJS response fields](https://www.geojs.io/docs/v1/endpoints/geo/)

In the desktop view the status strip identifies the source. Map draws a
small indigo and white mark for a position within the selected bounds. For an
IP estimate the strip gives the provider's radius in kilometers when available
and indicates unknown accuracy otherwise. If the center lies outside the
image, the strip reports this and the marker disappears. The `--no-settings`
view identifies one-time position sources in its title. Choose at most one
position option at launch. Omitting them starts Map with a background only.

These manual, test and IP inputs apply only to the current window.
The [laptop inventory command](../../app/diagnostics/laptop-receiver.py) can
list receiver candidates visible in the guest when preparing hardware.

## Verify independent local profiles

For the agreed local-background scope of #186, commands for two clients with
the same permitted image/bounds and the targeted acceptance record are in
[local-background-186.md](local-background-186.md). This adds no server upload
or shared-session image enforcement.

Install `xvfb`, `xauth`, `jwm`, `libxtst6` and `x11-utils`. The network test
uses the local GStreamer test pattern and requires no camera hardware.
Register the graphical checks with the SDL binary built above and verify
that the graphical checks are listed before running the group.

```sh
cmake -S . -B build/platform-check \
  -DTACOS_PREVIEW_WM="$PWD/build/platform-check/wm-server-sdl" \
  -DTACOS_XVFB_RUN="$(command -v xvfb-run)"
cmake --build build/platform-check --target tacos_server
ctest --test-dir build/platform-check -N -R '^map_.*_x11$'
ctest --test-dir build/platform-check --output-on-failure --no-tests=error \
  -R '^map_(viewport|broker_link|.*_x11|session_image_inputs|session_settings_panel|(local|session)_background_two_clients)$'
```

The graphical check opens two clients with different images and bounds,
closes them independently and reopens their profiles after the source
files have been removed. The settings check changes an image and bounds
inside the existing window. The headless checks also verify rendered
pixels, coordinate projection and position sources with offline data.
The Broker check inspects the full byte stream on a local socket, verifies
reconnection and disconnection, and checks that a synthetic position and
moving video stay visible in the same window across a connection loss.
