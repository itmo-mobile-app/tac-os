# Window Manager Activity Lifecycle Verification (#146)

## Scope

Verification of the existing .tc Tactical Map window lifecycle,
native close events, repeated launches, WM failures, and cleanup.
No multi-Activity framework or WebView was introduced.

## Headless integration

The following CTest checks passed on Linux:

- map_wm_e2e
- map_broker_wm_e2e
- map_runtime_wm_e2e
- map_tc_window_e2e
- map_runtime_wm_failures_e2e

Result: 5/5 passed.

The new negative regression test verifies:

- unavailable WM;
- missing event subscription acknowledgement;
- missing WM command response.

All three cases terminate with an expected Runtime error
without hanging.

## Native SDL2 verification

The real .tc Map was launched twice against the same running
SDL2 Window Manager.

Both runs displayed the map and Target, received the native
window_close event, and exited with code 0.

The Window Manager remained running between launches.

The selected SDL2 video driver was not recorded, so this result
does not independently establish a Wayland-specific test.

## WM termination during Map execution

WM was stopped while the .tc Map was running.

Observed result:

    17
    target-visible
    map-ready
    tacvm: WM event socket disconnected
    Map exit code: 1

The application reported the disconnect and terminated without
hanging. The WM process was no longer running, and both
/tmp/tacos-wm.sock and /tmp/tacos-wm-events.sock were removed.

## Reproduction

Build:

    (cd compiler && ./gradlew installDist)
    cmake -S . -B build
    cmake --build build --parallel

Run Window Manager regression tests:

    ctest --test-dir build -R '^(map_wm_e2e|map_broker_wm_e2e|map_runtime_wm_e2e|map_tc_window_e2e|map_runtime_wm_failures_e2e)$' --output-on-failure

For the native SDL2 run, start wm-server from app/map/tc
and execute build/vm/tacvm with build/tests/map-tc/map.bc
from the repository root.

## Contracts

- spec/activity-lifecycle.md
- spec/window-manager.md
- spec/runtime-api.md

Runtime owner review is required before acceptance.
