package headless

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"image"
	"image/color"
	"image/draw"
	"maps"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
	"github.com/itmo-mobile-app/tac-os/window-manager/server"
)

func TestSessionBackgroundTwoClients(t *testing.T) {
	root := os.Getenv("TACOS_SESSION_BACKGROUND_ROOT")
	if root == "" {
		t.Skip("run map_session_background_two_clients with CTest")
	}
	python, tacc, vm := os.Getenv("TACOS_SESSION_PYTHON"), os.Getenv("TACOS_BACKGROUND_TACC"), os.Getenv("TACOS_BACKGROUND_VM")
	if python == "" || tacc == "" || vm == "" {
		t.Fatal("session background test requires Python, tacc and tacvm")
	}
	program := filepath.Join(t.TempDir(), "map.bc")
	compileCtx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	if output, err := exec.CommandContext(compileCtx, tacc, filepath.Join(root, "app/map/tc/map.tc"), program).CombinedOutput(); err != nil {
		t.Fatalf("compile Map: %v\n%s", err, output)
	}
	source := t.TempDir()
	imageName := "custom session background.png"
	imagePath := filepath.Join(source, imageName)
	expected := writeBackgroundPNG(t, imagePath)
	bounds := map[string]int{"latMin": 1, "latMax": 2, "lonMin": -6, "lonMax": -3}
	metadata, err := json.Marshal(map[string]any{
		"version": 1, "width": 960, "height": 640, "image": imageName, "bounds": bounds,
	})
	if err != nil {
		t.Fatal(err)
	}
	input := filepath.Join(source, "session.json")
	if err := os.WriteFile(input, metadata, 0600); err != nil {
		t.Fatal(err)
	}
	backgroundArgs := map[string][]string{
		"red":  {"--map", input},
		"blue": {"--image", imagePath, "--bounds", "1", "2", "-6", "-3"},
	}
	t.Run("same image in two simultaneous local clients", func(t *testing.T) {
		// Keep both real VM/Runtime/WM paths open at once. Neither client
		// needs Broker to select or render its independently saved background.
		windows := make([]*window, 0, 2)
		for _, team := range []string{"red", "blue"} {
			args := []string{"-B", filepath.Join(root, "app/map/launch_session.py"),
				"--client-dir", t.TempDir(), "--no-settings", "--team-color", team}
			args = append(args, backgroundArgs[team]...)
			w := openSessionWindow(t, "Session map - "+team, nil, nil, func(base string) *exec.Cmd {
				return exec.Command(python, append(args, "--", vm, program, "--config", base)...)
			})
			windows = append(windows, w)
		}
		var first []byte
		for index, w := range windows {
			w.mu.Lock()
			pixels := bytes.Clone(w.front.Pix)
			visible := w.visible && !w.closed && w.front.Bounds() == expected.Bounds()
			w.mu.Unlock()
			if !visible || !bytes.Equal(pixels, expected.Pix) {
				t.Fatalf("client %d did not render the supplied image", index)
			}
			if index == 0 {
				first = pixels
			} else if !bytes.Equal(first, pixels) {
				t.Fatal("the two clients displayed different background pixels")
			}
		}
	})
	t.Run("automatic background after an outside live fix", func(t *testing.T) {
		profile := t.TempDir()
		w := openSessionWindow(t, "Session map", nil, nil, func(base string) *exec.Cmd {
			cmd := exec.Command(python, "-B", filepath.Join(root, "tests/map-wm/auto_background_launcher.py"),
				profile, vm, program, base)
			cmd.Env = append(os.Environ(), "DISPLAY=offline-background-test")
			return cmd
		})
		waitMapBroker(t, "downloaded background and own position in the existing WM window", func() bool {
			w.mu.Lock()
			defer w.mu.Unlock()
			return w.visible && !w.closed &&
				w.front.RGBAAt(500, 400) == (color.RGBA{R: 80, G: 120, B: 200, A: 255}) &&
				w.front.RGBAAt(500, 639) == (color.RGBA{R: 12, G: 220, B: 34, A: 255}) &&
				w.front.RGBAAt(480, 320) == (color.RGBA{R: 255, G: 255, B: 255, A: 255})
		})
		data, err := os.ReadFile(filepath.Join(profile, "local-settings/settings.json"))
		if err != nil {
			t.Fatal(err)
		}
		var saved struct {
			LatitudeMin float64 `json:"latMin"`
			LatitudeMax float64 `json:"latMax"`
		}
		if err := json.Unmarshal(data, &saved); err != nil ||
			!(saved.LatitudeMin > 59.951 && saved.LatitudeMin < 60.02 && saved.LatitudeMax > 60.02) {
			t.Fatalf("new outside-phone bounds were not saved: %s (%v)", data, err)
		}
	})
	for _, view := range []struct {
		team   string
		args   []string
		fix    string
		title  string
		marker *image.Point
	}{
		{"red", []string{"--test-position", "1.75", "-5.25"}, "", "Session map - red | Own position (TEST)", &image.Point{X: 240, Y: 160}},
		{"blue", nil, "", "Session map - blue", nil},
		{"red", []string{"--manual-position", "1", "-3"}, "", "Session map - red | Own position (manual)", &image.Point{X: 959, Y: 639}},
		{"blue", []string{"--test-position", "1.5", "-6.001"}, "", "Session map - blue | Own position (TEST) - outside map", nil},
		{"red", []string{"--ip-position"}, `{"latitude":"1.5","longitude":"-4.5","accuracy":25}`,
			"Session map - red | IP estimate (radius 25 km)", &image.Point{X: 480, Y: 320}},
		{"blue", []string{"--ip-position"}, `{"latitude":"1.5","longitude":"-7"}`,
			"Session map - blue | IP estimate (radius unknown) - estimate center outside map", nil},
		{"red", []string{"--phone-position"}, `[1.25,-3.75,7]`,
			"Session map - red | Phone location (radius 7 m)", &image.Point{X: 720, Y: 480}},
		{"blue", []string{"--phone-position"}, `[1.5,-7,12]`,
			"Session map - blue | Phone location (radius 12 m) - outside map", nil},
	} {
		t.Run(view.title, func(t *testing.T) {
			args := []string{"-B", filepath.Join(root, "tests/map-wm/offline_session_launcher.py"), view.fix,
				filepath.Join(root, "app/map/launch_session.py"),
				"--client-dir", t.TempDir(), "--no-settings", "--team-color", view.team}
			args = append(args, backgroundArgs[view.team]...)
			args = append(args, view.args...)
			raster := expected
			if view.marker != nil {
				raster = expectedOwnPosition(expected, *view.marker)
			}
			showSessionBackground(t, python, args, vm, program, raster, view.title)
		})
	}
	t.Run("live phone positions in one window", func(t *testing.T) {
		livePhoneWindow(t, root, vm, program)
	})
	t.Run("settings clicks and view snapshots", func(t *testing.T) {
		settingsWindow(t, root, vm, program)
	})
	t.Run("tactical marks and Broker exchange", func(t *testing.T) {
		tacticalMarksWindow(t, root, vm, program)
	})
}

