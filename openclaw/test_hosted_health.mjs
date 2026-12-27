import test from 'node:test';
import assert from 'node:assert/strict';
import { projectSnapshot, existingIdentityOptions, extractSharedCoreSha256, hostedMemory, hostedEstate, GUARD_EXPECTED } from './hosted_health.mjs';
import fs from 'node:fs';
import crypto from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import { policyBlocks, renderPolicy } from './model-policy.mjs';

// Keep synthetic modules off the Windows command line, even as the collector grows.
function runCliFixture(source) {
  const loader = "import fs from 'node:fs'; await import('data:text/javascript;base64,' + fs.readFileSync(0).toString('base64'))";
  const cli = spawnSync(process.execPath, ['--input-type=module', '--eval', loader],
    { input: source, encoding: 'utf8', timeout: 10000 });
  assert.ifError(cli.error);
  return cli;
}

async function isolatedCollector() {
  const source = await readFile(new URL('./hosted_health.mjs', import.meta.url), 'utf8');
  const start = source.indexOf('function existingIdentityOptions()');
  const end = source.indexOf('export async function collectHosted', start);
  assert.ok(start >= 0 && end > start);
  return source.slice(0, start) + 'function existingIdentityOptions() { return {}; }\n' + source.slice(end);
}

const moduleUrl = source => 'data:text/javascript;base64,' + Buffer.from(source).toString('base64');

test('paired identity uses Roaming OpenClawTray (not Store LocalCache), accepts replacement endpoint, and rejects stale endpoints', async t => {
  const source = await readFile(new URL('./hosted_health.mjs', import.meta.url), 'utf8');
  assert.ok(source.includes('AppData/Roaming/OpenClawTray'));
  assert.ok(source.includes('.openclaw/OpenClawTray'));
  assert.ok(source.includes('existsSync'));
  assert.ok(!source.includes('LocalCache/Roaming/OpenClawTray'));
  const { privateKey, publicKey } = crypto.generateKeyPairSync('ed25519');
  const privateRaw = privateKey.export({ format: 'der', type: 'pkcs8' }).subarray(-32);
  const publicRaw = publicKey.export({ format: 'der', type: 'spki' }).subarray(-32);
  const dir = 'a'.repeat(32);
  let upstream = 'joshsimpson.me';
  const root = 'C:/Users/joshs/Tools/OpenClaw';
  const identity = {
    DeviceTokenScopes: ['operator.admin'],
    DeviceToken: 'synthetic-fixture-device-token',
    PrivateKeyBase64: privateRaw.toString('base64'),
    PublicKeyBase64: publicRaw.toString('base64'),
    DeviceId: crypto.createHash('sha256').update(publicRaw).digest('hex'),
  };
  t.mock.method(fs, 'readFileSync', file => {
    if (String(file).endsWith('/gateways.json')) {
      return JSON.stringify({ activeId: dir, gateways: [{ id: dir, url: 'ws://127.0.0.1:18889' }] });
    }
    if (file === `${root}/CloudConnection/config.json`) return JSON.stringify({ upstream_host: upstream });
    if (String(file).endsWith(`/gateways/${dir}/device-key-ed25519.json`)) return JSON.stringify(identity);
    throw new Error('Unexpected fixture read');
  });
  const result = existingIdentityOptions();
  assert.equal(result.url, 'ws://127.0.0.1:18889');
  assert.equal(result.deviceIdentity.deviceId, identity.DeviceId);
  assert.equal(result.deviceToken, identity.DeviceToken);
  upstream = 'mediumvioletred-spoonbill-980697.hostingersite.com';
  assert.throws(() => existingIdentityOptions());
  upstream = 'unrelated.example';
  assert.throws(() => existingIdentityOptions());
});

test('SDK import failure reports a fixed reason before gateway connection', async () => {
  const fixture = await isolatedCollector();
  const isolated = fixture.replace("const ROOT = 'C:/Users/joshs/Tools/OpenClaw';",
    "const ROOT = 'C:/OPENCLAW_SDK_TEST_MISSING_89B22C';");
  assert.notEqual(isolated, fixture);
  const { collectHosted } = await import(moduleUrl(isolated));
  const result = await collectHosted();
  assert.equal(result.collector_error, 'sdk_import_failed');
  assert.equal(result.gateway_ok, null);
  assert.equal(result.supermemory_recall_ok, null);
  assert.ok(!JSON.stringify(result).includes('OPENCLAW_SDK_TEST_MISSING'));
});

test('retrieval request rejection stays unknown and preserves independent health', async () => {
  const fixture = await isolatedCollector();
  for (const [failedReply, cfgKey] of [[false, 'containerTag'], [true, 'namespace'], [false, 'namespace']]) {
    const sdk = `export class GatewayClient {
      constructor(options) { this.options = options; }
      start() { this.options.onHelloOk(); }
      async stopAndWait() {}
      async request(method) {
        if (method === 'health') return { ok: true };
        if (method === 'config.get') return { config: { plugins: { entries: {
          'openclaw-supermemory': { config: { ${cfgKey}: 'openclaw_josh' } }
        } } } };
        if (method === 'tools.invoke') {
          if (${failedReply}) return { ok: false };
          throw new Error('SYNTHETIC_PRIVATE_TRANSPORT_ERROR');
        }
      }
    }`;
    const isolated = fixture.replace(/import\(pathToFileURL\(\x60[^\x60]+\x60\)\.href\)/,
      `import(${JSON.stringify(moduleUrl(sdk))})`);
    assert.notEqual(isolated, fixture);
    const { collectHosted } = await import(moduleUrl(isolated));
    const result = await collectHosted();
    assert.equal(result.gateway_ok, true);
    assert.equal(result.supermemory_recall_ok, failedReply ? false : null);
    assert.ok(!JSON.stringify(result).includes('SYNTHETIC_PRIVATE_TRANSPORT_ERROR'));
  }
});
test('generated model policy matches collector and guide', async () => {
  const { code, guidance } = policyBlocks();
  for (const [file, block] of [['hosted_health.mjs', code], ['README.md', guidance]]) {
    const source = (await readFile(new URL(file, import.meta.url), 'utf8')).replace(/\r\n/g, '\n');
    assert.equal(source.split(block).length, 2, `Regenerate ${file} with node openclaw/model-policy.mjs`);
  }
});

