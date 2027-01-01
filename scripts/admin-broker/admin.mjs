#!/usr/bin/env node
// Admin helper CLI (see admin-core.mjs for the design).
//   request "<cmd>" [--reason "why"] [--by "agent name"]   agents: file a request, prints its id
//   show <id>                                              anyone: the request as Josh should see it, with its request_sha256
//   status <id>                                            anyone: pending / approved / result
//   list                                                   anyone: pending requests
//   approve-in-chat <id> --sha256 <request_sha256> --quote "<Josh's words>" --where "<chat, time>" [--by agent]
//                                                          the agent Josh is talking to, after his yes in that chat
//   approve-by-record <id> --sha256 <request_sha256> --by <agent> --record <path|json> [--seen-at <epoch ms>]
//                                                          a signed v2 owner approval record (Ed25519; keys from OWNER_APPROVAL_PUBKEYS_PATH);
//                                                          the only owner approval for a held command, with the exact phrase shown.
//                                                          It lasts 15 seconds from --seen-at (when the yes was last seen on the hub;
//                                                          default now) and is repeated while the yes stands, so one taken back lapses
//   approve-by-agent <id> --sha256 <request_sha256> --by <agent> --where "<Paperclip task or comment>"
//                                                          a DIFFERENT agent approves a risky (held) command; never your own request,
//                                                          and never a disk, boot or restore-point command (Josh runs those himself)
//   approve <id> --sha256 <request_sha256>                 signed approval (key in ADMIN_APPROVAL_KEY, no agent markers)
//   deny <id>                                              not from an agent shell
// request_sha256 is the sha256 of the request file's exact bytes, printed by request and show. Every approval records
// it and the broker refuses to run if the file no longer hashes to it (#381 review: a request moved or hard-linked into
// requests\ keeps its creator's rights, so the folder's ACL alone cannot stop a swap).
//   run-approved                                           the elevated scheduled task only
import { spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { INSTALL_ROOT, approve, approveByAgent, approveByRecord, approveInChat, autoApproveEnabled, autoHoldReason, createRequest, deny, elevatedChild, elevatedStartupProblem, everydayHold, heldApprovalRoute, NOT_EVERYDAY, secondAgentRoute, isAgentEnv, listPending, readAdminKey,
  flushAudit, readRequestFile, requestState, runApproved, runSummary } from './admin-core.mjs';

const [cmd, ...rest] = process.argv.slice(2);
const flag = name => { const i = rest.indexOf(name); return i >= 0 ? rest[i + 1] : undefined; };
const print = o => process.stdout.write((typeof o === 'string' ? o : JSON.stringify(o, null, 2)) + '\n');

// Windows PowerShell by absolute path on the install folder's drive (no PATH lookup), with a child environment that
// carries no node, OpenSSL or .NET loader variables (COR_PROFILER and the like would load a DLL into it, #313 review).
const POWERSHELL = path.join(path.parse(INSTALL_ROOT).root, 'Windows', 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
function psExec(command) {
  const child = elevatedChild(command, { drive: path.parse(INSTALL_ROOT).root });
  const r = spawnSync(POWERSHELL, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-Command', child.command],
    { encoding: 'utf8', timeout: 10 * 60_000, windowsHide: true, env: child.env });
  return { code: r.status ?? -1, stdout: r.stdout ?? '', stderr: r.stderr || (r.error ? String(r.error.message) : ''),
    launched: !(r.error && !r.pid), ...(r.status === null ? { outcome: 'unknown' } : {}) };
}

switch (cmd) {
  case 'request': {
    const r = createRequest(rest[0], { reason: flag('--reason') ?? '', by: flag('--by') ?? '' });
    if (!r.ok) { print(`REFUSED: ${r.reason}`); process.exit(2); }
    const hold = autoHoldReason(rest[0]);
    if (autoApproveEnabled() && !hold && everydayHold(rest[0])) { print(`Admin request ${r.id} filed, request_sha256 ${r.requestSha256}. It ${NOT_EVERYDAY}, so it waits for a second agent. ${secondAgentRoute(r.request, r.requestSha256)}. Check: node scripts/admin-broker/admin.mjs status ${r.id}`); break; }
    if (autoApproveEnabled() && !hold) { print(`Admin request ${r.id} filed (request_sha256 ${r.requestSha256}). Auto mode is on: it runs within a minute while Josh is logged on. Check: node scripts/admin-broker/admin.mjs status ${r.id}`); break; }
    if (autoApproveEnabled()) print(`Auto mode holds this one: it ${hold}.`);
    if (hold) { print(`Admin request ${r.id} filed, request_sha256 ${r.requestSha256}. ${heldApprovalRoute(r.request, r.requestSha256, { auto: autoApproveEnabled() })}\nIf the request changed after it was filed, that is refused. Check: node scripts/admin-broker/admin.mjs status ${r.id}`); break; }
    print(`Admin request ${r.id} filed, request_sha256 ${r.requestSha256}. Ask Josh in this chat, showing the exact command (and the first 12 characters of that hash). On his yes run:\n  node scripts/admin-broker/admin.mjs approve-in-chat ${r.id} --sha256 ${r.requestSha256} --quote "<his exact words>" --where "<this chat, time>"\nIf the request changed after it was filed, that is refused. It runs within a minute; check: node scripts/admin-broker/admin.mjs status ${r.id}`);
    break;
  }
  case 'status': {
    const f = readRequestFile(rest[0]);
    if (!f) { print(`no request ${rest[0]}`); process.exit(1); }
    print({ request: f.req, request_sha256: f.requestSha256, ...requestState(rest[0]) });
    break;
  }
  case 'list':
    print(listPending().map(r => ({ id: r.id, by: r.by, reason: r.reason, command: r.command, created: r.created, request_sha256: r.request_sha256 })));
    break;
  case 'show': {
    // The command and request_sha256 come from one read of the file, so the hash names exactly what is shown.
    const f = readRequestFile(rest[0]);
    const req = f?.req;
    print(req ? { id: req.id, by: req.by, reason: req.reason, command: req.command, request_sha256: f.requestSha256, ...requestState(req.id) } : `no request ${rest[0]}`);
    process.exit(req ? 0 : 1);
    break;
  }
  case 'approve-in-chat': {
    const r = approveInChat(rest[0], { requestSha256: flag('--sha256') ?? '', quote: flag('--quote') ?? '', where: flag('--where') ?? '', by: flag('--by') ?? '' });
    print(r.ok ? `Approved ${rest[0]} on Josh's words; runs within a minute while he is logged on.` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'approve-by-record': {
    // --record is a file path or the record's JSON itself: a v2 Ed25519 owner approval record (docs/approval-records.md).
    const arg = flag('--record') ?? '';
    let record = null;
    try { record = JSON.parse(arg.trim().startsWith('{') ? arg : (existsSync(arg) ? readFileSync(arg, 'utf8') : '')); } catch { record = null; }
    const r = approveByRecord(rest[0], { requestSha256: flag('--sha256') ?? '', record, by: flag('--by') ?? '', ...(rest.includes('--seen-at') ? { seenAt: Number(flag('--seen-at')) } : {}) });
    print(r.ok ? `Approved ${rest[0]} on a signed owner approval record for 15 seconds; repeat while the yes stands until it runs.` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'approve-by-agent': {
    const r = approveByAgent(rest[0], { requestSha256: flag('--sha256') ?? '', where: flag('--where') ?? '', by: flag('--by') ?? '' });
    print(r.ok ? `Approved ${rest[0]} by a second agent; runs within a minute while Josh is logged on.` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'approve':
  case 'deny': {
    if (isAgentEnv()) { print('REFUSED: only the Hermes /admin command can approve or deny.'); process.exit(2); }
    const r = cmd === 'approve' ? approve(rest[0], process.env.ADMIN_APPROVAL_KEY, { requestSha256: flag('--sha256') ?? '', by: flag('--by') ?? '' }) : deny(rest[0]);
    print(r.ok ? `${cmd === 'approve' ? 'Approved' : 'Denied'} ${rest[0]}${cmd === 'approve' ? ' (runs within a minute)' : ''}.` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'run-approved': {
    if (isAgentEnv()) { print('REFUSED: only the elevated scheduled task runs approved commands.'); process.exit(2); }
    const problem = elevatedStartupProblem();
    if (problem) { print(`REFUSED: ${problem}`); process.exit(2); }
    const results = runApproved({ key: readAdminKey(), exec: psExec });
    print(runSummary(results));
    await flushAudit(); // after the commands have run: waits at most ~3 s for the audit post, never fails the run
    break;
  }
  default:
    print('Usage: admin.mjs request "<PowerShell command>" [--reason why] | show <id> | status <id> | list | approve-in-chat <id> --sha256 <request_sha256> --quote "<words>" --where "<chat, time>" | approve-by-record <id> --sha256 <request_sha256> --by <agent> --record <path|json>');
    process.exit(1);
}
