// Production window CLI (scripts/prod.mjs). Run: node --test test-prod-cli.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { AGENT_ENV_MARKERS, checkProdWriteWindow, verifyChatApprovalBinding } from './hardstops.mjs';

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
