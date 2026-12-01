#!/usr/bin/env node
/**
 * Cross-agent UserPromptSubmit / PreInvocation Paperclip auto-routing hook (v1).
 * Zero network calls, zero LLM calls, zero raw prompt logging. Fails open cleanly.
 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const MAX_RAW_BYTES = 65536;
const SENTINEL = '<paperclip-routing';

const RE = {
  commandPrefix: /^\/(?!paperclip\b)[a-z0-9_-]+/i,
  optOut: /\b(?:no|skip|without|avoid|never\s+use)\s+paperclip\b|\b(?:do\s+not|don['’]?t|never)\s+(?:use|route|send|put|track|create|open|log)\b[^.!?\n]{0,60}\bpaperclip\b/i,
  negatedPeer: /\b(?:do\s+not|don['’]?t|never|no\s+need\s+to)\s+(?:ask|tell|have|hand(?:\s+(?:this|it|that))?\s*(?:off|over)|delegate|assign|ping|route|send|coordinate|check\s+with|consult|involve|escalate(?:\s+to)?)\b[^.!?\n]{0,50}\b(?:codex|claude(?:\s+code|-cli)?|grok(?:bot)?|hermes(?:\s+cloud|\s+local)?|openclaw(?:\s+cloud|\s+local)?|antigravity|agy|dot|another\s+agent|other\s+agents?|other\s+bots?)\b/i,
  ack: /^(?:ok(?:ay)?|k|yes|yep|yeah|no|nope|thanks|thank\s+you|thx|got\s+it|sounds\s+good|go\s+ahead|proceed|continue|done)[.!?\s]*$/i,
  waHealthOrPhi: /\b(?:wa\s+health|health\.wa\.gov\.au|healthwa|umrn|medicare|ihi\s*(?:number|id|#|:)|patient|clinical\s+note|referral|discharge\s+summary|outlook\s+drafts?)\b/i,
  explicitPaperclip: /\bpaperclip\b|^\/paperclip\b/i,
  peerActionVerb: /\b(?:ask|tell|hand(?:\s+(?:this|it|that))?\s*(?:off|over)|delegate|assign|ping|route|send|coordinate|check\s+with|consult|involve|escalate(?:\s+to)?)\b/i,
  havePeerAct: /\bhave\s+(?:codex|claude(?:\s+code|-cli)?|grok(?:bot|\s+(?:cli|bot))?|hermes(?:\s+cloud|\s+local)?|openclaw(?:\s+cloud|\s+local)?|antigravity|agy|dot|another\s+agent|other\s+agents?|other\s+bots?)\s+(?:review|check|audit|investigate|debug|fix|implement|handle|run|test|verify|look\s+at|take\s+(?:a\s+look|over)|work\s+on|draft|write|build|deploy|inspect|triage|do|help)\b/i,
  directGrokDelegation: /\b(?:ask|tell|delegate\s+to|assign(?:\s+(?:this|it))?\s+to|ping|route(?:\s+(?:this|it))?\s+to|send(?:\s+(?:this|it))?\s+to|hand(?:\s+(?:this|it|that))?\s*(?:off|over)\s+to|check\s+with|consult|involve|escalate\s+to)\s+grok\b/i,
  peerAgentName: /\b(?:codex|claude(?:\s+code|-cli)?|grokbot|grok\s+(?:cli|bot)|hermes(?:\s+cloud|\s+local)?|openclaw(?:\s+cloud|\s+local)?|antigravity|agy|dot|another\s+agent|other\s+agents?|other\s+bots?)\b/i,
  multiAgentCue: /\b(?:second\s+opinion|independent\s+review|cross[- ]?agent|multi[- ]?agent|parallel\s+agents?|stuck\s+(?:and\s+need|on\s+this|with\s+this)|need\s+help\s+from\s+(?:another|other)\s+agent|multi[- ]?sessions?|multiple\s+sessions|several\s+sessions|across\s+sessions|long[- ]running)\b/i,
};

export function evaluateRouting(text, meta = {}) {
  if (
    meta &&
    (meta.isSubagent ||
      meta.isBackground ||
      meta.is_subagent ||
      meta.is_background ||
      meta.parent_session_id ||
      meta.parentSessionId)
  ) {
    return { trigger: false, reason: 'skip:subagent_or_background' };
  }
  const existingCtx =
    typeof meta?.existing_context === 'string'
      ? meta.existing_context
      : typeof meta?.existingContext === 'string'
        ? meta.existingContext
        : '';
  if (existingCtx.includes(SENTINEL) || (typeof text === 'string' && text.includes(SENTINEL))) {
    return { trigger: false, reason: 'skip:already_injected' };
  }
  if (typeof text !== 'string' || Buffer.byteLength(text, 'utf8') > MAX_RAW_BYTES) {
    return { trigger: false, reason: 'skip:invalid_or_oversized' };
  }
  const trimmed = text.trim();
  if (!trimmed) return { trigger: false, reason: 'skip:empty' };
  if (RE.commandPrefix.test(trimmed)) return { trigger: false, reason: 'skip:command_prefix' };
  if (RE.optOut.test(trimmed)) return { trigger: false, reason: 'skip:explicit_opt_out' };
  if (RE.ack.test(trimmed)) return { trigger: false, reason: 'skip:acknowledgement' };
  if (RE.waHealthOrPhi.test(trimmed)) return { trigger: false, reason: 'skip:wa_health_or_phi' };

  if (RE.explicitPaperclip.test(trimmed)) {
    return { trigger: true, reason: 'trigger:explicit_paperclip' };
  }
  let sawNegatedPeer = false;
  for (const clause of trimmed.split(/[.!?\n;]+/)) {
    if (!clause.trim()) continue;
    if (RE.negatedPeer.test(clause)) {
      sawNegatedPeer = true;
      continue;
    }
    if (
      (RE.peerActionVerb.test(clause) && RE.peerAgentName.test(clause)) ||
      RE.havePeerAct.test(clause) ||
      RE.directGrokDelegation.test(clause)
    ) {
      return { trigger: true, reason: 'trigger:peer_delegation' };
    }
  }
  if (RE.multiAgentCue.test(trimmed)) {
    return { trigger: true, reason: 'trigger:multi_agent_cue' };
  }
  if (sawNegatedPeer) {
    return { trigger: false, reason: 'skip:explicit_opt_out' };
  }
  return { trigger: false, reason: 'skip:no_cross_agent_signal' };
}

export function buildRoutingDirective(reason) {
  return [
    `<paperclip-routing v="1" reason="${reason}">`,
    'Auto-use Paperclip when: (1) Josh asks to involve/delegate/check with another agent; (2) you are stuck after 2 failed attempts or need another agent’s tool/repo/second-opinion; (3) work splits cleanly across parallel sub-issues (parentId); (4) work spans sessions (>5 min; >24h auto-mirrors to Notion).',
    'Active roster (skip interactive-only claude-desktop and any paused seat): codex (coding/reviews), claude-cli (coding/debug), antigravity (IDE/research), grokbot (research), hermes-cloud (CEO/cloud via Tailscale), hermes-local (PC/backup), openclaw-local / openclaw-cloud (browser ops).',
    'Atomic safe handoff (never hit 409 Conflict): use Paperclip MCP (comment -> release -> update assignee -> wake) or `node C:\\Users\\joshs\\.paperclip\\scripts\\paperclip-handoff.mjs handoff --from <you> --to <peer> --issue <id> --comment "..."`. Hard boundary: zero WA Health/PHI or secrets in Paperclip; Josh approves hard lines.',
    '</paperclip-routing>',
  ].join('\n');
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

export async function handleEvent(host, raw) {
  const normalizedHost = String(host || '').toLowerCase();
  if (!['antigravity', 'codex', 'claude'].includes(normalizedHost)) return null;
  if (typeof raw !== 'string' || Buffer.byteLength(raw, 'utf8') > MAX_RAW_BYTES) {
    return formatHostOutput(normalizedHost, null);
  }
  const cleanRaw = raw.charCodeAt(0) === 0xfeff ? raw.slice(1) : raw;
  let payload;
  try {
    payload = JSON.parse(cleanRaw);
  } catch {
    return formatHostOutput(normalizedHost, null);
  }
  const text = extractPromptText(normalizedHost, payload);
  const gate = evaluateRouting(text, payload);
  if (!gate.trigger) {
    return formatHostOutput(normalizedHost, null);
  }
  return formatHostOutput(normalizedHost, buildRoutingDirective(gate.reason));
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
