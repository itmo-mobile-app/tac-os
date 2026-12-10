//go:build sdl

package sdl

/*
#cgo pkg-config: sdl2
#include <SDL.h>
*/
import "C"

import (
	"errors"
	"image"
	"image/color"
	"image/draw"
	_ "image/png"
	"log"
	"math"
	"os"
	"sync"

	"github.com/veandco/go-sdl2/sdl"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
)

type Backend struct{}

func New() *Backend { return &Backend{} }

func (b *Backend) Create(cfg backend.WindowConfig) (backend.Window, error) {
	if cfg.Width <= 0 {
		cfg.Width = 960
	}
	if cfg.Height <= 0 {
		cfg.Height = 640
	}
	if cfg.Title == "" {
		cfg.Title = "Tactical Map"
	}
	// Let the desktop compositor handle overlapping windows and fullscreen transitions.
	sdl.SetHintWithPriority(sdl.HINT_VIDEO_X11_NET_WM_BYPASS_COMPOSITOR, "0", sdl.HINT_DEFAULT)
	if err := sdl.Init(sdl.INIT_VIDEO); err != nil {
		return nil, err
	}
	if driver, _ := sdl.GetCurrentVideoDriver(); driver == "x11" {
		// Publish the CPU-drawn frame directly to X11. The texture-backed
		// surface can leave XWayland's composited window black on virtio GPUs.
		sdl.SetHintWithPriority(sdl.HINT_FRAMEBUFFER_ACCELERATION, "0", sdl.HINT_DEFAULT)
	}
	width, height := int32(cfg.Width), int32(cfg.Height)
	if desktop, err := sdl.GetDisplayUsableBounds(0); err == nil && desktop.W > 0 && desktop.H > 0 &&
		(width > desktop.W || height > desktop.H) {
		// Leave room for decorations. Some desktops force oversized windows
		// into fullscreen before SDL receives the first click.
		scale := 0.9 * min(float64(desktop.W)/float64(width), float64(desktop.H)/float64(height))
		width, height = max(1, int32(scale*float64(width))), max(1, int32(scale*float64(height)))
	}
	win, err := sdl.CreateWindow(
		cfg.Title,
		sdl.WINDOWPOS_CENTERED, sdl.WINDOWPOS_CENTERED,
		width, height,
		sdl.WINDOW_HIDDEN|sdl.WINDOW_RESIZABLE|sdl.WINDOW_ALLOW_HIGHDPI,
	)
	if err != nil {
		sdl.Quit()
		return nil, err
	}
	// SDL enables text events by default on desktop platforms.
	sdl.StopTextInput()
	return &window{win: win, width: int32(cfg.Width), height: int32(cfg.Height)}, nil
}

type window struct {
	mu                   sync.Mutex
	win                  *sdl.Window
	width, height        int32
	pending, presented   renderFrame
	frameSurface         *sdl.Surface
	closed               bool
	pointer              pointerState
	windowedX, windowedY int32
	restorePosition      bool
	restoreMaximized     bool
}

func (w *window) Show() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return errors.New("window is closed")
	}
	w.win.Show()
	return w.redraw()
}

func (w *window) SetTextInput(enabled bool) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.pointer = pointerState{}
	if enabled {
		sdl.StartTextInput()
	} else {
		sdl.StopTextInput()
	}
}

func (w *window) Close() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return nil
	}
	w.closed = true
	if w.frameSurface != nil {
		w.frameSurface.Free()
	}
	// SDL_DestroyWindow has no failure result. go-sdl2's Destroy nevertheless returns any SDL error
	// text set during teardown, e.g. "Parameter 'texture' is invalid" from a texture-backed window
	// surface (Wayland), although the window has been destroyed. That is not a close failure, and
	// returning it made WM exit after the native close control instead of staying alive.
	_ = w.win.Destroy()
	sdl.Quit()
	return nil
}

