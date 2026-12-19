# Josh, 14 Dec 2026 (#313 post-merge review): requests\ is create-only for Josh's account, so a request cannot be swapped
# between `admin.mjs show` and his yes in chat. Applies the real rights from admin-broker-acl.ps1 to NTFS folders and
# drives the real admin-core.mjs through node: a new request is written once and the user-events log appended to, but a
# written request cannot be rewritten, renamed or deleted; approvals\ still takes and updates chat approvals.
# #381 review: a request made elsewhere and moved in keeps its creator's full control, so the folder rights cannot stop
# a swap; the probe shows that, and that the sha256 binding (approve-in-chat --sha256, re-checked by the broker) does.
# Also checks that the installer and the helper parse. Run (Windows PowerShell 5.1 or pwsh):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/admin-broker/test-admin-broker-acl.ps1
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$repo = Split-Path (Split-Path $here -Parent) -Parent
$script:fail = 0
function Check([string]$name, [bool]$ok) { if ($ok) { Write-Host "ok   $name" } else { Write-Host "FAIL $name"; $script:fail++ } }

foreach ($f in 'install-admin-broker.ps1', 'admin-broker-acl.ps1') {
  $tokens = $null; $errs = $null
  [void][Management.Automation.Language.Parser]::ParseFile((Join-Path $here $f), [ref]$tokens, [ref]$errs)
  Check "$f parses" ($errs.Count -eq 0)
}
if ($PSVersionTable.PSEdition -eq 'Core' -and -not $IsWindows) { Write-Host 'skip ACL checks: not Windows'; exit $script:fail }

. (Join-Path $here 'admin-broker-acl.ps1')
$me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$root = Join-Path ([IO.Path]::GetTempPath()) ('admin-broker-acl-' + [guid]::NewGuid().ToString('N'))
$broker = Join-Path $root 'broker'
New-Item -ItemType Directory -Force -Path $broker | Out-Null

# Each state folder gets only the rights under test: no Administrators or SYSTEM entry, so this account (an administrator
# on CI) gets nothing beyond them. The owner's implicit rights (read and change permissions) remain, which never allow
# writing a file's data; they let the clean-up below reset the folders.
function Set-TestRights([string]$name, [string]$rights) {
  $p = Join-Path $broker $name
  New-Item -ItemType Directory -Force -Path $p | Out-Null
  $acl = New-Object Security.AccessControl.DirectorySecurity
  $acl.SetAccessRuleProtection($true, $false)
  if ($rights) { $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($me, $rights, 'ContainerInherit,ObjectInherit', 'None', 'Allow'))) }
  else { Add-RequesterRules -Acl $acl -Identity $me -Name $name }
  Set-Acl -LiteralPath $p -AclObject $acl
}

