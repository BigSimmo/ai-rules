<#
.SYNOPSIS
Fast, guarded PC -> Hermes Cloud rules & skills sync over Tailscale (:8642 + SSH).

.DESCRIPTION
Dry-run by default (zero Cloud mutations unless -Apply is passed).
  sync-cloud-fast.ps1 -Check [-Json]
  sync-cloud-fast.ps1 [-Rules | -Skill <name> | -AllSkills] [-Json]
  sync-cloud-fast.ps1 -Rules -Apply [-Instruction "..."] [-Fallback] [-Json]
  sync-cloud-fast.ps1 -Skill <name> -Apply [-Instruction "..."] [-ApproveWords "..."] [-Json]
#>
[CmdletBinding(PositionalBinding = $false)]
param(
  [switch]$Check,
  [switch]$Rules,
  [string]$Skill = "",
  [switch]$AllSkills,
  [switch]$Apply,
  [string]$Instruction = "",
  [switch]$Fallback,
  [string]$ApproveWords = "",
  [string]$From = "antigravity",
  [string]$Session = "cloud-ops",
  [int]$TimeoutSec = 180,
  [switch]$Json
)

$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$py312 = 'C:\Users\joshs\AppData\Local\Programs\Python\Python312\python.exe'
$pythonExe = if (Test-Path -LiteralPath $py312) { $py312 } else { 'python' }
$scriptPy = Join-Path $here 'sync_cloud_fast.py'

$cliArgs = @('-B', $scriptPy)
if ($Check) { $cliArgs += '--check' }
if ($Rules) { $cliArgs += '--rules' }
if ($Skill) { $cliArgs += @('--skill', $Skill) }
if ($AllSkills) { $cliArgs += '--all-skills' }
if ($Apply) { $cliArgs += '--apply' }
if ($Instruction) { $cliArgs += @('--instruction', $Instruction) }
if ($Fallback) { $cliArgs += '--fallback' }
if ($ApproveWords) { $cliArgs += @('--approve-words', $ApproveWords) }
if ($From) { $cliArgs += @('--from', $From) }
if ($Session) { $cliArgs += @('--session', $Session) }
if ($TimeoutSec -gt 0) { $cliArgs += @('--timeout-sec', [string]$TimeoutSec) }
if ($Json) { $cliArgs += '--json' }

$prevErrPref = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
& $pythonExe @cliArgs
$rc = $LASTEXITCODE
$ErrorActionPreference = $prevErrPref
exit $rc
