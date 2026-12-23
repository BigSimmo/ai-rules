#!/usr/bin/env node
// Offline tests for agentvault/agentvault-mcp.mjs. The 1Password CLI is always a mock: no real op call is made.
// POSIX only (the mock op is an executable script); the Windows-only spawn path is exercised on the PC after approval.
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { chmodSync, mkdtempSync, readFileSync, writeFileSync, existsSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  ALLOWED_VAULTS, buildChildEnv, buildOpEnv, createVault, redact, resolveVaultSelector, validateEnvName, validateItemRef,
  opVersionAllowed, parseOpVersion, TOOLS, shellInvocation, strictArgs, hostOfItemUrl,
} from './agentvault-mcp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const SERVER = path.join(HERE, 'agentvault-mcp.mjs');
const posix = process.platform !== 'win32';
// Synthetic service-account shape for the mock CLI and token redactor.
const TOKEN = 'ops_' + 'agentvault_fixture_'.repeat(4);
const API = ALLOWED_VAULTS[0], WEB = ALLOWED_VAULTS[1];
const PERSONAL_ID = 'zzzzzzzzzzzzzzzzzzzzzzzzzz';
const SECRET = 'agentvault-synthetic-item-value';
const id = c => c.repeat(26);

function baseScenario() {
  return {
    version: '2.30.3',
    whoami: { url: 'https://my.1password.com/', integration_id: 'X', user_type: 'SERVICE_ACCOUNT' },
    vaults: [{ id: API.id, name: API.name }, { id: WEB.id, name: WEB.name }],
    items: {
      [API.id]: [
        { id: id('a'), title: 'OpenAI key', category: 'API_CREDENTIAL', vault: { id: API.id } },
        { id: id('b'), title: 'Dup', category: 'API_CREDENTIAL', vault: { id: API.id } },
        { id: id('c'), title: 'Dup', category: 'API_CREDENTIAL', vault: { id: API.id } },
        { id: id('d'), title: 'Short', category: 'API_CREDENTIAL', vault: { id: API.id } },
        { id: id('o'), title: 'Login with OTP', category: 'LOGIN', vault: { id: API.id }, urls: [{ href: 'https://otp.example.net/login' }] },
        { id: id('n'), title: 'Hidden OTP', category: 'LOGIN', vault: { id: API.id } },
        { id: id('k'), title: 'Test card item', category: 'CREDIT_CARD', vault: { id: API.id } },
        // op must never return this, but if it does it is dropped.
        { id: id('p'), title: 'Bank (leaked)', category: 'LOGIN', vault: { id: PERSONAL_ID } },
      ],
      [WEB.id]: [
        { id: id('w'), title: 'Example login', category: 'LOGIN', vault: { id: WEB.id }, urls: [{ primary: true, href: 'https://example.com/login?next=/x#frag' }] },
      ],
    },
    details: {
      [id('a')]: { id: id('a'), vault: { id: API.id }, fields: [{ id: 'credential', label: 'credential', type: 'CONCEALED', value: SECRET }] },
      [id('d')]: { id: id('d'), vault: { id: API.id }, fields: [{ id: 'credential', label: 'credential', value: 'abc' }] },
      [id('o')]: { id: id('o'), title: 'Login with OTP', category: 'LOGIN', vault: { id: API.id }, urls: [{ href: 'https://otp.example.net/login' }], fields: [
        { id: 'credential', label: 'credential', type: 'CONCEALED', value: SECRET },
        { id: 'totp', label: 'one-time password', type: 'OTP', value: 'AB2DEFGH23JKLMN2', totp: '482915' },
      ] },
      [id('n')]: { id: id('n'), title: 'Hidden OTP', category: 'LOGIN', vault: { id: API.id }, fields: [
        { id: 'notes', label: 'notes', type: 'OTP', value: 'AB2DEFGH23JKLMN2', totp: '482915' },
      ] },
      [id('k')]: { id: id('k'), title: 'Test card item', category: 'CREDIT_CARD', vault: { id: API.id }, fields: [
        { id: 'credential', label: 'credential', type: 'CONCEALED', value: SECRET },
      ] },
    },
    fail: null,
  };
}

// A mock `op` that reads its scenario from beside itself and logs every call (argv + env) beside itself.
function mockOp(scenario) {
  const dir = mkdtempSync(path.join(tmpdir(), 'av-mock-'));
  writeFileSync(path.join(dir, 'scenario.json'), JSON.stringify(scenario));
  const bin = path.join(dir, 'op');
  writeFileSync(bin, `#!${process.execPath}
const fs = require('fs'), p = require('path');
const dir = p.dirname(process.argv[1]);
const sc = JSON.parse(fs.readFileSync(p.join(dir, 'scenario.json'), 'utf8'));
const a = process.argv.slice(2);
fs.appendFileSync(p.join(dir, 'calls.jsonl'), JSON.stringify({ argv: a, env: process.env }) + '\\n');
const out = v => { process.stdout.write(typeof v === 'string' ? v : JSON.stringify(v)); process.exit(0); };
if (sc.fail && (!sc.fail.on || a.join(' ').startsWith(sc.fail.on))) { process.stderr.write(sc.fail.stderr); process.exit(1); }
if (a[0] === '--version') out(sc.version + '\\n');
if (a[0] === 'whoami') { if (sc.whoami_signed_out) { process.stderr.write('[ERROR] account is not signed in'); process.exit(1); } out(sc.whoami); }
if (a[0] === 'account' && a[1] === 'list') out(sc.accounts || []);
if (a[0] === 'vault' && a[1] === 'list') out(sc.vaults);
if (a[0] === 'item' && a[1] === 'list') out(sc.items[a[a.indexOf('--vault') + 1]] || []);
if (a[0] === 'item' && a[1] === 'create') { const input = fs.readFileSync(0, 'utf8'); fs.appendFileSync(p.join(dir, 'creates.jsonl'), JSON.stringify({ argv: a, input }) + '\\n'); const tpl = JSON.parse(input); if (sc.save_new) { const nid = 'n'.repeat(26); const v = a[a.indexOf('--vault') + 1]; if (!sc.create_loses) { if (a.some(x => x.startsWith('--generate-password'))) tpl.fields.push({ id: 'password', purpose: 'PASSWORD', label: 'password', type: 'CONCEALED', value: sc.same_password ? 'old-password' : 'GENERATED-SECRET' }); const made = { ...tpl, id: nid, version: 1, ...sc.new_top }; if (sc.new_field) made.fields[0] = { ...made.fields[0], ...sc.new_field }; if (sc.extra_field) made.fields.push(sc.extra_field); sc.details[nid] = made; } (sc.items[v] ||= []).push({ id: nid, title: tpl.title, category: tpl.category, vault: { id: v } }); if (sc.swap_file) { fs.rmSync(sc.swap_file); fs.writeFileSync(sc.swap_file, 'someone-elses-file'); } if (sc.fail_last) sc.fail_get = true; if (sc.rotate) { const o = sc.details[sc.rotate]; o.version += 1; o.fields[1].value = 'rotated-by-someone'; } fs.writeFileSync(p.join(dir, 'scenario.json'), JSON.stringify(sc)); out({ id: nid }); } out({ ...tpl, id: 'q'.repeat(26), fields: [...(tpl.fields || []), { id: 'password', value: 'ECHOED-SECRET-' + (a.some(x => x.startsWith('--generate-password')) ? 'GENERATED' : 'X') }] }); }
if (a[0] === 'item' && a[1] === 'edit') { fs.appendFileSync(p.join(dir, 'edits.jsonl'), JSON.stringify({ argv: a }) + '\\n'); out({ id: a[2] }); } // nothing should ever get here
if (a[0] === 'item' && a[1] === 'get') { if (sc.fail_get && a[2] !== 'n'.repeat(26)) { process.stderr.write('timeout'); process.exit(1); } const d = sc.details[a[2]]; if (d) out(d); process.stderr.write('[ERROR] item not found'); process.exit(1); }
process.stderr.write('[ERROR] unknown command'); process.exit(1);
`);
  chmodSync(bin, 0o755);
  const calls = () => (existsSync(path.join(dir, 'calls.jsonl')) ? readFileSync(path.join(dir, 'calls.jsonl'), 'utf8').trim().split('\n').filter(Boolean).map(l => JSON.parse(l)) : []);
  const update = fn => { const s = JSON.parse(readFileSync(path.join(dir, 'scenario.json'), 'utf8')); fn(s); writeFileSync(path.join(dir, 'scenario.json'), JSON.stringify(s)); };
  const creates = () => (existsSync(path.join(dir, 'creates.jsonl')) ? readFileSync(path.join(dir, 'creates.jsonl'), 'utf8').trim().split('\n').filter(Boolean).map(l => JSON.parse(l)) : []);
  const edits = () => (existsSync(path.join(dir, 'edits.jsonl')) ? readFileSync(path.join(dir, 'edits.jsonl'), 'utf8').trim().split('\n').filter(Boolean).map(l => JSON.parse(l)) : []);
  return { bin, dir, calls, update, creates, edits };
}
function vaultWith(scenario = baseScenario(), extraEnv = {}) {
  const m = mockOp(scenario);
  const env = { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: m.bin, AGENTVAULT_CACHE_TTL_MS: '60000', ...extraEnv };
  return { v: createVault({ env }), m, env };
}
const refuses = async (p, re) => assert.rejects(p, e => { assert.match(e.message, re); return true; });

// ------------------------------------------------------------ pure helpers

test('vault selector is an exact allowlist: aliases, pinned IDs and exact names only', () => {
  assert.equal(resolveVaultSelector('api-keys')[0].id, API.id);
  assert.equal(resolveVaultSelector(API.name)[0].id, API.id);
  assert.equal(resolveVaultSelector(WEB.id)[0].id, WEB.id);
  assert.equal(resolveVaultSelector('all', { allowAll: true }).length, 2);
  for (const bad of ['Personal', 'personal', 'agent api keys', 'AGENT API KEYS', 'Agent API Keys ', '\u0410gent API Keys' /* Cyrillic A */,
    'Agent\u00a0API Keys', 'Agent API Keys\u200b', 'op://Agent API Keys', PERSONAL_ID, API.id.toUpperCase(), 'all', '*', '']) {
    assert.throws(() => resolveVaultSelector(bad), /allowlist|must be/, `must refuse ${JSON.stringify(bad)}`);
  }
  assert.throws(() => resolveVaultSelector({ id: API.id }), /string/);
});