test('model policy rejects ambiguous chains and unsafe provider patterns', () => {
  const policy = { primaries: ['example/one'], firstFallback: 'example/two',
    extraProvider: 'extra', excludedProvider: 'blocked' };
  for (const change of [
    { primaries: [] }, { primaries: ['example/one', 'example/one'] },
    { firstFallback: 'example/one' }, { firstFallback: 'blocked/model' },
    { extraProvider: 'extra|other' }, { excludedProvider: '.*' }, { unknown: true },
  ]) assert.throws(() => renderPolicy({ ...policy, ...change }), /Invalid model policy/);
});

test('global policy preserves provider case handling and unknown results', async () => {
  const policy = JSON.parse(await readFile(new URL('./model-policy.json', import.meta.url), 'utf8'));
  const extra = policy.extraProvider.toUpperCase() + '/sample';
  for (const primary of policy.primaries) {
    const model = { primary, fallbacks: [policy.firstFallback, extra] };
    const models = Object.fromEntries([primary, ...model.fallbacks].map(id => [id, {}]));
    const check = entries => projectSnapshot({ config: { config: {
      agents: { defaults: { model, models }, entries },
    } } }).global_model_chain_ok;
    assert.equal(check({}), true);
    assert.equal(check({ sample: { model: policy.excludedProvider.toUpperCase() + '/sample' } }), false);
    model.fallbacks = null;
    assert.equal(check({}), null);
  }
});


test('global model check: Sol primary (6.2 or 6.1), luna, then optional minimax only; openrouter fails everywhere', () => {
  const primary = 'openai/gpt-6.2-sol';
  const primaryFallback = 'openai/gpt-6.1-sol';
  const luna = 'openai/gpt-6-luna';
  const minimax = 'minimax/m-test';
  const openrouter = 'openrouter/auto';
  const chain = (...fallbacks) => ({ primary, fallbacks });
  const allow = (...ids) => Object.fromEntries(ids.map(id => [id, {}]));
  const project = (defaults, list = []) => projectSnapshot({ health: { ok: true }, config: { config: {
    agents: { defaults, list },
  } } });
  // the live config before 22 Nov (luna + openrouter) must now fail
  assert.equal(project({ model: chain(luna, openrouter), models: allow(primary, luna, openrouter) }).global_model_chain_ok, false);
  assert.equal(project({ model: chain(luna), models: allow(primary, luna) }).global_model_chain_ok, true);
  assert.equal(project({ model: { primary: primaryFallback, fallbacks: [luna] }, models: allow(primaryFallback, luna) }).global_model_chain_ok, true);
  assert.equal(project({ model: chain(luna, minimax), models: allow(primary, luna, minimax) }).global_model_chain_ok, true);
  // openrouter only in a per-agent override
  assert.equal(project({ model: chain(luna), models: allow(primary, luna) }, [{ id: 'main', model: chain(luna, openrouter) }]).global_model_chain_ok, false);
  // openrouter only in the allowlist
  assert.equal(project({ model: chain(luna), models: allow(primary, luna, openrouter) }).global_model_chain_ok, false);
  assert.equal(project({ model: { primary: 'openai/gpt-6.1-terra', fallbacks: [luna] }, models: allow('openai/gpt-6.1-terra', luna) }).global_model_chain_ok, false);
  assert.equal(project({ model: { primary: 'openai/gpt-5.6-luna', fallbacks: [luna] }, models: allow(primary, luna) }).global_model_chain_ok, false);
  assert.equal(project({ model: chain(luna), models: allow(primary) }).global_model_chain_ok, false);
  assert.equal(project(undefined).global_model_chain_ok, null);
});

