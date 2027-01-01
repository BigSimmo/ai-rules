// What Face ID may approve, and the words it must ask for. Run: node scripts/admin-broker/test-phone-route.mjs
import assert from 'node:assert/strict';
import { createHash, generateKeyPairSync, randomBytes, sign } from 'node:crypto';
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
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
    'Copy-Item C:\\a\\x.ps1 C:\\b\\x.ps1', 'winget install --id Git.Git', 'Restart-Computer', 'Get-Date\nGet-Service', '& "C:\\Program Files\\App\\a.exe" --status',
    'Start-Process -FilePath "C:\\Windows\\System32\\notepad.exe"']) assert.deepEqual([go(c).ok, go(c).phrase], [true, ''], `${c}: ${go(c).reason}`);
});
t('deletes and protected settings need the exact words too', () => {
  for (const c of ['Remove-Item C:\\Made-up\\a.txt', 'Re`move-Item C:\\x', 'rd C:\\x', 'Unregister-ScheduledTask -TaskName X', 'reg delete HKLM\\Software\\X', 'winget uninstall --id X.Y', '[IO.File]::Delete("C:\\x")', 'robocopy C:\\a C:\\b /MIR'])
    assert.equal(go(c).phrase, 'yes, delete this for good', c);
  assert.equal(go('Enable-NetFirewallRule -DisplayName X').phrase, 'yes, change the firewall on my PC');
  assert.equal(go('"netsh" advfirewall show allprofiles').phrase, 'yes, change the firewall on my PC');
  assert.equal(go('Remove-NetFirewallRule -DisplayName X').phrase, 'yes, change the firewall on my PC and delete this for good');
});
t('disk and boot commands, scripts, other shells and hidden text are turned away', () => {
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
function ask(command, words) {
  const { id, request } = m.createRequest('Get-Date', { by: 'codex', now });
  Object.assign(request, { command, sha256: m.sha256(command), phoneMachine: os.hostname() });
  writeFileSync(path.join(root, 'state', 'requests', `${id}.json`), JSON.stringify(request));
  const { requestSha256 } = m.readRequestFile(id), r = { id, kind: 'admin', requestSha256: m.phoneDigest(requestSha256, words), expiresAt: now + 80000 };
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
  assert.ok(ask(del, 'yes, delete this for good').ok().ok); tick(); assert.deepEqual(ran, [plain, del]);
});
t('the approval system, emergency stop, keys and disks are refused even with a Face ID yes', () => {
  for (const c of ['Remove-Item C:\\ProgramData\\AgentAdminBroker\\owner-passkey.json', 'Remove-Item C:\\x\\ESTOP', 'Get-Content C:\\x\\admin-approval.key', 'Clear-Disk -Number 1'])
    for (const w of ['', 'yes, delete this for good']) assert.equal(ask(c, w).ok().ok, false, c);
  const n = ran.length; tick(); assert.equal(ran.length, n);
});
t('the off switch stops a yes already given', () => {
  const a = ask('Get-Service', ''); assert.ok(a.ok().ok);
  const off = path.join(root, 'state', 'denials', m.PHONE_OFF); writeFileSync(off, '');
  const n = ran.length; tick(); assert.equal(ran.length, n); assert.match(ask('Get-Date', '').ok().reason, /switched off/);
  rmSync(off); assert.ok(ask('Get-Date', '').ok().ok);
});
console.log(`${pass} passed`);