func (w *window) PollEvents(opts backend.EventOptions) ([]backend.Event, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return nil, nil
	}
	var events []backend.Event
	clicksEnabled := opts.PointerClicks && !opts.PreviewActive
	gestures := opts.PointerGestures()
	editing := opts.TextInput && !opts.PreviewActive
	if !clicksEnabled {
		w.pointer = pointerState{}
	}
	redraw := false
	var cursorX, cursorY int32
	haveCursor := false
	for {
		ev := sdl.PollEvent()
		if ev == nil {
			break
		}
		switch e := ev.(type) {
		case *sdl.QuitEvent:
			events = append(events, backend.Event{Name: "window_close"})
			return events, nil
		case *sdl.WindowEvent:
			switch e.Event {
			case sdl.WINDOWEVENT_CLOSE:
				events = append(events, backend.Event{Name: "window_close"})
				return events, nil
			case sdl.WINDOWEVENT_EXPOSED:
				redraw = true
			case sdl.WINDOWEVENT_SIZE_CHANGED:
				redraw = true
				w.pointer = pointerState{}
				haveCursor = false
			case sdl.WINDOWEVENT_FOCUS_LOST, sdl.WINDOWEVENT_LEAVE:
				w.pointer = pointerState{}
				haveCursor = false
			}
		case *sdl.MouseButtonEvent:
			if !clicksEnabled || e.Button != sdl.BUTTON_LEFT {
				continue
			}
			x, y, inside, err := w.logicalPoint(e.X, e.Y)
			if err != nil {
				return nil, err
			}
			cursorX, cursorY, haveCursor = e.X, e.Y, true
			if !inside {
				w.pointer = pointerState{}
			} else if e.Type == sdl.MOUSEBUTTONDOWN {
				w.pointer = pointerState{down: true, x: x, y: y}
			} else if e.Type == sdl.MOUSEBUTTONUP {
				events = w.pointer.release(events, x, y, gestures)
			}
		case *sdl.MouseMotionEvent:
			cursorX, cursorY, haveCursor = e.X, e.Y, true
			if !gestures || !w.pointer.down {
				continue
			}
			x, y, inside, err := w.logicalPoint(e.X, e.Y)
			if err != nil {
				return nil, err
			}
			if !inside {
				w.pointer = pointerState{}
				continue
			}
			events = w.pointer.move(events, x, y)
		case *sdl.MouseWheelEvent:
			if !gestures {
				continue
			}
			vertical := e.PreciseY
			if vertical == 0 {
				vertical = float32(e.Y)
			}
			dy := wheelStep(vertical, e.Direction == sdl.MOUSEWHEEL_FLIPPED)
			if dy == 0 {
				continue
			}
			// This SDL binding has no cursor position on wheel events. Prefer
			// the preceding motion to a later position already in the queue.
			if !haveCursor {
				cursorX, cursorY, _ = sdl.GetMouseState()
			}
			x, y, inside, err := w.logicalPoint(cursorX, cursorY)
			if err != nil {
				return nil, err
			}
			if inside {
				events = append(events, backend.Event{Name: "pointer_wheel", X: x, Y: y, DY: dy})
			}
		case *sdl.TextInputEvent:
			if editing {
				events = appendText(events, e.GetText())
			}
		case *sdl.KeyboardEvent:
			if e.Type != sdl.KEYDOWN {
				continue
			}
			fullscreen := w.win.GetFlags()&sdl.WINDOW_FULLSCREEN != 0
			key := e.Keysym.Sym
			if editing && key != sdl.K_F11 {
				events = appendEditingKey(events, e)
				continue
			}
			if e.Repeat != 0 || (key != sdl.K_F11 && !(key == sdl.K_ESCAPE && fullscreen)) {
				continue
			}
			if err := w.toggleFullscreen(fullscreen); err != nil {
				log.Printf("could not switch fullscreen mode: %v", err)
				continue
			}
			w.pointer = pointerState{}
			haveCursor = false
			redraw = true
		}
	}
	if redraw && !opts.PreviewActive {
		return events, w.redraw()
	}
	return events, nil
}

