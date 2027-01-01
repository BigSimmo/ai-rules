// Tests for scripts/supermemory-patient-filter.mjs and scripts/supermemory-capture-filter.mjs, run against a fake copy
// of the plugin's hooks. Every name and number here is made up (Jane Citizen, A1234567, 7654321 ...).
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, existsSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  findTargets, apply, remove, isPatched, filterLoads, patchedFilterPath, checkTarget, ensure, apiFileFor, scopeFileFor, patchBlock,
} from './supermemory-patient-filter.mjs';
import { maskCaptureText, maskCaptureValue, maskSessionRaw, mailHoldReason, WITHHELD } from './supermemory-capture-filter.mjs';

// Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"): by default Supermemory captures get the one shared core filter;
// the identifier-on-its-own masking these tests cover comes back with HARDSTOPS_STRICT=1, so they run under it (child
// processes inherit it). The default behaviour has its own test at the end.
process.env.HARDSTOPS_STRICT = '1';

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const FILTER = path.join(REPO, 'scripts', 'supermemory-capture-filter.mjs');
const SCRIPT = path.join(REPO, 'scripts', 'supermemory-patient-filter.mjs');
const HOOK = path.join(REPO, 'run-ward-shell-hook.mjs');
const CLINICAL = 'Reviewed Mrs Jane Citizen UMRN 1234567 on the ward today';
const PLAIN = 'Fixed the deploy script; key sk-test-abc stays out';
const FAKE_IDS = ['A1234567', '1234567', '7654321', '2123 45670 1', '8003 6012 3456 7890', '01/02/1980'];
const LOADS = filterLoads(FILTER);
const needsEsm = { skip: !LOADS && 'Node lacks require(esm)' };

const ORIGINAL = `'use strict';
function redactSecrets(text) { if (typeof text !== 'string' || !text) return text; return text.replace(/sk-[a-z-]+/g, '[REDACTED:key]'); }
module.exports = { redactSecrets };
`;
// Shaped like the plugin's hooks/lib/api.js: the write functions take the content as their third or fourth argument.
const API = `'use strict';
const sent = [];
async function addMemory(baseUrl, apiKey, content, namespace, metadata, options) { sent.push(content); return { id: 'm' }; }
async function addSession(baseUrl, apiKey, namespace, raw, options) { sent.push(raw); return { id: 's' }; }
async function getProfile() { return {}; }
function useV5() { return true; }
module.exports = { addMemory, addSession, getProfile, useV5, sent };
`;
const SCOPE = `'use strict';
function getSkipReason(input, settings) { return settings.stop ? 'orchestrated' : null; }
module.exports = { getSkipReason };
`;

function pluginUnder(root) {
  const hooks = path.join(root, 'cache', 'supermemory-plugins', 'claude-supermemory', '0.4.0', 'plugin', 'hooks');
  mkdirSync(path.join(hooks, 'lib'), { recursive: true });
  writeFileSync(path.join(hooks, 'capture.js'), 'const skipReason = getSkipReason(input, settings);\n');
  writeFileSync(path.join(hooks, 'lib', 'redact.js'), ORIGINAL);
  writeFileSync(path.join(hooks, 'lib', 'api.js'), API);
  writeFileSync(path.join(hooks, 'lib', 'session-scope.js'), SCOPE);
  return { root, redact: path.join(hooks, 'lib', 'redact.js'), api: path.join(hooks, 'lib', 'api.js') };
}

