// Production window CLI (scripts/prod.mjs). Run: node --test test-prod-cli.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { generateKeyPairSync, sign } from 'node:crypto';
import { AGENT_ENV_MARKERS, checkProdWriteWindow, verifyChatApprovalBinding } from './hardstops.mjs';
import { canonicalV2 } from './scripts/admin-broker/owner-record.mjs';
import { main as prodMain } from './scripts/prod.mjs';

// JOSA-999 I89: scrub the runner's own agent markers (the in-process checks read process.env).
for (const key of AGENT_ENV_MARKERS) delete process.env[key];
// The verifier lets the host's prod-approval.key file override the test key; point it at a path that does not exist.
process.env.HERMES_PROD_KEY_FILE = path.join(os.tmpdir(), 'josa-999-no-such-prod-approval.key');

const here = path.dirname(fileURLToPath(import.meta.url));
const KEY = 'synthetic-cli-test-key-not-real';
const TG = '999000111';
const AGENT_KEYS = [...AGENT_ENV_MARKERS];

function fixture(t) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'prod-cli-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const winPath = path.join(dir, 'PROD_OPEN.json');
  const base = { ...process.env, HERMES_PROD_OPEN_PATH: winPath };
  for (const k of [...AGENT_KEYS, 'HERMES_APPROVAL_HMAC_KEY', 'JOSH_APPROVER_ID']) delete base[k];
  const cli = (args, extraEnv = {}, { keys = true } = {}) => spawnSync(process.execPath, [path.join(here, 'scripts', 'prod.mjs'), ...args, '--path', winPath], {
    env: { ...base, ...(keys ? { HERMES_APPROVAL_HMAC_KEY: KEY, JOSH_APPROVER_ID: TG } : {}), ...extraEnv }, encoding: 'utf8',
  });
  return { dir, winPath, cli };
}

test('prod.mjs open / status / close round trip (default scope all)', t => {
  const f = fixture(t);
  assert.match(f.cli(['status']).stdout, /Production is OFF/);
  const open = f.cli(['open', '--for', '24h']);
  assert.equal(open.status, 0, open.stderr);
  assert.match(open.stdout, /Production is ON \(all systems\) until/);
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.deepEqual(win.scopes, ['all']);
  assert.equal(Date.parse(win.expires_at) - Date.parse(win.created_at), 24 * 3_600_000);
  for (const scope of ['supabase', 'railway', 'cloudflare']) {
    assert.equal(checkProdWriteWindow({ scope, windowPath: f.winPath, logPath: null, secretKey: KEY, joshApproverId: TG }).allowed, true, scope);
  }
  const st = f.cli(['status']);
  assert.equal(st.status, 0);
  assert.match(st.stdout, /Production is ON \(all systems\) until .*\+08:00/);
  const close = f.cli(['close']);
  assert.equal(close.status, 0, close.stderr);
  assert.equal(existsSync(f.winPath), false);
  assert.match(f.cli(['status']).stdout, /Production is OFF/);
});

test('prod.mjs on / status / off round trip (all production, plain switch)', t => {
  const f = fixture(t);
  assert.match(f.cli(['status']).stdout, /^Production is OFF/);
  const on = f.cli(['on']);
  assert.equal(on.status, 0, on.stderr);
  assert.match(on.stdout, /Production is ON \(all systems\) until/);
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.deepEqual(win.scopes, ['all']);
  assert.equal(Date.parse(win.expires_at) - Date.parse(win.created_at), 2 * 3_600_000);
  assert.match(f.cli(['status']).stdout, /^Production is ON \(all systems\) until .*\+08:00/);
  const longer = f.cli(['on', '--for', '24h']);
  assert.equal(longer.status, 0, longer.stderr);
  const win24 = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.equal(Date.parse(win24.expires_at) - Date.parse(win24.created_at), 24 * 3_600_000);
  assert.match(f.cli(['on', '--for', '25h']).stderr, /at most 24h/);
  const off = f.cli(['off']);
  assert.equal(off.status, 0, off.stderr);
  assert.match(off.stdout, /Production is OFF/);
  assert.equal(existsSync(f.winPath), false);
  assert.match(f.cli(['status']).stdout, /^Production is OFF/);
  assert.equal(f.cli(['on', '--scope', 'railway']).status, 0);
  assert.match(f.cli(['status']).stdout, /^Production is ON for: railway until/);
});

