---
name: route-a-task
description: Route a task to the right agent, repo, worktree, and Paperclip issue with one owner.
metadata:
  owner: ai-rules
  version: "1.2.0"
  last-verified: "2026-12-20 claude-code: static walk-through and reference check (not run end-to-end)"
---

# Route a Task

Assign each task to a single owner and the right surface without duplicating work.

## Routing rules
0. **Who:** choose the agent from [Which agent suits which job](../../docs/WHICH-AGENT.md), then check it is not paused in Paperclip.
1. **Task board:** Paperclip holds every task, every request to an agent and its discussion (one canonical issue per task, one exclusive owner; Paperclip wakes the owner). Keep handoffs on the owning Paperclip issue. Notion is Docs-only (SOPs, Prompt Vault, Rules mirror).
2. **Coding & projects:** Paperclip / isolated git worktree under `D:\Worktrees\<lane>-<slug>`; never edit dirty primary checkouts or `C:\Users\joshs\ai-rules` directly.
3. **Cloud vs PC:** Cloud Hermes coordinates cloud/off-PC ops (`dispatch-cloud.ps1 -From <agent>`); PC Hermes / local coding CLIs run PC-bound tasks; OpenClaw and Codex execute assigned slices. Check Paperclip Deferred before routing or asking. “Add to deferred list” parks the same issue there in Backlog, unassigned. Follow working rules §7. Only when Josh resumes, restore its working project, move it to To do and assign one eligible agent.
4. **Hard boundaries:** Keep PsychSift, Ward Flow (synthetic only), and Caring Contacts strictly separated; WA Health mail content may go to cloud workers (Josh, 7 and 10 Dec 2026); a UMRN or MRN on its own may be passed on, but never a UMRN or MRN together with a patient name. The guards enforce this on tool-call writes (Paperclip, memory, Notion, GitHub, non-WA-Health mail drafts and sends, other MCP writes, curated memory): Claude Code replaces the name and number with `[patient details removed]` and sends the rest when masking clears the call, otherwise every host refuses; other hosts refuse and ask for a masked resend. WA Health Outlook drafts are exempt, while sends to or from WA Health remain blocked. Only read-verb tool names and approved plain GETs bypass this filter; camelCase Paperclip reads and other non-read-shaped calls are filtered. A name on its own, or a lowercase or single-word name with no title or label, can still pass, so do not rely on the guard alone. Colab never receives raw WA Health patient emails or secrets. Clinical library documents (`B1+B2+B3`) may go to Josh's own Colab with no per-run yes, except one that clearly names a patient, which is held and listed for Josh (Josh, 23 Dec 2026 18:02 AWST, see `colab-operator`). Text sent over a channel the guard does not see (for example a hand-typed `dispatch-cloud.ps1` prompt) is your responsibility.
5. **Browser route ladder:** For anything on the web, go in this order and stop at the first rung that works: (1) an API, connector or MCP tool for the service; (2) your own browser (cloud or the agent's built-in browser); (3) the PC browser through its door, only for jobs that need the PC. Personal Chrome/Edge requires an approved integration and Josh's explicit permission per task in the acting chat (§5). Never pass on consent or attach directly to profiles or `:9222`. Browser rules: `browser-use-cloud`.
