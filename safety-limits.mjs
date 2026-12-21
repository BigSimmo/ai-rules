// B3 safety helpers (F99 blast radius, F41 reading-only profile, F133 clinical lane). Zero dependencies beyond the
// existing patient filter. Pure functions: nothing here writes, sends or blocks by itself. The shared guard adapter
// calls these in WARN mode. Blocking (enforce) is switched on only by changing safety-limits.json "mode" in a reviewed PR, and only on Josh's yes (21 Dec 2026).
// Reports never contain matched text, only counts, categories and path names the caller already holds.
import { readFileSync } from 'node:fs';
import { checkCoreContent } from './patient-filter.mjs';

export const SAFETY_CONFIG_PATH = new URL('./safety-limits.json', import.meta.url);

const FALLBACK = Object.freeze({
  mode: 'warn',
  blast_radius: { caps: { files: 50, deletes: 20, messages: 10, repos: 1 } },
  reading_only_profile: { forbidden_in_same_step: ['merge', 'deploy', 'spend', 'send', 'delete', 'write'], tool_name_patterns: {}, command_patterns: {} },
  clinical_lane: { clinical_path_patterns: [], clinical_text_patterns: [], system_path_patterns: [], system_text_patterns: [] },
});

export function loadSafetyConfig(url = SAFETY_CONFIG_PATH) {
  try {
    const cfg = JSON.parse(readFileSync(url, 'utf8'));
    return cfg && typeof cfg === 'object' ? cfg : FALLBACK;
  } catch {
    return FALLBACK; // fail to the warn-mode defaults, never to a block
  }
}

// 'warn' (default), 'enforce' or 'off'. Anything unrecognised is warn: a typo can never turn into a block.
// The environment can only lower the mode (warn/off). `enforce` comes from the reviewed config file alone (on Josh's
// yes); an env value of enforce is honoured only under the test harness (SHARED_GUARD_TEST=1).
export function safetyMode(env = process.env, cfg = loadSafetyConfig()) {
  const norm = v => String(v ?? '').trim().toLowerCase();
  let envMode = env.SAFETY_LIMITS_MODE === undefined ? undefined : norm(env.SAFETY_LIMITS_MODE);
  // A disallowed env enforce is discarded, so the configured mode still applies (never a silent downgrade).
  if (envMode === 'enforce' && env.SHARED_GUARD_TEST !== '1') envMode = undefined;
  const raw = envMode ?? norm(cfg.mode ?? 'warn');
  return raw === 'enforce' || raw === 'off' ? raw : 'warn';
}

const count = v => (Number.isFinite(v) && v > 0 ? Math.floor(v) : 0);

// F99. plan = { files, deletes, messages, repos } (any missing count is 0). Returns allow | warn | needs-approval.
// warn = over a cap; needs-approval = over twice a cap (or any cap in enforce mode via `enforced`).
export function assessBlastRadius(plan = {}, { cfg = loadSafetyConfig(), mode = safetyMode(process.env, cfg) } = {}) {
  const caps = { ...FALLBACK.blast_radius.caps, ...(cfg.blast_radius?.caps ?? {}) };
  const over = [];
  let needs = false;
  for (const key of ['files', 'deletes', 'messages', 'repos']) {
    const n = count(plan[key]);
    if (n > caps[key]) {
      over.push({ metric: key, planned: n, cap: caps[key] });
      if (n > caps[key] * 2 || mode === 'enforce') needs = true;
    }
  }
  const decision = !over.length ? 'allow' : needs ? 'needs-approval' : 'warn';
  return { decision, over, reason: over.length ? `Blast radius: ${over.map(o => `${o.metric} ${o.planned} > cap ${o.cap}`).join(', ')}. A dry run on a copy (scripts/dry_run_copy.mjs) is optional.` : '' };
}

const re = (p, f = 'i') => { try { return new RegExp(p, f); } catch { return null; } };
const anyMatch = (patterns, text) => (patterns ?? []).some(p => re(p)?.test(text));

