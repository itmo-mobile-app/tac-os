package validation

import (
	"reflect"
	"strings"
	"testing"
)

func TestParseObservation(t *testing.T) {
	valid := `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`
	tests := []struct {
		name, input string
		wantOK      bool
	}{
		{"valid", valid, true},
		{"zero confidence", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0,"timestamp":1800000000000}`, true},
		{"invalid latitude", `{"observerId":"A","team":"red","latitude":91,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"invalid longitude", `{"observerId":"A","team":"red","latitude":0,"longitude":181,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"invalid confidence", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":1.2,"timestamp":1800000000000}`, false},
		{"blue team", `{"observerId":"A","team":"blue","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, true},
		{"unknown team", `{"observerId":"A","team":"unknown","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, true},
		{"invalid team", `{"observerId":"A","team":"green","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"empty team", `{"observerId":"A","team":"","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"empty observerId", `{"observerId":" ","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"64-byte observerId", `{"observerId":"` + strings.Repeat("o", 64) + `","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, true},
		{"65-byte observerId", `{"observerId":"` + strings.Repeat("o", 65) + `","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"missing field", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8}`, false},
		{"missing team", `{"observerId":"A","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"removed targetId field", `{"targetId":"17","observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"extra field", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000,"extra":1}`, false},
		{"duplicate key", `{"observerId":"A","observerId":"B","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1800000000000}`, false},
		{"fractional timestamp", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":1.5}`, false},
		{"overflow timestamp", `{"observerId":"A","team":"red","latitude":0,"longitude":0,"confidence":0.8,"timestamp":9223372036854775808}`, false},
		{"malformed", `{"observerId":`, false},
		{"trailing", valid + ` {}`, false},
	}
	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			got, err := ParseObservation([]byte(tc.input))
			if (err == nil) != tc.wantOK {
				t.Fatalf("got=%+v err=%v wantOK=%v", got, err, tc.wantOK)
			}
			if tc.wantOK {
				again, err := ParseObservation([]byte(tc.input))
				if err != nil || !reflect.DeepEqual(got, again) {
					t.Fatalf("not deterministic: %+v %+v %v", got, again, err)
				}
			}
		})
	}
}
