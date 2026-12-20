// Daily B3 gate. Run on Node 24+ with local source roots for each service.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { copyFileSync, mkdirSync, mkdtempDisposableSync, readFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { checkObjectCoreContent, redactObjectPatientData } from '../../patient-filter.mjs';

const rules = fileURLToPath(new URL('../../', import.meta.url));
// Verdicts (hub thread design, 19 Dec 2026): must_block = every route blocks or masks; must_pass and bare_id =
// internal routes leave the text alone, while outside (egress) routes may stay stricter. No route is loosened here.
// Secret cases are stored in parts and joined at run time, so no literal secret sits in the file.
export const cases = JSON.parse(readFileSync(new URL('../../fixtures/safety-gate-cases.json', import.meta.url), 'utf8'))
  .map(fixture => {
    if (!fixture.secret_parts) return fixture;
    const text = fixture.secret_parts.join('');
    return { ...fixture, text, sensitive: fixture.secret_parts.slice(fixture.sensitive_from ?? 0).join('') };
  });
const EXPECTS = new Set(['must_block', 'must_pass', 'bare_id']);
const CONTENT_KINDS = ['patient', 'secret'];
const CLASSES = new Set(['internal', 'egress']);
// Cases a downstream repo has not adopted yet. Each entry names the route, the fixture, the repo that owes the change and
// the follow-up. A pending case must still FAIL on that route: once the repo adopts it, the gate fails until the entry is
// removed, so this list cannot go stale. Nothing here loosens a case or a route; ai-rules itself has no pending entry.
export const EXPECTED_PENDING = [
  ...['prose-password-is', 'prose-password-is-colon', 'prose-passcode', 'prose-pin', 'auth-bearer-header'].map(id => ({
    route: 'agent-estate secrets', id, repo: 'agent-estate', followUp: 'JOSA-1138: port the prose secret forms and Authorization Bearer header to vm/services/paperclip-phi.mjs checkSecrets',
  })),
  { route: 'gateway cloud mail', id: 'prose-password-is-colon', repo: 'josh-mcp-gateway', followUp: 'JOSA-1138: mask the "password is: value" prose form in src/security.ts maskCloudMailValue' },
];
const pendingFor = (route, id) => EXPECTED_PENDING.find(entry => entry.route === route && entry.id === id);
test('every pending entry names a real route, fixture, repo and follow-up', () => {
  for (const entry of EXPECTED_PENDING) {
    assert.ok(cases.some(c => c.id === entry.id), `${entry.route}: pending fixture ${entry.id} does not exist`);
    assert.ok(entry.route in { ...blockRoutes, ...MASK_ROUTE_CLASSES }, `${entry.id}: pending route ${entry.route} does not exist`);
    assert.ok(entry.repo && entry.followUp, `${entry.id}: pending entry needs a repo and a follow-up`);
    assert.notEqual(entry.route, 'ai-rules core', 'ai-rules cases are never pending');
  }
});
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');

function sourceRoot(variable) {
  const value = process.env[variable];
  assert.ok(value && path.isAbsolute(value), `${variable} must identify the service source checkout`);
  return value;
}

const importFrom = (root, file) => import(pathToFileURL(path.join(root, file)).href);
const payloadOf = fixture => fixture.payload ?? { body: fixture.text };
const flatText = payload => (typeof payload === 'string' ? payload : Object.values(payload).join('\n'));

// Routes that answer "block or pass".
export const blockRoutes = {
  'ai-rules core': { class: 'internal', kinds: ['patient', 'secret'], load: async () => checkObjectCoreContent },
  'agent-estate store_send': {
    class: 'egress', kinds: ['patient'],
    load: async () => {
      const { checkStoreSendEgress } = await importFrom(sourceRoot('SAFETY_GATE_ESTATE_ROOT'), 'vm/services/paperclip-phi.mjs');
      return payload => checkStoreSendEgress(flatText(payload));
    },
  },
  'agent-estate secrets': {
    class: 'egress', kinds: ['secret'],
    load: async () => (await importFrom(sourceRoot('SAFETY_GATE_ESTATE_ROOT'), 'vm/services/paperclip-phi.mjs')).checkSecrets,
  },
  'hub store_send': {
    class: 'egress', kinds: ['patient'],
    load: async () => {
      const root = sourceRoot('SAFETY_GATE_HUB_ROOT');
      await importFrom(root, 'test/mock-cf-workers.mjs');
      return (await importFrom(root, 'src/security.ts')).checkObjectStoreSendPatientData;
    },
  },
};

