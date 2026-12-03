# Sprint 5 VM acceptance (#145)

## Existing evidence

| Criterion | Reproducible test |
| --- | --- |
| Independent VM executions and isolated contexts | `vm_contexts`, `tactical_system_e2e` |
| Invalid bytecode and instruction failures | `vm_instructions` |
| Float and String ownership at the Runtime boundary | `vm_value_boundary`, `vm_data_e2e` |
| Bounded transport failures and cleanup | `ipc_vm_e2e`, `vm_ipc_cleanup_e2e`, `map_runtime_wm_failures_e2e`, `map_tc_client_e2e` |
| Camera errors and unavailable device sources | `analyzer_tc_live_e2e`, `device_vm_e2e` |

The system E2E from #172 and its updates in #175 launch independent VM
processes with separate Runtime resources. The Analyzer test in #176
adds deterministic camera and device failure scenarios. These are bounded
regressions, not a proof of indefinite operation.

The additional Linux test `vm_ipc_cleanup_e2e` compiles two small programs
with the real compiler. It verifies the specified Runtime error after an
idle poll, removal of the owned listener on failure, and three repeated
successful rebinds and normal exits. It uses a private socket path and
does not exercise any external service.

## Reproduction

```sh
(cd compiler && bash ./gradlew --no-daemon test installDist)
cmake -S . -B build -DTACOS_SANITIZE=ON
cmake --build build --parallel
ctest --test-dir build --output-on-failure --no-tests=error \
  -R '^(vm_ipc_cleanup_e2e|vm_contexts|vm_instructions|vm_value_boundary|vm_data_e2e|tactical_system_e2e)$'
```

The standard Linux Build workflow configures ASan/UBSan and runs all CTest
checks, including the new test. CI for the new commit is required before
acceptance. The existing `strings.tc` and VM value tests repeatedly replace
owned Strings, but no quantitative live-memory or indefinite-running budget
is approved. This task does not introduce a scheduler, shared heap or new
error handling policy. Those limits remain open in
[`02-open-questions.md`](../ai-context/02-open-questions.md).
