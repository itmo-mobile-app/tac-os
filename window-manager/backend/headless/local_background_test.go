package headless

import (
	"bytes"
	"context"
	"encoding/json"
	"image"
	"image/color"
	"image/png"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"testing"
	"time"

	"github.com/itmo-mobile-app/tac-os/window-manager/server"
)

func TestLocalBackgroundTwoClients(t *testing.T) {
	tacc, vm, source := os.Getenv("TACOS_BACKGROUND_TACC"), os.Getenv("TACOS_BACKGROUND_VM"), os.Getenv("TACOS_BACKGROUND_SOURCE")
	if tacc == "" && vm == "" && source == "" {
		t.Skip("run map_local_background_two_clients with CTest to supply the compiler, VM and .tc source")
	}
	if tacc == "" || vm == "" || source == "" {
		t.Fatal("expected TACOS_BACKGROUND_TACC, TACOS_BACKGROUND_VM and TACOS_BACKGROUND_SOURCE")
	}
	dir := t.TempDir()
	program := filepath.Join(dir, "background.bc")
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	if output, err := exec.CommandContext(ctx, tacc, source, program).CombinedOutput(); err != nil {
		t.Fatalf("compile local background fixture: %v\n%s", err, output)
	}

	path := filepath.Join(dir, "custom background.png")
	expected := writeBackgroundPNG(t, path)
	for _, name := range []string{"first", "second"} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			// Unix socket paths must fit in sockaddr_un even when the build path is long.
			sockets, err := os.MkdirTemp("/tmp", "tac-bg-")
			if err != nil {
				t.Fatal(err)
			}
			defer os.RemoveAll(sockets)
			recorder := &observedBackend{Backend: New()}
			wm := &server.Server{
				SocketPath: filepath.Join(sockets, "wm"), EventSocketPath: filepath.Join(sockets, "events"),
				Backend: recorder,
			}
			ctx, stop := context.WithTimeout(context.Background(), 15*time.Second)
			done := make(chan error, 1)
			go func() { done <- wm.Run(ctx) }()
			defer func() {
				stop()
				select {
				case err := <-done:
					if err != nil {
						t.Errorf("stop WM: %v", err)
					}
				case <-time.After(3 * time.Second):
					t.Error("WM did not stop")
				}
			}()
			waitMapBroker(t, "local WM sockets", func() bool {
				_, commandErr := os.Stat(wm.SocketPath)
				_, eventErr := os.Stat(wm.EventSocketPath)
				return commandErr == nil && eventErr == nil
			})
			config, err := json.Marshal(map[string]any{
				"wmSocket": wm.SocketPath, "wmEventSocket": wm.EventSocketPath,
				"app": map[string]string{"image": path},
			})
			if err != nil {
				t.Fatal(err)
			}
			launch := filepath.Join(sockets, "launch.json")
			if err := os.WriteFile(launch, config, 0600); err != nil {
				t.Fatal(err)
			}
			if output, err := exec.CommandContext(ctx, vm, program, "--config", launch).CombinedOutput(); err != nil {
				t.Fatalf("run configured VM: %v\n%s", err, output)
			}
			wantCalls := []string{"CREATE", "BEGIN_FRAME", "DRAW_IMAGE", "PRESENT", "SHOW", "CLOSE"}
			if got := recorder.sequence(); !slices.Equal(got, wantCalls) {
				t.Fatalf("WM calls: got %v, want %v", got, wantCalls)
			}
			recorder.Backend.mu.Lock()
			w := recorder.Backend.w
			recorder.Backend.mu.Unlock()
			w.mu.Lock()
			defer w.mu.Unlock()
			if w.front.Bounds() != expected.Bounds() || !bytes.Equal(w.front.Pix, expected.Pix) {
				t.Fatal("presented frame differs from the configured local PNG")
			}
		})
	}
}

// The varying pixels expose fallback images, clipping and off-by-one placement.
func writeBackgroundPNG(t *testing.T, path string) *image.RGBA {
	t.Helper()
	expected := image.NewRGBA(image.Rect(0, 0, 960, 640))
	for y := 0; y < 640; y++ {
		for x := 0; x < 960; x++ {
			expected.SetRGBA(x, y, color.RGBA{R: uint8(x), G: uint8(y), B: uint8(x/7 + y/3), A: 255})
		}
	}
	var encoded bytes.Buffer
	if err := png.Encode(&encoded, expected); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, encoded.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	return expected
}
