// Fixed read-only metadata queries using the existing native operator identity (or ../gateway/gateway_identity.mjs DPAPI fallback when present).
import fs from 'node:fs';
import crypto from 'node:crypto';
import { pathToFileURL } from 'node:url';
import path from 'node:path';

const TRAY_ROAMING = 'C:/Users/joshs/AppData/Roaming/OpenClawTray';
const TRAY_LEGACY = 'C:/Users/joshs/.openclaw/OpenClawTray';
function trayDir() {
  return fs.existsSync(`${TRAY_ROAMING}/gateways.json`) ? TRAY_ROAMING : TRAY_LEGACY;
}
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

// Keep the installed collector self-contained. See README.md for regeneration.
// Generated from model-policy.json by model-policy.mjs
const PRIMARY_ALLOWED = ["openai/gpt-6.2-sol","openai/gpt-6.1-sol"];
const FIRST_FALLBACK = "openai/gpt-6-luna";
const PAID_ALLOWED = /^minimax\//i;
const EXCLUDED_PROVIDER = /openrouter/i;
// End generated model policy
function chainOk(model) {
  if (typeof model === 'string') return false; // A primary alone cannot match the ordered chain.
  if (typeof model?.primary !== 'string') return null;
  if (model.fallbacks !== undefined && (!Array.isArray(model.fallbacks) ||
      !model.fallbacks.every(fallback => typeof fallback === 'string'))) return null;
  const fallbacks = model.fallbacks ?? [];
  if (!PRIMARY_ALLOWED.includes(model.primary) || fallbacks[0] !== FIRST_FALLBACK) return false;
  return fallbacks.slice(1).every(id => PAID_ALLOWED.test(id));
}
function globalModelChainOk(agents) {
  const defaults = agents?.defaults;
  const first = chainOk(defaults?.model);
  if (first !== true) return first;
  const models = defaults.models;
  if (models === undefined) return false;
  if (!models || typeof models !== 'object' || Array.isArray(models)) return null;
  if (Object.keys(models).some(id => EXCLUDED_PROVIDER.test(id))) return false;
  if (![defaults.model.primary, ...defaults.model.fallbacks].every(id => Object.hasOwn(models, id))) return false;
  // Only the excluded provider is checked in per-agent overrides.
  for (const entry of Object.values(agents?.entries ?? agents?.list ?? {})) {
    if (entry?.model === undefined) continue;
    if (EXCLUDED_PROVIDER.test(JSON.stringify(entry.model))) return false;
  }
  return true;
}

const AUTH_WARN_MS = 3 * 24 * 60 * 60 * 1000;
// OpenAI (ChatGPT/Codex) sign-in: aggregate all openai entries (worst status / soonest expiry).
function openaiAuthOk(authStatus) {
  const providers = authStatus?.providers;
  if (!Array.isArray(providers)) return null;
  const matches = providers.filter(p => p?.provider === 'openai');
  if (matches.length === 0) return false;
  let hasUnknown = false;
  for (const openai of matches) {
    if (openai.status !== 'ok') return false;
    const remaining = openai.expiry?.remainingMs;
    if (typeof remaining !== 'number' || !Number.isFinite(remaining)) {
      hasUnknown = true;
    } else if (remaining <= AUTH_WARN_MS) {
      return false;
    }
  }
  return hasUnknown ? null : true;
}

// Whole days of OpenAI sign-in left across all openai entries (soonest expiry); null when unknown.
function openaiAuthDaysLeft(authStatus) {
  const providers = authStatus?.providers;
  if (!Array.isArray(providers)) return null;
  const remainings = providers
    .filter(p => p?.provider === 'openai')
    .map(p => p?.expiry?.remainingMs)
    .filter(ms => typeof ms === 'number' && Number.isFinite(ms));
  if (remainings.length === 0) return null;
  return Math.max(0, Math.floor(Math.min(...remainings) / (24 * 60 * 60 * 1000)));
}

