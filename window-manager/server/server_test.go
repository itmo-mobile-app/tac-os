package server

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"net"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
	"github.com/itmo-mobile-app/tac-os/window-manager/protocol"
)

type testWindow struct {
	closeEvents chan struct{}
	clicks      chan backend.Event
	frames      int
	images      int
	circles     int
	presents    int
}

func (w *testWindow) Show() error  { return nil }
func (w *testWindow) Close() error { return nil }

func (w *testWindow) PollEvents(_ backend.EventOptions) ([]backend.Event, error) {
	select {
	case <-w.closeEvents:
		return []backend.Event{{Name: "window_close"}}, nil
	case click := <-w.clicks:
		return []backend.Event{click}, nil
	default:
		return nil, nil
	}
}

func (w *testWindow) BeginFrame(_ backend.Color) error {
	w.frames++
	return nil
}

func (w *testWindow) DrawImage(_ string, _, _, _, _ int) error {
	w.images++
	return nil
}

func (w *testWindow) DrawCircle(_, _, _ int, _ backend.Color) error {
	w.circles++
	return nil
}

func (w *testWindow) Present() error {
	w.presents++
	return nil
}

var _ backend.DrawingWindow = (*testWindow)(nil)

type testBackend struct{ window *testWindow }

type previewTestWindow struct {
	testWindow
	id     int64
	closed bool
}

func (w *previewTestWindow) X11WindowID() (int64, error) { return w.id, nil }
func (w *previewTestWindow) Close() error                { w.closed = true; return nil }

type previewTestResponse struct {
	OK           bool   `json:"ok"`
	Message      string `json:"message"`
	X11Window    *int64 `json:"x11_window"`
	PreviewLease *int64 `json:"preview_lease"`
}

func previewRequest(t *testing.T, s *Server, name, windowID string, lease int64) previewTestResponse {
	t.Helper()
	peer, client := net.Pipe()
	defer client.Close()
	if err := client.SetDeadline(time.Now().Add(time.Second)); err != nil {
		t.Fatal(err)
	}
	done := make(chan error, 1)
	req := protocol.Request{Command: name, WindowID: windowID, PreviewLease: lease}
	go func() { done <- s.handleRequest(peer, req, nil) }()
	var resp previewTestResponse
	line, err := bufio.NewReader(client).ReadBytes('\n')
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(line, &resp); err != nil {
		t.Fatal(err)
	}
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	return resp
}

func TestPreviewSurface(t *testing.T) {
	preview := &previewTestWindow{id: 0x640002}
	for _, tc := range []struct {
		name     string
		window   backend.Window
		windowID string
		want     int64
	}{
		{"created", preview, "preview", preview.id},
		{"default current window", preview, "", preview.id},
		{"wrong window", preview, "other", 0},
		{"before create", nil, "preview", 0},
		{"backend without surface", &testWindow{}, "preview", 0},
		{"invalid handle", &previewTestWindow{}, "preview", 0},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := Server{window: tc.window, windowID: "preview"}
			peer, owner := net.Pipe()
			defer owner.Close()
			defer peer.Close()
			s.eventClients = map[net.Conn]struct{}{peer: {}}
			resp := previewRequest(t, &s, "PREVIEW_SURFACE", tc.windowID, 0)
			if tc.want == 0 {
				if resp.OK || resp.X11Window != nil || resp.PreviewLease != nil || resp.Message == "" {
					t.Fatalf("expected an error without a handle, got %+v", resp)
				}
			} else if !resp.OK || resp.X11Window == nil || *resp.X11Window != tc.want ||
				resp.PreviewLease == nil || *resp.PreviewLease <= 0 {
				t.Fatalf("expected handle %d, got %+v", tc.want, resp)
			}
		})
	}
}

