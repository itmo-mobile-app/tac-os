# Map rendering for #35

Status: wire compatibility and native Linux SDL2 integration verified against WM #80
(`425fd8f857af13b95b62a4a7cd006d9e9c3e5a16`). The Map owner reported approval of the final frame and
command fields by the WM owner following their discussion on 2026-10-21.
WM #80 has been merged. The #187 tactical marks of the desktop Map were approved on 16 December 2026.

## Scope

The Go prototype runs outside the VM. Map converts hardcoded `Target` records to screen coordinates
and sends drawing commands to WM. With `-broker` (#99), the same renderer consumes Target updates
from the approved Broker protocol and redraws the existing window. WM handles the native surface
and knows nothing about targets. Broker mode and its delivery/reconnection limitations are documented
in `app/map/README.md`; it does not change the drawing or domain wire contracts.
The final `.tc` application will use Runtime; no language or VM changes are included here.

## Coordinates and assets

A 960x640 PNG is paired with a UTF-8 JSON file:

```json
{
  "version": 1,
  "image": "test-map.png",
  "width": 960,
  "height": 640,
  "bounds": {
    "latMin": 59.9490,
    "latMax": 59.9510,
    "lonMin": 30.3080,
    "lonMax": 30.3140
  }
}
```

The image path is relative to the JSON file, or absolute. The PNG must decode completely
and its dimensions must match the metadata. Supply all four bounds as JSON numbers.
Zero is valid where the bounds form a nonempty rectangle. A screenshot needs independently
supplied bounds even when its pixel dimensions match.
North is up, east right; latitude/longitude are assumed WGS84 degrees for this small test rectangle.

```text
x = (longitude - lonMin) / (lonMax - lonMin) * width
y = (latMax - latitude) / (latMax - latMin) * height
```

Outside targets are omitted. Inside coordinates are rounded to integer pixels; exact east/south
edges use width-1/height-1. Marker circles are clipped. Invalid bounds, coordinates or probability
are errors. Rotated imagery, large regions and antimeridian crossing are outside the prototype.

## Optional automatic background (#192, FR-24)

`./start-map --auto-background` explicitly enables provider access in the desktop
session. It may be combined with `--live-phone-position` at launch or with the
existing phone connect action later. It is not supported by `--no-settings`.
Without this flag the behavior of local files/default profiles is unchanged.
The flag is not persisted; the saved resulting PNG/bounds are still local.

Only a live phone packet with `status: "fix"` can trigger a request, and only
outside the inclusive **saved image** bounds. Zooming/panning out of the visible
viewport alone does not trigger a download. Waiting, stale, unavailable, manual,
test and one-shot phone positions do not trigger it. The launcher retains one
in-flight request. It applies the result only when the original background has
not been manually replaced and the latest live fix still lies outside that old
background and inside the new bounds. Editing settings defers the update.

The worker uses HTTPS `https://static-maps.yandex.ru/v1` with `maptype=map`,
`lang=ru_RU`, `size=650,450`, integer `z` in 0..21 and `ll=longitude,latitude`.
`YANDEX_STATIC_API_KEY` supplies the required key; it is not placed in VM config,
profiles or logs. Error diagnostics omit URLs and raw provider exceptions.
The response must be a complete, single-frame PNG of exactly the requested size,
at most 3 MiB. Socket operations have an 8-second timeout; incremental body reads
also enforce an elapsed-time bound. No external API is invoked by unit/E2E tests.
[Static API parameters](https://yandex.ru/maps-api/docs/static-api/request.html)

Geometry uses WGS84 ellipsoidal Mercator EPSG:3395, not spherical EPSG:3857:
`x = a * longitudeRadians` and
`y = a * (atanh(sin(latitude)) - e * atanh(e * sin(latitude)))`, with
`a=6378137` metres and `e²=0.0066943799901413165`.
The local scale is `sqrt(1-e²*sin(latitude)²)/cos(latitude)`. Original projected
width/height divided by their central scale approximate the original ground
coverage. Multiplying by the new scale preserves that small-area footprint at
the phone's latitude. The highest zoom fitting it above a reserved 30-pixel
bottom notice band is used, at resolution `2*pi*a/(256*2^z)` projected metres per
pixel. The API center is biased south by half that band's height, so the final
geographic crop is centered on the phone. Output bounds come from the inverse
EPSG:3395 transform. Latitude beyond ±85 degrees and antimeridian-crossing
footprints are rejected rather than silently wrapped or clamped.
[Ellipsoidal Mercator equations](https://proj.org/en/stable/operations/projections/merc.html)

The cropped raster is rectified into the existing 960x640 linear-latitude view
in 64 horizontal bands. The complete response notice strip is retained and
visibly composited at the bottom, not discarded with the geographic crop.
The existing `.tc` coordinate formulas, host view fields and WM commands remain
unchanged. This is a local small-area approximation, not a global map renderer.
Provider storage, transformations and notice placement still require review
under the [provider terms](https://yandex.ru/legal/maps_api/ru/); retaining notices
does not itself establish compliance. The 30-pixel notice assumption requires a
permitted live response check; user-authorized cropping must not delete credits.

The host saves a successful result using the existing `LocalBackground.apply`
transaction, keeping the previous frame/profile on failure. A manually selected
background supersedes a pending automatic result. Network, image, geometry and
save failures delay attempts by at least 60 seconds from failure handling,
measured with a monotonic clock. The worker never writes the profile, and late
results after window close are discarded. No API/Broker retry loop runs on the
VM/UI thread. This says nothing about a permitted offline cache beyond FR-23;
provider retention rights remain an open question.

## Local map background (#186)

Each desktop selects and stores its own map image and geographic bounds.
Loading or changing this pair requires only local files. The launcher
sends neither the image nor the bounds to other clients or the central node.

Run `./start-map` to open the saved selection. An empty profile opens the
bundled map. The desktop gear lets the operator choose a PNG or JPEG and
enter the north, south, west and east edges in decimal degrees. The same
selection can be made at launch using one of these options.

| Option | Selection |
| --- | --- |
| `--image FILE --bounds SOUTH NORTH WEST EAST` | Local PNG or JPEG with four WGS84 bounds. |
| `--map FILE.json` | Local version-1 descriptor and matching 960×640 PNG as defined above. |
| `--default-background` | Reset this profile to the bundled map. |

Direct image input accepts one frame up to 24 MiB, 16 million pixels and
8192 pixels per side. The launcher applies image orientation and keeps the
full resolution in a local PNG. WM draws the entire image into a 960×640
logical area. An aspect ratio other than 3:2 stretches the image to fit.

The default profile is `${XDG_DATA_HOME:-$HOME/.local/share}/tac-os/map`.
Use `--client-dir DIR` to isolate profiles on one desktop. The launcher
validates the image and bounds before saving the selection under
`<client-dir>/local-settings/`. The profile holds a PNG copy and a
`settings.json` record with its filename and the matching four bounds.
Moving the original file does not affect the saved selection. A failed
replacement leaves the previous selection intact.

Each launch uses private WM sockets. The desktop view receives its image
and bounds as part of the local view described below. With `--no-settings`,
the Map bytecode uses the absolute `image` path, an empty `uiDirectory`
and a local `teamColor` of `red` or `blue` in the launch configuration.
WM renders the local PNG through its existing `DRAW_IMAGE` command.
The Broker-connected view continues to use its UI asset directory.

A client can supply its own position once at launch. Its local `app` object
then includes `ownPositionSource` (`manual`, `test`, `ip` or `phone`), numeric `ownLatitude`
and `ownLongitude` in WGS84 degrees, and the selected image's four numeric
bounds as flat fields named `latMin`, `latMax`, `lonMin` and `lonMax`. All
four values come from the selected local map. Map projects that single
point using the coordinates and edge rules above. The title identifies the
source and indicates when the point is outside the image.
Without `ownPositionSource`, existing launch configurations display only
the background. The launcher keeps the point out of the saved map settings.

The launcher selects `ip` only for an explicit `--ip-position` request. It
queries `https://ipv4.geojs.io/v1/ip/geo.json` once at startup.
GeoJS estimates the location of the client's public IPv4 network
exit. Map displays the center of the estimate. For this
source, optional `ownAccuracyKm` is the provider's positive integer radius
in kilometers. The title identifies the IP estimate and gives its radius,
or indicates that the radius is unknown. An unsuccessful lookup or invalid
response produces a launch error. [GeoJS endpoint](https://www.geojs.io/docs/v1/endpoints/geo/)

For `--phone-position`, the source is `phone`. The guest launcher obtains
one position from the operator's USB-connected Android browser after the
operator requests a reading and grants location access. The local launch
configuration includes `ownAccuracyM`, the browser's reported horizontal
accuracy radius rounded up to a whole number of meters. The title identifies the phone source and its
radius. The point represents the phone at the time of the reading.

For `--live-phone-position`, `ownPositionSource` is `phone-live`. The
launcher supplies the same four bounds and `liveAssets`, the local directory
of status images. It passes the Map VM an anonymous Unix socket as standard
input. The launcher keeps the sending end while Map runs. Both ends belong
to this client. [Host update API](runtime-api.md#application-launch-configuration-149)

On this channel, a fix contains `status: "fix"`, numeric `latitude`,
`longitude` and integer `accuracyM` in meters. A status-only packet contains
`status` with one of `waiting`, `stale`, `stopped`, `denied` or `unavailable`.
Map projects the newest fix onto the selected 960×640 background and redraws
the point in the same window. The strip below the map shows the reported
radius or the reason a point is absent. An out-of-bounds fix clears the
previous point and displays an outside-map status. Ending the Map process
releases its USB reverse connection. Position updates stay on this client.

While Map is open, the launcher can restore a lost USB route on the same
phone and port. A visible tab with active sharing retries transient delivery
failures. After stopping sharing or hiding the tab, the operator must start
sharing again. The existing fix expiry still applies during reconnection.
After 24 seconds without a new sample the page requests a fresh reading.
It limits these requests to one in flight and one attempt per six seconds.
Repeated or old timestamps cannot prolong the fix. On explicit opt-in, the
visible page requests a screen wake lock for the active connection and
releases it on stop, page hide or link failure.

The local sharing page may include `headingDeg` (an integer from 0 to 359)
and `headingAgeMs` on a fix or heartbeat. Use only absolute orientation with
the phone held upright rather than flat; portrait and landscape give the same
bearing. The value is the clockwise bearing of the rear camera
axis (#187), computed from the [W3C](https://www.w3.org/TR/orientation-event/)
`alpha`, `beta`, `gamma` rotation: with `a`, `b`, `g` in radians, the axis is
`east = -cos a sin g - sin a sin b cos g`, `north = -sin a sin g + cos a sin b cos g`,
`up = -cos b cos g`, and the bearing is `atan2(east, north)`. Drop the value
when the axis is more than 30 degrees above or below the horizon
(`|up| > 0.5`), after five seconds, or when sharing stops or the fix expires.
Heading changes may trigger extra heartbeats up to four times a second.
They never refresh GPS. The launcher forwards the value only to the desktop
session's Analyzer as the camera heading (see "Tactical marks in the desktop
Map"). It is not part of the Map view, and Map draws no compass (#187).

### Local session settings

The desktop launcher can supply `app.settingsAssets`, an absolute path to
the Map UI bitmaps, and `app.initialView`, a JSON string encoding the initial
view. A new profile without an explicit `--team-color` starts with
`app.teamColor` set to an empty string and a required in-window color picker.
The host saves the chosen `red` or `blue` in `local-settings/team.json` as
`{"teamColor":"red"}` or `{"teamColor":"blue"}`. The current color appears
in the map toolbar. Settings can change it without reopening the window.
A command-line color overrides the saved value for one launch. Map
creates one 960×668 logical window. The 960×640 geographic projection stays
above the status strip. A settings gear normally occupies logical coordinates
`12 <= x < 56` and `12 <= y < 56`. Map subscribes to pointer clicks and
sends the raw UTF-8 action `settings` to its local launcher when the gear
is clicked. The toolbar moves down 64 logical pixels when it would cover
the user's point. The navigation buttons move to the right edge if their
usual position would hide the point. Hit testing follows the displayed
controls. [Window events](window-manager.md)

The launcher supplies an optional `settingsPanel` path while the settings or
file picker is open. Map presents that PNG across the 960×668 logical window
and enables text input. It forwards the Runtime's `pointer_click`, `text_input`
and `key_press` JSON packets to the launcher. The launcher processes actions
in order and publishes complete panel images atomically. A view without
`settingsPanel` restores the map and its normal input handling. F11 remains
available in each view.

The desktop Map forwards `pointer_wheel` and `pointer_drag` JSON from
Runtime to the launcher for local navigation. The wheel zooms around the
cursor and primary-button dragging pans the enlarged image. The three
toolbar actions `map.in`, `map.out` and `map.fit` zoom around the center
or restore the whole image. Zoom is clamped between 1× and 8× and panning
cannot expose blank space. Applying a background resets the viewport.
The profile keeps the original bounds. Navigation is local to the window.

Each subsequent host update replaces the entire view in the same window.
The initial view and each packet have the following flat JSON fields.

| Field | Meaning |
| --- | --- |
| `image` | Absolute path of the local PNG drawn across the 960×640 logical map area. Its pixel dimensions may exceed the logical drawing dimensions. |
| `settingsPanel` | Optional absolute path of the local PNG for the active settings view. |
| `teamColor` | Current local toolbar color, omitted until selected. |
| `imageX`, `imageY`, `imageWidth`, `imageHeight` | Optional destination rectangle for the full source image when zoomed, in logical pixels. |
| `cameraStatus` | Desktop preview state: `off`, `starting`, `live` or `error`. Omission identifies an older host without camera controls. |
| `cameraFrame` | Present in a live camera view. Absolute path of the most recent complete 16:9 preview PNG in the launcher's private session directory. |
| `brokerStatus` | Optional desktop indicator. One of `disabled`, `connecting`, `connected`, `retrying`. |
| `brokerSession`, `brokerHost`, `brokerPort`, `brokerProbe` | Present together while checking a connection. Fresh random session token, numeric IPv4 address, integer port and positive probe sequence number. Omitting the group closes the previous socket. |
| `latMin`, `latMax`, `lonMin`, `lonMax` | Geographic bounds of the visible area. |
| `status` | `background` for the image alone, `manual`, `test`, `ip`, `phone` for a static position, or one of the live phone statuses above. |
| `latitude`, `longitude` | The operator's coordinates for a positioned view, including a live `fix`. |
| `accuracyM` | Required for `phone` and `fix`, a nonnegative integer radius in meters. |
| `accuracyX`, `accuracyY` | Optional horizontal and vertical radii in logical pixels for the phone's reported accuracy, scaled separately to the visible geographic spans. |
| `outsideView` | True when the local point is within the image but outside the zoomed viewport. |
| `accuracyKm` | Optional for `ip`, a positive integer radius in kilometers. Omission displays an unknown radius. |

A background change carries the current position state in the same packet.
Map reprojects the coordinates against the new bounds and shows the source,
radius when available, and an outside-map indication when applicable. A
status without coordinates clears the previous point. These settings and
the operator's position stay local to this client.

### Desktop Broker connection

The network page in the settings gear saves only `host`, `port` and
`enabled` in the profile's `local-settings/broker.json`. New profiles start
disconnected. Connecting validates the IPv4 address and TCP port (1–65535)
and starts automatic reconnection. Disconnecting retains the address, cancels
retries and stays disconnected across restarts. If saving fails, disconnect
still closes the current session. Map warns that the previous preference
may take effect at the next launch. A corrupt profile disables automatic
connections and reports the error in settings.

The launcher schedules checks using a monotonic clock. The Map bytecode
owns the socket through the existing Runtime Broker API. A new session
replaces any previous socket and subscribes to its own
[health topic](broker-protocol.md#topics). A change in the sequence number
requests one probe. Repeated view updates for the same probe cause no
additional traffic. Map sends the local action `broker.ok SESSION N` on an
exact echo or `broker.lost SESSION` on transport failure. The launcher
ignores outdated replies. A missing reply after 3 seconds closes that
session. Successful checks repeat after 5 seconds. Retries wait 1, 2, 4,
then 8 seconds, capped at 8 until a successful check resets the delay.

The indicator reports Broker connectivity only. Without tactical marks this
desktop check does not subscribe to application data or publish observations.
Phone location, camera frames, profile paths and geographic bounds stay local.
The separate configured Map client and its domain protocol are unchanged.

### Tactical marks in the desktop Map

`launch_session.py --observer-id ID` (also accepted by `./start-map`) turns the
desktop Map into a Tactical App client (#187). The launcher adds
`app.tacticalMarks` (set to `"on"`; its presence enables the marks) and a
private top-level `ipcSocket` to the Map launch config. Map listens on that
socket with `runtime.ipc_listen()`.

While the camera preview is live, the launcher runs the Analyzer
(`tests/analyzer-tc/analyzer.bc` in the build directory, target
`tacos_analyzer_tc`) with `observerId`, `cycles: 0` and
`poseSource: "host"` (see
[`analyzer-observation.md`](analyzer-observation.md#configured-loop)). The
Analyzer analyzes the latest preview PNG once a second: the launcher sets
`TACOS_VISION_IMAGE` to it, and an upload still requires the user's own
`TACOS_VISION_ALLOW_UPLOAD=1`. The preview must be the USB phone's
v4l2loopback node `/dev/video42`, because the phone heading describes only
that camera; other preview sources are rejected at launch. The Analyzer runs in
its own process group, so stopping it also stops its vision helper. Each change
of the phone position state, including `headingDeg`, is forwarded to the
Analyzer's standard input as a flat JSON packet. Stopping the camera or opening settings stops the Analyzer.
An unexpected exit is reported once and the Analyzer restarts with the next
camera start.

Map handles each Analyzer Observation as the configured client does: a newer
local Observation is drawn at once with a blue ring, before any Broker write
(FR-8). While a Broker session is open, Map also subscribes to
`targets.updated` and publishes the Observation on `observations` with
exactly six fields. A valid Target is drawn with a white ring. It replaces the
local mark of its team when that mark is not newer and at most 20 m away, the
radius within which Target Service joins observations of one team; a Target of
another player elsewhere leaves the mark. A local Observation older than such a
nearby Target of its team is published but not drawn, and it also removes the
older local mark of that team. A Target with probability 0, which Target
Service publishes once when the target goes stale, is removed. A new Broker
session starts without server marks: Target Service republishes every active
target every 5 seconds, so a target whose stale update was missed while
disconnected does not stay. Marks follow
the visible bounds, so zoom and pan move them with the background. Labels show
the probability and age and refresh once a second. The settings panel hides the
marks. A transport failure reports `broker.lost`; local marks stay. A Target
from this client's own Observation also gets the white ring once the server has
aggregated it.

The fill shows the mark's `team` relative to the view's `teamColor`: a
teammate is green `(42,148,88)`, an opponent red `(196,72,48)`, and the
`unknown` team, or any mark before a color is selected, gray `(128,128,128)`
with a `?` glyph. The opacity of the fill keeps
`round(255 * (0.25 + 0.75 * value))`. Map keeps at most one local mark per team
and one server mark per `targetId`, up to 64 of each; a full state drops its
mark with the oldest `lastSeenAt` for a newer one and ignores an older one.

### Local camera in the desktop Map

The camera starts off on each launch. Clicking the camera control sends
`camera.start` on the same local action socket used by the settings gear.
The host reports `starting` until the first frame arrives. The Map draws
the camera tile and the geographic map in the same WM frame. Position fixes
and camera updates may arrive independently. Each host update carries the
current state of both. The tile moves to the lower-right corner when its
usual upper-right position would conceal the operator's location marker.

The host atomically replaces a single preview image. The WM can finish a
draw while the next frame arrives. A camera failure clears the live tile
and offers a retry through `camera.start`. Once the USB camera has been
identified, automatic retries target that same phone after 1, 2, 4 and
then 8 seconds, capped at 8 until video resumes. A manual retry preempts
the wait and retains the original device identity. Stopping capture clears
that identity. Direct V4L2 inputs and the test pattern use manual retry.
Clicking the active camera
control sends `camera.stop` and restores the map-only view. Opening
settings also stops capture. Closing the session removes its temporary files. Camera
actions, images and position fixes are local to the individual client.

## WM drawing contract

Transport and response envelope follow `spec/window-manager.md`: one newline-terminated JSON
request and response per command connection. Every request specifies `window_id: "map"`;
clients check the boolean `ok` response. The commands below are the expected Map-side interface.

| Command | Additional fields | Effect |
| --- | --- | --- |
| `BEGIN_FRAME` | `color: {r,g,b,a}` | Clear a hidden back buffer |
| `DRAW_IMAGE` | `image_path`, `x`, `y`, `width`, `height` | Load local PNG and draw the full-size background at 0,0 |
| `DRAW_CIRCLE` | `x`, `y`, `radius`, `color: {r,g,b,a}` | Draw a filled circle, clipped to the surface |
| `PRESENT` | none | Display and retain the completed frame |

For example:

```json
{"command":"DRAW_CIRCLE","window_id":"map","x":240,"y":160,"radius":10,"color":{"r":196,"g":72,"b":48,"a":236}}
```

Colors are straight RGBA bytes, composited source-over. Drawing is supported before SHOW.
Map draws a white radius-13 circle behind a red radius-10 circle. The red alpha is
`round(255 * (0.25 + 0.75 * probability))`. Map displays the supplied probability, without calculating it.

Map subscribes to the event socket and reads `{"ok":true,"message":"subscribed"}`, then sends
CREATE, BEGIN_FRAME, DRAW_IMAGE, circles, PRESENT, SHOW. The default sockets are
`/tmp/tacos-wm.sock` and `/tmp/tacos-wm-events.sock`.
The existing WM destroys its window before sending `window_close`; Map exits on that event without
a second CLOSE. On cancellation or a drawing failure Map attempts CLOSE, never QUIT.

## Verification

The Map unit tests verify coordinate orientation, boundaries, invalid targets, frame construction
and opacity. `TestMapClientWindowManagerE2E` additionally runs the real Map executable against the
production WM server and headless renderer over Unix sockets, including successful CLOSE.
Native SDL2/X11 display, opacity and native window-close events were verified on Linux.
The reproducible commands, exact environment, screenshots and measured results are recorded in
`docs/testing/map-wm.md`. PNG-preview alone is not the native integration evidence.

`TestMapBrokerWindowManagerE2E` additionally verifies the real Broker to Map CLI to WM/headless
path: six-field Observation publication, moving/fading marker pixels, retained targets, one window,
and graceful Broker disconnect. CTest registers it as `map_broker_wm_e2e`.
