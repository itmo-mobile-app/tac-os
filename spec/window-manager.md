# Window Manager

**Status:** Prototype

**Scope:** Linux, one Tactical Map window

## 1. Purpose

The Window Manager (WM) is a standalone process responsible for creating, displaying, and closing application windows. Runtime communicates with WM through a local IPC protocol.

The initial use case is a single Tactical Map window. The prototype does not implement a general application lifecycle or multi-window management.

## 2. Process model and transport

WM runs as a separate Linux process. Runtime uses Unix-domain sockets to communicate with it.

The prototype uses two socket connections:

- **Command socket** — receives commands from Runtime or a test client.

- **Event socket** — delivers window events to subscribed clients.

The default socket paths are:

- `/tmp/tacos-wm.sock` — commands.

- `/tmp/tacos-wm-events.sock` — events.

Socket paths are configurable through the server configuration. The server restricts socket permissions to the owning user (`0600`).

The `wm-server` CLI accepts `-socket PATH` for commands and `-events PATH` for events.
Concurrent WM instances require separate path pairs. Startup reports a bind error for an
occupied endpoint, including a command and event path that refer to the same socket.

Command messages and event messages use newline-delimited JSON (one JSON object per line). Each command connection handles one request and returns one response. Event clients subscribe through the event socket and receive an initial subscription response before events are delivered.

## 3. Command protocol

A command request contains the following fields:

| Field | Type | Description |
| --- | --- | --- |
| `command` | string | Command to execute. |
| `window_id` | string | Window identifier. Defaults to `map` when omitted. |
| `preview_lease` | positive int64 | Required by `RELEASE_PREVIEW`. Use the lease returned by the matching surface acquisition. |
| `enabled` | boolean | Required by `SET_TEXT_INPUT`. |
| `title` | string | Window title. Defaults to `Tactical Map` when omitted. |
| `width` | integer | Window width for `CREATE` (default `960`); image width for `DRAW_IMAGE`. |
| `height` | integer | Window height for `CREATE` (default `640`); image height for `DRAW_IMAGE`. |
| `image_path` | string | Path to the image file used by `DRAW_IMAGE`. |
| `x` | integer | Horizontal coordinate for drawing operations. |
| `y` | integer | Vertical coordinate for drawing operations. |
| `radius` | integer | Circle radius in pixels for `DRAW_CIRCLE`. |
| `color` | object | RGBA color with integer `r`, `g`, `b`, and `a` components in the range 0–255. Used by `BEGIN_FRAME` and `DRAW_CIRCLE`. |

`title` is used by `CREATE`; `width` and `height` are used by both `CREATE` and `DRAW_IMAGE`.

### Commands

- **`CREATE`** — creates a window and associates it with a window ID. The initial Map window uses a drawing area of `960 × 640` pixels and the title `Tactical Map`. The window uses native window decorations and a close control. WM chooses its position.

- **`SHOW`** — displays an existing window.
- **`ENABLE_POINTER_EVENTS`** — enables clicks, vertical scrolling and primary-button drags for the current
  window. It requires a created window and one connected event subscriber.
  If supplied, `window_id` must match. Only that subscriber receives pointer events.
  A new window or a replacement subscriber must opt in again.
- **`SET_TEXT_INPUT`** — switches committed text and editing keys on or off
  for the sole event subscriber of the current window. An explicit
  `window_id` must match. Text input starts disabled, pauses during native
  video preview, and ends when the subscriber disconnects or the window closes.
- **`PREVIEW_SURFACE`** — returns the native X11 identifier of the currently
  created window for local video display. If supplied, `window_id` must match
  that window. The sole Runtime event subscriber at the time of acquisition
  owns the preview until release. Acquire once before or after `SHOW`. While
  held, a native close sends `window_close` once. WM keeps the native surface
  alive until the sink stops and releases it. If the owning event connection
  disconnects, the WM event loop closes the abandoned window. A missing
  window or a backend without an X11 window (including headless and native
  Wayland) returns `ok: false` with a message. XWayland works with SDL's X11 driver.
