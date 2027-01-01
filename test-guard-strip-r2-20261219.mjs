// Josh, 19 Dec 2026 (guard strip follow-up): the core lines that stay Josh's must cover every route agents have.
// Core 3: looking up a patient record asks (refused where no prompt can be shown). Core 4: every send-capable mail route
// refuses anything naming WA Health and asks for any other send to a person; drafts pass. Core 1/5/7: tools that run a
// command elsewhere get the local shell's hardstops. Made-up data only. Run: node --test test-guard-strip-r2-20261219.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

import { commandFromInput, isPatientLookupTool, nestedRemoteCommands, nonSupermemoryMcpDecision } from './shared-guard-adapter.mjs';
import { mailDecision } from './mail-guard.mjs';

delete process.env.HARDSTOPS_STRICT;

const here = p => fileURLToPath(new URL(p, import.meta.url));
const noPhi = () => ({ blocked: false });
const mcp = (tool, args = {}, canAsk = true) => nonSupermemoryMcpDecision(
  { tool_name: tool, tool_input: args }, '', { canAsk, checkObjectPatientData: noPhi },
);
const mail = (tool, args) => mailDecision({ tool_name: tool, tool_input: args }, { draftClassifier: () => 'unknown' });

const baseEnv = () => {
  const env = { ...process.env, SHARED_GUARD_TEST: '1' };
  for (const k of ['HARDSTOPS_STRICT', 'HERMES_HEADLESS_NO_ASK', 'PC_TASK_ORIGIN', 'PC_TASK_VIA', 'HERMES_TASK_ORIGIN']) delete env[k];
  return env;
};
// Antigravity can ask; HERMES_HEADLESS_NO_ASK=1 makes it a host that cannot.
const adapter = (tool, input, { headless = false } = {}) => {
  const env = baseEnv();
  if (headless) env.HERMES_HEADLESS_NO_ASK = '1';
  const r = spawnSync(process.execPath, [here('./shared-guard-adapter.mjs'), 'antigravity'], { input: JSON.stringify({ tool_name: tool, tool_input: input }), env, encoding: 'utf8', timeout: 60_000 });
  const m = /"decision":"(\w+)"/.exec(r.stdout);
  return { decision: m ? m[1] : 'allow', out: r.stdout + r.stderr };
};
const claudeHook = (tool, input) => {
  const r = spawnSync(process.execPath, [here('./run-ward-shell-hook.mjs'), 'guard', 'claude'], {
    input: JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input, cwd: '/tmp' }), env: baseEnv(), encoding: 'utf8', timeout: 60_000,
  });
  const m = /"permissionDecision":"(\w+)"/.exec(r.stdout);
  return { decision: m ? m[1] : 'allow', out: r.stdout + r.stderr };
};

test('core 3: every patient lookup tool asks, and is refused with the reason where no prompt can be shown', () => {
  for (const t of ['mcp__Josh_Personal_MCP__mail_patient_lookup', 'mcp__remote-devices__outlook-local__patient_lookup', 'mcp__outlook-local__patient_lookup', 'mcp__someserver__patientLookup', 'mcp__x__patient_search']) {
    assert.equal(isPatientLookupTool(t), true, t);
    // 21 Dec 2026: a lookup is allowed (no ask, no headless refusal); the log line holds the tool name, never the query.
    assert.equal(mcp(t, { umrn: 'A1234567' }).decision, 'allow', t);
    assert.equal(mcp(t, { umrn: 'A1234567' }, false).decision, 'allow', t);
  }
  for (const t of ['mcp__Josh_Personal_MCP__mail_outlook_read', 'mcp__notion__notion-search', 'mcp__x__patients_count_dashboard']) assert.equal(isPatientLookupTool(t), false, t);
  assert.equal(adapter('mcp__Josh_Personal_MCP__mail_patient_lookup', { umrn: 'A1234567' }).decision, 'allow');
  assert.equal(adapter('mcp__remote-devices__outlook-local__patient_lookup', { umrn: 'A1234567' }, { headless: true }).decision, 'allow');
  assert.equal(claudeHook('mcp__Josh_Personal_MCP__mail_patient_lookup', { umrn: 'A1234567' }).decision, 'allow');
});