func (w *window) toggleFullscreen(fullscreen bool) error {
	if fullscreen {
		if err := w.win.SetFullscreen(0); err != nil {
			return err
		}
		if w.restoreMaximized {
			// The X11 compositor can clear maximization while leaving
			// fullscreen. Refresh SDL's cached flags before requesting it back.
			sdl.PumpEvents()
			w.win.Maximize()
			w.restoreMaximized = false
		} else if w.restorePosition {
			w.win.SetPosition(w.windowedX, w.windowedY)
			w.restorePosition = false
		}
		return nil
	}

	// On X11 SDL reports the client origin, but the desktop positions the
	// decorated frame when leaving fullscreen. Preserve its outer origin.
	driver, _ := sdl.GetCurrentVideoDriver()
	w.restorePosition = false
	w.restoreMaximized = w.win.GetFlags()&sdl.WINDOW_MAXIMIZED != 0
	if driver == "x11" && !w.restoreMaximized {
		id, err := w.win.GetID()
		if err != nil {
			return err
		}
		var top, left C.int
		if C.SDL_GetWindowBordersSize(C.SDL_GetWindowFromID(C.Uint32(id)), &top, &left, nil, nil) == 0 {
			x, y := w.win.GetPosition()
			w.windowedX, w.windowedY = x-int32(left), y-int32(top)
			w.restorePosition = true
		}
	}
	return w.win.SetFullscreen(sdl.WINDOW_FULLSCREEN_DESKTOP)
}

func (w *window) BeginFrame(c backend.Color) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return errors.New("window is closed")
	}
	w.pending = renderFrame{background: color.NRGBA(c)}
	return nil
}

func (w *window) DrawImage(path string, x, y, width, height int) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return errors.New("window is closed")
	}
	if path == "" || width <= 0 || height <= 0 {
		return errors.New("invalid image parameters")
	}
	file, err := os.Open(path)
	if err != nil {
		return err
	}
	defer file.Close()

	src, _, err := image.Decode(file)
	if err != nil {
		return err
	}

	// Retain the original pixels so a later expose or resize can render the
	// same completed frame even if the client replaces the file.
	pixels, ok := src.(*image.RGBA)
	if !ok {
		pixels = image.NewRGBA(src.Bounds())
		draw.Draw(pixels, pixels.Bounds(), src, src.Bounds().Min, draw.Src)
	}
	w.pending.draws = append(w.pending.draws, drawCommand{x: x, y: y, width: width, height: height, pixels: pixels, opaque: pixels.Opaque()})
	return nil
}

func (w *window) DrawCircle(x, y, radius int, c backend.Color) error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return errors.New("window is closed")
	}
	if radius <= 0 {
		return errors.New("radius must be positive")
	}
	w.pending.draws = append(w.pending.draws, drawCommand{x: x, y: y, radius: radius, color: color.NRGBA(c)})
	return nil
}

func (w *window) Present() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return errors.New("window is closed")
	}

	if err := w.paint(&w.pending); err != nil {
		return err
	}
	// Later appends can reuse the backing array, but cannot change any
	// command inside this immutable prefix. BEGIN_FRAME starts a new slice.
	w.presented = w.pending
	return nil
}

func (w *window) viewport(width, height int32) sdl.Rect {
	dst := sdl.Rect{W: width, H: height}
	if int64(width)*int64(w.height) > int64(height)*int64(w.width) {
		dst.W = max(1, int32(int64(height)*int64(w.width)/int64(w.height)))
		dst.X = (width - dst.W) / 2
	} else {
		dst.H = max(1, int32(int64(width)*int64(w.height)/int64(w.width)))
		dst.Y = (height - dst.H) / 2
	}
	return dst
}