// Highest OpenAI usage window across all openai entries as a rounded percentage; null when unknown. Never account/billing fields.
function openaiUsagePercent(usage) {
  const providers = usage?.providers;
  if (!Array.isArray(providers)) return null;
  const matches = providers.filter(p => p?.provider === 'openai');
  if (matches.length === 0) return null;
  const values = [];
  let hasUnknown = false;
  for (const entry of matches) {
    const windows = entry?.windows;
    if (!Array.isArray(windows) || windows.length === 0) {
      hasUnknown = true;
      continue;
    }
    for (const w of windows) {
      if (typeof w?.usedPercent === 'number' && Number.isFinite(w.usedPercent)) {
        values.push(w.usedPercent);
      } else {
        hasUnknown = true;
      }
    }
  }
  if (values.length === 0) return null;
  const maxUsed = Math.max(...values);
  if (hasUnknown && maxUsed < USAGE_WARN_PERCENT) return null;
  return Math.round(maxUsed);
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

function parsedTime(value) {
  const ts = Date.parse(value);
  return Number.isFinite(ts) ? ts : null;
}

export const SUPERMEMORY_DEAD_URL = 'http://127.0.0.1:9';
export const REQUIRED_GUARDS = ['josh-estop-guard', 'vital-path-guard', 'shared-guard'];

function supermemoryConfigStatus(config) {
  const c = config?.config?.plugins?.entries?.['openclaw-supermemory']?.config;
  if (!c || typeof c !== 'object' || Array.isArray(c)) {
    return { legacyKey: null, baseUrlDead: null, rawAutoCapture: null };
  }
  const hasNamespaceKey = Object.hasOwn(c, 'namespace');
  const validNamespace = typeof c.namespace === 'string' && c.namespace.trim() !== '';
  const hasEmptyNamespace = hasNamespaceKey && !validNamespace;
  const hasContainerTag = Object.hasOwn(c, 'containerTag') &&
    c.containerTag !== undefined && c.containerTag !== null && c.containerTag !== '';
  const legacyKey = hasContainerTag || hasEmptyNamespace
    ? true
    : (validNamespace ? false : null);
  const baseUrlDead = typeof c.baseUrl === 'string' ? c.baseUrl === SUPERMEMORY_DEAD_URL : false;
  const rawAutoCapture = typeof c.autoCapture === 'boolean' ? c.autoCapture : null;
  return { legacyKey, baseUrlDead, rawAutoCapture };
}

function parseSwitchAutoCapture(filterSwitches) {
  if (filterSwitches === undefined || filterSwitches === null) return null;
  try {
    const sw = typeof filterSwitches?.file?.content === 'string'
      ? JSON.parse(filterSwitches.file.content)
      : filterSwitches;
    return typeof sw?.memory_auto_capture === 'boolean' ? sw.memory_auto_capture : null;
  } catch {
    return null;
  }
}

export const USAGE_WARN_PERCENT = 80;

export const MEMORY_WARN_PERCENT = 85;
// Container memory: true below 85 percent of the limit and swap under 1 GiB; null if missing, future (>5m), or older than 45 min.
export function hostedMemory(memory, now = Date.now()) {
  try {
    const m = JSON.parse(memory?.file?.content ?? 'null');
    if (!m || !(m.max > 0)) return { ok: null, percent: null };
    const ts = parsedTime(m.ts);
    if (ts === null || ts > now + 5 * 60000 || now - ts > 45 * 60000) return { ok: null, percent: null, stale: true };
    // v2 (lane E 22 Nov 03:20): 'used' = anon + kernel (cache excluded); swap over 1 GiB also counts as pressure.
    // Never fall back to m.current (includes page cache on cgroup v2) or treat missing m.swap as passing.
    const used = typeof m.used === 'number' && Number.isFinite(m.used) && m.used >= 0 ? m.used : null;
    const rawPercent = used !== null ? (100 * used / m.max) : null;
    const percent = rawPercent !== null ? Math.round(rawPercent) : null;
    const rawSwapGb = typeof m.swap === 'number' && Number.isFinite(m.swap) && m.swap >= 0 ? m.swap / 1073741824 : null;
    const swapGb = rawSwapGb !== null ? Math.round(rawSwapGb * 10) / 10 : null;
    const diskUsedPercent = typeof m.diskUsedPercent === 'number' && Number.isFinite(m.diskUsedPercent) ? m.diskUsedPercent : null;
    const rawDiskAvailGb = typeof m.diskAvailBytes === 'number' && Number.isFinite(m.diskAvailBytes)
      ? m.diskAvailBytes / 1073741824 : null;
    const diskAvailGb = rawDiskAvailGb !== null ? Math.round(rawDiskAvailGb * 10) / 10 : null;
    const diskOk = diskUsedPercent !== null && rawDiskAvailGb !== null
      ? (diskUsedPercent < 85 && rawDiskAvailGb >= 3) : null;
    const memFail = (rawPercent !== null && rawPercent >= MEMORY_WARN_PERCENT) || (rawSwapGb !== null && rawSwapGb >= 1);
    const ok = memFail ? false : (rawPercent !== null && rawSwapGb !== null ? true : null);
    return { ok, percent, swapGb, limitHits: m.limitHits ?? null,
      gatewayRssMb: Math.round((m.gatewayRss || 0) / 1048576), oomKills: m.oomKills ?? null,
      diskOk, diskUsedPercent, diskAvailGb };
  } catch { return { ok: null, percent: null }; }
}

// Lane E 22 Nov 2026: the hosted shared-guard plugin's files (v4). Change these together with any guard redeploy.
export const GUARD_EXPECTED = {
  'index.mjs': '3165471821fa93c8aeabc02419a8c80ae4bf89b926081d75ce8c87a3e932b5d6',
  'guard-core.mjs': '3dbda04ff90084c01d8f86a2fa48d1e0f06fd6711d3826b75ea51aa7e03d8eb2',
  'pc-path-rule.mjs': '12bf1aef235e1e66f9b1b778e0dd0f180130d39b187b432ec97a23ef4e0d64a3',
  'vendor/shared-guard-adapter.mjs': '2396aae8db5be6404c6c19987a0284bd8a9df69dddc573b31e9ad4259959f97c',
  'vendor/protect-ward-flow.mjs': '0fcb88184048d9568eea374368dc9ff0dfa268921b3436e8bc23564306179538',
  'vendor/ward-host-hooks.mjs': 'e9f2eeccf54b1d77fb5c6873fa4b3d5a91c75a8acc64ea234bf4f5e5cb131d71',
  'vendor/adapter-manifest.json': 'c1229e2cbe9a84d82caaeaf5cec295c222dbf62654b6fd7a5079f92ff08c6d08',
};
// Guards and weekly off-server copy, from state/estate-status.json (written every 15 min by memory-watch.sh v3).
export function hostedEstate(estate, config, now = Date.now()) {
  const entries = config?.config?.plugins?.entries;
  const requiredGuardsMissing = config?.config
    ? REQUIRED_GUARDS.filter(id => entries?.[id]?.enabled !== true)
    : null;
  const requiredGuardsOk = requiredGuardsMissing === null ? null : requiredGuardsMissing.length === 0;
  const sharedEnabled = config?.config ? entries?.['shared-guard']?.enabled === true : null;
  try {
    const s = JSON.parse(estate?.file?.content ?? 'null');
    const ts = parsedTime(s?.ts);
    if (!s || ts === null || ts > now + 5 * 60000 || now - ts > 45 * 60000) {
      return {
        guardOk: requiredGuardsOk === false ? false : null,
        requiredGuardsOk,
        requiredGuardsMissing,
        supermemoryGuardOk: null,
        effectiveAutoCapture: null,
        offsiteOk: null,
        stale: true,
      };
    }
    const files = s.guard || {};
    const drift = Object.entries(GUARD_EXPECTED).filter(([f, h]) => files[f] !== h).map(([f]) => f);
    const guardOk = sharedEnabled === null ? null : (sharedEnabled && drift.length === 0 && requiredGuardsOk === true);
    const smGuardRaw = s.supermemoryGuardOk ?? s.supermemory_guard_ok ??
      (typeof s.supermemoryGuard === 'boolean' ? s.supermemoryGuard : s.supermemoryGuard?.ok);
    const supermemoryGuardOk = typeof smGuardRaw === 'boolean' ? smGuardRaw : null;
    const effCapRaw = s.effectiveAutoCapture ?? s.memory_auto_capture ?? s.filterSwitches?.memory_auto_capture;
    const effectiveAutoCapture = typeof effCapRaw === 'boolean' ? effCapRaw : null;
    const last = parsedTime(s.offsiteLastAt);
    // Invalid or future timestamps stay unverified; compare the raw age and round only for display.
    const rawOffsiteDays = last === null || last > now ? null : (now - last) / 864e5;
    const offsiteDays = rawOffsiteDays === null ? null : Math.round(rawOffsiteDays * 10) / 10;
    return {
      guardOk,
      guardDrift: drift,
      requiredGuardsOk,
      requiredGuardsMissing,
      supermemoryGuardOk,
      effectiveAutoCapture,
      offsiteOk: rawOffsiteDays === null ? null : rawOffsiteDays < 8,
      offsiteDays,
    };
  } catch {
    return {
      guardOk: requiredGuardsOk === false ? false : null,
      requiredGuardsOk,
      requiredGuardsMissing,
      supermemoryGuardOk: null,
      effectiveAutoCapture: null,
      offsiteOk: null,
    };
  }
}

export function projectSnapshot({ health, config, plugins, skills, recall, nodes, device, shell, browser, authStatus, usage, memory, estate, filterSwitches }, ids = {}, now = Date.now()) {
  const mem = hostedMemory(memory, now);
  const est = hostedEstate(estate, config, now);
  const sm = supermemoryConfigStatus(config);
  const switchAutoCapture = parseSwitchAutoCapture(filterSwitches);
  const effectiveAutoCapture = switchAutoCapture !== null ? switchAutoCapture : (est.effectiveAutoCapture ?? null);
  const supermemoryGuardOk = sm.baseUrlDead === false ? false : (est.supermemoryGuardOk ?? null);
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
    hosted_memory_ok: mem.ok,
    hosted_memory_percent: mem.percent,
    hosted_memory_swap_gb: mem.swapGb ?? null,
    hosted_gateway_rss_mb: mem.gatewayRssMb ?? null,
    hosted_disk_ok: mem.diskOk ?? null,
    hosted_disk_percent: mem.diskUsedPercent ?? null,
    hosted_disk_avail_gb: mem.diskAvailGb ?? null,
    hosted_guard_ok: est.guardOk,
    hosted_guard_drift: est.guardDrift ?? null,
    hosted_required_guards_ok: est.requiredGuardsOk ?? null,
    hosted_required_guards_missing: est.requiredGuardsMissing ?? null,
    hosted_offsite_ok: est.offsiteOk,
    hosted_offsite_days: est.offsiteDays ?? null,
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
    supermemory_auto_capture: effectiveAutoCapture,
    supermemory_raw_auto_capture: sm.rawAutoCapture,
    supermemory_legacy_config_key: sm.legacyKey,
    supermemory_base_url_dead: sm.baseUrlDead,
    supermemory_guard_ok: supermemoryGuardOk,
    eligible_skills: Array.isArray(skillList) && skillList.every(skill => typeof skill?.eligible === 'boolean')
      ? skillList.filter(skill => skill.eligible).length : null,
    supermemory_recall_ok: supermemoryRecallOk(recall),
  };
}

