// Colab tier (Josh, 23 Dec 2026, "Hold patient-named docs"): a Colab call is held only when it names a patient. The same
// made-up cases run through the JS filter (colabPrivacyDecision), the Claude Code hook, the shared adapter's MCP path and the
// Python hook (_colab_privacy_deny), and must agree. Non-Colab routes keep the core filter (a named UMRN is still masked).
// Every record here is made up. Run: node --test tests/regression/colab-tier.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

delete process.env.HARDSTOPS_STRICT;
process.env.SHARED_GUARD_TEST = '1';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const at = rel => path.join(ROOT, rel);
const mod = async rel => import(new URL(`file://${at(rel).replace(/\\/g, '/')}`).href);
const PY = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');
const COLAB_TOOL = 'mcp__colab-headless__colab_run_script';

const fakeTok = 'sk-' + 'proj-' + '1234567890abcdefghij';
// [id, arguments, expected]: 'held' (names a patient), 'pass', or 'refused' (secret, still refused).
const CASES = [
  ['patient_line_umrn', { script: 'print("Patient: Jane Testcase  UMRN 0000000")' }, 'held'],
  ['name_beside_labelled_umrn', { text: 'Jane Testcase UMRN 4455667' }, 'held'],
  ['labelled_mrn_then_name', { text: 'MRN 4455667 - TESTCASE, Jane' }, 'held'],
  ['name_on_line_above_umrn', { text: 'Jane Testcase\nUMRN: 4455667' }, 'held'],
  ['name_and_umrn_fields', { patient_name: 'Jane Testcase', umrn: '4455667' }, 'held'],
  ['unlabelled_number_on_patient_line', { text: 'Name: TESTCASE, Jane  A4455667' }, 'held'],
  ['lower_case_patient_line', { text: 'patient: jane testcase, umrn 4455667' }, 'held'],
  ['staff_name_alone', { text: 'Author: Dr Alex Testwriter, Consultant Psychiatrist. Reviewed 2026.' }, 'pass'],
  ['staff_name_beside_umrn', { text: 'Reviewed by Dr Alex Testwriter. Audit UMRN 4455667' }, 'pass'],
  ['number_no_name', { text: 'UMRN 4455667 checked against the list' }, 'pass'],
  ['bare_umrn_code', { code: "print('UMRN: A1234567')" }, 'pass'],
  ['unlabelled_number_off_patient_line', { text: 'Jane Testcase A4455667' }, 'pass'],
  ['name_two_lines_from_number', { text: 'Patient: Jane Testcase\n\nclozapine level 350\nUMRN 4455667' }, 'pass'],
  ['template_example', { text: 'Form field, e.g. Patient: Jane Testcase  UMRN 1234567' }, 'pass'],
  ['template_placeholder', { text: 'Patient: [Surname], [Given name]  UMRN 0000000 (example)' }, 'pass'],
  ['unknown_phi_flags', { library_id: 'B3-TEST-0001', phi_flags: null, text: 'Clozapine titration guideline' }, 'pass'],
  ['umrn_column_code', { code: 'import pandas as pd\ndf = pd.read_csv("x.csv")\nprint(df.umrn.nunique())\nSEED = 1234567' }, 'pass'],
  ['hospital_name', { text: 'Testville Hospital: UMRN format is 7 digits, e.g. 1234567' }, 'pass'],
  ['secret', { code: `key = "${fakeTok}"` }, 'refused'],
  ['pem', { code: '-----BEGIN RSA PRIVATE ' + 'KEY-----\nMIIE' }, 'refused'],
  ['card', { code: 'card = "4000 0566 5566 5556"' }, 'refused'],
];

// Josh, 2 Jan 2027, 2:01 am: the hooks are lighter than the filter behind them. What they hide or refuse is a labelled patient
// number, a Medicare number or a password; a number with no label, or a card number, now passes.
const LIGHTER = { unlabelled_number_on_patient_line: 'pass', card: 'pass' };
const light = (id, want) => LIGHTER[id] ?? want;

