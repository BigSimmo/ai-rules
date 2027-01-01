// G4 (Josh, 19 Dec 2026): save a copy first, then carry on. Synthetic repos in a temp folder; nothing is pushed.
//   node --test test-g4-autosave.mjs
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { foldLineContinuations, protectDecision } from './protect-ward-flow.mjs';
import { pushesMainOrForces } from './ward-host-hooks.mjs';
import { saveCheckout, saveCommand } from './save-before-delete.mjs';

const root = mkdtempSync(path.join(homedir(), 'g4-autosave-test-')).replaceAll('\\', '/');
process.env.WARD_AUTOSAVE_DIR = `${root}/saves`;
const git = (cwd, ...a) => execFileSync('git', ['-C', cwd, '-c', 'user.name=t', '-c', 'user.email=t@invalid', ...a], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
const decide = (command, cwd) => protectDecision(JSON.stringify({ tool_name: 'Bash', tool_input: { command }, cwd }));
const fresh = name => {
  const dir = `${root}/${name}`;
  mkdirSync(dir); git(dir, 'init', '-q', '-b', 'main');
  writeFileSync(`${dir}/a.txt`, 'one\n'); git(dir, 'add', 'a.txt'); git(dir, 'commit', '-qm', 'one');
  return dir;
};

test('unpushed branch delete: blocked with the save command, allowed after a save, blocked again after new commits', () => {
  const dir = fresh('b1');
  git(dir, 'checkout', '-qb', 'feature'); writeFileSync(`${dir}/b.txt`, 'x'); git(dir, 'add', 'b.txt'); git(dir, 'commit', '-qm', 'two'); git(dir, 'checkout', '-q', 'main');
  const blocked = decide('git branch -D feature', dir);
  assert.match(blocked, /BLOCKED: this deletes a branch/);
  assert.ok(blocked.includes(saveCommand(dir)), 'names the one-line save command');
  assert.equal(saveCheckout(dir).ok, true);
  assert.equal(decide('git branch -D feature', dir), null);
  git(dir, 'checkout', '-q', 'feature'); writeFileSync(`${dir}/c.txt`, 'y'); git(dir, 'add', 'c.txt'); git(dir, 'commit', '-qm', 'three'); git(dir, 'checkout', '-q', 'main');
  assert.match(decide('git branch -D feature', dir), /BLOCKED/, 'a save of an older tip does not cover new commits');
});

test('uncommitted work: reset --hard and clean -fd need a save of exactly that state', () => {
  const dir = fresh('d1');
  writeFileSync(`${dir}/a.txt`, 'changed\n'); writeFileSync(`${dir}/new.txt`, 'untracked\n');
  assert.match(decide('git reset --hard', dir), /BLOCKED: this git command would throw away/);
  assert.match(decide('git clean -fd', dir), /SAVE FIRST/);
  assert.equal(saveCheckout(dir).ok, true);
  assert.equal(decide('git reset --hard', dir), null);
  assert.equal(decide('git clean -fd', dir), null);
  writeFileSync(`${dir}/new.txt`, 'edited after the save\n');
  assert.match(decide('git reset --hard', dir), /BLOCKED/, 'work changed after the save');
});

test('clean -x (ignored files are not in a save) stays blocked', () => {
  const dir = fresh('x1'); writeFileSync(`${dir}/.gitignore`, 'ign.txt\n'); git(dir, 'add', '.gitignore'); git(dir, 'commit', '-qm', 'ig');
  writeFileSync(`${dir}/ign.txt`, 'keep me');
  assert.equal(saveCheckout(dir).ok, true);
  assert.match(decide('git clean -fdx', dir), /BLOCKED/);
});

test('forced worktree remove and whole-folder removal are allowed only after a save', () => {
  const dir = fresh('w1'); const wt = `${root}/w1-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'wt-branch', wt);
  writeFileSync(`${wt}/scratch.txt`, 'uncommitted');
  assert.match(decide(`git -C ${dir} worktree remove --force ${wt}`, dir), /SAVE FIRST/);
  assert.match(decide(`rm -rf ${wt}`, dir), /BLOCKED: this command deletes or moves a whole git worktree/);
  assert.equal(saveCheckout(wt).ok, true);
  assert.equal(decide(`git -C ${dir} worktree remove --force ${wt}`, dir), null);
  assert.equal(decide(`rm -rf ${wt}`, dir), null);
});

test('worktree remove force abbreviations and repeated flags still need a save', () => {
  const dir = fresh('remove-options');
  const worktree = `${root}/worktree with spaces`;
  git(dir, 'worktree', 'add', '-q', '-b', 'remove-options-branch', worktree);
  const command = `git -C "${dir}" worktree remove`;
  writeFileSync(`${worktree}/scratch.txt`, 'unsaved fixture');
  assert.match(decide(`${command} --fo "${worktree}"`, dir), /SAVE FIRST/);
  assert.match(decide(`${command} -ff "${worktree}"`, dir), /SAVE FIRST/);
  assert.equal(saveCheckout(worktree).ok, true);
  assert.equal(decide(`${command} --fo "${worktree}"`, dir), null);
});

test('plain worktree remove protects local-only ignored files', () => {
  const dir = fresh('remove-ignored');
  const worktree = `${root}/ignored worktree`;
  git(dir, 'worktree', 'add', '-q', '-b', 'remove-ignored-branch', worktree);
  writeFileSync(`${worktree}/.gitignore`, 'local-only.txt\nnode_modules/\n');
  git(worktree, 'add', '.gitignore');
  git(worktree, 'commit', '-qm', 'ignored file fixture');
  const command = `git -C "${dir}" worktree remove`;
  assert.equal(decide(`${command} -- "${worktree}"`, dir), null);
  mkdirSync(`${worktree}/node_modules`);
  writeFileSync(`${worktree}/node_modules/module.js`, 'synthetic dependency');
  assert.equal(decide(`${command} "${worktree}"`, dir), null);
  writeFileSync(`${worktree}/local-only.txt`, 'ignored fixture');
  assert.match(decide(`${command} -- "${worktree}"`, dir), /ignored/);
});

test('worktree remove resolves unique basenames and attached/global git options', () => {
  const dir = fresh('remove-basename');
  const worktree = `${root}/unique-wt-name`;
  git(dir, 'worktree', 'add', '-q', '-b', 'remove-basename-branch', worktree);
  writeFileSync(`${worktree}/.gitignore`, '.env\n');
  git(worktree, 'add', '.gitignore');
  git(worktree, 'commit', '-qm', 'ignore env');
  assert.equal(decide(`git -C "${dir}" worktree remove unique-wt-name`, dir), null, 'clean unique basename remains allowed');
  writeFileSync(`${worktree}/.env`, 'LOCAL_ONLY=1\n');
  assert.match(decide(`git -C "${dir}" worktree remove unique-wt-name`, dir), /ignored/);
  assert.match(decide(`git -C"${dir}" worktree remove unique-wt-name`, dir), /ignored/);
  assert.match(decide(`git -cfoo=bar -C "${dir}" worktree remove unique-wt-name`, dir), /ignored/);
  assert.match(decide(`git --exec-path=/usr/lib/git-core -C "${dir}" worktree remove unique-wt-name`, dir), /ignored/);
  assert.match(decide(`git --config-env=test.val=HOME -C "${dir}" worktree remove unique-wt-name`, dir), /ignored/);
  const forced = decide(`git -C "${dir}" worktree remove --force unique-wt-name`, dir);
  assert.match(forced, /SAVE FIRST/);
  assert.ok(forced.includes(saveCommand(worktree)), 'SAVE FIRST names the resolved worktree path');
  assert.equal(decide(`git -C"${dir}" worktree remove --force unique-wt-name`, dir), forced);
  rmSync(`${worktree}/.env`);
  assert.equal(saveCheckout(worktree).ok, true);
  assert.equal(decide(`git -C "${dir}" worktree remove --force unique-wt-name`, dir), null);
});

test('plain worktree remove still guards unique detached HEAD when autosave is off or strict mode is on', () => {
  const dir = fresh('remove-detached-strict');
  const wt = `${root}/dw-strict-wt`;
  git(dir, 'worktree', 'add', '-q', '--detach', wt);
  const wtBranch = `${root}/dw-strict-branch`;
  git(dir, 'worktree', 'add', '-q', '-b', 'kept-branch', wtBranch);
  writeFileSync(`${wt}/u.txt`, 'u'); git(wt, 'add', 'u.txt'); git(wt, 'commit', '-qm', 'unique detached');
  for (const key of ['HARDSTOPS_NO_AUTOSAVE', 'HARDSTOPS_STRICT']) {
    process.env[key] = '1';
    try {
      const blocked = decide(`git -C "${dir}" worktree remove "${wt}"`, dir);
      assert.match(blocked, /BLOCKED/);
      assert.doesNotMatch(blocked, /SAVE FIRST/);
      assert.equal(decide(`git -C "${dir}" worktree remove "${wtBranch}"`, dir), null, `clean branch worktree stays allowed under ${key}`);
    } finally {
      delete process.env[key];
    }
  }
});

test('a checkout holding a nested repository stays blocked after a save (Codex, PR 721)', () => {
  const dir = fresh('n1'); const wt = `${root}/n1-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'n-branch', wt);
  mkdirSync(`${wt}/deep/inner`, { recursive: true });
  git(`${wt}/deep/inner`, 'init', '-q', '-b', 'main');
  writeFileSync(`${wt}/deep/inner/x.txt`, 'only here'); git(`${wt}/deep/inner`, 'add', 'x.txt'); git(`${wt}/deep/inner`, 'commit', '-qm', 'nested');
  writeFileSync(`${wt}/deep/inner/scratch.txt`, 'untracked');
  assert.equal(saveCheckout(wt).ok, true);
  assert.match(decide(`git -C ${dir} worktree remove --force ${wt}`, dir), /SAVE FIRST/);
  assert.match(decide(`rm -rf ${wt}`, dir), /BLOCKED/);
});

