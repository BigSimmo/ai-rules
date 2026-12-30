<#
.SYNOPSIS
Post-merge Hermes Cloud & OpenClaw Cloud rules sync wrapper for ai-rules merges to main.

.DESCRIPTION
Dry-run by default (zero Cloud mutations unless -Apply is passed).
Never calls refresh-manifest.py (human/peer freshness checks remain manual/separate).
Apply exit 5 means the child reported delivery or dispatch acceptance, but snapshot
confirmation is pending. Use the emitted recheck command with the same time cutoff;
a plain -Check is only a general health check. Do not repeat -Apply just to refresh
evidence. Further fast-child verification errors are reported separately.
A staged SOUL.md change (STAGED <plan> <sha> from sync-cloud-rules.ps1 -Send) reports
approval-pending with staged_plan and staged_sha256 and is never checked as a delivery;
routine non-guard rules/skills text needs no Josh step once backed up with one-step undo,
while guard/ESTOP/patient-filter changes require Josh's exact words in the originating chat.

  post-merge-cloud-sync.ps1                  Dry-run preview + live Cloud hash check
  post-merge-cloud-sync.ps1 -Check         Read-only Cloud sync check
  post-merge-cloud-sync.ps1 -Apply         Deliver core.md via sync-cloud-fast.ps1 -Rules -Apply -Fallback
  post-merge-cloud-sync.ps1 -Apply -UseInbox
                                           Deliver core.md directly via sync-cloud-rules.ps1 -Send
#>
[CmdletBinding(PositionalBinding = $false)]
param(
  [switch]$Apply,
  [switch]$Check,
  [switch]$UseInbox,
  [string]$RequireSnapshotAfter,
  [string]$RepoRoot = '',
  [string]$From = 'antigravity',
  [string]$Session = 'cloud-ops',
  [int]$TimeoutSec = 180,
  [switch]$Json
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($RepoRoot)) { $RepoRoot = $PSScriptRoot }
if ($Apply -and $Check) {
  [Console]::Error.WriteLine('Use -Check or -Apply, not both.')
  exit 2
}

$isCutoffCheck = $PSBoundParameters.ContainsKey('RequireSnapshotAfter')
if ($isCutoffCheck) {
  [DateTimeOffset]$parsedCutoff = [DateTimeOffset]::MinValue
  $inv = [Globalization.CultureInfo]::InvariantCulture
  $iso = '\A\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)\z'
  if (-not $Check -or $RequireSnapshotAfter -notmatch $iso -or
      -not [DateTimeOffset]::TryParse($RequireSnapshotAfter, $inv, [Globalization.DateTimeStyles]::None, [ref]$parsedCutoff)) {
    [Console]::Error.WriteLine('Use -RequireSnapshotAfter only with -Check and a valid ISO-8601 timestamp with timezone.')
    exit 2
  }
  $RequireSnapshotAfter = $parsedCutoff.ToUniversalTime().ToString('o', $inv)
}

$corePath = Join-Path $RepoRoot 'core.md'
$fastPs1 = Join-Path $RepoRoot 'sync-cloud-fast.ps1'
$rulesPs1 = Join-Path $RepoRoot 'sync-cloud-rules.ps1'
foreach ($req in @($corePath, $fastPs1, $rulesPs1)) {
  if (-not (Test-Path -LiteralPath $req -PathType Leaf)) {
    [Console]::Error.WriteLine("Required file missing: $req")
    exit 2
  }
}

$psExe = if (Test-Path -LiteralPath "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe") {
  "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
} else {
  'powershell.exe'
}

function Invoke-SyncChild([string]$Script, [string[]]$ScriptArgs) {
  $prevErr = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $out = @(& $psExe -NoProfile -ExecutionPolicy Bypass -File $Script @ScriptArgs 2>&1)
    $rc = if ($null -eq $LASTEXITCODE) { 1 } else { [int]$LASTEXITCODE }
  } finally {
    $ErrorActionPreference = $prevErr
  }
  [pscustomobject]@{
    returncode = $rc
    output = (($out | ForEach-Object { "$_" }) -join "`n").Trim()
  }
}

function Get-SnapshotRecheckCommand([string]$Cutoff) {
  $scriptArg = $PSCommandPath.Replace("'", "''")
  $rootArg = $RepoRoot.Replace("'", "''")
  return "powershell -NoProfile -File '$scriptArg' -RepoRoot '$rootArg' -Check -RequireSnapshotAfter '$Cutoff'"
}