- **`RELEASE_PREVIEW`** — called after the video sink stops using the XID.
  Each acquisition has its own lease, including reacquisition of the same
  native window. A missing or mismatched lease returns `ok: false` and leaves
  the current surface and any pending close untouched.
  The window stays open after an ordinary release. If a native close was pending,
  WM destroys the window before acknowledging. `CLOSE` and `QUIT` return
  an error while a surface is held. Other windows retain their normal lifecycle.
- **`BEGIN_FRAME`** — starts a new drawing frame and fills the drawing buffer with the specified `color`.
- **`DRAW_IMAGE`** — draws the image at `image_path` at position (`x`, `y`), scaled to `width × height` pixels. Drawing is clipped to the window bounds.
- **`DRAW_CIRCLE`** — draws a filled circle centered at (`x`, `y`) with the specified `radius` and RGBA `color`. Drawing is clipped to the window bounds.
- **`PRESENT`** — presents the completed drawing frame in the window.

- **`CLOSE`** — closes the specified window and releases its resources.

- **`QUIT`** — closes the current window, if any, and requests WM shutdown.
Drawing commands require an existing window. A frame is prepared with
`BEGIN_FRAME`, followed by zero or more `DRAW_IMAGE` and `DRAW_CIRCLE`
commands, and completed with `PRESENT`. RGBA colors use 8-bit components
in the range 0–255. Drawing operations are clipped to the window bounds.

The prototype supports one window at a time. It does not define multi-window behavior.

### Command responses

A response contains:

| Field | Type | Description |
| --- | --- | --- |
| `x11_window` | positive int64 | Present only on a successful `PREVIEW_SURFACE` response. The video sink must use the same X11 display as WM. |
| `preview_lease` | positive int64 | Present only on a successful `PREVIEW_SURFACE` response. Identifies this acquisition independently of its X11 identifier. |
| `ok` | boolean | Indicates whether the operation succeeded. |
| `message` | string | Result information or an error description. |
| `event` | string | Event name when the response carries an event; otherwise omitted or empty. |
| `x`, `y` | integer | Current logical position on every pointer event, including zero. |
| `dx` | integer | Signed horizontal displacement on `pointer_drag`, including zero. |
| `dy` | integer | Signed vertical displacement on `pointer_drag` (including zero) or a single signed step on `pointer_wheel`. |
| `text` | string | Committed single-line UTF-8 input on `text_input`. |
| `key` | string | Editing key name on `key_press`. |
| `window_id` | string | Associated window identifier when applicable. |

Clients must check `ok` and handle unsuccessful responses.

## 4. Window events

Clients subscribe through the event socket to receive notifications independently of command responses.

The prototype supports the following events:

- **`window_close`** — emitted when the user requests that the window be closed using its native close control.
- **`pointer_click`** — a primary-button press and release in the drawing area
  after opt-in. The release position uses logical `CREATE` coordinates with
  the origin at the upper left.
- **`pointer_wheel`** — one vertical scroll event at the cursor. The direction
  accounts for SDL's flipped-wheel flag. Up gives `dy = 1` and down gives
  `dy = -1`. Horizontal scrolling alone produces no event.
- **`pointer_drag`** — the primary button moved more than three logical pixels
  from its press position (Euclidean distance). This suppresses the click on
  release, even if the pointer returns to the press position. Displacements
  start at the press position, then refer to the last reported point. Right
  and down are positive. WM combines consecutive movements in one poll into
  their total displacement and final position, preserving gesture boundaries.
- **`text_input`** — committed text from SDL while editing is enabled.
  Ctrl+V pastes a single line of up to 4096 UTF-8 bytes. Control characters,
  invalid UTF-8 or an oversized paste cause the entire input to be discarded.
  WM sends at most 2048 bytes per event, splitting at Unicode character boundaries.
