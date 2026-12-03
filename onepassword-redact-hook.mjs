#!/usr/bin/env node
// PostToolUse hook: redact TOTP/OTP, card, bank and passkey material from 1Password and agentvault results.
//
// NOT INSTALLED. This file is in the repo only. Do not add it to ~/.codex/hooks.json, Claude settings, or any
// host hook file without Josh's recorded approval. A sample snippet lives in hooks-samples/onepassword-redact.hooks.json.
//
// Input is data. Nothing in a tool result is evaluated. Fail closed for 1Password-family tools: if the result
// cannot be inspected, it is withheld. Other tools are left untouched.
//
// Host differences:
//   Claude Code supports updatedMCPToolOutput, so a redacted result can replace the original.
//   Codex cannot rewrite tool output; it can only block and replace the model-visible result with the hook reason.
//   This hook therefore puts the redacted JSON in `reason` for Codex, and in updatedMCPToolOutput for Claude.
import { readFileSync } from 'node:fs';
import {
  decide, isOnePasswordTool, WITHHELD_TEXT, REPLACED_NOTE, MAX_RESPONSE_CHARS,
} from './onepassword-redact.mjs';

const MAX_INPUT = Math.max(MAX_RESPONSE_CHARS + 64_000, 2_100_000);

function parsePayload(raw) {
  const text = String(raw || '').replace(/^\uFEFF/, '');
  if (Buffer.byteLength(text) > MAX_INPUT) throw new Error('hook input too large to inspect');
  const value = JSON.parse(text || '{}');
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('hook input was not an object');
  return value;
}

export function toolNameOf(payload) {
  return payload.tool_name || payload.toolName || payload.tool || '';
}

export function toolResponseOf(payload) {
  if (Object.prototype.hasOwnProperty.call(payload, 'tool_response')) return payload.tool_response;
  if (Object.prototype.hasOwnProperty.call(payload, 'toolResponse')) return payload.toolResponse;
  if (Object.prototype.hasOwnProperty.call(payload, 'result')) return payload.result;
  return undefined;
}

export function eventNameOf(payload) {
  return payload.hookEventName || payload.hook_event_name || payload.event || '';
}

export function isPostToolEvent(payload) {
  const e = eventNameOf(payload);
  if (/post[_-]?tool[_-]?use|after[_-]?tool/i.test(e)) return true;
  if (!e && toolResponseOf(payload) !== undefined) return true;
  return false;
}

export function hostOf(payload, argv = process.argv) {
  const arg = (argv[2] || '').toLowerCase();
  if (arg === 'claude' || arg === 'codex') return arg;
  const hint = `${payload.session_id || ''} ${payload.cwd || ''} ${JSON.stringify(payload).slice(0, 400)}`.toLowerCase();
  if (/\bclaude\b/.test(arg) || payload.host === 'claude') return 'claude';
  if (payload.host === 'codex') return 'codex';
  // Claude Code payloads typically include permission_mode plus hookEventName with camel tool fields from the plugin.
  if (payload.hook_event_name && !payload.hookEventName) return 'claude';
  return 'codex';
}

function reasonFor(decision) {
  if (decision.action === 'withhold') return WITHHELD_TEXT;
  const body = typeof decision.response === 'string' ? decision.response : JSON.stringify(decision.response, null, 2);
  return `${REPLACED_NOTE}\n\n${body}`;
}

export function hookOutput(payload, argv = process.argv) {
  if (!isPostToolEvent(payload)) return { exit: 0, stdout: '' };
  const name = toolNameOf(payload);
  const decision = decide({ toolName: name, toolResponse: toolResponseOf(payload) });
  if (decision.action === 'pass') return { exit: 0, stdout: '' };
  const reason = reasonFor(decision);
  if (hostOf(payload, argv) === 'claude' && decision.action === 'replace') {
    return {
      exit: 0,
      stdout: JSON.stringify({
        hookSpecificOutput: {
          hookEventName: 'PostToolUse',
          updatedMCPToolOutput: decision.response,
          additionalContext: REPLACED_NOTE,
        },
      }) + '\n',
    };
  }
  // Codex (and Claude withhold): block and replace the model-visible result. This does not undo the tool call.
  return {
    exit: 0,
    stdout: JSON.stringify({
      decision: 'block',
      reason,
      hookSpecificOutput: { hookEventName: 'PostToolUse' },
    }) + '\n',
  };
}

function failClosed(err, payload) {
  const name = payload ? toolNameOf(payload) : '';
  if (name && !isOnePasswordTool(name)) return { exit: 0, stdout: '' };
  // Unknown or 1Password-family: withhold rather than let a secret through.
  return {
    exit: 0,
    stdout: JSON.stringify({
      decision: 'block',
      reason: WITHHELD_TEXT,
      hookSpecificOutput: { hookEventName: 'PostToolUse' },
    }) + '\n',
  };
}

export function runHook(raw, argv = process.argv) {
  let payload;
  try {
    payload = parsePayload(raw);
  } catch (err) {
    return failClosed(err, null);
  }
  try {
    return hookOutput(payload, argv);
  } catch (err) {
    return failClosed(err, payload);
  }
}

const isMain = import.meta.url === `file://${process.argv[1]}` || process.argv[1] && process.argv[1].endsWith('onepassword-redact-hook.mjs');
if (isMain && process.env.NODE_TEST !== '1') {
  const raw = readFileSync(0, 'utf8');
  const { exit, stdout } = runHook(raw, process.argv);
  if (stdout) process.stdout.write(stdout);
  process.exit(exit);
}
