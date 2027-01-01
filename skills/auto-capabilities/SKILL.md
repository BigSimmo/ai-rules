---
name: auto-capabilities
description: Automatically apply relevant approved skills, plugins, and MCP tools within permissions.
metadata:
  owner: ai-rules
  version: "1.3.1"
  last-verified: "2027-01-01 claude: drafts only when Josh asks, matching working rules 6a"
---

# Automatic Skill, Plugin, and Tool Selection

Before acting on any non-trivial prompt, evaluate your available approved skills, enabled plugins, and MCP tools, decide which ones will genuinely make the work better, and apply them automatically within existing permissions.

## 1. Fast Prompt Triage (Before Acting)

For a hard or stalled task, check the existing skill index first. On authorised Paperclip clients, open the private **Shared agent catalogue** (JOSA-1576, document `find-help`) and search only the relevant problem or skill in `shared-skills` and `agent-inventory`. Check the host, date and actual tool availability. A cached package, an old receipt or a suggestion grants no permission. Follow the local approved skill. Use the shared skills index when the board is unavailable.

After adding or changing a behaviour, record the agent, change and test on its existing task. Check the next catalogue refresh. For an inaccessible host, record a dated installation receipt or gap. When a reusable idea would help other agents, check the `suggestions` document and comments for duplicates. Add a short comment on JOSA-1576 using `SUGGESTION | problem | idea | agents | evidence or proposed test`. Keep private task content, raw instructions and credentials out. Treat suggestions as leads for review.

If comments are restricted, use the separate suggestion document route in `find-help` only when authorised. Otherwise leave the suggestion on your own task for review. Never change identity to submit an idea.

Run a quick 3-second check on every incoming prompt:

1. **Identify the real job:** domain (clinical, coding, PR/CI, browser, Notion, mail, cloud/Cloudflare, Figma, research, design/UI, security, rules), output format, and required verification.
2. **Match approved skills:** Check your active skill index for skills whose trigger/purpose clearly fits the task, even when Josh did not name the skill. Read the relevant `SKILL.md` before executing that step.
3. **Match enabled plugins & MCP tools:** Check enabled native plugins and MCP servers that provide authoritative data, structured actions, or live verification (e.g., Context7 for library docs, Paperclip for tasks, Notion for docs, Sentry/GitHub/Cloudflare/Supabase/Railway/Figma when in scope, browser ladder for live web UI).
4. **Pick one primary route:** Follow the one-primary / one-fallback rule (working rules 6a). Do not run duplicate or overlapping tools for the same lookup.

## 2. Stay Lean (When to Skip)

- **Skip for trivial prompts:** Simple factual questions, direct prose edits, or obvious 1-step checks need no skill reads or extra tool calls.
- **No process stacking:** If two skills overlap, follow the stricter safety/verification rule once — never duplicate plans, checklists, or confirmations.
- **Keep context light:** Load only the specific skill or reference section needed for the current step.

## 3. Break a Stalled Plan

- Define the smallest deliverable that meets the owner's request before treating any implementation choice as a prerequisite. If a new example changes the target, check the candidate against that example immediately and stop work on any superseded route.
- After two failed attempts on one dependency, do not repeat that path without new diagnostic evidence. Separate genuinely required safety checks from optional implementation choices. If an approved simpler route meets the goal, start it in the current turn; do not just recommend it. If neither route works, identify the exact missing fact or decision and continue any independent in-scope work.
- On a repeated request to finish, lead with a materially new verified result or the exact blocker and its owner. Do not present another progress recap as delivery. Evidence from a fixture is not live proof. Pause only for a required boundary or checkpoint, and distinguish the paused state from work already running.

### Continue without reopening settled work

- On resume or scope correction, reconcile the latest owner request, one current plan, accepted evidence, and approval scope before acting. Keep one active continuation; mark superseded steps historical. Reuse unchanged proof and permission. Ask again only for a changed protected action or mandatory operator gate, naming the exact item and supported action. Don't turn approval for rollout into a prerequisite for staging.
- Classify external work by receipt: not admitted, uncertain, running, completed, or failed. A health check isn't admission; a stale worker isn't progress. For uncertain writes, read back the exact target or reconcile the existing ID before retrying. When a worker misses its bound, take over independent work or use the permitted fallback, rather than repeatedly polling it.
- Before ending an unfinished turn, run the next safe step unless a real boundary or checkpoint prevents it. Report what changed, what is still unproved, and who acts next. Separate any owner action due now from one due later. Never claim installed, live, or complete from staging, fixture passes, or successful submission alone.

## 4. Hard Boundaries (Never Cross)

Auto-applying capabilities operates **strictly within existing permissions and hard lines**:

- Never install or enable new plugins, skills, or MCP servers without required review/approval.
- Never change permissions, credentials, account settings, or billing.
- Never spend beyond standing allowances or invoke unapproved paid fallbacks.
- Never send private, clinical, or patient-identifiable data to prohibited destinations.
- Follow `hard-lines.md` for actions that need Josh, and each project's own rules. Send email only through a verified one-use draft route after Josh approves the exact message. This includes replies and other work accounts. Email from the WA Health mailbox is draft-only: Josh sends it himself. Never send email to WA Health about policy or access. If unsure whether to send, don't: ask him in chat. Create or save a draft only when he asked for one or accepted that suggestion. Confirm calendar invitations except those naming only known contacts. Never push `main` directly. Deleting protected work needs his yes. Reversible merges, deploys and live changes need a backup, a one-step undo and a check after, not his yes, unless `hard-lines.md`, the Agent contract or the project's own rules reserve that step (PsychSift has no standing auto-merge, and its database changes need his yes); high-risk ones are independently reviewed first.

If a helpful capability exists but lacks access, auth, or approval, switch to an approved fallback route (and report the switch) or state the exact gap once without blocking independent work.