test('OpenAI usage reports the highest window across all openai entries and warns at 80 percent', () => {
  const usage = windows => projectSnapshot({ usage: { providers: [
    { provider: 'other', windows: [{ usedPercent: 99 }] }, { provider: 'openai', windows }] } });
  assert.equal(usage([{ usedPercent: 12.4 }, { usedPercent: 79.4 }]).openai_usage_percent, 79);
  assert.equal(usage([{ usedPercent: 79.4 }]).openai_usage_ok, true);
  assert.equal(usage([{ usedPercent: 10 }, { usedPercent: 80 }]).openai_usage_ok, false);
  assert.equal(usage([]).openai_usage_ok, null);
  assert.equal(usage([{ usedPercent: 'high' }]).openai_usage_percent, null);
  assert.equal(projectSnapshot({}).openai_usage_ok, null);

  const multi = projectSnapshot({ usage: { providers: [
    { provider: 'openai', windows: [{ usedPercent: 25 }] },
    { provider: 'openai', windows: [{ usedPercent: 84.2 }] },
  ] } });
  assert.equal(multi.openai_usage_percent, 84);
  assert.equal(multi.openai_usage_ok, false);

  const multiWithMalformed = projectSnapshot({ usage: { providers: [
    { provider: 'openai', windows: [{ usedPercent: 25 }] },
    { provider: 'openai', windows: [] },
  ] } });
  assert.equal(multiWithMalformed.openai_usage_percent, null);
  assert.equal(multiWithMalformed.openai_usage_ok, null);

  const multiMalformedWithBreach = projectSnapshot({ usage: { providers: [
    { provider: 'openai', windows: [{ usedPercent: 91 }] },
    { provider: 'openai', windows: [] },
  ] } });
  assert.equal(multiMalformedWithBreach.openai_usage_percent, 91);
  assert.equal(multiMalformedWithBreach.openai_usage_ok, false);
});

test('OpenAI sign-in days left is the soonest across all openai entries or unknown', () => {
  const day = 24 * 60 * 60 * 1000;
  const auth = remainingMs => projectSnapshot({ authStatus: { providers: [{ provider: 'openai', expiry: { remainingMs } }] } });
  assert.equal(auth(8.5 * day).openai_auth_days_left, 8);
  assert.equal(auth(-5).openai_auth_days_left, 0);
  assert.equal(auth('soon').openai_auth_days_left, null);
  const multi = projectSnapshot({ authStatus: { providers: [
    { provider: 'openai', status: 'ok', expiry: { remainingMs: 10 * day } },
    { provider: 'openai', status: 'ok', expiry: { remainingMs: 2.5 * day } },
  ] } });
  assert.equal(multi.openai_auth_days_left, 2);
});

test('iPhone node is an observation: connected, offline with hours, or unknown', () => {
  const now = 10 * 3600000;
  const snap = nodes => projectSnapshot({ nodes: { nodes } }, {}, now);
  const phone = extra => ({ deviceFamily: 'iPhone', paired: true, ...extra });
  assert.equal(snap([phone({ connected: true })]).iphone_node, true);
  const off = snap([phone({ connected: false, lastSeenAtMs: now - 3 * 3600000 })]);
  assert.equal(off.iphone_node, false);
  assert.equal(off.iphone_last_seen_hours, 3);
  assert.equal(snap([phone({ connected: false })]).iphone_last_seen_hours, null);
  assert.equal(snap([]).iphone_node, null);
  assert.equal(snap([phone({})]).iphone_node, null);
  assert.equal(snap([{ deviceFamily: 'iPhone', paired: false, connected: true }]).iphone_node, null);
});

test('OpenAI sign-in check warns within 3 days of expiry across all openai entries', () => {
  const day = 24 * 60 * 60 * 1000;
  const status = (s, ms) => ({ providers: [{ provider: 'openai', status: s, expiry: { remainingMs: ms } }] });
  const auth = authStatus => projectSnapshot({ authStatus }).openai_auth_ok;
  assert.equal(auth(status('ok', 10 * day)), true);
  assert.equal(auth(status('ok', 2 * day)), false);
  assert.equal(auth(status('expired', 10 * day)), false);
  assert.equal(auth({ providers: [] }), false);
  assert.equal(auth(status('ok', undefined)), null);
  assert.equal(auth(undefined), null);
  assert.equal(auth({ providers: [
    { provider: 'openai', status: 'ok', expiry: { remainingMs: 10 * day } },
    { provider: 'openai', status: 'expired', expiry: { remainingMs: 10 * day } },
  ] }), false);
  assert.equal(auth({ providers: [
    { provider: 'openai', status: 'ok', expiry: { remainingMs: 10 * day } },
    { provider: 'openai', status: 'ok', expiry: { remainingMs: 1 * day } },
  ] }), false);
  assert.equal(auth({ providers: [
    { provider: 'openai', status: 'ok', expiry: { remainingMs: 10 * day } },
    { provider: 'openai', status: 'ok', expiry: { remainingMs: NaN } },
  ] }), null);
});

test('projects only fixed health metadata, never configuration secrets or skill text', () => {
  const result = projectSnapshot({
    health: { ok: true },
    config: { config: { plugins: { entries: { 'openclaw-supermemory': {
      enabled: true, config: { apiKey: 'PRIVATE_FIXTURE', autoRecall: false, autoCapture: false, namespace: 'openclaw_josh', baseUrl: 'http://127.0.0.1:9' }
    } } } } },
    plugins: { plugins: [{ id: 'openclaw-supermemory', enabled: true, runtime: { state: 'active' }, version: '2.1.19' }] },
    skills: { skills: [{ eligible: true, description: 'PRIVATE_FIXTURE' }] },
    recall: { ok: true, output: { details: { memories: [{ content: 'Cedar4827 violet sprockets PRIVATE_FIXTURE' }] } } }
  });
  assert.equal(result.gateway_ok, true);
  assert.equal(result.supermemory_active, true);
  assert.equal(result.supermemory_raw_auto_capture, false);
  assert.equal(result.supermemory_auto_capture, null);
  assert.equal(result.supermemory_legacy_config_key, false);
  assert.equal(result.supermemory_base_url_dead, true);
  assert.equal(result.eligible_skills, 1);
  assert.equal(result.supermemory_recall_ok, true);
  assert.doesNotMatch(JSON.stringify(result), /PRIVATE_FIXTURE|apiKey|description/);
});

