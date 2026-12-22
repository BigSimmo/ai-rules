# Agent health and recovery

The Windows watchdog owns known service repairs and urgent alerts. The estate daily watch runs `estate_self_heal.py` after its existing checks. The script reads the watchdog snapshot, repair ledger and cloud snapshot. It also reports when no completed weekly Cloudflare export from the last 8 days is in `%USERPROFILE%\Backups\cloudflare-export`; this reads folder names only and alerts once per change. A repair attempt counts as recovery only when a later live snapshot shows the same check healthy. Reports use fixed operational labels and omit raw log and alert text.

Preview the report with `python -B scripts/estate_self_heal.py`. The daily invocation runs the same script with `--publish`. It writes `%LOCALAPPDATA%/hermes/run/estate-self-heal.json` and uses `notify-josh.ps1` for changed findings. A queued receipt records that the alert route accepted the handoff. A rejected alert fails the daily step and remains eligible on its next run. A `delivery_pending` message without a receipt shows an ambiguous handoff. Check the existing alert spool or morning queue before retrying it. The urgent alert path continues to run independently.

For Windows installation, place the Python file beside `pc-control/alerts/daily-watch.ps1`. Add this step inside the daily watch's `try` block, immediately before its top-level `catch`. The existing schedule owns concurrency. Remove this step to disable collection.

```powershell
  Step 'estate-self-heal' {
    $reportScript = Join-Path $alertsDir 'estate_self_heal.py'
    $reportArgs = @('-I', '-B', $reportScript)
    if (-not $DryRun) { $reportArgs += '--publish' }
    $healthReport = & $hermesPy @reportArgs
    if ($LASTEXITCODE -eq 0) {
      $report = ($healthReport -join "`n") | ConvertFrom-Json -ErrorAction Stop
      if ($report.delivery_pending) { 'issues: estate health alert delivery has no receipt' }
      else { 'estate health report complete' }
    }
  }
```

The shared rule is the intake for agent-observed incidents. The agent checks for a current owner, diagnoses, applies an authorised reversible fix when available, and verifies the affected function. Cloud Hermes owns unresolved incidents, with PC Hermes as the backup. Reuse the existing Paperclip issue. If Paperclip is unavailable, retain the incident evidence and update that same issue when access returns. Carry one incident identity, the read-only evidence, what was attempted, and the next action. Use the currently approved handoff and reporting routes. A rollup records what recovered, what remains open, and what only Josh can decide or do.

For live status, check `tier3-cross-agent-surgeon.live_enabled` in the shadow state used by the PC's `pc-control/self-heal-escalate.ps1` and the corresponding run receipts. A dry run or a disabled feature stages no worker. `DISPATCH_READY` records preparation only. Look for a matching `tier3-dispatch` receipt and verify the outcome before claiming a repair. Keep the existing Tier-3 stop conditions.

Roll out the shared rule by exact approved revision through `RULES-ROLLOUT.md`. Confirm the installed fingerprint and a fresh-session canary at an actual repository root for each supported agent. Record hosted chat surfaces separately if their native settings cannot be inspected. The Windows report covers the existing watchdog checks and cloud snapshot. Incidents observed only by an interactive agent enter the existing handoff through that agent.
