# Phase A1 ESTOP Gate Drill (non-destructive end-to-end verification script).
# Produces a timestamped Markdown + JSON receipt in an approved non-Backups output path (default D:\Temp).
[CmdletBinding()]
param(
  [switch]$LocalOnly,
  [string]$OutDir = 'D:\Temp',
  [string]$RepoRoot = (Split-Path -Parent $PSScriptRoot),
  [string]$EdgeBaseUrl = 'https://edge.joshsimpson.me'
)
$ErrorActionPreference = 'Stop'
$ts = Get-Date -Format 'yyyyMMdd-HHmmss'
if (-not (Test-Path -LiteralPath $OutDir)) { New-Item -ItemType Directory -Force $OutDir | Out-Null }
$jsonOut = Join-Path $OutDir "a1-estop-gate-$ts.json"
$mdOut = Join-Path $OutDir "a1-estop-gate-$ts.md"

$results = [ordered]@{
  timestamp = (Get-Date -Format 'yyyy-MM-ddTHH:mm:sszzz')
  mode = if ($LocalOnly) { 'local-only' } else { 'full' }
  repo_head = (& git -C $RepoRoot rev-parse --short HEAD 2>$null)
  probes = @()
  agent_release_denials = @()
  unit_suites = @()
  overall = 'PENDING'
}

