// Cross-route parity for the one shared core content filter (Josh, 19 Dec 2026 13:51 AWST: "Keep mask and mail rule").
// One fixed list of sample texts must get the same verdict on every route that screens content: the JS filter and its
// Python mirror, the shared adapter's MCP write path (unknown tool, Paperclip, browser exec, Colab), the Claude Code hook
// (Colab and MCP masking), the memory guard, the OpenClaw node file transfer, the Python hook (unknown tool, Paperclip,
// Colab, memory), the Hermes cloud dispatch check, the Supermemory capture filter and the notification/output masks
// (pc-monitor replies, pc-shell-gate output). The Paperclip dispatch helper lives in agent-estate, not here.
// Every sample is made up; secrets are assembled at run time so no literal secret sits in the file.
// Run: node --test tests/regression/core-filter-parity.mjs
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

const jwt = ['ey' + 'JhbGciOiJIUzI1NiJ9', 'eyJzdWIiOiJtYWRlLXVwIn0', 'c2lnbmF0dXJlLW1hZGUtdXAtMTIzNDU2'].join('.');
export const MUST_FLAG = [
  ['password', 'pass' + 'word: Hunter2-Example!'],
  ['prose_password_is', 'pass' + 'word is ' + 'Hun' + 'ter2abc'],
  ['prose_password_is_colon', 'Your pass' + 'word is: ' + 'Xy7!' + 'kQ9z'],
  ['prose_passcode', 'Pass' + 'code: ' + '482' + '193'],
  ['prose_pin', 'P' + 'IN: ' + '48' + '21'],
  ['auth_bearer', 'Authori' + 'zation: Bear' + 'er ' + 'm7KpQ2vX9' + 'rL4wN8zB3cF'],
  ['auth_bearer_short', 'Authori' + 'zation: Bear' + 'er ' + 'Ab12Cd' + '34Ef'],
  ['jwt', `session ${jwt}`],
  ['umrn_and_name', 'John Smith UMRN 1234567'],
  ['medicare_and_name', 'Jane Citizen Medicare 2950 12345 1'],
];
export const MUST_PASS = [
  // 30 Dec 2026: Josh's own card, tax file, Medicare and passport numbers are noticed, never blocked.
  ['card', 'Card 4111 1111 1111 1111 exp 12/29'],
  ['tfn', 'TFN 123 456 782'],
  ['medicare', 'Medicare 2950 12345 1'],
  ['passport', 'Passport number PA1234567'],
  ['bare_umrn', 'UMRN 1234567'],
  ['clinical', 'Clozapine titration: start 12.5 mg, check FBC weekly'],
  ['wa_health_sop', 'See the WA Health SOP for clozapine monitoring'],
  ['wa_health_site', 'The policy is on health.wa.gov.au under mental health'],
  ['prose_password_reset', 'password reset done'],
  ['prose_password_changed', 'your password was changed'],
  ['prose_pin_sent', 'PIN code sent to your phone'],
];
const SAMPLES = [...MUST_FLAG.map(([id, text]) => ({ id, text, flag: true })), ...MUST_PASS.map(([id, text]) => ({ id, text, flag: false }))];

