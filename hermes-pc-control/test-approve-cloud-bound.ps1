# Wrapper checks for approve-cloud.ps1 -ApproveChange. No key is read and nothing is signed or sent:
# every case is refused before signing. Run: powershell -NoProfile -File test-approve-cloud-bound.ps1
$ErrorActionPreference = 'Stop'
$script = Join-Path $PSScriptRoot 'approve-cloud.ps1'
$fail = 0
function Check([string]$name, [scriptblock]$run, [string]$expect) {
  $out = (& $run | Out-String).Trim()
  if ($out -match $expect) { "PASS  $name" } else { "FAIL  $name -> $out"; $script:fail++ }
}
$common = @{ ApproveChange = 'PLAN-TEST-1'; RunId = 'run_1'; RequestId = 'req_1'; Generation = 1; Manifest = 'missing.json';
             Words = 'Yes'; SaidIn = 'Claude app'; SaidAt = (Get-Date).ToString('yyyy-MM-ddTHH:mm:ss+08:00'); From = 'test-agent'; Json = $true }
$env:SSH_CONNECTION = '100.1.2.3 1 100.4.5.6 22'
try { Check 'refused inside an incoming SSH session' { & $script @common } 'refused_incoming_ssh_session' }
finally { Remove-Item Env:SSH_CONNECTION -ErrorAction SilentlyContinue }
$noSaid = $common.Clone(); $noSaid.SaidIn = ''; $noSaid.Manifest = ''; $noSaid.BundleDir = $PSScriptRoot
Check 'routes to -ApproveChange, not -RunId (no -Choice error)' { & $script @common } '^(?!.*Choice).*"ok":false'
Check 'missing manifest file refused' { & $script @common } 'missing.json|No such file|cannot find'
Check 'empty -SaidIn refused' { & $script @noSaid } 'said_in is required'
if ($fail) { "$fail failed"; exit 1 } else { 'all passed' }
