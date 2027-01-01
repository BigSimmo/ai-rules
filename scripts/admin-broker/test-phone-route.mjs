// What Face ID may approve, and the words it must ask for. Run: node scripts/admin-broker/test-phone-route.mjs
import assert from 'node:assert/strict';
import { createHash, generateKeyPairSync, randomBytes, sign } from 'node:crypto';
import { copyFileSync, existsSync, mkdirSync, mkdtempSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
const here = path.dirname(fileURLToPath(import.meta.url)), root = path.join(mkdtempSync(path.join(os.tmpdir(), 'phone-route-')), 'AgentAdminBroker');
mkdirSync(path.join(root, 'scripts', 'admin-broker'), { recursive: true });
copyFileSync(path.join(here, '..', '..', 'hardstops.mjs'), path.join(root, 'hardstops.mjs'));
for (const f of ['admin-core.mjs', 'passkey.mjs', 'admin-audit.mjs', 'owner-record.mjs']) copyFileSync(path.join(here, f), path.join(root, 'scripts', 'admin-broker', f));
const at = f => import(pathToFileURL(path.join(root, 'scripts', 'admin-broker', f)).href);
const m = await at('admin-core.mjs'), { passkeyDesk } = await at('passkey.mjs');
const hs = { estopPath: path.join(root, 'no-estop') };
let pass = 0;
const t = (name, fn) => { try { fn(); pass++; console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '\n', e.message); process.exitCode = 1; } };
const go = c => m.phoneRoute(c);
t('ordinary commands need only Face ID', () => {
  for (const c of ['Get-Date', 'Set-Service -Name Spooler -StartupType Manual', 'Stop-Process -Name notepad', 'New-Item -ItemType Directory -Path C:\\Made-up',
    'Copy-Item C:\\a\\x.ps1 C:\\b\\x.ps1', 'Restart-Computer', 'Get-Date\nGet-Service', 'Get-Process | Sort-Object CPU -Descending | Select-Object -First 5', 'ipconfig /all', 'schtasks /change /tn "Made up" /disable',
    'Set-ItemProperty -Path HKLM:\\SOFTWARE\\MadeUp -Name A -Value 1', 'sc.exe config MadeUp start= auto', 'C:\\Windows\\System32\\sfc.exe /scannow', 'Stop-Process -Name node', 'Stop-Service -Name "Made up" -Confirm:$false', 'Get-Service a, "b c"; Get-Date']) assert.deepEqual([go(c).ok, go(c).phrase], [true, ''], `${c}: ${go(c).reason}`);
});
t('deletes and protected settings need the exact words too', () => {
  for (const c of ['Remove-Item C:\\Made-up\\a.txt', 'remove-item "C:\\x y"', 'Unregister-ScheduledTask -TaskName X', 'reg delete HKLM\\Software\\X', 'net share X /delete', 'robocopy C:\\a C:\\b /MIR'])
    assert.equal(go(c).phrase, 'yes, delete this for good', c);
  assert.equal(go('Enable-NetFirewallRule -DisplayName X').phrase, 'yes, change the firewall on my PC');
  assert.equal(go('netsh advfirewall show allprofiles').phrase, 'yes, change the firewall on my PC');
  assert.equal(go('Remove-NetFirewallRule -DisplayName X').phrase, 'yes, change the firewall on my PC and delete this for good');
});
t('disk and boot commands, scripts, other shells and hidden text are turned away', () => {
  // Shells and programs by any spelling, including their real Windows or Program Files path.
  const ps = 'C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe';
  for (const c of [`& "${ps}" -Command Get-Date`, `${ps} -File x`, 'C:\\Windows\\System32\\cmd.exe /c dir', '& "C:\\Windows\\System32\\cmd.exe" /c dir', 'C:\\Windows\\System32\\wsl.exe ls', '& "C:\\Program Files\\nodejs\\node.exe" -e 1',
    '& "C:\\Program Files\\App\\a.exe" --status', 'C:\\Windows\\System32\\rundll32.exe x,y', 'C:\\Windows\\System32\\msiexec.exe /i C:\\a.msi', 'mshta x', 'winget install --id X.Y', 'Start-Process notepad', 'Start-Process -FilePath "C:\\Windows\\System32\\notepad.exe"',
    'Invoke-Command -ScriptBlock { Get-Date }', 'Invoke-CimMethod -ClassName Win32_Process', 'Import-Module x', 'sc stop Spooler', 'sc.exe config X binPath= C:\\a.exe', 'sc.exe create X binPath= C:\\a.exe', 'schtasks /create /tn X /tr cmd', 'schtasks /change /tn X /tr cmd',
    'Start-ScheduledTask -TaskName X', 'Enable-ScheduledTask -TaskName X', 'schtasks /run /tn X', 'schtasks /change /tn X /enable', 'schtasks /change /tn X /tr y /disable', 'schtasks /change /tn X /disable /ru z', 'netsh exec C:\\a.txt', 'netsh -f C:\\a.txt', 'netsh add helper C:\\a.dll', 'reg import C:\\a.reg', 'reg add HKLM\\X /v a /d "powershell -c x"', 'Set-ItemProperty -Path HKLM:\\X -Name Run -Value C:\\a.exe', 'New-Item -Path Function:\\ipconfig -Value x; ipconfig', 'New-Item "Alias:\\x" -Value y', 'Set-Content Env:\\Path C:\\evil',
    'Get-Date | ForEach-Object { x }', 'Get-Date > C:\\x', 'Get-Date # x', '<#\nGet-Date\n#>', 'Write-Output "$(x)"', 'Write-Output (x)', 'Get-Service @x', '[IO.File]::Delete("C:\\x")', 'rd C:\\x', 'Re`move-Item C:\\x', 'Get-Date |', 'Get-Service -Computer x', 'Get-Service -Com:x', 'reg query \\\\x\\HKLM\\y',
    "reg add HKLM\\X /d 'a\" /f \"b'", 'robocopy "C:\\a b\\" C:\\c', 'tailscale status', 'Rename-Item C:\\Example {Example}', '', 'Get-Date"x"', 'Invoke-Thing'])
    assert.equal(go(c).ok, false, c);
  for (const c of ['Clear-Disk -Number 1', 'format D: /q', 'bcdedit /set x y', 'C:\\t\\a.ps1', '& "C:\\My Tools\\a.ps1"', '. .\\a.ps1', '.\\a.exe', 'C:\\Users\\x\\a.exe', '& $x', '& "C:\\Windows\\..\\Users\\a.exe"',
    'Start-Process C:\\Users\\x\\a.exe', 'Start-Process -FilePath D:\\a.exe', 'powershell -Command Get-Date', 'cmd /c dir', 'python -c 1', 'Get-Date; wsl ls', 'power`shell -c x', ' Get-Date', 'Get-Date\n\n\nx', `Get-Date${' '.repeat(40)}; x`,
    'Get-D\u0430te', `Write-Output ${'a'.repeat(1600)}`]) assert.equal(go(c).ok, false, c);
});
// The whole route, with a made-up key, in an installed-style copy.
const now = Date.now(), origin = 'https://approval.invalid', hash = b => createHash('sha256').update(b).digest();
const { privateKey, publicKey } = generateKeyPairSync('ec', { namedCurve: 'prime256v1' });
const pin = { origin, id: randomBytes(32).toString('base64url'), spki: publicKey.export({ type: 'spki', format: 'der' }).toString('base64url') };
writeFileSync(path.join(root, 'owner-passkey.json'), JSON.stringify(pin)); writeFileSync(path.join(root, 'chat-approvals.on'), 'x');
const ran = [], tick = () => m.runApproved({ now, hardstopOpts: hs, exec: c => { ran.push(c); return { code: 0 }; } });
function ask(command, words, warnings = m.phoneRoute(command).warnings) {
  const { id, request } = m.createRequest('Get-Date', { by: 'codex', now });
  Object.assign(request, { command, sha256: m.sha256(command), phoneMachine: os.hostname() });
  writeFileSync(path.join(root, 'state', 'requests', `${id}.json`), JSON.stringify(request));
  const { requestSha256 } = m.readRequestFile(id), r = { id, kind: 'admin', requestSha256: m.phoneDigest(requestSha256, { phrase: words, warnings }), expiresAt: now + 80000 };
  const desk = passkeyDesk(origin, pin, () => now), o = desk.start(r), auth = Buffer.concat([hash(o.rpId), Buffer.from([5, 0, 0, 0, 0])]);
  const client = Buffer.from(JSON.stringify({ type: 'webauthn.get', origin, challenge: o.challenge, crossOrigin: false })), b = x => x.toString('base64url');
  const record = desk.finish(r, { id: pin.id, clientDataJSON: b(client), authenticatorData: b(auth), signature: b(sign('sha256', Buffer.concat([auth, hash(client)]), privateKey)) });
  return { id, ok: () => m.approveByRecord(id, { by: 'josh face id', record, requestSha256, now }) };
}
t('a yes runs that command once; without the right words a delete never runs', () => {
  const plain = 'Set-Service -Name MadeUp -StartupType Manual', del = 'Remove-Item C:\\Made-up\\a.txt';
  const a = ask(plain, ''); tick(); assert.deepEqual(ran, [], 'nothing before the yes, and no automatic or agent yes');
  assert.equal(m.approveByAgent(a.id, { requestSha256: m.readRequestFile(a.id).requestSha256, by: 'other', where: 'x', now }).ok && (tick(), ran.length), 0);
  const fresh = ask(plain, ''); assert.ok(fresh.ok().ok); tick(); tick(); assert.deepEqual(ran, [plain]);
  for (const w of ['', 'yes', 'yes, change the firewall on my PC']) assert.equal(ask(del, w).ok().ok, false, w);
  for (const w of [[], ['Nothing to worry about.']]) assert.equal(ask(del, 'yes, delete this for good', w).ok().ok, false, 'other warnings than the PC worked out');
  assert.ok(ask(del, 'yes, delete this for good').ok().ok); tick(); assert.deepEqual(ran, [plain, del]);
});
t('the approval system, emergency stop, keys and disks are refused even with a Face ID yes', () => {
  for (const c of ['Remove-Item C:\\ProgramData\\AgentAdminBroker\\owner-passkey.json', 'Remove-Item C:\\x\\ESTOP', 'Get-Content C:\\x\\admin-approval.key', 'Clear-Disk -Number 1'])
    for (const w of ['', 'yes, delete this for good']) assert.equal(ask(c, w).ok().ok, false, c);
  const n = ran.length; tick(); assert.equal(ran.length, n);
});
t('the off switch stops a yes already given', () => {
  const a = ask('Get-Service', ''); assert.ok(a.ok().ok);
  const off = path.join(root, 'state', 'denials', m.PHONE_OFF), lock = path.join(root, 'state', 'used', m.PHONE_OFF);
  assert.deepEqual(m.turnPhoneOff(), { off: true, locked: false, started: [] });
  const n = ran.length; tick(); assert.equal(ran.length, n); assert.match(ask('Get-Date', '').ok().reason, /switched off/);
  assert.equal(m.phoneOffState().locked, true); rmSync(off); assert.match(ask('Get-Date', '').ok().reason, /switched off/, 'moving the first file away changes nothing');
  rmSync(lock); assert.ok(ask('Get-Date', '').ok().ok);
});
// One approval at a time: the broker takes one each run, in name order, so one left from before could be the one that runs.
const clear = () => { for (const d of ['approvals', 'requests']) for (const f of readdirSync(path.join(root, 'state', d))) rmSync(path.join(root, 'state', d, f)); };
t('the off switch during a launch: either it stops it, or it says that one had started', () => {
  const off = path.join(root, 'state', 'denials', m.PHONE_OFF), lock = path.join(root, 'state', 'used', m.PHONE_OFF), on = () => { rmSync(off, { force: true }); rmSync(lock, { force: true }); };
  // hardstopOpts is read by the last command check, after the claim, and the clock by each approval check: both are moments inside the launch.
  const during = (at, seen = {}) => { clear(); const a = ask('Get-Service', ''); assert.ok(a.ok().ok); let n = 0, launched = false;
    m.runApproved({ clock: () => { if (++n === at) seen.state = m.turnPhoneOff(); return now; }, hardstopOpts: hs, exec: () => { launched = true; if (!seen.state) seen.state = m.turnPhoneOff(); return { code: 0 }; } });
    const r = { launched, listed: seen.state.started.includes(a.id) }; on(); return r; };
  let stopped = 0;
  for (let at = 1; at <= 8; at++) { const r = during(at); assert.ok(!r.launched || r.listed, `moment ${at}`); if (!r.launched) stopped++; }
  assert.ok(stopped >= 2); assert.deepEqual(during(99), { launched: true, listed: true });
});
t('a yes picked up just after its 15 seconds waits for renewal instead of being lost', () => {
  clear(); const a = ask('Get-Service', ''); assert.ok(a.ok().ok); const n = ran.length;
  m.runApproved({ now: now + 16000, hardstopOpts: hs, exec: c => { ran.push(c); return { code: 0 }; } }); assert.equal(ran.length, n); assert.equal(m.readResult(a.id), null);
  assert.ok(a.ok().ok); tick(); assert.equal(ran.length, n + 1);
  // The lease ends between the first check and the last one: the claim is given back, nothing runs, and a renewal still works.
  clear(); const c = ask('Get-Service', ''); assert.ok(c.ok().ok); const used = path.join(root, 'state', 'used', c.id);
  m.runApproved({ clock: () => existsSync(used) ? now + 16000 : now, hardstopOpts: hs, exec: x => { ran.push(x); return { code: 0 }; } });
  assert.equal(ran.length, n + 1); assert.equal(m.readResult(c.id), null); assert.equal(existsSync(used), false); assert.ok(c.ok().ok); tick(); tick(); assert.equal(ran.length, n + 2);
  const b = ask('Get-Service', ''); assert.ok(b.ok().ok); m.runApproved({ now: now + 90000, hardstopOpts: hs, exec: c => { ran.push(c); return { code: 0 }; } });
  assert.equal(ran.length, n + 2); assert.equal(m.readResult(b.id).ran, false, 'once the signature is over it is closed');
});
console.log(`${pass} passed`);
