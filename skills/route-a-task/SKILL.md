---
name: route-a-task
description: Route a task to the right agent, repo, worktree, and ledger (Paperclip/Crosswalk) with one owner.
---

# Route a Task

Assign each task to a single owner and the right surface without duplicating work.

## Routing rules
1. **Live master coding & ops board:** Paperclip (sole live master coding & ops board; one canonical issue per task, one exclusive owner). Notion is Docs-only (SOPs, Prompt Vault, Rules mirror).
2. **Coding & projects:** Paperclip / isolated git worktree under `D:\Worktrees\<lane>-<slug>`; never edit dirty primary checkouts or `C:\Users\joshs\ai-rules` directly.
3. **Cloud vs PC:** Cloud Hermes coordinates cloud/off-PC ops (`dispatch-cloud.ps1 -From <agent>`); PC Hermes / local coding CLIs run PC-bound tasks; OpenClaw and Codex execute assigned slices; Crosswalk holds `lessons`, `deferred`, and fallback.
4. **Hard boundaries:** Keep PsychSift, Ward Flow (synthetic only), and Caring Contacts strictly separated; WA Health mail content may go to cloud workers (Josh, 7 and 10 Dec 2026); a UMRN or MRN on its own may be passed on, but never a UMRN or MRN together with a patient name. This exception applies to every route and every delegation, with no carve-out.
