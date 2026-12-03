# Sprint 5 demonstration and acceptance record (#150)

## Evidence baseline

This is an implementation-status report, not a declaration of full acceptance.
The verified source baseline is
[ea9a5d1](https://github.com/itmo-mobile-app/tac-os/commit/ea9a5d1b970a895823c633e2ea000106787b483a)
on 3 December 2026, after Compiler #177 and VM #178. All four push workflows
for that revision completed successfully:

- [Build (Compiler tests, C++ ASan/UBSan, CTest)](https://github.com/itmo-mobile-app/tac-os/actions/runs/47109268975)
- [Go (formatting, vet, race and Linux smoke)](https://github.com/itmo-mobile-app/tac-os/actions/runs/47109269211)
- [Server acceptance E2E](https://github.com/itmo-mobile-app/tac-os/actions/runs/47109268999)
- [Lint](https://github.com/itmo-mobile-app/tac-os/actions/runs/47109268959)

Key merged increments: [#171 DBMS](https://github.com/itmo-mobile-app/tac-os/pull/171),
[#172 system E2E](https://github.com/itmo-mobile-app/tac-os/pull/172),
[#173 WM](https://github.com/itmo-mobile-app/tac-os/pull/173),
[#174 vision Runtime](https://github.com/itmo-mobile-app/tac-os/pull/174),
[#175 Map](https://github.com/itmo-mobile-app/tac-os/pull/175),
[#176 Analyzer regressions](https://github.com/itmo-mobile-app/tac-os/pull/176),
[#177 Compiler](https://github.com/itmo-mobile-app/tac-os/pull/177),
[#178 VM](https://github.com/itmo-mobile-app/tac-os/pull/178),
[#179 Analyzer vision](https://github.com/itmo-mobile-app/tac-os/pull/179) and
[#180 Target Service recovery](https://github.com/itmo-mobile-app/tac-os/pull/180).

The latest integrated code revision is
[a57cc97](https://github.com/itmo-mobile-app/tac-os/commit/a57cc9792fc73159ff6b869afada6ccd26f3c2c9).
Both implementation PRs passed all four workflows before merge. The Analyzer
[Build](https://github.com/itmo-mobile-app/tac-os/actions/runs/47111807627)
includes the extended deterministic vision test; the Target Service
[Server acceptance E2E](https://github.com/itmo-mobile-app/tac-os/actions/runs/47114755048)
includes the new restart test.
On the combined revision, at the time of this update,
[Lint](https://github.com/itmo-mobile-app/tac-os/actions/runs/47117412245) and
[Server acceptance E2E](https://github.com/itmo-mobile-app/tac-os/actions/runs/47117412029)
have passed;
[Build](https://github.com/itmo-mobile-app/tac-os/actions/runs/47117412374) and
[Go](https://github.com/itmo-mobile-app/tac-os/actions/runs/47117412167)
were still running. These links provide the status of the combined run.
No new physical-device or real-provider execution is claimed by this report.
The bounded restart implementation is merged; the provider check remains open
in #142 and the general architecture limitations remain documented.

## Reproducible Linux runbook

### 1. Prepare and build

Use a clean Linux checkout, JDK 17, Go 1.22 or newer, CMake 3.20 or newer,
a C++17 toolchain and Python 3. Initial dependency installation may need
network access; the acceptance execution uses local sockets and no cloud key.
Use an isolated working directory and do not reset another session's DB file.

```sh
git rev-parse HEAD
(cd compiler && bash ./gradlew --no-daemon test installDist)
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DTACOS_SANITIZE=ON
cmake --build build --parallel
ctest --test-dir build --output-on-failure --no-tests=error
```

Record the revision, environment, commands, exit codes and test totals.

### 2. Run the integrated application (offline)

From the repository root:

```sh
bash tests/system-smoke/run-tactical-e2e.sh
```

This is the actual `.tc` application path, not Go Map. The runner compiles
Analyzer and Map using `tacc`, creates isolated temporary directories and
starts processes in dependency order: file-backed DBMS and Broker, Target
Service, a WM and Map VM for each client, then configured Analyzer VMs.
Runtime is linked into each VM; the camera helper is a private process.
The camera and pose providers are deterministic, not physical measurements.

Expected evidence: local rendering before a server update; two independent
observers; increasing and then decaying probability on both clients; matching
SQL rows before/after DBMS restart; retained Map state and graceful window
closure after Broker disconnect. The runner cleans up child processes and
sockets. See [system test details](../../tests/system-smoke/README.md).

For explicit storage regression:

```sh
(cd tests/system-smoke && go test -mod=readonly -tags server_e2e -race \
  -count=1 -timeout 5m -v -run '^Test(ServerE2E|DBMSRestartE2E|TargetServiceRestartE2E)$' .)
```

The new restart test restores evidence from a compatible DBMS snapshot,
checks original normalized timestamps and rejects replayed observations.
For an old six-column observations table, keep the old snapshot intact and
use a separate new file or an explicitly designed migration. Startup rejects
incompatible schemas; no silent reset is provided. Recovery is bounded by the
DBMS response limit and is not an exactly-once or automatic reconnect guarantee.
See [the restart policy](../../target-service/README.md).

### 3. Native display

Use Linux with SDL2 development files and an X11 desktop or the documented
virtual X11 dependencies. Build the actual WM backend and Target Service:

```sh
(cd window-manager && go build -tags sdl -o ../build/wm-sdl ./cmd/wm-server)
(cd target-service && go build -o ../build/target-service .)
python3 tests/map-tc/run-native-client.py --build build \
  --wm build/wm-sdl --target-service build/target-service \
  --output /tmp/map-tc-native
```

Follow the isolation and X11 prerequisites in
[Map CLIENT.md](../../app/map/tc/CLIENT.md). The script starts the real
application processes with synthetic input, verifies local and network
updates, captures native frames, stops Broker and closes the window.
The earlier recorded screenshots and test results are in
[map-tc-client](map-tc-client/README.md). They are not new captures for this report.

### 4. Separate real vision demonstration

The cloud call is the recorded NFR-1/C-8 exception. Use an authorized,
non-confidential positive image and a negative fixture. Do not commit the key,
private images or raw provider output. Supply `OPENROUTER_API_KEY` in the
operator's local environment; upload requires explicit consent.

The following isolated manual check invokes the actual configured Analyzer,
not the standalone vision fixture. It deliberately uses an empty synthetic
marker frame and fixed device inputs, so it checks the real provider call
without generating artificial Observation records or requiring a Map process.
The full offline app and native display remain separate demonstrations above.
Run from the repository root in a shell with the local key already set.

```sh
(cd tools/openrouter-vision && go build -o ../../build/openrouter-vision .)
compiler/build/install/tacc/bin/tacc app/analyzer/tc/observation.tc build/analyzer.bc
work=$(mktemp -d /tmp/tac-vision-XXXXXX)
trap 'rm -rf "$work"' EXIT
python3 - "$work" "$PWD" <<'PY'
import json
from pathlib import Path
import sys

work, root = map(Path, sys.argv[1:])
config = {
    "ipcSocket": str(work / "unused.sock"),
    "cameraHelper": str(root / "build/runtime/tests/camera/marker-detect"),
    "cameraFakeMode": "empty",
    "position": {"latitude": 59.95, "longitude": 30.311},
    "heading": 0.0,
    "app": {"observerId": "vision-check"},
}
(work / "analyzer.json").write_text(json.dumps(config), encoding="utf-8")
PY
export TACOS_VISION_HELPER="$PWD/build/openrouter-vision"
TACOS_VISION_ALLOW_UPLOAD=1 TACOS_VISION_IMAGE="${APPROVED_POSITIVE_IMAGE:?set permitted image}" \
  build/vm/tacvm build/analyzer.bc --config "$work/analyzer.json"
TACOS_VISION_ALLOW_UPLOAD=1 \
  TACOS_VISION_IMAGE="$PWD/tools/openrouter-vision/testdata/photos/N1.webp" \
  build/vm/tacvm build/analyzer.bc --config "$work/analyzer.json"
```

Record the date, model and approved fixture IDs with the normalized results.
Expected: `analyzer-sent 0` followed by `analyzer-vision present` for the
positive and `analyzer-vision absent` for the negative. A provider failure
reports `analyzer-vision-unavailable`, not absence of a person.
The deterministic `analyzer_tc_live_e2e` verifies this status path, consent
and independence from ArUco IPC, but not actual recognition accuracy.
No measured real-provider result for this revision is claimed. See
[the vision procedure](../vision/openrouter-integration.md).

## Functional requirements

Status: **Verified** means covered by an identified automated or recorded
integration scenario within its stated limits; **Partial** means evidence
covers only part of the requirement; **Open** means no implementation
evidence for the requirement. Synthetic inputs do not prove field accuracy.

| ID | Status | Evidence and limitations |
| --- | --- | --- |
| FR-1 | Partial | `camera_helper_contract`, `camera_runtime_contract`; physical camera/OpenCV acceptance separate. |
| FR-2 | Partial | #174/#179, `vision_tc_e2e`, `analyzer_tc_live_e2e`; real-model result and frame alignment not verified. |
| FR-3 | Partial | Detector geometry and contract tests; field calibration remains open. |
| FR-4 | Partial | `device_vm_e2e`, #176; fixed device sources, not verified live GPS/heading. |
| FR-5 | Verified | `analyzer_tc_observation_e2e`, `analyzer_tc_live_e2e`; geometric confidence is heuristic. |
| FR-6 | Verified | `map_tc_client_e2e`, native report; own-team classification and colors. |
| FR-7 | Verified | `analyzer_tc_ipc_e2e`, `tactical_system_e2e`; at-most-once, no delivery guarantee on disconnect. |
| FR-8 | Verified | `map_tc_client_e2e`, `tactical_system_e2e`; local rendering before Broker write. |
| FR-9 | Verified | `map_tc_client_e2e`; real six-field Observation publication. |
| FR-10 | Verified | `tactical_system_e2e`; real Broker and Target Service updates. |
| FR-11 | Verified | `map_tc_client_e2e`, native report; labels, probability, age, bounded visible area. |
| FR-12 | Open | Own device position is read by Analyzer, but separate own-position Map display is not verified. |
| FR-13 | Partial | #175 retains state and displays stale on Broker failure; silent service, reconnect and replay remain open. |
| FR-14 | Verified | Broker Go tests and `TestServerE2E`; finite test fan-out, not unlimited load. |
| FR-15 | Verified | Aggregation tests, `TestServerE2E`, `tactical_system_e2e`. |
| FR-16 | Verified | Independent-observer, duplicate, decay and expiry tests; calibration not measured. |
| FR-17 | Verified | Real DBMS client and E2E; fail-stop on write error, no atomic multi-statement update. |
| FR-18 | Verified | `TestDBMSRestartE2E`, `TestTargetServiceRestartE2E`; rows survive restart and bounded service recovery is checked; no migration guarantee. |
| FR-19 | Verified | Compiler test suite, `vm_instructions`, `vm_data_e2e`, both application E2Es. |
| FR-20 | Verified | IPC, device, Broker, camera, window and vision Runtime contract tests. |
| FR-21 | Partial | #173/#175 native CREATE/SHOW/close; general input and multiple windows not established. |
| FR-22 | Partial | Reviewed [minimal Activity contract](../../spec/activity-lifecycle.md), #173; not a full Activity framework. |

## Instructor constraints

| ID | Status | Evidence and limitations |
| --- | --- | --- |
| C-1 | Verified | Actual Analyzer and Map are `.tc`, not the Go regression Map. |
| C-2 | Verified | Kotlin/ANTLR4 custom compiler and custom bytecode; #177. |
| C-3 | Verified | C++ custom interpreter and bytecode/error tests; #178. |
| C-4 | Partial | IPC and independent host-driven VM contexts exist; no general `.tc` thread API. |
| C-5 | Partial | Own WM, minimum window lifecycle and close; full Activity navigation absent. |
| C-6 | Verified | Own Go SQL parser, executor, framed server and file persistence. |
| C-7 | Verified | Own Go pub/sub Broker with actual IPC/network integration. |
| C-8 | Verified within exception | Own central components; external vision is the recorded demo-only exception. |
| C-9 | Partial | Two-client working `.tc` application E2E; field inputs, own position and real AI acceptance open. |
| C-10 | Verified | Linux CI and recorded native Linux verification. |
| C-11 | Verified within scope | Kotlin/ANTLR4 compiler, C++17 VM/Runtime, Go other production components; Python is test/asset tooling. OpenCV approval remains open. |
| C-12 | Verified | #175 team colors and real aggregation/decay in #172. |
| C-13 | Partial | #174/#179 still-image API and actual Analyzer with deterministic helper; approved real-provider result required. |

## Non-functional requirements and remaining risks

NFR-1: the offline deterministic system test needs no internet; the authorized
cloud demo is a separate exception. NFR-2/NFR-3: local-first order and bounded
delivery are tested, but the one-second/few-second real-device latency targets
have not been measured. NFR-4/NFR-7: custom platform and required implementation
languages are represented by the checked-in source. NFR-5: Linux is the
verification platform. NFR-6: Broker disconnect does not crash Map in the tested
scenario; general recovery is not guaranteed. NFR-8: all four baseline workflows
are green.

Other open boundaries: live frame consent/alignment, physical sensor calibration,
general thread/exception and WebView APIs, long-running memory/load budgets,
reconnection and offline replay, legacy-schema migration and general history
cleanup beyond the bounded #180 recovery, and game rules. Do not imply that closing an implementation
issue resolves those broader requirements.

## Architecture and final sign-off

The [six viewpoints](../architecture/README.md) and
[ontology](../architecture/ontology.md) distinguish physical players/markers,
measurements, reported Observation values, derived Target state, component
responsibilities, OS processes and build artifacts. The process diagram shows
the offline Linux topology; the authorized still-image cloud helper is
documented as a separate optional path. The code view illustrates synchronous
call/return inside one VM, not network message delivery.

For final system sign-off (#126), record:

- final integrated commit and successful CI links;
- operator-run Linux scenario and native evidence (or stated limitations);
- authorized real vision positive/negative result with date and model;
- #142 real-provider acceptance, unfulfilled criteria and coordinator decisions.

The documentation task #150 records the implementation evidence and explicit
limitations; it does not certify unresolved functional requirements.

A green baseline CI and these documents are not substitutes for those final
acceptance results.