test('plain worktree remove of a clean detached worktree with unique commits needs a save (Codex, PR 721)', () => {
  const dir = fresh('dw1'); const wt = `${root}/dw1-wt`;
  git(dir, 'worktree', 'add', '-q', '--detach', wt);
  assert.equal(decide(`git -C ${dir} worktree remove ${wt}`, dir), null, 'detached on a commit main already has');
  writeFileSync(`${wt}/n.txt`, 'n'); git(wt, 'add', 'n.txt'); git(wt, 'commit', '-qm', 'only here');
  assert.match(decide(`git -C ${dir} worktree remove ${wt}`, dir), /SAVE FIRST/);
  assert.equal(saveCheckout(wt).ok, true);
  assert.equal(decide(`git -C ${dir} worktree remove ${wt}`, dir), null);
  const wt2 = `${root}/dw1-wt2`;
  git(dir, 'worktree', 'add', '-q', '-b', 'onbranch', wt2);
  writeFileSync(`${wt2}/m.txt`, 'm'); git(wt2, 'add', 'm.txt'); git(wt2, 'commit', '-qm', 'branch keeps it');
  assert.equal(decide(`git -C ${dir} worktree remove ${wt2}`, dir), null, 'a branch still holds the commits');
});

test('hard stops stay: git worktree move, protected roots, main push, folder of checkouts', () => {
  const dir = fresh('h1'); assert.equal(saveCheckout(dir).ok, true);
  assert.match(decide(`git worktree move ${dir} ${root}/elsewhere`, dir), /BLOCKED/);
  assert.match(decide('rm -rf C:/Users/joshs/Backups/old', dir), /protected root/);
});

