<#
.SYNOPSIS
Cross-agent & CLI approval tool for Hermes Cloud tasks (runs, skills/memory writes, and preflight guards).

.EXAMPLE
  approve-cloud.ps1 -List -Json
  approve-cloud.ps1 -RunId run_123 -Choice once -Wait -Json
  approve-cloud.ps1 -Clarify run_123 -Answer "Yes, proceed" -Wait -Json
  approve-cloud.ps1 -Skills f4f72eb0 -Json
  approve-cloud.ps1 -ConfirmTask PLAN-XYZ -From codex -Words "Confirm PLAN-XYZ" -Json
  approve-cloud.ps1 -ApplyGuard PLAN-XYZ -BundleSha <sha> -From antigravity -Words "Apply guard ..." -TokenOnly -Json
  approve-cloud.ps1 -ApproveChange PLAN-XYZ -RunId run_123 -RequestId req_1 -Generation 4 -Intent intent.json `
      -Words "<Josh's exact words>" -SaidIn "Claude app" -SaidAt 2026-12-12T10:03:57+08:00 -SourceMessage cmsg_123 -From claude-code -Json
  approve-cloud.ps1 -ConfirmChange PLAN-XYZ -TransactionId txn_1 -AppliedSha <64 hex> -Challenge <from cloud> `
      -Words "<Josh's exact words>" -SaidIn "Claude app" -SaidAt 2026-12-12T10:20:00+08:00 -SourceMessage cmsg_124 -From claude-code -Json
#>
param(
  [switch]$List,
  [string]$RunId = "",
  [ValidateSet("", "once", "session", "always", "deny")]
  [string]$Choice = "",
  [string]$Clarify = "",
  [string]$Answer = "",
  [string]$RequestId = "",
  [int]$Generation = -1,
  [switch]$Wait,
  [int]$TimeoutSec = 180,

  [string]$Skills = "",
  [string]$Memory = "",
  [switch]$Reject,
  [switch]$Diff,

  [string]$DeployTask = "",
  [switch]$Rule,
  [string]$ConfirmDeploy = "",
  [string]$Candidate = "",
  [string]$CandidateSha = "",
  [string]$Challenge = "",
  [string]$ConfirmTask = "",
  [string]$ApplyGuard = "",
  [string]$BundleSha = "",
  [string]$ResolveTask = "",
  [string]$LiveSha = "",
  [string]$ResolveScoped = "",
  [string]$ReviewSha = "",
  [string]$ApplyBundle = "",
  [string]$Manifest = "",
  [string]$ExpectSha = "",

  [string]$ApproveChange = "",
  [string]$ConfirmChange = "",
  [string]$Intent = "",
  [string]$TransactionId = "",
  [string]$AppliedSha = "",
  [string]$SaidIn = "",
  [string]$SaidAt = "",
  [string]$SourceMessage = "",
  [string]$Audience = "hermes-cloud:/opt/data",
  [int]$TtlMin = 120,

  [string]$From = "",
  [string]$Words = "",
  [switch]$TokenOnly,
  [switch]$SelfTest,
  [switch]$Json
)

$ErrorActionPreference = 'Stop'
$sw = [Diagnostics.Stopwatch]::StartNew()
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py312 = 'C:\Users\joshs\AppData\Local\Programs\Python\Python312\python.exe'
$pythonExe = if (Test-Path -LiteralPath $py312) { $py312 } else { 'python' }
$helperPy = Join-Path $here '_approve-cloud.py'

$cliArgs = @('-B', $helperPy)
if ($Rule -and -not ($DeployTask -or $ConfirmDeploy)) {
  Write-Output '{"ok":false,"error":"-Rule requires -DeployTask or -ConfirmDeploy"}'
  exit 2
}

