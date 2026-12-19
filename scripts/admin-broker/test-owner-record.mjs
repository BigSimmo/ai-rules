// JOSA-1142 (plan F2): the admin broker takes owner approval for a non-routine request only as a signed v2 record.
// Run: node scripts/admin-broker/test-owner-record.mjs
import assert from 'node:assert/strict';
import { generateKeyPairSync, sign } from 'node:crypto';
import { mkdtempSync, readFileSync, writeFileSync } from 'node:fs';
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
const HELD = 'Set-NetFirewallProfile -All -Enabled False';     // on the hold list: not routine
const ROUTINE = 'Restart-Service -Name Spooler';
let n = 0;
const file = (command, by = 'codex') => { const r = m.createRequest(command, { by, env: { ...env, HERMES_ADMIN_BROKER_DIR: path.join(tmp, 'broker') } }); assert.ok(r.ok, r.reason); return r; };
const sign2 = (rec, key = owner.privateKey) => { const body = { ...rec }; delete body.sig; return { ...body, sig: sign(null, v.canonicalV2(body), key).toString('base64') }; };
const issue = (r, over = {}, key) => {
  const q = m.adminApprovalRequest(r.request, r.requestSha256);
  return sign2({ v: 1, id: `rec-${++n}`, kind: 'typed', claude_msg_id: `msg-${n}`, said_at: iso(NOW - 60_000), issued_at: iso(NOW - 50_000),
    expires_at: iso(NOW + 10 * 60_000), scope: { targets: [q.target], steps: [q.step] }, risk: 'low', key_id: 'owner-key',
    words: 'yes, run it', taken_by: 'owner-channel', ...over }, key);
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
    const qq = m.adminApprovalRequest(req.request, req.requestSha256);
    const rec = issue(req, { kind: 'card', words: undefined, card: { id: 'card-1', question: qq.question, option }, ...over });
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
    const r = file(ROUTINE), q = m.adminApprovalRequest(r.request, r.requestSha256);
    refused(byRecord(r, issue(r, { kind: 'card', words: undefined, card: { id: 'card-2', question: q.question, option } })), /card-not-affirmative/);
  }
  const r = file(ROUTINE);
  refused(byRecord(r, issue(r, { kind: 'card', words: undefined, card: { id: 'card-2', question: 'Something else?', option: 'Yes' } })), /card-question-mismatch/);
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
t('recordProblem itself refuses a requester who is also the record taker (by == requester), and an empty by', () => {
  const r = file(HELD, 'codex');
  const rec = issue(r);
  assert.match(m.recordProblem(rec, r.request, r.requestSha256, 'codex', { env, now: NOW }), /self-approval/);
  assert.match(m.recordProblem(rec, r.request, r.requestSha256, 'Codex!', { env, now: NOW }), /self-approval/);
  assert.match(m.recordProblem(rec, r.request, r.requestSha256, '', { env, now: NOW }), /different agent/);
  assert.equal(m.recordProblem(rec, r.request, r.requestSha256, 'second-agent', { env, now: NOW }), '');
});
t('a stored record approval whose approver is the requester is refused at run time', () => {
  const r = file(HELD, 'codex');
  const rec = issue(r);
  writeFileSync(path.join(base.HERMES_ADMIN_BROKER_DIR, 'approvals', `${r.id}.json`), JSON.stringify({ id: r.id, sha256: r.request.sha256, request_sha256: r.requestSha256,
    expires: NOW + 60_000, kind: 'record', record: rec, by: 'codex' }));
  let out;
  for (let i = 0; i < 5 && !(out = m.runApproved({ key: null, exec: () => assert.fail('must not run'), env, hardstopOpts: { estopPath: path.join(tmp, 'no-estop') } }).find(o => o.id === r.id)); i++);
  assert.equal(out.ran, false);
  assert.match(out.reason, /self-approval/);
});
t('approveByRecord keeps the right expiry for a +0800 offset expires_at (v2Time, not Date.parse)', () => {
  const r = file(HELD);
  const want = NOW + 5 * 60_000;
  const local = new Date(want + 8 * 3600_000).toISOString().slice(0, 19) + '+0800';   // same instant, written in +0800 without a colon
  const res = byRecord(r, issue(r, { expires_at: local }), { now: NOW });
  assert.ok(res.ok, res.reason);
  assert.equal(res.expires, Math.floor(want / 1000) * 1000);
  assert.equal(v.v2Time(local, 'expires_at'), Math.floor(want / 1000) * 1000);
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
});
console.log(`${pass} passed`);
