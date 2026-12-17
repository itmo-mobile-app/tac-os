package sdl

import (
	"testing"

	"github.com/itmo-mobile-app/tac-os/window-manager/backend"
)

func TestClickThresholdAndSuppression(t *testing.T) {
	var p pointerState
	if events := p.move(nil, 10, 20); len(events) != 0 {
		t.Fatal("hover emitted an event", events)
	}
	p = pointerState{down: true, x: 10, y: 20}
	events := p.move(nil, 12, 22)
	events = p.release(events, 13, 20, true)
	if len(events) != 1 || events[0] != (backend.Event{Name: "pointer_click", X: 13, Y: 20}) {
		t.Fatal("small movement should click at the release position", events)
	}
	p = pointerState{down: true, x: 10, y: 20}
	events = p.move(nil, 7, 19)
	events = p.release(events, 10, 20, true)
	if len(events) != 1 || events[0].Name != "pointer_drag" {
		t.Fatal("returning to the press position after dragging should suppress the click", events)
	}
	p = pointerState{down: true, x: 4, y: 0}
	events = p.release(nil, 0, 0, true)
	if len(events) != 1 || events[0] != (backend.Event{Name: "pointer_drag", DX: -4}) {
		t.Fatal("movement reported only on release was lost", events)
	}
}

func TestDragCoalescesWithinOnePollAndGesture(t *testing.T) {
	p := pointerState{down: true, x: 12, y: 23}
	events := p.move(nil, 10, 23)
	events = p.move(events, 4, 33)
	events = p.move(events, 0, 21)
	if len(events) != 1 || events[0] != (backend.Event{Name: "pointer_drag", X: 0, Y: 21, DX: -12, DY: -2}) {
		t.Fatal("expected one net displacement from the press", events)
	}
	events = p.move(nil, 0, 22)
	events = p.release(events, 0, 23, true)
	if len(events) != 1 || events[0] != (backend.Event{Name: "pointer_drag", X: 0, Y: 23, DY: 2}) {
		t.Fatal("next poll must start from the last position, including small movements", events)
	}
	p = pointerState{down: true, x: 3, y: 2}
	events = p.move(events, 13, 2)
	if len(events) != 2 || events[1].DX != 10 {
		t.Fatal("new gesture merged with an earlier one", events)
	}
	events = append(events, backend.Event{Name: "pointer_wheel", DY: 1})
	events = p.release(events, 12, 2, true)
	if len(events) != 4 || events[3].DX != -1 {
		t.Fatal("drag merged across another event", events)
	}
}

func TestWheelStep(t *testing.T) {
	for _, step := range []struct {
		value float32
		want  int
	}{{0, 0}, {-2, -1}, {3, 1}, {-0.25, -1}, {0.5, 1}} {
		if wheelStep(step.value, false) != step.want || wheelStep(step.value, true) != -step.want {
			t.Errorf("unexpected wheel step for %v", step.value)
		}
	}
}
