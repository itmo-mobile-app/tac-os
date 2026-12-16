# Linux system smoke-test

## Tactical App system acceptance (#149)

From the repository root on Linux, with JDK 17, Go 1.22+, CMake 3.20+, a C/C++
toolchain and Python 3 installed, run:

```sh
bash tests/system-smoke/run-tactical-e2e.sh
```

The command builds the compiler and VM, uses `tacc` to compile the checked-in
Analyzer and Map, and launches two independent pairs of `tacvm` processes.
Each pair has its own IPC listener and headless Window Manager. The Runtime's
device provider supplies fixed poses. A deterministic vision helper
(`tests/vision/fake_helper.py`) answers `present` with one person box and a red
bracelet, so the FR-2 gate lets the Observations through without network access
or credentials. Both Maps (team blue) connect to the same Broker, Target Service
and file-backed DBMS. Target Service merges the two red observations, made less
than a meter apart, into one target with the server-assigned `targetId`. The same test runs in the Linux Build workflow through
CTest as `tactical_system_e2e`.

The runner observes the Broker and the accepted draw commands from the headless
WM. It verifies local rendering before the server update, increasing marker
opacity after the second observer and decreasing opacity on a timer with the
same `lastSeenAt`. It reads both observations and the aggregated target via SQL
before and after restarting the DBMS on the same file. It stops Broker and
checks that both `.tc` Maps retain their markers, indicate the disconnection,
and handle a window-close event. Failures include child logs. All sockets,
processes and temporary DBMS data belong to the run.

### Manual vision verification

