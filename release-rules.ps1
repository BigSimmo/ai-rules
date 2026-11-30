<#
.SYNOPSIS
    One-command release orchestrator for Josh's shared AI rules.

.DESCRIPTION
    Defaults to -DryRun when neither -Apply nor -Rollback is specified.
    -Apply requires -ExpectedRevision with the full approved commit SHA. It fetches
    origin/main and stops if it differs before applying from a detached worktree.
    Runtime acceptance requires fresh target receipts after the apply completes.
    -Rollback <commit> validates a commit on origin/main and prints a clean-worktree
    revert branch and PR preview (never force-pushes main).
#>
[CmdletBinding(PositionalBinding = $false)]
param(
    [switch]$DryRun,
    [switch]$Apply,
    [string]$ExpectedRevision = '',
    [string]$Rollback = '',
    [switch]$IncludeCloud,
    [string]$UpdateNotion = '',
    [string]$LedgerNotionPage = '',
    [string]$Reviewed = 'Release rules sync and verification',
    [switch]$SkipClipboard,
    [ValidateSet('auto', 'chat', 'cursor')]
    [string]$ClipboardTarget = 'auto',
    [string]$RepoRoot = 'C:\Users\joshs\ai-rules',
    [string]$StateFile = 'C:\Users\joshs\Backups\claude-work\agent-estate\last-rules-release.json'
)

$ErrorActionPreference = 'Stop'

function Get-FileSha256Hex {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = $null
    try {
        $stream = [IO.File]::OpenRead($Path)
        [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        if ($null -ne $stream) { $stream.Dispose() }
        $sha.Dispose()
    }
}

function Get-NormalizedTextSha256Hex {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    $text = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8).Replace("`r`n", "`n").TrimEnd("`n") + "`n"
    $sha = [Security.Cryptography.SHA256]::Create()
    try {
        [BitConverter]::ToString($sha.ComputeHash([Text.Encoding]::UTF8.GetBytes($text))).Replace('-', '').ToLowerInvariant()
    } finally {
        $sha.Dispose()
    }
}

function Read-JsonState {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $null }
    try {
        $raw = [IO.File]::ReadAllText($Path, [Text.Encoding]::UTF8)
        if ([string]::IsNullOrWhiteSpace($raw)) { return $null }
        return ($raw | ConvertFrom-Json -ErrorAction Stop)
    } catch {
        return $null
    }
}

