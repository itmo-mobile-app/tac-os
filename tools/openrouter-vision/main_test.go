package main

import (
	"bytes"
	"context"
	"encoding/base64"
	"encoding/json"
	"image"
	"image/color"
	"image/png"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func testPNG(t *testing.T) []byte {
	t.Helper()
	img := image.NewRGBA(image.Rect(0, 0, 2, 2))
	img.Set(0, 0, color.RGBA{R: 255, A: 255})
	var b bytes.Buffer
	if err := png.Encode(&b, img); err != nil {
		t.Fatal(err)
	}
	return b.Bytes()
}

func TestVisionRequestAndResult(t *testing.T) {
	data := testPNG(t)
	var called atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		called.Add(1)
		if r.Method != http.MethodPost || r.Header.Get("Authorization") != "Bearer test-key" {
			t.Errorf("unexpected method or bearer token")
		}
		if r.Header.Get("Content-Type") != "application/json" {
			t.Errorf("missing JSON content type")
		}
		var request struct {
			Model          string          `json:"model"`
			MaxTokens      int             `json:"max_tokens"`
			Reasoning      json.RawMessage `json:"reasoning"`
			ResponseFormat json.RawMessage `json:"response_format"`
			Messages       []struct {
				Content []struct {
					Type     string `json:"type"`
					Text     string `json:"text"`
					ImageURL struct {
						URL string `json:"url"`
					} `json:"image_url"`
				} `json:"content"`
			} `json:"messages"`
		}
		if err := json.NewDecoder(r.Body).Decode(&request); err != nil {
			t.Errorf("invalid request: %v", err)
		}
		if request.Model != "test/vision-model" || request.MaxTokens != 220 ||
			len(request.Reasoning) != 0 || len(request.ResponseFormat) != 0 ||
			len(request.Messages) != 1 || len(request.Messages[0].Content) != 2 {
			t.Errorf("wrong default model settings or content parts")
			http.Error(w, "bad request", http.StatusBadRequest)
			return
		}
		parts := request.Messages[0].Content
		if parts[0].Type != "text" ||
			!strings.Contains(parts[0].Text, "casual clothes") ||
			!strings.Contains(parts[0].Text, "visible marker") ||
			!strings.Contains(parts[0].Text, "Do not guess a person's identity") ||
			!strings.Contains(parts[0].Text, "bracelet or armband") ||
			!strings.Contains(parts[0].Text, "Ignore red or\nblue clothing") {
			t.Errorf("expected casual-clothes detection and bracelet prompt without identity guessing")
		}
		if parts[1].Type != "image_url" {
			t.Errorf("expected image_url")
		}
		prefix := "data:image/png;base64,"
		if !strings.HasPrefix(parts[1].ImageURL.URL, prefix) {
			t.Errorf("missing PNG data URL")
		} else {
			got, err := base64.StdEncoding.DecodeString(strings.TrimPrefix(parts[1].ImageURL.URL, prefix))
			if err != nil || !bytes.Equal(got, data) {
				t.Errorf("image bytes changed")
			}
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"choices":[{"message":{"content":"{\"status\":\"present\",\"bbox\":{\"x\":0.1,\"y\":0.2,\"w\":0.3,\"h\":0.4},\"teamColor\":\"blue\"}"}}]}`))
	}))
	defer server.Close()

	got, err := recognize(context.Background(), server.Client(), server.URL,
		"test-key", "test/vision-model", "image/png", data)
	if err != nil {
		t.Fatal(err)
	}
	if called.Load() != 1 || got.Status != "present" || got.BBox == nil || got.BBox.W != 0.3 ||
		got.TeamColor == nil || *got.TeamColor != "blue" {
		t.Fatalf("unexpected result: %#v; calls=%d", got, called.Load())
	}
}

func TestNvidiaFreeVisionRequestProfile(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		var request struct {
			Model     string `json:"model"`
			MaxTokens int    `json:"max_tokens"`
			Reasoning struct {
				Enabled *bool `json:"enabled"`
			} `json:"reasoning"`
			ResponseFormat struct {
				Type string `json:"type"`
			} `json:"response_format"`
		}
		if err := json.NewDecoder(r.Body).Decode(&request); err != nil {
			t.Errorf("failed to decode request: %v", err)
		}
		if request.Model != "nvidia/nemotron-3.5-super-vl:free" ||
			request.MaxTokens != 1024 || request.Reasoning.Enabled == nil ||
			*request.Reasoning.Enabled || request.ResponseFormat.Type != "json_object" {
			t.Errorf("incorrect free NVIDIA vision settings: %+v", request)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"choices":[{"message":{"content":"{\"status\":\"present\",\"bbox\":null,\"teamColor\":null}"}}]}`))
	}))
	defer server.Close()
	got, err := recognize(context.Background(), server.Client(), server.URL,
		"test-key", "nvidia/nemotron-3.5-super-vl:free", "image/png", testPNG(t))
	if err != nil || got.Status != "present" || got.BBox != nil || got.TeamColor != nil || calls.Load() != 1 {
		t.Fatalf("free NVIDIA request failed: result=%+v, err=%v, calls=%d", got, err, calls.Load())
	}
}

