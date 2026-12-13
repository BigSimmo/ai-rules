# Checks a PC checklist file before the window shows it. No UI here, so CI can test it on any OS.
# Same rules as pc_checklist.py; test-cases.json holds the cases both must agree on.
Set-StrictMode -Version 2.0

$script:RepoRoot = Split-Path (Split-Path $PSScriptRoot -Parent) -Parent
$script:Actions = @('copy', 'open', 'copy_open', 'run', 'none')
$script:StepKeys = @('title', 'detail', 'action', 'text', 'secret', 'url', 'path', 'script', 'args', 'admin')
$script:TopKeys = @('version', 'title', 'from', 'created', 'closing', 'done_message', 'auto_open', 'steps')
# \z, not $: in .NET $ also matches before a final newline.
$script:SecretName = '^HermesSecrets/[A-Za-z0-9_.-]{1,64}\z'
$script:ScriptRef = '^(ai-rules|pc-control):([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*\.ps1)\z'
$script:ArgOk = '^[A-Za-z0-9_.:\\/=,@+-]{1,200}\z'
$script:UrlSchemes = @('https://', 'tg://', 'onepassword://', 'ms-settings:')
$script:LocalHttp = '(?i)^http://(localhost|127\.0\.0\.1)(:\d{1,5})?(/|$)'
# Open steps may only open a folder or a plain document: an allowlist, so nothing an open step names can run code.
$script:PathOk = '^(?:[A-Za-z]:\\|%(?:USERPROFILE|LOCALAPPDATA|APPDATA|ONEDRIVE|PUBLIC)%\\)[^<>"|?*\[\]:~%/\x00-\x1f]*\z'
$script:OpenExt = @('txt', 'md', 'pdf', 'png', 'jpg', 'jpeg', 'gif', 'csv', 'log', 'json', 'docx', 'xlsx', 'pptx')
$script:Uuid = '^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\z'
$script:GitSha = '^[0-9a-f]{40}\z'
$script:SensitiveQuery = '(?i)(?:^|[?&#])(?:[^=&#]*(?:token|key|secret|password|passwd|sig|signature|code|auth)[^=&#]*)='
$script:MaxSteps = 15
$script:IsoStart = '^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}'
$script:FallbackTokens = @('sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}', 'gh[pousr]_[A-Za-z0-9_]{20,}', '(?:AKIA|ASIA)[A-Z0-9]{16}')

function Get-PcChecklistPatterns {
  $file = Join-Path $script:RepoRoot 'sensitive-patterns.json'
  $list = New-Object System.Collections.Generic.List[regex]
  try {
    $data = (Get-Content -LiteralPath $file -Raw -Encoding UTF8 | ConvertFrom-Json).secret_tokens
    foreach ($p in $data.provider_tokens) { $list.Add([regex]::new([string]$p.regex)) }
    if ($data.cli_secret_flag_regex) {
      $list.Add([regex]::new([string]$data.cli_secret_flag_regex, [Text.RegularExpressions.RegexOptions]::IgnoreCase))
    }
  } catch {
    $list.Clear()
    foreach ($p in $script:FallbackTokens) { $list.Add([regex]::new($p)) }
  }
  return , $list
}
$script:Patterns = Get-PcChecklistPatterns

function Test-PcChecklistSecret([string]$Value) {
  foreach ($p in $script:Patterns) { if ($p.IsMatch($Value)) { return $true } }
  foreach ($token in [regex]::Split($Value, '[^A-Za-z0-9+/=_-]+')) {
    if ($token.Length -lt 32 -or $token -cmatch $script:Uuid -or $token -cmatch $script:GitSha) { continue }
    if ($token -cmatch '[A-Za-z]' -and $token -cmatch '[0-9]') { return $true }
  }
  return $false
}

# ConvertFrom-Json in PowerShell 7 turns date-like strings into [datetime]; treat them as text.
function ConvertTo-PcText($Value) {
  if ($Value -is [datetime]) { return $Value.ToString('o') }
  return , $Value
}

function Get-PcNames($Object) {
  if ($Object -is [System.Collections.IDictionary]) { return @($Object.Keys) }
  return @($Object.PSObject.Properties | ForEach-Object { $_.Name })
}

function Get-PcField($Object, [string]$Name) {
  if ((Get-PcNames $Object) -ccontains $Name) { return , (ConvertTo-PcText $Object.$Name) }
  return $null
}

function Test-PcHas($Object, [string]$Name) { return ((Get-PcNames $Object) -ccontains $Name) }