func (w *window) logicalPoint(x, y int32) (int, int, bool, error) {
	target, err := w.win.GetSurface()
	if err != nil {
		return 0, 0, false, err
	}
	width, height := w.win.GetSize()
	if x < 0 || y < 0 || x >= width || y >= height || target.W <= 0 || target.H <= 0 {
		return 0, 0, false, nil
	}
	dst := w.viewport(target.W, target.H)
	// SDL reports mouse positions in window units. Convert them to surface
	// pixels before inverting the same viewport used to present the frame.
	px := int32(int64(x) * int64(target.W) / int64(width))
	py := int32(int64(y) * int64(target.H) / int64(height))
	if px < dst.X || px >= dst.X+dst.W || py < dst.Y || py >= dst.Y+dst.H {
		return 0, 0, false, nil
	}
	return int(int64(px-dst.X) * int64(w.width) / int64(dst.W)),
		int(int64(py-dst.Y) * int64(w.height) / int64(dst.H)), true, nil
}

func (w *window) redraw() error { return w.paint(&w.presented) }

func (w *window) paint(frame *renderFrame) error {
	target, err := w.win.GetSurface()
	if err != nil {
		return err
	}
	if target.W <= 0 || target.H <= 0 {
		return nil
	}
	dst := w.viewport(target.W, target.H)
	if dst.W != target.W || dst.H != target.H {
		if err := target.FillRect(nil, sdl.MapRGBA(target.Format, 0, 0, 0, 255)); err != nil {
			return err
		}
	}
	// The compositor can replace the window surface at every resize. Keep
	// the drawing surface in RGBA and convert to the native format at blit.
	if w.frameSurface == nil || w.frameSurface.W != dst.W || w.frameSurface.H != dst.H {
		surface, err := sdl.CreateRGBSurfaceWithFormat(0, dst.W, dst.H, 32, uint32(sdl.PIXELFORMAT_RGBA32))
		if err != nil {
			return err
		}
		if err := surface.SetBlendMode(sdl.BLENDMODE_NONE); err != nil {
			surface.Free()
			return err
		}
		if w.frameSurface != nil {
			w.frameSurface.Free()
		}
		w.frameSurface = surface
	}
	canvas := &image.RGBA{Pix: w.frameSurface.Pixels(), Stride: int(w.frameSurface.Pitch), Rect: image.Rect(0, 0, int(dst.W), int(dst.H))}
	frame.paint(canvas, float64(dst.W)/float64(w.width), float64(dst.H)/float64(w.height))
	if err := w.frameSurface.Blit(nil, target, &dst); err != nil {
		return err
	}
	return w.win.UpdateSurface()
}

// Each draw records one image or circle in the logical coordinate space.
type drawCommand struct {
	x, y, width, height, radius int
	color                       color.NRGBA
	pixels                      *image.RGBA
	opaque                      bool
}

type renderFrame struct {
	background color.NRGBA
	draws      []drawCommand
}

func (f *renderFrame) paint(dst *image.RGBA, sx, sy float64) {
	draw.Draw(dst, dst.Rect, image.NewUniform(f.background), image.Point{}, draw.Src)
	for _, cmd := range f.draws {
		if cmd.pixels != nil {
			drawScaledImage(dst, cmd, sx, sy)
		} else {
			drawScaledCircle(dst, cmd, sx, sy)
		}
	}
	// The working data uses premultiplied alpha for interpolation and Over.
	// SDL's final unblended copy expects straight color bytes.
	if f.background.A != 255 {
		for i := 0; i+3 < len(dst.Pix); i += 4 {
			a := int(dst.Pix[i+3])
			if a == 0 || a == 255 {
				continue
			}
			for c := 0; c < 3; c++ {
				dst.Pix[i+c] = uint8(int(dst.Pix[i+c]) * 255 / a)
			}
		}
	}
}

