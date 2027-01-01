// JOSA-1142 (plan F2): the admin broker takes owner approval for a non-routine request only as a signed v2 record.
// Run: node scripts/admin-broker/test-owner-record.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHmac, generateKeyPairSync, sign } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const tmp = mkdtempSync(path.join(os.tmpdir(), 'owner-record-'));
const keysFile = path.join(tmp, 'pubkeys.json');
const base = { HERMES_ADMIN_BROKER_DIR: path.join(tmp, 'broker'), HERMES_ADMIN_KEY_FILE: path.join(tmp, 'k'), SHARED_GUARD_TEST: '1',
  ADMIN_CHAT_APPROVALS: '1', OWNER_APPROVAL_PUBKEYS_PATH: keysFile };
Object.assign(process.env, base, { HERMES_ESTOP_PATH: path.join(tmp, 'no-estop') });
const m = await import('./admin-core.mjs');
const v = await import('./owner-record.mjs');
const env = { ...base };
let pass = 0;
const t = (name, fn) => { try { fn(); pass++; console.log('ok  ', name); } catch (e) { console.log('FAIL', name, '\n', e.message); process.exitCode = 1; } };

// Test-only keys, made at run time and never stored. The Python-made fixture has its own throwaway public key.
const mk = () => { const { publicKey, privateKey } = generateKeyPairSync('ed25519'); return { privateKey, raw: publicKey.export({ format: 'der', type: 'spki' }).subarray(-32).toString('base64') }; };
const owner = mk(), stranger = mk();
writeFileSync(keysFile, JSON.stringify({ 'owner-key': owner.raw }));
const NOW = Date.now();
const iso = ms => new Date(ms).toISOString();
t('ordinary uses of resume and re-enable are not owner-only; agents, stops and unknown names still are', () => {
  const cases = JSON.parse(readFileSync(path.join(here, '..', '..', 'fixtures', 'owner_only_resume.json'), 'utf8'));
  for (const c of cases.ordinary) assert.equal(v.ownerOnlyV2(c.texts, c.idents), false, JSON.stringify(c));
  for (const c of cases.owner_only) assert.equal(v.ownerOnlyV2(c.texts, c.idents), true, JSON.stringify(c));
});
const HELD = 'Set-NetFirewallProfile -All -Enabled False';     // on the hold list: not routine
const ROUTINE = 'Restart-Service -Name Spooler';
let n = 0;
const file = (command, by = 'codex') => { const r = m.createRequest(command, { by, env: { ...env, HERMES_ADMIN_BROKER_DIR: path.join(tmp, 'broker') } }); assert.ok(r.ok, r.reason); return r; };
const sign2 = (rec, key = owner.privateKey) => { const body = { ...rec }; delete body.sig; return { ...body, sig: sign(null, v.canonicalV2(body), key).toString('base64') }; };
const shown = q => `${m.ASK_INTRO}\nAsked by codex\n${q.command}\n${m.replyLine(q.command)}`;
const cardAsk = q => `${m.ASK_INTRO}\n${q.command}`;
const issue = (r, over = {}, key) => {
  const q = m.adminApprovalRequest(r.request, r.requestSha256);
  return sign2({ v: 1, id: `rec-${++n}`, kind: 'typed', claude_msg_id: `msg-${n}`, said_at: iso(NOW - 60_000), issued_at: iso(NOW - 50_000),
    expires_at: iso(NOW + 10 * 60_000), scope: { targets: [q.target], steps: [q.step] }, risk: 'low', key_id: 'owner-key',
    words: m.approvalPhrase(r.request.command) || 'yes, run it', question: shown(r.request), taken_by: 'owner-channel', ...over }, key);
};
const byRecord = (r, rec, o = {}) => m.approveByRecord(r.id, { requestSha256: r.requestSha256, record: rec, by: 'second-agent', env, ...o });
const refused = (res, re) => { assert.equal(res.ok, false, 'should be refused'); if (re) assert.match(res.reason, re); };