func TestEmptyCompletionIsSanitizedAndNeverAbsent(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"choices":[{"message":{"content":"   "}}]}`))
	}))
	defer server.Close()
	res, err := recognize(context.Background(), server.Client(), server.URL,
		"test-key", "nvidia/nemotron-3.5-super-vl:free", "image/png", testPNG(t))
	if err == nil || !strings.Contains(err.Error(), "empty content") ||
		res.Status == "absent" {
		t.Fatalf("empty completion must be an explicit error, got %+v, %v", res, err)
	}
}

func TestModelResultValidation(t *testing.T) {
	cases := []struct {
		name string
		raw  string
		ok   bool
	}{
		{"no-player", `{"status":"absent","bbox":null,"teamColor":null}`, true},
		{"missing-bbox", `{"status":"absent","teamColor":null}`, false},
		{"missing-team-color", `{"status":"absent","bbox":null}`, false},
		{"missing-bbox-coordinate", `{"status":"present","bbox":{"x":0.2,"y":0.2,"w":0.5},"teamColor":null}`, false},
		{"null-bbox-coordinate", `{"status":"present","bbox":{"x":null,"y":0.2,"w":0.5,"h":0.4},"teamColor":null}`, false},
		{"uncertain", `{"status":"uncertain","bbox":null,"teamColor":null}`, true},
		{"present-without-localization", `{"status":"present","bbox":null,"teamColor":null}`, true},
		{"valid-bbox", `{"status":"present","bbox":{"x":0,"y":0,"w":1,"h":1},"teamColor":null}`, true},
		{"red-bracelet", `{"status":"present","bbox":{"x":0,"y":0,"w":1,"h":1},"teamColor":"red"}`, true},
		{"blue-bracelet-unlocalized", `{"status":"present","bbox":null,"teamColor":"blue"}`, true},
		{"unknown-team-color", `{"status":"present","bbox":null,"teamColor":"green"}`, false},
		{"team-color-case", `{"status":"present","bbox":null,"teamColor":"Red"}`, false},
		{"team-color-number", `{"status":"present","bbox":null,"teamColor":1}`, false},
		{"team-color-when-absent", `{"status":"absent","bbox":null,"teamColor":"red"}`, false},
		{"team-color-when-uncertain", `{"status":"uncertain","bbox":null,"teamColor":"blue"}`, false},
		{"unknown-status", `{"status":"enemy","bbox":null,"teamColor":null}`, false},
		{"unknown-field", `{"status":"present","bbox":null,"teamColor":null,"targetId":"17"}`, false},
		{"case-variant-status", `{"status":"absent","bbox":null,"teamColor":null,"Status":"present"}`, false},
		{"case-variant-team-color", `{"status":"present","bbox":null,"teamColor":null,"TeamColor":"red"}`, false},
		{"case-variant-bbox-coordinate", `{"status":"present","bbox":{"x":0,"y":0,"w":0.5,"h":0.5,"W":1},"teamColor":null}`, false},
		{"bbox-when-absent", `{"status":"absent","bbox":{"x":0,"y":0,"w":1,"h":1},"teamColor":null}`, false},
		{"overflow", `{"status":"present","bbox":{"x":0.9,"y":0.1,"w":0.4,"h":0.3},"teamColor":null}`, false},
		{"zero-width", `{"status":"present","bbox":{"x":0.2,"y":0.2,"w":0,"h":0.3},"teamColor":null}`, false},
		{"markdown-fence", "```json\n" + `{"status":"absent","bbox":null,"teamColor":null}` + "\n```", false},
		{"extra-object", `{"status":"absent","bbox":null,"teamColor":null}{}`, false},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := parseResult(tc.raw)
			if (err == nil) != tc.ok {
				t.Fatalf("parseResult(%q) error=%v, want success=%v", tc.raw, err, tc.ok)
			}
		})
	}
}

func TestProviderErrorsAreSanitized(t *testing.T) {
	cases := []struct {
		name string
		code int
		body string
	}{
		{"rate-limited", http.StatusTooManyRequests, `{"error":"sensitive image data"}`},
		{"unauthorized", http.StatusUnauthorized, `{"error":"test-key"}`},
		{"payment-required", http.StatusPaymentRequired, `{"error":"test-key"}`},
		{"bad-envelope", http.StatusOK, `{"choices":[]}`},
		{"partial-api-error", http.StatusOK, `{"error":{"message":"test-key"},` +
			`"choices":[{"message":{"content":"{\"status\":\"absent\",\"bbox\":null}"}}]}`},
		{"truncated-completion", http.StatusOK, `{"choices":[{"finish_reason":"length",` +
			`"message":{"content":"{\"status\":\"absent\",\"bbox\":null}"}}]}`},
		{"bad-model-text", http.StatusOK, `{"choices":[{"message":{"content":"person maybe"}}]}`},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.WriteHeader(tc.code)
				_, _ = w.Write([]byte(tc.body))
			}))
			defer server.Close()
			_, err := recognize(context.Background(), server.Client(), server.URL,
				"test-key", "test/vision-model", "image/png", testPNG(t))
			if err == nil || strings.Contains(err.Error(), "test-key") ||
				strings.Contains(err.Error(), "sensitive image data") {
				t.Fatalf("error missing or leaking sensitive data: %v", err)
			}
		})
	}
}

func TestTimeout(t *testing.T) {
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		// Bound handler lifetime even if a platform delays context cancellation.
		select {
		case <-r.Context().Done():
		case <-time.After(250 * time.Millisecond):
		}
	}))
	defer server.Close()
	client := &http.Client{Timeout: 15 * time.Millisecond}
	_, err := recognize(context.Background(), client, server.URL,
		"key", "test/vision-model", "image/png", testPNG(t))
	if err == nil || !strings.Contains(err.Error(), "timed out") {
		t.Fatalf("expected sanitized timeout, got %v", err)
	}
}

func TestConsentAndLocalImageValidation(t *testing.T) {
	t.Setenv("OPENROUTER_API_KEY", "unit-test-key")
	t.Setenv("OPENROUTER_MODEL", "test/vision-model")
	path := filepath.Join(t.TempDir(), "frame.png")
	if err := os.WriteFile(path, testPNG(t), 0600); err != nil {
		t.Fatal(err)
	}
	var out bytes.Buffer
	if err := run([]string{"-image", path}, &out); err == nil ||
		!strings.Contains(err.Error(), "not authorized") {
		t.Fatalf("expected upload consent enforcement: %v", err)
	}
	if out.Len() != 0 {
		t.Fatal("unauthorized call wrote output")
	}
	badPath := filepath.Join(t.TempDir(), "invalid.png")
	if err := os.WriteFile(badPath, []byte("not an image"), 0600); err != nil {
		t.Fatal(err)
	}
	if _, _, err := loadImage(badPath); err == nil {
		t.Fatal("expected image validation error")
	}
	if _, _, err := loadImage(path); err != nil {
		t.Fatalf("valid PNG rejected: %v", err)
	}
}

func TestResultEncodingKeepsAllKeys(t *testing.T) {
	red := "red"
	cases := []struct {
		value result
		want  string
	}{
		{result{Status: "absent"}, `{"status":"absent","bbox":null,"teamColor":null}`},
		{result{Status: "present", TeamColor: &red}, `{"status":"present","bbox":null,"teamColor":"red"}`},
	}
	for _, tc := range cases {
		var out bytes.Buffer
		if err := json.NewEncoder(&out).Encode(tc.value); err != nil {
			t.Fatal(err)
		}
		if got := strings.TrimSpace(out.String()); got != tc.want {
			t.Fatalf("encoded %s, want %s", got, tc.want)
		}
		if _, err := parseResult(out.String()); err != nil {
			t.Fatalf("helper output is not accepted by its own parser: %v", err)
		}
	}
}

// Another OpenAI-compatible provider is selected through the environment (#197).
func TestProviderFromEnvironment(t *testing.T) {
	t.Setenv("TACOS_VISION_API_URL", "")
	t.Setenv("TACOS_VISION_API_KEY", "")
	t.Setenv("OPENROUTER_API_KEY", "openrouter-key")
	if endpoint, err := apiEndpoint(); err != nil || endpoint != openRouterEndpoint {
		t.Fatalf("default endpoint: %q %v", endpoint, err)
	}
	if apiKey() != "openrouter-key" {
		t.Fatal("OPENROUTER_API_KEY is not the fallback key")
	}
	t.Setenv("TACOS_VISION_API_KEY", "provider-key")
	if apiKey() != "provider-key" {
		t.Fatal("TACOS_VISION_API_KEY is not preferred")
	}
	for base, want := range map[string]string{
		"https://api.example.ru/v1":  "https://api.example.ru/v1/chat/completions",
		"https://api.example.ru/v1/": "https://api.example.ru/v1/chat/completions",
	} {
		t.Setenv("TACOS_VISION_API_URL", base)
		if endpoint, err := apiEndpoint(); err != nil || endpoint != want {
			t.Fatalf("%s: %q %v", base, endpoint, err)
		}
	}
	for _, base := range []string{"http://api.example.ru/v1", "https://user:pass@api.example.ru/v1",
		"https://api.example.ru/v1?key=1", "api.example.ru/v1", "https:///v1"} {
		t.Setenv("TACOS_VISION_API_URL", base)
		if _, err := apiEndpoint(); err == nil {
			t.Fatalf("accepted %q", base)
		}
	}
	// An invalid URL fails before the image is read or anything is sent.
	t.Setenv("TACOS_VISION_API_URL", "http://api.example.ru/v1")
	var out bytes.Buffer
	err := run([]string{"-image", filepath.Join(t.TempDir(), "missing.png"), "-send-image", "-model", "m"}, &out)
	if err == nil || !strings.Contains(err.Error(), "TACOS_VISION_API_URL") {
		t.Fatalf("expected URL validation error: %v", err)
	}
}
