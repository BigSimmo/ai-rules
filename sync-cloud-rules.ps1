# Deliver the short rules core to Hermes Cloud and, through it, OpenClaw Cloud (estate plan v6, stage 1.6).
# Route: the existing cloud inbox (ask-cloud.ps1). One job, only when the inbox is empty. Nothing is sent
# without -Send; the default prints what would go and the fingerprint the cloud must report back.
#   powershell -File sync-cloud-rules.ps1            show the job and the expected fingerprint
#   powershell -File sync-cloud-rules.ps1 -Send      queue it and wait for the cloud's report
#   powershell -File sync-cloud-rules.ps1 -Check     compare what the cloud itself last reported with core.md (reads local files only)
#     exit 0 same; 1 differs, rolled back or only part proven; 3 unknown (no reading, or the reading is missing, old or damaged).
#     A record that we SENT the rules is never taken as proof: a delivery can be rolled back after it was reported (23 Nov 2026).
# Built 21 Nov 2026 by Claude Code (estate coordinator). The cloud keeps the text between its own markers; its
# guard files (rollback script, hook scripts, approval settings) are not part of this job and must not be touched.
param([switch]$Send, [switch]$Check, [int]$TimeoutMin = 30,
      [string]$CorePath, [string]$SnapshotPath = 'C:\Users\joshs\hermes-cloud-inbox\status\cloud-snapshot.json',
      [string]$StatePath = 'C:\Users\joshs\Backups\claude-work\agent-estate\cloud-rules-sync.json', [double]$MaxAgeHours = 3, [string]$Now)
$ErrorActionPreference = 'Stop'
$core = if ($CorePath) { $CorePath } else { Join-Path $PSScriptRoot 'core.md' }
$inbox = 'C:\Users\joshs\hermes-cloud-inbox'
$state = $StatePath
$text = [IO.File]::ReadAllText($core).Replace("`r`n", "`n").TrimEnd("`n") + "`n"
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-', '').ToLowerInvariant()
if ($Check) {
  function Unknown([string]$why) { "UNKNOWN  Hermes Cloud rules copy: $why"; exit 3 }
  $utcNow = if ($Now) { [DateTimeOffset]::Parse($Now, [Globalization.CultureInfo]::InvariantCulture) } else { [DateTimeOffset]::UtcNow }
  if (-not (Test-Path -LiteralPath $SnapshotPath)) { Unknown 'the cloud has sent no status snapshot' }
  try { $snap = [IO.File]::ReadAllText($SnapshotPath) | ConvertFrom-Json } catch { Unknown 'the status snapshot cannot be read' }
  $taken = [DateTimeOffset]::MinValue
  $rawTime = $snap.time.utc
  if ($rawTime -is [DateTime]) { $taken = [DateTimeOffset]$rawTime.ToUniversalTime() }
  elseif (-not [DateTimeOffset]::TryParse([string]$rawTime, [Globalization.CultureInfo]::InvariantCulture, [Globalization.DateTimeStyles]::AssumeUniversal, [ref]$taken)) { Unknown 'the status snapshot carries no readable time' }
  $age = ($utcNow - $taken).TotalHours
  if ($age -lt -0.25) { Unknown 'the status snapshot is dated in the future' }
  if ($age -gt $MaxAgeHours) { Unknown ('the last status snapshot is {0:n0} h old' -f $age) }
  $read = $taken.ToOffset([TimeSpan]::FromHours(8)).ToString('dd MMM HH:mm')
  # HERMES_SHA256 is written by the cloud from the rules block it is running now; take it wherever the snapshot puts it.
  $values = New-Object Collections.ArrayList
  function Find-Key($node) {
    if ($node -is [Collections.IEnumerable] -and $node -isnot [string]) { foreach ($x in $node) { Find-Key $x } }
    elseif ($node -is [pscustomobject]) { foreach ($q in $node.PSObject.Properties) { if ($q.Name -eq 'HERMES_SHA256') { [void]$values.Add([string]$q.Value) } else { Find-Key $q.Value } } }
  }
  Find-Key $snap
  $distinct = @($values | Sort-Object -Unique)
  if (-not $distinct.Count) {
    $sent = $null; if (Test-Path -LiteralPath $state) { try { $sent = [IO.File]::ReadAllText($state) | ConvertFrom-Json } catch { } }
    if ($sent -and $sent.expected_sha256 -eq $sha -and $snap.transaction.status -eq 'reverted' -and $snap.transaction.task_id -and $snap.transaction.task_id -eq $sent.job) {
      "DIFFERS  Hermes Cloud rolled back its last rules delivery ($($sent.job)); read $read"; exit 1
    }
    Unknown "the cloud does not report its rules fingerprint yet (snapshot read $read)"
  }
  if ($distinct.Count -gt 1) { Unknown "the snapshot holds more than one rules fingerprint (read $read)" }
  if ($distinct[0] -notmatch '^[0-9a-fA-F]{64}$') { Unknown "the cloud reports no usable rules fingerprint (read $read)" }
  if ($distinct[0].ToLowerInvariant() -ne $sha) { "DIFFERS  Hermes Cloud reports $($distinct[0].Substring(0, 8).ToLowerInvariant()), core.md is $($sha.Substring(0, 8)) (read $read)"; exit 1 }
  # OpenClaw Cloud reports no fingerprint, so nothing here can prove its copy; a past delivery is not proof.
  "PARTIAL  Hermes Cloud reports the current rules (read $read); OpenClaw Cloud unknown (it reports no fingerprint)"; exit 1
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