func TestPreviewCloseAndRelease(t *testing.T) {
	requests := make(chan struct{}, 1)
	w := &previewTestWindow{testWindow: testWindow{closeEvents: requests}, id: 1}
	s := &Server{window: w, windowID: "map"}
	if resp := previewRequest(t, s, "PREVIEW_SURFACE", "map", 0); resp.OK {
		t.Fatal("surface acquired without an event subscription")
	}
	conn, owner := net.Pipe()
	defer conn.Close()
	defer owner.Close()
	s.eventClients = map[net.Conn]struct{}{conn: {}}
	first := previewRequest(t, s, "PREVIEW_SURFACE", "map", 0)
	if !first.OK || first.PreviewLease == nil || *first.PreviewLease <= 0 {
		t.Fatalf("first acquisition: %+v", first)
	}
	if resp := previewRequest(t, s, "RELEASE_PREVIEW", "map", *first.PreviewLease); !resp.OK || w.closed {
		t.Fatalf("ordinary release: %+v, window closed: %v", resp, w.closed)
	}
	second := previewRequest(t, s, "PREVIEW_SURFACE", "map", 0)
	if !second.OK || second.PreviewLease == nil || *second.PreviewLease <= 0 || *second.PreviewLease == *first.PreviewLease {
		t.Fatalf("reacquisition must return a new lease: %+v", second)
	}
	for _, cmd := range []string{"CLOSE", "QUIT", "PREVIEW_SURFACE"} {
		if resp := previewRequest(t, s, cmd, "map", 0); resp.OK || w.closed {
			t.Fatalf("%s should leave an acquired surface in place", cmd)
		}
	}
	var event protocol.Response
	received := make(chan error, 1)
	go func() {
		line, err := bufio.NewReader(owner).ReadBytes('\n')
		if err == nil {
			err = json.Unmarshal(line, &event)
		}
		received <- err
	}()
	requests <- struct{}{}
	if err := s.pollWindowEvents(); err != nil {
		t.Fatal(err)
	}
	if err := <-received; err != nil || event.Event != "window_close" || event.WindowID != "map" || w.closed {
		t.Fatalf("native close: %+v, error %v, window closed: %v", event, err, w.closed)
	}
	// A repeated native close cannot send a second event or destroy the surface.
	requests <- struct{}{}
	if err := s.pollWindowEvents(); err != nil || w.closed || len(s.eventClients) != 1 {
		t.Fatalf("duplicate native close: error %v, window closed: %v", err, w.closed)
	}
	for _, wrong := range []int64{0, -1, *first.PreviewLease} {
		resp := previewRequest(t, s, "RELEASE_PREVIEW", "map", wrong)
		if resp.OK || resp.Message == "" || w.closed || s.previewOwner != conn || !s.previewClosePending {
			t.Fatalf("invalid lease %d affected pending close: %+v", wrong, resp)
		}
	}
	if resp := previewRequest(t, s, "RELEASE_PREVIEW", "map", *second.PreviewLease); !resp.OK || !w.closed || s.window != nil {
		t.Fatalf("release did not finish the pending native close: %+v", resp)
	}
}

func TestPreviewOwnerDisconnect(t *testing.T) {
	w := &previewTestWindow{id: 1}
	conn, owner := net.Pipe()
	defer conn.Close()
	defer owner.Close()
	s := &Server{window: w, windowID: "map", eventClients: map[net.Conn]struct{}{conn: {}}}
	if resp := previewRequest(t, s, "PREVIEW_SURFACE", "map", 0); !resp.OK {
		t.Fatal(resp.Message)
	}
	done := make(chan struct{})
	go func() { s.watchEventClient(conn); close(done) }()
	_ = owner.Close()
	<-done
	if err := s.pollWindowEvents(); err != nil || !w.closed || s.window != nil {
		t.Fatalf("owner disconnect did not release orphaned window: %v", err)
	}
}