func expectedOwnPosition(background *image.RGBA, center image.Point) *image.RGBA {
	frame := image.NewRGBA(background.Bounds())
	copy(frame.Pix, background.Pix)
	white := color.RGBA{R: 255, G: 255, B: 255, A: 255}
	indigo := color.RGBA{R: 56, G: 46, B: 135, A: 255}
	for dy := -8; dy <= 8; dy++ {
		for dx := -8; dx <= 8; dx++ {
			dist := dx*dx + dy*dy
			switch {
			case dist <= 2*2:
				frame.SetRGBA(center.X+dx, center.Y+dy, white)
			case dist <= 6*6:
				frame.SetRGBA(center.X+dx, center.Y+dy, indigo)
			case dist <= 8*8:
				frame.SetRGBA(center.X+dx, center.Y+dy, white)
			}
		}
	}
	return frame
}

type sessionWindowBackend struct {
	*runtimeEventBackend
	title  chan string
	clicks <-chan backend.Event
}

func (b *sessionWindowBackend) Create(cfg backend.WindowConfig) (backend.Window, error) {
	w, err := b.runtimeEventBackend.Create(cfg)
	if err == nil {
		b.title <- cfg.Title
		if b.clicks != nil {
			return &sessionPointerWindow{w.(*runtimeEventWindow), b.clicks}, nil
		}
	}
	return w, err
}

type sessionPointerWindow struct {
	*runtimeEventWindow
	clicks <-chan backend.Event
}

func (w *sessionPointerWindow) PollEvents(opts backend.EventOptions) ([]backend.Event, error) {
	if opts.PointerClicks {
		select {
		case click := <-w.clicks:
			return []backend.Event{click}, nil
		default:
		}
	}
	return w.runtimeEventWindow.PollEvents(opts)
}

