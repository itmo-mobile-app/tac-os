//go:build server_e2e

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"math"
	"net"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
)

const tacticalTargetID = "17"

type tacticalClient struct {
	wm, mapVM *process
	ipc       string
}

type mapCircle struct {
	X, Y, Radius int
	Color        backend.Color
}

func TestTacticalE2E(t *testing.T) {
	signals, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	buildCtx, cancel := context.WithTimeout(signals, 2*time.Minute)
	defer cancel()

	root, err := repositoryRoot()
	if err != nil {
		t.Fatal(err)
	}
	tacc, vm, camera := os.Getenv("TACOS_TACC"), os.Getenv("TACOS_TACVM"), os.Getenv("TACOS_CAMERA_HELPER")
	if tacc == "" || vm == "" || camera == "" {
		t.Fatal("TACOS_TACC, TACOS_TACVM and TACOS_CAMERA_HELPER are required; run the tactical_system_e2e CTest")
	}
	buildDir := t.TempDir()
	b, err := buildComponents(buildCtx, root, buildDir, false)
	if err != nil {
		t.Fatal(err)
	}
	analyzerBC := compileTactical(t, buildCtx, tacc, root, buildDir, "app/analyzer/tc/observation.tc")
	mapBC := compileTactical(t, buildCtx, tacc, root, buildDir, "app/map/tc/map.tc")
	t.Log("tacc compiled both .tc applications")

	f := newAcceptanceFixtureWithContext(t, signals)
	f.db = filepath.Join(f.dir, "db.sock")
	f.s.sockets = append(f.s.sockets, f.db)
	data := filepath.Join(f.dir, "db.json")
	db := startTacticalDBMS(f, b.dbms, data)
	brokerProcess, address, err := startBroker(f.ctx, &f.s, b.broker)
	if err != nil {
		t.Fatal(err)
	}
	f.address = address
	f.subscribe()
	target := startTacticalProcess(f, "Target Service", b.target, "-broker", address, "-dbms", f.db)
	waitTacticalLog(f, target, "subscribed to observations")

	host, portText, err := net.SplitHostPort(address)
	if err != nil {
		t.Fatal(err)
	}
	port, err := strconv.Atoi(portText)
	if err != nil {
		t.Fatal(err)
	}
	mapConfig := map[string]any{"image": filepath.Join(root, "app/map/assets/test-map.png"), "brokerHost": host, "brokerPort": port, "ownTeam": 0, "uiDirectory": filepath.Join(root, "app/map/assets/map-ui")}
	maps := []tacticalClient{
		startTacticalMap(f, b.wm, vm, mapBC, "a", mapConfig),
		startTacticalMap(f, b.wm, vm, mapBC, "b", mapConfig),
	}
	injectMalformedIPC(f, maps[0])

	analyze(t, f, vm, analyzerBC, camera, maps[0].ipc, "observer-a", 59.95)
	first, _ := f.nextTarget(tacticalTargetID, acceptanceWait, nil)
	if first.Probability < 0.74 || first.Probability > 0.81 {
		t.Fatalf("expected one observation at confidence about 0.798, got %+v", first)
	}
	waitTacticalFrame(f, maps[0], "first Target in Map A", func(frames [][]mapCircle) bool {
		return markerFollowsLocal(frames, first)
	})

	analyze(t, f, vm, analyzerBC, camera, maps[1].ipc, "observer-b", 59.950005)
	second, _ := f.nextTarget(tacticalTargetID, acceptanceWait, func(v wireTarget) bool {
		return v.LastSeenAt > first.LastSeenAt && v.Probability > first.Probability+0.1
	})
	for _, c := range maps {
		waitTacticalFrame(f, c, "both Maps show the stronger Target", func(frames [][]mapCircle) bool {
			return hasMarker(frames, second)
		})
	}
	if alpha(first.Probability) >= alpha(second.Probability) {
		t.Fatal("the second observer did not increase marker opacity")
	}

	decayed, _ := f.nextTarget(tacticalTargetID, acceptanceWait, func(v wireTarget) bool {
		return v.LastSeenAt == second.LastSeenAt && alpha(v.Probability) < alpha(second.Probability)
	})
	for _, c := range maps {
		waitTacticalFrame(f, c, "both Maps show the decayed Target", func(frames [][]mapCircle) bool {
			return hasMarker(frames, decayed)
		})
	}
	t.Logf("shared Target %s on both .tc Maps: %.4f -> %.4f -> %.4f", tacticalTargetID, first.Probability, second.Probability, decayed.Probability)

	// Freeze writes before comparing DBMS contents across the DBMS-only restart.
	stopTacticalProcess(t, target)
	before := tacticalRows(f)
	stopTacticalProcess(t, db)
	startTacticalDBMS(f, b.dbms, data)
	after := tacticalRows(f)
	if !reflect.DeepEqual(before, after) {
		t.Fatalf("DBMS restart changed rows: before=%v, after=%v", before, after)
	}
	t.Log("DBMS restored the shared Target and both saved observations")

	stopTacticalProcess(t, brokerProcess)
	for _, c := range maps {
		waitTacticalLog(f, c.mapVM, "map-broker-offline")
		waitTacticalFrame(f, c, "offline indicator and retained markers", retainedOfflineFrame)
		if err := c.wm.signal(syscall.SIGUSR1); err != nil {
			t.Fatal(err)
		}
		if err := c.mapVM.wait(f.ctx); err != nil || !strings.Contains(c.mapVM.logs.String(), "map-closed\n") {
			t.Fatalf("offline Map did not handle native window close: %v\n%s", err, c.mapVM.logs.String())
		}
		if err := checkAbsent(c.ipc); err != nil {
			t.Fatal(err)
		}
	}
	t.Log("both .tc Maps retained their markers and handled window close with Broker offline")
}