function Test-PcText($Value, [int]$Min, [int]$Max) {
  if ($Value -isnot [string]) { return $false }
  $n = $Value.Trim().Length
  return ($n -ge $Min -and $n -le $Max)
}

function Test-PcIsObject($Value) {
  return ($Value -is [System.Management.Automation.PSCustomObject] -or $Value -is [System.Collections.IDictionary])
}

function Get-PcUrlProblem([string]$Url) {
  $lower = $Url.ToLowerInvariant()
  $schemeOk = $false
  foreach ($s in $script:UrlSchemes) { if ($lower.StartsWith($s, [StringComparison]::Ordinal)) { $schemeOk = $true } }
  if (-not ($schemeOk -or $Url -match $script:LocalHttp)) {
    return 'url must start with https://, tg://, onepassword://, ms-settings: or http://localhost'
  }
  if ($Url -match '\s' -or $Url.Length -gt 2000) { return 'url has spaces or is too long' }
  if ($Url -match ':0*9222(?![0-9])') { return 'url points at port 9222' }
  foreach ($p in $script:Patterns) { if ($p.IsMatch($Url)) { return 'url looks like it carries a key' } }
  $tail = ''
  $q = $Url.IndexOf('?')
  if ($q -ge 0) { $tail = $Url.Substring($q + 1) }
  $h = $Url.IndexOf('#')
  if ($h -ge 0) { $tail += '#' + $Url.Substring($h + 1) }
  if ($tail) {
    $hit = ('?' + $tail) -match $script:SensitiveQuery -or (Test-PcChecklistSecret $tail)
    if ($hit) { return 'url query or fragment looks like it carries a key or code' }
  }
  return $null
}

