# Runtime API specification

Status: the minimal #127 data-helper and #128 VM-facing Runtime contracts were approved by the project coordinator on 19 November 2026 (issues #127/#128). The bounded IPC calls are implemented for the two-client system test (#149).

This document defines the VM-facing Runtime boundary. IPC and Broker wire protocols are documented separately in `spec/ipc.md` and `spec/broker-protocol.md`.

## Call mechanism

- The VM executes `CALL_RUNTIME` (see `spec/bytecode.md`) with a constant-pool string naming the
  Runtime function as `<namespace>.<function>` (e.g. `runtime.log`).
- Arguments are pushed onto the operand stack by the caller from left to right.
  Before the call, the VM pops them in reverse stack order and passes them to
  the Runtime function in signature order.
  For `foo(a, b)`, the caller pushes `a` and then `b`; the VM pops `b` and then
  `a`, and invokes the Runtime function as `foo(a, b)`.
- Every Runtime function returns exactly one value, which the VM pushes onto the operand stack after the
  call. A function that conceptually returns nothing pushes `Int 0`. This matches the return convention
  for bytecode functions in `spec/bytecode.md`, so the compiler handles calls to bytecode functions and
  to Runtime functions the same way.
- Calling an unknown `<namespace>.<function>` name is a load-time error (checked when the VM resolves
  Runtime calls after loading the bytecode, not at CALL_RUNTIME execution time).

## Typed VM/Runtime values (#133)

The shared C++ `Value` carries Int, String and finite binary64 Float
with explicit kind tags. VM value conversion preserves kind and payload,
and rejects invalid kinds and non-finite Float. Int timestamps do not
pass through double. Strings own their bytes via `std::string` rather than
borrowing parser storage; copying/moving/overwriting values reclaims
ownership through normal C++ lifetimes. The actual `vm_value_boundary`
and `vm_data_e2e` tests are enabled in the full CTest suite.

This value transport alone does not provide nonfatal JSON validation or an
unbounded-memory guarantee for the final Map application; see the narrow
validation operations below.

## First Runtime function

```text
runtime.log(message: String)
```

Writes `message` followed by a newline (`\n`) to the process's standard output and returns `Int 0` (it
has no meaningful result).
This is the minimal function needed for the first Compiler → VM → Runtime integration test.

## Application launch configuration (#149)

