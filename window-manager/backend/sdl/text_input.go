//go:build sdl

package sdl

import (
	"log"
	"strings"
	"unicode"
	"unicode/utf8"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
	"github.com/veandco/go-sdl2/sdl"
)

// Keep each event small enough for its escaped JSON to pass through Runtime
// and the application. Reject a multiline or oversized clipboard as a whole.
func appendText(events []backend.Event, text string) []backend.Event {
	if len(text) > 4096 || !utf8.ValidString(text) || strings.IndexFunc(text, unicode.IsControl) != -1 {
		log.Print("skipped text input: expected one UTF-8 line of at most 4096 bytes")
		return events
	}
	for len(text) > 0 {
		end := min(2048, len(text))
		for end < len(text) && !utf8.RuneStart(text[end]) {
			end--
		}
		events = append(events, backend.Event{Name: "text_input", Text: text[:end]})
		text = text[end:]
	}
	return events
}

func appendEditingKey(events []backend.Event, e *sdl.KeyboardEvent) []backend.Event {
	mod := e.Keysym.Mod
	name := ""
	if mod&(sdl.KMOD_CTRL|sdl.KMOD_GUI) != 0 {
		if mod&(sdl.KMOD_ALT|sdl.KMOD_MODE) != 0 || e.Repeat != 0 {
			return events
		}
		switch e.Keysym.Scancode {
		case sdl.SCANCODE_A:
			name = "select_all"
		case sdl.SCANCODE_V:
			text, err := sdl.GetClipboardText()
			if err != nil {
				log.Printf("could not paste clipboard text: %v", err)
				return events
			}
			return appendText(events, text)
		}
	} else if mod&sdl.KMOD_ALT == 0 {
		switch e.Keysym.Sym {
		case sdl.K_BACKSPACE:
			name = "backspace"
		case sdl.K_DELETE:
			name = "delete"
		case sdl.K_LEFT:
			name = "left"
		case sdl.K_RIGHT:
			name = "right"
		case sdl.K_HOME:
			name = "home"
		case sdl.K_END:
			name = "end"
		case sdl.K_TAB:
			name = "tab"
			if mod&sdl.KMOD_SHIFT != 0 {
				name = "shift_tab"
			}
		case sdl.K_RETURN, sdl.K_KP_ENTER:
			if e.Repeat == 0 {
				name = "enter"
			}
		case sdl.K_ESCAPE:
			if e.Repeat == 0 {
				name = "escape"
			}
		}
	}
	if name != "" {
		events = append(events, backend.Event{Name: "key_press", Key: name})
	}
	return events
}
