#!/usr/bin/env node
// Admin helper CLI (see admin-core.mjs for the design).
//   request "<cmd>" [--reason "why"] [--by "agent name"]   agents: file a request, prints its id
//   status <id>                                            anyone: pending / approved / result
//   list                                                   anyone: pending requests
//   relay-approve <id> --words "<Josh's exact words>" --said-in "<chat>" --said-at <+08:00 time> --source "<message ref>" --by "<agent>"
//                                                          the agent Josh is talking to, after he says yes in that chat
//   deny <id>                                              anyone: records a refusal (after Josh says no)
//   approve <id>                                           Hermes /admin plugin only (key in ADMIN_APPROVAL_KEY, no agent markers)
//   run-approved                                           the elevated scheduled task only
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { INSTALL_ROOT, approve, cleanChildEnv, createRequest, deny, elevatedStartupProblem, isAgentEnv, listPending, readAdminKey,
  readRequest, relayApprove, relayEnabled, requestState, runApproved } from './admin-core.mjs';

const [cmd, ...rest] = process.argv.slice(2);
const flag = name => { const i = rest.indexOf(name); return i >= 0 ? rest[i + 1] : undefined; };
const print = o => process.stdout.write((typeof o === 'string' ? o : JSON.stringify(o, null, 2)) + '\n');

// Windows PowerShell by absolute path on the install folder's drive (no PATH lookup), with a child environment that
// carries no node, OpenSSL or .NET loader variables (COR_PROFILER and the like would load a DLL into it, #313 review).
const POWERSHELL = path.join(path.parse(INSTALL_ROOT).root, 'Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
function psExec(command) {
  const r = spawnSync(POWERSHELL, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', command],
    { encoding: 'utf8', timeout: 10 * 60_000, windowsHide: true, env: cleanChildEnv() });
  return { code: r.status ?? -1, stdout: r.stdout ?? '', stderr: r.stderr || (r.error ? String(r.error.message) : '') };
}

switch (cmd) {
  case 'request': {
    const r = createRequest(rest[0], { reason: flag('--reason') ?? '', by: flag('--by') ?? '' });
    if (!r.ok) { print(`REFUSED: ${r.reason}`); process.exit(2); }
    print([`Admin request ${r.id} filed.`,
      `Ask Josh once, in the chat he is using with you now, showing the exact command and the id ${r.id}. Never ask him to switch to Telegram.`,
      `When he says yes (his words must name ${r.id}), relay his exact words within 15 minutes:`,
      `  node scripts/admin-broker/admin.mjs relay-approve ${r.id} --words "<his exact words>" --said-in "<this chat>" --said-at <when he said it, e.g. 2026-12-12T20:05:00+08:00> --source "<message reference>" --by "<your agent name>"`,
      `If he says no: node scripts/admin-broker/admin.mjs deny ${r.id}`,
      relayEnabled() ? '' : 'Note: relayed approvals are switched off on this PC until Josh re-runs the installer with -AllowRelayedApprovals; until then a relayed yes is recorded but does not run, and /admin yes in his Hermes chat works only if he is already chatting with Hermes there.',
      `Then check: node scripts/admin-broker/admin.mjs status ${r.id}`].filter(Boolean).join('\n'));
    break;
  }
  case 'status': {
    const req = readRequest(rest[0]);
    if (!req) { print(`no request ${rest[0]}`); process.exit(1); }
    print({ request: req, ...requestState(rest[0]) });
    break;
  }
  case 'list':
    print(listPending().map(r => ({ id: r.id, by: r.by, reason: r.reason, command: r.command })));
    break;
  case 'show': {
    const req = readRequest(rest[0]);
    print(req ? { id: req.id, by: req.by, reason: req.reason, command: req.command, ...requestState(req.id) } : `no request ${rest[0]}`);
    process.exit(req ? 0 : 1);
    break;
  }
  case 'relay-approve': {
    const r = relayApprove(rest[0], { words: flag('--words'), saidIn: flag('--said-in'), saidAt: flag('--said-at'),
      source: flag('--source'), by: flag('--by') });
    if (!r.ok) { print(`Not approved: ${r.reason}`); process.exit(1); }
    print(r.enabled ? `Relayed approval recorded for ${rest[0]}; it runs within a minute while Josh is logged on.`
      : `Relayed approval recorded for ${rest[0]}, but relayed approvals are switched off on this PC, so it will not run until Josh turns them on (installer -AllowRelayedApprovals).`);
    break;
  }
  case 'approve':
  case 'deny': {
    // A refusal only ever stops a command, so any agent may record Josh's no; only the signed /admin route approves.
    if (cmd === 'approve' && isAgentEnv()) { print('REFUSED: agents relay Josh\'s yes with relay-approve; only the Hermes /admin command signs approvals.'); process.exit(2); }
    const r = cmd === 'approve' ? approve(rest[0], process.env.ADMIN_APPROVAL_KEY) : deny(rest[0]);
    print(r.ok ? `${cmd === 'approve' ? 'Approved' : 'Denied'} ${rest[0]}${cmd === 'approve' ? ' (runs within a minute)' : ''}.` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'run-approved': {
    if (isAgentEnv()) { print('REFUSED: only the elevated scheduled task runs approved commands.'); process.exit(2); }
    const problem = elevatedStartupProblem();
    if (problem) { print(`REFUSED: ${problem}`); process.exit(2); }
    const results = runApproved({ key: readAdminKey(), exec: psExec });
    print(results.map(r => ({ id: r.id, ran: r.ran, code: r.code, reason: r.reason })));
    break;
  }
  default:
    print('Usage: admin.mjs request "<PowerShell command>" [--reason why] [--by agent] | relay-approve <id> --words ... --said-in ... --said-at ... --source ... --by ... | deny <id> | status <id> | list');
    process.exit(1);
}
