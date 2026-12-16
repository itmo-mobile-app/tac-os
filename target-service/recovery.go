package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"

	"tac-target-service/aggregation"
	"tac-target-service/dbclient"
)

type acceptedStamp struct {
	raw, normalized int64
}

type observerKey struct {
	target, observer string
}

type recoveredObservation struct {
	value aggregation.AssignedObservation
	stamp acceptedStamp
}

const createObservations = "CREATE TABLE observations (target_id TEXT, observer_id TEXT, team TEXT, latitude REAL, longitude REAL, confidence REAL, timestamp INTEGER, normalized_timestamp INTEGER);"
const createTargets = "CREATE TABLE targets (target_id TEXT, team TEXT, latitude REAL, longitude REAL, probability REAL, last_seen_at INTEGER);"

var observationColumns = []dbclient.Column{
	{Name: "target_id", Type: "TEXT"},
	{Name: "observer_id", Type: "TEXT"},
	{Name: "team", Type: "TEXT"},
	{Name: "latitude", Type: "REAL"},
	{Name: "longitude", Type: "REAL"},
	{Name: "confidence", Type: "REAL"},
	{Name: "timestamp", Type: "INTEGER"},
	{Name: "normalized_timestamp", Type: "INTEGER"},
}

var targetColumns = []dbclient.Column{
	{Name: "target_id", Type: "TEXT"},
	{Name: "team", Type: "TEXT"},
	{Name: "latitude", Type: "REAL"},
	{Name: "longitude", Type: "REAL"},
	{Name: "probability", Type: "REAL"},
	{Name: "last_seen_at", Type: "INTEGER"},
}

// Only the DBMS's specific missing-table error permits schema creation.
// A timeout, oversized result, incompatible schema or corrupted row is fatal.
func (s *service) readTable(ctx context.Context, name string, columns []dbclient.Column) (dbclient.Result, bool, error) {
	r, err := s.exec(ctx, "SELECT * FROM "+name+";")
	if err != nil {
		var query *dbclient.QueryError
		if errors.As(err, &query) && query.Code == "SQL_ERROR" && query.Message == "Unknown table: "+name {
			return dbclient.Result{}, false, nil
		}
		return r, false, err
	}
	if len(r.Columns) != len(columns) {
		return r, false, fmt.Errorf("incompatible %s schema; use a new snapshot or an explicit migration", name)
	}
	for i, column := range columns {
		if r.Columns[i] != column {
			return r, false, fmt.Errorf("incompatible %s column %d", name, i)
		}
	}
	return r, true, nil
}

func decodeRow(row []any, dest ...any) error {
	if len(row) != len(dest) {
		return errors.New("unexpected persisted row width")
	}
	for i, value := range row {
		raw, err := json.Marshal(value)
		if err != nil || string(raw) == "null" {
			return fmt.Errorf("invalid persisted field %d", i)
		}
		if err := json.Unmarshal(raw, dest[i]); err != nil {
			return fmt.Errorf("invalid persisted field %d: %w", i, err)
		}
	}
	return nil
}

// initSchema restores only validated, committed SQL rows before subscription.
// This is a bounded, single-service recovery; no failed SQL request is replayed.
func (s *service) initSchema(ctx context.Context) error {
	observations, haveObservations, err := s.readTable(ctx, "observations", observationColumns)
	if err != nil {
		return err
	}
	targets, haveTargets, err := s.readTable(ctx, "targets", targetColumns)
	if err != nil {
		return err
	}
	if (!haveObservations && len(targets.Rows) > 0) || (!haveTargets && len(observations.Rows) > 0) {
		return errors.New("incomplete nonempty Target Service schema")
	}

	now := s.now().UnixMilli()
	latest := make(map[observerKey]recoveredObservation)
	seen := make(map[string]map[string]acceptedStamp)
	// Every stored row of a target, not only the latest per observer, must share its team.
	teams := make(map[string]string)
	for _, row := range observations.Rows {
		var o aggregation.AssignedObservation
		var normalized int64
		if err := decodeRow(row, &o.TargetID, &o.ObserverID, &o.Team, &o.Latitude, &o.Longitude, &o.Confidence, &o.Timestamp, &normalized); err != nil {
			return err
		}
		if o.TargetID == "" || aggregation.Validate(o.Observation) != nil || normalized <= 0 || normalized > o.Timestamp ||
			o.Timestamp-normalized > aggregation.FutureToleranceMs || normalized > now {
			return errors.New("invalid persisted Observation or normalized timestamp")
		}
		if team, ok := teams[o.TargetID]; ok && team != o.Team {
			return errors.New("persisted Observations of one target have different teams")
		}
		teams[o.TargetID] = o.Team
		key := observerKey{o.TargetID, o.ObserverID}
		stamp := acceptedStamp{raw: o.Timestamp, normalized: normalized}
		if prev, ok := latest[key]; ok {
			if stamp.raw < prev.stamp.raw && stamp.normalized < prev.stamp.normalized {
				continue
			}
			if stamp.raw <= prev.stamp.raw || stamp.normalized <= prev.stamp.normalized {
				return errors.New("ambiguous persisted observer history")
			}
		}
		o.Timestamp = normalized
		latest[key] = recoveredObservation{o, stamp}
	}

	active := make([]aggregation.AssignedObservation, 0, len(latest))
	for key, entry := range latest {
		if seen[key.target] == nil {
			seen[key.target] = make(map[string]acceptedStamp)
		}
		seen[key.target][key.observer] = entry.stamp
		active = append(active, entry.value)
	}

	saved := make([]aggregation.Target, 0, len(targets.Rows))
	for _, row := range targets.Rows {
		var target aggregation.Target
		if err := decodeRow(row, &target.TargetID, &target.Team, &target.Latitude, &target.Longitude, &target.Probability, &target.LastSeenAt); err != nil {
			return err
		}
		if seen[target.TargetID] == nil {
			return errors.New("persisted Target has no Observation history")
		}
		saved = append(saved, target)
	}
	agg, err := aggregation.Restore(active, saved, now)
	if err != nil {
		return err
	}

	if !haveObservations {
		if _, err := s.exec(ctx, createObservations); err != nil {
			return err
		}
	}
	if !haveTargets {
		if _, err := s.exec(ctx, createTargets); err != nil {
			return err
		}
	}
	s.agg, s.seen = agg, seen
	return nil
}