test('supermemory config telemetry flags legacy containerTag, empty namespace, non-dead baseUrl, and raw autoCapture:true', () => {
  const now = Date.parse('2026-12-27T12:00:00.000Z');
  const estate = (extra = {}) => ({
    file: { content: JSON.stringify({ ts: new Date(now - 60000).toISOString(), guard: { ...GUARD_EXPECTED }, ...extra }) },
  });
  const snap = (smCfg, estExtra = {}) => projectSnapshot({
    config: { config: { plugins: { entries: { 'openclaw-supermemory': { enabled: true, config: smCfg } } } } },
    estate: estate(estExtra),
  }, {}, now);

  const healthy = snap(
    { namespace: 'openclaw_josh', baseUrl: 'http://127.0.0.1:9', autoCapture: false },
    { supermemoryGuardOk: true, effectiveAutoCapture: true },
  );
  assert.equal(healthy.supermemory_legacy_config_key, false);
  assert.equal(healthy.supermemory_base_url_dead, true);
  assert.equal(healthy.supermemory_guard_ok, true);
  assert.equal(healthy.supermemory_raw_auto_capture, false);
  assert.equal(healthy.supermemory_auto_capture, true);

  const legacyTag = snap({ containerTag: 'openclaw_josh', baseUrl: 'http://127.0.0.1:9', autoCapture: false });
  assert.equal(legacyTag.supermemory_legacy_config_key, true);

  const bothKeys = snap({ namespace: 'openclaw_josh', containerTag: 'openclaw_josh', baseUrl: 'http://127.0.0.1:9', autoCapture: false });
  assert.equal(bothKeys.supermemory_legacy_config_key, true);

  const emptyNs = snap({ namespace: '', baseUrl: 'http://127.0.0.1:9', autoCapture: false });
  assert.equal(emptyNs.supermemory_legacy_config_key, true);

  const liveUrl = snap(
    { namespace: 'openclaw_josh', baseUrl: 'https://api.supermemory.ai', autoCapture: true },
    { supermemoryGuardOk: true },
  );
  assert.equal(liveUrl.supermemory_base_url_dead, false);
  assert.equal(liveUrl.supermemory_guard_ok, false);
  assert.equal(liveUrl.supermemory_raw_auto_capture, true);

  const missingUrl = snap({ namespace: 'openclaw_josh', autoCapture: false }, { supermemoryGuardOk: true });
  assert.equal(missingUrl.supermemory_base_url_dead, false);
  assert.equal(missingUrl.supermemory_guard_ok, false);

  const switchDisabled = snap(
    { namespace: 'openclaw_josh', baseUrl: 'http://127.0.0.1:9', autoCapture: false },
    { supermemoryGuardOk: true, filterSwitches: { memory_auto_capture: false } },
  );
  assert.equal(switchDisabled.supermemory_auto_capture, false);
});

test('unavailable responses stay unknown; disabled and empty stay observable', () => {
  assert.equal(projectSnapshot({}).supermemory_active, null);
  assert.equal(projectSnapshot({ plugins: { plugins: [] } }).supermemory_active, false);
  assert.equal(projectSnapshot({ skills: { skills: [] } }).eligible_skills, 0);
  assert.equal(projectSnapshot({}).eligible_skills, null);
});

test('retrieval recognises the existing marker without depending on sentence layout', () => {
  assert.equal(projectSnapshot({ recall: { ok: true, output: { details: { memories: [
    { content: 'Canary Cedar4827 has phrase violet sprockets.' }
  ] } } } }).supermemory_recall_ok, true);
});

test('malformed hosted envelopes remain unknown without discarding valid results', () => {
  const project = (plugins, skills, memories) => projectSnapshot({
    health: { ok: true }, plugins, skills, recall: { ok: true, output: { details: { memories } } },
  });
  const malformed = project({ plugins: {} }, { skills: [null] }, {});
  assert.equal(malformed.gateway_ok, true);
  assert.equal(malformed.supermemory_active, null);
  assert.equal(malformed.eligible_skills, null);
  assert.equal(malformed.supermemory_recall_ok, null);

  const empty = project({ plugins: [] }, { skills: [] }, []);
  assert.equal(empty.supermemory_active, false);
  assert.equal(empty.eligible_skills, 0);
  assert.equal(empty.supermemory_recall_ok, false);

  const malformedEntries = project({ plugins: [null] }, { skills: [{ eligible: 'true' }] }, [null]);
  assert.equal(malformedEntries.supermemory_active, null);
  assert.equal(malformedEntries.eligible_skills, null);
  assert.equal(malformedEntries.supermemory_recall_ok, null);
  assert.equal(projectSnapshot({ recall: { ok: false } }).supermemory_recall_ok, false);
});

test('projects exact paired node connectivity and keeps absent or ambiguous evidence unknown', () => {
  const ids = { native: 'a'.repeat(64), browser: 'b'.repeat(64) };
  const native = { nodeId: ids.native, paired: true, connected: true, caps: ['system'], displayName: 'PRIVATE_NODE' };
  const browser = { nodeId: ids.browser, paired: true, connected: false, caps: ['browser'] };
  const project = nodes => projectSnapshot({ nodes: { nodes } }, ids);
  assert.equal(project([native, browser]).native_node, true);
  assert.equal(project([native, browser]).browser_node, false);
  assert.equal(project([native]).browser_node, null);
  assert.equal(project([native, { ...native, connected: false }]).native_node, null);
  assert.equal(project([{ ...native, connected: 'true' }]).native_node, null);
  assert.equal(project([{ ...native, caps: ['browser'] }]).native_node, true);
  assert.equal(project([{ ...native, paired: false }]).native_node, null);
  assert.equal(projectSnapshot({ nodes: [] }, ids).native_node, null);
  assert.doesNotMatch(JSON.stringify(project([native, browser])), /PRIVATE_NODE|nodeId|displayName/);
});