func TestPointerEventsReachOnlyTheOptedInSubscriber(t *testing.T) {
	w := &testWindow{clicks: make(chan backend.Event, 1)}
	s := &Server{window: w, windowID: "map", eventClients: make(map[net.Conn]struct{})}
	if previewRequest(t, s, "ENABLE_POINTER_EVENTS", "map", 0).OK {
		t.Fatal("enabled pointer events without a subscriber")
	}
	peer, owner := net.Pipe()
	defer peer.Close()
	defer owner.Close()
	s.eventClients[peer] = struct{}{}
	if previewRequest(t, s, "ENABLE_POINTER_EVENTS", "other", 0).OK {
		t.Fatal("enabled pointer events for a different window")
	}
	if resp := previewRequest(t, s, "ENABLE_POINTER_EVENTS", "map", 0); !resp.OK {
		t.Fatal(resp.Message)
	}

	observerPeer, observer := net.Pipe()
	defer observerPeer.Close()
	defer observer.Close()
	s.eventClients[observerPeer] = struct{}{}
	decoder := json.NewDecoder(owner)
	for _, input := range []backend.Event{
		{Name: "pointer_click"},
		{Name: "pointer_wheel", X: 3, DY: -1},
		{Name: "pointer_drag", Y: 12, DX: -2},
		{Name: "pointer_drag", X: 17, DY: -5},
	} {
		w.clicks <- input
		polled := make(chan error, 1)
		go func() { polled <- s.pollWindowEvents() }()
		_ = owner.SetReadDeadline(time.Now().Add(time.Second))
		var event protocol.Response
		if err := decoder.Decode(&event); err != nil {
			t.Fatal(err)
		}
		if err := <-polled; err != nil {
			t.Fatal(err)
		}
		if !event.OK || event.Event != input.Name || event.WindowID != "map" ||
			event.X == nil || *event.X != input.X || event.Y == nil || *event.Y != input.Y ||
			(event.DX != nil) != (input.Name == "pointer_drag") || (event.DX != nil && *event.DX != input.DX) ||
			(event.DY != nil) != (input.Name != "pointer_click") || (event.DY != nil && *event.DY != input.DY) {
			t.Fatalf("unexpected pointer event for %+v: %+v", input, event)
		}
	}
	// A write to the passive pipe would have timed out and removed it.
	if _, ok := s.eventClients[observerPeer]; !ok {
		t.Fatal("delivered a pointer event to a close-only subscriber")
	}
	for _, ownerField := range []*net.Conn{&s.textOwner, &s.previewOwner} {
		*ownerField = peer
		for _, name := range []string{"pointer_wheel", "pointer_drag"} {
			w.clicks <- backend.Event{Name: name, DY: 1}
			if err := s.pollWindowEvents(); err != nil {
				t.Fatal(err)
			}
			if _, ok := s.eventClients[peer]; !ok {
				t.Fatalf("delivered %s during editing or preview", name)
			}
		}
		*ownerField = nil
	}
	if err := s.closeWindow(); err != nil || s.pointerOwner != nil {
		t.Fatalf("pointer subscription survived window closure: %v", err)
	}
}

func TestSocketPathOwnership(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "events")
	if err := os.WriteFile(path, []byte("keep"), 0600); err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Second)
	defer cancel()
	s := Server{SocketPath: filepath.Join(dir, "commands"), EventSocketPath: path, Backend: &testBackend{}}
	if err := s.Run(ctx); err == nil {
		t.Fatal("accepted an existing file as an event socket")
	}
	if data, err := os.ReadFile(path); err != nil || string(data) != "keep" {
		t.Fatal("existing file changed")
	}
	if _, err := os.Stat(s.SocketPath); !os.IsNotExist(err) {
		t.Fatal("command socket left after failed startup")
	}
	s.EventSocketPath = s.SocketPath
	if err := s.Run(ctx); err == nil {
		t.Fatal("used the same socket for commands and events")
	}
	live, err := listenSocket(s.SocketPath)
	if err != nil {
		t.Fatal(err)
	}
	defer live.Close()
	if _, err := listenSocket(s.SocketPath); err == nil {
		t.Fatal("replaced the original listener")
	}
	dialSocket(t, s.SocketPath)
	// Simulate a listener that exited without taking its filesystem entry with it.
	live.(*net.UnixListener).SetUnlinkOnClose(false)
	if err := live.Close(); err != nil {
		t.Fatal(err)
	}
	recovered, err := listenSocket(s.SocketPath)
	if err != nil {
		t.Fatalf("reopen stale socket: %v", err)
	}
	recovered.Close()
}

