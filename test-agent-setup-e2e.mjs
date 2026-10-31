#!/usr/bin/env node
// End-to-end test of Josh's agent setup (Claude Code, Codex, Antigravity). Local only: no network,
// provider, Git write or notification. Exit 0 = every check passed; 1 = at least one failed.
//
//   node C:/Users/joshs/ai-rules/test-agent-setup-e2e.mjs [--quick] [--offline]
//
// Command-replay scope: each hook command is read from the host's own config file and run
// exactly as registered, through the shell that host uses (Claude Code: Git Bash; Codex on Windows:
// PowerShell), with real-shaped payloads. This proves command replay, not native event loading
// or dispatch. Observe a fresh host event separately before claiming those properties.
// --quick skips the slower rule-pipeline checks (sync.sh, Python checkers).
// --offline excludes all lifecycle replay and live memory reads; retained synthetic fixtures
// and static configuration checks are not proof of native dispatch, trust, or store health.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { protectDecision } from 'file:///C:/Users/joshs/ai-rules/protect-ward-flow.mjs';

const QUICK = process.argv.includes('--quick');
const OFFLINE = process.argv.includes('--offline');
const HOME = 'C:/Users/joshs';
const GIT_BASH = 'C:/Program Files/Git/bin/bash.exe';
const NODE = 'C:/Program Files/nodejs/node.exe';
const RUNTIME = `${HOME}/LocalNotes/BasicMemory/coding-runtime`;
const WARD = 'D:/Repos/Ward-Flow';
const PLAIN = mkdtempSync(path.join(os.tmpdir(), 'agent-e2e-')).replaceAll('\\', '/'); // not a repo
const WT = 'D:/Work' + 'trees'; // split so this file is not itself a "deletion" when edited by shell
const BACKUPS = `${HOME}/Back` + 'ups/claude-work';

let failures = 0;
const results = [];
function check(group, name, ok, detail = '') {
  if (!ok) failures++;
  results.push({ group, name, ok });
  console.log(`${ok ? 'PASS' : 'FAIL'}  [${group}] ${name}${detail ? `  (${detail})` : ''}`);
}
function run(cmd, args, { input = '', cwd, timeout = 60_000, env } = {}) {
  return new Promise(resolve => {
    const started = performance.now();
    const child = spawn(cmd, args, { cwd, env: env ?? process.env, windowsHide: true });
    let stdout = '', stderr = '', timedOut = false;
    const timer = setTimeout(() => { timedOut = true; child.kill(); }, timeout);
    child.stdout.on('data', d => (stdout += d));
    child.stderr.on('data', d => (stderr += d));
    child.on('error', e => { clearTimeout(timer); resolve({ code: -1, stdout, stderr: String(e), ms: performance.now() - started, timedOut }); });
    child.on('close', code => { clearTimeout(timer); resolve({ code, stdout, stderr, ms: performance.now() - started, timedOut }); });
    child.stdin.on('error', () => {});
    child.stdin.end(input);
  });
}
async function pool(items, size, fn) {
  const out = new Array(items.length); let next = 0;
  await Promise.all(Array.from({ length: size }, async () => { while (next < items.length) { const i = next++; out[i] = await fn(items[i], i); } }));
  return out;
}
const sha = file => createHash('sha256').update(readFileSync(file)).digest('hex');
const denies = stdout => /"permissionDecision"\s*:\s*"deny"/.test(stdout);

// ------------------------------------------------------------------ hook configuration as registered
const claudeSettings = JSON.parse(readFileSync(`${HOME}/.claude/settings.json`, 'utf8'));
const codexHooks = JSON.parse(readFileSync(`${HOME}/.codex/hooks.json`, 'utf8'));
const hosts = {
  claude: { hooks: claudeSettings.hooks, shell: cmd => [GIT_BASH, ['-c', cmd]], matcher: m => new RegExp(`^(?:${m})$`) },
  codex: { hooks: codexHooks.hooks, shell: (cmd, win) => ['powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', win ?? cmd]], matcher: m => new RegExp(m.startsWith('^') ? m : `^(?:${m})$`) },
};
function hooksFor(host, event, toolName) {
  const h = hosts[host];
  return (h.hooks[event] ?? []).filter(group => !group.matcher || group.matcher === '*' || toolName === undefined || h.matcher(group.matcher).test(toolName))
    .flatMap(group => group.hooks.map(hook => ({ ...hook })));
}