test('reports a connected Tray waiting for command approval without attributing a device action', () => {
  const ids = { native: 'a'.repeat(64) };
  const tray = { nodeId: ids.native, paired: true, connected: true, caps: [], commands: [], approvalState: 'pending-approval' };
  const result = projectSnapshot({ nodes: { nodes: [tray] } }, ids);
  assert.equal(result.native_node, true);
  assert.equal(result.native_command_approval, 'pending-approval');
  assert.equal(result.native_device_dispatch, null);
  assert.equal(projectSnapshot({ nodes: { nodes: [] } }, ids).native_command_approval, null);
});

test('connected Windows nodes do not mask a broken command, missing receipt, or wrong browser pin', () => {
  const ids = { native: 'a'.repeat(64), browser: 'b'.repeat(64) };
  const nodes = { nodes: [
    { nodeId: ids.native, paired: true, connected: true, caps: ['system'], commands: ['device.info'] },
    { nodeId: ids.browser, paired: true, connected: true, caps: ['browser'], commands: ['browser.proxy', 'system.run.prepare'] },
  ] };
  const config = { config: { gateway: { nodes: { browser: { mode: 'off', node: ids.native } } } } };
  const browser = { ok: false };
  const device = { ok: true, payload: { systemName: 'Windows', deviceName: 'PRIVATE_DEVICE' } };
  const before = projectSnapshot({ nodes, config, browser, device }, ids);
  assert.equal(before.native_node, true);
  assert.equal(before.native_command_approval, null);
  assert.equal(before.browser_node, true);
  assert.equal(before.native_device_dispatch, true);
  assert.equal(before.pc_shell_prepare, null);
  assert.equal(before.pc_browser_dispatch, false);
  assert.equal(before.pc_browser_route, false);
  assert.equal(before.pc_expanded_commands, false);
  assert.doesNotMatch(JSON.stringify(before), /PRIVATE_DEVICE/);
  nodes.nodes[1].commands = ['mcp.tools.call.v1', 'computer.act', 'screen.snapshot', 'system.run', 'system.run.prepare', 'browser.proxy'];
  config.config.gateway.nodes.browser = { mode: 'auto', node: ids.browser };
  const shell = { ok: true, payload: { plan: { argv: ['C:\\Windows\\System32\\cmd.exe', '/d', '/c', 'echo OPENCLAW_NODE_AUDIT'] } } };
  const goodBrowser = { ok: true, payload: { result: { profiles: [{ name: 'openclaw' }] } } };
  const after = projectSnapshot({ nodes, config, browser: goodBrowser, device, shell }, ids);
  assert.equal(after.pc_browser_route, true);
  assert.equal(after.pc_browser_dispatch, true);
  assert.equal(after.pc_shell_prepare, true);
  assert.equal(after.pc_expanded_commands, true);
  shell.payload.plan.argv[3] = 'echo DIFFERENT_COMMAND';
  assert.equal(projectSnapshot({ nodes, shell }, ids).pc_shell_prepare, false);
  nodes.nodes[1].commands = [];
  assert.equal(projectSnapshot({ nodes, browser: goodBrowser }, ids).pc_browser_dispatch, false);
});


test('chat success requires owned session cleanup for overall success', async () => {
  const fixture = await isolatedCollector();
  for (const cleanupFails of [true, false]) {
    const sdk = `export class GatewayClient {
      constructor(options) { this.options = options; }
      start() { this.options.onHelloOk(); }
      async stopAndWait() {}
      async request(method, payload) {
        if (method === 'chat.send') {
          setTimeout(() => this.options.onEvent({ event: 'chat', payload: {
            sessionKey: payload.sessionKey, runId: payload.idempotencyKey,
            state: 'final', message: 'E2E_PROBE_OK'
          } }), 0);
          return { runId: payload.idempotencyKey };
        }
        if (method === 'sessions.delete') {
          if (${cleanupFails}) throw new Error('SYNTHETIC_CLEANUP_FAILURE');
        }
        return {};
      }
    }`;
    const isolated = fixture.replace(/import\(pathToFileURL\(\x60[^\x60]+\x60\)\.href\)/g,
      `import(${JSON.stringify(moduleUrl(sdk))})`);
    assert.notEqual(isolated, fixture);
    const { runE2eChatProbe } = await import(moduleUrl(isolated));
    const result = await runE2eChatProbe();
    assert.equal(result.ok, !cleanupFails);
    assert.equal(result.functionalOk, true);
    assert.equal(result.cleanupOk, !cleanupFails);
    assert.equal(result.cleanupSessionKey, `agent:main:e2e-probe-${result.runIdPrefix}`);
    assert.doesNotMatch(JSON.stringify(result), /SYNTHETIC_CLEANUP_FAILURE/);
    const cliFixture = isolated.replace(
      'if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href)',
      'if (true)').replace('const argv = process.argv.slice(2);', "const argv = ['--e2e-chat'];");
    assert.notEqual(cliFixture, isolated);
    const cli = runCliFixture(cliFixture);
    assert.equal(cli.status, cleanupFails ? 1 : 0);
    const output = JSON.parse(cli.stdout);
    assert.equal(output.functionalOk, true);
    assert.equal(output.cleanupOk, !cleanupFails);
    assert.equal(output.ok, !cleanupFails);
  }
});

