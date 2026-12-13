# PC checklist window

One small window for every step that needs Josh's hands at his PC: numbered rows, each with a plain
sentence, one button (**Copy**, **Open**, **Copy + open**, **Run** or **Run as admin**) and a **Done** tickbox,
then a closing line such as *When done, tell Claude "done" and it will re-test.* Any agent (Claude Code,
Codex, Hermes Local or Cloud, OpenClaw, Dot, Paperclip agents) fills it by writing one JSON file.

**When to use it:** Josh asks for his PC steps ("PC checklist", "what do I need to do at the PC?"), or
your work is blocked on two or more things only he can do at the PC. One step can stay a chat line.

## How an agent hands Josh a checklist

1. Write the file (format below). Name it `<yyyyMMdd-HHmm>-<short-name>.json`.
   - **On Josh's PC:** save it in `%USERPROFILE%\pc-checklists\` (or `PC_CHECKLIST_DIR`).
   - **In the cloud:** save it to Drive `AI-Agent-Storage/pc-checklists/` (Josh's PC sees it as
     `G:\My Drive\AI-Agent-Storage\pc-checklists`). Key steps don't work from Drive (see Safety).
2. Check it: `python -B tools/pc-checklist/pc_checklist.py validate FILE` (any OS) or
   `Show-PcChecklist.ps1 -ValidateOnly -Path FILE`. Fix every problem it lists.
3. Open it for him, on the PC: `cmd /c start "" "%USERPROFILE%\ai-rules\tools\pc-checklist\pc-checklist.cmd" "FILE"`.
   If you can't open windows (cloud, sandbox), tell him: *"Your PC checklist is ready: double-click
   **PC checklists** on your desktop."*
4. In chat, keep it to that one line plus anything urgent. Don't repeat the steps.
5. Progress: the window saves ticks beside the file as `<name>.state.json` (`{"done":[1,3],"total":4}`).
   When Josh says "done", check those ticks and re-test before closing the task.
   Built-in checklists (any inside `tools/pc-checklist`, such as `examples/`) are never moved by "file it away": the window saves the ticks and closes,
   so the PC's ai-rules copy stays clean and can update. Ticks and `done/` copies there are git-ignored.

`python -B tools/pc-checklist/pc_checklist.py new "Finish setup" --from "Codex"` prints a starter file.

## Format (version 1)

```json
{
  "version": 1,
  "title": "Finish search_everywhere setup",
  "from": "Claude Code",
  "created": "2026-12-13T08:00:00+08:00",
  "closing": "When done, tell Claude \"done\" and it will re-test each agent.",
  "done_message": "done: search_everywhere setup",
  "steps": [
    {"title": "Hermes Cloud (Telegram)", "detail": "Copies the approval and opens Telegram. Paste and send.",
     "action": "copy_open", "text": "approve search_everywhere", "url": "tg://resolve?domain=example_bot"},
    {"title": "OpenClaw connector", "detail": "Copies the header. Add it as a custom header, save.",
     "action": "copy", "text": "X-Edge-Key: {{secret}}", "secret": "HermesSecrets/EDGE_HUB_KEY"},
    {"title": "Merge gateway PR #20", "action": "open", "url": "https://github.com/OWNER/REPO/pull/20"},
    {"title": "Open the logs folder", "action": "open", "path": "%LOCALAPPDATA%\\hermes\\logs"},
    {"title": "Run the Dot check", "action": "run", "script": "ai-rules:dot-pc-door/check.ps1", "args": ["-Quick"], "admin": true},
    {"title": "Restart your PC", "detail": "Save your work first.", "action": "none"}
  ]
}
```

| Field | Rule |
|---|---|
| `version`, `title` (≤80), `from` (≤60), `steps` (1–15) | required |
| `created` | ISO date-time, Perth offset |
| `closing`, `done_message` | optional; the window has sensible defaults |
| `auto_open` | optional, default `true`: when the window appears it opens each unfinished `open` step's `https://` link in the browser (up to 8). Copy-and-open steps, folders, apps, keys and scripts always wait for Josh's click. Set `false` to stop it. |
| step `title` (≤80), `detail` (≤400) | plain English: what Josh clicks and what happens |
| `action: copy` | `text` (≤4000), `secret`, or both with `{{secret}}` in `text` |
| `action: open` | exactly one of `url` (`https://`, `tg://`, `onepassword://`, `ms-settings:`, `http://localhost`) or `path`: a local drive path (`C:\...`) or one starting `%USERPROFILE%`, `%LOCALAPPDATA%`, `%APPDATA%`, `%ONEDRIVE%` or `%PUBLIC%`; it may only open a folder or a document (txt, md, pdf, png, jpg, gif, csv, log, json, docx, xlsx, pptx), and may not contain `[ ] : ~ %` after the start or `/`. Anything else is a run step. |
| `action: copy_open` | a copy then an open, same fields |
| `action: run` | `script` = `ai-rules:<path>.ps1` or `pc-control:<path>.ps1`; `args` up to 10 simple words; `admin` true/false |
| `action: none` | just a step to tick (restart, sign in, plug in) |

## Safety (checked by both `pc_checklist.py` and the window)

- **No keys in the file.** Text that looks like a key (known key shapes from `sensitive-patterns.json`,
  `--token`-style flags, or any long random string) is refused. Name the Windows Credential Manager entry
  instead (`secret: "HermesSecrets/NAME"`, the same store `set-supermemory-key.ps1` writes). The window
  reads it only when Josh clicks, keeps it out of clipboard history and clears it after 60 seconds.
  Key steps only work for checklists saved on a fixed drive of the PC, with no network drive, junction,
  link or cloud-sync placeholder on the path; never ones synced from Drive. No 1Password CLI.
- **Links:** only the schemes above; no `file:`, `javascript:`, plain `http` sites, port 9222, or
  query strings that carry a token, key or code.
- **Paths:** never programs or scripts (`.exe`, `.ps1`, `.lnk`…), browser profiles or `D:\secrets`.
- **Run steps:** only scripts already inside the ai-rules checkout or `%LOCALAPPDATA%\hermes\pc-control`,
  no `..`, simple arguments only. Josh sees the exact command and confirms; admin shows Windows' prompt.
- **No patient or WA Health content** in any field. `pc_checklist.py validate` runs the shared store/send
  patient filter (`patient_filter.py`) over every field; the window does not, so always validate first.
  Every row shows what its button will do.
- The window is Josh's tool: an agent never clicks its buttons, ticks its boxes or runs its steps for him.

## Files

- `Show-PcChecklist.ps1`: the window (Windows PowerShell 5.1 or pwsh); `-ValidateOnly` runs anywhere.
- `PcChecklist.psm1`: the checks the window applies (no UI).
- `pc_checklist.py`: the same checks for cloud agents and CI; `new` prints a starter file.
- `pc-checklist.cmd`: double-click launcher. `Install-PcChecklistShortcut.ps1`: desktop shortcut + folder.
- `test-cases.json`: cases both checkers must agree on; `test_pc_checklist.py`, `test-pc-checklist.ps1`.
- `examples/`: `first-run.json` (Josh's set-up) and `connector-setup.json` (the search_everywhere window).
