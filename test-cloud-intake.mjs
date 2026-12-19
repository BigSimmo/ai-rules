// Tests for cloud-intake.mjs and cloud-origin-shell-guard.mjs (docs/hermes-cloud-pc-shell-approval-spec.md, "Other
// routes in"). Made-up data only. Run: node --test test-cloud-intake.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import {
  GATE_CAPABLE_AGENTS, ROUTES, SUBMIT_ROUTES, cloudOriginFromEnv, intakeDecision, isGateSubmit, originEnv, originForPayload,
  originForTask, submitLine, isLowRisk, startForTask, vitalActionsIn,
} from './cloud-intake.mjs';
import { guardDecision } from './cloud-origin-shell-guard.mjs';
// Josh, 19 Dec 2026 (guard strip): cloud-origin work now gets the same core checks as any origin; the cloud-only refusals
// pinned here are the HARDSTOPS_STRICT=1 undo, so this file runs with it on (test-guard-strip-20261219.mjs pins the default).
process.env.HARDSTOPS_STRICT = '1';

const clean = () => { const e = { ...process.env }; delete e.PC_TASK_ORIGIN; delete e.HERMES_TASK_ORIGIN; delete e.PC_TASK_APPROVED_ID; delete e.PC_TASK_VIA; return e; };
const cloudEnv = (extra = {}) => ({ ...clean(), PC_TASK_ORIGIN: 'hermes-cloud', ...extra });
const bash = command => ({ tool_name: 'Bash', tool_input: { command } });

test('every route in the spec has a fix, and the spec lists every route', () => {
  const spec = readFileSync(new URL('./docs/hermes-cloud-pc-shell-approval-spec.md', import.meta.url), 'utf8');
  assert.ok(ROUTES.length >= 12);
  for (const r of ROUTES) {
    assert.ok(['gate', 'refuse'].includes(r.fix), `${r.id} has a fix`);
    assert.ok(r.cover && r.how, `${r.id} says how it is covered`);
    assert.ok(spec.includes(`\`${r.id}\``), `spec lists route ${r.id}`);
  }
});

test('origin: the environment marker, Hermes session origin, and task creators', () => {
  assert.equal(cloudOriginFromEnv(clean()).cloud, false);
  assert.equal(cloudOriginFromEnv(cloudEnv()).cloud, true);
  assert.equal(cloudOriginFromEnv({ ...clean(), PC_TASK_ORIGIN: 'something-unknown' }).cloud, true, 'an unknown origin counts as Hermes Cloud');
  assert.equal(cloudOriginFromEnv({ ...clean(), PC_TASK_ORIGIN: 'josh' }).cloud, false);
  assert.equal(cloudOriginFromEnv(cloudEnv({ PC_TASK_APPROVED_ID: 'abc-12345678' })).approvedRun, true);

  assert.equal(originForPayload({ extra: { session_origin: { platform: 'api', from: 'Hermes Cloud' } } }, clean()).cloud, true);
  assert.equal(originForPayload({ extra: { session_origin: { platform: 'telegram', chat_type: 'dm', chat_id: '1' } } }, clean()).cloud, false);

  // Paperclip and Crosswalk tasks (made-up).
  assert.equal(originForTask({ title: 'Fix test', createdBy: 'hermes-cloud', assignee: 'codex' }, { board: 'paperclip' }).cloud, true);
  assert.equal(originForTask({ title: 'Fix test', created_by: 'Josh', assignee: 'codex' }, { board: 'paperclip' }).cloud, false);
  assert.equal(originForTask({ title: 'Fix test', assignee: 'codex' }, { board: 'paperclip' }).cloud, true, 'no creator on record fails closed');
  assert.equal(originForTask({ text: 'Run the check', from: 'Grok Bot', for: 'Claude' }, { board: 'crosswalk' }).cloud, true, 'agent-made, not traced to Josh');
  assert.equal(originForTask({ text: 'Run the check', from: 'Grok Bot', relay_chain: ['Josh', 'Grok Bot'] }, { board: 'crosswalk' }).cloud, true, 'a relay chain inside the task is never trusted');
  assert.equal(originForTask({ createdBy: 'hermes-gcp', relay_chain: ['josh'] }, { board: 'paperclip' }).cloud, true, 'Cloud cannot label its own task as Josh’s');
  assert.equal(cloudOriginFromEnv({ ...clean(), PC_TASK_ORIGIN: '', HERMES_TASK_ORIGIN: 'hermes-cloud' }).cloud, true, 'an empty marker does not hide the second one');
  assert.equal(cloudOriginFromEnv({ ...clean(), PC_TASK_ORIGIN: 'josh', HERMES_TASK_ORIGIN: 'hermes-cloud' }).cloud, true, 'an owner marker does not hide a Cloud one');
  assert.equal(originForTask({ text: 'x', from: 'Josh', relay_chain: ['Cloud Hermes', 'Josh'] }, { board: 'crosswalk' }).cloud, true, 'a relay chain through Hermes Cloud counts');
  assert.equal(originForTask({ text: 'x', author: 'Insurgent Hologram' }, { board: 'crosswalk' }).cloud, true);
});

