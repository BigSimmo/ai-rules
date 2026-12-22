# Private PC runner for copying GitHub PR approval/refusal decisions into the local private decision log (Item 25).
# Never writes inside the repository and never prints tokens.
[CmdletBinding()]
param(
    [string]$Repo = 'BigSimmo/ai-rules',
    [string]$RepoRoot = '',
    [string]$LogPath = '',
    [ValidateRange(1, 365)][int]$SinceDays = 14,
    [string]$PythonExe = 'python',
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'

function Resolve-NormalizedPath {
    param([string]$PathValue)
    return [System.IO.Path]::GetFullPath($PathValue).TrimEnd('\', '/')
}

function Test-PathInsideRoot {
    param([string]$Candidate, [string]$Root)
    $normCandidate = Resolve-NormalizedPath -PathValue $Candidate
    $normRoot = Resolve-NormalizedPath -PathValue $Root
    if ($normCandidate.Equals($normRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $true
    }
    $prefix = $normRoot + [System.IO.Path]::DirectorySeparatorChar
    return $normCandidate.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)
}

if ([string]::IsNullOrWhiteSpace($RepoRoot)) {
    $RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}
if ([string]::IsNullOrWhiteSpace($LogPath)) {
    if (-not [string]::IsNullOrWhiteSpace($env:APPROVAL_DECISION_LOG_PATH)) {
        $LogPath = $env:APPROVAL_DECISION_LOG_PATH
    } elseif (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $LogPath = Join-Path $env:LOCALAPPDATA 'ai-rules\approval-decisions.jsonl'
    } else {
        throw 'LOCALAPPDATA is unset; pass -LogPath explicitly.'
    }
}

if (-not [System.IO.Path]::IsPathRooted($LogPath)) {
    throw "Refusing relative -LogPath: $LogPath"
}
$resolvedRepoRoot = Resolve-NormalizedPath -PathValue $RepoRoot
$resolvedLogPath = Resolve-NormalizedPath -PathValue $LogPath
if (Test-PathInsideRoot -Candidate $resolvedLogPath -Root $resolvedRepoRoot) {
    throw 'Refusing decision-log-inside-repo: private decision log must stay outside the repository checkout.'
}

$scriptPath = Join-Path $resolvedRepoRoot 'scripts\agent_approved_merge.py'
if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
    throw "Missing recorder script: $scriptPath"
}

if ($DryRun) {
    [pscustomobject]@{
        mode = 'dry-run'
        repo = $Repo
        repo_root = $resolvedRepoRoot
        log_path = $resolvedLogPath
        since_days = $SinceDays
        python = $PythonExe
        command = "$PythonExe -B scripts/agent_approved_merge.py --record-decisions --since-days $SinceDays"
    } | ConvertTo-Json -Compress
    exit 0
}

$logDir = Split-Path -Parent $resolvedLogPath
if (-not (Test-Path -LiteralPath $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}

$token = $env:GITHUB_TOKEN
if ([string]::IsNullOrWhiteSpace($token)) {
    $ghCmd = Get-Command gh -ErrorAction SilentlyContinue
    if (-not $ghCmd) {
        throw 'GITHUB_TOKEN is unset and gh CLI is not available on PATH.'
    }
    $token = (& $ghCmd.Source auth token 2>$null)
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($token)) {
        throw 'Unable to read GitHub auth token via gh auth token.'
    }
    $token = $token.Trim()
}

$prevToken = $env:GITHUB_TOKEN
$prevRepo = $env:GITHUB_REPOSITORY
$prevLog = $env:APPROVAL_DECISION_LOG_PATH
$exitCode = 1
Push-Location -LiteralPath $resolvedRepoRoot
try {
    $env:GITHUB_TOKEN = $token
    $env:GITHUB_REPOSITORY = $Repo
    $env:APPROVAL_DECISION_LOG_PATH = $resolvedLogPath
    & $PythonExe -B $scriptPath --record-decisions --since-days $SinceDays
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
    if ($null -eq $prevToken) { Remove-Item Env:GITHUB_TOKEN -ErrorAction SilentlyContinue } else { $env:GITHUB_TOKEN = $prevToken }
    if ($null -eq $prevRepo) { Remove-Item Env:GITHUB_REPOSITORY -ErrorAction SilentlyContinue } else { $env:GITHUB_REPOSITORY = $prevRepo }
    if ($null -eq $prevLog) { Remove-Item Env:APPROVAL_DECISION_LOG_PATH -ErrorAction SilentlyContinue } else { $env:APPROVAL_DECISION_LOG_PATH = $prevLog }
}
exit $exitCode
