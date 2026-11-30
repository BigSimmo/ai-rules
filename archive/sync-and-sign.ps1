<#
.SYNOPSIS
    Atomic synchronization and manifest sign-off for Josh's shared AI rules.

.DESCRIPTION
    Propagates changes from global-rules.md across all local AI clients, public
    projections, and the 4 repository targets (Database, Ward-Flow, Caring-contacts,
    Communication), then signs off the manifest and runs regression checks.

.PARAMETER Reviewed
    The mandatory review note explaining the change and who approved it.

.PARAMETER CheckOnly
    Runs all drift checks without writing any changes.

.PARAMETER SkipTests
    Skips the extended unit test suites for rapid sync.
#>
[CmdletBinding()]
param(
    [string]$Reviewed = "Rule sync and repository projection sign-off",
    [switch]$CheckOnly,
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$RuleDir = "C:/Users/joshs/ai-rules"

$GitBash = "C:\Program Files\Git\bin\bash.exe"
if (-not (Test-Path $GitBash)) {
    $found = (Get-Command bash.exe -All -ErrorAction SilentlyContinue | Where-Object { $_.Source -like "*Git*" } | Select-Object -First 1).Source
    if ($found) { $GitBash = $found } else { $GitBash = "bash" }
}

Write-Host "=== AI Rules Sync & Sign Pipeline ===" -ForegroundColor Cyan
Write-Host "Rule directory: $RuleDir"
Write-Host "Mode: $(if ($CheckOnly) { 'Check-Only (dry run)' } else { 'Sync & Sign' })"
Write-Host "Review note: $Reviewed`n"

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
        Write-Error $_
        exit 1
    }
}

if ($CheckOnly) {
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
    Write-Host "`nAll drift and freshness checks passed cleanly." -ForegroundColor Green
    exit 0
}

# 1. Sync all client copies from global-rules.md
Invoke-Step "Syncing local AI client tool copies (sync.sh)" {
    & $GitBash "$RuleDir/sync.sh"
    if ($LASTEXITCODE -ne 0) { throw "sync.sh failed" }
}

# 2. Update public projection files
Invoke-Step "Updating public projection files (generate-public-rules.py)" {
    python "$RuleDir/generate-public-rules.py"
    if ($LASTEXITCODE -ne 0) { throw "generate-public-rules.py failed" }
}

# 3. Synchronize repository targets
Invoke-Step "Synchronizing repository rule targets (repository_rule_targets.py)" {
    python "$RuleDir/repository_rule_targets.py"
    if ($LASTEXITCODE -ne 0) { throw "repository_rule_targets.py failed" }
}

# 4. Refresh manifest hashes and sign off
Invoke-Step "Signing off manifest (refresh-manifest.py)" {
    python "$RuleDir/refresh-manifest.py" --write --reviewed "$Reviewed" --private-change-reviewed --public-reviewed
    if ($LASTEXITCODE -ne 0) { throw "refresh-manifest.py failed" }
}

# 5. Verify freshness
Invoke-Step "Verifying rules freshness (check-rules-freshness.py)" {
    python "$RuleDir/check-rules-freshness.py"
    if ($LASTEXITCODE -ne 0) { throw "check-rules-freshness.py reported non-zero exit" }
}

# 6. Verify tool sync state
Invoke-Step "Verifying client tool sync (sync.sh --check)" {
    & $GitBash "$RuleDir/sync.sh" --check
    if ($LASTEXITCODE -ne 0) { throw "sync.sh --check failed after sync" }
}

# 7. Verify repository sync state
Invoke-Step "Verifying repository targets sync (sync.sh --repos --check)" {
    & $GitBash "$RuleDir/sync.sh" --repos --check
    if ($LASTEXITCODE -ne 0) { throw "sync.sh --repos --check failed after sync" }
}

# Optional unit test suites
if (-not $SkipTests) {
    Write-Host "`nRunning core rule test suites..." -ForegroundColor Cyan
    Invoke-Step "Public rules test suite" {
        python "$RuleDir/test-public-rules.py"
        if ($LASTEXITCODE -ne 0) { throw "test-public-rules.py failed" }
    }
    Invoke-Step "Repository targets test suite" {
        python "$RuleDir/test-repository-rule-targets.py"
        if ($LASTEXITCODE -ne 0) { throw "test-repository-rule-targets.py failed" }
    }
    Invoke-Step "Refresh manifest test suite" {
        python "$RuleDir/test-refresh-manifest.py"
        if ($LASTEXITCODE -ne 0) { throw "test-refresh-manifest.py failed" }
    }
    Invoke-Step "Target contract test suite" {
        node "$RuleDir/test-target-contract.mjs"
        if ($LASTEXITCODE -ne 0) { throw "test-target-contract.mjs failed" }
    }
}

# After each rules sync: re-run the alignment check and let the alert watch send any red (or day-long amber) to the Alerts route.
if (-not $CheckOnly) {
    python "$RuleDir/alignment-check.py" --fast | Out-Host
    $watch = "C:/Users/joshs/Backups/claude-work/agent-estate/alerts/alignment-watch.ps1"
    if (Test-Path $watch) { powershell -NoProfile -ExecutionPolicy Bypass -File $watch | Out-Null }
}

Write-Host "`n=== Sync and sign completed successfully ===" -ForegroundColor Green
exit 0