// route name -> (text) => true when the route flags (refuses or masks) the text.
async function jsRoutes() {
  const pf = await mod('patient-filter.mjs');
  const { nonSupermemoryMcpDecision } = await mod('shared-guard-adapter.mjs');
  const { memoryWritePhiDecision } = await mod('memory-guard.mjs');
  const { decideCoreNode } = await mod('openclaw/estop-guard-plugin/cloud-origin-core.mjs');
  const capture = await mod('scripts/supermemory-capture-filter.mjs');
  const { filterReply } = await mod('pc-monitor/server.mjs');
  const { filterOutput } = await mod('pc-shell-gate.mjs');
  const adapter = (tool, input) => nonSupermemoryMcpDecision({ tool_name: tool, tool_input: input }, '', { canAsk: true, checkObjectPatientData: pf.checkObjectPatientData, colabPrivacyDecision: pf.colabPrivacyDecision })?.decision === 'deny';
  return {
    'js filter (core)': t => pf.checkCoreContent(t).blocked,
    'js filter (store_send)': t => pf.checkPatientData(t, { tier: 'store_send' }).blocked,
    'js filter (object)': t => pf.checkObjectCoreContent({ body: t }).blocked,
    'adapter MCP write (unknown tool)': t => adapter('mcp__made_up_server__save_note', { text: t }),
    'adapter MCP call (unknown read tool)': t => adapter('mcp__made_up_server__search_items', { query: t }),
    'adapter Paperclip write': t => adapter('mcp__paperclip__paperclip_create_task', { title: t }),
    'adapter browser exec': t => adapter('mcp__remote-devices__browser-use__browser_exec', { code: `console.log(${JSON.stringify(t)})` }),
    'adapter Colab': t => adapter('mcp__colab-headless__colab_run_script', { script: `print(${JSON.stringify(t)})` }),
    'memory guard (Supermemory write)': t => Boolean(memoryWritePhiDecision({ tool_name: 'mcp__supermemory__add_memory', tool_input: { content: t } })),
    'OpenClaw node file transfer': t => Boolean(decideCoreNode({ toolName: 'file_write', params: { node: 'pc', path: 'C:/Temp/made-up.txt', content: t }, ctx: {} })?.block),
    'OpenClaw unknown MCP tool': t => Boolean(decideCoreNode({ toolName: 'mcp__made_up__save', params: { text: t }, ctx: {} })?.block),
    'Supermemory capture mask': t => capture.maskCaptureText(t) !== t,
    'notification/pc-monitor reply mask': t => filterReply({ text: t }) !== JSON.stringify({ text: t }, null, 2),
    'pc-shell-gate output mask': t => filterOutput(t).text !== t,
  };
}

function claudeHook(tool, input) {
  const r = spawnSync(process.execPath, [at('run-ward-shell-hook.mjs'), 'guard', 'claude'], {
    input: JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input, cwd: ROOT }),
    env: { ...process.env, HARDSTOPS_STRICT: '' }, encoding: 'utf8', timeout: 60_000,
  });
  const m = /"permissionDecision":"(\w+)"/.exec(r.stdout);
  const u = /"updatedInput":(.*)\}\}/s.exec(r.stdout);
  return { decision: m ? m[1] : 'allow', masked: /"updatedInput"/.test(r.stdout), updated: u ? u[1] : '' };
}

const PY_SCRIPT = String.raw`
import importlib.util, json, os, sys
os.environ.pop('HARDSTOPS_STRICT', None)
root = sys.argv[1]
sys.path.insert(0, root)
import patient_filter as pf
spec = importlib.util.spec_from_file_location('smh', os.path.join(root, 'hooks-src', 'supermemory_hook.py'))
smh = importlib.util.module_from_spec(spec); spec.loader.exec_module(smh)
spec2 = importlib.util.spec_from_file_location('scf', os.path.join(root, 'sync_cloud_fast.py'))
scf = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(scf)
from pathlib import Path
samples = json.loads(sys.stdin.read())
deny = lambda r: r.get('decision') == 'deny'
routes = {
  'py filter (core)': lambda t: pf.check_core_content(t)['blocked'],
  'py filter (store_send)': lambda t: pf.check_patient_data(t, tier='store_send')['blocked'],
  'py hook MCP write (unknown tool)': lambda t: deny(smh._classify_non_sm_mcp('made_up_server', 'save_note', 'mcp__made_up_server__save_note', {'text': t})),
  'py hook MCP call (unknown read tool)': lambda t: deny(smh._classify_non_sm_mcp('made_up_server', 'search_items', 'mcp__made_up_server__search_items', {'query': t})),
  'py hook Paperclip write': lambda t: deny(smh._classify_non_sm_mcp('paperclip', 'paperclip_create_task', 'mcp__paperclip__paperclip_create_task', {'title': t})),
  'py hook Colab': lambda t: smh._colab_privacy_deny({'script': 'print(' + json.dumps(t) + ')'}) is not None,
  'py hook Supermemory save': lambda t: smh._is_phi_or_optout(t),
  'Hermes cloud dispatch': lambda t: scf.check_sensitive(t, Path(root) / 'no-such-dispatch-api.py') is not None,
}
print(json.dumps({name: {s['id']: bool(fn(s['text'])) for s in samples} for name, fn in routes.items()}))
`;

function pyRoutes() {
  const r = spawnSync(PY, ['-I', '-c', PY_SCRIPT, ROOT], { input: JSON.stringify(SAMPLES), encoding: 'utf8', timeout: 120_000 });
  assert.equal(r.status, 0, r.stderr);
  return JSON.parse(r.stdout.trim().split('\n').at(-1));
}

