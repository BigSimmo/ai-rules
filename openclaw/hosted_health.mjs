// Fixed read-only metadata queries using the existing native operator identity.
import fs from 'node:fs';
import crypto from 'node:crypto';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const TRAY = 'C:/Users/joshs/AppData/Local/Packages/OpenClawFoundation.OpenClaw_rfcbke2p71se2/LocalCache/Roaming/OpenClawTray';
const ROOT = 'C:/Users/joshs/Tools/OpenClaw';
const CMD = 'C:\\Windows\\System32\\cmd.exe';
const COMMAND = [CMD, '/d', '/c', 'echo OPENCLAW_NODE_AUDIT'];
const HEALTH_EXEC_COMMAND = [CMD, '/d', '/s', '/c', 'echo OPENCLAW_HEALTH_OK'];
const REQUIRED_BROWSER_COMMANDS = [
  'mcp.tools.call.v1',
  'computer.act',
  'screen.snapshot',
  'system.run',
  'browser.proxy',
];

function pairedNode(result, nodeId, capability) {
  if (!nodeId || !Array.isArray(result?.nodes)) return null;
  const matches = result.nodes.filter(node => node?.nodeId === nodeId);
  if (matches.length !== 1) return null;
  const [node] = matches;
  if (node.paired !== true || typeof node.connected !== 'boolean') return null;
  if (capability && (!Array.isArray(node.caps) ||
      !node.caps.every(cap => typeof cap === 'string') || !node.caps.includes(capability))) return null;
  return node;
}

function dispatch(node, command, receipt, verify) {
  if (!node) return null;
  if (!node.connected) return false;
  if (!Array.isArray(node.commands) || !node.commands.every(c => typeof c === 'string')) return null;
  if (!node.commands.includes(command) || receipt?.ok === false) return false;
  return receipt?.ok === true ? verify(receipt.payload) : null;
}

function expandedCommandsOk(node) {
  if (!node) return null;
  if (!node.connected) return false;
  if (!Array.isArray(node.commands) || !node.commands.every(c => typeof c === 'string')) return null;
  return REQUIRED_BROWSER_COMMANDS.every(cmd => node.commands.includes(cmd));
}

function supermemoryActive(plugins) {
  const list = plugins?.plugins;
  if (!Array.isArray(list) || !list.every(plugin => typeof plugin?.id === 'string')) return null;
  const matches = list.filter(plugin => plugin.id === 'openclaw-supermemory');
  if (matches.length === 0) return false;
  if (matches.length !== 1) return null;
  const [plugin] = matches;
  if (plugin.enabled === false) return false;
  return plugin.enabled === true && typeof plugin.runtime?.state === 'string'
    ? plugin.runtime.state === 'active' : null;
}

function supermemoryRecallOk(recall) {
  if (recall?.ok === false) return false;
  const memories = recall?.output?.details?.memories;
  if (recall?.ok !== true || !Array.isArray(memories) ||
      !memories.every(memory => typeof memory?.content === 'string')) return null;
  return memories.some(memory => memory.content.includes('Cedar4827') && memory.content.includes('violet sprockets'));
}

// Josh D12 (21 Nov 2026, replaces the 20 Nov OpenRouter decision): no OpenRouter anywhere;
// MiniMax is the only paid fallback allowed. Required: terra, then luna, then optional minimax/* only.
const PAID_ALLOWED = /^minimax\//i;
function chainOk(model) {
  if (typeof model === 'string') return false; // A primary alone cannot match the ordered chain.
  if (typeof model?.primary !== 'string') return null;
  if (model.fallbacks !== undefined && (!Array.isArray(model.fallbacks) ||
      !model.fallbacks.every(fallback => typeof fallback === 'string'))) return null;
  const fallbacks = model.fallbacks ?? [];
  if (model.primary !== 'openai/gpt-6.1-terra' || fallbacks[0] !== 'openai/gpt-6-luna') return false;
  return fallbacks.slice(1).every(id => PAID_ALLOWED.test(id));
}
function globalModelChainOk(agents) {
  const defaults = agents?.defaults;
  const first = chainOk(defaults?.model);
  if (first !== true) return first;
  const models = defaults.models;
  if (models === undefined) return false;
  if (!models || typeof models !== 'object' || Array.isArray(models)) return null;
  if (Object.keys(models).some(id => /openrouter/i.test(id))) return false;
  if (![defaults.model.primary, ...defaults.model.fallbacks].every(id => Object.hasOwn(models, id))) return false;
  // Per-agent overrides survive container restarts, so they must obey the same rule.
  for (const entry of Object.values(agents?.entries ?? agents?.list ?? {})) {
    if (entry?.model === undefined) continue;
    if (/openrouter/i.test(JSON.stringify(entry.model))) return false;
  }
  return true;
}