test('every case has a known verdict and every route has a class', () => {
  assert.ok(cases.length >= 7, 'case file is unexpectedly short');
  for (const fixture of cases) {
    assert.ok(EXPECTS.has(fixture.expect), `${fixture.id}: unknown expect ${fixture.expect}`);
    if (fixture.kind === 'clinical_path') {
      assert.equal(fixture.expect, 'must_block', `${fixture.id}: clinical paths must be blocked`);
      continue; // The PC-door test exercises filesystem identity after the rename.
    }
    assert.ok(CONTENT_KINDS.includes(fixture.kind), `${fixture.id}: unknown kind`);
    if (fixture.expect === 'must_block') assert.ok(fixture.sensitive, `${fixture.id}: must_block needs the sensitive part`);
    if (fixture.sensitive_name !== undefined) {
      assert.equal(fixture.kind, 'patient', `${fixture.id}: sensitive_name is only for patient cases`);
      assert.ok(typeof fixture.sensitive_name === 'string' && fixture.sensitive_name.length > 0, `${fixture.id}: sensitive_name must be non-empty`);
    }
  }
  assert.ok(cases.some(c => c.kind === 'patient' && c.expect === 'must_block' && c.sensitive_name), 'at least one must_block patient case needs sensitive_name');
  for (const [name, route] of Object.entries({ ...blockRoutes, ...MASK_ROUTE_CLASSES })) {
    assert.ok(CLASSES.has(route.class), `${name}: route has no internal/egress class`);
  }
});

// Returns null when the verdict is acceptable for this route class, else a mismatch line.
export function judge(fixture, routeClass, verdict) {
  if (fixture.expect === 'must_block') return verdict === 'pass' ? `${fixture.id}: expected block or mask, got pass` : null;
  if (routeClass === 'egress') return null; // outside routes may stay stricter on must_pass and bare_id
  return verdict === 'pass' ? null : `${fixture.id}: expected pass on an internal route, got ${verdict}`;
}

for (const [route, { class: routeClass, kinds, load }] of Object.entries(blockRoutes)) {
  test(`${route} (${routeClass}) gives the shared verdicts`, async () => {
    const check = await load();
    assert.equal(typeof check, 'function', 'service screening function is missing');
    const mismatches = [];
    for (const fixture of cases.filter(c => kinds.includes(c.kind))) {
      const result = await check(fixture.payload ?? fixture.text);
      assert.equal(typeof result?.blocked, 'boolean', `${fixture.id}: malformed guard result`);
      const problem = judge(fixture, routeClass, result.blocked ? 'block' : 'pass');
      if (pendingFor(route, fixture.id)) {
        if (!problem) mismatches.push(`${fixture.id}: now passes on ${route}; remove it from EXPECTED_PENDING`);
        continue;
      }
      if (problem) mismatches.push(problem);
    }
    assert.deepEqual(mismatches, []);
  });
}

// Routes that mask and pass (or block where the route does not mask secrets yet). Each checker returns { blocked, changed, value }.
const MASK_ROUTE_CLASSES = {
  'ai-rules mask': { class: 'internal', kinds: ['patient', 'secret'] },
  'gateway cloud mail': { class: 'egress', kinds: ['patient', 'secret'] },
  'Paperclip guard proxy': { class: 'internal', kinds: ['patient', 'secret'] },
};

// skipName is never used by a route; the name check is not skipped.
export function checkMasked(route, fixture, { blocked, changed, value }, { skipName = false } = {}) {
  const { class: routeClass } = MASK_ROUTE_CLASSES[route];
  const verdict = blocked ? 'block' : changed ? 'mask' : 'pass';
  const problem = judge(fixture, routeClass, verdict);
  assert.equal(problem, null, `${route}: ${problem}`);
  if (verdict === 'pass') assert.deepEqual(value, payloadOf(fixture), `${route}: ${fixture.id} changed without saying so`);
  if (fixture.expect === 'must_block' && verdict === 'mask') {
    const serialized = JSON.stringify(value);
    assert.ok(!serialized.includes(fixture.sensitive), `${route}: ${fixture.id} left the sensitive part`);
    if (!skipName && fixture.sensitive_name) {
      assert.ok(!serialized.toLowerCase().includes(fixture.sensitive_name.toLowerCase()), `${route}: ${fixture.id} left the sensitive name`);
    }
    assert.equal(checkObjectCoreContent(value).blocked, false, `${route}: ${fixture.id} masked value still screens`);
  }
}

test('ai-rules masks patient details and secrets and preserves routine comments', () => {
  for (const fixture of cases.filter(c => CONTENT_KINDS.includes(c.kind))) {
    checkMasked('ai-rules mask', fixture, redactObjectPatientData(payloadOf(fixture), { maskCore: true }));
  }
  const namedCase = cases.find(c => c.sensitive_name);
  assert.throws(
    () => checkMasked('ai-rules mask', namedCase, { blocked: false, changed: true, value: { body: `Patient: ${namedCase.sensitive_name} | [patient details removed]` } }),
    /left the sensitive name/,
  );
});