test('item refs refuse op:// references, flags and control characters', () => {
  for (const bad of ['op://Personal/Bank/password', 'OP://Agent API Keys/x/credential', 'op:Personal', ' --vault=Personal', '-x',
    'a\nb', 'x\u0000', 'https://evil/x', '', '   ', 'x'.repeat(201)]) {
    assert.throws(() => validateItemRef(bad), Error, `must refuse ${JSON.stringify(bad)}`);
  }
  assert.equal(validateItemRef('OpenAI key'), 'OpenAI key');
});

test('env names: OP_* and loader/shell variables can never carry a secret', () => {
  for (const bad of ['OP_SERVICE_ACCOUNT_TOKEN', 'op_connect_token', 'OP_SESSION_my', 'PATH', 'Path', 'NODE_OPTIONS', 'LD_PRELOAD', 'BASH_ENV',
    'AGENTVAULT_OP_PATH', 'GIT_ASKPASS', '1BAD', 'A-B', 'A B', '']) {
    assert.throws(() => validateEnvName(bad), Error, `must refuse ${bad}`);
  }
  assert.equal(validateEnvName('OPENAI_API_KEY'), 'OPENAI_API_KEY');
});

test('op env is built from scratch: only our token, desktop app off, private config dir, no other OP_*', () => {
  const parent = { PATH: '/bin', OP_ACCOUNT: 'my.1password.com', OP_SESSION_abc: 's', OP_CONNECT_HOST: 'http://c', OP_CONNECT_TOKEN: 'ct',
    OP_LOAD_DESKTOP_APP_SETTINGS: 'true', OP_BIOMETRIC_UNLOCK_ENABLED: 'true', OP_CONFIG_DIR: '/home/x/.config/op', OP_SERVICE_ACCOUNT_TOKEN: 'ops_other',
    HOME: '/home/x', SECRET_THING: 'nope' };
  const env = buildOpEnv(parent, TOKEN, '/tmp/private');
  assert.equal(env.OP_SERVICE_ACCOUNT_TOKEN, TOKEN);
  assert.equal(env.OP_LOAD_DESKTOP_APP_SETTINGS, 'false');
  assert.equal(env.OP_BIOMETRIC_UNLOCK_ENABLED, 'false');
  assert.equal(env.OP_CONFIG_DIR, '/tmp/private');
  assert.equal(env.HOME, '/tmp/private');
  for (const k of ['OP_ACCOUNT', 'OP_SESSION_abc', 'OP_CONNECT_HOST', 'OP_CONNECT_TOKEN', 'SECRET_THING']) assert.equal(env[k], undefined, k);
  assert.deepEqual(Object.keys(env).filter(k => k.startsWith('OP_')).sort(),
    ['OP_BIOMETRIC_UNLOCK_ENABLED', 'OP_CACHE', 'OP_CONFIG_DIR', 'OP_LOAD_DESKTOP_APP_SETTINGS', 'OP_SERVICE_ACCOUNT_TOKEN']);
});

test('child env strips every OP_* (any case) and AGENTVAULT_*, keeps the rest, adds only injected values', () => {
  const env = buildChildEnv({ PATH: '/bin', OP_SERVICE_ACCOUNT_TOKEN: TOKEN, op_service_account_token: TOKEN, Op_Connect_Token: 'x', OP_SESSION_a: 'y',
    AGENTVAULT_OP_PATH: '/x/op', BASH_ENV: '/tmp/evil', KEEP: '1' }, { MY_KEY: SECRET });
  assert.equal(env.KEEP, '1'); assert.equal(env.MY_KEY, SECRET);
  for (const k of Object.keys(env)) assert.ok(!/^(?:AGENTVAULT_)/i.test(k) && k !== 'BASH_ENV', k);
  assert.deepEqual(Object.keys(env).filter(k => /^op_/i.test(k)).sort(), ['OP_BIOMETRIC_UNLOCK_ENABLED', 'OP_LOAD_DESKTOP_APP_SETTINGS']);
  assert.ok(!Object.values(env).includes(TOKEN));
});

test('redaction covers raw, base64, base64url, hex, URL-encoded, JSON-escaped and token-shaped text', () => {
  const s = 'p@ss/w+rd"=ünï\\code-LONG';
  const b = Buffer.from(s);
  const text = [s, b.toString('base64'), b.toString('base64').replace(/=+$/, ''), b.toString('base64url'), b.toString('hex'), b.toString('hex').toUpperCase(),
    encodeURIComponent(s), JSON.stringify(s).slice(1, -1), Buffer.from(s, 'utf16le').toString('base64'), TOKEN, 'eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc'].join(' | ');
  const r = redact(text, [s]);
  assert.ok(!r.text.includes(s) && !r.text.includes(b.toString('base64')) && !r.text.includes(b.toString('hex')) && !r.text.includes(encodeURIComponent(s)));
  assert.ok(!r.text.includes(TOKEN) && !r.text.includes('eyJhbGci'));
  assert.ok(r.count >= 10, String(r.count));
});

test('op version pin', () => {
  assert.equal(opVersionAllowed(parseOpVersion('2.30.3')), true);
  assert.equal(opVersionAllowed(parseOpVersion('2.18.0')), true);
  assert.equal(opVersionAllowed(parseOpVersion('2.17.9')), false);
  assert.equal(opVersionAllowed(parseOpVersion('1.12.4')), false);
  assert.equal(opVersionAllowed(parseOpVersion('3.0.0')), false);
  assert.equal(opVersionAllowed(parseOpVersion('garbage')), false);
});

test('six tools; save and update are the only writers and nothing deletes', () => {
  assert.deepEqual(TOOLS.map(t => t.name), ['check', 'list', 'find_login', 'run', 'save', 'update']);
  assert.ok(!TOOLS.some(t => /delete|remove|archive|share/i.test(t.name)));
});

// ------------------------------------------------------------ against a mock op

test('no token, a non-service-account token, or a missing op path refuses without calling op', { skip: !posix }, async () => {
  const m = mockOp(baseScenario());
  await refuses(createVault({ env: { PATH: process.env.PATH, AGENTVAULT_OP_PATH: m.bin } }).check(), /not set.*never falls back/);
  await refuses(createVault({ env: { PATH: process.env.PATH, AGENTVAULT_OP_PATH: m.bin, OP_SERVICE_ACCOUNT_TOKEN: 'abcd1234session' } }).check(), /not a service account token/);
  await refuses(createVault({ env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN } }).check(), /AGENTVAULT_OP_PATH is not set/);
  await refuses(createVault({ env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: 'op' } }).check(), /absolute/);
  await refuses(createVault({ env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: process.execPath } }).check(), /op or op\.exe/);
  assert.equal(m.calls().length, 0);
});

test('desktop fallback: whoami that is not SERVICE_ACCOUNT refuses everything', { skip: !posix }, async () => {
  for (const who of [{ user_type: 'HUMAN', email: 'josh@example.com' }, { user_type: 'service_account' }, {}, { user_type: 'SERVICE_ACCOUNT ' }]) {
    const sc = baseScenario(); sc.whoami = who;
    const { v, m } = vaultWith(sc);
    await refuses(v.list({ vault: 'all' }), /not SERVICE_ACCOUNT/);
    await refuses(v.run({ command: 'true', shell: 'bash', env: { K: 'OpenAI key' } }), /not SERVICE_ACCOUNT/);
    assert.ok(!m.calls().some(c => c.argv[0] === 'item'), 'no item call after a failed whoami');
  }
});

test('token mix-up: op only ever sees our token, the desktop switches off and a private config dir', { skip: !posix }, async () => {
  const { v, m } = vaultWith(baseScenario(), { OP_ACCOUNT: 'my', OP_SESSION_abc: 'sess', OP_CONNECT_HOST: 'http://connect', OP_CONNECT_TOKEN: 'ct',
    OP_LOAD_DESKTOP_APP_SETTINGS: 'true', OP_BIOMETRIC_UNLOCK_ENABLED: 'true', OP_CONFIG_DIR: '/root/.config/op', XDG_CONFIG_HOME: '/root/.config' });
  const status = await v.check();
  assert.deepEqual(status.ignored_op_variables, ['OP_ACCOUNT', 'OP_BIOMETRIC_UNLOCK_ENABLED', 'OP_CONFIG_DIR', 'OP_CONNECT_HOST', 'OP_CONNECT_TOKEN', 'OP_LOAD_DESKTOP_APP_SETTINGS', 'OP_SESSION_abc']);
  for (const c of m.calls()) {
    assert.equal(c.env.OP_SERVICE_ACCOUNT_TOKEN, TOKEN);
    assert.equal(c.env.OP_LOAD_DESKTOP_APP_SETTINGS, 'false');
    assert.equal(c.env.OP_BIOMETRIC_UNLOCK_ENABLED, 'false');
    assert.notEqual(c.env.OP_CONFIG_DIR, '/root/.config/op');
    assert.equal(c.env.HOME, c.env.OP_CONFIG_DIR);
    for (const k of ['OP_ACCOUNT', 'OP_SESSION_abc', 'OP_CONNECT_HOST', 'OP_CONNECT_TOKEN']) assert.equal(c.env[k], undefined, k);
  }
  assert.equal(status.personal_visible, false);
  assert.equal(status.allowed_vaults.length, 2);
});