const AUTH_WARN_MS = 3 * 24 * 60 * 60 * 1000;
// OpenAI (ChatGPT/Codex) sign-in: false when not ok or expiring within 3 days; null when unknown.
function openaiAuthOk(authStatus) {
  const providers = authStatus?.providers;
  if (!Array.isArray(providers)) return null;
  const openai = providers.find(p => p?.provider === 'openai');
  if (!openai) return false;
  if (openai.status !== 'ok') return false;
  const remaining = openai.expiry?.remainingMs;
  if (typeof remaining !== 'number') return null;
  return remaining > AUTH_WARN_MS;
}

// Whole days of OpenAI sign-in left (small number only); null when unknown.
function openaiAuthDaysLeft(authStatus) {
  const providers = authStatus?.providers;
  const remaining = Array.isArray(providers)
    ? providers.find(p => p?.provider === 'openai')?.expiry?.remainingMs : undefined;
  return typeof remaining === 'number' && Number.isFinite(remaining)
    ? Math.max(0, Math.floor(remaining / (24 * 60 * 60 * 1000))) : null;
}

// Highest OpenAI usage window as a rounded percentage; null when unknown. Never the account or billing fields.
function openaiUsagePercent(usage) {
  const providers = usage?.providers;
  if (!Array.isArray(providers)) return null;
  const windows = providers.find(p => p?.provider === 'openai')?.windows;
  if (!Array.isArray(windows) || windows.length === 0 ||
      !windows.every(w => typeof w?.usedPercent === 'number' && Number.isFinite(w.usedPercent))) return null;
  return Math.round(Math.max(...windows.map(w => w.usedPercent)));
}

// Paired iPhone node: connection flag and whole hours since last seen. Observation only, never an alert.
function iphoneNode(nodes, now) {
  const phones = Array.isArray(nodes?.nodes)
    ? nodes.nodes.filter(node => node?.deviceFamily === 'iPhone' && node.paired === true) : [];
  if (phones.length === 0 || !phones.every(node => typeof node.connected === 'boolean')) {
    return { connected: null, hours: null };
  }
  if (phones.some(node => node.connected)) return { connected: true, hours: 0 };
  const seen = phones.map(node => node.lastSeenAtMs).filter(ms => typeof ms === 'number' && Number.isFinite(ms));
  return { connected: false,
    hours: seen.length ? Math.max(0, Math.round((now - Math.max(...seen)) / 3600000)) : null };
}

export const USAGE_WARN_PERCENT = 80;

