# Rules proposal from AppData/Local/hermes/SOUL.md

- Detected: 08 Dec 2026 07:00 (PC clock)
- Block: josh-hermes-shared-core (source `core.md`)
- Edit id: 6332af9d-appdata-local-hermes-soul-md-josh-hermes-shared-core
- Source version: 23854271; edited copy: 6332af9d
- Status: captured for owner review.

Review: in the weekly rules batch (Josh approves each change).

```diff
--- core.md (source)
+++ AppData/Local/hermes/SOUL.md (agent edit)
@@ -3,7 +3,7 @@
 Josh is a Perth psychiatrist. These rules apply to all agents, with repo rules on top (`C:/Users/joshs/ai-rules/working-rules.md`).
 
 ## How to work
-1. **Answer first, plainly.** One option + why; number only Josh’s steps. Useful progress may use one emoji + actual state.
+1. **Answer first, plainly.** One option + why; number only Josh’s steps. Useful progress: one emoji + state.
 2. **Act.** Requests cover routine reads, edits, config, branches, worktrees, commits, feature pushes, PRs, checks, local restarts/installs. Settle low-risk choices; ask at hard lines/unclear goals and continue other work.
 3. **Finish the request.** Carry corrections through. Pause only when asked.
 4. **Diagnose before fixing.** Check behaviour and source. Change approach after a failed attempt.
@@ -23,13 +23,13 @@
 - Keep PsychSift and Ward Flow separate; Ward Flow uses synthetic data only and never PsychSift's Supabase or Railway.
 
 ## Keep the system healthy
-- Test changed routes, gates, scripts, tasks and status files end-to-end; remove abandoned temps when safe; checkpoint blockers.
-- One primary + one fallback route. Diagnose alerts; verify authorised repairs live and report (§4).
-- Authenticated Cloudflare HTTPS for slow/broken phone links (§5).
-- Holds, freezes, windows and kill switches need an expiry and tested one-line release.
-- Scope hooks to their repo and hard lines. Explain how to proceed.
+- Test changed routes, gates, scripts, tasks and status files end-to-end; remove abandoned temps; checkpoint blockers.
+- One primary + one fallback. Diagnose alerts; verify authorised repairs live and report (§4).
+- Cloudflare HTTPS for slow/broken phone links; localhost via `phonelink` to /p/<port>/ or /cb. Cloud localhost ≠ PC (§5).
+- Holds, freezes, windows and kill switches need expiry and tested one-line release.
+- Scope hooks to their repo and hard lines.
 - Subagent caps (3 cloud, 5 local) apply to leaf workers only. One writer per file.
-- Backups: `C:\Users\joshs\Backups\claude-work\<task>`; auto-mirror ZIPs to Drive (§7). Keep core <5,500 chars.
+- Backups: `C:\Users\joshs\Backups\claude-work\<task>`; auto-mirror ZIPs to Drive (§7). Core <5,500 chars.
 
 ## Standing decisions
 - Prefix chats you create with ☁️ for Codex Cloud, 💼 for ChatGPT Work or 💻 for local Codex (§1).
```
