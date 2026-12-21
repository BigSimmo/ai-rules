// F92 second opinion before risky or unusual actions. Pure helpers + a small record store; zero dependencies beyond the
// existing patient filter and the audit digest's redaction. The shared guard adapter calls assessSecondOpinion from
// b3SafetyChecks in WARN mode by default. Nothing here sends anything or calls a service. Reports never contain command text:
// only the fingerprint, trigger names and counts.
import { createHash } from 'node:crypto';
import { readFileSync, readdirSync, mkdirSync, writeFileSync, renameSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { loadSafetyConfig } from './safety-limits.mjs';

const FALLBACK = Object.freeze({ mode: 'warn', ttl_minutes: 30, dir: null, unusual_kinds: {} });
const re = (p, f = 'i') => { try { return new RegExp(p, f); } catch { return null; } };
const anyMatch = (patterns, text) => (patterns ?? []).some(p => re(p)?.test(text));

export function secondOpinionConfig(cfg = loadSafetyConfig()) {
  const so = cfg?.secondOpinion && typeof cfg.secondOpinion === 'object' ? cfg.secondOpinion : {};
  return { ...FALLBACK, ...so, unusual_kinds: so.unusual_kinds ?? {} };
}

// 'warn' (default), 'enforce' or 'off'. Env SECOND_OPINION_MODE overrides the file. Unknown value is warn, never a block.
export function secondOpinionMode(env = process.env, cfg = loadSafetyConfig()) {
  const norm = v => String(v ?? '').trim().toLowerCase();
  let envMode = env.SECOND_OPINION_MODE === undefined ? undefined : norm(env.SECOND_OPINION_MODE);
  // A disallowed env enforce is discarded, so the configured mode still applies (never a silent downgrade).
  if (envMode === 'enforce' && env.SHARED_GUARD_TEST !== '1') envMode = undefined;
  const raw = envMode ?? norm(secondOpinionConfig(cfg).mode ?? 'warn');
  return raw === 'enforce' || raw === 'off' ? raw : 'warn';
}

export function recordsDir(env = process.env, cfg = loadSafetyConfig()) {
  const configured = env.SECOND_OPINION_DIR || secondOpinionConfig(cfg).dir;
  return configured || path.join(env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'hermes', 'run', 'second-opinion');
}

const stable = v => {
  if (Array.isArray(v)) return v.map(stable);
  if (v && typeof v === 'object') return Object.fromEntries(Object.keys(v).sort().map(k => [k, stable(v[k])]));
  return v;
};

// Normalised action: lower-case FULL tool name (including any mcp__<server>__ prefix, so mcp__staging__x and mcp__production__x differ),
// the EXACT command text (only leading/trailing whitespace trimmed and CRLF turned into LF: inner spacing and newlines change what a
// shell does, so they change the fingerprint), the working directory (backslashes to slashes, trailing slash dropped) and key-sorted args
// (the command is not repeated in args).
export function normalizeAction({ tool = '', command = '', input = {}, cwd = '' } = {}) {
  const args = input && typeof input === 'object' ? { ...input } : {};
  delete args.command;
  const dir = String(cwd ?? '').trim().replace(/\\/g, '/').replace(/(.)\/+$/, '$1');
  return { tool: String(tool ?? '').trim().toLowerCase(), command: String(command ?? '').replace(/\r\n?/g, '\n').trim(), cwd: dir, args: stable(args) };
}

export function actionFingerprint(action) {
  return createHash('sha256').update(JSON.stringify(normalizeAction(action))).digest('hex');
}

// Which configured unusual kinds this action is. action = { tool, command, cwd, fileTargets, isRemove, deleteCount, recipients }.
export function unusualKinds(action = {}, cfg = loadSafetyConfig()) {
  const kinds = secondOpinionConfig(cfg).unusual_kinds;
  const tool = String(action.tool ?? '').toLowerCase();
  const command = String(action.command ?? '');
  const targets = (action.fileTargets ?? []).map(String);
  const out = [];
  for (const [name, k] of Object.entries(kinds)) {
    if (!k || k.enabled === false) continue;
    const byTool = tool && anyMatch(k.tool_patterns, tool);
    const byCmd = command && anyMatch(k.command_patterns, command);
    const byPath = targets.some(t => anyMatch(k.path_patterns, t)) || (command && anyMatch(k.path_patterns, command));
    let hit = byTool || byCmd || byPath;
    if (Number.isFinite(k.min_deletes) && Math.max(action.isRemove ? targets.length : 0, action.deleteCount ?? 0) >= k.min_deletes) hit = true;
    if (k.outside_recipients) {
      const internal = (k.internal_domains ?? []).map(d => String(d).toLowerCase());
      const outside = (action.recipients ?? []).some(r => { const d = String(r).split('@')[1]?.trim().toLowerCase(); return !d || !internal.some(i => d === i || d.endsWith(`.${i}`)); });
      if (outside) hit = true;
    }
    if (hit) out.push(name);
  }
  return out;
}

const safeName = s => String(s ?? '').replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 64);

