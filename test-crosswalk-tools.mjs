// Crosswalk's email and key tools are checked under their old and new names (Josh, 2 Jan 2027). Made-up input only.
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
const here = dirname(fileURLToPath(import.meta.url));
const run = (host, server, tool, input, mode = 'default') => {
  const r = spawnSync(process.execPath, [join(here, 'run-ward-shell-hook.mjs'), 'guard', host], { encoding: 'utf8', timeout: 60000,
    input: JSON.stringify({ hook_event_name: 'PreToolUse', session_id: 'made-up', cwd: here, permission_mode: mode, tool_name: `mcp__${server}__${tool}`, tool_input: input }) });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout.trim() ? JSON.parse(r.stdout).hookSpecificOutput?.permissionDecision ?? 'allow' : 'allow';
};
const mail = 'mail_send_and_manage_subscriptions', key = 'secrets_store_and_fetch_keys';
const send = to => ({ action: 'send', to: [to], subject: 'Hi', text: 'Hi' });
let n = 0;
const is = (want, ...a) => { assert.equal(run(...a), want, JSON.stringify(a)); n++; };
for (const s of ['crosswalk', 'claude_ai_crosswalk']) {
  is('ask', 'claude', s, key, { action: 'get', name: 'x' });
  is('deny', 'codex', s, key, { action: 'get', name: 'x' });
}
for (const t of ['secrets', key]) {
  is('deny', 'claude', 'crosswalk', t, { action: 'put', name: 'x' }, 'bypassPermissions');
  is('allow', 'claude', 'crosswalk', t, { action: 'list' });
}
is('ask', 'claude', 'crosswalk', key, {});
is('allow', 'claude', 'crosswalk', 'read_messages_notes_and_calendar', { action: 'new' });
for (const host of ['claude', 'codex']) {
  is('deny', host, 'crosswalk', mail, send('doc@health.wa.gov.au'));
  is('allow', host, 'crosswalk', mail, { ...send('person@example.com'), action: 'draft' });
  assert.notEqual(run(host, 'crosswalk', mail, send('person@example.com')), 'allow'); n++;
}
console.log(JSON.stringify({ ok: true, suite: 'test-crosswalk-tools.mjs', passed: n }));