export function projectSnapshot({ health, config, plugins, skills, recall, nodes, device, shell, browser, authStatus, usage }, ids = {}, now = Date.now()) {
  const usagePercent = openaiUsagePercent(usage);
  const iphone = iphoneNode(nodes, now);
  const c = config?.config?.plugins?.entries?.['openclaw-supermemory'];
  const skillList = skills?.skills;
  const tray = pairedNode(nodes, ids.native);
  const native = pairedNode(nodes, ids.native, 'system');
  const helper = pairedNode(nodes, ids.browser, 'browser');
  const route = config?.config?.gateway?.nodes?.browser;
  return {
    gateway_ok: typeof health?.ok === 'boolean' ? health.ok : null,
    global_model_chain_ok: globalModelChainOk(config?.config?.agents),
    openai_auth_ok: openaiAuthOk(authStatus),
    openai_auth_days_left: openaiAuthDaysLeft(authStatus),
    openai_usage_percent: usagePercent,
    openai_usage_ok: usagePercent === null ? null : usagePercent < USAGE_WARN_PERCENT,
    iphone_node: iphone.connected,
    iphone_last_seen_hours: iphone.hours,
    native_node: tray?.connected ?? null,
    native_command_approval: ['approved', 'pending-approval'].includes(tray?.approvalState)
      ? tray.approvalState : null,
    browser_node: helper?.connected ?? null,
    native_device_dispatch: dispatch(native, 'device.info', device,
      payload => typeof payload?.systemName === 'string' && /windows/i.test(payload.systemName)),
    pc_shell_prepare: dispatch(helper, 'system.run.prepare', shell,
      payload => Array.isArray(payload?.plan?.argv) && payload.plan.argv.length === COMMAND.length &&
        payload.plan.argv.every((arg, index) => index === 0
          ? typeof arg === 'string' && arg.toLowerCase() === CMD.toLowerCase() : arg === COMMAND[index])),
    pc_browser_dispatch: dispatch(helper, 'browser.proxy', browser,
      payload => Array.isArray(payload?.result?.profiles) && payload.result.profiles.some(profile => profile?.name === 'openclaw')),
    pc_browser_route: config?.config && ids.browser
      ? ['auto', 'manual'].includes(route?.mode) && route?.node === ids.browser : null,
    pc_expanded_commands: expandedCommandsOk(helper),
    supermemory_active: supermemoryActive(plugins),
    supermemory_auto_recall: typeof c?.config?.autoRecall === 'boolean' ? c.config.autoRecall : null,
    supermemory_auto_capture: typeof c?.config?.autoCapture === 'boolean' ? c.config.autoCapture : null,
    eligible_skills: Array.isArray(skillList) && skillList.every(skill => typeof skill?.eligible === 'boolean')
      ? skillList.filter(skill => skill.eligible).length : null,
    supermemory_recall_ok: supermemoryRecallOk(recall),
  };
}

export function existingIdentityOptions() {
  const read = file => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  const settings = read(`${TRAY}/gateways.json`);
  const gateway = settings.gateways.find(g => g.id === settings.activeId);
  const dir = gateway?.identityDirName || gateway?.id;
  if (gateway?.url !== 'ws://127.0.0.1:18889' || !/^[a-f0-9]{32}$/.test(dir)) throw Error();
  if (read(`${ROOT}/CloudConnection/config.json`).upstream_host !== 'joshsimpson.me') throw Error();
  const identity = read(`${TRAY}/gateways/${dir}/device-key-ed25519.json`);
  if (!identity.DeviceTokenScopes?.includes('operator.admin') || !identity.DeviceToken) throw Error();
  const raw = Buffer.from(identity.PrivateKeyBase64, 'base64');
  const publicRaw = Buffer.from(identity.PublicKeyBase64, 'base64');
  if (raw.length !== 32 || publicRaw.length !== 32) throw Error();
  const key = crypto.createPrivateKey({ key: Buffer.concat([Buffer.from('302e020100300506032b657004220420', 'hex'), raw]), format: 'der', type: 'pkcs8' });
  const pub = crypto.createPublicKey(key);
  if (!pub.export({ format: 'der', type: 'spki' }).subarray(-32).equals(publicRaw) || crypto.createHash('sha256').update(publicRaw).digest('hex') !== identity.DeviceId) throw Error();
  return {
    url: gateway.url, sharedStateMode: 'read-only', clientName: 'cli', clientVersion: '2026.10.9',
    mode: 'cli', platform: 'windows', deviceFamily: 'Windows', role: 'operator',
    scopes: identity.DeviceTokenScopes, deviceToken: identity.DeviceToken,
    deviceIdentity: { deviceId: identity.DeviceId, privateKeyPem: key.export({ format: 'pem', type: 'pkcs8' }).toString(), publicKeyPem: pub.export({ format: 'pem', type: 'spki' }).toString() },
    requestTimeoutMs: 20000, preauthHandshakeTimeoutMs: 20000, connectChallengeTimeoutMs: 20000,
    hostDeps: { logError() {}, logDebug() {} },
  };
}

