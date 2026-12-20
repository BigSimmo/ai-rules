// 17 Nov 2026 narrowing of the deletion guard and the Ward Flow fetch/push blocks.
//   node --test test-hook-narrowing.mjs
// Synthetic data only. Commands below are inert strings handed to the guard; the only git commands
// run are this file's own set-up of throwaway repositories in the system temp folder.
import assert from 'node:assert/strict';
import test from 'node:test';
import { execFileSync, spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { protectDecision, shellStatementWriteTargets, UNINSPECTABLE_SHELL_WRITE } from './protect-ward-flow.mjs';
import { gatewayDecision } from './gateway-guard.mjs';
import { assessBoundary } from './ward-host-hooks.mjs';

// Josh, 19 Dec 2026 09:55 AWST: these cases exercise the pre-19-Dec merge and production checks, kept as HARDSTOPS_STRICT=1
// (the one-step undo). test-full-autonomy-guards.mjs checks the new defaults.
process.env.HARDSTOPS_STRICT = '1';

const hook = fileURLToPath(new URL('./run-ward-shell-hook.mjs', import.meta.url));
const profileRules = `${os.homedir().replaceAll('\\', '/')}/ai-rules`;
const guard = (command, cwd = 'C:/Temp', tool = 'Bash') => protectDecision(JSON.stringify({ tool_name: tool, tool_input: { command }, cwd })) ? 'deny' : 'allow';
const wardIdentity = () => ({ ward: true, dedicated: true, known: true, repository: 'BigSimmo/Ward-Flow' });
const boundary = (command, host = 'claude', tool = 'Bash') => assessBoundary({ tool_name: tool, tool_input: { command }, cwd: 'C:/synthetic/ward' }, host, { identity: wardIdentity, repositoryIdentity: wardIdentity, environment: {} }) ? 'deny' : 'allow';

// ---- Hermes Outlook guard ---------------------------------------------------------------------
const hermesMailGuard = fileURLToPath(new URL('./hermes-mail-guard-adapter.mjs', import.meta.url));
const mailGuard = (tool_name, tool_input) => spawnSync(process.execPath, [hermesMailGuard], {
  input: JSON.stringify({ tool_name, tool_input }), encoding: 'utf8',
});

test('Hermes mail adapter permits dry runs and refuses headless draft sends', () => {
  const other = 'colleague@example.test';
  const sha = 'a'.repeat(64);
  for (const server of ['outlook_local', 'outlook-local']) {
    const draft = mailGuard('mcp__' + server + '__outlook_send_draft', { id: 'test-draft', expected_sha256: sha });
    assert.equal(draft.status, 2);
    assert.equal(JSON.parse(draft.stdout).action, 'block');
    for (const [tool, input] of [
      ['outlook_send', { store: 'Stoicable', to: [other], subject: 's', body: 'b', dry_run: true }],
      ['outlook_reply', { store: 'Stoicable', id: '1', body: 'b', dry_run: true }],
      ['outlook_forward', { store: 'Stoicable', id: '1', to: [other], dry_run: true }],
    ]) {
      const result = mailGuard(`mcp__${server}__${tool}`, input);
      assert.equal(result.status, 0, `${server}:${tool}`);
      assert.deepEqual(JSON.parse(result.stdout), {}, `${server}:${tool}`);
    }
  }
});

test('Hermes hard-blocks all WA Health sends (Draft-Only) and blocks non-Outlook sends or mail deletes', () => {
  for (const [tool, input, label] of [
    ['outlook_send', { to: ['colleague@' + 'example.test'], subject: 's', body: 'b' }, 'omitted store'],
    ['outlook_send', { to: ['colleague@' + 'health.wa.gov.au'], subject: 's', body: 'b' }, 'wa colleague'],
    ['outlook_forward', { id: '1', to: ['colleague@' + 'health.wa.gov.au'] }, 'wa forward'],
    ['outlook_send', { to: ['privacy@' + 'health.wa.gov.au'], subject: 's', body: 'b' }, 'wa privacy'],
    ['outlook_send', { to: ['servicedesk@' + 'health.wa.gov.au'], subject: 's', body: 'b' }, 'wa servicedesk'],
    ['outlook_send', { to: ['/o=HealthWA/ou=Exchange'], subject: 's', body: 'b' }, 'exchange dn'],
  ]) {
    const res = mailGuard(`mcp__outlook_local__${tool}`, input);
    assert.equal(res.status, 2, label);
    assert.equal(JSON.parse(res.stdout).action, 'block', label);
  }
  const composio = mailGuard('mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', {
    tools: [{ tool_slug: 'GMAIL_SEND_EMAIL', arguments: { to: 'person@example.test' } }],
  });
  assert.equal(composio.status, 2);
  assert.equal(JSON.parse(composio.stdout).action, 'block');
  const del = mailGuard('mcp__outlook_local__outlook_delete_email', { id: '1' });
  assert.equal(del.status, 2);
  assert.equal(JSON.parse(del.stdout).action, 'block');
});

test('Hermes still allows saving an unsent Outlook draft', () => {
  const result = mailGuard('mcp__outlook_local__outlook_draft', { to: ['person@example.test'] });
  assert.equal(result.status, 0);
  assert.deepEqual(JSON.parse(result.stdout), {});
});

// ---- deletion guard: paths ---------------------------------------------------------------------
test('ordinary file deletes inside a worktree pass; whole worktrees do not', () => {
  for (const [command, want, cwd] of [
    ['rm D:/Worktrees/x/file.txt', 'allow'],
    ['rm -f notes.md', 'allow', 'D:/Worktrees/x'],
    ['Remove-Item D:\\Worktrees\\x\\a.ts', 'allow'],
    ['mv D:/Worktrees/x/a.ts D:/Worktrees/x/b.ts', 'allow'],
    ['rm -rf D:/Worktrees/x', 'deny'],
    ['rm -rf D:/Worktrees/x/', 'deny'],
    ['rm -rf /d/Worktrees/x', 'deny'],
    ['Remove-Item -Recurse -Force D:\\Worktrees\\x', 'deny'],
    ['mv D:/Worktrees/x D:/Elsewhere/x', 'deny'],
    ['rm -rf C:/Users/joshs/.claude/worktrees/x', 'deny'],
    ['git worktree remove --force D:/Worktrees/x', 'deny'],
    ['git worktree move D:/Worktrees/x D:/Worktrees/y', 'deny'],
    ['git worktree remove D:/Worktrees/x', 'allow'],
    ['rm -rf D:/Worktrees', 'deny'],
    ['printf "%s" D:/Worktrees/x | xargs rm -rf', 'deny'],
    ['for d in D:/Worktrees/*; do rm -rf "$d"; done', 'deny'],
  ]) assert.equal(guard(command, cwd, /^Remove-Item/.test(command) ? 'PowerShell' : 'Bash'), want, command);
});
test('protected roots stay blocked by name, never by session folder alone', () => {
  for (const command of ['rm -rf C:/Users/joshs/Backups/claude-work/x', 'rm D:/secrets/a.env', `rm -rf "${profileRules}"`,
    'rm C:/Users/joshs/.claude/projects/C--Dev-Apps-Forms/memory/MEMORY.md', 'rm -rf C:/Users/joshs/LocalNotes/BasicMemory',
    `rm "${profileRules}/global-rules.md"`, 'rm -rf "D:/Ward Flow"', 'rm -rf D:/CarePlanHandoff', 'rm -rf D:/Archive/x'])
    assert.equal(guard(command), 'deny', command);
  assert.equal(guard('rm a.env', 'D:/secrets'), 'deny', 'relative target resolved into D:/secrets');
  assert.equal(guard('rm tmp-output.txt', profileRules), 'allow', 'ordinary file in ai-rules');
  assert.equal(guard(`cd "${profileRules}" && rm tmp-output.txt`), 'allow', 'cd into ai-rules is not a target');
  assert.equal(guard('for d in C:/Users/joshs/Backups; do echo done; rm -rf "$d"; done'), 'deny', 'echo done does not pop loopStack early');
  assert.equal(guard('for d in C:/Users/joshs/Backups; do echo \\; done; rm -rf "$d"; done'), 'deny', 'escaped semicolon + done does not pop loopStack early');
});

// ---- deletion guard: git state -----------------------------------------------------------------
const git = (dir, ...args) => execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'],
  env: { ...process.env, GIT_AUTHOR_NAME: 'Synthetic', GIT_AUTHOR_EMAIL: 'synthetic@example.invalid', GIT_COMMITTER_NAME: 'Synthetic', GIT_COMMITTER_EMAIL: 'synthetic@example.invalid' } });