test('a visible Personal vault stops everything (over-scoped token)', { skip: !posix }, async () => {
  const sc = baseScenario(); sc.vaults.push({ id: PERSONAL_ID, name: 'Personal' });
  const { v, m } = vaultWith(sc);
  await refuses(v.check(), /Personal\/Private vault/);
  await refuses(v.list({ vault: 'api-keys' }), /Personal\/Private vault/);
  assert.ok(!m.calls().some(c => c.argv[0] === 'item'));
});

test('other visible vaults are usable by exact name or ID; renamed and impostor vaults are refused', { skip: !posix }, async () => {
  // Renamed: the pinned ID now carries another name.
  let sc = baseScenario(); sc.vaults[0].name = 'Renamed Keys';
  let { v } = vaultWith(sc);
  await refuses(v.list({ vault: 'api-keys' }), /failed its live check/);
  assert.match((await v.check()).problems.join(' '), /renamed/);
  // Impostor: a different vault takes the pinned name (exact and with a lookalike), the real one is gone.
  sc = baseScenario(); sc.vaults = [{ id: PERSONAL_ID, name: 'Agent API Keys' }, { id: id('y'), name: '\u0410gent Browser Logins' }];
  ({ v } = vaultWith(sc));
  await refuses(v.list({ vault: 'api-keys' }), /failed its live check/);
  await refuses(v.list({ vault: 'browser-logins' }), /failed its live check/);
  const problems = (await v.check()).problems.join(' ');
  assert.match(problems, /api-keys: another vault uses this name/);
  // Extra shared vault the token can see (Josh's decision 7 Dec 2026): usable by exact live name or ID only.
  sc = baseScenario(); sc.vaults.push({ id: id('e'), name: 'Team Stuff' });
  sc.items[id('e')] = [{ id: id('t'), title: 'Team login', category: 'LOGIN', vault: { id: id('e') } }];
  const w = vaultWith(sc);
  assert.equal((await w.v.check()).other_visible_vaults, 1);
  const all = await w.v.list({ vault: 'all' });
  assert.ok(all.items.some(i => i.vault === 'Team Stuff'));
  assert.equal((await w.v.list({ vault: 'Team Stuff' })).count, 1);
  assert.equal((await w.v.list({ vault: id('e') })).count, 1);
  for (const bad of ['team stuff', 'Team Stuff ', 'Personal', 'op://Team Stuff', PERSONAL_ID]) await refuses(w.v.list({ vault: bad }), /allowlist|plain vault/);
  // A non-pinned vault that copies a pinned name is an impostor: never usable.
  sc = baseScenario(); sc.vaults.push({ id: id('f'), name: 'agent api keys' });
  const x = vaultWith(sc);
  await refuses(x.v.list({ vault: 'agent api keys' }), /allowlist/);
  assert.ok(!x.m.calls().some(c => c.argv.includes(id('f'))), 'never queried the impostor vault');
});

test('list: metadata only, pinned vault IDs on the op command line, foreign items dropped, URL query stripped', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const r = await v.list({ vault: 'all' });
  assert.ok(!JSON.stringify(r).includes(SECRET));
  assert.ok(!r.items.some(i => i.id === id('p')), 'item claiming another vault is dropped');
  assert.deepEqual(r.items.find(i => i.id === id('w')).urls, ['https://example.com/login']);
  const itemCalls = m.calls().filter(c => c.argv[0] === 'item');
  assert.deepEqual(itemCalls.map(c => c.argv[c.argv.indexOf('--vault') + 1]).sort(), [API.id, WEB.id].sort());
  await refuses(v.list({ vault: 'Personal' }), /allowlist/);
  await refuses(v.list({ vault: 'agent api keys' }), /allowlist/);
  const q = await v.list({ vault: 'api-keys', query: 'openai' });
  assert.deepEqual(q.items.map(i => i.id), [id('a')]);
});

test('find_login: sensitive sites and 9222 refused, matches by host, never returns a password', { skip: !posix }, async () => {
  const { v } = vaultWith();
  for (const u of ['https://my.1password.com/', 'https://www.commbank.com.au/', 'https://mail.google.com/', 'https://x.health.wa.gov.au/', 'http://127.0.0.1:9222/json', 'file:///etc/passwd', 'not a url']) {
    await assert.rejects(v.find_login({ url: u }), Error, u);
  }
  const r = await v.find_login({ url: 'https://app.example.com/signin?u=1' });
  assert.deepEqual(r.matches.map(i => i.id), [id('w')]);
  assert.ok(!JSON.stringify(r).includes(SECRET));
  assert.deepEqual((await v.find_login({ url: 'https://notexample.com/' })).matches, []);
});

test('run: injects by resolved ID only, no caller text on the op command line, child has no OP_ token, output redacted', { skip: !posix }, async () => {
  const { v, m } = vaultWith(baseScenario(), { OP_CONNECT_TOKEN: 'connect-tok', OP_SESSION_x: 'sess' });
  const r = await v.run({ shell: 'bash', env: { MY_KEY: 'OpenAI key' }, command: [
    'echo "raw=$MY_KEY"', 'printf %s "$MY_KEY" | base64', 'printf %s "$MY_KEY" | xxd -p 2>/dev/null || printf %s "$MY_KEY" | od -An -tx1 | tr -d " \\n"',
    'node -e "console.log(encodeURIComponent(process.env.MY_KEY))"', 'echo "tok=${OP_SERVICE_ACCOUNT_TOKEN:-none}"', 'env | cut -d= -f1 | grep -i "^op_" | sort | tr "\\n" ","',
    'echo "err=$MY_KEY" >&2'].join('; ') });
  assert.equal(r.exit_code, 0, r.stderr);
  const all = r.stdout + r.stderr;
  assert.ok(!all.includes(SECRET), all);
  assert.ok(!all.includes(Buffer.from(SECRET).toString('base64')));
  assert.ok(!all.includes(Buffer.from(SECRET).toString('hex')));
  assert.match(r.stdout, /raw=\[REDACTED\]/);
  assert.match(r.stdout, /tok=none/);
  assert.match(r.stdout, /OP_BIOMETRIC_UNLOCK_ENABLED,OP_LOAD_DESKTOP_APP_SETTINGS,/);
  assert.match(r.stderr, /err=\[REDACTED\]/);
  assert.deepEqual(r.injected, ['MY_KEY']);
  const get = m.calls().filter(c => c.argv[0] === 'item' && c.argv[1] === 'get');
  assert.deepEqual(get.map(c => c.argv), [['item', 'get', id('a'), '--vault', API.id, '--format', 'json', '--reveal']]);
});

test('run: op:// refs, other vaults, browser logins, flags, ambiguous and short items are all refused', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const cases = [
    [{ K: 'op://Personal/Bank/password' }, /op:\/\//],
    [{ K: 'op://Agent API Keys/OpenAI key/credential' }, /op:\/\//],
    [{ K: { item: 'op://Personal/x' } }, /op:\/\//],
    [{ K: 'Bank (leaked)' }, /no item/],
    [{ K: id('p') }, /no item/],
    [{ K: '--vault=Personal' }, /may not start/],
    [{ K: 'OpenAI key --vault Personal' }, /no item/],
    [{ K: 'Dup' }, /share that title/],
    [{ K: 'Short' }, /too short/],
    [{ OP_SERVICE_ACCOUNT_TOKEN: 'OpenAI key' }, /reserved/],
    [{ PATH: 'OpenAI key' }, /reserved/],
    [{ K: 'OpenAI key', k: 'OpenAI key' }, /repeated/],
    [{}, /1-10/],
  ];
  for (const [env, re] of cases) await refuses(v.run({ shell: 'bash', command: 'true', env }), re);
  assert.ok(!m.calls().some(c => c.argv[1] === 'get' && ![id('a'), id('d')].includes(c.argv[2])), 'op item get only ever saw a resolved allowed ID');
  assert.ok(!m.calls().some(c => c.argv.some(a => /Personal|op:\/\/|--vault=/.test(a))), 'no caller text reached op');
});

test('run: the command itself may not call op secrets, 9222 or a personal profile; shell must match the host', { skip: !posix }, async () => {
  const { v } = vaultWith();
  for (const cmd of ['op read op://Personal/x/y', 'op item get Bank --vault Personal', '"/usr/bin/op" inject -i t', 'chrome --remote-debugging-port=9222',
    'cat "$HOME/Google/Chrome/User Data/Default/Cookies"']) {
    await refuses(v.run({ shell: 'bash', command: cmd, env: { K: 'OpenAI key' } }), /op secret|9222|profile/);
  }
  await refuses(v.run({ shell: 'powershell', command: 'true', env: { K: 'OpenAI key' } }), /shell must be "bash"/);
  await refuses(v.run({ command: 'true', env: { K: 'OpenAI key' } }), /shell must be/);
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: 'OpenAI key' }, cwd: 'relative' }), /cwd/);
});

test('secrets and the token never appear in errors', { skip: !posix }, async () => {
  const sc = baseScenario(); sc.fail = { on: 'vault list', stderr: `[ERROR] bad token ${TOKEN} and ops_ANOTHERtokenLOOKING1234567890 eyJabcdefghijklmnopqrstu.def` };
  const { v } = vaultWith(sc);
  await refuses(v.list({ vault: 'all' }), /op failed/);
  try { await v.list({ vault: 'all' }); } catch (e) { assert.ok(!e.message.includes(TOKEN) && !e.message.includes('ops_ANOTHER') && !e.message.includes('eyJabc'), e.message); }
  // An item get that fails after printing values to stdout: stdout is never echoed.
  const sc2 = baseScenario(); sc2.details[id('a')] = 'not json ' + SECRET;
  const w = vaultWith(sc2);
  await assert.rejects(w.v.run({ shell: 'bash', command: 'true', env: { K: 'OpenAI key' } }), e => !e.message.includes(SECRET));
});

