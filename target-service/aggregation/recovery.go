package aggregation

import "errors"

// AssignedObservation is a persisted Observation with the targetId that
// Assign gave it. Its Timestamp is the normalized server timestamp.
type AssignedObservation struct {
	TargetID string
	Observation
}

// Restore rebuilds only the latest per-observer evidence using the original
// normalized server timestamp and the persisted assignment. It emits no
// updates; the next normal tick recomputes probabilities at its actual time.
func Restore(observations []AssignedObservation, saved []Target, nowMs int64) (*Aggregator, error) {
	a := NewAggregator()
	for _, o := range observations {
		if o.TargetID == "" || Validate(o.Observation) != nil || o.Timestamp > nowMs {
			return nil, errors.New("invalid normalized Observation during recovery")
		}
		// Expired targets stay known, so Assign never reuses their targetId.
		st := a.targets[o.TargetID]
		if st == nil {
			st = &targetState{team: o.Team, observers: make(map[string]storedObservation)}
			a.targets[o.TargetID] = st
		}
		if st.team != o.Team {
			return nil, errors.New("persisted Observations of one target have different teams")
		}
		if nowMs-o.Timestamp >= MaxAgeMs {
			continue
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
		if t.TargetID == "" || !validTeam(t.Team) || !finite(t.Latitude) || t.Latitude < -90 || t.Latitude > 90 ||
			!finite(t.Longitude) || t.Longitude < -180 || t.Longitude > 180 ||
			!finite(t.Probability) || t.Probability < 0 || t.Probability > 1 ||
			t.LastSeenAt <= 0 || t.LastSeenAt > nowMs {
			return nil, errors.New("invalid persisted Target during recovery")
		}
		st := a.targets[t.TargetID]
		if st == nil {
			st = &targetState{team: t.Team, observers: make(map[string]storedObservation)}
			a.targets[t.TargetID] = st
		}
		if st.team != t.Team {
			return nil, errors.New("persisted Target team differs from its Observations")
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
