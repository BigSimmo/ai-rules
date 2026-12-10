#!/usr/bin/env node
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import http from 'node:http';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..', '..');

function parseArgs(argv) {
  let workArg = null;
  let copiesArg = null;
  for (let i = 0; i < argv.length; i += 1) {
    if (argv[i] === '--work-dir' && argv[i + 1]) { workArg = argv[i + 1]; i += 1; }
    else if (argv[i] === '--copies-dir' && argv[i + 1]) { copiesArg = argv[i + 1]; i += 1; }
  }
  const ownsWork = !workArg;
  const workDir = path.resolve(workArg || fs.mkdtempSync(path.join(os.tmpdir(), 'suite2-handoff-')));
  const low = workDir.toLowerCase();
  if (/[\\/](appdata[\\/]local[\\/]hermes|backups|\.codex)(?:[\\/]|$)/.test(low) || low.startsWith(REPO_ROOT.toLowerCase())) {
    throw new Error(`Refusing unsafe workDir: ${workDir}`);
  }
  return { workDir, copiesDir: copiesArg ? path.resolve(copiesArg) : null, ownsWork };
}

const { workDir: WORK, copiesDir: COPIES_OVERRIDE, ownsWork: OWNS_WORK } = parseArgs(process.argv.slice(2));
const home = os.homedir();
const handoffSrc = COPIES_OVERRIDE
  ? path.join(COPIES_OVERRIDE, 'paperclip-handoff.mjs')
  : path.join(home, '.paperclip', 'scripts', 'paperclip-handoff.mjs');
const helperSrc = COPIES_OVERRIDE
  ? path.join(COPIES_OVERRIDE, 'paperclip-run-helper.mjs')
  : path.join(home, '.paperclip', 'adapters', 'paperclip-run-helper.mjs');

if (!fs.existsSync(handoffSrc) || !fs.existsSync(helperSrc)) {
  console.log(JSON.stringify({ skipped: true, reason: 'host_scripts_not_present' }));
  if (OWNS_WORK) fs.rmSync(WORK, { recursive: true, force: true });
  process.exit(0);
}

const SCRIPTS_DIR = path.join(WORK, 'scripts');
const ADAPTERS_DIR = path.join(WORK, 'adapters');
fs.mkdirSync(SCRIPTS_DIR, { recursive: true });
fs.mkdirSync(ADAPTERS_DIR, { recursive: true });

const HELPER = path.join(SCRIPTS_DIR, 'paperclip-handoff.mjs');
fs.copyFileSync(handoffSrc, HELPER);
fs.copyFileSync(helperSrc, path.join(ADAPTERS_DIR, 'paperclip-run-helper.mjs'));

const issueId = '00000000-0000-4000-8000-000000000001';
const companyId = '00000000-0000-4000-8000-000000000002';
const sourceId = '00000000-0000-4000-8000-000000000003';
const targetId = '00000000-0000-4000-8000-000000000004';
const runId = '00000000-0000-4000-8000-000000000005';
const fixtureAuth = 'synthetic-fixture-only';

let state;
function resetState(opts = {}) {
  state = {
    version: 10,
    clock: 0,
    assignee: sourceId,
    userOwner: null,
    status: 'in_progress',
    locked: true,
    lockRun: runId,
    comments: [],
    createdIssues: [],
    wakes: 0,
    releases: 0,
    patches: 0,
    patch409s: 0,
    commentPosts: 0,
    artificialDelayMs: opts.delayMs ?? 25,
    loseCommentOnce: opts.loseCommentOnce ?? false,
    losePatchOnce: opts.losePatchOnce ?? false,
    board: opts.board ?? false,
  };
}

function currentIssue() {
  return {
    id: issueId,
    identifier: 'TST-1',
    companyId,
    statusVersion: state.version,
    updatedAt: new Date(Date.UTC(2026, 0, 1, 0, 0, state.clock)).toISOString(),
    assigneeAgentId: state.assignee,
    assigneeUserId: state.userOwner,
    status: state.status,
    checkoutRunId: state.locked ? state.lockRun : null,
    executionRunId: null,
    executionLockedAt: null,
  };
}

const delay = (ms) => new Promise((r) => setTimeout(r, ms));