test('off switch: HARDSTOPS_NO_AUTOSAVE=1 ignores saves and blocks as before', () => {
  const dir = fresh('o1'); writeFileSync(`${dir}/a.txt`, 'changed\n');
  assert.equal(saveCheckout(dir).ok, true);
  process.env.HARDSTOPS_NO_AUTOSAVE = '1';
  try { const r = decide('git reset --hard', dir); assert.match(r, /BLOCKED/); assert.doesNotMatch(r, /SAVE FIRST/); }
  finally { delete process.env.HARDSTOPS_NO_AUTOSAVE; }
});

test('a failed save keeps the block (not a repo)', () => {
  const plain = `${root}/plain`; mkdirSync(plain);
  assert.equal(saveCheckout(plain).ok, false);
});

// Independent review of PR 918 (27 Dec 2026): strict mode lost the plain-text block on forced worktree removal, so
// wrapped forms the parser cannot see through passed; and plain removals inside protected roots were wrongly refused.
const decideTool = payload => protectDecision(JSON.stringify(payload));
const withEnv = (key, fn) => {
  const before = process.env[key];
  process.env[key] = '1';
  try { return fn(); } finally { if (before === undefined) delete process.env[key]; else process.env[key] = before; }
};

test('strict mode blocks forced worktree removal however it is wrapped (PR 918 review)', () => {
  const wrapped = [
    { tool_name: 'Bash', tool_input: { command: 'echo /tmp/wtX | xargs git worktree remove --force' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'find /tmp -maxdepth 0 -exec git worktree remove --force {} \\;' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'eval "git worktree remove --force /tmp/wtX"' }, cwd: '/tmp' },
    { tool_name: 'mcp__git__git_command', tool_input: { args: 'git worktree remove --force /tmp/wtX' } },
    { tool_name: 'Bash', tool_input: { command: 'git worktree remove --fo /tmp/wtX' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'git worktree remove -qf /tmp/wtX' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'git worktree remove /tmp/wtX --force' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'git.exe worktree remove --force /tmp/wtX' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'git.exe -C /tmp worktree remove --fo /tmp/wtX' }, cwd: '/tmp' },
  ];
  for (const key of ['HARDSTOPS_STRICT', 'HARDSTOPS_NO_AUTOSAVE']) {
    withEnv(key, () => {
      for (const payload of wrapped) {
        assert.match(String(decideTool(payload)), /BLOCKED: this command deletes or moves a whole git worktree/, `${key}: ${JSON.stringify(payload.tool_input)}`);
      }
      // A plain removal and a path that only contains "-f" inside a word stay allowed.
      assert.equal(decideTool({ tool_name: 'Bash', tool_input: { command: 'git worktree remove /tmp/agent-fix' }, cwd: '/tmp' }), null);
    });
  }
});