function Get-PcPathProblem([string]$Path) {
  if ($Path -cnotmatch $script:PathOk -or $Path.Length -gt 260) {
    return 'path must be a full Windows path (C:\... or %USERPROFILE%\...) without [ ] : ~ % or /'
  }
  $body = $Path
  if ($body.EndsWith('\')) { $body = $body.Substring(0, $body.Length - 1) }
  $parts = @($body.Split('\') | Select-Object -Skip 1)
  foreach ($part in $parts) {
    if (-not $part -or $part -eq '.' -or $part -eq '..' -or $part -ne $part.TrimEnd('.', ' ')) {
      return 'path has an empty, . or .. part, or a part ending in a dot or space'
    }
  }
  $last = if ($parts.Count) { $parts[$parts.Count - 1] } else { '' }
  if ($last.Contains('.')) {
    $ext = $last.Substring($last.LastIndexOf('.') + 1).ToLowerInvariant()
    if ($script:OpenExt -cnotcontains $ext) {
      return "path may only open a folder or a document ($((@($script:OpenExt) | Sort-Object) -join ', ')); use a run step for anything else"
    }
  }
  $lowered = $Path.ToLowerInvariant()
  if ($lowered.Contains('\user data') -or $lowered.Contains('firefox\profiles') -or $lowered.Contains('d:\secrets')) {
    return 'path points at a browser profile or the secrets folder'
  }
  return $null
}

function Get-PcStepProblems([int]$Index, $Step) {
  $where = "step $Index"
  $errors = New-Object System.Collections.Generic.List[string]
  if (-not (Test-PcIsObject $Step)) { $errors.Add("${where}: must be an object"); return , $errors }
  $names = Get-PcNames $Step
  $extra = @($names | Where-Object { $script:StepKeys -cnotcontains $_ } | Sort-Object)
  if ($extra.Count) { $errors.Add("${where}: unknown fields $($extra -join ', ')") }
  $title = Get-PcField $Step 'title'
  $detail = ''
  if (Test-PcHas $Step 'detail') { $detail = Get-PcField $Step 'detail' }
  if (-not (Test-PcText $title 1 80)) { $errors.Add("${where}: title must be 1-80 characters") }
  if ($detail -isnot [string] -or $detail.Length -gt 400) { $errors.Add("${where}: detail must be text of at most 400 characters") }
  $action = Get-PcField $Step 'action'
  if ($action -isnot [string] -or $script:Actions -cnotcontains $action) {
    $errors.Add("${where}: action must be one of $($script:Actions -join ', ')"); return , $errors
  }
  foreach ($name in 'title', 'detail') {
    $v = Get-PcField $Step $name
    if ($v -is [string] -and (Test-PcChecklistSecret $v)) { $errors.Add("${where}: $name looks like it holds a key") }
  }
  $allowedFor = @{
    'copy' = @('text', 'secret'); 'open' = @('url', 'path'); 'copy_open' = @('text', 'secret', 'url', 'path')
    'run' = @('script', 'args', 'admin'); 'none' = @()
  }
  $allowed = @('title', 'detail', 'action') + $allowedFor[$action]
  $stray = @($names | Where-Object { $script:StepKeys -ccontains $_ -and $allowed -cnotcontains $_ } | Sort-Object)
  if ($stray.Count) { $errors.Add("${where}: fields $($stray -join ', ') do not apply to action $action") }

  if ($action -eq 'copy' -or $action -eq 'copy_open') {
    $hasText = Test-PcHas $Step 'text'; $hasSecret = Test-PcHas $Step 'secret'
    $text = Get-PcField $Step 'text'; $secret = Get-PcField $Step 'secret'
    if (-not $hasText -and -not $hasSecret) { $errors.Add("${where}: copy needs text, secret or both") }
    if ($hasText) {
      if ($text -isnot [string] -or $text.Length -lt 1 -or $text.Length -gt 4000) {
        $errors.Add("${where}: text must be 1-4000 characters")
      } elseif (Test-PcChecklistSecret ($text.Replace('{{secret}}', ''))) {
        $errors.Add("${where}: text looks like it holds a key; name a Credential Manager entry in secret instead")
      } elseif ($text.Contains('{{secret}}') -ne $hasSecret) {
        $errors.Add("${where}: use {{secret}} in text exactly when secret is set")
      }
    }
    if ($hasSecret -and ($secret -isnot [string] -or $secret -cnotmatch $script:SecretName)) {
      $errors.Add("${where}: secret must be a Credential Manager name like HermesSecrets/EDGE_HUB_KEY")
    }
  }
  if ($action -eq 'open' -or $action -eq 'copy_open') {
    $hasUrl = Test-PcHas $Step 'url'; $hasPath = Test-PcHas $Step 'path'
    if ($hasUrl -eq $hasPath) {
      $errors.Add("${where}: give exactly one of url or path")
    } elseif ($hasUrl) {
      $url = Get-PcField $Step 'url'
      $problem = if ($url -is [string]) { Get-PcUrlProblem $url } else { 'url must be text' }
      if ($problem) { $errors.Add("${where}: $problem") }
    } else {
      $path = Get-PcField $Step 'path'
      $problem = if ($path -is [string]) { Get-PcPathProblem $path } else { 'path must be text' }
      if ($problem) { $errors.Add("${where}: $problem") }
    }
  }
  if ($action -eq 'run') {
    $scriptRef = Get-PcField $Step 'script'
    $ok = $scriptRef -is [string] -and $scriptRef -cmatch $script:ScriptRef
    if ($ok) { $ok = -not (@($Matches[2].Split('/')) | Where-Object { $_ -eq '.' -or $_ -eq '..' }) }
    if (-not $ok) { $errors.Add("${where}: script must be ai-rules:<path>.ps1 or pc-control:<path>.ps1") }
    elseif (@($script:Patterns | Where-Object { $_.IsMatch($scriptRef) }).Count -gt 0 -or @(($scriptRef -split '[/-]') | Where-Object { Test-PcChecklistSecret $_ }).Count -gt 0) { $errors.Add("${where}: script looks like it holds a key") }
    $argList = @()
    if (Test-PcHas $Step 'args') { $argList = Get-PcField $Step 'args' }
    $argsOk = ($argList -is [array]) -and $argList.Count -le 10
    if ($argsOk) { foreach ($a in $argList) { if ($a -isnot [string] -or $a -cnotmatch $script:ArgOk) { $argsOk = $false } } }
    if (-not $argsOk) {
      $errors.Add("${where}: args must be up to 10 simple words (letters, digits and _.:\/=,@+-)")
    } elseif (@($argList | Where-Object { Test-PcChecklistSecret $_ }).Count) {
      $errors.Add("${where}: args look like they hold a key")
    }
    if ((Test-PcHas $Step 'admin') -and ((Get-PcField $Step 'admin') -isnot [bool])) {
      $errors.Add("${where}: admin must be true or false")
    }
  }
  return , $errors
}

function Get-PcChecklistProblems($Data) {
  $errors = New-Object System.Collections.Generic.List[string]
  if (-not (Test-PcIsObject $Data)) { $errors.Add('checklist must be a JSON object'); return , $errors }
  $names = Get-PcNames $Data
  $extra = @($names | Where-Object { $script:TopKeys -cnotcontains $_ } | Sort-Object)
  if ($extra.Count) { $errors.Add("unknown fields $($extra -join ', ')") }
  $version = Get-PcField $Data 'version'
  if (-not (($version -is [int] -or $version -is [long]) -and $version -eq 1)) { $errors.Add('version must be 1') }
  if ((Test-PcHas $Data 'auto_open') -and (Get-PcField $Data 'auto_open') -isnot [bool]) { $errors.Add('auto_open must be true or false') }
  foreach ($spec in @(@('title', 80, $true), @('from', 60, $true), @('closing', 200, $false), @('done_message', 200, $false))) {
    $name = $spec[0]
    if (-not (Test-PcHas $Data $name) -and -not $spec[2]) { continue }
    $value = Get-PcField $Data $name
    if (-not (Test-PcText $value 1 $spec[1])) { $errors.Add("$name must be 1-$($spec[1]) characters") }
    elseif (Test-PcChecklistSecret $value) { $errors.Add("$name looks like it holds a key") }
  }
  if (Test-PcHas $Data 'created') {
    $created = Get-PcField $Data 'created'
    $parsed = [DateTimeOffset]::MinValue
    $styles = [Globalization.DateTimeStyles]::RoundtripKind
    if ($created -isnot [string] -or $created -cnotmatch $script:IsoStart -or -not [DateTimeOffset]::TryParse($created, [Globalization.CultureInfo]::InvariantCulture, $styles, [ref]$parsed)) {
      $errors.Add('created must be an ISO 8601 date-time')
    }
  }
  $steps = $null
  if (Test-PcHas $Data 'steps') { $steps = $Data.steps }
  if ($steps -isnot [array] -or $steps.Count -lt 1 -or $steps.Count -gt $script:MaxSteps) {
    $errors.Add("steps must be a list of 1-$($script:MaxSteps) steps")
  } else {
    for ($i = 0; $i -lt $steps.Count; $i++) {
      foreach ($e in (Get-PcStepProblems ($i + 1) $steps[$i])) { $errors.Add($e) }
    }
  }
  return , $errors
}

function ConvertFrom-PcJson([string]$Raw) {
  # Keep date-like strings as text where this PowerShell can (7.5+); older 7.x falls back to ConvertTo-PcText.
  if ((Get-Command ConvertFrom-Json).Parameters.ContainsKey('DateKind')) { return , ($Raw | ConvertFrom-Json -DateKind String) }
  return , ($Raw | ConvertFrom-Json)
}

function Read-PcChecklist([string]$Path) {
  # Returns @{ Data; Problems }. Never throws for a bad file.
  try {
    $raw = Get-Content -LiteralPath $Path -Raw -Encoding UTF8
    # pwsh 7 unrolls a top-level JSON array, so insist on an object before parsing.
    if ($raw -isnot [string] -or $raw.TrimStart([char]0xFEFF, ' ', "`t", "`r", "`n")[0] -ne '{') { throw 'checklist must be a JSON object' }
    $data = ConvertFrom-PcJson $raw
  } catch {
    $list = New-Object System.Collections.Generic.List[string]
    $list.Add("could not read JSON: $($_.Exception.Message)")
    return @{ Data = $null; Problems = $list }
  }
  return @{ Data = $data; Problems = (Get-PcChecklistProblems $data) }
}

function Resolve-PcScript([string]$Ref, [string]$AiRulesRoot = $script:RepoRoot) {
  # Returns the full path of a run step's script, or $null when it is outside its trusted root.
  if ($Ref -cnotmatch $script:ScriptRef) { return $null }
  $root = $AiRulesRoot
  if ($Matches[1] -eq 'pc-control') {
    if (-not $env:LOCALAPPDATA) { return $null }
    $root = Join-Path (Join-Path $env:LOCALAPPDATA 'hermes') 'pc-control'
  }
  if (-not $root) { return $null }
  $rootFull = [IO.Path]::GetFullPath($root).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
  $full = [IO.Path]::GetFullPath((Join-Path $root ($Matches[2] -replace '/', [IO.Path]::DirectorySeparatorChar)))
  if (-not $full.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)) { return $null }
  return $full
}

Export-ModuleMember -Function Get-PcChecklistProblems, Test-PcChecklistSecret, Read-PcChecklist, Resolve-PcScript, Get-PcField, Test-PcHas, Get-PcPathProblem, ConvertFrom-PcJson