const server = http.createServer(async (req, res) => {
  const { method, url } = req;
  const reply = (status, body) => {
    res.writeHead(status, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify(body));
  };
  let raw = '';
  for await (const c of req) raw += c;
  const body = raw ? JSON.parse(raw) : {};

  if (method === 'GET' && url === `/api/companies/${companyId}/agents`) {
    return reply(200, [
      { id: sourceId, name: 'codex', status: 'idle' },
      { id: targetId, name: 'claude-cli', status: 'idle' },
    ]);
  }
  if (method === 'GET' && url === '/api/agents/me') {
    return reply(200, { id: sourceId, companyId });
  }
  if (method === 'GET' && url === `/api/companies/${companyId}/projects`) {
    return reply(200, [{ id: '00000000-0000-4000-8000-000000000099', name: 'Agent Ops' }]);
  }
  if (method === 'POST' && url === `/api/companies/${companyId}/issues`) {
    await delay(state.artificialDelayMs);
    if (body.clientRequestId) {
      const existing = state.createdIssues.find((c) => c.clientRequestId === body.clientRequestId);
      if (existing) return reply(200, existing);
    }
    const id = `00000000-0000-4000-8000-${String(1000 + state.createdIssues.length).padStart(12, '0')}`;
    const item = { id, identifier: `TST-${10 + state.createdIssues.length}`, assigneeAgentId: targetId, status: 'todo', clientRequestId: body.clientRequestId || null };
    state.createdIssues.push(item);
    state.wakes++;
    return reply(201, item);
  }
  if (method === 'GET' && url === `/api/issues/${issueId}`) {
    return reply(200, currentIssue());
  }
  if (method === 'GET' && url === `/api/issues/${issueId}/live-runs`) {
    return reply(200, state.board ? [] : [{ id: runId, agentId: sourceId }]);
  }
  if (method === 'GET' && url === `/api/issues/${issueId}/comments`) {
    return reply(200, state.comments);
  }
  if (method === 'GET' && url.startsWith(`/api/issues/${issueId}/comments/`)) {
    const cid = url.split('/').pop();
    const hit = state.comments.find((c) => c.id === cid);
    return hit ? reply(200, hit) : reply(404, { error: 'Not found' });
  }
  if (method === 'POST' && url === `/api/issues/${issueId}/comments`) {
    await delay(state.artificialDelayMs);
    state.commentPosts++;
    const id = `00000000-0000-4000-8000-${String(200 + state.comments.length).padStart(12, '0')}`;
    const comment = {
      id,
      issueId,
      authorAgentId: state.board ? null : sourceId,
      authorUserId: state.board ? 'board-user' : null,
      createdByRunId: state.board ? null : runId,
      clientRequestId: state.board ? body.clientRequestId : null,
      body: body.body,
    };
    state.comments.push(comment);
    if (state.loseCommentOnce) {
      state.loseCommentOnce = false;
      return reply(503, { error: 'Synthetic 503 after comment persisted' });
    }
    return reply(200, comment);
  }
  if (method === 'POST' && url === `/api/issues/${issueId}/release`) {
    await delay(state.artificialDelayMs);
    state.releases++;
    state.locked = false;
    state.assignee = null;
    state.status = state.status === 'in_progress' ? 'todo' : state.status;
    state.version++;
    state.clock++;
    return reply(200, currentIssue());
  }
  if (method === 'POST' && url === `/api/issues/${issueId}/admin/force-release`) {
    await delay(state.artificialDelayMs);
    state.releases++;
    state.locked = false;
    state.clock++;
    return reply(200, { issue: currentIssue() });
  }
  if (method === 'PATCH' && url === `/api/issues/${issueId}`) {
    await delay(state.artificialDelayMs);
    state.patches++;
    if (state.assignee === targetId) {
      state.patch409s++;
      return reply(409, { error: 'Already assigned to target' });
    }
    state.assignee = targetId;
    state.status = body.status ?? state.status;
    state.version++;
    state.clock++;
    if (!body.deferWakeForGoal && !['backlog', 'done', 'cancelled'].includes(state.status)) {
      state.wakes++;
    }
    if (state.losePatchOnce) {
      state.losePatchOnce = false;
      return reply(503, { error: 'Synthetic 503 after assignment + wake' });
    }
    return reply(200, currentIssue());
  }
  return reply(404, { error: `Unhandled ${method} ${url}` });
});

await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
const { port } = server.address();
const origin = `http://127.0.0.1:${port}`;
const preload = `import cp from 'node:child_process'; import { syncBuiltinESMExports } from 'node:module';
cp.execFileSync = () => { throw new Error('Isolated fixture forbids registry/subprocess calls'); };
syncBuiltinESMExports();`;

const baseEnv = {
  SystemRoot: process.env.SystemRoot || 'C:\\Windows',
  WINDIR: process.env.WINDIR || 'C:\\Windows',
  PAPERCLIP_API_URL: origin,
  PAPERCLIP_COMPANY_ID: companyId,
  PAPERCLIP_RUN_ID: runId,
  PAPERCLIP_API_KEY: fixtureAuth,
  PAPERCLIP_AGENT_KEY_CODEX: fixtureAuth,
  NODE_USE_ENV_PROXY: '0',
  NO_PROXY: '127.0.0.1',
};