// Records are small JSON files: { fingerprint, verdict, reviewer, actor, created_at, expires_at }.
export function writeRecord({ fingerprint, verdict, reviewer, actor, ttlMinutes, now = Date.now(), dir = recordsDir() }) {
  if (!/^[0-9a-f]{64}$/.test(String(fingerprint ?? ''))) throw new Error('fingerprint must be 64 hex characters');
  if (verdict !== 'approve' && verdict !== 'reject') throw new Error('verdict must be approve or reject');
  const rev = String(reviewer ?? '').trim();
  const act = String(actor ?? '').trim();
  if (!rev) throw new Error('reviewer agent id is required');
  if (!act) throw new Error('actor agent id is required (flag --actor or env SECOND_OPINION_ACTOR) so the reviewer can be checked as different');
  if (rev.toLowerCase() === act.toLowerCase()) throw new Error('reviewer must be a different agent than the actor');
  const ttl = Number.isFinite(ttlMinutes) && ttlMinutes > 0 ? ttlMinutes : secondOpinionConfig().ttl_minutes;
  const rec = { fingerprint, verdict, reviewer: rev, actor: act, created_at: new Date(now).toISOString(), expires_at: new Date(now + ttl * 60000).toISOString() };
  mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `${fingerprint}.${safeName(rev)}.json`);
  writeFileSync(`${file}.tmp`, `${JSON.stringify(rec, null, 2)}\n`);
  renameSync(`${file}.tmp`, file);
  return { file, record: rec };
}

// Valid = same fingerprint, approve, unexpired, reviewer present and different from the CURRENT actor (and the actor named in the record).
export function findValidApproval(fingerprint, { actor = '', now = Date.now(), dir = recordsDir() } = {}) {
  let names = [];
  try { names = readdirSync(dir).filter(n => n.startsWith(`${fingerprint}.`) && n.endsWith('.json')); } catch { return { ok: false, why: 'no second-opinion record found' }; }
  let why = 'no second-opinion record found';
  for (const n of names) {
    let rec;
    try { rec = JSON.parse(readFileSync(path.join(dir, n), 'utf8')); } catch { why = 'second-opinion record unreadable'; continue; }
    if (rec?.fingerprint !== fingerprint) { why = 'second-opinion record is for a different action'; continue; }
    if (rec.verdict !== 'approve') { why = 'second opinion was a reject'; continue; }
    const exp = Date.parse(rec.expires_at);
    if (!Number.isFinite(exp) || exp <= now) { why = 'second-opinion record has expired'; continue; }
    const rev = String(rec.reviewer ?? '').trim().toLowerCase();
    if (!rev) { why = 'second-opinion record has no reviewer'; continue; }
    if (rev === String(actor ?? '').trim().toLowerCase() || rev === String(rec.actor ?? '').trim().toLowerCase()) { why = 'reviewer is the same agent as the actor'; continue; }
    return { ok: true, reviewer: rec.reviewer, expires_at: rec.expires_at };
  }
  return { ok: false, why };
}

// triggers = names of existing B3 findings that fired (blast-radius-*, reading-only-breach, clinical-lane-mix).
// Returns { needed, triggers, fingerprint, ok, why, mode, reason }. Never throws for missing records: that is a normal "missing".
export function assessSecondOpinion({ action, triggers = [], actor = '', env = process.env, cfg = loadSafetyConfig(), now = Date.now() } = {}) {
  const mode = secondOpinionMode(env, cfg);
  if (mode === 'off') return { needed: false, mode, triggers: [] };
  const all = [...triggers, ...unusualKinds(action, cfg).map(k => `unusual-${k}`)];
  if (!all.length) return { needed: false, mode, triggers: [] };
  const fingerprint = actionFingerprint(action);
  const v = findValidApproval(fingerprint, { actor, now, dir: recordsDir(env, cfg) });
  const reason = v.ok ? '' : `Second opinion needed (${all.join(', ')}): ${v.why}. Fingerprint ${fingerprint}; another agent should copy the fingerprint the guard printed and record --verdict approve|reject (to reproduce it from the action: node scripts/second_opinion.mjs request --tool <full tool name> --cwd <dir> <command>).`;
  return { needed: true, mode, triggers: all, fingerprint, ok: v.ok, why: v.why ?? '', reason };
}
