# Target Service — Broker + DBMS integration (issue #137)

This service subscribes to `observations` on the **real TCP Broker**, validates the
six-field Observation JSON, assigns each observation to the nearest active target
of the same team within 20 m or to a new `observerId:timestamp` target (server-side
merging, #187), aggregates readings per `(targetId, observerId)` using
`aggregation/` (issue #130), saves accepted observations with their assigned
`target_id` and six-field targets through the existing framed Unix-socket
`dbclient/`, and publishes `PUB targets.updated {single-line-six-field-JSON}`. A timer recalculates
probability without new observations; once all positive evidence expires, exactly
one stale (`probability: 0`) update is generated. It does not change the Broker,
DBMS or SQL contracts; the six-field `Observation` and `Target` JSON follow
`spec/data-model.md`.

## Run (three separate processes, Linux / Ubuntu)

From the repository root, use **three separate terminals**:

```sh
# Terminal 1: actual DBMS socket server, IN-MEMORY data
cd server/dbms
go run ./cmd/tacdb-server -socket /tmp/tac-os-dbms.sock
```

```sh
# Terminal 2: actual Broker
cd broker
go run . 8080
```

```sh
# Terminal 3: actual Target Service
cd target-service
go run . -broker 127.0.0.1:8080 -dbms /tmp/tac-os-dbms.sock -interval 5s
```

Sample new observation (use **current** Unix milliseconds, not an old sample
from the original README):

```sh
NOW_MS=$(date +%s%3N)
printf 'PUB observations {"observerId":"devA","team":"red","latitude":55.7,"longitude":37.6,"confidence":0.8,"timestamp":%s}\n' "$NOW_MS" | nc 127.0.0.1 8080
```

To see published updates, subscribe **before** sending the observation:

```sh
printf 'SUB targets.updated\n' | nc 127.0.0.1 8080
```

Some `nc` implementations exit on standard-input EOF; use an interactive TCP
client or `nc` with an appropriate keep-open option if necessary.

## Data and error semantics

The service initializes the following SQL v1 tables on start:

- `observations(target_id TEXT, observer_id TEXT, team TEXT, latitude REAL, longitude REAL, confidence REAL, timestamp INTEGER, normalized_timestamp INTEGER)`
- `targets(target_id TEXT, team TEXT, latitude REAL, longitude REAL, probability REAL, last_seen_at INTEGER)`

`target_id` is assigned by Target Service; see `spec/target-aggregation.md`,
"Target assignment". Valid, fresh, strictly newer observations from a particular
observer for the assigned target are inserted. Duplicate and older reports are ignored using the recovered raw and
normalized timestamps, not inserted.
Target rows are inserted after a successful SELECT found zero matches, or
updated when one existing row is found. All SQL uses the existing DBMS client
with **4-byte little-endian framed requests** and strict framed responses.
SQL text is escaped with `dbclient.SQLString`, and REAL values are formatted
without exponent notation.

**Fail-stop**: startup validates or creates the schema before subscribing.
Any DBMS query/transport error,
malformed SELECT response, or Broker connection/write error terminates the
service and does not emit the affected target update. Invalid observations are
logged and dropped without terminating the process. The DBMS client never
retries writes with unknown outcomes. There is no invented fallback publish.

**Restart policy (#148, proposed for owner review):** DBMS can persist to a file
with `-data PATH`. Start one Target Service only. The internal SQL column
`normalized_timestamp` records the server-normalized acceptance time alongside
the unchanged wire timestamp. On restart, read and validate both tables,
keep the stored target assignments, restore the latest timestamp per target and
observer and unexpired evidence, and compute new updates on the normal timer.
Replayed raw timestamps assigned to the same target do not create new
independent evidence. Legacy tables without the `team` column (before #187) are
rejected without deletion; use a new snapshot or an explicitly designed
migration. The existing 1 MiB
response cap bounds recovery; large histories, incompatible rows and a server
clock behind accepted timestamps cause explicit startup failure.

DBMS has **no transactions**, no constraints, no `DELETE`, no `UPSERT`, and no
affected-row count. Observation and Target writes are not atomic. A restart
reconciles from committed Observation rows; the last persisted Target is a
stale-transition seed, not proof that its publish reached a client. No automatic
replay of ambiguous SQL writes, exactly-once publication, migration, automatic
reconnect or rollback is claimed.
Broker delivery is **at most once**. A successful TCP write cannot prove a
subscriber consumed an update, and there are no Broker acknowledgments.

## Verification

```sh
cd target-service
gofmt -l main.go main_test.go aggregation/aggregation_test.go
go vet ./...
go test -race -count=1 ./...
```

The default tests include a system E2E that builds and starts the **real Broker
and real DBMS** in separate processes, connects Target Service to both, verifies
multi-observer updates and timer decay via the Broker, and checks DBMS records.
Unit tests cover target assignment (merge radius, teams, id collisions),
duplicates, older/expired/invalid reports, stale-once, SQL quoting, and no
publication after DBMS failures or malformed responses.
`go test -short ./...` omits the external-process E2E.

The tagged `TestTargetServiceRestartE2E` additionally restarts Target Service
and the file-backed DBMS, checks recovered decay, replays a duplicate/older
Observation and verifies exactly one fresh insert. Run from `tests/system-smoke`:

```sh
go test -tags server_e2e -race -count=1 -timeout 5m -v -run '^TestTargetServiceRestartE2E$' .
```