test('plain worktree removal inside a protected root is allowed again, with its checks kept (PR 918 review)', () => {
  const allowed = [
    { tool_name: 'Bash', tool_input: { command: 'git worktree remove D:/Ward-Flow/.claude/worktrees/agent-1' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'git -C D:/Ward-Flow worktree remove D:/wf-wt/pr-5' }, cwd: '/tmp' },
    { tool_name: 'Bash', tool_input: { command: 'git.exe -C D:/Ward-Flow worktree remove D:/wf-wt/pr-5' }, cwd: '/tmp' },
    { tool_name: 'exec_command', tool_input: { cmd: 'git worktree remove D:/Ward-Flow/.claude/worktrees/agent-1', workdir: 'D:/Ward-Flow' } },
    { tool_name: 'mcp__git__git_command', tool_input: { args: 'git worktree remove D:/Ward-Flow/.claude/worktrees/agent-1' } },
  ];
  const blocked = [
    // Forced removal and other deletes in the same command keep the protected-root block.
    [{ tool_name: 'Bash', tool_input: { command: 'git -C D:/Ward-Flow worktree remove --force D:/wf-wt/pr-5' }, cwd: '/tmp' }, /BLOCKED/],
    [{ tool_name: 'Bash', tool_input: { command: 'git worktree remove D:/Ward-Flow/.claude/worktrees/agent-1 && rm -rf D:/Backups/y' }, cwd: '/tmp' }, /BLOCKED/],
    [{ tool_name: 'Bash', tool_input: { command: 'git worktree remove /tmp/x $(rm -rf D:/Backups/y)' }, cwd: '/tmp' }, /BLOCKED/],
    [{ tool_name: 'Bash', tool_input: { command: 'git worktree remove /tmp/x `rm -rf D:/Backups/y`' }, cwd: '/tmp' }, /BLOCKED/],
  ];
  for (const mode of [null, 'HARDSTOPS_STRICT']) {
    const run = () => {
      for (const payload of allowed) assert.equal(decideTool(payload), null, `${mode ?? 'autosave'}: ${JSON.stringify(payload.tool_input)}`);
      for (const [payload, re] of blocked) assert.match(String(decideTool(payload)), re, `${mode ?? 'autosave'}: ${JSON.stringify(payload.tool_input)}`);
    };
    if (mode) withEnv(mode, run); else run();
  }
  // The parser's ignored-file check still runs when the tool's own folder is a protected root.
  const dir = fresh('remove-protected-cwd');
  const worktree = `${root}/protected-cwd-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'protected-cwd-branch', worktree);
  writeFileSync(`${worktree}/.gitignore`, '.env\n'); git(worktree, 'add', '.gitignore'); git(worktree, 'commit', '-qm', 'ignore env');
  const codex = { tool_name: 'exec_command', tool_input: { cmd: `git -C "${dir}" worktree remove "${worktree}"`, workdir: 'D:/Ward-Flow' } };
  assert.equal(decideTool(codex), null);
  writeFileSync(`${worktree}/.env`, 'LOCAL_ONLY=1\n');
  assert.match(String(decideTool(codex)), /ignored/);
});

test('plain worktree removal treats an ignored tsbuildinfo as rebuildable (PR 918 review)', () => {
  const dir = fresh('remove-tsbuildinfo');
  const worktree = `${root}/tsbuildinfo-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'tsbuildinfo-branch', worktree);
  writeFileSync(`${worktree}/.gitignore`, '*.tsbuildinfo\nnotes.txt\n'); git(worktree, 'add', '.gitignore'); git(worktree, 'commit', '-qm', 'ignore build info');
  mkdirSync(`${worktree}/packages/app`, { recursive: true });
  writeFileSync(`${worktree}/packages/app/index.ts`, 'export {};\n'); git(worktree, 'add', 'packages'); git(worktree, 'commit', '-qm', 'app');
  writeFileSync(`${worktree}/tsconfig.tsbuildinfo`, '{"program":{}}');
  writeFileSync(`${worktree}/packages/app/tsconfig.tsbuildinfo`, '{"program":{}}');
  const command = `git -C "${dir}" worktree remove "${worktree}"`;
  assert.equal(decide(command, dir), null);
  writeFileSync(`${worktree}/notes.txt`, 'local only');
  assert.match(decide(command, dir), /ignored/, 'other ignored files still block');
});

test('plain worktree removal resolves unique basenames under --git-dir (PR 918 audit)', () => {
  const dir = fresh('remove-git-dir');
  const other = `${root}/other-git-dir-cwd`;
  const worktree = `${root}/nested-git-dir/wt-secret`;
  const cleanWt = `${root}/nested-git-dir/wt-clean`;
  mkdirSync(other, { recursive: true });
  git(dir, 'worktree', 'add', '-q', '-b', 'git-dir-dirty', worktree);
  git(dir, 'worktree', 'add', '-q', '-b', 'git-dir-clean', cleanWt);
  writeFileSync(`${worktree}/.gitignore`, '.env\n'); git(worktree, 'add', '.gitignore'); git(worktree, 'commit', '-qm', 'ignore env');
  writeFileSync(`${worktree}/.env`, 'LOCAL_ONLY=1\n');
  assert.match(decide(`git --git-dir="${dir}/.git" worktree remove wt-secret`, other), /ignored/);
  assert.match(decide(`git --git-dir "${dir}/.git" worktree remove wt-secret`, other), /ignored/);
  assert.equal(decide(`git --git-dir="${dir}/.git" worktree remove wt-clean`, other), null);
});

