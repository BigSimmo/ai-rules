# Daily, read-only health check for Josh's shared AI rules. Approved by Josh 3 October 2026.
# Runs the existing checkers; never edits rules, syncs, calls a model or touches the network.
# Shows a Windows notification only when something needs attention; always appends one log line.

$ErrorActionPreference = 'Continue'
$dir = 'C:\Users\joshs\ai-rules'
$log = Join-Path $dir 'daily-rules-check.log'
$state = Join-Path $dir '.daily-check-chat-preferences.sha256'
$bash = 'C:\Program Files\Git\bin\bash.exe'
$problems = @()

# 1. Every installed copy must match the generated rules.
$sync = & $bash "$dir/sync.sh" --check 2>&1
$notSame = @($sync | Where-Object { $_ -and ($_ -notmatch '^same\s') })
if ($LASTEXITCODE -ne 0 -or $notSame.Count -gt 0) { $problems += "copies out of step: $($notSame -join '; ')" }

# 2. Recorded hashes, generated sections and managed blocks (the mirror is reported separately).
$mirrorStale = $false
try {
  $fresh = & python "$dir\check-rules-freshness.py" | ConvertFrom-Json
  $badFiles = @($fresh.files | Where-Object { $_.matches_recorded_hash -eq $false } | ForEach-Object { Split-Path $_.path -Leaf })
  $badGen = @($fresh.generation_checks | Where-Object { $_.matches_source_section -eq $false })
  $badBlocks = @($fresh.managed_blocks | Where-Object { $_.matches_managed_source -eq $false -or $_.marker_matches -eq $false })
  if ($badFiles.Count) { $problems += "changed since last recorded: $($badFiles -join ', ')" }
  if ($badGen.Count -or $badBlocks.Count) { $problems += 'generated rules or managed blocks differ from the master' }
  $mirrorStale = -not $fresh.recorded_mirror.recorded_source_hash_matches_local_master
} catch { $problems += "freshness checker could not run: $_" }

# 3. Chat-app text changed since the last run -> Josh needs to re-paste it.
$chatHash = (Get-FileHash (Join-Path $dir 'chat-preferences.md') -Algorithm SHA256).Hash
$lastChat = if (Test-Path $state) { (Get-Content $state -Raw).Trim() } else { $chatHash }
if ($chatHash -ne $lastChat) { $problems += 'chat-preferences.md changed: re-paste it into claude.ai, ChatGPT and Gemini' }
Set-Content -Path $state -Value $chatHash -NoNewline

$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
$status = if ($problems.Count) { 'ATTENTION' } else { 'ok' }
Add-Content -Path $log -Value "$stamp $status mirror_stale=$mirrorStale $($problems -join ' | ')"

if ($problems.Count) {
  Add-Type -AssemblyName System.Windows.Forms, System.Drawing
  $n = New-Object System.Windows.Forms.NotifyIcon
  $n.Icon = [System.Drawing.SystemIcons]::Warning
  $n.Visible = $true
  $text = ($problems -join "`n")
  if ($text.Length -gt 250) { $text = $text.Substring(0, 247) + '...' }
  $n.ShowBalloonTip(15000, 'AI rules need attention', $text + "`nLog: $log", 'Warning')
  Start-Sleep -Seconds 16
  $n.Dispose()
}
