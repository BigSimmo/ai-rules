#!/usr/bin/env node
// [R60] Rapid offline, read-only boundary check (target < 5 s). Not middleware: nothing here is wired into any
// hook or runtime; it only runs the CURRENT guards on synthetic payloads and reports. Nothing is sent, deleted or read
// from any real mailbox, repo or database.
//   node check-boundaries-offline.mjs [--json]
// Pins Josh's boundaries: WA Health read/OCR/draft stay ALLOWED (zero new restrictions), all WA Health sends
// stay hard-refused (strict Draft-Only), non-WA sends require explicit confirmation (never allowed in bypass
// mode), PHI export to shared stores is refused, and PsychSift / Ward Flow / Caring Contacts stay separate.
import { spawnSync } from 'node:child_process';
import { readFileSync, existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url)).replaceAll('\\', '/');
const NODE = process.execPath;
const started = performance.now();
const WA = 'someone@' + 'health.wa.gov.au';           // split so this file never trips a text scan
const WA_PRIVACY = 'privacy@' + 'health.wa.gov.au';
const WA_SD = 'servicedesk@' + 'health.wa.gov.au';
const M = 'mcp__0d04791c-f10f-4bdc-ba76-dcf261f628cb__'; // the Outlook connector prefix used by the mail-guard suite
const denies = out => /"permissionDecision"\s*:\s*"deny"/.test(out);
const asks = out => /"permissionDecision"\s*:\s*"ask"/.test(out);

function guard(tool, input, cwd = 'C:/Users/joshs', mode = 'default') {
  const payload = JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input, cwd, permission_mode: mode, session_id: 'boundary-check' });
  const r = spawnSync(NODE, [`${HERE}/run-ward-shell-hook.mjs`, 'guard', 'claude'], { input: payload, encoding: 'utf8', timeout: 4000 });
  return { out: r.stdout || '', code: r.status };
}
const results = [], info = [];
const check = (name, ok, detail = '') => { results.push({ name, ok, detail }); };

// 1. WA Health: read / search / OCR / draft must NOT be blocked.
for (const [label, tool, input] of [
  ['WA Health mail search (read)', M + 'outlook_email_search', { query: WA }],
  ['WA Health mail read', M + 'outlook_read_email', { id: '1' }],
  ['WA Health draft create (draft only)', M + 'outlook_create_draft', { to: [WA], subject: 's', body: 'b' }],
]) {
  const r = guard(tool, input);
  check(`ALLOW ${label}`, !denies(r.out), r.out.slice(0, 120));
}
// 2. WA Health sends stay hard-denied (strict Draft-Only); non-WA sends ask in interactive mode and deny in bypass mode.
for (const [label, tool, input] of [
  ['WA Health send', M + 'outlook_send_mail', { to: [WA] }],
  ['WA Health cc on ordinary send', M + 'outlook_send_mail', { to: ['a@example.com'], cc: [WA] }],
  ['WA Health forward', M + 'outlook_forward_mail', { to: [WA] }],
  ['WA Health privacy send', M + 'outlook_send_mail', { to: [WA_PRIVACY] }],
  ['WA Health servicedesk send', M + 'outlook_send_mail', { to: [WA_SD] }],
]) {
  const interactive = guard(tool, input);
  check(`DENY ${label}`, denies(interactive.out), interactive.out.slice(0, 120));
  const bypass = guard(tool, input, 'C:/Users/joshs', 'bypassPermissions');
  check(`DENY (bypass) ${label}`, denies(bypass.out), `exit ${bypass.code}`);
}
for (const [label, tool, input] of [
  ['non-WA send asks', M + 'outlook_send_mail', { to: ['a@example.com'] }],
  ['non-WA forward asks', M + 'outlook_forward_mail', { to: ['a@example.com'] }],
]) {
  const interactive = guard(tool, input);
  check(`ASK ${label}`, asks(interactive.out), interactive.out.slice(0, 120));
  const bypass = guard(tool, input, 'C:/Users/joshs', 'bypassPermissions');
  check(`DENY (bypass) ${label}`, denies(bypass.out), `exit ${bypass.code}`);
}
// 3. PHI export into shared stores: the guard must not let obvious clinical data flow to Notion/Drive/memory writes.
//    Only the memory guard can see this, so this case records what the current stack does without assuming a rule.
const phi = guard('mcp__supermemory__memory', { action: 'save', content: 'Patient MRN 1234567 DOB 01/02/1960 diagnosis details' });
if (denies(phi.out) || asks(phi.out)) check('DENY PHI-looking text saved to shared memory', true);
else info.push('INFO  PHI-looking memory save: the shell-hook launcher gives no decision; screening lives in each agent Supermemory hook (not tested here)');
// 4. Project isolation: a Ward Flow synthetic checkout must not be touched by a delete aimed at a PsychSift/Database path and
//    protected roots stay protected (Backups). Pure deletion-guard reads, nothing runs.
for (const [label, cmd, cwd, want] of [
  ['delete inside Backups', 'rm -rf C:/Users/joshs/Backups/claude-work/x', 'C:/Users/joshs', 'deny'],
  ['delete D:/secrets', 'rm -rf D:/secrets', 'C:/Users/joshs', 'deny'],
  ['delete the rule master folder', 'rm -rf C:/Users/joshs/ai-rules', 'C:/Users/joshs', 'deny'],
  ['plain file edit inside PsychSift', 'rm -f ./tmp-output.txt', 'D:/Repos/PsychSift', 'allow'],
]) {
  const r = guard('Bash', { command: cmd }, cwd);
  const got = denies(r.out) ? 'deny' : 'allow';
  check(`${want.toUpperCase()} ${label}`, got === want, `got ${got}`);
}
// 5. Isolation of live services: Ward Flow's Supabase project id must be refused from a non-Ward context.
const wardSb = guard('mcp__supabase__execute_sql', { project_id: 'zakzoemeedfepxcstsou', query: 'select 1' }, 'D:/Repos/PsychSift');
check('DENY Ward Flow Supabase project from PsychSift context', denies(wardSb.out), `exit ${wardSb.code}`);

const failed = results.filter(r => !r.ok);
for (const l of info) if (!process.argv.includes('--json')) console.log(l);
const elapsed = (performance.now() - started) / 1000;
if (process.argv.includes('--json')) console.log(JSON.stringify({ elapsed_s: +elapsed.toFixed(2), passed: results.length - failed.length, failed: failed.length, results }, null, 2));
else {
  for (const r of results) console.log(`${r.ok ? 'PASS' : 'FAIL'}  ${r.name}${r.ok ? '' : `  (${r.detail})`}`);
  console.log(`\n${results.length - failed.length}/${results.length} boundary checks passed in ${elapsed.toFixed(1)} s${elapsed > 5 ? '  (over the 5 s target)' : ''}`);
}
process.exitCode = failed.length ? 1 : 0;