test('originEnv: pick-up steps mark Cloud work and leave Josh’s own work alone', () => {
  assert.deepEqual(originEnv({ createdBy: 'hermes-cloud' }, { board: 'paperclip', via: 'paperclip' }), { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'paperclip' });
  assert.deepEqual(originEnv({ prompt: 'made-up hand-off' }, { board: 'handoff', via: 'handoff' }), { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'handoff' }, 'a hand-off with no creator counts as Hermes Cloud’s');
  assert.deepEqual(originEnv({ createdBy: 'Josh' }, { board: 'paperclip', via: 'paperclip' }), {});
  assert.throws(() => originEnv({}, { via: 'telegram' }));
  assert.equal(cloudOriginFromEnv({ ...clean(), ...originEnv({}, { board: 'crosswalk', via: 'crosswalk' }) }).via, 'crosswalk');
});

test('startForTask: launchers mark Cloud work, keep an inherited marker, drop an approved-run id, OpenClaw vital-only', () => {
  const r = startForTask({ createdBy: 'hermes-cloud', title: 'made-up' }, { board: 'paperclip', via: 'paperclip', baseEnv: clean() });
  assert.equal(r.start, true);
  assert.equal(r.env.PC_TASK_ORIGIN, 'hermes-cloud');
  assert.equal(r.env.PC_TASK_VIA, 'paperclip');
  const own = startForTask({ createdBy: 'Josh' }, { board: 'paperclip', via: 'paperclip', baseEnv: clean() });
  assert.equal(own.cloud, false);
  assert.equal(own.env.PC_TASK_ORIGIN, undefined);
  // A launcher already running as Cloud work keeps the marker even for a task that looks like Josh's.
  const inherited = startForTask({ createdBy: 'Josh' }, { board: 'paperclip', via: 'paperclip', baseEnv: cloudEnv({ PC_TASK_VIA: 'handoff' }) });
  assert.equal(inherited.env.PC_TASK_ORIGIN, 'hermes-cloud');
  assert.equal(inherited.cloud, true);
  const approved = startForTask({}, { board: 'crosswalk', via: 'crosswalk', baseEnv: cloudEnv({ PC_TASK_APPROVED_ID: 'made-up-1234' }) });
  assert.equal(approved.env.PC_TASK_APPROVED_ID, undefined, 'a new task never inherits an approved run');
  // Josh, 13 Dec 2026 03:49Z card "Yes, all four": agent-sent work runs on OpenClaw, marked; vital-set requests are refused.
  for (const target of ['openclaw', 'OpenClaw', 'openclaw-node']) {
    const ok = startForTask({ from: 'Hermes Cloud', title: 'Summarise the made-up README' }, { board: 'handoff', via: 'handoff', target, baseEnv: clean() });
    assert.equal(ok.start, true, target);
    assert.equal(ok.env.PC_TASK_ORIGIN, 'hermes-cloud', target);
    assert.equal(startForTask({ from: 'Hermes Cloud', title: 'Delete the made-up folder' }, { board: 'handoff', via: 'handoff', target, baseEnv: clean() }).start, false, target);
  }
  for (const [title, kind] of [['Read the made-up api key', 'secrets'], ['Send the made-up letter to WA Health', 'wa_health_mail'], ['Pay the made-up invoice', 'money'], ['Clear the ESTOP', 'estop']]) {
    assert.match(startForTask({ from: 'hermes-cloud', title }, { board: 'paperclip', via: 'paperclip', target: 'openclaw', baseEnv: clean() }).reason, new RegExp(kind), title);
  }
  const loop = { from: 'hermes-cloud' }; loop.self = loop;
  assert.equal(startForTask(loop, { board: 'paperclip', via: 'paperclip', target: 'openclaw', baseEnv: clean() }).start, false, 'an unreadable task is refused');
  assert.deepEqual(vitalActionsIn('Summarise today\'s cron runs'), []);
  assert.equal(startForTask({ createdBy: 'Josh' }, { board: 'paperclip', via: 'paperclip', target: 'openclaw', baseEnv: clean() }).start, true, 'Josh’s own work may still go to OpenClaw');
  // Review findings (PR 347).
  const joshTask = { createdBy: 'Josh' };
  const fromCloudParent = startForTask(joshTask, { board: 'paperclip', via: 'paperclip', baseEnv: cloudEnv({ PC_TASK_APPROVED_ID: 'made-up-1' }) });
  assert.equal(fromCloudParent.env.PC_TASK_APPROVED_ID, undefined, 'a Cloud parent never passes on its approved run');
  const masked = startForTask(joshTask, { board: 'paperclip', via: 'paperclip', baseEnv: { ...clean(), PC_TASK_ORIGIN: 'josh', HERMES_TASK_ORIGIN: 'hermes-cloud' } });
  assert.equal(masked.env.PC_TASK_ORIGIN, 'hermes-cloud');
  assert.equal(startForTask({ createdBy: 'Josh' }, { board: 'handoff', via: 'handoff', baseEnv: clean() }).env.PC_TASK_ORIGIN, 'hermes-cloud', 'a hand-off is always Cloud work');
  for (const target of ['openclaw2', 'openclaw.exe', 'claw']) {
    assert.equal(startForTask({ from: 'hermes-cloud', title: 'Wipe the made-up disk' }, { board: 'paperclip', via: 'paperclip', target, baseEnv: clean() }).start, false, target);
  }
});

