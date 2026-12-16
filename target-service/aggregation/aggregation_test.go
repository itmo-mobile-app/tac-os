package aggregation

import (
	"math"
	"testing"
)

const t0 int64 = 1800000000000

const eps = 1e-9

// Target ids that Assign creates for the first Observation of A, B or C at t0.
const (
	targetA = "A:1800000000000"
	targetB = "B:1800000000000"
	targetC = "C:1800000000000"
)

// Latitude offsets of about 10 m and 30 m along a meridian.
const (
	lat10m = 0.00009
	lat30m = 0.00027
)

func near(a, b float64) bool { return math.Abs(a-b) <= eps }

func obs(observer string, conf, lat, lon float64, ts int64) Observation {
	return Observation{
		ObserverID: observer,
		Team:       "red",
		Latitude:   lat,
		Longitude:  lon,
		Confidence: conf,
		Timestamp:  ts,
	}
}

func teamObs(observer, team string, conf, lat, lon float64, ts int64) Observation {
	o := obs(observer, conf, lat, lon, ts)
	o.Team = team
	return o
}

// ingest runs the assignment step and then the per-target aggregation, as
// Target Service does for every Observation.
func ingest(a *Aggregator, o Observation, nowMs int64) (*Target, error) {
	id, err := a.Assign(o, nowMs)
	if err != nil {
		return nil, err
	}
	return a.ProcessObservation(id, o, nowMs)
}

func assertTarget(t *testing.T, got *Target, wantTargetID string, wantP, wantLat, wantLon float64, wantLast int64) {
	t.Helper()
	if got == nil {
		t.Fatalf("expected Target, got nil")
	}
	if got.TargetID != wantTargetID {
		t.Fatalf("targetId = %q, want %q", got.TargetID, wantTargetID)
	}
	if !near(got.Probability, wantP) {
		t.Fatalf("probability = %v, want %v", got.Probability, wantP)
	}
	if !near(got.Latitude, wantLat) {
		t.Fatalf("latitude = %v, want %v", got.Latitude, wantLat)
	}
	if !near(got.Longitude, wantLon) {
		t.Fatalf("longitude = %v, want %v", got.Longitude, wantLon)
	}
	if got.LastSeenAt != wantLast {
		t.Fatalf("lastSeenAt = %d, want %d", got.LastSeenAt, wantLast)
	}
}

func TestOneObserver(t *testing.T) {
	a := NewAggregator()
	got, err := ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetA, 0.8, 0, 0, t0)
	if got.Team != "red" {
		t.Fatalf("team = %q, want red", got.Team)
	}
}

func TestTwoIndependentObservers(t *testing.T) {
	a := NewAggregator()
	_, err := ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	got, err := ingest(a, obs("B", 0.6, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetA, 0.92, 0, 0, t0)
}

func TestDuplicateReplay(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	_, _ = ingest(a, obs("B", 0.6, 0, 0, t0), t0)
	got, err := ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	if got != nil {
		t.Fatalf("expected nil for duplicate, got %+v", got)
	}
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 1 || !near(tgts[0].Probability, 0.92) {
		t.Fatalf("state changed after duplicate: %+v", tgts)
	}
}

func TestOlderReportIgnored(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, obs("A", 0.9, 0, 0, t0-1), t0)
	if err != nil {
		t.Fatal(err)
	}
	if got != nil {
		t.Fatalf("expected nil for older report, got %+v", got)
	}
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 1 || !near(tgts[0].Probability, 0.8) {
		t.Fatalf("state changed after older report: %+v", tgts)
	}
}

func TestNewerReplacement(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, obs("A", 0.5, 0, 0, t0+1000), t0+1000)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetA, 0.5, 0, 0, t0+1000)
}

func TestHalfLife(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	_, _ = ingest(a, obs("B", 0.6, 0, 0, t0), t0)
	tgts, _ := a.RecalculateAll(t0 + 30000)
	if len(tgts) != 1 {
		t.Fatalf("expected one target, got %d", len(tgts))
	}
	assertTarget(t, &tgts[0], targetA, 0.58, 0, 0, t0)
}