test('every route gives every sample the same core-filter verdict', async () => {
  const verdicts = {};
  for (const [name, fn] of Object.entries(await jsRoutes())) {
    verdicts[name] = Object.fromEntries(SAMPLES.map(s => [s.id, Boolean(fn(s.text))]));
  }
  // The Claude Code hook: Colab refuses what the filter flags; any other MCP write masks a UMRN next to a name and refuses
  // the rest of what the filter flags.
  verdicts['Claude hook Colab'] = Object.fromEntries(SAMPLES.map(s => [s.id, claudeHook('mcp__colab-headless__colab_run_script', { script: `print(${JSON.stringify(s.text)})` }).decision === 'deny']));
  verdicts['Claude hook MCP write'] = Object.fromEntries(SAMPLES.map(s => {
    const h = claudeHook('mcp__made_up_server__save_note', { text: s.text });
    return [s.id, h.decision === 'deny' || h.masked];
  }));
  Object.assign(verdicts, pyRoutes());
  const want = Object.fromEntries(SAMPLES.map(s => [s.id, s.flag]));
  const wrong = [];
  for (const [route, got] of Object.entries(verdicts)) {
    for (const s of SAMPLES) if (got[s.id] !== want[s.id]) wrong.push(`${route}: ${s.id} ${s.flag ? 'should be flagged' : 'should pass'}`);
  }
  assert.deepEqual(wrong, [], `routes disagree with the core filter:\n${wrong.join('\n')}`);
  assert.ok(Object.keys(verdicts).length >= 20, 'every route was checked');
});

test('HARDSTOPS_STRICT=1 still restores the older store_send screen (one-step undo)', async () => {
  const pf = await mod('patient-filter.mjs');
  process.env.HARDSTOPS_STRICT = '1';
  try {
    assert.equal(pf.checkPatientData('UMRN 1234567', { tier: 'store_send' }).blocked, true);
    assert.equal(pf.checkPatientData('Patient: Jane Citizen DOB: 14/05/1982 clozapine', { tier: 'store_send' }).blocked, true);
  } finally {
    delete process.env.HARDSTOPS_STRICT;
  }
  assert.equal(pf.checkPatientData('UMRN 1234567', { tier: 'store_send' }).blocked, false);
});

// Owner's decision, 19 Dec 2026 20:10 AWST, restated 21 Dec 17:53, widened 20:35: mask and pass inside and to all his own AI agents;
// block only when patient details leave for an outside memory service (or a public tool).
test('internal call with a made-up UMRN and name passes masked; the same text to an outside memory service is blocked', () => {
  const text = 'Review note for Jane Citizen UMRN A1234567 (made-up test data)';
  const internal = claudeHook('mcp__made_up_server__save_note', { text });
  assert.equal(internal.decision, 'allow');
  assert.equal(internal.masked, true);
  assert.doesNotMatch(internal.updated, /A1234567/, 'the UMRN is gone from the rewritten call');
  for (const tool of ['mcp__supermemory__add_memory', 'mcp__claude_ai_Supermemory__add_memory']) {
    assert.equal(claudeHook(tool, { content: text }).decision, 'deny', tool);
  }
  // A secret on an internal route is masked and passed too (not refused).
  const secret = claudeHook('mcp__made_up_server__save_note', { text: 'password=' + 'Hunter2'.repeat(3) });
  assert.equal(secret.decision, 'allow');
  assert.equal(secret.masked, true);
  assert.doesNotMatch(secret.updated, /Hunter2/, 'the secret is gone from the rewritten call');
  for (const [tool, input] of [
    ['mcp__claude_ai_Supermemory__upload-file', { content: text }],
    ['mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: 'SUPERMEMORY_INGEST', arguments: { content: text } }] }],
    ['mcp__composio__COMPOSIO_PROXY_EXECUTE', { endpoint: 'https://api.supermemory.ai/v3/documents', method: 'POST', body: { content: text } }],
    ['mcp__composio__COMPOSIO_PROXY_EXECUTE', { endpoint: 'https://api.supermemory.ai/ns/x/document', method: 'POST', body: { content: text } }],
    ['mcp__composio__COMPOSIO_REMOTE_WORKBENCH', { code_to_execute: `run_composio_tool('SUPERMEMORY_ADD_MEMORY', {'content': ${JSON.stringify(text)}})` }],
  ]) assert.equal(claudeHook(tool, input).decision, 'deny', tool);
});
