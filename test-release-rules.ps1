<#
.SYNOPSIS
    Regression tests for release-rules.ps1 strictly on temporary fixtures.
#>
param([string]$ScratchBase = [IO.Path]::GetTempPath())

$ErrorActionPreference = 'Stop'
$releaseScript = Join-Path $PSScriptRoot 'release-rules.ps1'
$caseRoot = Join-Path ([IO.Path]::GetFullPath($ScratchBase)) ('release-rules-test-' + [guid]::NewGuid().ToString('N').Substring(0, 10))
New-Item -ItemType Directory -Force -Path $caseRoot | Out-Null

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

function Invoke-Git {
    param([string]$Cwd, [string[]]$GitArgs)
    $prevErr = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $out = & git -C $Cwd @GitArgs 2>&1
        $rc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevErr
    }
    if ($rc -ne 0) {
        throw "git $($GitArgs -join ' ') failed in $Cwd (rc=$rc): $($out -join ' ')"
    }
    return (($out | ForEach-Object { "$_" }) -join "`n").Trim()
}

function Run-Release {
    param([string[]]$ScriptArgs)
    $prevErr = $ErrorActionPreference
    try {
        $ErrorActionPreference = 'Continue'
        $raw = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $releaseScript @ScriptArgs 2>&1
        $rc = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prevErr
    }
    $text = (($raw | ForEach-Object { "$_" }) -join "`n").Trim()
    $parsed = $null
    try { $parsed = $text | ConvertFrom-Json -ErrorAction Stop } catch { }
    [pscustomobject]@{
        returncode = $rc
        raw        = $text
        json       = $parsed
    }
}

try {
    $bareRemote = Join-Path $caseRoot 'origin.git'
    $mainRepo = Join-Path $caseRoot 'ai-rules-main'
    $stateFile = Join-Path $caseRoot 'state\last-rules-release.json'
    $logFile = Join-Path $caseRoot 'release-events.log'
    $clipboardLog = Join-Path $caseRoot 'clipboard-calls.log'
    $cloudLog = Join-Path $caseRoot 'cloud-calls.log'
    $spyDir = Join-Path $caseRoot 'cloud-spies'

    New-Item -ItemType Directory -Force -Path $bareRemote, $mainRepo, $spyDir | Out-Null
    $null = Invoke-Git -C $bareRemote -GitArgs @('init', '--bare', '--initial-branch=main')
    $null = Invoke-Git -C $caseRoot -GitArgs @('clone', $bareRemote, 'ai-rules-main')
    $null = Invoke-Git -C $mainRepo -GitArgs @('checkout', '-b', 'main')
    $null = Invoke-Git -C $mainRepo -GitArgs @('config', 'user.email', 'test@example.invalid')
    $null = Invoke-Git -C $mainRepo -GitArgs @('config', 'user.name', 'Release Test')

    # Populate minimal fixture scripts in origin/main that prove clean-worktree execution without touching live state/clipboard.
    $syncPy = @"
import os, pathlib, sys
root = pathlib.Path(__file__).resolve().parent
core = (root / 'core.md').read_text(encoding='utf-8').strip()
watch_dir = os.environ.get('RULES_WATCH_PROPOSALS', '')
with open(r'$($logFile.Replace('\','\\'))', 'a', encoding='utf-8') as fh:
    fh.write(f'sync:{core}|watch:{watch_dir}\n')
print('sync ok')
"@
    $okPy = @'
import sys
print('{"status":"ok","entries":1,"matrix_valid":true,"matrix_entries":1,"permissions_md":{"draft_only_confirmed":true},"errors":[]}')
'@
    $rolloutPy = @"
import argparse, json, pathlib
p = argparse.ArgumentParser()
p.add_argument('--root', type=pathlib.Path)
p.add_argument('--notion-page')
args = p.parse_args()
core = (args.root / 'core.md').read_text(encoding='utf-8').strip()
print(json.dumps({'status': 'ok', 'core_seen': core}))
"@
    $copyPs1 = @"
param([string]`$Target = 'chat')
Add-Content -LiteralPath '$clipboardLog' -Value `$Target -Encoding UTF8
Write-Output "Mock copied `$Target"
"@

    [IO.File]::WriteAllText((Join-Path $mainRepo 'core.md'), "CLEAN_ORIGIN_CORE_V1`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'chat-preferences.md'), "``````text`nChat V1`n```````n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'cursor-user-rules.txt'), "Cursor V1`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'sync_delivery.py'), $syncPy, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'generate-public-rules.py'), "print('pub ok')`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'repository_rule_targets.py'), "print('repos ok')`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'refresh-manifest.py'), "print('manifest ok')`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'rule_ledger.py'), $okPy, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'audit-permissions.py'), $okPy, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'rules-rollout.py'), $rolloutPy, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'copy-manual-rules.ps1'), $copyPs1, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'sync-cloud-rules.ps1'), @"
