#!/usr/bin/env node
/**
 * Cross-agent UserPromptSubmit / PreInvocation prompt-perfection hook (v2).
 * Driven by rules/prompt-perfector-gate.json for 100% JS/Python parity.
 * Zero network calls, zero LLM calls, zero raw prompt logging. Fails open cleanly.
 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const GATE_PATH = new URL('../rules/prompt-perfector-gate.json', import.meta.url);
const GATE = JSON.parse(readFileSync(GATE_PATH, 'utf8'));

const MAX_RAW_BYTES = GATE.max_raw_bytes ?? 65536;
const THRESHOLD = GATE.threshold ?? 4;
const SENTINEL = GATE.sentinel ?? '<prompt-perfection-protocol';
const LIMITS = GATE.limits ?? {};
const WEIGHTS = GATE.weights ?? {};
const GAP_LABELS = GATE.gap_tags ?? {};
const MAX_STATE_FILES = 100;

const RE = {
  commandPrefix: new RegExp(GATE.patterns.command_prefix),
  optOutPhrase: new RegExp(GATE.patterns.opt_out_phrase, 'i'),
  optOutRawDirective: new RegExp(GATE.patterns.opt_out_raw_directive, 'i'),
  forceOn: new RegExp(GATE.patterns.force_on, 'i'),
  forceOnStrip: new RegExp(GATE.patterns.force_on_strip, 'i'),
  ack: new RegExp(GATE.patterns.ack, 'i'),
  simpleQStart: new RegExp(GATE.patterns.simple_q_start, 'i'),
  complexVerb: new RegExp(GATE.patterns.complex_verb, 'i'),
  substantiveVerb: new RegExp(GATE.patterns.substantive_verb, 'gi'),
  sequencing: new RegExp(GATE.patterns.sequencing, 'i'),
  archDesign: new RegExp(GATE.patterns.arch_design, 'i'),
  systems: new RegExp(GATE.patterns.systems, 'gi'),
  paths: new RegExp(GATE.patterns.paths, 'g'),
  highRisk: new RegExp(GATE.patterns.high_risk, 'i'),
  vagueScope: new RegExp(GATE.patterns.vague_scope, 'i'),
  deliverable: new RegExp(GATE.patterns.deliverable, 'i'),
  listItem: new RegExp(GATE.patterns.list_item, 'gm'),
  sentenceBreak: new RegExp(GATE.patterns.sentence_break, 'g'),
};

const GAP_TESTS = {
  vagueScope: new RegExp(GATE.patterns.vague_scope, 'i'),
  missingVerifVerb: /\b(?:build|create|add|fix|implement|change|update|deploy|refactor|migrate|consolidate|hook|feature|script)\b/i,
  hasVerifTerm: /\b(?:test|verify|check|prove|pass|assert)\b/i,
  missingConstVerb: /\b(?:build|change|config|hook|deploy|delete|remove|mail|email|clinical|patient|database|migration|shared|refactor)\b/i,
  hasConstTerm: /\b(?:backup|rollback|hard[- ]line|constraint|boundary|safe|edge[- ]case)\b/i,
  shapeVerb: /\b(?:explain|draft|review|analy[sz]e(?:s)?|analys(?:is|es)|compare|summari[sz]e|report|audit|propose|design)\b/i,
  hasShapeTerm: new RegExp(GATE.patterns.output_shape, 'i'),
  clinicalDomain: /\b(?:patient|clinical|psychiatr\w*|medication|dose|dosing|ward|mental\s+health|triage|wa\s+health)\b/i,
};

function skipResult(reason, score = 0, signals = []) {
  return { trigger: false, score, reason, signals, body: '' };
}

export function evaluateGate(text, meta = {}) {
  if (meta && (meta.isSubagent || meta.isBackground || meta.is_subagent || meta.is_background || meta.parent_session_id || meta.parentSessionId)) {
    return skipResult('skip:subagent_or_background');
  }
  const existingCtx = typeof meta?.existing_context === 'string' ? meta.existing_context : (typeof meta?.existingContext === 'string' ? meta.existingContext : '');
  if (existingCtx.includes(SENTINEL) || (typeof text === 'string' && text.includes(SENTINEL))) {
    return skipResult('skip:already_injected');
  }
  if (typeof text !== 'string' || Buffer.byteLength(text, 'utf8') > MAX_RAW_BYTES) {
    return skipResult('skip:invalid_or_oversized');
  }
  const trimmed = text.trim();
  if (!trimmed) {
    return skipResult('skip:empty');
  }

  // Stage 1: Explicit opt-out & command prefix (highest user precedence)
  if (RE.commandPrefix.test(trimmed)) {
    return skipResult('skip:command_prefix');
  }
  if (RE.optOutPhrase.test(trimmed) || RE.optOutRawDirective.test(trimmed)) {
    return skipResult('skip:explicit_opt_out');
  }

  // Stage 2: Explicit force-on override
  if (RE.forceOn.test(trimmed)) {
    const body = trimmed.replace(RE.forceOnStrip, '').trim();
    return { trigger: true, score: 100, reason: 'trigger:force_override', signals: ['force_override'], body };
  }

  // Stage 3: Fast simple-prompt skips
  if (RE.ack.test(trimmed)) {
    return skipResult('skip:acknowledgement');
  }
  const words = trimmed.split(/\s+/).filter(Boolean);
  const wc = words.length;
  const lines = trimmed.split(/\r?\n/).filter((l) => l.trim().length > 0);
  const lc = lines.length;

  if (wc <= (LIMITS.short_utterance_max_words ?? 5) && lc === 1) {
    return skipResult('skip:short_utterance');
  }
  if (
    lc === 1 &&
    wc <= (LIMITS.simple_question_max_words ?? 14) &&
    trimmed.endsWith('?') &&
    RE.simpleQStart.test(trimmed) &&
    !RE.complexVerb.test(trimmed) &&
    !RE.sequencing.test(trimmed)
  ) {
    return skipResult('skip:simple_question');
  }

  // Stage 4: Weighted deterministic scorer
  let score = 0;
  const signals = [];

  if (wc >= (WEIGHTS.len_xl_min_words ?? 80)) {
    score += WEIGHTS.len_xl ?? 3;
    signals.push('len_xl');
  } else if (wc >= (WEIGHTS.len_long_min_words ?? 35)) {
    score += WEIGHTS.len_long ?? 2;
    signals.push('len_long');
  } else if (wc >= (WEIGHTS.len_med_min_words ?? 18)) {
    score += WEIGHTS.len_med ?? 1;
    signals.push('len_med');
  }

  const listMatches = trimmed.match(RE.listItem) || [];
  const sentenceMatches = trimmed.match(RE.sentenceBreak) || [];
  if (lc >= 2 || listMatches.length >= 2 || sentenceMatches.length >= 2) {
    score += WEIGHTS.structured_multi ?? 2;
    signals.push('structured_multi');
  }

  const verbMatches = new Set((trimmed.match(RE.substantiveVerb) || []).map((v) => v.toLowerCase()));
  if (verbMatches.size >= 2 || RE.sequencing.test(trimmed)) {
    score += WEIGHTS.multi_clause ?? 2;
    signals.push('multi_clause');
  }

  const hasArch = RE.archDesign.test(trimmed);
  if (hasArch) {
    score += WEIGHTS.arch_design ?? 2;
    signals.push('arch_design');
  }

  const sysHits = new Set(
    (trimmed.match(RE.systems) || []).map((s) => s.trim().toLowerCase().split(/\s+/)[0]),
  );
  const pathHits = new Set(trimmed.match(RE.paths) || []);
  if (sysHits.size >= 2 || pathHits.size >= 2) {
    score += WEIGHTS.multi_system ?? 2;
    signals.push('multi_system');
  }

  if (RE.highRisk.test(trimmed)) {
    score += WEIGHTS.high_risk ?? 2;
    signals.push('high_risk');
  }

  if (wc >= (LIMITS.vague_min_words ?? 8) && RE.vagueScope.test(trimmed)) {
    score += WEIGHTS.vague_scope ?? 1;
    signals.push('vague_scope');
  }

  if (RE.deliverable.test(trimmed)) {
    score += WEIGHTS.deliverable ?? 1;
    signals.push('deliverable');
  }

  // Simple-prompt negative penalties
  if (lc === 1 && trimmed.endsWith('?') && wc <= (LIMITS.simple_question_penalty_max_words ?? 16) && !hasArch && verbMatches.size < 2) {
    score += WEIGHTS.simple_question_penalty ?? -3;
    signals.push('simple_q_penalty');
  }
  if (wc <= (LIMITS.short_tactical_penalty_max_words ?? 7) && !hasArch && lc === 1) {
    score += WEIGHTS.short_tactical_penalty ?? -3;
    signals.push('short_tactical_penalty');
  }

  if (score >= THRESHOLD) {
    return { trigger: true, score, reason: 'trigger:complex', signals, body: trimmed };
  }
  return skipResult('skip:below_threshold', score, signals);
}

export function shouldSkipPrompt(text, meta = {}) {
  return !evaluateGate(text, meta).trigger;
}

export function analyzePromptGaps(text) {
  const s = String(text || '');
  const maxGaps = LIMITS.max_gaps ?? 3;
  const gaps = [];
  const push = (tag) => {
    if (!gaps.includes(tag) && gaps.length < maxGaps) gaps.push(tag);
  };

  if (GAP_TESTS.vagueScope.test(s)) push('vague-scope');
  if (GAP_TESTS.missingVerifVerb.test(s) && !GAP_TESTS.hasVerifTerm.test(s)) push('missing-verification');
  if (GAP_TESTS.missingConstVerb.test(s) && !GAP_TESTS.hasConstTerm.test(s)) push('missing-constraints');
  if (GAP_TESTS.shapeVerb.test(s) && !GAP_TESTS.hasShapeTerm.test(s)) push('missing-output-shape');
  if (GAP_TESTS.clinicalDomain.test(s)) push('domain-clinical');

  return gaps.slice(0, maxGaps);
}

export function buildPerfectionDirective(gaps = [], _reason = 'trigger:complex') {
  const maxGaps = LIMITS.max_gaps ?? 3;
  const cleanGaps = gaps.slice(0, maxGaps);
  const gapSuffix = cleanGaps.length
    ? ` Focus: ${cleanGaps.map((g) => GAP_LABELS[g] || g).join('; ')}.`
    : '';
  return `<prompt-perfection-protocol v="2">\nComplex request detected. Before acting, silently clarify true goal, edge cases, hard lines, and verification. Show a 2-5 bullet "Perfected Brief" only when it adds material clarity and the requested output format permits it. Then act (pause only for hard lines or blocking ambiguity; if asked only to draft/review a prompt, return it without executing). Advisory only; zero new permissions.${gapSuffix}\n</prompt-perfection-protocol>`;
}

async function checkAndUpdateAntigravityDedupe(convId, text) {
  const [{ createHash }, fs, os, path] = await Promise.all([
    import('node:crypto'),
    import('node:fs'),
    import('node:os'),
    import('node:path'),
  ]);
  const promptHash = createHash('sha256').update(text.trim(), 'utf8').digest('hex').slice(0, 16);
  const dir = process.env.PROMPT_PERFECTOR_STATE_DIR || path.join(os.tmpdir(), 'prompt-perfector-state');
  fs.mkdirSync(dir, { recursive: true });
  const cleaned = String(convId || 'default').replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 64) || 'default';
  const filePath = path.join(dir, `${cleaned}.json`);
  try {
    const existing = JSON.parse(fs.readFileSync(filePath, 'utf8'));
    if (existing && existing.lastPromptHash === promptHash) return true;
  } catch { /* fresh state */ }
  fs.writeFileSync(filePath, JSON.stringify({ lastPromptHash: promptHash }) + '\n', 'utf8');
  try {
    const entries = fs.readdirSync(dir)
      .filter((n) => n.endsWith('.json'))
      .map((name) => {
        const full = path.join(dir, name);
        try { return { full, mtimeMs: fs.statSync(full).mtimeMs }; } catch { return null; }
      })
      .filter(Boolean)
      .sort((a, b) => a.mtimeMs - b.mtimeMs);
    while (entries.length > MAX_STATE_FILES) {
      const oldest = entries.shift();
      if (oldest) { try { fs.unlinkSync(oldest.full); } catch {} }
    }
  } catch {}
  return false;
}