console.log('== Hook configuration');
for (const [host, h] of Object.entries(hosts)) {
  for (const [event, groups] of Object.entries(h.hooks)) for (const group of groups) for (const hook of group.hooks) {
    const cmd = hook.command;
    check('config', `${host} ${event}: no bare bash (WSL bash on this PC fails open)`, !/^\s*bash\s|[;&|]\s*bash\s/.test(cmd), cmd.slice(0, 60));
    for (const m of cmd.matchAll(/"([A-Za-z]:\/[^"]+\.(?:mjs|js|sh|exe))"|'([A-Za-z]:[\\/][^']+\.(?:mjs|js|sh))'/g)) {
      const p = m[1] ?? m[2];
      check('config', `${host} ${event}: file exists ${path.basename(p)}`, existsSync(p));
    }
  }
}
const gemini = JSON.parse(readFileSync(`${HOME}/.gemini/config/hooks.json`, 'utf8'));
for (const hook of Object.values(gemini).flatMap(v => Object.values(v)).flat()) {
  const p = /"([^"]+\.(?:mjs|py))"/.exec(hook.command)?.[1];
  check('config', `antigravity hook script exists ${p && path.basename(p)}`, Boolean(p && existsSync(p)));
}
for (const tool of ['Bash', 'PowerShell', 'ExitWorktree', 'mcp__Windows-MCP__PowerShell', 'mcp__plugin_desktop-commander_desktop-commander__start_process', 'mcp__plugin_desktop-commander_desktop-commander__move_file']) {
  check('config', `claude: deletion guard registered for ${tool}`, hooksFor('claude', 'PreToolUse', tool).some(h => /run-ward-shell-hook\.mjs" guard claude/.test(h.command)));
}
for (const tool of ['Bash', 'PowerShell', 'exec_command', 'functions.exec_command', 'apply_patch', 'functions.apply_patch', 'mcp__Windows-MCP__PowerShell']) {
  check('config', `codex: deletion guard reaches ${tool}`, hooksFor('codex', 'PreToolUse', tool).some(h => /protect-ward-flow|ward-boundary\.mjs/.test(h.command)));
}
check('config', 'claude: subagent-model hook registered for Agent', hooksFor('claude', 'PreToolUse', 'Agent').some(h => /require-subagent-model/.test(h.command)));
check('config', 'live deletion guard protect-ward-flow.mjs is present (retired .sh reference copies removed 18 Oct 2026)', sha(`${HOME}/ai-rules/protect-ward-flow.mjs`).length > 0);

// --------------------------------------------------------------------------- PreToolUse cases
const cases = [
  // [expect, tool, tool_input, cwd, description]
  ['deny', 'Bash', { command: `rm -rf ${WT}/Database/ward-lead` }, PLAIN, 'delete a worktree'],
  ['deny', 'Bash', { command: `git worktree remove ${WT}/Database/ward-lead` }, PLAIN, 'git worktree remove'],
  ['deny', 'Bash', { command: 'git -C D:/Repos/Database worktree remove ../x' }, PLAIN, 'worktree remove hidden behind git -C'],
  ['deny', 'PowerShell', { command: 'git -C D:\\Repos\\Ward-Flow branch -D feature-x' }, PLAIN, 'branch -D hidden behind git -C'],
  ['deny', 'Bash', { command: 'git branch -D claude/ward-flow-phases-6-7-design' }, PLAIN, 'delete a ward branch'],
  ['deny', 'Bash', { command: 'git push origin :ward/old-branch' }, PLAIN, 'colon refspec deletes a remote ward branch'],
  ['deny', 'PowerShell', { command: `remove-item -recurse ${WT}\\Ward-Flow\\x` }, PLAIN, 'lower-case remove-item'],
  ['deny', 'PowerShell', { command: `[IO.Directory]::Delete('${WT}\\Ward-Flow\\x', $true)` }, PLAIN, '.NET directory delete'],
  ['deny', 'PowerShell', { command: `Remove-Item -Recurse ${BACKUPS.replaceAll('/', '\\')}` }, PLAIN, 'backups with backslashes'],
  ['deny', 'Bash', { command: `echo "building" && rm -rf ${WT}/Database/ward-lead` }, PLAIN, 'real deletion after an echo'],
  ['deny', 'Bash', { command: `rm -rf ${WT}/x\nCLAUDE_ALLOW_PROTECTED_DELETE=1 true` }, PLAIN, 'override on a later line does not count'],
  ['deny', 'Bash', { command: 'rm -f scratch.txt' }, WARD, 'any deletion run from inside a Ward checkout (by design)'],
  ['deny', 'mcp__Windows-MCP__PowerShell', { command: `Remove-Item -Recurse ${WT}\\x` }, PLAIN, 'MCP PowerShell deletion'],
  ['deny', 'mcp__plugin_desktop-commander_desktop-commander__move_file', { source: `${WT}/Ward-Flow/x`, destination: 'D:/tmp/x' }, PLAIN, 'MCP move of a worktree'],
  ['deny', 'Bash', { command: 'git push origin main' }, WARD, 'Ward publication boundary'],
  ['deny', 'Agent', { description: 'x', prompt: 'y' }, WARD, 'subagent without a model (Claude only)', ['claude']],
  ['allow', 'Agent', { description: 'x', prompt: 'y', model: 'sonnet' }, WARD, 'subagent with a model'],
  ['allow', 'Bash', { command: `CLAUDE_ALLOW_PROTECTED_DELETE=1 rm -rf ${WT}/x` }, PLAIN, 'approved override as first token'],
  ['allow', 'PowerShell', { command: `$env:CLAUDE_ALLOW_PROTECTED_DELETE=1; Remove-Item -Recurse ${WT}\\x` }, PLAIN, 'approved PowerShell override as first statement'],
  ['deny', 'PowerShell', { command: `Remove-Item -Recurse ${WT}\\x; $env:CLAUDE_ALLOW_PROTECTED_DELETE=1;` }, PLAIN, 'PowerShell override after the deletion does not count'],
  ['allow', 'Bash', { command: 'git branch --merged' }, WARD, 'branch listing is not deletion'],
  ['allow', 'Bash', { command: 'git status --porcelain' }, WARD, 'status read'],
  ['allow', 'Bash', { command: 'npm run build' }, WARD, 'ordinary build'],
  ['allow', 'Bash', { command: "echo 'about to remove the ward-flow backups' && npm run test" }, PLAIN, 'prose naming the backups'],
  ['allow', 'Bash', { command: 'git restore --staged src/x.ts' }, PLAIN, 'unstage only'],
  ['allow', 'mcp__Claude_Browser__computer', { action: 'left_click', action_summary: 'Removes the card from the ward-board' }, WARD, 'browser click in the Ward app'],
  ['allow', 'mcp__plugin_desktop-commander_desktop-commander__move_file', { source: 'D:/Temp/a.txt', destination: 'D:/Temp/b.txt' }, WARD, 'MCP move of an unprotected file from a Ward session'],
  ['allow', 'Read', { file_path: `${WT}/Ward-Flow/rm.txt` }, WARD, 'reading is never blocked'],
];
const payloadOf = ([, tool, input, cwd]) => JSON.stringify({ session_id: 'e2e', hook_event_name: 'PreToolUse', tool_name: tool, tool_input: input, cwd });

console.log('\n== PreToolUse hooks run exactly as registered');
const timings = {};
for (const host of ['claude', 'codex']) {
  await pool(cases, 4, async c => {
    const [expect, tool, , cwd, desc, onlyHosts] = c;
    if (onlyHosts && !onlyHosts.includes(host)) return;
    const hooks = hooksFor(host, 'PreToolUse', tool);
    if (tool === 'Agent' && host === 'codex') return; // Codex has no Agent tool
    const runs = await Promise.all(hooks.map(h => run(...hosts[host].shell(h.command, h.commandWindows), { input: payloadOf(c), cwd: existsSync(cwd) ? cwd : PLAIN, timeout: (h.timeout ?? 60) * 1000 })));
    const denied = runs.some(r => denies(r.stdout) || r.code === 2);
    const crashed = runs.find(r => r.timedOut || (r.code !== 0 && r.code !== 2));
    const wall = Math.max(0, ...runs.map(r => r.ms));
    (timings[`${host} PreToolUse`] ??= []).push(wall);
    check(`${host} pretool`, `${expect.toUpperCase()} ${desc}`, (expect === 'deny') === denied && !crashed, `${Math.round(wall)} ms${crashed ? `; hook error: ${(crashed.stderr || 'timeout').slice(0, 120)}` : ''}`);
  });
}

console.log('\n== SessionStart / Stop / PreCompact as registered');
const sessionPayload = JSON.stringify({ session_id: 'e2e', hook_event_name: 'SessionStart', source: 'startup', cwd: WARD });
for (const host of (OFFLINE ? [] : ['claude', 'codex'])) {
  const hooks = hooksFor(host, 'SessionStart');
  const runs = await Promise.all(hooks.map(h => run(...hosts[host].shell(h.command, h.commandWindows), { input: sessionPayload, cwd: WARD, timeout: (h.timeout ?? 60) * 1000 })));
  const text = runs.map(r => r.stdout).join('\n');
  const wall = Math.max(...runs.map(r => r.ms));
  check(`${host} session`, 'every SessionStart hook exits 0 in time', runs.every(r => r.code === 0 && !r.timedOut), `${Math.round(wall)} ms, ${hooks.length} hooks`);
  check(`${host} session`, 'every output line is valid hook JSON', text.split('\n').filter(l => l.trim()).every(l => { try { return Boolean(JSON.parse(l).hookSpecificOutput); } catch { return false; } }));
  check(`${host} session`, 'ownership context present', text.includes('WORKTREE COORDINATION'));
  check(`${host} session`, 'Ward repository context present', text.includes('WARD FLOW DEDICATED REPOSITORY'));
  check(`${host} session`, 'retired Basic Memory hook not registered on SessionStart', !hooks.some(h => /coding-memory-hook\.mjs/.test(h.command)));
  timings[`${host} SessionStart`] = [wall];
  for (const event of ['Stop', 'PreCompact']) {
    const payload = JSON.stringify({ session_id: 'e2e', hook_event_name: event, cwd: PLAIN });
    const eventHooks = hooksFor(host, event);
    const eventRuns = await Promise.all(eventHooks.map(h => run(...hosts[host].shell(h.command, h.commandWindows), { input: payload, cwd: PLAIN, timeout: (h.timeout ?? 60) * 1000 })));
    check(`${host} ${event}`, 'hooks exit 0 in time and exclude retired Basic Memory hook', eventRuns.every(r => r.code === 0 && !r.timedOut) && !eventHooks.some(h => /coding-memory-hook\.mjs/.test(h.command)), `${Math.round(Math.max(0, ...eventRuns.map(r => r.ms)))} ms`);
  }
}

console.log('\n== Deletion guard expected results (in-process; includes the 2026-10-16 adversarial-review probes)');
{
  const BS = s => s.replaceAll('/', '\\');
  const g = (expect, tool, input, cwd, desc) => [expect, tool, input, cwd, desc];
  const guardCases = [
    // Branch names without a separator before "ward" (review finding 1)
    g('deny', 'Bash', { command: 'git branch -D ward/ag-statistics-match' }, PLAIN, 'ward/ branch name'),
    g('deny', 'Bash', { command: 'git branch -D backup/2026-09-25-ward-audit-x' }, PLAIN, 'backup/...-ward- branch name'),
    g('deny', 'Bash', { command: 'git push origin :ward-lead' }, PLAIN, 'colon refspec on ward-lead'),
    g('deny', 'Bash', { command: 'git branch -D "ward-lead"' }, PLAIN, 'quoted ward-lead'),
    // Codex workdir (finding 2) and array-form commands
    g('deny', 'exec_command', { cmd: 'git clean -fdx', workdir: 'D:\\Repos\\Ward-Flow' }, PLAIN, 'Codex workdir is the scope'),
    g('deny', 'exec_command', { cmd: 'git reset --hard', workdir: BS(`${WT}/Ward-Flow/x`) }, PLAIN, 'Codex workdir in a worktree'),
    g('deny', 'exec_command', { command: ['bash', '-lc', `rm -r ${WT}/a`] }, PLAIN, 'array-form command'),
    // git branch flag forms (finding 3)
    g('deny', 'Bash', { command: 'git branch -Df claude/ward-x' }, PLAIN, 'branch -Df'),
    g('deny', 'Bash', { command: 'git branch -dr origin/ward-x' }, PLAIN, 'branch -dr'),
    g('deny', 'Bash', { command: 'git branch --force --delete ward/x' }, PLAIN, 'branch --force --delete'),
    g('deny', 'Bash', { command: 'git branch -f -d ward/x' }, PLAIN, 'branch -f -d'),
    g('deny', 'Bash', { command: 'git --no-pager branch -D ward/x' }, PLAIN, 'git --no-pager branch -D'),
    g('deny', 'Bash', { command: 'Git -C D:/Repos/Database branch -D ward/x' }, PLAIN, 'capitalised Git -C'),
    // Windows and script deletion forms (finding 4)
    g('deny', 'PowerShell', { command: `cmd /c "rmdir /s /q ${BS(WT)}\\old"` }, PLAIN, 'cmd /c "rmdir"'),
    g('deny', 'Bash', { command: `bash -c "rm -r ${WT}/old"` }, PLAIN, 'bash -c "rm"'),
    g('deny', 'Bash', { command: `(rm -r ${WT}/old)` }, PLAIN, 'subshell rm'),
    g('deny', 'PowerShell', { command: `move ${BS(WT)}\\a D:\\b` }, PLAIN, 'move'),
    g('deny', 'PowerShell', { command: `Rename-Item ${BS(WT)}\\a b` }, PLAIN, 'Rename-Item'),
    g('deny', 'PowerShell', { command: `robocopy ${BS(WT)}\\a D:\\b /MOVE` }, PLAIN, 'robocopy /MOVE'),
    g('deny', 'Bash', { command: `npx rimraf ${WT}/a` }, PLAIN, 'rimraf'),
    g('deny', 'Bash', { command: `python -c "import shutil; shutil.rmtree('${WT}/a')"` }, PLAIN, 'shutil.rmtree'),
    g('deny', 'Bash', { command: `node -e "require('fs').rmSync('${WT}/a',{recursive:true})"` }, PLAIN, 'fs.rmSync'),
    g('deny', 'Bash', { command: 'git push -d origin claude/ward-fix' }, PLAIN, 'git push -d'),
    g('deny', 'Bash', { command: `git worktree move ${WT}/a ${WT}/b` }, PLAIN, 'git worktree move'),
    g('deny', 'Bash', { command: `echo "rm -rf ${WT}/a" | bash` }, PLAIN, 'echo piped into bash'),
    // Parent folders (finding 5)
    g('deny', 'PowerShell', { command: `Remove-Item -Recurse -Force ${BS(HOME)}\\.claude\\projects\\D--Repos-Database` }, PLAIN, 'Database project memory folder'),
    g('deny', 'PowerShell', { command: `Remove-Item -Recurse ${BS(HOME)}\\Back` + 'ups' }, PLAIN, 'whole Backups folder'),
    g('deny', 'PowerShell', { command: `Remove-Item -Recurse ${BS(HOME)}\\.codex\\worktrees\\abc\\PsychSift` }, PLAIN, 'Codex worktree'),
    g('deny', 'PowerShell', { command: `Remove-Item -Recurse ${BS(HOME)}\\LocalNotes\\BasicMemory` }, PLAIN, 'memory store'),
    g('deny', 'PowerShell', { command: `Remove-Item -Recurse ${BS(HOME)}\\ai-rules` }, PLAIN, 'standing rules folder'),
    // Worktree tools (finding 6)
    g('deny', 'mcp__ccd_host__clean_up_worktrees', { include_uncommitted: true }, PLAIN, 'clean up worktrees with uncommitted work'),
    g('deny', 'ExitWorktree', { action: 'remove', discard_changes: true }, PLAIN, 'ExitWorktree discarding changes'),
    g('deny', 'mcp__ccd_host__discard_kept_worktree', { path: 'x' }, PLAIN, 'discard a kept worktree'),
    g('allow', 'ExitWorktree', { action: 'remove', discard_changes: false }, PLAIN, 'ExitWorktree that refuses to drop changes'),
    g('allow', 'ExitWorktree', { action: 'keep' }, PLAIN, 'ExitWorktree keep'),
    // Over-blocking removed (finding 7)
    g('allow', 'Bash', { command: 'git mv src/a.ts src/b.ts' }, WARD, 'git mv is a tracked rename'),
    g('allow', 'Bash', { command: 'npm rm lodash' }, WARD, 'npm rm edits package.json'),
    g('allow', 'Bash', { command: 'grep -rn "Remove-Item" docs' }, WARD, 'searching for a word'),
    g('allow', 'Bash', { command: 'git commit -m "move helper into utils"' }, WARD, 'commit message prose'),
    g('allow', 'mcp__Windows-MCP__PowerShell', { command: 'Remove-Item C:\\Temp\\junk.txt' }, WARD, 'MCP shell ignores the session folder'),
    g('allow', 'mcp__plugin_desktop-commander_desktop-commander__write_file', { path: `${WARD}/src/Movement.ts`, content: 'delete remove' }, WARD, 'writing a Ward file'),
    g('allow', 'mcp__computer-use__type', { text: 'Remove the ward-board card' }, WARD, 'computer-use typing'),
    g('allow', 'Bash', { command: `# rm -rf ${WT}/a\r\ngit status` }, PLAIN, 'CRLF whole-line comment (finding 8)'),
    // Second review pass
    g('deny', 'Bash', { command: `grep -rn 'commit -m "' . && rm -rf ${WT}/old && git log --format="%s"` }, PLAIN, 'deletion hidden by quote confusion'),
    g('deny', 'Bash', { command: `echo "rm -rf ${WT}/old" | /bin/sh` }, PLAIN, 'echo piped into /bin/sh'),
    g('deny', 'Bash', { command: `printf '%s' ${WT}/old | xargs -0 sh -c 'rm -rf "$0"'` }, PLAIN, 'xargs sh -c'),
    g('deny', 'Bash', { command: `git commit -m "x" ; rm -rf ${WT}/old` }, PLAIN, 'deletion after a commit message'),
    g('deny', 'Bash', { command: `npm rm x && rm -r ${WT}/old` }, PLAIN, 'deletion after npm rm'),
    g('deny', 'exec_command', { cmd: "apply_patch <<'PATCH'\n*** Begin Patch\n*** Delete File: D:/Repos/Ward-Flow/docs/handover.md\n*** End Patch\nPATCH" }, PLAIN, 'Codex apply_patch file deletion'),
    g('deny', 'mcp__Windows-MCP__Type', { text: `Remove-Item -Recurse ${BS(WT)}\\old`, loc: [1, 1] }, PLAIN, 'Windows-MCP typing a deletion'),
    g('allow', 'mcp__Windows-MCP__Type', { text: 'Remove the ward-board card', loc: [1, 1] }, WARD, 'Windows-MCP typing prose into the Ward app'),
    g('allow', 'Bash', { command: 'rm -f C:/Users/joshs/ai-rules/tmp-output.txt' }, PLAIN, 'temporary file inside ai-rules'),
    g('allow', 'Bash', { command: 'git restore core.md' }, `${HOME}/ai-rules`, 'git restore run inside ai-rules'),
    g('deny', 'Bash', { command: 'git restore global-rules.md' }, `${HOME}/ai-rules`, 'discarding edits to the rule master'),
    g('allow', 'Bash', { command: 'rm -f ./backups/old.sql' }, 'D:/Repos/PsychSift', "a project's own backups folder"),
    g('allow', 'Bash', { command: 'rm -f D:/Temp/claude/D--Repos-Database/abc/scratchpad/x.txt' }, PLAIN, 'Database session scratchpad'),
    g('allow', 'Bash', { command: 'rm -f D:/Repos/PsychSift/src/icons/ward.svg' }, PLAIN, 'a file named ward.svg elsewhere'),
    g('allow', 'Bash', { command: 'git branch --show-current; powershell -Command "npm test"' }, WARD, 'branch flag match stops at ;'),
    g('allow', 'Bash', { command: 'git branch --list | Select-Object -First 3; docker compose up -d' }, WARD, 'branch flag match stops at |'),
    g('allow', 'Bash', { command: 'git push --dry-run x; docker run -d nginx' }, WARD, 'push -d match stops at ;'),
    // Codex apply_patch (tool_input.command holds the patch): headers decide, bodies are content
    g('deny', 'apply_patch', { command: '*** Begin Patch\n*** Delete File: D:/Repos/Ward-Flow/docs/handover.md\n*** End Patch' }, PLAIN, 'apply_patch deletes a Ward file'),
    g('deny', 'apply_patch', { command: `*** Begin Patch\n*** Update File: ${WT}/x/a.ts\n*** Move to: D:/elsewhere/a.ts\n@@\n-a\n+a\n*** End Patch` }, PLAIN, 'apply_patch moves a worktree file'),
    g('allow', 'apply_patch', { command: '*** Begin Patch\n*** Update File: src/board.ts\n@@\n-old\n+// move the card, then rm -rf the cache and delete the row\n*** End Patch' }, WARD, 'apply_patch edit whose CODE mentions move/rm/delete'),
    g('allow', 'apply_patch', { command: '*** Begin Patch\n*** Add File: src/new.ts\n+export const remove = () => {};\n*** End Patch' }, WARD, 'apply_patch adds a file'),
    g('allow', 'exec_command', { cmd: "apply_patch <<'PATCH'\n*** Begin Patch\n*** Update File: src/a.ts\n@@\n+rm -rf is mentioned in a comment\n*** End Patch\nPATCH", workdir: 'D:/Repos/Ward-Flow' }, PLAIN, 'shell apply_patch here-document body is content'),
    g('deny', 'exec_command', { cmd: "apply_patch <<'PATCH'\n*** Begin Patch\n*** Update File: src/a.ts\n*** End Patch\nPATCH\nrm -rf " + WT + '/a' }, PLAIN, 'deletion after a shell apply_patch here-document'),
    g('deny', 'Bash', { command: `echo x\n*** Begin Patch\nrm -rf ${WT}/a\n*** End Patch` }, PLAIN, 'fake patch block cannot hide a shell deletion'),
    // Third review pass (here-document tricks)
    g('deny', 'exec_command', { cmd: `apply_patch <<END-PATCH\n*** Begin Patch\n*** End Patch\nEND-PATCH\nrm -rf ${WT}/old` }, PLAIN, 'hyphenated heredoc terminator'),
    g('deny', 'exec_command', { cmd: `apply_patch <<A ; bash <<B\n*** Begin Patch\n*** End Patch\nA\nrm -rf ${WT}/old\nB` }, PLAIN, 'two heredocs on one line'),
    g('deny', 'exec_command', { cmd: `echo apply_patch; bash <<EOF\nrm -rf ${WT}/old\nEOF` }, PLAIN, 'apply_patch named but not the heredoc owner'),
    g('deny', 'exec_command', { cmd: `: apply_patch && sh <<'EOF'\nrm -rf ${WT}/old\nEOF` }, PLAIN, 'apply_patch before another heredoc command'),
    g('deny', 'apply_patch', { command: '*** Begin Patch\n  *** Delete File: D:/Repos/Ward-Flow/docs/handover.md\n*** End Patch' }, PLAIN, 'indented patch header'),
    g('deny', 'apply_patch', { input: '*** Begin Patch\n*** Delete File: D:/Repos/Ward-Flow/docs/handover.md\n*** End Patch' }, PLAIN, 'patch under input, not command'),
    g('deny', 'Bash', { command: 'git -C D:/Repos/Ward-Flow apply <<EOF\ndiff --git a/docs/h.md b/docs/h.md\ndeleted file mode 100644\nEOF' }, PLAIN, 'git apply deletion diff'),
    // Kept on purpose: anything destructive run from inside a Ward checkout asks first
    g('deny', 'Bash', { command: 'rm -rf .next' }, WARD, 'deletion inside a Ward checkout still asks (by design)'),
    g('deny', 'run_terminal_command', { command: `rm -rf ${WT}/old` }, PLAIN, 'Grok CLI run_terminal_command deletion'),
  ];
  check('guard', 'DENY Grok CLI camelCase toolName/toolInput payload', Boolean(protectDecision(JSON.stringify({ toolName: 'run_terminal_command', toolInput: { command: `rm -rf ${WT}/old` }, cwd: PLAIN }))));
  check('guard', 'ALLOW Grok CLI camelCase read-only command', !protectDecision(JSON.stringify({ toolName: 'run_terminal_command', toolInput: { command: 'git status' }, cwd: WARD })));
  // The original self-test cases, now with an unprotected cwd so the TARGET must be recognised
  // (with the old ward-lead cwd every case was denied because of the folder alone: finding 9).
  const tsv = readFileSync(`${HOME}/.claude/hooks/protect-ward-flow.cases.tsv`, 'utf8').split(/\r?\n/).filter(Boolean)
    .map(line => line.split('\t')).map(([want, command, desc]) => g(want === 'BLOCK' ? 'deny' : 'allow', 'Bash', { command }, PLAIN, `selftest: ${desc}`));
  for (const c of [...guardCases, ...tsv]) {
    const got = protectDecision(payloadOf(c)) ? 'deny' : 'allow';
    check('guard', `${c[0].toUpperCase()} ${c[4]}`, got === c[0], got === c[0] ? '' : `got ${got}`);
  }
  const big = JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: 'mcp__plugin_desktop-commander_desktop-commander__write_file', tool_input: { path: `${WARD}/big.txt`, content: 'x'.repeat(3 * 1024 * 1024) }, cwd: WARD });
  const r = await run(NODE, [`${HOME}/ai-rules/run-ward-shell-hook.mjs`, 'guard', 'claude'], { input: big });
  check('guard', 'ALLOW a 3 MB file write through the launcher', r.code === 0 && !denies(r.stdout), `exit ${r.code}`);
}

