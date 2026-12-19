# Leak alarm

A daily check that none of your API keys has ended up in an agent log or chat transcript. Runs on Windows and Linux cloud hosts using Python's standard library only.

- **What it reads:** on Windows, key values held in user and machine environment variables whose names look like
  keys (`KEY`, `TOKEN`, `SECRET`, `AUTH`, `PASSWORD`...). Anywhere (Linux or Windows), pass one or more
  `--env-file PATH` files (comments, blank lines, `export ` prefixes and surrounding quotes are handled
  automatically; repeated files are combined without dropping duplicate variable names). If no `--env-file` is
  given on non-Windows, it checks `os.environ` with the same name and 16-character minimum filter.
  It compares those values with agent log and transcript files changed since the last run (on Windows: Claude Code,
  Codex, Gemini, OpenClaw, Paperclip and Hermes logs, `D:\Temp\claude`; override anywhere with repeatable `--root DIR`).
  `.env` files and passed `--env-file` paths are skipped automatically.
- **What it never does:** print, log, store or send a key value. Reports say only "file X holds VARIABLE NAME".
- **Alert:** one unassigned Paperclip task per file in Josh Agents / Agent Ops, titled `Key leak found: <file>`,
  listing the key names (requires `PAPERCLIP_API_URL`, `PAPERCLIP_COMPANY_ID`, and
  `PAPERCLIP_AGENT_KEY_HERMES_LOCAL` in the environment or an `--env-file`). If Paperclip can't be reached:
  - on Windows: a Windows notification and an `ALERT-*.txt` file in `%USERPROFILE%\Tools\leak-alarm` (or `--alert-dir`);
  - on Linux: an `ALERT-*.txt` file in `--alert-dir` (default `~/.leak-alarm`), with no Windows toast.
  `--alert-dir` also holds `state.json` (seen-alert history and last run time). Each file and key pair is
  reported only once; nothing is sent when nothing new is found.
- **Cost:** reads only files changed since the last run; about a minute on the first run, seconds after that.
- **Install or update (Windows):** `powershell -NoProfile -ExecutionPolicy Bypass -File tools\leak-alarm\install.ps1`
  (scheduled task "Josh leak alarm": daily 13:00 and 15 minutes after sign-in; no admin).
- **Linux / cloud hosts (daily cron):** copy `leak_alarm.py` (or pull `ai-rules`) onto the host, test your full
  command (with `--env-file` and `--root`) once with `--dry-run`, then add a daily crontab entry (`crontab -e`).
  Point `--root` at log and transcript folders (avoid folders containing config/auth `.json` files that are meant
  to hold keys):

  ```cron
  # Daily at 05:00 local time: scan Hermes Cloud / OpenClaw Cloud logs for leaked keys
  0 5 * * * mkdir -p "$HOME/.leak-alarm" && /usr/bin/python3 -I /opt/ai-rules/tools/leak-alarm/leak_alarm.py --env-file "$HOME/.hermes/.env" --env-file "$HOME/.openclaw/.env" --root "$HOME/.hermes/logs" --root /opt/data/logs --root "$HOME/.openclaw/logs" --alert-dir "$HOME/.leak-alarm" >> "$HOME/.leak-alarm/cron.log" 2>&1
  ```

  Adjust `/opt/ai-rules/...` to wherever you placed `leak_alarm.py`, and skip any `--env-file` or `--root` flag
  the host does not use (you can also add transcript folders such as `~/.hermes/sessions` or `~/.openclaw/sessions`).
  If Paperclip is unreachable or unconfigured on the host, check `~/.leak-alarm/ALERT-*.txt` for findings (file
  paths and key names only).
- **Check by hand:** `python -I leak_alarm.py --dry-run` (use `python3` on Linux; add `--env-file` and `--root`
  on Linux; prints names and paths, sends nothing); `python -I leak_alarm.py --test` (self-test with a made-up key).
- **Scrub a file:** `python -I leak_alarm.py --scrub` lists, by name and count only, where key values sit in the
  same agent logs and transcripts ("would scrub 2 occurrences of NAME in FILE"); nothing changes. Add `--apply`
  to replace each value with `[REDACTED:NAME]`. `--path FILE` limits it to one file. `--env-file` and `--root`
  also work with `--scrub`. No backup is kept (it would keep the secret). A file that is locked or unwritable is
  skipped and listed. Values under 16 characters are ignored. Each value is also matched in its JSON-escaped form.
  Files written in the last 10 minutes, files that change while being scrubbed, and symlinks are skipped (reported).
  UTF-16 files are not covered. With no key values loaded (or no readable `--env-file`) it exits 2; skipped
  recent, locked, unwritable, unreadable, or modified files give exit 3 (symlinks are logged and exit 0).
  Scrubbing hides the value but does not undo the leak: still replace the key.
- **Remove (Windows):** `Unregister-ScheduledTask -TaskName 'Josh leak alarm' -Confirm:$false`.

Its partner is the pre-commit check in `.githooks/pre-commit`, which blocks a commit that passes a whole
environment object to an assert or print call (how keys were printed on 13 Dec 2026). Add the comment
`env-dump-ok` to a line that is safe.
