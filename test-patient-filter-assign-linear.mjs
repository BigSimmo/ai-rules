#!/usr/bin/env node
// Proof that coreAssignMatches (patient-filter.mjs) is an exact, linear-time rewrite of the old CORE_ASSIGN_RE.
// The old regex is kept here only, as the reference. Differential: every string in the repo's patient/secret
// fixtures plus a seeded fuzz of 120,000 strings must give the same matches (start, whole match, name, value).
// Timing: inputs that took seconds with the old regex ('Aaa_Bbb-' x 20000 took about 5.5 s) must take < 100 ms.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { coreAssignMatches, findCoreSpans } from './patient-filter.mjs';

const REFERENCE_RE = /\b((?:[A-Za-z][A-Za-z0-9]*[_-])*(?:api[_-]?key|access[_-]?key[_-]?id|secret[_-]?access[_-]?key|access[_-]?token|auth[_-]?token|refresh[_-]?token|token|password|passwd|pwd|secret|client[_-]?secret|private[_-]?key))["']?\s*[:=]\s*("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|[^\s,;"'`<>]+)/gi;

const reference = text => [...text.matchAll(REFERENCE_RE)].map(m => [m.index, m[0], m[1], m[2]]);
const rewritten = text => coreAssignMatches(text).map(m => [m.index, m[0], m[1], m[2]]);

function fixtureStrings() {
  const here = p => fileURLToPath(new URL(p, import.meta.url));
  const out = new Set();
  const walk = v => {
    if (typeof v === 'string') out.add(v);
    else if (Array.isArray(v)) { v.forEach(walk); if (v.every(x => typeof x === 'string')) out.add(v.join('')); }
    else if (v && typeof v === 'object') { for (const [k, x] of Object.entries(v)) { out.add(k); walk(x); } out.add(JSON.stringify(v)); }
  };
  for (const f of readdirSync(here('./fixtures/'))) if (f.endsWith('.json')) walk(JSON.parse(readFileSync(here(`./fixtures/${f}`), 'utf8')));
  walk(JSON.parse(readFileSync(here('./sensitive-patterns.json'), 'utf8')));
  for (const f of ['test-patient-filter.mjs', 'test-patient-filter.py', 'test-hardstops.mjs', 'test-hardstops.py']) {
    const src = readFileSync(here(`./${f}`), 'utf8');
    out.add(src);
    for (const line of src.split('\n')) out.add(line);
  }
  return [...out];
}

// mulberry32: small deterministic PRNG so the fuzz is the same on every run.
function rng(seed) {
  return () => {
    seed = (seed + 0x6D2B79F5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const KEYWORDS = ['api_key', 'api-key', 'apikey', 'API_KEY', 'access_key_id', 'access-key_id', 'secret_access_key', 'access_token',
  'auth_token', 'auth-token', 'refresh_token', 'token', 'TOKEN', 'Token', 'password', 'PassWord', 'passwd', 'pwd', 'secret', 'Secret',
  'client_secret', 'client-secret', 'private_key', 'privatekey', 'page_token', 'next-token', 'csrftoken', 'tok', 'secre', 'acc', 'ess', 'key', 'id'];
const PIECES = ['a', 'B', 'x1', 'Aaa', 'Bbb', '9', '42', 'db', 'my', 'z', 'Q7', '_', '-', '__', '-_', ':', '=', ' ', '  ', '\t', '\n',
  '"', "'", '\\', '\\"', ',', ';', '<', '>', '`', '.', '/', '$', '(', 'é', 'ſ', '\u212A', '\u00a0', '\u2028', '\u3000', '😀', '\u0130',
  'abcdefgh12', 'S3cr3tV4lue!', 'sk-', '=', ': ', '="', "='", '%'];
function fuzzString(next) {
  const n = Math.floor(next() * 24);
  let s = '';
  for (let i = 0; i < n; i++) {
    const r = next();
    if (r < 0.3) s += KEYWORDS[Math.floor(next() * KEYWORDS.length)];
    else s += PIECES[Math.floor(next() * PIECES.length)];
  }
  return s;
}

test('rewrite matches the reference regex on every fixture string', () => {
  const strings = fixtureStrings();
  assert.ok(strings.length > 500, `fixture corpus unexpectedly small: ${strings.length}`);
  let withMatch = 0;
  for (const s of strings) {
    const want = reference(s);
    if (want.length) withMatch += 1;
    assert.deepEqual(rewritten(s), want, `fixture differs: ${JSON.stringify(s.slice(0, 200))}`);
  }
  assert.ok(withMatch > 10, `too few fixture strings exercise the assignment rule: ${withMatch}`);
});

test('rewrite matches the reference regex on 120,000 seeded fuzz strings', () => {
  const next = rng(0xB3A55);
  let withMatch = 0, diffs = 0, first = null;
  for (let i = 0; i < 120000; i++) {
    const s = fuzzString(next);
    const want = reference(s);
    if (want.length) withMatch += 1;
    const got = rewritten(s);
    if (JSON.stringify(got) !== JSON.stringify(want)) { diffs += 1; first ??= { s, want, got }; }
  }
  assert.equal(diffs, 0, `fuzz differences: ${diffs}; first: ${JSON.stringify(first)}`);
  assert.ok(withMatch > 10000, `fuzz too rarely matches: ${withMatch}`);
});

test('long name runs are linear: each input < 100 ms', () => {
  const inputs = {
    'Aaa_Bbb- x20000': 'Aaa_Bbb-'.repeat(20000),
    'Aaa_Bbb- x20000 then token=': 'Aaa_Bbb-'.repeat(20000) + 'token=S3cr3tV4lue99',
    'Aaa_Bbb- x20000 then token (no value)': 'Aaa_Bbb-'.repeat(20000) + 'token',
    'a_ x100000': 'a_'.repeat(100000),
    'a1- x80000 password:': 'a1-'.repeat(80000) + 'password: hunter2hunter2',
    'token_ x30000': 'token_'.repeat(30000),
    'secret- x30000 =': 'secret-'.repeat(30000) + '=',
    '_token x30000': '_token'.repeat(30000),
    'name token= x20000': 'x_token=abcdefgh12 '.repeat(20000),
    'token=" unterminated': 'token="' + 'a'.repeat(200000),
  };
  const timed = (name, fn) => {
    const t0 = performance.now();
    fn();
    const ms = performance.now() - t0;
    assert.ok(ms < 100, `${name}: ${ms.toFixed(1)} ms`);
  };
  for (const [name, text] of Object.entries(inputs)) timed(name, () => coreAssignMatches(text));
  // The whole core check on the input that caused the hub rollback (other rules are out of scope for this test).
  for (const name of ['Aaa_Bbb- x20000', 'Aaa_Bbb- x20000 then token=']) timed(`findCoreSpans ${name}`, () => findCoreSpans(inputs[name]));
  const long = 'Aaa_Bbb-'.repeat(20000) + 'token=S3cr3tV4lue99';
  assert.deepEqual(rewritten(long), [[0, long, long.slice(0, -'=S3cr3tV4lue99'.length), 'S3cr3tV4lue99']]);
});