test('extractSharedCoreSha256 normalizes line endings and flags empty, missing, duplicate, or orphan blocks', () => {
  const begin = '<!-- BEGIN:josh-hermes-shared-core -->';
  const annotated = '<!-- BEGIN:josh-hermes-shared-core (source: canonical) -->';
  const end = '<!-- END:josh-hermes-shared-core -->';
  const body = '# Rules\nline two\n';
  const expected = crypto.createHash('sha256').update(body, 'utf8').digest('hex');
  const wrap = (b = body, s = begin, e = end) => `${s}\n${b}${e}\n`;

  assert.deepEqual(extractSharedCoreSha256(`Header\n${wrap()}Footer\n`), { sha256: expected, multiple_blocks: false });
  assert.deepEqual(
    extractSharedCoreSha256(`Header\n${wrap(`${body}\n\n`, annotated)}Footer\n`.replace(/\n/g, '\r\n')),
    { sha256: expected, multiple_blocks: false }
  );
  assert.deepEqual(extractSharedCoreSha256(wrap().replace(/\n$/, '')), { sha256: expected, multiple_blocks: false });

  for (const input of [null, undefined, 123, '', 'no markers', wrap('\n'), wrap(' \t\n'), `${end}\n${begin}\n`, `${begin}\n${body}`]) {
    assert.deepEqual(extractSharedCoreSha256(input), { sha256: null, multiple_blocks: false });
  }
  for (const input of [`${wrap()}${wrap()}`, `${begin}\n${wrap()}`, `${wrap()}${end}\n`, `${begin}\n${begin}\n`, `${end}\n${end}\n`, `${wrap()}inline ${begin}\n`]) {
    assert.deepEqual(extractSharedCoreSha256(input), { sha256: null, multiple_blocks: true });
  }
});

test('readHostedRulesSha returns normalized SOUL.md hash, flags duplicate blocks, and handles SDK import failure', async () => {
  const fixture = await isolatedCollector();
  const missingSdkFixture = fixture.replace(
    "const ROOT = 'C:/Users/joshs/Tools/OpenClaw';",
    "const ROOT = 'C:/OPENCLAW_SDK_TEST_MISSING_89B22C';"
  );
  const { readHostedRulesSha: readMissing } = await import(moduleUrl(missingSdkFixture));
  const missingRes = await readMissing();
  assert.equal(missingRes.ok, false);
  assert.equal(missingRes.sha256, null);
  assert.equal(missingRes.multiple_blocks, false);
  assert.equal(missingRes.error, 'sdk_import_failed');

  const body = 'Shared rules\n';
  const expected = crypto.createHash('sha256').update(body, 'utf8').digest('hex');
  const validContent = `Header\n<!-- BEGIN:josh-hermes-shared-core -->\n${body}<!-- END:josh-hermes-shared-core -->\n`;
  const duplicateContent = `${validContent}${validContent}`;

  for (const [label, content, expectOk, expectMulti, expectSha, expectError] of [
    ['valid', validContent, true, false, expected, undefined],
    ['duplicate', duplicateContent, false, true, null, undefined],
    ['RPC rejected', null, false, false, null, 'rules_read_failed'],
  ]) {
    const sdk = `export class GatewayClient {
      constructor(options) { this.options = options; }
      start() { this.options.onHelloOk(); }
      async stopAndWait() {}
      async request(method, params) {
        if (method === 'agents.files.get' && params?.agentId === 'main' &&
            params?.name === 'SOUL.md' && Object.keys(params).length === 2) {
          if (${content === null}) throw new Error('SYNTHETIC_PRIVATE_RPC_FAILURE');
          return {
            agentId: 'main', workspace: '/data/.openclaw/workspace',
            file: { name: 'SOUL.md', path: '/data/.openclaw/workspace/SOUL.md', missing: false,
              content: ${JSON.stringify(content)}, hash: ${JSON.stringify(content && crypto.createHash('sha256').update(content).digest('hex'))},
              updatedAtMs: 1795800000000 },
          };
        }
        throw new Error();
      }
    }`;
    const isolated = fixture.replace(/import\(pathToFileURL\(\x60[^\x60]+\x60\)\.href\)/g,
      `import(${JSON.stringify(moduleUrl(sdk))})`);
    assert.notEqual(isolated, fixture, label);
    const { readHostedRulesSha } = await import(moduleUrl(isolated));
    const res = await readHostedRulesSha();
    assert.equal(res.ok, expectOk, label);
    assert.equal(res.multiple_blocks, expectMulti, label);
    assert.equal(res.sha256, expectSha, label);
    assert.equal(res.updated_at_ms, content === null ? null : 1795800000000, label);
    assert.equal(res.error, expectError, label);
    assert.doesNotMatch(JSON.stringify(res), /Shared rules|SYNTHETIC_PRIVATE_RPC_FAILURE/, label);

    const cliFixture = isolated.replace(
      'if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href)',
      'if (true)').replace('const argv = process.argv.slice(2);', "const argv = ['--rules-sha'];");
    const cli = runCliFixture(cliFixture);
    assert.equal(cli.status, expectOk ? 0 : 1, label);
    assert.equal(cli.stderr, '', label);
    assert.deepEqual(JSON.parse(cli.stdout), res, label);
  }
});