test('rate limit: a "Too many requests" starts a cooldown with no further op calls, then recovers', { skip: !posix }, async () => {
  const sc = baseScenario(); sc.fail = { on: 'vault list', stderr: '[ERROR] Too many requests. Your client has been rate-limited.' };
  const m = mockOp(sc);
  let t = 1_000_000;
  const v = createVault({ env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: m.bin, AGENTVAULT_BACKOFF_MS: '30000' }, now: () => t });
  await refuses(v.list({ vault: 'all' }), /rate limit hit.*30s/);
  const before = m.calls().length;
  t += 10_000;
  await refuses(v.list({ vault: 'all' }), /backing off for 20s/);
  assert.equal(m.calls().length, before, 'no op call during the cooldown');
  m.update(s => { s.fail = null; });
  t += 25_000;
  assert.equal((await v.list({ vault: 'all' })).count, 8);
  // Cached: a second list inside the TTL makes no op call.
  const n = m.calls().length;
  await v.list({ vault: 'all' }); await v.check();
  assert.equal(m.calls().length, n);
});

test('item lists last 30 minutes, vault checks 5; a miss looks once more and a renamed item is refused', { skip: !posix }, async () => {
  const m = mockOp(baseScenario());
  let t = 1_000_000;
  const v = createVault({ env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: m.bin }, now: () => t });
  const since = n => m.calls().slice(n).map(c => JSON.stringify(c));
  const lists = calls => calls.filter(c => /"item"\W+"list"/.test(c)).length;
  const run = item => v.run({ shell: 'bash', command: 'true', env: { K: { item, vault: 'api-keys' } } });
  await run('OpenAI key');
  let n = m.calls().length; t += 20 * 60_000;
  await run('OpenAI key');
  assert.equal(lists(since(n)), 0, 'the item list is still remembered');
  assert.ok(since(n).some(c => /"vault"\W+"list"/.test(c)) && since(n).some(c => /whoami/.test(c)), 'the account and vault checks ran again');
  // A new item is found at once, even though the remembered list does not have it.
  const NEW = id('e');
  m.update(s => { s.items[API.id].push({ id: NEW, title: 'Just added', category: 'API_CREDENTIAL', vault: { id: API.id } });
    s.details[NEW] = { id: NEW, title: 'Just added', vault: { id: API.id }, fields: [{ id: 'credential', label: 'credential', type: 'CONCEALED', value: SECRET }] }; });
  assert.equal((await run('Just added')).exit_code, 0);
  // Asking again for a missing name inside a minute makes no call at all.
  n = m.calls().length;
  await refuses(run('Nope'), /no item/); await refuses(run('Nope'), /no item/);
  assert.equal(since(n).length, 0);
  t += 61_000;
  assert.equal((await v.list({ vault: 'api-keys', query: 'nothing like this' })).count, 0);
  assert.equal(lists(since(n)), 1);
  m.update(s => { s.details[NEW].title = 'Renamed'; });
  await refuses(run('Just added'), /renamed, so nothing was injected/);
  assert.equal((await run(NEW)).exit_code, 0);
  // An item that can no longer be read makes the next look-up read the list afresh.
  m.update(s => { delete s.details[NEW]; s.items[API.id] = s.items[API.id].filter(i => i.id !== NEW); });
  await assert.rejects(run(NEW));
  await refuses(run(NEW), /no item/);
  n = m.calls().length; t += 31 * 60_000;
  await run('OpenAI key');
  assert.equal(lists(since(n)), 1, 'the list is read again after 30 minutes');
});

test('stdio MCP: initialize, tools/list and a refused call, with no secret in any frame', { skip: !posix }, async () => {
  const m = mockOp(baseScenario());
  const child = spawn(process.execPath, [SERVER], { env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: m.bin }, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', d => { out += d; });
  const msgs = [
    { jsonrpc: '2.0', id: 1, method: 'initialize', params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 't', version: '0' } } },
    { jsonrpc: '2.0', method: 'notifications/initialized' },
    { jsonrpc: '2.0', id: 2, method: 'tools/list' },
    { jsonrpc: '2.0', id: 3, method: 'tools/call', params: { name: 'list', arguments: { vault: 'Personal' } } },
    { jsonrpc: '2.0', id: 4, method: 'tools/call', params: { name: 'check', arguments: {} } },
    { jsonrpc: '2.0', id: 5, method: 'tools/call', params: { name: 'item_create', arguments: {} } },
  ];
  child.stdin.end(msgs.map(x => JSON.stringify(x)).join('\n') + '\n');
  await new Promise(r => child.on('close', r));
  const frames = Object.fromEntries(out.trim().split('\n').map(l => JSON.parse(l)).map(f => [f.id, f]));
  assert.equal(frames[1].result.serverInfo.name, 'agentvault');
  assert.deepEqual(frames[2].result.tools.map(t => t.name), ['check', 'list', 'find_login', 'run', 'save', 'update']);
  assert.equal(frames[3].result.isError, true);
  assert.match(frames[3].result.content[0].text, /allowlist/);
  assert.equal(frames[4].result.isError, false);
  assert.equal(frames[5].result.isError, true);
  assert.ok(!out.includes(TOKEN) && !out.includes(SECRET));
});

test('stdio MCP: the tool list and ping are answered while a slow 1Password call runs, and tool calls stay in order', { skip: !posix }, async () => {
  const m = mockOp(baseScenario());
  const slow = path.join(mkdtempSync(path.join(tmpdir(), 'av-slow-')), 'op');
  writeFileSync(slow, `#!/bin/sh\nsleep 1\nexec '${m.bin}' "$@"\n`); chmodSync(slow, 0o755);
  const child = spawn(process.execPath, [SERVER], { env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: slow }, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', d => { out += d; });
  const call = (id, name, args) => ({ jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args } });
  child.stdin.end([call(1, 'list', { vault: 'api-keys' }), call(2, 'nope', {}), { jsonrpc: '2.0', id: 3, method: 'initialize', params: {} },
    { jsonrpc: '2.0', id: 4, method: 'tools/list' }, { jsonrpc: '2.0', id: 5, method: 'ping' }].map(x => JSON.stringify(x)).join('\n') + '\nnull\n');
  await new Promise(r => child.on('close', r));
  const frames = out.trim().split('\n').map(l => JSON.parse(l));
  assert.deepEqual(frames.map(f => f.id), [3, 4, 5, 1, 2]);
  assert.equal(frames[3].result.isError, false);
});

test('stdio MCP: a long run holds up later runs but not other tools, which still go one at a time', { skip: !posix }, async () => {
  const m = mockOp(baseScenario());
  const child = spawn(process.execPath, [SERVER], { env: { PATH: process.env.PATH, OP_SERVICE_ACCOUNT_TOKEN: TOKEN, AGENTVAULT_OP_PATH: m.bin }, stdio: ['pipe', 'pipe', 'pipe'] });
  let out = '';
  child.stdout.on('data', d => { out += d; });
  const call = (id, name, args) => ({ jsonrpc: '2.0', id, method: 'tools/call', params: { name, arguments: args } });
  const run = (id, command) => call(id, 'run', { command, shell: 'bash', env: { K: 'OpenAI key' } });
  child.stdin.end([run(1, 'sleep 4; echo "$K"'), run(2, 'echo second'), call(3, 'list', { vault: 'api-keys' }), call(4, 'check', {})].map(x => JSON.stringify(x)).join('\n') + '\n');
  await new Promise(r => child.on('close', r));
  const frames = out.trim().split('\n').map(l => JSON.parse(l));
  assert.deepEqual(frames.map(f => f.id), [3, 4, 1, 2]);
  assert.ok(frames.every(f => f.result.isError === false), out);
  assert.ok(!out.includes(SECRET) && !out.includes(TOKEN));
});

test('PowerShell gets the exact command as -EncodedCommand; bash gets it as one -c argument', () => {
  const cmd = `Write-Output "a \"quoted\" $env:K" ; & 'x y' --flag="1 2"`;
  const [bin, argv] = shellInvocation('win32', cmd, { SystemRoot: 'C:\\Windows' });
  assert.match(bin, /WindowsPowerShell.v1\.0.powershell\.exe$/);
  assert.deepEqual(argv.slice(0, 5), ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand']);
  assert.equal(Buffer.from(argv[5], 'base64').toString('utf16le'), cmd);
  const [bash, bashArgs] = shellInvocation('win32', cmd, { ProgramFiles: 'C:\\Program Files' }, 'bash');
  assert.match(bash, /Program Files\\Git\\bin\\bash\.exe$/i);
  assert.deepEqual(bashArgs, ['--noprofile', '--norc', '-c', cmd]);
  assert.deepEqual(shellInvocation('linux', cmd), ['/bin/bash', ['--noprofile', '--norc', '-c', cmd]]);
});

test('unknown arguments are refused, so no second command field rides along', { skip: !posix }, async () => {
  assert.throws(() => strictArgs({ command: 'x', script: 'y' }, ['command']), /unknown argument/);
  const { v } = vaultWith();
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: 'OpenAI key' }, CommandLine: 'rm -rf /' }), /unknown argument/);
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: { item: 'OpenAI key', vault: 'Personal' } } }), /allowlist/);
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: { item: 'OpenAI key', vaultId: 'Personal' } } }), /unknown argument/);
  await refuses(v.list({ vault: 'all', vault_id: PERSONAL_ID }), /unknown argument/);
  await refuses(v.find_login({ url: 'https://example.com', vault: 'Personal' }), /unknown argument/);
  await refuses(v.check({ verbose: true }), /unknown argument/);
});

test('find_login: a bare top-level host on an item never matches every site', { skip: !posix }, async () => {
  const sc = baseScenario();
  sc.items[WEB.id].push({ id: id('t'), title: 'Bad url', category: 'LOGIN', vault: { id: WEB.id }, urls: [{ href: 'https://com/' }] });
  const { v } = vaultWith(sc);
  assert.deepEqual((await v.find_login({ url: 'https://anything.com/' })).matches, []);
});