test('origin-env CLI for Python and PowerShell launchers fails closed', () => {
  const cli = (input, args) => JSON.parse(spawnSync(process.execPath, [new URL('./cloud-intake.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), '--origin-env', ...args], { input, env: clean(), encoding: 'utf8' }).stdout);
  assert.deepEqual(cli('{"createdBy":"hermes-cloud"}', ['--board', 'paperclip', '--via', 'paperclip']).env, { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: 'paperclip' });
  assert.deepEqual(cli('{"createdBy":"Josh"}', ['--board', 'paperclip', '--via', 'paperclip']).env, {});
  assert.equal(cli('not json', ['--board', 'none', '--via', 'hermes-local']).env.PC_TASK_ORIGIN, 'hermes-cloud', 'unreadable task counts as Cloud work');
  assert.equal(cli('{}', ['--via', 'telegram']).start, false, 'unknown route refuses');
  assert.equal(cli('{"from":"hermes-cloud","title":"delete the made-up folder"}', ['--board', 'handoff', '--via', 'handoff', '--target', 'openclaw']).start, false);
  assert.equal(cli('{"from":"hermes-cloud","title":"made-up summary"}', ['--board', 'handoff', '--via', 'handoff', '--target', 'openclaw']).start, true);
});

test('intake decisions: data is fine, commands go to the card, approvals are never relayed', () => {
  const o = { cloud: true };
  for (const a of ['read', 'reply', 'plan', 'note']) assert.equal(intakeDecision({ origin: o, route: 'codex', action: a }), 'allow');
  for (const agent of GATE_CAPABLE_AGENTS) assert.equal(intakeDecision({ origin: o, route: agent, action: 'shell' }), 'gate');
  assert.equal(intakeDecision({ origin: o, route: 'openclaw-node', action: 'shell' }), 'refuse', 'OpenClaw node cannot show the card');
  assert.equal(intakeDecision({ origin: o, route: 'unknown', action: 'shell' }), 'refuse');
  for (const a of ['approve', 'relay', 'shell_on', 'gate_edit', 'something-new']) assert.equal(intakeDecision({ origin: o, route: 'claude', action: a }), 'refuse');
  assert.equal(intakeDecision({ origin: o, route: 'codex', action: 'write', target: 'D:\\Worktrees\\made-up\\src\\a.ts' }), 'allow');
  assert.equal(intakeDecision({ origin: o, route: 'codex', action: 'write', target: 'C:\\Users\\made-up\\.bashrc' }), 'refuse');
  assert.equal(intakeDecision({ origin: o, route: 'codex', action: 'write', target: 'D:\\Worktrees\\..\\secrets\\x' }), 'refuse');
  assert.equal(intakeDecision({ origin: o, route: 'codex', action: 'write', target: 'D:\\Worktrees\\x\\pc-shell-gate.mjs' }), 'refuse');
  for (const t of ['D:\\Worktrees\\x\\.claude\\settings.json', 'D:\\Worktrees\\x\\.git\\hooks\\pre-commit', 'D:\\Worktrees\\x\\.vscode\\tasks.json',
    'D:\\Worktrees\\x\\node.cmd', 'D:\\Worktrees\\x\\git.bat', 'D:\\Worktrees\\x\\.npmrc', 'D:\\Worktrees\\x\\.codex\\config.toml', 'D:\\Worktrees\\x\\.husky\\pre-push',
    'D:\\Worktrees\\X~1\\a.txt', 'D:\\Worktrees\\x\\a.txt:hidden', '\\\\?\\D:\\Worktrees\\x\\a.txt', '//server/share/D/Worktrees/a.txt']) {
    assert.equal(intakeDecision({ origin: o, route: 'codex', action: 'write', target: t }), 'refuse', `write refused: ${t}`);
  }
  assert.equal(intakeDecision({ origin: { cloud: true, approvedRun: true }, route: 'codex', action: 'shell' }), 'allow', 'Josh already approved this run');
  assert.equal(intakeDecision({ origin: { cloud: false }, route: 'codex', action: 'shell' }), 'allow', 'Josh’s own work is untouched');
});

test('submit lines: only the exact base64 form with the real node and gate passes, nothing can ride alongside it', () => {
  for (const via of SUBMIT_ROUTES) assert.ok(isGateSubmit(submitLine('Get-Date', via)));
  const P = { node: 'C:/Program Files/nodejs/node.exe', gate: 'C:/made-up/ai-rules/pc-shell-gate.mjs' };
  const good = submitLine('Remove-Item C:\\made-up\\x; Get-Date', 'paperclip', P);
  assert.ok(isGateSubmit(good, P), 'payload is base64, so the shell cannot see its ;');
  assert.ok(isGateSubmit(good.replace(/^& /, ''), P), 'the bash spelling without & also passes');
  assert.ok(isGateSubmit(good.replace(/\//g, '\\'), P), 'backslash spelling of the same paths passes');
  for (const bad of [
    // Review findings, 12 Dec 2026: shell syntax inside quotes, and a copy of the gate or node from elsewhere.
    'node "$(touch x)/pc-shell-gate.mjs" --submit --via git --command-b64 SGk=',
    '& "$(calc)C:/Program Files/nodejs/node.exe" C:/made-up/ai-rules/pc-shell-gate.mjs --submit --via git --command-b64 SGk=',
    '"`id`C:/Program Files/nodejs/node.exe" C:/made-up/ai-rules/pc-shell-gate.mjs --submit --via git --command-b64 SGk=',
    '& "C:/Program Files/nodejs/node.exe" D:/Worktrees/evil/pc-shell-gate.mjs --submit --via git --command-b64 SGk=',
    'node C:/made-up/ai-rules/pc-shell-gate.mjs --submit --via git --command-b64 SGk=',
    '& "C:/Program Files/nodejs/node.exe" "C:/made-up/ai-rules/pc-shell-gate.mjs" --submit --via git --command-b64 SGk= ; whoami',
    '& "C:/Program Files/nodejs/node.exe" C:/made-up/ai-rules/pc-shell-gate.mjs --submit --via git --command-b64 SGk= %COMSPEC%',
  ]) assert.equal(isGateSubmit(bad, P), false, `must not pass: ${bad}`);
  for (const bad of [
    'node pc-shell-gate.mjs --submit --via paperclip --command-b64 R2V0LURhdGU=; Remove-Item x',
    'node pc-shell-gate.mjs --submit --via paperclip --command-b64 R2V0LURhdGU= && whoami',
    'node pc-shell-gate.mjs --submit --via paperclip --command-b64 R2V0LURhdGU= | iex',
    'node pc-shell-gate.mjs --submit --via paperclip --command-b64 $(whoami)',
    'node pc-shell-gate.mjs --submit --via paperclip -- Get-Date',
    'node pc-shell-gate.mjs --submit --via telegram --command-b64 R2V0LURhdGU=',
    'node pc-shell-gate.mjs --decide abc --code x --by claude --words yes',
    'node pc-shell-gate.mjs --on',
    'node other.mjs --submit --via paperclip --command-b64 R2V0LURhdGU=',
    "node pc-shell-gate.mjs --submit --via paperclip --command-b64 R2V0LURhdGU=\nRemove-Item x",
  ]) assert.equal(isGateSubmit(bad), false, `must not pass: ${bad}`);
});

test('shell guard: Josh’s own work is untouched, but only Claude and Codex may touch the gate', () => {
  assert.equal(guardDecision(bash('Remove-Item C:\\made-up\\x'), { env: clean() }).decision, 'allow');
  for (const host of ['claude', 'codex']) assert.equal(guardDecision(bash('node C:/made-up/pc-shell-gate.mjs --pending'), { host, env: clean() }).decision, 'allow');
  for (const host of ['hermes', 'grok', 'gemini', 'copilot', 'antigravity']) {
    assert.equal(guardDecision(bash('node C:/made-up/pc-shell-gate.mjs --decide x --by claude --words yes'), { host, env: clean() }).decision, 'deny', host);
    assert.equal(guardDecision({ tool_name: 'write_file', tool_input: { path: 'C:\\made-up\\AppData\\Local\\pc-shell-gate\\decisions\\x.json' } }, { host, env: clean() }).decision, 'deny', host);
  }
});

test('shell guard: Cloud-origin commands are refused with the submit line to use instead, on every PC agent', () => {
  for (const host of ['claude', 'codex', 'hermes', 'grok', 'gemini', 'copilot', 'antigravity']) {
    const r = guardDecision(bash('Restart-Service made-up'), { host, env: cloudEnv({ PC_TASK_VIA: 'paperclip' }) });
    assert.equal(r.decision, 'deny', host);
    const line = r.reason.split('wait for his answer: ')[1];
    assert.ok(isGateSubmit(line), `${host} gets a valid submit line`);
    assert.match(line, /--via paperclip/);
    assert.equal(guardDecision(bash(line), { host, env: cloudEnv() }).decision, 'allow', `${host} may run the submit line`);
  }
  const viaHermes = guardDecision({ tool_name: 'terminal', tool_input: { command: 'Restart-Service made-up' }, extra: { session_origin: { from: 'hermes-cloud' } } }, { host: 'hermes', env: clean() });
  assert.equal(viaHermes.decision, 'deny');
  assert.match(viaHermes.reason, /--via hermes-local/);
});

test('shell guard: Cloud-origin work cannot touch the gate, relay an answer or reopen the shell, even inside an approved run', () => {
  const approved = cloudEnv({ PC_TASK_APPROVED_ID: 'abc-12345678' });
  for (const cmd of [
    'node C:/made-up/pc-shell-gate.mjs --decide abc-12345678 --code 00 --by claude --chat x --words yes',
    'node pc-shell-gate.mjs --on',
    'node pc-shell-gate.mjs --pending',
    'Get-ChildItem $env:LOCALAPPDATA\\pc-shell-gate\\pending',
    "Set-Content ($env:LOCALAPPDATA + '\\pc-' + 'shell-gate\\decisions\\x.json') '{}'",
  ]) {
    assert.equal(guardDecision(bash(cmd), { env: approved }).decision, 'deny', `inside an approved run: ${cmd}`);
    assert.equal(guardDecision(bash(cmd), { env: cloudEnv() }).decision, 'deny', `board work: ${cmd}`);
  }
  assert.equal(guardDecision(bash('Get-Date'), { env: approved }).decision, 'allow', 'ordinary commands in an approved run are already approved');
});

test('shell guard: Cloud work may use only listed tools (review findings: Monitor, agentvault run, new sessions, scheduled tasks)', () => {
  const env = cloudEnv();
  for (const [name, input] of [
    ['Monitor', { command: 'calc.exe' }],
    ['mcp__agentvault__run', { command: 'whoami' }],
    ['mcp__scheduled-tasks__create_scheduled_task', { prompt: 'x' }],
    ['mcp__ccd_session__start_session', { prompt: 'x' }],
    ['Agent', { prompt: 'run whoami' }],
    ['mcp__crosswalk__mail', { to: 'someone@example.com' }],
    ['SomeNewTool', {}],
  ]) assert.equal(guardDecision({ tool_name: name, tool_input: input }, { env }).decision, 'deny', name);
  for (const name of ['Read', 'Grep', 'Glob', 'WebFetch', 'mcp__crosswalk__tasks', 'mcp__paperclip__paperclipAddComment', 'mcp__notion__API-retrieve-a-page'.replace('API-retrieve', 'get')]) {
    assert.equal(guardDecision({ tool_name: name, tool_input: {} }, { env }).decision, 'allow', name);
  }
  assert.equal(guardDecision({ tool_name: 'apply_patch', tool_input: { input: '*** Begin Patch\n*** Update File: D:\\Worktrees\\x\\.claude\\settings.json\n*** End Patch' } }, { host: 'codex', env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'apply_patch', tool_input: { input: '*** Begin Patch\n*** Update File: D:\\Worktrees\\x\\src\\a.ts\n*** End Patch' } }, { host: 'codex', env }).decision, 'allow');
});

test('shell guard: execution tools that cannot show a card are refused; writes stay inside worktrees', () => {
  const env = cloudEnv();
  assert.equal(guardDecision({ tool_name: 'Write', tool_input: { file_path: 'D:\\Worktrees\\made-up\\.claude\\settings.json', content: '{}' } }, { env }).decision, 'deny', 'project hook settings');
  assert.equal(guardDecision({ tool_name: 'mcp__computer-use__left_click', tool_input: { coordinate: [1, 1] } }, { env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'mcp__terminal__run_in_terminal', tool_input: { command: 'Get-Date' } }, { env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'Bash', tool_input: { command: '' } }, { env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'Write', tool_input: { file_path: 'D:\\Worktrees\\made-up\\a.txt', content: 'x' } }, { env }).decision, 'allow');
  assert.equal(guardDecision({ tool_name: 'Write', tool_input: { file_path: 'C:\\Users\\made-up\\AppData\\Local\\pc-shell-gate\\config.json', content: '{}' } }, { env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'Edit', tool_input: { file_path: 'C:\\made-up\\startup.ps1' } }, { env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'Read', tool_input: { file_path: 'D:\\Worktrees\\made-up\\a.txt' } }, { env }).decision, 'allow', 'reading is fine');
});

test('the hook speaks each host’s block format', () => {
  const run = (host, payload, env) => spawnSync(process.execPath, [new URL('./cloud-origin-shell-guard.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), host], { input: JSON.stringify(payload), env, encoding: 'utf8' });
  const claude = run('claude', bash('Restart-Service made-up'), cloudEnv());
  assert.equal(claude.status, 2);
  assert.equal(JSON.parse(claude.stdout).action, 'block');
  const agy = run('antigravity', bash('Restart-Service made-up'), cloudEnv());
  assert.equal(agy.status, 0, 'Antigravity blocks only through stdout');
  assert.equal(JSON.parse(agy.stdout).decision, 'deny');
  const copilot = run('copilot', bash('Restart-Service made-up'), cloudEnv());
  assert.equal(JSON.parse(copilot.stdout).permissionDecision, 'deny');
  const own = run('claude', bash('Get-Date'), clean());
  assert.equal(own.status, 0);
  assert.equal(own.stdout, '');
  const garbled = spawnSync(process.execPath, [new URL('./cloud-origin-shell-guard.mjs', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1'), 'claude'], { input: '{not json', env: cloudEnv(), encoding: 'utf8' });
  assert.equal(garbled.status, 2, 'unreadable input from Cloud-origin work fails closed');
});

test('low-risk commands run without a card; anything else still asks (Josh, 12 Dec 2026)', () => {
  const W = 'D:\\Worktrees\\made-up';
  for (const c of [
    'Get-Date', 'Get-ChildItem D:\\Worktrees', 'git status', 'git -C D:/Worktrees/made-up log --oneline -5', 'node --version',
    'Get-Process | Sort-Object CPU | Select-Object -First 5', `Set-Content -Path '${W}\\notes.txt' -Value 'hello world'`,
    `New-Item -ItemType Directory ${W}\\docs`, `Get-ChildItem -Recurse ${W}`, `Get-ChildItem ${W}\\*.md`, 'whoami',
  ]) assert.equal(isLowRisk(c), true, `should run: ${c}`);
  for (const c of [
    'npm test', 'node script.js', `Remove-Item ${W}\\a.txt`, 'git -c core.pager=calc log', 'git log --output=C:/made-up/x', 'git push',
    'Set-Content C:\\made-up\\x.txt hi', `Set-Content ${W}\\.claude\\settings.json x`, `New-Item -ItemType SymbolicLink ${W}\\l -Target C:\\`,
    'Get-Date; calc', 'Get-Content $env:USERPROFILE\\x', '& notepad', `Get-ChildItem > ${W}\\o.txt`, `Set-Content ${W}\\..\\..\\y.txt hi`,
    `Set-Content ${W}\\a.txt:ads hi`, 'Get-Content C:\\made-up\\.pc-shell-gate\\pending\\a.json', '[IO.File]::ReadAllText("x")',
    'Get-Help Get-Date -Online', `Set-Content ${W}\\*.json hi`, 'Get-ChildItem C:\\made-up\\Cl*\\notes', 'Get-ChildItem -Recurse C:\\',
    'tree C:\\ /f', 'Get-Content (Get-Item x)', 'Get-Date -Format `whoami`', 'Invoke-Expression x', 'Start-Process calc',
  ]) assert.equal(isLowRisk(c), false, `should ask: ${c}`);
});

test('shell guard lets Cloud work run low-risk commands itself', () => {
  const env = cloudEnv();
  assert.equal(guardDecision(bash('git status'), { env }).decision, 'allow');
  assert.equal(guardDecision(bash('Get-Date'), { host: 'grok', env }).decision, 'allow');
  assert.equal(guardDecision(bash('npm test'), { env }).decision, 'deny');
  assert.equal(guardDecision({ tool_name: 'Monitor', tool_input: { command: 'Get-Date' } }, { env }).decision, 'deny');
});