function hook(host, tool, input, env = {}) {
  const r = spawnSync(process.execPath, [at('run-ward-shell-hook.mjs'), 'guard', host], {
    input: JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input, cwd: ROOT }),
    env: { ...process.env, HARDSTOPS_STRICT: '', ...env }, encoding: 'utf8', timeout: 60_000,
  });
  assert.equal(r.status, 0, r.stderr);
  const m = /"permissionDecision":"(\w+)"/.exec(r.stdout);
  return { decision: m ? m[1] : 'allow', masked: /"updatedInput"/.test(r.stdout), out: r.stdout };
}

const verdictOf = d => (d === null ? 'pass' : d.kind === 'held' ? 'held' : 'refused');

test('JS Colab tier gives each made-up case the expected verdict, and the hold message names no patient', async () => {
  const pf = await mod('patient-filter.mjs');
  for (const [id, args, want] of CASES) {
    const d = pf.colabPrivacyDecision(args, { strict: false });
    assert.equal(verdictOf(d), want, id);
    if (d?.kind === 'held') {
      assert.match(d.message, /names a patient \(.*line \d+\)/, id);
      assert.doesNotMatch(d.message, /Testcase|TESTCASE|jane|4455667|0000000/i, id);
    }
  }
});

test('Python _colab_privacy_deny agrees with the JS Colab tier on every case', async () => {
  const script = String.raw`
import importlib.util, json, os, sys
os.environ.pop('HARDSTOPS_STRICT', None)
root = sys.argv[1]
sys.path.insert(0, root)
spec = importlib.util.spec_from_file_location('smh', os.path.join(root, 'hooks-src', 'supermemory_hook.py'))
smh = importlib.util.module_from_spec(spec); spec.loader.exec_module(smh)
out = {}
for cid, args in json.loads(sys.stdin.read()):
    r = smh._colab_privacy_deny(args)
    out[cid] = 'pass' if r is None else ('held' if 'names a patient' in r else 'refused')
print(json.dumps(out))
`;
  const r = spawnSync(PY, ['-I', '-c', script, ROOT], { input: JSON.stringify(CASES.map(([id, args]) => [id, args])), encoding: 'utf8', timeout: 120_000 });
  assert.equal(r.status, 0, r.stderr);
  const py = JSON.parse(r.stdout.trim().split('\n').at(-1));
  for (const [id, , want] of CASES) assert.equal(py[id], light(id, want), `python ${id}`);
});

test('Codex hook: Colab holds a named labelled number, refuses secrets, passes the rest', () => {
  for (const [id, args, want] of CASES) {
    const h = hook('codex', COLAB_TOOL, args);
    assert.equal(h.decision, light(id, want) === 'pass' ? 'allow' : 'deny', `${id}: ${h.out}`);
    assert.equal(h.masked, false, id);
    if (light(id, want) === 'held') assert.match(h.out, /HELD \(Colab\)/, id);
  }
});

test('Claude Code hook: Colab hides the number or password and sends the rest, and gives no new permission', () => {
  for (const [id, args, want] of CASES) {
    if (light(id, want) === 'refused') continue; // the separate "printing secrets" fence still refuses a real key
    const h = hook('claude', COLAB_TOOL, args);
    assert.doesNotMatch(h.out, /permissionDecision/, `${id}: ${h.out}`);
    if (want === 'held' && light(id, want) === 'held') assert.equal(h.masked, true, id);
  }
  const sent = args => JSON.parse(hook('claude', COLAB_TOOL, args).out).hookSpecificOutput.updatedInput;
  assert.deepEqual(sent({ code: "print('Jane Testcase UMRN: A4455667, clozapine 100 mg')\ntoken = tokens[0]", gpu: 'T4' }),
    { code: "print('Jane Testcase UMRN: [patient number hidden], clozapine 100 mg')\ntoken = tokens[0]", gpu: 'T4' });
  assert.deepEqual(sent({ code: 'n = "Medicare 2123 45670 1"' }), { code: 'n = "Medicare [Medicare number hidden]"' });
  assert.equal(hook('claude', COLAB_TOOL, { code: `key = "${fakeTok}"` }).decision, 'deny');
  for (const code of ['df.umrn.nunique()', 'token = tokens[0]', 'Jane Testcase, DOB 1/2/1980, schizophrenia']) {
    assert.equal(hook('claude', COLAB_TOOL, { code }).out, '', code);
  }
});