function fakePlugin(t) {
  const root = mkdtempSync(path.join(tmpdir(), 'sm-plugins-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  return pluginUnder(root);
}

// Load the patched module in a fresh Node so require() caches don't leak between tests.
function run(file, text) {
  const r = spawnSync(process.execPath, ['-e',
    `process.stdout.write(String(require(${JSON.stringify(file)}).redactSecrets(${JSON.stringify(text)})))`], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout;
}

// What the plugin's default v5 path does (hooks/lib/session.js filterRecords, then capture.js addSession): each record
// is serialised with a replacer that redacts one string at a time, and the joined records go to addSession.
function captureV5(plugin, entries) {
  const code = `
    const { redactSecrets } = require(${JSON.stringify(plugin.redact)});
    const api = require(${JSON.stringify(plugin.api)});
    const redactValue = (_k, v) => (typeof v === 'string' ? redactSecrets(v) : v);
    const raw = ${JSON.stringify(entries)}.map((e) => JSON.stringify(e, redactValue)).join('\\n') + '\\n';
    api.addSession('https://example.invalid', 'key', 'ns', raw, {}).then(() => process.stdout.write(api.sent.join('')));`;
  const r = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout;
}

const assertNoIds = (out) => { for (const id of FAKE_IDS) assert.ok(!out.includes(id), `${id} leaked: ${out}`); };

test('capture screens separated identifiers without rewriting ordinary text or neighbouring records', () => {
  const id = 'Q0000000';
  const held = '[REDACTED:patient_filter_withheld]';
  const check = (text, expected) => {
    assert.equal(maskCaptureText(text), expected);
    const payload = value => ({ content: [{ text: value }], note: 'Keep the SOP' });
    assert.deepEqual(maskCaptureValue(payload(text)), payload(expected));
    const session = value => [payload(value), { text: 'Next turn' }].map(row => JSON.stringify(row)).join('\n') + '\n';
    assert.equal(maskSessionRaw(session(text)), session(expected));
  };
  // Josh, 1 Jan 2027: hide, don't block. An unlabelled code now passes; the labelled one is still hidden.
  check(id, id);
  check('_' + id + '_', '_' + id + '_');
  check('MRN: ' + id, 'MRN: [patient details removed]');
  for (const separator of '\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\ufeff') {
    const split = id.slice(0, 4) + separator + id.slice(4);
    check(split, held);
    check('_' + split + '_', held);
    check('note' + separator + id, 'note' + separator + id);
    check('team' + separator + 'calendar', 'team' + separator + 'calendar');
  }
  for (const safe of [
    'Public WA Health inpatient SOP', 'Workflow checklist for discharge and referrals',
    'Patient name: required', 'MRN: [blank]', 'DOB: dd/mm/yyyy', 'personal travel plans',
    'team calendar', 'task_id_42', 'order reference ORD-42', 'order 1111111111',
    'guideline for medication orders', 'long_term_workflow_v2',
  ]) check(safe, safe);
});

const invisibleSeparators = '\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2060\ufeff';
const asSession = rows => rows.map(row => JSON.stringify(row)).join('\n') + '\n';

test('capture screens mixed boundary and internal separators without losing adjacent fields', () => {
  const id = 'Q0000000';
  const held = '[REDACTED:patient_filter_withheld]';
  const payload = text => ({ content: [{ text }], note: 'Keep the SOP' });
  for (const gap of invisibleSeparators) {
    const split = id.slice(0, 4) + gap + id.slice(4);
    for (const text of ['note' + gap + split, split + gap + 'post']) {
      assert.equal(maskCaptureText(text), held);
      assert.deepEqual(maskCaptureValue(payload(text)), payload(held));
      const session = value => asSession([{ text: 'Previous' }, payload(value), { text: 'Next' }]);
      assert.equal(maskSessionRaw(session(text)), session(held));
    }
    // Beside a name the number is found and masked, so the rest of the text can stay.
    const named = 'Jane Citizen note' + gap + split;
    assert.doesNotMatch(maskCaptureText(named) + JSON.stringify(maskCaptureValue(payload(named))) + maskSessionRaw(asSession([payload(named)])), /Jane|Citizen|Q000|0000/);
    for (let i = 1; i < id.length; i++) {
      assert.equal(maskCaptureText('note' + gap + id.slice(0, i) + gap + gap + id.slice(i) + gap + 'post'), held);
    }
  }
});

test('capture screens split MRN and DOB labels in text, objects and session records', () => {
  for (const gap of invisibleSeparators) {
    for (const [field, sample] of [['MRN', '0000000'], ['dob', '01/01/1900']]) {
      const key = field.split('').join(gap);
      const masked = '[patient details removed]';
      const row = value => ({ [key]: value, note: 'Keep the SOP' });
      assert.deepEqual(maskCaptureValue(row(sample)), row(masked));
      assert.deepEqual(maskCaptureValue({ type: key, value: sample }), { type: key, value: masked });
      const session = value => asSession([row(value), { text: 'Next' }]);
      assert.equal(maskSessionRaw(session(sample)), session(masked));
      assert.ok(!maskCaptureText(key + ': ' + sample).includes(sample));
      assert.equal(maskCaptureText(key + ': 1'), '[REDACTED:patient_filter_withheld]');
      assert.equal(maskCaptureText(key + ': [blank]'), key + ': [blank]');
    }
  }
});

test('capture preserves professional records and existing identifier masks', () => {
  const rows = [
    { title: 'Discharge Checklist', revision: 'B1234567' },
    { subject: 'Weekly Standup', commit: 'a1234567' },
    { title: 'Supplier Invoice', invoice_id: 'A1234567' },
    { build_2000000000_done: 'keep' }, { release_A1234567_done: 'keep' },
    { title: 'WA Health workflow SOP', mrn: '[blank]', dob: 'dd/mm/yyyy' },
    { '{"year": 2026}': 'keep', '{"year":2026}': 'keep' },
    { title: 'Review\u200b notes', uuid: 'a0000000-0000-0000-0000-000000000000' },
  ];
  // Josh, 1 Jan 2027: hide, don't block. Unlabelled codes are kept; the labelled row is hidden.
  rows.push({ title: 'Supplier Invoice', mrn: 'A1234567' });
  const expected = rows.map(row => ({ ...row }));
  expected[expected.length - 1].mrn = '[patient details removed]';
  assert.deepEqual(maskCaptureValue(rows), expected);
  assert.equal(maskSessionRaw(asSession(rows)), asSession(expected));
  const paired = maskCaptureText(JSON.stringify({ Q0000000: 'omit', ok: 'keep', name: 'Jane Citizen' }));
  assert.ok(!paired.includes('Jane Citizen') && !paired.includes('Q0000000'));
});

test('finds the installed copy and nothing else', (t) => {
  const { root, redact } = fakePlugin(t);
  // Decoy 1: has capture.js but no 'supermemory' in its path. Decoy 2: a supermemory path without capture.js.
  mkdirSync(path.join(root, 'other', 'hooks', 'lib'), { recursive: true });
  writeFileSync(path.join(root, 'other', 'hooks', 'lib', 'redact.js'), ORIGINAL);
  writeFileSync(path.join(root, 'other', 'hooks', 'capture.js'), '// capture\n');
  mkdirSync(path.join(root, 'supermemory-old', 'hooks', 'lib'), { recursive: true });
  writeFileSync(path.join(root, 'supermemory-old', 'hooks', 'lib', 'redact.js'), ORIGINAL);
  assert.deepEqual(findTargets(root), [redact]);
});

test('apply masks patient details, keeps secret redaction and is idempotent', needsEsm, (t) => {
  const { redact, api } = fakePlugin(t);
  assert.equal(apply(redact, FILTER), 'patched');
  assert.equal(apply(redact, FILTER), 'already patched');
  for (const f of [redact, api]) assert.equal(readFileSync(f, 'utf8').split('ai-rules patient filter v3').length, 2);
  const out = run(redact, CLINICAL);
  assert.ok(!out.includes('1234567'), out);
  assert.ok(out.includes('[patient details removed]'), out);
  assert.equal(run(redact, PLAIN), 'Fixed the deploy script; key [REDACTED:key] stays out');
});

test('an identifier is masked with no name anywhere near it', needsEsm, (t) => {
  const { redact } = fakePlugin(t);
  apply(redact, FILTER);
  // Josh, 1 Jan 2027: hide, don't block. An unlabelled code passes; its labelled twin is hidden.
  assert.equal(run(redact, 'ticket mentions A1234567'), 'ticket mentions A1234567');
  for (const text of ['ticket MRN A1234567', 'MRN 7654321', 'Medicare 2123 45670 1', 'IHI 8003 6012 3456 7890', 'DOB: 01/02/1980']) {
    const out = run(redact, text);
    assertNoIds(out);
    assert.ok(out.includes('[patient details removed]'), out);
  }
  // Ordinary coding numbers are left alone.
  assert.equal(run(redact, 'PR 326, commit 50f8cf4, port 8742'), 'PR 326, commit 50f8cf4, port 8742');
});

test('v5 capture: a name and an identifier in different fields of one record are masked', needsEsm, (t) => {
  const plugin = fakePlugin(t);
  apply(plugin.redact, FILTER);
  const out = captureV5(plugin, [{
    type: 'assistant',
    message: { content: [{ type: 'tool_use', name: 'mcp__records__lookup', input: { patient: 'Mrs Jane Citizen', identifier: 'UMRN A1234567' } }] },
  }]);
  assertNoIds(out);
  assert.ok(out.includes('[patient details removed]'), out);
});

test('v5 capture: a bare number under an identifier key in a tool input is masked', needsEsm, (t) => {
  const plugin = fakePlugin(t);
  apply(plugin.redact, FILTER);
  const out = captureV5(plugin, [{
    type: 'assistant',
    message: { content: [{ type: 'tool_use', name: 'mcp__records__lookup', input: { name: 'Jane Citizen', mrn: '7654321', umrn: 1234567 } }] },
  }]);
  assertNoIds(out);
  assert.equal(JSON.parse(out.trim()).message.content[0].input.mrn, '[patient details removed]');
});

test('v5 capture: the name and the number in separate text blocks and separate records are masked', needsEsm, (t) => {
  const plugin = fakePlugin(t);
  apply(plugin.redact, FILTER);
  const out = captureV5(plugin, [
    { type: 'user', message: { content: [{ type: 'text', text: 'Patient: Jane Citizen' }, { type: 'text', text: 'MRN 7654321' }] } },
    { type: 'user', toolUseResult: { patient: { surname: 'Citizen', dob: '1980-02-01', medicare: '2123 45670 1' } } },
    { type: 'assistant', message: { content: [{ type: 'text', text: 'Her IHI is 8003 6012 3456 7890 and DOB: 01/02/1980' }] } },
  ]);
  assertNoIds(out);
  assert.ok(!out.includes('1980-02-01'), out);
  assert.equal(out.trim().split('\n').length, 3, 'one line per record is kept');
});

test('addMemory (older path) is masked as a whole, and an unknown write is refused', needsEsm, (t) => {
  const plugin = fakePlugin(t);
  writeFileSync(plugin.api, API.replace('module.exports = { addMemory,', 'async function addDocumentV6() { return { id: "x" }; }\nmodule.exports = { addDocumentV6, addMemory,'));
  apply(plugin.redact, FILTER);
  const code = `
    const api = require(${JSON.stringify(plugin.api)});
    (async () => {
      await api.addMemory('u', 'k', 'Patient: Jane Citizen | UMRN A1234567', 'ns', {}, {});
      let refused = false;
      try { await api.addDocumentV6('u', 'k', 'MRN 7654321'); } catch { refused = true; }
      await api.getProfile();
      process.stdout.write(JSON.stringify({ sent: api.sent, refused }));
    })();`;
  const r = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  const { sent, refused } = JSON.parse(r.stdout);
  assert.equal(refused, true);
  assert.equal(sent.length, 1);
  assertNoIds(sent[0]);
});

test('fails closed when the filter cannot load', (t) => {
  const plugin = fakePlugin(t);
  apply(plugin.redact, path.join(tmpdir(), 'missing-patient-filter.mjs'));
  assert.equal(run(plugin.redact, PLAIN), '[REDACTED:patient_filter_unavailable]');
  assert.equal(captureV5(plugin, [{ type: 'user', message: { content: 'MRN 7654321' } }]), '[REDACTED:patient_filter_unavailable]');
});

test('a value that is not text is withheld', needsEsm, (t) => {
  const { redact } = fakePlugin(t);
  apply(redact, FILTER);
  const r = spawnSync(process.execPath, ['-e', `const f=require(${JSON.stringify(redact)}).redactSecrets;process.stdout.write(JSON.stringify([f(1234567), f(undefined) ?? null, f('')]))`], { encoding: 'utf8' });
  assert.deepEqual(JSON.parse(r.stdout), ['[REDACTED:patient_filter_unavailable]', null, '']);
});

test('maskSessionRaw withholds what it cannot read and keeps lines that are not JSON', () => {
  assert.equal(maskSessionRaw(42), '[REDACTED:patient_filter_withheld]');
  assert.equal(maskSessionRaw('plain line with MRN 7654321\n{"a":"ok"}\n'), 'plain line with MRN [patient details removed]\n{"a":"ok"}\n');
  assert.equal(maskCaptureText('nothing clinical here'), 'nothing clinical here');
});

// A tool result or file read reaches the capture as one string of JSON (review of PR 326). Fake values only.
const FAKE_RECORD = { name: 'Jane Citizen', mrn: '1234567', dob: '1980-01-02', medicare: '2123 45670 1', umrn: 7654321 };
const KEYED_IDS = ['1234567', '1980-01-02', '2123 45670 1', '7654321'];
const assertNoKeyedIds = (out) => { for (const id of KEYED_IDS) assert.ok(!out.includes(id), `${id} leaked: ${out}`); };

test('identifier keys inside text are masked: compact and pretty-printed JSON stay valid JSON', () => {
  for (const text of [JSON.stringify(FAKE_RECORD), JSON.stringify(FAKE_RECORD, null, 2), JSON.stringify([FAKE_RECORD], null, '\t')]) {
    const out = maskCaptureText(text);
    assertNoKeyedIds(out);
    const parsed = JSON.parse(out);
    const rec = Array.isArray(parsed) ? parsed[0] : parsed;
    assert.equal(rec.mrn, '[patient details removed]');
    assert.equal(rec.umrn, '[patient details removed]', 'a bare JSON number is masked too');
    assert.equal(out.includes('\n'), text.includes('\n'), 'the layout is kept');
  }
});

test('identifier keys inside text are masked where the text is not parseable JSON', () => {
  for (const text of [
    `Result: ${JSON.stringify(FAKE_RECORD)} (truncated`, // JSON inside prose
    `{"mrn":\n  "1234567", "dob" : 1980-01-02`, // broken JSON, value on the next line
    'log: {\\"mrn\\":\\"1234567\\",\\"umrn\\":7654321}', // JSON escaped inside another string
    "{'MRN': '1234567', 'Date_Of_Birth': '1980-01-02'}", // single quotes, any case
    'name: Jane Citizen\nmrn: 1234567\ndob: 1980-01-02\nmedicare: 2123 45670 1\nward: 4B', // YAML-ish
    'lookup?mrn=1234567&dob=1980-01-02; UMRN = 7654321', // key=value
  ]) {
    const out = maskCaptureText(text);
    assertNoKeyedIds(out);
    assert.ok(out.includes('[patient details removed]'), out);
  }
  assert.equal(maskCaptureText('name: x\nward: 4B'), 'name: x\nward: 4B');
  // Keys with no number after them, and ordinary keys with numbers, are left alone.
  assert.equal(maskCaptureText('the dob: field is required; mrn: unknown'), 'the dob: field is required; mrn: unknown');
  assert.equal(maskCaptureText('port: 8742, pr=326, commit: 50f8cf4'), 'port: 8742, pr=326, commit: 50f8cf4');
});

test('v5 capture: a tool result whose content is a JSON string of a record is masked', needsEsm, (t) => {
  const plugin = fakePlugin(t);
  apply(plugin.redact, FILTER);
  for (const content of [JSON.stringify(FAKE_RECORD), JSON.stringify(FAKE_RECORD, null, 2)]) {
    const entries = [
      { type: 'user', message: { content: [{ type: 'tool_result', tool_use_id: 't1', content }] } },
      { type: 'user', toolUseResult: { stdout: `mrn=1234567\ndob: 1980-01-02`, file: { content: JSON.stringify({ patient: FAKE_RECORD }) } } },
    ];
    const out = captureV5(plugin, entries);
    assertNoKeyedIds(out);
    const [first] = out.trim().split('\n');
    assert.equal(JSON.parse(JSON.parse(first).message.content[0].content).mrn, '[patient details removed]');
    // maskSessionRaw on its own (the addSession wrapper) catches it too, even without the redact.js patch.
    const raw = entries.map((e) => JSON.stringify(e)).join('\n') + '\n';
    assertNoKeyedIds(maskSessionRaw(raw));
  }
});

// Review of PR 326, second round: a value under an identifier key that is an object or a list, and labels joined to
// their number by anything other than `:`, `=`, `#`, `-` or a space. Fake values only.
test('a value under an identifier key that is an object or a list is masked all the way down', () => {
  const nested = [
    { mrn: { value: '1234567' } },
    { mrn: ['1234567', { system: 'local', value: 7654321 }] },
    { patient: { MRN: { history: [{ old: '1234567' }] }, dob: { iso: '1980-01-02' } } },
  ];
  for (const rec of nested) {
    for (const text of [JSON.stringify(rec), JSON.stringify(rec, null, 2)]) {
      const out = maskCaptureText(text);
      assertNoKeyedIds(out);
      JSON.parse(out); // still valid JSON
    }
    assertNoKeyedIds(maskSessionRaw(`${JSON.stringify({ type: 'user', toolUseResult: rec })}\n`));
  }
  assert.deepEqual(JSON.parse(maskCaptureText('{"mrn":{"value":"1234567","note":"none"}}')),
    { mrn: { value: '[patient details removed]', note: 'none' } });
  // The same, written inside text that is not valid JSON: inside prose, and cut off before the bracket closes.
  for (const text of [
    'see "mrn": ["1234567"] in the result',
    'Result: {"mrn": {"value": "1234567"}, "ward": "4B"} (more',
    '{"name":"Jane Citizen","mrn": {"value": "1234567", "prior": [7654321',
    "{'mrn': ['1234567', '7654321']",
    'log: {\\"mrn\\":[\\"1234567\\"]}',
    'mrn:\n  - 1234567\n  - 7654321',
  ]) {
    const out = maskCaptureText(text);
    assertNoKeyedIds(out);
    assert.ok(out.includes('[patient details removed]'), out);
  }
});

test('an identifier label with any separator before its number is masked', () => {
  for (const text of [
    'MRN is 1234567',
    'the patient MRN for this one was 1234567 per the ward list',
    '| Name | MRN |\n|---|---|\n| Jane Citizen | 1234567 |',
    '| MRN | 1234567 |',
    '<mrn>1234567</mrn>',
    '<Patient><MRN>1234567</MRN><DOB>1980-01-02</DOB></Patient>',
    '\u201Cmrn\u201D: \u201C1234567\u201D',
    '\u2018mrn\u2019: \u20181234567\u2019',
    'mrn\uFF1A1234567',
    'mrn => 1234567',
    'mrn -> "1234567"',
    '{"mrn#": "1234567"}',
    '"mrn"\n: "1234567"',
    'mrn\n:\n1234567',
    'Medical record number (hospital) 1234567',
    'UR number. 1234567',
    'date of birth was 1/2/80',
    'dob ~ 1980-01-02',
    'Medicare card -- 2123 45670 1',
    'IHI \u2192 8003 6012 3456 7890',
    'mrn_value=1234567',
  ]) {
    const out = maskCaptureText(text);
    assertNoIds(out);
    assertNoKeyedIds(out);
    assert.ok(out.includes('[patient details removed]'), `${text} -> ${out}`);
  }
});

test('table columns, FHIR-style pairs and encoded JSON are masked', () => {
  for (const text of [
    'name,mrn,ward\nJane Citizen,1234567,4B\nJohn Citizen,"7654321",5C',
    'Name\tDate of birth\tBed\nJane Citizen\t1980-01-02\t12',
    'name;UMRN;ward\nJane;1234567;4B',
    '{"type":"MRN","value":"1234567"}',
    '{"identifier":[{"type":{"coding":[{"code":"MR"}],"text":"Hospital record"},"value":"1234567"}]}',
    '{"system":"http://ns.example.invalid/id/hi/ihi/1.0","value":"1234567"}',
    '[{"label":"Date of birth","value":"1980-01-02"}]',
    'q=%7B%22mrn%22%3A%221234567%22%7D',
    '&quot;mrn&quot;:&quot;1234567&quot;',
  ]) {
    const out = maskCaptureText(text);
    assertNoKeyedIds(out);
    assert.ok(out.includes('[patient details removed]'), `${text} -> ${out}`);
  }
  // FHIR-style pairs in a parsed record (each string is seen on its own, so the sibling must carry the context).
  assert.deepEqual(JSON.parse(maskSessionRaw('{"t":{"type":"MRN","value":"12345"}}\n')), { t: { type: 'MRN', value: '[patient details removed]' } });
  // Keys that only contain an identifier word, in a parsed record: a short value is masked too.
  assert.deepEqual(JSON.parse(maskCaptureText('{"mrn_value":"12345","patientMrn":"54321","UR Number":"9876"}')),
    { mrn_value: '[patient details removed]', patientMrn: '[patient details removed]', 'UR Number': '[patient details removed]' });
});

// Query-tool output (review of PR 326, third round). Every value is made up: 30 fake MRNs from 3000000 up, fake dates
// of birth in the 1950s-80s, names "Test Person NN", and a port column that must survive.
const ROWS = 30;
const FAKE_MRNS = Array.from({ length: ROWS }, (_, i) => String(3000000 + i * 1111));
const FAKE_DOBS = Array.from({ length: ROWS }, (_, i) => `19${50 + i}-0${1 + (i % 9)}-1${i % 10}`);
const fakeName = (i) => `Test Person ${String(i).padStart(2, '0')}`;
const assertTableMasked = (label, out) => {
  for (const id of [...FAKE_MRNS, ...FAKE_DOBS]) assert.ok(!out.includes(id), `${label}: ${id} leaked:\n${out}`);
  assert.ok(out.includes('Test Person 29'), `${label}: names column kept`);
  assert.ok(out.includes('[patient details removed]'), label);
};

test('query-tool tables with an identifier column are masked on every row: psql, MySQL, pandas, column -t', () => {
  const rows = (f) => FAKE_MRNS.map((id, i) => f(fakeName(i), id, FAKE_DOBS[i], 8000 + i));
  const tables = {
    psql: ['      name      |   mrn   |    dob     | port', '----------------+---------+------------+------',
      ...rows((n, id, d, p) => ` ${n} | ${id} | ${d} | ${p}`), `(${ROWS} rows)`].join('\n'),
    mysql: ['+----------------+---------+------------+------+', '| name           | mrn     | dob        | port |',
      '+----------------+---------+------------+------+', ...rows((n, id, d, p) => `| ${n} | ${id} | ${d} | ${p} |`),
      '+----------------+---------+------------+------+', `${ROWS} rows in set (0.00 sec)`].join('\n'),
    pandas: ['              name      mrn         dob  port',
      ...rows((n, id, d, p) => `${String(FAKE_MRNS.indexOf(id)).padEnd(2)}  ${n}  ${id}  ${d}  ${p}`)].join('\n'),
    'column -t': ['name            mrn      date_of_birth  port',
      ...rows((n, id, d, p) => `${n.padEnd(14)}  ${id}  ${d.padEnd(13)}  ${p}`)].join('\n'),
    'sqlite column mode': ['name            UR number  dob         port', '--------------  ---------  ----------  ----',
      ...rows((n, id, d, p) => `${n}  ${id.padEnd(9)}  ${d}  ${p}`)].join('\n'),
  };
  for (const [label, table] of Object.entries(tables)) {
    const out = maskCaptureText(table);
    assertTableMasked(label, out);
    assert.ok(out.includes('8029'), `${label}: port column kept:\n${out}`);
  }
  // One-column psql output has no `|` at all: the rule line's width gives the column.
  const single = ['   mrn', '---------', ...FAKE_MRNS.map((id) => ` ${id}`), `(${ROWS} rows)`].join('\n');
  for (const id of FAKE_MRNS) assert.ok(!maskCaptureText(single).includes(id), `${id} leaked`);
  const dobOnly = ['    dob', '------------', ...FAKE_DOBS.map((d) => ` ${d}`), `(${ROWS} rows)`].join('\n');
  for (const d of FAKE_DOBS) assert.ok(!maskCaptureText(dobOnly).includes(d), `${d} leaked`);
  // psql with the identifier column in the middle keeps the other columns as they were.
  assert.equal(maskCaptureText('  name  |   mrn   | port\n--------+---------+------\n Jane   | 1234567 | 8742\n(1 row)'),
    '  name  |   mrn   | port\n--------+---------+------\n Jane   | [patient details removed] | 8742\n(1 row)');
});

// Fourth round: pandas puts the identifier in the index or a Series name, and polars draws its tables with box
// characters. Same fake values as above (30 rows, so no row sits near the label line).
const PANDAS_BLOCKS = {
  "df.groupby('mrn').agg(...)": ['         visits  last_port', 'mrn                       ',
    ...FAKE_MRNS.map((id, i) => `${id}       ${1 + (i % 3)}       ${8000 + i}`)],
  "df.set_index('mrn')": ['                  name         dob  port', 'mrn                                     ',
    ...FAKE_MRNS.map((id, i) => `${id}  ${fakeName(i)}  ${FAKE_DOBS[i]}  ${8000 + i}`)],
  "df.set_index('UMRN')": ['                  name         dob', 'UMRN                              ',
    ...FAKE_MRNS.map((id, i) => `${id}  ${fakeName(i)}  ${FAKE_DOBS[i]}`)],
  "df.set_index('ur_no')": ['                  name', 'ur_no                 ', ...FAKE_MRNS.map((id, i) => `${id}  ${fakeName(i)}`)],
  "df['mrn'].head(30)": [...FAKE_MRNS.map((id, i) => `${String(i).padEnd(2)}    ${id}`), 'Name: mrn, dtype: int64'],
  "df['dob'] (long Series)": [...FAKE_DOBS.map((d, i) => `${String(i).padEnd(2)}    ${d}`), 'Name: dob, Length: 30, dtype: object'],
  "df.set_index('name')['mrn']": ['name', ...FAKE_MRNS.map((id, i) => `${fakeName(i)}    ${id}`), 'Name: mrn, dtype: int64'],
  'polars': ['shape: (30, 3)', '┌────────────────┬─────────┬────────────┐', '│ name           ┆ mrn     ┆ dob        │',
    '│ ---            ┆ ---     ┆ ---        │', '│ str            ┆ i64     ┆ str        │', '╞════════════════╪═════════╪════════════╡',
    ...FAKE_MRNS.map((id, i) => `│ ${fakeName(i)} ┆ ${id} ┆ ${FAKE_DOBS[i]} │`), '└────────────────┴─────────┴────────────┘'],
};
const assertBlockMasked = (label, out) => {
  for (const id of [...FAKE_MRNS, ...FAKE_DOBS]) assert.ok(!out.includes(id), `${label}: ${id} leaked:\n${out}`);
  assert.ok(out.includes('[patient details removed]'), label);
};

test('pandas index and Series output and polars tables are masked through the whole block', () => {
  for (const [label, lines] of Object.entries(PANDAS_BLOCKS)) {
    const out = maskCaptureText(lines.join('\n'));
    assertBlockMasked(label, out);
    if (lines.some((l) => l.includes('Test Person'))) assert.ok(out.includes('Test Person 29'), `${label}: names kept`);
  }
  // The other columns of a groupby survive (four-digit ports and counts are not identifiers).
  assert.ok(maskCaptureText(PANDAS_BLOCKS["df.groupby('mrn').agg(...)"].join('\n')).includes('8029'));
  // The same output inside JSON text that does not parse (escaped newlines), in a notebook's list of output lines, and
  // read from a file with line numbers.
  const groupby = PANDAS_BLOCKS["df.groupby('mrn').agg(...)"];
  assertBlockMasked('escaped', maskCaptureText(`{"stdout":"${groupby.join('\\n')}`));
  const notebook = JSON.stringify({ outputs: [{ output_type: 'execute_result', data: { 'text/plain': groupby.map((l) => `${l}\n`) } }] });
  const nbOut = maskCaptureText(notebook);
  assertBlockMasked('notebook', nbOut);
  assert.ok(Array.isArray(JSON.parse(nbOut).outputs[0].data['text/plain']), 'notebook output stays a list of lines');
  assertBlockMasked('session notebook', maskSessionRaw(JSON.stringify({ type: 'user', toolUseResult: JSON.parse(notebook) })));
  assertBlockMasked('file read', maskCaptureText(PANDAS_BLOCKS["df['mrn'].head(30)"].map((l, i) => `${String(i + 1).padStart(6)}→${l}`).join('\n')));
});

test('a block without an identifier label keeps its numbers, and masking stops at the blank line', () => {
  for (const text of [
    '         builds\nservice        \napi      12345678\nworker   23456789',
    '0    12345678\n1    23456789\nName: build, dtype: int64',
    '┌─────────┬──────────┐\n│ service ┆ build    │\n╞═════════╪══════════╡\n│ api     ┆ 12345678 │\n└─────────┴──────────┘',
    'Released 2026-01-02 as build 12345678\nport 8742',
  ]) assert.equal(maskCaptureText(text), text);
  const block = PANDAS_BLOCKS["df.set_index('mrn')"].join('\n');
  const after = 'The deploy then finished on port 8742 and later builds 12345678 and 23456789 passed on 2026-01-02';
  const out = maskCaptureText(`${block}\n\n${after}`);
  assertBlockMasked('set_index then prose', out);
  assert.ok(out.endsWith(`\n\n${after}`), out.slice(-200));
});

test('a list of numbers after one label is masked as one unit', () => {
  for (const text of [
    `MRNs: ${FAKE_MRNS.join(', ')}`,
    `MRN list; ${FAKE_MRNS.join('; ')}`,
    `mrns ${FAKE_MRNS.join(' ')}`,
    `UMRNs ${FAKE_MRNS.join(' and ')}`,
    `MRNs:\n${FAKE_MRNS.map((id) => `- ${id}`).join('\n')}`,
    `dob: ${FAKE_DOBS.join(', ')}`,
  ]) {
    const out = maskCaptureText(text);
    for (const id of [...FAKE_MRNS, ...FAKE_DOBS]) assert.ok(!out.includes(id), `${id} leaked: ${out}`);
  }
});

test('a label after the number, a bare UR and a month-first date of birth are masked', () => {
  for (const text of [
    'Seen 1234567 (MRN) today',
    'ref 1234567 [UMRN]',
    '1234567 - UR',
    'UR: 1234567',
    'ur# 1234567',
    'DOB: Jan 2, 1980',
    'date of birth: January 2nd, 1980',
    'dob Feb. 3 1981',
  ]) {
    const out = maskCaptureText(text);
    assert.ok(!/\d{4}/.test(out), `${text} -> ${out}`);
    assert.ok(out.includes('[patient details removed]'), `${text} -> ${out}`);
  }
});

test('ordinary query-tool tables and number lists without identifier columns stay intact', () => {
  for (const text of [
    ' id |  service  | port |  build\n----+-----------+------+----------\n  1 | api       | 8742 | 12345678\n(1 row)',
    '+----+---------+------+----------+\n| id | service | port | build    |\n+----+---------+------+----------+\n' +
      '|  1 | api     | 8742 | 12345678 |\n+----+---------+------+----------+\n1 row in set (0.00 sec)',
    '   service  port     build\n0      api  8742  12345678\n1   worker  8080  23456789',
    'CONTAINER ID   IMAGE         PORTS\na1b2c3d4e5f6   nginx:1.25    0.0.0.0:8080->80/tcp',
    'service  port  build\napi      8742  12345678',
    '   count\n---------\n 1234567\n(1 row)',
    'Builds: 12345678, 23456789, 34567890',
    'Released Jan 2, 2026 as build 12345678',
  ]) assert.equal(maskCaptureText(text), text);
  // A masked table ends at its blank line: numbers after it are kept.
  assert.equal(maskCaptureText('   name      mrn  port\n0  Jane  1234567  8742\n\nThe deploy then finished; build 12345678 later'),
    '   name      mrn  port\n0  Jane  [patient details removed]  8742\n\nThe deploy then finished; build 12345678 later');
});

test('ordinary numbers away from identifier labels are kept', () => {
  for (const text of [
    'PR 326, commit 50f8cf4, port 8742',
    'Build 12345678 passed on port 8080 after 1234567 ms',
    'The MRN field docs are long and say nothing useful at all; build 12345678',
    'MRN field has 7 digits; see PR 326',
    'mrn: unknown, dob: not given',
    'name,ward,port\nservice,4B,8742',
    '| Step | Port |\n|---|---|\n| api | 8742 |',
    'return 1234567; urnlike adobe 7654321',
    '{"type":"port","value":"8742"}',
  ]) assert.equal(maskCaptureText(text), text);
  // A table's identifier column is masked; its other columns are kept.
  assert.equal(maskCaptureText('name,mrn,port\nJane,1234567,8742'), 'name,mrn,port\nJane,[patient details removed],8742');
});

// A guard against text whose cost explodes with its length, not a speed target. The slowest GitHub machine takes about a
// second for the largest case here, so the limit leaves room for it; up to three more goes for a busy machine.
const LIMIT_MS = 2500;
function inTime(name, fn) {
  let ms = Infinity;
  let out;
  for (let i = 0; i < 4 && ms >= LIMIT_MS; i += 1) {
    const t = performance.now();
    out = fn();
    ms = Math.min(ms, performance.now() - t);
  }
  assert.ok(ms < LIMIT_MS, `${name} took ${ms} ms`);
  return out;
}

test('a ~1 MB capture is masked within the time limit', () => {
  const line = 'Fixed the deploy script on port 8742 for PR 326 (commit 50f8cf4); MRN 1234567 | mrn: ["7654321"] dob\n';
  const big = line.repeat(Math.ceil(1e6 / line.length));
  const out = inTime('capture', () => maskCaptureText(big));
  assertNoKeyedIds(out);
  const raw = Array.from({ length: 2000 }, (_, i) => JSON.stringify({ n: i, message: { content: [{ type: 'text', text: line.repeat(4) }] } })).join('\n');
  assertNoKeyedIds(inTime('session', () => maskSessionRaw(raw)));
  // A ~1 MB psql table with an identifier column.
  const psql = ['   name    |   mrn   | port', '-----------+---------+------',
    ...Array.from({ length: 30000 }, (_, i) => ` Person ${String(i % 100).padStart(2, '0')} | ${3000000 + i} | ${8000 + (i % 100)}`)].join('\n');
  const psqlOut = inTime('psql', () => maskCaptureText(psql));
  assert.ok(!/\d{7}/.test(psqlOut), 'psql rows masked');
  // A ~1 MB groupby output: the identifier is only the index-name line, so the whole block is masked.
  const groupby = ['         visits  last_port', 'mrn                       ',
    ...Array.from({ length: 40000 }, (_, i) => `${3000000 + i}       ${1 + (i % 3)}       ${8000 + (i % 100)}`)].join('\n');
  const groupbyOut = inTime('groupby', () => maskCaptureText(groupby));
  assert.ok(!/\d{7}/.test(groupbyOut), 'groupby rows masked');
  // Many labels and open brackets with nothing to mask stay linear.
  const noisy = 'mrn mrn: [ { mrn => '.repeat(50000);
  inTime('noisy', () => maskCaptureText(noisy));
});

// This file runs in strict mode, the only mode that looks doses up in the original text.
test('a long note full of doses is masked within the time limit', () => {
  for (const row of [
    () => 'Jane Citizen MRN 1234567 5-10 mg nocte then lorazepam 1-2 mg',
    (i) => `Jane Citizen MRN 1234567 5-${10 + i} mg nocte`,
    (i) => `Jane Citizen MRN 1234567, ${10 + i} mg nocte`,
  ]) {
    const note = Array.from({ length: 8000 }, (_, i) => row(i)).join('\n');
    assert.doesNotMatch(inTime('doses', () => maskCaptureText(note)), /1234567|-\d+ mg nocte/);
  }
});

test('--check reports an api.js that no longer exports the known writes', (t) => {
  const { redact, api } = fakePlugin(t);
  writeFileSync(api, API.replace('module.exports = { addMemory, addSession,', 'module.exports = { addSession,'));
  apply(redact, FILTER);
  assert.equal(checkTarget(redact, FILTER), LOADS ? 'API WRITES NOT FOUND' : 'FILTER FAILS');
});

test('remove takes out only the blocks', (t) => {
  const { redact, api } = fakePlugin(t);
  apply(redact, FILTER);
  assert.equal(remove(redact), 'removed');
  assert.equal(readFileSync(redact, 'utf8'), ORIGINAL);
  assert.equal(readFileSync(api, 'utf8'), API);
  assert.equal(isPatched(redact), false);
});

test('--check exits 1 when unpatched and 0 once applied', (t) => {
  const { root } = fakePlugin(t);
  const check = () => spawnSync(process.execPath, [SCRIPT, '--root', root], { encoding: 'utf8' }).status;
  assert.equal(check(), 1);
  assert.equal(spawnSync(process.execPath, [SCRIPT, '--apply', '--root', root], { encoding: 'utf8' }).status, 0);
  assert.equal(check(), LOADS ? 0 : 1);
});

test('no installed plugin is not an error', (t) => {
  const root = mkdtempSync(path.join(tmpdir(), 'sm-empty-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  assert.equal(spawnSync(process.execPath, [SCRIPT, '--root', root], { encoding: 'utf8' }).status, 0);
  assert.equal(spawnSync(process.execPath, [SCRIPT, '--ensure', '--root', root, '--log', path.join(root, 'x.log')], { encoding: 'utf8' }).status, 0);
});

test('a plugin update keeps its new code through apply and remove', (t) => {
  const { redact } = fakePlugin(t);
  apply(redact, FILTER);
  const UPDATED = ORIGINAL.replace('[REDACTED:key]', '[REDACTED:secret]');
  writeFileSync(redact, UPDATED);
  assert.equal(apply(redact, FILTER), 'patched');
  assert.equal(readFileSync(redact + '.orig-ai-rules', 'utf8'), UPDATED);
  remove(redact);
  assert.equal(readFileSync(redact, 'utf8'), UPDATED);
});

test('--check names each way the patch can be lost: overwritten file, one file only, old version, stale path', (t) => {
  const { root, redact, api } = fakePlugin(t);
  const check = () => spawnSync(process.execPath, [SCRIPT, '--root', root], { encoding: 'utf8' });
  apply(redact, FILTER);
  writeFileSync(redact, ORIGINAL); // a plugin update rewrites redact.js
  assert.equal(checkTarget(redact, FILTER), 'REDACT NOT PATCHED');
  assert.match(check().stdout, /REDACT NOT PATCHED/);
  apply(redact, FILTER);
  writeFileSync(api, API); // ... or api.js
  assert.equal(checkTarget(redact, FILTER), 'API NOT PATCHED');
  apply(redact, FILTER);
  writeFileSync(redact, readFileSync(redact, 'utf8').replace('ai-rules patient filter v3', 'ai-rules patient filter v1'));
  assert.equal(checkTarget(redact, FILTER), 'OUTDATED PATCH');
  assert.equal(apply(redact, FILTER), 'repatched');
  apply(redact, path.join(tmpdir(), 'moved-away', 'supermemory-capture-filter.mjs'));
  const r = check();
  assert.equal(r.status, 1);
  assert.match(r.stdout, /STALE FILTER PATH/);
  assert.equal(apply(redact, FILTER), 'repatched');
  assert.equal(patchedFilterPath(redact), FILTER);
  assert.equal(patchedFilterPath(api), FILTER);
  assert.equal(readFileSync(redact, 'utf8').split('ai-rules patient filter v').length, 2);
  assert.equal(check().status, LOADS ? 0 : 1);
});

test('--ensure restores a patch a plugin update removed, and logs it', needsEsm, (t) => {
  const { root, redact, api } = fakePlugin(t);
  const log = path.join(root, 'ensure.log');
  const ensureRun = () => spawnSync(process.execPath, [SCRIPT, '--ensure', '--root', root, '--log', log], { encoding: 'utf8' });
  let r = ensureRun();
  assert.equal(r.status, 0, r.stdout);
  assert.equal(checkTarget(redact, FILTER), 'patched');
  writeFileSync(redact, ORIGINAL);
  writeFileSync(api, API);
  r = ensureRun();
  assert.equal(r.status, 0, r.stdout);
  assert.match(r.stdout, /patched \(was REDACT NOT PATCHED\)/);
  assert.match(readFileSync(log, 'utf8'), /restored .*\(was NOT PATCHED, now patched\)/);
  const before = readFileSync(log, 'utf8');
  assert.equal(ensureRun().status, 0);
  assert.equal(readFileSync(log, 'utf8'), before, 'nothing is logged when the patch is intact');
});

test('ensure reports failure when the patch cannot be written', (t) => {
  const { root, api } = fakePlugin(t);
  rmSync(api);
  mkdirSync(api); // api.js is no longer a readable file
  const res = ensure({ root, filterPath: FILTER, log: null });
  assert.equal(res.ok, false);
  assert.match(res.results[0].after, /APPLY FAILED|UNREADABLE/);
});

test('the Claude Code SessionStart hook restores the patch before any capture', needsEsm, (t) => {
  const home = mkdtempSync(path.join(tmpdir(), 'sm-home-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const { redact } = pluginUnder(path.join(home, '.claude', 'plugins'));
  const env = { ...process.env, HOME: home, USERPROFILE: home, AI_RULES_SUPERMEMORY_FILTER_LOG: path.join(home, 'filter.log') };
  const r = spawnSync(process.execPath, [HOOK, 'session', 'claude'], { input: '{}', encoding: 'utf8', env });
  assert.notEqual(r.status, 2, r.stderr);
  assert.equal(checkTarget(redact, FILTER), 'patched');
  assert.doesNotMatch(r.stdout, /may NOT be masked/);
  assert.match(readFileSync(path.join(home, 'filter.log'), 'utf8'), /restored/);
});

test('patchBlock renders both blocks', () => {
  assert.match(patchBlock(FILTER), /redactSecretsAndPatientDetails/);
  assert.match(patchBlock(FILTER, 'api'), /patientFilteredWrite/);
  assert.equal(apiFileFor(path.join('x', 'lib', 'redact.js')), path.join('x', 'lib', 'api.js'));
  assert.ok(existsSync(FILTER));
});

test('identifier keys protect the containing entry across the three capture paths', () => {
  const id = 'Q' + '0'.repeat(7);
  const left = { note: 'Supplier induction' };
  const right = { note: 'Annual equipment check' };
  const frame = (x) => [left, x, right].map(row => JSON.stringify(row)).join('\n');
  for (const key of [id, '_' + id + '_', id.slice(0, 3) + '\u200b' + id.slice(3)]) {
    for (const x of [{ name: 'Xxxxxx Zzzzzz', [key]: 0 }, { [key]: 0, name: 'Xxxxxx Zzzzzz' }]) {
      assert.equal(maskCaptureValue(x), null);
      assert.equal(maskCaptureText(JSON.stringify(x)), WITHHELD);
      assert.deepEqual(maskCaptureValue([left, x, right]), [left, WITHHELD, right]);
      assert.equal(maskSessionRaw(frame(x)), frame(WITHHELD));
    }
  }
});

test('an exact key in a pretty notebook stays protected after a preamble', () => {
  const pretty = JSON.stringify({ ['Q' + '0'.repeat(7)]: 0 }, null, 2);
  for (const newline of ['\n', '\r\n']) {
    const body = ('Heading\n' + pretty).split('\n').join(newline).split(/(?<=\n)/);
    const x = { name: 'Xxxxxx Zzzzzz', body };
    assert.equal(maskCaptureValue(x), null);
    assert.equal(maskCaptureText(JSON.stringify(x)), WITHHELD);
    assert.equal(maskSessionRaw(JSON.stringify(x)), JSON.stringify(WITHHELD));
    const rows = [...body.slice(0, -1), '}' + newline, 'After'];
    assert.deepEqual(maskCaptureValue(rows), [rows[0], WITHHELD, WITHHELD, WITHHELD, 'After']);
  }
});

test('ordinary workflow and longer business fields stay eligible beside a keyed entry', () => {
  const safe = { title: 'WA Health operational workflow', release_Q0000000_done: true, stock: 'ORD-42' };
  const x = { ['Q' + '0'.repeat(7)]: { name: 'Xxxxxx Zzzzzz' } };
  assert.deepEqual(maskCaptureValue(safe), safe);
  assert.deepEqual(maskCaptureValue([x, safe]), [WITHHELD, safe]);
  // Legacy plain-text screening of long code patterns is separate from structured field handling.
  const workflow = { title: safe.title, mrn: '', dob: '[blank]' };
  assert.equal(maskCaptureText(JSON.stringify(workflow)), JSON.stringify(workflow));
});

test('default (core filter): a labelled UMRN and a secret are masked; a date of birth, a name and unlabelled numbers are kept', () => {
  delete process.env.HARDSTOPS_STRICT;
  try {
    // Josh, 1 Jan 2027: hide, don't block.
    assert.equal(maskCaptureText('Refactor the UMRN 1234567 import; DOB 01/02/1980 column'), 'Refactor the UMRN [patient number hidden] import; DOB 01/02/1980 column');
    assert.equal(maskCaptureText('Refactor the 1234567 import; DOB 01/02/1980 column'), 'Refactor the 1234567 import; DOB 01/02/1980 column');
    assert.equal(maskCaptureText('Clozapine titration: start 12.5 mg, check FBC weekly'), 'Clozapine titration: start 12.5 mg, check FBC weekly');
    const named = maskCaptureText(CLINICAL);
    assert.ok(!named.includes('1234567') && named.includes('Jane Citizen UMRN [patient number hidden] on the ward today'), named);
    const secret = maskCaptureText('pass' + 'word: Hunter2-Example!');
    assert.ok(!secret.includes('Hunter2-Example!'), secret);
    const v = maskCaptureValue({ title: 'Jane Citizen', body: 'UMRN 1234567' });
    assert.ok(v === null || !JSON.stringify(v).includes('1234567'), JSON.stringify(v));
    assert.deepEqual(maskCaptureValue({ mrn: '1234567', note: 'import job' }), { mrn: '1234567', note: 'import job' });
    assert.equal(maskSessionRaw('{"text":"UMRN 1234567 import"}'), '{"text":"UMRN [patient number hidden] import"}');
  } finally {
    process.env.HARDSTOPS_STRICT = '1';
  }
});

// --- Work-mail and patient-lookup hold. Everything here is invented. ---
const STORY = 'Marlena Quibbleton was admitted with psychosis and is on lithium';
const use = (name, input = {}, id = 't1') => ({ type: 'assistant', message: { content: [{ type: 'tool_use', id, name, input }] } });
const result = (content, id = 't1') => ({ type: 'user', message: { content: [{ type: 'tool_result', tool_use_id: id, content }] }, toolUseResult: content });
const says = (text) => ({ type: 'assistant', message: { content: [{ type: 'text', text }] } });
const asks = (text) => ({ type: 'user', message: { content: text } });
// What the patched plugin answers for a chat, in a fresh Node. `subagents` maps a path under the session folder to records.
function hold(plugin, rows, { event = 'Stop', subagents = {}, eol = '\n', settings = {} } = {}) {
  const dir = mkdtempSync(path.join(plugin.root, 'chat-'));
  const file = path.join(dir, 'sess-1.jsonl');
  const lines = (list) => list.map((e) => (typeof e === 'string' ? e : JSON.stringify(e))).join(eol) + eol;
  if (rows) writeFileSync(file, lines(rows));
  for (const [rel, list] of Object.entries(subagents)) {
    mkdirSync(path.dirname(path.join(dir, 'sess-1', rel)), { recursive: true });
    writeFileSync(path.join(dir, 'sess-1', rel), lines(list));
  }
  const input = { hook_event_name: event, transcript_path: file, session_id: 'sess-1' };
  const r = spawnSync(process.execPath, ['-e', `process.stdout.write(String(require(${JSON.stringify(scopeFileFor(plugin.redact))}).getSkipReason(${JSON.stringify(input)}, ${JSON.stringify(settings)})))`], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout;
}
const patched = (t) => { const plugin = fakePlugin(t); apply(plugin.redact, FILTER); return plugin; };

test('a chat that used work mail or a patient lookup is skipped for saving and for searching', needsEsm, (t) => {
  const plugin = patched(t);
  for (const name of ['mcp__claude_ai_Josh_Mail_MCP__mail_read', 'mcp__Josh_Mail_MCP__mail_search', 'mcp__7fa9__mail_outlook_list', 'mail_read',
    'mcp__outlook-local__outlook_search', 'mcp__outlook-local__documents_search', 'mcp__outlook-local__patient_lookup',
    'mcp__claude_ai_Josh_Personal_MCP__mail_triage_summary', 'mcp__claude_ai_Gmail__search_threads', 'mcp__gmail__get_thread']) {
    const chat = [asks('Check it'), use(name), result(STORY), says('Done'), asks('Thanks'), says(STORY)];
    assert.equal(hold(plugin, chat), 'work-mail', name);
    assert.equal(hold(plugin, chat, { event: 'UserPromptSubmit', eol: '\r\n' }), 'work-mail', name);
  }
  assert.equal(hold(plugin, [use('ReadMcpResourceTool', { server: 'outlook-local', uri: 'x' })]), 'work-mail');
  assert.equal(hold(plugin, [asks('Hi')], { settings: { stop: true } }), 'orchestrated');
});

test('mail read by a subagent, at any depth, holds the main chat', needsEsm, (t) => {
  const plugin = patched(t);
  const main = [asks('Sum it up'), use('Agent'), result(STORY), says(STORY)];
  for (const rel of ['subagents/agent-a.jsonl', 'subagents/workflows/w1/journal.jsonl']) {
    assert.equal(hold(plugin, main, { subagents: { [rel]: [use('mail_read')] } }), 'work-mail', rel);
    assert.equal(hold(plugin, main, { subagents: { [rel]: [use('Bash')] } }), 'null', rel);
  }
});

test('a chat copied from another is judged on the turns and subagents it left behind', needsEsm, (t) => {
  const plugin = patched(t);
  const launch = { ...result('launched'), toolUseResult: { status: 'async_launched', agentId: 'a1' } };
  const copy = [asks('Sum it up'), use('Agent'), launch, says(STORY)];
  const source = (tool) => ({ '../sess-0/subagents/agent-a1.jsonl': [use('Bash')], '../sess-0/subagents/agent-b2.jsonl': [use(tool)] });
  assert.equal(hold(plugin, copy, { subagents: source('mail_read') }), 'work-mail');
  assert.equal(hold(plugin, copy, { subagents: source('Read') }), 'null');
  assert.equal(hold(plugin, copy, { subagents: { '../agent-a1.jsonl': [use('mail_read')] } }), 'work-mail');
  assert.equal(hold(plugin, copy), 'work-mail-check-failed');
  // Josh, 26 Dec 2026: the summary's wording can't clear the turns that are missing before it.
  const boundary = { type: 'system', subtype: 'compact_boundary', logicalParentUuid: 'gone' };
  assert.equal(hold(plugin, [{ type: 'mode' }, boundary, asks('Summary: fixed the drawer scroll bug'), says(STORY)]), 'work-mail-check-failed');
  assert.equal(hold(plugin, [asks('Hi'), says('Hello'), boundary, asks('Summary'), says('Fixed it')]), 'null');
});

test('the list Claude Code keeps of used tools counts when a copied chat has no record of the call', needsEsm, (t) => {
  const plugin = patched(t);
  const listed = (...tools) => ({ type: 'tools-used', tools, sessionId: 'sess-1' });
  const forkedSkill = [asks('<command-name>/sum-up</command-name>'), asks(`<local-command-stdout>${STORY}</local-command-stdout>`)];
  const workflow = [asks('Sum it up'), use('Workflow'), { ...result('launched'), toolUseResult: { runId: 'w1', transcriptDir: '/gone' } }, says(STORY)];
  for (const copy of [forkedSkill, workflow]) {
    assert.equal(hold(plugin, [listed('Workflow', 'mcp__Josh_Mail_MCP__mail_read'), ...copy]), 'work-mail');
    assert.equal(hold(plugin, [listed('Workflow', 'Bash', 'mcp__Josh_Mail_MCP__mail_status'), ...copy]), 'null');
    for (const name of ['mcp__search-everywhere__search_everywhere', 'mcp__hermes__ask', 'ReadMcpResourceTool']) {
      assert.equal(hold(plugin, [...copy, listed(name)]), 'work-mail-check-failed', name);
      assert.equal(hold(plugin, [...copy, listed(name)], { subagents: { 'subagents/agent-a.jsonl': [use(name)] } }), 'null', name);
    }
  }
  assert.equal(hold(plugin, [asks('What is "tools-used"?'), result('{"type":"tools-used","tools":["mail_read"]}'), says('A list')]), 'null');
});

test('tools that reach many places hold a chat only when mail was asked for or came back', needsEsm, (t) => {
  const plugin = patched(t);
  const reply = (source) => [{ type: 'text', text: JSON.stringify({ results: [{ source, title: 'T', snippet: 'S' }],
    sources: { mail_wa_health: { status: 'ok', count: 0 } }, dropped: { patient: 0 } }) }];
  const search = (source) => [use('mcp__search-everywhere__search_everywhere'), result(reply(source))];
  for (const source of ['mail_wa_health', 'mail_archive', 'calendar_wa_health']) assert.equal(hold(plugin, search(source)), 'work-mail', source);
  assert.equal(hold(plugin, search('github')), 'null');
  assert.equal(hold(plugin, [use('mcp__composio__run', { tool: 'OUTLOOK_GET_MESSAGE' }), result(STORY)]), 'work-mail');
  assert.equal(hold(plugin, [use('mcp__hermes__ask', { text: 'Read my WA Health inbox' }), result(STORY)]), 'work-mail');
  assert.equal(hold(plugin, [use('mcp__hermes__ask', { text: 'Anything new?' }), result('One email: ' + STORY)]), 'work-mail');
  assert.equal(hold(plugin, [use('mcp__openclaw-tray__send', { text: 'Any mail from Outlook?' }), result(STORY)]), 'work-mail');
  assert.equal(hold(plugin, [use('mcp__openclaw-tray__send', { text: 'Anything new?' }), result('One email: ' + STORY)]), 'work-mail');
  assert.equal(hold(plugin, [use('mcp__openclaw-tray__status'), result('running')]), 'null');
  assert.equal(hold(plugin, [use('mcp__composio__run', { tool: 'GITHUB_LIST' }), result('two repositories')]), 'null');
  // Josh, 24 Dec 2026: Ward Flow work through Composio that only mentions patients or email is not held.
  assert.equal(hold(plugin, [use('mcp__composio__COMPOSIO_SEARCH_TOOLS', { queries: [{ use_case: 'Notion page on patient flow, UMRN rules' }] }), result('Contact email: help desk')]), 'null');
  assert.equal(hold(plugin, [use('mcp__composio__run', { tool: 'GMAIL_FETCH_EMAILS' }), result(STORY)]), 'work-mail');
  assert.equal(hold(plugin, [use('mcp__composio__COMPOSIO_PROXY_EXECUTE', { endpoint: '/v1.0/users/x/mailFolders' }), result('{"value":[{"from":{"emailAddress":{"address":"a@b"}}}]}')]), 'work-mail');
});

test('coding chats, status checks and talk about mail tools are not held', needsEsm, (t) => {
  const plugin = patched(t);
  const chat = [asks('why is "name":"mail_search" slow, tool_use?'), use('Bash', { command: 'grep -rn patient_lookup outlook-local' }),
    result('src/a.js: {"type":"tool_use","name":"mail_read"}'), use('Edit', { file_path: 'mail_read.js' }), says('Fixed the sort function')];
  assert.equal(hold(plugin, chat), 'null');
  for (const name of ['mcp__Josh_Mail_MCP__mail_status', 'mcp__pc-monitor__pc_outlook_status', 'mcp__outlook-local__mail_notifications',
    'mcp__crosswalk__mail_send_and_manage_subscriptions']) assert.equal(hold(plugin, [use(name)]), 'null', name);
});

test('a chat that cannot be checked is skipped, but the first prompt of a new one is not', needsEsm, (t) => {
  const plugin = patched(t);
  assert.equal(hold(plugin, null), 'work-mail-check-failed');
  assert.equal(hold(plugin, null, { event: 'UserPromptSubmit' }), 'null');
  assert.equal(hold(plugin, ['{"type":"tool_use" "tool_use" "name":"mcp__outlook-local__outlook_read"']), 'work-mail');
  // Josh, 26 Dec 2026: a damaged line that could hide a tool can't be judged, so nothing is saved.
  for (const damaged of ['{"type":"tools-used","tools":["mcp__Josh_Mail_MCP__mail_read"', '{"type":"tools-used","tools":["Bash"',
    '{"type":"assistant","message":{"content":[{"type":"tool_use","na', '{"type":"assistant","message":{"content":[{"ty', '{"type":"user","toolUseResult":{"agentId":"a1"']) {
    assert.equal(hold(plugin, [asks('Hi'), says('Hello'), damaged]), 'work-mail-check-failed', damaged);
  }
  const cutAnswer = '{"type":"user","message":{"content":[{"type":"tool_result","tool_use_id":"t1","content":"One em';
  assert.equal(hold(plugin, [asks('Hi'), use('mcp__hermes__ask', { text: 'Anything new?' }), cutAnswer]), 'work-mail-check-failed');
  assert.equal(hold(plugin, [asks('Hi'), '', says('Hello'), '']), 'null');
  assert.equal(mailHoldReason({ hook_event_name: 'Stop' }), 'no-transcript');
  assert.equal(mailHoldReason({ hook_event_name: 'SessionStart' }), null);
  apply(plugin.redact, path.join(tmpdir(), 'moved-away', 'supermemory-capture-filter.mjs'));
  assert.equal(hold(plugin, [asks('Hi')]), 'patient-filter-unavailable');
});

test('undo: with the earlier filter back in place, the session check does nothing', needsEsm, (t) => {
  const plugin = fakePlugin(t);
  const earlier = path.join(plugin.root, 'earlier-filter.cjs');
  writeFileSync(earlier, 'module.exports = { maskCaptureText: (x) => x, maskSessionRaw: (x) => x };\n');
  apply(plugin.redact, earlier);
  assert.equal(hold(plugin, [asks('Hi')]), 'null');
  writeFileSync(earlier, 'module.exports = {};\n');
  assert.equal(hold(plugin, [asks('Hi')]), 'patient-filter-unavailable');
});

test('the text of a recall search is masked like a save', needsEsm, (t) => {
  const plugin = patched(t);
  const code = `const fs = require('node:fs'); const file = ${JSON.stringify(plugin.api)};
    const real = fs.readFileSync(file, 'utf8');
    fs.writeFileSync(file, real.replace('module.exports = {', "async function searchMemories(b, k, n, q) { sent.push(q); }\\nmodule.exports = { searchMemories,"));
    const api = require(file);
    api.searchMemories('u', 'k', 'ns', 'Patient: Jane Citizen UMRN A1234567').then(() => process.stdout.write(api.sent.join('')));`;
  const r = spawnSync(process.execPath, ['-e', code], { encoding: 'utf8' });
  assert.equal(r.status, 0, r.stderr);
  assert.ok(r.stdout && !r.stdout.includes('1234567'), r.stdout);
});

test('--check names a missing, overwritten or unused session check, and --ensure restores it', needsEsm, (t) => {
  const plugin = patched(t);
  const scope = scopeFileFor(plugin.redact);
  assert.equal(checkTarget(plugin.redact, FILTER), 'patched');
  writeFileSync(scope, SCOPE);
  assert.equal(checkTarget(plugin.redact, FILTER), 'SESSION CHECK NOT PATCHED');
  assert.equal(ensure({ root: plugin.root, filterPath: FILTER, log: path.join(plugin.root, 'log') }).ok, true);
  writeFileSync(path.join(path.dirname(scope), '..', 'capture.js'), '// no longer asks\n');
  assert.equal(checkTarget(plugin.redact, FILTER), 'SESSION CHECK NOT ASKED');
  rmSync(scope);
  assert.equal(checkTarget(plugin.redact, FILTER), 'NO SESSION CHECK FILE');
  assert.equal(remove(plugin.redact), 'removed');
});

test('a number typed a new way beside the name does not let the number in the next field through', () => {
  const strict = process.env.HARDSTOPS_STRICT;
  try {
    for (const mode of [undefined, '1']) {
      if (mode) process.env.HARDSTOPS_STRICT = mode;
      else delete process.env.HARDSTOPS_STRICT;
      for (const title of ['Jane Citizen, UMRN=1234567', 'Jane Citizen UMRN (1234567)']) {
        const value = { title, umrn: 'G7654321' };
        for (const saved of [JSON.stringify(maskCaptureValue(value)), maskSessionRaw(JSON.stringify(value))]) {
          assert.doesNotMatch(saved, /7654321|1234567/, `${mode}: ${title}`);
        }
      }
    }
  } finally {
    if (strict === undefined) delete process.env.HARDSTOPS_STRICT;
    else process.env.HARDSTOPS_STRICT = strict;
  }
});

test('strict: a number typed a new way does not take its label from the next field, or save a record that was withheld', () => {
  const strict = process.env.HARDSTOPS_STRICT;
  process.env.HARDSTOPS_STRICT = '1';
  try {
    for (const old of ['MRN 12&nbsp;34567', 'MRN 123 \u2014 4567']) {
      assert.doesNotMatch(maskCaptureText(JSON.stringify({ old, new: '7654321' })), /7654321/, old);
    }
    assert.equal(maskCaptureValue({ password: 'G12 34567', note: 'Seen today' }), null);
  } finally {
    if (strict === undefined) delete process.env.HARDSTOPS_STRICT;
    else process.env.HARDSTOPS_STRICT = strict;
  }
});

test('a dose cut by the number is masked whole, and a record that was withheld still is', () => {
  const strict = process.env.HARDSTOPS_STRICT;
  try {
    for (const mode of [undefined, '1']) {
      if (mode) process.env.HARDSTOPS_STRICT = mode;
      else delete process.env.HARDSTOPS_STRICT;
      // Josh, 1 Jan 2027: hide, don't block. The record is kept with the labelled numbers hidden and the dose intact.
      const kept = maskCaptureValue({ password: 'URN1234567 5-10 mg', note: 'Jane Citizen ID 7654321' });
      assert.deepEqual(kept, { password: 'URN[patient number hidden] 5-10 mg', note: 'Jane Citizen ID 7654321' }, mode);
      const labelled = maskCaptureValue({ password: 'URN1234567 5-10 mg', note: 'Jane Citizen MRN 7654321' });
      assert.doesNotMatch(JSON.stringify(labelled), /1234567|7654321/, mode);
      for (const value of [{ title: 'Jane Citizen', note: 'MRN 1234567 2.5-5 mg nocte' }, { note: 'Jane Citizen MRN 1234567 2.5-5 mg nocte' }]) {
        // Josh, 1 Jan 2027: the number is hidden and the dose stays. Strict mode still masks a cut dose whole.
        const out = maskSessionRaw(JSON.stringify(value));
        assert.doesNotMatch(out, /1234567/, mode);
        if (mode) assert.doesNotMatch(out, /5/, mode);
        else assert.match(out, / 2\.5-5 mg nocte/);
      }
    }
  } finally {
    if (strict === undefined) delete process.env.HARDSTOPS_STRICT;
    else process.env.HARDSTOPS_STRICT = strict;
  }
});

test('strict mode hides the rest of a dose whose first figure went with the number', () => {
  const MASK = '[patient details removed]';
  const strict = process.env.HARDSTOPS_STRICT;
  process.env.HARDSTOPS_STRICT = '1';
  try {
    for (const dose of ['2.5 mg', '5-10 mg', '5 to 10 mg', '5, 10 mg', '2 point 5 mg', '1,000 mg', '5 (10) mg', '500 mg', '1\u00bd tabs', '5mg-10mg', '25000 units then 5000 units', '5000-10000 units then 1000 units', '4 g/24h', '5e3 units', '5 -&gt; 10 mg']) {
      for (const id of ['MRN 1234567', 'UMRN A1234567', 'MRN 123 4567']) {
        const text = `Jane Citizen ${id} ${dose} nocte`;
        const clean = (out) => out.replaceAll(MASK, '').replace(/^Jane Citizen U?MRN A?/, '');
        assert.equal(clean(maskCaptureText(text)), ' nocte', text);
        assert.equal(clean(maskCaptureValue({ list: [{ note: text }] }).list[0].note), ' nocte', text);
        assert.equal(clean(JSON.parse(maskSessionRaw(JSON.stringify({ note: text }))).note), ' nocte', text);
      }
    }
    assert.doesNotMatch(maskCaptureText('MRN 1234567 1:1000 0.5 mL nocte'), /\d|mL/);
    assert.equal(maskCaptureText('URN: 12345678 5 mg, 30 mg nocte'), `URN: ${MASK} nocte`);
    assert.equal(maskCaptureText('MRN 1234567 heparin 5000-10000 units then 1000 units'), `MRN ${MASK} heparin ${MASK}`);
    // Long lists of dose changes are hidden to their end, and a whole dose that only follows the number stays.
    const steps = Array.from({ length: 30 }, (_, i) => `to ${135 + 25 * i} mg`).join(' ');
    assert.equal(maskCaptureText(`MRN 1234567 5-10 mg ${steps} nocte`), `MRN ${MASK} nocte`);
    for (const kept of [', 10 mg', ' - 10 mg', '; 5-10 mg', '. 10 mg', ',10 mg', ' and 3 units of blood', ' Dose reduced', '\nolanzapine 5-10 mg']) {
      assert.equal(maskCaptureText(`MRN 1234567${kept}`), `MRN ${MASK}${kept}`);
    }
    for (const kept of [' - 900 mg lithium', ' Dose reduced']) assert.equal(maskCaptureText(`MRN 1234 567${kept}`), `MRN ${MASK}${kept}`);
  } finally {
    if (strict === undefined) delete process.env.HARDSTOPS_STRICT;
    else process.env.HARDSTOPS_STRICT = strict;
  }
});
