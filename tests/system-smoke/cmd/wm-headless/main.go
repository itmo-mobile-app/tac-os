// wm-headless configures the production server and can record its accepted draws.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"syscall"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
	"github.com/itmo-mobile-app/tac-os/window-manager/backend/headless"
	"github.com/itmo-mobile-app/tac-os/window-manager/server"
)

type circle struct {
	X, Y, Radius int
	Color        backend.Color
}

type drawnImage struct {
	Path                string
	X, Y, Width, Height int
}

type observedBackend struct {
	backend.Backend
	closeRequests <-chan os.Signal
	created       int
}

func (b *observedBackend) Create(cfg backend.WindowConfig) (backend.Window, error) {
	w, err := b.Backend.Create(cfg)
	if err != nil {
		return nil, err
	}
	b.created++
	return &observedWindow{Window: w, DrawingWindow: w.(backend.DrawingWindow), observer: b}, nil
}

type observedWindow struct {
	backend.Window
	backend.DrawingWindow
	observer *observedBackend
	circles  []circle
	images   []drawnImage
}

func (w *observedWindow) PollEvents(opts backend.EventOptions) ([]backend.Event, error) {
	select {
	case <-w.observer.closeRequests:
		// Startup lines can roll out of the bounded frame trace before close.
		fmt.Fprintln(os.Stdout, "windows-created", w.observer.created)
		return []backend.Event{{Name: "window_close"}}, nil
	default:
		return w.Window.PollEvents(opts)
	}
}

func (w *observedWindow) BeginFrame(color backend.Color) error {
	w.circles = w.circles[:0]
	w.images = w.images[:0]
	return w.DrawingWindow.BeginFrame(color)
}

func (w *observedWindow) DrawImage(path string, x, y, width, height int) error {
	if err := w.DrawingWindow.DrawImage(path, x, y, width, height); err != nil {
		return err
	}
	w.images = append(w.images, drawnImage{path, x, y, width, height})
	return nil
}

func (w *observedWindow) DrawCircle(x, y, radius int, color backend.Color) error {
	if err := w.DrawingWindow.DrawCircle(x, y, radius, color); err != nil {
		return err
	}
	w.circles = append(w.circles, circle{x, y, radius, color})
	return nil
}

func (w *observedWindow) Present() error {
	if err := w.DrawingWindow.Present(); err != nil {
		return err
	}
	frame, err := json.Marshal(w.circles)
	if err != nil {
		return err
	}
	images, err := json.Marshal(w.images)
	if err != nil {
		return err
	}
	if _, err := fmt.Fprintln(os.Stdout, "images", string(images)); err != nil {
		return err
	}
	_, err = fmt.Fprintln(os.Stdout, "frame", string(frame))
	return err
}

func main() {
	command := flag.String("socket", "", "Command socket path (required)")
	events := flag.String("events", "", "Event socket path (required)")
	trace := flag.Bool("trace-frames", false, "Record presented circles and simulate native close on SIGUSR1")
	flag.Parse()
	if *command == "" || *events == "" || *command == *events || flag.NArg() != 0 {
		fmt.Fprintln(os.Stderr, "usage: wm-headless -socket PATH -events OTHER_PATH [-trace-frames]")
		os.Exit(2)
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	var renderer backend.Backend = headless.New()
	if *trace {
		closeRequests := make(chan os.Signal, 1)
		signal.Notify(closeRequests, syscall.SIGUSR1)
		defer signal.Stop(closeRequests)
		renderer = &observedBackend{Backend: renderer, closeRequests: closeRequests}
	}
	wm := server.Server{SocketPath: *command, EventSocketPath: *events, Backend: renderer}
	if err := wm.Run(ctx); err != nil {
		fmt.Fprintln(os.Stderr, "wm-headless:", err)
		os.Exit(1)
	}
}