`runtime.launchConfig() -> String` returns the app-specific JSON object supplied
by the VM host. It returns an empty String when the host supplies no app
configuration. Each Runtime owns its own immutable launch settings during
execution. See [the VM CLI contract](vm-execution.md#configured-cli-execution).

`runtime.pollHostUpdate() -> String` checks for one update from the process
that launched the VM. On Linux the launcher supplies one end of a connected
`AF_UNIX` `SOCK_SEQPACKET` socket pair as the VM's standard input and keeps
the other end open while the application polls. Each packet contains one UTF-8
JSON text of 1 to 8192 bytes. A successful call returns its original bytes.
An empty queue returns an empty string immediately. An invalid standard input,
closed peer, empty, oversized or malformed packet, or read failure raises a
Runtime error.

`runtime.sendHostAction(action: String) -> Int` sends one packet to the launcher
on the same socket. The packet is the UTF-8 action itself (1–8192 bytes,
without ASCII control characters), with no JSON wrapper or trailing newline.
The call returns `1` when the kernel accepts the whole packet and `0` when
the send buffer is full. A bad argument, missing socket, disconnected peer
or other send failure raises a Runtime error. The call never waits for a
reply and the return value does not acknowledge execution by the launcher.

`runtime.sendHostActionWait(action: String, timeoutMs: Int) -> Int` accepts
the same payload and return values. On backpressure it waits for socket
writability for up to `timeoutMs` milliseconds (0–1000) and retries the
atomic write. A timeout returns `0` and the caller retains the complete action.

## Camera API contract

The initial VM-facing call is:

```text
camera.detectMarkers() -> String
```

The call takes zero arguments and returns exactly one `String` value, consistent
with the existing VM/Runtime call ABI. On success, that String is a compact
JSON array of detections: `id` (Int, ArUco ID 0..71), `relativeAngle`
(finite number in degrees; right positive), and `distance` (finite number
in meters, greater than 0). Example:

```json
[{"id":17,"relativeAngle":12.5,"distance":3.2}]
```

No recognized marker is the successful return value `"[]"`. Camera failure,
timeout, malformed helper response or terminated helper is a Runtime error,
not `"[]"` and not a JSON error object returned to application code.

This is a **temporary String ABI**, not the eventual typed detection API.
Current `.tc` and VM have no `Float` or collection representation and the
Compiler cannot yet call every zero-argument Runtime function in an expression.
The final `Detection[]` interface, geographic calculations in `.tc`, and
VM-level recoverable error handling require later language/VM work. Sprint 2
may verify the C++ Runtime directly with synthetic detector responses;
no `.tc` JSON parser is introduced by this decision.

The Runtime implementation is a client of the private Go/OpenCV detector over
a Unix-domain stream socket; Runtime starts and reuses the helper process.
The complete private wire format (`DETECT`, JSONL framing, success/error
envelopes, socket path, timeouts and lifecycle) is defined in
`spec/camera-detector-protocol.md`. Application code cannot open this socket
directly. Analyzer will eventually combine detector results with device
position and orientation to create `Observation` records sent to Map via
the **separate** `spec/ipc.md` contract.

`camera.detectMarkers` is registered in the C++ Runtime with arity zero.
Successful calls return `ValueKind::String`; all camera, helper, protocol and
transport failures throw `tacos::runtime::RuntimeError`. A valid helper error
(`CAMERA_UNAVAILABLE`, `DETECTION_FAILED` or `BAD_REQUEST`) preserves the
connection for a later call. A transport/protocol failure stops the owned helper
and makes later camera calls on that Runtime fail without an automatic restart.

The existing three-argument C++ Runtime constructor remains available. An
additional overload accepts `CameraOptions` as its fourth argument:

```cpp
CameraOptions camera;
camera.helper_path = "/path/to/marker-detect"; // default: marker-detect on PATH
camera.fake_mode = "two"; // default: empty, meaning the real camera
Runtime runtime(output, "/tmp/tacos-wm.sock", "/tmp/tac-os-analyzer-map.sock", camera);
```

The executable is launched directly, without a shell, with `-socket` and,
when configured, `-fake`. Host options are not `.tc` arguments and do not change
the VM value layout. They are validated on the first camera call; supported
fake modes are `two`, `empty`, `camera-unavailable` and `detection-failed`.
The helper executable must implement `spec/camera-detector-protocol.md`.

One Runtime must not be called concurrently from two threads. Each camera
client owns only its child and connection. Simultaneous camera owners inside
one process are unsupported because the default socket pathname contains the
Analyzer PID. No new `.tc` types, JSON parser or language support are added.
Direct C++ contract tests and shared Go fixtures are documented in
`docs/testing/camera-runtime.md`.

### Local USB preview (#182)

`camera.preview() -> Int` displays video in the application's existing WM window.
The application calls `window.create` and `window.show` first. Runtime requests the
window's X11 surface from WM and passes its handle directly to the GStreamer video sink.
Runtime stops the sink and returns the matching surface lease before WM destroys
a natively closed window.
The call blocks until the source ends, WM closes the window or an error occurs.
If no video buffer reaches the display sink for five seconds, Runtime returns
`-1` and releases the camera. This includes a stalled producer whose V4L2 node
remains open. A stationary scene continues to provide fresh buffers.
It returns `0` on a user close or the end of the finite test pattern and `-1`
on configuration, device, plugin or display errors. Runtime reports the cause
on stderr. The host selects one source through the optional VM launch setting
`cameraPreviewSource`. Its value is a V4L2 capture device path under
`/dev/videoN` (including a symlink resolving to that path), or the literal
`test-pattern` for 90 generated frames. Missing configuration is an error.
WM and Runtime must share a local X11/XWayland display. Only a status reaches
the caller. WM owns the window throughout and a consumed native close remains
available to the next `window.pollEvent`. The application calls `window.close`
after the preview. The
[USB webcam runbook](../docs/testing/linux-guest-webcam.md) gives the build and run commands.

## Still-image vision API (#141, proposed for owner review)

```text
vision.recognize() -> String
vision.status(result: String) -> String
```

Each `vision.recognize()` call consumes the still image selected and authorized by the Linux host and
waits for at most 16 seconds for the separate vision helper. The host sets
`TACOS_VISION_IMAGE` to a JPEG, PNG or WebP of up to 2 MiB and sets
`TACOS_VISION_ALLOW_UPLOAD=1` after confirming the image is permitted for use
with the configured provider.
The host can select a trusted `TACOS_VISION_HELPER` executable. The default is
`openrouter-vision` on `PATH`. The helper gets `OPENROUTER_API_KEY` from its
environment and makes one request with a 15-second deadline to the model
`nvidia/nemotron-3.5-super-vl:free`.

The result is the validated JSON from the #129 PoC, for example
`{"status":"present","bbox":null}`. `status` is `present`, `absent` or
`uncertain`. For `present`, `bbox` may specify `x`, `y`, `w`, `h` in normalized
image coordinates with positive area and within the image bounds. The `bbox`
field is required and is `null` for `absent` and `uncertain`.

The empty String indicates unavailable vision. This covers missing opt-in,
image, credentials or executable, provider and network errors, timeout,
invalid output, and a missing completion. `vision.status(result)` extracts the
status from the vision JSON and returns an empty String for empty or invalid input.
It performs no I/O. Runtime discards helper diagnostics and exposes only
validated result fields. Each recognition invocation may be
retried explicitly by the caller, subject to the provider's cost and rate limits.

The result describes image contents. Analyzer obtains marker IDs and geometry
through `camera.detectMarkers()` and builds Observations via the existing IPC
API. The still-image call provides no synchronization with the marker camera.
See [the verification instructions](../docs/vision/openrouter-integration.md#runtime-verification-141).

## IPC API: Analyzer to Map

The Runtime provides IPC between two independent VM
processes using a Unix-domain stream socket.

The Runtime is embedded in each VM process.
No separate Runtime process is required.

### Functions

```text
runtime.ipc_listen() -> Int
runtime.ipc_receive() -> String
runtime.ipc_send(message: String) -> Int
```

### runtime.ipc_listen()

Creates a Unix-domain stream socket at the host's configured IPC path. The
default is `/tmp/tac-os-analyzer-map.sock`.

Map uses this function to start listening for
Analyzer connections.

Returns Int 0 on success.
Throws RuntimeError on failure.

### runtime.ipc_receive()

Accepts an Analyzer connection if necessary and
receives one newline-terminated message.

Returns the message as a String without the
trailing newline.

The current implementation supports messages
up to 64 KiB.

Connection state is retained for subsequent
messages.

Waiting for a connection or the next message has no idle timeout: observations
may arrive infrequently. Once a partial message has arrived, five seconds
without further bytes causes a RuntimeError. A connection closed between
messages (including an empty listener probe) is discarded and the listener
continues waiting. EOF within an incomplete message remains an error.

### runtime.ipc_send(message: String)

Connects to Map if not already connected.

Sends the given String as UTF-8 JSONL with a
trailing newline.

Returns Int 0 on successful local transmission.

Returns Int -1 and writes a diagnostic to standard error if Map is unavailable,
sending fails, or message framing is invalid. Analyzer continues executing and
can inspect the result; no message is retried automatically. A wrong argument
type remains a RuntimeError. Successful local transmission does not guarantee
that Map accepted the message.

The current send deadline is 1000 milliseconds.

### Lifecycle

Runtime owns the socket descriptors.

The Runtime destructor closes open descriptors
and removes the listener socket file on
normal shutdown.

### Delivery semantics

Messages use at-most-once delivery.

There is no acknowledgement, automatic retry,
or offline queue.

The wire schema is defined in spec/ipc.md.

## Device position, orientation and time (#134)

| Signature | Result |
| --- | --- |
| `location.read(timeoutMs: Int) -> Int` | Acquire one position snapshot and return a status |
| `location.latitude() -> Float` | Latitude in WGS84 degrees, from −90 through +90. Positive is north |
| `location.longitude() -> Float` | Longitude in WGS84 degrees, from −180 through +180. Positive is east |
| `orientation.read(timeoutMs: Int) -> Int` | Acquire one heading snapshot and return a status |
| `orientation.heading() -> Float` | Azimuth in degrees clockwise from true north along the camera's forward axis. Valid range is [0, 360) |
| `time.nowMs() -> Int` | UTC wall-clock time measured in Unix milliseconds as a signed 64-bit integer |

Azimuths 0, 90, 180 and 270 indicate north, east, south and west. The source is responsible for
magnetic declination and camera-axis alignment. A value of 360 degrees is outside the accepted range.
Coordinate and heading getters return finite binary64 values through the existing call ABI.
The Compiler selects bytecode version 2 for programs using these Float results.

Both reads take a timeout in `1..1000` ms measured against a monotonic clock. They return
`0` for success, `-1` for an unavailable source, `-2` for an expired deadline and `-3`
for a non-finite or out-of-range reading. A negative status writes the reason to stderr.
Incorrect argument types, arity and timeouts raise `RuntimeError`.

Runtime owns one position and one heading snapshot each. A read clears the corresponding
snapshot before starting. After a successful read, the getters access that snapshot locally
without sampling again. After a failed read or before the first successful read, the
corresponding getters raise `RuntimeError`. Reads of one source leave the other snapshot
available. Snapshots and configured sources are released when their Runtime is destroyed.

The host selects fixed sources explicitly by passing `DeviceOptions` to the C++ `Runtime` constructor.
With default Linux configuration, location and orientation report unavailable.
`time.nowMs()` reads `CLOCK_REALTIME` unless the host supplies a fixed test timestamp.
The wall clock may move backwards. A clock read failure or an unrepresentable timestamp
raises `RuntimeError`. Runtime provides device measurements. Analyzer owns calculation of
target coordinates.

### Linux verification

```sh
(cd compiler && ./gradlew --no-daemon installDist)
cmake -S . -B build
cmake --build build --parallel
ctest --test-dir build -R '^device_vm_e2e$' --output-on-failure
```

The test compiles [`tests/device/device.tc`](../tests/device/device.tc) and uses the real VM
with host-injected position, azimuth and time. It also covers missing sources, geographic
limits, non-finite readings, deadlines, invalidated snapshots and the default Linux wall clock.

## Broker transport (#135)

Each Runtime owns at most one TCP connection. Use the framing and delivery semantics of
[`broker-protocol.md`](broker-protocol.md). Payloads are opaque JSON object text at this boundary.
Map owns interpretation of Observation and Target fields.

| Signature | Result |
| --- | --- |
| `broker.connect(address: String, port: Int, timeoutMs: Int) -> Int` | Connect to a numeric IPv4 or IPv6 address and port `1..65535`. Returns 0 on success |
| `broker.subscribe(topic: String) -> Int` | Send `SUB <topic>\n`. Returns 0 on local transmission |
| `broker.publish(topic: String, payload: String) -> Int` | Send `PUB <topic> <payload>\n`. Returns 0 on local transmission |
| `broker.receive(timeoutMs: Int) -> Int` | Read one `MSG <topic> <payload>\n`. Returns 1 on receipt or 0 on idle timeout |
| `broker.topic() -> String` | Topic of the last successfully received message |
| `broker.payload() -> String` | The received JSON object text, without the `MSG` prefix, topic or newline |
| `broker.close() -> Int` | Close the owned connection and discard buffered data. Always returns 0 |

Connect takes a timeout in `1..1000` ms. Receive takes `0..1000` ms, with `0` for a nonblocking poll.
Subscribe and publish have a 1000 ms deadline per call. All deadlines use a monotonic clock.
Topics must be nonempty UTF-8 without ASCII whitespace or NUL. A payload must be a single-line
UTF-8 JSON object. The Runtime frame limit is 16 KiB including the verb, separators and final LF.

Idle receive can retain an incomplete frame for the next call. A partial frame has a separate
1000 ms deadline from the first bytes read into Runtime, even across polling calls and regardless
of subsequent bytes. Complete frames are returned in order, one per receive. The next receive
invalidates the previous topic and payload. Each getter returns an independent `String`.

Status-returning operations report `-1` for an unavailable or disconnected transport, `-2` for a
connect, write or partial-frame deadline, and `-3` for a malformed or oversized incoming frame.
Each negative status reports the failing operation on stderr and releases the socket and its
buffered state. Bad arguments, connecting with a connection already open, and reading a getter
without a current message raise `RuntimeError`. Destruction releases the connection as well.

After a disconnect, callers may explicitly connect and subscribe again. Subscribe and publish
report local I/O only, with no acknowledgment, automatic retry or resubscription.

## Window API: one Map window

Status: implemented for issue #136; pending Runtime owner review and
alignment with #128.

The `.tc` application accesses the existing Window Manager through Runtime.
Runtime translates calls into the JSONL protocol in `spec/window-manager.md`.
Rendering remains in WM. This API adds no WebView or Activity lifecycle.

The current implementation supports one window with the fixed ID `map`.

### Functions

| Function | Arguments | Return | WM command |
| --- | --- | --- | --- |
| `window.create` | `title: String, width: Int, height: Int` | `Int` | `CREATE` |
| `window.beginFrame` | `r: Int, g: Int, b: Int, a: Int` | `Int` | `BEGIN_FRAME` |
| `window.drawImage` | `path: String, x: Int, y: Int, width: Int, height: Int` | `Int` | `DRAW_IMAGE` |
| `window.drawCircle` | `x: Int, y: Int, radius: Int, r: Int, g: Int, b: Int, a: Int` | `Int` | `DRAW_CIRCLE` |
| `window.present` | None | `Int` | `PRESENT` |
| `window.show` | None | `Int` | `SHOW` |
| `window.enablePointerEvents` | None | `Int` | `ENABLE_POINTER_EVENTS` |
| `window.setTextInput` | `enabled: Bool` | `Int` | `SET_TEXT_INPUT` |
| `window.pollEvent` | `timeoutMs: Int` | `String` | Reads the event socket |
| `window.close` | None | `Int` | `CLOSE`, unless closure is already known |

Command calls return `Int 0` on success. Runtime rejects invalid argument
types, nonpositive dimensions or radius, empty image paths, and RGBA
components outside `0..255`.

Image paths are passed to WM unchanged and must be accessible to its process.

### Events and errors

`window.pollEvent(timeoutMs)` accepts a timeout in `0..1000` milliseconds.
It returns `"window_close"` when the close event for `map` is received.
After a successful `window.enablePointerEvents()` for the current window,
a primary-button click within the drawing area returns a compact JSON string,
for example `{"event":"pointer_click","x":0,"y":12}`. The coordinates are
integer pixels in the logical dimensions supplied to `window.create`.
Pointer events are off by default for every new window. Applications perform
their own hit tests. WM ignores pointer input in letterbox margins or during video preview.
When text input and video preview are both off, the same opt-in also enables
vertical scrolling and primary-button dragging. Examples are
`{"event":"pointer_wheel","x":0,"y":12,"dy":1}` and
`{"event":"pointer_drag","x":14,"y":12,"dx":-5,"dy":0}`.
Wheel steps are +1 up or -1 down. Drag deltas use logical pixels from the
press or the last reported point, positive right and down. Movement beyond
three logical pixels starts a drag and suppresses the release click.

While `window.setTextInput(true)` is in effect, the same function also
returns compact UTF-8 JSON such as `{"event":"text_input","text":"abc"}` or
`{"event":"key_press","key":"enter"}`. Calling `window.setTextInput(false)`
ends text editing. A new window starts with text input disabled. See the
[WM input events](window-manager.md#4-window-events) for paste and key behavior.
It returns `""` on timeout or when an unrelated event is consumed.
A zero timeout checks available input without waiting. Incomplete event
data is retained for the next call.

Command transport uses a 1000 ms deadline covering connection, sending,
and receiving a response. Event connection establishment is nonblocking
and fails if it cannot complete immediately. Subscription confirmation
is awaited for up to 1000 ms.

Transport failures, rejected commands and malformed JSON produce errors.
When WM closes a window during drawing, it sends `window_close` before
rejecting the next frame command. Runtime abandons that frame on the confirmed
close event and retains the event for the application's next poll. There is no
automatic command retry. An event-stream disconnection remains an error.

### Lifecycle and ownership

WM must already be running. Runtime does not start the WM process.

1. `window.create` connects to the event socket and confirms subscription
   before sending `CREATE`.
2. The application prepares a frame with `beginFrame`, drawing calls and
   `present`, then calls `show`.
3. On native user close, WM sends `window_close`. For an active camera
   preview it waits for the video sink to release the surface before
   destroying the window. Other windows are destroyed immediately.
   Once Runtime consumes that event, `window.close` disconnects events
   without sending a duplicate `CLOSE`.
4. Otherwise, `window.close` sends `CLOSE` and disconnects events.
   It leaves the WM process running.
5. The host/supervisor, not a `.tc` application, manages shutdown of the WM process.
6. During Runtime destruction, an open window is closed on a best-effort
   basis. Cleanup errors do not escape the destructor.

Runtime owns its client descriptors. WM owns the command and event socket
paths and removes them on shutdown. Closing a window alone does not remove
the server socket paths.

The command socket path is configured through the Runtime constructor.
The event socket defaults to `/tmp/tacos-wm-events.sock`; a host-side caller
can override it with `set_wm_event_socket_path` before connecting.
Changing the command path does not automatically change the event path.

### Verification

`tests/map-wm/window-manager.tc` is the `.tc` integration scenario.
The `map_runtime_wm_e2e` CTest test runs it through VM and Runtime against
the production headless renderer.

The test checks background and Target pixels, a simulated native close
event, explicit closure, a second application launch against the same WM,
and removal of both socket paths after WM shutdown.

## Additional Runtime interfaces (#128)

The device #134, Broker #135 and window #136 operations above are implemented
and covered by component integration tests. Project approval of the remaining
minimal interfaces is recorded in #128. Recovery from malformed transport frames,
single-threaded Map scheduling, and long-running resource bounds still need
implementation and system-level verification in #143/#145.

### Bounded local IPC for the Map loop

The existing `runtime.ipc_receive()` deliberately waits indefinitely while idle;
calling it in Map's only event loop would prevent Broker polling and native close
handling. Changing that existing signature/behavior is not part of this contract.
The single-threaded Map scenario needs these approved additive calls:

| Approved signature | Result |
| --- | --- |
| `runtime.ipc_poll(timeoutMs: Int) -> Int` | After `ipc_listen`: 1 validated Observation, 0 idle, negative status for external failure |
| `runtime.ipc_message() -> String` | Last successfully polled IPC JSON object, including `type`, without newline |

Use the existing socket, exact schema, 64 KiB bound and one-way at-most-once
semantics. Each poll invalidates its message snapshot. Empty connection probes
are discarded; malformed frames or partial EOF discard only the offending
connection and return -3. Retain partial bytes between polls, enforcing the
existing five-second partial-message inactivity timeout across calls. A polling
timeout is idle result 0 and never extends that inactivity deadline by itself.
Do not mix `ipc_poll` and `ipc_receive` on one Runtime; this is a programming error.
No acknowledgement, new wire message, extra listener or automatic resend is added.
The timeout accepts `0..1000` milliseconds. An argument outside that range,
polling before `ipc_listen`, or calling `ipc_message` without a successful
current poll produces a RuntimeError. The tactical system test checks recovery
from an invalid IPC frame followed by a valid Analyzer observation.

### Decision and verification record

See [`02-open-questions.md`](../docs/ai-context/02-open-questions.md#runtime).
The design baseline is approved by the project coordinator; the following
integration checks remain necessary to demonstrate working behavior:

| Area | Implementation / verification responsibility |
| --- | --- |
| Sensor surface and conventions | Runtime, Analyzer and architecture: snapshot getters vs #127 representation; provider configuration, calibration, age/skew |
| Scalar Float at VM ↔ Runtime | Compiler and VM with Runtime: value conversions, result kinds, existing v1/v2 regression |
| Status and polling model | VM, Runtime and Map: negative statuses, deadlines, additive IPC polling and getter validity |
| Broker behavior | Broker/Target Service, Runtime and Map: line limit, transport validation, no ACK/retry, explicit reconnect policy |
| WM lifecycle and drawing | WM, Map and Runtime: event subscription, Int geometry, bounded failure/cleanup, native close and Activity compatibility |
| #127 data bridge | Compiler, VM, Analyzer, Map and Runtime: recoverable domain validation, exact field sets, generated String reclamation |
| Required scalar math | Compiler, Runtime, Analyzer and Map: minimal sin/cos and pixel rounding/conversion approach |

Decision authority: the project coordinator approved the minimal #128 contract
without requiring additional participant reviews (see issue #128). This does not
certify that polling, calibration, resource bounds or final Map E2E already pass.
Threads, generic files/networking, Activity callbacks, WebView, multiple windows,
camera schema changes and a general exception system are outside this proposal.

## Open questions

### Minimal String data helpers (#127, approved)

**Approved 19 November 2026:** the project coordinator accepted the nine
implemented Compiler/Runtime helpers from #132 and the two status-returning
schema validators from #167 (see #127). Tests include `runtime_data_helpers`
and `data_tc_e2e`. No additional individual owner sign-offs are required.
Selection rationale and source examples are in
[`language.md`](language.md#observation-and-target-data-access-127-approved).

| Approved signature | Result and concrete use |
| --- | --- |
| `json.arrayLength(source: String) -> Int` | Number of detector objects; `[]` gives 0 |
| `json.arrayObject(source: String, index: Int) -> String` | One flat detection object, zero-based index |
| `json.getInt(source: String, key: String) -> Int` | Exact i64 `id`, `timestamp` or `lastSeenAt` |
| `json.getFloat(source: String, key: String) -> Float` | Finite binary64 angle/distance, coordinates or confidence/probability |
| `json.getString(source: String, key: String) -> String` | Decoded `targetId` or `observerId` |
| `json.quote(value: String) -> String` | One JSON string token, including quotes and required escaping |
| `text.concat(left: String, right: String) -> String` | Concatenated text for an application-built JSON object |
| `text.fromInt(value: Int) -> String` | Base-10 i64 token without quotes, grouping or leading `+` |
| `text.fromFloat(value: Float) -> String` | Locale-independent finite JSON number token |

### Optional launch configuration fields

`json.hasKey(source: String, key: String) -> Bool`
validates the entire flat object with the same parser and size limit as the
typed getters. It returns true when the decoded, case-sensitive key exists and
false when it is missing. Malformed or unsupported JSON raises `RuntimeError`.

### Recoverable domain JSON validation (#127; approved and implemented)

**Approved and implemented:** these two additional Runtime functions are implemented
to let a single-threaded Map discard an invalid external payload without
terminating the VM. They use the existing Int/String CALL_RUNTIME ABI; the nine
existing getters and formatters are unchanged.

| Signature | Return |
| --- | --- |
| `json.validateObservation(source: String, ipc: Int) -> Int` | `1` if valid, `0` if malformed/invalid |
| `json.validateTarget(source: String) -> Int` | `1` if valid, `0` if malformed/invalid |

`ipc` is `1` for exactly seven fields (`type: "OBSERVATION"` plus the six
Observation fields from `spec/ipc.md`), or `0` for exactly the six Broker
Observation fields. Target requires exactly the five fields in
`spec/data-model.md`. Fields may appear in any order. Duplicate, missing
or extra keys, unknown `type`, unsupported/nested JSON values, bad UTF-8,
nonempty-ID violations, incorrect numeric types and out-of-range latitude
(-90..90), longitude (-180..180), confidence/probability (0..1), or a
timestamp/lastSeenAt outside signed i64 are invalid. Observation `targetId`
must contain only decimal digits; Target requires a nonempty `targetId`.

Both functions parse at most 65,536 UTF-8 bytes and return `0` for
malformed, unsupported or oversized *external content*, without logging
the payload or producing substitute values. They are pure and own no
state across calls. Incorrect *program arguments* (wrong Runtime kinds,
arity, or `ipc` other than `0`/`1`) remain `RuntimeError`. Allocation
failure and VM/runtime corruption are not converted to success statuses.

Only after validation returns `1` may the application call the existing
typed `json.get*` helpers on the same immutable payload. Otherwise it
drops the update and retains the previously accepted state. The legacy
getters remain fail-fast if called on unchecked data; no general `try`
syntax, new value kind, JSON DOM or schema-changing wire format is added.

Map validates returned Broker payloads with `json.validateTarget` and receives
validated Analyzer frames through the bounded IPC calls above.

#### Supported JSON subset

- Input must be valid UTF-8 JSON with exactly one root value; JSON whitespace
  around it is allowed. Trailing garbage, duplicate decoded keys, malformed
  escapes, unpaired surrogate escapes and invalid UTF-8 are rejected.
- Object readers accept a flat object of String and JSON number values only.
  Arrays are accepted only by `arrayLength`/`arrayObject`, and contain only
  those flat objects. Empty arrays are valid. Nested objects/arrays, booleans
  and null are outside this increment. The entire source is validated on each
  read, including unrequested fields or elements. Object key order is irrelevant.
- Keys are matched by decoded, case-sensitive content. For typed getters,
  missing keys and wrong field types are errors.
  These readers do not enforce domain field sets or ranges: `.tc` still owns
  schema/range validation according to `data-model.md` and `ipc.md`.
  The additional `json.validateObservation` and `json.validateTarget` calls
  enforce exact domain field sets and ranges before the typed getters; unchecked
  getters retain their fail-fast behavior.
- `getInt` accepts integer lexical tokens only, in signed i64 range. `17.0`,
  `17e0`, `"17"` and overflowing integers are errors. It does not pass through
  binary64, so `9007199254740993` remains exact. `-0` yields Int 0.
- `getFloat` accepts JSON number syntax (including integer/exponent tokens),
  converted directly to binary64 with round to nearest, ties to even.
  Overflow to a non-finite value is an error. Finite subnormals, signed zero
  and underflow to zero are allowed. This explicit JSON conversion does not
  introduce an implicit `.tc` Int-to-Float conversion.
- `arrayObject` returns an independent immutable String containing the selected
  object (original substring or equivalent compact JSON). Its lifetime does not
  depend on retaining the source. It is not a borrowed pointer or object handle.

#### Output and resource rules

- `quote` escapes quotes, backslashes and U+0000–U+001F, including CR/LF.
  It preserves decoded text and emits valid UTF-8 JSON without raw newlines.
  It is for **values**, never quoting an already serialized object. Strings
  constructed internally may contain controls; JSON encoding must escape them.
- `fromFloat` emits a shortest decimal that round-trips to the same binary64
  value, with `.` as the decimal separator; exponent notation is allowed.
  It never rounds coordinates to a fixed low number of decimal places.
  Both signed zeros are legal JSON numbers. Non-finite input is an error.
- All helpers are pure with respect to external services. They do no camera,
  IPC, network or WM I/O, and never add a newline. `runtime.ipc_send` remains
  responsible for the one transport newline. Application JSON assembly selects
  exactly six domain fields or those same six plus IPC `type: "OBSERVATION"`.
- Approved per-call bounds: 65,536 UTF-8 bytes per input/output String, excluding any
  transport newline, and at most 72 array elements (the detector marker range).
  Bounds are checked before allocation/concatenation; an escape-expanded
  `quote` result may exceed the bound even when its input fits.
  This does not enlarge any downstream transport's existing limit.
- No parser state, cached document handle or String storage is shared between
  independent VM executions. Results use the existing String runtime kind;
  numeric results use existing Int or Float kinds.

#### Errors and remaining implementation work

Wrong argument runtime kinds, malformed/unsupported JSON, missing/wrong-type
fields, numeric overflow, negative/out-of-range array indices, byte/element
limit violations and allocation failure produce a RuntimeError. Diagnostics
identify the helper and failing key/index or limit without logging the entire
payload. A declared call with a wrong argument type is rejected earlier by
Compiler; invalid bytecode is still checked by VM/Runtime.

The existing *legacy getter* RuntimeError path terminates execution with a
nonzero status. The two new validators return `0` for bad external JSON so
Map may skip it before calling getters. This does not make malformed IPC
frames recoverable in `runtime.ipc_receive()`; see #128. The existing
`runtime.ipc_send` still returns -1 on transport/framing failure.

Decision for #127 (19 November 2026): use the nine scalar String/JSON
helpers, plus the two domain validators. Generated String values use existing
VM/Runtime owned `std::string` values with RAII; no GC, new bytecode opcodes
or general exception syntax is authorized. The 65,536-byte and 72-element
per-call limits are accepted for this increment. This is a contract decision,
not a guarantee of bounded total live memory for a long-running Map.

See [`data-contract-review.md`](../docs/data-contract-review.md) for the
project approval decision and acceptance vectors. #128 owns device/time, networking and WM calls;
this section adds no signatures for those services and changes neither the
Camera String result nor the private detector protocol.

Not decided here; see `docs/ai-context/02-open-questions.md` → "Runtime":

- the remaining Runtime API surface (threads, IPC, location, orientation, networking, files, time,
  Activity lifecycle, WebView bridge, Window Manager access) — added incrementally, one concrete
  scenario at a time;
- how recoverable Runtime call errors are represented inside `.tc` programs beyond the initial failure-reporting behavior.
