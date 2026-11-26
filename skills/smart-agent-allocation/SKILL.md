---
name: smart-agent-allocation
description: Model-agnostic coordinator and subagent allocation across all agents. Keep the primary coordinator model, inspect live tool models/effort controls, delegate only when it saves total work, isolate writers, and choose the lightest adequate model and effort for each subtask.
---

# Smart Agent Allocation

Apply smart coordinator + subagent allocation whenever delegation is permitted, adapting dynamically to whichever models and controls the active host exposes. Never change the user's selected main-chat coordinator model.

## 1. Primary Coordinator vs. Delegation Gate
- **Work inline (or via deterministic scripts)** for small, direct, coupled, or 1–2 tool-step tasks whenever briefing and integrating a subagent would cost more total parent + child tokens or time.
- **Delegate as coordinator** only for genuinely independent parallel streams, bulky read/log/file exploration that would bloat the main context, or required independent review. Keep planning, brief writing, integration, and final judgement in the primary coordinator.
- **Bounds & isolation:** Max **5 concurrent local / 3 cloud** leaf child workers (`max_spawn_depth: 1`, parent thread exempt and never blocked); **one writer per file or coupled interface** (use a task-owned `D:\Worktrees` checkout on Windows for parallel Git writers).

## 2. Dynamic Model Tier & Effort Selection
Inspect your active subagent tool's live supported model IDs, effort/reasoning controls, and fork/inheritance behavior before dispatch (never invent flags or hardcode another client's model names). When the coordinator runs a heavy or frontier model and explicit child routing is supported, **override `'inherit'` defaults** and choose capability tier and effort **independently**:

1. **Lightweight / Fast tier + Low effort** (when exposed and reliable with a decisive check): trivial lookups, file/symbol inventories, mechanical formatting, or high-volume fan-out.
2. **Balanced Workhorse tier + Low-to-Medium effort (default subagent route):** bounded codebase/doc exploration, standard implementation or debugging slices, browser/UI tasks, and routine checks or reviews.
3. **Frontier / Deep-Reasoning tier + High effort (demonstrated necessity or floor only):** ambiguous multi-file architecture, subtle coupled root-cause bugs, clinical/privacy/security judgement, binding project/independent-review floors, or a focused workhorse failure after ruling out missing context, tools, or environment issues (state a one-line reason before escalating; raise effort on an adequate workhorse before jumping model tiers).

- **Error/quota rule:** On quota, auth, or model-unavailability errors, diagnose and report plainly before retrying elsewhere — never silently switch models or fall back to unapproved paid APIs.
- **Host tier mapping (live schema governs):**
  - *Antigravity (`invoke_subagent`):* `flash_lite` (lightweight) / `flash` (workhorse default) / `pro` or `'inherit'` (frontier only when justified).
  - *Claude Code (`Agent`):* `haiku` / `sonnet` (workhorse default) / `opus`.
  - *Codex:* use `fork_turns: "none"` + bounded brief when explicit overrides are needed; lightweight if justified / `gpt-6.2-sol` (workhorse default) / `gpt-6.2-astra` or `gpt-6-astra` (frontier necessity floor).
  - *Hermes (`delegate_task` / PC CLIs):* keep coordinator active; use `execute_code` for no-reasoning loops; pick lightest adequate helper preset (`/helpers_<preset>`) and `delegation.reasoning_effort` (`low`/`medium` default, `high` only when warranted).
  - *Grok / Copilot / Paperclip:* pick the lightest adequate subagent/fork/worker model and reasoning effort exposed; default Paperclip Codex worker to `gpt-6.2-sol` (`medium`).

## 3. Dispatch & Verification Checklist
- [ ] Bounded brief: exact goal, deliverable count, owned paths, prohibitions (no secrets, no recursive delegation, no non-transferable approvals), and decisive acceptance check.
- [ ] Model tier and effort set independently from live tool options (no blind frontier inheritance).
- [ ] Child self-report verified against raw output, file paths, or test results before reporting done.

## Merged skills (18 Oct 2026)

Historical copies remain under `references/merged/<name>/`. Use the dynamic policy above and supported host controls for model selection.

- `choose-model`: Historical model-selection rubric at `references/merged/choose-model/ORIGINAL-SKILL.md`.