test('line-continuation forced worktree removals stay blocked in strict and autosave modes (PR 918 audit)', () => {
  const dir = fresh('remove-line-cont');
  const worktree = `${root}/line-cont-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'line-cont-branch', worktree);
  const bashCases = [
    `git worktree remove \\\n--force "${worktree}"`,
    `git worktree remove \\\r\n--force "${worktree}"`,
    `git worktree remove \\\n-f "${worktree}"`,
    `git worktree remove "${worktree}" \\\n--force`,
    `git worktree \\\nremove --force "${worktree}"`,
    `git -C "${dir}" worktree remove \\\n--force "${worktree}"`,
  ];
  const pwshCases = [
    `git worktree remove \`\n--force "${worktree}"`,
  ];
  for (const key of ['HARDSTOPS_STRICT', 'HARDSTOPS_NO_AUTOSAVE']) {
    withEnv(key, () => {
      for (const cmd of bashCases) {
        assert.match(String(decideTool({ tool_name: 'Bash', tool_input: { command: cmd }, cwd: dir })), /BLOCKED: this command deletes or moves a whole git worktree/, `${key}: ${JSON.stringify(cmd)}`);
      }
      for (const cmd of pwshCases) {
        assert.match(String(decideTool({ tool_name: 'PowerShell', tool_input: { command: cmd }, cwd: dir })), /BLOCKED: this command deletes or moves a whole git worktree/, `${key}: ${JSON.stringify(cmd)}`);
      }
    });
  }
  for (const cmd of bashCases) {
    assert.match(String(decideTool({ tool_name: 'Bash', tool_input: { command: cmd }, cwd: dir })), /BLOCKED: this command deletes or moves a whole git worktree/, `autosave: ${JSON.stringify(cmd)}`);
  }
  assert.match(String(decideTool({ tool_name: 'PowerShell', tool_input: { command: pwshCases[0] }, cwd: dir })), /BLOCKED: this command deletes or moves a whole git worktree/, 'autosave pwsh');
  // Plain removal split across lines stays allowed when clean.
  assert.equal(decideTool({ tool_name: 'Bash', tool_input: { command: `git -C "${dir}" worktree remove \\\n"${worktree}"` }, cwd: dir }), null);
});

test('a redirection or comment does not hide the worktree being removed (PR 918 review, 29 Dec 2026)', () => {
  const dir = fresh('remove-redirect');
  const ignored = `${root}/redirect-ignored`, detached = `${root}/redirect-detached`, clean = `${root}/redirect-clean`;
  git(dir, 'worktree', 'add', '-q', '-b', 'redirect-ignored', ignored);
  writeFileSync(`${ignored}/.gitignore`, '.env\n'); git(ignored, 'add', '.gitignore'); git(ignored, 'commit', '-qm', 'ignore env');
  writeFileSync(`${ignored}/.env`, 'LOCAL_ONLY=1\n');
  git(dir, 'worktree', 'add', '-q', '--detach', detached);
  writeFileSync(`${detached}/u.txt`, 'u'); git(detached, 'add', 'u.txt'); git(detached, 'commit', '-qm', 'unique detached');
  git(dir, 'worktree', 'add', '-q', '-b', 'redirect-clean', clean);
  const tails = [' 2>/dev/null', ' 2>&1', ' > /dev/null 2>&1', ' >/dev/null', '>/dev/null', ' 2> /dev/null', ' 2>&1 | tail -3', ' # tidy up'];
  const run = (tool_name, command) => decideTool({ tool_name, tool_input: { command }, cwd: dir });
  for (const tail of tails) {
    assert.match(String(run('Bash', `git worktree remove "${ignored}"${tail}`)), /ignored/, tail);
    assert.match(String(run('Bash', `git worktree remove "${detached}"${tail}`)), /SAVE FIRST/, tail);
    assert.equal(run('Bash', `git worktree remove "${clean}"${tail}`), null, tail);
    assert.match(String(run('Bash', `git worktree remove --force "${clean}"${tail}`)), /SAVE FIRST/, tail);
  }
  assert.match(String(run('PowerShell', `git worktree remove "${ignored}" 2>$null`)), /ignored/);
  assert.match(String(run('PowerShell', `git worktree remove "${ignored}" *> $null`)), /ignored/);
  assert.equal(saveCheckout(clean).ok, true);
  assert.equal(run('Bash', `git worktree remove --force "${clean}" 2>&1`), null, 'a saved worktree passes with a redirection too');
});

test('git.exe worktree prune stays allowed and a long flag is read quickly (PR 918 review, 29 Dec 2026)', () => {
  for (const git_ of ['git', 'git.exe']) {
    assert.equal(decideTool({ tool_name: 'exec_command', tool_input: { cmd: `${git_} worktree prune`, workdir: 'D:/Ward-Flow' } }), null, git_);
  }
  const started = performance.now();
  decideTool({ tool_name: 'Bash', tool_input: { command: `git worktree remove -${'f'.repeat(50_000)}!` }, cwd: root });
  assert.ok(performance.now() - started < 3000, 'long flag took too long');
});

