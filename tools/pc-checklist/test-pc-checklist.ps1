# Window-side tests: the same shared cases as test_pc_checklist.py, plus script-path containment and a
# syntax check of every script here. No UI is opened, so this runs on Windows and Linux pwsh in CI.
$ErrorActionPreference = 'Stop'
Import-Module (Join-Path $PSScriptRoot 'PcChecklist.psm1') -Force -DisableNameChecking
$failures = New-Object System.Collections.Generic.List[string]
function Assert-That([bool]$Condition, [string]$Message) { if (-not $Condition) { $failures.Add($Message) } }

# Fake key-shaped values are built here, not stored in test-cases.json, so secret scanners don't flag the fixtures.
$casesText = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'test-cases.json') -Raw -Encoding UTF8
$casesText = $casesText.Replace('@@FAKE_HEX@@', '7aab86a7f81f4d7c' + '9e2b11d0a4f5c6e7b8').Replace('@@FAKE_CLI@@', '--api' + '-key hunter2').Replace('@@FAKE_SK1@@', 'sk' + '-proj-abcdefghijklmnopqrstuvwx').Replace('@@FAKE_GH1@@', 'ghp' + '_abcdefghijklmnopqrstuvwxyz0123')
$cases = (ConvertFrom-PcJson $casesText).cases
Assert-That ($cases.Count -ge 75) "expected at least 75 shared cases, got $($cases.Count)"
foreach ($case in $cases) {
  $problems = Get-PcChecklistProblems $case.checklist
  $valid = $problems.Count -eq 0
  Assert-That ($valid -eq [bool]$case.valid) "case '$($case.name)': expected valid=$($case.valid), got problems: $($problems -join '; ')"
}

foreach ($file in Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'examples') -Filter '*.json') {
  $r = Read-PcChecklist $file.FullName
  Assert-That ($r.Problems.Count -eq 0) "example $($file.Name): $($r.Problems -join '; ')"
}
$notChecklist = Read-PcChecklist (Join-Path $PSScriptRoot 'test-cases.json')
Assert-That ($notChecklist.Problems.Count -gt 0) 'a file that is not a checklist must be refused'
$missing = Read-PcChecklist (Join-Path $PSScriptRoot 'no-such-file.json')
Assert-That ($missing.Problems.Count -gt 0) 'a missing file must be refused, not throw'

Assert-That (Test-PcChecklistSecret ('sk' + '-ant-abcdefghijklmnopqrstuvwx')) 'Anthropic-style key must be caught'
Assert-That (-not (Test-PcChecklistSecret 'Paste it into your private Cloud Hermes chat')) 'plain sentence must pass'
# A provider pattern that only sensitive-patterns.json has (not the 3 fallbacks) proves the shared file loaded.
Assert-That (Test-PcChecklistSecret ('xox' + 'b-1234567890-abcdefghijklmnop')) 'shared sensitive-patterns.json must load (Slack token shape)'
$arrayFile = Join-Path ([IO.Path]::GetTempPath()) ('pcl-array-' + [guid]::NewGuid().ToString('N') + '.json')
Set-Content -LiteralPath $arrayFile -Value '[{"version":1,"title":"t","from":"f","steps":[{"title":"x","action":"none"}]}]' -Encoding UTF8
Assert-That ((Read-PcChecklist $arrayFile).Problems.Count -gt 0) 'a top-level JSON array must be refused'
Remove-Item -LiteralPath $arrayFile -ErrorAction SilentlyContinue

$root = Join-Path ([IO.Path]::GetTempPath()) ('pcl-' + [guid]::NewGuid().ToString('N'))
$inside = Resolve-PcScript 'ai-rules:tools/pc-checklist/Show-PcChecklist.ps1' $root
Assert-That ($null -ne $inside -and $inside.StartsWith($root)) "script inside the root must resolve, got '$inside'"
Assert-That ($null -eq (Resolve-PcScript 'ai-rules:../evil.ps1' $root)) 'dotdot must not resolve'
Assert-That ($null -eq (Resolve-PcScript 'ai-rules:a/../../evil.ps1' $root)) 'nested dotdot must not resolve'
Assert-That ($null -eq (Resolve-PcScript 'drive:evil.ps1' $root)) 'unknown root must not resolve'
Assert-That ($null -eq (Resolve-PcScript 'ai-rules:C:/evil.ps1' $root)) 'drive letter must not resolve'

# Windows PowerShell 5.1 ignores -Include with -LiteralPath, so filter by extension instead.
foreach ($ps in (Get-ChildItem -LiteralPath $PSScriptRoot -Recurse -File | Where-Object { $_.Extension -in '.ps1', '.psm1' })) {
  $tokens = $null; $parseErrors = $null
  [void][System.Management.Automation.Language.Parser]::ParseFile($ps.FullName, [ref]$tokens, [ref]$parseErrors)
  Assert-That ($parseErrors.Count -eq 0) "$($ps.Name) does not parse: $($parseErrors -join '; ')"
}

$validate = Join-Path $PSScriptRoot 'Show-PcChecklist.ps1'
$exe = (Get-Process -Id $PID).Path
& $exe -NoProfile -File $validate -ValidateOnly -Path (Join-Path $PSScriptRoot 'examples/first-run.json') | Out-Null
Assert-That ($LASTEXITCODE -eq 0) "-ValidateOnly on a good example exited $LASTEXITCODE"
& $exe -NoProfile -File $validate -ValidateOnly -Path (Join-Path $PSScriptRoot 'test-cases.json') | Out-Null
Assert-That ($LASTEXITCODE -eq 1) "-ValidateOnly on a bad file exited $LASTEXITCODE"

if ($failures.Count) {
  $failures | ForEach-Object { Write-Output "FAIL $_" }
  exit 1
}
Write-Output "OK pc-checklist: $($cases.Count) shared cases, examples, script containment and syntax"
