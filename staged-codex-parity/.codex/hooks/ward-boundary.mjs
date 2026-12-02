#!/usr/bin/env node
// Codex boundary adapter. Native matcher/loading is separately evidenced.
// The existing IDs-only chat/resource grant remains Codex-specific; no provider credentials here.
// Fail closed (Stage 1, lane D): a hook that crashes with any exit code other than 2 lets the tool
// call through. The shared ai-rules modules are therefore imported inside the guarded main block
// (not as static imports, whose failure would crash before any handler runs), and any failure there
// becomes a deny: JSON deny on stdout, the reason on stderr and exit code 2.
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
const CRASH_REASON = "BLOCKED: the safety guard hook failed before it could check this tool call, so the call was refused. Nothing was run. Tell the user the guard needs repair (run the hook's tests); do not retry, disable or bypass the guard.";
const WARD_BOUNDARY_KEYWORDS_RE = /push|\bgh\b|railway|supabase|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})/i;
const POWERSHELL_HOST_RE = /(?:powershell|pwsh)/i;
const POWERSHELL_ENCODED_FLAG_RE = /(?:^|[\s"'=])-(?:e|ec|en(?:c|co|cod|code|coded|codedc|codedco|codedcom|codedcomm|codedcomma|codedcomman|codedcommand)?)(?=[\s"';&|]|$)/i;
export function shouldAssessBoundary(raw) {
  if (typeof raw !== 'string' || !raw) return false;
  const candidate = (raw.includes('^') || raw.includes('`'))
    ? `${raw}\n${raw.replace(/[\^`]/g, '')}`
    : raw;
  if (WARD_BOUNDARY_KEYWORDS_RE.test(candidate)) return true;
  return POWERSHELL_HOST_RE.test(candidate) && POWERSHELL_ENCODED_FLAG_RE.test(candidate);
}
let railwayMod, supabaseMod, taskMod, providerMod;
// Loaded with the scope modules; until then (or if it cannot load) no provider read is granted.
export const scopedProviderRead = (...args) => {
  try { return providerMod ? providerMod.scopedProviderRead(...args) : false; } catch { return false; }
};
// A matching task grant is exclusive: refusal/expiry never falls back to an older broad grant.
const taskDecision = payload => {
  try {
    const grant = JSON.parse(readFileSync(new URL('./ward-task-approval.json', import.meta.url), 'utf8'));
    if (!taskMod) return false;
    return taskMod.taskGrantMatchesSession(payload, grant) ? taskMod.permitsWardTask(payload, grant) : null;
  } catch (error) { return error.code === 'ENOENT' ? null : false; }
};
// Exported so C:/Users/joshs/ai-rules/run-ward-shell-hook.mjs (`guard codex`) can apply the same
// grants in one process; still runnable on its own.
export const scopedRailway = payload => {
  try {
    payload = {...payload,session_id:payload.session_id??payload.thread_id??process.env.CODEX_THREAD_ID};
    const task = taskDecision(payload);
    if (task !== null) return task;
    if (!railwayMod) return false;
    const approval=JSON.parse(readFileSync(new URL('./ward-railway-approval.json',import.meta.url),'utf8'));
    return railwayMod.permitsWardRailway({...payload,session_id:payload.session_id??payload.thread_id??process.env.CODEX_THREAD_ID},approval);
  } catch { return false; }
};
export const scopedSupabase = payload => {
  try {
    payload = {...payload,session_id:payload.session_id??payload.thread_id??process.env.CODEX_THREAD_ID};
    const task = taskDecision(payload);
    if (task !== null) return task;
    if (!supabaseMod) return false;
    const approval=JSON.parse(readFileSync(new URL('./ward-supabase-approval.json',import.meta.url),'utf8'));
    return supabaseMod.permitsWardSupabase({...payload,session_id:payload.session_id??payload.thread_id??process.env.CODEX_THREAD_ID},approval);
  } catch { return false; }
};
export async function ensureScopeModules() {
  taskMod ??= await import('./ward-task-scope.mjs').catch(() => ({
    taskGrantMatchesSession: () => true,
    permitsWardTask: () => false,
  }));
  providerMod ??= await import('file:///C:/Users/joshs/ai-rules/ward-provider-read-adapter.mjs').catch(() => null);
  railwayMod ??= await import('./ward-railway-scope.mjs');
  supabaseMod ??= await import('./ward-supabase-scope.mjs');
}
// The consolidated user registration calls this adapter for direct shells, freeform patches,
// and MCP tools. It applies deletion and publication/provider checks in one process.
// Changed hook definitions still require native trust review. Outer functions.exec dispatch
// is not parsed here; coverage of its nested calls remains a native-host verification gap.
if (/ward-boundary\.mjs$/i.test((process.argv[1] ?? '').replaceAll('\\','/'))) {
  try {
  // A leading byte-order mark would make the input unreadable, and the mail check would be skipped (lane B, 22 Nov).
  const raw = readFileSync(0, 'utf8').replace(/^﻿/, '');

  const reasonOf = res => (!res ? null : typeof res === 'string' ? res : res.reason ?? null);
  const { protectDecision, guardFileDecision, estopDecision } = await import('file:///C:/Users/joshs/ai-rules/protect-ward-flow.mjs');
  let deny = estopDecision(raw);
  if (!deny) deny = reasonOf(protectDecision(raw));
  // Decision 25 (Josh, 22 Nov 2026): the Hermes local gateway restarts only through its safe script.
  if (!deny) deny = reasonOf((await import('file:///C:/Users/joshs/ai-rules/gateway-guard.mjs')).gatewayDecision(raw));
  // Phase 2 Bucket B8 (30 Nov 2026): block CDP :9222, personal Chrome/Edge profiles, op secret CLI, sensitive origins, and 1Password MCP.
  if (!deny) deny = (await import('file:///C:/Users/joshs/ai-rules/browser-secret-guard.mjs')).browserGuardDecision(raw, { canAsk: false })?.reason ?? null;
  // Stage 1.7 (21 Nov 2026, Josh approved the guard list): Codex cannot ask, so a change to a guard
  // file (apply_patch or a shell write) is refused; Josh makes it himself or tells Claude Code to.
  if (!deny) deny = guardFileDecision(raw)?.reason?.replace('Guard files change only', 'Codex cannot ask, so this is refused. Tell Josh what you wanted to change. Guard files change only') ?? null;
  // Lane Q, 22 Nov 2026: Codex has Crosswalk mail and never asks, so a send is refused (hard lines H1/H2).
  if (!deny) {
    const { mailDecision, shellMailDecision } = await import('file:///C:/Users/joshs/ai-rules/mail-guard.mjs');
    let parsed = null; try { parsed = JSON.parse(raw); } catch {}
    deny = mailDecision(parsed, { refused: true })?.message ?? null;
    if (!deny) {
      const cmdInput = parsed?.tool_input ?? parsed?.toolInput;
      const shellCmd = cmdInput && typeof cmdInput === 'object'
        ? ['command', 'CommandLine', 'script', 'cmd', 'code', 'powershell'].map(k => cmdInput[k]).find(v => typeof v === 'string')
        : '';
      if (shellCmd) deny = shellMailDecision(shellCmd)?.message ?? null;
    }
    // Decision 26 (Josh, 22 Nov 2026): Codex cannot ask, so deleting from a memory store is refused.
    if (!deny) deny = (await import('file:///C:/Users/joshs/ai-rules/memory-guard.mjs')).memoryDecision(parsed, { refused: true })?.message ?? null;
  }
  if (!deny && shouldAssessBoundary(raw)) {
    // Loaded on demand so a fault in the boundary module cannot disable the deletion guard above.
    const [{ assessBoundary, parsePayload }] = await Promise.all([
      import('file:///C:/Users/joshs/ai-rules/ward-host-hooks.mjs'),
      ensureScopeModules(),
    ]);
    deny = reasonOf(assessBoundary(parsePayload(raw), 'codex', {permitsRailway: scopedRailway, permitsSupabase: scopedSupabase, permitsProviderRead: scopedProviderRead}));
  }
  if (deny) process.stdout.write(JSON.stringify({hookSpecificOutput: {hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: deny}}) + '\n');
  } catch (error) {
    // Any guard failure refuses the call (exit 2 blocks in the host; the JSON deny says the same).
    try { process.stdout.write(JSON.stringify({hookSpecificOutput: {hookEventName: 'PreToolUse', permissionDecision: 'deny', permissionDecisionReason: CRASH_REASON}}) + '\n'); } catch {}
    try { process.stderr.write(`${CRASH_REASON} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
    process.exitCode = 2;
  }
}
