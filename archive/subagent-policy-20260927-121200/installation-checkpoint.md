# Global Codex subagent policy installation

User accepted the reviewed ten-step plan and authorised installation as a general rule for all
chats. Scope implemented: global local Codex subagent policy across projects. Main-chat settings
and interactive-model advice are preserved. Cloud publication and other products' account
settings are outside this local installation.

## Sources and recovery

- Global entry: `C:/Users/joshs/.codex/AGENTS.md`, dedicated `codex-subagent-allocation` block.
- Canonical short rule: `C:/Users/joshs/ai-rules/codex-subagent-rule.md`.
- Detailed procedure: `C:/Users/joshs/ai-rules/codex-subagent-allocation.md`.
- Shared source principle, reference, chat-preferences template and choose-model's subagent-only
  entry were reconciled. Its interactive recommendation body was preserved.
- `manifest.json` maps existing-file backups and original hashes. `protected-hashes.json` records
  hashes only for the unchanged main configuration and other tools' instruction files.
- No repository writes, commits, pushes, provider calls, memory writes or background work.
- Rollback must compare current content against the installation diff and restore only this
  task's changes; do not blindly replace later user edits from the backups.

## Evidence

- New scoped-sync fixture test failed on the original script, exposing unintended all-tool
  updates in isolated fixtures. After implementation it passed scoped/read-only drift checks,
  dedicated-block update, surrounding/other-tool preservation, idempotence, option order,
  missing/duplicate/reversed markers and unknown-option handling.
- Separate regressions first failed for missing-source and whitespace-only-source handling,
  then passed after the script was changed to reject unavailable or blank source without
  replacing the target. The whitespace case was independently identified by the reviewer.
- `python C:/Users/joshs/ai-rules/test-subagent-sync.py`: six reported check groups passed.
- Git Bash syntax check of `sync.sh`: exit 0.
- Live scoped `--check`: observed `DIFFERS` before sync, then `same` afterwards; exit 0.
- Fresh offline `codex debug prompt-input` outside a repository: exact canonical short rule,
  managed marker and detailed-reference pointer present. Full prompt was neither saved nor printed.
- Main configuration and other-tool hashes matched pre-installation; unrelated global instruction
  regions and the interactive-model recommendation body matched their backups.
- No claim of optimal costs, guaranteed compliance, verified backend routing, hot reload of every
  existing chat, Cloud activation or all-tool synchronisation. The current app did reload the new
  global instructions into this chat; fresh loading was separately checked offline.

## Final review and status

Independent review found no policy-semantic defects and identified the whitespace-source sync
edge above. Parent independently reproduced it with a failing fixture, applied the narrow fix,
and reran the focused suite: all six check groups passed. Final Bash syntax and live scoped sync
checks passed; the latter reported `same`. The unchanged installed short rule and configuration
retain the accepted fresh-prompt evidence; no redundant model call was made.

Installation is complete for local Codex. No process or agent remains running for this task.
Cloud and other apps' account preferences were not installed. The updated chat-preferences file
is a portable template, not proof that any account setting changed.