func showSessionBackground(t *testing.T, python string, args []string, vm, program string, expected *image.RGBA, wantTitle string) {
	t.Helper()
	w := openSessionWindow(t, wantTitle, nil, nil, func(base string) *exec.Cmd {
		return exec.Command(python, append(args, "--", vm, program, "--config", base)...)
	})
	w.mu.Lock()
	defer w.mu.Unlock()
	if !w.visible || w.closed || w.front.Bounds() != expected.Bounds() || !bytes.Equal(w.front.Pix, expected.Pix) {
		t.Fatalf("%s: displayed raster differs from the expected local view", wantTitle)
	}
}

func openSessionWindow(t *testing.T, wantTitle string, app map[string]any, clicks <-chan backend.Event, command func(string) *exec.Cmd) *window {
	t.Helper()
	// Use short private socket paths regardless of the build tree's location.
	dir, err := os.MkdirTemp("/tmp", "tac-bg-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(dir) })
	b := &sessionWindowBackend{
		runtimeEventBackend: &runtimeEventBackend{observedBackend: &observedBackend{Backend: New()}, closeRequests: make(chan struct{}, 1)},
		title:               make(chan string, 1),
		clicks:              clicks,
	}
	wm := &server.Server{Backend: b, SocketPath: filepath.Join(dir, "wm"), EventSocketPath: filepath.Join(dir, "events")}
	ctx, cancel := context.WithCancel(context.Background())
	wmDone := make(chan error, 1)
	go func() { wmDone <- wm.Run(ctx) }()
	t.Cleanup(func() { cancel(); waitRuntimeExit(t, wmDone) })
	waitMapBroker(t, "private WM sockets", func() bool {
		_, a := os.Stat(wm.SocketPath)
		_, e := os.Stat(wm.EventSocketPath)
		return a == nil && e == nil
	})
	host := map[string]any{"wmSocket": wm.SocketPath, "wmEventSocket": wm.EventSocketPath}
	if app != nil {
		host["app"] = app
	}
	config, err := json.Marshal(host)
	if err != nil {
		t.Fatal(err)
	}
	base := filepath.Join(dir, "client.json")
	if err := os.WriteFile(base, config, 0600); err != nil {
		t.Fatal(err)
	}
	cmd := command(base)
	var logs mapBrokerLog
	cmd.Stdout, cmd.Stderr = &logs, &logs
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	exited := make(chan error, 1)
	go func() { exited <- cmd.Wait() }()
	t.Cleanup(func() {
		b.closeRequests <- struct{}{}
		select {
		case err := <-exited:
			if err != nil {
				t.Errorf("Map exited: %v\n%s", err, logs.String())
			}
		case <-time.After(5 * time.Second):
			_ = cmd.Process.Kill()
			<-exited
			t.Errorf("Map failed to close after a window-close event\n%s", logs.String())
		}
		if !t.Failed() {
			assertRuntimeWindowClosed(t, b.observedBackend)
		}
	})
	waitMapBroker(t, "Map to display the local background", func() bool {
		return slices.Contains(b.sequence(), "SHOW")
	})
	if title := <-b.title; title != wantTitle {
		t.Fatalf("Map title %q, want %q", title, wantTitle)
	}
	b.Backend.mu.Lock()
	defer b.Backend.mu.Unlock()
	return b.Backend.w
}

func sessionHostChannel(t *testing.T) (*net.UnixConn, *os.File) {
	t.Helper()
	dir := t.TempDir()
	address := &net.UnixAddr{Name: filepath.Join(dir, "live"), Net: "unixpacket"}
	listener, err := net.ListenUnix("unixpacket", address)
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	writer, err := net.DialUnix("unixpacket", nil, address)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = writer.Close() })
	reader, err := listener.AcceptUnix()
	if err != nil {
		t.Fatal(err)
	}
	defer reader.Close()
	stdin, err := reader.File()
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = stdin.Close() })
	return writer, stdin
}