- **`key_press`** — one of `backspace`, `delete`, `left`, `right`, `home`,
  `end`, `tab`, `shift_tab`, `enter`, `escape` or `select_all` (Ctrl+A).
  Applications implement field navigation, editing and selection.

All pointer events require opt-in and use the same logical coordinates.
Black margins, native decorations and a preview lease produce no pointer
events. Leaving the drawing area or losing focus cancels a held gesture.
Hover produces no events. While text input is enabled, clicks remain available
and WM suppresses scrolling and dragging.

The event identifies the associated window through `window_id`. The Map process can use this notification to perform its own shutdown or terminate.

The graphical WM creates a resizable window. The desktop supplies its title
bar and handles maximize and restore. A maximized window fills the work area
with its title bar visible. **F11** toggles desktop fullscreen with the title
bar hidden. **Esc** leaves fullscreen outside text-input mode. In text-input
mode the application receives `escape` and F11 still toggles fullscreen. The drawing dimensions from
`CREATE` remain the logical coordinate space. When the window size changes,
WM centers the last `PRESENT` frame and fits it uniformly to the drawable,
filling the margins with black. Image destinations are logical rectangles.
On a high-density or enlarged drawable the graphical backend samples the
source image at the output resolution. Coordinates for pointer events and overlays
use the same logical viewport. During a native preview lease the video sink owns the drawable.
Switching modes preserves the window ID and sends no input, resize or close
event to Runtime.

## 5. Graphics backend

The graphics backend is an implementation detail of WM. It is responsible for native window creation, display, closure, and polling native window events.

WM separates the backend interface from the command protocol so that command handling does not depend directly on a specific graphics implementation.

The prototype includes a headless backend for non-graphical protocol development and testing, as well as an SDL backend for graphical operation where SDL support is enabled.

## 6. Limitations and out-of-scope functionality

The prototype intentionally excludes:

- multiple simultaneous windows;

- Activity lifecycle management;

- WebView integration;

- general mouse motion and keyboard event forwarding;

- application-requested resizing and resize events;

- remote or network-based IPC.

The protocol is an initial integration contract and may require alignment with the project's established Runtime IPC conventions before it is treated as a stable public interface.

## 7. Shutdown and resource management

`CLOSE` releases window resources. `QUIT` requests process shutdown and closes
the current window. Release an acquired preview surface before either command.

WM should clean up its socket resources when it exits. Clients should not assume that a command succeeded until they receive a successful response.

## 8. Map integration evidence

`docs/testing/map-wm.md` records the real Map CLI to WM headless E2E command and an actual Linux
SDL2/X11 run against #80. The Map sends a complete hidden frame before SHOW. For
an ordinary Map window, native close destroys the window before `window_close`
is delivered. Video preview uses the deferred close described in Section 3.
The Map owner confirmed that the final frame and command fields had been
discussed with and approved by the WM owner; the source of that confirmation is recorded in the
integration report.

## 9. Runtime integration from .tc

Issue #136 connects `.tc` programs to the existing WM protocol through
Compiler, VM and Runtime. The function signatures and client lifecycle
are documented in `spec/runtime-api.md`, under "Window API: one Map window".
The new Runtime-facing contract is pending Runtime owner review.

Rendering remains in WM. Runtime sends the existing commands and consumes
events; this integration adds no WebView or GUI implementation to Runtime.

The headless integration test is registered as `map_runtime_wm_e2e`.
It checks the rendered background and one Target, native-close event
delivery, explicit closure, a second application launch, and socket-path
cleanup after WM shutdown.

Run it together with the existing integration checks from the repository root:

```sh
ctest --test-dir build --output-on-failure \
  -R '^(runtime_unit|map_wm_e2e|map_broker_wm_e2e|map_runtime_wm_e2e)$'
```

The build must contain the compiled `.tc` scenario and
`window_runtime_runner`. These checks validate the headless path;
they do not establish a new SDL graphical-run result.
