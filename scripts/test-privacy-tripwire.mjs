// Tests for scripts/privacy-tripwire.mjs. Fixtures are written to a temp folder at run time; every name and number is
// made up. The secret-shaped token is assembled at run time so this file holds no token-shaped literal.
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const SCRIPT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), 'privacy-tripwire.mjs');
const NAME_LINE = 'Reviewed Mrs Jane Citizen UMRN 1234567 on the ward today';
const BARE_LINE = 'The form asks for UMRN 1234567 only';
const TOKEN = ['gh', 'p_', 'a1B2c3D4e5'.repeat(3)].join('');
const TOKEN_LINE = `deploy_key = ${TOKEN}`;
// Substrings that must never appear in the output.
const FORBIDDEN = ['Jane', 'Citizen', '1234567', 'ward today', 'Reviewed', 'deploy_key', TOKEN, TOKEN.slice(0, 8), 'form asks'];

function setup() {
  const dir = mkdtempSync(path.join(tmpdir(), 'tripwire-'));
  return { dir, done: () => rmSync(dir, { recursive: true, force: true }) };
}
function put(dir, rel, text) {
  const p = path.join(dir, rel);
  mkdirSync(path.dirname(p), { recursive: true });
  writeFileSync(p, text);
  return p;
}
function run(args) {
  const r = spawnSync(process.execPath, [SCRIPT, ...args], { encoding: 'utf8' });
  return { code: r.status, out: r.stdout, err: r.stderr, all: `${r.stdout}\n${r.stderr}` };
}
function assertNoLeak(all) {
  for (const s of FORBIDDEN) assert.ok(!all.includes(s), `output leaked fixture text`);
}

test('name next to a UMRN-shaped id is reported as file:line reason_id', () => {
  const t = setup();
  try {
    const f = put(t.dir, 'notes/a.txt', `first line\n${NAME_LINE}\n`);
    const r = run([f]);
    assert.equal(r.code, 1);
    assert.equal(r.out.trim(), `${f}:2 paperclip_umrn_and_name`);
    assertNoLeak(r.all);
  } finally { t.done(); }
});

test('a bare UMRN alone is not reported', () => {
  const t = setup();
  try {
    const f = put(t.dir, 'notes/b.txt', `${BARE_LINE}\n`);
    const r = run([f]);
    assert.equal(r.code, 0);
    assert.equal(r.out.trim(), '');
  } finally { t.done(); }
});

test('a run-time-assembled token is reported without its text', () => {
  const t = setup();
  try {
    const f = put(t.dir, 'notes/c.txt', `ok\nok\n${TOKEN_LINE}\n`);
    const r = run([f]);
    assert.equal(r.code, 1);
    assert.equal(r.out.trim(), `${f}:3 secret`);
    assertNoLeak(r.all);
  } finally { t.done(); }
});

test('directories are walked; output is only path:line reason_id lines', () => {
  const t = setup();
  try {
    put(t.dir, 'd/one.txt', `${NAME_LINE}\n`);
    put(t.dir, 'd/sub/two.md', `x\n${TOKEN_LINE}\n`);
    put(t.dir, 'd/clean.txt', 'nothing here\n');
    const r = run([t.dir]);
    assert.equal(r.code, 1);
    const lines = r.out.trim().split('\n').sort();
    assert.equal(lines.length, 2);
    for (const l of lines) assert.match(l, /^\S+:\d+ [a-z_]+$/);
    assertNoLeak(r.all);
  } finally { t.done(); }
});

test('exit 0 and no output when everything is clean', () => {
  const t = setup();
  try {
    put(t.dir, 'ok.txt', 'plain text\nmore plain text\n');
    const r = run([t.dir]);
    assert.equal(r.code, 0);
    assert.equal(r.out, '');
  } finally { t.done(); }
});

test('allowlisted fixtures/ and tests/ path segments, .git, node_modules, binaries and big files are skipped', () => {
  const t = setup();
  try {
    put(t.dir, 'fixtures/a.txt', `${NAME_LINE}\n`);
    put(t.dir, 'x/tests/b.txt', `${NAME_LINE}\n`);
    put(t.dir, '.git/c.txt', `${NAME_LINE}\n`);
    put(t.dir, 'node_modules/p/d.txt', `${NAME_LINE}\n`);
    writeFileSync(path.join(t.dir, 'bin.dat'), Buffer.concat([Buffer.from(`${NAME_LINE}\n`), Buffer.from([0])]));
    writeFileSync(path.join(t.dir, 'big.txt'), `${NAME_LINE}\n`.repeat(2 * 1024 * 1024 / 56 + 10));
    const r = run([t.dir]);
    assert.equal(r.code, 0);
    assert.equal(r.out, '');
    // An explicit file path under an allowlisted segment is skipped too.
    assert.equal(run([path.join(t.dir, 'fixtures', 'a.txt')]).code, 0);
  } finally { t.done(); }
});

test('usage error without paths exits 2; missing path is reported without text', () => {
  assert.equal(run([]).code, 2);
  const r = run([path.join(tmpdir(), 'no-such-tripwire-path')]);
  assert.equal(r.code, 2);
});