test('readHostedRulesSha distinguishes identity setup and connection failures without leaking details', async () => {
  const fixture = await isolatedCollector();
  const identityFailure = fixture.replace('function existingIdentityOptions() { return {}; }',
    'function existingIdentityOptions() { throw new Error(); }');
  const { readHostedRulesSha: readWithoutIdentity } = await import(moduleUrl(identityFailure));
  assert.equal((await readWithoutIdentity()).error, 'gateway_setup_failed');

  const sdk = `export class GatewayClient {
    constructor(options) { this.options = options; }
    start() { this.options.onConnectError({ code: 'SYNTHETIC_PRIVATE_CONNECT_FAILURE' }); }
    async stopAndWait() {}
  }`;
  const connectFailure = fixture.replace(/import\(pathToFileURL\(\x60[^\x60]+\x60\)\.href\)/g,
    `import(${JSON.stringify(moduleUrl(sdk))})`);
  const { readHostedRulesSha: readWithoutConnection } = await import(moduleUrl(connectFailure));
  assert.deepEqual(await readWithoutConnection(), {
    ok: false, sha256: null, multiple_blocks: false, updated_at_ms: null, error: 'gateway_connect_failed',
  });
});

test('collectHosted folds --include-node-health into one session and handles empty namespace fallback', async () => {
  const fixture = await isolatedCollector();
  const browser = 'b'.repeat(64);
  const native = 'a'.repeat(64);
  const sdk = `export class GatewayClient {
    constructor(options) { this.options = options; }
    start() { this.options.onHelloOk(); }
    async stopAndWait() {}
    async request(method, params) {
      if (method === 'health') return { ok: true };
      if (method === 'config.get') return { config: { plugins: { entries: {
        'openclaw-supermemory': { config: { namespace: '', containerTag: 'openclaw_josh', baseUrl: 'http://127.0.0.1:9', autoCapture: false } }
      } } } };
      if (method === 'node.list') return { nodes: [{ nodeId: '${browser}', paired: true, connected: true, caps: ['browser'], commands: ['system.run'] }] };
      if (method === 'node.invoke' && params?.command === 'system.run') {
        return { ok: true, payload: { exitCode: 0, success: true, timedOut: false, stdout: 'OPENCLAW_HEALTH_OK\\n' } };
      }
      if (method === 'tools.invoke') {
        return { ok: true, output: { details: { memories: [{ content: 'Cedar4827 violet sprockets' }] } } };
      }
      if (method === 'agents.workspace.get' && params?.path === 'state/estate-status.json') {
        return { file: { content: JSON.stringify({ ts: new Date().toISOString(), supermemoryGuardOk: true, effectiveAutoCapture: true }) } };
      }
      return {};
    }
  }`;
  const isolated = fixture.replace(/import\(pathToFileURL\(\x60[^\x60]+\x60\)\.href\)/g,
    `import(${JSON.stringify(moduleUrl(sdk))})`);
  const { collectHosted } = await import(moduleUrl(isolated));
  const res = await collectHosted({ native, browser }, { includeNodeHealth: true });
  assert.equal(res.gateway_ok, true);
  assert.equal(res.local_execution, true);
  assert.equal(res.supermemory_recall_ok, true);
  assert.equal(res.supermemory_legacy_config_key, true);
  assert.equal(res.supermemory_base_url_dead, true);
  assert.equal(res.supermemory_guard_ok, true);
  assert.equal(res.supermemory_auto_capture, true);
});

