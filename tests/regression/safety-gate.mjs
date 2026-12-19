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
const cases = JSON.parse(readFileSync(new URL('../../fixtures/safety-gate-cases.json', import.meta.url), 'utf8'));
const python = process.env.PYTHON || (process.platform === 'win32' ? 'python' : 'python3');

function sourceRoot(variable) {
  const value = process.env[variable];
  assert.ok(value && path.isAbsolute(value), `${variable} must identify the service source checkout`);
  return value;
}

const importFrom = (root, file) => import(pathToFileURL(path.join(root, file)).href);

const routes = {
  'ai-rules': async () => checkObjectCoreContent,
  'agent-estate': async () => {
    const { checkStoreSendEgress } = await importFrom(sourceRoot('SAFETY_GATE_ESTATE_ROOT'), 'vm/services/paperclip-phi.mjs');
    return payload => checkStoreSendEgress(typeof payload === 'string' ? payload : Object.values(payload).join('\n'));
  },
  hub: async () => {
    const root = sourceRoot('SAFETY_GATE_HUB_ROOT');
    await importFrom(root, 'test/mock-cf-workers.mjs');
    return (await importFrom(root, 'src/security.ts')).checkObjectStoreSendPatientData;
  },
};

for (const [route, loadCheck] of Object.entries(routes)) {
  test(`${route} uses the shared external screening cases`, async () => {
    const check = await loadCheck();
    assert.equal(typeof check, 'function', 'service screening function is missing');
    const mismatches = [];
    for (const fixture of cases) {
      const result = await check(fixture.payload ?? fixture.text);
      assert.equal(typeof result?.blocked, 'boolean', `${fixture.id}: malformed guard result`);
      const actual = result.blocked ? 'block' : 'pass';
      if (actual !== fixture.external) mismatches.push(`${fixture.id}: expected ${fixture.external}, got ${actual}`);
    }
    assert.deepEqual(mismatches, []);
  });
}

function checkInternal(fixture, { blocked, changed, value }) {
  const payload = fixture.payload ?? { body: fixture.text };
  assert.equal(blocked ? 'block' : changed ? 'mask' : 'pass', fixture.internal, fixture.id);
  if (fixture.internal === 'pass') assert.deepEqual(value, payload, fixture.id);
  if (fixture.internal === 'mask') {
    assert.doesNotMatch(JSON.stringify(value), /A1234567/, fixture.id);
    assert.equal(checkObjectCoreContent(value).blocked, false, fixture.id);
  }
}

test('ai-rules masks patient details and preserves routine comments', () => {
  for (const fixture of cases) {
    checkInternal(fixture, redactObjectPatientData(fixture.payload ?? { body: fixture.text }, { maskCore: true }));
  }
});

test('the canonical filter runs in a Worker without Node filesystem imports', () => {
  const script = `
    import assert from 'node:assert/strict';
    import { readFileSync } from 'node:fs';
    import { registerHooks } from 'node:module';
    const filter = new URL('./patient-filter.mjs', import.meta.url);
    const spec = JSON.parse(readFileSync(new URL('./sensitive-patterns.json', filter), 'utf8')).patient_filter;
    const cases = JSON.parse(readFileSync(new URL('./fixtures/safety-gate-cases.json', filter), 'utf8'));
    registerHooks({ resolve(specifier, context, next) {
      assert.ok(context.parentURL !== filter.href || !specifier.startsWith('node:'), 'Worker filter imported a Node builtin');
      return next(specifier, context);
    } });
    globalThis.process = undefined;
    const { checkObjectCoreContent, redactObjectPatientData } = await import(filter);
    for (const fixture of cases) {
      const payload = fixture.payload ?? { body: fixture.text };
      const result = checkObjectCoreContent(payload, { spec });
      assert.equal(result.degraded, false, fixture.id);
      assert.equal(result.blocked, fixture.external === 'block', fixture.id);
      const masked = redactObjectPatientData(payload, { spec, maskCore: true });
      assert.equal(masked.blocked ? 'block' : masked.changed ? 'mask' : 'pass', fixture.internal, fixture.id);
      assert.equal(checkObjectCoreContent(masked.value, { spec }).blocked, false, fixture.id);
    }
    assert.throws(() => checkObjectCoreContent('synthetic routine note'), /bundled policy/);
    assert.throws(() => checkObjectCoreContent('synthetic routine note', { spec: {} }), /bundled policy/);
  `;
  run(process.execPath, ['--input-type=module', '--eval', script]);
});

