package main

import (
	"context"
	"fmt"
	"math"
	"strings"
	"testing"
	"time"

	"tac-target-service/aggregation"
	"tac-target-service/dbclient"
)

type recoveryTestDB struct {
	observations, targets dbclient.Result
	writes                []string
}

func (db *recoveryTestDB) Exec(_ context.Context, sql string) (dbclient.Result, error) {
	switch sql {
	case "SELECT * FROM observations;":
		return db.observations, nil
	case "SELECT * FROM targets;":
		return db.targets, nil
	default:
		db.writes = append(db.writes, sql)
		return dbclient.Result{}, fmt.Errorf("unexpected write: %s", sql)
	}
}

func TestRecoveryKeepsNormalizedTimeAndRejectsReplay(t *testing.T) {
	const acceptedAt int64 = 1800000000000
	const raw = acceptedAt + 4000
	now := time.UnixMilli(acceptedAt + 30000)
	db := &recoveryTestDB{
		observations: dbclient.Result{OK: true, Columns: observationColumns,
			Rows: [][]any{{"a", "o1", "red", 0.0, 0.0, 0.8, raw, acceptedAt}}},
		targets: dbclient.Result{OK: true, Columns: targetColumns,
			Rows: [][]any{{"a", "red", 0.0, 0.0, 0.8, acceptedAt}}},
	}
	s := newService(db, func(aggregation.Target) error {
		t.Fatal("startup or duplicate must not publish")
		return nil
	}, func() time.Time { return now })
	ctx := context.Background()
	if err := s.initSchema(ctx); err != nil {
		t.Fatal(err)
	}
	updates, _ := s.agg.RecalculateAll(now.UnixMilli())
	if len(updates) != 1 || updates[0].TargetID != "a" || updates[0].Team != "red" || updates[0].LastSeenAt != acceptedAt || math.Abs(updates[0].Probability-0.4) > 1e-9 {
		t.Fatalf("recovery changed normalized age: %+v", updates)
	}
	accepted, err := s.observation(ctx, obs("o1", 1, raw))
	if accepted || err != nil || len(db.writes) != 0 {
		t.Fatalf("raw timestamp replay accepted: %t %v %v", accepted, err, db.writes)
	}
	now = time.UnixMilli(acceptedAt + aggregation.MaxAgeMs)
	updates, _ = s.agg.RecalculateAll(now.UnixMilli())
	if len(updates) != 1 || updates[0].Probability != 0 || updates[0].LastSeenAt != acceptedAt {
		t.Fatalf("expired restored target did not become stale: %+v", updates)
	}
	updates, _ = s.agg.RecalculateAll(now.UnixMilli())
	if len(updates) != 0 {
		t.Fatalf("stale emitted twice: %+v", updates)
	}
}

// Stored assignments are restored as they are: two colocated red targets stay
// separate, and the id of an expired target stays reserved for Assign.
func TestRecoveryKeepsStoredAssignments(t *testing.T) {
	const acceptedAt int64 = 1800000000000
	const expiredNormalized = acceptedAt - 90000
	const expiredRaw = expiredNormalized + aggregation.FutureToleranceMs
	now := time.UnixMilli(acceptedAt + 30000)
	expiredID := fmt.Sprintf("o3:%d", expiredRaw)
	db := &recoveryTestDB{
		observations: dbclient.Result{OK: true, Columns: observationColumns, Rows: [][]any{
			{"a", "o1", "red", 0.0, 0.0, 0.8, acceptedAt, acceptedAt},
			{"b", "o2", "red", 0.0, 0.0, 0.6, acceptedAt, acceptedAt},
			{expiredID, "o3", "blue", 0.0, 0.0, 0.0, expiredRaw, expiredNormalized},
		}},
		targets: dbclient.Result{OK: true, Columns: targetColumns, Rows: [][]any{
			{"a", "red", 0.0, 0.0, 0.8, acceptedAt},
			{"b", "red", 0.0, 0.0, 0.6, acceptedAt},
		}},
	}
	s := newService(db, func(aggregation.Target) error { return nil }, func() time.Time { return now })
	if err := s.initSchema(context.Background()); err != nil {
		t.Fatal(err)
	}
	updates, _ := s.agg.RecalculateAll(now.UnixMilli())
	if len(updates) != 2 || updates[0].TargetID != "a" || math.Abs(updates[0].Probability-0.4) > 1e-9 ||
		updates[1].TargetID != "b" || math.Abs(updates[1].Probability-0.3) > 1e-9 {
		t.Fatalf("stored assignments were recomputed: %+v", updates)
	}
	id, err := s.agg.Assign(aggregation.Observation{ObserverID: "o3", Team: "blue", Confidence: 0.5, Timestamp: expiredRaw}, now.UnixMilli())
	if err != nil || id != expiredID+":2" {
		t.Fatalf("expired target id was reused: %q %v", id, err)
	}
}

