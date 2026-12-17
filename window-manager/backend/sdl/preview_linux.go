//go:build sdl && linux

package sdl

/*
#cgo pkg-config: sdl2
#include <SDL.h>
#include <SDL_syswm.h>

// Allocate the complete union from the installed SDL headers. The bundled
// go-sdl2 binding uses a smaller SysWMInfo layout than newer SDL2 releases.
static Uint64 previewX11Window(Uint32 id) {
#ifdef SDL_VIDEO_DRIVER_X11
	SDL_SysWMinfo info;
	SDL_VERSION(&info.version);
	SDL_Window *win = SDL_GetWindowFromID(id);
	if (win && SDL_GetWindowWMInfo(win, &info) && info.subsystem == SDL_SYSWM_X11)
		return (Uint64)info.info.x11.window;
#endif
	return 0;
}
*/
import "C"

import "errors"

func (w *window) X11WindowID() (int64, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.closed {
		return 0, errors.New("window is closed")
	}
	id, err := w.win.GetID()
	if err != nil {
		return 0, err
	}
	xid := int64(C.previewX11Window(C.Uint32(id)))
	if xid <= 0 {
		return 0, errors.New("SDL window has no X11 preview surface")
	}
	return xid, nil
}