$probe = Join-Path $root 'probe.mjs'
Set-Content -LiteralPath $probe -Encoding ascii -Value @'
import { readFileSync, writeFileSync, unlinkSync, renameSync, existsSync, mkdirSync } from 'node:fs';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
const m = await import(pathToFileURL(path.join(process.argv[2], 'scripts', 'admin-broker', 'admin-core.mjs')).href);
const env = process.env;
const req = path.join(env.HERMES_ADMIN_BROKER_DIR, 'requests');
let fail = 0;
const check = (name, ok) => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}`); if (!ok) fail++; };
const refused = fn => { try { fn(); return false; } catch (e) { return e.code === 'EPERM' || e.code === 'EACCES'; } };
const a = m.createRequest('Restart-Service -Name Spooler', { reason: 'acl test', by: 'test', env });
check('a new request file can be written (create-only folder)', a.ok === true);
const b = m.createRequest('Get-Service -Name Spooler', { reason: 'acl test', by: 'test', env });
check('a second request can be written', b.ok === true);
const logFile = path.join(req, 'user-events.log.jsonl');
const lines = existsSync(logFile) ? readFileSync(logFile, 'utf8').trim().split('\n').length : 0;
check('the user-events log is created and appended to', lines === 2);
const file = path.join(req, `${a.id}.json`);
check('the request reads back', m.readRequest(a.id, env)?.command === 'Restart-Service -Name Spooler');
const swapped = JSON.stringify({ ...m.readRequest(a.id, env), command: 'Get-Process', sha256: m.sha256('Get-Process') });
check('a written request cannot be rewritten', refused(() => writeFileSync(file, swapped)));
check('a written request cannot be deleted', refused(() => unlinkSync(file)));
check('a written request cannot be renamed away', refused(() => renameSync(file, path.join(req, 'gone.json'))));
check('another request cannot be renamed over it', refused(() => renameSync(path.join(req, `${b.id}.json`), file)));
check('the request is unchanged', m.readRequest(a.id, env)?.command === 'Restart-Service -Name Spooler');
const shownA = m.readRequestFile(a.id, env).requestSha256;
check('approve-in-chat without --sha256 is refused', m.approveInChat(a.id, { quote: 'yes', where: 'acl test', env }).ok === false);
const y1 = m.approveInChat(a.id, { requestSha256: shownA, quote: 'yes', where: 'acl test', by: 'second-agent', env });
check('approve-in-chat still writes the approval', y1.ok === true);
const y2 = m.approveInChat(a.id, { requestSha256: shownA, quote: 'yes again', where: 'acl test', by: 'second-agent', env });
check('approve-in-chat can still rewrite its approval (approvals\\ unchanged)', y2.ok === true);
// Moved in from elsewhere: NTFS keeps the file's own ACL, so it can be rewritten after show and after approval.
const outside = path.join(process.argv[3], 'outside');
mkdirSync(outside, { recursive: true });
const moveIn = (id, command) => {
  const src = path.join(outside, `${id}.json`);
  writeFileSync(src, JSON.stringify({ id, command, sha256: m.sha256(command), reason: 'moved', by: 'x', created: new Date().toISOString() }, null, 2));
  renameSync(src, path.join(req, `${id}.json`));
};
const rewrite = (id, extra) => { try { const f = path.join(req, `${id}.json`); writeFileSync(f, JSON.stringify({ ...JSON.parse(readFileSync(f, 'utf8')), ...extra })); return true; } catch { return false; } };
moveIn('deadbeef', 'Get-Service -Name Spooler');
const shownM = m.readRequestFile('deadbeef', env).requestSha256;
check('a moved-in request can still be rewritten (why the hash binding is needed)', rewrite('deadbeef', { command: 'Stop-Computer', sha256: m.sha256('Stop-Computer') }));
check('approve-in-chat refuses the moved-in request rewritten after show', m.approveInChat('deadbeef', { requestSha256: shownM, quote: 'yes', where: 'acl test', env }).ok === false);
moveIn('feedface', 'Get-Service -Name Spooler');
const okM = m.approveInChat('feedface', { requestSha256: m.readRequestFile('feedface', env).requestSha256, quote: 'yes', where: 'acl test', by: 'second-agent', env });
check('approve-in-chat takes a moved-in request with its shown sha256', okM.ok === true);
rewrite('feedface', { reason: 'swapped after approval' });
const ranCmds = [];
const out = m.runApproved({ key: null, exec: c => { ranCmds.push(c); return { code: 0, stdout: '', stderr: '' }; }, env, hardstopOpts: { estopPath: env.HERMES_ESTOP_PATH } });
const hit = out.find(o => o.id === 'feedface');
check('the broker refuses a request changed after approval', hit?.ran === false && /request file changed after approval/.test(hit.reason));
check('the changed request did not run', !ranCmds.includes('Get-Service -Name Spooler'));
process.exit(fail ? 1 : 0);
'@

try {
  Set-TestRights 'requests' ''
  Set-TestRights 'approvals' ''
  Set-TestRights 'denials' ''
  Set-TestRights 'used' 'ReadAndExecute'      # admin-only in the installer; read-only here
  Set-TestRights 'results' 'ReadAndExecute'   # so the log falls back to requests\user-events.log.jsonl, as on the PC
  $env:SHARED_GUARD_TEST = '1'
  $env:HERMES_ADMIN_BROKER_DIR = $broker
  $env:HERMES_ESTOP_PATH = Join-Path $root 'no-estop'
  $env:ADMIN_CHAT_APPROVALS = '1'
  & node $probe $repo $root
  Check 'node probe' ($LASTEXITCODE -eq 0)
} finally {
  foreach ($d in Get-ChildItem -LiteralPath $broker -Directory -ErrorAction SilentlyContinue) {
    try {
      $acl = New-Object Security.AccessControl.DirectorySecurity
      $acl.SetAccessRuleProtection($true, $false)
      $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule($me, 'FullControl', 'ContainerInherit,ObjectInherit', 'None', 'Allow')))
      Set-Acl -LiteralPath $d.FullName -AclObject $acl
    } catch { Write-Host "note: could not reset $($d.FullName): $($_.Exception.Message)" }
  }
  Remove-Item -LiteralPath $root -Recurse -Force -ErrorAction SilentlyContinue
}
if ($script:fail) { Write-Host "$($script:fail) check(s) failed"; exit 1 }
Write-Host 'all admin broker ACL checks passed'