test('prod.mjs on and off refuse when an agent marker is set', t => {
  const f = fixture(t);
  for (const marker of ['CLAUDECODE', 'CODEX_CI', 'HERMES_AGENT']) {
    const r = f.cli(['on'], { [marker]: '1' });
    assert.equal(r.status, 3, marker);
    assert.match(r.stderr, /agent_prod_open_denied/);
    assert.equal(existsSync(f.winPath), false);
  }
  assert.equal(f.cli(['on']).status, 0);
  // Josh, 13 Dec 2026: an agent may switch production off early (default window only; a --path elsewhere is refused).
  const offElsewhere = f.cli(['off'], { CLAUDECODE: '1', HERMES_PROD_OPEN_PATH: f.winPath + '.other' });
  assert.equal(offElsewhere.status, 3);
  assert.equal(existsSync(f.winPath), true);
  const agentOff = f.cli(['off'], { CLAUDECODE: '1' });
  assert.equal(agentOff.status, 0, agentOff.stderr);
  assert.equal(existsSync(f.winPath), false);
});

test('prod.mjs open with named scopes, default 2h, and over-24h refused', t => {
  const f = fixture(t);
  assert.equal(f.cli(['open', '--scope', 'supabase,railway']).status, 0);
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.deepEqual([...win.scopes].sort(), ['railway', 'supabase']);
  assert.equal(Date.parse(win.expires_at) - Date.parse(win.created_at), 2 * 3_600_000);
  assert.equal(checkProdWriteWindow({ scope: 'cloudflare', windowPath: f.winPath, logPath: null, secretKey: KEY, joshApproverId: TG }).allowed, false);
  const g = fixture(t);
  const over = g.cli(['open', '--for', '25h']);
  assert.notEqual(over.status, 0);
  assert.match(over.stderr, /at most 24h/);
  assert.equal(existsSync(g.winPath), false);
});

test('prod.mjs open refuses when an agent marker is set; close is allowed', t => {
  const f = fixture(t);
  for (const marker of ['CLAUDECODE', 'CODEX_CI', 'HERMES_AGENT']) {
    const r = f.cli(['open', '--for', '1h'], { [marker]: '1' });
    assert.notEqual(r.status, 0, marker);
    assert.match(r.stderr, /agent_prod_open_denied/);
    assert.equal(existsSync(f.winPath), false);
  }
  assert.equal(f.cli(['open', '--for', '1h']).status, 0);
  assert.equal(f.cli(['status'], { CLAUDECODE: '1' }).status, 0);
  // Josh, 13 Dec 2026: an agent may close the window early.
  const c = f.cli(['close'], { CLAUDECODE: '1' });
  assert.equal(c.status, 0, c.stderr);
  assert.equal(existsSync(f.winPath), false);
});

test('prod.mjs open refuses without the key or owner id, and never prints the key', t => {
  const f = fixture(t);
  const noKeys = f.cli(['open', '--for', '1h'], {}, { keys: false });
  assert.notEqual(noKeys.status, 0);
  assert.match(noKeys.stderr, /HERMES_APPROVAL_HMAC_KEY/);
  const noId = f.cli(['open', '--for', '1h'], { JOSH_APPROVER_ID: '' });
  assert.notEqual(noId.status, 0);
  assert.equal(existsSync(f.winPath), false);
  const open = f.cli(['open', '--for', '1h']);
  const status = f.cli(['status']);
  const sig = JSON.parse(readFileSync(f.winPath, 'utf8')).signature;
  for (const out of [noKeys, noId, open, status]) {
    assert.ok(!(out.stdout + out.stderr).includes(KEY));
    assert.ok(!(out.stdout + out.stderr).includes(sig));
  }
  assert.match(status.stdout, /signature valid/);
});