func TestConflictingLocation(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	_, _ = ingest(a, obs("B", 0.6, 0, 0, t0), t0)
	got, err := ingest(a, obs("C", 0.9, 0, 0.001, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetC, 0.9, 0, 0.001, t0)
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 2 {
		t.Fatalf("expected two targets, got %+v", tgts)
	}
	assertTarget(t, &tgts[0], targetA, 0.92, 0, 0, t0)
}

func TestSameTeamWithinRadiusMerges(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, obs("B", 0.6, lat10m, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetA, 0.92, 0.6*lat10m/1.4, 0, t0)
}

func TestDifferentTeamSamePositionSeparates(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, teamObs("B", "blue", 0.6, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetB, 0.6, 0, 0, t0)
	if got.Team != "blue" {
		t.Fatalf("team = %q, want blue", got.Team)
	}
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 2 || tgts[0].Team != "red" {
		t.Fatalf("expected separate red and blue targets, got %+v", tgts)
	}
	assertTarget(t, &tgts[0], targetA, 0.8, 0, 0, t0)
}

func TestUnknownTeamMergesOnlyWithUnknown(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, teamObs("A", "unknown", 0.8, 0, 0, t0), t0)
	red, _ := ingest(a, obs("B", 0.6, 0, 0, t0), t0)
	assertTarget(t, red, targetB, 0.6, 0, 0, t0)
	got, err := ingest(a, teamObs("C", "unknown", 0.6, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetA, 0.92, 0, 0, t0)
	if got.Team != "unknown" {
		t.Fatalf("team = %q, want unknown", got.Team)
	}
}

func TestBeyondRadiusSeparates(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, obs("B", 0.6, lat30m, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetB, 0.6, lat30m, 0, t0)
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 2 {
		t.Fatalf("expected two targets, got %+v", tgts)
	}
	assertTarget(t, &tgts[0], targetA, 0.8, 0, 0, t0)
}

func TestTargetIDCollision(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	second, err := ingest(a, obs("A", 0.6, lat30m, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, second, targetA+":2", 0.6, lat30m, 0, t0)
	third, err := ingest(a, obs("A", 0.5, 2*lat30m, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, third, targetA+":3", 0.5, 2*lat30m, 0, t0)
}

func TestAssignTieBreak(t *testing.T) {
	// Targets at -lon19m and +lon19m are about 37.8 m apart, so they never
	// merge; a point between them is about 18.9 m from both.
	const lon19m = 0.00017
	t.Run("nearest", func(t *testing.T) {
		a := NewAggregator()
		_, _ = ingest(a, obs("A", 0.8, 0, -lon19m, t0), t0)
		_, _ = ingest(a, obs("B", 0.8, 0, lon19m, t0+1000), t0+1000)
		id, err := a.Assign(obs("C", 0.8, 0, -0.000005, t0+1000), t0+1000)
		if err != nil || id != targetA {
			t.Fatalf("got %q %v, want %q", id, err, targetA)
		}
	})
	t.Run("later lastSeenAt", func(t *testing.T) {
		a := NewAggregator()
		_, _ = ingest(a, obs("A", 0.8, 0, -lon19m, t0), t0)
		_, _ = ingest(a, obs("B", 0.8, 0, lon19m, t0+1000), t0+1000)
		id, err := a.Assign(obs("C", 0.8, 0, 0, t0+1000), t0+1000)
		if err != nil || id != "B:1800000001000" {
			t.Fatalf("got %q %v, want B:1800000001000", id, err)
		}
	})
	t.Run("smaller targetId", func(t *testing.T) {
		a := NewAggregator()
		_, _ = ingest(a, obs("B", 0.8, 0, lon19m, t0), t0)
		_, _ = ingest(a, obs("A", 0.8, 0, -lon19m, t0), t0)
		id, err := a.Assign(obs("C", 0.8, 0, 0, t0), t0)
		if err != nil || id != targetA {
			t.Fatalf("got %q %v, want %q", id, err, targetA)
		}
	})
}

func TestAssignIgnoresEvidenceExpiredAtServerTime(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	// B is still fresh at server time, but A's evidence has expired.
	got, err := ingest(a, obs("B", 0.6, 0, 0, t0+1000), t0+120000)
	if err != nil {
		t.Fatal(err)
	}
	if got == nil || got.TargetID != "B:1800000001000" {
		t.Fatalf("expected a new target, got %+v", got)
	}
}

func TestExpired(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	first, _ := ingest(a, obs("B", 0.6, 0, 0, t0), t0)
	if first == nil {
		t.Fatal("expected first target")
	}
	lastLat, lastLon, lastTs := first.Latitude, first.Longitude, first.LastSeenAt
	tgts, stale := a.RecalculateAll(t0 + 120000)
	if len(tgts) != 1 {
		t.Fatalf("expected one stale target, got %d", len(tgts))
	}
	if !stale {
		t.Fatal("expected stale flag")
	}
	if tgts[0].TargetID != targetA || tgts[0].Team != "red" || !near(tgts[0].Probability, 0) ||
		!near(tgts[0].Latitude, lastLat) || !near(tgts[0].Longitude, lastLon) || tgts[0].LastSeenAt != lastTs {
		t.Fatalf("stale target mismatch: %+v", tgts[0])
	}
	again, staleAgain := a.RecalculateAll(t0 + 125000)
	if staleAgain || len(again) != 0 {
		t.Fatalf("expected no repeated stale, got %+v stale=%v", again, staleAgain)
	}
}

func TestInvalidConfidence(t *testing.T) {
	a := NewAggregator()
	_, err := ingest(a, obs("A", 1.2, 0, 0, t0), t0)
	if err == nil {
		t.Fatal("expected error for confidence 1.2")
	}
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 0 {
		t.Fatalf("expected no targets, got %+v", tgts)
	}
}

func TestFutureTimestamp(t *testing.T) {
	a := NewAggregator()
	_, err := ingest(a, obs("A", 0.8, 0, 0, t0+5001), t0)
	if err == nil {
		t.Fatal("expected rejection for future timestamp")
	}
	tgts, _ := a.RecalculateAll(t0)
	if len(tgts) != 0 {
		t.Fatalf("expected no targets, got %+v", tgts)
	}
}

func TestClockSkewWithinToleranceNormalized(t *testing.T) {
	a := NewAggregator()
	got, err := ingest(a, obs("A", 0.8, 0, 0, t0+1000), t0)
	if err != nil {
		t.Fatalf("clock skew within tolerance must be accepted: %v", err)
	}
	// The new targetId uses the wire timestamp; lastSeenAt uses the normalized one.
	assertTarget(t, got, "A:1800000001000", 0.8, 0, 0, t0)
}

func TestExpiryBoundary(t *testing.T) {
	a := NewAggregator()
	if _, err := ingest(a, obs("A", 0.8, 0, 0, t0), t0+119999); err != nil {
		t.Fatalf("age=119999 should be accepted, got %v", err)
	}
	a2 := NewAggregator()
	if _, err := ingest(a2, obs("A", 0.8, 0, 0, t0), t0+120000); err == nil {
		t.Fatal("age=120000 should be rejected")
	}
}

func TestZeroConfidenceReplacesPrevious(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, obs("A", 0, 0, 0, t0+1), t0+1)
	if err != nil {
		t.Fatal(err)
	}
	if got == nil || got.TargetID != targetA || !near(got.Probability, 0) {
		t.Fatalf("expected P=0 after zero-confidence replacement, got %+v", got)
	}
	tgts, stale := a.RecalculateAll(t0 + 5000)
	if len(tgts) != 0 || stale {
		t.Fatalf("expected no repeated stale, got %+v stale=%v", tgts, stale)
	}
}

func TestZeroConfidenceOnlyNeverPublished(t *testing.T) {
	a := NewAggregator()
	got, err := ingest(a, obs("A", 0, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	if got != nil {
		t.Fatalf("expected no publication for zero-confidence-only, got %+v", got)
	}
	tgts, stale := a.RecalculateAll(t0)
	if len(tgts) != 0 || stale {
		t.Fatalf("expected empty, got %+v stale=%v", tgts, stale)
	}
	// A target without positive-weight evidence is not active for assignment.
	got, err = ingest(a, obs("B", 0.8, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, targetB, 0.8, 0, 0, t0)
}

func TestRecalculateEmpty(t *testing.T) {
	a := NewAggregator()
	tgts, stale := a.RecalculateAll(t0)
	if len(tgts) != 0 || stale {
		t.Fatalf("expected empty, got %+v stale=%v", tgts, stale)
	}
}

// The group-selection tie-break tests below call ProcessObservation with a
// fixed targetId: Assign never puts records this far apart into one target.

func TestTieBreakByScore(t *testing.T) {
	a := NewAggregator()
	_, _ = a.ProcessObservation("17", obs("A", 0.9, 0, 0, t0), t0)
	got, _ := a.ProcessObservation("17", obs("B", 0.5, 10, 10, t0), t0)
	assertTarget(t, got, "17", 0.9, 0, 0, t0)
}

func TestTieBreakByMaxTimestamp(t *testing.T) {
	a := NewAggregator()
	_, _ = a.ProcessObservation("17", obs("A", 0.8, 0, 0, t0), t0)
	_, _ = a.ProcessObservation("17", obs("B", 0.6, 0, 0, t0), t0)
	// Make the C group exactly equal to the decayed A+B group at t0+1000.
	// A fixed 0.92 would be strictly larger and would NOT test the tie-break.
	decay := math.Pow(2, -1000/HalfLifeMs)
	tiedScore := 1 - (1-0.8*decay)*(1-0.6*decay)
	got, _ := a.ProcessObservation("17", obs("C", tiedScore, 10, 10, t0+1000), t0+1000)
	assertTarget(t, got, "17", tiedScore, 10, 10, t0+1000)
}

func TestTieBreakByAnchorID(t *testing.T) {
	a := NewAggregator()
	_, _ = a.ProcessObservation("17", obs("B", 0.9, 10, 10, t0), t0)
	got, _ := a.ProcessObservation("17", obs("A", 0.9, 0, 0, t0), t0)
	assertTarget(t, got, "17", 0.9, 0, 0, t0)
}

func TestZeroConfidence(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	got, err := ingest(a, obs("B", 0, 0, 0, t0), t0)
	if err != nil {
		t.Fatal(err)
	}
	if got == nil || got.TargetID != targetA || !near(got.Probability, 0.8) {
		t.Fatalf("expected P=0.8, got %+v", got)
	}
}

func TestOutOfRangeCoordinates(t *testing.T) {
	a := NewAggregator()
	cases := []Observation{
		obs("A", 0.8, 91, 0, t0),
		obs("A", 0.8, -91, 0, t0),
		obs("A", 0.8, 0, 181, t0),
		obs("A", 0.8, 0, -181, t0),
	}
	for _, o := range cases {
		if _, err := ingest(a, o, t0); err == nil {
			t.Fatalf("expected rejection for %+v", o)
		}
	}
}

func TestNonFinite(t *testing.T) {
	a := NewAggregator()
	cases := []Observation{
		obs("A", 0.8, math.NaN(), 0, t0),
		obs("A", 0.8, 0, math.Inf(1), t0),
		obs("A", math.NaN(), 0, 0, t0),
	}
	for _, o := range cases {
		if _, err := ingest(a, o, t0); err == nil {
			t.Fatalf("expected rejection for %+v", o)
		}
	}
}

func TestValidateRejectsEmptyObserverAndInvalidTeam(t *testing.T) {
	a := NewAggregator()
	for _, o := range []Observation{
		{ObserverID: "", Team: "red", Confidence: 0.8, Timestamp: t0},
		{ObserverID: "A", Team: "", Confidence: 0.8, Timestamp: t0},
		{ObserverID: "A", Team: "green", Confidence: 0.8, Timestamp: t0},
	} {
		if _, err := ingest(a, o, t0); err == nil {
			t.Fatalf("expected rejection for %+v", o)
		}
	}
}

func TestProcessObservationRejectsEmptyTargetAndTeamMismatch(t *testing.T) {
	a := NewAggregator()
	if _, err := a.ProcessObservation("", obs("A", 0.8, 0, 0, t0), t0); err == nil {
		t.Fatal("expected rejection for empty targetId")
	}
	if _, err := a.ProcessObservation("17", obs("A", 0.8, 0, 0, t0), t0); err != nil {
		t.Fatal(err)
	}
	if _, err := a.ProcessObservation("17", teamObs("B", "blue", 0.8, 0, 0, t0), t0); err == nil {
		t.Fatal("expected rejection for a blue Observation of a red target")
	}
}

func TestValidateRejectsNonPositiveTimestamp(t *testing.T) {
	a := NewAggregator()
	for _, ts := range []int64{0, -1} {
		o := obs("A", 0.8, 0, 0, ts)
		if _, err := ingest(a, o, t0); err == nil {
			t.Fatalf("expected rejection for ts=%d", ts)
		}
	}
}

func TestExpiredOnArrival(t *testing.T) {
	a := NewAggregator()
	if _, err := ingest(a, obs("A", 0.8, 0, 0, t0), t0+120000); err == nil {
		t.Fatal("expected rejection for expired-on-arrival")
	}
}

func TestStaleOnce(t *testing.T) {
	a := NewAggregator()
	_, _ = ingest(a, obs("A", 0.8, 0, 0, t0), t0)
	tgts, stale := a.RecalculateAll(t0 + 120000)
	if !stale || len(tgts) != 1 || !near(tgts[0].Probability, 0) {
		t.Fatalf("expected one stale, got %+v stale=%v", tgts, stale)
	}
	// A stale target is not active, so fresh evidence at its position starts a new one.
	got, err := ingest(a, obs("B", 0.6, 0, 0, t0+120001), t0+120001)
	if err != nil {
		t.Fatal(err)
	}
	assertTarget(t, got, "B:1800000120001", 0.6, 0, 0, t0+120001)
	tgts, stale = a.RecalculateAll(t0 + 240001)
	if !stale || len(tgts) != 1 || tgts[0].TargetID != "B:1800000120001" || !near(tgts[0].Probability, 0) {
		t.Fatalf("expected one stale for the new target, got %+v stale=%v", tgts, stale)
	}
}

func TestHaversineSanity(t *testing.T) {
	d := haversineM(0, 0, 0.001, 0)
	if d < 110 || d > 112 {
		t.Fatalf("haversine sanity failed: %v", d)
	}
	if d := haversineM(0, 0, lat10m, 0); d < 9.9 || d > 10.1 {
		t.Fatalf("10 m offset = %v", d)
	}
	if d := haversineM(0, 0, lat30m, 0); d < 29.9 || d > 30.1 {
		t.Fatalf("30 m offset = %v", d)
	}
}