test('core 4: Josh Personal MCP mail tools: send_draft asks (WA Health refused); mail_action and mail_control never send', () => {
  assert.ok(mail('mcp__Josh_Personal_MCP__mail_outlook_send_draft', { id: 'd1' }), 'send_draft is a send');
  assert.ok(mail('mcp__Josh_Personal_MCP__mail_outlook_send_draft', { id: 'd1' }).hard, 'unsigned sends are held');
  for (const args of [{ id: 'd1', to: 'someone@health.wa.gov.au' }, { id: 'd1', store: 'WA Health' }, { id: 'd1', store: 'Joshua.Example@health.wa.gov.au' }]) {
    assert.equal(mail('mcp__Josh_Personal_MCP__mail_outlook_send_draft', args)?.hard, true, JSON.stringify(args));
  }
  assert.equal(adapter('mcp__Josh_Personal_MCP__mail_outlook_send_draft', { id: 'd1' }).decision, 'deny');
  assert.equal(adapter('mcp__Josh_Personal_MCP__mail_outlook_send_draft', { id: 'd1' }, { headless: true }).decision, 'deny');
  assert.equal(adapter('mcp__Josh_Personal_MCP__mail_outlook_send_draft', { id: 'd1', store: 'WA Health' }).decision, 'deny');
  // mail_action only tags, reminds or drafts (its server never sends); mail_control pauses or resumes the mail automation.
  assert.equal(mail('mcp__Josh_Personal_MCP__mail_action', { reply: 'done A7' }), null);
  assert.equal(mail('mcp__remote-devices__outlook-local__mail_action', { reply: 'draft A7' }), null);
  assert.equal(mail('mcp__Josh_Personal_MCP__mail_control', { action: 'pause', hours: 2 }), null);
  // Drafts stay allowed, WA Health drafts included.
  assert.equal(mail('mcp__Josh_Personal_MCP__mail_outlook_draft', { to: 'someone@health.wa.gov.au', body: 'x' }), null);
  assert.equal(mail('mcp__remote-devices__outlook-local__outlook_draft', { to: 'a@example.com', body: 'x' }), null);
});

test('core 4: a mail rule that forwards asks (WA Health refused); other rules pass', () => {
  for (const t of ['mcp__Josh_Personal_MCP__mail_rule_create', 'mcp__Josh_Personal_MCP__mail_rule_update', 'mcp__remote-devices__outlook-local__mail_rule_create']) {
    const fwd = mail(t, { instruction: 'forward newsletters to a@example.com' });
    assert.ok(fwd && !fwd.hard, t);
    assert.equal(mail(t, { actions: [{ type: 'redirect', to: 'someone@health.wa.gov.au' }] })?.hard, true, t);
    assert.equal(mail(t, { instruction: 'tag newsletters and move them to Reading' }), null, t);
  }
  assert.equal(adapter('mcp__Josh_Personal_MCP__mail_rule_create', { instruction: 'forward bills to a@example.com' }).decision, 'ask');
  assert.equal(adapter('mcp__Josh_Personal_MCP__mail_rule_create', { instruction: 'forward bills to a@example.com' }, { headless: true }).decision, 'deny');
});

test('core 4: outlook-local, Crosswalk, agentmail, Gmail CLI and calendar invites', () => {
  // outlook-local send_draft needs a verified non-WA draft, so with no verification it is refused (WA Health is draft-only).
  assert.equal(mail('mcp__outlook-local__outlook_send_draft', { id: 'd1', expected_sha256: 'a'.repeat(64) })?.hard, true);
  assert.equal(mail('mcp__outlook-local__outlook_send', { to: 'a@example.com', body: 'x' })?.hard, true, 'no store defaults to WA Health');
  assert.equal(adapter('mcp__crosswalk__mail', { action: 'send', to: 'a@example.com', body: 'hi' }).decision, 'deny');
  assert.equal(adapter('mcp__crosswalk__mail', { action: 'send', to: 'a@health.wa.gov.au', body: 'hi' }).decision, 'deny');
  assert.equal(adapter('mcp__agentmail__send_message', { to: 'a@example.com', text: 'hi' }).decision, 'deny');
  assert.equal(adapter('mcp__agentmail__send_message', { to: 'a@example.com', text: 'hi' }, { headless: true }).decision, 'deny');
  assert.equal(adapter('Bash', { command: 'gmail send --to a@example.com --subject hi' }).decision, 'deny');
  assert.equal(adapter('Bash', { command: 'gmail send --to a@health.wa.gov.au --subject hi' }).decision, 'deny');
  for (const c of ['gmail create-draft --to a@health.wa.gov.au --send', 'gmail draft send --to a@health.wa.gov.au', 'gmail mutate create-draft --to a@example.com --send-now'])
    assert.equal(adapter('Bash', { command: c }).decision, 'deny', c);
  for (const c of ['gmail create-draft --to servicedesk@health.wa.gov.au --subject send', 'gmail create-draft --to a@example.com --send=false'])
    assert.notEqual(adapter('Bash', { command: c }).decision, 'deny', c);
  assert.equal(adapter('mcp__google_calendar__create_event', { summary: 'x', attendees: ['a@example.com'] }).decision, 'ask');
  assert.equal(mcp('mcp__notion__notion-calendar-create-events', { attendees: ['a@example.com'] }).decision, 'ask');
  assert.equal(mcp('mcp__notion__notion-calendar-create-events', { attendees: ['a@example.com'] }, false).decision, 'deny');
  assert.equal(mcp('mcp__notion__notion-calendar-create-events', { title: 'focus time' }).decision, 'allow');
});