test('run: a secret straddling the output limit leaves no prefix behind', { skip: !posix }, async () => {
  const { v } = vaultWith();
  const outputLimit = 1_000_000;
  const room = 5;
  const r = await v.run({ shell: 'bash', env: { K: 'OpenAI key' }, command: `head -c ${outputLimit - room} /dev/zero | tr '\\0' A; printf %s "$K"` });
  assert.equal(r.truncated, true);
  assert.ok(r.stdout.length <= outputLimit);
  assert.ok(!r.stdout.includes(SECRET.slice(0, room)), 'secret prefix leaked at output limit');
  assert.notEqual(r.stdout.slice(outputLimit - room, outputLimit - room + 1), SECRET[0], 'partial secret leaked at output limit');
});

test('run: a multibyte secret split across output chunks is still redacted (stream decoding)', { skip: !posix }, async () => {
  const sc = baseScenario();
  const UNI = 'abcdefgh\u00fcijklmnop-FAKE';
  sc.details[id('a')].fields[0].value = UNI;
  const { v } = vaultWith(sc);
  // Bytes 0-8 end in the middle of the two-byte u-umlaut, and the rest arrives 300 ms later: two chunks, one character.
  const split = `node -e "const b=Buffer.from(process.env.K);process.stdout.write(b.subarray(0,9));process.stderr.write(b.subarray(0,9));setTimeout(()=>{process.stdout.write(b.subarray(9));process.stderr.write(b.subarray(9))},300)"`;
  const r = await v.run({ shell: 'bash', env: { K: 'OpenAI key' }, command: split });
  assert.equal(r.exit_code, 0, r.stderr);
  for (const t of [r.stdout, r.stderr]) {
    assert.equal(t, '[REDACTED]');
    assert.ok(!t.includes('abcdefgh') && !t.includes('\ufffd'), t);
  }
});

test('run: a timeout kills the whole process tree and the call returns promptly', { skip: !posix }, async () => {
  const { v } = vaultWith();
  const dir = mkdtempSync(path.join(tmpdir(), 'av-kill-'));
  const pidFile = path.join(dir, 'pid');
  const t0 = Date.now();
  const r = await v.run({ shell: 'bash', env: { K: 'OpenAI key' }, timeout_sec: 1,
    command: `sleep 30 & echo $! > '${pidFile}'; sleep 30; echo completed` });
  assert.ok(Date.now() - t0 < 8000, `returned after ${Date.now() - t0} ms`);
  assert.equal(r.timed_out, true);
  assert.ok(!r.stdout.includes('completed'));
  const pid = Number(readFileSync(pidFile, 'utf8').trim());
  assert.ok(pid > 1);
  await new Promise(res => setTimeout(res, 300));
  assert.throws(() => process.kill(pid, 0), /ESRCH/, 'the background descendant must be dead');
});

test('run: a descendant that keeps the pipes open cannot hold the call past the grace period', { skip: !posix }, async () => {
  const { v } = vaultWith();
  const t0 = Date.now();
  // setsid puts the sleeper in its own session, out of the process group, with stdout still open.
  const r = await v.run({ shell: 'bash', env: { K: 'OpenAI key' }, timeout_sec: 1,
    command: `(setsid sleep 6 &) ; sleep 30` });
  assert.ok(Date.now() - t0 < 5500, `returned after ${Date.now() - t0} ms`);
  assert.equal(r.timed_out, true);
});

test('run: OTP, TOTP, card and passkey fields are refused; an ordinary credential still injects', { skip: !posix }, async () => {
  const { v } = vaultWith();
  await refuses(v.run({ shell: 'bash', env: { K: { item: 'Login with OTP', field: 'totp' } }, command: 'echo hi' }), /OTP|TOTP|card|passkey/i);
  await refuses(v.run({ shell: 'bash', env: { K: { item: 'Login with OTP', field: 'one-time password' } }, command: 'echo hi' }), /OTP|TOTP|card|passkey/i);
  await refuses(v.run({ shell: 'bash', env: { K: { item: 'Login with OTP', field: 't\u200botp' } }, command: 'echo hi' }), /OTP|TOTP|card|passkey/i);
  await refuses(v.run({ shell: 'bash', env: { K: { item: 'Hidden OTP', field: 'notes' } }, command: 'echo hi' }), /OTP|TOTP|card|passkey/i);
  await refuses(v.run({ shell: 'bash', env: { K: 'Test card item' }, command: 'echo hi' }), /card, bank or passkey/i);
  const r = await v.run({ shell: 'bash', env: { K: { item: 'Login with OTP', field: 'credential' } }, command: 'echo raw=$K' });
  assert.equal(r.exit_code, 0, r.stderr);
  assert.match(r.stdout, /raw=\[REDACTED\]/);
  assert.ok(!r.stdout.includes(SECRET) && !r.stdout.includes('AB2DEFGH23JKLMN2'));
});

test('run: otp: true injects the CURRENT 2FA code (never the seed) only for a non-sensitive login', { skip: !posix }, async () => {
  const { v } = vaultWith();
  const r = await v.run({ shell: 'bash', env: { C: { item: 'Login with OTP', otp: true } }, command: 'echo code=$C len=${#C}' });
  assert.equal(r.exit_code, 0, r.stderr);
  assert.match(r.stdout, /code=\[REDACTED\] len=6/);
  assert.ok(!r.stdout.includes('482915') && !r.stdout.includes('AB2DEFGH23JKLMN2'));
  await refuses(v.run({ shell: 'bash', env: { C: { item: 'Login with OTP', otp: true, field: 'totp' } }, command: 'true' }), /takes no field/);
  await refuses(v.run({ shell: 'bash', env: { C: { item: 'Login with OTP', otp: 'yes' } }, command: 'true' }), /otp must be true/);
  await refuses(v.run({ shell: 'bash', env: { C: { item: 'Hidden OTP', otp: true } }, command: 'true' }), /no website saved/);
  await refuses(v.run({ shell: 'bash', env: { C: { item: 'OpenAI key', otp: true } }, command: 'true' }), /only for login items/);
});

test('run: otp: true refuses sensitive-site logins and a missing current code', { skip: !posix }, async () => {
  const sc = baseScenario();
  sc.items[API.id].push({ id: id('s'), title: 'Bank OTP', category: 'LOGIN', vault: { id: API.id }, urls: [{ href: 'https://www.commbank.com.au/' }] });
  sc.details[id('s')] = { id: id('s'), category: 'LOGIN', vault: { id: API.id }, urls: [{ href: 'https://www.commbank.com.au/' }], fields: [
    { id: 'totp', label: 'one-time password', type: 'OTP', value: 'AB2DEFGH23JKLMN2', totp: '111222' }] };
  sc.items[API.id].push({ id: id('t'), title: 'Seed only', category: 'LOGIN', vault: { id: API.id }, urls: [{ href: 'https://seed.example.net/' }] });
  sc.details[id('t')] = { id: id('t'), category: 'LOGIN', vault: { id: API.id }, urls: [{ href: 'https://seed.example.net/' }], fields: [
    { id: 'totp', label: 'one-time password', type: 'OTP', value: 'AB2DEFGH23JKLMN2' }] };
  const { v } = vaultWith(sc);
  await refuses(v.run({ shell: 'bash', env: { C: { item: 'Bank OTP', otp: true } }, command: 'true' }), /sensitive|Josh/);
  await refuses(v.run({ shell: 'bash', env: { C: { item: 'Seed only', otp: true } }, command: 'true' }), /current one-time code/);
});

// ------------------------------------------------------------ desktop mode (Josh's decision 7 Dec 2026)

const ACCOUNT = 'TESTACCOUNTID0000000000000';
const PERSONAL_ITEM_SECRET = 'personal-synthetic-password-value';
function desktopScenario() {
  const sc = baseScenario();
  // Real desktop-integrated op: whoami is always "not signed in"; the account shows in `op account list`.
  sc.whoami_signed_out = true;
  sc.accounts = [{ url: 'my.1password.com', email: 'josh@example.invalid', user_uuid: 'U'.repeat(26), account_uuid: ACCOUNT }];
  sc.vaults.push({ id: PERSONAL_ID, name: 'Personal' });
  sc.items[PERSONAL_ID] = [
    { id: id('q'), title: 'Forum login', category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: [{ href: 'https://forum.example.org/login' }] },
    { id: id('r'), title: 'Bank login', category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: [{ href: 'https://www.commbank.com.au/' }] },
  ];
  sc.details[id('q')] = { id: id('q'), category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: [{ href: 'https://forum.example.org/login' }], fields: [
    { id: 'username', label: 'username', purpose: 'USERNAME', value: 'josh-forum-user' },
    { id: 'password', label: 'password', purpose: 'PASSWORD', type: 'CONCEALED', value: PERSONAL_ITEM_SECRET },
    { id: 'totp', label: 'one-time password', type: 'OTP', value: 'AB2DEFGH23JKLMN2' },
  ] };
  sc.details[id('r')] = { id: id('r'), category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: [{ href: 'https://www.commbank.com.au/' }], fields: [
    { id: 'password', label: 'password', purpose: 'PASSWORD', type: 'CONCEALED', value: PERSONAL_ITEM_SECRET },
  ] };
  return sc;
}
function desktopVault(sc = desktopScenario(), extra = {}) {
  const m = mockOp(sc);
  const env = { PATH: process.env.PATH, HOME: '/home/josh', AGENTVAULT_AUTH: 'desktop', AGENTVAULT_ACCOUNT: ACCOUNT, AGENTVAULT_OP_PATH: m.bin, ...extra };
  return { v: createVault({ env }), m, env };
}

test('desktop op env: Josh profile kept, desktop app on, no token and no inherited OP_*', () => {
  const env = buildOpEnv({ PATH: '/bin', HOME: '/home/josh', OP_SERVICE_ACCOUNT_TOKEN: 'ops_x', OP_SESSION_a: 's', SECRET_THING: 'n' }, '', null, 'desktop');
  assert.equal(env.HOME, '/home/josh');
  assert.equal(env.OP_LOAD_DESKTOP_APP_SETTINGS, 'true');
  for (const k of ['OP_SERVICE_ACCOUNT_TOKEN', 'OP_SESSION_a', 'OP_CONFIG_DIR', 'SECRET_THING']) assert.equal(env[k], undefined, k);
});