export async function collectHosted(ids = {}) {
  let client, timer;
  try {
    const options = existingIdentityOptions();
    let GatewayClient;
    try {
      ({ GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href));
    } catch {
      return { ...projectSnapshot({}), collector_error: 'sdk_import_failed' };
    }
    await new Promise((resolve, reject) => {
      client = new GatewayClient({ ...options,
        onHelloOk: resolve,
        onConnectError: error => { if (error.code) reject(Error()); },
      });
      timer = setTimeout(() => reject(Error()), 55000);
      client.start();
    });
    clearTimeout(timer);
    const snapshot = {};
    // Fixed metadata reads; never return raw responses, configuration or memory content.
    const methods = { health: 'health', plugins: 'plugins.list', config: 'config.get', skills: 'skills.status', authStatus: 'models.authStatus', usage: 'usage.status' };
    if (ids.browser || ids.native) methods.nodes = 'node.list';
    await Promise.all(Object.entries(methods).map(async ([key, method]) => {
      try { snapshot[key] = await client.request(method, {}); }
      catch { /* Missing response projects to unknown, never success. */ }
    }));
    const probes = [
      ['shell', ids.browser, 'browser', 'system.run.prepare', { command: COMMAND }],
      ['browser', ids.browser, 'browser', 'browser.proxy', {}],
    ];
    await Promise.all(probes.map(async ([key, nodeId, cap, command, params]) => {
      const node = pairedNode(snapshot.nodes, nodeId, cap);
      if (!node?.connected || !Array.isArray(node.commands) || !node.commands.includes(command)) return;
      try {
        if (key === 'browser') {
          const result = await client.request('browser.request', {
            method: 'GET', path: '/profiles', target: 'node', node: nodeId,
          });
          snapshot[key] = { ok: true, payload: { result } };
        } else {
          snapshot[key] = await client.request('node.invoke', {
            nodeId, command, params, timeoutMs: 8000, idempotencyKey: crypto.randomUUID(),
          });
        }
      } catch (error) {
        if (typeof error?.gatewayCode === 'string') snapshot[key] = { ok: false };
      }
    }));
    // Existing synthetic fixture only, in the verified OpenClaw space. No new save/writer.
    if (snapshot.config?.config?.plugins?.entries?.['openclaw-supermemory']?.config?.containerTag === 'openclaw_josh') {
      try {
        snapshot.recall = await client.request('tools.invoke', { name: 'supermemory_search',
          args: { query: 'Cedar4827 violet sprockets', limit: 3 }, agentId: 'main', idempotencyKey: crypto.randomUUID() });
      } catch { /* No tool result was observed. Keep retrieval unknown. */ }
    }
    return projectSnapshot(snapshot, ids);
  } catch { return projectSnapshot({}); }
  finally { clearTimeout(timer); if (client) await client.stopAndWait().catch(() => {}); }
}

export async function runNodeHealth(nodeId) {
  const result = { browser_node: false, local_execution: false };
  if (!/^[a-f0-9]{64}$/.test(nodeId || '')) return result;
  let client, timer;
  try {
    const options = existingIdentityOptions();
    const { GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href);
    await new Promise((resolve, reject) => {
      client = new GatewayClient({
        ...options,
        onHelloOk: resolve,
        onConnectError: error => { if (error?.code) reject(Error()); },
      });
      timer = setTimeout(() => reject(Error()), 20000);
      client.start();
    });
    clearTimeout(timer);
    const nodes = await client.request('node.list', {});
    const node = pairedNode(nodes, nodeId, 'browser');
    if (!node?.connected) return result;
    result.browser_node = true;
    if (!Array.isArray(node.commands) || !node.commands.includes('system.run')) return result;
    const invoke = await client.request('node.invoke', {
      nodeId,
      command: 'system.run',
      // Lane E 22 Nov 2026: the round trip measured 2-6 s on this PC under load; 10 s gave false failures.
      params: { command: HEALTH_EXEC_COMMAND, timeoutMs: 15000 },
      timeoutMs: 30000,
      idempotencyKey: crypto.randomUUID(),
    });
    const p = invoke?.payload;
    result.local_execution = Boolean(
      invoke?.ok === true && p?.exitCode === 0 && p?.success === true &&
      p?.timedOut === false && typeof p?.stdout === 'string' && p.stdout.trim() === 'OPENCLAW_HEALTH_OK'
    );
    return result;
  } catch {
    return result;
  } finally {
    clearTimeout(timer);
    if (client) await client.stopAndWait().catch(() => {});
  }
}