// Redirections that write nothing (discarding output or duplicating a descriptor) must not read as a file write.
export function stripHarmlessRedirects(command) {
  return String(command ?? '')
    .replace(/(?:&|\d*)>>?\s*\/dev\/null\b/g, ' ')
    .replace(/\d*>&\s*(?:\d+|-)/g, ' ')
    .replace(/\d*<&\s*(?:\d+|-)/g, ' ');
}

// F41. call = { tool, command }, flagged = the turn is reading untrusted mail/web content.
// Returns { flagged, kinds: [...] } where kinds are the forbidden action kinds this call performs.
export function assessReadingOnly(call = {}, flagged = false, cfg = loadSafetyConfig()) {
  if (!flagged) return { flagged: false, kinds: [] };
  const profile = cfg.reading_only_profile ?? FALLBACK.reading_only_profile;
  const forbidden = new Set(profile.forbidden_in_same_step ?? []);
  const tool = String(call.tool ?? '').replace(/^mcp__/, '').split('__').at(-1);
  const command = stripHarmlessRedirects(String(call.command ?? ''));
  const kinds = [];
  for (const kind of forbidden) {
    const byTool = tool && re(profile.tool_name_patterns?.[kind] ?? '(?!)')?.test(tool);
    const byCmd = command && re(profile.command_patterns?.[kind] ?? '(?!)')?.test(command);
    if (byTool || byCmd) kinds.push(kind);
  }
  return { flagged: true, kinds, reason: kinds.length ? `Reading-only profile: this step reads untrusted mail/web content, so ${kinds.join('/')} is not allowed in the same step. Finish reading, then act in a separate step.` : '' };
}

export function turnReadsUntrusted(payload = {}, env = process.env) {
  const flag = payload.reading_untrusted_content ?? payload.readingUntrustedContent;
  return flag === true || /^(?:1|true|yes|on)$/i.test(String(env.AGENT_READING_UNTRUSTED ?? '').trim());
}

// F133. items = { paths: [...], texts: [...] } for ONE task/commit/memory save. Returns which lanes are present.
export function assessLaneMix({ paths = [], texts = [] } = {}, cfg = loadSafetyConfig()) {
  const lane = cfg.clinical_lane ?? FALLBACK.clinical_lane;
  const clinical = new Set();
  const system = new Set();
  for (const p of paths) {
    const s = String(p ?? '');
    if (anyMatch(lane.clinical_path_patterns, s)) clinical.add('path');
    if (anyMatch(lane.system_path_patterns, s)) system.add('path');
  }
  for (const t of texts) {
    const s = String(t ?? '');
    if (!s) continue;
    let patientLike = false;
    try { patientLike = Boolean(checkCoreContent(s).blocked); } catch { patientLike = false; }
    if (patientLike) clinical.add('patient-filter');
    if (anyMatch(lane.clinical_text_patterns, s)) clinical.add('text-marker');
    if (anyMatch(lane.system_text_patterns, s)) system.add('text-marker');
  }
  const mixed = clinical.size > 0 && system.size > 0;
  return { mixed, clinical: [...clinical], system: [...system], reason: mixed ? 'Clinical lane mixed with system work in one task, commit or save. Keep patient-adjacent work separate from system work: split it.' : '' };
}

// Counts from a guard payload where they are cheaply known. Unknown counts stay 0, so a missing count never warns.
export function planFromCall({ fileTargets = [], isRemove = false, deleteCount = 0, input = {} } = {}) {
  const recips = k => (Array.isArray(input[k]) ? input[k].length : typeof input[k] === 'string' && input[k].trim() ? input[k].split(/[;,]/).filter(s => s.trim()).length : 0);
  return {
    files: fileTargets.length,
    deletes: Math.max(isRemove ? fileTargets.length : 0, Number.isFinite(deleteCount) ? deleteCount : 0),
    messages: recips('to') + recips('cc') + recips('bcc') || 0,
    repos: 0,
  };
}
