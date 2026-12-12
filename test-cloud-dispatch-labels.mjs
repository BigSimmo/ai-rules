#!/usr/bin/env node
// Tests for cloud-dispatch-labels.mjs (synthetic text only). Same cases as test-cloud-dispatch-labels.py.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { DEFAULT_SPEC, loadSpec, createLabelContext, firstBlocking } from './cloud-dispatch-labels.mjs';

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
  const pats = [['wa_health_label', /\bwa\s+health\b/i]];
  assert.throws(() => createLabelContext({ ...DEFAULT_SPEC, exclusion_cue_regex: '(' }));
  assert.equal(firstBlocking('WA Health roster', pats), 'wa_health_label');
});

test('global-flag patterns are not affected by lastIndex', () => {
  const g = /\bwa\s+health\b/gi;
  assert.equal(firstBlocking('Summarise WA Health mail.', [['wa_health_label', g]]), 'wa_health_label');
  assert.equal(firstBlocking('Summarise WA Health mail.', [['wa_health_label', g]]), 'wa_health_label');
});
