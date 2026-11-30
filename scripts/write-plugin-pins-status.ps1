# Lightweight read-only plugin pins status writer for alignment-check.py (area: plugin_pins).
# Exit 0 = green, 1 = amber, 2 = red.
param([switch]$DryRun)
$ErrorActionPreference = 'Stop'

$homeDir = if ($env:ALIGNMENT_HOME) { $env:ALIGNMENT_HOME } else { 'C:\Users\joshs' }
$estateDir = if ($env:ESTATE) { $env:ESTATE } else { 'C:\Users\joshs\Backups\claude-work\agent-estate' }
$areaDir = if ($env:ALIGNMENT_AREA_DIR) { $env:ALIGNMENT_AREA_DIR } else { Join-Path $estateDir 'alignment\areas' }
$areaFile = Join-Path $areaDir 'plugin_pins.json'

$issues = New-Object System.Collections.Generic.List[string]
$critical = $false
$checked = 0

# 1. APM manifest, lockfile & live apm-check.ps1 validation
$apmDir = Join-Path $estateDir 'rules-tooling\apm-adoption'
$apmYml = Join-Path $apmDir 'apm.yml'
$apmLock = Join-Path $apmDir 'apm.lock.yaml'
$apmCheck = Join-Path $apmDir 'apm-check.ps1'
if (-not (Test-Path -LiteralPath $apmYml) -or -not (Test-Path -LiteralPath $apmLock)) {
  $issues.Add('APM manifest or lockfile missing')
} elseif (Test-Path -LiteralPath $apmCheck) {
  $prevEap = $ErrorActionPreference
  try {
    $ErrorActionPreference = 'Continue'
    $apmOut = & powershell -NoProfile -ExecutionPolicy Bypass -File $apmCheck 2>&1 | Out-String
    if ($LASTEXITCODE -ne 0) {
      $msg = ($apmOut -replace '\s+', ' ').Trim()
      $issues.Add($(if ($msg) { $msg } else { "apm-check.ps1 exited $LASTEXITCODE" }))
    } else {
      $checked++
    }
  } catch {
    $issues.Add('apm-check.ps1 execution failed')
  } finally {
    $ErrorActionPreference = $prevEap
  }
} else {
  $checked++
}

# 2. Claude Code installed vs enabled plugins
$claudeSettings = Join-Path $homeDir '.claude\settings.json'
$claudeInstalled = Join-Path $homeDir '.claude\plugins\installed_plugins.json'
if (Test-Path -LiteralPath $claudeSettings) {
  try {
    $cs = Get-Content -LiteralPath $claudeSettings -Raw -Encoding UTF8 | ConvertFrom-Json
    $enabled = @()
    if ($cs.enabledPlugins) {
      foreach ($p in $cs.enabledPlugins.PSObject.Properties) {
        if ($p.Value -eq $true) { $enabled += $p.Name }
      }
    }
    if ($enabled.Count -gt 0) {
      if (-not (Test-Path -LiteralPath $claudeInstalled)) {
        $issues.Add('Claude installed_plugins.json missing')
      } else {
        $inst = Get-Content -LiteralPath $claudeInstalled -Raw -Encoding UTF8 | ConvertFrom-Json
        $missingPaths = 0
        foreach ($name in $enabled) {
          $entry = $inst.plugins.$name
          if (-not $entry -or $entry.Count -eq 0 -or -not $entry[0].installPath -or -not (Test-Path -LiteralPath $entry[0].installPath)) {
            $missingPaths++
          }
        }
        if ($missingPaths -gt 0) { $issues.Add("$missingPaths Claude plugin install path(s) missing") }
        $checked += $enabled.Count
      }
    }
  } catch {
    $issues.Add('Claude settings/plugins JSON unreadable')
    $critical = $true
  }
}

# 3. Antigravity plugins config vs installed plugin.json
$geminiCfg = Join-Path $homeDir '.gemini\config\config.json'
$geminiPluginsDir = Join-Path $homeDir '.gemini\config\plugins'
if (Test-Path -LiteralPath $geminiCfg) {
  try {
    $gc = Get-Content -LiteralPath $geminiCfg -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($gc.plugins) {
      $missingGemini = 0
      foreach ($p in $gc.plugins.PSObject.Properties) {
        if ($p.Value -and ($p.Value.PSObject.Properties.Name -contains 'enabled') -and ($p.Value.enabled -eq $false)) { continue }
        # Built-in plugins (like swarm) have no installedFrom marketplace source; only require plugins/<name>/plugin.json for installed marketplace plugins or dirs present on disk.
        $hasSource = $p.Value -and ($p.Value.PSObject.Properties.Name -contains 'installedFrom') -and $null -ne $p.Value.installedFrom
        $pJson = Join-Path $geminiPluginsDir "$($p.Name)\plugin.json"
        if (-not $hasSource -and -not (Test-Path -LiteralPath (Join-Path $geminiPluginsDir $p.Name))) { $checked++; continue }
        if (-not (Test-Path -LiteralPath $pJson)) { $missingGemini++ } else { $checked++ }
      }
      if ($missingGemini -gt 0) { $issues.Add("$missingGemini enabled Antigravity plugin(s) missing plugin.json") }
    }
  } catch {
    $issues.Add('Antigravity config.json unreadable')
    $critical = $true
  }
}

# 4. Grok CLI installed plugins registry
$grokRegistry = Join-Path $homeDir '.grok\installed-plugins\registry.json'
if (Test-Path -LiteralPath $grokRegistry) {
  try {
    $gr = Get-Content -LiteralPath $grokRegistry -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($gr.repos) {
      foreach ($r in $gr.repos.PSObject.Properties) {
        if ($r.Value -and $r.Value.path -and -not (Test-Path -LiteralPath $r.Value.path)) {
          $issues.Add("Grok plugin path missing: $($r.Name)")
        } elseif ($r.Value -and $r.Value.plugins) {
          $checked += @($r.Value.plugins.PSObject.Properties).Count
        }
      }
    }
  } catch {
    $issues.Add('Grok plugin registry.json unreadable')
  }
}

$state = if ($critical) { 'red' } elseif ($issues.Count -gt 0) { 'amber' } else { 'green' }
$line = if ($issues.Count -gt 0) { ($issues -join '; ') } else { "APM lock and $checked plugin pin check(s) valid across Claude, Antigravity, Grok" }
if ($line.Length -gt 158) { $line = $line.Substring(0, 155) + '...' }

$obj = [ordered]@{
  state = $state
  line = $line
  updated_at = (Get-Date).ToString('s')
  source = 'scripts/write-plugin-pins-status.ps1'
}

if ($DryRun) {
  $obj | ConvertTo-Json -Depth 4
} else {
  New-Item -ItemType Directory -Force -Path $areaDir | Out-Null
  $tmp = "$areaFile.tmp"
  [IO.File]::WriteAllText($tmp, ($obj | ConvertTo-Json -Depth 4), (New-Object Text.UTF8Encoding($false)))
  Move-Item -LiteralPath $tmp -Destination $areaFile -Force
  Write-Output "$state - $line"
}

if ($state -eq 'red') { exit 2 }
if ($state -eq 'amber') { exit 1 }
exit 0
