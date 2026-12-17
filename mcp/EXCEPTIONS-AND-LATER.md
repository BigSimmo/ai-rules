# L1.14 Exceptions & Later Register

- **Lane:** L1 (Access & Shared Tools) — Item `L1.14`
- **Last verified:** 2026-12-17 AWST
- **Source of truth:** `mcp/manifest.json` (`ai-rules#l1-tool-manifest`)
- **Rule:** Items listed here are intentionally **not rolled out** as shared estate MCP tools in Phase B Wave 1. Do not re-add them to client configs without an explicit scope change or Sitting approval.

| ID | Tool / Scope | Disposition | Reason & Guardrail | Target Phase / Action |
|---|---|---|---|---|
| **T13** | GitHub MCP (`github-mcp-server`, `github@openai-curated`) | **Excluded / Prune** | Superseded by `gh` CLI (`T14`) as the single canonical GitHub interface across all clients (`L1.2`, `L1.3`, `L6-16`). Removes duplicate auth and tool bloat. | Prune disabled/duplicate Codex entries via `L1.1` manifest apply. |
| **T19 / Q79** | Supabase MCP (`supabase`, `supabase_wardflow`, `supabase@openai-curated`) & `prescribing.tools` / Cloud Hermes second Supabase account | **Strictly Deferred** | **Q79 hard deferral (`L8-13`).** Do not probe, curl, list, or wire in Phase B. PsychSift and Ward Flow databases remain strictly separate. | Deferred to `L8-13`. Prune disabled Codex MCP/plugin entries in `L1.2`. |
| **T33** | Wispr Flow MCP (`wispr-flow`) | **Excluded / Prune** | Not part of the shared agent estate toolset; check `codex mcp get wispr-flow` for the configured state before assuming it is disabled. | Review the Codex entry before any pruning in `L1.2`. |
| **T34** | Codex extras (`MCP_DOCKER`, `browserbase`, `gemini-api-docs`, `google-developer-knowledge`, `frontendchecklist`) | **Excluded / Off** | Ad-hoc/experimental servers outside the canonical estate manifest; inflate startup and auth surfaces. | Keep `off` / prune from Codex & Grok configs in `L1.2`. |
| **T36** | Guard hook (as MCP tool) | **Not an MCP Tool** | Hard-line enforcement lives in deterministic native hooks (`shared-guard-adapter.mjs`, `hardstops.mjs`, `hardstops.py`, `patient-filter`) under `L7.0`, not an optional MCP server. | Enforced via `ai-rules#phaseB-gated-batch` (`L7.0`). |
| **T53** | Godmode / Obliteratus | **Restricted / Locked** | Never rolled out as a shared MCP tool. Strictly session-locked where installed and bounded inside the vital fence (`R104`, `R10`, `J8`). | Session lock enforced in `L7.0` (`hardstops`). |
| **T11** | 1Password / `agentvault` (`onepassword`) | **Fill-Only, No New Agents** | Binding decision **A5 / Q222**: existing PC fill-only access only; **never** roll out to new agents (OpenClaw, Dot, Hermes Cloud). Strictly excluded from `1MCP` gateway (`L1.13`). | Audit dual `onepassword` vs `agentvault` in Hermes Local (`L1.2`); no expansion. |
| **T28** | Figma MCP (`figma`) | **Deferred** | Deferred from Phase B shared rollout; check `codex mcp get figma` for the configured state before assuming it is disabled. Associated `figma-implement-design` skill archived/pruned in `L7.12`. | Revisit in L8 if active design-to-code work resumes. |
| **T29** | Vercel MCP (`vercel`) | **Deferred** | Deferred from Phase B shared rollout; check `codex mcp get vercel` for the configured state before assuming it is disabled. Associated Vercel skills archived/pruned in `L7.12`. | Revisit in L8 if Vercel hosting becomes active. |
| **S26** | 90-day idle tool retirement policy | **Later (L8 Governance)** | Automated retirement of unused MCP servers after 90 days idle depends on weekly drift telemetry (`S22`) and tool-request board (`S23`) settling first. | Deferred to L8 once `S22`/`S23` have 90 days of baseline data. |

## Immutable Keep List (Q258 — Never Pruned)
For clarity alongside the exceptions above, the following 5 tools are **protected invariants** enforced by `mcp/test-manifest.py` and must never be pruned from PC clients:
1. `clinical-rag` (`T2`)
2. `outlook-local` (`T3`) — WA Health mailbox strictly Draft-Only (Josh sends; see `%LOCALAPPDATA%\hermes\healthwa\PERMISSIONS.md`)
3. `paperclip` (`T7`)
4. `chrome-devtools-mcp` (`T22`)
5. `colab-mcp` (`T17`)
