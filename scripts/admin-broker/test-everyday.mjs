// Only everyday commands run by themselves (Josh, 1 Jan 2027). Run: node scripts/admin-broker/test-everyday.mjs
import assert from 'node:assert/strict';
import { mkdtempSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const tmp = mkdtempSync(path.join(os.tmpdir(), 'admin-everyday-'));
const env = { HERMES_ADMIN_BROKER_DIR: path.join(tmp, 'b'), HERMES_ADMIN_KEY_FILE: path.join(tmp, 'k'), SHARED_GUARD_TEST: '1',
  ADMIN_AUTO_APPROVE: '1', ADMIN_CHAT_APPROVALS: '1', HERMES_ESTOP_PATH: path.join(tmp, 'no-estop') };
Object.assign(process.env, env);
const m = await import('./admin-core.mjs');
const hs = { estopPath: env.HERMES_ESTOP_PATH };
let pass = 0;
const t = (name, fn) => { try { fn(); pass++; console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '\n', e.message); process.exitCode = 1; } };
t('plain look-ups and named restarts are everyday', () => {
  for (const c of ['Get-Date', 'Get-Service -Name Spooler', 'Restart-Service -Name Spooler', 'Start-ScheduledTask -TaskName MyTask',
    'ipconfig /flushdns', 'Get-Process | Sort-Object CPU -Descending | Select-Object -First 5']) assert.equal(m.everydayHold(c), '', c);
});
t('anything else waits', () => {
  for (const c of ['', 'Set-Service -Name Spooler -StartupType Disabled', 'Get-Service $x', 'C:\\t\\a.exe', 'Restart-Service -Name (hostname)',
    'Get-Date; C:\\t\\a.ps1', 'Get-Service -Name a -ComputerName b', 'Restart-Service -Name Sp\u043eoler']) assert.equal(m.everydayHold(c), m.NOT_EVERYDAY, c);
});
t('auto mode leaves a command off the list alone; a different agent can approve it, the filer cannot', () => {
  const ran = []; const exec = c => { ran.push(c); return { code: 0, stdout: '', stderr: '' }; };
  const cmd = 'C:\\tools\\refresh.exe --now';
  const r = m.createRequest(cmd, { by: 'codex', env }); assert.ok(r.ok, r.reason);
  m.runApproved({ key: null, exec, env, hardstopOpts: hs }); assert.deepEqual(ran, []);
  assert.match(m.requestState(r.id, env).state, /second agent/);
  const say = by => m.approveByAgent(r.id, { requestSha256: r.requestSha256, by, where: 'JOSA-1', env });
  assert.equal(say('codex').ok, false);
  const ok = say('claude-cli'); assert.ok(ok.ok, ok.reason);
  m.runApproved({ key: null, exec, env, hardstopOpts: hs }); assert.deepEqual(ran, [cmd]);
});
t('helper files are refused by wildcard, short or split names', () => {
  for (const c of ['Get-Content C:\\ProgramData\\AgentAdm*\\x', 'Get-Content C:\\ProgramData\\AGENTA~1\\x', 'Remove-Item C:\\ProgramData\\*\\owner-pass*'])
    assert.equal(m.checkCommand(c, { hardstopOpts: hs }).ok, false, c);
});
t('the elevated window loads modules only from administrator folders', () => {
  const c = m.elevatedChild('Get-Date', { env: { Path: 'C:\\Users\\x', PSModulePath: 'C:\\Users\\x\\Documents' } });
  assert.ok(!c.env.PSModulePath.includes('Users') && c.env.Path.startsWith('C:\\Windows') && c.command.startsWith('$env:PSModulePath='));
});
console.log(`${pass} passed`);
