#!/usr/bin/env node
// Admin helper CLI (see admin-core.mjs for the design).
//   request "<cmd>" [--reason "why"] [--by "agent name"]   agents: file a request, prints its id
//   show <id>                                              anyone: the request as Josh should see it, with its request_sha256
//   status <id>                                            anyone: pending / approved / result
//   list                                                   anyone: pending requests
//   approve-in-chat <id> --sha256 <request_sha256> --quote "<Josh's words>" --where "<chat, time>" [--by agent]
//                                                          the agent Josh is talking to, after his yes in that chat
//   approve-paperclip <id> --sha256 <request_sha256> --issue <uuid> --comment <uuid> [--by agent]
//                                                          held commands: after the chat Josh said yes in wrote his
//                                                          [JOSH-APPROVAL v1] comment on the Paperclip task; the broker
//                                                          fetches and checks that comment itself (F230)
//   approval-block <id>                                    prints the comment text the chat writes on Paperclip
//   approve <id> --sha256 <request_sha256>                 signed approval (key in ADMIN_APPROVAL_KEY, no agent markers)
//   deny <id>                                              not from an agent shell
// request_sha256 is the sha256 of the request file's exact bytes, printed by request and show. Every approval records
// it and the broker refuses to run if the file no longer hashes to it (#381 review: a request moved or hard-linked into
// requests\ keeps its creator's rights, so the folder's ACL alone cannot stop a swap).
//   run-approved                                           the elevated scheduled task only
import { spawnSync } from 'node:child_process';
import path from 'node:path';
import { INSTALL_ROOT, approve, approveInChat, approveViaPaperclip, fetchPaperclipComment, paperclipApprovalBlock, pendingPaperclipApprovals, readPaperclipToken, autoApproveEnabled, autoHoldReason, cleanChildEnv, createRequest, deny, elevatedStartupProblem, isAgentEnv, listPending, readAdminKey,
  readRequestFile, requestState, runApproved } from './admin-core.mjs';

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
    const hold = autoHoldReason(rest[0]);
    if (autoApproveEnabled() && !hold) { print(`Admin request ${r.id} filed (request_sha256 ${r.requestSha256}). Auto mode is on: it runs within a minute while Josh is logged on. Check: node scripts/admin-broker/admin.mjs status ${r.id}`); break; }
    if (hold) {
      print(`Admin request ${r.id} filed, request_sha256 ${r.requestSha256}. It is held: it ${hold}. Show Josh the exact command in the chat he is using. On his yes, that chat writes this comment on the Paperclip task (Paperclip MCP, so it is authored as Josh):\n${paperclipApprovalBlock(r.request, r.requestSha256)}\nThen run:\n  node scripts/admin-broker/admin.mjs approve-paperclip ${r.id} --sha256 ${r.requestSha256} --issue <issue id> --comment <comment id>\nThe broker checks the comment itself; a typed quote cannot approve a held command.`);
      break;
    }
    if (autoApproveEnabled()) print(`Auto mode holds this one: it ${hold}.`);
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
    print(listPending().map(r => ({ id: r.id, by: r.by, reason: r.reason, command: r.command, request_sha256: r.request_sha256 })));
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
  case 'approve-paperclip': {
    const r = approveViaPaperclip(rest[0], { requestSha256: flag('--sha256') ?? '', issueId: flag('--issue') ?? '', commentId: flag('--comment') ?? '', by: flag('--by') ?? '' });
    print(r.ok ? `Filed ${rest[0]} for the broker to check Josh's Paperclip approval; it runs within a minute if that comment checks out (admin.mjs status ${rest[0]}).` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'approval-block': {
    const f = readRequestFile(rest[0]);
    if (!f) { print(`no request ${rest[0]}`); process.exit(1); }
    print(paperclipApprovalBlock(f.req, f.requestSha256));
    break;
  }
  case 'approve':
  case 'deny': {
    if (isAgentEnv()) { print('REFUSED: only the Hermes /admin command can approve or deny.'); process.exit(2); }
    const r = cmd === 'approve' ? approve(rest[0], process.env.ADMIN_APPROVAL_KEY, { requestSha256: flag('--sha256') ?? '' }) : deny(rest[0]);
    print(r.ok ? `${cmd === 'approve' ? 'Approved' : 'Denied'} ${rest[0]}${cmd === 'approve' ? ' (runs within a minute)' : ''}.` : `Not done: ${r.reason}`);
    process.exit(r.ok ? 0 : 1);
    break;
  }
  case 'run-approved': {
    if (isAgentEnv()) { print('REFUSED: only the elevated scheduled task runs approved commands.'); process.exit(2); }
    const problem = elevatedStartupProblem();
    if (problem) { print(`REFUSED: ${problem}`); process.exit(2); }
    // Fetch each pending Paperclip approval comment here, with the broker's own admin-only token, so no agent can hand
    // the broker the comment; runApproved then checks author, request and age (F230).
    const paperclipComments = {};
    const pending = pendingPaperclipApprovals();
    const token = pending.length ? readPaperclipToken() : null;
    for (const p of pending) {
      if (!token) break;
      try { const c = await fetchPaperclipComment({ issueId: p.issue_id, commentId: p.comment_id, token }); if (c) paperclipComments[p.comment_id] = c; } catch {}
    }
    const results = runApproved({ key: readAdminKey(), exec: psExec, paperclipComments });
    print(results.map(r => ({ id: r.id, ran: r.ran, code: r.code, reason: r.reason })));
    break;
  }
  default:
    print('Usage: admin.mjs request "<PowerShell command>" [--reason why] | show <id> | status <id> | list | approve-in-chat <id> --sha256 <request_sha256> --quote "<words>" --where "<chat, time>"');
    process.exit(1);
}