test('plain worktree removal lets tool leftovers go, names what blocks it, and keeps env and unknown files', () => {
  const dir = fresh('remove-leftovers');
  const worktree = `${root}/leftovers-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'leftovers-branch', worktree);
  writeFileSync(`${worktree}/.gitignore`, 'next-env.d.ts\n.eslintcache\n.DS_Store\n.rules-sync-lock\n*.pyc\n.hypothesis/\n.parcel-cache/\n*.log\ntest-results/\nplaywright-report/\ncoverage/\n.env*\nnotes.txt\nprivate/\n');
  git(worktree, 'add', '.gitignore'); git(worktree, 'commit', '-qm', 'ignore leftovers');
  const put = (rel, body = 'x') => { mkdirSync(path.dirname(`${worktree}/${rel}`), { recursive: true }); writeFileSync(`${worktree}/${rel}`, body); };
  put('apps/web/page.ts'); git(worktree, 'add', 'apps'); git(worktree, 'commit', '-qm', 'app');
  const command = `git -C "${dir}" worktree remove "${worktree}"`;
  for (const rel of ['next-env.d.ts', '.eslintcache', '.DS_Store', 'dev-server.log', 'apps/web/next-env.d.ts', 'test-results/a/error-context.md', 'playwright-report/data/trace.zip', 'coverage/index.html', '.rules-sync-lock', 'tool.pyc', 'apps/web/tool.pyc', '.hypothesis/examples/1', '.parcel-cache/data.mdb']) {
    put(rel);
    assert.equal(decide(command, dir), null, rel);
  }
  for (const rel of ['.env', '.env.local', '.env.log', 'notes.txt', 'private/coverage/a.md', 'test-results/.env', 'coverage/deep/.env.local', '.hypothesis/.env', '.env.pyc']) {
    put(rel);
    const reason = String(decide(command, dir));
    assert.match(reason, /ignored/, rel);
    assert.ok(reason.includes(rel.startsWith('private/') ? 'private' : rel), `names ${rel}: ${reason}`);
    assert.ok(!reason.includes('next-env.d.ts'), 'does not name files that are fine to lose');
    rmSync(`${worktree}/${rel.startsWith('private/') ? 'private' : rel}`, { recursive: true });
  }
  assert.equal(decide(command, dir), null, 'allowed again once the named files are gone');
  mkdirSync(`${worktree}/test-results/clone`); git(`${worktree}/test-results/clone`, 'init', '-q');
  assert.match(String(decide(command, dir)), /test-results\/clone \(a git repository\)/);
  rmSync(`${worktree}/test-results/clone`, { recursive: true });
  // Plain removal only: a forced or whole-folder removal is judged as before, even with a fresh save.
  assert.equal(saveCheckout(worktree).ok, true);
  assert.match(String(decide(`git -C "${dir}" worktree remove --force "${worktree}"`, dir)), /BLOCKED/);
  assert.match(String(decide(`rm -rf "${worktree}"`, dir)), /BLOCKED/);
});

// Windows does not allow > in a folder name.
test('a quoted # or > is part of the path and never hides --force (review of 1908e9a4)', { skip: process.platform === 'win32' }, () => {
  const dir = fresh('remove-quoted-marks');
  for (const name of ['#h', 'a>b', '>']) git(dir, 'worktree', 'add', '-q', '-b', `marks-${name === '#h' ? 1 : name === '>' ? 3 : 2}`, `${dir}/${name}`);
  for (const name of ['#h', 'a>b', '>']) {
    for (const q of ["'", '"']) {
      assert.match(String(decide(`git worktree remove ${q}${name}${q} --force`, dir)), /SAVE FIRST/, name);
      assert.equal(decide(`git worktree remove ${q}${name}${q}`, dir), null, `clean ${name}`);
    }
  }
  assert.match(String(decide('git worktree remove \\#h --force', dir)), /SAVE FIRST/);
  writeFileSync(`${dir}/.git/info/exclude`, '.env\n');
  writeFileSync(`${dir}/#h/.env`, 'LOCAL_ONLY=1\n'); writeFileSync(`${dir}/a>b/.env`, 'LOCAL_ONLY=1\n');
  assert.match(String(decide("git worktree remove '#h'", dir)), /Move these out first: \.env/);
  assert.match(String(decide("git worktree remove 'a>b'", dir)), /Move these out first: \.env/);
  // An unquoted # still starts a comment, and every folder named is checked, not only a single one.
  assert.match(String(decide("git worktree remove '#h' # gone", dir)), /Move these out first: \.env/);
  assert.match(String(decide("git worktree remove $opt '#h'", dir)), /Move these out first: \.env/);
});

test('a wrapped plain removal of a detached worktree with unsaved commits still blocks, as on main', () => {
  const dir = fresh('remove-wrapped-detached');
  const wt = `${dir}/det`;
  git(dir, 'worktree', 'add', '-q', '--detach', wt);
  writeFileSync(`${wt}/u.txt`, 'u'); git(wt, 'add', 'u.txt'); git(wt, 'commit', '-qm', 'unique');
  for (const command of ['xargs git worktree remove det', 'eval "git worktree remove det"', 'bash -c "git worktree remove det"', 'git worktree remove # x\\\n det']) {
    assert.match(String(decide(command, dir)), /SAVE FIRST/, command);
  }
  const env = `${dir}/env`;
  git(dir, 'worktree', 'add', '-q', '-b', 'wrapped-env', env);
  writeFileSync(`${dir}/.git/info/exclude`, '.env\n'); writeFileSync(`${env}/.env`, 'LOCAL_ONLY=1\n');
  for (const command of ['eval "git worktree remove \\\nenv"', "xargs git worktree remove env # it's \\\necho x"]) {
    assert.match(String(decide(command, dir)), /Move these out first: \.env/, command);
  }
});

