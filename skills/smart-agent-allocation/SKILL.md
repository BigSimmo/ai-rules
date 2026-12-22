---
name: smart-agent-allocation
description: "Delegate to subagents when parallelism or review cuts work; pick lightest adequate model and effort."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Smart Agent Allocation

Apply smart coordinator + subagent allocation whenever delegation is permitted, adapting dynamically to whichever models and controls the active host exposes. Never change the user's selected main-chat coordinator model.

## 1. Primary Coordinator vs. Delegation Gate
- **Work inline (or via deterministic scripts)** for small, direct, coupled, or 1–2 tool-step tasks whenever briefing and integrating a subagent would cost more total parent + child tokens or time.
- **Delegate as coordinator** only for genuinely independent parallel streams, bulky read/log/file exploration that would bloat the main context, or required independent review. Keep planning, brief writing, integration, and final judgement in the primary coordinator.
- **Bounds & isolation:** For Codex, use the smallest useful team within configured and live capacity, with no additional numeric quota. Other clients use as many as are useful, within the host's own limit and the PC rules in `global-rules.md` §2; leaf child workers only (`max_spawn_depth: 1`, parent thread exempt and never blocked); **one writer per file or coupled interface** (use a task-owned `D:\Worktrees` checkout on Windows for parallel Git writers).

## 2. Dynamic Model Tier & Effort Selection
Inspect your active subagent tool's live supported model IDs, effort/reasoning controls, and fork/inheritance behavior before dispatch (never invent flags or hardcode another client's model names). When the coordinator runs a heavy or frontier model and explicit child routing is supported, **override `'inherit'` defaults** and choose capability tier and effort **independently**:

1. **Lightweight / Fast tier + Low effort** (when exposed and reliable with a decisive check): trivial lookups, file/symbol inventories, mechanical formatting, or high-volume fan-out.
2. **Balanced Workhorse tier + Low-to-Medium effort (default subagent route):** bounded codebase/doc exploration, standard implementation or debugging slices, browser/UI tasks, and routine checks or reviews.
3. **Frontier / Deep-Reasoning tier + High effort (demonstrated necessity or floor only):** ambiguous multi-file architecture, subtle coupled root-cause bugs, clinical/privacy/security judgement, binding project/independent-review floors, or a focused workhorse failure after ruling out missing context, tools, or environment issues (state a one-line reason before escalating; raise effort on an adequate workhorse before jumping model tiers).

- **Error/quota rule:** On quota, auth, or model-unavailability errors, diagnose and report plainly before retrying elsewhere — never silently switch models or fall back to unapproved paid APIs.
- **Host tier mapping (live schema governs):**
  - *Antigravity (`invoke_subagent`):* `flash_lite` (lightweight) / `flash` (workhorse default) / `pro` or `'inherit'` (frontier only when justified).
  - *Claude Code (`Agent`):* `haiku` / `sonnet` (workhorse default) / `opus`.
  - *Codex:* follow the current Codex-specific routing rule over generic tier defaults. Use a bounded fresh brief with explicit supported model and effort. Choose the lowest expected cost including verification and retries among capable routes. Luna for easy checks, Terra 6.1 (`gpt-6.1-terra`) for visual and computer use, Sol for general work, Astra for consequential hard-to-verify judgement, required floors or capability gaps. Match effort from low through high to depth. Use xhigh, max, ultra or persistent only where specifically needed and supported. Diagnose external failures first. Automatically choose a stronger suitable worker on clear capability gaps or two substantive misses of the same check. Reverify and step down for simpler tasks.
  - *Hermes (`delegate_task` / PC CLIs):* keep coordinator active; use `execute_code` for no-reasoning loops; pick lightest adequate helper preset (`/helpers_<preset>`) and `delegation.reasoning_effort` (`low`/`medium` default, `high` only when warranted).
  - *Grok / Copilot / Paperclip:* pick the lightest adequate subagent/fork/worker model and reasoning effort exposed; default Paperclip Codex worker to `gpt-6.2-sol` (`medium`).

## 3. Dispatch & Verification Checklist
- [ ] Bounded brief: exact goal, deliverable count, owned paths, prohibitions (no secrets, no recursive delegation, no non-transferable approvals), and decisive acceptance check.
- [ ] Model tier and effort set independently from live tool options (no blind frontier inheritance).
- [ ] Child self-report verified against raw output, file paths, or test results before reporting done.

## Merged skills (18 Oct 2026)

Historical copies are not shipped in this repo. Use the dynamic policy above and supported host controls for model selection.

- `choose-model`: Historical model-selection rubric (retired; not shipped).
