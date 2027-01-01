#!/usr/bin/env node
// Tests for cloud-dispatch-labels.mjs (synthetic text only). Same cases as test-cloud-dispatch-labels.py.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DEFAULT_SPEC, createNameVeto, loadSpec, createLabelContext, firstBlocking } from './cloud-dispatch-labels.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const CASES = JSON.parse(fs.readFileSync(path.join(HERE, 'fixtures', 'cloud-dispatch-labels-cases.json'), 'utf8'));

function casePatterns() {
  const spec = loadSpec();
  const pats = [
    ...Object.entries(CASES.extra_strict_patterns).map(([n, s]) => [n, new RegExp(s, 'i')]),
    ...Object.entries(spec.patterns).map(([n, s]) => [n, new RegExp(s, 'i')]),
  ];
  return pats;
}

test('spec file matches the built-in copy', () => {
  const data = JSON.parse(fs.readFileSync(path.join(HERE, 'sensitive-patterns.json'), 'utf8'));
  const { description, ...onDisk } = data.cloud_dispatch_labels;
  assert.ok(description);
  assert.deepEqual(onDisk, { ...DEFAULT_SPEC });
});

test('shared cases', () => {
  const pats = casePatterns();
  for (const c of CASES.cases) assert.equal(firstBlocking(c.text, pats), c.expect, c.text);
});

test('unreadable spec uses the built-in copy', () => {
  assert.deepEqual(loadSpec(path.join(HERE, 'no-such-file.json')), { ...DEFAULT_SPEC });
});

test('a broken spec stays strict', () => {
  const pats = [['patient_umrn', /\bumrns?\b/i]];
  assert.throws(() => createLabelContext({ ...DEFAULT_SPEC, exclusion_cue_regex: '(' }));
  assert.equal(firstBlocking('UMRN roster', pats), 'patient_umrn');
});

test('global-flag patterns are not affected by lastIndex', () => {
  const g = /\bumrns?\b/gi;
  assert.equal(firstBlocking('Summarise the UMRN list.', [['patient_umrn', g]]), 'patient_umrn');
  assert.equal(firstBlocking('Summarise the UMRN list.', [['patient_umrn', g]]), 'patient_umrn');
});

// Josh, 13 Dec 2026 (batch A): bare WA Health / Medicare labels are no longer in the refusal set.
test('WA Health and Medicare labels are not tripwires any more', () => {
  const names = Object.keys(loadSpec().patterns);
  assert.deepEqual(names, ['patient_umrn']);
  const pats = casePatterns();
  assert.equal(firstBlocking('WA Health roster and Medicare rebate item numbers', pats), null);
  assert.equal(firstBlocking('UMRN 1234567', pats), 'patient_umrn');
});

test('the one-pass name veto gives the regex answer on every short text', () => {
  const rx = new RegExp(DEFAULT_SPEC.name_veto_regex);
  const veto = createNameVeto(DEFAULT_SPEC.name_veto_regex, DEFAULT_SPEC.name_veto_flags);
  const alphabet = ['A', 'b', "'", '\u2019', '-', ' ', '\n', '_', '1', '.', '\u00e9'];
  let texts = [''];
  let checked = 0;
  for (let len = 1; len <= 5; len += 1) {
    texts = texts.flatMap((t) => alphabet.map((c) => t + c));
    for (const t of texts) {
      if (veto.test(t) !== rx.test(t)) assert.fail(JSON.stringify(t));
      checked += 1;
    }
  }
  assert.equal(checked, 177_155);
  // Longer texts built from whole pieces, from a fixed seed.
  const pieces = ['Dr', 'Mr.', 'Miss', 'Prof', ' ', '  ', '\t', 'Ann', 'Lee', "O'Neil", 'no', 'UMRN', 'mail', '-', '_', '4', '\u2019s', 'X'];
  let seed = 7;
  const pick = (n) => { seed = (seed * 1103515245 + 12345) % 2147483648; return Math.floor((seed / 2147483648) * n); };
  for (let i = 0; i < 50_000; i += 1) {
    const t = Array.from({ length: 1 + pick(9) }, () => pieces[pick(pieces.length)]).join('');
    if (veto.test(t) !== rx.test(t)) assert.fail(JSON.stringify(t));
  }
});

test('the name veto stays quick on a long run of name characters, and still catches a name after it', () => {
  const veto = createNameVeto(DEFAULT_SPEC.name_veto_regex, DEFAULT_SPEC.name_veto_flags);
  const run = "Ab'".repeat(50_000);
  const t0 = performance.now();
  assert.equal(veto.test(`no ${run} x`), false);
  assert.equal(veto.test(`no ${run} Smith`), true);
  assert.ok(performance.now() - t0 < 2000, 'one pass should take milliseconds');
  // Another regex or flags from a spec are searched as they are.
  assert.equal(createNameVeto('zed', 'i').test('ZED'), true);
});

test('a system name beside the label still blocks, as in the Python twin', () => {
  assert.equal(firstBlocking('No UMRN in Google Drive', casePatterns()), 'patient_umrn');
});