func (b *testBackend) Create(_ backend.WindowConfig) (backend.Window, error) {
	return b.window, nil
}

func dialSocket(t *testing.T, socket string) net.Conn {
	t.Helper()
	conn, err := net.DialTimeout("unix", socket, 2*time.Second)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	return conn
}

func command(t *testing.T, socket, name string) protocol.Response {
	t.Helper()
	conn := dialSocket(t, socket)
	_ = conn.SetDeadline(time.Now().Add(2 * time.Second))
	if err := json.NewEncoder(conn).Encode(protocol.Request{Command: name, WindowID: "map"}); err != nil {
		t.Fatal(err)
	}
	var response protocol.Response
	if err := json.NewDecoder(conn).Decode(&response); err != nil {
		t.Fatal(err)
	}
	return response
}
func commandRequest(t *testing.T, socket string, req protocol.Request) protocol.Response {
	t.Helper()

	conn := dialSocket(t, socket)
	_ = conn.SetDeadline(time.Now().Add(2 * time.Second))

	if err := json.NewEncoder(conn).Encode(req); err != nil {
		t.Fatal(err)
	}

	var response protocol.Response
	if err := json.NewDecoder(conn).Decode(&response); err != nil {
		t.Fatal(err)
	}

	return response
}

func TestCommandsAndEventsRemainResponsiveToPartialClients(t *testing.T) {
	dir := t.TempDir()
	socket := filepath.Join(dir, "commands.sock")
	events := filepath.Join(dir, "events.sock")
	w := &testWindow{closeEvents: make(chan struct{}, 1)}
	wm := &Server{SocketPath: socket, EventSocketPath: events, Backend: &testBackend{window: w}}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	go func() { done <- wm.Run(ctx) }()
	defer func() {
		cancel()
		select {
		case err := <-done:
			if err != nil {
				t.Errorf("server exited: %v", err)
			}
		case <-time.After(2 * time.Second):
			t.Error("server did not shut down")
		}
	}()

	deadline := time.Now().Add(2 * time.Second)
	for {
		if _, err := os.Stat(events); err == nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("event socket did not appear")
		}
		time.Sleep(time.Millisecond)
	}

	eventConn := dialSocket(t, events)
	_ = eventConn.SetReadDeadline(time.Now().Add(2 * time.Second))
	decoder := json.NewDecoder(eventConn)
	var subscribed protocol.Response
	if err := decoder.Decode(&subscribed); err != nil {
		t.Fatal(err)
	}
	if !subscribed.OK {
		t.Fatalf("event subscription failed: %+v", subscribed)
	}
	for _, name := range []string{"CREATE", "SHOW", "CLOSE", "CREATE", "SHOW"} {
		if response := command(t, socket, name); !response.OK {
			t.Fatalf("%s failed: %+v", name, response)
		}
	}

	stalled := dialSocket(t, socket)
	if _, err := fmt.Fprint(stalled, "{\"command\":"); err != nil {
		t.Fatal(err)
	}
	w.closeEvents <- struct{}{}
	var event protocol.Response
	_ = eventConn.SetReadDeadline(time.Now().Add(time.Second))
	if err := decoder.Decode(&event); err != nil {
		t.Fatalf("close event blocked by incomplete client: %v", err)
	}
	if event.Event != "window_close" || event.WindowID != "map" {
		t.Fatalf("unexpected window event: %+v", event)
	}
}
func TestDrawingCommands(t *testing.T) {
	dir := t.TempDir()
	socket := filepath.Join(dir, "drawing.sock")
	events := filepath.Join(dir, "events.sock")

	w := &testWindow{closeEvents: make(chan struct{}, 1)}
	wm := &Server{
		SocketPath:      socket,
		EventSocketPath: events,
		Backend:         &testBackend{window: w},
	}

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	done := make(chan error, 1)
	go func() {
		done <- wm.Run(ctx)
	}()

	t.Cleanup(func() {
		cancel()
		select {
		case err := <-done:
			if err != nil {
				t.Errorf("server exited: %v", err)
			}
		case <-time.After(2 * time.Second):
			t.Error("server did not shut down")
		}
	})

	deadline := time.Now().Add(2 * time.Second)
	for {
		if _, err := os.Stat(socket); err == nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("command socket did not appear")
		}
		time.Sleep(time.Millisecond)
	}
	createResp := commandRequest(t, socket, protocol.Request{
		Command:  "CREATE",
		WindowID: "map",
		Width:    640,
		Height:   480,
		Title:    "Test Map",
	})
	if !createResp.OK {
		t.Fatalf("CREATE failed: %+v", createResp)
	}
	color := &protocol.Color{R: 20, G: 30, B: 40, A: 255}
	x, y := 100, 120

	requests := []protocol.Request{
		{Command: "BEGIN_FRAME", WindowID: "map", Color: color},
		{
			Command: "DRAW_IMAGE", WindowID: "map",
			ImagePath: "background.png",
			X:         &x, Y: &y, Width: 100, Height: 80,
		},
		{
			Command: "DRAW_CIRCLE", WindowID: "map",
			X: &x, Y: &y, Radius: 15, Color: color,
		},
		{Command: "PRESENT", WindowID: "map"},
	}

	for _, req := range requests {
		resp := commandRequest(t, socket, req)
		if !resp.OK {
			t.Errorf("%s failed: %+v", req.Command, resp)
		}
	}

	if w.frames != 1 || w.images != 1 || w.circles != 1 || w.presents != 1 {
		t.Errorf(
			"unexpected calls: frames=%d images=%d circles=%d presents=%d",
			w.frames, w.images, w.circles, w.presents,
		)
	}
}

