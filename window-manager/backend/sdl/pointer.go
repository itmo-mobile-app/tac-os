package sdl

import "github.com/itmo-mobile-app/tac-os/window-manager/backend"

// Until the threshold is crossed, x and y stay at the original press.
type pointerState struct {
	down, dragging bool
	x, y           int
}

func (p *pointerState) move(events []backend.Event, x, y int) []backend.Event {
	dx, dy := x-p.x, y-p.y
	if !p.down || (dx == 0 && dy == 0) {
		return events
	}
	if !p.dragging && int64(dx)*int64(dx)+int64(dy)*int64(dy) <= 9 {
		return events
	}
	// Each poll starts with an empty slice. The first movement of a new
	// gesture always appends, even when the previous gesture just ended.
	if p.dragging && len(events) > 0 && events[len(events)-1].Name == "pointer_drag" {
		last := &events[len(events)-1]
		last.X, last.Y = x, y
		last.DX += dx
		last.DY += dy
	} else {
		events = append(events, backend.Event{Name: "pointer_drag", X: x, Y: y, DX: dx, DY: dy})
	}
	p.x, p.y, p.dragging = x, y, true
	return events
}

func (p *pointerState) release(events []backend.Event, x, y int, gestures bool) []backend.Event {
	if gestures {
		// SDL can report a different release position without an intervening motion.
		events = p.move(events, x, y)
	}
	if p.down && !p.dragging {
		events = append(events, backend.Event{Name: "pointer_click", X: x, Y: y})
	}
	*p = pointerState{}
	return events
}

func wheelStep(vertical float32, flipped bool) int {
	if flipped {
		vertical = -vertical
	}
	if vertical > 0 {
		return 1
	}
	if vertical < 0 {
		return -1
	}
	return 0
}
