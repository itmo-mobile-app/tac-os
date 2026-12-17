//go:build server_e2e

package main

import (
	"context"
	"path/filepath"
	"testing"
	"time"
)

func TestTargetServiceRestartE2E(t *testing.T) {
	root, err := repositoryRoot()
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	b, err := buildComponents(ctx, root, t.TempDir(), false)
	if err != nil {
		t.Fatal(err)
	}
	f := newAcceptanceFixture(t)
	f.db = filepath.Join(f.dir, "db.sock")
	f.s.sockets = append(f.s.sockets, f.db)
	data := filepath.Join(f.dir, "recovery.json")
	db := startTacticalDBMS(f, b.dbms, data)
	_, f.address, err = startBroker(f.ctx, &f.s, b.broker)
	if err != nil {
		t.Fatal(err)
	}
	f.subscribe()
	launch := func(interval string) *process {
		p := startTacticalProcess(f, "Target Service", b.target, "-broker", f.address, "-dbms", f.db, "-interval", interval)
		waitTacticalLog(f, p, "subscribed to observations")
		return p
	}
	service := launch("1h")
	stamp := time.Now().UnixMilli()
	id := targetID("one", stamp)
	first, at := f.awaitTarget(id, func() { f.publish(observation("one", "red", 0.8, stamp)) })
	checkTarget(t, first, at, stamp, 0.8)
	f.publish(observation("two", "red", 0.6, stamp))
	both, at := f.nextTarget(id, acceptanceWait, func(v wireTarget) bool { return v.Probability > first.Probability })
	checkTarget(t, both, at, stamp, 0.8, 0.6)
	f.stopForRestart(service)
	f.stopForRestart(db)
	if err := checkAbsent(f.db); err != nil {
		t.Fatal(err)
	}
	startTacticalDBMS(f, b.dbms, data)
	service = launch("100ms")

	restored, at := f.nextTarget(id, acceptanceWait, nil)
	checkTarget(t, restored, at, stamp, 0.8, 0.6)
	if restored.Team != "red" {
		t.Fatalf("restored Target lost its team: %+v", restored)
	}
	// Replays are assigned to the restored target and suppressed there.
	f.publish(observation("one", "red", 1, stamp))
	f.publish(observation("two", "red", 1, stamp-1))
	f.observe(350*time.Millisecond, func(v wireTarget, at time.Time) {
		checkTarget(t, v, at, stamp, 0.8, 0.6)
	})
	r := mustSQL147(t, f.db, "SELECT timestamp, normalized_timestamp FROM observations;")
	if len(r.Rows) != 2 {
		t.Fatalf("replayed observations were persisted: %v", r.Rows)
	}
	for _, row := range r.Rows {
		if len(row) != 2 || string(row[0]) != string(row[1]) {
			t.Fatalf("normalized timestamp not preserved: %v", row)
		}
	}

	fresh := time.Now().UnixMilli()
	f.publish(observation("three", "red", 0.9, fresh))
	updated, _ := f.nextTarget(id, acceptanceWait, func(v wireTarget) bool { return v.LastSeenAt == fresh })
	if updated.Probability <= restored.Probability {
		t.Fatalf("fresh independent evidence did not increase probability: %+v", updated)
	}
	r = mustSQL147(t, f.db, "SELECT timestamp FROM observations;")
	if len(r.Rows) != 3 {
		t.Fatalf("expected exactly one new Observation: %v", r.Rows)
	}
	stopTacticalProcess(t, service)
	t.Log("Target Service and DBMS restart preserved evidence time and suppressed duplicates")
}