func TestRecoveryRefusesInconsistentTeams(t *testing.T) {
	const at int64 = 1800000000000
	for _, tc := range []struct {
		name, want string
		obsRows    [][]any
		tgtRows    [][]any
	}{
		{"observations", "different teams", [][]any{{"a", "o1", "red", 0.0, 0.0, 0.8, at, at}, {"a", "o2", "blue", 0.0, 0.0, 0.8, at, at}}, nil},
		{"target", "team differs", [][]any{{"a", "o1", "red", 0.0, 0.0, 0.8, at, at}}, [][]any{{"a", "blue", 0.0, 0.0, 0.8, at}}},
		// An older row of the same observer is superseded, but its team is still checked.
		{"older row", "different teams", [][]any{{"a", "o1", "red", 0.0, 0.0, 0.8, at - 1000, at - 1000}, {"a", "o1", "blue", 0.0, 0.0, 0.8, at, at}},
			[][]any{{"a", "blue", 0.0, 0.0, 0.8, at}}},
		{"invalid team", "invalid persisted Observation", [][]any{{"a", "o1", "green", 0.0, 0.0, 0.8, at, at}}, nil},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db := &recoveryTestDB{
				observations: dbclient.Result{OK: true, Columns: observationColumns, Rows: tc.obsRows},
				targets:      dbclient.Result{OK: true, Columns: targetColumns, Rows: tc.tgtRows},
			}
			s := newService(db, func(aggregation.Target) error { return nil }, func() time.Time { return time.UnixMilli(at + 1000) })
			if err := s.initSchema(context.Background()); err == nil || !strings.Contains(err.Error(), tc.want) || len(db.writes) != 0 {
				t.Fatalf("inconsistent rows were accepted or modified: %v %v", err, db.writes)
			}
		})
	}
}

func TestRecoveryRefusesLegacySchemaWithoutWrites(t *testing.T) {
	// The layouts before #187, without the team column.
	legacyObservations := []dbclient.Column{
		{Name: "target_id", Type: "TEXT"}, {Name: "observer_id", Type: "TEXT"},
		{Name: "latitude", Type: "REAL"}, {Name: "longitude", Type: "REAL"}, {Name: "confidence", Type: "REAL"},
		{Name: "timestamp", Type: "INTEGER"}, {Name: "normalized_timestamp", Type: "INTEGER"},
	}
	legacyTargets := []dbclient.Column{
		{Name: "target_id", Type: "TEXT"}, {Name: "latitude", Type: "REAL"}, {Name: "longitude", Type: "REAL"},
		{Name: "probability", Type: "REAL"}, {Name: "last_seen_at", Type: "INTEGER"},
	}
	for _, tc := range []struct {
		name                  string
		observations, targets []dbclient.Column
	}{
		{"observations", legacyObservations, targetColumns},
		{"targets", observationColumns, legacyTargets},
	} {
		t.Run(tc.name, func(t *testing.T) {
			db := &recoveryTestDB{
				observations: dbclient.Result{OK: true, Columns: tc.observations},
				targets:      dbclient.Result{OK: true, Columns: tc.targets},
			}
			s := newService(db, func(aggregation.Target) error { return nil }, time.Now)
			err := s.initSchema(context.Background())
			if err == nil || !strings.Contains(err.Error(), "incompatible "+tc.name+" schema") || len(db.writes) != 0 {
				t.Fatalf("legacy schema was modified or accepted: %v %v", err, db.writes)
			}
		})
	}
}