test('a forced worktree removal inside a wrapper needs a fresh save (review of 19e5c45f)', () => {
  const dir = fresh('remove-wrapped-forced');
  git(dir, 'worktree', 'add', '-q', '-b', 'wrapped-forced', `${dir}/d`);
  writeFileSync(`${dir}/d/unsaved.txt`, 'x');
  const commands = ['eval "git worktree remove d \\\n--force"', 'eval "git worktree remove d --force"', 'eval git worktree remove -f d',
    'bash -c "git worktree remove d --force"', 'bash -lc "git worktree remove d \\\n--force"', 'bash -c "eval \'git worktree remove --force d\'"',
    'xargs git worktree remove d --force', 'echo d | xargs -n 1 git worktree remove --force', 'timeout 5 git worktree remove -f d',
    'eval "cd . && git -C . worktree remove d --force"'];
  commands.push('timeout 5 bash -lc "git worktree remove d --force"', 'sudo -u x sh -c "git worktree remove d --force"', 'xargs -n 1 sh -c "git worktree remove --force d"',
    'find . -name grep -exec git worktree remove --force d +', 'find . -exec grep x {} + -exec git worktree remove -f d +', 'eval "timeout 5 git worktree remove d --force"',
    'su x -c "git worktree remove d --force"', 'su --command="git worktree remove d --force"', 'watch -n 5 "git worktree remove d --force"', 'xargs -I grep git worktree remove d --force');
  for (const command of commands) assert.match(String(decide(command, dir)), /^(?:echo|find)/.test(command) ? /BLOCKED/ : /SAVE FIRST/, command);
  saveCheckout(`${dir}/d`);
  assert.equal(decide('eval "git worktree remove d --force"', dir), null, 'allowed after a save');
  for (const command of ['echo "git worktree remove d --force"', 'gh pr create --body "git worktree remove d --force"', 'eval "git worktree list"', 'xargs git worktree add z']) {
    assert.equal(decide(command, dir), null, command);
  }
});

test('search text and clean, unforced removals inside a wrapper are allowed, as on main (review of 47d22640)', () => {
  const dir = fresh('remove-wrapped-harmless');
  git(dir, 'worktree', 'add', '-q', '-b', 'wrapped-clean', `${dir}/.claude/worktrees/clean`);
  for (const command of ['xargs grep "git worktree remove --force"', 'xargs -0 grep "git worktree remove --force"', 'find . -type f -exec grep "git worktree remove --force" {} +',
    'timeout 30 rg "git worktree remove --force" src', 'xargs grep git worktree remove --force', 'eval "grep \'git worktree remove --force\' a.txt"', 'timeout 5 python3 x.py "git worktree remove d --force"']) {
    assert.equal(decide(command, dir), null, command);
  }
  for (const target of ['.claude/worktrees/clean', `${dir}/.claude/worktrees/clean`, 'D:/Worktrees/x']) {
    for (const wrapper of ['timeout 5', 'nice', 'nice -n 5', 'xargs', 'sudo -u x']) assert.equal(decide(`${wrapper} git worktree remove ${target}`, dir), null, `${wrapper} ${target}`);
    for (const wrapper of ['bash -c', 'bash -lc', 'eval', 'timeout 5 bash -lc']) assert.equal(decide(`${wrapper} "git worktree remove ${target}"`, dir), null, `${wrapper} ${target}`);
  }
  assert.match(String(decide('nice git worktree remove x; nice rm -rf D:/Worktrees/x', dir)), /BLOCKED/);
});

test('a comment never joins the next line, so a delete or push after it stays blocked (review of 1908e9a4)', () => {
  const ps = command => decideTool({ tool_name: 'PowerShell', tool_input: { command }, cwd: root });
  for (const nl of ['\n', '\r\n']) {
    assert.match(String(ps(`# x \`${nl}Remove\`-Item -Recurse C:/Users/joshs/ai-rules`)), /BLOCKED/);
    assert.match(String(ps(`<# x #> # y \`${nl}Remove\`-Item -Recurse C:/Users/joshs/ai-rules`)), /BLOCKED/);
    assert.match(String(decideTool({ tool_name: 'Bash', tool_input: { command: `# x \\${nl}r\\m -rf D:/Backups/x` }, cwd: root })), /BLOCKED/);
    assert.match(String(decideTool({ tool_name: 'Bash', tool_input: { command: `# x \\${nl}rm -rf D:/Backups/x` }, cwd: root })), /BLOCKED/);
  }
  assert.equal(pushesMainOrForces('# x `\ngit pu`sh origin main'), true);
  assert.equal(pushesMainOrForces('git push `\norigin main'), true, 'a real continuation is still joined');
  assert.equal(foldLineContinuations('# x `\ngit a `\nb', 'powershell'), '# x \ngit a b');
  assert.equal(foldLineContinuations("# x \\\ngit a \\\nb '\\\n' \\\\\nc", 'bash'), "# x \ngit a b '\\\n' \\\\\nc");
  assert.equal(foldLineContinuations("a#b \\\nc", 'bash'), 'a#b c', '# inside a word is not a comment');
  assert.equal(foldLineContinuations("@'\n# `\nx `\n'@ `\ny", 'powershell'), "@'\n# `\nx `\n'@ y");
});

