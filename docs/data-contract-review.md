# Observation and Target data contract review (#127)

Status: #127 contract approved by the project coordinator on 19 November 2026
and issue closed. Nine helpers (#132) and two validators (#167) are implemented.
Final Map IPC recovery and long-running resource tests remain open under
issues #143/#145; approval is not evidence of an already working Map event loop.
The field examples below follow the #187 contract: Observation carries `team`
instead of `targetId`, and Target has six fields.

## Review scope

The #127 review left the data model and IPC contracts unchanged. The proposal
in `spec/language.md`, `spec/bytecode.md` and `spec/runtime-api.md` describes
scalar locals and nine String-based helpers, without a new grammar, object
model, bytecode version or ABI. Only JSON decoding/encoding and formatting
run in Runtime. Geometry and local confidence remain in Analyzer `.tc`;
projection remains in Map `.tc`; aggregation remains in Target Service.

| Original review owner | Area | Decision status |
| --- | --- | --- |
| @pypynyaa | VM kinds, calls, generated String lifetime and resource limits | Project-level approval in #127; individual sign-off not required |
| @pateWY | Runtime helper surface, parsing, errors and alignment with #128 | Project-level approval in #127; individual sign-off not required |
| @slutswarming | Detector extraction and Observation assembly in Analyzer | Project-level approval in #127; individual sign-off not required |
| @mattthewww | Target extraction, invalid-update handling and Map needs | Project-level approval in #127; individual sign-off not required |
| @TheGeniusOfEternity | Architecture boundaries and minimum sufficient scope | Project-level approval in #127; individual sign-off not required |

Project decision is recorded in issue #127. The coordinator waived the
individual review requirement and approved the minimal scalar helper/validator
API. This statement records **project approval**, not personal approvals from
individual owners. The remaining IPC transport recovery and long-running
memory/event-loop concerns are implementation tasks under #143/#145.

## Example expectations

The `.tc` sketches in `docs/examples/data-contract/` use the implemented helper
signatures and are compiled by the Compiler source regression. The executable
acceptance programs are in `tests/data-tc/`. The separate #128 IPC polling
example intentionally remains unbuildable until its API is implemented.

- `analyzer.tc`: zero detections produce no sends. For a red-team detection, zero relative
  angle, 10 meters, device coordinates 0/0 and heading north, the resulting
  latitude is approximately `0.00008993216059187306`, longitude `0.0`, confidence
  approximately `0.6428571428571429`, timestamp `1800000000100`, observerId
  `device-1` and team `red`. The wire object has exactly those
  six fields plus `type: "OBSERVATION"`. The transport appends one newline.
  Nonzero angles are explicitly unsupported by this fixture, not by Analyzer's
  general calculation contract. The example does not supply location/time APIs.
- `map.tc`: the six-field Target yields x approximately `480.0`, y approximately
  `160.0`, probability `0.85`, unchanged targetId and team, and exact Int lastSeenAt.
  Pixels are still Float; rendering/rounding is deliberately owned by #128/#136.
  No window or Broker connection is opened by this sketch.
- Map forwarding uses the same six-field serializer with `forIpc = false`
  after extracting the validated Observation fields. Removing IPC `type` must
  not add fields, recompute coordinates or change numeric values. Textual JSON
  key order/number spelling may differ; decoded values must remain equal.

## Implementation acceptance vectors for #132/#133

These cases are exercised by `runtime_data_helpers`, `data_tc_e2e` and the
Compiler type checks where applicable. Recoverable domain validation and exact field-set checks are implemented by
PR #167; malformed IPC-frame recovery remains separate in #143/#145.

| Case | Expected |
| --- | --- |
| Detection arrays with 0/1/2 objects | 0/1/2 iterations; preserve array order |
| Object keys reordered, supported surrounding JSON whitespace | Same extracted values |
| Timestamp 9007199254740993 | Exact Int value |
| Int timestamp limits -9223372036854775808 and 9223372036854775807 | Exact parse/format round trip |
| Missing key, duplicate key, wrong type, null, nested object or trailing bytes | RuntimeError, no fabricated defaults |
| Index -1 or equal to array length | RuntimeError |
| Malformed escape, invalid UTF-8 or unpaired surrogate | RuntimeError |
| `getInt` on `17.0`, `17e0` or an overflowing integer | RuntimeError |
| `getFloat` on `1`, `1.25` or `1.25e1` | Float 1.0, 1.25 or 12.5 |
| Numeric overflow such as `1e9999`; non-finite formatting | RuntimeError |
| observerId containing quote, backslash, newline and Unicode | Quote/decode round trip; no raw CR/LF in wire JSON |
| Float 59.95050012345678 | JSON round trip preserves binary64, without fixed precision truncation |
| Input/output exactly 65,536 bytes; then one byte more | At bound accepted if otherwise valid; above bound fails |
| Quoting expands output beyond bound; array with 73 objects | RuntimeError before unbounded allocation |
| IPC message with seven fields; Broker Observation with six; Target with six | Exact approved field sets, no extra fields |
| Wrong arity/type, mixed Float/Int, String `+`, unknown helper | Compile-time error |
| Two VM executions repeatedly parse/format independent messages | No shared state, dangling results or unbounded retained Strings |
| Older Runtime loads bytecode naming an unknown helper | Load-time error |
| Existing hello, Float, IPC and map projection scenarios | Unchanged behavior |

An application can call `json.validateObservation` (ipc=0/1) or
`json.validateTarget` and skip an invalid message when the result is `0`,
without stopping the VM. Tests cover malformed/duplicate/missing/extra
fields, schema, ranges, exact i64 and the ability to validate a subsequent
correct message. Existing `json.get*` helpers still throw on unchecked bad
input. For Map's complete event loop, malformed IPC frames still require the
approved but not yet implemented #128 nonblocking/polling receive path. This
is not a completed E2E of #143.

## Handoff

- #132: calls/return types and Camera signature are now registered in Compiler,
  with positive/negative type checks and no new language syntax.
- #133 with Runtime owner: verify VM ownership/bounds, bytecode/runtime kinds
  and the additional real Compiler-to-VM acceptance cases from PR #164.
- #128/#134–#136: implemented device/time, transport and WM contracts are
  approved; finish the additive IPC polling implementation in #143/#145.
- #138/#139: turn the sketches into real application increments only after the
  required operations and validation path are approved and implemented.
- Project-level approval is recorded in #127; additional reviewer sign-offs
  are not a closing condition. Keep #143/#145 open until the Map/IPC E2E passes.
