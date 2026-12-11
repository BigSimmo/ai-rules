<#
.SYNOPSIS
  Read-only export of this PC's "golden config" for rebuild purposes.
.DESCRIPTION
  Writes, into C:\Users\joshs\Backups\claude-work\golden-config\<yyyyMMdd>\ :
    scheduled-tasks\*.xml    every non-Microsoft scheduled task (Export-ScheduledTask)
    mcp\*                    MCP server layout from the agent config files, secrets stripped
                             (env var NAMES only; header/token/key values and URL query strings removed)
    versions.json            tool versions (Node, Python, Git, gh, Tailscale, 1Password CLI, cloudflared, Hermes)
    power-scheme.txt         powercfg /query of the active power scheme (a .pow export needs an elevated shell)
    MANIFEST.txt             what was written
  It changes nothing on the machine. It never reads secret stores. See docs/REBUILD-PC.md.
.PARAMETER OutRoot
  Override the output root (default C:\Users\joshs\Backups\claude-work\golden-config).
#>
param([string]$OutRoot = 'C:\Users\joshs\Backups\claude-work\golden-config')
$ErrorActionPreference = 'Continue'
$stamp = Get-Date -Format 'yyyyMMdd'
$out = Join-Path $OutRoot $stamp
$null = New-Item -ItemType Directory -Force -Path $out, "$out\scheduled-tasks", "$out\mcp"
$utf8 = [System.Text.UTF8Encoding]::new($false)
$manifest = New-Object System.Collections.Generic.List[string]
$home_ = $env:USERPROFILE

# ---- 1. Scheduled tasks (XML) ----
$tasks = Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' }
foreach ($t in $tasks) {
  $safe = ($t.TaskPath.Trim('\') + '_' + $t.TaskName) -replace '[\\/:*?"<>| ]', '_'
  try {
    $xml = Export-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath
    [IO.File]::WriteAllText("$out\scheduled-tasks\$safe.xml", $xml, $utf8)
  } catch { $manifest.Add("FAILED task export: $($t.TaskName): $($_.Exception.Message)") }
}
$manifest.Add("scheduled tasks exported: $((Get-ChildItem "$out\scheduled-tasks" -Filter *.xml).Count) of $($tasks.Count)")

# ---- 2. MCP config, secrets stripped ----
$secretKey = '(?i)(key|token|secret|passw|authorization|bearer|credential|cookie|auth)'
function Strip-Url([string]$u) { if ($u -match '^[a-z]+://') { ($u -split '[?#]')[0] } else { $u } }
function Strip-Server($s) {
  $o = [ordered]@{}
  foreach ($p in $s.PSObject.Properties) {
    switch -Regex ($p.Name) {
      '^(env|environment)$' { $o['env_var_names'] = @($p.Value.PSObject.Properties.Name); continue }
      '^(headers|http_headers)$' { $o['header_names'] = @($p.Value.PSObject.Properties.Name); continue }
      '^url$' { $o['url'] = Strip-Url ([string]$p.Value); continue }
      '^args$' {
        $o['args'] = @($p.Value | ForEach-Object { $a = [string]$_; if ($a -match $secretKey -and $a -match '=|:') { '<redacted-arg>' } else { Strip-Url $a } })
        continue
      }
      default { if ($p.Name -match $secretKey) { $o[$p.Name] = '<redacted>' } else { $o[$p.Name] = $p.Value } }
    }
  }
  $o
}
function Export-JsonMcp([string]$path, [string]$name) {
  if (-not (Test-Path -LiteralPath $path)) { $manifest.Add("missing (skipped): $path"); return }
  try {
    $j = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    $servers = [ordered]@{}
    foreach ($key in 'mcpServers', 'mcp_servers', 'servers') {
      if ($j.PSObject.Properties.Name -contains $key -and $j.$key) {
        foreach ($s in $j.$key.PSObject.Properties) { $servers[$s.Name] = Strip-Server $s.Value }
      }
    }
    ([ordered]@{ source = $path; servers = $servers } | ConvertTo-Json -Depth 8) | Set-Content -LiteralPath "$out\mcp\$name" -Encoding UTF8
    $manifest.Add("mcp: $name ($($servers.Count) servers)")
  } catch { $manifest.Add("FAILED mcp $name : $($_.Exception.Message)") }
}
function Export-TextMcp([string]$path, [string]$name) {
  # TOML/YAML: keep structure, blank the value of any line whose key looks secret.
  if (-not (Test-Path -LiteralPath $path)) { $manifest.Add("missing (skipped): $path"); return }
  $lines = Get-Content -LiteralPath $path -Encoding UTF8 | ForEach-Object {
    if ($_ -match '^(\s*[-\w."\[\]]*(?i:key|token|secret|passw|authorization|bearer|credential|cookie)[-\w."\[\]]*\s*[=:]\s*)\S.*$') { $matches[1] + '<redacted>' }
    elseif ($_ -match '(?i)(sk-|ghp_|xox[bap]-|eyJ[A-Za-z0-9_-]{10,}|Bearer\s+\S+)') { '<redacted-line>' }
    else { $_ -replace '(https?://[^\s"''?#]+)\?[^\s"'']*', '$1' }
  }
  Set-Content -LiteralPath "$out\mcp\$name" -Value $lines -Encoding UTF8
  $manifest.Add("mcp (text, redacted): $name")
}
Export-JsonMcp "$home_\.claude.json" 'claude-user-mcp.json'
Export-JsonMcp "$home_\.claude\settings.json" 'claude-settings-mcp.json'
Export-JsonMcp "$home_\.gemini\settings.json" 'gemini-settings-mcp.json'
Export-JsonMcp "$home_\.paperclip\baseline-mcp-keys.json" 'paperclip-baseline-mcp-keys.json'
Export-TextMcp "$home_\.codex\config.toml" 'codex-config.toml'
Export-TextMcp "$env:LOCALAPPDATA\hermes\config.yaml" 'hermes-config.yaml'

# ---- 3. Versions ----
function Ver([scriptblock]$b) { try { (& $b 2>&1 | Select-Object -First 1 | Out-String).Trim() } catch { 'not found' } }
$versions = [ordered]@{
  date = (Get-Date).ToString('o')
  os = (Get-CimInstance Win32_OperatingSystem).Caption + ' ' + (Get-CimInstance Win32_OperatingSystem).Version
  node = Ver { node -v }
  python = Ver { python --version }
  git = Ver { git --version }
  gh = Ver { gh --version }
  tailscale = Ver { tailscale version }
  onepassword_cli = Ver { op --version }
  cloudflared = Ver { cloudflared --version }
  hermes = Ver { & "$env:LOCALAPPDATA\hermes\bin\hermes.exe" --version }
  uv = Ver { uv --version }
}
($versions | ConvertTo-Json) | Set-Content -LiteralPath "$out\versions.json" -Encoding UTF8
$manifest.Add('versions.json written')

# ---- 4. Power scheme (text; .pow export needs elevation) ----
try { powercfg /query SCHEME_CURRENT | Out-File -LiteralPath "$out\power-scheme.txt" -Encoding UTF8; $manifest.Add('power-scheme.txt written') } catch { $manifest.Add('power query failed') }

$manifest | Set-Content -LiteralPath "$out\MANIFEST.txt" -Encoding UTF8
Write-Output "golden config exported to $out"
$manifest
