<#
.SYNOPSIS
  Josh's one-sitting approval of ai-rules pull requests (rules-approval gate, plan Amendment 12).

.DESCRIPTION
  1. Lists open pull requests whose rules-approval check failed on their current head.
  2. Shows each one (number, title, head, changed files) and asks once.
  3. For each, creates the SSH-signed annotated tag rules-decision/pr-<N>-<first 12 of head SHA>
     on the exact head with your configured SSH signing key (1Password SSH agent: one unlock,
     then 1Password normally keeps this app authorised for the session), verifies it locally
     against rules-approval-signers on origin/main, and pushes it with a plain push.
  4. Re-triggers the check: re-runs the failed run, or, when the run started before the current
     signers file reached main (a re-run would reuse that old base), closes and reopens the PR.

  Safety:
  - Never reads, prints or copies key material. It only checks that git is set to sign with SSH
    (gpg.format=ssh) and that a signing key setting exists (by name, not value).
  - Refuses to sign while origin/main's rules-approval-signers lists no josh-rules-approval key:
    rules-decision tags cannot be updated or deleted, so a tag that cannot verify would be wasted.
  - Verifies each tag locally before pushing; a tag that fails verification is deleted locally
    and never pushed.
  - Never merges, never enables auto-merge, never edits signers, rulesets or branches.

.PARAMETER DryRun
  List what would be signed and how each check would be re-triggered. Changes nothing.

.PARAMETER Pr
  Only these PR numbers (default: every open PR whose rules-approval check failed).

.PARAMETER Yes
  Skip the single confirmation prompt.

.EXAMPLE
  powershell -NoProfile -File C:\Users\joshs\ai-rules\scripts\sign-rules-decisions.ps1 -DryRun
  powershell -NoProfile -File C:\Users\joshs\ai-rules\scripts\sign-rules-decisions.ps1
  powershell -NoProfile -File C:\Users\joshs\ai-rules\scripts\sign-rules-decisions.ps1 -Pr 205,208
#>
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string[]]$Pr,
    [switch]$Yes,
    [string]$Repo = 'BigSimmo/ai-rules',
    [string]$RepoPath = 'C:\Users\joshs\ai-rules'
)
$ErrorActionPreference = 'Continue'  # native-command exit codes are checked explicitly (PS 5.1 safe)

Write-Host 'RETIRED (Josh, 9 Dec 2026: "I don''t want a signature"): the signed rules-approval tag is no longer required to merge ai-rules pull requests. This script does nothing.' -ForegroundColor Yellow
exit 0
$Principal = 'josh-rules-approval'
$CheckName = 'rules-approval'
# Accept -Pr 205,208 from both -Command and -File (where the list arrives as one string).
$PrList = @($Pr | ForEach-Object { $_ -split '[,\s]+' } | Where-Object { $_ } | ForEach-Object { [int]$_ })

function Fail($msg) { Write-Host "STOP: $msg" -ForegroundColor Red; exit 1 }
# Not named 'Git': PowerShell names are case-insensitive, so a function called Git would call itself.
$GitExe = (Get-Command git -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source
function RepoGit { & $GitExe -C $RepoPath @args }

foreach ($tool in 'git', 'gh') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { Fail "$tool is not on PATH" }
}
& gh auth status *> $null
if ($LASTEXITCODE -ne 0) { Fail 'gh is not signed in (run: gh auth login)' }
if (-not (Test-Path (Join-Path $RepoPath '.git'))) { Fail "$RepoPath is not a git checkout" }

# Signing setup: names only, never values.
$format = (RepoGit config --get gpg.format)
$keyNames = @(RepoGit config --name-only --get-regexp '^user\.signingkey$')
if (-not $DryRun) {
    if ($format -ne 'ssh') { Fail 'git gpg.format is not ssh (1Password: Settings > Developer > configure Git commit signing)' }
    if ($keyNames.Count -eq 0) { Fail 'git user.signingkey is not set (1Password: Settings > Developer > configure Git commit signing)' }
}

RepoGit fetch --quiet --no-tags origin main
if ($LASTEXITCODE -ne 0) { Fail 'git fetch origin main failed' }

# Trusted signers come from origin/main, exactly as the CI gate reads them from the base branch.
$signersText = (RepoGit show 'origin/main:rules-approval-signers') -join "`n"
$keyLines = @($signersText -split "`n" | Where-Object { $_.Trim() -and -not $_.TrimStart().StartsWith('#') })
$signersReady = ($keyLines.Count -gt 0) -and (@($keyLines | Where-Object { ($_ -split '\s+')[0] -ne $Principal }).Count -eq 0)
$signersFile = Join-Path ([IO.Path]::GetTempPath()) ("rules-signers-" + [guid]::NewGuid() + '.txt')
[IO.File]::WriteAllText($signersFile, $signersText + "`n")
$signersSince = (& gh api "repos/$Repo/commits?path=rules-approval-signers&sha=main&per_page=1" --jq '.[0].commit.committer.date')
$signersSinceDate = [datetime]::Parse($signersSince).ToUniversalTime()

