// Unified hot-reload filter switch reader (zero deps, Node ESM + Cloudflare Worker-safe).
// Reads JOSH_FILTER_SWITCHES_PATH or ~/.config/josh-filters/switches.json.
// Caches by file (mtimeNs, size) so updates take effect immediately with zero restarts.
// Falls back safely to DEFAULT_SWITCHES when missing, malformed, or running without node:fs.

const nodeProcess = globalThis.process;
const nodeFs = nodeProcess?.getBuiltinModule?.('node:fs') ?? null;
const nodeOs = nodeProcess?.getBuiltinModule?.('node:os') ?? null;
const nodePath = nodeProcess?.getBuiltinModule?.('node:path') ?? null;

export const DEFAULT_SWITCHES = Object.freeze({
  paperclip_privacy_filter: false,
  paperclip_secret_filter: false,
  paperclip_upload_scan: false,
  memory_auto_capture: true,
  memory_patient_filter: true,
  documents_cloud_privacy_gate: true,
  documents_unlabelled_strict: false,
  documents_colab_filter: false,
  mail_wa_health_draft_only: true,
  outbound_secret_filter: true,
});

export const HARDLINE_SWITCHES = Object.freeze([
  'mail_wa_health_draft_only',
  'outbound_secret_filter',
]);

export const HARDLINE_SWITCH_SET = new Set(HARDLINE_SWITCHES);

export const SWITCH_CACHE_MAX_MS = 2000;

const _cache = new Map();

export function defaultSwitchesPath(env = nodeProcess?.env ?? {}) {
  const override = String(env?.JOSH_FILTER_SWITCHES_PATH ?? '').trim();
  if (override) return override;
  if (!nodeOs || !nodePath) return null;
  try {
    return nodePath.join(nodeOs.homedir(), '.config', 'josh-filters', 'switches.json');
  } catch {
    return null;
  }
}

export function clearSwitchesCache() {
  _cache.clear();
}

function normalizeSwitches(raw) {
  const out = { ...DEFAULT_SWITCHES };
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return Object.freeze(out);
  for (const key of Object.keys(DEFAULT_SWITCHES)) {
    if (typeof raw[key] === 'boolean') {
      out[key] = raw[key];
    }
  }
  return Object.freeze(out);
}

/**
 * Read all filter switches from disk with mtime-based hot reload (<=2s refresh).
 * Never throws: returns DEFAULT_SWITCHES if missing, unreadable, or malformed.
 */
export function readSwitches(options = {}) {
  const target = options.path !== undefined ? options.path : defaultSwitchesPath(options.env);
  if (!target || !nodeFs) return DEFAULT_SWITCHES;

  const now = Date.now();
  const force = Boolean(options.fresh);
  const cached = _cache.get(target);

  let stat;
  try {
    stat = nodeFs.statSync(target, { bigint: true });
  } catch {
    _cache.delete(target);
    return DEFAULT_SWITCHES;
  }

  const mtimeNs = stat.mtimeNs;
  const size = stat.size;
  if (
    !force &&
    cached &&
    cached.mtimeNs === mtimeNs &&
    cached.size === size &&
    now - cached.loadedAt < SWITCH_CACHE_MAX_MS
  ) {
    return cached.switches;
  }

  try {
    const rawText = nodeFs.readFileSync(target, 'utf8').replace(/^\uFEFF/, '');
    const parsed = JSON.parse(rawText);
    const switches = normalizeSwitches(parsed);
    _cache.set(target, { mtimeNs, size, loadedAt: now, switches });
    return switches;
  } catch {
    _cache.delete(target);
    return DEFAULT_SWITCHES;
  }
}

/**
 * Return boolean switch state for `name`. Unknown names fall back to `options.fallback` (default true).
 */
export function isFilterEnabled(name, options = {}) {
  const switches = readSwitches(options);
  if (Object.hasOwn(switches, name)) return Boolean(switches[name]);
  return options.fallback !== undefined ? Boolean(options.fallback) : true;
}

export function isHardlineSwitch(name) {
  return HARDLINE_SWITCH_SET.has(name);
}
