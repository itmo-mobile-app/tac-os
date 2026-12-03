package aggregation

import "errors"

// Restore rebuilds only the latest per-observer evidence using the original
// normalized server timestamp. It emits no updates; the next normal tick
// recomputes probabilities at its actual time.
func Restore(observations []Observation, saved []Target, nowMs int64) (*Aggregator, error) {
	a := NewAggregator()
	for _, o := range observations {
		if err := Validate(o); err != nil || o.Timestamp > nowMs {
			return nil, errors.New("invalid normalized Observation during recovery")
		}
		if nowMs-o.Timestamp >= MaxAgeMs {
			continue
		}
		st := a.targets[o.TargetID]
		if st == nil {
			st = &targetState{observers: make(map[string]storedObservation)}
			a.targets[o.TargetID] = st
		}
		if _, exists := st.observers[o.ObserverID]; exists {
			return nil, errors.New("duplicate active observer during recovery")
		}
		st.observers[o.ObserverID] = storedObservation{
			observerID: o.ObserverID,
			lat:        o.Latitude,
			lon:        o.Longitude,
			confidence: o.Confidence,
			normTs:     o.Timestamp,
		}
	}
	for _, t := range saved {
		if t.TargetID == "" || !finite(t.Latitude) || t.Latitude < -90 || t.Latitude > 90 ||
			!finite(t.Longitude) || t.Longitude < -180 || t.Longitude > 180 ||
			!finite(t.Probability) || t.Probability < 0 || t.Probability > 1 ||
			t.LastSeenAt <= 0 || t.LastSeenAt > nowMs {
			return nil, errors.New("invalid persisted Target during recovery")
		}
		st := a.targets[t.TargetID]
		if st == nil {
			st = &targetState{observers: make(map[string]storedObservation)}
			a.targets[t.TargetID] = st
		}
		if st.lastPublished != nil {
			return nil, errors.New("duplicate persisted Target during recovery")
		}
		copy := t
		st.lastPublished = &copy
		st.staleEmitted = t.Probability == 0
	}
	return a, nil
}