async function loadGatewayHelper() {
  if (ROOT !== 'C:/Users/joshs/Tools/OpenClaw' || !import.meta.url.startsWith('file:')) return null;
  try {
    return await import(new URL('../gateway/gateway_identity.mjs', import.meta.url).href);
  } catch {
    return null;
  }
}

function assertPinnedUpstreamHost() {
  const cfg = JSON.parse(fs.readFileSync(`${ROOT}/CloudConnection/config.json`, 'utf8').replace(/^\uFEFF/, ''));
  if (cfg.upstream_host !== 'joshsimpson.me') throw Error();
}

export function existingIdentityOptions() {
  const read = file => JSON.parse(fs.readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
  const settings = read(`${trayDir()}/gateways.json`);
  const gateway = settings.gateways.find(g => g.id === settings.activeId);
  const dir = gateway?.identityDirName || gateway?.id;
  if (gateway?.url !== 'ws://127.0.0.1:18889' || !/^[a-f0-9]{32}$/.test(dir)) throw Error();
  if (read(`${ROOT}/CloudConnection/config.json`).upstream_host !== 'joshsimpson.me') throw Error();
  const identity = read(`${trayDir()}/gateways/${dir}/device-key-ed25519.json`);
  if (!identity.DeviceTokenScopes?.includes('operator.admin') || !identity.DeviceToken) throw Error();
  const raw = Buffer.from(identity.PrivateKeyBase64, 'base64');
  const publicRaw = Buffer.from(identity.PublicKeyBase64, 'base64');
  if (raw.length !== 32 || publicRaw.length !== 32) throw Error();
  const key = crypto.createPrivateKey({ key: Buffer.concat([Buffer.from('302e020100300506032b657004220420', 'hex'), raw]), format: 'der', type: 'pkcs8' });
  const pub = crypto.createPublicKey(key);
  if (!pub.export({ format: 'der', type: 'spki' }).subarray(-32).equals(publicRaw) || crypto.createHash('sha256').update(publicRaw).digest('hex') !== identity.DeviceId) throw Error();
  return {
    // Match current pinned OpenClaw runtime (2026.12.16).
    url: gateway.url, sharedStateMode: 'read-only', clientName: 'cli', clientVersion: '2026.12.16',
    mode: 'cli', platform: 'windows', deviceFamily: 'Windows', role: 'operator',
    scopes: identity.DeviceTokenScopes, deviceToken: identity.DeviceToken,
    deviceIdentity: { deviceId: identity.DeviceId, privateKeyPem: key.export({ format: 'pem', type: 'pkcs8' }).toString(), publicKeyPem: pub.export({ format: 'pem', type: 'spki' }).toString() },
    requestTimeoutMs: 20000, preauthHandshakeTimeoutMs: 20000, connectChallengeTimeoutMs: 20000,
    hostDeps: { logError() {}, logDebug() {} },
  };
}

export async function collectHosted(ids = {}, { includeNodeHealth = false } = {}) {
  let client, timer;
  const withNodeHealth = payload => (includeNodeHealth ? { ...payload } : payload);
  try {
    const helper = await loadGatewayHelper();
    if (helper) {
      assertPinnedUpstreamHost();
      try {
        // 2 * 25s = 50s max connect leaves 70s for RPCs inside alerts.py's 120s budget.
        client = await helper.connectOpenClawGateway({
          sharedStateMode: 'read-only',
          requestTimeoutMs: 20000,
          connectTimeoutMs: 25000,
          attempts: 2,
        });
      } catch (err) {
        if (err?.code === 'SDK_IMPORT_FAILED') {
          return withNodeHealth({ ...projectSnapshot({}), collector_error: 'sdk_import_failed', ...(includeNodeHealth ? { local_execution: null } : {}) });
        }
        throw err;
      }
    } else {
      const options = existingIdentityOptions();
      let GatewayClient;
      try {
        ({ GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href));
      } catch {
        return withNodeHealth({ ...projectSnapshot({}), collector_error: 'sdk_import_failed', ...(includeNodeHealth ? { local_execution: null } : {}) });
      }
      await new Promise((resolve, reject) => {
        client = new GatewayClient({ ...options,
          onHelloOk: resolve,
          onConnectError: error => { if (error.code) reject(Error()); },
        });
        timer = setTimeout(() => reject(Error()), 50000);
        client.start();
      });
      clearTimeout(timer);
    }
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
    let localExecution = includeNodeHealth ? false : undefined;
    const probeTasks = probes.map(async ([key, nodeId, cap, command, params]) => {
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
    });
    if (includeNodeHealth && /^[a-f0-9]{64}$/.test(ids.browser || '')) {
      const execNode = pairedNode(snapshot.nodes, ids.browser, 'browser');
      if (execNode?.connected && Array.isArray(execNode.commands) && execNode.commands.includes('system.run')) {
        probeTasks.push((async () => {
          try {
            const invoke = await client.request('node.invoke', {
              nodeId: ids.browser,
              command: 'system.run',
              params: { command: HEALTH_EXEC_COMMAND, timeoutMs: 15000 },
              timeoutMs: 25000,
              idempotencyKey: crypto.randomUUID(),
            });
            const p = invoke?.payload;
            localExecution = Boolean(
              invoke?.ok === true && p?.exitCode === 0 && p?.success === true &&
              p?.timedOut === false && typeof p?.stdout === 'string' && p.stdout.trim() === 'OPENCLAW_HEALTH_OK'
            );
          } catch {
            localExecution = false;
          }
        })());
      }
    }
    await Promise.all(probeTasks);
    // Existing synthetic fixture only, in the verified OpenClaw space. No new save/writer.
    const smCfg = snapshot.config?.config?.plugins?.entries?.['openclaw-supermemory']?.config;
    // v5 plugin config uses `namespace`; `containerTag` is the legacy name (routes shut down 31 Dec 2026).
    const smSpace = (typeof smCfg?.namespace === 'string' && smCfg.namespace.trim()) ? smCfg.namespace : smCfg?.containerTag;
    if (smSpace === 'openclaw_josh') {
      try {
        snapshot.recall = await client.request('tools.invoke', { name: 'supermemory_search',
          args: { query: 'Cedar4827 violet sprockets', limit: 3 }, agentId: 'main', idempotencyKey: crypto.randomUUID() });
      } catch { /* No tool result was observed. Keep retrieval unknown. */ }
    }
    // Lane E 22 Nov 2026: container memory recorded every 15 min by the hosted cron job 'memory-watch'.
    try { snapshot.memory = await client.request('agents.workspace.get', { agentId: 'main', path: 'state/memory-status.json' }); } catch {}
    try { snapshot.estate = await client.request('agents.workspace.get', { agentId: 'main', path: 'state/estate-status.json' }); } catch {}
    const projected = projectSnapshot(snapshot, ids);
    return includeNodeHealth ? { ...projected, local_execution: localExecution } : projected;
  } catch {
    return includeNodeHealth ? { ...projectSnapshot({}), local_execution: false } : projectSnapshot({});
  }
  finally { clearTimeout(timer); if (client) await client.stopAndWait().catch(() => {}); }
}

export async function runNodeHealth(nodeId) {
  const result = { browser_node: false, local_execution: false };
  if (!/^[a-f0-9]{64}$/.test(nodeId || '')) return result;
  let client, timer;
  try {
    const helper = await loadGatewayHelper();
    if (helper) {
      assertPinnedUpstreamHost();
      // 2 * 12s (24s) + 10s node.list + 25s node.invoke = 59s max inside health.py's 75s budget.
      client = await helper.connectOpenClawGateway({
        sharedStateMode: 'read-only',
        requestTimeoutMs: 10000,
        connectTimeoutMs: 12000,
        attempts: 2,
      });
    } else {
      const options = existingIdentityOptions();
      const { GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href);
      await new Promise((resolve, reject) => {
        client = new GatewayClient({
          ...options,
          onHelloOk: resolve,
          onConnectError: error => { if (error?.code) reject(Error()); },
        });
        timer = setTimeout(() => reject(Error()), 24000);
        client.start();
      });
      clearTimeout(timer);
    }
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
      timeoutMs: 25000,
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
    const onEvent = event => {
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
    };
    const helper = await loadGatewayHelper();
    if (helper) {
      assertPinnedUpstreamHost();
      client = await helper.connectOpenClawGateway({
        sharedStateMode: 'read-only',
        requestTimeoutMs: 20000,
        connectTimeoutMs: 25000,
        attempts: 3,
        onEvent,
      });
    } else {
      const options = existingIdentityOptions();
      const { GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href);
      await new Promise((resolve, reject) => {
        client = new GatewayClient({
          ...options,
          onEvent,
          onHelloOk: resolve,
          onConnectError: error => { if (error?.code) reject(new Error(error.code)); },
        });
        connectTimer = setTimeout(() => reject(new Error('connect_timeout')), 20000);
        client.start();
      });
      clearTimeout(connectTimer);
    }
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
  let failure = 'gateway_setup_failed';
  try {
    const helper = await loadGatewayHelper();
    if (helper) {
      assertPinnedUpstreamHost();
      failure = 'gateway_connect_failed';
      try {
        client = await helper.connectOpenClawGateway({
          sharedStateMode: 'read-only',
          requestTimeoutMs: 15000,
          connectTimeoutMs: 20000,
          attempts: 2,
        });
      } catch (err) {
        if (err?.code === 'SDK_IMPORT_FAILED') {
          return { ok: false, sha256: null, multiple_blocks: false, updated_at_ms: null, error: 'sdk_import_failed' };
        }
        throw err;
      }
    } else {
      const options = existingIdentityOptions();
      let GatewayClient;
      try {
        ({ GatewayClient } = await import(pathToFileURL(`${ROOT}/BrowserNode/node_modules/openclaw/dist/plugin-sdk/gateway-runtime.js`).href));
      } catch {
        return { ok: false, sha256: null, multiple_blocks: false, updated_at_ms: null, error: 'sdk_import_failed' };
      }
      failure = 'gateway_connect_failed';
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
    }
    failure = 'rules_read_failed';
    // Match the read-only RPC used by apply_managed_rules.mjs probe.
    const res = await client.request('agents.files.get', { agentId: 'main', name: 'SOUL.md' });
    const parsed = extractSharedCoreSha256(res?.file?.content);
    return {
      ok: Boolean(parsed.sha256 && !parsed.multiple_blocks),
      sha256: parsed.sha256,
      multiple_blocks: parsed.multiple_blocks,
      updated_at_ms: typeof res?.file?.updatedAtMs === 'number' ? res.file.updatedAtMs : null,
    };
  } catch {
    return {
      ok: false,
      sha256: null,
      multiple_blocks: false,
      updated_at_ms: null,
      error: failure,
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
    const includeNodeHealth = argv.includes('--include-node-health');
    const positional = argv.filter(arg => arg !== '--include-node-health');
    const [native, browser] = positional;
    const ids = native !== browser && [native, browser].every(id => /^[a-f0-9]{64}$/.test(id))
      ? { native, browser } : {};
    emit(JSON.stringify(await collectHosted(ids, { includeNodeHealth })) + '\n');
  }
}
