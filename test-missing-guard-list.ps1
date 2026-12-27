# Exercise the production helper in isolation, without starting a live tripwire or notifier.
$ErrorActionPreference = 'Stop'
$tree = [System.Management.Automation.Language.Parser]::ParseFile(
  (Join-Path $PSScriptRoot 'guard-tripwire.ps1'), [ref]$null, [ref]$null)
foreach ($name in 'Get-Sha','Get-SafeName','Restore-MissingGuardList') {
  $fn = $tree.Find({param($x) $x -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $x.Name -eq $name}, $true)
  if (!$fn) { throw "Missing helper $name" }
  . ([scriptblock]::Create($fn.Extent.Text))
}
function Send-TripAlert { $script:alerts++; return $true }
$alerts = 0
$goodDir = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
[void][IO.Directory]::CreateDirectory($goodDir)
try {
  $gl = Join-Path $goodDir 'guards.json'
  $good = Join-Path $goodDir (Get-SafeName $gl)
  $bytes = [Text.Encoding]::UTF8.GetBytes('[{"Path":"sample","Mode":"file"}]')
  $baseline = @{}
  $state = @{}
  $isControl = $ReportOnly = $false
  function ExpectBlocked {
    $before = $script:alerts
    try { Restore-MissingGuardList $gl } catch {
      if ((Test-Path -LiteralPath $gl) -or $script:alerts -ne ($before + 1)) { throw }
      return
    }
    throw 'Expected a blocked restore'
  }
  ExpectBlocked
  $baseline[$gl] = @{File = Get-Sha $bytes}
  ExpectBlocked
  [IO.File]::WriteAllText($good,'[]')
  ExpectBlocked
  [IO.File]::WriteAllBytes($good,$bytes)
  $ReportOnly = $true; ExpectBlocked; $ReportOnly = $false
  $isControl = $true; ExpectBlocked; $isControl = $false
  $state.pausedUntil = (Get-Date).AddHours(1); ExpectBlocked
  $state.pausedUntil = (Get-Date).AddHours(-1)
  Restore-MissingGuardList $gl
  if ($alerts -ne 7 -or (Get-Sha ([IO.File]::ReadAllBytes($gl))) -ne $baseline[$gl].File) { throw 'Recovery failed' }
  'PASS: six blocked cases and one verified recovery'
} finally { Remove-Item -LiteralPath $goodDir -Recurse -Force }
