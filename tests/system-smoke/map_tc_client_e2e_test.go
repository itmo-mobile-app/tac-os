//go:build server_e2e

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
)

type mapImage struct {
	Path                string
	X, Y, Width, Height int
}

type clientFrame struct {
	images  []mapImage
	circles []mapCircle
}

// The full Target Service/DBMS path is covered by TestTacticalE2E. These cases
// exercise Map-specific UI and bad inputs through the same real Broker and WM.
func TestMapTcClientE2E(t *testing.T) {
	root, err := repositoryRoot()
	if err != nil {
		t.Fatal(err)
	}
	tacc, vm := os.Getenv("TACOS_TACC"), os.Getenv("TACOS_TACVM")
	if tacc == "" || vm == "" {
		t.Fatal("run map_tc_client_e2e via Linux CTest")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	dir := t.TempDir()
	b, err := buildComponents(ctx, root, dir, false)
	if err != nil {
		t.Fatal(err)
	}
	mapBC := compileTactical(t, ctx, tacc, root, dir, "app/map/tc/map.tc")
	analyzerBC := compileTactical(t, ctx, tacc, root, dir, "app/analyzer/tc/observation.tc")
	app := func(address, team string) map[string]any {
		host, portString, err := net.SplitHostPort(address)
		if err != nil {
			t.Fatal(err)
		}
		port, err := strconv.Atoi(portString)
		if err != nil {
			t.Fatal(err)
		}
		return map[string]any{"image": filepath.Join(root, "app/map/assets/test-map.png"),
			"uiDirectory": filepath.Join(root, "app/map/assets/map-ui"), "teamColor": team,
			"brokerHost": host, "brokerPort": port}
	}

	t.Run("local_network_validation_age_and_disconnect", func(t *testing.T) {
		f := newAcceptanceFixture(t)
		broker, address, err := startBroker(f.ctx, &f.s, b.broker)
		if err != nil {
			t.Fatal(err)
		}
		f.address = address
		f.subscribe()
		// Subscribe the test observer before starting the actual Analyzer VM.
		mapBrokerWrite(f, "SUB observations\nPUB e2e.ready {\"ready\":true}\n")
		select {
		case <-f.events:
		case <-f.ctx.Done():
			t.Fatal("subscription barrier")
		}
		client := startTacticalMap(f, b.wm, vm, mapBC, "ui", app(address, "red"))
		injectMalformedIPC(f, client)
		analyze(t, f, vm, analyzerBC, client.ipc, "map-143-observer", "blue", 59.95, 2)
		var local struct {
			Latitude, Longitude float64
			Timestamp           int64
		}
		for received := 0; received < 2; {
			select {
			case event := <-f.events:
				if event.err != nil {
					t.Fatal(event.err)
				}
				const prefix = "MSG observations "
				if !strings.HasPrefix(event.line, prefix) {
					continue
				}
				var object map[string]json.RawMessage
				if err := json.Unmarshal([]byte(strings.TrimPrefix(event.line, prefix)), &object); err != nil {
					t.Fatal(err)
				}
				if len(object) != 6 {
					t.Fatalf("Broker Observation must have six fields, got %s", event.line)
				}
				for _, key := range []string{"observerId", "team", "latitude", "longitude", "confidence", "timestamp"} {
					if _, ok := object[key]; !ok {
						t.Fatalf("missing %s: %s", key, event.line)
					}
				}
				if string(object["observerId"]) != `"map-143-observer"` || string(object["team"]) != `"blue"` {
					t.Fatal(event.line)
				}
				if err := json.Unmarshal([]byte(strings.TrimPrefix(event.line, prefix)), &local); err != nil {
					t.Fatal(err)
				}
				received++
			case <-f.ctx.Done():
				t.Fatal("Analyzer -> IPC -> Map -> Broker did not deliver both Observations")
			}
		}
		localRing := func(frame clientFrame) bool {
			for _, c := range frame.circles {
				if c.Radius == 13 && c.Color == (backend.Color{R: 52, G: 124, B: 170, A: 255}) {
					return true
				}
			}
			return false
		}
		waitClientFrame(f, client, "local marker before any server Target", localRing)
		stamp := time.Now().Add(-3 * time.Second).UnixMilli()
		own := wireTarget{TargetID: "phone-A:1", Team: "red", Latitude: 59.9505, Longitude: 30.3095, Probability: 0.4, LastSeenAt: stamp}
		enemy := wireTarget{TargetID: "phone-B:2", Team: "blue", Latitude: 59.9495, Longitude: 30.3125, Probability: 0.9, LastSeenAt: time.Now().UnixMilli()}
		publishMapTarget(f, own)
		publishMapTarget(f, enemy)
		ownCircle := mapCircle{X: 240, Y: 160, Radius: 10, Color: backend.Color{R: 42, G: 148, B: 88, A: 140}}
		enemyCircle := mapCircle{X: 720, Y: 480, Radius: 10, Color: backend.Color{R: 196, G: 72, B: 48, A: 236}}
		frame := waitClientFrame(f, client, "own/enemy colors and displayed probability", func(frame clientFrame) bool {
			return containsCircle(frame.circles, ownCircle) && containsCircle(frame.circles, enemyCircle) && labelNumber(frame, 268, 144, 3) == 40
		})
		// The newer blue Target is about 100 m away: it is another player, not the local mark.
		if !localRing(frame) {
			t.Fatal("a far Target of the same team must not clear the local mark")
		}
		firstAge := labelNumber(frame, 268, 160, 4)
		if firstAge < 3 || firstAge > 8 {
			t.Fatalf("lastSeenAt not shown as age in seconds: %d", firstAge)
		}
		waitClientFrame(f, client, "age refresh without incoming messages", func(frame clientFrame) bool {
			return labelNumber(frame, 268, 160, 4) > firstAge
		})

		// Five legal, whitespace-heavy objects would exceed the JSON-array
		// limit if Map retained the original external payloads verbatim.
		for _, id := range []string{"40", "41", "43", "44", "45"} {
			data, err := json.Marshal(wireTarget{TargetID: id, Team: "unknown", Latitude: 60, Longitude: 30, Probability: 0.5, LastSeenAt: stamp})
			if err != nil {
				t.Fatal(err)
			}
			payload := string(data[:1]) + strings.Repeat(" ", 14000) + string(data[1:])
			mapBrokerWrite(f, "PUB targets.updated "+payload+"\n")
		}
		waitTacticalLog(f, client.mapVM, "map-target-presented 45")

		// Domain-invalid payloads are valid Broker frames: Map must reject them
		// and still accept the following real update on the same connection.
		for _, bad := range []string{
			`{"targetId":"phone-A:1","team":"red","latitude":59.95,"longitude":30.311,"probability":2,"lastSeenAt":1}`,
			`{"targetId":"phone-A:1","team":"red","latitude":59.95,"longitude":30.311,"probability":0.8}`,
			`{"targetId":"phone-A:1","team":"red","latitude":91,"longitude":30.311,"probability":0.8,"lastSeenAt":1}`,
			`{"targetId":"phone-A:1","team":"green","latitude":59.95,"longitude":30.311,"probability":0.8,"lastSeenAt":1}`,
			`{"targetId":"phone-A:1","latitude":59.95,"longitude":30.311,"probability":0.8,"lastSeenAt":1}`,
		} {
			mapBrokerWrite(f, "PUB targets.updated "+bad+"\n")
		}
		enemy.Probability = 0.2
		publishMapTarget(f, enemy)
		enemyCircle.Color.A = 102
		waitTacticalLog(f, client.mapVM, "map-invalid-target")
		waitClientFrame(f, client, "valid update after rejected Targets", func(frame clientFrame) bool {
			return containsCircle(frame.circles, ownCircle) && containsCircle(frame.circles, enemyCircle)
		})

		// An unknown team is gray with a question mark at the marker center.
		publishMapTarget(f, wireTarget{TargetID: "phone-C:3", Team: "unknown", Latitude: 59.9502, Longitude: 30.3090, Probability: 0.5, LastSeenAt: stamp})
		waitClientFrame(f, client, "gray unknown-team marker with a question mark", func(frame clientFrame) bool {
			for _, image := range frame.images {
				if filepath.Base(image.Path) == "question.png" && image.X == 154 && image.Y == 248 {
					return containsCircle(frame.circles, mapCircle{X: 160, Y: 256, Radius: 10, Color: backend.Color{R: 128, G: 128, B: 128, A: 159}})
				}
			}
			return false
		})
		// Only a Target of the same team, not older than the local mark and at most 20 m from it,
		// clears the mark. Fill alphas are round(255 * (0.25 + 0.75 * probability)).
		fill := func(frame clientFrame, rgb backend.Color, alpha uint8) bool {
			rgb.A = alpha
			for _, c := range frame.circles {
				if c.Radius == 10 && c.Color == rgb {
					return true
				}
			}
			return false
		}
		green, red := backend.Color{R: 42, G: 148, B: 88}, backend.Color{R: 196, G: 72, B: 48}
		north := func(meters float64) float64 { return local.Latitude + meters/111194.92664455873 }
		now := time.Now().UnixMilli()
		teammate := wireTarget{TargetID: "phone-D:4", Team: "red", Latitude: local.Latitude, Longitude: local.Longitude, Probability: 0.3, LastSeenAt: now}
		publishMapTarget(f, teammate)
		publishMapTarget(f, wireTarget{TargetID: "phone-E:5", Team: "blue", Latitude: local.Latitude, Longitude: local.Longitude, Probability: 0.1, LastSeenAt: local.Timestamp - 1000})
		publishMapTarget(f, wireTarget{TargetID: "phone-F:6", Team: "blue", Latitude: north(21), Longitude: local.Longitude, Probability: 0.62, LastSeenAt: now})
		frame = waitClientFrame(f, client, "other-team, older and 21 m Targets", func(frame clientFrame) bool {
			return fill(frame, green, 121) && fill(frame, red, 83) && fill(frame, red, 182)
		})
		if !localRing(frame) {
			t.Fatal("another team, an older Target or one 21 m away must not clear the local mark")
		}
		near := wireTarget{TargetID: "map-143-observer:1", Team: "blue", Latitude: north(19), Longitude: local.Longitude, Probability: 0.7, LastSeenAt: now}
		publishMapTarget(f, near)
		waitClientFrame(f, client, "Target 19 m away replaces the local mark", func(frame clientFrame) bool {
			return fill(frame, red, 198) && !localRing(frame)
		})
		// A local Observation older than the nearby Target of its team is published but not drawn.
		sendMapObservation(f, client, map[string]any{"type": "OBSERVATION", "observerId": "map-143-observer", "team": "blue",
			"latitude": north(10), "longitude": local.Longitude, "confidence": 0.5, "timestamp": near.LastSeenAt - 1})
		teammate.Probability = 0.35
		publishMapTarget(f, teammate)
		frame = waitClientFrame(f, client, "Target update after the covered Observation", func(frame clientFrame) bool {
			return fill(frame, green, 131)
		})
		if localRing(frame) {
			t.Fatal("an Observation covered by a newer nearby Target must not be drawn")
		}
		// A stale Target (probability 0) leaves the map.
		near.Probability = 0
		publishMapTarget(f, near)
		waitClientFrame(f, client, "stale Target removed", func(frame clientFrame) bool {
			return !fill(frame, red, 198) && !fill(frame, red, 64) && containsCircle(frame.circles, enemyCircle) && !localRing(frame)
		})
		// An older server record cannot move a newer record backwards.
		old := own
		old.LastSeenAt--
		old.Longitude = 30.311
		publishMapTarget(f, old)
		stopTacticalProcess(t, broker)
		waitTacticalLog(f, client.mapVM, "map-broker-offline")
		frame = waitClientFrame(f, client, "STALE and retained state", func(frame clientFrame) bool {
			return containsCircle(frame.circles, ownCircle) && containsCircle(frame.circles, enemyCircle) && hasMapImage(frame, "stale.png")
		})
		offlineAge := labelNumber(frame, 268, 160, 4)
		waitClientFrame(f, client, "age keeps advancing offline", func(frame clientFrame) bool {
			return hasMapImage(frame, "stale.png") && labelNumber(frame, 268, 160, 4) > offlineAge
		})
		closeMapClient(f, client)
	})

	t.Run("broker_unavailable_and_partial_ipc_close", func(t *testing.T) {
		f := newAcceptanceFixture(t)
		listener, err := net.Listen("tcp4", "127.0.0.1:0")
		if err != nil {
			t.Fatal(err)
		}
		address := listener.Addr().String()
		_ = listener.Close()
		// The bracelet matches the Map's own team: local origin must not decide affiliation.
		client := startTacticalMap(f, b.wm, vm, mapBC, "offline", app(address, "red"))
		waitTacticalLog(f, client.mapVM, "map-broker-offline")
		analyze(t, f, vm, analyzerBC, client.ipc, "offline-observer", "red", 59.95, 1)
		waitClientFrame(f, client, "local own target while offline", func(frame clientFrame) bool {
			own, local := false, false
			for _, c := range frame.circles {
				if c.Radius == 10 && c.Color.R == 42 && c.Color.G == 148 {
					own = true
				}
				if c.Radius == 13 && c.Color.R == 52 && c.Color.G == 124 {
					local = true
				}
			}
			return own && local && hasMapImage(frame, "C.png") && hasMapImage(frame, "stale.png")
		})
		conn, err := net.DialTimeout("unix", client.ipc, time.Second)
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Close()
		if _, err = fmt.Fprint(conn, `{"type":"OBSERVATION"`); err != nil {
			t.Fatal(err)
		}
		// Do not complete or close this frame: a blocking receive would hang.
		closeMapClient(f, client)
	})
}

// sendMapObservation writes one IPC Observation to Map and waits until Map publishes it.
func sendMapObservation(f *acceptanceFixture, client tacticalClient, observation map[string]any) {
	f.t.Helper()
	data, err := json.Marshal(observation)
	if err != nil {
		f.t.Fatal(err)
	}
	conn, err := net.DialTimeout("unix", client.ipc, time.Second)
	if err != nil {
		f.t.Fatal(err)
	}
	_ = conn.SetWriteDeadline(time.Now().Add(time.Second))
	_, err = conn.Write(append(data, '\n'))
	_ = conn.Close()
	if err != nil {
		f.t.Fatal(err)
	}
	stamp := fmt.Sprintf(`"timestamp":%d`, observation["timestamp"])
	for {
		select {
		case event := <-f.events:
			if event.err != nil {
				f.t.Fatal(event.err)
			}
			if strings.HasPrefix(event.line, "MSG observations ") && strings.Contains(event.line, stamp) {
				return
			}
		case <-f.ctx.Done():
			f.t.Fatal("Map did not publish the IPC Observation")
		}
	}
}

func publishMapTarget(f *acceptanceFixture, target wireTarget) {
	f.t.Helper()
	data, err := json.Marshal(target)
	if err != nil {
		f.t.Fatal(err)
	}
	mapBrokerWrite(f, "PUB targets.updated "+string(data)+"\n")
}

func clientFrames(log string) []clientFrame {
	var result []clientFrame
	var images []mapImage
	lines := strings.Split(log, "\n")
	for _, line := range lines[:len(lines)-1] {
		if data, ok := strings.CutPrefix(line, "images "); ok {
			_ = json.Unmarshal([]byte(data), &images)
		}
		if data, ok := strings.CutPrefix(line, "frame "); ok {
			var circles []mapCircle
			if json.Unmarshal([]byte(data), &circles) == nil {
				result = append(result, clientFrame{images, circles})
			}
		}
	}
	return result
}

func waitClientFrame(f *acceptanceFixture, client tacticalClient, description string, accepts func(clientFrame) bool) clientFrame {
	f.t.Helper()
	var found clientFrame
	err := waitFor(f.ctx, description, []*process{client.wm, client.mapVM}, func() (bool, error) {
		frames := clientFrames(client.wm.logs.String())
		if len(frames) == 0 {
			return false, nil
		}
		found = frames[len(frames)-1]
		return accepts(found), nil
	})
	if err != nil {
		f.t.Fatal(err)
	}
	return found
}

func hasMapImage(frame clientFrame, name string) bool {
	for _, image := range frame.images {
		if filepath.Base(image.Path) == name {
			return true
		}
	}
	return false
}

func labelNumber(frame clientFrame, x, y, digits int) int {
	value := 0
	for col := 0; col < digits; col++ {
		digit := -1
		for _, image := range frame.images {
			if image.X == x+12*col && image.Y == y {
				d, err := strconv.Atoi(strings.TrimSuffix(filepath.Base(image.Path), ".png"))
				if err == nil {
					digit = d
				}
			}
		}
		if digit < 0 {
			return -1
		}
		value = value*10 + digit
	}
	return value
}

func closeMapClient(f *acceptanceFixture, client tacticalClient) {
	f.t.Helper()
	started := time.Now()
	if err := client.wm.signal(syscall.SIGUSR1); err != nil {
		f.t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(f.ctx, 3*time.Second)
	defer cancel()
	if err := client.mapVM.wait(ctx); err != nil {
		f.t.Fatalf("Map failed to close without waiting for input: %v", err)
	}
	waitTacticalLog(f, client.wm, "windows-created 1\n")
	if !strings.Contains(client.mapVM.logs.String(), "map-closed\n") {
		f.t.Fatal("missing normal shutdown")
	}
	if err := checkAbsent(client.ipc); err != nil {
		f.t.Fatal(err)
	}
	if err := client.wm.alive(); err != nil {
		f.t.Fatal(err)
	}
	f.t.Logf("Map closed in %s, WM alive and IPC socket removed", time.Since(started))
}

// Analyzer is a one-shot VM and has already exited successfully at this point.
// Keep the Broker probe independent of the suite's live-child readiness check.
func mapBrokerWrite(f *acceptanceFixture, line string) {
	f.t.Helper()
	if err := f.peer.SetWriteDeadline(time.Now().Add(time.Second)); err != nil {
		f.t.Fatal(err)
	}
	if _, err := fmt.Fprint(f.peer, line); err != nil {
		f.t.Fatal(err)
	}
}
