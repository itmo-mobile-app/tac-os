package tacticalmap

import (
	"bytes"
	"encoding/json"
	"image"
	"image/png"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeAssetMetadata(t *testing.T, dir string, bounds map[string]any) string {
	t.Helper()
	data, err := json.Marshal(map[string]any{
		"version": 1, "image": "background.png", "width": 960, "height": 640, "bounds": bounds,
	})
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "background.json")
	if err := os.WriteFile(path, data, 0600); err != nil {
		t.Fatal(err)
	}
	return path
}

func TestLoadConfigChecksPNGContents(t *testing.T) {
	dir := t.TempDir()
	metadata := writeAssetMetadata(t, dir, map[string]any{
		"latMin": 0, "latMax": 1, "lonMin": -1, "lonMax": 0,
	})
	var encoded bytes.Buffer
	if err := png.Encode(&encoded, image.NewGray(image.Rect(0, 0, 960, 640))); err != nil {
		t.Fatal(err)
	}
	imagePath := filepath.Join(dir, "background.png")
	if err := os.WriteFile(imagePath, encoded.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	cfg, err := LoadConfig(metadata)
	if err != nil {
		t.Fatal(err)
	}
	if cfg.Image != imagePath || cfg.Bounds != (Bounds{LatMin: 0, LatMax: 1, LonMin: -1, LonMax: 0}) {
		t.Fatalf("unexpected map configuration: %+v", cfg)
	}

	if err := os.WriteFile(imagePath, append(encoded.Bytes(), 0), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadConfig(metadata); err == nil || !strings.Contains(err.Error(), "unexpected bytes") {
		t.Fatalf("expected an error for data after the PNG, got %v", err)
	}

	truncated := encoded.Bytes()[:encoded.Len()/2]
	if _, err := png.DecodeConfig(bytes.NewReader(truncated)); err != nil {
		t.Fatalf("fixture must retain a readable PNG header: %v", err)
	}
	if err := os.WriteFile(imagePath, truncated, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadConfig(metadata); err == nil || !strings.Contains(err.Error(), imagePath) {
		t.Fatalf("expected an error identifying the damaged PNG, got %v", err)
	}

	encoded.Reset()
	if err := png.Encode(&encoded, image.NewGray(image.Rect(0, 0, 640, 960))); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(imagePath, encoded.Bytes(), 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadConfig(metadata); err == nil || !strings.Contains(err.Error(), "PNG is 640x960, metadata is 960x640") {
		t.Fatalf("expected both image and metadata dimensions, got %v", err)
	}
}

func TestLoadConfigRequiresNumericBounds(t *testing.T) {
	for _, field := range []string{"latMin", "latMax", "lonMin", "lonMax"} {
		for _, invalid := range []string{"missing", "null"} {
			t.Run(field+"/"+invalid, func(t *testing.T) {
				bounds := map[string]any{"latMin": -1, "latMax": 1, "lonMin": -1, "lonMax": 1}
				if invalid == "missing" {
					delete(bounds, field)
				} else {
					bounds[field] = nil
				}
				metadata := writeAssetMetadata(t, t.TempDir(), bounds)
				if _, err := LoadConfig(metadata); err == nil || !strings.Contains(err.Error(), "bounds require numeric") {
					t.Fatalf("expected an error about %s bounds field %s, got %v", invalid, field, err)
				}
			})
		}
	}
}
