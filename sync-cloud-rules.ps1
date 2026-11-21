# Deliver the short rules core to Hermes Cloud and, through it, OpenClaw Cloud (estate plan v6, stage 1.6).
# Route: the existing cloud inbox (ask-cloud.ps1). One job, only when the inbox is empty. Nothing is sent
# without -Send; the default prints what would go and the fingerprint the cloud must report back.
#   powershell -File sync-cloud-rules.ps1            show the job and the expected fingerprint
#   powershell -File sync-cloud-rules.ps1 -Send      queue it and wait for the cloud's report
#   powershell -File sync-cloud-rules.ps1 -Check     compare the cloud's last reported fingerprint with core.md
# Built 21 Nov 2026 by Claude Code (estate coordinator). The cloud keeps the text between its own markers; its
# guard files (rollback script, hook scripts, approval settings) are not part of this job and must not be touched.
param([switch]$Send, [switch]$Check, [int]$TimeoutMin = 30)
$ErrorActionPreference = 'Stop'
$core = Join-Path $PSScriptRoot 'core.md'
$inbox = 'C:\Users\joshs\hermes-cloud-inbox'
$state = 'C:\Users\joshs\Backups\claude-work\agent-estate\cloud-rules-sync.json'
$text = [IO.File]::ReadAllText($core).Replace("`r`n", "`n").TrimEnd("`n") + "`n"
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-', '').ToLowerInvariant()
if ($Check) {
  if (-not (Test-Path -LiteralPath $state)) { "DIFFERS  cloud copy never confirmed (expected $sha)"; exit 1 }
  $s = Get-Content -LiteralPath $state -Raw | ConvertFrom-Json
  if ($s.confirmed_sha256 -eq $sha) {
    if ($s.openclaw_delivered) { "same     Hermes Cloud and OpenClaw Cloud (confirmed $($s.confirmed_at))"; exit 0 }
    "PARTIAL  Hermes Cloud matches (confirmed $($s.confirmed_at)); OpenClaw Cloud NOT delivered. $($s.note)"; exit 1
  }
  "DIFFERS  cloud copy confirmed at $($s.confirmed_at) is older than core.md"; exit 1
}
$id = 'RULES-SYNC-' + (Get-Date -Format 'yyyyMMdd-HHmm')
$task = @"
Rules delivery from the PC rules master (ai-rules/core.md). Josh approved this route on 21 Nov 2026 (estate plan v6, stage 1.6).
Do exactly this and nothing else:
1. Save a copy of the current /opt/data/SOUL.md first.
2. In /opt/data/SOUL.md, replace the text between the lines '<!-- BEGIN:josh-hermes-shared-core -->' and '<!-- END:josh-hermes-shared-core -->' with the RULES TEXT below, byte for byte, LF line endings. The BEGIN line may carry extra words after the marker name (an annotated marker): treat a line that starts with '<!-- BEGIN:josh-hermes-shared-core' as the BEGIN marker, and write the exact marker line in its place. Only if no such BEGIN line exists, add both exact markers and the text at the end. If the file already holds more than one such block, change nothing in SOUL.md, report the line numbers, and still do step 3. Change nothing outside the markers.
3. Deliver the same RULES TEXT to OpenClaw Cloud by your existing route to it, between the same two marker lines in its rules file. If you have no working route, say so; do not improvise one.
4. Do not touch any guard file: the rollback script, hook scripts, usage-limit script, or the approval and scheduler settings.
5. Report, on its own lines: 'HERMES_SHA256=<hash>' with the SHA-256 of the text now between the markers on Hermes Cloud (expected $sha); if you found more than one block, also write the line 'MULTIPLE_BLOCKS'. Also report, the same for OpenClaw Cloud or 'not delivered' with the reason, and the path of the saved copy.

RULES TEXT (SHA-256 $sha, $($text.Length) characters):
-----BEGIN RULES-----
$text-----END RULES-----
"@
if (-not $Send) { "Would queue PLAN-$id ($($text.Length) characters of rules, fingerprint $sha). Add -Send to deliver."; exit 0 }
$busy = @(Get-ChildItem "$inbox\new", "$inbox\taken" -File -ErrorAction SilentlyContinue).Count
if ($busy) { "HELD: the cloud inbox has $busy job(s) waiting or running. Try again when it is empty."; exit 2 }
try { $out = & 'C:\Users\joshs\AppData\Local\hermes\pc-control\ask-cloud.ps1' -Task $task -PlanId $id -Wait -TimeoutMin $TimeoutMin -From 'rules sync (ai-rules/sync-cloud-rules.ps1)' } catch { $out = @("ask-cloud failed: $_") }
$out
$joined = ($out | Out-String).ToLowerInvariant()
# The waiter can crash while the report is still being written (sharing violation). The finished report sits in
# the inbox 'done' folder: read it with shared access and retries, so the confirmation is not lost.
$token = 'hermes_sha256=' + $sha
if (-not $joined.Contains($token)) {
  $report = Join-Path $inbox "done\PLAN-$id-report.md"
  for ($i = 0; $i -lt 10 -and -not $joined.Contains($token); $i++) {
    Start-Sleep -Seconds 3
    foreach ($r in @($report, ($report -replace '-report\.md$', '-answer.md'))) {
      if (Test-Path -LiteralPath $r) {
        try {
          $fs = [IO.File]::Open($r, 'Open', 'Read', 'ReadWrite')
          try { $joined += (New-Object IO.StreamReader($fs)).ReadToEnd().ToLowerInvariant() } finally { $fs.Dispose() }
        } catch { }
      }
    }
  }
}
# Match only the fixed token (not the expected hash quoted in the instructions), and fail on duplicate blocks.
$hermes = $joined.Contains($token) -and -not $joined.Contains('multiple_blocks')
[IO.File]::WriteAllText($state, (@{ job = "PLAN-$id"; expected_sha256 = $sha; confirmed_sha256 = $(if ($hermes) { $sha } else { $null }); confirmed_at = (Get-Date).ToString('s'); openclaw_delivered = ($joined -notmatch 'not delivered') -and $hermes; note = 'written by -Send; read the cloud report in hermes-cloud-inbox done' } | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
if ($hermes) { 'cloud reported the expected fingerprint'; exit 0 } else { 'cloud did NOT report the expected fingerprint'; exit 1 }
