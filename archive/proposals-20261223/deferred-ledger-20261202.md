# Proposal: Cross-Agent Deferred Ledger (`Crosswalk joshagentshq` -> `deferred`)

**Requested by:** Josh (`2026-12-02 21:02 AWST`) — *"Please can you also setup a deferred list for me. When I say deferred ... you add it to a deferred ledger. And please wire this up across all agents and ensure it is working."*
**Status:**
- Live in Crosswalk `joshagentshq` table `deferred` (`rule: "any"`, seeded with `#16` Cloudflare Sandbox SDK + `#22` Cloudflare Hyperdrive).
- Updated `C:\Users\joshs\ai-rules\chat-preferences.md`.
- `C:\Users\joshs\ai-rules\global-rules.md` awaits Josh's human apply (protected by `shared-safety-guard` / `guards.json`).

---

## Proposed Diffs for `C:\Users\joshs\ai-rules\global-rules.md`

### 1. Core block (`global-rules-core` — keeps `core.md` <= 5,480 / 5,500 chars)
Replace:
```markdown
- Notion is the durable task ledger. Paperclip dispatches live coding and projects. Crosswalk `joshagentshq` is the cloud fallback, lessons and shared files/mail. No two-way sync.
- Ping assignees on assignment and when stale. Close only on evidence. Otherwise record progress or blocker and next action. See working rules 7.

## Memory and records
Skip Supermemory in temporary, incognito or off-the-record chats. Keep opted-out text out of captures. Filter private text before search or save. Verify gaps and decisions against sources, scope, dates and replacements. On "Lesson:", a no, or a repeated instruction, fix it and add Josh's exact words (no patient/work-mail text) to Crosswalk `lessons`. Prompts use `prompt-library` or working rules 7.
```
With:
```markdown
- Notion is the durable task ledger. Paperclip runs coding/projects. Crosswalk `joshagentshq` holds `lessons`, `deferred`, cloud fallback and files/mail (no two-way sync).
- Ping assignees on assignment and when stale. Close only on evidence. Otherwise record progress or blocker and next action. See working rules 7.

## Memory and records
Skip Supermemory in temporary, incognito or off-the-record chats. Keep opted-out text out of captures; filter private text before search or save. Verify gaps/decisions against sources, scope, dates and replacements. On "Lesson:", a no, or repeated instruction, fix it and log Josh's words (no patient/work-mail text) to Crosswalk `lessons`. On "deferred"/"defer", log to Crosswalk `deferred`. Prompts use `prompt-library` or working rules 7.
```

### 2. Detail block (`global-rules-detail`, Section 7)
Insert after the `lessons` sentence:
```markdown
**Deferred ledger:** When Josh says "deferred", "defer this", "leave X for now", or asks to view/resume deferred work, every agent logs/reads/updates Crosswalk `joshagentshq` table `deferred` (`date, item, project, reason, revisit_when, agent, status [deferred|resumed|done|cancelled], josh_words, source_ref, topic_key`; deduplicate by `topic_key` or normalized `item` via `tables read` before `add`; zero secrets, patient IDs or WA Health mail); if an active Notion `dot Task Ledger` row already exists for that item, also set `Status = Paused` and `Deferred: <reason>` in `Next action` (never create new Notion schemas); if Crosswalk is unreachable, append to `Backups\claude-work\agent-estate\deferred\inbox.md`.
```

### 3. Public block (`global-rules-public`)
Append to `- **Roles and tasks:**`:
```markdown
When the owner says "deferred" or "defer", record/update it in Crosswalk `deferred` (no secrets or clinical/patient data) and pause any open task-ledger row.
```

---

## One-Line PowerShell Apply & Sync (Run by Josh in Windows PowerShell)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File C:\Users\joshs\ai-rules\proposals\apply-deferred-rule.ps1
```
