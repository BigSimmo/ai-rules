<#
.SYNOPSIS
    Archived compatibility wrapper for checking shared AI rules.

.DESCRIPTION
    This entry point no longer writes files or signs off manifest changes. Use
    release-rules.ps1 and the README exact-path review process for active work.

.PARAMETER CheckOnly
    Required. Runs drift and freshness checks without writing rule changes.

.PARAMETER Reviewed
    Retained only for compatibility with prior invocations. Does not grant approval.

.PARAMETER SkipTests
    Retained only for compatibility. The archived wrapper never runs release tests.
#>
[CmdletBinding()]
param(
    [string]$Reviewed,
    [switch]$CheckOnly,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
if (-not $CheckOnly) {
    Write-Error -ErrorAction Continue "This script is archived and cannot sync or sign off. Use release-rules.ps1 and the README exact-path review process."
    exit 2
}

$RuleDir = Split-Path -Parent $PSScriptRoot
$GitBash = "C:\Program Files\Git\bin\bash.exe"
if (-not (Test-Path -LiteralPath $GitBash -PathType Leaf)) {
    $GitBash = (Get-Command bash.exe -CommandType Application -All -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -match '[\\/]Git[\\/](?:bin|usr[\\/]bin)[\\/]bash\.exe$' } |
        Select-Object -First 1).Source
}
if (-not $GitBash) {
    Write-Error -ErrorAction Continue "Git for Windows Bash is required. WSL and bare bash are not supported by this wrapper."
    exit 2
}

Write-Host "=== Archived AI Rules Check-Only Pipeline ===" -ForegroundColor Cyan
Write-Host "Rule directory: $RuleDir"

function Invoke-Step {
    param(
        [string]$Description,
        [scriptblock]$Action
    )
    Write-Host "--> $Description..." -NoNewline
    try {
        & $Action
        Write-Host " [OK]" -ForegroundColor Green
    } catch {
        Write-Host " [FAILED]" -ForegroundColor Red
        Write-Error -ErrorAction Continue $_
        exit 1
    }
}

Invoke-Step "Checking client tool copies (sync.sh --check)" {
    & $GitBash "$RuleDir/sync.sh" --check
    if ($LASTEXITCODE -ne 0) { throw "sync.sh --check reported differences" }
}
Invoke-Step "Checking public projections (generate-public-rules.py --check)" {
    python "$RuleDir/generate-public-rules.py" --check
    if ($LASTEXITCODE -ne 0) { throw "generate-public-rules.py --check failed" }
}
Invoke-Step "Checking repository rule targets (repository_rule_targets.py --check)" {
    python "$RuleDir/repository_rule_targets.py" --check
    if ($LASTEXITCODE -ne 0) { throw "repository_rule_targets.py --check failed" }
}
Invoke-Step "Checking rules freshness (check-rules-freshness.py)" {
    python "$RuleDir/check-rules-freshness.py"
    if ($LASTEXITCODE -ne 0) { throw "check-rules-freshness.py reported non-zero exit" }
}
Write-Host "`nDrift and freshness checks passed. Release, alignment and alerts were not run." -ForegroundColor Green
exit 0