if ($SelfTest) {
  $cliArgs += '--self-test'
} elseif ($List) {
  $cliArgs += '--list'
} elseif ($RunId -and -not $ApproveChange -and -not $ConfirmChange) {
  if (-not $Choice) {
    Write-Output '{"ok":false,"error":"-Choice (once|session|always|deny) is required with -RunId"}'
    exit 2
  }
  $cliArgs += @('--approve-run', $RunId, '--choice', $Choice, '--timeout', [string]$TimeoutSec)
  if ($RequestId) { $cliArgs += @('--request-id', $RequestId) }
  if ($Generation -ge 0) { $cliArgs += @('--generation', [string]$Generation) }
  if ($Wait) { $cliArgs += '--wait' }
} elseif ($Clarify) {
  if ([string]::IsNullOrWhiteSpace($Answer)) {
    Write-Output '{"ok":false,"error":"-Answer is required with -Clarify"}'
    exit 2
  }
  $cliArgs += @('--clarify-run', $Clarify, '--answer', $Answer, '--timeout', [string]$TimeoutSec)
  if ($RequestId) { $cliArgs += @('--request-id', $RequestId) }
  if ($Generation -ge 0) { $cliArgs += @('--generation', [string]$Generation) }
  if ($Wait) { $cliArgs += '--wait' }
} elseif ($Skills) {
  $act = if ($Diff) { 'diff' } elseif ($Reject) { 'reject' } elseif ($Skills -eq 'list') { 'list' } else { 'approve' }
  $cliArgs += @('--skills', $Skills, '--action', $act)
} elseif ($Memory) {
  $act = if ($Reject) { 'reject' } elseif ($Memory -eq 'list') { 'list' } else { 'approve' }
  $cliArgs += @('--memory', $Memory, '--action', $act)
} elseif ($DeployTask -or $ConfirmDeploy) {
  if ($Rule) { $cliArgs += '--rule' }
  if ($DeployTask) { $cliArgs += @('--deploy-task', $DeployTask) }
  if ($ConfirmDeploy) { $cliArgs += @('--confirm-deploy', $ConfirmDeploy) }
  if ($Candidate) { $cliArgs += @('--candidate', $Candidate) }
  if ($CandidateSha) { $cliArgs += @('--candidate-sha', $CandidateSha) }
  if ($Challenge) { $cliArgs += @('--challenge', $Challenge) }
  if ($Manifest) { $cliArgs += @('--manifest', $Manifest) }
  if ($ExpectSha) { $cliArgs += @('--expect-sha', $ExpectSha) }
} elseif ($ConfirmTask) {
  $cliArgs += @('--confirm-task', $ConfirmTask)
} elseif ($ApplyGuard) {
  $cliArgs += @('--apply-guard', $ApplyGuard)
  if ($BundleSha) { $cliArgs += @('--bundle-sha', $BundleSha) }
} elseif ($ResolveTask) {
  $cliArgs += @('--resolve-task', $ResolveTask)
  if ($LiveSha) { $cliArgs += @('--live-sha', $LiveSha) }
} elseif ($ResolveScoped) {
  $cliArgs += @('--resolve-scoped', $ResolveScoped)
  if ($ReviewSha) { $cliArgs += @('--review-sha', $ReviewSha) }
} elseif ($ApproveChange -or $ConfirmChange) {
  # --name=value keeps empty values (PowerShell 5.1 drops empty native arguments), so Python reports which field is missing.
  $cliArgs += @("--said-in=$SaidIn", "--said-at=$SaidAt", "--source-message=$SourceMessage", "--audience=$Audience", "--ttl-min=$TtlMin")
  if ($ApproveChange) {
    $cliArgs += @("--approve-change=$ApproveChange", "--run-id=$RunId", "--request-id=$RequestId", "--intent=$Intent")
    if ($Generation -ge 0) { $cliArgs += @('--generation', [string]$Generation) }
  }
  if ($ConfirmChange) { $cliArgs += @("--confirm-change=$ConfirmChange", "--transaction-id=$TransactionId", "--applied-sha=$AppliedSha", "--challenge=$Challenge") }
} elseif ($ApplyBundle) {
  $cliArgs += @('--apply-bundle', $ApplyBundle)
  if ($Manifest) { $cliArgs += @('--manifest', $Manifest) }
  if ($ExpectSha) { $cliArgs += @('--expect-sha', $ExpectSha) }
} else {
  $cliArgs += '--list'
}

if ($From) { $cliArgs += @('--from', $From) }
if ($Words) { $cliArgs += @('--words', $Words) }
if ($TokenOnly) { $cliArgs += '--token-only' }

$prevErrPref = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
$rawOut = & $pythonExe @cliArgs 2>&1
$rc = $LASTEXITCODE
$ErrorActionPreference = $prevErrPref

$line = ($rawOut | ForEach-Object { "$_" } | Where-Object { $_.Trim() -match '^\{.*\}$' } | Select-Object -Last 1)
if (-not $line) {
  $errTxt = ($rawOut | Out-String).Trim()
  $obj = @{ ok = $false; ms = [int]$sw.ElapsedMilliseconds; error = $errTxt }
  if ($Json) { $obj | ConvertTo-Json -Compress -Depth 6 } else { $obj.GetEnumerator() | ForEach-Object { '{0,-14} {1}' -f $_.Key, $_.Value } }
  exit $(if ($rc -ne 0) { $rc } else { 1 })
}

$parsed = $line | ConvertFrom-Json
$out = [ordered]@{}
foreach ($prop in $parsed.PSObject.Properties) {
  $out[$prop.Name] = $prop.Value
}
if (-not $out.Contains('ms')) { $out['ms'] = [int]$sw.ElapsedMilliseconds }

if ($Json) {
  $out | ConvertTo-Json -Compress -Depth 8
} else {
  $out.GetEnumerator() | ForEach-Object {
    $v = if ($_.Value -is [System.Collections.IEnumerable] -and -not ($_.Value -is [string])) { $_.Value | ConvertTo-Json -Compress -Depth 6 } else { $_.Value }
    '{0,-16} {1}' -f $_.Key, $v
  }
}
exit $rc
