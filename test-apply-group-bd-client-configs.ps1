<#
.SYNOPSIS
    Sandboxed regression test for proposals/apply-group-bd-client-configs.ps1 (-DryRun default + -Apply).
#>
param([string]$ScratchBase = [IO.Path]::GetTempPath())

$ErrorActionPreference = 'Stop'
$scriptPath = Join-Path $PSScriptRoot 'proposals\apply-group-bd-client-configs.ps1'
$caseRoot = Join-Path ([IO.Path]::GetFullPath($ScratchBase)) ('group-bd-cfg-test-' + [guid]::NewGuid().ToString('N').Substring(0, 10))
$fakeHome = Join-Path $caseRoot 'home'
$fakeRepo = Join-Path $caseRoot 'ai-rules'
$guardsPath = Join-Path $caseRoot 'guards.json'

$passed = 0
$failed = [System.Collections.Generic.List[string]]::new()

function Assert-Check {
    param([string]$Name, [bool]$Condition, [string]$Detail = '')
    if ($Condition) {
        $script:passed++
    } else {
        $script:failed.Add("$Name ($Detail)")
        Write-Warning "FAIL: $Name ($Detail)"
    }
}

try {
    New-Item -ItemType Directory -Force -Path (Join-Path $fakeHome '.claude'), (Join-Path $fakeHome '.gemini\config'), (Join-Path $fakeHome '.grok\hooks'), (Join-Path $fakeHome '.codex'), $fakeRepo | Out-Null
    $enc = [Text.UTF8Encoding]::new($false)

    [IO.File]::WriteAllText((Join-Path $fakeHome '.claude\settings.json'), @'
{
  "permissions": {
    "ask": [
      "mcp__notion__notion-delete-pages",
      "mcp__notion__notion-calendar-create-events",
      "mcp__notion__notion-calendar-update-events",
      "mcp__notion__notion-calendar-cancel-events"
    ]
  }
}
'@, $enc)

    [IO.File]::WriteAllText((Join-Path $fakeHome '.gemini\config\hooks.json'), @'
{
  "shared-safety-guard": {
    "PreToolUse": [
      {
        "matcher": "(?i)^(?:run_command|write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|mcp_.*|mcp__.*|call_mcp_tool)$",
        "hooks": [{"type": "command", "command": "\"C:\\Program Files\\nodejs\\node.exe\" \"C:\\Users\\joshs\\ai-rules\\shared-guard-adapter.mjs\" antigravity"}]
      }
    ]
  }
}
'@, $enc)

    [IO.File]::WriteAllText((Join-Path $fakeHome '.grok\hooks\supermemory.json'), @'
{
  "hooks": {
    "PreToolUse": [
      {"matcher": "(?i).*supermemory.*", "hooks": []},
      {"matcher": "run_terminal_command|Bash|PowerShell|write|write_file|edit_file|replace|search_replace|hashline_edit|Edit|Write|MultiEdit|NotebookEdit|mcp__.*|mcp_.*|.*__.*", "hooks": []}
    ]
  }
}
'@, $enc)

    [IO.File]::WriteAllText((Join-Path $fakeHome '.gemini\settings.json'), @'
{
  "mcpServers": {
    "supermemory": {
      "command": "node.exe",
      "args": ["launch-static-mcp.mjs", "--url", "https://mcp.supermemory.ai/mcp", "--cred-target", "Josh.Supermemory.CuratedSaveOnly.v1", "--cred-fallback", "HermesSecrets/SUPERMEMORY_API_KEY"]
    }
  },
  "hooks": {
    "BeforeTool": [
      {"matcher": "^(?:run_shell_command|ShellTool|Bash|PowerShell|write_file|edit_file|replace|mcp_.*|mcp__.*)$", "hooks": []},
      {"matcher": "^(?:mcp_.*supermemory.*|mcp__.*supermemory.*)$", "hooks": [{"name": "supermemory-mcp-privacy-guard", "type": "command", "command": "& \"python.exe\" -E -s \"C:\\Users\\joshs\\.gemini\\config\\hooks\\supermemory_hook.py\" PreToolUse"}]}
    ]
  }
}
'@, $enc)

    [IO.File]::WriteAllText((Join-Path $fakeHome '.codex\config.toml'), @"
[plugins."superpowers@superpowers-marketplace"]
enabled = true

[plugins."superpowers@openai-curated-remote"]
enabled = false
"@, $enc)

    [IO.File]::WriteAllText($guardsPath, @'
[
  {"Path": "C:\\Users\\joshs\\ai-rules\\core.md", "Mode": "file", "OnChange": "alert", "Source": "git-main"},
  {"Path": "C:\\Users\\joshs\\ai-rules\\global-rules.md", "Mode": "md", "OnChange": "alert", "Source": "git-main"},
  {"Path": "C:\\Users\\joshs\\ai-rules\\hardstops.mjs", "Mode": "file", "OnChange": "alert", "Source": "git-main"}
]
'@, $enc)

    # 1. Default -DryRun must not mutate any files
    $beforeClaude = [IO.File]::ReadAllText((Join-Path $fakeHome '.claude\settings.json'))
    $beforeGuards = [IO.File]::ReadAllText($guardsPath)
    $dryOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -HomeDir $fakeHome -RepoRoot $fakeRepo -GuardsJsonPath $guardsPath -Json 2>&1
    $dryRc = $LASTEXITCODE
    $dryJson = ($dryOut | Out-String) | ConvertFrom-Json
    Assert-Check 'dry-run exits 0 and reports dry-run' ($dryRc -eq 0 -and $dryJson.mode -eq 'dry-run') ($dryOut | Out-String)
    Assert-Check 'dry-run makes zero mutations' (
        ([IO.File]::ReadAllText((Join-Path $fakeHome '.claude\settings.json')) -eq $beforeClaude) -and
        ([IO.File]::ReadAllText($guardsPath) -eq $beforeGuards)
    ) 'unexpected mutation in dry-run'
    Assert-Check 'dry-run plans all 4 targets' (@($dryJson.items | Where-Object { $_.status -like 'would-update*' }).Count -eq 4) ($dryOut | Out-String)

    # 2. -Apply without -PostMergeGuards updates the 3 client configs and defers guards.json
    $applyOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Apply -HomeDir $fakeHome -RepoRoot $fakeRepo -GuardsJsonPath $guardsPath -Json 2>&1
    $applyRc = $LASTEXITCODE
    $applyJson = ($applyOut | Out-String) | ConvertFrom-Json
    Assert-Check 'apply exits 0 and creates backups' ($applyRc -eq 0 -and $applyJson.mode -eq 'apply' -and (Test-Path -LiteralPath $applyJson.backup_dir)) ($applyOut | Out-String)
    $claudeAfter = (Get-Content -LiteralPath (Join-Path $fakeHome '.claude\settings.json') -Raw) | ConvertFrom-Json
    Assert-Check 'claude ask removes create/update calendar and keeps cancel/delete' (
        ($claudeAfter.permissions.ask -notcontains 'mcp__notion__notion-calendar-create-events') -and
        ($claudeAfter.permissions.ask -notcontains 'mcp__notion__notion-calendar-update-events') -and
        ($claudeAfter.permissions.ask -contains 'mcp__notion__notion-calendar-cancel-events') -and
        ($claudeAfter.permissions.ask -contains 'mcp__notion__notion-delete-pages')
    ) 'claude ask mismatch'
    $gemAfter = (Get-Content -LiteralPath (Join-Path $fakeHome '.gemini\settings.json') -Raw) | ConvertFrom-Json
    Assert-Check 'gemini settings replaces CuratedSaveOnly and switches to BeforeTool' (
        ($gemAfter.mcpServers.supermemory.args -notcontains 'Josh.Supermemory.CuratedSaveOnly.v1') -and
        ($gemAfter.mcpServers.supermemory.args -contains 'HermesSecrets/SUPERMEMORY_API_KEY') -and
        ($gemAfter.hooks.BeforeTool[1].hooks[0].command -match 'supermemory_hook\.py" BeforeTool')
    ) 'gemini settings mismatch'
    Assert-Check 'codex superpowers set to enabled = false' (
        ([IO.File]::ReadAllText((Join-Path $fakeHome '.codex\config.toml')) -notmatch 'enabled\s*=\s*true')
    ) 'codex config mismatch'
    Assert-Check 'guards.json deferred until post-merge' (
        ([IO.File]::ReadAllText($guardsPath) -eq $beforeGuards)
    ) 'guards.json mutated before post-merge'

    # 3. With hard-lines.md present in RepoRoot and -PostMergeGuards, guards.json updates cleanly and re-run is idempotent
    [IO.File]::WriteAllText((Join-Path $fakeRepo 'hard-lines.md'), "## Authority & hard lines`n", $enc)
    $postOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Apply -PostMergeGuards -HomeDir $fakeHome -RepoRoot $fakeRepo -GuardsJsonPath $guardsPath -Json 2>&1
    $postRc = $LASTEXITCODE
    $parsedGuards = Get-Content -LiteralPath $guardsPath -Raw | ConvertFrom-Json
    $guardsAfter = if ($parsedGuards -is [System.Array]) { $parsedGuards } else { @($parsedGuards) }
    Assert-Check 'post-merge guards.json adds hard-lines.md and keeps core/global-rules watched' (
        $postRc -eq 0 -and
        (@($guardsAfter | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\hard-lines.md' }).Count -eq 1) -and
        (@($guardsAfter | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\core.md' }).Count -eq 1) -and
        (@($guardsAfter | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\global-rules.md' }).Count -eq 1) -and
        (@($guardsAfter | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\hardstops.mjs' }).Count -eq 1)
    ) ($postOut | Out-String)

    $idempOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -HomeDir $fakeHome -RepoRoot $fakeRepo -GuardsJsonPath $guardsPath -Json 2>&1
    $idempJson = ($idempOut | Out-String) | ConvertFrom-Json
    Assert-Check 're-run dry-run is 100% already-aligned' (@($idempJson.items | Where-Object { $_.status -eq 'already-aligned' }).Count -eq 4) ($idempOut | Out-String)

    # 4. An install from the older helper (hard-lines.md kept, core.md and global-rules.md dropped) is repaired.
    [IO.File]::WriteAllText($guardsPath, @'
[
  {"Path": "C:\\Users\\joshs\\ai-rules\\hard-lines.md", "Mode": "file", "OnChange": "alert", "Source": "git-main"},
  {"Path": "C:\\Users\\joshs\\ai-rules\\hardstops.mjs", "Mode": "file", "OnChange": "alert", "Source": "git-main"}
]
'@, $enc)
    $repairOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $scriptPath -Apply -PostMergeGuards -HomeDir $fakeHome -RepoRoot $fakeRepo -GuardsJsonPath $guardsPath -Json 2>&1
    $parsedRepair = Get-Content -LiteralPath $guardsPath -Raw | ConvertFrom-Json
    $guardsRepaired = if ($parsedRepair -is [System.Array]) { $parsedRepair } else { @($parsedRepair) }
    Assert-Check 'older install missing core.md and global-rules.md is repaired' (
        $LASTEXITCODE -eq 0 -and
        (@($guardsRepaired | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\core.md' }).Count -eq 1) -and
        (@($guardsRepaired | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\global-rules.md' }).Count -eq 1) -and
        (@($guardsRepaired | Where-Object { $_.Path -eq 'C:\Users\joshs\ai-rules\hard-lines.md' }).Count -eq 1)
    ) ($repairOut | Out-String)

    [pscustomobject]@{
        Passed      = $passed
        Failed      = $failed.Count
        FailedCases = @($failed)
    } | ConvertTo-Json -Depth 4
    if ($failed.Count -gt 0) {
        throw "test-apply-group-bd-client-configs.ps1 had $($failed.Count) failure(s)."
    }
} finally {
    Remove-Item -LiteralPath $caseRoot -Recurse -Force -ErrorAction SilentlyContinue
}
