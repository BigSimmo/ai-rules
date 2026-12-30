# Deliver the short rules core to Hermes Cloud and, through it, OpenClaw Cloud (estate plan v6, stage 1.6).
# Route: the existing cloud inbox (ask-cloud.ps1). One job, only when the inbox is empty. Nothing is sent
# without -Send; the default prints what would go and the fingerprint the cloud must report back.
#   powershell -File sync-cloud-rules.ps1            show the job and the expected fingerprint
#   powershell -File sync-cloud-rules.ps1 -Send      queue it and wait for the cloud's report
#   powershell -File sync-cloud-rules.ps1 -Check     compare what Hermes Cloud last reported and OpenClaw Cloud gateway SOUL.md SHA-256 with core.md
#     exit 0 all matched; 1 differs or only Hermes Cloud proven; 3 unknown (no reading, or it is missing, old, damaged or ambiguous).
#     A record that we SENT the rules is never taken as proof: a delivery can be rolled back after it was reported (23 Nov 2026).
# Built 21 Nov 2026 by Claude Code (estate coordinator). The cloud keeps the text between its own markers; its
# guard files (rollback script, hook scripts, approval settings) are not part of this job and must not be touched.
[CmdletBinding(PositionalBinding = $false)]
param([switch]$Send, [switch]$Check, [int]$TimeoutMin = 30, [string]$TestCore, [string]$TestSnapshot, [string]$TestState, [string]$TestNow, [string]$TestOpenClawJson, [string]$RequireSnapshotAfter)
if (-not $Check -and ($TestCore -or $TestSnapshot -or $TestState -or $TestNow -or $TestOpenClawJson)) { 'REFUSED: the Test options work only with -Check'; exit 4 }
$hasCutoff = $PSBoundParameters.ContainsKey('RequireSnapshotAfter')
if (-not $Check -and $hasCutoff) { 'REFUSED: -RequireSnapshotAfter works only with -Check'; exit 4 }
if ($Check -and $Send) { 'REFUSED: use -Check or -Send, not both'; exit 4 }
$ErrorActionPreference = 'Stop'
$core = if ($TestCore) { $TestCore } else { Join-Path $PSScriptRoot 'core.md' }
$inbox = 'C:\Users\joshs\hermes-cloud-inbox'
$state = if ($TestState) { $TestState } else { 'C:\Users\joshs\Backups\claude-work\agent-estate\cloud-rules-sync.json' }
$snapshot = if ($TestSnapshot) { $TestSnapshot } else { 'C:\Users\joshs\hermes-cloud-inbox\status\cloud-snapshot.json' }
$text = [IO.File]::ReadAllText($core).Replace("`r`n", "`n").TrimEnd("`n") + "`n"
$sha = [BitConverter]::ToString([Security.Cryptography.SHA256]::Create().ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-', '').ToLowerInvariant()
if ($Check) {
  function Unknown([string]$why) { "UNKNOWN  Hermes Cloud rules copy: $why"; exit 3 }
  $iso = '\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)\z'
  $inv = [Globalization.CultureInfo]::InvariantCulture
  [DateTimeOffset]$snapshotCutoff = [DateTimeOffset]::MinValue
  if ($hasCutoff) {
    if ($RequireSnapshotAfter -notmatch $iso) { 'REFUSED: -RequireSnapshotAfter needs an ISO-8601 timestamp with timezone'; exit 4 }
    if (-not [DateTimeOffset]::TryParse($RequireSnapshotAfter, $inv, [Globalization.DateTimeStyles]::None, [ref]$snapshotCutoff)) {
      'REFUSED: -RequireSnapshotAfter is not a valid timestamp'; exit 4
    }
  }
  $utcNow = if ($TestNow) { [DateTimeOffset]::Parse($TestNow, $inv) } else { [DateTimeOffset]::UtcNow }
  if (-not (Test-Path -LiteralPath $snapshot)) {
    if ($hasCutoff) { "PENDING  No post-delivery snapshot yet; recheck with the same cutoff ($RequireSnapshotAfter), without resending"; exit 5 }
    Unknown 'the cloud has sent no status snapshot'
  }
  try { $raw = [IO.File]::ReadAllText($snapshot); $snap = $raw | ConvertFrom-Json } catch { Unknown 'the status snapshot cannot be read' }
  if ($snap -isnot [pscustomobject]) { Unknown 'the status snapshot is not in the expected form' }
  $when = $snap.time.utc
  if ($when -is [DateTime]) { $taken = [DateTimeOffset]$when.ToUniversalTime() }
  elseif ($when -is [string] -and $when -match $iso) { try { $taken = [DateTimeOffset]::Parse($when, $inv) } catch { Unknown 'the status snapshot carries no readable time' } }
  else { Unknown 'the status snapshot carries no readable time' }
  $age = ($utcNow - $taken).TotalMinutes
  if ($age -lt -5) { Unknown 'the status snapshot is dated in the future' }
  if ($hasCutoff -and $taken -le $snapshotCutoff) {
    "PENDING  The current snapshot is not after delivery completion; recheck with the same cutoff ($RequireSnapshotAfter), without resending"; exit 5
  }
  if ($age -gt 60) { Unknown ('the last status snapshot is {0:n0} min old' -f $age) }   # they arrive about every 10 minutes
  $read = $taken.ToOffset([TimeSpan]::FromHours(8)).ToString('dd MMM HH:mm', $inv)
  if ($raw -match 'MULTIPLE_BLOCKS') { Unknown "the cloud reports more than one rules block (read $read)" }
  # Only the top-level HERMES_SHA256 counts: the cloud computes it from the block it is running. The same words deeper in the
  # snapshot (an expected value, a request, an error text) prove nothing.
  $field = @($snap.PSObject.Properties | Where-Object { $_.Name -ceq 'HERMES_SHA256' })
  if (-not $field.Count) {
    $note = ''
    try { $sent = [IO.File]::ReadAllText($state) | ConvertFrom-Json; if ($sent.job -and $snap.transaction.status -eq 'reverted' -and $snap.transaction.task_id -eq $sent.job) { $note = "; it rolled back $($sent.job)" } } catch { }
    Unknown "the cloud does not report its rules fingerprint (read $read$note)"
  }
  $value = $field[0].Value
  if ($value -isnot [string] -or $value -notmatch '\A[0-9a-fA-F]{64}\z') { Unknown "the cloud reports no usable rules fingerprint (read $read)" }
  $value = $value.ToLowerInvariant()
  if ($value -ne $sha) { "DIFFERS  Hermes Cloud reports $($value.Substring(0, 8)), core.md is $($sha.Substring(0, 8)) (read $read)"; exit 1 }
  $isTest = [bool]($TestCore -or $TestSnapshot -or $TestState -or $TestNow)
  if ($isTest -and -not $TestOpenClawJson) {
    "PARTIAL  Hermes Cloud reports the current rules (read $read); OpenClaw Cloud unknown (it reports no fingerprint)"; exit 1
  }
  $ocRaw = $null
  if ($TestOpenClawJson) {
    try { $ocRaw = [IO.File]::ReadAllText($TestOpenClawJson) } catch { $ocRaw = $null }
  } else {
    $ocNode = 'C:\Users\joshs\Tools\OpenClaw\BrowserNode\runtime\node.exe'
    if (-not (Test-Path -LiteralPath $ocNode)) { $ocNode = 'node' }
    $ocScript = 'C:\Users\joshs\Tools\OpenClaw\Integrations\workflows\hosted_health.mjs'
    if (Test-Path -LiteralPath $ocScript) {
      try { $ocRaw = (& $ocNode $ocScript --rules-sha 2>$null | Out-String).Trim() } catch { $ocRaw = $null }
    }
  }
  if ($ocRaw) {
    try {
      $oc = $ocRaw | ConvertFrom-Json
      if ($oc.multiple_blocks -eq $true) {
        "PARTIAL  Hermes Cloud reports the current rules (read $read); OpenClaw Cloud reports more than one rules block"; exit 1
      }
      if ($oc.ok -eq $true -and ($oc.sha256 -is [string]) -and $oc.sha256 -match '\A[0-9a-fA-F]{64}\z') {
        $ocSha = $oc.sha256.ToLowerInvariant()
        if ($ocSha -eq $sha) {
          "MATCH    Hermes Cloud and OpenClaw Cloud both report the current rules ($($sha.Substring(0, 8)), read $read)"; exit 0
        }
        "DIFFERS  Hermes Cloud reports current rules (read $read), OpenClaw Cloud reports $($ocSha.Substring(0, 8)) vs $($sha.Substring(0, 8))"; exit 1
      }
    } catch { }
  }
  "PARTIAL  Hermes Cloud reports the current rules (read $read); OpenClaw Cloud unknown (it reports no fingerprint)"; exit 1
}
$id = 'RULES-SYNC-' + (Get-Date -Format 'yyyyMMdd-HHmm')
$task = @"
Rules delivery from the PC rules master (ai-rules/core.md). Josh approved this route on 21 Nov 2026 (estate plan v6, stage 1.6).
Do exactly this and nothing else:
1. Save a copy of the current /opt/data/SOUL.md first.
2. In a staged copy under /opt/data/staging (see step 4), replace the text between the lines '<!-- BEGIN:josh-hermes-shared-core -->' and '<!-- END:josh-hermes-shared-core -->' with the RULES TEXT below, byte for byte, LF line endings. The BEGIN line may carry extra words after the marker name (an annotated marker): treat a line that starts with '<!-- BEGIN:josh-hermes-shared-core' as the BEGIN marker, and write the exact marker line in its place. Only if no such BEGIN line exists, add both exact markers and the text at the end. If the file already holds more than one such block, change nothing in SOUL.md, report the line numbers, and still do step 3. Change nothing outside the markers.
3. Prepare the OpenClaw Cloud candidate by the existing route. Keep it review-only and report any missing route. Do not change the live workspace.
4. Do not touch any guard file: the rollback script, hook scripts, usage-limit script, ESTOP, patient filter, or the approval and scheduler settings.
   Stage only in this job. Keep the candidate and manifest under /opt/data/staging and report the plan ID and full manifest SHA. Do not arm a guard or write a live file in this job. Activation of the staged candidate happens in the separate follow-up step: the acting agent may activate reviewed routine non-guard rules text with backup, one-step undo, and SHA-256 read-back (no Josh tap or PC-signed proof needed for routine text), while guard, ESTOP, patient-filter, or reserved hard-line decisions still require Josh's exact words once in the originating chat for the exact file SHA-256. Never route approval through another agent or ask Josh to paste commands. Preserve the backup from step 1 and report the OpenClaw backup path if applicable.
5. Report, on its own lines: 'STAGED_PLAN=<full plan id>', 'STAGED_SHA256=<full 64-hex sha>', 'HERMES_SHA256=<hash>' with the SHA-256 of the text between the markers in the STAGED SOUL.md (expected $sha), and 'OPENCLAW_SHA256=<hash>' (or 'OPENCLAW_SHA256=not_delivered' with the reason); if you found more than one block, also write the line 'MULTIPLE_BLOCKS'. Also report the path of the saved copy.

RULES TEXT (SHA-256 $sha, $($text.Length) characters):
-----BEGIN RULES-----
$text-----END RULES-----
"@
if (-not $Send) { "Would queue PLAN-$id ($($text.Length) characters of rules, fingerprint $sha). Add -Send to stage it on Hermes Cloud."; exit 0 }
$busy = @(Get-ChildItem "$inbox\new", "$inbox\taken" -File -ErrorAction SilentlyContinue).Count
if ($busy) { "HELD: the cloud inbox has $busy job(s) waiting or running. Try again when it is empty."; exit 2 }
try { $out = & 'C:\Users\joshs\AppData\Local\hermes\pc-control\ask-cloud.ps1' -Task $task -PlanId $id -Wait -TimeoutMin $TimeoutMin -From 'rules sync (ai-rules/sync-cloud-rules.ps1)' } catch { $out = @("ask-cloud failed: $_") }
$out
$rawAll = ($out | Out-String)
# The waiter can crash while the report is still being written (sharing violation). The finished report sits in
# the inbox 'done' folder: read it with shared access and retries, so the confirmation is not lost.
$hermesLineRe = '(?im)^HERMES_SHA256=' + [regex]::Escape($sha) + '\s*$'
if ($rawAll -notmatch $hermesLineRe) {
  $report = Join-Path $inbox "done\PLAN-$id-report.md"
  for ($i = 0; $i -lt 10 -and $rawAll -notmatch $hermesLineRe; $i++) {
    Start-Sleep -Seconds 3
    foreach ($r in @($report, ($report -replace '-report\.md$', '-answer.md'))) {
      if (Test-Path -LiteralPath $r) {
        try {
          $fs = [IO.File]::Open($r, 'Open', 'Read', 'ReadWrite')
          try { $part = (New-Object IO.StreamReader($fs)).ReadToEnd(); $rawAll += "`n" + $part } finally { $fs.Dispose() }
        } catch { }
      }
    }
  }
}
# Require line-anchored tokens only (never echoed prompts or error substrings), and fail on duplicate blocks.
$hermes = ($rawAll -match $hermesLineRe) -and ($rawAll -cnotmatch '(?m)^MULTIPLE_BLOCKS\s*$')
$stagedPlan = if ($rawAll -cmatch '(?m)^STAGED_PLAN=(PLAN-[A-Za-z0-9._-]+)\s*$') { $Matches[1] } else { $null }
$stagedSha = if ($rawAll -match '(?im)^STAGED_SHA256=([0-9a-f]{64})\s*$') { $Matches[1].ToLowerInvariant() } else { $null }
if ($hermes -and -not ($stagedPlan -and $stagedSha)) { $hermes = $false }
$openclawLineRe = '(?im)^OPENCLAW_SHA256=' + [regex]::Escape($sha) + '\s*$'
$openclawStaged = $hermes -and ($rawAll -match $openclawLineRe)
$openclawDelivered = $false
[IO.File]::WriteAllText($state, (@{ job = "PLAN-$id"; expected_sha256 = $sha; confirmed_sha256 = $null; staged = $hermes; staged_plan = $stagedPlan; staged_bundle_sha256 = $stagedSha; staged_at = (Get-Date).ToString('s'); openclaw_staged = $openclawStaged; openclaw_delivered = $openclawDelivered; note = 'written by -Send (staging only); live delivery is verified only by -Check' } | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
if ($hermes) { "STAGED $stagedPlan $stagedSha (not live yet): activate the staged routine non-guard candidate in the follow-up step with backup, one-step undo, and SHA-256 read-back; guard/ESTOP/patient-filter changes require Josh's exact words in the originating chat. Verify with -Check."; exit 0 } else { 'cloud did NOT stage the expected fingerprint with a plan id and sha'; exit 1 }
