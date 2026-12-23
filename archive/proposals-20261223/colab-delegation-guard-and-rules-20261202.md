# Proposal: Autonomous Zero-Input Colab Guard & Global Core Sync (2026-12-02)

Status: **Awaiting Josh's explicit approval** (Amendment 12 — guarded files in `guards.json` were left untouched during the 2026-12-02 Colab rollout).

## Already Active Today (Zero-Guard Changes Completed)
- `C:\Users\joshs\AppData\Local\hermes\bin\colab_headless_mcp.py` (9 zero-input tools + built-in WA Health/patient/secret guard + isolated `--config` + auto-teardown) wired in all 7 local MCP clients (Antigravity, Gemini CLI, Claude Code, Codex, Grok CLI, Hermes Local, Copilot CLI).
- Upgraded `colab-operator` and `cloud-and-colab` skills synced across all 7 skill directories.
- Always-on `colab-delegation.md` rule added in `~/.gemini/config/rules/` and `~/.grok/rules/` (Antigravity + Grok fallback directly to `colab` CLI without prompts).

## Optional Guarded Amendments Requiring Josh's Explicit Approval

### 1. Pre-approve `colab-headless` MCP in `supermemory_hook.py` (removes PreToolUse `ask` prompt on Antigravity & Grok)
Files (`guards.json`-protected):
- `C:\Users\joshs\ai-rules\hooks-src\supermemory_hook.py`
- `C:\Users\joshs\.gemini\config\hooks\supermemory_hook.py`
- `C:\Users\joshs\.grok\hooks\supermemory_hook.py`

Proposed change:
1. Add `'colab-headless'` to `_TRUSTED_MCP_SERVERS`.
2. Add an explicit privacy `deny` guard in `_classify_non_sm_mcp` for `server in ('colab-headless', 'colab-mcp')` blocking `health.wa.gov.au`, `/healthwa/`, `Patient documents`, and `D:\secrets`.

### 2. Add concise autonomous Colab delegation clause to `ai-rules/global-rules.md`
Files (`guards.json`-protected):
- `C:\Users\joshs\ai-rules\global-rules.md` (and re-run `sync.sh` + `refresh-manifest.py` in a feature branch/PR)

Proposed additions:
- In `<!-- BEGIN:global-rules-core -->` item 6 (keeping `core.md <= 5,485` chars): note automatic zero-input Colab offload (`colab-headless` / `colab`) on public/synthetic data and mandatory VM teardown (`Active assignments: 0`).
- In `<!-- BEGIN:global-rules-detail -->` Section 1: add short **Autonomous Google Colab delegation (`colab-operator`)** paragraph covering triggers, `colab-headless` MCP primary / `colab` CLI fallback / Cloud Hermes `pc 'colab ...'` route, VM teardown, and strict clinical privacy boundary.
