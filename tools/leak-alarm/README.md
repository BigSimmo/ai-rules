# Leak alarm

A daily check that none of the PC's API keys has ended up in an agent log or chat transcript.

- **What it reads:** the key values held in Windows user and machine environment variables whose names look like
  keys (`KEY`, `TOKEN`, `SECRET`, `AUTH`, `PASSWORD`...). It compares them with agent log and transcript files
  changed since the last run (Claude Code, Codex, Gemini, OpenClaw, Paperclip and Hermes logs, `D:\Temp\claude`).
- **What it never does:** print, log, store or send a key value. Reports say only "file X holds VARIABLE NAME".
- **Alert:** one unassigned Paperclip task per file in Josh Agents / Agent Ops, titled `Key leak found: <file>`,
  listing the key names (sent with the Hermes Local agent key). If Paperclip can't be reached: a Windows
  notification and an `ALERT-*.txt` file in `%USERPROFILE%\Tools\leak-alarm`. Each file and key pair is
  reported only once; nothing is sent when nothing new is found.
- **Cost:** reads only files changed since the last run; about a minute on the first run, seconds after that.
- **Install or update:** `powershell -NoProfile -ExecutionPolicy Bypass -File tools\leak-alarm\install.ps1`
  (scheduled task "Josh leak alarm": daily 13:00 and 15 minutes after sign-in; no admin).
- **Check by hand:** `python -I leak_alarm.py --dry-run` (prints names and paths, sends nothing);
  `python -I leak_alarm.py --test` (self-test with a made-up key).
- **Scrub a file:** `python -I leak_alarm.py --scrub` lists, by name and count only, where key values sit in the
  same agent logs and transcripts ("would scrub 2 occurrences of NAME in FILE"); nothing changes. Add `--apply`
  to replace each value with `[REDACTED:NAME]`. `--path FILE` limits it to one file. No backup is kept (it
  would keep the secret). A file that is locked or unwritable is skipped and listed. Values under 16 characters
  are ignored. Each value is also matched in its JSON-escaped form. Files written in the last 10 minutes,
  files that change while being scrubbed, and symlinks are skipped (reported). UTF-16 files are not covered.
  With no key values loaded it exits 2 ("no key values loaded"); skipped files give exit 3. Scrubbing hides the value but does not undo the leak: still replace the key.
- **Remove:** `Unregister-ScheduledTask -TaskName 'Josh leak alarm' -Confirm:$false`.

Its partner is the pre-commit check in `.githooks/pre-commit`, which blocks a commit that passes a whole
environment object to an assert or print call (how keys were printed on 13 Dec 2026). Add the comment
`env-dump-ok` to a line that is safe.