export function extractPromptText(host, payload) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return '';
  if (host === 'antigravity') return typeof payload.lastUserInput === 'string' ? payload.lastUserInput : '';
  const cand = payload.prompt ?? payload.user_prompt ?? payload.message ?? payload.text;
  return typeof cand === 'string' ? cand : '';
}

export function formatHostOutput(host, directive) {
  if (host === 'antigravity') {
    return directive ? { injectSteps: [{ systemMessage: { systemMessage: directive } }] } : {};
  }
  if (host === 'codex') {
    return directive ? { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: directive } } : null;
  }
  if (host === 'claude') {
    return directive
      ? { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: directive } }
      : { continue: true, suppressOutput: true };
  }
  return null;
}

export async function handleEvent(host, raw, options = {}) {
  const normalizedHost = String(host || '').toLowerCase();
  if (!['antigravity', 'codex', 'claude'].includes(normalizedHost)) return null;
  if (typeof raw !== 'string' || Buffer.byteLength(raw, 'utf8') > MAX_RAW_BYTES) {
    return formatHostOutput(normalizedHost, null);
  }
  let payload;
  try {
    const cleanRaw = raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw;
    payload = JSON.parse(cleanRaw);
  } catch {
    return formatHostOutput(normalizedHost, null);
  }
  const text = extractPromptText(normalizedHost, payload);
  const gate = evaluateGate(text, payload);
  if (!gate.trigger) {
    return formatHostOutput(normalizedHost, null);
  }
  // Codex dedupes only when the payload names a session or thread. Without an id there is no safe key
  // (a shared 'default' would silence the directive across unrelated sessions), so it always injects.
  const codexKey = normalizedHost === 'codex' ? (payload.session_id || payload.thread_id) : null;
  if (((normalizedHost === 'antigravity') || (normalizedHost === 'codex' && codexKey)) && !options.skipDedupe) {
    const convId = normalizedHost === 'codex'
      ? `codex-${codexKey}`
      : (payload.conversationId || 'default');
    if (await checkAndUpdateAntigravityDedupe(convId, text)) {
      return formatHostOutput(normalizedHost, null);
    }
  }
  const gaps = analyzePromptGaps(gate.body || text);
  const directive = buildPerfectionDirective(gaps, gate.reason);
  return formatHostOutput(normalizedHost, directive);
}

if (process.argv[1] && import.meta.url.toLowerCase() === pathToFileURL(process.argv[1]).href.toLowerCase()) {
  const host = String(process.argv[2] || '').toLowerCase();
  try {
    const raw = readFileSync(0, 'utf8');
    const out = await handleEvent(host, raw);
    if (out !== null) {
      process.stdout.write(JSON.stringify(out) + '\n');
    }
  } catch {
    const fallback = formatHostOutput(host, null);
    if (fallback !== null) {
      process.stdout.write(JSON.stringify(fallback) + '\n');
    }
  }
}