func TestDrawingCommandsRejectInvalidParameters(t *testing.T) {
	dir := t.TempDir()
	socket := filepath.Join(dir, "invalid.sock")
	events := filepath.Join(dir, "events.sock")

	w := &testWindow{closeEvents: make(chan struct{}, 1)}
	wm := &Server{
		SocketPath:      socket,
		EventSocketPath: events,
		Backend:         &testBackend{window: w},
	}

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	done := make(chan error, 1)
	go func() {
		done <- wm.Run(ctx)
	}()

	t.Cleanup(func() {
		cancel()
		select {
		case err := <-done:
			if err != nil {
				t.Errorf("server exited: %v", err)
			}
		case <-time.After(2 * time.Second):
			t.Error("server did not shut down")
		}
	})

	deadline := time.Now().Add(2 * time.Second)
	for {
		if _, err := os.Stat(socket); err == nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("command socket did not appear")
		}
		time.Sleep(time.Millisecond)
	}

	x, y := 10, 20
	requests := []protocol.Request{
		{Command: "BEGIN_FRAME", WindowID: "map"},
		{
			Command: "DRAW_IMAGE", WindowID: "map",
			X: &x, Y: &y, Width: 10, Height: 10,
		},
		{
			Command: "DRAW_CIRCLE", WindowID: "map",
			X: &x, Y: &y, Radius: 0,
			Color: &protocol.Color{R: 255, A: 255},
		},
	}

	for _, req := range requests {
		resp := commandRequest(t, socket, req)
		if resp.OK {
			t.Errorf("%s unexpectedly succeeded", req.Command)
		}
	}
}
