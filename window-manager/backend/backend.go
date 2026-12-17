package backend

import "errors"

type WindowConfig struct {
	ID     string
	Title  string
	Width  int
	Height int
}
type Color struct {
	R uint8
	G uint8
	B uint8
	A uint8
}

type DrawingWindow interface {
	BeginFrame(color Color) error
	DrawImage(path string, x, y, width, height int) error
	DrawCircle(x, y, radius int, color Color) error
	Present() error
}

type X11PreviewWindow interface {
	X11WindowID() (int64, error)
}

type TextInputWindow interface {
	SetTextInput(bool)
}

type Event struct {
	Name   string
	X, Y   int
	DX, DY int
	Text   string
	Key    string
}

type EventOptions struct {
	PreviewActive bool
	PointerClicks bool
	TextInput     bool
}

func (o EventOptions) PointerGestures() bool {
	return o.PointerClicks && !o.TextInput && !o.PreviewActive
}

type Window interface {
	Show() error
	Close() error
	PollEvents(EventOptions) ([]Event, error)
}

type Backend interface {
	Create(WindowConfig) (Window, error)
}

var ErrNotImplemented = errors.New("backend not implemented")