func compileTactical(t *testing.T, ctx context.Context, compiler, root, dir, source string) string {
	t.Helper()
	path := filepath.Join(dir, strings.TrimSuffix(filepath.Base(source), ".tc")+".bc")
	cmd := exec.CommandContext(ctx, compiler, filepath.Join(root, source), path)
	if output, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("compile %s: %v\n%s", source, err, output)
	}
	return path
}

func startTacticalProcess(f *acceptanceFixture, name, binary string, args ...string) *process {
	f.t.Helper()
	p, err := f.s.start(name, binary, args...)
	if err != nil {
		f.t.Fatal(err)
	}
	return p
}

func stopTacticalProcess(t *testing.T, p *process) {
	t.Helper()
	if err := p.stop(); err != nil {
		t.Fatal(err)
	}
}

func waitTacticalLog(f *acceptanceFixture, p *process, line string) {
	f.t.Helper()
	if err := waitFor(f.ctx, p.name+": "+line, []*process{p}, func() (bool, error) {
		return strings.Contains(p.logs.String(), line), nil
	}); err != nil {
		f.t.Fatal(err)
	}
}

func startTacticalDBMS(f *acceptanceFixture, binary, data string) *process {
	f.t.Helper()
	db := startTacticalProcess(f, "DBMS", binary, "-socket", f.db, "-data", data)
	waitTacticalLog(f, db, "Listening on "+f.db)
	return db
}

func startTacticalMap(f *acceptanceFixture, wm, vm, bytecode, id string, app map[string]any) tacticalClient {
	f.t.Helper()
	ipc, command, events := filepath.Join(f.dir, id+".ipc"), filepath.Join(f.dir, id+".wm"), filepath.Join(f.dir, id+".events")
	f.s.sockets = append(f.s.sockets, ipc, command, events)
	wmProcess := startTacticalProcess(f, "WM "+id, wm, "-socket", command, "-events", events, "-trace-frames")
	if err := waitFor(f.ctx, "private WM sockets", []*process{wmProcess}, func() (bool, error) {
		_, commandErr := os.Stat(command)
		_, eventErr := os.Stat(events)
		return commandErr == nil && eventErr == nil, nil
	}); err != nil {
		f.t.Fatal(err)
	}
	cfg := map[string]any{"ipcSocket": ipc, "wmSocket": command, "wmEventSocket": events, "app": app}
	mapVM := startTacticalProcess(f, "Map "+id, vm, bytecode, "--config", configFile(f, "map-"+id, cfg))
	// Close Map through its own WM on failure or cancellation too.
	f.t.Cleanup(func() {
		if mapVM.alive() == nil && wmProcess.alive() == nil {
			_ = wmProcess.signal(syscall.SIGUSR1)
			ctx, cancel := context.WithTimeout(context.Background(), stopTimeout)
			defer cancel()
			_ = mapVM.wait(ctx)
		}
	})
	waitTacticalLog(f, mapVM, "map-ready\n")
	return tacticalClient{wm: wmProcess, mapVM: mapVM, ipc: ipc}
}

func injectMalformedIPC(f *acceptanceFixture, client tacticalClient) {
	f.t.Helper()
	conn, err := net.DialTimeout("unix", client.ipc, time.Second)
	if err != nil {
		f.t.Fatal(err)
	}
	_ = conn.SetWriteDeadline(time.Now().Add(time.Second))
	_, err = fmt.Fprint(conn, "{\"type\":\"OBSERVATION\"\n")
	_ = conn.Close()
	if err != nil {
		f.t.Fatal(err)
	}
	waitTacticalLog(f, client.mapVM, "runtime.ipc_poll: IPC invalid JSON")
}

func analyze(t *testing.T, f *acceptanceFixture, vm, bytecode, camera, ipc, observer string, latitude float64) {
	t.Helper()
	cfg := map[string]any{
		"ipcSocket": ipc, "cameraHelper": camera, "cameraFakeMode": "two",
		"position": map[string]float64{"latitude": latitude, "longitude": 30.311}, "heading": 0,
		"app": map[string]string{"observerId": observer},
	}
	p := startTacticalProcess(f, "Analyzer "+observer, vm, bytecode, "--config", configFile(f, observer, cfg))
	if err := p.wait(f.ctx); err != nil || !strings.Contains(p.logs.String(), "analyzer-sent 2\n") {
		t.Fatalf("Analyzer %s did not send both detections: %v\n%s", observer, err, p.logs.String())
	}
}

