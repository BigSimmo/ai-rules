param(
    [Parameter(Mandatory=$true)][string]$PythonPath,
    [Parameter(Mandatory=$true)][string]$ExpectedPolicySha256
)
$ErrorActionPreference='Stop'
$nativeRoot='C:\Users\joshs\.codex\supermemory'
$livePolicy=Join-Path $nativeRoot 'pilot-privacy-policy.cjs'
$globalPolicy=Join-Path $nativeRoot 'privacy-policy.cjs'
$globalBefore=(Get-FileHash -LiteralPath $globalPolicy -Algorithm SHA256).Hash
$globalInspector=Join-Path $nativeRoot 'native-process-mode.py'
$globalInspectorBefore=(Get-FileHash -LiteralPath $globalInspector -Algorithm SHA256).Hash
$pilotInspector=Join-Path $nativeRoot 'pilot-native-process-mode.py'
if ($PythonPath.Replace('\','/') -notmatch '^C:/Program Files/WindowsApps/OpenAI\.CodexPrimaryRuntime\.[^/]+/dependencies/python/python\.exe$' -or !(Test-Path -LiteralPath $PythonPath -PathType Leaf)) { throw 'Use the current Python path returned by Codex load_workspace_dependencies.' }
if(Test-Path -LiteralPath $livePolicy) {
    if ((Get-FileHash -LiteralPath $livePolicy -Algorithm SHA256).Hash -ine $ExpectedPolicySha256) { throw 'Installed pilot policy changed. Review the source before applying.' }
} elseif($ExpectedPolicySha256 -ne 'absent') { throw 'Confirm the missing pilot policy explicitly with ExpectedPolicySha256 absent.' }
foreach($hook in @('session-start.js','recall.js','flush.js','mcp-proxy.js','recall-approve.js')) {
    $hookText=[IO.File]::ReadAllText((Join-Path $nativeRoot $hook))
    if(!$hookText.Contains('privacy-policy.cjs') -or !$hookText.Contains('localPrivacy.isPrivateSession')) { throw 'Existing client privacy integration changed. Review the client patch before applying.' }
}
foreach($name in @('privacy-policy.cjs','native-process-mode.py')) { if(!(Test-Path -LiteralPath (Join-Path $PSScriptRoot $name) -PathType Leaf)) { throw 'Repair source incomplete.' } }
$backupRoot=Join-Path 'C:\Users\joshs\Backups\claude-work\codex-native-mode-20261121' (Get-Date -Format 'yyyyMMdd-HHmmss')
New-Item -ItemType Directory -Path $backupRoot -Force | Out-Null
foreach($name in @('pilot-privacy-policy.cjs','pilot-native-process-mode.py','native-runtime.json')) { $live=Join-Path $nativeRoot $name; if(Test-Path -LiteralPath $live) { Copy-Item -LiteralPath $live -Destination (Join-Path $backupRoot $name) } }
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'native-process-mode.py') -Destination $pilotInspector
$config=@{selectedBy='codex-app.load_workspace_dependencies';python=$PythonPath.Replace('\','/') } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $nativeRoot 'native-runtime.json'),$config,[Text.UTF8Encoding]::new($false))
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'privacy-policy.cjs') -Destination $livePolicy
if((Get-FileHash -LiteralPath $livePolicy -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'privacy-policy.cjs') -Algorithm SHA256).Hash) { throw 'Policy copy verification failed.' }
if((Get-FileHash -LiteralPath $globalPolicy -Algorithm SHA256).Hash -ne $globalBefore) { throw 'Global policy changed during pilot installation; inspect concurrent work.' }
if((Get-FileHash -LiteralPath $pilotInspector -Algorithm SHA256).Hash -ne (Get-FileHash -LiteralPath (Join-Path $PSScriptRoot 'native-process-mode.py') -Algorithm SHA256).Hash) { throw 'Pilot inspector copy verification failed.' }
if((Get-FileHash -LiteralPath $globalInspector -Algorithm SHA256).Hash -ne $globalInspectorBefore) { throw 'Global inspector changed during pilot installation; inspect concurrent work.' }
Write-Output 'Installed pilot-only guard and runtime pointer. Global policy and inspector preserved. Run the ordinary/private acceptance checks before claiming remote lookup works.'