test('prod.mjs approve-in-chat: an agent opens a signed window of at most 2h with Josh\'s words, key never shown', t => {
  const f = fixture(t);
  const keyFile = path.join(f.dir, 'secrets', 'prod-approval.key');
  const env = { CLAUDECODE: '1', HERMES_PROD_KEY_FILE: keyFile, LOCALAPPDATA: f.dir };
  const chat = (args, extra = {}) => f.cli(['approve-in-chat', ...args], { ...env, ...extra }, { keys: false });
  const ok = chat(['--quote', 'Yes, switch production on', '--where', 'Claude app, 13 Dec 06:20 AWST']);
  assert.equal(ok.status, 0, ok.stderr);
  assert.match(ok.stdout, /Production is ON \(all systems\) until .*Josh's chat approval \("Yes, switch production on"/);
  assert.ok(existsSync(keyFile), 'key file created when missing');
  const key = readFileSync(keyFile, 'utf8').trim();
  assert.ok(!ok.stdout.includes(key) && !ok.stderr.includes(key), 'key never printed');
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.equal(Date.parse(win.expires_at) - Date.parse(win.created_at), 2 * 3_600_000);
  assert.match(win.opened_by, /^chat:CLAUDECODE$/);
  assert.equal(win.approved_quote, 'Yes, switch production on');
  assert.equal(verifyChatApprovalBinding(win), true);
  assert.equal(verifyChatApprovalBinding({ ...win, approved_quote: 'something else' }), false, 'edited words break the signed binding');
  assert.equal(checkProdWriteWindow({ scope: 'railway', windowPath: f.winPath, logPath: null, secretKey: key, joshApproverId: TG }).allowed, true);
  assert.equal(checkProdWriteWindow({ scope: 'railway', windowPath: f.winPath, logPath: null, secretKey: 'other-key', joshApproverId: TG }).allowed, false, 'signature bound to the key file');
  const st = f.cli(['status'], { HERMES_PROD_KEY_FILE: keyFile }, { keys: false });
  assert.match(st.stdout, /signature valid; opened on Josh's chat approval/, 'status verifies with the key file');
  assert.match(readFileSync(path.join(f.dir, 'hermes', 'prod-chat-approvals.jsonl'), 'utf8'), /"approval_sha256":"[0-9a-f]{64}","quote":"Yes, switch production on"/);
  // One yes, one window: an open window is never replaced, and the same words are refused again later.
  assert.match(chat(['--quote', 'another yes', '--where', 'chat']).stderr, /already on until/);
  assert.equal(f.cli(['off']).status, 0);
  assert.match(chat(['--quote', 'Yes, switch production on', '--where', 'Claude app, 13 Dec 06:20 AWST']).stderr, /already opened a production window/);
  // Reuses the existing key file; named scopes and shorter windows work.
  assert.equal(chat(['--quote', 'ok for railway', '--where', 'chat 2', '--for', '30m', '--scope', 'railway']).status, 0);
  assert.equal(readFileSync(keyFile, 'utf8').trim(), key);
  assert.match(f.cli(['status'], {}, { keys: false }).stdout, /^Production is ON for: railway until/);
  assert.equal(f.cli(['off']).status, 0);
  // Longer than 2h, missing words or source, over-long text and --by are refused.
  assert.match(chat(['--quote', 'ok', '--where', 'chat 3', '--for', '3h']).stderr, /at most 2h/);
  assert.match(chat(['--where', 'chat']).stderr, /exact words/);
  assert.match(chat(['--quote', 'yes']).stderr, /exact words/);
  assert.match(chat(['--quote', 'y'.repeat(2001), '--where', 'chat']).stderr, /limited to 2000/);
  assert.match(chat(['--quote', 'ok', '--where', 'chat', '--by', 'someone']).stderr, /unknown option: --by/);
  // An inherited env key is persisted to the missing key file (Codex review, PR 335).
  const keyFile2 = path.join(f.dir, 'secrets2', 'prod-approval.key');
  assert.equal(chat(['--quote', 'ok env', '--where', 'chat 4'], { HERMES_PROD_KEY_FILE: keyFile2, HERMES_APPROVAL_HMAC_KEY: 'inherited-env-key' }).status, 0);
  assert.equal(readFileSync(keyFile2, 'utf8').trim(), 'inherited-env-key');
  assert.equal(f.cli(['off']).status, 0);
  // Josh's off switch.
  writeFileSync(path.join(f.dir, 'hermes', 'prod-chat-approvals.off'), '');
  const off = chat(['--quote', 'ok 5', '--where', 'chat 5']);
  assert.equal(off.status, 2);
  assert.match(off.stderr, /switched chat approvals for production off/);
  // The owner-only switch still refuses agents.
  assert.equal(f.cli(['on'], { CLAUDECODE: '1' }).status, 3);
});

// JOSA-1147 (plan F2): approve-in-chat --record takes a signed v2 owner record instead of an unsigned typed quote.
const fxPath = path.join(here, 'scripts', 'admin-broker', 'fixtures', 'owner-record-prod-python.json');
const mkKey = () => { const { publicKey, privateKey } = generateKeyPairSync('ed25519'); return { privateKey, raw: publicKey.export({ format: 'der', type: 'spki' }).subarray(-32).toString('base64') }; };
const NOW = Date.parse('2026-12-19T10:05:00+00:00');
const resign = (rec, privateKey) => { const r = { ...rec }; delete r.sig; r.sig = sign(null, canonicalV2(r), privateKey).toString('base64'); return r; };

function recFixture(t, { pub = {} } = {}) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'prod-rec-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const winPath = path.join(dir, 'PROD_OPEN.json');
  const keysPath = path.join(dir, 'pubkeys.json');
  writeFileSync(keysPath, JSON.stringify(pub));
  const env = { CLAUDECODE: '1', LOCALAPPDATA: dir, HERMES_PROD_KEY_FILE: path.join(dir, 'secrets', 'prod-approval.key'), OWNER_APPROVAL_PUBKEYS_PATH: keysPath };
  const run = (args, e = {}, now = NOW) => {
    let out = '', errs = '';
    const code = prodMain(['approve-in-chat', ...args, '--path', winPath], { now, env: { ...env, ...e }, log: m => { out += `${m}\n`; }, err: m => { errs += `${m}\n`; } });
    return { code, out, errs };
  };
  const nothingWritten = () => !existsSync(winPath) && !existsSync(path.join(dir, 'hermes'));
  return { dir, winPath, env, run, nothingWritten };
}
const lifetime = f => { const w = JSON.parse(readFileSync(f.winPath, 'utf8')); return Date.parse(w.expires_at) - Date.parse(w.created_at); };

test('approve-in-chat --record: Python-made prod record opens production for min(--for, record expiry, 2h)', t => {
  const fx = JSON.parse(readFileSync(fxPath, 'utf8'));
  const f = recFixture(t, { pub: fx.public_keys });
  const ok = f.run(['--record', JSON.stringify(fx.typed)], {}, fx.now_ms);
  assert.equal(ok.code, 0, ok.errs);
  assert.match(ok.out, /Production is ON \(all systems\)/);
  assert.equal(lifetime(f), 45 * 60_000, 'record expires in 45 minutes, shorter than the 2h default');
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.match(win.approved_quote, /rec-prod-typed-1/);
  assert.equal(verifyChatApprovalBinding(win), true);
  assert.match(f.run(['--record', JSON.stringify(fx.typed)], {}, fx.now_ms).errs, /already on|already opened/);
  // A record from a file path; --for shorter than the record wins; the record's services are enough for a service scope.
  rmSync(f.winPath);
  const file = path.join(f.dir, 'rec.json');
  writeFileSync(file, JSON.stringify(fx.services));
  assert.equal(f.run(['--record', file, '--scope', 'railway,supabase', '--for', '30m'], {}, fx.now_ms).code, 0);
  assert.equal(lifetime(f), 30 * 60_000);
  rmSync(f.winPath);
  rmSync(path.join(f.dir, 'hermes'), { recursive: true });
  assert.equal(f.run(['--record', file, '--scope', 'railway,supabase'], {}, fx.now_ms).code, 0);
  assert.equal(lifetime(f), 2 * 3_600_000, 'capped at 2h though the record lasts 2h55m');
  // Services outside the record, and "all" without a prod target, are refused.
  const g = recFixture(t, { pub: fx.public_keys });
  assert.equal(g.run(['--record', file, '--scope', 'cloudflare'], {}, fx.now_ms).code, 3);
  assert.equal(g.run(['--record', file], {}, fx.now_ms).code, 3);
  assert.ok(g.nothingWritten());
  // A card is allowed for a low-risk switch when the question matches.
  assert.equal(g.run(['--record', JSON.stringify(fx.card)], {}, fx.now_ms).code, 0);
  assert.equal(lifetime(g), 60 * 60_000);
});

test('approve-in-chat --record: refused with exit 3 and nothing written', t => {
  const owner = mkKey(), stranger = mkKey();
  const f = recFixture(t, { pub: { 'owner-key': owner.raw } });
  const base = { v: 1, id: 'rec-r', kind: 'typed', claude_msg_id: 'msg-r', said_at: new Date(NOW - 60_000).toISOString(), issued_at: new Date(NOW - 30_000).toISOString(),
    expires_at: new Date(NOW + 3_600_000).toISOString(), scope: { targets: ['prod'], steps: ['prod-on'] }, risk: 'low', key_id: 'owner-key',
    words: 'yes, switch production on', taken_by: 'fixture-owner-channel' };
  const card = { id: 'card-1', question: 'Switch production on?', option: 'Yes' };
  const noWords = r => { const { words, ...rest } = r; return rest; }; // drop words BEFORE signing, so the signature is valid
  const cardRec = over => resign(noWords({ ...base, kind: 'card', card, ...over }), owner.privateKey);
  const cases = {
    expired: ['expired', resign({ ...base, said_at: new Date(NOW - 7_200_000).toISOString(), expires_at: new Date(NOW - 60_000).toISOString() }, owner.privateKey)],
    'wrong scope target': ['scope-mismatch', resign({ ...base, scope: { targets: ['staging'], steps: ['prod-on'] } }, owner.privateKey)],
    'wrong scope step': ['scope-mismatch', resign({ ...base, scope: { targets: ['prod'], steps: ['admin-run'] } }, owner.privateKey)],
    'wrong key': ['bad-signature', resign(base, stranger.privateKey)],
    'unknown key id': ['unknown-key', resign({ ...base, key_id: 'other-key' }, owner.privateKey)],
    tampered: ['bad-signature', { ...resign(base, owner.privateKey), words: 'yes, switch production on, and everything else' }],
    'owner-only': ['estop-josh-only', resign({ ...base, words: 'please release the estop' }, owner.privateKey)],
    'card for hard line': ['hard-line-needs-typed-words', cardRec({ risk: 'hard_line' })],
    'negative card option': ['card-not-affirmative', cardRec({ card: { ...card, option: 'No, do not' } })],
    'card wrong question': ['card-question-mismatch', cardRec({ card: { ...card, question: 'Something else?' } })],
    'self-signed taken_by': ['self-approval', resign({ ...base, taken_by: 'claude-cli' }, owner.privateKey)],
    'self-signed key_id': ['self-approval', resign({ ...base, key_id: 'claude-code' }, owner.privateKey)],
    'self-signed padded/uppercase': ['self-approval', resign({ ...base, taken_by: ' Claude ' }, owner.privateKey)],
  };
  for (const [name, [reason, rec]] of Object.entries(cases)) {
    const keys = name === 'self-signed key_id' ? { 'claude-code': owner.raw } : { 'owner-key': owner.raw };
    writeFileSync(f.env.OWNER_APPROVAL_PUBKEYS_PATH, JSON.stringify(keys));
    const r = f.run(['--record', JSON.stringify(rec)]);
    assert.equal(r.code, 3, `${name}: ${r.errs}`);
    assert.ok(r.errs.includes(reason === 'self-approval' ? 'self-approval refused' : `refused: ${reason}`), `${name}: expected ${reason}, got ${r.errs}`);
    assert.ok(f.nothingWritten(), name);
  }
  // Sanity: the unmodified record is accepted, so each refusal above is down to its one change.
  writeFileSync(f.env.OWNER_APPROVAL_PUBKEYS_PATH, JSON.stringify({ 'owner-key': owner.raw }));
  assert.equal(f.run(['--record', JSON.stringify(resign(base, owner.privateKey))]).code, 0);
});

test('approve-in-chat --record: no key file, bad input, and mixing with --quote are refused', t => {
  const owner = mkKey();
  const f = recFixture(t, { pub: { 'owner-key': owner.raw } });
  const good = resign({ v: 1, id: 'rec-m', kind: 'typed', claude_msg_id: 'm', said_at: new Date(NOW - 60_000).toISOString(), expires_at: new Date(NOW + 600_000).toISOString(),
    scope: { targets: ['prod'], steps: ['prod-on'] }, risk: 'low', key_id: 'owner-key', words: 'yes' }, owner.privateKey);
  assert.equal(f.run(['--record', JSON.stringify(good)], { OWNER_APPROVAL_PUBKEYS_PATH: '' }).code, 3);
  assert.equal(f.run(['--record', '{not json']).code, 3);
  assert.equal(f.run(['--record', path.join(f.dir, 'missing.json')]).code, 3);
  assert.equal(f.run(['--record', JSON.stringify(good), '--quote', 'yes', '--where', 'chat']).code, 2);
  assert.ok(f.nothingWritten());
});
