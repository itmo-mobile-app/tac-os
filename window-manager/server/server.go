package server

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"math/rand/v2"
	"net"
	"os"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
	"github.com/itmo-mobile-app/tac-os/window-manager/protocol"
)

type receivedRequest struct {
	conn net.Conn
	req  protocol.Request
	err  error
}

type Server struct {
	SocketPath      string
	EventSocketPath string
	Backend         backend.Backend

	mu                  sync.Mutex
	window              backend.Window
	windowID            string
	pointerOwner        net.Conn
	textOwner           net.Conn
	previewOwner        net.Conn
	lastPreviewLease    int64
	previewClosePending bool
	stop                chan struct{}
	stopOnce            sync.Once

	eventMu      sync.Mutex
	eventClients map[net.Conn]struct{}
}

func (s *Server) sendEvent(event backend.Event, windowID string) {
	s.eventMu.Lock()
	defer s.eventMu.Unlock()

	response := protocol.Response{
		OK:       true,
		Event:    event.Name,
		WindowID: windowID,
	}
	var recipient net.Conn
	switch event.Name {
	case "pointer_click", "pointer_wheel", "pointer_drag":
		response.X, response.Y = &event.X, &event.Y
		if event.Name == "pointer_drag" {
			response.DX = &event.DX
		}
		if event.Name != "pointer_click" {
			response.DY = &event.DY
		}
		recipient = s.pointerOwner
	case "text_input", "key_press":
		response.Text, response.Key = event.Text, event.Key
		recipient = s.textOwner
	}

	for conn := range s.eventClients {
		if event.Name != "window_close" && conn != recipient {
			continue
		}
		_ = conn.SetWriteDeadline(time.Now().Add(time.Second))

		if err := protocol.WriteResponse(conn, response); err != nil {
			_ = conn.Close()
			delete(s.eventClients, conn)
		}
	}
}

func (s *Server) soleEventSubscriber() net.Conn {
	s.eventMu.Lock()
	defer s.eventMu.Unlock()
	if len(s.eventClients) == 1 {
		for subscriber := range s.eventClients {
			return subscriber
		}
	}
	return nil
}

// A second WM must not unlink another instance's socket. Reclaim a stale
// socket after a crash only if the same socket still exists after the probe.
func listenSocket(path string) (net.Listener, error) {
	listener, bindErr := net.Listen("unix", path)
	if !errors.Is(bindErr, syscall.EADDRINUSE) {
		return listener, bindErr
	}
	before, err := os.Lstat(path)
	if err != nil || before.Mode()&os.ModeSocket == 0 {
		return nil, bindErr
	}
	probe, err := net.DialTimeout("unix", path, 100*time.Millisecond)
	if err == nil {
		probe.Close()
		return nil, bindErr
	}
	if !errors.Is(err, syscall.ECONNREFUSED) {
		return nil, bindErr
	}
	after, err := os.Lstat(path)
	if err != nil || !os.SameFile(before, after) {
		return nil, bindErr
	}
	if err := os.Remove(path); err != nil {
		return nil, err
	}
	return net.Listen("unix", path)
}