func configFile(f *acceptanceFixture, name string, config map[string]any) string {
	f.t.Helper()
	data, err := json.Marshal(config)
	if err != nil {
		f.t.Fatal(err)
	}
	path := filepath.Join(f.dir, name+".json")
	if err := os.WriteFile(path, data, 0600); err != nil {
		f.t.Fatal(err)
	}
	return path
}

func waitTacticalFrame(f *acceptanceFixture, client tacticalClient, description string, accepts func([][]mapCircle) bool) {
	f.t.Helper()
	if err := waitFor(f.ctx, description, []*process{client.wm, client.mapVM}, func() (bool, error) {
		var frames [][]mapCircle
		logs := strings.Split(client.wm.logs.String(), "\n")
		for _, line := range logs[:len(logs)-1] {
			if data, ok := strings.CutPrefix(line, "frame "); ok {
				var frame []mapCircle
				if err := json.Unmarshal([]byte(data), &frame); err != nil {
					return false, err
				}
				frames = append(frames, frame)
			}
		}
		return accepts(frames), nil
	}); err != nil {
		f.t.Fatal(err)
	}
}

func alpha(probability float64) uint8 { return uint8(math.Round(255 * (0.25 + 0.75*probability))) }

func targetCircle(v wireTarget) mapCircle {
	return mapCircle{
		X:      int(math.Round((v.Longitude - 30.308) / (30.314 - 30.308) * 960)),
		Y:      int(math.Round((59.951 - v.Latitude) / (59.951 - 59.949) * 640)),
		Radius: 10,
		Color:  backend.Color{R: 196, G: 72, B: 48, A: alpha(v.Probability)},
	}
}

func hasMarker(frames [][]mapCircle, target wireTarget) bool {
	want := targetCircle(target)
	for _, frame := range frames {
		for _, marker := range frame {
			if marker == want {
				return true
			}
		}
	}
	return false
}

func markerFollowsLocal(frames [][]mapCircle, target wireTarget) bool {
	network := targetCircle(target)
	local := network
	local.Color.A = alpha(0.9 / (1 + 3.2/25))
	seenLocal := false
	for _, frame := range frames {
		ring := mapCircle{X: network.X, Y: network.Y, Radius: 13, Color: backend.Color{R: 52, G: 124, B: 170, A: 255}}
		if containsCircle(frame, ring) && containsCircle(frame, local) {
			seenLocal = true
			continue
		}
		if containsCircle(frame, network) {
			return seenLocal
		}
	}
	return false
}

func containsCircle(frame []mapCircle, circle mapCircle) bool {
	for _, c := range frame {
		if c == circle {
			return true
		}
	}
	return false
}

func retainedOfflineFrame(frames [][]mapCircle) bool {
	if len(frames) < 2 {
		return false
	}
	last := frames[len(frames)-1]
	indicator := mapCircle{X: 16, Y: 16, Radius: 6, Color: backend.Color{R: 250, G: 182, B: 38, A: 255}}
	if len(last) < 2 || last[len(last)-1] != indicator {
		return false
	}
	for _, previous := range frames[:len(frames)-1] {
		if reflect.DeepEqual(previous, last[:len(last)-1]) {
			return true
		}
	}
	return false
}

func tacticalRows(f *acceptanceFixture) [][]json.RawMessage {
	f.t.Helper()
	observations, err := queryDBMS(f.db, `SELECT observer_id, latitude, longitude, confidence, timestamp FROM observations WHERE target_id = '17';`)
	if err != nil || !observations.OK || len(observations.Rows) != 2 ||
		len(observations.Rows[0]) != 5 || len(observations.Rows[1]) != 5 {
		f.t.Fatalf("DBMS must hold the two independent observations: %s (%v)", observations.Rows, err)
	}
	sort.Slice(observations.Rows, func(i, j int) bool {
		return string(observations.Rows[i][0]) < string(observations.Rows[j][0])
	})
	if string(observations.Rows[0][0]) != `"observer-a"` || string(observations.Rows[1][0]) != `"observer-b"` {
		f.t.Fatalf("DBMS observer IDs differ from the launched clients: %s", observations.Rows)
	}
	target, err := queryDBMS(f.db, `SELECT target_id, latitude, longitude, probability, last_seen_at FROM targets WHERE target_id = '17';`)
	if err != nil || !target.OK || len(target.Rows) != 1 || len(target.Rows[0]) != 5 ||
		string(target.Rows[0][4]) != string(observations.Rows[1][4]) {
		f.t.Fatalf("DBMS must hold one Target updated by the second observer: %s (%v)", target.Rows, err)
	}
	return append(observations.Rows, target.Rows...)
}
