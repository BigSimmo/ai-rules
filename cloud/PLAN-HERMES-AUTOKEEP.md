# Hermes Cloud: auto-keep healthy config changes (no Telegram confirm codes)

Approved by Josh on 12 Dec 2026, 08:39 AWST, in the Claude project chat (decision card
"How should Hermes Cloud's Telegram 'Confirm' step go away?", option "Auto-keep if Hermes is healthy":
"No confirm codes ever. After a change, Hermes checks itself at 10 minutes: healthy keeps it, broken
undoes it automatically."). His words in the same chat: "completely remove all of the requirements to
send a cloud message to Hermes".

Delivery: after the ai-rules PR that adds this file merges, send this file's TASK section to Hermes Cloud
with `ask-cloud.ps1 -Task ((Get-Content -Raw cloud/PLAN-HERMES-AUTOKEEP.md) -split '(?m)^## TASK\s*$')[1].Trim() -PlanId HERMES-AUTOKEEP-<yyyyMMdd-HHmm> -Wait`
from the PC. The change edits Hermes Cloud's own rollback guard, so Hermes may still ask for one last
`Confirm PLAN-HERMES-AUTOKEEP-...` in Telegram, because the old guard is the one checking it. That is the
final code; every later change keeps itself when Hermes is healthy.

## TASK

Josh approved this change on 12 Dec 2026 (Claude project chat, 08:39 AWST). Do exactly this:

1. Back up `/opt/data/scripts/preflight_rollback.py` (or wherever the live PLAN rollback guard lives;
   report its path) to `/opt/data/backups/preflight_rollback.py.before-HERMES-AUTOKEEP`.
2. Change the scheduled callback (`tick`) so that when a `pending` transaction reaches its deadline it
   no longer always restores. Instead:
   a. If `expected_sha256` is set, the target still hashes to `expected_sha256`, and `healthy()` is true,
      mark the transaction `confirmed` with `confirmed_by: "auto-health"`, `confirmed_at`, and
      `confirmed_sha256`; when the target is the live `config.yaml`, also write it to the LKG copy,
      exactly as `confirm()` does today.
   b. Otherwise keep today's behaviour: restore the baseline (or mark `conflict` if the file changed again).
   c. `healthy()` must be deterministic, use no model, and finish within 90 seconds. It is true only
      when ALL of these pass: the target parses (YAML for `.yaml`/`.yml` files); `/opt/hermes/bin/hermes status`
      exits 0 and its output contains the exact gateway-running line that
      `/opt/data/scripts/cloud_health_check.py` already treats as healthy (quote that exact string in your
      report and match it literally); and, if the dashboard service is enabled in its service
      configuration, `http://127.0.0.1:9119/api/health` answers 200. Any exception or timeout counts as
      unhealthy.
3. Do not arm a rollback, and do not ask Josh for a Telegram confirmation, for rules-text deliveries to
   the managed block in `SOUL.md`; the saved copy is the undo.
4. Keep `confirm()` and the Telegram route working as an optional early keep, and keep `restore`,
   `abandon` and the conflict handling unchanged.
5. After every auto-keep or auto-undo, send Josh one short Telegram line, e.g.
   `Kept PLAN-X (healthy at 10 min)` or `Undid PLAN-X: Hermes was unhealthy (gateway not running)`.
   Never ask him for a code.
6. Update your own instructions/skills that tell Josh to "send Confirm PLAN-..." so they say the change
   keeps itself when healthy.
7. Tests: add fixtures for (i) healthy at deadline -> confirmed by auto-health, LKG updated;
   (ii) unhealthy -> restored; (iii) target changed again -> conflict, nothing overwritten;
   (iv) `healthy()` raising or timing out -> restored. Run them and the existing rollback tests.
8. Report, on their own lines: the guard path, `AUTOKEEP=installed`, the test counts, and the backup path.
   Do not change any other guard file, approval setting or hook.
