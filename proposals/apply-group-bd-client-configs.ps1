<#
.SYNOPSIS
    Staged Group B / Group D local client-config and guards.json helper (-DryRun default).

.DESCRIPTION
    Applies protected local config updates that PreToolUse/BeforeTool hooks block agents from
    editing directly:
      1. .claude/settings.json: remove blanket Notion calendar create/update from permissions.ask
         (run-ward-shell-hook.mjs -> shared-guard-adapter.mjs prompts only when attendees exist).
      2. .gemini/config/hooks.json: deduplicate Supermemory PreToolUse (narrow shared-safety-guard
         prefixed MCP matcher with (?!.*supermemory) while keeping call_mcp_tool and file/shell).
      3. .grok/hooks/supermemory.json: deduplicate Supermemory PreToolUse (narrow shared-guard-adapter
         grok MCP matcher with (?!.*supermemory)).
      4. .gemini/settings.json: replace retired Josh.Supermemory.CuratedSaveOnly.v1 cred target with
         HermesSecrets/SUPERMEMORY_API_KEY, deduplicate BeforeTool matcher, and pass BeforeTool.
      5. .codex/config.toml: align superpowers plugin parity (#20: enabled = false across Claude,
         Antigravity, and Codex).
      6. guards.json (post-PR-merge): add hard-lines.md and remove core.md + global-rules.md once
         hard-lines.md has landed on RepoRoot / origin/main.

    Defaults to -DryRun (zero writes). Pass -Apply to write changes with timestamped backups.
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [switch]$DryRun,
    [switch]$Apply,
    [switch]$PostMergeGuards,
    [string]$HomeDir = 'C:\Users\joshs',
    [string]$RepoRoot = 'C:\Users\joshs\ai-rules',
    [string]$GuardsJsonPath = 'C:\Users\joshs\Backups\claude-work\agent-estate\tripwire\guards.json',
    [string]$BackupDir = '',
    [switch]$Json
)

$ErrorActionPreference = 'Stop'

if ($DryRun -and $Apply) {
    [Console]::Error.WriteLine('Choose either -DryRun or -Apply, not both.')
    exit 2
}
$isApply = [bool]$Apply
$utf8NoBom = [Text.UTF8Encoding]::new($false)

if ($isApply -and [string]::IsNullOrWhiteSpace($BackupDir)) {
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $BackupDir = Join-Path $HomeDir "Backups\claude-work\group-bd-client-configs-$stamp"
}

$results = [System.Collections.Generic.List[object]]::new()