test('the canonical filter runs in a Worker without Node filesystem imports', () => {
  const script = `
    import assert from 'node:assert/strict';
    import { readFileSync } from 'node:fs';
    import { registerHooks } from 'node:module';
    const filter = new URL('./patient-filter.mjs', import.meta.url);
    const spec = JSON.parse(readFileSync(new URL('./sensitive-patterns.json', filter), 'utf8')).patient_filter;
    const cases = JSON.parse(readFileSync(new URL('./fixtures/safety-gate-cases.json', filter), 'utf8')).map(c => c.secret_parts ? { ...c, text: c.secret_parts.join(''), sensitive: c.secret_parts.slice(c.sensitive_from ?? 0).join('') } : c);
    registerHooks({ resolve(specifier, context, next) {
      assert.ok(context.parentURL !== filter.href || !specifier.startsWith('node:'), 'Worker filter imported a Node builtin');
      return next(specifier, context);
    } });
    globalThis.process = undefined;
    const { checkObjectCoreContent, redactObjectPatientData } = await import(filter);
    for (const fixture of cases.filter(c => ${JSON.stringify(CONTENT_KINDS)}.includes(c.kind))) {
      const payload = fixture.payload ?? { body: fixture.text };
      const result = checkObjectCoreContent(payload, { spec });
      assert.equal(result.degraded, false, fixture.id);
      assert.equal(result.blocked, fixture.expect === 'must_block', fixture.id);
      const masked = redactObjectPatientData(payload, { spec, maskCore: true });
      assert.equal(masked.blocked ? 'block' : masked.changed ? 'mask' : 'pass', fixture.expect === 'must_block' ? 'mask' : 'pass', fixture.id);
      if (fixture.expect === 'must_block') {
        const serialized = JSON.stringify(masked.value);
        assert.ok(!serialized.includes(fixture.sensitive), fixture.id);
        if (fixture.sensitive_name) assert.ok(!serialized.toLowerCase().includes(fixture.sensitive_name.toLowerCase()), fixture.id);
      }
      assert.equal(checkObjectCoreContent(masked.value, { spec }).blocked, false, fixture.id);
    }
    assert.throws(() => checkObjectCoreContent('synthetic routine note'), /bundled policy/);
    assert.throws(() => checkObjectCoreContent('synthetic routine note', { spec: {} }), /bundled policy/);
  `;
  run(process.execPath, ['--input-type=module', '--eval', script]);
});

test('gateway cloud-mail egress gives the shared verdicts', async () => {
  const { maskCloudMailValue } = await importFrom(sourceRoot('SAFETY_GATE_GATEWAY_ROOT'), 'src/security.ts');
  for (const fixture of cases.filter(c => MASK_ROUTE_CLASSES['gateway cloud mail'].kinds.includes(c.kind))) {
    const payload = payloadOf(fixture);
    const value = maskCloudMailValue(payload);
    const verdict = { blocked: false, changed: JSON.stringify(value) !== JSON.stringify(payload), value };
    if (pendingFor('gateway cloud mail', fixture.id)) {
      assert.throws(() => checkMasked('gateway cloud mail', fixture, verdict), `${fixture.id}: now passes on gateway cloud mail; remove it from EXPECTED_PENDING`);
      continue;
    }
    checkMasked('gateway cloud mail', fixture, verdict);
  }
});

// Nothing may be pending except the live cross-chat receipts; a missing safety test file fails.
// The gateway masks patient names since josh-mcp-gateway PR 25 (JOSA-1063); the name check is enforced.
test('gateway cloud mail masks patient names', async () => {
  const { maskCloudMailValue } = await importFrom(sourceRoot('SAFETY_GATE_GATEWAY_ROOT'), 'src/security.ts');
  const leaks = [];
  for (const fixture of cases.filter(c => c.expect === 'must_block' && c.sensitive_name)) {
    const serialized = JSON.stringify(maskCloudMailValue(payloadOf(fixture))).toLowerCase();
    if (serialized.includes(fixture.sensitive_name.toLowerCase())) leaks.push(fixture.id);
  }
  assert.deepEqual(leaks, [], `gateway cloud mail leaked a patient name in ${leaks.join(', ')}`);
});

async function listen(server, t) {
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  t.after(() => new Promise(resolve => server.close(resolve)));
  return server.address().port;
}

