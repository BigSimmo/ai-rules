#!/usr/bin/env node
// Hermes local PreToolUse mail-guard adapter around shared ai-rules/mail-guard.mjs.
// Hermes cannot show Josh an interactive ask prompt from pre_tool_call, so any hit refuses
// (fail closed on malformed JSON or runtime errors) with {"action":"block","message":...} + exit 2.
import { readFileSync } from 'node:fs';
import { mailDecision } from './mail-guard.mjs';

const CRASH = 'Mail guardrail: the guard failed while checking this call, so it was refused. Nothing was sent.';

function block(message, code = 2) {
  try { process.stderr.write(message + '\n'); } catch {}
  process.stdout.write(JSON.stringify({ action: 'block', message }) + '\n');
  process.exitCode = code;
}

try {
  const raw = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
  let payload;
  try {
    payload = JSON.parse(raw || '{}');
  } catch {
    payload = null;
  }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    block('Mail guardrail: malformed hook payload, so the call was refused. Nothing was sent.');
  } else {
    const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
    const toolName = String(payload.tool_name ?? payload.toolName ?? call.name ?? '');
    const toolInput = [payload.tool_input, payload.toolInput, payload.args, call.args].find(
      v => v && typeof v === 'object' && !Array.isArray(v),
    ) || {};
    const decision = mailDecision({ tool_name: toolName, tool_input: toolInput }, { refused: true });
    // A saved draft's sender and recipients live in Outlook, not in the hook payload.
    // Telegram approval cannot override the hard mail block, so fail closed on this route.
    if (decision?.hard) {
      block(decision.message);
    } else if (/^mcp__outlook[-_]local__outlook_send_draft$/i.test(toolName)) {
      block('Mail guardrail: this hook cannot verify the saved draft’s sender and recipients. Nothing was sent; leave the draft unsent.');
    } else if (decision && /^mcp__outlook[-_]local__outlook_(?:send|reply|forward)$/i.test(toolName)) {
      process.stdout.write('{}\n');
    } else if (decision) {
      block(decision.message);
    } else {
      process.stdout.write('{}\n');
    }
  }
} catch (error) {
  try { process.stderr.write(`${CRASH} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
  block(CRASH);
}