function Save-JsonState {
    param([string]$Path, $Object)
    $parent = Split-Path -Parent $Path
    if ($parent -and -not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    $tmp = "$Path.tmp.$([guid]::NewGuid().ToString('N').Substring(0, 8))"
    $json = $Object | ConvertTo-Json -Depth 8
    [IO.File]::WriteAllText($tmp, $json + "`n", [Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $Path -Force
}

function Invoke-CheckedCommand {
    param(
        [string]$Label,
        [string]$Exe,
        [string[]]$CmdArgs,
        [string]$WorkDir
    )
    $prevDir = Get-Location
    $prevErr = $ErrorActionPreference
    try {
        Set-Location -LiteralPath $WorkDir
        $ErrorActionPreference = 'Continue'
        $out = & $Exe @CmdArgs 2>&1
        $rc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevErr
        Set-Location -LiteralPath $prevDir
    }
    $text = ($out | ForEach-Object { "$_" }) -join "`n"
    if ($rc -ne 0) {
        throw "$Label failed (exit $rc): $text"
    }
    return [pscustomobject]@{
        label      = $Label
        returncode = $rc
        output     = $text.Trim()
    }
}

function Get-GitOutput {
    param([string]$Repo, [string[]]$GitArgs)
    $prevErr = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $out = & git -C $Repo @GitArgs 2>&1
        $rc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevErr
    }
    [pscustomobject]@{
        returncode = $rc
        output     = (($out | ForEach-Object { "$_" }) -join "`n").Trim()
    }
}

$uuidPattern = '^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
$modeCount = [int]$DryRun.IsPresent + [int]$Apply.IsPresent + [int](-not [string]::IsNullOrWhiteSpace($Rollback))
if ($modeCount -gt 1) {
    [Console]::Error.WriteLine('Choose only one mode: -DryRun, -Apply, or -Rollback <commit>.')
    exit 2
}
$mode = if ($Apply) { 'apply' } elseif (-not [string]::IsNullOrWhiteSpace($Rollback)) { 'rollback' } else { 'dry-run' }
if ($Apply -and $ExpectedRevision -notmatch '\A[0-9a-f]{40}\z') {
    [Console]::Error.WriteLine('-Apply requires -ExpectedRevision with the full approved commit SHA.')
    exit 2
}

if ($UpdateNotion -and $UpdateNotion -notmatch $uuidPattern) {
    [Console]::Error.WriteLine('Expected -UpdateNotion to be a lowercase Notion page UUID.')
    exit 2
}
if ($LedgerNotionPage -and $LedgerNotionPage -notmatch $uuidPattern) {
    [Console]::Error.WriteLine('Expected -LedgerNotionPage to be a lowercase Notion page UUID.')
    exit 2
}
if (-not (Test-Path -LiteralPath $RepoRoot -PathType Container)) {
    [Console]::Error.WriteLine("RepoRoot not found: $RepoRoot")
    exit 2
}
$gitCheck = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--is-inside-work-tree')
if ($gitCheck.returncode -ne 0 -and $gitCheck.output -match 'missing config key GIT_CONFIG_KEY_[0-9]+') {
    [Console]::Error.WriteLine('Git inherited an incomplete command-line configuration. Reopen the release in a normally configured shell and retry the exact revision.')
    exit 1
}
if ($gitCheck.returncode -ne 0 -or $gitCheck.output -ne 'true') {
    [Console]::Error.WriteLine("RepoRoot is not a git work tree: $RepoRoot")
    exit 2
}

$pythonExe = 'python'
$py312 = 'C:\Users\joshs\AppData\Local\Programs\Python\Python312\python.exe'
if (-not (Get-Command python -ErrorAction SilentlyContinue) -and (Test-Path -LiteralPath $py312)) {
    $pythonExe = $py312
}

if ($mode -eq 'rollback') {
    $commitArg = $Rollback.Trim()
    if ($commitArg -notmatch '^[0-9a-fA-F]{7,40}$') {
        [Console]::Error.WriteLine("Invalid -Rollback commit hash (expected 7-40 hex chars): $commitArg")
        exit 2
    }
    $fetchRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('fetch', 'origin', 'main', '--quiet')
    if ($fetchRes.returncode -ne 0) {
        [Console]::Error.WriteLine("git fetch origin main failed: $($fetchRes.output)")
        exit 1
    }
    $originShaRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--verify', 'refs/remotes/origin/main')
    if ($originShaRes.returncode -ne 0) {
        [Console]::Error.WriteLine("Could not resolve refs/remotes/origin/main: $($originShaRes.output)")
        exit 1
    }
    $originSha = $originShaRes.output
    $targetRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--verify', "$commitArg^{commit}")
    if ($targetRes.returncode -ne 0) {
        [Console]::Error.WriteLine("Rollback commit not found: $commitArg")
        exit 2
    }
    $targetSha = $targetRes.output
    $ancRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('merge-base', '--is-ancestor', $targetSha, $originSha)
    if ($ancRes.returncode -ne 0) {
        [Console]::Error.WriteLine("Commit $targetSha is not an ancestor of origin/main ($originSha).")
        exit 2
    }
    $infoRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('show', '-s', '--format=%h %s', $targetSha)
    $shortTarget = $targetSha.Substring(0, 8)
    $branchName = "revert/rules-$shortTarget-$(Get-Date -Format 'yyyyMMdd-HHmm')"
    $wtPreview = Join-Path ([IO.Path]::GetTempPath()) "ai-rules-revert-$shortTarget"
    $commands = @(
        "git -C `"$RepoRoot`" fetch origin main",
        "git -C `"$RepoRoot`" worktree add -b $branchName `"$wtPreview`" origin/main",
        "git -C `"$wtPreview`" revert --no-edit $targetSha",
        "powershell -NoProfile -ExecutionPolicy Bypass -File `"$wtPreview\release-rules.ps1`" -DryRun -RepoRoot `"$wtPreview`"",
        "git -C `"$wtPreview`" push -u origin $branchName",
        "gh pr create --repo BigSimmo/ai-rules --base main --head $branchName --title `"Revert rules commit $shortTarget`" --body `"Clean-worktree revert preview for $targetSha (never force-pushes main).`""
    )
    [pscustomobject]@{
        status           = 'ok'
        mode             = 'rollback-preview'
        repo_root        = $RepoRoot
        origin_main_sha  = $originSha
        target_commit    = $targetSha
        commit_summary   = $infoRes.output
        revert_branch    = $branchName
        worktree_preview = $wtPreview
        force_push_main  = $false
        preview_commands = $commands
    } | ConvertTo-Json -Depth 5
    exit 0
}

if ($mode -eq 'dry-run') {
    $headRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--verify', 'HEAD')
    $originRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--verify', 'refs/remotes/origin/main')
    $dirtyRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('status', '--porcelain')
    $dirtyFiles = @()
    if ($dirtyRes.output) {
        $dirtyFiles = @($dirtyRes.output -split "`r?`n" | Where-Object { $_ })
    }
    $prevState = Read-JsonState -Path $StateFile
    $chatSha = Get-FileSha256Hex -Path (Join-Path $RepoRoot 'chat-preferences.md')
    $cursorSha = Get-FileSha256Hex -Path (Join-Path $RepoRoot 'cursor-user-rules.txt')
    $chatChanged = ($null -ne $chatSha) -and (($null -eq $prevState) -or ($prevState.chat_preferences_sha256 -cne $chatSha))
    $cursorChanged = ($null -ne $cursorSha) -and (($null -eq $prevState) -or ($prevState.cursor_user_rules_sha256 -cne $cursorSha))

    $plannedSteps = [System.Collections.Generic.List[string]]::new()
    $plannedSteps.Add('Fetch origin/main, verify it matches -ExpectedRevision, and create a detached worktree at that revision')
    $plannedSteps.Add('sync_delivery.py --scope all, generate-public-rules.py, repository_rule_targets.py, refresh-manifest.py (check)')
    $plannedSteps.Add('rule_ledger.py check and audit-permissions.py --check (if present)')
    if ($IncludeCloud) {
        $plannedSteps.Add('Hermes Cloud SOUL.md managed-block deploy/check via Tailscale SSH (approve-cloud.ps1 -Rule / dispatch-cloud.ps1 / sync-cloud-rules.ps1 fallback)')
    }
    $plannedSteps.Add("rules-rollout.py --root <temp-worktree>$(if ($UpdateNotion) { " --notion-page $UpdateNotion" } else { '' })")
    if ($LedgerNotionPage) {
        $plannedSteps.Add("rule_ledger.py render --notion-page $LedgerNotionPage")
    }
    if ($SkipClipboard) {
        $plannedSteps.Add('clipboard copy skipped (-SkipClipboard)')
    } else {
        $plannedSteps.Add("clipboard copy conditional on SHA-256 change (chatChanged=$chatChanged, cursorChanged=$cursorChanged)")
    }

    [pscustomobject]@{
        status                = 'ok'
        mode                  = 'dry-run'
        repo_root             = $RepoRoot
        state_file            = $StateFile
        head_sha              = $headRes.output
        origin_main_sha       = if ($originRes.returncode -eq 0) { $originRes.output } else { $null }
        main_checkout_dirty   = ($dirtyFiles.Count -gt 0)
        dirty_file_count      = $dirtyFiles.Count
        clean_worktree_needed = $true
        include_cloud         = [bool]$IncludeCloud
        update_notion         = if ($UpdateNotion) { $UpdateNotion } else { $null }
        ledger_notion_page    = if ($LedgerNotionPage) { $LedgerNotionPage } else { $null }
        skip_clipboard        = [bool]$SkipClipboard
        chat_changed          = $chatChanged
        cursor_changed        = $cursorChanged
        planned_steps         = @($plannedSteps)
    } | ConvertTo-Json -Depth 5
    exit 0
}

# -Apply mode: always operate from a disposable temp git worktree at exact origin/main SHA.
$fetchApply = Get-GitOutput -Repo $RepoRoot -GitArgs @('fetch', 'origin', 'main', '--quiet')
if ($fetchApply.returncode -ne 0) {
    Write-Error "git fetch origin main failed: $($fetchApply.output)"
    exit 1
}
$originShaRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--verify', 'refs/remotes/origin/main')
if ($originShaRes.returncode -ne 0) {
    Write-Error "Could not resolve refs/remotes/origin/main: $($originShaRes.output)"
    exit 1
}
$originSha = $originShaRes.output
if ($originSha -ine $ExpectedRevision) {
    [Console]::Error.WriteLine("Fetched origin/main revision $originSha does not match approved revision $ExpectedRevision. No release steps ran.")
    exit 3
}
$tempWorktree = Join-Path ([IO.Path]::GetTempPath()) ("ai-rules-release-" + [guid]::NewGuid().ToString('N').Substring(0, 10))
$stepsRun = [System.Collections.Generic.List[object]]::new()
$clipboardCopied = [System.Collections.Generic.List[string]]::new()
$cloudResult = $null
$rolloutReport = $null

try {
    $wtAdd = Get-GitOutput -Repo $RepoRoot -GitArgs @('worktree', 'add', '--detach', $tempWorktree, $originSha)
    if ($wtAdd.returncode -ne 0) {
        throw "Failed to create disposable clean worktree at $originSha : $($wtAdd.output)"
    }

    # Step 1: Local sync and projection verification from clean worktree
    # Preserve any captured rules-watch proposals in persistent $RepoRoot\proposals rather than the disposable worktree.
    $hadWatchProposalsEnv = Test-Path Env:RULES_WATCH_PROPOSALS
    $prevWatchProposalsEnv = $env:RULES_WATCH_PROPOSALS
    try {
        if (-not $hadWatchProposalsEnv -or [string]::IsNullOrWhiteSpace($prevWatchProposalsEnv)) {
            $env:RULES_WATCH_PROPOSALS = (Join-Path $RepoRoot 'proposals')
        }
        foreach ($pair in @(
            @{ file = 'sync_delivery.py'; args = @('-B', (Join-Path $tempWorktree 'sync_delivery.py'), '--scope', 'all'); label = 'sync_delivery' },
            @{ file = 'generate-public-rules.py'; args = @('-B', (Join-Path $tempWorktree 'generate-public-rules.py')); label = 'generate-public-rules' },
            @{ file = 'repository_rule_targets.py'; args = @('-B', (Join-Path $tempWorktree 'repository_rule_targets.py')); label = 'repository_rule_targets' },
            @{ file = 'refresh-manifest.py'; args = @('-B', (Join-Path $tempWorktree 'refresh-manifest.py')); label = 'refresh-manifest-check' }
        )) {
            $scriptPath = Join-Path $tempWorktree $pair.file
            if (Test-Path -LiteralPath $scriptPath -PathType Leaf) {
                $res = Invoke-CheckedCommand -Label $pair.label -Exe $pythonExe -CmdArgs $pair.args -WorkDir $tempWorktree
                $stepsRun.Add(@{ step = $pair.label; status = 'ok' })
            }
        }
    } finally {
        if ($hadWatchProposalsEnv) {
            $env:RULES_WATCH_PROPOSALS = $prevWatchProposalsEnv
        } else {
            Remove-Item Env:RULES_WATCH_PROPOSALS -ErrorAction SilentlyContinue
        }
    }

    # Step 2: Ledger & permissions checks (if present)
    $ledgerPy = Join-Path $tempWorktree 'rule_ledger.py'
    if (Test-Path -LiteralPath $ledgerPy -PathType Leaf) {
        $null = Invoke-CheckedCommand -Label 'rule_ledger_check' -Exe $pythonExe -CmdArgs @('-B', $ledgerPy, 'check') -WorkDir $tempWorktree
        $stepsRun.Add(@{ step = 'rule_ledger_check'; status = 'ok' })
    }
    $permPy = Join-Path $tempWorktree 'audit-permissions.py'
    if (Test-Path -LiteralPath $permPy -PathType Leaf) {
        $null = Invoke-CheckedCommand -Label 'audit_permissions_check' -Exe $pythonExe -CmdArgs @('-B', $permPy, '--check') -WorkDir $tempWorktree
        $stepsRun.Add(@{ step = 'audit_permissions_check'; status = 'ok' })
    }

    # Step 3: Optional cloud rollout (-IncludeCloud)
    $corePath = Join-Path $tempWorktree 'core.md'
    $coreSha = Get-NormalizedTextSha256Hex -Path $corePath
    if ($IncludeCloud) {
        $cloudInfo = [ordered]@{
            route                      = 'none'
            hermes_status              = 'unknown'
            task_id                    = $null
            confirmation_challenge     = $null
            next_confirm_command       = $null
            openclaw_triggered         = $false
            live_ssh_sha256            = $null
            live_ssh_matches_core      = $false
            snapshot_stale_after_deploy = $false
            check_output               = ''
        }
        $approvePs1 = 'C:\Users\joshs\AppData\Local\hermes\pc-control\approve-cloud.ps1'
        $dispatchPs1 = 'C:\Users\joshs\AppData\Local\hermes\pc-control\dispatch-cloud.ps1'
        $syncCloudPs1 = Join-Path $tempWorktree 'sync-cloud-rules.ps1'

        # Check current Hermes Cloud SOUL.md managed block read-only via SSH stdin (avoids PowerShell/sh -c quoting loss).
        $sshAvailable = $false
        $hermesBlockSha = $null
        $probeScript = @'
import hashlib, pathlib, re
t = pathlib.Path('/opt/data/SOUL.md').read_text('utf-8').replace('\r\n', '\n')
m = re.findall(r'^<!-- BEGIN:josh-hermes-shared-core(?: [^>\n]+)? -->\n(.*?)^<!-- END:josh-hermes-shared-core -->$', t, re.S | re.M)
print(hashlib.sha256((m[0].rstrip('\n') + '\n').encode()).hexdigest() if len(m) == 1 else 'MISSING')
'@
        if (Get-Command ssh -ErrorAction SilentlyContinue) {
            $prevErr = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                $sshOut = $probeScript | & ssh -o BatchMode=yes -o ConnectTimeout=5 hermes-cloud "/opt/hermes/.venv/bin/python -" 2>$null
                if ($LASTEXITCODE -eq 0 -and $sshOut) {
                    $sshAvailable = $true
                    $hermesBlockSha = ($sshOut | Select-Object -Last 1).Trim()
                    $cloudInfo.live_ssh_sha256 = $hermesBlockSha
                }
            } finally {
                $ErrorActionPreference = $prevErr
            }
        }

        $hermesSynced = $false
        if ($sshAvailable -and $hermesBlockSha -eq $coreSha) {
            $cloudInfo.route = 'ssh-already-current'
            $cloudInfo.hermes_status = 'already-current'
            $cloudInfo.live_ssh_matches_core = $true
            $hermesSynced = $true
        } elseif ($sshAvailable -and (Test-Path -LiteralPath $approvePs1) -and (Test-Path -LiteralPath 'D:\secrets\hermes-cloud-approver.ed25519')) {
            # Stage candidate SOUL.md + manifest via SSH stdin and invoke approve-cloud.ps1 -Rule
            $taskId = 'PLAN-RULES-RELEASE-' + (Get-Date -Format 'yyyyMMdd-HHmmss')
            $coreText = [IO.File]::ReadAllText($corePath, [Text.Encoding]::UTF8).Replace("`r`n", "`n").TrimEnd("`n") + "`n"
            $coreB64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($coreText))
            $stagePy = @"
import base64, hashlib, json, pathlib, re
core = base64.b64decode('$coreB64').decode('utf-8').rstrip('\n')
soul = pathlib.Path('/opt/data/SOUL.md')
before_bytes = soul.read_bytes()
text = before_bytes.decode('utf-8').replace('\r\n', '\n')
pat = re.compile(r'(^<!-- BEGIN:josh-hermes-shared-core(?: [^>\n]+)? -->\n)(.*?)(\n<!-- END:josh-hermes-shared-core -->$)', re.S | re.M)
matches = list(pat.finditer(text))
assert len(matches) == 1
m = matches[0]
after_text = text[:m.start(2)] + core + text[m.end(2):]
after_bytes = after_text.encode('utf-8')
stage_dir = pathlib.Path('/opt/data/staging/$taskId')
stage_dir.mkdir(parents=True, exist_ok=True)
cand = stage_dir / 'SOUL.md'
cand.write_bytes(after_bytes)
before_sha = hashlib.sha256(before_bytes).hexdigest()
after_sha = hashlib.sha256(after_bytes).hexdigest()
entries = [{'path': 'SOUL.md', 'before': before_sha, 'after': after_sha}]
manifest = stage_dir / 'manifest.json'
manifest.write_text(json.dumps(entries, indent=2), encoding='utf-8')
expect_sha = hashlib.sha256(
    json.dumps(entries, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
).hexdigest()
print(json.dumps({'manifest': str(manifest), 'candidate': str(cand), 'expect_sha': expect_sha, 'candidate_sha': after_sha}))
"@
            $prevErr = $ErrorActionPreference
            $ErrorActionPreference = 'Continue'
            $stageOut = $stagePy | & ssh -o BatchMode=yes -o ConnectTimeout=5 hermes-cloud "/opt/hermes/.venv/bin/python -" 2>&1
            $stageRc = $LASTEXITCODE
            $ErrorActionPreference = $prevErr
            if ($stageRc -eq 0) {
                $metaLine = ($stageOut | ForEach-Object { "$_" } | Where-Object { $_.Trim() -match '^\{.*\}$' } | Select-Object -Last 1)
                if ($metaLine) {
                    $meta = $metaLine | ConvertFrom-Json
                    $words = "Approve live deploy $taskId $($meta.candidate_sha) $($meta.expect_sha)"
                    $prevErr = $ErrorActionPreference
                    $ErrorActionPreference = 'Continue'
                    $depOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $approvePs1 -DeployTask $taskId -Rule -Manifest $meta.manifest -Candidate $meta.candidate -ExpectSha $meta.expect_sha -CandidateSha $meta.candidate_sha -From 'release-rules' -Words $words -Json 2>&1
                    $depRc = $LASTEXITCODE
                    $ErrorActionPreference = $prevErr
                    if ($depRc -eq 0) {
                        $cloudInfo.route = 'approve-cloud-rule'
                        $cloudInfo.task_id = $taskId
                        $cloudInfo.hermes_status = 'deployed-or-verified-pending'
                        $depLine = ($depOut | ForEach-Object { "$_" } | Where-Object { $_.Trim() -match '^\{.*\}$' } | Select-Object -Last 1)
                        if ($depLine) {
                            try {
                                $depJson = $depLine | ConvertFrom-Json
                                $parsedStatus = if ($depJson.result -and $depJson.result.status) { $depJson.result.status } elseif ($depJson.status) { $depJson.status } else { $null }
                                if ($parsedStatus) { $cloudInfo.hermes_status = [string]$parsedStatus }
                                $challenge = if ($depJson.result -and $depJson.result.confirmation_challenge) { $depJson.result.confirmation_challenge } elseif ($depJson.confirmation_challenge) { $depJson.confirmation_challenge } else { $null }
                                if ($challenge) {
                                    $cloudInfo.confirmation_challenge = [string]$challenge
                                    $cloudInfo.next_confirm_command = "powershell -NoProfile -ExecutionPolicy Bypass -File $approvePs1 -ConfirmDeploy $taskId -Rule -ExpectSha $($meta.expect_sha) -CandidateSha $($meta.candidate_sha) -Challenge $challenge -From release-rules -Words `"Confirm live deploy $taskId $($meta.candidate_sha) $($meta.expect_sha)`" -Json"
                                }
                            } catch {
                            }
                        }
                        $hermesSynced = $true
                        # Re-probe live SOUL.md over SSH stdin so stale local cloud-snapshot.json does not cause a false DIFFERS failure.
                        $prevProbeErr = $ErrorActionPreference
                        try {
                            $ErrorActionPreference = 'Continue'
                            $postOut = $probeScript | & ssh -o BatchMode=yes -o ConnectTimeout=5 hermes-cloud "/opt/hermes/.venv/bin/python -" 2>$null
                            if ($LASTEXITCODE -eq 0 -and $postOut) {
                                $postSha = ($postOut | Select-Object -Last 1).Trim()
                                $cloudInfo.live_ssh_sha256 = $postSha
                                $cloudInfo.live_ssh_matches_core = ($postSha -ceq $coreSha)
                                if ($cloudInfo.live_ssh_matches_core) {
                                    $cloudInfo.hermes_status = 'verified-live-ssh'
                                }
                            }
                        } finally {
                            $ErrorActionPreference = $prevProbeErr
                        }
                    }
                }
            }
        }

        if ((Test-Path -LiteralPath $dispatchPs1) -and $hermesSynced) {
            $prevErr = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                $ocPrompt = "Sync OpenClaw Cloud managed rules block (<!-- BEGIN:josh-hermes-shared-core -->..<!-- END:josh-hermes-shared-core -->) to match origin/main SHA $originSha (core SHA-256 $coreSha) using your existing OpenClaw route and report result."
                $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $dispatchPs1 -From 'release-rules' -Session 'rules-sync' -Prompt $ocPrompt -Json -NoFallback 2>&1
                if ($LASTEXITCODE -eq 0) { $cloudInfo.openclaw_triggered = $true }
            } finally {
                $ErrorActionPreference = $prevErr
            }
        }

        if (-not $hermesSynced -and (Test-Path -LiteralPath $syncCloudPs1 -PathType Leaf)) {
            $prevErr = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                $null = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $syncCloudPs1 -Send 2>&1
                $cloudInfo.route = 'sync-cloud-rules-fallback'
                $cloudInfo.hermes_status = if ($LASTEXITCODE -eq 0) { 'sent-confirmed' } else { "send-exit-$LASTEXITCODE" }
            } finally {
                $ErrorActionPreference = $prevErr
            }
        }

        if (Test-Path -LiteralPath $syncCloudPs1 -PathType Leaf) {
            $prevErr = $ErrorActionPreference
            try {
                $ErrorActionPreference = 'Continue'
                $chkOut = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $syncCloudPs1 -Check 2>&1
                $chkRc = $LASTEXITCODE
                $chkText = (($chkOut | ForEach-Object { "$_" }) -join ' ').Trim()
                $cloudInfo.check_output = $chkText
                if ($chkRc -eq 1 -and $chkText -like 'DIFFERS*') {
                    if ($cloudInfo.live_ssh_matches_core) {
                        $cloudInfo.snapshot_stale_after_deploy = $true
                    } else {
                        throw "Cloud readback reported DIFFERS: $chkText"
                    }
                }
            } finally {
                $ErrorActionPreference = $prevErr
            }
        }
        $cloudResult = $cloudInfo
        $stepsRun.Add(@{ step = 'cloud_rollout'; status = 'ok'; route = $cloudInfo.route })
    }

    # Step 4: Run rules-rollout.py and render unified ledger/RULES-LEDGER.md (and optional Notion updates)
    $rolloutPy = Join-Path $tempWorktree 'rules-rollout.py'
    $rolloutJsonTmp = $null
    if (Test-Path -LiteralPath $rolloutPy -PathType Leaf) {
        $rolloutArgs = @('-B', $rolloutPy, '--root', $tempWorktree)
        if ($UpdateNotion) {
            $rolloutArgs += @('--notion-page', $UpdateNotion)
        }
        $rolloutExec = Invoke-CheckedCommand -Label 'rules_rollout' -Exe $pythonExe -CmdArgs $rolloutArgs -WorkDir $tempWorktree
        try {
            $rolloutReport = $rolloutExec.output | ConvertFrom-Json
            $rolloutJsonTmp = Join-Path ([IO.Path]::GetTempPath()) ("rollout-" + [guid]::NewGuid().ToString('N').Substring(0, 8) + ".json")
            [IO.File]::WriteAllText($rolloutJsonTmp, $rolloutExec.output, [Text.UTF8Encoding]::new($false))
        } catch {
            $rolloutReport = $rolloutExec.output
        }
        $stepsRun.Add(@{ step = 'rules_rollout'; status = 'ok'; notion_updated = [bool]$UpdateNotion })
    }

    if (Test-Path -LiteralPath $ledgerPy -PathType Leaf) {
        $renderArgs = @('-B', $ledgerPy, 'render')
        if ($rolloutJsonTmp -and (Test-Path -LiteralPath $rolloutJsonTmp -PathType Leaf)) {
            $renderArgs += @('--rollout-json', $rolloutJsonTmp)
        }
        if ($LedgerNotionPage) {
            $renderArgs += @('--notion-page', $LedgerNotionPage)
        }
        $null = Invoke-CheckedCommand -Label 'rule_ledger_render' -Exe $pythonExe -CmdArgs $renderArgs -WorkDir $tempWorktree
        if ($rolloutJsonTmp -and (Test-Path -LiteralPath $rolloutJsonTmp)) {
            Remove-Item -LiteralPath $rolloutJsonTmp -Force -ErrorAction SilentlyContinue
        }
        $stepsRun.Add(@{ step = 'rule_ledger_render'; status = 'ok'; unified_md = $true; notion_updated = [bool]$LedgerNotionPage })
    }

    # Step 5: Conditional clipboard copy (at most one target per run), Claude @import check & StateFile update
    $coreSha = Get-NormalizedTextSha256Hex -Path $corePath
    $repoDirtyRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('status', '--porcelain')
    $repoBranchRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('rev-parse', '--abbrev-ref', 'HEAD')
    if ($repoDirtyRes.returncode -eq 0 -and [string]::IsNullOrWhiteSpace($repoDirtyRes.output) -and
        $repoBranchRes.returncode -eq 0 -and $repoBranchRes.output -eq 'main') {
        $ffRes = Get-GitOutput -Repo $RepoRoot -GitArgs @('merge', '--ff-only', $originSha)
        $stepsRun.Add(@{ step = 'repo_root_ff_only'; status = $(if ($ffRes.returncode -eq 0) { 'ok' } else { 'skipped' }) })
    }
    $repoCoreSha = Get-NormalizedTextSha256Hex -Path (Join-Path $RepoRoot 'core.md')
    $claudeImportCurrent = ($null -ne $repoCoreSha) -and ($repoCoreSha -ceq $coreSha)
    $claudeImportNote = if ($claudeImportCurrent) {
        'RepoRoot core.md matches released origin/main core.'
    } else {
        "WARNING: $RepoRoot\core.md differs from released origin/main ($originSha) because RepoRoot is dirty or not on main; Claude Code @import continues reading RepoRoot\core.md until merged/checked out."
    }

    $chatPath = Join-Path $tempWorktree 'chat-preferences.md'
    $cursorPath = Join-Path $tempWorktree 'cursor-user-rules.txt'
    $chatSha = Get-FileSha256Hex -Path $chatPath
    $cursorSha = Get-FileSha256Hex -Path $cursorPath
    $prevState = Read-JsonState -Path $StateFile
    $prevChatSha = if ($prevState -and ($prevState.PSObject.Properties.Name -contains 'chat_preferences_sha256')) { $prevState.chat_preferences_sha256 } else { $null }
    $prevCursorSha = if ($prevState -and ($prevState.PSObject.Properties.Name -contains 'cursor_user_rules_sha256')) { $prevState.cursor_user_rules_sha256 } else { $null }
    $chatChanged = ($null -ne $chatSha) -and ($prevChatSha -cne $chatSha)
    $cursorChanged = ($null -ne $cursorSha) -and ($prevCursorSha -cne $cursorSha)

    $savedChatSha = $prevChatSha
    $savedCursorSha = $prevCursorSha
    $clipboardPending = [System.Collections.Generic.List[string]]::new()

    $copyScript = Join-Path $tempWorktree 'copy-manual-rules.ps1'
    if (-not $SkipClipboard -and (Test-Path -LiteralPath $copyScript -PathType Leaf)) {
        if ($ClipboardTarget -eq 'chat') {
            if ($chatChanged) {
                $null = Invoke-CheckedCommand -Label 'copy_manual_chat' -Exe 'powershell.exe' -CmdArgs @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $copyScript, '-Target', 'chat') -WorkDir $tempWorktree
                $clipboardCopied.Add('chat')
                $savedChatSha = $chatSha
            }
            if ($cursorChanged) { $clipboardPending.Add('cursor') }
        } elseif ($ClipboardTarget -eq 'cursor') {
            if ($cursorChanged) {
                $null = Invoke-CheckedCommand -Label 'copy_manual_cursor' -Exe 'powershell.exe' -CmdArgs @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $copyScript, '-Target', 'cursor') -WorkDir $tempWorktree
                $clipboardCopied.Add('cursor')
                $savedCursorSha = $cursorSha
            }
            if ($chatChanged) { $clipboardPending.Add('chat') }
        } else {
            if ($chatChanged) {
                $null = Invoke-CheckedCommand -Label 'copy_manual_chat' -Exe 'powershell.exe' -CmdArgs @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $copyScript, '-Target', 'chat') -WorkDir $tempWorktree
                $clipboardCopied.Add('chat')
                $savedChatSha = $chatSha
                if ($cursorChanged) { $clipboardPending.Add('cursor') }
            } elseif ($cursorChanged) {
                $null = Invoke-CheckedCommand -Label 'copy_manual_cursor' -Exe 'powershell.exe' -CmdArgs @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $copyScript, '-Target', 'cursor') -WorkDir $tempWorktree
                $clipboardCopied.Add('cursor')
                $savedCursorSha = $cursorSha
            }
        }
    } else {
        if ($chatChanged) { $clipboardPending.Add('chat') }
        if ($cursorChanged) { $clipboardPending.Add('cursor') }
    }

    $nextClipboardCommand = if ($clipboardPending.Count -gt 0) {
        $scriptLiteral = $PSCommandPath.Replace("'", "''")
        $repoLiteral = $RepoRoot.Replace("'", "''")
        $stateLiteral = $StateFile.Replace("'", "''")
        "powershell -NoProfile -ExecutionPolicy Bypass -File '$scriptLiteral' -Apply -ExpectedRevision $originSha -ClipboardTarget $($clipboardPending[0]) -RepoRoot '$repoLiteral' -StateFile '$stateLiteral'"
    } else {
        $null
    }

    $newState = [ordered]@{
        released_utc               = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
        origin_main_sha            = $originSha
        core_sha256                = $coreSha
        claude_import_current      = $claudeImportCurrent
        chat_preferences_sha256    = $savedChatSha
        cursor_user_rules_sha256   = $savedCursorSha
        reviewed                   = $Reviewed
        include_cloud              = [bool]$IncludeCloud
        clipboard_copied           = @($clipboardCopied)
        clipboard_pending          = @($clipboardPending)
    }
    Save-JsonState -Path $StateFile -Object $newState
    $stepsRun.Add(@{ step = 'state_saved'; status = 'ok'; clipboard_copied = @($clipboardCopied); clipboard_pending = @($clipboardPending) })

    [pscustomobject]@{
        status                   = 'ok'
        mode                     = 'apply'
        expected_revision        = $originSha
        runtime_verification     = 'target_receipts_required'
        repo_root                = $RepoRoot
        origin_main_sha          = $originSha
        worktree_used            = $tempWorktree
        state_file               = $StateFile
        claude_import_current    = $claudeImportCurrent
        claude_import_note       = $claudeImportNote
        chat_changed             = $chatChanged
        cursor_changed           = $cursorChanged
        clipboard_copied         = @($clipboardCopied)
        clipboard_pending        = @($clipboardPending)
        next_clipboard_command   = $nextClipboardCommand
        cloud                    = $cloudResult
        steps                    = @($stepsRun)
        rollout_report           = $rolloutReport
    } | ConvertTo-Json -Depth 8
    exit 0
} finally {
    if (Test-Path -LiteralPath $tempWorktree) {
        $prevErr = $ErrorActionPreference
        try {
            $ErrorActionPreference = 'Continue'
            & git -C $RepoRoot worktree remove --force $tempWorktree 2>&1 | Out-Null
            if (Test-Path -LiteralPath $tempWorktree) {
                Remove-Item -LiteralPath $tempWorktree -Recurse -Force -ErrorAction SilentlyContinue
            }
            & git -C $RepoRoot worktree prune 2>&1 | Out-Null
        } finally {
            $ErrorActionPreference = $prevErr
        }
    }
}
