# Shared safety package (F48)

Small, dependency-free ES modules for the gateway, hub, and tool servers: stop-switch
reading, the existing patient filter, and a constant-time bearer check.

This folder is the source of truth in `BigSimmo/ai-rules`. **The gateway and the hub
should vendor it next, in separate pull requests.** This change does not vendor,
deploy, or switch those services over.

## What is here

| File | Role |
| --- | --- |
| `estop-client.mjs` | Reads the hub's public `GET /api/estop` JSON. Fails closed. |
| `patient-filter.mjs` | Re-exports the canonical `../patient-filter.mjs`. The filter itself is not copied or changed. |
| `bearer.mjs` | Parses an `Authorization` bearer header and compares tokens in constant time. |
| `filter-switches.mjs` | Re-exports the filter switch reader from `../patient-filter.mjs` (no copy). Missing file means the spec defaults. The two hard lines always read on. |
| `filter_switches.py` | Python twin of the switch reader, standard library only. |
| `index.mjs` | Re-exports the modules above. |
| `VERSION` | Package version. Bump this when the vendored files change. |

Callers pass the hub origin. This public repository does not record the live hostname.

## Stop switch

`readEstop({ url, fetch })` performs `GET` on the given URL (normally `<hub>/api/estop`).
Any network error, timeout, non-200 status, bad JSON, or missing required field
(`ok`, `stopped`, `corrupt`) is treated as **stopped**.

The JSON also carries `agent_stops`: `{ ok, corrupt, agents: [{ agent, ... }] }`.
`isAgentStopped(state, agentId)` returns true when:

- the global stop is active, or the global record is unreadable;
- `agent_stops` is missing, `corrupt` is true, or `ok` is not true (everyone stopped);
- `agentId` is empty, padded, or otherwise malformed;
- `agentId` is listed in `agents`.
A malformed id in the `agents` list is treated as a corrupt listing, so everyone is stopped.

Pass a `fetch` implementation in tests. Production callers may omit it and use
the runtime `fetch`.

## Patient filter

Import from `shared-safety/patient-filter.mjs` or `shared-safety/index.mjs`. Both
re-export the existing module. Do not vendor a second copy of the filter logic
from this folder; keep using the canonical `patient-filter.mjs` (and its
`sensitive-patterns.json`) that the gateway and hub already vendor.

The re-export is `../patient-filter.mjs`, so a vendored `shared-safety/` folder
must sit in the same parent directory as that filter and its
`sensitive-patterns.json`. Consumers currently keep those files under
`src/vendor/`. Importing `index.mjs` also loads the filter; import
`estop-client.mjs` or `bearer.mjs` directly when only those helpers are needed.

## Bearer helper

`bearerMatches(header, expected)` returns true only when the header is a Bearer
token and the token matches `expected`. Comparison hashes both sides and uses
`timingSafeEqual`. An empty expected token never matches.

## Vendor drift check

From this repository:

```text
node scripts/check_shared_safety_vendor.mjs <path-to-other-checkout>
node scripts/check_shared_safety_vendor.mjs <path-to-other-checkout> --strict
```

The script looks for `shared-safety/` at the checkout root, `vendor/shared-safety/`,
or `src/vendor/shared-safety/`. It reports whether `VERSION` and the runtime
files match this tree, and whether the parent folder holds the same
`patient-filter.mjs` and `sensitive-patterns.json` as this repository. Default
mode is report-only and exits 0. `--strict` exits 1 on mismatch or a missing copy.

## Tests

```text
node --test shared-safety/*.test.mjs scripts/check_shared_safety_vendor.test.mjs
```

Fixtures are synthetic. No live hub call is required.