param([switch]`$Send, [switch]`$Check)
Add-Content -LiteralPath '$cloudLog' -Value "tracked helper invoked"
exit 91
"@, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'sync-cloud-fast.ps1'), @"
param([switch]`$Rules, [switch]`$Apply, [switch]`$Fallback, [switch]`$Json, [string]`$ApproveWords = '')
if (`$ApproveWords) { throw 'auto-approval must never be passed' }
Add-Content -LiteralPath '$cloudLog' -Value "sync-cloud-fast:Rules=`$([bool]`$Rules)|Apply=`$([bool]`$Apply)|Fallback=`$([bool]`$Fallback)|Json=`$([bool]`$Json)"
Write-Output '{"ok":true,"mode":"rules-apply","pending_actions":[{"id":"appr-1"}]}'
"@, [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $spyDir 'ssh.cmd'), "@echo off`r`necho transport invoked>>`"$cloudLog`"`r`nexit /b 91`r`n", [Text.UTF8Encoding]::new($false))

    $null = Invoke-Git -C $mainRepo -GitArgs @('add', '.')
    $null = Invoke-Git -C $mainRepo -GitArgs @('commit', '-m', 'Initial clean release fixture v1')
    $null = Invoke-Git -C $mainRepo -GitArgs @('push', '-u', 'origin', 'main')
    $commitV1 = Invoke-Git -C $mainRepo -GitArgs @('rev-parse', 'HEAD')

    # Dirty the main checkout intentionally: -Apply MUST ignore dirty main checkout and use clean origin/main.
    [IO.File]::WriteAllText((Join-Path $mainRepo 'core.md'), "DIRTY_MAIN_CHECKOUT_SHOULD_NOT_LEAK`n", [Text.UTF8Encoding]::new($false))
    [IO.File]::WriteAllText((Join-Path $mainRepo 'untracked-dirty.txt'), "dirty\n", [Text.UTF8Encoding]::new($false))

    # 1. Default -DryRun test: detects dirty main checkout, writes nothing
    $dry = Run-Release @('-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    Assert-Check 'dry-run exits 0' ($dry.returncode -eq 0) $dry.raw
    Assert-Check 'dry-run mode and dirty detection' ($dry.json.mode -eq 'dry-run' -and $dry.json.main_checkout_dirty -eq $true -and $dry.json.chat_changed -eq $true) $dry.raw
    Assert-Check 'dry-run writes no state or clipboard' (-not (Test-Path -LiteralPath $stateFile) -and -not (Test-Path -LiteralPath $clipboardLog)) 'unexpected write'

    $priorPath = $env:PATH
    try {
        $env:PATH = "$spyDir;$priorPath"
        $cloudDry = Run-Release @('-DryRun', '-IncludeCloud', '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    } finally {
        $env:PATH = $priorPath
    }
    Assert-Check 'include-cloud dry run plans sync-cloud-fast without writing or calling transport' (
        $cloudDry.returncode -eq 0 -and
        $cloudDry.json.mode -eq 'dry-run' -and
        $cloudDry.json.include_cloud -eq $true -and
        (($cloudDry.json.planned_steps -join "`n") -match 'sync-cloud-fast\.ps1 -Rules -Apply -Fallback -Json') -and
        -not (Test-Path -LiteralPath $cloudLog) -and -not (Test-Path -LiteralPath $stateFile)
    ) $cloudDry.raw

    # 2. Mutually exclusive modes & invalid rollback rejected
    $badMode = Run-Release @('-DryRun', '-Apply', '-RepoRoot', $mainRepo)
    Assert-Check 'mutually exclusive flags rejected' ($badMode.returncode -eq 2) $badMode.raw

    $missingRevision = Run-Release @('-Apply', '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    Assert-Check 'apply requires a full approved revision before any release writes' (
        $missingRevision.returncode -eq 2 -and $missingRevision.raw -match 'ExpectedRevision' -and
        -not (Test-Path -LiteralPath $stateFile) -and -not (Test-Path -LiteralPath $logFile)
    ) $missingRevision.raw
    $shortRevision = Run-Release @('-Apply', '-ExpectedRevision', $commitV1.Substring(0, 8), '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    Assert-Check 'apply rejects abbreviated revisions before any release writes' (
        $shortRevision.returncode -eq 2 -and $shortRevision.raw -match 'ExpectedRevision' -and
        -not (Test-Path -LiteralPath $stateFile) -and -not (Test-Path -LiteralPath $logFile)
    ) $shortRevision.raw

    # 3. -Apply clean-worktree isolation + persistent RULES_WATCH_PROPOSALS + non-overwriting clipboard + Claude @import warning
    $apply1 = Run-Release @('-Apply', '-ExpectedRevision', $commitV1, '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    Assert-Check 'apply1 exits 0' ($apply1.returncode -eq 0) $apply1.raw
    Assert-Check 'apply1 uses clean origin/main not dirty checkout' (
        $apply1.json.mode -eq 'apply' -and
        $apply1.json.origin_main_sha -eq $commitV1 -and
        $apply1.json.expected_revision -eq $commitV1 -and
        $apply1.json.runtime_verification -eq 'target_receipts_required' -and
        $null -eq $apply1.json.cloud -and
        $apply1.json.rollout_report.core_seen -eq 'CLEAN_ORIGIN_CORE_V1' -and
        $apply1.json.claude_import_current -eq $false -and
        ($apply1.json.claude_import_note -match 'WARNING') -and
        -not (Test-Path -LiteralPath $apply1.json.worktree_used)
    ) $apply1.raw
    $syncSeen = (Get-Content -LiteralPath $logFile -Raw)
    $expectedWatch = (Join-Path $mainRepo 'proposals')
    Assert-Check 'apply1 sync never saw dirty checkout and persisted RULES_WATCH_PROPOSALS' (
        ($syncSeen -match 'sync:CLEAN_ORIGIN_CORE_V1') -and
        ($syncSeen -notmatch 'DIRTY_MAIN_CHECKOUT') -and
        ($syncSeen.Contains("watch:$expectedWatch"))
    ) $syncSeen
    $clip1 = @(Get-Content -LiteralPath $clipboardLog)
    Assert-Check 'apply1 copies only chat first (no clobber) and marks cursor pending' (
        (($clip1 -join ',') -eq 'chat') -and
        (($apply1.json.clipboard_copied -join ',') -eq 'chat') -and
        (($apply1.json.clipboard_pending -join ',') -eq 'cursor') -and
        ($apply1.json.next_clipboard_command -match "-ExpectedRevision $commitV1 -ClipboardTarget cursor") -and
        ([string]$apply1.json.next_clipboard_command).Contains("-RepoRoot '$mainRepo'") -and
        ([string]$apply1.json.next_clipboard_command).Contains("-StateFile '$stateFile'")
    ) ($apply1.raw + ' | clip=' + ($clip1 -join ','))
    Assert-Check 'dirty checkout files untouched after apply1' (
        ([IO.File]::ReadAllText((Join-Path $mainRepo 'core.md')) -match 'DIRTY_MAIN_CHECKOUT') -and
        (Test-Path -LiteralPath (Join-Path $mainRepo 'untracked-dirty.txt'))
    ) 'dirty checkout altered'

    # 3b. Second -Apply copies pending cursor without touching chat
    Remove-Item -LiteralPath $clipboardLog -Force
    $applyCursor = Run-Release @('-Apply', '-ExpectedRevision', $commitV1, '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    $clipCursor = @(Get-Content -LiteralPath $clipboardLog)
    Assert-Check 'applyCursor copies pending cursor cleanly' (
        $applyCursor.returncode -eq 0 -and
        $applyCursor.json.chat_changed -eq $false -and
        $applyCursor.json.cursor_changed -eq $true -and
        (($clipCursor -join ',') -eq 'cursor') -and
        (@($applyCursor.json.clipboard_pending).Count -eq 0)
    ) ($applyCursor.raw + ' | clip=' + ($clipCursor -join ','))

    # 4. Next -Apply with unchanged manual hashes skips clipboard
    Remove-Item -LiteralPath $clipboardLog -Force
    $apply2 = Run-Release @('-Apply', '-ExpectedRevision', $commitV1, '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    Assert-Check 'apply2 exits 0 and skips unchanged clipboard' (
        $apply2.returncode -eq 0 -and
        $apply2.json.chat_changed -eq $false -and
        $apply2.json.cursor_changed -eq $false -and
        @($apply2.json.clipboard_copied).Count -eq 0 -and
        -not (Test-Path -LiteralPath $clipboardLog)
    ) $apply2.raw

    # 5. Update ONLY chat-preferences.md in origin/main (via separate clean clone so mainRepo stays dirty!)
    $pushClone = Join-Path $caseRoot 'push-clone'
    $null = Invoke-Git -C $caseRoot -GitArgs @('clone', $bareRemote, 'push-clone')
    $null = Invoke-Git -C $pushClone -GitArgs @('config', 'user.email', 'test@example.invalid')
    $null = Invoke-Git -C $pushClone -GitArgs @('config', 'user.name', 'Release Test')
    [IO.File]::WriteAllText((Join-Path $pushClone 'chat-preferences.md'), "``````text`nChat V2`n```````n", [Text.UTF8Encoding]::new($false))
    $null = Invoke-Git -C $pushClone -GitArgs @('add', 'chat-preferences.md')
    $null = Invoke-Git -C $pushClone -GitArgs @('commit', '-m', 'Update chat preferences v2')
    $null = Invoke-Git -C $pushClone -GitArgs @('push', 'origin', 'main')
    $commitV2 = Invoke-Git -C $pushClone -GitArgs @('rev-parse', 'HEAD')

    $beforeStale = @($logFile, $stateFile) | ForEach-Object { [Convert]::ToBase64String([IO.File]::ReadAllBytes($_)) }
    $staleApply = Run-Release @('-Apply', '-ExpectedRevision', $commitV1, '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    $afterStale = @($logFile, $stateFile) | ForEach-Object { [Convert]::ToBase64String([IO.File]::ReadAllBytes($_)) }
    Assert-Check 'remote advance rejects stale approval before sync, clipboard or state writes' (
        $staleApply.returncode -eq 3 -and $staleApply.raw -match 'does not match approved revision' -and
        ($beforeStale -join ',') -eq ($afterStale -join ',') -and -not (Test-Path -LiteralPath $clipboardLog)
    ) $staleApply.raw

    # With -SkipClipboard: skips clipboard AND keeps chat pending (does not mark it copied!)
    $applySkip = Run-Release @('-Apply', '-ExpectedRevision', $commitV2, '-SkipClipboard', '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    Assert-Check 'apply with -SkipClipboard skips clipboard and keeps chat pending' (
        $applySkip.returncode -eq 0 -and
        $applySkip.json.chat_changed -eq $true -and
        @($applySkip.json.clipboard_copied).Count -eq 0 -and
        (($applySkip.json.clipboard_pending -join ',') -eq 'chat') -and
        -not (Test-Path -LiteralPath $clipboardLog)
    ) $applySkip.raw

    # Update cursor-user-rules.txt in origin/main and run -Apply -ClipboardTarget cursor
    [IO.File]::WriteAllText((Join-Path $pushClone 'cursor-user-rules.txt'), "Cursor V2`n", [Text.UTF8Encoding]::new($false))
    $null = Invoke-Git -C $pushClone -GitArgs @('add', 'cursor-user-rules.txt')
    $null = Invoke-Git -C $pushClone -GitArgs @('commit', '-m', 'Update cursor rules v2')
    $null = Invoke-Git -C $pushClone -GitArgs @('push', 'origin', 'main')
    $commitV3 = Invoke-Git -C $pushClone -GitArgs @('rev-parse', 'HEAD')

    $apply3 = Run-Release @('-Apply', '-ExpectedRevision', $commitV3, '-ClipboardTarget', 'cursor', '-RepoRoot', $mainRepo, '-StateFile', $stateFile)
    $clip3 = @(Get-Content -LiteralPath $clipboardLog)
    Assert-Check 'apply3 with -ClipboardTarget cursor copies only cursor and keeps chat pending' (
        $apply3.returncode -eq 0 -and
        $apply3.json.origin_main_sha -eq $commitV3 -and
        $apply3.json.chat_changed -eq $true -and
        $apply3.json.cursor_changed -eq $true -and
        (($clip3 -join ',') -eq 'cursor') -and
        (($apply3.json.clipboard_pending -join ',') -eq 'chat')
    ) ($apply3.raw + ' | clip=' + ($clip3 -join ','))

    # 5b. Clean main checkout fast-forwards automatically so claude_import_current becomes true
    $applyClean = Run-Release @('-Apply', '-ExpectedRevision', $commitV3, '-SkipClipboard', '-RepoRoot', $pushClone, '-StateFile', (Join-Path $caseRoot 'state\clean-state.json'))
    Assert-Check 'clean main checkout fast-forwards for Claude @import' (
        $applyClean.returncode -eq 0 -and
        $applyClean.json.claude_import_current -eq $true
    ) $applyClean.raw

    # 5b2. -Apply -IncludeCloud without the owner switch must refuse and touch nothing
    $cloudRefuseState = Join-Path $caseRoot 'state\cloud-refuse-state.json'
    $cloudRefuse = Run-Release @('-Apply', '-ExpectedRevision', $commitV3, '-IncludeCloud', '-SkipClipboard', '-RepoRoot', $pushClone, '-StateFile', $cloudRefuseState)
    Assert-Check '-Apply -IncludeCloud refuses without -OwnerApprovedCloud and never calls cloud or writes state' (
        $cloudRefuse.returncode -eq 2 -and
        $cloudRefuse.raw -match 'separate explicit owner OK' -and
        -not (Test-Path -LiteralPath $cloudLog) -and -not (Test-Path -LiteralPath $cloudRefuseState)
    ) $cloudRefuse.raw

    # 5c. -Apply -IncludeCloud -OwnerApprovedCloud safely invokes sync-cloud-fast.ps1 -Rules -Apply -Fallback -Json (never auto-approving)
    $applyCloud = Run-Release @('-Apply', '-ExpectedRevision', $commitV3, '-IncludeCloud', '-OwnerApprovedCloud', '-SkipClipboard', '-RepoRoot', $pushClone, '-StateFile', (Join-Path $caseRoot 'state\cloud-state.json'))
    $cloudSeen = if (Test-Path -LiteralPath $cloudLog) { Get-Content -LiteralPath $cloudLog -Raw } else { '' }
    Assert-Check 'apply with -IncludeCloud invokes sync-cloud-fast safely without auto-approval' (
        $applyCloud.returncode -eq 0 -and
        $applyCloud.json.include_cloud -eq $true -and
        $applyCloud.json.cloud.ok -eq $true -and
        $applyCloud.json.cloud.mode -eq 'rules-apply' -and
        ($cloudSeen -match 'sync-cloud-fast:Rules=True\|Apply=True\|Fallback=True\|Json=True') -and
        ($cloudSeen -notmatch 'tracked helper invoked')
    ) ($applyCloud.raw + ' | cloudLog=' + $cloudSeen)

    # 6. -Rollback preview test (valid commit & invalid commit)
    $rb = Run-Release @('-Rollback', $commitV2.Substring(0, 10), '-RepoRoot', $mainRepo)
    Assert-Check 'rollback preview resolves commit and never force-pushes main' (
        $rb.returncode -eq 0 -and
        $rb.json.mode -eq 'rollback-preview' -and
        $rb.json.target_commit -eq $commitV2 -and
        $rb.json.force_push_main -eq $false -and
        (($rb.json.preview_commands -join "`n") -match 'git .* revert --no-edit')
    ) $rb.raw

    $rbBad = Run-Release @('-Rollback', 'deadbeefcafe', '-RepoRoot', $mainRepo)
    Assert-Check 'rollback rejects nonexistent commit' ($rbBad.returncode -eq 2) $rbBad.raw

    # 7. Local release has no embedded legacy Cloud write or auto-approval path.
    $relText = [IO.File]::ReadAllText($releaseScript, [Text.Encoding]::UTF8)
    Assert-Check 'release-rules contains no embedded legacy Cloud write or auto-approval path' (
        $relText -notmatch '(approve-cloud\.ps1|dispatch-cloud\.ps1|sync-cloud-rules\.ps1|Approve live deploy|Confirm live deploy|Get-Command ssh|-ApproveWords|--approve-words)'
    ) 'local release still contains an embedded Cloud writer or auto-approval'
    [pscustomobject]@{
        Passed              = $passed
        Failed              = $failed.Count
        FailedCases         = @($failed)
        RealClipboardChanged = $false
    } | ConvertTo-Json -Depth 4
    if ($failed.Count -gt 0) {
        throw "test-release-rules.ps1 had $($failed.Count) failure(s)."
    }
} finally {
    $resolved = [IO.Path]::GetFullPath($caseRoot)
    $basePrefix = [IO.Path]::GetFullPath($ScratchBase).TrimEnd('\') + '\'
    if ($resolved.StartsWith($basePrefix, [StringComparison]::OrdinalIgnoreCase) -and
        -not (Get-Item -LiteralPath $resolved).Attributes.HasFlag([IO.FileAttributes]::ReparsePoint)) {
        Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction SilentlyContinue
    }
}