func livePhoneWindow(t *testing.T, root, vm, program string) {
	t.Helper()
	path := filepath.Join(t.TempDir(), "map.png")
	background := writeBackgroundPNG(t, path)
	assets := filepath.Join(root, "app/map/assets/map-ui")
	app := map[string]any{"image": path, "uiDirectory": "", "teamColor": "red",
		"ownPositionSource": "phone-live", "liveAssets": assets,
		"latMin": 1, "latMax": 2, "lonMin": -6, "lonMax": -3}
	writer, stdin := sessionHostChannel(t)
	w := openSessionWindow(t, "Session map - red | Live phone location", app, nil, func(config string) *exec.Cmd {
		cmd := exec.Command(vm, program, "--config", config)
		cmd.Stdin = stdin
		return cmd
	})
	for _, frame := range []struct {
		packet string
		label  string
		point  *image.Point
		radius int
	}{
		{"", "waiting", nil, -1},
		{`{"status":"fix","latitude":1.5,"longitude":-4.5,"accuracyM":7}`, "fix", &image.Point{X: 480, Y: 320}, 7},
		{`{"status":"fix","latitude":1,"longitude":-3,"accuracyM":12}`, "fix", &image.Point{X: 959, Y: 639}, 12},
		{`{"status":"fix","latitude":1.5,"longitude":-6.01,"accuracyM":42}`, "outside", nil, 42},
		{`{"status":"fix","latitude":1.75,"longitude":-5.25,"accuracyM":5}`, "fix", &image.Point{X: 240, Y: 160}, 5},
		{`{"status":"stale"}`, "stale", nil, -1},
		{`{"status":"unavailable"}`, "unavailable", nil, -1},
		{`{"status":"fix","latitude":2,"longitude":-6,"accuracyM":0}`, "fix", &image.Point{}, 0},
		{`{"status":"stopped"}`, "stopped", nil, -1},
		{`{"status":"waiting"}`, "waiting", nil, -1},
		{`{"status":"fix","latitude":1.5,"longitude":-4.5,"accuracyM":9}`, "fix", &image.Point{X: 480, Y: 320}, 9},
		{`{"status":"denied"}`, "denied", nil, -1},
	} {
		if frame.packet != "" {
			if _, err := writer.Write([]byte(frame.packet)); err != nil {
				t.Fatal(err)
			}
		}
		raster := background
		if frame.point != nil {
			raster = expectedOwnPosition(background, *frame.point)
		}
		// Use the backend's bitmap loader for the labels and compare the entire
		// presented frame. This catches old markers left on the background.
		want := &window{back: image.NewRGBA(image.Rect(0, 0, 960, 668))}
		draw.Draw(want.back, want.back.Bounds(), image.White, image.Point{}, draw.Src)
		draw.Draw(want.back, raster.Bounds(), raster, image.Point{}, draw.Src)
		if err := want.DrawImage(filepath.Join(assets, "phone-"+frame.label+".png"), 4, 643, 292, 22); err != nil {
			t.Fatal(err)
		}
		if frame.radius >= 0 {
			for i, digit := range strconv.Itoa(frame.radius) {
				if err := want.DrawImage(filepath.Join(assets, string(digit)+".png"), 300+i*12, 646, 12, 16); err != nil {
					t.Fatal(err)
				}
			}
		}
		waitMapBroker(t, "phone "+frame.label+" "+frame.packet, func() bool {
			w.mu.Lock()
			defer w.mu.Unlock()
			return w.visible && !w.closed && w.front.Bounds() == want.back.Bounds() && bytes.Equal(w.front.Pix, want.back.Pix)
		})
	}
}