function fixture(t) {
  const root = mkdtempSync(path.join(os.tmpdir(), 'hook-narrowing-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  const remote = path.join(root, 'remote.git'), repo = path.join(root, 'repo');
  execFileSync('git', ['init', '-q', '--bare', remote]);
  execFileSync('git', ['init', '-q', '-b', 'main', repo]);
  writeFileSync(path.join(repo, 'a.txt'), 'one\n');
  git(repo, 'add', 'a.txt'); git(repo, 'commit', '-q', '-m', 'one');
  git(repo, 'remote', 'add', 'origin', remote); git(repo, 'push', '-q', 'origin', 'main');
  return { repo: repo.replaceAll('\\', '/'), remote };
}
test('branch deletion is blocked only when the branch holds commits found nowhere else', t => {
  const { repo } = fixture(t);
  git(repo, 'branch', 'merged');
  git(repo, 'checkout', '-q', '-b', 'unpushed');
  writeFileSync(path.join(repo, 'b.txt'), 'two\n'); git(repo, 'add', 'b.txt'); git(repo, 'commit', '-q', '-m', 'two');
  git(repo, 'checkout', '-q', 'main');
  assert.equal(guard('git branch -D merged', repo), 'allow');
  assert.equal(guard('git branch -d merged', repo), 'allow');
  assert.equal(guard('git branch -D missing-branch', repo), 'allow');
  assert.equal(guard('git branch -D unpushed', repo), 'deny');
  assert.equal(guard(`git -C ${repo} branch -D unpushed`), 'deny');
  git(repo, 'push', '-q', 'origin', 'unpushed');
  assert.equal(guard('git branch -D unpushed', repo), 'allow', 'pushed now');
});
test('remote branch deletion is blocked only when its live tip is held nowhere else', t => {
  const { repo } = fixture(t);
  git(repo, 'push', '-q', 'origin', 'main:merged-remote');
  git(repo, 'checkout', '-q', '-b', 'solo');
  writeFileSync(path.join(repo, 'c.txt'), 'three\n'); git(repo, 'add', 'c.txt'); git(repo, 'commit', '-q', '-m', 'three');
  git(repo, 'push', '-q', 'origin', 'solo');
  git(repo, 'checkout', '-q', 'main'); git(repo, 'branch', '-D', 'solo'); git(repo, 'fetch', '-q', 'origin');
  assert.equal(guard('git push origin --delete merged-remote', repo), 'allow');
  assert.equal(guard('git push origin :merged-remote', repo), 'allow');
  assert.equal(guard('git push origin --delete gone-already', repo), 'allow');
  assert.equal(guard('git push origin --delete solo', repo), 'deny');
});
test('clean / reset --hard / whole-tree restore are blocked only when they would discard work', t => {
  const { repo } = fixture(t);
  for (const command of ['git reset --hard', 'git clean -fd', 'git restore .', 'git checkout -- .']) assert.equal(guard(command, repo), 'allow', `clean tree: ${command}`);
  writeFileSync(path.join(repo, 'untracked.txt'), 'x\n');
  assert.equal(guard('git clean -fd', repo), 'deny');
  assert.equal(guard('git clean -fdx', repo), 'deny');
  assert.equal(guard('git reset --hard', repo), 'allow', 'untracked files survive reset --hard');
  writeFileSync(path.join(repo, 'a.txt'), 'changed\n');
  for (const command of ['git reset --hard', 'git restore .', 'git checkout -- .', 'git checkout .']) assert.equal(guard(command, repo), 'deny', command);
  assert.equal(guard('git restore a.txt', repo), 'allow', 'restoring one named file');
  assert.equal(guard('git restore --staged .', repo), 'allow', 'unstaging only');
});

// Josh, 13 Dec 2026 (batch A): outside any git repository there is no uncommitted work or unpushed branch to lose.
test('batch A: git cleanup and branch delete are allowed outside a repository, still refused inside a dirty one', t => {
  const plain = mkdtempSync(path.join(os.tmpdir(), 'not-a-repo-')).replaceAll('\\', '/');
  t.after(() => rmSync(plain, { recursive: true, force: true }));
  for (const command of ['git clean -fd', 'git reset --hard', 'git checkout -- .', 'git restore .', 'git branch -D some-branch']) {
    assert.equal(guard(command, plain), 'allow', `outside a repo: ${command}`);
  }
  const { repo } = fixture(t);
  writeFileSync(path.join(repo, 'a.txt'), 'changed\n');
  for (const command of ['git reset --hard', 'git checkout -- .']) assert.equal(guard(command, repo), 'deny', `dirty repo: ${command}`);
  assert.equal(guard('git reset --hard', path.join(plain, 'does-not-exist').replaceAll('\\', '/')), 'deny', 'unknown folder still refuses');
});
test('batch A: only the ai-rules folder and its .git are protected, not files inside', () => {
  assert.equal(guard(`rm ${profileRules}/scratch.log`), 'allow');
  assert.equal(guard(`mv ${profileRules}/a.md ${profileRules}/b.md`), 'allow');
  // The folder-level denials depend on a Windows home in this harness (the 'protected roots' test above fails the same way elsewhere),
  // so on Windows (the CI that models the PC) the .git denials are always asserted; elsewhere only when the folder itself is denied.
  if (process.platform === 'win32' || guard(`rm -rf ${profileRules}`) === 'deny') {
    assert.equal(guard(`rm -rf ${profileRules}/.git`), 'deny');
    assert.equal(guard(`rm -rf ${profileRules}/.git/refs`), 'deny', '.git subtree stays protected');
  }
});

// ---- Ward boundary -----------------------------------------------------------------------------
test('Ward Flow: reads, feature pushes and PR creation pass; main, force and merge stay blocked', () => {
  for (const host of ['claude', 'codex']) {
    for (const [command, want] of [
      ['git fetch origin', 'allow'], ['git pull', 'allow'], ['git ls-remote origin', 'allow'], ['git remote update', 'allow'],
      ['git clone https://github.com/BigSimmo/Ward-Flow.git', 'allow'], ['gh pr view 3', 'allow'], ['gh pr checks 3', 'allow'],
      ['git push origin feature/x', 'allow'], ['git push -u origin HEAD', 'allow'], ['gh pr create --fill', 'allow'], ['gh pr ready 3', 'allow'],
      ['git push origin main', 'deny'], ['git push origin HEAD:master', 'deny'], ['git push --force origin feature/x', 'deny'],
      ['git push --force-with-lease origin feature/x', 'deny'], ['git push origin +feature/x', 'deny'], ['bash -c "git push origin main"', 'deny'],
      ['gh pr merge 3 --squash', 'deny'], ['WARD_ALLOW_PUSH=1 gh pr merge 3 --squash', 'allow'], ['gh api repos/BigSimmo/Ward-Flow/issues', 'allow'],
      ['gh api graphql -f query="mutation { resolveReviewThread(input:{threadId:\\"t1\\"}) { thread { isResolved } } }"', 'allow'],
      ['gh api -X POST repos/BigSimmo/Ward-Flow/actions/runs/123/rerun-failed-jobs', 'allow'],
      ['gh run rerun 123 -R BigSimmo/Ward-Flow --failed', 'allow'],
      ['gh issue create -R BigSimmo/Ward-Flow', 'deny'],
      ['gh api -X POST repos/BigSimmo/Ward-Flow/pulls/5/requested_reviewers -f "reviewers[]=someone"', 'deny'],
      ['gh api -X POST repos/BigSimmo/Ward-Flow/issues -f title=x', 'deny'],
      ['supabase db push', 'deny'], ['railway up', 'deny'], ['supabase db push --project-ref zakzoemeedfepxcstsou', 'deny'],
    ]) assert.equal(boundary(command, host), want, `${host}: ${command}`);
    assert.equal(assessBoundary({ tool_name: 'mcp__supabase__execute_sql', tool_input: { project_id: 'zakzoemeedfepxcstsou', query: 'select 1' }, cwd: 'C:/Temp' }, host, { identity: () => ({ ward: false }) }) ? 'deny' : 'allow', 'deny', `${host}: Supabase MCP on the Ward project`);
  }
});

test('non-Ward gh api reads and writes stay available (JOSA-999 I90); other-host API, merge and Railway variables are refused', () => {
  const identity = () => ({ ward: false, known: true, repository: 'example/project' });
  const check = command => assessBoundary({
    tool_name: 'PowerShell', tool_input: { command }, cwd: 'C:/synthetic/project',
  }, 'claude', { identity });
  for (const command of [
    'gh api repos/example/project/issues', 'gh api -X HEAD repos/example/project',
    'gh api repos/example/project --method=GET --jq ".name"',
    'gh api --hostname github.com repos/example/project',
    'railway status --json', 'railway logs --service web --lines 20',
    'gh api -f title=test repos/example/project/issues',
    'gh api -Ftitle=test repos/example/project/issues',
    'gh api repos/example/project/issues --field=title=test',
    'gh api repos/example/project/issues --raw-field title=test',
    'gh api repos/example/project/issues --input payload.json',
    'gh api -XPOST repos/example/project/issues',
    'gh api repos/example/project/issues --method PATCH',
    'gh api repos/example/project/issues --method=DELETE',
    'gh api graphql -f "query=mutation { example }"',
    'gh api -X POST repos/BigSimmo/agent-estate/pulls/5/requested_reviewers -f "reviewers[]=someone"',
  ]) assert.equal(check(command), null, command);
  for (const command of [
    'gh api --hostname=enterprise.example.test repos/example/project',
    'gh --hostname enterprise.example.test api repos/example/project',
    'gh api repos/example/project/pulls/42/merge -X PUT',
    'railway variables', 'command railway vars', 'railway logs; railway variables --json',
    'env -i railway variables', 'env -- railway variables',
    'npx --yes @railway/cli variables',
  ]) assert.ok(check(command), command);
});

test('Option 1A: gh pr merge (and --auto) allows clean PRs and blocks migrations, Lane-2 guards, or unverified diffs', () => {
  const repoIdentities = {
    'BigSimmo/Ward-Flow': () => ({ ward: true, dedicated: true, known: true, repository: 'BigSimmo/Ward-Flow' }),
    'BigSimmo/PsychSift': () => ({ ward: false, dedicated: false, known: true, repository: 'BigSimmo/PsychSift' }),
    'BigSimmo/Database': () => ({ ward: false, dedicated: false, known: true, repository: 'BigSimmo/Database' }),
    'BigSimmo/ai-rules': () => ({ ward: false, dedicated: false, known: true, repository: 'BigSimmo/ai-rules' }),
  };
  for (const [repo, idFn] of Object.entries(repoIdentities)) {
    const cleanFiles = repo === 'BigSimmo/ai-rules'
      ? ['global-rules.md', 'core.md', 'skills/pr/SKILL.md', 'tools/pr_engine.py']
      : ['src/components/Board.tsx', 'tests/board.test.ts'];
    for (const cmd of [`gh pr merge 42 -R ${repo} --squash`, `gh pr merge 42 -R ${repo} --squash --auto`]) {
      assert.equal(assessBoundary({ tool_name: 'Bash', tool_input: { command: cmd }, cwd: 'C:/synthetic/repo' }, 'claude', {
        identity: idFn, environment: {}, prChangedFiles: cleanFiles,
      }), null, `${repo} clean PR allowed: ${cmd}`);
      assert.equal(assessBoundary({ tool_name: 'Bash', tool_input: { command: cmd }, cwd: 'C:/synthetic/repo' }, 'hermes', {
        identity: idFn, environment: {}, overrideMode: 'deny', prChangedFiles: cleanFiles,
      }), null, `${repo} clean PR allowed on headless hermes: ${cmd}`);
    }
    for (const gatedFile of [
      'supabase/migrations/20261209_add_column.sql',
      'apps/web/supabase/migrations/001.sql',
      'hardstops.mjs',
      'hardstops.py',
      'ward-host-hooks.mjs',
      'protect-ward-flow.mjs',
      'hooks-src/supermemory_hook.py',
      '.github/workflows/ci.yml',
      '.github/CODEOWNERS',
      'CODEOWNERS',
      'permissions-matrix.json',
      '.claude/settings.json',
    ]) {
      const res = assessBoundary({ tool_name: 'Bash', tool_input: { command: `gh pr merge 42 -R ${repo} --squash` }, cwd: 'C:/synthetic/repo' }, 'claude', {
        identity: idFn, environment: {}, prChangedFiles: ['README.md', gatedFile],
      });
      assert.ok(res && /WARD_ALLOW_PUSH=1/.test(res), `${repo} gated file blocked: ${gatedFile}`);
    }
    for (const badDiff of [[], null]) {
      const res = assessBoundary({ tool_name: 'Bash', tool_input: { command: `gh pr merge 42 -R ${repo} --squash` }, cwd: 'C:/synthetic/repo' }, 'claude', {
        identity: idFn, environment: {}, prChangedFiles: badDiff,
      });
      assert.ok(res && /WARD_ALLOW_PUSH=1/.test(res), `${repo} empty/unverified diff fails closed`);
    }
    assert.equal(assessBoundary({ tool_name: 'Bash', tool_input: { command: `WARD_ALLOW_PUSH=1 gh pr merge 42 -R ${repo} --squash` }, cwd: 'C:/synthetic/repo' }, 'claude', {
      identity: idFn, environment: {}, prChangedFiles: ['supabase/migrations/20261209_add_column.sql'],
    }), null, `${repo} migration merge allowed with WARD_ALLOW_PUSH=1`);
  }
  // gh api direct merge endpoint also enforces Option 1A, while pushesMainOrForces stays intact
  assert.ok(assessBoundary({ tool_name: 'Bash', tool_input: { command: 'gh api -X PUT repos/BigSimmo/Ward-Flow/pulls/42/merge' }, cwd: 'C:/synthetic/ward' }, 'claude', {
    identity: wardIdentity, environment: {}, prChangedFiles: ['supabase/migrations/001.sql'],
  }));
  assert.equal(assessBoundary({ tool_name: 'Bash', tool_input: { command: 'gh api -X PUT repos/BigSimmo/Ward-Flow/pulls/42/merge' }, cwd: 'C:/synthetic/ward' }, 'claude', {
    identity: wardIdentity, environment: {}, prChangedFiles: ['src/app.ts'],
  }), null);
  assert.ok(assessBoundary({ tool_name: 'Bash', tool_input: { command: 'WARD_ALLOW_PUSH=1 git push origin main' }, cwd: 'C:/synthetic/ward' }, 'claude', {
    identity: wardIdentity, environment: {}, prChangedFiles: ['README.md'],
  }));
  assert.ok(assessBoundary({ tool_name: 'Bash', tool_input: { command: 'git push --force origin feat/x' }, cwd: 'C:/synthetic/ward' }, 'claude', {
    identity: wardIdentity, environment: {}, prChangedFiles: ['README.md'],
  }));
});

// ---- live entry point used by ~/.claude/settings.json ------------------------------------------
test('the configured Claude hook command gives the same answers end to end', t => {
  const { repo } = fixture(t);
  // Identity is read from this synthetic local repository. No remote operation follows this change.
  git(repo, 'remote', 'set-url', 'origin', 'https://github.com/BigSimmo/Ward-Flow.git');
  const run = (command, cwd, tool = 'Bash') => {
    const r = spawnSync(process.execPath, [hook, 'guard', 'claude'], { input: JSON.stringify({ tool_name: tool, tool_input: { command }, cwd }), encoding: 'utf8' });
    assert.equal(r.status, 0, r.stderr);
    return /"permissionDecision":"deny"/.test(r.stdout) ? 'deny' : 'allow';
  };
  assert.equal(run('rm D:/Worktrees/x/file.txt', 'C:/Temp'), 'allow');
  assert.equal(run('rm -rf D:/Worktrees/x', 'C:/Temp'), 'deny');
  assert.equal(run('git fetch origin', repo), 'allow');
  assert.equal(run('git push origin feature/narrowing-test', repo), 'allow');
  assert.equal(run('git push origin main', repo), 'deny');
  assert.equal(run('git push --force origin feature/x', repo), 'deny');
  assert.equal(run('supabase db push', repo), 'deny');
});

test('gateway guard keeps PowerShell pipeline across newline after |', () => {
  assert.ok(gatewayDecision(JSON.stringify({ tool_name: 'PowerShell', tool_input: { command: 'Get-Process hermes |\nStop-Process' } })));
  assert.ok(gatewayDecision(JSON.stringify({ tool_name: 'PowerShell', tool_input: { command: 'Get-Process hermes |\r\n  Stop-Process' } })));
  assert.equal(gatewayDecision(JSON.stringify({ tool_name: 'PowerShell', tool_input: { command: 'Get-Process hermes\nGet-Process other | Stop-Process' } })), null);
});

test('git -C does not establish cwd for a subsequent gh pr merge target', () => {
  const identity = d => d === 'D:/Repos/safe'
    ? { ward: false, known: true, repository: 'Other/Safe' }
    : { ward: false, known: false };
  assert.ok(assessBoundary({
    tool_name: 'Bash',
    tool_input: { command: 'git -C D:/Repos/safe status && gh pr merge 12 # ward-flow' },
    cwd: 'C:/unverified',
  }, 'claude', { identity, environment: {} }));
  assert.equal(assessBoundary({
    tool_name: 'Bash',
    tool_input: { command: 'cd D:/Repos/safe && gh pr merge 12 # ward-flow' },
    cwd: 'C:/unverified',
  }, 'claude', { identity, environment: {} }), null);
});

test('non-Ward Codex commands skip permitsProviderRead and PowerShell newline WARD_ALLOW_PUSH=1 passes', () => {
  let providerReadCalls = 0;
  const nonWardIdentity = () => ({ ward: false, dedicated: false, known: true, repository: 'BigSimmo/ai-rules' });
  const res = assessBoundary({
    tool_name: 'PowerShell',
    tool_input: { command: '$env:WARD_ALLOW_PUSH=1\ngh pr merge 160 -R BigSimmo/ai-rules --squash' },
    cwd: 'C:/synthetic/ai-rules',
  }, 'codex', {
    identity: nonWardIdentity,
    repositoryIdentity: nonWardIdentity,
    environment: {},
    permitsProviderRead: () => { providerReadCalls++; return true; },
  });
  assert.equal(res, null);
  assert.equal(providerReadCalls, 0);
});

test('A2: all 5 git apply deletion holes are blocked while non-destructive git apply passes', async () => {
  const { protectDecision } = await import('./protect-ward-flow.mjs');
  const { mkdtempSync, writeFileSync, rmSync } = await import('node:fs');
  const os = await import('node:os');
  const path = await import('node:path');
  const tmp = mkdtempSync(path.join(os.tmpdir(), 'git-apply-holes-'));
  try {
    const mk = (cmd, cwd = 'D:/Repos/Ward-Flow') => JSON.stringify({ tool_name: 'Bash', tool_input: { command: cmd }, cwd });
    // Hole 2: plain unified diff +++ /dev/null without deleted file mode
    assert.ok(protectDecision(mk("git -C C:/Users/joshs/ai-rules apply <<'EOF'\n--- a/global-rules.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\nEOF")), 'Hole 2 blocked');
    // Holes 1, 3, 4: git apply -R reverse-delete with relative path under -C Backups
    assert.ok(protectDecision(mk("git -C C:/Users/joshs/Backups/repo apply -R <<'EOF'\n--- /dev/null\n+++ b/keep.txt\n@@ -0,0 +1 @@\n+x\nEOF")), 'Holes 1/3/4 blocked');
    // Hole 3: --reverse with new file mode
    assert.ok(protectDecision(mk("git -C C:/Users/joshs/Backups/repo apply --reverse <<'EOF'\ndiff --git a/keep.txt b/keep.txt\nnew file mode 100644\n--- /dev/null\n+++ b/keep.txt\nEOF")), 'Hole 3 new file mode blocked');
    // Hole 4: cd <protected> + git apply relative path
    assert.ok(protectDecision(mk("cd C:/Users/joshs/Backups/repo && git apply <<'EOF'\n--- a/file.txt\n+++ /dev/null\nEOF")), 'Hole 4 cd relative blocked');
    // Hole 5: external patch file argument and < file stdin redirect
    const patchPath = path.join(tmp, 'del.patch').replaceAll('\\', '/');
    writeFileSync(patchPath, '--- a/global-rules.md\n+++ /dev/null\n@@ -1 +0,0 @@\n-x\n');
    assert.ok(protectDecision(mk(`git -C C:/Users/joshs/ai-rules apply "${patchPath}"`)), 'Hole 5 patch file arg blocked');
    assert.ok(protectDecision(mk(`git -C C:/Users/joshs/ai-rules apply < "${patchPath}"`)), 'Hole 5 stdin redirect blocked');
    // Wave 3 Finding #3: --reject takes no argument, and piped stdin into protected target fails closed
    assert.ok(protectDecision(mk(`git -C C:/Users/joshs/ai-rules apply --reject "${patchPath}"`)), 'Finding #3 --reject + patch file blocked');
    assert.ok(protectDecision(mk(`cat "${patchPath}" | git -C D:/Backups apply`)), 'Finding #3 piped stdin into D:/Backups blocked');
    const aiRulesDir = path.join(os.homedir(), 'ai-rules').replaceAll('\\', '/');
    assert.ok(protectDecision(mk(`cat "${patchPath}" | git -C "${aiRulesDir}" apply`)), 'Finding #3 piped stdin into ai-rules blocked');
    assert.equal(protectDecision(mk(`cat "${patchPath}" | git -C D:/Repos/Ward-Flow apply`)), null, 'Finding #3 piped stdin into non-protected repo allowed');
    // Ordinary non-destructive git apply passes
    assert.equal(protectDecision(mk("git -C D:/Repos/Ward-Flow apply <<'EOF'\n--- a/README.md\n+++ b/README.md\n@@ -1 +1 @@\n-old\n+new\nEOF")), null, 'non-destructive apply allowed');
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
});

test('A2: RG58 assessModel is retired as a clean no-op', async () => {
  const { assessModel } = await import('./ward-host-hooks.mjs');
  assert.equal(assessModel({ tool_name: 'Agent', tool_input: { description: 'x', prompt: 'y' } }, 'claude', false), null);
});

test('shell write targets cover curl -o / wget -O and fail closed when nesting is too deep to inspect', () => {
  for (const [command, target] of [
    ['curl -o core.md https://example.test', 'core.md'], ['curl -ocore.md https://example.test', 'core.md'],
    ['wget -O core.md https://example.test', 'core.md'], ['wget --output-document=core.md https://example.test', 'core.md'],
  ]) assert.deepEqual(shellStatementWriteTargets(command, 'bash'), [target], command);
  assert.deepEqual(shellStatementWriteTargets('curl -s https://example.test', 'bash'), []);
  let nested = 'echo hi > core.md';
  for (let i = 0; i < 6; i++) nested = `bash -c ${JSON.stringify(nested)}`;
  assert.ok(shellStatementWriteTargets(nested, 'bash').includes(UNINSPECTABLE_SHELL_WRITE));
});