func (s *Server) Run(ctx context.Context) error {
	if s.SocketPath == "" {
		s.SocketPath = "/tmp/tacos-wm.sock"
	}
	if s.EventSocketPath == "" {
		s.EventSocketPath = "/tmp/tacos-wm-events.sock"
	}
	if s.Backend == nil {
		return errors.New("backend is required")
	}

	s.stop = make(chan struct{})
	s.stopOnce = sync.Once{}
	s.eventClients = make(map[net.Conn]struct{})

	commandListener, err := listenSocket(s.SocketPath)
	if err != nil {
		return fmt.Errorf(
			"listen on command socket %s: %w",
			s.SocketPath,
			err,
		)
	}

	eventListener, err := listenSocket(s.EventSocketPath)
	if err != nil {
		_ = commandListener.Close()
		return fmt.Errorf(
			"listen on event socket %s: %w",
			s.EventSocketPath,
			err,
		)
	}

	_ = os.Chmod(s.SocketPath, 0600)
	_ = os.Chmod(s.EventSocketPath, 0600)

	defer func() {
		s.mu.Lock()
		if s.window != nil {
			_ = s.closeWindow()
		}
		s.mu.Unlock()

		_ = commandListener.Close()
		_ = eventListener.Close()

		s.eventMu.Lock()
		defer s.eventMu.Unlock()

		for conn := range s.eventClients {
			_ = conn.Close()
			delete(s.eventClients, conn)
		}
	}()

	done := make(chan struct{})
	go func() {
		select {
		case <-ctx.Done():
			_ = commandListener.Close()
			_ = eventListener.Close()
		case <-done:
		}
	}()
	defer close(done)

	// Принимаем подключения Map к каналу событий.
	go func() {
		for {
			conn, err := eventListener.Accept()
			if err != nil {
				return
			}

			// Блокировки берутся в одном порядке:
			// сначала mu, затем eventMu.
			s.mu.Lock()
			s.eventMu.Lock()

			s.eventClients[conn] = struct{}{}

			_ = conn.SetWriteDeadline(time.Now().Add(time.Second))
			err = protocol.WriteResponse(conn, protocol.Response{
				OK:      true,
				Message: "subscribed",
			})

			if err != nil {
				delete(s.eventClients, conn)
				_ = conn.Close()
			}

			s.eventMu.Unlock()
			s.mu.Unlock()
			if err == nil {
				go s.watchEventClient(conn)
			}
		}
	}()

	// Read slow/partial requests on separate goroutines while keeping all
	// SDL backend operations on this event-loop goroutine.
	requests := make(chan receivedRequest)
	go func() {
		for {
			conn, err := commandListener.Accept()
			if err != nil {
				return
			}
			go func(conn net.Conn) {
				_ = conn.SetDeadline(time.Now().Add(10 * time.Second))
				req, err := protocol.ReadRequest(bufio.NewReader(conn))
				select {
				case requests <- receivedRequest{conn: conn, req: req, err: err}:
				case <-ctx.Done():
					_ = conn.Close()
				case <-s.stop:
					_ = conn.Close()
				}
			}(conn)
		}
	}()

	ticker := time.NewTicker(25 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil
		case <-s.stop:
			return nil
		case <-ticker.C:
			if err := s.pollWindowEvents(); err != nil {
				return fmt.Errorf("poll window events: %w", err)
			}
		case received := <-requests:
			_ = s.handleRequest(received.conn, received.req, received.err)
		}
	}
}

// watchEventClient removes disconnected Runtime subscribers instead of
// retaining dead Unix connections until the next broadcast or WM shutdown.
func (s *Server) watchEventClient(conn net.Conn) {
	var buffer [1]byte
	for {
		if _, err := conn.Read(buffer[:]); err != nil {
			s.eventMu.Lock()
			delete(s.eventClients, conn)
			s.eventMu.Unlock()
			_ = conn.Close()
			return
		}
	}
}

func (s *Server) pollWindowEvents() error {
	s.mu.Lock()
	defer s.mu.Unlock()

	if s.window == nil {
		return nil
	}

	if s.previewOwner != nil {
		s.eventMu.Lock()
		_, connected := s.eventClients[s.previewOwner]
		s.eventMu.Unlock()
		if !connected {
			return s.closeWindow()
		}
	}

	if s.textOwner != nil {
		s.eventMu.Lock()
		_, connected := s.eventClients[s.textOwner]
		s.eventMu.Unlock()
		if !connected {
			s.textOwner = nil
			s.updateTextInput()
		}
	}
	opts := backend.EventOptions{PreviewActive: s.previewOwner != nil, PointerClicks: s.pointerOwner != nil, TextInput: s.textOwner != nil}
	events, err := s.window.PollEvents(opts)
	if err != nil {
		return err
	}

	for _, event := range events {
		if (event.Name == "pointer_click" && opts.PointerClicks && !opts.PreviewActive) ||
			((event.Name == "pointer_drag" || event.Name == "pointer_wheel") && opts.PointerGestures()) {
			s.sendEvent(event, s.windowID)
		}
		if (event.Name == "text_input" || event.Name == "key_press") && opts.TextInput && !opts.PreviewActive {
			s.sendEvent(event, s.windowID)
		}
		if event.Name != "window_close" {
			continue
		}

		id := s.windowID
		if s.previewOwner != nil {
			if !s.previewClosePending {
				s.previewClosePending = true
				s.sendEvent(event, id)
			}
			break
		}
		closeErr := s.closeWindow()
		s.sendEvent(event, id)

		if closeErr != nil {
			return closeErr
		}

		break
	}

	return nil
}

// Call on the WM event loop with mu held.
func (s *Server) closeWindow() error {
	err := s.window.Close()
	s.window = nil
	s.windowID = ""
	s.pointerOwner = nil
	s.textOwner = nil
	s.previewOwner = nil
	s.previewClosePending = false
	return err
}

func (s *Server) updateTextInput() {
	if window, ok := s.window.(backend.TextInputWindow); ok {
		window.SetTextInput(s.textOwner != nil && s.previewOwner == nil)
	}
}