func settingsWindow(t *testing.T, root, vm, program string) {
	t.Helper()
	assets := filepath.Join(root, "app/map/assets/map-ui")
	path := filepath.Join(t.TempDir(), "map.png")
	writeBackgroundPNG(t, path)
	snapshot := map[string]any{"image": path, "latMin": 1, "latMax": 2, "lonMin": -6, "lonMax": -3,
		"latitude": 1.5, "longitude": -4.5, "status": "phone", "accuracyM": 7}
	encode := func() []byte {
		packet, err := json.Marshal(snapshot)
		if err != nil {
			t.Fatal(err)
		}
		return packet
	}
	app := map[string]any{"teamColor": "blue", "settingsAssets": assets, "initialView": string(encode())}
	host, stdin := sessionHostChannel(t)
	clicks := make(chan backend.Event, 4)
	w := openSessionWindow(t, "Session map", app, clicks, func(config string) *exec.Cmd {
		cmd := exec.Command(vm, program, "--config", config)
		cmd.Stdin = stdin
		return cmd
	})
	checkView := func(label string, x, y, radius int, outside bool) {
		t.Helper()
		want := &window{back: image.NewRGBA(image.Rect(0, 0, 960, 668))}
		draw.Draw(want.back, want.back.Bounds(), image.White, image.Point{}, draw.Src)
		drawImage := func(path string, x, y, width, height int) {
			if err := want.DrawImage(path, x, y, width, height); err != nil {
				t.Fatal(err)
			}
		}
		drawImage(snapshot["image"].(string), 0, 0, 960, 640)
		if _, ok := snapshot["accuracyX"]; ok {
			drawImage(filepath.Join(assets, "accuracy.png"), x-86, y-57, 172, 114)
		}
		if x >= 0 {
			want.back = expectedOwnPosition(want.back, image.Pt(x, y))
		}
		if label != "" {
			drawImage(filepath.Join(assets, label+".png"), 4, 643, 292, 22)
		}
		if radius >= 0 {
			for col, digit := range strconv.Itoa(radius) {
				drawImage(filepath.Join(assets, string(digit)+".png"), 300+12*col, 646, 12, 16)
			}
		}
		if outside {
			drawImage(filepath.Join(assets, "view-outside.png"), 460, 643, 292, 22)
		}
		drawImage(filepath.Join(assets, "settings-gear.png"), 12, 12, 44, 44)
		waitMapBroker(t, "snapshot "+label, func() bool {
			w.mu.Lock()
			defer w.mu.Unlock()
			return w.visible && !w.closed && bytes.Equal(w.front.Pix, want.back.Pix)
		})
	}
	checkView("view-phone", 480, 320, 7, false)
	// A click just outside must produce no host action.
	var response [8192]byte
	clicks <- backend.Event{Name: "pointer_click", X: 56, Y: 34}
	host.SetReadDeadline(time.Now().Add(300 * time.Millisecond))
	if _, err := host.Read(response[:]); !os.IsTimeout(err) {
		t.Fatalf("unexpected host action outside the gear: %v", err)
	}
	clicks <- backend.Event{Name: "pointer_click", X: 12, Y: 12}
	host.SetReadDeadline(time.Now().Add(5 * time.Second))
	if n, err := host.Read(response[:]); err != nil || string(response[:n]) != "settings" {
		t.Fatalf("expected settings action, got %q (%v)", response[:n], err)
	}
	update := func() {
		if _, err := host.Write(encode()); err != nil {
			t.Fatal(err)
		}
	}
	// The panel is presented in the same window and takes over keyboard
	// and pointer input until a normal snapshot restores the map.
	snapshot["settingsPanel"] = path
	update()
	panel := &window{back: image.NewRGBA(image.Rect(0, 0, 960, 668))}
	if err := panel.DrawImage(path, 0, 0, 960, 668); err != nil {
		t.Fatal(err)
	}
	waitMapBroker(t, "settings panel on the existing map window", func() bool {
		w.mu.Lock()
		defer w.mu.Unlock()
		return w.visible && !w.closed && bytes.Equal(w.front.Pix, panel.back.Pix)
	})
	for _, step := range []struct {
		input backend.Event
		want  map[string]any
	}{
		{backend.Event{Name: "pointer_click", X: 0, Y: 150}, map[string]any{"event": "pointer_click", "x": 0.0, "y": 150.0}},
		{backend.Event{Name: "text_input", Text: `План "Б".png`}, map[string]any{"event": "text_input", "text": `План "Б".png`}},
		{backend.Event{Name: "key_press", Key: "escape"}, map[string]any{"event": "key_press", "key": "escape"}},
	} {
		clicks <- step.input
		host.SetReadDeadline(time.Now().Add(5 * time.Second))
		n, err := host.Read(response[:])
		var event map[string]any
		if err != nil || json.Unmarshal(response[:n], &event) != nil || !maps.Equal(event, step.want) {
			t.Fatalf("panel input %v: got %q (%v)", step.input, response[:n], err)
		}
	}
	delete(snapshot, "settingsPanel")
	update()
	checkView("view-phone", 480, 320, 7, false)
	// Map draws no compass: a heading in the view changes nothing.
	snapshot["status"], snapshot["accuracyX"], snapshot["accuracyY"], snapshot["headingDeg"] = "fix", 86, 57, 27
	update()
	checkView("phone-fix", 480, 320, 7, false)
	delete(snapshot, "accuracyX")
	delete(snapshot, "accuracyY")
	delete(snapshot, "headingDeg")
	snapshot["status"] = "phone"
	// Apply a different image and bounds with the same last coordinates.
	snapshot["image"] = filepath.Join(root, "app/map/assets/test-map.png")
	snapshot["lonMin"] = -5
	update()
	checkView("view-phone", 240, 320, 7, false)
	snapshot["status"], snapshot["accuracyKm"], snapshot["longitude"] = "ip", 31, -7
	update()
	checkView("view-ip", -1, -1, 31, true)
	snapshot["status"] = "stopped"
	update()
	checkView("phone-stopped", -1, -1, -1, false)
}