test('desktop mode: needs a pinned account that the 1Password app has, and a known mode', { skip: !posix }, async () => {
  await refuses(desktopVault(undefined, { AGENTVAULT_ACCOUNT: '' }).v.check(), /AGENTVAULT_ACCOUNT/);
  const other = desktopScenario(); other.accounts[0].account_uuid = 'OTHERACCOUNT00000000000000';
  await refuses(desktopVault(other).v.check(), /pinned AGENTVAULT_ACCOUNT/);
  const none = desktopScenario(); none.accounts = [];
  await refuses(desktopVault(none).v.check(), /pinned AGENTVAULT_ACCOUNT/);
  await refuses(desktopVault(undefined, { AGENTVAULT_AUTH: 'browser' }).v.check(), /AGENTVAULT_AUTH/);
  const { v, m } = desktopVault();
  const status = await v.check();
  assert.equal(status.mode, 'desktop');
  assert.equal(status.personal_visible, true);
  assert.ok(status.allowed_vaults.some(a => a.name === 'Personal'));
  assert.ok(!m.calls().some(c => c.argv[0] === 'whoami'), 'whoami is never used in desktop mode (always "not signed in")');
  for (const c of m.calls().filter(c => c.argv[0] !== '--version' && c.argv[0] !== 'account')) {
    assert.deepEqual(c.argv.slice(-2), ['--account', ACCOUNT]);
    assert.equal(c.env.OP_SERVICE_ACCOUNT_TOKEN, undefined);
    assert.equal(c.env.OP_LOAD_DESKTOP_APP_SETTINGS, 'true');
  }
});

test('desktop mode: lists every vault incl. Personal as metadata, and fills a Personal login without returning it', { skip: !posix }, async () => {
  const { v } = desktopVault();
  const listed = await v.list({ vault: 'Personal' });
  assert.equal(listed.count, 2);
  assert.ok(!JSON.stringify(listed).includes(PERSONAL_ITEM_SECRET));
  const found = await v.find_login({ url: 'https://forum.example.org/' });
  assert.equal(found.matches.length, 1);
  assert.ok(!JSON.stringify(found).includes(PERSONAL_ITEM_SECRET));
  const r = await v.run({ shell: 'bash', command: 'test "$P" = "' + PERSONAL_ITEM_SECRET + '" && echo filled-ok; echo "$P"; echo "$U"',
    env: { P: { item: 'Forum login', vault: 'Personal' }, U: { item: 'Forum login', field: 'username', vault: 'Personal' } } });
  assert.equal(r.exit_code, 0);
  assert.match(r.stdout, /filled-ok/);
  assert.ok(!r.stdout.includes(PERSONAL_ITEM_SECRET) && !r.stdout.includes('josh-forum-user'), 'values redacted');
});

test('desktop mode keeps OTP, sensitive-site and op-secret refusals', { skip: !posix }, async () => {
  const { v } = desktopVault();
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: { item: 'Forum login', field: 'totp', vault: 'Personal' } } }), /OTP|Josh/);
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: { item: 'Bank login', vault: 'Personal' } } }), /sensitive site/);
  await refuses(v.run({ shell: 'bash', command: 'op read op://Personal/x/y', env: { K: { item: 'Forum login', vault: 'Personal' } } }), /op secret/);
  await refuses(v.find_login({ url: 'https://www.commbank.com.au/' }), /sensitive/);
  await refuses(v.save({ vault: 'Personal', title: 'x', url: 'https://example.com/', generate_password: true }), /service mode/);
});

test('scheme-less and odd item URLs cannot slip past the sensitive-site check', { skip: !posix }, async () => {
  assert.equal(hostOfItemUrl('www.commbank.com.au'), 'www.commbank.com.au');
  assert.equal(hostOfItemUrl('//example.com/x'), 'example.com');
  assert.equal(hostOfItemUrl('https://example.com/a?b#c'), 'example.com');
  for (const bad of ['', '   ', 'http://', 'ftp://example.com', 'javascript:alert(1)']) assert.equal(hostOfItemUrl(bad), null, bad);
  const sc = desktopScenario();
  sc.items[PERSONAL_ID].push({ id: id('s'), title: 'Schemeless bank', category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: [{ href: 'www.commbank.com.au' }] },
    { id: id('u'), title: 'Unparseable url', category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: [{ href: 'http://' }] });
  for (const k of ['s', 'u']) sc.details[id(k)] = { id: id(k), category: 'LOGIN', vault: { id: PERSONAL_ID }, urls: sc.items[PERSONAL_ID].find(i => i.id === id(k)).urls,
    fields: [{ id: 'password', label: 'password', purpose: 'PASSWORD', type: 'CONCEALED', value: PERSONAL_ITEM_SECRET }] };
  const { v } = desktopVault(sc);
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: { item: 'Schemeless bank', vault: 'Personal' } } }), /sensitive site/);
  await refuses(v.run({ shell: 'bash', command: 'true', env: { K: { item: 'Unparseable url', vault: 'Personal' } } }), /cannot be parsed/);
});

test('service mode: an ordinary vault named "Shared" is usable; Personal/Private/Employee/Primary still stop everything', { skip: !posix }, async () => {
  const sc = baseScenario(); sc.vaults.push({ id: id('h'), name: 'Shared' }); sc.items[id('h')] = [];
  const { v } = vaultWith(sc);
  assert.equal((await v.check()).other_visible_vaults, 1);
  assert.equal((await v.list({ vault: 'Shared' })).count, 0);
  for (const name of ['Personal', 'Private', 'Employee', 'Primary']) {
    const bad = baseScenario(); bad.vaults.push({ id: id('z'), name });
    await refuses(vaultWith(bad).v.check(), /Personal\/Private vault/);
  }
});

test('run (service mode): a login or Agent Browser Logins item with no parseable website is refused; API keys still inject', { skip: !posix }, async () => {
  const sc = baseScenario();
  const pw = { id: 'password', label: 'password', purpose: 'PASSWORD', type: 'CONCEALED', value: SECRET };
  const add = (vault, key, title, category, extra = {}, listExtra = extra) => {
    sc.items[vault].push({ id: id(key), title, category, vault: { id: vault }, ...listExtra });
    sc.details[id(key)] = { id: id(key), title, category, vault: { id: vault }, fields: [pw], ...extra };
  };
  add(WEB.id, 'e', 'No-url login', 'LOGIN');
  add(WEB.id, 'f', 'Empty-urls login', 'LOGIN', { urls: [] });
  add(WEB.id, 'g', 'Unparseable-url login', 'LOGIN', { urls: [{ href: 'http://' }] });
  add(WEB.id, 'i', 'Sensitive login', 'LOGIN', { urls: [{ href: 'https://www.commbank.com.au/' }] });
  add(WEB.id, 'j', 'Browser password, no url', 'PASSWORD');
  add(API.id, 'l', 'Login in API vault, no url', 'LOGIN', { urls: [] });
  add(API.id, 'm', 'Plain password item', 'PASSWORD');
  add(WEB.id, 't', 'Url-field login', 'LOGIN', { url: 'https://url-field.example.org/' });
  // category only on the list entry (the full item omits it): still treated as a login
  add(API.id, 'v', 'List-only login', 'LOGIN', {}, {});
  delete sc.details[id('v')].category;
  sc.details[id('w')] = { id: id('w'), category: 'LOGIN', vault: { id: WEB.id }, urls: [{ href: 'https://example.com/login' }], fields: [pw] };
  const { v } = vaultWith(sc);
  const inject = item => v.run({ shell: 'bash', command: 'test -n "$K" && echo filled-ok; echo "$K"', env: { K: item } });
  for (const item of [{ item: 'No-url login', vault: 'browser-logins' }, { item: 'Empty-urls login', vault: 'browser-logins' },
    { item: 'Browser password, no url', vault: 'browser-logins' }, { item: 'Login in API vault, no url', vault: 'api-keys' },
    { item: 'List-only login', vault: 'api-keys' }]) {
    await refuses(inject(item), /no website saved.*Add the site's address/);
  }
  await refuses(inject({ item: 'Unparseable-url login', vault: 'browser-logins' }), /cannot be parsed/);
  await refuses(inject({ item: 'Sensitive login', vault: 'browser-logins' }), /sensitive site/);
  for (const item of [{ item: 'Example login', vault: 'browser-logins' }, { item: 'Url-field login', vault: 'browser-logins' },
    'OpenAI key', { item: 'OpenAI key', vault: 'api-keys' }, { item: 'Plain password item', vault: 'api-keys' }]) {
    const r = await inject(item);
    assert.equal(r.exit_code, 0, `${JSON.stringify(item)}: ${r.stderr}`);
    assert.match(r.stdout, /filled-ok/);
    assert.ok(!r.stdout.includes(SECRET), 'value redacted');
  }
});

// ------------------------------------------------------------ save (write, Josh 13 Dec 2026)

test('run: Agent Browser Logins items are injectable in service mode (full agent-vault access)', { skip: !posix }, async () => {
  const sc = baseScenario();
  sc.details[id('w')] = { id: id('w'), category: 'LOGIN', vault: { id: WEB.id }, urls: [{ href: 'https://example.com/login' }],
    fields: [{ id: 'password', label: 'password', purpose: 'PASSWORD', type: 'CONCEALED', value: SECRET }] };
  const { v } = vaultWith(sc);
  const r = await v.run({ shell: 'bash', command: 'printf "%s" "${#K}"; echo; echo "$K"', env: { K: { item: 'Example login', vault: 'browser-logins' } } });
  assert.equal(r.exit_code, 0);
  assert.match(r.stdout, new RegExp(`^${SECRET.length}\n`));
  assert.ok(!r.stdout.includes(SECRET));
});

test('save: generated password login goes to op on stdin, returns only the ID, never echoes a value', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const r = await v.save({ vault: 'browser-logins', title: 'New site', url: 'https://example.org/login?x=1#f', username: 'agent@example.org', generate_password: true, tags: ['agents'] });
  assert.equal(r.saved, true); assert.equal(r.id, 'q'.repeat(26)); assert.equal(r.vault, WEB.name); assert.equal(r.url, 'https://example.org/login');
  assert.ok(!JSON.stringify(r).includes('ECHOED-SECRET'));
  const [c] = m.creates();
  assert.ok(c.argv.includes('-') && c.argv.includes(WEB.id) && c.argv.some(a => a.startsWith('--generate-password')));
  const tpl = JSON.parse(c.input);
  assert.equal(tpl.category, 'LOGIN'); assert.equal(tpl.fields[0].value, 'agent@example.org');
  assert.ok(!c.argv.some(a => a.includes('agent@example.org')), 'no field value on the command line');
});