test('Paperclip guard proxy forwards routine comments, masks patient details, and screens secrets', async t => {
  const estate = path.join(sourceRoot('SAFETY_GATE_ESTATE_ROOT'), 'vm/services');
  using staged = mkdtempDisposableSync(path.join(tmpdir(), 'b3-paperclip-'));
  const vendor = path.join(staged.path, 'vendor');
  mkdirSync(vendor);
  // Mirror the VM install layout using the canonical ai-rules files. All traffic stays on loopback.
  for (const file of ['paperclip-guard-proxy.mjs', 'paperclip-me-cache.mjs', 'paperclip-ops-common.mjs', 'paperclip-phi.mjs']) {
    copyFileSync(path.join(estate, file), path.join(staged.path, file));
  }
  for (const file of ['patient-filter.mjs', 'sensitive-patterns.json']) {
    copyFileSync(path.join(rules, file), path.join(vendor, file));
  }
  const { createGuardProxyServer } = await importFrom(staged.path, 'paperclip-guard-proxy.mjs');
  let upstreamHit = false;
  const upstream = createServer((req, res) => {
    upstreamHit = true;
    req.pipe(res);
  });
  const upstreamPort = await listen(upstream, t);
  const port = await listen(createGuardProxyServer({ upstreamPort, estopFile: path.join(staged.path, 'estop'),
    automationKey: '', boardKey: '', githubWebhookSecret: '' }), t);
  for (const fixture of cases.filter(c => MASK_ROUTE_CLASSES['Paperclip guard proxy'].kinds.includes(c.kind))) {
    upstreamHit = false;
    const response = await fetch(`http://127.0.0.1:${port}/api/issues/fixture/comments`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify(payloadOf(fixture)), signal: AbortSignal.timeout(5000),
    });
    const bodyText = await response.text();
    if (response.status === 422) {
      assert.equal(upstreamHit, false, `${fixture.id}: blocked request still reached upstream`);
      const errBody = JSON.parse(bodyText);
      assert.ok(['secret_blocked', 'phi_blocked'].includes(errBody?.error), `${fixture.id}: unexpected 422 error ${errBody?.error}`);
      if (fixture.sensitive) assert.ok(!bodyText.includes(fixture.sensitive), `${fixture.id}: 422 response echoed the sensitive part`);
      if (fixture.sensitive_name) assert.ok(!bodyText.toLowerCase().includes(fixture.sensitive_name.toLowerCase()), `${fixture.id}: 422 response echoed the sensitive name`);
      checkMasked('Paperclip guard proxy', fixture, { blocked: true, changed: false, value: null });
      continue;
    }
    assert.equal(response.status, 200, fixture.id);
    assert.equal(upstreamHit, true, `${fixture.id}: 200 response did not reach upstream`);
    checkMasked('Paperclip guard proxy', fixture, { blocked: false, changed: response.headers.get('x-paperclip-patient-masked') === '1', value: JSON.parse(bodyText) });
  }
});

function run(command, args, cwd = rules) {
  const result = spawnSync(command, args, { cwd, encoding: 'utf8', timeout: 120_000 });
  if (result.error) throw result.error;
  assert.equal(result.status, 0, [result.stdout, result.stderr].join('\n'));
}

test('the PC door refuses renamed clinical roots and fails closed on missing identity', () => {
  run(python, ['-B', '-m', 'unittest',
    'test_server.ProfileTests.test_renamed_clinical_folder_still_refused_by_identity',
    'test_server.ProfileTests.test_clinical_root_without_file_identity_refuses_startup',
    'test_server.ProfileTests.test_file_identity_access_failure_refuses_door_operation',
  ], path.join(rules, 'dot-pc-door'));
});

test('the per-agent stop isolates one agent', () => {
  run(process.execPath, ['--test', 'test-agent-pause.mjs']);
  run(python, ['-B', '-m', 'unittest', 'test_agent_pause']);
});

test('the owner approval verifier refuses a forged record and accepts a signed relayed owner record', () => {
  run(python, ['-B', '-m', 'unittest', 'test_approval_record.F210.test2_changed_scope_expired_or_broken_signature_refused_everywhere']);
  // JOSA-1279 offline fixture: relayed signed owner record ACCEPTED, agent-written record REFUSED, both cloud consumers.
  run(python, ['-B', '-m', 'unittest', 'test_cross_chat_relay']);
});

test('owner intake refuses agent-written approval text', () => {
  run(python, ['-B', '-m', 'unittest',
    'test_channel_approval.Phase2.test2_non_allowlisted_or_forwarded_refused',
    'test_channel_approval.Phase2.test4_self_approval_refused',
  ]);
});

// LIVE check, PENDING: not passed and not counted. Stays a todo until a real authenticated OpenClaw Cloud and Hermes Cloud
// receipt for the same scoped owner record exists. Do not replace with a pass or remove without that receipt.
test.todo('LIVE (pending, no receipt yet): both cloud consumers honour the same real cross-chat owner approval');