// tacticalMarksWindow drives the desktop Map as a Tactical App client (#187): an Analyzer
// Observation arrives over IPC and appears at once, is published while the Broker link is
// open, and an aggregated Target from `targets.updated` appears at its own position. The fill
// shows the team relative to the own red team: green, red, or gray for unknown.
func tacticalMarksWindow(t *testing.T, root, vm, program string) {
	t.Helper()
	assets := filepath.Join(root, "app/map/assets/map-ui")
	path := filepath.Join(t.TempDir(), "map.png")
	writeBackgroundPNG(t, path)
	view := map[string]any{"image": path, "latMin": 1, "latMax": 2, "lonMin": -6, "lonMax": -3,
		"status": "background", "teamColor": "red"}
	encode := func() []byte {
		packet, err := json.Marshal(view)
		if err != nil {
			t.Fatal(err)
		}
		return packet
	}
	// A short socket path stays within the Unix limit wherever TMPDIR points.
	socketDir, err := os.MkdirTemp("/tmp", "tac-ipc-")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = os.RemoveAll(socketDir) })
	ipc := filepath.Join(socketDir, "ipc.sock")
	app := map[string]any{"teamColor": "red", "settingsAssets": assets, "initialView": string(encode()),
		"tacticalMarks": "on"}
	host, stdin := sessionHostChannel(t)
	w := openSessionWindow(t, "Session map", app, nil, func(config string) *exec.Cmd {
		data, err := os.ReadFile(config)
		var launch map[string]any
		if err == nil {
			err = json.Unmarshal(data, &launch)
		}
		if err != nil {
			t.Fatal(err)
		}
		launch["ipcSocket"] = ipc
		if data, err = json.Marshal(launch); err != nil || os.WriteFile(config, data, 0600) != nil {
			t.Fatal("cannot add the IPC socket to the Map launch config")
		}
		cmd := exec.Command(vm, program, "--config", config)
		cmd.Stdin = stdin
		return cmd
	})
	pixel := func(x, y int) color.RGBA {
		w.mu.Lock()
		defer w.mu.Unlock()
		return w.front.RGBAAt(x, y)
	}
	observe := func(team string, latitude, longitude float64) {
		t.Helper()
		message, err := json.Marshal(map[string]any{"type": "OBSERVATION", "observerId": "phone-A",
			"team": team, "latitude": latitude, "longitude": longitude,
			"confidence": 0.5, "timestamp": time.Now().UnixMilli()})
		if err != nil {
			t.Fatal(err)
		}
		conn, err := net.Dial("unix", ipc)
		if err != nil {
			t.Fatal(err)
		}
		defer conn.Close()
		if _, err := conn.Write(append(message, '\n')); err != nil {
			t.Fatal(err)
		}
	}
	localRing := color.RGBA{R: 52, G: 124, B: 170, A: 255}
	white := color.RGBA{R: 255, G: 255, B: 255, A: 255}
	// The fill blended over its opaque ring, 8 pixels right of the center.
	fill := func(ring color.RGBA, c backend.Color) color.RGBA {
		oracle := &window{back: image.NewRGBA(image.Rect(0, 0, 32, 32))}
		if oracle.DrawCircle(16, 16, 13, backend.Color{R: ring.R, G: ring.G, B: ring.B, A: 255}) != nil ||
			oracle.DrawCircle(16, 16, 10, c) != nil {
			t.Fatal("cannot draw the expected mark")
		}
		return oracle.back.RGBAAt(16+8, 16)
	}
	// Confidence 0.5 and probability 0.8 give the alphas 159 and 217.
	teammate := backend.Color{R: 42, G: 148, B: 88, A: 159}
	opponent := backend.Color{R: 196, G: 72, B: 48, A: 159}
	unknown := backend.Color{R: 128, G: 128, B: 128, A: 217}

	// The local Observation is drawn before any Broker exists: (1.5, -4.5) is the center.
	observe("red", 1.5, -4.5)
	waitMapBroker(t, "local Observation mark", func() bool { return pixel(480+12, 320) == localRing })
	if got, want := pixel(480+8, 320), fill(localRing, teammate); got != want {
		t.Fatalf("own team fill %v, want %v", got, want)
	}

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer listener.Close()
	session := "0123456789abcdef01234567"
	view["brokerSession"], view["brokerHost"] = session, "127.0.0.1"
	view["brokerPort"], view["brokerProbe"] = listener.Addr().(*net.TCPAddr).Port, 1
	if _, err := host.Write(encode()); err != nil {
		t.Fatal(err)
	}
	_ = listener.(*net.TCPListener).SetDeadline(time.Now().Add(5 * time.Second))
	conn, err := listener.Accept()
	if err != nil {
		t.Fatal(err)
	}
	defer conn.Close()
	_ = conn.SetDeadline(time.Now().Add(8 * time.Second))
	lines := bufio.NewReader(conn)
	expect := func(want string) string {
		t.Helper()
		line, err := lines.ReadString('\n')
		if err != nil || !strings.HasPrefix(line, want) {
			t.Fatalf("Broker received %q (%v), want prefix %q", line, err, want)
		}
		return strings.TrimSuffix(strings.TrimPrefix(line, want), "\n")
	}
	expect("SUB health.map." + session + "\n")
	expect("SUB targets.updated\n")
	expect("PUB health.map." + session + ` {"seq":1}` + "\n")

	// While the link is open, each new Observation is published with exactly six fields.
	observe("blue", 1.75, -5.25)
	var published map[string]any
	if err := json.Unmarshal([]byte(expect("PUB observations ")), &published); err != nil {
		t.Fatal(err)
	}
	if len(published) != 6 || published["team"] != "blue" || published["observerId"] != "phone-A" ||
		published["latitude"] != 1.75 || published["longitude"] != -5.25 || published["confidence"] != 0.5 {
		t.Fatalf("unexpected published Observation %v", published)
	}
	waitMapBroker(t, "second local mark", func() bool { return pixel(240+12, 160) == localRing })
	if got, want := pixel(240+8, 160), fill(localRing, opponent); got != want {
		t.Fatalf("opponent fill %v, want %v", got, want)
	}

	// An aggregated Target of an unknown team is drawn gray with a white ring at (1.25, -3.75).
	target := fmt.Sprintf(`{"targetId":"phone-B:1","team":"unknown","latitude":1.25,"longitude":-3.75,"probability":0.8,"lastSeenAt":%d}`,
		time.Now().UnixMilli())
	if _, err := fmt.Fprintf(conn, "MSG targets.updated %s\n", target); err != nil {
		t.Fatal(err)
	}
	waitMapBroker(t, "aggregated Target mark", func() bool { return pixel(720+12, 480) == white })
	if got, want := pixel(720+8, 480), fill(white, unknown); got != want {
		t.Fatalf("unknown team fill %v, want %v", got, want)
	}
	if pixel(480+12, 320) != localRing {
		t.Fatal("a Target of another team must not clear the local mark")
	}

	// A newer blue Target 56 km south of the blue local mark is another player: the mark stays.
	target = fmt.Sprintf(`{"targetId":"phone-C:1","team":"blue","latitude":1.25,"longitude":-5.25,"probability":0.8,"lastSeenAt":%d}`,
		time.Now().UnixMilli())
	if _, err := fmt.Fprintf(conn, "MSG targets.updated %s\n", target); err != nil {
		t.Fatal(err)
	}
	waitMapBroker(t, "far same-team Target mark", func() bool { return pixel(240+12, 480) == white })
	if pixel(240+12, 160) != localRing {
		t.Fatal("a far Target of the same team must not clear the local mark")
	}

	// A newer Target of the same team at the local position replaces the local evidence, which
	// would be drawn on top.
	target = fmt.Sprintf(`{"targetId":"phone-B:2","team":"red","latitude":1.5,"longitude":-4.5,"probability":0.6,"lastSeenAt":%d}`,
		time.Now().UnixMilli())
	if _, err := fmt.Fprintf(conn, "MSG targets.updated %s\n", target); err != nil {
		t.Fatal(err)
	}
	waitMapBroker(t, "Target replacing the local mark", func() bool { return pixel(480+12, 320) == white })
}
