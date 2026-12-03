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
			Rows: [][]any{{"a", "o1", 0.0, 0.0, 0.8, raw, acceptedAt}}},
		targets: dbclient.Result{OK: true, Columns: targetColumns,
			Rows: [][]any{{"a", 0.0, 0.0, 0.8, acceptedAt}}},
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
	if len(updates) != 1 || updates[0].LastSeenAt != acceptedAt || math.Abs(updates[0].Probability-0.4) > 1e-9 {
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

func TestRecoveryRefusesLegacySchemaWithoutWrites(t *testing.T) {
	db := &recoveryTestDB{
		observations: dbclient.Result{OK: true, Columns: observationColumns[:6]},
		targets:      dbclient.Result{OK: true, Columns: targetColumns},
	}
	s := newService(db, func(aggregation.Target) error { return nil }, time.Now)
	err := s.initSchema(context.Background())
	if err == nil || !strings.Contains(err.Error(), "incompatible observations schema") || len(db.writes) != 0 {
		t.Fatalf("legacy schema was modified or accepted: %v %v", err, db.writes)
	}
}