test('shared adapter MCP path (Codex, Gemini, Grok, Hermes) uses the same Colab tier', async () => {
  const pf = await mod('patient-filter.mjs');
  const { nonSupermemoryMcpDecision } = await mod('shared-guard-adapter.mjs');
  for (const tool of [COLAB_TOOL, 'mcp__colab-mcp__run_code', 'mcp__remote-devices__colab-headless__colab_session_exec']) {
    for (const [id, args, want] of CASES) {
      const d = nonSupermemoryMcpDecision({ tool_name: tool, tool_input: args }, '', { canAsk: true, checkObjectPatientData: pf.checkObjectPatientData, colabPrivacyDecision: pf.colabPrivacyDecision });
      assert.equal(d?.decision === 'deny' ? (/HELD \(Colab\)/.test(d.reason) ? 'held' : 'refused') : 'pass', want, `${tool} ${id}`);
    }
  }
});

test('non-Colab routes keep the core filter: a UMRN next to a name is still masked or refused there', async () => {
  const text = 'Review note for Jane Testcase UMRN A4455667 (made-up test data)';
  const internal = hook('claude', 'mcp__made_up_server__save_note', { text });
  assert.equal(internal.decision, 'allow');
  assert.equal(internal.masked, true);
  assert.equal(hook('codex', 'mcp__made_up_server__save_note', { text }).decision, 'deny');
  const pf = await mod('patient-filter.mjs');
  const { nonSupermemoryMcpDecision } = await mod('shared-guard-adapter.mjs');
  const d = nonSupermemoryMcpDecision({ tool_name: 'mcp__made_up_server__save_note', tool_input: { text } }, '', { canAsk: true, checkObjectPatientData: pf.checkObjectPatientData, colabPrivacyDecision: pf.colabPrivacyDecision });
  assert.equal(d?.decision, 'deny');
});

test('HARDSTOPS_STRICT=1 keeps the older Colab boundary (a bare UMRN is refused)', () => {
  for (const host of ['claude', 'codex']) {
    assert.equal(hook(host, COLAB_TOOL, { code: "print('UMRN: A1234567')" }, { HARDSTOPS_STRICT: '1' }).decision, 'deny', host);
  }
});

test('colabNames handles padded staff roles, preserves patient-precedes holds, and stays linear on repeated prefixes', async () => {
  const { colabPatientNamed } = await mod('patient-filter.mjs');
  const pad = ' '.repeat(100);
  assert.equal(colabPatientNamed(`Author:${pad}Jane Smith\nUMRN: 1234567`), null);
  assert.ok(colabPatientNamed(`Patient:${pad}Jane Smith\nUMRN: 1234567`));
  assert.ok(colabPatientNamed(`Patient: Author:${pad}Jane Smith\nUMRN: 1234567`));
  const t0 = performance.now();
  assert.equal(colabPatientNamed(`Author: ${'By '.repeat(5000)}Jane Smith\nUMRN: 1234567`), null);
  assert.equal(colabPatientNamed(`${'by '.repeat(5000)}Jane Smith\nUMRN: 1234567`), null);
  assert.ok(colabPatientNamed(`Patient: ${'By '.repeat(5000)}Jane Smith\nUMRN: 1234567`));
  const elapsedMs = performance.now() - t0;
  assert.ok(elapsedMs < 500, `repeated By prefix took ${elapsedMs.toFixed(1)} ms`);
});
