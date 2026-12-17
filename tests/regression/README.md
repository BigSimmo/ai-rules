# Offline regressions

The [Offline regressions workflow](../../.github/workflows/offline-regressions.yml) runs the following commands on Linux and Windows using Node 22 and Python 3.12.

```sh
node --test tests/regression/test-offline-guards.mjs
python -I -B tests/regression/run_suite3_sqlite.py
```

The guard tests pass synthetic input directly to decision functions. The SQLite suite creates and cleans up a temporary database. Use `--work-dir` to retain its JSON report. Each command has its own CI step so its exit status determines the result.

| Legacy harness | Coverage outside this workflow |
| --- | --- |
| `run_suite1_ps.ps1` | Lock and claim stress tests need host scripts, including launcher code. |
| `run_suite1_py.py` | Lock and queue stress tests need host-only modules. |
| `run_suite2_dispatch.py` | Dispatch and receipt stress tests need host-only modules and patch a copy of the dispatcher at runtime. |
| `run_suite2_handoff.mjs` | Handoff stress tests use a loopback server and need host-only scripts. |
| `fuzz_guards.mjs` | The replay harness exercises a broader set of adapters and depends on host paths and policy state. The CI fixtures cover a portable subset of guard decisions. |

The workflow explicitly invokes only the two portable suites. Coverage for the other harnesses requires versioned, isolated test subjects and fake transports where applicable.
