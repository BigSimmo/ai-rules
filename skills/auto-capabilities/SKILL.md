---
name: auto-capabilities
description: Automatically apply relevant approved skills, plugins, and MCP tools within permissions.
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-14 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Automatic Skill, Plugin, and Tool Selection

Before acting on any non-trivial prompt, evaluate your available approved skills, enabled plugins, and MCP tools, decide which ones will genuinely make the work better, and apply them automatically within existing permissions.

## 1. Fast Prompt Triage (Before Acting)

Run a quick 3-second check on every incoming prompt:

1. **Identify the real job:** domain (clinical, coding, PR/CI, browser, Notion, mail, cloud/Cloudflare, Figma, research, design/UI, security, rules), output format, and required verification.
2. **Match approved skills:** Check your active skill index for skills whose trigger/purpose clearly fits the task, even when Josh did not name the skill. Read the relevant `SKILL.md` before executing that step.
3. **Match enabled plugins & MCP tools:** Check enabled native plugins and MCP servers that provide authoritative data, structured actions, or live verification (e.g., Context7 for library docs, Paperclip for tasks, Notion for docs, Crosswalk for messages, Sentry/GitHub/Cloudflare/Supabase/Railway/Figma when in scope, browser ladder for live web UI).
4. **Pick one primary route:** Follow the one-primary / one-fallback rule (working rules 6a). Do not run duplicate or overlapping tools for the same lookup.

## 2. Stay Lean (When to Skip)

- **Skip for trivial prompts:** Simple factual questions, direct prose edits, or obvious 1-step checks need no skill reads or extra tool calls.
- **No process stacking:** If two skills overlap, follow the stricter safety/verification rule once — never duplicate plans, checklists, or confirmations.
- **Keep context light:** Load only the specific skill or reference section needed for the current step.

## 3. Hard Boundaries (Never Cross)

Auto-applying capabilities operates **strictly within existing permissions and hard lines**:

- Never install or enable new plugins, skills, or MCP servers without required review/approval.
- Never change permissions, credentials, account settings, or billing.
- Never spend beyond standing allowances or invoke unapproved paid fallbacks.
- Never send private, clinical, or patient-identifiable data to prohibited destinations.
- Never trigger hard-line actions (sending email, pushing to `main`, deleting protected work, merging deploys, or live production/DB changes) without Josh's explicit confirmation.

If a helpful capability exists but lacks access, auth, or approval, switch to an approved fallback route (and report the switch) or state the exact gap once without blocking independent work.
