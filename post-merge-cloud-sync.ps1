<#
.SYNOPSIS
Post-merge Hermes Cloud & OpenClaw Cloud rules sync wrapper for ai-rules merges to main.

.DESCRIPTION
Dry-run by default (zero Cloud mutations unless -Apply is passed).
Never calls refresh-manifest.py (human/peer freshness checks remain manual/separate).
Apply exit 5 means delivery returned success but post-delivery snapshot confirmation
is pending. Run -Check later; do not repeat -Apply just to refresh evidence.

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

if ($Check) {
  $fastArgs = @('-Check')
  if ($Json) { $fastArgs += '-Json' }
  $fastRes = Invoke-SyncChild $fastPs1 $fastArgs
  $snapRes = Invoke-SyncChild $rulesPs1 @('-Check')
  if ($Json) {
    $fastObj = try { $fastRes.output | ConvertFrom-Json -ErrorAction Stop } catch { $null }
    [pscustomobject]@{
      ok = ($fastRes.returncode -eq 0 -and $snapRes.returncode -eq 0)
      mode = 'check'
      refresh_manifest_called = $false
      fast_check_rc = $fastRes.returncode
      fast_check = if ($fastObj) { $fastObj } else { $fastRes.output }
      rules_check_rc = $snapRes.returncode
      rules_check_output = $snapRes.output
    } | ConvertTo-Json -Depth 8
  } else {
    if ($fastRes.output) { Write-Output $fastRes.output }
    if ($snapRes.output) { Write-Output $snapRes.output }
  }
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
    Write-Output "Dry-run only (zero Cloud mutations). Run with -Apply after merging to main."
  }
  exit $dryRes.returncode
}

$applyRes = if ($UseInbox) {
  Invoke-SyncChild $rulesPs1 @('-Send')
} else {
  Invoke-SyncChild $fastPs1 @('-Rules', '-Apply', '-Fallback', '-From', $From, '-Session', $Session, '-TimeoutSec', [string]$TimeoutSec)
}
# Both delivery routes can finish before the next periodic snapshot. Require
# evidence measured after the child returned, not merely a recently cached file.
$deliveryCompletedAt = [DateTimeOffset]::UtcNow.ToString('o', [Globalization.CultureInfo]::InvariantCulture)
$snapCheck = if ($applyRes.returncode -eq 0) {
  Invoke-SyncChild $rulesPs1 @('-Check', '-RequireSnapshotAfter', $deliveryCompletedAt)
} else { $null }
$applyStatus = if ($applyRes.returncode -ne 0) {
  'delivery-failed'
} elseif ($snapCheck.returncode -eq 0) {
  'verified'
} elseif ($snapCheck.returncode -eq 5) {
  'pending-snapshot'
} else {
  'verification-failed'
}

if ($Json) {
  [pscustomobject]@{
    ok = ($applyStatus -eq 'verified')
    status = $applyStatus
    mode = if ($UseInbox) { 'apply-inbox' } else { 'apply-fast' }
    refresh_manifest_called = $false
    apply_rc = $applyRes.returncode
    apply_output = $applyRes.output
    rules_check_rc = $snapCheck.returncode
    rules_check_output = $snapCheck.output
  } | ConvertTo-Json -Depth 6
} else {
  if ($applyRes.output) { Write-Output $applyRes.output }
  if ($snapCheck -and $snapCheck.output) { Write-Output $snapCheck.output }
}

if ($applyRes.returncode -ne 0) { exit $applyRes.returncode }
exit $snapCheck.returncode