test('save: secret_file API key is read, sent on stdin only, and the file is deleted', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const f = path.join(mkdtempSync(path.join(tmpdir(), 'av-save-')), 'key.txt');
  writeFileSync(f, SECRET + '\n');
  const r = await v.save({ vault: 'api-keys', title: 'New API key', category: 'api_credential', secret_file: f });
  assert.equal(r.secret_file_deleted, true); assert.ok(!existsSync(f));
  const [c] = m.creates();
  assert.ok(!c.argv.some(a => a.includes(SECRET)));
  assert.equal(JSON.parse(c.input).fields.find(x => x.id === 'credential').value, SECRET);
  assert.ok(!JSON.stringify(r).includes(SECRET));
});

test('save refuses: personal or unknown vaults, sensitive sites, duplicates, missing secret, links, both sources', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const dir = mkdtempSync(path.join(tmpdir(), 'av-save-'));
  writeFileSync(path.join(dir, 'k'), SECRET); symlinkSync(path.join(dir, 'k'), path.join(dir, 'link'));
  const cases = [
    [{ vault: 'Personal', title: 'x', url: 'https://example.com/', generate_password: true }, /allowlist|vault/],
    [{ vault: 'all', title: 'x', url: 'https://example.com/', generate_password: true }, /one agent vault/],
    [{ vault: 'browser-logins', title: 'Bank', url: 'https://www.commbank.com.au/', generate_password: true }, /sensitive/],
    [{ vault: 'browser-logins', title: 'Example login', url: 'https://example.com/', generate_password: true }, /already exists/],
    [{ vault: 'browser-logins', title: 'x', url: 'https://example.com/' }, /generate_password: true or a secret_file/],
    [{ vault: 'browser-logins', title: 'x', generate_password: true }, /needs its url/],
    [{ vault: 'api-keys', title: 'x', category: 'api_credential', generate_password: true }, /secret_file/],
    [{ vault: 'api-keys', title: 'x', category: 'api_credential', secret_file: path.join(dir, 'link') }, /regular file/],
    [{ vault: 'api-keys', title: 'x', category: 'api_credential', secret_file: 'relative.txt' }, /absolute/],
    [{ vault: 'browser-logins', title: 'x', url: 'https://example.com/', generate_password: true, secret_file: path.join(dir, 'k') }, /not both/],
    [{ vault: 'browser-logins', title: 'x', url: 'javascript:alert(1)', generate_password: true }, /http/],
    [{ vault: 'browser-logins', title: 'x\n', url: 'https://example.com/', generate_password: true }, /plain string/],
    [{ vault: 'browser-logins', title: 'x', url: 'https://example.com/', generate_password: true, edit: true }, /unexpected|not allowed|unknown/i],
  ];
  for (const [args, re] of cases) await refuses(v.save(args), re);
  assert.equal(m.creates().length, 0);
});

test('save: secure note, and a client ID beside its secret, never on the command line', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const dir = mkdtempSync(path.join(tmpdir(), 'av-save-'));
  const f1 = path.join(dir, 'a'), f2 = path.join(dir, 'b');
  writeFileSync(f1, 'line one\nline two\n'); writeFileSync(f2, SECRET);
  await v.save({ vault: 'api-keys', title: 'Setup note', category: 'secure_note', secret_file: f1 });
  writeFileSync(f1, 'main-credential-value');
  const r = await v.save({ vault: 'api-keys', title: 'OAuth app', category: 'api_credential', secret_file: f1, fields: [{ label: 'client id', value: 'abc-123' }, { label: 'client secret', secret_file: f2 }] });
  assert.equal(r.secret_file_deleted, true); assert.ok(!existsSync(f1) && !existsSync(f2));
  const [note, app] = m.creates();
  assert.equal(JSON.parse(note.input).fields[0].value, 'line one\nline two');
  assert.deepEqual(JSON.parse(app.input).fields.map(x => [x.label, x.type]), [['credential', 'CONCEALED'], ['client id', 'STRING'], ['client secret', 'CONCEALED']]);
  assert.ok(!JSON.stringify([app.argv, r]).includes(SECRET));
});

test('save refuses OTP seeds, built-in or repeated labels, token-shaped plain values and browser items with no site', { skip: !posix }, async () => {
  const { v, m } = vaultWith();
  const f = path.join(mkdtempSync(path.join(tmpdir(), 'av-save-')), 'k'); writeFileSync(f, SECRET);
  const base = { vault: 'api-keys', title: 'x', category: 'api_credential', secret_file: f };
  for (const [fields, re] of [
    [[{ label: 'one-time password', secret_file: f }], /OTP/], [[{ label: 'password', secret_file: f }], /built-in/],
    [[{ label: 'a', value: 'b' }, { label: 'A', value: 'c' }], /repeated/], [[{ label: 'a' }], /exactly one/],
    [[{ label: 'a', value: TOKEN }], /looks like a secret/], [[{ label: 'a', value: TOKEN }], /looks like a secret/],
  ]) await refuses(v.save({ ...base, fields }), re);
  await refuses(v.save({ ...base, category: 'constructor' }), /category must be/);
  await refuses(v.save({ vault: 'browser-logins', title: 'x', category: 'password', generate_password: true }), /needs its url/);
  assert.equal(m.creates().length, 0); assert.ok(existsSync(f), 'a refused save leaves the file');
});

// ------------------------------------------------------------ update (write, Josh 22 Dec 2026)

function updateScenario() {
  const sc = baseScenario(); sc.save_new = true;
  sc.details[id('a')] = { id: id('a'), title: 'OpenAI key', version: 4, category: 'API_CREDENTIAL', vault: { id: API.id }, updated_at: '2026-12-01T00:00:00Z',
    fields: [{ id: 'credential', label: 'credential', type: 'CONCEALED', value: 'old-credential-value' }, { id: 'x1', label: 'client secret', type: 'CONCEALED', value: 'old-client-secret' }] };
  sc.details[id('w')] = { id: id('w'), title: 'Example login', version: 7, category: 'LOGIN', vault: { id: WEB.id }, urls: [{ primary: true, href: 'https://example.com/login' }],
    fields: [{ id: 'username', purpose: 'USERNAME', label: 'username', type: 'STRING', value: 'old' }, { id: 'password', purpose: 'PASSWORD', label: 'password', type: 'CONCEALED', value: 'old-password' }] };
  return sc;
}

const NEW_ID = 'n'.repeat(26);
test('update: a rotated key goes into a new item beside the old one, which is never written', { skip: !posix }, async () => {
  const { v, m } = vaultWith(updateScenario());
  const f = path.join(mkdtempSync(path.join(tmpdir(), 'av-upd-')), 'k'); writeFileSync(f, SECRET + '\n');
  const r = await v.update({ vault: 'api-keys', item: 'OpenAI key', secret_file: f });
  assert.equal(r.updated, true); assert.equal(r.id, NEW_ID); assert.match(r.title, /^OpenAI key \(new [\d-]+ [\d:]+\)$/); assert.deepEqual(r.changed, ['credential']);
  assert.deepEqual(r.old_item, { id: id('a'), title: 'OpenAI key' });
  assert.equal(r.secret_file_deleted, true); assert.ok(!existsSync(f));
  assert.equal(m.edits().length, 0, 'an existing item is never written');
  m.update(s => {
    assert.equal(s.details[id('a')].fields[0].value, 'old-credential-value');
    assert.equal(s.details[NEW_ID].title, r.title); assert.equal(s.details[id('a')].title, 'OpenAI key'); assert.equal(s.details[NEW_ID].fields[0].value, SECRET); assert.equal(s.details[NEW_ID].fields[1].value, 'old-client-secret');
  });
  assert.ok(!/agentvault-synthetic|ECHOED|old-/.test(JSON.stringify(r)));
  // Replacing the new item again swaps the time in its title instead of adding a second one.
  m.update(s => { s.details[id('a')].title = 'OpenAI key (new 2026-01-01 00:00:00)'; }); writeFileSync(f, SECRET);
  assert.match((await v.update({ vault: 'api-keys', item: id('a'), secret_file: f })).title, /^OpenAI key \(new (?!2026-01-01)[\d-]+ [\d:]+\)$/);
});

test('update: username, tags, fields and a generated password all go into a new item; nothing is edited in place', { skip: !posix }, async () => {
  const sc = updateScenario();
  sc.details[id('a')].fields.push({ id: 'x2', label: 'region', type: 'STRING', value: 'old', section: { id: 's', label: 'Extra' } });
  const { v, m } = vaultWith(sc);
  await v.update({ vault: 'api-keys', item: 'OpenAI key', tags: ['x'], fields: [{ label: 'region', value: 'au' }, { label: 'owner', value: 'me' }] });
  m.update(s => {
    const made = s.details[NEW_ID]; assert.deepEqual(made.tags, ['x']);
    assert.deepEqual(made.fields.map(f => f.value), ['old-credential-value', 'old-client-secret', 'au', 'me']); assert.equal(made.fields[2].section.label, 'Extra');
    assert.equal(s.details[id('a')].fields[2].value, 'old');
  });
  const r = await v.update({ vault: 'browser-logins', item: 'Example login', username: 'new', generate_password: true });
  assert.deepEqual(r.changed, ['username', 'password']); assert.match(r.note, /passkey/); assert.equal(r.secret_file_deleted, undefined);
  m.update(s => { assert.equal(s.details[NEW_ID].fields[0].value, 'new'); assert.equal(s.details[id('w')].fields[1].value, 'old-password'); assert.equal(s.details[NEW_ID].urls[0].href, 'https://example.com/login'); });
  assert.equal(m.edits().length, 0); assert.ok(!/old-|GENERATED/.test(JSON.stringify([r, m.creates().map(c => c.argv)])));
  assert.ok(!m.creates().at(-1).input.includes('old-password'), 'the old password is not sent when a new one is generated');
});

