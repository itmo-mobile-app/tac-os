package aggregation_test

import (
	"testing"

	"tac-target-service/aggregation"
	"tac-target-service/validation"
)

const jt0 int64 = 1800000000000

// JSON boundary tests: malformed JSON, missing fields, wrong types, and unknown
// fields are all rejected by validation.ParseObservation before reaching
// aggregation. The aggregation package itself consumes parsed structs only.
func TestJSONBoundaryRejects(t *testing.T) {
	valid := `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`
	if _, err := validation.ParseObservation([]byte(valid)); err != nil {
		t.Fatalf("valid JSON rejected: %v", err)
	}

	bad := []struct {
		name string
		raw  string
	}{
		{"malformed", `{"observerId":`},
		{"not an object", `[]`},
		{"empty", ``},
		{"missing observerId", `{"team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"missing team", `{"observerId":"A","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"missing latitude", `{"observerId":"A","team":"red","longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"missing longitude", `{"observerId":"A","team":"red","latitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"missing confidence", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"timestamp":1800000000000}`},
		{"missing timestamp", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8}`},
		{"empty observerId", `{"observerId":"","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"team outside red/blue/unknown", `{"observerId":"A","team":"green","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"team in upper case", `{"observerId":"A","team":"RED","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"team as number", `{"observerId":"A","team":1,"latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"latitude as string", `{"observerId":"A","team":"red","latitude":"0","longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"timestamp as float", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1.5}`},
		{"observerId as number", `{"observerId":17,"team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"confidence as bool", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":true,"timestamp":1800000000000}`},
		{"unknown field", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000,"extra":1}`},
		{"removed targetId field", `{"targetId":"17","observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"duplicate key", `{"observerId":"A","observerId":"B","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`},
		{"trailing JSON", valid + ` {}`},
	}
	for _, tc := range bad {
		t.Run(tc.name, func(t *testing.T) {
			if _, err := validation.ParseObservation([]byte(tc.raw)); err == nil {
				t.Fatalf("expected parse error for %q", tc.raw)
			}
		})
	}
}

// End-to-end: valid JSON flows through validation and assignment into aggregation.
func TestJSONValidFlowsIntoAggregation(t *testing.T) {
	raw := `{"observerId":"A","team":"blue","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`
	v, err := validation.ParseObservation([]byte(raw))
	if err != nil {
		t.Fatal(err)
	}
	o := aggregation.Observation{
		ObserverID: v.ObserverID,
		Team:       v.Team,
		Latitude:   v.Latitude,
		Longitude:  v.Longitude,
		Confidence: v.Confidence,
		Timestamp:  v.Timestamp,
	}
	agg := aggregation.NewAggregator()
	id, err := agg.Assign(o, jt0)
	if err != nil {
		t.Fatal(err)
	}
	got, err := agg.ProcessObservation(id, o, jt0)
	if err != nil {
		t.Fatal(err)
	}
	if got == nil {
		t.Fatal("expected a target")
	}
	if got.TargetID != "A:1800000000000" || got.Team != "blue" {
		t.Fatalf("unexpected identity: %+v", got)
	}
	if got.Probability < 0.79 || got.Probability > 0.81 {
		t.Fatalf("unexpected probability: %v", got.Probability)
	}
	if got.LastSeenAt != jt0 {
		t.Fatalf("unexpected lastSeenAt: %d", got.LastSeenAt)
	}
}
