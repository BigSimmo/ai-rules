<#
.SYNOPSIS
  Read-only export of this PC's "golden config" for rebuild purposes.
.DESCRIPTION
  Writes, into %LOCALAPPDATA%\golden-config\<yyyyMMdd>\ (local only: not in the repo, not in a cloud-synced folder) :
    scheduled-tasks\*.xml    every non-Microsoft scheduled task (Export-ScheduledTask; secret-looking
                             values in <Command>/<Arguments> are replaced with REDACTED)
    mcp\*                    MCP server layout from the agent config files, secrets stripped
                             (env var NAMES only; header/token/key values and URL query strings removed)
    versions.json            tool versions (Node, Python, Git, gh, Tailscale, 1Password CLI, cloudflared, Hermes)
    power-scheme.txt         powercfg /query of the active power scheme (a .pow export needs an elevated shell)
    MANIFEST.txt             what was written
  It changes nothing on the machine. It never reads secret stores. See docs/REBUILD-PC.md.
.PARAMETER OutRoot
  Override the output root (default %LOCALAPPDATA%\golden-config). The default is deliberately outside the repo and outside
  any folder swept to Google Drive or OneDrive. Review the output before copying it anywhere that syncs.
#>
param([string]$OutRoot = (Join-Path $env:LOCALAPPDATA 'golden-config'))
$ErrorActionPreference = 'Continue'
# Refuse an output root inside a git work tree (the export must never be committed).
$probe = $OutRoot
while ($probe -and -not (Test-Path -LiteralPath $probe)) { $probe = Split-Path -Parent $probe }
for ($d = $probe; $d; $d = Split-Path -Parent $d) {
  if (Test-Path -LiteralPath (Join-Path $d '.git')) { Write-Error "OutRoot $OutRoot is inside a git work tree ($d); choose a folder outside any repo."; exit 1 }
}
$stamp = Get-Date -Format 'yyyyMMdd'
$out = Join-Path $OutRoot $stamp
$null = New-Item -ItemType Directory -Force -Path $out, "$out\scheduled-tasks", "$out\mcp"
$utf8 = [System.Text.UTF8Encoding]::new($false)
$manifest = New-Object System.Collections.Generic.List[string]
$home_ = $env:USERPROFILE

