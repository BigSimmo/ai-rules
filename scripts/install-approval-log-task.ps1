# Installer for the scheduled private PC approval decision log writer (Item 25).
# Defaults to dry-run; pass -Apply to register or -Remove to back up and unregister.
[CmdletBinding()]
param(
    [string]$TaskName = 'ApprovalDecisionLogSync',
    [string]$Repo = 'BigSimmo/ai-rules',
    [string]$RepoRoot = '',
    [string]$LogPath = '',
    [ValidateRange(1, 365)][int]$SinceDays = 14,
    [ValidateRange(5, 1440)][int]$IntervalMinutes = 60,
    [string]$PythonExe = 'python',
    [string]$BackupDir = '',
    [switch]$Apply,
    [switch]$Remove,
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

if ($Apply -and $Remove) {
    throw 'Pass either -Apply or -Remove, not both.'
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
if ([string]::IsNullOrWhiteSpace($BackupDir)) {
    if (-not [string]::IsNullOrWhiteSpace($env:LOCALAPPDATA)) {
        $BackupDir = Join-Path $env:LOCALAPPDATA 'ai-rules\task-backups'
    } else {
        $BackupDir = Join-Path (Split-Path -Parent $LogPath) 'task-backups'
    }
}

if (-not [System.IO.Path]::IsPathRooted($LogPath)) {
    throw "Refusing relative -LogPath: $LogPath"
}
$resolvedRepoRoot = Resolve-NormalizedPath -PathValue $RepoRoot
$resolvedLogPath = Resolve-NormalizedPath -PathValue $LogPath
$resolvedBackupDir = Resolve-NormalizedPath -PathValue $BackupDir

if (Test-PathInsideRoot -Candidate $resolvedLogPath -Root $resolvedRepoRoot) {
    throw 'Refusing decision-log-inside-repo: private decision log must stay outside the repository checkout.'
}

$runnerPath = Join-Path $resolvedRepoRoot 'scripts\run-approval-log-sync.ps1'
if (-not (Test-Path -LiteralPath $runnerPath -PathType Leaf)) {
    throw "Missing runner script: $runnerPath"
}

$effectiveDryRun = $DryRun -or (-not $Apply -and -not $Remove)
$actionArgs = "-NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runnerPath`" -Repo `"$Repo`" -RepoRoot `"$resolvedRepoRoot`" -LogPath `"$resolvedLogPath`" -SinceDays $SinceDays -PythonExe `"$PythonExe`""

if ($effectiveDryRun) {
    $mode = if ($Remove) { 'dry-run-remove' } else { 'dry-run-install' }
    [pscustomobject]@{
        mode = $mode
        task_name = $TaskName
        repo = $Repo
        repo_root = $resolvedRepoRoot
        runner_path = $runnerPath
        log_path = $resolvedLogPath
        backup_dir = $resolvedBackupDir
        since_days = $SinceDays
        interval_minutes = $IntervalMinutes
        action_executable = 'powershell.exe'
        action_arguments = $actionArgs
        undo_command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -TaskName `"$TaskName`" -Remove"
        check_command = "Get-ScheduledTask -TaskName `"$TaskName`""
    } | ConvertTo-Json -Compress
    exit 0
}

function Backup-ExistingTaskXml {
    param([string]$Name, [string]$DestDir)
    $existing = Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue
    if (-not $existing) {
        return $null
    }
    if (-not (Test-Path -LiteralPath $DestDir)) {
        New-Item -ItemType Directory -Path $DestDir -Force | Out-Null
    }
    $stamp = (Get-Date).ToUniversalTime().ToString('yyyyMMddTHHmmssZ')
    $backupPath = Join-Path $DestDir "$Name-$stamp.xml"
    Export-ScheduledTask -TaskName $Name | Set-Content -LiteralPath $backupPath -Encoding UTF8
    return $backupPath
}

if ($Remove) {
    $backupPath = Backup-ExistingTaskXml -Name $TaskName -DestDir $resolvedBackupDir
    $existing = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }
    $remaining = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($remaining) {
        throw "Task $TaskName still exists after removal."
    }
    [pscustomobject]@{
        mode = 'removed'
        task_name = $TaskName
        backup_path = $backupPath
        log_retained = $resolvedLogPath
    } | ConvertTo-Json -Compress
    exit 0
}

# -Apply: back up any existing task definition before replacing it.
$backupPath = Backup-ExistingTaskXml -Name $TaskName -DestDir $resolvedBackupDir
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $actionArgs -WorkingDirectory $resolvedRepoRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes)
$userId = if ($env:USERDOMAIN) { "$env:USERDOMAIN\$env:USERNAME" } else { $env:USERNAME }
$principal = New-ScheduledTaskPrincipal -UserId $userId -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -DontStopOnIdleEnd -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
$registered = Get-ScheduledTask -TaskName $TaskName -ErrorAction Stop

[pscustomobject]@{
    mode = 'applied'
    task_name = $registered.TaskName
    state = [string]$registered.State
    log_path = $resolvedLogPath
    backup_path = $backupPath
    interval_minutes = $IntervalMinutes
    undo_command = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -TaskName `"$TaskName`" -Remove"
} | ConvertTo-Json -Compress
exit 0