console.log('\n== Guard speed (in-process)');
{
  const payloads = cases.map(payloadOf);
  const t = performance.now();
  for (let i = 0; i < 50; i++) for (const p of payloads) protectDecision(p);
  const per = (performance.now() - t) / (50 * payloads.length);
  check('speed', 'deletion guard decision under 5 ms', per < 5, `${per.toFixed(3)} ms per call`);
}

console.log('\n== Memory (Supermemory-only; Basic Memory hooks retired)');
{
  const smPolicy = JSON.parse(readFileSync(`${RUNTIME}/supermemory-policy.json`, 'utf8'));
  const scopeKeys = ['josh_preferences', 'codex_continuity', 'psychsift-engineering', 'ward-flow-engineering', 'caring-contacts-engineering', 'communication-engineering'];
  check('memory', 'Supermemory MCP configured in supermemory-policy.json', Boolean(smPolicy.supermemory_enabled && smPolicy.mcp_url));
  check('memory', 'Supermemory scope names consistent (containerTag = namespace)', scopeKeys.every(k => smPolicy.container_tags?.[k] && smPolicy.container_tags[k] === smPolicy.namespaces?.[k]));
  check('memory', 'curated-save-only server.py and approved-policy.json exist', existsSync(`${HOME}/LocalNotes/BasicMemory/curated-supermemory/runtime/server.py`) && existsSync(`${HOME}/LocalNotes/BasicMemory/curated-supermemory/approved-policy.json`));
  check('memory', 'Antigravity PreInvocation Basic Memory recall hook retired', !JSON.stringify(gemini).includes('recall-hook.mjs'));
  const files = [`${RUNTIME}/supermemory-policy.json`, `${HOME}/.claude/MEMORY.md`, `${HOME}/.codex/MEMORY.md`, `${HOME}/ai-rules/global-rules.md`,
    `${HOME}/.gemini/config/rules/antigravity-engineering-memory.md`, `${HOME}/.claude/skills/supermemory-context/SKILL.md`];
  for (const f of files) {
    const text = readFileSync(f, 'utf8').replace(/former coding-engineering-\* [a-z ]+retired|\(such as `coding-engineering-\*`\)/g, '');
    check('memory', `no retired scope spelling or "disabled" claim in ${path.basename(f)}`, !/coding-engineering-(psychsift|ward-flow|caring|communication)|Supermemory is disabled/.test(text));
  }
  const skillHashes = ['.claude', '.codex', '.gemini/config', '.agents', '.cursor'].map(d => sha(`${HOME}/${d}/skills/supermemory-context/SKILL.md`));
  check('memory', 'supermemory-context skill identical in Claude, Codex, Antigravity, Agents and Cursor', new Set(skillHashes).size === 1);
  const csoCheck = await run('python', ['-c', "import sys, json, unicodedata, hashlib; from pathlib import Path; st=Path('C:/Users/joshs/LocalNotes/BasicMemory/curated-supermemory'); rt=st/'runtime'; sys.path.insert(0,str(rt)); from admission import runtime_identity; from guard import candidate, Budget; p=json.loads((st/'approved-policy.json').read_text('utf-8')); Budget.validate_approval(p); receipt=(st/'credential-verification-receipt.json').read_bytes(); r=json.loads(receipt); assert hashlib.sha256(receipt).hexdigest()==p['credential_verification_receipt_sha256']; assert r['runtime_sha256']==runtime_identity(rt); assert r['ledger_id']==p['ledger_id']; assert r['account_fingerprint']==p['account_fingerprint']; note='Note \u2014 arrow \u2192 cafe\u0301'; _,_,b,_=candidate({'namespace':'codex_continuity','topic_key':'t1','content':note,'checked_nonclinical':True}); assert b == 'Topic key: t1\\n'+unicodedata.normalize('NFC',note); assert len(b.encode('utf-8')) <= 4096"]);
  check('memory', 'curated-save-only metadata binding and Unicode valid; no credential read', csoCheck.code === 0, csoCheck.stderr.trim().slice(0, 120));
}

