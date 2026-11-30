#!/usr/bin/env node
/**
 * Cross-agent UserPromptSubmit / PreInvocation prompt-perfection hook.
 * Local deterministic gap analysis only — zero network calls, zero LLM calls,
 * zero raw prompt logging or storage. Fails open cleanly on any error.
 */
import { createHash } from 'node:crypto';
import { mkdirSync, readdirSync, readFileSync, statSync, unlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const MAX_RAW_BYTES = 65536;
const MAX_STATE_FILES = 100;

const ACK_RE = /^(?:y|yes|yeah|yep|ok|okay|sure|thanks|thank you|thx|proceed|go ahead|continue|approved|approve|done|looks good|lgtm|no|nope|cancel|stop)\W*$/i;
const OPTOUT_RE = /\b(?:raw prompt|verbatim|as-is|skip prompt perfection|no prompt review)\b/i;
const ACTION_VERB_RE = /\b(?:add|build|change|check|compare|create|debug|delete|deploy|draft|edit|explain|fix|implement|improve|inspect|list|make|migrate|optimi[sz]e|plan|refactor|remove|review|run|search|show|summarise|summarize|test|update|upgrade|verify|write)\b/i;

const GAP_LABELS = {
  'vague-scope': 'vague-scope (sharpen open-ended terms like "etc"/"improve"/"fix it" into concrete targets)',
  'missing-verification': 'missing-verification (add concrete tests/checks proving end-to-end behaviour)',
  'missing-constraints': 'missing-constraints (check hard lines, backups, edge cases, and rollback)',
  'missing-output-shape': 'missing-output-shape (deliver answer-first plain English with clear structure)',
  'multi-part-request': 'multi-part-request (decompose into ordered steps so nothing is dropped)',
  'domain-coding': 'domain-coding (read before editing, verify exact paths/symbols, run tests)',
  'domain-clinical': 'domain-clinical (Australian English, clinician sign-off boundary, zero fabricated clinical facts)',
  'domain-writing': 'domain-writing (match audience/tone and honour any punctuation limits)',
};

export function shouldSkipPrompt(text, meta = {}) {
  if (meta && (meta.isSubagent || meta.isBackground || meta.is_subagent || meta.is_background)) {
    return true;
  }
  if (typeof text !== 'string') return true;
  const trimmed = text.trim();
  if (!trimmed) return true;
  if (/^[/!#]/.test(trimmed)) return true;
  if (ACK_RE.test(trimmed)) return true;
  if (OPTOUT_RE.test(trimmed)) return true;
  if (trimmed.length < 16 && !trimmed.includes('?') && !ACTION_VERB_RE.test(trimmed)) {
    return true;
  }
  return false;
}

export function analyzePromptGaps(text) {
  const s = String(text || '');
  const gaps = [];
  const push = (tag) => {
    if (!gaps.includes(tag) && gaps.length < 4) gaps.push(tag);
  };

  if (/\b(?:etc|and stuff|make it good|make it better|improve it|optimi[sz]e|fix it|check everything)\b/i.test(s)) {
    push('vague-scope');
  }
  if (
    /\b(?:build|create|add|fix|implement|change|update|deploy|refactor|hook|feature|script)\b/i.test(s) &&
    !/\b(?:test|verify|check|prove|pass|assert)\b/i.test(s)
  ) {
    push('missing-verification');
  }
  if (
    /\b(?:build|change|config|hook|deploy|delete|remove|mail|email|clinical|patient|database|migration|shared)\b/i.test(s) &&
    !/\b(?:backup|rollback|hard line|constraint|boundary|safe|edge case)\b/i.test(s)
  ) {
    push('missing-constraints');
  }
  if (
    /\b(?:explain|draft|review|analy[sz]e(?:s)?|analys(?:is|es)|compare|summari[sz]e|report|write)\b/i.test(s) &&
    !/\b(?:bullet|table|json|markdown|word|paragraph|concise|short|format)\b/i.test(s)
  ) {
    push('missing-output-shape');
  }
  if (
    s.length > 160 &&
    (/\b(?:and|also|plus)\b/i.test(s) || /(?:^|\n)\s*(?:\d+\.|[-*])\s+/m.test(s))
  ) {
    push('multi-part-request');
  }

  if (/\b(?:code|script|file|repo|git|pr|hook|skill|api|bug|test|function|module)\b/i.test(s)) {
    push('domain-coding');
  } else if (/\b(?:patient|clinical|psychiatr|medication|dose|ward|mental health|triage)\b/i.test(s)) {
    push('domain-clinical');
  } else if (/\b(?:email|letter|draft|prose|post|message|reply)\b/i.test(s)) {
    push('domain-writing');
  }

  return gaps.slice(0, 4);
}

export function buildPerfectionDirective(gaps = []) {
  const hints = gaps.length
    ? `\nDetected prompt gaps to address: ${gaps.map((g) => GAP_LABELS[g] || g).join('; ')}.`
    : '';
  return `<prompt-perfection-protocol>
Before acting, silently run a fast Master-Prompt Perfection pass on Josh's request:
1. Clarify the true objective, scope, dependencies, and any missing pieces or edge cases.
2. Optimise structure for AI execution (Objective, Inputs/Context, Hard Lines & Safety, Ordered Steps, Output Contract, Concrete Verification) and fix any ambiguities using verified local files/rules.
3. If substantive upgrades or additions were identified, surface a compact plain-English "Perfected Brief" (2-5 bullets) showing what you sharpened/added, then immediately execute the perfected master version (pause only for hard lines or blocking ambiguity).${hints}
Advisory only: grants zero new permissions, never crosses Josh's hard lines, and never stores prompt text.
</prompt-perfection-protocol>`;
}

function sha16(text) {
  return createHash('sha256').update(text.trim(), 'utf8').digest('hex').slice(0, 16);
}

function stateDirPath() {
  return process.env.PROMPT_PERFECTOR_STATE_DIR || join(tmpdir(), 'prompt-perfector-state');
}

function safeConvName(convId) {
  const cleaned = String(convId || 'default').replace(/[^A-Za-z0-9_.-]/g, '_').slice(0, 64);
  return cleaned || 'default';
}

function pruneOldStateFiles(dir) {
  try {
    const entries = readdirSync(dir)
      .filter((n) => n.endsWith('.json'))
      .map((name) => {
        const full = join(dir, name);
        try {
          return { full, mtimeMs: statSync(full).mtimeMs };
        } catch {
          return null;
        }
      })
      .filter(Boolean)
      .sort((a, b) => a.mtimeMs - b.mtimeMs);
    while (entries.length > MAX_STATE_FILES) {
      const oldest = entries.shift();
      if (oldest) {
        try { unlinkSync(oldest.full); } catch { /* ignore */ }
      }
    }
  } catch { /* ignore */ }
}

function checkAndUpdateAntigravityDedupe(convId, promptHash) {
  const dir = stateDirPath();
  mkdirSync(dir, { recursive: true });
  const filePath = join(dir, `${safeConvName(convId)}.json`);
  try {
    const existing = JSON.parse(readFileSync(filePath, 'utf8'));
    if (existing && existing.lastPromptHash === promptHash) {
      return true;
    }
  } catch { /* new or unreadable state -> treat as fresh */ }
  writeFileSync(filePath, JSON.stringify({ lastPromptHash: promptHash }) + '\n', 'utf8');
  pruneOldStateFiles(dir);
  return false;
}

export function extractPromptText(host, payload) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return '';
  if (host === 'antigravity') {
    return typeof payload.lastUserInput === 'string' ? payload.lastUserInput : '';
  }
  const cand = payload.prompt ?? payload.user_prompt ?? payload.message ?? payload.text;
  return typeof cand === 'string' ? cand : '';
}

export function formatHostOutput(host, directive) {
  if (host === 'antigravity') {
    return directive
      ? { injectSteps: [{ systemMessage: { systemMessage: directive } }] }
      : {};
  }
  if (host === 'codex') {
    return directive
      ? { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: directive } }
      : null;
  }
  if (host === 'claude') {
    return directive
      ? { hookSpecificOutput: { hookEventName: 'UserPromptSubmit', additionalContext: directive } }
      : { continue: true, suppressOutput: true };
  }
  return null;
}

export function handleEvent(host, raw, options = {}) {
  const normalizedHost = String(host || '').toLowerCase();
  if (!['antigravity', 'codex', 'claude'].includes(normalizedHost)) {
    return null;
  }
  if (typeof raw !== 'string' || Buffer.byteLength(raw, 'utf8') > MAX_RAW_BYTES) {
    return formatHostOutput(normalizedHost, null);
  }
  let payload;
  try {
    payload = JSON.parse(raw);
  } catch {
    return formatHostOutput(normalizedHost, null);
  }
  const text = extractPromptText(normalizedHost, payload);
  if (shouldSkipPrompt(text, payload)) {
    return formatHostOutput(normalizedHost, null);
  }
  if (normalizedHost === 'antigravity' && !options.skipDedupe) {
    const convId = payload.conversationId || 'default';
    const promptHash = sha16(text);
    if (checkAndUpdateAntigravityDedupe(convId, promptHash)) {
      return {};
    }
  }
  const gaps = analyzePromptGaps(text);
  const directive = buildPerfectionDirective(gaps);
  return formatHostOutput(normalizedHost, directive);
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const host = String(process.argv[2] || '').toLowerCase();
  try {
    const raw = readFileSync(0, 'utf8');
    const out = handleEvent(host, raw);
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