test('gateway cloud-mail egress applies the same masking verdicts', async () => {
  const { maskCloudMailValue } = await importFrom(sourceRoot('SAFETY_GATE_GATEWAY_ROOT'), 'src/security.ts');
  const screened = cases.map(fixture => {
    const payload = fixture.payload ?? { body: fixture.text };
    const value = maskCloudMailValue(payload);
    return { blocked: false, changed: JSON.stringify(value) !== JSON.stringify(payload), value };
  });
  assert.deepEqual(
    Object.fromEntries(cases.map(({ id }, i) => [id, screened[i].changed ? 'mask' : 'pass'])),
    Object.fromEntries(cases.map(({ id, internal }) => [id, internal])),
  );
  cases.forEach((fixture, i) => checkInternal(fixture, screened[i]));
});

async function listen(server, t) {
  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });
  t.after(() => new Promise(resolve => server.close(resolve)));
  return server.address().port;
}

test('Paperclip guard proxy forwards routine comments and masks patient details', async t => {
  const estate = path.join(sourceRoot('SAFETY_GATE_ESTATE_ROOT'), 'vm/services');
  using staged = mkdtempDisposableSync(path.join(tmpdir(), 'b3-paperclip-'));
  const vendor = path.join(staged.path, 'vendor');
  mkdirSync(vendor);
  // Mirror the VM install layout using the canonical ai-rules files. All traffic stays on loopback.
  for (const file of ['paperclip-guard-proxy.mjs', 'paperclip-ops-common.mjs', 'paperclip-phi.mjs']) {
    copyFileSync(path.join(estate, file), path.join(staged.path, file));
  }
  for (const file of ['patient-filter.mjs', 'sensitive-patterns.json']) {
    copyFileSync(path.join(rules, file), path.join(vendor, file));
  }
  const { createGuardProxyServer } = await importFrom(staged.path, 'paperclip-guard-proxy.mjs');
  const upstream = createServer((req, res) => req.pipe(res));
  const upstreamPort = await listen(upstream, t);
  const port = await listen(createGuardProxyServer({ upstreamPort, estopFile: path.join(staged.path, 'estop'),
    automationKey: '', boardKey: '', githubWebhookSecret: '' }), t);
  for (const fixture of cases) {
    const response = await fetch(`http://127.0.0.1:${port}/api/issues/fixture/comments`, {
      method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify(fixture.payload ?? { body: fixture.text }), signal: AbortSignal.timeout(5000),
    });
    assert.equal(response.status, 200, fixture.id);
    checkInternal(fixture, { blocked: false, changed: response.headers.get('x-paperclip-patient-masked') === '1', value: await response.json() });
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

test('the owner approval verifier refuses a forged record', () => {
  run(python, ['-B', '-m', 'unittest', 'test_approval_record.F210.test2_changed_scope_expired_or_broken_signature_refused_everywhere']);
});

test('owner intake refuses agent-written approval text', () => {
  run(python, ['-B', '-m', 'unittest',
    'test_channel_approval.Phase2.test2_non_allowlisted_or_forwarded_refused',
    'test_channel_approval.Phase2.test4_self_approval_refused',
  ]);
});

test('both cloud consumers honour the same real cross-chat owner approval', () => {
  assert.fail('Live acceptance pending: verify authenticated OpenClaw Cloud and Hermes Cloud receipts for the same scoped owner record');
});