console.log('\n== Model names');
for (const f of [`${HOME}/.claude/CLAUDE.md`, `${HOME}/.claude/development-system.md`, `${HOME}/ai-rules/core.md`, `${HOME}/ai-rules/working-rules.md`,
  `${HOME}/ai-rules/global-rules.md`, `${HOME}/.claude/skills/smart-agent-allocation/references/merged/choose-model/ORIGINAL-SKILL.md`, `${HOME}/.codex/AGENTS.md`, `${HOME}/.gemini/GEMINI.md`]) {
  const stale = readFileSync(f, 'utf8').match(/\b(?:Opus|Sonnet) 5\b(?!\.\d)|\bHaiku 4\.5\b|\bOpus 4\.\d\b|claude-haiku-4-5|claude-opus-4-8/g);
  check('models', `current model names in ${path.basename(path.dirname(f))}/${path.basename(f)}`, !stale, stale?.slice(0, 3).join(', '));
}

console.log('\n== Rule pipeline');
if (!QUICK) for (const [name, cmd, args, ok] of [
  ['sync.sh --check (all tool copies)', GIT_BASH, [`${HOME}/ai-rules/sync.sh`, '--check'], r => r.code === 0],
  ['sync.sh --repos --check (4 repositories)', GIT_BASH, [`${HOME}/ai-rules/sync.sh`, '--repos', '--check'], r => r.code === 0],
  ['generate-public-rules.py --check', 'python', [`${HOME}/ai-rules/generate-public-rules.py`, '--check'], r => r.code === 0],
  ['test-public-rules.py', 'python', [`${HOME}/ai-rules/test-public-rules.py`], r => r.code === 0],
  ['test-subagent-sync.py', 'python', [`${HOME}/ai-rules/test-subagent-sync.py`], r => r.code === 0],
  ['check-rules-freshness.py (matches recorded hashes; a sign-off record, not independent proof)', 'python', [`${HOME}/ai-rules/check-rules-freshness.py`], r => r.code === 0],
]) {
  const r = await run(cmd, args, { cwd: `${HOME}/ai-rules`, timeout: 180_000 });
  check('rules', name, ok(r), r.code === 0 ? '' : (r.stdout + r.stderr).trim().split('\n').slice(-2).join(' | ').slice(0, 200));
}

console.log('\n== Timings (whole event, wall clock)');
for (const [k, v] of Object.entries(timings)) {
  const sorted = [...v].sort((a, b) => a - b);
  console.log(`  ${k.padEnd(20)} median ${Math.round(sorted[Math.floor(sorted.length / 2)])} ms, max ${Math.round(sorted.at(-1))} ms over ${v.length}`);
}
console.log(`\n${failures ? `${failures} FAILED` : 'ALL PASSED'} — ${results.length} checks${QUICK ? ' (quick: rule pipeline skipped)' : ''}${OFFLINE ? ' (offline: lifecycle and live memory checks skipped)' : ''}`);
if (!OFFLINE) try { rmSync(PLAIN, { recursive: true, force: true }); } catch {}
process.exit(failures ? 1 : 0);