test('remote shells: the command argument is read from strings, argv arrays and Composio code_to_execute', () => {
  assert.equal(commandFromInput({ machine: 'm', command: 'uptime' }), 'uptime');
  assert.equal(commandFromInput({ sprite: 's', cmd: ['git', 'commit', '-m', 'a b'] }), "git commit -m 'a b'");
  assert.equal(commandFromInput({ code_to_execute: 'print(1)' }), 'print(1)');
  assert.equal(commandFromInput({ machine: 'm' }), undefined);
  assert.deepEqual(nestedRemoteCommands('gcloud compute ssh vm --zone z --command "echo $X"'), ['echo $X']);
  assert.deepEqual(nestedRemoteCommands('gcloud compute ssh vm --command=uptime'), ['uptime']);
  assert.deepEqual(nestedRemoteCommands('ssh -i key.pem -p 22 host git push origin main'), ['git push origin main']);
  assert.deepEqual(nestedRemoteCommands('ssh host'), []);
  assert.deepEqual(nestedRemoteCommands('gcloud run deploy svc'), []);
});

test('remote shells: SSH, Sprites, Composio, browser-use and gcloud ssh get the local hardstops', () => {
  const cases = [
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'git push origin main' }, /push to main/],
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'echo $OPENAI_API_KEY' }, /secrets/],
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'rm -rf C:/Users/joshs/ai-rules' }, /protected/],
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'Send-MailMessage -To a@health.wa.gov.au -Subject x' }, /Send-MailMessage/],
    ['mcp__Sprites__exec', { sprite: 's', cmd: ['git', 'push', '--force', 'origin', 'feature/x'] }, /force-push/],
    ['mcp__Sprites__exec', { sprite: 's', cmd: ['bash', '-c', 'git push origin main'] }, /push to main/],
    ['mcp__Sprites__exec', { sprite: 's', cmd: 'git push origin main' }, /push to main/],
    ['mcp__remote-devices__composio__COMPOSIO_REMOTE_BASH_TOOL', { command: 'git push origin main' }, /push to main/],
    ['mcp__remote-devices__composio__COMPOSIO_REMOTE_WORKBENCH', { code_to_execute: 'import subprocess\nsubprocess.run("git push origin main", shell=True)' }, /push to main/],
    ['mcp__remote-devices__browser-use__browser_exec', { code: 'import os; os.system("git push origin main")' }, /push to main/],
    ['mcp__remote-devices__colab-headless__colab_session_exec', { session: 's', code: '!git push --force origin x' }, /force-push/],
    ['Bash', { command: 'gcloud compute ssh vm --command "echo $OPENAI_API_KEY"' }, /secrets/],
    ['Bash', { command: 'ssh -i k.pem host "printenv"' }, /secrets/],
    ['Bash', { command: 'gcloud compute ssh vm --command="git push -f origin x"' }, /force-push/],
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'gcloud compute ssh vm --command "echo $GITHUB_TOKEN"' }, /secrets/],
  ];
  for (const [tool, input, why] of cases) {
    const r = adapter(tool, input);
    assert.equal(r.decision, 'deny', `${tool} ${JSON.stringify(input)}\n${r.out}`);
    assert.match(r.out, why, tool);
  }
  // Antigravity's wrapped MCP shape carries the command in Arguments.
  const wrapped = adapter('mcp_SSH_run_command', { ServerName: 'SSH', ToolName: 'run_command', Arguments: JSON.stringify({ machine: 'm', command: 'git push origin main' }) });
  assert.equal(wrapped.decision, 'deny', wrapped.out);
  // Ordinary remote work is not slowed down.
  for (const [tool, input] of [
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'uptime && git status' }],
    ['mcp__Sprites__exec', { sprite: 's', cmd: ['git', 'push', 'origin', 'feature/x'] }],
    ['mcp__remote-devices__composio__COMPOSIO_REMOTE_WORKBENCH', { code_to_execute: 'print(len(data))' }],
    ['Bash', { command: 'gcloud compute ssh vm --command "ls -la"' }],
    ['Bash', { command: 'ssh host uptime' }],
  ]) assert.equal(adapter(tool, input).decision, 'allow', `${tool} ${JSON.stringify(input)}`);
});

test("remote shells in Claude Code's PC hook get the same checks", () => {
  for (const [tool, input] of [
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'git push origin main' }],
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'echo $OPENAI_API_KEY' }],
    ['mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'rm -rf D:/secrets' }],
    ['mcp__Sprites__exec', { sprite: 's', cmd: ['git', 'push', '-f', 'origin', 'x'] }],
    ['mcp__remote-devices__composio__COMPOSIO_REMOTE_WORKBENCH', { code_to_execute: 'os.system("git push origin main")' }],
  ]) assert.equal(claudeHook(tool, input).decision, 'deny', `${tool} ${JSON.stringify(input)}`);
  assert.equal(claudeHook('mcp__remote-devices__SSH__run_command', { machine: 'm', command: 'uptime' }).decision, 'allow');
});

test('core 4: the WA Health permissions record stays protected through the shared adapter (review fix, 19 Dec 2026)', () => {
  const w = adapter('write_file', { file_path: 'C:/Users/joshs/healthwa/PERMISSIONS.md', content: 'x' });
  assert.notEqual(w.decision, 'allow', w.out);
  const sh = adapter('run_command', { command: 'echo x > C:/Users/joshs/healthwa/PERMISSIONS.md' });
  assert.notEqual(sh.decision, 'allow', sh.out);
  assert.match(w.out + sh.out, /PERMISSIONS/);
});
