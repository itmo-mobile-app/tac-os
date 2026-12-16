# .tc Map client verification (#143)

Verified on 3 December 2026 in Debian 12 Linux/arm64, with Go 1.22.12,
OpenJDK 17.0.21, GCC 12.2, CMake 3.25.1 and SDL2 2.26.5. C++ VM/Runtime
were built with ASan/UBSan; the Go integration checks use `-race`.
External container networking was disconnected before building/running the
Linux scenarios. Broker TCP and Runtime/WM Unix sockets remain real local
transports. Camera data is synthetic.

This is a historical record of the #143 run, before #187: targets still had
marker numbers and an own team number. The current `tests/map-tc/run-native-client.py`
uses `teamColor` and the fake vision helper; it was not rerun for these images.

## Source and dependency

The initial integration used PR #172 revision `482fda21cd1e47fadabb499f10e4dfcc9f0f3c8b`.
Before delivery, the branch was advanced to its revision
`a9888f26ea2ace39c71c51afdf94e564478e66ff`; that refresh added DBMS tests/docs
without changing Compiler, VM, Runtime, WM or Analyzer production code.
Map/client integration was rechecked after the refresh. The #143 patch contains
only the Map/application/test/documentation additions over #172, not its platform
implementation. The dependency must be present before applying this patch.

## Automated checks

- Compiler `installDist test`: 79 tests passed, zero failures.
- `map_tc_client_e2e`: passed with actual Analyzer and Map bytecode in separate
  VMs, real Broker and production WM/headless server/renderer.
- It verifies six-field publications, local-first rendering, team affiliation,
  probability and age labels, advancing age without messages, malformed IPC and
  Target recovery, canonical bounded state with whitespace-heavy valid payloads,
  older-update rejection, retained state/stale indication, initial Broker failure,
  and native-close injection while an IPC peer holds a partial frame.
- `tactical_system_e2e`: passed with two real Analyzer/Map pairs, real Target
  Service, Broker and file-backed DBMS; aggregation/decay, persistence and close
  after disconnect remained working.
- The 12-case fixed-screen `map_tc_window_e2e` and the projection test passed.
- The other CTest run passed 43/44 checks, including old Go Map/WM/Broker,
  Runtime IPC, data helpers, Analyzer, device, VM contexts and DBMS checks.
  The existing `vm_instructions` exceeded its unchanged 60-second timeout.
  Direct execution of that same test file without CTest's time limit passed
  **24/24 tests in 105.848 seconds**. A completely green full CTest is not claimed.
- Changed Go code passed `gofmt` and `go vet -tags server_e2e ./...`.
  Markdownlint, Python syntax checks and `git diff --check` passed.

Commands for reproducing checks are in
[`app/map/tc/CLIENT.md`](../../../app/map/tc/CLIENT.md).
The new acceptance test is registered in Linux CTest and is therefore run by
Build CI; no remote CI result is asserted for these unpublished changes.

## Actual SDL2/X11 evidence

These images were captured from the real SDL2 window under Xvfb/Openbox,
using `tests/map-tc/run-native-client.py`. They are not Go Map preview output.
The script also checks one retained X11 window ID, Alt+F4 -> VM exit 0,
WM survival, and IPC/WM socket cleanup. Details are in
[`native-result.json`](native-result.json).

1. Actual `.tc` Analyzer -> Runtime IPC -> `.tc` Map. Target Service has not
   started, so the blue-ring local targets precede any server answer:

   ![Local observations on the native SDL2 window](local.png)

2. The real Target Service/DBMS chain consumes controlled Observations from
   Broker and publishes targets 7, 17 and 23. Own team is 0: marker 7 is green;
   17 and 23 are red. All three are presented in the same window, with different
   opacities and `P`/age labels:

   ![Aggregated Targets on the native SDL2 window](network.png)

3. Broker is stopped; accepted targets remain and their age increases. The
   visible banner explains that this is stale, last-known state:

   ![Retained Targets after Broker disconnect](stale.png)

The native script initially runs the real Analyzer with the existing camera
fake mode. For the later calibrated three-marker screenshot it publishes
explicit six-field Observation fixtures; all resulting Targets are calculated
by the real Target Service, not injected directly into the renderer. The
separate system E2E verifies the continuous Analyzer-to-server path.

Live camera recognition, OpenRouter, general reconnect/offline replay and
elimination rules are not acceptance claims for this Map increment.