# ---- 1. Scheduled tasks (XML) ----
# Task actions can carry secrets on the command line. Replace secret-looking values inside <Command>/<Arguments>
# with plain text (no angle brackets, so the XML stays valid for Register-ScheduledTask).
function Redact-TaskXml([string]$xml) {
  $flagVal = '(?i)(-{1,2}[\w-]*(?:key|token|secret|passw|authorization|credential|cookie)[\w-]*(?:\s+|[=:]))("[^"<]*"|\S+)'
  $kvVal = '(?i)(\b[\w-]*(?:key|token|secret|passw|authorization|credential|cookie)[\w-]*\s*=\s*)("[^"<]*"|[^\s<]+)'
  $tok = '(?i)(sk-[\w-]{8,}|ghp_\w+|github_pat_\w+|xox[bap]-[\w-]+|eyJ[A-Za-z0-9_-]{10,}[\w.-]*|Bearer\s+[\w.~+/=-]+)'
  [regex]::Replace($xml, '(?s)(<(?:Command|Arguments)>)(.*?)(</(?:Command|Arguments)>)', {
    param($m)
    $v = $m.Groups[2].Value
    $v = [regex]::Replace($v, $flagVal, '$1REDACTED')
    $v = [regex]::Replace($v, $kvVal, '$1REDACTED')
    $v = [regex]::Replace($v, $tok, 'REDACTED')
    $v = [regex]::Replace($v, '(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s@<]+@', '$1REDACTED@')
    $m.Groups[1].Value + $v + $m.Groups[3].Value
  })
}
$tasks = Get-ScheduledTask | Where-Object { $_.TaskPath -notlike '\Microsoft\*' }
foreach ($t in $tasks) {
  $safe = ($t.TaskPath.Trim('\') + '_' + $t.TaskName) -replace '[\\/:*?"<>| ]', '_'
  try {
    $xml = Export-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath
    $xml = Redact-TaskXml ([string]$xml)
    [IO.File]::WriteAllText("$out\scheduled-tasks\$safe.xml", $xml, $utf8)
  } catch { $manifest.Add("FAILED task export: $($t.TaskName): $($_.Exception.Message)") }
}
$manifest.Add("scheduled tasks exported: $((Get-ChildItem "$out\scheduled-tasks" -Filter *.xml).Count) of $($tasks.Count)")

# ---- 2. MCP config, secrets stripped ----
$secretKey = '(?i)(key|token|secret|passw|authorization|bearer|credential|cookie|auth)'
function Strip-Url([string]$u) { if ($u -match '^[a-z]+://') { ($u -split '[?#]')[0] } else { $u } }
function Strip-Userinfo([string]$u) { $u -replace '(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s"''@]+@', '$1<redacted>@' }
$tokenShape = '(?i)(sk-|ghp_|xox[bap]-|eyJ[A-Za-z0-9_-]{10,}|Bearer\s+\S+)'
# Redacts an argument that carries a secret: key=value, a token-shaped value, or the value after a bare secret flag (--api-key X).
function Redact-Args($items) {
  $res = New-Object System.Collections.ArrayList
  $prevSecretFlag = $false
  foreach ($it in $items) {
    $a = [string]$it
    if ($prevSecretFlag) { [void]$res.Add('<redacted-arg>'); $prevSecretFlag = $false; continue }
    if ($a -match $secretKey -and $a -match '=|:') { [void]$res.Add('<redacted-arg>'); continue }
    if ($a -match '^-{1,2}[\w-]+$' -and $a -match $secretKey) { $prevSecretFlag = $true }
    if ($a -match $tokenShape) { [void]$res.Add('<redacted-arg>'); continue }
    [void]$res.Add((Strip-Userinfo (Strip-Url $a)))
  }
  , @($res)
}
function Strip-Value($v) {
  if ($v -is [System.Management.Automation.PSCustomObject]) { Strip-Server $v }
  elseif ($v -is [string]) { if ($v -match $tokenShape) { '<redacted>' } else { Strip-Userinfo $v } }
  elseif ($v -is [System.Collections.IEnumerable]) { , @(foreach ($x in $v) { Strip-Value $x }) }
  else { $v }
}
function Strip-Server($s) {
  $o = [ordered]@{}
  foreach ($p in $s.PSObject.Properties) {
    switch -Regex ($p.Name) {
      '^(env|environment)$' { $o['env_var_names'] = @($p.Value.PSObject.Properties.Name); continue }
      '^(headers|http_headers)$' { $o['header_names'] = @($p.Value.PSObject.Properties.Name); continue }
      '^url$' { $o['url'] = Strip-Userinfo (Strip-Url ([string]$p.Value)); continue }
      '^args$' { $o['args'] = Redact-Args @($p.Value); continue }
      default { if ($p.Name -match $secretKey) { $o[$p.Name] = '<redacted>' } else { $o[$p.Name] = Strip-Value $p.Value } }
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
  # TOML/YAML, names only: values under env/headers tables (block, [table] or inline) are never copied, values after
  # secret flags in args are redacted, and any other secret-looking assignment, token or URL userinfo is blanked.
  if (-not (Test-Path -LiteralPath $path)) { $manifest.Add("missing (skipped): $path"); return }
  $nameOnly = '(?i)^(env|environment|headers|http_headers|env_http_headers)$'
  $res = New-Object System.Collections.ArrayList
  $inNamesTable = $false
  $yamlNamesIndent = -1
  $yamlArgsIndent = -1
  $prevFlag = $false
  $inArgsArray = $false   # inside a multi-line args = [ ... ] (TOML) or args: [ ... ] (YAML flow) array
  $quoted = '"((?:[^"\\]|\\.)*)"|''([^'']*)'''
  $argState = @{ prev = $false }
  $redactQuoted = [System.Text.RegularExpressions.MatchEvaluator]{
    param($m)
    $v = if ($m.Groups[1].Success) { $m.Groups[1].Value } else { $m.Groups[2].Value }
    $r = (Redact-Args @($v))[0]
    if ($argState.prev) { $r = '<redacted-arg>'; $argState.prev = $false }
    elseif ($v -match '^-{1,2}[\w-]+$' -and $v -match $secretKey) { $argState.prev = $true }
    '"' + $r + '"'
  }
  foreach ($line in (Get-Content -LiteralPath $path -Encoding UTF8)) {
    $indent = $line.Length - $line.TrimStart().Length
    if ($inArgsArray) {
      [void]$res.Add([regex]::Replace($line, $quoted, $redactQuoted))
      if (([regex]::Replace($line, $quoted, '') -replace '#.*$', '') -match '\]') { $inArgsArray = $false }
      continue
    }
    if ($line -match '^\s*\[+([^\]]+)\]+\s*$') {
      $inNamesTable = ($Matches[1].Split('.')[-1].Trim('" ') -match $nameOnly)
      $yamlNamesIndent = -1; $yamlArgsIndent = -1
      [void]$res.Add((Strip-Userinfo $line)); continue
    }
    if ($yamlNamesIndent -ge 0) {
      if ($line.Trim() -eq '' -or $indent -gt $yamlNamesIndent) {
        if ($line -match '^(\s*-?\s*[\w."-]+\s*[:=]\s*)\S') { [void]$res.Add($Matches[1] + '<redacted>') } else { [void]$res.Add($line) }
        continue
      }
      $yamlNamesIndent = -1
    }
    if ($yamlArgsIndent -ge 0) {
      if ($line -match '^(\s*-\s*)(.+?)\s*$' -and $indent -ge $yamlArgsIndent) {
        $head = $Matches[1]
        $v = $Matches[2].Trim('"').Trim("'")
        $r = Redact-Args @($v)
        if ($prevFlag) { $r = @('<redacted-arg>'); $prevFlag = $false }
        elseif ($v -match '^-{1,2}[\w-]+$' -and $v -match $secretKey) { $prevFlag = $true }
        [void]$res.Add($head + $r[0]); continue
      }
      $yamlArgsIndent = -1; $prevFlag = $false
    }
    if ($inNamesTable -and $line -match '^(\s*[^=:#\s][^=:]*?\s*[=:]\s*)\S') { [void]$res.Add($Matches[1] + '<redacted>'); continue }
    if ($line -match '^(\s*"?(env|environment|headers|http_headers|env_http_headers)"?\s*=\s*)\{(.*)\}\s*$') {
      $head = $Matches[1]
      $names = @([regex]::Matches($Matches[3], '(?:^|,)\s*"?([\w.-]+)"?\s*=') | ForEach-Object { $_.Groups[1].Value })
      [void]$res.Add($head + '{ ' + (($names | ForEach-Object { $_ + ' = "<redacted>"' }) -join ', ') + ' }'); continue
    }
    if ($line -match '^(\s*)"?(env|environment|headers|http_headers|env_http_headers)"?\s*:\s*$') { $yamlNamesIndent = $indent; [void]$res.Add($line); continue }
    if ($line -match '^(\s*"?args"?\s*[=:]\s*\[)(.*)$' -and (([regex]::Replace($Matches[2], $quoted, '') -replace '#.*$', '') -notmatch '\]')) {
      $inArgsArray = $true; $argState.prev = $false   # array continues on later lines; redact items on this line too
      [void]$res.Add($Matches[1] + [regex]::Replace($Matches[2], $quoted, $redactQuoted)); continue
    }
    if ($line -match '^(\s*"?args"?\s*[=:]\s*)\[(.*)\]\s*$') {
      $head = $Matches[1]
      $items = @([regex]::Matches($Matches[2], '"((?:[^"\\]|\\.)*)"|''([^'']*)''') | ForEach-Object { if ($_.Groups[1].Success) { $_.Groups[1].Value } else { $_.Groups[2].Value } })
      $r = Redact-Args $items
      [void]$res.Add($head + '[' + (($r | ForEach-Object { '"' + $_ + '"' }) -join ', ') + ']'); continue
    }
    if ($line -match '^(\s*)"?args"?\s*:\s*$') { $yamlArgsIndent = $indent; $prevFlag = $false; [void]$res.Add($line); continue }
    if ($line -match '^(\s*[-\w."\[\]]*(?i:key|token|secret|passw|authorization|bearer|credential|cookie|auth)[-\w."\[\]]*\s*[=:]\s*)\S.*$') { [void]$res.Add($Matches[1] + '<redacted>'); continue }
    if ($line -match $tokenShape) { [void]$res.Add('<redacted-line>'); continue }
    [void]$res.Add((Strip-Userinfo ($line -replace '(https?://[^\s"'']+?)\?[^\s"'']*', '$1')))
  }
  Set-Content -LiteralPath "$out\mcp\$name" -Value $res -Encoding UTF8
  $manifest.Add("mcp (text, names only): $name")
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
