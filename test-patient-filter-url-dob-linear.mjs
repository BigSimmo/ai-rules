#!/usr/bin/env node
// Proof that coreUrlPasswordMatches and paperclipDobNameSpans (patient-filter.mjs) are exact, linear-time rewrites of
// the old CORE_URL_PASSWORD_RE and the old DOB-adjacent paperclip name regex. The old regexes are kept here only, as
// the reference. Differential: every string in the repo's patient/secret fixtures plus a seeded fuzz of 120,000
// strings per rule must give the same matches (URL: start, whole match, password; DOB: spans). Timing: inputs that
// took seconds with the old regexes ('secret-' x 30000 + '=' took 0.4-9 s; "Aa-" x 66667 about 27 s) must take < 100 ms.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { coreUrlPasswordMatches, findCoreSpans, paperclipDobNameSpans } from './patient-filter.mjs';

const REFERENCE_RE = /\b[a-z][a-z0-9+.-]*:\/\/[^\s/@:<>"'`]*:([^\s/@<>"'`]+)@/gi;

const DOB_REFERENCE_RE = /\b(?!(?:[Uu][Mm][Rr][Nn]|[Mm][Rr][Nn]|[Uu][Rr][Nn]|[Dd][Oo][Bb])\b)[A-Z][a-zA-Z'’-]+(?:\s*[,(]\s*|\s+)(?:[Dd][Oo][Bb]|D\.O\.B\.?)(?![A-Za-z])/g;
const dobReference = text => [...text.matchAll(DOB_REFERENCE_RE)].map(m => [m.index, m.index + m[0].length]);

const reference = text => [...text.matchAll(REFERENCE_RE)].map(m => [m.index, m[0], m[1]]);
const rewritten = text => coreUrlPasswordMatches(text).map(m => [m.index, m[0], m[1]]);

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
  // Hand-written URL cases, including near misses.
  for (const s of ['postgres://admin:hunter2@db.internal:5432/app', 'https://user:pa:ss@host', 'redis://:s3cret@cache', 'x+y.z-1://u:p@h',
    'see http://a:b@c and ftp://d:e@f', 'http://user@host', 'http://user:@host', 'http//user:pw@host', 'http:/user:pw@host',
    '_http://user:pw@host', '9http://u:p@h', 'a_b://u:p@h', 'a.b-c+d://u:p@h', 'é://u:p@h', 'ſ://u:p@h', '\u212A://u:p@h',
    'http://us er:pw@host', 'http://user:p w@host', 'http://user:pw @host', 'http://u/x:pw@host', 'http://u:p/w@host',
    'http://u:p@@host', 'http://u::p@host', 'http://u:p:q@host', 'a://b://c:d@e', 'a://b:c://d:e@f', 'HTTP://U:P@H',
    '`http://u:p@h`', '<http://u:p@h>', '"http://u:p@h"', "'http://u:p@h'", 'http://u\u00a0:p@h', 'http://u:p\u2028@h',
    'http://u\x0b:p@h', 'http://u:p\x1c@h']) out.add(s);
  for (const s of ['Jane Citizen DOB 01/02/1990', 'Citizen, DOB: 1/2/90', 'Citizen (DOB 1990)', 'Citizen D.O.B. 1990', 'Citizen D.O.B 1990',
    'Citizen dob', 'Citizen DOBs', 'Citizen DOB1', 'MRN DOB 1', 'Umrn dob', 'URN, DOB', 'DOB DOB', "O'Brien DOB", 'Smith-Jones  ,  ( DOB',
    'Smith’s DOB', 'x-Smith DOB', '_Smith DOB', '9Smith DOB', 'éSmith DOB', 'SmithDOB', 'Smith\nDOB', 'Smith\u00a0DOB', 'Smith\x1cDOB',
    'A DOB', 'Ab DOB', 'Ab-Cd-Ef DOB', 'MRN-Smith DOB', 'Mrn1 Smith DOB', 'Ab D.O.B.x', 'Ab D.O.Bx', 'Ab (( DOB', 'Ab ,( DOB']) out.add(s);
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
const SCHEMES = ['http', 'https', 'HTTPS', 'postgres', 'redis', 's3+x', 'a.b', 'git-ssh', 'x1', 'a', 'Z', '9a', '_a', 'secret-', 'eyJ', 'sk-'];
const PIECES = ['a', 'B', 'x1', 'user', 'pw', 'S3cr3t!', '9', '_', '-', '+', '.', '://', ':', '//', '/', ':/', '@', '@@', ':@', '::',
  ' ', '\t', '\n', '"', "'", '`', '<', '>', '?', '#', '%41', '=', ',', ';', 'é', 'ſ', '\u212A', '\u00a0', '\u2028', '\u3000', '😀', '\u0130',
  '\x0b', '\x1c', '\r', '\f', 'host', 'db.internal:5432'];
const pick = (next, arr) => arr[Math.floor(next() * arr.length)];
function fuzzPieces(next, n) {
  let s = '';
  for (let i = 0; i < n; i++) {
    const r = next();
    if (r < 0.2) s += pick(next, SCHEMES);
    else if (r < 0.3) s += '://';
    else s += pick(next, PIECES);
  }
  return s;
}
// Half free-form, half URL-shaped (scheme://user:password@host with random pieces in each part) so both hits and near misses are common.
function fuzzString(next) {
  if (next() < 0.5) return fuzzPieces(next, Math.floor(next() * 24));
  const part = () => fuzzPieces(next, Math.floor(next() * 3));
  return part() + pick(next, SCHEMES) + '://' + part() + ':' + part() + '@' + part();
}

test('URL rewrite matches the reference regex on every fixture string', () => {
  const strings = fixtureStrings();
  assert.ok(strings.length > 500, `fixture corpus unexpectedly small: ${strings.length}`);
  let withMatch = 0;
  for (const s of strings) {
    const want = reference(s);
    if (want.length) withMatch += 1;
    assert.deepEqual(rewritten(s), want, `fixture differs: ${JSON.stringify(s.slice(0, 200))}`);
  }
  assert.ok(withMatch > 10, `too few fixture strings exercise the URL rule: ${withMatch}`);
});

test('URL rewrite matches the reference regex on 120,000 seeded fuzz strings', () => {
  const next = rng(0xB3A56);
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

const NAMES = ['Smith', 'Jane', 'O\'Brien', 'Smith-Jones', 'Ab', 'A', 'MRN', 'Mrn', 'UMRN', 'URN', 'DOB', 'Dob', 'Aa-', "Aa'", 'Aa’', 'x', 'ab', 'Q'];
const DOB_PIECES = ['DOB', 'dob', 'Dob', 'D.O.B.', 'D.O.B', 'D.O.', ' ', '  ', '\t', '\n', ',', '(', ', ', ' (', '-', "'", '’', '.', ':', '1',
  '_', '9', 'é', 'ſ', '\u212A', '\u00a0', '\u2028', '\x1c', '\x0b', 'x', 's', 'B', '😀', '/'];
function dobPieces(next, n) {
  let s = '';
  for (let i = 0; i < n; i++) s += next() < 0.4 ? pick(next, NAMES) : pick(next, DOB_PIECES);
  return s;
}
// Half free-form, half name-shaped (word, separator, DOB label, with random pieces around) so hits and near misses are common.
const DOB_SEPS = [' ', ', ', ' (', '(', ',', '\t', '  ,  ', ' ( ', '\n', '-', ''];
const DOB_LABELS = ['DOB', 'dob', 'D.O.B.', 'D.O.B', 'DOBx', 'D.O.Bx', 'D.O.B.x', 'Dob1'];
function dobFuzzString(next) {
  if (next() < 0.5) return dobPieces(next, Math.floor(next() * 16));
  const part = () => dobPieces(next, Math.floor(next() * 3));
  return part() + pick(next, NAMES) + part() + pick(next, DOB_SEPS) + pick(next, DOB_LABELS) + part();
}

test('DOB rewrite matches the reference regex on every fixture string', () => {
  const strings = fixtureStrings();
  let withMatch = 0;
  for (const s of strings) {
    const want = dobReference(s);
    if (want.length) withMatch += 1;
    assert.deepEqual(paperclipDobNameSpans(s), want, `fixture differs: ${JSON.stringify(s.slice(0, 200))}`);
  }
  assert.ok(withMatch > 10, `too few fixture strings exercise the DOB rule: ${withMatch}`);
});

test('DOB rewrite matches the reference regex on 120,000 seeded fuzz strings', () => {
  const next = rng(0xB3A57);
  let withMatch = 0, diffs = 0, first = null;
  for (let i = 0; i < 120000; i++) {
    const s = dobFuzzString(next);
    const want = dobReference(s);
    if (want.length) withMatch += 1;
    const got = paperclipDobNameSpans(s);
    if (JSON.stringify(got) !== JSON.stringify(want)) { diffs += 1; first ??= { s, want, got }; }
  }
  assert.equal(diffs, 0, `fuzz differences: ${diffs}; first: ${JSON.stringify(first)}`);
  assert.ok(withMatch > 10000, `fuzz too rarely matches: ${withMatch}`);
});

test('long name runs before DOB are linear: each input < 100 ms', () => {
  const inputs = {
    'Aa- x66667': 'Aa-'.repeat(66667),
    "Aa' x66667": "Aa'".repeat(66667),
    'Aa’ x66667': 'Aa’'.repeat(66667),
    'Aa- x66667 then DOB': 'Aa-'.repeat(66667) + 'Ab DOB',
    'Aa- x66667 DOB': 'Aa-'.repeat(66667) + ' DOB',
    'URN- x50000': 'URN-'.repeat(50000),
    'A x200000': 'A'.repeat(200000),
    'Ab + spaces': 'Ab' + ' '.repeat(200000),
    'Ab DOB x25000': 'Ab DOB '.repeat(25000),
  };
  for (const [name, text] of Object.entries(inputs)) {
    const t0 = performance.now();
    paperclipDobNameSpans(text);
    const ms = performance.now() - t0;
    assert.ok(ms < 100, `${name}: ${ms.toFixed(1)} ms`);
  }
  const long = inputs['Aa- x66667 DOB'];
  assert.deepEqual(paperclipDobNameSpans(long), [[0, long.length]]);
});

test('long scheme runs are linear: each input < 100 ms', () => {
  const inputs = {
    'secret- x30000 =': 'secret-'.repeat(30000) + '=',
    'x- x100000': 'x-'.repeat(100000),
    'a. x100000': 'a.'.repeat(100000),
    'a1- x70000': 'a1-'.repeat(70000),
    'a-b. x50000': 'a-b.'.repeat(50000),
    'sk- x70000': 'sk-'.repeat(70000),
    'eyJ... x15000': 'eyJaaaaaaaaa.'.repeat(15000),
    'a. x100000 then URL': 'a.'.repeat(100000) + '://user:S3cr3tV4lue@host',
    'a:// x50000': 'a://'.repeat(50000),
    'a://b then colons': 'a://b' + ':'.repeat(200000),
    'a://b: then no @': 'a://b:' + 'c'.repeat(200000),
    'URL x10000': 'http://u:S3cr3tpw@h '.repeat(10000),
  };
  const timed = (name, fn) => {
    const t0 = performance.now();
    fn();
    const ms = performance.now() - t0;
    assert.ok(ms < 100, `${name}: ${ms.toFixed(1)} ms`);
  };
  for (const [name, text] of Object.entries(inputs)) timed(name, () => coreUrlPasswordMatches(text));
  for (const name of ['secret- x30000 =', 'x- x100000', 'a. x100000 then URL']) timed(`findCoreSpans ${name}`, () => findCoreSpans(inputs[name]));
  const long = inputs['a. x100000 then URL'];
  assert.deepEqual(rewritten(long), [[0, long.slice(0, -'host'.length), 'S3cr3tV4lue']]);
});