func (s *Server) handleRequest(conn net.Conn, req protocol.Request, readErr error) error {
	defer conn.Close()
	if readErr != nil {
		_ = protocol.WriteResponse(conn, protocol.Response{OK: false, Message: readErr.Error()})
		return readErr
	}

	cmd := strings.ToUpper(strings.TrimSpace(req.Command))

	// Consume queued clicks under the old subscription or preview policy.
	if cmd == "ENABLE_POINTER_EVENTS" || cmd == "SET_TEXT_INPUT" || cmd == "RELEASE_PREVIEW" {
		if err := s.pollWindowEvents(); err != nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: err.Error()})
		}
	}
	s.mu.Lock()
	defer s.mu.Unlock()

	switch cmd {
	case "CREATE":
		if s.window != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK:      false,
				Message: "window already exists",
			})
		}

		cfg := backend.WindowConfig{
			ID:     req.WindowID,
			Title:  req.Title,
			Width:  req.Width,
			Height: req.Height,
		}

		if cfg.ID == "" {
			cfg.ID = "map"
		}
		if cfg.Title == "" {
			cfg.Title = "Tactical Map"
		}
		if cfg.Width == 0 {
			cfg.Width = 960
		}
		if cfg.Height == 0 {
			cfg.Height = 640
		}

		w, err := s.Backend.Create(cfg)
		if err != nil {
			_ = protocol.WriteResponse(conn, protocol.Response{
				OK:      false,
				Message: err.Error(),
			})
			return err
		}

		s.window = w
		s.windowID = cfg.ID

		return protocol.WriteResponse(conn, protocol.Response{
			OK:       true,
			Message:  "created",
			WindowID: cfg.ID,
		})

	case "SHOW":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK:      false,
				Message: "no window; send CREATE first",
			})
		}

		if err := s.window.Show(); err != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK:      false,
				Message: err.Error(),
			})
		}

		return protocol.WriteResponse(conn, protocol.Response{
			OK:      true,
			Message: "shown",
		})

	case "ENABLE_POINTER_EVENTS":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "no window; send CREATE first"})
		}
		if req.WindowID != "" && req.WindowID != s.windowID {
			return protocol.WriteResponse(conn, protocol.Response{Message: "window_id does not match the current window"})
		}
		owner := s.soleEventSubscriber()
		if owner == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "pointer events require one active Runtime event subscription"})
		}
		s.pointerOwner = owner
		return protocol.WriteResponse(conn, protocol.Response{OK: true, Message: "pointer events enabled"})

	case "SET_TEXT_INPUT":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "no window; send CREATE first"})
		}
		if req.WindowID != "" && req.WindowID != s.windowID {
			return protocol.WriteResponse(conn, protocol.Response{Message: "window_id does not match the current window"})
		}
		if req.Enabled == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "SET_TEXT_INPUT requires a boolean enabled field"})
		}
		owner := s.soleEventSubscriber()
		if owner == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "text input requires one active Runtime event subscription"})
		}
		if *req.Enabled {
			s.textOwner = owner
		} else {
			s.textOwner = nil
		}
		s.updateTextInput()
		return protocol.WriteResponse(conn, protocol.Response{OK: true, Message: "text input configured"})

	case "PREVIEW_SURFACE":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "no window; send CREATE first"})
		}
		if req.WindowID != "" && req.WindowID != s.windowID {
			return protocol.WriteResponse(conn, protocol.Response{Message: "window_id does not match the current window"})
		}
		if s.previewOwner != nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "preview surface is already held"})
		}
		drawable, ok := s.window.(backend.X11PreviewWindow)
		if !ok {
			return protocol.WriteResponse(conn, protocol.Response{Message: "this backend has no X11 preview surface"})
		}
		id, err := drawable.X11WindowID()
		if err != nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: err.Error()})
		}
		if id <= 0 {
			return protocol.WriteResponse(conn, protocol.Response{Message: "invalid X11 window identifier"})
		}
		owner := s.soleEventSubscriber()
		if owner == nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "preview requires one active Runtime event subscription"})
		}
		// Sequence per WM process. Start at a random offset on restart so an
		// old client is unlikely to mistake a new process's lease for its own.
		lease := s.lastPreviewLease + 1
		if s.lastPreviewLease == 0 {
			lease = 1 + rand.Int64N(1<<62)
		}
		if lease <= 0 {
			return protocol.WriteResponse(conn, protocol.Response{Message: "preview lease range exhausted"})
		}
		if err := protocol.WriteResponse(conn, protocol.Response{OK: true, X11Window: id, PreviewLease: lease}); err != nil {
			return err
		}
		s.previewOwner = owner
		s.updateTextInput()
		s.lastPreviewLease = lease
		return nil

	case "RELEASE_PREVIEW":
		if s.previewOwner == nil || (req.WindowID != "" && req.WindowID != s.windowID) {
			return protocol.WriteResponse(conn, protocol.Response{Message: "no preview held for this window"})
		}
		if req.PreviewLease != s.lastPreviewLease {
			return protocol.WriteResponse(conn, protocol.Response{Message: "preview_lease does not match the current acquisition"})
		}
		if s.previewClosePending {
			if err := s.closeWindow(); err != nil {
				return protocol.WriteResponse(conn, protocol.Response{Message: err.Error()})
			}
		} else {
			s.previewOwner = nil
			s.updateTextInput()
		}
		return protocol.WriteResponse(conn, protocol.Response{OK: true, Message: "preview released"})

	case "CLOSE":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK:      false,
				Message: "no window; send CREATE first",
			})
		}

		if s.previewOwner != nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "release the preview before closing the window"})
		}
		closeErr := s.closeWindow()

		if closeErr != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK:      false,
				Message: closeErr.Error(),
			})
		}

		return protocol.WriteResponse(conn, protocol.Response{
			OK:      true,
			Message: "closed",
		})

	case "QUIT":
		if s.previewOwner != nil {
			return protocol.WriteResponse(conn, protocol.Response{Message: "release the preview before stopping WM"})
		}
		if s.window != nil {
			closeErr := s.closeWindow()

			if closeErr != nil {
				_ = protocol.WriteResponse(conn, protocol.Response{
					OK:      false,
					Message: closeErr.Error(),
				})
				return closeErr
			}
		}

		if err := protocol.WriteResponse(conn, protocol.Response{
			OK:      true,
			Message: "stopping",
		}); err != nil {
			return err
		}

		s.stopOnce.Do(func() {
			close(s.stop)
		})

		return nil

	case "BEGIN_FRAME":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "no window; send CREATE first",
			})
		}
		drawing, ok := s.window.(backend.DrawingWindow)
		if !ok {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "drawing is not supported",
			})
		}
		if req.Color == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "color is required",
			})
		}

		err := drawing.BeginFrame(backend.Color{
			R: req.Color.R, G: req.Color.G,
			B: req.Color.B, A: req.Color.A,
		})
		if err != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: err.Error(),
			})
		}
		return protocol.WriteResponse(conn, protocol.Response{
			OK: true, Message: "frame started",
		})

	case "DRAW_IMAGE":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "no window; send CREATE first",
			})
		}
		drawing, ok := s.window.(backend.DrawingWindow)
		if !ok {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "drawing is not supported",
			})
		}
		if req.ImagePath == "" || req.Width <= 0 || req.Height <= 0 ||
			req.X == nil || req.Y == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "image_path, x, y, width and height are required",
			})
		}

		err := drawing.DrawImage(
			req.ImagePath, *req.X, *req.Y, req.Width, req.Height,
		)
		if err != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: err.Error(),
			})
		}
		return protocol.WriteResponse(conn, protocol.Response{
			OK: true, Message: "image drawn",
		})

	case "DRAW_CIRCLE":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "no window; send CREATE first",
			})
		}
		drawing, ok := s.window.(backend.DrawingWindow)
		if !ok {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "drawing is not supported",
			})
		}
		if req.X == nil || req.Y == nil || req.Radius <= 0 || req.Color == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "x, y, positive radius and color are required",
			})
		}

		err := drawing.DrawCircle(
			*req.X, *req.Y, req.Radius,
			backend.Color{
				R: req.Color.R, G: req.Color.G,
				B: req.Color.B, A: req.Color.A,
			},
		)
		if err != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: err.Error(),
			})
		}
		return protocol.WriteResponse(conn, protocol.Response{
			OK: true, Message: "circle drawn",
		})

	case "PRESENT":
		if s.window == nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "no window; send CREATE first",
			})
		}
		drawing, ok := s.window.(backend.DrawingWindow)
		if !ok {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: "drawing is not supported",
			})
		}

		if err := drawing.Present(); err != nil {
			return protocol.WriteResponse(conn, protocol.Response{
				OK: false, Message: err.Error(),
			})
		}
		return protocol.WriteResponse(conn, protocol.Response{
			OK: true, Message: "frame presented",
		})
	default:
		return protocol.WriteResponse(conn, protocol.Response{
			OK:      false,
			Message: "unknown command: " + cmd,
		})
	}
}