function Write-WithBackup {
    param(
        [string]$Path,
        [string]$NewContent,
        [string]$Label
    )
    if ($isApply) {
        New-Item -ItemType Directory -Force -Path $BackupDir | Out-Null
        $safeName = $Label.Replace('\', '_').Replace('/', '_').Replace(':', '')
        Copy-Item -LiteralPath $Path -Destination (Join-Path $BackupDir "$safeName.bak") -Force
        $tmp = "$Path.tmp.$([guid]::NewGuid().ToString('N').Substring(0, 8))"
        [IO.File]::WriteAllText($tmp, $NewContent, $utf8NoBom)
        Move-Item -LiteralPath $tmp -Destination $Path -Force
    }
}

function Add-Result {
    param([string]$Target, [string]$Status, [string]$Detail)
    $results.Add([pscustomobject]@{
        target = $Target
        status = $Status
        detail = $Detail
    })
}

# 1. .claude/settings.json — limit Notion calendar prompt to events with attendees
$claudePath = Join-Path $HomeDir '.claude\settings.json'
if (Test-Path -LiteralPath $claudePath -PathType Leaf) {
    $raw = [IO.File]::ReadAllText($claudePath, [Text.Encoding]::UTF8)
    $obj = $raw | ConvertFrom-Json
    $ask = @($obj.permissions.ask)
    $removeSet = @('mcp__notion__notion-calendar-create-events', 'mcp__notion__notion-calendar-update-events')
    $filtered = @($ask | Where-Object { $removeSet -notcontains $_ })
    if ($filtered.Count -ne $ask.Count) {
        $obj.permissions.ask = $filtered
        $updated = ($obj | ConvertTo-Json -Depth 16) + "`n"
        Write-WithBackup -Path $claudePath -NewContent $updated -Label 'claude-settings.json'
        Add-Result $claudePath ($(if ($isApply) { 'updated' } else { 'would-update' })) 'Removed blanket notion-calendar-create/update-events from permissions.ask (attendee-only hook handles them)'
    } else {
        Add-Result $claudePath 'already-aligned' 'Blanket notion-calendar-create/update-events already absent from permissions.ask'
    }
} else {
    Add-Result $claudePath 'missing' 'File not found'
}

# 2. .gemini/config/hooks.json — Supermemory PreToolUse dedup
$agyHooksPath = Join-Path $HomeDir '.gemini\config\hooks.json'
if (Test-Path -LiteralPath $agyHooksPath -PathType Leaf) {
    $raw = [IO.File]::ReadAllText($agyHooksPath, [Text.Encoding]::UTF8)
    $oldMatcher = '(?i)^(?:run_command|write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|mcp_.*|mcp__.*|call_mcp_tool)$'
    $newMatcher = '(?i)^(?:run_command|write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|(?!.*supermemory)(?:mcp_.*|mcp__.*)|call_mcp_tool)$'
    if ($raw.Contains($oldMatcher)) {
        $updated = $raw.Replace($oldMatcher, $newMatcher)
        Write-WithBackup -Path $agyHooksPath -NewContent $updated -Label 'gemini-config-hooks.json'
        Add-Result $agyHooksPath ($(if ($isApply) { 'updated' } else { 'would-update' })) 'Deduplicated Supermemory PreToolUse in shared-safety-guard matcher'
    } elseif ($raw.Contains($newMatcher)) {
        Add-Result $agyHooksPath 'already-aligned' 'Supermemory PreToolUse matcher already deduplicated'
    } else {
        Add-Result $agyHooksPath 'skipped-unrecognized' 'Expected shared-safety-guard matcher not found'
    }
} else {
    Add-Result $agyHooksPath 'missing' 'File not found'
}

# 3. .grok/hooks/supermemory.json — Supermemory PreToolUse dedup
$grokHooksPath = Join-Path $HomeDir '.grok\hooks\supermemory.json'
if (Test-Path -LiteralPath $grokHooksPath -PathType Leaf) {
    $raw = [IO.File]::ReadAllText($grokHooksPath, [Text.Encoding]::UTF8)
    $oldGrokMatcher = 'run_terminal_command|Bash|PowerShell|write|write_file|edit_file|replace|search_replace|hashline_edit|Edit|Write|MultiEdit|NotebookEdit|mcp__.*|mcp_.*|.*__.*'
    $newGrokMatcher = 'run_terminal_command|Bash|PowerShell|write|write_file|edit_file|replace|search_replace|hashline_edit|Edit|Write|MultiEdit|NotebookEdit|(?!.*supermemory)(?:mcp__.*|mcp_.*|.*__.*)'
    if ($raw.Contains($oldGrokMatcher)) {
        $updated = $raw.Replace($oldGrokMatcher, $newGrokMatcher)
        Write-WithBackup -Path $grokHooksPath -NewContent $updated -Label 'grok-supermemory.json'
        Add-Result $grokHooksPath ($(if ($isApply) { 'updated' } else { 'would-update' })) 'Deduplicated Supermemory PreToolUse in Grok shared-guard-adapter matcher'
    } elseif ($raw.Contains($newGrokMatcher)) {
        Add-Result $grokHooksPath 'already-aligned' 'Grok Supermemory PreToolUse matcher already deduplicated'
    } else {
        Add-Result $grokHooksPath 'skipped-unrecognized' 'Expected Grok shared-guard-adapter matcher not found'
    }
} else {
    Add-Result $grokHooksPath 'missing' 'File not found'
}

# 4. .gemini/settings.json — replace retired CuratedSaveOnly cred target + Gemini BeforeTool dedup
$geminiSettingsPath = Join-Path $HomeDir '.gemini\settings.json'
if (Test-Path -LiteralPath $geminiSettingsPath -PathType Leaf) {
    $raw = [IO.File]::ReadAllText($geminiSettingsPath, [Text.Encoding]::UTF8)
    $obj = $raw | ConvertFrom-Json
    $changedReasons = [System.Collections.Generic.List[string]]::new()

    if ($obj.mcpServers -and $obj.mcpServers.supermemory -and $obj.mcpServers.supermemory.args) {
        $argsList = @($obj.mcpServers.supermemory.args)
        $hasRetired = $argsList -contains 'Josh.Supermemory.CuratedSaveOnly.v1'
        if ($hasRetired) {
            $newArgs = [System.Collections.Generic.List[string]]::new()
            for ($i = 0; $i -lt $argsList.Count; $i++) {
                $cur = [string]$argsList[$i]
                if ($cur -eq 'Josh.Supermemory.CuratedSaveOnly.v1') {
                    $newArgs.Add('HermesSecrets/SUPERMEMORY_API_KEY')
                } elseif ($cur -eq '--cred-fallback' -and ($i + 1) -lt $argsList.Count -and $argsList[$i + 1] -eq 'HermesSecrets/SUPERMEMORY_API_KEY') {
                    $i++ # skip redundant fallback once primary cred target is HermesSecrets/SUPERMEMORY_API_KEY
                } else {
                    $newArgs.Add($cur)
                }
            }
            $obj.mcpServers.supermemory.args = @($newArgs)
            $changedReasons.Add('replaced retired CuratedSaveOnly cred target with HermesSecrets/SUPERMEMORY_API_KEY')
        }
    }

    if ($obj.hooks -and $obj.hooks.BeforeTool) {
        foreach ($entry in @($obj.hooks.BeforeTool)) {
            if ($entry.matcher -eq '^(?:run_shell_command|ShellTool|Bash|PowerShell|write_file|edit_file|replace|mcp_.*|mcp__.*)$') {
                $entry.matcher = '^(?:run_shell_command|ShellTool|Bash|PowerShell|write_file|edit_file|replace|(?!.*supermemory)(?:mcp_.*|mcp__.*))$'
                $changedReasons.Add('deduplicated BeforeTool shared-safety-guard matcher')
            }
            foreach ($hk in @($entry.hooks)) {
                if ($hk.name -eq 'supermemory-mcp-privacy-guard' -and ($hk.command -match 'supermemory_hook\.py"\s+PreToolUse\b')) {
                    $hk.command = ($hk.command -replace 'supermemory_hook\.py"\s+PreToolUse\b', 'supermemory_hook.py" BeforeTool')
                    $changedReasons.Add('switched supermemory-mcp-privacy-guard event arg to BeforeTool')
                }
            }
        }
    }

    if ($changedReasons.Count -gt 0) {
        $updated = ($obj | ConvertTo-Json -Depth 16) + "`n"
        Write-WithBackup -Path $geminiSettingsPath -NewContent $updated -Label 'gemini-settings.json'
        Add-Result $geminiSettingsPath ($(if ($isApply) { 'updated' } else { 'would-update' })) ($changedReasons -join '; ')
    } else {
        Add-Result $geminiSettingsPath 'already-aligned' 'Supermemory cred target and BeforeTool hook already aligned'
    }
} else {
    Add-Result $geminiSettingsPath 'missing' 'File not found'
}

# 5. .codex/config.toml — align superpowers plugin parity (#20: enabled = false)
$codexTomlPath = Join-Path $HomeDir '.codex\config.toml'
if (Test-Path -LiteralPath $codexTomlPath -PathType Leaf) {
    $raw = [IO.File]::ReadAllText($codexTomlPath, [Text.Encoding]::UTF8)
    $lines = $raw -split "`r?`n", -1
    $targetSections = @(
        '[plugins."superpowers@superpowers-marketplace"]',
        '[plugins."superpowers@openai-curated-remote"]'
    )
    $modified = $false
    $currentSection = ''
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $trimmed = $lines[$i].Trim()
        if ($trimmed -match '^\[.*\]$') {
            $currentSection = $trimmed
            continue
        }
        if ($targetSections -contains $currentSection -and $trimmed -match '^enabled\s*=\s*true\b') {
            $lines[$i] = $lines[$i] -replace 'enabled\s*=\s*true\b', 'enabled = false'
            $modified = $true
        }
    }
    if ($modified) {
        $nl = if ($raw.Contains("`r`n")) { "`r`n" } else { "`n" }
        $updated = $lines -join $nl
        Write-WithBackup -Path $codexTomlPath -NewContent $updated -Label 'codex-config.toml'
        Add-Result $codexTomlPath ($(if ($isApply) { 'updated' } else { 'would-update' })) 'Set superpowers plugin sections to enabled = false for cross-client parity (#20)'
    } else {
        Add-Result $codexTomlPath 'already-aligned' 'Codex superpowers plugins already aligned (enabled = false, matching Claude & Antigravity)'
    }
} else {
    Add-Result $codexTomlPath 'missing' 'File not found'
}