test('update: a new item that is not exactly what was meant is never reported as done, and secret_file is kept', { skip: !posix }, async () => {
  const f = path.join(mkdtempSync(path.join(tmpdir(), 'av-upd-')), 'k'); writeFileSync(f, SECRET);
  const args = { vault: 'api-keys', item: 'OpenAI key', secret_file: f };
  for (const fault of [{ fail_last: true }, { create_loses: true }, { new_top: { urls: [{ href: 'https://other.example/' }] } }, { new_top: { tags: ['z'] } }, { new_top: { category: 'LOGIN' } },
    { new_top: { vault: { id: WEB.id } } }, { new_top: { title: 'Other' } }, { new_field: { section: { id: 's', label: 'Moved' } } }, { new_field: { type: 'STRING' } }, { new_field: { value: 'other-value' } },
    { extra_field: { id: 'credential', label: 'credential', type: 'CONCEALED', value: 'second-value' } }]) {
    const { v, m } = vaultWith({ ...updateScenario(), ...fault });
    await assert.rejects(v.update(args), e => /could not be confirmed.*old item was not changed/.test(e.message) && e.message.includes(NEW_ID), JSON.stringify(fault));
    assert.equal(m.edits().length, 0); assert.ok(existsSync(f));
  }
  await refuses(vaultWith({ ...updateScenario(), same_password: true }).v.update({ vault: 'browser-logins', item: 'Example login', generate_password: true }), /could not be confirmed/);
  const { v, m } = vaultWith({ ...updateScenario(), rotate: id('a') });
  await assert.rejects(v.update(args), e => /same moment/.test(e.message) && e.message.includes(id('a')) && e.message.includes(NEW_ID));
  m.update(s => assert.equal(s.details[id('a')].fields[1].value, 'rotated-by-someone')); assert.ok(existsSync(f));
  const sc = updateScenario(); delete sc.details[id('a')].version;
  await refuses(vaultWith(sc).v.update(args), /version/);
  const otp = updateScenario(); otp.details[id('w')].fields.push({ id: 'totp', label: 'one-time password', type: 'OTP', value: 'AB2DEFGH23JKLMN2' });
  await refuses(vaultWith(otp).v.update({ vault: 'browser-logins', item: 'Example login', generate_password: true }), /one-time code/);
});

test('update: only the file that was read is deleted, never one put in its place', { skip: !posix }, async () => {
  const f = path.join(mkdtempSync(path.join(tmpdir(), 'av-upd-')), 'k'); writeFileSync(f, SECRET);
  const { v } = vaultWith({ ...updateScenario(), swap_file: f });
  const r = await v.update({ vault: 'api-keys', item: 'OpenAI key', secret_file: f });
  assert.equal(r.updated, true); assert.equal(r.secret_file_deleted, false); assert.equal(readFileSync(f, 'utf8'), 'someone-elses-file');
});

test('update: a title that moved to another item is looked up afresh, and a rename in between is refused', { skip: !posix }, async () => {
  const { v, m } = vaultWith(updateScenario());
  await v.list({});
  m.update(s => { s.items[API.id].find(i => i.id === id('a')).title = 'Renamed'; });
  await refuses(v.update({ vault: 'api-keys', item: 'OpenAI key', tags: ['x'] }), /no item/);
  m.update(s => { s.items[API.id].find(i => i.id === id('a')).title = 'OpenAI key'; s.details[id('a')].title = 'Renamed'; });
  await refuses(v.update({ vault: 'api-keys', item: 'OpenAI key', tags: ['x'] }), /renamed/);
  assert.equal(m.edits().length, 0);
});

test('update checks a top-level website too, and op messages are withheld on value-bearing calls', { skip: !posix }, async () => {
  const sc = updateScenario(); sc.details[id('a')].url = 'https://www.commbank.com.au/';
  await refuses(vaultWith(sc).v.update({ vault: 'api-keys', item: 'OpenAI key', tags: ['x'] }), /sensitive site/);
  for (const [on, re] of [['item get', /withheld/], ['item create', /could not be confirmed/]]) {
    const bad = updateScenario(); bad.fail = { on, stderr: 'bad value: abc' };
    await assert.rejects(vaultWith(bad).v.update({ vault: 'api-keys', item: 'OpenAI key', tags: ['x'] }), e => re.test(e.message) && !e.message.includes('abc'));
  }
});

test('update refuses: other sites, sensitive sites, protected keys, card items, unknown items, empty changes, plain value over a secret', { skip: !posix }, async () => {
  const sc = updateScenario();
  const add = (c, title, extra) => { sc.items[API.id].push({ id: id(c), title, category: 'API_CREDENTIAL', vault: { id: API.id } });
    sc.details[id(c)] = { id: id(c), title, category: 'API_CREDENTIAL', vault: { id: API.id }, fields: [{ id: 'credential', label: 'credential', type: 'CONCEALED', value: 'some-old-value' }], ...extra }; };
  add('e', 'Agents RW 2026-12 token'); add('f', 'Plain name', { fields: [{ id: 'credential', label: 'credential', type: 'CONCEALED', value: TOKEN }] });
  add('g', 'Bank', { urls: [{ href: 'https://www.commbank.com.au/' }] });
  const { v, m } = vaultWith(sc);
  const f = path.join(mkdtempSync(path.join(tmpdir(), 'av-upd-')), 'k'); writeFileSync(f, SECRET);
  const api = { vault: 'api-keys', secret_file: f };
  for (const [args, re] of [
    [{ vault: 'browser-logins', item: 'Example login', url: 'https://example.com/new' }, /unknown/],
    [{ ...api, item: 'Agents RW 2026-12 token' }, /never change it/], [{ ...api, item: 'Plain name' }, /never change it/],
    [{ ...api, item: 'Bank' }, /sensitive site/], [{ ...api, item: 'Test card item' }, /only login/], [{ ...api, item: 'Dup' }, /share that title/],
    [{ ...api, item: 'Nope' }, /no item/], [{ ...api, vault: 'Personal', item: 'OpenAI key' }, /allowlist|vault/], [{ vault: 'api-keys', item: 'OpenAI key' }, /nothing to change/],
    [{ vault: 'api-keys', item: 'OpenAI key', fields: [{ label: 'client secret', value: 'plain' }] }, /concealed/],
    [{ ...api, item: 'OpenAI key', delete: true }, /unknown/],
  ]) await refuses(v.update(args), re);
  assert.equal(m.edits().length, 0); assert.ok(existsSync(f), 'a refused update leaves the file');
});

test('update refuses commas in tags, odd or mixed generate, and hidden key material', { skip: !posix }, async () => {
  const sc = updateScenario();
  const add = (c, title, field) => { sc.items[API.id].push({ id: id(c), title, category: 'SECURE_NOTE', vault: { id: API.id } });
    sc.details[id(c)] = { id: id(c), title, category: 'SECURE_NOTE', vault: { id: API.id }, fields: [field] }; };
  add('i', 'Key file', { id: 'notesPlain', label: 'notesPlain', type: 'STRING', value: '# created: x\n# public key: y\nAGE-SECRET-KEY-1ABC' });
  add('j', 'PAPERCLIP_BACKUPS', { id: 'notesPlain', label: 'notesPlain', type: 'STRING', value: 'old-note-value' });
  add('l', 'Site codes', { id: 'z', label: 'recovery_codes', type: 'STRING', value: 'old-note-value' });
  const { v, m } = vaultWith(sc);
  const web = { vault: 'browser-logins', item: 'Example login' }, api = { vault: 'api-keys', tags: ['x'] };
  for (const [args, re] of [
    [{ ...web, tags: ['a,b'] }, /no comma/], [{ ...web, username: 'n', generate_password: 'true' }, /true or false/],
    [{ ...api, item: 'Key file' }, /never change it/], [{ ...api, item: 'PAPERCLIP_BACKUPS' }, /never change it/], [{ ...api, item: 'Site codes' }, /never change it/],
  ]) await refuses(v.update(args), re);
  assert.equal(m.edits().length, 0);
});

test('update needs a recent op, and scrubs note text from op errors', { skip: !posix }, async () => {
  await refuses(vaultWith({ ...updateScenario(), version: '2.20.0' }).v.update({ vault: 'api-keys', item: 'OpenAI key', tags: ['t'] }), /needs op/);
  const sc = updateScenario(); sc.fail = { on: 'item create', stderr: 'bad template: old-note-text' };
  sc.items[API.id].push({ id: id('m'), title: 'Note', category: 'SECURE_NOTE', vault: { id: API.id } });
  sc.details[id('m')] = { id: id('m'), title: 'Note', version: 1, category: 'SECURE_NOTE', vault: { id: API.id }, fields: [{ id: 'notesPlain', label: 'notesPlain', type: 'STRING', value: 'old-note-text' }] };
  await assert.rejects(vaultWith(sc).v.update({ vault: 'api-keys', item: 'Note', tags: ['t'] }), e => /could not be confirmed/.test(e.message) && !e.message.includes('old-note-text'));
});

test('secret_file outside the temporary folder is refused and left alone', { skip: !posix }, async () => {
  const { v } = vaultWith();
  await refuses(v.save({ vault: 'api-keys', title: 'x', category: 'api_credential', secret_file: path.join(HERE, 'README.md') }), /temporary folder/);
  assert.ok(existsSync(path.join(HERE, 'README.md')));
});
