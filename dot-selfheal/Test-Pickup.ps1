param([string]$Path = "$PSScriptRoot/dot-selfheal.ps1")
$ErrorActionPreference = 'Stop'
$WarnHours = 4
# Load pure functions only. Never run the watcher, network probes or notifier.
$errors = $null
$tree = [System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $Path).Path,[ref]$null,[ref]$errors)
if ($errors) { throw $errors[0] }
$tree.FindAll({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
  $n.Name -in @('Get-Branch','Get-Message','Get-PickupState','Test-Expiring','Get-DiagnosticBranch','Get-AssignmentState')},$true) |
  ForEach-Object { . ([scriptblock]::Create($_.Extent.Text)) }
$count = 0
foreach ($status in 'idle','running','error') {
  foreach ($value in $true,$false,$null,'false',1) {
    $b = [pscustomobject]@{status='connected'; ready=$true; refresh=$true; subHoursLeft=23; missedPickup=$value}
    $s = [pscustomobject]@{agentStatus=$status; binding=$b}
    $miss = $value -is [bool] -and $value
    $expected = if ($miss -or $status -eq 'error') { 'error' } else { 'ok' }
    if ((Get-Branch $s) -ne $expected) { throw "branch $status $value" }
    if ($value -isnot [bool] -and (Get-PickupState $s) -ne 'unverified') { throw 'unknown evidence' }
    if (((Get-Message error $s) -match 'expired without acceptance') -ne $miss) { throw 'incorrect message' }
    $b.subHoursLeft = 0.5
    if ($expected -eq 'ok' -and (Get-Branch $s) -ne 'expiring') { throw 'expiry' }
    $b.ready = $false
    if ((Get-Branch $s) -ne 'unsub') { throw 'subscription' }
    $b.refresh = $false
    if ((Get-Branch $s) -ne 'gone') { throw 'binding' }
    $count++
  }
}
if ((Get-PickupState $null) -ne 'unverified') { throw 'no state' }
foreach ($case in @(
  @('offered',$false,$false,'awaiting-acceptance'),
  @('accepted',$true,$false,'accepted-unfinished'),
  @('settled',$true,$false,'settled'),
  @('fenced',$true,$false,'fenced-after-acceptance'),
  @('fenced',$false,$true,'missed-pickup'),
  @('fenced',$false,$false,'unverified'),
  @('settled',$false,$false,'unverified'),
  @('settled','false',$false,'unverified'),
  @('unknown',$true,$false,'unverified')
)) {
  $b = [pscustomobject]@{offerStatus=$case[0]; offerAccepted=$case[1]; missedPickup=$case[2]}
  if ((Get-AssignmentState ([pscustomobject]@{binding=$b})) -ne $case[3]) { throw "assignment $case" }
  $count++
}
"PASS $count cases, PowerShell $($PSVersionTable.PSVersion)"