# Open PRs and their failing rules-approval check.
$prs = & gh pr list -R $Repo --state open --limit 100 --json number,title,headRefOid,isDraft | ConvertFrom-Json
$todo = @()
foreach ($p in $prs) {
    if ($PrList.Count -and ($PrList -notcontains [int]$p.number)) { continue }
    $checks = & gh pr checks $p.number -R $Repo --json name,state,link 2>$null | ConvertFrom-Json
    $gate = @($checks | Where-Object { $_.name -eq $CheckName }) | Select-Object -First 1
    if (-not $gate -or $gate.state -ne 'FAILURE') { continue }
    $sha = $p.headRefOid
    $tag = "rules-decision/pr-$($p.number)-$($sha.Substring(0,12))"
    $runId = if ($gate.link -match '/actions/runs/(\d+)') { $Matches[1] } else { $null }
    $runStarted = if ($runId) { [datetime]::Parse((& gh api "repos/$Repo/actions/runs/$runId" --jq '.created_at')).ToUniversalTime() } else { [datetime]::MinValue }
    # Always reopen: a re-run reuses the original event's base, which may predate the current signers
    # file even when timestamps suggest otherwise, so a fresh pull_request_target event is the safe route.
    $retrigger = 'reopen'
    $exists = [bool](RepoGit ls-remote --tags origin "refs/tags/$tag")
    $files = @(& gh pr diff $p.number -R $Repo --name-only)
    $todo += [pscustomobject]@{ Number = $p.number; Title = $p.title; Sha = $sha; Tag = $tag; RunId = $runId;
                                Retrigger = $retrigger; TagExists = $exists; Files = $files; Draft = $p.isDraft }
}

if ($todo.Count -eq 0) { Write-Host 'Nothing to sign: no open PR has a failing rules-approval check.'; exit 0 }

Write-Host ''
Write-Host "Pull requests waiting for your signed approval ($Repo):" -ForegroundColor Cyan
foreach ($t in $todo) {
    $state = if ($t.TagExists) { 'tag already pushed; will only re-trigger' } else { 'will sign' }
    $draft = if ($t.Draft) { ' [draft]' } else { '' }
    Write-Host ("  #{0}{1}  {2}" -f $t.Number, $draft, $t.Title)
    Write-Host ("      head {0}  tag {1}" -f $t.Sha, $t.Tag)
    Write-Host ("      {0}; check re-trigger: {1}; files: {2}" -f $state, $t.Retrigger, ($t.Files -join ', '))
}
Write-Host ''
if (-not $signersReady) {
    Write-Host "origin/main's rules-approval-signers has no $Principal key yet, so no tag can verify." -ForegroundColor Yellow
    Write-Host 'Add your approval public key to main first (see the PR that added this script).' -ForegroundColor Yellow
    if (-not $DryRun) { Remove-Item $signersFile -ErrorAction SilentlyContinue; exit 1 }
}
if ($DryRun) { Write-Host 'Dry run: nothing signed, pushed or re-run.'; Remove-Item $signersFile -ErrorAction SilentlyContinue; exit 0 }

if (-not $Yes) {
    $answer = Read-Host ("Sign and push {0} approval tag(s) for the heads above? Type yes to continue" -f @($todo | Where-Object { -not $_.TagExists }).Count)
    if ($answer -ne 'yes') { Write-Host 'Cancelled. Nothing changed.'; Remove-Item $signersFile -ErrorAction SilentlyContinue; exit 0 }
}

$failed = 0
foreach ($t in $todo) {
    Write-Host "#$($t.Number): " -NoNewline
    if (-not $t.TagExists) {
        RepoGit fetch --quiet --no-tags origin "pull/$($t.Number)/head"
        if ($LASTEXITCODE -ne 0) { Write-Host 'could not fetch the head; skipped' -ForegroundColor Red; $failed++; continue }
        $current = (& gh pr view $t.Number -R $Repo --json headRefOid --jq '.headRefOid')
        if ($current -ne $t.Sha) { Write-Host "head moved to $current since listing; skipped (run again)" -ForegroundColor Yellow; $failed++; continue }
        # Reuse a tag left by an earlier run whose push failed; it is verified again below.
        RepoGit rev-parse -q --verify "refs/tags/$($t.Tag)" *> $null
        if ($LASTEXITCODE -ne 0) { RepoGit -c gpg.format=ssh tag -s -m "approve PR $($t.Number) at $($t.Sha)" $t.Tag $t.Sha }
        if ($LASTEXITCODE -ne 0) { Write-Host 'signing failed or was cancelled; skipped' -ForegroundColor Red; $failed++; continue }
        $verify = (RepoGit -c gpg.format=ssh -c "gpg.ssh.allowedSignersFile=$signersFile" verify-tag --raw $t.Tag 2>&1) -join "`n"
        if ($LASTEXITCODE -ne 0 -or $verify -notmatch [regex]::Escape($Principal)) {
            RepoGit tag -d $t.Tag *> $null
            Write-Host "tag did not verify against origin/main's signers (is 1Password signing with your approval key?); deleted locally, not pushed" -ForegroundColor Red
            $failed++; continue
        }
        RepoGit push origin "refs/tags/$($t.Tag)"
        if ($LASTEXITCODE -ne 0) { Write-Host 'push failed' -ForegroundColor Red; $failed++; continue }
        Write-Host "signed and pushed $($t.Tag); " -NoNewline
    }
    if ($t.Retrigger -eq 'rerun') {
        & gh run rerun $t.RunId -R $Repo --failed *> $null
        if ($LASTEXITCODE -eq 0) { Write-Host 're-ran the check' -ForegroundColor Green } else { Write-Host "re-run failed; re-run it from the PR's Checks tab" -ForegroundColor Yellow }
    } else {
        & gh pr close $t.Number -R $Repo *> $null
        & gh pr reopen $t.Number -R $Repo *> $null
        if ($LASTEXITCODE -eq 0) { Write-Host 'closed and reopened the PR to re-run the check on the current base' -ForegroundColor Green }
        else { Write-Host "reopen failed; reopen PR #$($t.Number) by hand" -ForegroundColor Red; $failed++ }
    }
}
Remove-Item $signersFile -ErrorAction SilentlyContinue
Write-Host ''
Write-Host 'Done. Nothing was merged and auto-merge was not touched. Check each PR, then merge with a merge commit yourself.'
if ($failed) { exit 1 }