export async function runE2eChatProbe() {
  const startMs = Date.now();
  const runId = crypto.randomUUID();
  const sessionKey = `agent:main:e2e-probe-${runId.slice(0, 8)}`;
  const result = {
    ok: false,
    functionalOk: false,
    cleanupSessionKey: sessionKey,
    runIdPrefix: runId.slice(0, 8),
    chatState: null,
    markerMatched: false,
    chatEvents: 0,
    agentEvents: 0,
    agentEventsMissingSessionKey: 0,
    unrelatedAgentEventsMissingSessionKey: 0,
    elapsedMs: 0,
    cleanupOk: false,
  };
  let client, connectTimer, runTimer;
  let acceptedRunId = runId;
  let settled = false;
  let resolveDone;
  const donePromise = new Promise(resolve => { resolveDone = resolve; });

  function extractText(msg) {
    if (!msg) return '';
    if (typeof msg === 'string') return msg;
    if (typeof msg.text === 'string') return msg.text;
    if (Array.isArray(msg.content)) {
      return msg.content.filter(c => typeof c?.text === 'string').map(c => c.text).join('');
    }
    return '';
  }

  function finish(state, markerMatched) {
    if (settled) return;
    settled = true;
    result.chatState = state;
    result.markerMatched = Boolean(markerMatched);
    result.functionalOk = state === 'final' && result.markerMatched && result.agentEventsMissingSessionKey === 0;
    resolveDone();
  }

  try {
    const options = existingIdentityOptions();
    const { GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href);
    await new Promise((resolve, reject) => {
      client = new GatewayClient({
        ...options,
        onEvent(event) {
          const p = event?.payload;
          if (!p || typeof p !== 'object') return;
          if (event.event === 'agent') {
            const matchesRun = p.runId === acceptedRunId || p.runId === runId;
            const matchesSession = p.sessionKey === sessionKey;
            const missingKey = typeof p.sessionKey !== 'string' || !p.sessionKey.trim();
            if (matchesRun || matchesSession) {
              result.agentEvents += 1;
              if (missingKey) result.agentEventsMissingSessionKey += 1;
            } else if (missingKey) {
              result.unrelatedAgentEventsMissingSessionKey += 1;
            }
            return;
          }
          if (event.event === 'chat' && p.sessionKey === sessionKey && (p.runId === acceptedRunId || p.runId === runId)) {
            result.chatEvents += 1;
            if (p.state === 'final') {
              finish('final', extractText(p.message).includes('E2E_PROBE_OK'));
            } else if (p.state === 'aborted' || p.state === 'error') {
              finish(p.state, false);
            }
          }
        },
        onHelloOk: resolve,
        onConnectError: error => { if (error?.code) reject(new Error(error.code)); },
      });
      connectTimer = setTimeout(() => reject(new Error('connect_timeout')), 20000);
      client.start();
    });
    clearTimeout(connectTimer);
    await client.request('sessions.subscribe', {});
    const sendRes = await client.request('chat.send', {
      sessionKey,
      message: 'Reply with exact token E2E_PROBE_OK and nothing else.',
      deliver: false,
      timeoutMs: 25000,
      idempotencyKey: runId,
    });
    if (typeof sendRes?.runId === 'string' && sendRes.runId) acceptedRunId = sendRes.runId;
    runTimer = setTimeout(() => finish('timeout', false), 30000);
    await donePromise;
    clearTimeout(runTimer);
    if (result.chatState === 'timeout') {
      await client.request('chat.abort', { sessionKey, runId: acceptedRunId }).catch(() => {});
    }
    if (result.chatState === 'final' && !result.markerMatched) {
      try {
        const hist = await client.request('chat.history', { sessionKey, limit: 4 });
        const msgs = Array.isArray(hist?.messages) ? hist.messages : [];
        result.markerMatched = msgs.some(m => m?.role === 'assistant' && extractText(m).includes('E2E_PROBE_OK'));
        result.functionalOk = result.chatState === 'final' && result.markerMatched && result.agentEventsMissingSessionKey === 0;
      } catch {}
    }
  } catch (error) {
    result.chatState = result.chatState || String(error?.message || 'probe_error').slice(0, 64);
  } finally {
    clearTimeout(connectTimer);
    clearTimeout(runTimer);
    if (client) {
      for (let attempt = 0; attempt < 3; attempt += 1) {
        try {
          await client.request('sessions.delete', { key: sessionKey, deleteTranscript: true, emitLifecycleHooks: false });
          result.cleanupOk = true;
          break;
        } catch {
          if (attempt < 2) await new Promise(resolve => setTimeout(resolve, 750));
        }
      }
      await client.stopAndWait().catch(() => {});
    }
    result.ok = result.functionalOk && result.cleanupOk;
    result.elapsedMs = Date.now() - startMs;
  }
  return result;
}