function runCli(args, { board = false } = {}) {
  const env = { ...baseEnv };
  if (board) {
    delete env.PAPERCLIP_RUN_ID;
    delete env.PAPERCLIP_API_KEY;
  }
  return new Promise((resolve) => {
    const child = spawn(
      process.execPath,
      ['--import', `data:text/javascript;base64,${Buffer.from(preload).toString('base64')}`, HELPER, ...args],
      { env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] },
    );
    let out = '';
    let err = '';
    child.stdout.setEncoding('utf8').on('data', (d) => { out += d; });
    child.stderr.setEncoding('utf8').on('data', (d) => { err += d; });
    const timer = setTimeout(() => child.kill(), 45000);
    child.once('close', (code) => {
      clearTimeout(timer);
      const rawText = (code === 0 ? out : err) || out || err || '';
      const jsonLine = rawText.trim().split(/\r?\n/).reverse().find((l) => l.trim().startsWith('{')) || '{}';
      let parsed = null;
      try { parsed = JSON.parse(jsonLine); } catch { parsed = { rawOut: out, rawErr: err }; }
      resolve({ code, parsed });
    });
  });
}

const summary = {};

try {
  // Scenario A: 20 parallel same-run handoff racers on same issue
  resetState({ board: false, delayMs: 40 });
  const resA = await Promise.all(
    Array.from({ length: 20 }, (_, i) =>
      runCli(['handoff', '--from', 'codex', '--to', 'claude-cli', '--issue', issueId, '--comment', `Parallel handoff racer #${i}`])
    )
  );
  summary.scenario_A_20_run_handoff_racers = {
    ok_count: resA.filter((r) => r.parsed?.ok === true).length,
    fail_count: resA.filter((r) => r.parsed?.ok !== true).length,
    outcomes: resA.reduce((acc, r) => { const k = r.parsed?.outcome || r.parsed?.failedStep || 'err'; acc[k] = (acc[k] || 0) + 1; return acc; }, {}),
    server_comments_posted: state.comments.length,
    server_releases: state.releases,
    server_patches: state.patches,
    server_wakes: state.wakes,
    issue_locked_at_end: state.locked,
    final_assignee: state.assignee === targetId ? 'claude-cli' : state.assignee,
    sample_errors: resA.filter((r) => !r.parsed?.ok).slice(0, 3).map((r) => r.parsed?.error),
  };

  // Scenario B: 20 parallel board-mode handoff racers (no PAPERCLIP_RUN_ID)
  resetState({ board: true, delayMs: 40 });
  const resB = await Promise.all(
    Array.from({ length: 20 }, (_, i) =>
      runCli(['handoff', '--from', 'codex', '--to', 'claude-cli', '--issue', issueId, '--comment', `Board handoff racer #${i}`], { board: true })
    )
  );
  summary.scenario_B_20_board_handoff_racers = {
    ok_count: resB.filter((r) => r.parsed?.ok === true).length,
    fail_count: resB.filter((r) => r.parsed?.ok !== true).length,
    server_comments_posted: state.comments.length,
    server_force_releases: state.releases,
    server_patches: state.patches,
    server_patch_409s: state.patch409s,
    server_wakes: state.wakes,
    issue_locked_at_end: state.locked,
  };

  // Scenario C: 503 response-drop storm on comment & patch + deterministic retry
  resetState({ board: false, delayMs: 10, loseCommentOnce: true });
  const firstFail = await runCli(['handoff', '--from', 'codex', '--to', 'claude-cli', '--issue', issueId, '--comment', 'Retry storm handoff']);
  // Blind retry without --attempt-id (should block duplicate annotation!)
  const blindRetry = await runCli(['handoff', '--from', 'codex', '--to', 'claude-cli', '--issue', issueId, '--comment', 'Retry storm handoff']);
  // Concurrent 10-way recovery with exact attemptId + sourceVersion
  const stormRecover = await Promise.all(
    Array.from({ length: 10 }, () =>
      runCli([
        'handoff', '--from', 'codex', '--to', 'claude-cli', '--issue', issueId, '--comment', 'Retry storm handoff',
        '--attempt-id', firstFail.parsed.attemptId,
        '--source-version', String(firstFail.parsed.sourceVersion),
        ...(firstFail.parsed.commentId ? ['--resume-comment-id', firstFail.parsed.commentId] : []),
      ])
    )
  );
  summary.scenario_C_503_retry_storm = {
    initial_failed_step: firstFail.parsed?.failedStep,
    blind_retry_blocked_duplicate: /already exists/.test(blindRetry.parsed?.error || ''),
    storm_recover_ok_count: stormRecover.filter((r) => r.parsed?.ok === true).length,
    storm_recover_already_assigned: stormRecover.filter((r) => r.parsed?.outcome === 'already_assigned').length,
    total_comments: state.comments.length,
    total_releases: state.releases,
    total_wakes: state.wakes,
    issue_locked_at_end: state.locked,
  };

  // Scenario D: 20 parallel create racers (idempotency gap check)
  resetState({ board: false, delayMs: 25 });
  const resD = await Promise.all(
    Array.from({ length: 20 }, () =>
      runCli(['create', '--from', 'codex', '--to', 'claude-cli', '--title', 'Identical Retry Storm Issue', '--description', 'Same body'])
    )
  );
  summary.scenario_D_20_create_racers = {
    ok_count: resD.filter((r) => r.parsed?.ok === true).length,
    duplicate_issues_created: state.createdIssues.length,
    wakes_triggered: state.wakes,
  };

  const failures = [];
  const check = (cond, msg) => { if (!cond) failures.push(msg); };
  const sA = summary.scenario_A_20_run_handoff_racers;
  check(sA.ok_count === 1, `scenario_A ok_count=${sA.ok_count}, expected 1`);
  check(sA.fail_count === 19, `scenario_A fail_count=${sA.fail_count}, expected 19`);
  check(sA.server_comments_posted === 1, `scenario_A server_comments_posted=${sA.server_comments_posted}, expected 1`);
  check(sA.server_releases === 1, `scenario_A server_releases=${sA.server_releases}, expected 1`);
  check(sA.server_patches === 1, `scenario_A server_patches=${sA.server_patches}, expected 1`);
  check(sA.server_wakes === 1, `scenario_A server_wakes=${sA.server_wakes}, expected 1`);
  check(sA.issue_locked_at_end === false, `scenario_A issue_locked_at_end=${sA.issue_locked_at_end}, expected false`);
  check(sA.final_assignee === 'claude-cli', `scenario_A final_assignee=${sA.final_assignee}, expected claude-cli`);

  const sB = summary.scenario_B_20_board_handoff_racers;
  check(sB.ok_count === 1, `scenario_B ok_count=${sB.ok_count}, expected 1`);
  check(sB.fail_count === 19, `scenario_B fail_count=${sB.fail_count}, expected 19`);
  check(sB.server_comments_posted === 1, `scenario_B server_comments_posted=${sB.server_comments_posted}, expected 1`);
  check(sB.server_force_releases === 1, `scenario_B server_force_releases=${sB.server_force_releases}, expected 1`);
  check(sB.server_patches === 1, `scenario_B server_patches=${sB.server_patches}, expected 1`);
  check(sB.server_patch_409s === 0, `scenario_B server_patch_409s=${sB.server_patch_409s}, expected 0`);
  check(sB.server_wakes === 1, `scenario_B server_wakes=${sB.server_wakes}, expected 1`);
  check(sB.issue_locked_at_end === false, `scenario_B issue_locked_at_end=${sB.issue_locked_at_end}, expected false`);

  const sC = summary.scenario_C_503_retry_storm;
  check(sC.initial_failed_step === 'comment', `scenario_C initial_failed_step=${sC.initial_failed_step}, expected comment`);
  check(sC.blind_retry_blocked_duplicate === true, `scenario_C blind_retry_blocked_duplicate=${sC.blind_retry_blocked_duplicate}, expected true`);
  check(sC.storm_recover_ok_count === 1, `scenario_C storm_recover_ok_count=${sC.storm_recover_ok_count}, expected 1`);
  check(sC.storm_recover_already_assigned === 9, `scenario_C storm_recover_already_assigned=${sC.storm_recover_already_assigned}, expected 9`);
  check(sC.total_comments === 1, `scenario_C total_comments=${sC.total_comments}, expected 1`);
  check(sC.total_releases === 1, `scenario_C total_releases=${sC.total_releases}, expected 1`);
  check(sC.total_wakes === 1, `scenario_C total_wakes=${sC.total_wakes}, expected 1`);
  check(sC.issue_locked_at_end === false, `scenario_C issue_locked_at_end=${sC.issue_locked_at_end}, expected false`);

  const sD = summary.scenario_D_20_create_racers;
  check(sD.ok_count === 20, `scenario_D ok_count=${sD.ok_count}, expected 20`);
  check(sD.duplicate_issues_created === 1, `scenario_D duplicate_issues_created=${sD.duplicate_issues_created}, expected 1`);
  check(sD.wakes_triggered === 1, `scenario_D wakes_triggered=${sD.wakes_triggered}, expected 1`);

  summary.failures = failures;
  if (!OWNS_WORK) {
    fs.writeFileSync(path.join(WORK, 'suite2-handoff-results.json'), JSON.stringify(summary, null, 2));
  }
  console.log(JSON.stringify(summary, null, 2));
  if (failures.length > 0) {
    process.exitCode = 1;
  }
} finally {
  server.close();
  if (OWNS_WORK) {
    try { fs.rmSync(WORK, { recursive: true, force: true }); } catch {}
  }
}