The public CI scenario runs offline with the fake vision helper. For the
separate provider check, use a permitted image or the approved fixtures in
the [vision instructions](../../tools/openrouter-vision/README.md#running-one-consented-image).
Set `OPENROUTER_API_KEY` and `OPENROUTER_MODEL` locally. Record the fixture ID,
model and result status in the demonstration evidence. This verifies model
inference through the existing standalone CLI. Camera-to-model integration
is tracked in [#141](https://github.com/itmo-mobile-app/tac-os/issues/141).

## Platform smoke-test

Black-box verification for issue #100. The runner builds and starts the existing
Broker, Target Service, Go Map demo, and production Window Manager with its
headless backend. It does not change their implementation or public contracts.

## Run

From the repository root, with Linux and Go 1.22+ already installed and `go` on
`PATH`:

```sh
(cd tests/system-smoke && GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go run -mod=readonly .)
```

The checkout includes the map PNG and metadata. No camera, OpenCV, SDL development
libraries, display server, Docker server, or internet connection is needed.
macOS is supported for development; release verification targets Linux.

The runner builds native executables in its own temporary directory. Child builds
disable module downloads, checksum-server access, automatic toolchain downloads,
cgo, workspace overrides, and inherited cross-compilation settings. The Go
toolchain must be installed before running the command. The launcher uses the
local Window Manager module through `go.mod`'s `replace` directive; SDL packages
are not imported into the headless executable.

An expected successful run prints:

```text
Resources: /tmp/tac-smoke-<unique suffix>
PASS build components (offline, headless)
PASS Broker -> Target Service (matching Observation receipt)
PASS Map -> headless Window Manager (frame, markers, CLOSE, reuse)
PASS unavailable Broker
PASS cleanup
```

Exit code `0` means all scenarios and cleanup passed. A failed scenario, deadline,
or cleanup failure produces `FAIL:` and a nonzero exit code. Invalid runner
arguments produce exit code `2`; `go run` itself may report that child exit status
through its own exit code.

## What is checked

Two independent chains exercise the functionality currently available:

```text
runner -> TCP Broker -> Target Service
Go Map demo -> Unix sockets -> production Window Manager/headless
```

### Observation delivery

The runner waits for its Broker's listening message and for Target Service's
subscription message, then publishes a six-field `Observation` from
`spec/data-model.md` with a unique per-run `observerId`, and waits for Target
Service's `observation processed` log message. This is evidence that the actual
service accepted and processed the observation, rather than merely evidence
that the publisher wrote to a TCP socket.

Broker has no subscription acknowledgement. Commands on different connections
can race, so the runner repeats the same synthetic publication until matching
receipt or the deadline. This does not test exactly-once delivery, deduplication,
target aggregation, probability decay, or database persistence.

### Map and Window Manager

The actual Map executable loads `app/map/assets/test-map.json` and sends drawing
commands to the actual WM server and headless renderer. The runner checks the
Map's `Map shown.` message, three visible targets, one outside target, and
probabilities of 90%, 55%, and 20%. `Map shown.` is printed only after successful
responses to the frame commands and `SHOW`.

After `SIGINT`, Map must exit successfully. A subsequent `SHOW` request must fail
with the WM's no-window response, and a new `CREATE`/`CLOSE` sequence must succeed.
This checks window release and confirms that Map did not stop WM. Finally, `QUIT`
stops WM and its socket paths must disappear.

Map currently displays hardcoded demonstration targets. It does not subscribe to
Broker or display the observation published by this runner. This smoke-test does
not claim a complete Analyzer-to-map application flow, native GUI verification,
or pixel-level rendering verification. The existing Map/WM E2E covers detailed
rendering separately; see `docs/testing/map-wm.md`.

### Unavailable Broker

The runner reserves a local TCP port without listening on it and starts a real
Target Service against that address. The service must exit with a positive
failure code and a `connect to Broker` diagnostic. This expected component failure
counts as a successful negative scenario.

## Isolation and cleanup

Each invocation creates a private, short `/tmp/tac-smoke-*` directory for its
binaries and two Unix sockets. Broker receives an ephemeral port selected for
that run. Its CLI rejects port `0`, so there is a brief release-to-bind window;
the runner retries up to five confirmed address-in-use failures. Repeated and
concurrent invocations do not share fixed port or socket names.

The stock WM CLI only exposes its command socket path. The small launcher in
`cmd/wm-headless` instead passes both private paths to the existing
`server.Server` with `headless.New()`. It changes startup configuration only and
does not replace the server, protocol, or renderer.

The runner handles `SIGINT` and `SIGTERM`, and cleanup runs after success, failure,
or cancellation. Services are stopped in reverse startup order, so Map can
release its window while WM is still running and Target Service stops before
Broker. Child services run in separate process groups and are waited for. Cleanup
sends `SIGTERM`, waits up to three seconds, then uses `SIGKILL` if necessary and
waits up to three more seconds. Requiring forced termination is reported as a
failure. Cancelled builds kill their process group and bound output-pipe waiting.

WM socket removal is checked before the runner removes its temporary directory.
The directory is removed on errors as well. Standard Go build caches are outside
that directory and are retained. `SIGKILL` of the runner itself, a machine crash,
or power loss cannot execute cleanup handlers.

The default overall execution deadline is three minutes, including up to two
minutes for component builds. The positive scenario has a 15-second deadline;
the unavailable-Broker scenario has five seconds. Cleanup has separate bounded
waits and can extend beyond the overall deadline. To increase the overall limit:

```sh
(cd tests/system-smoke && GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go run -mod=readonly . -timeout 5m)
```

On failure, scenario diagnostics include each started service's recent combined
stdout/stderr, bounded to 64 KiB per service. The runner prints the temporary
directory path before starting work so it can be identified during a run.

## Verification commands

From `tests/system-smoke`, check formatting, static analysis, and the test suite:

```sh
gofmt -l .
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go vet -mod=readonly ./...
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -mod=readonly -count=1 -timeout 5m ./...
```

The suite includes simultaneous scenarios, a repeated run, cancellation after
real services start, cleanup with Map running, the unavailable-Broker case,
temporary-directory removal after a cancelled build, and real CLI interruption
with both `SIGINT` and `SIGTERM`. To enable Go's race detector where a C compiler
is available:

```sh
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -mod=readonly -race -count=1 -timeout 5m ./...
```

To test offline dependency resolution without relying on an existing module
cache, use a disposable cache directory:

```sh
smoke_cache=$(mktemp -d)
GOMODCACHE="$smoke_cache" GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go run -mod=readonly .
rmdir "$smoke_cache"
```

For direct signal testing, build the runner and signal its PID rather than the
`go run` wrapper:

```sh
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go build -mod=readonly -o /tmp/tac-system-smoke .
/tmp/tac-system-smoke
```

In another terminal, send `kill -INT <runner-pid>` or `kill -TERM <runner-pid>`
while services are running. Check that the printed resource directory and its
sockets disappear and that the child processes terminate. The binary must be
started from inside the checkout so it can locate the component sources.

## Server acceptance tests (#140)

The separate `server_e2e` build tag enables black-box acceptance tests against the
component sources in the current checkout. Production components are not patched
or replaced. The test publisher sends only Observation messages; it never
publishes fabricated Target messages. Run from this directory:

```sh
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -tags server_e2e -run '^TestServerE2E$' -count=1 -timeout 5m -v .
```

The tests build and start real Broker, Target Service, DBMS and (for the Map case)
Go Map plus the production headless WM. They cover the DBMS wire protocol,
one observer, two observers, duplicate handling, invalid observations, periodic
time decay, Map redraw and cleanup on both success and failure. A first valid
Target is a prerequisite for negative checks, so a service that produces no
Targets cannot pass through silence. Bootstrap retries repeat the exact same
observer and timestamp to handle Broker subscription races without adding
independent evidence. After the first Target, scenarios send inputs once.

The probability oracle uses the published formula, input timestamps and receive
time, allowing one second for delivery/scheduling. Periodic updates must arrive
within eight seconds (the contract interval is five). This is a bounded local
acceptance budget, not a new transport guarantee. Map verification checks its
redraw confirmation after real WM command responses and expected marker pixel
coordinates; it does not inspect framebuffer pixels or prove native GUI output.

Missing `targets.updated` is a test failure. Checks that cannot proceed beyond
that first missing Target do not prove defects in their later assertions.
The existing regression tests and default CI are unchanged; an untagged green
run does not establish that #140 passes. Run the tagged command explicitly.

### SQL integration contract configuration

The integrated Target Service in #137 (merged as PR #163) accepts
`-dbms <socket>` and creates the `observations` and `targets` tables
using the documented six-field Observation and Target shapes.
Acceptance starts a real isolated DBMS server, passes its socket to Target
Service, and probes the real server-owned row through:

```sql
SELECT target_id, team, latitude, longitude, probability, last_seen_at FROM targets;
```

There are no optional environment overrides or skipped SQL checks.
`DBMSProtocol` independently tests the DBMS protocol with a separate probe
table; its success is not confused with application persistence.
`SQLIntegration` checks that an actual Target Service produces SQL records
in the real DBMS, without test-generated Target rows.

File persistence across DBMS restarts and Target Service state recovery are
separate acceptance cases tracked under #147/#148. This run uses the DBMS
in-memory mode and verifies only the live server chain.

Recorded baseline results: [macOS](../../docs/testing/reports/140-main-3877600.md)
and [Ubuntu Linux](../../docs/testing/reports/140-main-3877600-linux.md).

### Merge readiness and evidence policy

The target aggregation and Broker/DBMS integration from #130/#137 are now
implemented in `main`. The tagged Linux acceptance suite passed in
[GitHub Actions run 44390378085](https://github.com/itmo-mobile-app/tac-os/actions/runs/44390378085)
on 2026-11-18, including two observers, invalid/duplicate records, periodic
decay, real SQL writes and Go Map redraw. The independent standard smoke
checks also passed on the integrated server branch.

The dedicated `Server acceptance E2E` workflow runs the full tagged test on
pull requests and main; an untagged green result does not substitute for it.
Before merging, verify the latest CI is green and the test still passes after
combining all merged server components. This is a **server** acceptance check:
it does not establish complete `.tc` Analyzer/Map or AI integration.
The tests preserve approved `spec/` expectations; no fake Target is injected.

Keep dated compact reports, case summaries, baseline/toolchain identifiers and
reproduction commands in Git. Store verbose JSON event logs outside the checkout
or upload them as CI artifacts when CI integration is enabled. To capture a run:

```sh
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -tags server_e2e -race -run '^TestServerE2E$' -count=1 -timeout 5m -json . > /tmp/tac-server-e2e.jsonl
```

The command's exit status is significant; a log file does not imply a passing run.

## DBMS restart acceptance (#147)

`TestDBMSRestartE2E` reuses the `server_e2e` fixtures to check real Target Service
rows across DBMS restarts, with orderly and abrupt termination, invalid SQL,
corrupt snapshot copies, int64/REAL preservation and socket cleanup:

```sh
GOPROXY=off GOSUMDB=off GOTOOLCHAIN=local go test -tags server_e2e -race \
  -run '^TestDBMSRestartE2E$' -count=1 -timeout 5m -v .
```

The Server acceptance E2E workflow runs it explicitly. Full instructions and
ambiguous-write checks are in [DBMS restart verification](../../docs/testing/dbms-restart.md).
The Target Service is stopped before the DBMS restart; no new observations are
published before checking restored rows. Restarting/reconstructing Target Service
itself remains #148. Untagged green tests do not substitute for this scenario.