export function extractSharedCoreSha256(text) {
  if (typeof text !== 'string') return { sha256: null, multiple_blocks: false };
  const norm = text.replace(/\r\n/g, '\n');
  const beginCount = (norm.match(/<!-- BEGIN:josh-hermes-shared-core/g) || []).length;
  const endCount = (norm.match(/<!-- END:josh-hermes-shared-core/g) || []).length;
  const blocks = [...norm.matchAll(
    /^<!-- BEGIN:josh-hermes-shared-core(?: [^>\n]+)? -->\n([\s\S]*?)^<!-- END:josh-hermes-shared-core -->$/gm
  )].map(m => m[1]);
  if (blocks.length > 1 || beginCount > 1 || endCount > 1 || (blocks.length === 1 && (beginCount !== 1 || endCount !== 1))) {
    return { sha256: null, multiple_blocks: true };
  }
  if (blocks.length !== 1) return { sha256: null, multiple_blocks: false };
  const body = blocks[0].replace(/\n+$/, '') + '\n';
  if (!body.trim()) return { sha256: null, multiple_blocks: false };
  return {
    sha256: crypto.createHash('sha256').update(body, 'utf8').digest('hex'),
    multiple_blocks: false,
  };
}

export async function readHostedRulesSha() {
  let client, timer;
  try {
    const options = existingIdentityOptions();
    let GatewayClient;
    try {
      ({ GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href));
    } catch {
      return { ok: false, sha256: null, multiple_blocks: false, updated_at_ms: null, error: 'sdk_import_failed' };
    }
    await new Promise((resolve, reject) => {
      client = new GatewayClient({
        ...options,
        onHelloOk: resolve,
        onConnectError: error => { if (error?.code) reject(new Error(error.code)); },
      });
      timer = setTimeout(() => reject(new Error('connect_timeout')), 20000);
      client.start();
    });
    clearTimeout(timer);
    const res = await client.request('agents.workspace.get', { agentId: 'main', path: 'SOUL.md' });
    const parsed = extractSharedCoreSha256(res?.file?.content);
    return {
      ok: Boolean(parsed.sha256 && !parsed.multiple_blocks),
      sha256: parsed.sha256,
      multiple_blocks: parsed.multiple_blocks,
      updated_at_ms: typeof res?.file?.updatedAtMs === 'number' ? res.file.updatedAtMs : null,
    };
  } catch (error) {
    return {
      ok: false,
      sha256: null,
      multiple_blocks: false,
      updated_at_ms: null,
      error: String(error?.message || 'probe_error').slice(0, 64),
    };
  } finally {
    clearTimeout(timer);
    if (client) await client.stopAndWait().catch(() => {});
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href) {
  const emit = process.stdout.write.bind(process.stdout);
  process.stdout.write = () => true;
  process.stderr.write = () => true;
  const argv = process.argv.slice(2);
  if (argv.includes('--e2e-chat')) {
    const probe = await runE2eChatProbe();
    process.exitCode = probe.ok ? 0 : 1;
    emit(JSON.stringify(probe) + '\n');
  } else if (argv.includes('--rules-sha')) {
    const res = await readHostedRulesSha();
    process.exitCode = res.ok ? 0 : 1;
    emit(JSON.stringify(res) + '\n');
  } else if (argv[0] === '--node-health') {
    const nodeRes = await runNodeHealth(argv[1]);
    process.exitCode = (nodeRes.browser_node && nodeRes.local_execution) ? 0 : 1;
    emit(JSON.stringify(nodeRes) + '\n');
  } else {
    const [native, browser] = argv;
    const ids = native !== browser && [native, browser].every(id => /^[a-f0-9]{64}$/.test(id))
      ? { native, browser } : {};
    emit(JSON.stringify(await collectHosted(ids)) + '\n');
  }
}
