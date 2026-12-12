// Production window CLI (scripts/prod.mjs). Run: node --test test-prod-cli.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { checkProdWriteWindow } from './hardstops.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const KEY = 'synthetic-cli-test-key-not-real';
const TG = '999000111';
const AGENT_KEYS = ['CLAUDECODE', 'CODEX_CI', 'CODEX_SANDBOX', 'ANTIGRAVITY_AGENT', 'HERMES_AGENT', 'OPENCLAW_AGENT', 'PAPERCLIP_RUN_ID'];

function fixture(t) {
  const dir = mkdtempSync(path.join(os.tmpdir(), 'prod-cli-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const winPath = path.join(dir, 'PROD_OPEN.json');
  const base = { ...process.env, HERMES_PROD_OPEN_PATH: winPath };
  for (const k of [...AGENT_KEYS, 'HERMES_APPROVAL_HMAC_KEY', 'JOSH_TELEGRAM_ID']) delete base[k];
  const cli = (args, extraEnv = {}, { keys = true } = {}) => spawnSync(process.execPath, [path.join(here, 'scripts', 'prod.mjs'), ...args, '--path', winPath], {
    env: { ...base, ...(keys ? { HERMES_APPROVAL_HMAC_KEY: KEY, JOSH_TELEGRAM_ID: TG } : {}), ...extraEnv }, encoding: 'utf8',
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
    assert.equal(checkProdWriteWindow({ scope, windowPath: f.winPath, logPath: null, secretKey: KEY, joshTelegramId: TG }).allowed, true, scope);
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
  const off = f.cli(['off'], { CLAUDECODE: '1' });
  assert.equal(off.status, 3);
  assert.equal(existsSync(f.winPath), true);
  assert.equal(f.cli(['off']).status, 0);
});

test('prod.mjs open with named scopes, default 2h, and over-24h refused', t => {
  const f = fixture(t);
  assert.equal(f.cli(['open', '--scope', 'supabase,railway']).status, 0);
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.deepEqual([...win.scopes].sort(), ['railway', 'supabase']);
  assert.equal(Date.parse(win.expires_at) - Date.parse(win.created_at), 2 * 3_600_000);
  assert.equal(checkProdWriteWindow({ scope: 'cloudflare', windowPath: f.winPath, logPath: null, secretKey: KEY, joshTelegramId: TG }).allowed, false);
  const g = fixture(t);
  const over = g.cli(['open', '--for', '25h']);
  assert.notEqual(over.status, 0);
  assert.match(over.stderr, /at most 24h/);
  assert.equal(existsSync(g.winPath), false);
});

test('prod.mjs open and close refuse when an agent marker is set', t => {
  const f = fixture(t);
  for (const marker of ['CLAUDECODE', 'CODEX_CI', 'HERMES_AGENT']) {
    const r = f.cli(['open', '--for', '1h'], { [marker]: '1' });
    assert.notEqual(r.status, 0, marker);
    assert.match(r.stderr, /agent_prod_open_denied/);
    assert.equal(existsSync(f.winPath), false);
  }
  assert.equal(f.cli(['open', '--for', '1h']).status, 0);
  const c = f.cli(['close'], { CLAUDECODE: '1' });
  assert.notEqual(c.status, 0);
  assert.equal(existsSync(f.winPath), true);
  assert.equal(f.cli(['status'], { CLAUDECODE: '1' }).status, 0);
});

test('prod.mjs open refuses without the key or owner id, and never prints the key', t => {
  const f = fixture(t);
  const noKeys = f.cli(['open', '--for', '1h'], {}, { keys: false });
  assert.notEqual(noKeys.status, 0);
  assert.match(noKeys.stderr, /HERMES_APPROVAL_HMAC_KEY/);
  const noId = f.cli(['open', '--for', '1h'], { JOSH_TELEGRAM_ID: '' });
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
  const ok = f.cli(['approve-in-chat', '--quote', 'Yes, switch production on', '--where', 'Claude app, 13 Dec 06:20 AWST'], env, { keys: false });
  assert.equal(ok.status, 0, ok.stderr);
  assert.match(ok.stdout, /Production is ON \(all systems\) until .*Josh's chat approval \("Yes, switch production on"/);
  assert.ok(existsSync(keyFile), 'key file created when missing');
  const key = readFileSync(keyFile, 'utf8').trim();
  assert.ok(!ok.stdout.includes(key) && !ok.stderr.includes(key), 'key never printed');
  const win = JSON.parse(readFileSync(f.winPath, 'utf8'));
  assert.equal(Date.parse(win.expires_at) - Date.parse(win.created_at), 2 * 3_600_000);
  assert.match(win.opened_by, /^chat:CLAUDECODE$/);
  assert.equal(win.approved_quote, 'Yes, switch production on');
  assert.equal(checkProdWriteWindow({ scope: 'railway', windowPath: f.winPath, logPath: null, secretKey: key, joshTelegramId: TG }).allowed, true);
  assert.equal(checkProdWriteWindow({ scope: 'railway', windowPath: f.winPath, logPath: null, secretKey: 'other-key', joshTelegramId: TG }).allowed, false, 'signature bound to the key file');
  const log = readFileSync(path.join(f.dir, 'hermes', 'prod-chat-approvals.jsonl'), 'utf8');
  assert.match(log, /"quote":"Yes, switch production on"/);
  // Reuses the existing key file; named scopes and shorter windows work; longer than 2h, no words, or no source are refused.
  assert.equal(f.cli(['approve-in-chat', '--quote', 'ok', '--where', 'chat', '--for', '30m', '--scope', 'railway'], env, { keys: false }).status, 0);
  assert.equal(readFileSync(keyFile, 'utf8').trim(), key);
  assert.match(f.cli(['status'], {}, { keys: false }).stdout, /^Production is ON for: railway until/);
  assert.match(f.cli(['approve-in-chat', '--quote', 'ok', '--where', 'chat', '--for', '3h'], env, { keys: false }).stderr, /at most 2h/);
  assert.match(f.cli(['approve-in-chat', '--where', 'chat'], env, { keys: false }).stderr, /exact words/);
  assert.match(f.cli(['approve-in-chat', '--quote', 'yes'], env, { keys: false }).stderr, /exact words/);
  // An inherited env key is persisted to the missing key file (Codex review, PR 335).
  const keyFile2 = path.join(f.dir, 'secrets2', 'prod-approval.key');
  assert.equal(f.cli(['approve-in-chat', '--quote', 'ok', '--where', 'chat'], { ...env, HERMES_PROD_KEY_FILE: keyFile2, HERMES_APPROVAL_HMAC_KEY: 'inherited-env-key' }, { keys: false }).status, 0);
  assert.equal(readFileSync(keyFile2, 'utf8').trim(), 'inherited-env-key');
  // Josh's off switch.
  writeFileSync(path.join(f.dir, 'hermes', 'prod-chat-approvals.off'), '');
  const off = f.cli(['approve-in-chat', '--quote', 'ok', '--where', 'chat'], env, { keys: false });
  assert.equal(off.status, 2);
  assert.match(off.stderr, /switched chat approvals for production off/);
  // The owner-only switch still refuses agents.
  assert.equal(f.cli(['on'], { CLAUDECODE: '1' }).status, 3);
});