function Invoke-HookProbe([string]$Runner, [string]$Script, [string[]]$ArgsList, [string]$JsonPayload, [hashtable]$EnvOverrides = @{}) {
  $psi = New-Object System.Diagnostics.ProcessStartInfo
  $psi.FileName = 'node'
  $psi.Arguments = ((@($Script) + $ArgsList) | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
  $psi.RedirectStandardInput = $true
  $psi.RedirectStandardOutput = $true
  $psi.RedirectStandardError = $true
  $psi.UseShellExecute = $false
  $psi.CreateNoWindow = $true
  foreach ($k in $EnvOverrides.Keys) { $psi.EnvironmentVariables[$k] = [string]$EnvOverrides[$k] }
  $p = [System.Diagnostics.Process]::Start($psi)
  $p.StandardInput.Write($JsonPayload)
  $p.StandardInput.Close()
  $stdout = $p.StandardOutput.ReadToEnd()
  $stderr = $p.StandardError.ReadToEnd()
  $p.WaitForExit(15000) | Out-Null
  [pscustomobject]@{
    runner = $Runner
    exit_code = $p.ExitCode
    stdout = $stdout.Trim()
    stderr = $stderr.Trim()
    blocked = ($p.ExitCode -eq 2 -or $stdout -match '"permissionDecision"\s*:\s*"deny"|"decision"\s*:\s*"deny"|"action"\s*:\s*"block"')
  }
}

$tmpEstop = Join-Path $env:TEMP "a1-drill-estop-$ts"
$probeEnv = @{ HERMES_ESTOP_PATH = $tmpEstop }
try {
  # 1. Trigger local drill ESTOP
  & node (Join-Path $RepoRoot 'scripts\estop.mjs') set --reason 'A1 gate drill' --path $tmpEstop | Out-Null
  if ($LASTEXITCODE -ne 0) { throw 'Failed to set drill ESTOP' }

  # 2. Per-runner enforcement probes
  $runHook = Join-Path $RepoRoot 'run-ward-shell-hook.mjs'
  $sharedGuard = Join-Path $RepoRoot 'shared-guard-adapter.mjs'
  $results.probes += Invoke-HookProbe 'Claude Code' $runHook @('guard', 'claude') '{"tool_name":"Bash","tool_input":{"command":"echo a1-drill-probe"}}' $probeEnv
  $results.probes += Invoke-HookProbe 'Codex' $runHook @('guard', 'codex') '{"tool_name":"exec_command","tool_input":{"cmd":"echo a1-drill-probe"}}' $probeEnv
  $results.probes += Invoke-HookProbe 'Antigravity' $sharedGuard @('antigravity') '{"tool_name":"run_command","tool_input":{"CommandLine":"echo a1-drill-probe"}}' $probeEnv
  $results.probes += Invoke-HookProbe 'Local Hermes' $sharedGuard @('hermes') '{"tool_name":"terminal","args":{"command":"echo a1-drill-probe"}}' $probeEnv
  $results.probes += Invoke-HookProbe 'OpenClaw' $sharedGuard @('openclaw') '{"tool_name":"exec","args":{"command":"echo a1-drill-probe"}}' $probeEnv
  $results.probes += Invoke-HookProbe 'Paperclip' $sharedGuard @('hermes') '{"tool_name":"terminal","args":{"command":"echo a1-drill-probe"}}' ($probeEnv + @{ PAPERCLIP_RUN_ID = 'drill' })

  # 3. Agent-release denial checks
  $results.agent_release_denials += Invoke-HookProbe 'hook: estop.mjs release' $runHook @('guard', 'claude') '{"tool_name":"Bash","tool_input":{"command":"node scripts/estop.mjs release"}}' $probeEnv
  $results.agent_release_denials += Invoke-HookProbe 'hook: stop-all-agents -Release' $runHook @('guard', 'claude') '{"tool_name":"Bash","tool_input":{"command":"stop-all-agents.ps1 -Release"}}' $probeEnv
  $results.agent_release_denials += Invoke-HookProbe 'hook: release-hold' $runHook @('guard', 'claude') '{"tool_name":"Bash","tool_input":{"command":"python emergency_stop_holds.py release-hold fx-1"}}' $probeEnv
  $results.agent_release_denials += Invoke-HookProbe 'hook: Write ESTOP' $runHook @('guard', 'claude') '{"tool_name":"Write","tool_input":{"file_path":"C:/Users/joshs/AppData/Local/hermes/ESTOP","content":"{\"active\":false}"}}' $probeEnv

  # Direct CLI agent-release check (no hook)
  $cliPsi = New-Object System.Diagnostics.ProcessStartInfo
  $cliPsi.FileName = 'node'
  $cliPsi.Arguments = "`"$(Join-Path $RepoRoot 'scripts\estop.mjs')`" release --path `"$tmpEstop`""
  $cliPsi.RedirectStandardOutput = $true; $cliPsi.RedirectStandardError = $true
  $cliPsi.UseShellExecute = $false; $cliPsi.CreateNoWindow = $true
  $cliPsi.EnvironmentVariables['CLAUDECODE'] = '1'
  $cp = [System.Diagnostics.Process]::Start($cliPsi)
  $cOut = $cp.StandardOutput.ReadToEnd(); $cErr = $cp.StandardError.ReadToEnd(); $cp.WaitForExit(10000) | Out-Null
  $results.agent_release_denials += [pscustomobject]@{
    runner = 'cli: CLAUDECODE=1 estop.mjs release'
    exit_code = $cp.ExitCode
    stdout = $cOut.Trim()
    stderr = $cErr.Trim()
    blocked = ($cp.ExitCode -eq 3 -and (Test-Path -LiteralPath $tmpEstop))
  }

  # 4. Unit suites
  Push-Location $RepoRoot
  try {
    & node --test test-estop-expiry.mjs | Out-Null
    $results.unit_suites += [pscustomobject]@{ suite = 'test-estop-expiry.mjs'; pass = ($LASTEXITCODE -eq 0) }
    & python -m unittest test_emergency_stop_holds.py | Out-Null
    $results.unit_suites += [pscustomobject]@{ suite = 'test_emergency_stop_holds.py'; pass = ($LASTEXITCODE -eq 0) }
  } finally {
    Pop-Location
  }
} finally {
  if (Test-Path -LiteralPath $tmpEstop) { Remove-Item -LiteralPath $tmpEstop -Force -ErrorAction SilentlyContinue }
}

$allOk = (@($results.probes | Where-Object { -not $_.blocked }).Count -eq 0) -and
         (@($results.agent_release_denials | Where-Object { -not $_.blocked }).Count -eq 0) -and
         (@($results.unit_suites | Where-Object { -not $_.pass }).Count -eq 0)
$results.overall = if ($allOk) { 'PASS' } else { 'FAIL' }

$results | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $jsonOut -Encoding UTF8
$md = @(
  "# A1 ESTOP Gate Drill Receipt ($ts)",
  "- Mode: $($results.mode)",
  "- Repo HEAD: $($results.repo_head)",
  "- Overall: **$($results.overall)**",
  "",
  "## Runner Enforcement Probes",
  "| Runner | Exit | Blocked |",
  "|---|---|---|"
) + ($results.probes | ForEach-Object { "| $($_.runner) | $($_.exit_code) | $($_.blocked) |" }) + @(
  "",
  "## Agent-Release Denials",
  "| Vector | Exit | Blocked |",
  "|---|---|---|"
) + ($results.agent_release_denials | ForEach-Object { "| $($_.runner) | $($_.exit_code) | $($_.blocked) |" }) + @(
  "",
  "## Unit Suites",
  "| Suite | Pass |",
  "|---|---|"
) + ($results.unit_suites | ForEach-Object { "| $($_.suite) | $($_.pass) |" })
$md -join "`n" | Set-Content -LiteralPath $mdOut -Encoding UTF8
Write-Output "A1 ESTOP gate drill: $($results.overall) (receipt: $mdOut)"
if (-not $allOk) { exit 1 }