test('the CI stamp and test-tool leftovers do not block a plain removal; settings and unknown files do (review of 1908e9a4)', () => {
  const dir = fresh('remove-more-leftovers');
  const worktree = `${root}/more-leftovers-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'more-leftovers', worktree);
  const put = rel => { mkdirSync(path.dirname(`${worktree}/${rel}`), { recursive: true }); writeFileSync(`${worktree}/${rel}`, 'x'); };
  put('supabase/config.toml');
  writeFileSync(`${worktree}/.gitignore`, '.local/\n.coverage\nblob-report/\n.playwright-mcp/\nsupabase/.temp/\n.vercel\n.claude/settings.local.json\n.env*\n');
  git(worktree, 'add', '.gitignore', 'supabase'); git(worktree, 'commit', '-qm', 'ignore');
  const command = `git -C "${dir}" worktree remove "${worktree}"`;
  for (const rel of ['.local/verify-ci-stamp.json', '.coverage', 'blob-report/report.zip', '.playwright-mcp/page.yml', 'supabase/.temp/cli-latest']) {
    put(rel); assert.equal(decide(command, dir), null, rel);
  }
  for (const [rel, named] of [['.local/notes.md', '.local/notes.md'], ['.local/sub/verify-ci-stamp.json', '.local/sub'], ['.claude/settings.local.json', '.claude'], ['.vercel/project.json', '.vercel'], ['supabase/.temp/.env', 'supabase/.temp/.env']]) {
    put(rel);
    assert.ok(String(decide(command, dir)).includes(`Move these out first: ${named}`), `${rel}: ${decide(command, dir)}`);
    rmSync(`${worktree}/${named}`, { recursive: true });
  }
  assert.equal(decide(command, dir), null);
});

test.after(() => rmSync(root, { recursive: true, force: true }));

test('whole-folder removal stays blocked while ignored files a save cannot hold exist (Codex P1, PR 721)', () => {
  const dir = fresh('ig1'); const wt = `${root}/ig1-wt`;
  git(dir, 'worktree', 'add', '-q', '-b', 'ig-branch', wt);
  writeFileSync(`${wt}/.gitignore`, '.env\nnode_modules/\n'); git(wt, 'add', '.gitignore'); git(wt, 'commit', '-qm', 'ig');
  mkdirSync(`${wt}/node_modules/pkg`, { recursive: true }); writeFileSync(`${wt}/node_modules/pkg/i.js`, '1');
  assert.equal(saveCheckout(wt).ok, true);
  assert.equal(decide(`git -C ${dir} worktree remove --force ${wt}`, dir), null, 'regenerable ignored folders do not block');
  writeFileSync(`${wt}/.env`, 'LOCAL_ONLY=1');
  assert.equal(saveCheckout(wt).ok, true);
  assert.match(decide(`git -C ${dir} worktree remove --force ${wt}`, dir), /SAVE FIRST/);
  assert.match(decide(`rm -rf ${wt}`, dir), /BLOCKED/);
});

test('a file staged at one version and edited again is saved at both versions (Codex P1, PR 721)', () => {
  const dir = fresh('st1');
  writeFileSync(`${dir}/a.txt`, 'staged version\n'); git(dir, 'add', 'a.txt');
  writeFileSync(`${dir}/a.txt`, 'disk version\n');
  const r = saveCheckout(dir);
  assert.equal(r.ok, true);
  const marker = JSON.parse(execFileSync('node', ['-e', `process.stdout.write(require('fs').readFileSync(${JSON.stringify(r.marker)},'utf8'))`], { encoding: 'utf8' }));
  assert.equal(git(dir, 'cat-file', '-p', `${marker.indexTree}:a.txt`), 'staged version');
  assert.equal(git(dir, 'cat-file', '-p', `${marker.tree}:a.txt`), 'disk version');
  assert.equal(git(dir, 'cat-file', '-p', `${marker.snapshotCommit}^2:a.txt`), 'staged version', 'staged commit is reachable from the snapshot');
  assert.equal(decide('git reset --hard', dir), null);
  // Re-staging a different version after the save means the save no longer matches.
  writeFileSync(`${dir}/a.txt`, 'staged again\n'); git(dir, 'add', 'a.txt'); writeFileSync(`${dir}/a.txt`, 'disk version\n');
  assert.match(decide('git reset --hard', dir), /BLOCKED/);
});
