# Exercise just the rollout block with a fake Python command and a private temp folder.
$ErrorActionPreference = 'Stop'
$source = Get-Content -Raw -LiteralPath (Join-Path $PSScriptRoot 'daily-rules-check.ps1')
$block = [regex]::Match($source, '(?s)# Refresh RULES-LEDGER.md.*?(?=# BEGIN daily rules phase timing)')
if (-not $block.Success) { throw 'Missing ledger refresh block' }
$run = [scriptblock]::Create($block.Value)
$oldTemp = $env:TEMP
$dir = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
New-Item -ItemType Directory -Path $dir | Out-Null
try {
  $env:TEMP = $dir
  $script:calls = @()
  function python {
    $script:calls += ($args -join ' ')
    $script:LASTEXITCODE = 0
    '{}'
  }
  $CheckOnly = $true
  & $run
  if ($script:calls.Count -or (Get-ChildItem -Force $dir)) { throw 'CheckOnly attempted a ledger refresh' }
  $CheckOnly = $false
  & $run
  if ($script:calls.Count -ne 2 -or $script:calls[0] -notmatch 'rules-rollout.py' -or
      $script:calls[1] -notmatch 'rule_ledger.py render' -or (Get-ChildItem -Force $dir)) {
    throw 'Normal run must collect, render and remove the temporary report'
  }
  'PASS read-only and normal rollout'
} finally {
  $env:TEMP = $oldTemp
  Remove-Item -LiteralPath $dir -Recurse -Force
}