test('hostedMemory & hostedEstate project memory, disk, guard, future ts, missing fields, and offsite accurately', () => {
  const GIB = 1073741824;
  const now = Date.parse('2026-12-01T12:00:00.000Z');
  const memory = {
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        max: 4 * GIB,
        current: 2 * GIB,
        used: 1.5 * GIB,
        swap: 0,
        gatewayRss: 256 * 1048576,
        diskUsedPercent: 42,
        diskAvailBytes: 12.4 * GIB,
      }),
    },
  };
  const estate = {
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        guard: { ...GUARD_EXPECTED },
        offsiteLastAt: new Date(now - 2 * 864e5).toISOString(),
      }),
    },
  };
  const config = {
    config: {
      plugins: {
        entries: {
          'josh-estop-guard': { enabled: true },
          'vital-path-guard': { enabled: true },
          'shared-guard': { enabled: true },
        },
      },
    },
  };

  const okSnap = projectSnapshot({ memory, estate, config }, {}, now);
  assert.equal(okSnap.hosted_memory_ok, true);
  assert.equal(okSnap.hosted_disk_ok, true);
  assert.equal(okSnap.hosted_guard_ok, true);
  assert.equal(okSnap.hosted_required_guards_ok, true);
  assert.deepEqual(okSnap.hosted_required_guards_missing, []);
  assert.deepEqual(okSnap.hosted_guard_drift, []);
  assert.equal(okSnap.hosted_offsite_ok, true);

  // Missing josh-estop-guard or vital-path-guard fails hosted_guard_ok even when shared-guard matches.
  const partialConfig = { config: { plugins: { entries: { 'shared-guard': { enabled: true } } } } };
  const partialSnap = projectSnapshot({ memory, estate, config: partialConfig }, {}, now);
  assert.equal(partialSnap.hosted_guard_ok, false);
  assert.equal(partialSnap.hosted_required_guards_ok, false);
  assert.deepEqual(partialSnap.hosted_required_guards_missing, ['josh-estop-guard', 'vital-path-guard']);

  // Never fall back to m.current or treat missing m.swap as passing.
  const currentOnly = hostedMemory({
    file: { content: JSON.stringify({ ts: new Date(now - 60000).toISOString(), max: 4 * GIB, current: 1 * GIB, swap: 0 }) },
  }, now);
  assert.equal(currentOnly.ok, null);
  assert.equal(currentOnly.percent, null);
  const missingSwap = hostedMemory({
    file: { content: JSON.stringify({ ts: new Date(now - 60000).toISOString(), max: 4 * GIB, used: 1 * GIB }) },
  }, now);
  assert.equal(missingSwap.ok, null);
  const missingUsedHighSwap = hostedMemory({
    file: { content: JSON.stringify({ ts: new Date(now - 60000).toISOString(), max: 4 * GIB, swap: 1.5 * GIB }) },
  }, now);
  assert.equal(missingUsedHighSwap.ok, false);

  // Reject future timestamps (> now + 5m) in both hostedMemory and hostedEstate.
  const futureMem = hostedMemory({
    file: { content: JSON.stringify({ ts: new Date(now + 6 * 60000).toISOString(), max: 4 * GIB, used: 1 * GIB, swap: 0 }) },
  }, now);
  assert.equal(futureMem.ok, null);
  assert.equal(futureMem.stale, true);
  const futureEst = hostedEstate({
    file: { content: JSON.stringify({ ts: new Date(now + 6 * 60000).toISOString(), guard: { ...GUARD_EXPECTED } }) },
  }, config, now);
  assert.equal(futureEst.guardOk, null);
  assert.equal(futureEst.offsiteOk, null);
  assert.equal(futureEst.stale, true);

  const badEstate = {
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        guard: { ...GUARD_EXPECTED, 'index.mjs': '0'.repeat(64) },
        offsiteLastAt: new Date(now - 9 * 864e5).toISOString(),
      }),
    },
  };
  const badMem = {
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        max: 4 * GIB,
        current: 3.6 * GIB,
        used: 3.5 * GIB,
        swap: 1.2 * GIB,
        diskUsedPercent: 86,
        diskAvailBytes: 2.5 * GIB,
      }),
    },
  };
  const badSnap = projectSnapshot({ memory: badMem, estate: badEstate, config }, {}, now);
  assert.equal(badSnap.hosted_memory_ok, false);
  assert.equal(badSnap.hosted_disk_ok, false);
  assert.equal(badSnap.hosted_guard_ok, false);
  assert.deepEqual(badSnap.hosted_guard_drift, ['index.mjs']);
  assert.equal(badSnap.hosted_offsite_ok, false);

  const staleMem = hostedMemory({ file: { content: JSON.stringify({ ts: new Date(now - 46 * 60000).toISOString(), max: 100, current: 10 }) } }, now);
  assert.equal(staleMem.ok, null);
  const staleEst = hostedEstate({ file: { content: JSON.stringify({ ts: new Date(now - 46 * 60000).toISOString() }) } }, config, now);
  assert.equal(staleEst.guardOk, null);
  assert.equal(staleEst.offsiteOk, null);

  const missingTs = hostedMemory({ file: { content: JSON.stringify({ max: 100, current: 10 }) } }, now);
  assert.equal(missingTs.ok, null);
  const badTs = hostedMemory({ file: { content: JSON.stringify({ ts: 'not-a-date', max: 100, current: 10 }) } }, now);
  assert.equal(badTs.ok, null);
  const missingEstateTs = hostedEstate({ file: { content: JSON.stringify({ guard: { ...GUARD_EXPECTED } }) } }, config, now);
  assert.equal(missingEstateTs.guardOk, null);
  assert.equal(missingEstateTs.offsiteOk, null);

  // Thresholds must use raw values; rounding is display-only.
  const nearMem = hostedMemory({
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        max: 1000,
        current: 846,
        used: 846,
        swap: 0.95 * GIB,
        diskUsedPercent: 84.6,
        diskAvailBytes: 2.95 * GIB,
      }),
    },
  }, now);
  assert.equal(nearMem.ok, true);
  assert.equal(nearMem.percent, 85);
  assert.equal(nearMem.swapGb, 1);
  assert.equal(nearMem.diskOk, false);
  assert.equal(nearMem.diskAvailGb, 3);

  const almostWeek = hostedEstate({
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        guard: { ...GUARD_EXPECTED },
        offsiteLastAt: new Date(now - 7.96 * 864e5).toISOString(),
      }),
    },
  }, config, now);
  assert.equal(almostWeek.offsiteOk, true);
  assert.equal(almostWeek.offsiteDays, 8);

  const invalidOffsite = hostedEstate({
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        guard: { ...GUARD_EXPECTED },
        offsiteLastAt: 'not-a-date',
      }),
    },
  }, config, now);
  assert.equal(invalidOffsite.offsiteOk, null);
  const futureOffsite = hostedEstate({
    file: {
      content: JSON.stringify({
        ts: new Date(now - 5 * 60000).toISOString(),
        guard: { ...GUARD_EXPECTED },
        offsiteLastAt: new Date(now + 864e5).toISOString(),
      }),
    },
  }, config, now);
  assert.equal(futureOffsite.offsiteOk, null);
});