if ($Check) {
  $fastArgs = @('-Check')
  if ($Json) { $fastArgs += '-Json' }
  $fastRes = Invoke-SyncChild $fastPs1 $fastArgs
  $snapArgs = @('-Check')
  if ($isCutoffCheck) { $snapArgs += @('-RequireSnapshotAfter', $RequireSnapshotAfter) }
  $snapRes = Invoke-SyncChild $rulesPs1 $snapArgs
  $pending = $isCutoffCheck -and $snapRes.returncode -eq 5
  $status = if ($pending) { 'pending-snapshot' } elseif ($fastRes.returncode -eq 0 -and $snapRes.returncode -eq 0) { 'verified' } else { 'verification-failed' }
  $recheckCommand = if ($pending) { Get-SnapshotRecheckCommand $RequireSnapshotAfter } else { $null }
  if ($Json) {
    $fastObj = try { $fastRes.output | ConvertFrom-Json -ErrorAction Stop } catch { $null }
    [pscustomobject]@{
      ok = ($fastRes.returncode -eq 0 -and $snapRes.returncode -eq 0)
      mode = if ($isCutoffCheck) { 'check-post-delivery' } else { 'check' }
      status = $status
      required_snapshot_after = if ($isCutoffCheck) { $RequireSnapshotAfter } else { $null }
      recheck_command = $recheckCommand
      refresh_manifest_called = $false
      fast_check_rc = $fastRes.returncode
      fast_check = if ($fastObj) { $fastObj } else { $fastRes.output }
      rules_check_rc = $snapRes.returncode
      rules_check_output = $snapRes.output
    } | ConvertTo-Json -Depth 8
  } else {
    if ($fastRes.output) { Write-Output $fastRes.output }
    if ($snapRes.output) { Write-Output $snapRes.output }
    if ($recheckCommand) { Write-Output $recheckCommand }
  }
  if ($pending) { exit 5 }
  if ($fastRes.returncode -ne 0 -or $snapRes.returncode -ne 0) { exit 1 }
  exit 0
}

if (-not $Apply) {
  $fastArgs = @('-Rules')
  if ($Json) { $fastArgs += '-Json' }
  $dryRes = Invoke-SyncChild $fastPs1 $fastArgs
  if ($Json) {
    $dryObj = try { $dryRes.output | ConvertFrom-Json -ErrorAction Stop } catch { $null }
    [pscustomobject]@{
      ok = ($dryRes.returncode -eq 0)
      mode = 'dry-run'
      mutated = $false
      refresh_manifest_called = $false
      apply_command = "powershell -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Apply"
      fast_dry_run_rc = $dryRes.returncode
      fast_dry_run = if ($dryObj) { $dryObj } else { $dryRes.output }
    } | ConvertTo-Json -Depth 8
  } else {
    if ($dryRes.output) { Write-Output $dryRes.output }
    Write-Output "Dry-run only (zero Cloud mutations). Run with -Apply for routine non-guard rules text (with backup, one-step undo, and read-back); guard/ESTOP/patient-filter changes require Josh's exact words."
  }
  exit $dryRes.returncode
}

$applyRes = if ($UseInbox) {
  Invoke-SyncChild $rulesPs1 @('-Send')
} else {
  # Fast child exit also includes broad read-only verification (skills and approvals).
  Invoke-SyncChild $fastPs1 @('-Rules', '-Apply', '-Fallback', '-From', $From, '-Session', $Session, '-TimeoutSec', [string]$TimeoutSec, '-Json')
}