func drawScaledCircle(dst *image.RGBA, cmd drawCommand, sx, sy float64) {
	cx, cy := math.Round(float64(cmd.x)*sx), math.Round(float64(cmd.y)*sy)
	r := float64(cmd.radius) * math.Min(sx, sy)
	top := max(0, math.Ceil(cy-r))
	bottom := min(float64(dst.Rect.Max.Y-1), math.Floor(cy+r))
	if top > bottom {
		return
	}
	ink := image.NewUniform(cmd.color)
	for py := int(top); py <= int(bottom); py++ {
		dy := float64(py) - cy
		span := math.Sqrt(max(0, r*r-dy*dy))
		left, right := max(0, math.Ceil(cx-span)), min(float64(dst.Rect.Max.X-1), math.Floor(cx+span))
		if left <= right {
			draw.Draw(dst, image.Rect(int(left), py, int(right)+1, py+1), ink, image.Point{}, draw.Over)
		}
	}
}

// Sample at pixel centers so exact-size blits and resized images align.
type sample struct{ first, second, weight int }

func sampleAt(i int, origin, size float64, sourceSize int) sample {
	p := max(0, min(float64(sourceSize-1), (float64(i)-origin+0.5)*float64(sourceSize)/size-0.5))
	first := int(p)
	return sample{first, min(first+1, sourceSize-1), int((p-float64(first))*256 + 0.5)}
}

func drawScaledImage(dst *image.RGBA, cmd drawCommand, sx, sy float64) {
	src := cmd.pixels
	left, top := math.Round(float64(cmd.x)*sx), math.Round(float64(cmd.y)*sy)
	right := math.Round((float64(cmd.x) + float64(cmd.width)) * sx)
	bottom := math.Round((float64(cmd.y) + float64(cmd.height)) * sy)
	// Clip in floating point before conversion. Valid offscreen logical
	// coordinates can exceed the native integer range after HiDPI scaling.
	clamp := func(position float64, limit int) int { return int(max(0, min(position, float64(limit)))) }
	clip := image.Rect(clamp(left, dst.Rect.Max.X), clamp(top, dst.Rect.Max.Y),
		clamp(right, dst.Rect.Max.X), clamp(bottom, dst.Rect.Max.Y))
	if clip.Empty() {
		return
	}
	mode := draw.Over
	if cmd.opaque {
		mode = draw.Src
	}
	if right-left == float64(src.Rect.Dx()) && bottom-top == float64(src.Rect.Dy()) {
		sourceStart := src.Rect.Min.Add(clip.Min.Sub(image.Pt(int(left), int(top))))
		draw.Draw(dst, clip, src, sourceStart, mode)
		return
	}
	xs := make([]sample, clip.Dx())
	for i := range xs {
		s := sampleAt(clip.Min.X+i, left, right-left, src.Rect.Dx())
		s.first *= 4
		s.second *= 4
		xs[i] = s
	}
	for y := clip.Min.Y; y < clip.Max.Y; y++ {
		sy := sampleAt(y, top, bottom-top, src.Rect.Dy())
		top := src.Pix[sy.first*src.Stride:]
		bottom := src.Pix[sy.second*src.Stride:]
		row := dst.Pix[dst.PixOffset(clip.Min.X, y):]
		for i, x := range xs {
			var p [4]uint8
			for c := range p {
				a := int(top[x.first+c])*(256-x.weight) + int(top[x.second+c])*x.weight
				b := int(bottom[x.first+c])*(256-x.weight) + int(bottom[x.second+c])*x.weight
				p[c] = uint8((a*(256-sy.weight) + b*sy.weight + 32768) >> 16)
			}
			target := row[i*4 : i*4+4]
			if cmd.opaque || p[3] == 255 {
				copy(target, p[:])
				continue
			}
			for c := range p {
				target[c] = p[c] + uint8((int(target[c])*(255-int(p[3]))+127)/255)
			}
		}
	}
}