t('an unsigned chat quote alone is refused for a non-routine (held) request', () => {
  const r = file(HELD);
  refused(m.approveInChat(r.id, { requestSha256: r.requestSha256, quote: 'yes', where: 'chat', by: 'second-agent', env }), /unsigned chat quote/);
});
t('a hand-written chat approval file for a held request is refused at run time', () => {
  const r = file('Set-MpPreference -DisableRealtimeMonitoring $true');
  writeFileSync(path.join(base.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`), JSON.stringify({ id: r.id, sha256: r.request.sha256, request_sha256: r.requestSha256,
    expires: Date.now() + 60_000, kind: 'chat', quote: 'yes', where: 'x' }));
  const out = m.runApproved({ key: null, exec: () => assert.fail('must not run'), env, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id);
  assert.equal(out.ran, false);
  assert.match(out.reason, /unsigned chat quote/);
});
t('the old quote path still works for a routine request', () => {
  const r = file(ROUTINE);
  assert.ok(m.approveInChat(r.id, { requestSha256: r.requestSha256, quote: 'yes', where: 'chat', by: 'second-agent', env }).ok);
});
t('a valid signed record approves a held request, and it runs once', () => {
  const r = file(HELD);
  assert.ok(byRecord(r, issue(r)).ok);
  // The broker runs one command per pass, and an earlier test left a routine request approved; directory order
  // decides which runs first. Keep passing until this request has run, then check it ran once and never again.
  const ran = [];
  const pass1 = () => m.runApproved({ key: null, exec: c => { ran.push(c); return { code: 0, stdout: '', stderr: '' }; }, env, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id);
  let out;
  for (let i = 0; i < 5 && !out; i++) out = pass1();
  assert.ok(out, 'held request never ran');
  assert.equal(out.ran, true);
  assert.equal(ran.filter(c => c === HELD).length, 1);
  assert.equal(pass1(), undefined, 'a used approval must not run again');
});
t('a valid card record (yes, matching question) approves a routine-class request; a card for a held (hard-line) request is refused', () => {
  const r = file(ROUTINE);
  const q = m.adminApprovalRequest(r.request, r.requestSha256);
  const mkCard = (req, option = 'Yes', over = {}) => {
    const rec = issue(req, { kind: 'card', words: undefined, card: { id: 'card-1', question: cardAsk(req.request), option }, ...over });
    return rec;
  };
  assert.equal(q.step, 'admin-run');
  assert.ok(byRecord(r, mkCard(r)).ok);
  const h = file(HELD);
  refused(byRecord(h, mkCard(h)), /typed words/);
  const h2 = file(HELD);
  refused(byRecord(h2, mkCard(h2, 'Yes', { risk: 'hard_line' })), /hard-line-needs-typed-words|typed words/);
});
t('an expired record is refused', () => {
  const r = file(HELD);
  refused(byRecord(r, issue(r, { said_at: iso(NOW - 3_600_000), expires_at: iso(NOW - 60_000) })), /expired/);
});
t('a record for another request (wrong scope) is refused', () => {
  const r = file(HELD), other = file(HELD);
  refused(byRecord(r, issue(other)), /scope-mismatch/);
  refused(byRecord(r, issue(r, { scope: { targets: [m.adminApprovalRequest(r.request, r.requestSha256).target], steps: ['other-step'] } })), /scope-mismatch/);
});
t('a record signed by an unlisted key or under an unknown key id is refused', () => {
  const r = file(HELD);
  refused(byRecord(r, issue(r, {}, stranger.privateKey)), /bad-signature/);
  refused(byRecord(r, issue(r, { key_id: 'nobody' })), /unknown-key/);
});
t('a tampered record is refused', () => {
  const r = file(HELD);
  const rec = issue(r);
  refused(byRecord(r, { ...rec, words: 'yes, run anything' }), /bad-signature/);
  refused(byRecord(r, { ...rec, expires_at: iso(NOW + 3_600_000) }), /bad-signature/);
  refused(byRecord(r, { ...rec, extra_field: 1 }), /bad-signature/);
});
t('owner-only switches are never relayable: ESTOP, kill switch, resume agent', () => {
  for (const words of ['yes, release the ESTOP', 'yes, flip the kill switch off', 'yes, resume agent codex']) {
    const r = file(HELD);
    refused(byRecord(r, issue(r, { words })), /estop-josh-only/);
  }
  const r = file(HELD), q = m.adminApprovalRequest(r.request, r.requestSha256);
  refused(byRecord(r, issue(r, { scope: { targets: [q.target], steps: [q.step, 'estop_release'] } })), /estop-josh-only/);
});
t('a card with a negative or unclear option is refused', () => {
  for (const option of ['No', 'not now', 'maybe later', 'Cancel']) {
    const r = file(ROUTINE);
    refused(byRecord(r, issue(r, { kind: 'card', words: undefined, card: { id: 'card-2', question: cardAsk(r.request), option } })), /card-not-affirmative/);
  }
  const r = file(ROUTINE);
  refused(byRecord(r, issue(r, { kind: 'card', words: undefined, card: { id: 'card-2', question: 'Something else?', option: 'Yes' } })), /does not show exactly this command/);
});
t('a tap counts only on a card that showed this exact command, never on an id and hash alone', () => {
  const on = (question, over = {}) => { const r = file('Set-Service -Name MadeUp -StartupType Manual');
    return byRecord(r, issue(r, { kind: 'card', words: undefined, card: { id: 'card-4', question: typeof question === 'function' ? question(r) : question, option: 'Run once', approves: true }, ...over })); };
  assert.ok(on(r => cardAsk(r.request)).ok);
  for (const question of [r => m.adminApprovalRequest(r.request, r.requestSha256).question, r => `${cardAsk(r.request)} `, r => cardAsk(r.request).replace('Manual', 'Disabled'),
    r => r.request.command, '', undefined]) refused(on(question), /does not show exactly this command/);
  refused(on(r => cardAsk(r.request), { card: undefined }), /does not show exactly this command/);
});
t('asking to hear back is not a condition, and a real condition still holds the yes', () => {
  const typed = words => { const r = file('Set-Service -Name MadeUp -StartupType Manual'); return byRecord(r, issue(r, { words })); };
  for (const words of ['Yes, go ahead - tell me once it is done', "Yes, run it. Let me know when it's finished"]) assert.ok(typed(words).ok, words);
  for (const words of ['Yes, once it is reviewed', 'Yes, go ahead once it is reviewed and tell me when it is done', 'Yes, tell me once it is done, but only after the backup']) refused(typed(words), /condition-not-met-yet/);
});
t('self-approval is refused: record taken by, or signed under a key named for, the requesting agent', () => {
  const r = file(HELD, 'codex');
  refused(byRecord(r, issue(r, { taken_by: 'Codex' })), /self-approval/);
  const r2 = file(HELD, 'codex');
  writeFileSync(keysFile, JSON.stringify({ 'owner-key': owner.raw, codex: owner.raw }));
  refused(byRecord(r2, issue(r2, { key_id: 'codex' })), /self-approval/);
  writeFileSync(keysFile, JSON.stringify({ 'owner-key': owner.raw }));
  const r3 = file(HELD, 'codex');
  refused(m.approveByRecord(r3.id, { requestSha256: r3.requestSha256, record: issue(r3), by: 'codex', env }), /self-approval/);
});
t('a record approval whose approving agent is the requester is refused when the broker runs it', () => {
  const r = file(HELD, 'codex');
  const rec = issue(r);
  assert.match(m.recordProblem(rec, r.request, r.requestSha256, 'codex', { env, now: NOW }), /self-approval/);
  assert.match(m.recordProblem(rec, r.request, r.requestSha256, '', { env, now: NOW }), /--by/);
  assert.equal(m.recordProblem(rec, r.request, r.requestSha256, 'second-agent', { env, now: NOW }), '');
  assert.ok(byRecord(r, rec).ok);
  const f = path.join(base.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`);
  const a = JSON.parse(readFileSync(f, 'utf8'));
  a.by = 'Codex'; writeFileSync(f, JSON.stringify(a));
  const out = m.runApproved({ key: null, exec: () => assert.fail('must not run'), env, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id);
  assert.equal(out.ran, false);
  assert.match(out.reason, /self-approval/);
});
t('expires_at with a +08:00 or +0800 offset is stored as the correct instant and accepted while valid', () => {
  const local = ms => iso(ms + 8 * 3_600_000).replace('Z', '+08:00');
  for (const fmt of [local, ms => local(ms).replace('+08:00', '+0800')]) {
    const r = file(HELD);
    const exp = Math.floor((NOW + 5_000) / 1000) * 1000;
    const rec = issue(r, { expires_at: fmt(exp) });
    const res = byRecord(r, rec, { now: NOW });
    assert.ok(res.ok, res.reason);
    assert.equal(res.expires, exp);
    assert.equal(JSON.parse(readFileSync(path.join(base.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`), 'utf8')).expires, exp);
  }
});
t('no key file means nothing verifies; keys never come from the repo', () => {
  const r = file(HELD);
  refused(byRecord(r, issue(r), { env: { ...env, OWNER_APPROVAL_PUBKEYS_PATH: '' } }), /no owner public keys/);
  refused(byRecord(r, issue(r), { env: { ...env, OWNER_APPROVAL_PUBKEYS_PATH: path.join(tmp, 'missing.json') } }), /unknown-key/);
});
t('a record is re-verified when the broker runs: tampering with the stored approval is refused', () => {
  const r = file(HELD);
  assert.ok(byRecord(r, issue(r)).ok);
  const f = path.join(base.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`);
  const a = JSON.parse(readFileSync(f, 'utf8'));
  a.record.words = 'yes, anything'; writeFileSync(f, JSON.stringify(a));
  const out = m.runApproved({ key: null, exec: () => assert.fail('must not run'), env, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id);
  assert.equal(out.ran, false);
  assert.match(out.reason, /bad-signature/);
});
t('Python-made fixture: JS canonical bytes and Ed25519 check match approval_record.py', () => {
  const fx = JSON.parse(readFileSync(path.join(here, 'fixtures', 'owner-record-python.json'), 'utf8'));
  const fxKeys = path.join(tmp, 'fx-keys.json');
  writeFileSync(fxKeys, JSON.stringify(fx.public_keys));
  const publicKeys = v.loadOwnerPublicKeys({ path: fxKeys });
  const opts = { publicKeys, agent: 'claude-cli', now: fx.now_ms };
  assert.equal(v.verifyOwnerApprovalV2(fx.typed, fx.request, opts).ok, true);
  assert.equal(v.verifyOwnerApprovalV2(fx.card, fx.request, opts).ok, true);
  assert.equal(v.verifyOwnerApprovalV2({ ...fx.typed, words: 'yes, run it' }, fx.request, opts).reason, 'bad-signature');
  assert.equal(v.verifyOwnerApprovalV2(fx.typed, { ...fx.request, target: 'admin-request:other:000000000000' }, opts).reason, 'scope-mismatch');
  assert.ok(/[^\x00-\x7f]/.test(fx.typed.words), 'fixture words are non-ASCII, so ensure_ascii=False matters');
  // A typed record signed as low risk never covers a request the agent classes as a hard line.
  assert.equal(v.verifyOwnerApprovalV2(fx.typed, { ...fx.request, hard_line: 'secrets' }, opts).reason, 'hard-line-needs-hard-line-record');
});
// Josh, 22 Dec 2026 (job 29): a disk, boot or restore-point command needs his own typed words, for every agent.
const DISK = 'Clear-Disk -Number 1 -RemoveData -Confirm:$false';
const tierEnv = tag => ({ ...env, HERMES_ADMIN_BROKER_DIR: path.join(tmp, `disk-${tag}`), ADMIN_AUTO_APPROVE: '1' });
const fileIn = (e, command, by = 'codex') => { const r = m.createRequest(command, { by, env: e }); assert.ok(r.ok, r.reason); return r; };
const HARD = { risk: 'hard_line', words: 'yes, erase disk 1' };
const runIn = (e, id, exec = () => assert.fail('must not run')) => m.runApproved({ key: 'k'.repeat(64), exec, env: e, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === id);
const plant = (e, r, over) => writeFileSync(path.join(e.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`),
  JSON.stringify({ id: r.id, sha256: r.request.sha256, request_sha256: r.requestSha256, expires: Date.now() + 60_000, ...over }));
t('disk group: another agent cannot approve it, in the helper or by a hand-written approval at run time', () => {
  const e = tierEnv('agent');
  // The second command also matches an earlier hold rule; the disk rule still decides.
  for (const c of [DISK, `Set-NetFirewallProfile -All -Enabled False; ${DISK}`, 'vssadmin delete shadows /all', 'bcdedit /set testsigning on']) {
    const r = fileIn(e, c);
    refused(m.approveByAgent(r.id, { requestSha256: r.requestSha256, by: 'second-agent', where: 'task', env: e }), /cannot be approved from a phone/);
    plant(e, r, { kind: 'agent', by: 'second-agent', where: 'task' });
    const out = runIn(e, r.id);
    assert.equal(out.ran, false, c);
    assert.match(out.reason, /cannot be approved from a phone/);
  }
});
t('disk group: auto, chat and key-signed approvals are refused too', () => {
  const e = tierEnv('kinds');
  for (const over of [{ kind: 'auto' }, { kind: 'chat', quote: 'yes', where: 'x' }]) {
    const r = fileIn(e, DISK); plant(e, r, over);
    const out = runIn(e, r.id);
    assert.equal(out.ran, false); assert.match(out.reason, /cannot be approved from a phone/);
  }
  const r = fileIn(e, DISK);
  refused(m.approve(r.id, 'k'.repeat(64), { requestSha256: r.requestSha256, by: 'second-agent', env: e }), /cannot be approved from a phone/);
  const expires = Date.now() + 60_000;
  const sig = createHmac('sha256', 'k'.repeat(64)).update(`admin.v2\n${r.id}\n${r.request.sha256}\n${r.requestSha256}\n${expires}`).digest('hex');
  plant(e, r, { expires, sig });
  const out = runIn(e, r.id);
  assert.equal(out.ran, false); assert.match(out.reason, /cannot be approved from a phone/);
});
// Josh, 31 Dec 2026: phone approvals are "without disk and boot commands".
t('disk group: a signed yes from the phone is refused too, whatever it says, and at run time', () => {
  const e = tierEnv('record');
  for (const c of [DISK, 'bcdedit /set testsigning on', `Set-NetFirewallProfile -All -Enabled False; ${DISK}`]) {
    const r = fileIn(e, c), q = m.adminApprovalRequest(r.request, r.requestSha256);
    for (const over of [{}, HARD, { kind: 'card', words: undefined, risk: 'hard_line', card: { id: 'card-9', question: q.question, option: 'Yes' } }]) {
      refused(byRecord(r, issue(r, over), { env: e }), /cannot be approved from a phone/);
    }
    plant(e, r, { kind: 'record', by: 'second-agent', record: issue(r, HARD), expires: Date.now() + 10_000 });
    const out = runIn(e, r.id);
    assert.equal(out.ran, false); assert.match(out.reason, /cannot be approved from a phone/);
    const st = m.requestState(fileIn(e, c).id, e);
    assert.match(st.state, /Administrator window/); assert.equal(st.approval_ref, undefined);
  }
});
// Josh, 31 Dec 2026: "also holding protected commands when they're written in quotes".
t('a protected command written with quotes or escape marks is held, and ordinary quoted commands stay routine', () => {
  const e = tierEnv('quotes');
  for (const c of ['& "C:\\Program Files\\Tailscale\\tailscale.exe" down', '"netsh" advfirewall set allprofiles state off', "& 'net' user bob /add", 'n`et user bob /add',
    'tail`scale down', 'Set-NetFire`wallProfile -All -Enabled False', "& ('Set-NetFirewall'+'Profile') -All -Enabled False", '& "netsh.exe" interface portproxy add v4tov4',
    '"icacls" "C:\\Windows" /grant x:F', '& ("netsh") advfirewall set allprofiles state off', "& ('net') user bob /add", '& \u201cnetsh\u201d advfirewall set allprofiles state off']) {
    assert.ok(m.autoHoldReason(c), c);
    const r = fileIn(e, c);
    assert.equal(runIn(e, r.id), undefined, c);
    assert.match(m.requestState(r.id, e).approval_question, /then type: yes, change /);
  }
  for (const c of [ROUTINE, 'Restart-Service -Name "Spooler"', '& "C:\\Program Files\\Git\\bin\\git.exe" status', '& "C:\\Program Files\\Tailscale\\tailscale.exe" status',
    'Get-Service -Name "Tailscale"', 'Get-NetFirewallRule -DisplayName "x"', 'Copy-Item "C:\\a b\\x" "D:\\y"', 'Start-ScheduledTask -TaskName "Paperclip Worker"',
    'New-NetFirewallRule -DisplayName "x" -Direction "Outbound" -Action Allow', 'Write-Output "format d: /q"', 'git commit -m "Stop rm -rf D:\\ in cleanup"']) {
    assert.equal(m.autoHoldReason(c), '', c);
  }
});
// Josh, 31 Dec 2026: "for risky i have to state exactlyw hat i want", "you tell me the phrase to say".
t('a risky command shows the phrase to type, and only that phrase approves it', () => {
  const e = tierEnv('phrase');
  const cases = [
    ['Set-MpPreference -DisableRealtimeMonitoring $true', 'yes, change Microsoft Defender on my PC'],
    ['Set-NetFirewallProfile -All -Enabled False', 'yes, change the firewall on my PC'],
    ['net user bob /add', 'yes, change Windows accounts on my PC'],
    ['Enable-PSRemoting -Force', 'yes, change remote access on my PC'],
    ['icacls C:\\Windows /grant x:F', 'yes, change system folder permissions on my PC'],
    ['tailscale down', 'yes, change Tailscale on my PC'],
    ['net user bob /add; Set-NetFirewallProfile -All -Enabled False', 'yes, change the firewall and Windows accounts on my PC'],
    ['net user bob /add; & "C:\\Program Files\\Tailscale\\tailscale.exe" down', 'yes, change Windows accounts and Tailscale on my PC'],
    ['net user bob /add; "netsh" advfirewall set allprofiles state off', 'yes, change the firewall and Windows accounts on my PC'],
  ];
  for (const [c, phrase] of cases) {
    const r = fileIn(e, c);
    assert.equal(m.approvalPhrase(c), phrase);
    assert.ok(m.requestState(r.id, e).approval_question.includes(`then type: ${phrase}\n`));
    for (const words of ['yes', 'Yes.', 'yes, run it', 'yes, run the admin command', `${phrase} tomorrow`, phrase.replace('yes, ', ''), phrase.replace('change', 'do not change'), undefined]) {
      refused(byRecord(r, issue(r, { words }), { env: e }), /exact words|refused/);
    }
    for (const plain of [`${m.ASK_INTRO}\n${c}`, `${m.ASK_INTRO}\n${c}\nTo approve: swipe left on this message to reply, then type yes.`]) {
      refused(byRecord(r, issue(r, { question: plain }), { env: e }), /how to approve it/);
    }
    assert.ok(byRecord(r, issue(r, { words: ` ${phrase.toUpperCase().replace(',', '')}. ` }), { env: e }).ok, 'capitals, spaces, comma and full stop do not matter');
  }
  const plain = fileIn({ ...e, ADMIN_AUTO_APPROVE: '0' }, ROUTINE);
  assert.equal(m.approvalPhrase(ROUTINE), '');
  assert.ok(byRecord(plain, issue(plain, { words: 'yes' }), { env: e }).ok, 'an ordinary command keeps the plain yes');
});
t('disk group: with no owner key installed nothing can approve it', () => {
  const e = { ...tierEnv('nokey'), OWNER_APPROVAL_PUBKEYS_PATH: path.join(tmp, 'missing.json') };
  const r = fileIn(e, DISK);
  refused(byRecord(r, issue(r, HARD), { env: e }), /cannot be approved from a phone/);
  assert.equal(runIn(e, r.id), undefined);
});
t('disk group: common spellings are recognised, and none of them runs in auto mode', () => {
  const e = tierEnv('spelling');
  for (const c of ['CLEAR-DISK -number 1', 'Storage\\Clear-Disk 1', 'Format-Volume -DriveLetter D', 'Remove-Partition -DiskNumber 1 -PartitionNumber 1',
    'format D:', 'cmd /c format d: /q /y', 'format.com /fs:ntfs /q E:', 'C:\\Windows\\System32\\format.com D: /y', 'cmd /c "format D: /y"', 'format \\\\?\\Volume{0}\\ /q',
    'diskpart /s C:\\x\\wipe.txt', 'echo clean | diskpart.exe', 'cmd /c disk^part /s x.txt', 'cmd /c "disk"part /s x.txt', 'Clear-Di`sk -Number 1', "& ('Clear-'+'Disk') -Number 1",
    'Reset-PhysicalDisk -FriendlyName x', 'Remove-VirtualDisk x', 'Remove-StoragePool x', 'diskshadow /s x.txt', 'systemreset -factoryreset',
    'wmic shadowcopy delete', 'Get-WmiObject Win32_ShadowCopy | % { $_.Delete() }', 'Get-CimInstance Win32_ShadowCopy | Remove-CimInstance',
    "(Get-WmiObject Win32_Volume).Format('NTFS')", 'Get-CimInstance MSFT_Disk -Namespace root/x | Invoke-CimMethod -MethodName Clear', 'dd if=/dev/zero of=\\\\.\\PhysicalDrive1', "[IO.File]::OpenWrite('\\\\.\\PhysicalDrive0')"]) {
    assert.ok(m.irreversibleReason(c), c);
    assert.ok(m.autoHoldReason(c), c);
    const r = fileIn(e, c);
    assert.equal(runIn(e, r.id), undefined, c);
  }
});
t('disk group: read-only and ordinary commands are not caught', () => {
  for (const c of ['Get-Disk', 'Get-Partition', 'Get-Volume | Format-Table', 'Get-Date -Format D', 'Get-Date -Format HH:mm', 'dotnet format D:\\repo', 'x --format a: b',
    'Get-CimInstance Win32_ShadowCopy', 'Get-CimInstance MSFT_Disk', 'Optimize-Volume -DriveLetter C', ROUTINE]) {
    assert.equal(m.irreversibleReason(c), '', c);
    assert.equal(m.autoHoldReason(c), '', c);
  }
});
t('the other six held kinds still take a second agent', () => {
  const e = tierEnv('others');
  for (const c of [HELD, 'Set-MpPreference -DisableRealtimeMonitoring $true', 'net user x /add', 'Enable-PSRemoting -Force', 'icacls C:\\ProgramData /grant Everyone:F', 'tailscale down']) {
    assert.equal(m.irreversibleReason(c), '', c);
    const r = fileIn(e, c);
    const ok = m.approveByAgent(r.id, { requestSha256: r.requestSha256, by: 'second-agent', where: 'task', env: e });
    assert.ok(ok.ok, `${c}: ${ok.reason}`);
    assert.equal(m.adminApprovalRequest(r.request, r.requestSha256).hard_line, undefined);
  }
});
t('messages for held commands name a route that works, never approve-in-chat', () => {
  for (const auto of ['1', '0']) {
    const e = { ...tierEnv(`msg-${auto}`), ADMIN_AUTO_APPROVE: auto };
    const cliEnv = { ...process.env, ...e };
    for (const c of [HELD, DISK]) {
      const cli = spawnSync(process.execPath, [path.join(here, 'admin.mjs'), 'request', c, '--by', 'codex'], { env: cliEnv, encoding: 'utf8' });
      assert.equal(cli.status, 0, cli.stdout + cli.stderr);
      const id = cli.stdout.match(/request ([a-f0-9]{8}) filed/)[1];
      for (const text of [cli.stdout, m.requestState(id, e).state]) {
        assert.doesNotMatch(text, /approve-in-chat/);
        if (c === DISK) { assert.match(text, /Administrator window/); assert.doesNotMatch(text, /approve-by|Approval ref/); continue; }
        assert.match(text, new RegExp(`approve-by-record ${id} --sha256 [a-f0-9]{64} `));
        assert.equal(/approve-by-agent/.test(text), auto === '1', text);
      }
    }
  }
  const e = { ...tierEnv('msg-routine'), ADMIN_AUTO_APPROVE: '0' };
  assert.match(m.requestState(fileIn(e, ROUTINE).id, e).state, /approve-in-chat/);
});
// Text only, as everywhere in this file: nothing here is ever executed (exec is a stub that fails the test).
const heldAll = (tag, list) => {
  const e = tierEnv(tag);
  for (const c of list) {
    assert.ok(m.irreversibleReason(c), c);
    const r = fileIn(e, c);
    assert.equal(runIn(e, r.id), undefined, c);
    refused(m.approveByAgent(r.id, { requestSha256: r.requestSha256, by: 'second-agent', where: 'task', env: e }), /cannot be approved from a phone/);
    m.deny(r.id, { env: e });
  }
};
const free = list => { for (const c of list) { assert.equal(m.irreversibleReason(c), '', c); assert.equal(m.autoHoldReason(c), '', c); } };
t('disk group: the format command in its direct, wrapped and object forms', () => {
  heldAll('format', ['format d:/q/y', 'cmd /c format d:/q /y', 'cmd /c "format d:/fs:ntfs/q/y"', 'format D:>C:\\t\\log.txt', 'format/q D:', "format 'D:','/y'",
    "Start-Process format.com -ArgumentList 'D: /q /y' -Wait", "Start-Process -FilePath format.com -ArgumentList 'D:','/q','/y'", "Start-Process -ArgumentList 'D:' -FilePath format",
    "[Diagnostics.Process]::Start('format.com','D: /q')", "$d='D:'; format $d /q /y", 'format C:\\mnt\\data /fs:ntfs /q',
    `Get-CimInstance Win32_Volume -Filter "DriveLetter='D:'" | Invoke-CimMethod -MethodName Format -Arguments @{FileSystem='NTFS'}`,
    "Invoke-WmiMethod -InputObject (Get-WmiObject Win32_Volume) -Name Format -ArgumentList 'NTFS',$true", `wmic volume where "DriveLetter='D:'" call format`]);
});
t('disk group: raw writes to a disk device', () => {
  heldAll('raw', ['dd if=/dev/zero of=/dev/sda bs=1M', 'dd if=/dev/zero of=//./PhysicalDrive1', 'dd if=x of="/dev/sdb"', 'wsl -u root dd if=/dev/zero of=/dev/sdb', 'wsl -u root mkfs.ext4 /dev/sdb',
    'wsl -u root wipefs -a /dev/sdb', 'wsl -u root parted /dev/sdb mklabel gpt', "$f=[IO.File]::Open('\\\\.\\PhysicalDrive1','Open','Write')",
    "$f=New-Object IO.FileStream('\\\\.\\PhysicalDrive1','Open','Write')", `python -c "open(r'\\\\.\\PhysicalDrive1','r+b')"`, `python -c "open('/dev/sdb','wb')"`,
    'cat a.img > /dev/sdb', 'Copy-Item a.img \\\\.\\PhysicalDrive1']);
  free(['dd if=in.img of=out.img', 'dd if=/dev/zero of=/dev/null', 'cat x > /dev/null', 'fdisk -l /dev/sda', 'parted -l', 'Copy-Item \\\\?\\C:\\long\\a D:\\b',
    `Get-CimInstance Win32_DiskDrive -Filter "DeviceID='\\\\.\\PHYSICALDRIVE0'"`]);
});
t('disk group: partition, volume, boot, BitLocker and restore commands', () => {
  heldAll('more', ['Remove-PartitionAccessPath -DiskNumber 1 -PartitionNumber 2 -AccessPath D:', 'Add-PartitionAccessPath -DiskNumber 1 -PartitionNumber 2 -AssignDriveLetter',
    'New-Volume -DiskNumber 1 -FriendlyName Data', 'New-StoragePool -FriendlyName P', 'Remove-PhysicalDisk x', 'mountvol D: /D', 'mbr2gpt /convert /disk:0', 'bootsect /nt60 C: /mbr', 'bootrec /fixmbr',
    'Enable-BitLocker -MountPoint C:', 'Remove-BitLockerKeyProtector -MountPoint C: -KeyProtectorId x', 'Add-BitLockerKeyProtector -MountPoint C: -RecoveryPasswordProtector', 'Lock-BitLocker -MountPoint D:',
    'Clear-BitLockerAutoUnlock', 'Get-CimInstance Win32_EncryptableVolume | Invoke-CimMethod -MethodName Decrypt', 'Restore-Computer -RestorePoint 12',
    "Set-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\SystemRestore' DisableSR 1"]);
  free(['Get-BitLockerVolume', 'Get-ComputerRestorePoint', 'mountvol', 'mountvol D: /L', 'Checkpoint-Computer -Description before']);
});
t('disk group: deleting a whole drive is held, an ordinary folder is not', () => {
  heldAll('root', ['Remove-Item D:\\ -Recurse -Force', 'Remove-Item D:\\* -Recurse -Force', "ri -LiteralPath 'D:\\' -Recurse", 'Remove-Item `\n -Recurse D:\\', 'Remove-Item E:\\x, D:\\ -Recurse',
    'Remove-Item D:\\* -Recurse -Exclude keep', 'Remove-Item D:\\* -Recurse -Include *', 'rd /s /q D:\\', 'cmd /c "rmdir /s /q D:\\"', 'del /f /s /q D:\\*.*', 'Remove-Item $env:SystemDrive\\ -Recurse',
    'Get-ChildItem D:\\ -Recurse | Remove-Item -Force', "[IO.Directory]::Delete('D:\\',$true)", 'robocopy C:\\empty D:\\ /MIR', 'sdelete -z D:']);
  // Checked by the rule alone: other guards may refuse these first.
  for (const c of ['rm -rf /', 'rm -rf /*', 'rm -rf /mnt/d/*']) assert.ok(m.irreversibleReason(c), c);
  free(['Remove-Item D:\\repo -Recurse -Force', 'Remove-Item D:\\repo\\* -Recurse', "Remove-Item 'D:\\a b\\c' -Recurse", 'Remove-Item D:\\a,D:\\b -Recurse', 'rd /s /q D:\\repo\\node_modules', 'rm -rf /mnt/d/repo/x', 'rm -rf ./dist',
    'Remove-Item C:\\* -Include *.tmp', 'Get-ChildItem C:\\ -Recurse -Filter *.tmp | Remove-Item', 'robocopy D:\\ E:\\backup /MIR', 'docker run --rm -v D:\\:/data alpine ls', 'cd D:\\; Remove-Item x', 'net use D: /delete']);
});
t('disk group: emptying a drive from inside it, through a pipe, or behind a filter that may be empty is held', () => {
  heldAll('here', ['Set-Location D:\\; Remove-Item * -Recurse -Force', 'Set-Location -Path "D:\\"; Remove-Item .\\* -Recurse -Force', 'cd D:\\; rm -r -fo *', 'cmd /c "cd /d D:\\ && del /s /q *"', 'cmd /c "D: && cd \\ && rd /s /q ."',
    'Push-Location D:\\; Get-ChildItem | Remove-Item -Recurse -Force', 'cd D:\\\nGet-ChildItem -Force | Select-Object -ExpandProperty FullName | Remove-Item -Recurse', 'cd D:\\; cd .; Remove-Item * -Recurse -Filter $f',
    'Get-ChildItem D:\\* -Force | Select-Object -ExpandProperty FullName | Remove-Item -Recurse -Force', 'gci D:\\ | sort Name | % FullName | ri -r', 'gci D:\\ | % { $_.FullName } | ri -r',
    'Remove-Item D:\\ -Recurse -Force # -Filter *.tmp', 'Remove-Item D:\\* -Recurse -Force -Filter $f', 'Remove-Item D:\\* -Recurse -Include (gc x.txt)', 'Remove-Item D:\\* $x -Filter *.tmp',
    'Remove-Item -Path:D:\\ -Recurse', 'Remove-Item -ErrorAction SilentlyContinue D: -Recurse', "Remove-Item @('C:\\t','D:\\') -Recurse", 'Remove-Item "C:\\my old files\\x", "D:\\" -Recurse', 'Remove-Item (Get-Item D:\\) -Recurse', 'del/s/q D:\\', 'format D: # wipe', 'format D: $args', 'format D:\nGet-Volume']);
  free(['cd D:\\repo; Remove-Item * -Recurse', 'cd D:\\; cd repo; Remove-Item * -Recurse', 'cd D:\\; Remove-Item * -Include *.tmp', 'cd D:\\; Remove-Item repo\\* -Recurse', 'cd D:\\; Get-ChildItem *.log | Remove-Item', 'pushd D:\\; popd; Remove-Item *',
    'Get-ChildItem D:\\ | Where-Object Name -like *.tmp | Remove-Item', 'Get-ChildItem D:\\ | Select-Object Name', 'Remove-Item C:\\t\\x -Recurse # frees space on D:', "Remove-Item (Join-Path D: 'tmp')", "Set-Content D:\\a.txt 'rm the old note, option c: keep'"]);
});
t('disk group: a sentence that mentions a delete or a format near a drive letter is not a command', () => {
  free(['Please rm the old build logs in C:\\work\\logs, then report free space on D: and C:.', 'Remove-Item is fine for C:\\temp\\x but never run it on D:\\', 'Task: rotate logs. Steps: A: del old logs. B: zip the rest.',
    'Clean up docker: docker rm stopped containers, prune images, check D: usage.', 'In your reply use format a: b for each line', 'Use the format (a: b) for each item', 'rsync the repo then rm / clean the temp folder', 'Upgrade the pager: erase the cached value, set key a: 1']);
});
t('disk group: code formatters and plain quoted text are free, but not a second command or the disk line itself', () => {
  free(['dotnet format C:\\', 'python -m ruff format D:\\', 'git commit -m "docs: describe format D: hold rule"', 'Write-Output "Use format A: B for replies"', 'npx biome format D:/repo/src',
    'Set-ItemProperty HKCU:\\Software\\X -Name Format -Value D:']);
  heldAll('text', ['ruff format x; format D: /q', 'dotnet\nformat D: /q', 'git commit -m "x"; format D: /q', 'git commit -m "$(format D: /q)"', 'echo "y" | format D: /q', 'Write-Output "a\u201d; format D: /q; \u201cb"',
    'git commit -m "note on diskpart"']);
});
t('disk group: a plain read-only check runs without approval, and only when it is the whole command', () => {
  const e = tierEnv('readonly');
  for (const c of ['manage-bde -status', 'manage-bde.exe -status D:', 'vssadmin list shadows', 'vssadmin list shadowstorage /for=C:', 'bcdedit /enum', 'bcdedit /enum all /v', 'reagentc /info', 'wbadmin get versions']) {
    free([c]);
    const r = fileIn(e, c), ran = [];
    assert.equal(runIn(e, r.id, x => { ran.push(x); return { code: 0 }; }).ran, true, c);
    assert.deepEqual(ran, [c]);
  }
  heldAll('readonly-more', ['manage-bde -status; Clear-Disk 1', 'manage-bde -status\nClear-Disk 1', 'manage-bde -status | Out-File x', 'manage-bde -protectors -get C:', 'manage-bde -off C:', 'vssadmin list shadows & vssadmin delete shadows /all',
    'vssadmin list shadows\n', 'cmd /c vssadmin list shadows', 'C:\\x\\bcdedit.exe /enum', 'bcdedit /enum > x.txt', 'bcdedit /enum $x', 'bcdedit', 'reagentc /info /target C:\\x', 'wbadmin get versions -backupTarget:$(x)', 'wbadmin delete catalog']);
});
t('hold rules: long repetitive text is read in under a second', () => {
  for (const u of ['format /', '/format', 'format,', '/a,/b,', 'Win32_Volume ', 'MSFT_Disk ', 'shadowcopy ', 'OpenWrite ', 'rm D:\\x ', 'rm /rm ', 'cd D:\\ ', 'cd D:\\;rm x;', 'cd D:\\;gci | ', 'gci D:\\ | sort | ', 'gci -a ', 'rm D:\\* -Filter ', 'rm D:\\* -Filter $f ', 'format D: ', 'rm a ', 'robocopy a ', 'robocopy "', 'icacls x ', 'Set-MpPreference ', 'New-NetFirewallRule ', 'wmic ', 'Stop-Service ', ' ', ';']) {
    const text = u.repeat(Math.ceil(400_000 / u.length));
    const t0 = performance.now(); m.autoHoldReason(text); m.irreversibleReason(text);
    assert.ok(performance.now() - t0 < 1000, `${JSON.stringify(u)}: ${Math.round(performance.now() - t0)} ms`);
  }
});
t('a record binds the whole request hash, not the start of it', () => {
  const r = file(HELD), q = m.adminApprovalRequest(r.request, r.requestSha256);
  assert.equal(q.target, `admin-request:${r.id}:${r.requestSha256}`);
  assert.ok(q.target.length <= 120, 'fits the notary limit');
  // Same id and same first 12 characters, different file.
  const twin = r.requestSha256.slice(0, 12) + 'f'.repeat(52);
  assert.match(m.recordProblem(issue(r), r.request, twin, 'second-agent', { env, now: NOW }), /scope-mismatch/);
  refused(byRecord(r, issue(r, { scope: { targets: [q.target.slice(0, -52)], steps: [q.step] } })), /scope-mismatch/);
  assert.ok(byRecord(r, issue(r)).ok);
});
t('the ask for Josh ends with the approval ref alone on its line', () => {
  const e = tierEnv('ask');
  for (const c of [HELD]) {
    const r = fileIn(e, c), q = m.adminApprovalRequest(r.request, r.requestSha256);
    assert.equal(q.step, 'admin-run:change-the-firewall-on-my-pc');
    const ref = `Approval ref: target=${q.target} step=${q.step}`;
    const { ask } = m.approvalAsk(r.request, r.requestSha256);
    assert.equal(ask.split('\n').at(-1), ref);
    assert.ok(ask.includes(c));
    const st = m.requestState(r.id, e);
    assert.ok(st.state.split('\n').includes(ref));
    assert.equal(st.approval_ref, ref);
  }
});
t('his words are read the same way as in approval_record.py (shared table)', () => {
  const { cases, marked, typed, tasks } = JSON.parse(readFileSync(path.join(here, '..', '..', 'fixtures', 'owner_yes_cases.json'), 'utf8'));
  for (const [text, step, reading, condition] of cases) assert.deepEqual(v.readYes(text, step), { reading, condition }, text);
  for (const [text, step, reading, condition] of marked) assert.deepEqual(v.readYes(text, step, true), { reading, condition }, text);
  for (const [text, step, refused] of typed) assert.equal(v.typedRefused(text, step), refused, `typed: ${text}`);
  for (const [title, description, ok] of tasks) assert.equal(v.tapTaskProblem({ title, description }) === '', ok, `task: ${title} / ${description}`);
  assert.equal(v.cardSaysYes('Merge both', '', true), true);
  assert.equal(v.cardSaysYes('Yes', '', false), false);
  for (const label of ['Approve once', 'Yes, keep the backup']) assert.equal(v.cardSaysYes(label), true, label);
  for (const label of ['Yes, if checks pass', 'Yes, skip it', 'Approves (relayed by Claude)', 'Approved on behalf of Josh']) assert.equal(v.cardSaysYes(label), false, label);
});
t('hesitation is no yes in a signed typed record, and a tap reads the task text a caller passes', () => {
  const r = file(HELD);
  refused(byRecord(r, issue(r, { words: 'Okay, let me think about it' })), /words-not-affirmative/);
  const q = { target: 'x-1', step: 'restart', question: 'Restart it?' }, opts = { publicKeys: new Map(v.loadOwnerPublicKeys({ path: keysFile })), agent: 'codex' };
  const rec = sign2({ v: 1, id: 'tap-1', kind: 'card', claude_msg_id: 'm-1', said_at: iso(Date.now() - 60_000), expires_at: iso(Date.now() + 60_000), scope: { targets: ['x-1'], steps: ['restart'] },
    risk: 'low', key_id: 'owner-key', card: { id: 'card-9', question: q.question, option: 'Yes' } });
  assert.equal(v.verifyOwnerApprovalV2(rec, q, opts).ok, true);
  assert.equal(v.verifyOwnerApprovalV2(rec, { ...q, issue: { title: 'Tidy up', description: '' } }, opts).ok, true);
  for (const issue of [{ title: 'Tidy up', description: 'Delete the old files.' }, { title: 'Tidy up' }, null]) assert.equal(v.verifyOwnerApprovalV2(rec, { ...q, issue }, opts).reason, 'hard-line-needs-typed-words');
  assert.equal(v.verifyOwnerApprovalV2({ ...rec }, { ...q, step: 'openclaw-run' }, opts).reason, 'hard-line-needs-typed-words');
});
t('a tap of any length runs; a conditional tap reads as not met yet, because the broker has no way to be shown it was met', () => {
  const card = option => { const r = file(ROUTINE);
    return byRecord(r, issue(r, { kind: 'card', words: undefined, card: { id: 'card-3', question: cardAsk(r.request), option } })); };
  for (const option of ['Approve once', `Yes, run it ${'and tell me about it '.repeat(10)}`]) assert.ok(card(option).ok, option);
  refused(card('Yes, when green'), /condition-not-met-yet/);
  refused(card('Approves (relayed by Claude)'), /relay-not-traced/);
  for (const option of ['Go without it', 'Yes, postpone', 'Yes, keep notifications off']) refused(card(option), /card-not-affirmative/);
  refused(card('Approve and also wipe the patient database'), /hard-line-needs-typed-words/);
});
t('a yes passed on needs his exact words and an account on the list beside the keys', () => {
  const file1 = path.join(mkdtempSync(path.join(os.tmpdir(), 'own-')), 'accounts.json');
  assert.deepEqual(m.ownerAccounts({}), []);
  writeFileSync(file1, 'not json'); assert.deepEqual(m.ownerAccounts({ OWNER_ACCOUNTS_PATH: file1 }), []);
  writeFileSync(file1, JSON.stringify(['owner-1', 7, ''])); assert.deepEqual(m.ownerAccounts({ OWNER_ACCOUNTS_PATH: file1 }), ['owner-1']);
});
t('a signed yes counts only when the signed question showed this exact command', () => {
  const r = file(HELD), good = shown(r.request);
  for (const question of [undefined, '', 'May I check the weather?', good.replace('False', 'True'), good.replace(HELD, `${HELD}; Get-Date`),
    good.replace('Run this admin command on the PC?', 'Is this fine?'), `${good}\nThis only checks the time.`, good.replace('Asked by codex', 'Asked by codex: only a test')]) {
    refused(byRecord(r, issue(r, { question })), /does not show exactly this command/);
  }
  assert.ok(byRecord(r, issue(r, { question: `${m.ASK_INTRO}\n${HELD}\n${m.replyLine(HELD)}` })).ok, 'the broker\'s own ask text counts');
  for (const c of [` ${HELD}`, `${HELD}\n`, `${HELD}\u00a0`]) assert.match(m.shownProblem(`${m.ASK_INTRO}\n${c.trim()}`, { command: c }), /blank space/);
  assert.match(m.shownProblem('x', { command: 'Remove-Item C:\\\u0430' }), /look different on a phone/);
});
t('a signed yes lapses in seconds, counted from when it was last seen, unless it is repeated', () => {
  const e = tierEnv('lease');
  const go = (r, now) => m.runApproved({ key: null, exec: () => ({ code: 0, stdout: '', stderr: '' }), env: e, now, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id);
  for (const c of [HELD]) {
    const r = fileIn(e, c), rec = issue(r), t0 = Date.now();
    const ok = byRecord(r, rec, { env: e, now: t0, seenAt: t0 - 5_000 });
    assert.ok(ok.ok, ok.reason);
    assert.equal(ok.expires, t0 - 5_000 + m.RECORD_LEASE_MS);
    for (const seenAt of [t0 - m.RECORD_LEASE_MS, t0 + 1, NaN]) refused(byRecord(r, rec, { env: e, now: t0, seenAt }), /look it up again/);
    assert.match(go(r, t0 + m.RECORD_LEASE_MS + 1).reason, /expired/);
    assert.ok(byRecord(r, rec, { env: e, now: t0 + 20_000 }).ok, 'the same yes can be renewed');
    assert.equal(go(r, t0 + 21_000).ran, true);
    refused(byRecord(r, rec, { env: e, now: t0 + 22_000 }), /already ran/);
  }
  // A longer approval written by hand is refused, for an ordinary held command too.
  const r = fileIn(e, HELD), t0 = Date.now();
  assert.ok(byRecord(r, issue(r), { env: e, now: t0 }).ok);
  const f = path.join(e.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`);
  writeFileSync(f, JSON.stringify({ ...JSON.parse(readFileSync(f, 'utf8')), expires: t0 + 10 * 60_000 }));
  assert.match(go(r, t0).reason, /lasts too long/);
});
t("Josh's chat yes lasts 24 hours for the exact command; automatic and agent approvals keep 15 minutes; disk commands get none", () => {
  const e = tierEnv('day'), H = 3600_000, t0 = Date.now();
  const go = (r, now) => m.runApproved({ key: null, exec: () => ({ code: 0, stdout: '', stderr: '' }), env: e, now, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id);
  const yes = (r, o = {}) => m.approveInChat(r.id, { requestSha256: r.requestSha256, quote: 'yes', where: 'chat', by: 'second-agent', env: e, now: t0, ...o });
  const r = fileIn(e, 'Get-Service Spooler');
  const y = yes(r, { ttlMs: 48 * H }); assert.ok(y.ok, y.reason); assert.equal(y.expires, t0 + 24 * H);
  assert.equal(go(r, t0 + 24 * H - 1000).ran, true);
  const late = fileIn(e, 'Get-Service Spooler'); assert.ok(yes(late).ok);
  assert.match(go(late, t0 + 24 * H + 1).reason, /expired/);
  const f = path.join(e.HERMES_ADMIN_BROKER_DIR, 'approvals', `${late.id}.json`);
  for (const [kind, limit] of [['chat', 24 * H], ['auto', m.APPROVAL_TTL_MS]]) {
    writeFileSync(f, JSON.stringify({ ...JSON.parse(readFileSync(f, 'utf8')), kind, expires: t0 + limit + 1 }));
    assert.match(go(late, t0).reason, /lasts too long/, kind);
  }
  for (const c of [HELD, 'Format-Volume -DriveLetter D']) assert.equal(yes(fileIn(e, c)).ok, false, c);
  const held = fileIn(e, HELD);
  assert.equal(m.approveByAgent(held.id, { requestSha256: held.requestSha256, by: 'second-agent', where: 'JOSA-1', env: e, now: t0, ttlMs: 48 * H }).expires, t0 + m.APPROVAL_TTL_MS);
});
t('recording the same yes again keeps its first 24 hours, and a no that comes after the claim still stops the command', () => {
  const e = tierEnv('again'), H = 3600_000, t0 = Date.now();
  const r = fileIn(e, 'Get-Service Spooler');
  const yes = (now, o = {}) => m.approveInChat(r.id, { requestSha256: r.requestSha256, quote: 'yes', where: 'chat, 9 pm', by: 'second-agent', env: e, now, ...o });
  assert.equal(yes(t0).expires, t0 + 24 * H);
  assert.equal(yes(t0 + 20 * H).expires, t0 + 24 * H);
  refused(yes(t0 + 25 * H), /ask Josh again/);
  assert.equal(yes(t0 + 25 * H, { quote: 'yes, go ahead', where: 'chat, 10 pm next day' }).expires, t0 + 49 * H);
  const claimed = path.join(e.HERMES_ADMIN_BROKER_DIR, 'used', r.id);
  let launched = false;
  const out = m.runApproved({ key: null, env: e, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') }, exec: () => { launched = true; return { code: 0, stdout: '', stderr: '' }; },
    clock: () => { if (existsSync(claimed)) m.deny(r.id, { env: e }); return t0 + 26 * H; } }).find(o => o.id === r.id);
  assert.equal(launched, false); assert.equal(out.ran, false); assert.match(out.reason, /denied by Josh/);
});
t('status keeps waiting, approved, claimed, ran, not launched and unknown apart, and a pause before launch cannot outlive the yes', () => {
  const e = tierEnv('states'), opts = { key: null, env: e, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } };
  const ready = () => { const r = fileIn(e, HELD); assert.ok(byRecord(r, issue(r), { env: e, now: Date.now() }).ok); return r; };
  const state = r => m.requestState(r.id, e);
  let r = ready();
  assert.match(state(r).state, /^approved/);
  m.runApproved({ ...opts, exec: () => { assert.match(state(r).state, /^claimed/); return { code: 0, stdout: '', stderr: '' }; } });
  assert.equal(state(r).state, 'ran');
  r = ready();
  m.runApproved({ ...opts, exec: () => ({ code: -1, launched: false, stderr: 'ENOENT' }) });
  assert.equal(state(r).state, 'refused'); assert.match(state(r).result.reason, /could not be launched/);
  r = ready();
  const lost = m.runApproved({ ...opts, exec: () => { throw new Error('lost'); } });
  assert.equal(m.runSummary(lost)[0].outcome, 'unknown', 'the printed summary keeps the marker');
  const trail = readFileSync(path.join(e.HERMES_ADMIN_BROKER_DIR, 'audit', 'admin-audit.jsonl'), 'utf8').trim().split('\n');
  assert.equal(JSON.parse(trail.at(-1)).outcome, 'ran-unknown', 'the audit record keeps it too');
  assert.match(state(r).state, /^outcome unknown/);
  r = ready();
  let looks = 0; const t0 = Date.now();
  m.runApproved({ ...opts, clock: () => t0 + (looks++ < 2 ? 0 : 60_000), exec: () => assert.fail('must not run') });
  assert.match(state(r).result.reason, /no longer valid at launch: approval expired/);
  // Josh's signed expiry is checked at launch too, even when the stored lease says there is time left.
  r = fileIn(e, HELD);
  const rec = issue(r, { expires_at: iso(t0 + 2_000) }), f = path.join(e.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`);
  assert.ok(byRecord(r, rec, { env: e, now: t0 }).ok);
  writeFileSync(f, JSON.stringify({ ...JSON.parse(readFileSync(f, 'utf8')), expires: t0 + 10_000 }));
  looks = 0;
  m.runApproved({ ...opts, clock: () => t0 + (looks++ < 2 ? 0 : 5_000), exec: () => assert.fail('must not run') });
  assert.match(state(r).result.reason, /no longer valid at launch: owner approval record refused: expired/);
  r = fileIn(e, HELD);
  assert.ok(byRecord(r, issue(r), { env: e, now: Date.now() - 60_000 }).ok);
  assert.match(state(r).state, /^held/); assert.ok(state(r).approval_ref, 'a lapsed yes leaves the request open to ask again');
});
console.log(`${pass} passed`);