$deliveryStatus = 'unverified'
$approvalStatus = $null
$applyOutput = $applyRes.output
# sync-cloud-rules.ps1 -Send stages SOUL.md on Hermes Cloud (PR 458): report staged results as
# approval-pending with plan id and SHA; routine non-guard text needs no Josh tap once backed up with undo,
# while guard/ESTOP/patient-filter activations require Josh's exact words in the originating chat.
$stagedPattern = '\A(PLAN-[A-Za-z0-9._-]+)\z'
$stagedPlan = $null
$stagedSha = $null
if ($UseInbox) {
  if ($applyRes.returncode -eq 0 -and $applyRes.output -cmatch '(?m)^STAGED (PLAN-[A-Za-z0-9._-]+) ([0-9a-f]{64})\b') {
    $stagedPlan = $Matches[1]
    $stagedSha = $Matches[2]
    $deliveryStatus = 'staged'
    $approvalStatus = 'approval-pending'
  } else {
    $deliveryStatus = if ($applyRes.returncode -eq 0) { 'reported' } else { 'failed' }
  }
} else {
  $fastApply = try { $applyRes.output | ConvertFrom-Json -ErrorAction Stop } catch { $null }
  if ($fastApply -is [pscustomobject]) {
    if ($fastApply.blocked -eq $true) {
      $approvalStatus = 'approval-blocked'
    } elseif ($fastApply.pending_actions) {
      $approvalStatus = 'approval-pending'
    } elseif ($fastApply.mode -ceq 'rules-apply-fallback' -and
              ($fastApply.fallback_rc -is [int] -or $fastApply.fallback_rc -is [long]) -and $fastApply.fallback_rc -eq 0 -and
              $fastApply.staged_apply.plan -is [string] -and $fastApply.staged_apply.plan -cmatch $stagedPattern -and
              $fastApply.staged_apply.sha256 -is [string] -and $fastApply.staged_apply.sha256 -cmatch '\A[0-9a-f]{64}\z') {
      $stagedPlan = $fastApply.staged_apply.plan
      $stagedSha = $fastApply.staged_apply.sha256
      $deliveryStatus = 'staged'
      $approvalStatus = 'approval-pending'
    } elseif ($fastApply.mode -ceq 'rules-apply-fallback' -and
              ($fastApply.fallback_rc -is [int] -or $fastApply.fallback_rc -is [long])) {
      $deliveryStatus = if ($fastApply.fallback_rc -eq 0) { 'reported' } else { 'failed' }
    } elseif ($fastApply.mode -ceq 'rules-apply' -and $fastApply.dispatch.ok -is [bool] -and $fastApply.dispatch.ok) {
      $deliveryStatus = 'dispatch-accepted'
    }
  }
  # Keep raw dispatch payloads out of the wrapper report; this is evidence, not an approval relay.
  $applyOutput = "Fast child exit $($applyRes.returncode); delivery evidence: $deliveryStatus."
  if ($stagedPlan) { $applyOutput += " STAGED $stagedPlan $stagedSha (not live yet): routine non-guard rules apply with backup, one-step undo, and read-back; guard/ESTOP/patient-filter changes require Josh's exact words in the originating chat. Verify with -Check." }
}
$fastCheckFailed = (-not $UseInbox -and $applyRes.returncode -ne 0 -and $deliveryStatus -in @('reported', 'dispatch-accepted'))

# Both delivery routes can finish before the next periodic snapshot. Require
# evidence measured after the child returned, not merely a recently cached file.
$deliveryCompletedAt = [DateTimeOffset]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
$snapCheck = if ($deliveryStatus -in @('reported', 'dispatch-accepted')) {
  Invoke-SyncChild $rulesPs1 @('-Check', '-RequireSnapshotAfter', $deliveryCompletedAt)
} else { $null }
$applyStatus = if ($approvalStatus) {
  $approvalStatus
} elseif ($deliveryStatus -eq 'failed') {
  'delivery-failed'
} elseif (-not $snapCheck) {
  'delivery-unverified'
} elseif ($snapCheck.returncode -eq 5) {
  'pending-snapshot'
} elseif ($fastCheckFailed -or $snapCheck.returncode -ne 0) {
  'verification-failed'
} else {
  'verified'
}

if ($Json) {
  [pscustomobject]@{
    ok = ($applyStatus -eq 'verified')
    status = $applyStatus
    mode = if ($UseInbox) { 'apply-inbox' } else { 'apply-fast' }
    refresh_manifest_called = $false
    delivery_status = $deliveryStatus
    staged_plan = $stagedPlan
    staged_sha256 = $stagedSha
    fast_child_verification_failed = $fastCheckFailed
    required_snapshot_after = if ($snapCheck) { $deliveryCompletedAt } else { $null }
    recheck_command = if ($applyStatus -eq 'pending-snapshot') { Get-SnapshotRecheckCommand $deliveryCompletedAt } else { $null }
    apply_rc = $applyRes.returncode
    apply_output = $applyOutput
    rules_check_rc = $snapCheck.returncode
    rules_check_output = $snapCheck.output
  } | ConvertTo-Json -Depth 6
} else {
  if ($applyOutput) { Write-Output $applyOutput }
  if ($snapCheck -and $snapCheck.output) { Write-Output $snapCheck.output }
  if ($applyStatus -eq 'pending-snapshot') { Write-Output (Get-SnapshotRecheckCommand $deliveryCompletedAt) }
  if ($fastCheckFailed) { Write-Output 'The fast child subsequently failed verification; review that evidence without resending.' }
  if ($approvalStatus -or $applyStatus -eq 'delivery-unverified') { Write-Output "Status: $applyStatus. Check the existing operation; do not resend." }
}

if ($applyStatus -eq 'verified') { exit 0 }
if ($applyStatus -eq 'pending-snapshot') { exit 5 }
# Exit 5 belongs only to post-delivery snapshot pending, never to a delivery child.
if ($applyRes.returncode -eq 5) { exit 1 }
if ($applyRes.returncode -ne 0) { exit $applyRes.returncode }
if ($snapCheck -and $snapCheck.returncode -ne 0) { exit $snapCheck.returncode }
exit 1
