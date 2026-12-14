#!/usr/bin/env node
/**
 * Cross-agent UserPromptSubmit / PreInvocation Paperclip auto-routing hook (v1).
 * Zero network calls, zero LLM calls, zero raw prompt logging. Fails open cleanly.
 */
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { checkPatientData } from '../patient-filter.mjs';

const MAX_RAW_BYTES = 65536;
const SENTINEL = '<paperclip-routing';

const AGENT = String.raw`(?:codex|claude(?:\s+code|-cli)?|grok(?:bot|\s+(?:cli|bot))?|hermes(?:[- ](?:cloud|local))?|openclaw(?:[- ](?:cloud|local))?|antigravity|agy|dot|(?:an?other|a\s+peer)\s+agent|other\s+(?:agents?|bots?))`;
const REQUEST = String.raw`^(?:(?:please|then)\s+)*(?:(?:can|could|would|will)\s+(?:you|we)\s+(?:please\s+)?|(?:we|i)\s+(?:need|want)\s+(?:you\s+)?to\s+)?`;
const RE = {
  commandPrefix: /^\/(?!paperclip\b)[a-z0-9_-]+/i,
  optOut: /\b(?:no|skip|without|avoid|never\s+use)\s+paperclip\b|\b(?:do\s+not|don['’]t|never)\s+(?:use|route|send|put|track|create|open|log)\b[^.!?\n]{0,60}\bpaperclip\b/i,
  noDelegation: /\b(?:no\s+(?:delegation|subagents?|handoffs?)|(?:handle|do|keep)\s+(?:(?:it|this|the\s+work)\s+(?:yourself|locally)|this\s+in\s+(?:this\s+chat|house))|(?:without|avoid)\s+(?:delegat(?:ion|ing)|(?:using\s+|asking\s+|involving\s+)?(?:subagents?|another\s+agent|other\s+agents?))|(?:do\s+not|don['’]t|never|no\s+need\s+to)\s+(?:(?:delegate|handoff|hand\s+off|escalate)(?:\s+(?:this|it|the\s+task))?(?=\s*(?:[,;.!?\n]|$)|\s+(?:and\b|to\s+(?:another|other|any)\b))|(?:ask|tell|have|use|involve|consult|ping|spawn)\s+(?:(?:an?\s+)?subagents?|(?:another|other|any(?:\s+other)?)\s+agents?)))\b/i,
  negation: new RegExp(REQUEST + String.raw`(?:do\s+not|don['’]t|never|no\s+need\s+to)\s+`, 'i'),
  ack: /^(?:ok(?:ay)?|k|yes|yep|yeah|no|nope|thanks|thank\s+you|thx|got\s+it|sounds\s+good|go\s+ahead|proceed|continue|done)[.!?\s]*$/i,
  privateOrSecretMarker: /<private\b|\b(?:(?:api|private)\s+keys?|credentials?|passwords?|secrets?)\b/i,
  quotedText: /(^\s*>\s?.*$)|\x60{3}[\s\S]*?(?:\x60{3}|(?![\s\S]))|~{3}[\s\S]*?(?:~{3}|(?![\s\S]))|\x60[^\x60\n]*\x60|"[^"\n]*"|“[^”\n]*”|‘[^’\n]*’|(?<![\w])'[^'\n]+'(?![\w])/gm,
  explicitPaperclip: new RegExp(REQUEST + String.raw`(?:use\s+(?:the\s+)?paperclip\b|(?:check|list|show|find|open)\s+(?:me\s+)?(?:the\s+)?paperclip\s+(?:status|(?:open\s+)?issues?|tasks?|board|inbox)\b|(?:create|assign|reassign|update|close|log|claim)\s+(?:(?:a|an|the|this|that)\s+)?paperclip\s+(?:issues?|tasks?)\b|(?:assign|reassign|delegate|handoff|hand\s+(?:it\s+|this\s+)?off|route|send|track|file|create|update|close|log|record|post|claim|wake)\b[^.!?\n]{0,80}\b(?:in|on|to|via|through|using)\s+paperclip\b)`, 'i'),
  peerDelegation: new RegExp(REQUEST + String.raw`(?:(?:ask|tell|ping|consult|involve|check\s+with)\s+|(?:delegate|assign|send|route|escalate)(?:\s+(?:this|it|the\s+task))?\s+to\s+|hand(?:\s+(?:this|it|that))?\s*(?:off|over)\s+to\s+)` + AGENT + String.raw`\b`, 'i'),
  havePeerAct: new RegExp(REQUEST + String.raw`have\s+` + AGENT + String.raw`\s+(?:review|check|audit|investigate|debug|fix|implement|handle|run|test|verify|look\s+at|take\s+(?:a\s+look|over)|work\s+on|draft|write|build|deploy|inspect|triage|do|help)\b`, 'i'),
  workRequest: new RegExp(REQUEST + String.raw`(?:add|check|debug|edit|fix|implement|investigate|review|run|test|update|verify|write)\b`, 'i'),
  andBoundary: /(?:,\s*|\s)and\s+/i,
  // A trailing time reference is a modifier of the first instruction.
  timeReference: /\b(?:before|after)\s+(?:(?:the|our|my)\s+)?[a-z]+\s*$/i,
  embeddedClause: /\b(?:after|because|before|how|if|so|that\s+(?:asks?|mentions?|says?)|until|when|where|whether|while|who|why)\b/i,
  multiAgentCue: new RegExp(REQUEST + String.raw`(?:(?:get|seek|request|arrange)\s+(?:(?:a|an)\s+)?(?:second\s+opinion|independent\s+review)\b|(?:run|use|dispatch|spawn)\s+(?:parallel\s+|multiple\s+)(?:sub)?agents?\b|(?:track|checkpoint|resume)\b[^.!?\n]{0,80}\b(?:multi[- ]sessions?|across\s+sessions|later)\b|keep\b[^.!?\n]{0,60}\b(?:alive|open)\s+across\s+sessions\b|(?:i(?:'m|\s+am)\s+stuck\s+and\s+)?(?:need|want)\s+help\s+from\s+(?:another|other)\s+agents?\b)`, 'i'),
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
  if (RE.ack.test(trimmed)) return { trigger: false, reason: 'skip:acknowledgement' };
  if (RE.privateOrSecretMarker.test(trimmed) || checkPatientData(trimmed, { tier: 'paperclip_write' }).blocked) {
    return { trigger: false, reason: 'skip:secret_or_phi' };
  }

  // Inspect live request text, leaving examples and pasted excerpts out of the advisory trigger.
  const request = trimmed.replace(RE.quotedText, (quote) => quote.replace(/[^\r\n]/g, ' ')).trim();
  if (RE.optOut.test(request) || RE.noDelegation.test(request)) {
    return { trigger: false, reason: 'skip:explicit_opt_out' };
  }
  if (/^\/paperclip\b/i.test(request)) {
    return { trigger: true, reason: 'trigger:explicit_paperclip' };
  }
  let sawNegation = false;
  for (const part of request.split(/[.!?\n;]+|,\s+(?=(?:but|then|instead)\b)/i)) {
    const clause = part.trim().replace(/^(?:(?:but|instead)\s+|[-*]\s+|\d+\)\s+)/i, '');
    if (RE.negation.test(clause)) {
      sawNegation = true;
      continue;
    }
    if (RE.explicitPaperclip.test(clause)) return { trigger: true, reason: 'trigger:explicit_paperclip' };
    if (RE.peerDelegation.test(clause) || RE.havePeerAct.test(clause)) {
      return { trigger: true, reason: 'trigger:peer_delegation' };
    }
    if (RE.multiAgentCue.test(clause)) return { trigger: true, reason: 'trigger:multi_agent_cue' };
    // An explicit peer request can follow a work instruction in the same sentence.
    // Keep the work-instruction anchor so an incidental mention of "and ask" stays quiet.
    if (RE.workRequest.test(clause)) {
      const parts = clause.split(RE.andBoundary);
      for (let index = 1; index < parts.length; index += 1) {
        const followUp = parts[index];
        if (RE.embeddedClause.test(parts[index - 1].replace(RE.timeReference, '')) || RE.negation.test(followUp)) break;
        if (RE.peerDelegation.test(followUp) || RE.havePeerAct.test(followUp)) {
          return { trigger: true, reason: 'trigger:peer_delegation' };
        }
      }
    }
  }
  if (sawNegation) return { trigger: false, reason: 'skip:explicit_opt_out' };
  return { trigger: false, reason: 'skip:no_cross_agent_signal' };
}

export function buildRoutingDirective(reason) {
  return [
    `<paperclip-routing v="1" reason="${reason}">`,
    'Advisory only. Keep any Paperclip action within the request and existing authority. Paperclip holds every task, every request to another agent and the discussion about it (one issue per task, one owner; Paperclip wakes the assignee). Hand off to a peer with relevant capability or access, split independent parallel work into child issues (parentId), and keep work that resumes across sessions on its original issue. Quick in-session steps of a task already tracked in Paperclip need no issue of their own. Honour a no-delegation request: the work stays with you, still on its issue. After failures, diagnose with evidence and use an authorised alternative when available. Escalate to a peer only when they can advance the work. Reuse the original task reference and include the deliverable, current evidence and next action.',
    'Crosswalk is only Josh\'s crosswalk.to inbox and mail, posts reaching Grok Bot and Dot (naming their JOSA issue), and the map: send no agent request, new task, deferred item or lesson there. Deferred (parked) work is one unassigned Backlog task in the Paperclip Deferred project (resume: move to To do and assign; close: Done or Cancelled with a reason). New lessons are one task each in the Paperclip Lessons project; the Crosswalk lessons table is read-only legacy. Notes go to Supermemory, secrets to 1Password, files to Drive. Temporary fallback only: any agent may use Crosswalk while Paperclip is down; such a post names its JOSA issue and its result is copied there.',
    'Active roster (skip interactive-only claude-desktop and any paused seat): codex (coding/reviews), claude-cli (coding/debug), antigravity (IDE/research), grokbot (research), hermes-cloud (CEO/cloud via Tailscale), hermes-local (PC/backup), openclaw-local / openclaw-cloud (browser ops).',
    'Use the supported handoff sequence: Paperclip MCP (comment, release your own active lock, reassign, verify the new owner) or `node C:\\Users\\joshs\\.paperclip\\scripts\\paperclip-handoff.mjs handoff --from <you> --to <peer> --issue <id> --comment "..."`. Paperclip schedules the assignment wake. Check the existing task and delivery evidence before retrying. WA Health and work-mail content may go into Paperclip (Josh, 10 Dec 2026); keep patient documents that carry a UMRN/MRN together with a patient name, and secrets, out of Paperclip. Josh approves hard lines.',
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