# 6. guards.json (post-PR-merge) — add hard-lines.md and remove core.md + global-rules.md
if (Test-Path -LiteralPath $GuardsJsonPath -PathType Leaf) {
    $raw = [IO.File]::ReadAllText($GuardsJsonPath, [Text.Encoding]::UTF8)
    $parsedGuards = $raw | ConvertFrom-Json
    $guards = if ($parsedGuards -is [System.Array]) { $parsedGuards } else { @($parsedGuards) }
    $hardLinesPath = 'C:\Users\joshs\ai-rules\hard-lines.md'
    $corePath = 'C:\Users\joshs\ai-rules\core.md'
    $globalPath = 'C:\Users\joshs\ai-rules\global-rules.md'
    $hasHardLines = @($guards | Where-Object { $_.Path -eq $hardLinesPath }).Count -gt 0
    $hasCoreOrGlobal = @($guards | Where-Object { $_.Path -eq $corePath -or $_.Path -eq $globalPath }).Count -gt 0

    if (-not $hasHardLines -or $hasCoreOrGlobal) {
        $hardLinesPresentInRepo = Test-Path -LiteralPath (Join-Path $RepoRoot 'hard-lines.md') -PathType Leaf
        if ($isApply -and (-not $PostMergeGuards -or -not $hardLinesPresentInRepo)) {
            Add-Result $GuardsJsonPath 'deferred-post-merge' "Skipped guards.json update: pass -PostMergeGuards after PR merges and $RepoRoot\hard-lines.md exists"
        } else {
            $newGuards = [System.Collections.Generic.List[object]]::new()
            $addedHardLines = $false
            foreach ($g in $guards) {
                if ($g.Path -eq $corePath -or $g.Path -eq $globalPath) {
                    if (-not $hasHardLines -and -not $addedHardLines) {
                        $newGuards.Add([pscustomobject]@{
                            Path     = $hardLinesPath
                            Mode     = 'file'
                            OnChange = 'alert'
                            Source   = 'git-main'
                        })
                        $addedHardLines = $true
                    }
                    continue
                }
                $newGuards.Add($g)
            }
            if (-not $hasHardLines -and -not $addedHardLines) {
                $newGuards.Add([pscustomobject]@{
                    Path     = $hardLinesPath
                    Mode     = 'file'
                    OnChange = 'alert'
                    Source   = 'git-main'
                })
            }
            $updated = (ConvertTo-Json -InputObject @($newGuards.ToArray()) -Depth 6) + "`n"
            Write-WithBackup -Path $GuardsJsonPath -NewContent $updated -Label 'guards.json'
            Add-Result $GuardsJsonPath ($(if ($isApply) { 'updated' } else { 'would-update-post-merge' })) 'Add hard-lines.md and remove core.md + global-rules.md from guards.json (post-PR-merge)'
        }
    } else {
        Add-Result $GuardsJsonPath 'already-aligned' 'guards.json already tracks hard-lines.md without core.md/global-rules.md'
    }
} else {
    Add-Result $GuardsJsonPath 'missing' 'File not found'
}

$summary = [pscustomobject]@{
    status     = 'ok'
    mode       = $(if ($isApply) { 'apply' } else { 'dry-run' })
    backup_dir = $(if ($isApply) { $BackupDir } else { $null })
    items      = @($results)
}

if ($Json) {
    $summary | ConvertTo-Json -Depth 6
} else {
    Write-Output "Mode: $($summary.mode)"
    if ($summary.backup_dir) { Write-Output "Backups: $($summary.backup_dir)" }
    foreach ($item in $results) {
        Write-Output ("[{0}] {1} - {2}" -f $item.status, $item.target, $item.detail)
    }
}
exit 0
