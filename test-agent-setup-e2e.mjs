#!/usr/bin/env node
// End-to-end test of Josh's agent setup (Claude Code, Codex, Antigravity).
// Default offline mode excludes lifecycle replay and provider calls. Explicit
// --replay-local-lifecycle runs registered hooks, may call providers and requires applicable
// authority. The memory metadata checks themselves stay offline in either mode.
// Exit 0 = every check passed; 1 = at least one failed.
//
//   node C:/Users/joshs/ai-rules/test-agent-setup-e2e.mjs [--quick] [--offline | --replay-local-lifecycle]
//
// Command-replay scope: each hook command is read from the host's own config file and run
// exactly as registered, through the shell that host uses (Claude Code: Git Bash; Codex on Windows:
// PowerShell), with real-shaped payloads. This proves command replay, not native event loading
// or dispatch. Observe a fresh host event separately before claiming those properties.
// --quick skips the slower rule-pipeline checks (sync.sh, Python checkers).
// Offline is the default. --replay-local-lifecycle explicitly opts into local hook replay
// only with separate applicable authority. Memory checks never call a provider in either mode.
// --offline excludes all lifecycle replay and live memory reads; retained synthetic fixtures
// and static configuration checks are not proof of native dispatch, trust, or store health.
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, lstatSync, mkdtempSync, readFileSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import { protectDecision } from './protect-ward-flow.mjs';
import {sharedMemoryWorkflowsAgree,modelRoutingIsAdvisory} from './setup-suite-test-helpers.mjs';

const QUICK = process.argv.includes('--quick');
const OFFLINE = !process.argv.includes('--replay-local-lifecycle') || process.argv.includes('--offline');
const HOME = 'C:/Users/joshs';
const RULES = path.dirname(fileURLToPath(import.meta.url)).replaceAll('\\','/');
const GIT_BASH = 'C:/Program Files/Git/bin/bash.exe';
const NODE = 'C:/Program Files/nodejs/node.exe';
const CODEX_PWSH = [`${HOME}/.cache/codex-runtimes/codex-primary-runtime/dependencies/native/powershell/pwsh.exe`, 'C:/Program Files/PowerShell/7/pwsh.exe']
  .find(p => existsSync(p)) ?? 'powershell.exe';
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
  // Codex runs hooks through the session shell (codex-rs build_hooks_config -> derive_exec_args,
  // non-login): its bundled PowerShell 7 with -NoProfile -Command. Windows PowerShell 5.1 starts
  // ~0.5 s slower and made Codex look ~3x slower than it is (corrected 31 Oct 2026).
  codex: { hooks: codexHooks.hooks, shell: (cmd, win) => [CODEX_PWSH, ['-NoProfile', '-Command', win ?? cmd]], matcher: m => new RegExp(m.startsWith('^') ? m : `^(?:${m})$`) },
};
function hooksFor(host, event, toolName) {
  const h = hosts[host];
  return (h.hooks[event] ?? []).filter(group => !group.matcher || group.matcher === '*' || toolName === undefined || h.matcher(group.matcher).test(toolName))
    .flatMap(group => group.hooks.map(hook => ({ ...hook })));
}

console.log('== Installed hook configuration (delivery, not selected-checkout source decisions)');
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
function antigravityCommands(entries) {
  return (entries ?? []).flatMap(entry => Array.isArray(entry.hooks) ? entry.hooks : [entry]);
}
function usesPrivacyModule(directory, moduleFile, entryPoints) {
  return existsSync(path.join(directory, moduleFile)) && entryPoints.every(name => {
    const script = path.join(directory, name);
    const modulePath = './' + moduleFile.replace(/\.js$/, '');
    return existsSync(script) && readFileSync(script, 'utf8').includes(modulePath);
  });
}
for (const hook of Object.values(gemini).flatMap(v => Object.values(v)).flatMap(antigravityCommands)) {
  const p = /"([^"]+\.(?:mjs|py))"/.exec(hook.command)?.[1];
  check('config', `antigravity hook script exists ${p && path.basename(p)}`, Boolean(p && existsSync(p)));
}
for (const tool of ['Bash', 'PowerShell', 'ExitWorktree', 'mcp__Windows-MCP__PowerShell', 'mcp__plugin_desktop-commander_desktop-commander__start_process', 'mcp__plugin_desktop-commander_desktop-commander__move_file']) {
  check('config', `claude: deletion guard registered for ${tool}`, hooksFor('claude', 'PreToolUse', tool).some(h => /run-ward-shell-hook\.mjs" guard claude/.test(h.command)));
}
for (const tool of ['Bash', 'PowerShell', 'exec_command', 'functions.exec_command', 'apply_patch', 'functions.apply_patch', 'mcp__Windows-MCP__PowerShell']) {
  check('config', `codex: deletion guard reaches ${tool}`, hooksFor('codex', 'PreToolUse', tool).some(h => /protect-ward-flow|ward-boundary\.mjs/.test(h.command)));
}
check('config', 'claude: model routing is advisory, not a mandatory model-selection hook', modelRoutingIsAdvisory(hooksFor('claude', 'PreToolUse', 'Agent')));
check('source', 'selected checkout deletion guard is present', sha(`${RULES}/protect-ward-flow.mjs`).length > 0);
check('delivery', 'installed deletion guard matches selected checkout source', existsSync(`${HOME}/ai-rules/protect-ward-flow.mjs`) && sha(`${HOME}/ai-rules/protect-ward-flow.mjs`) === sha(`${RULES}/protect-ward-flow.mjs`));

// --------------------------------------------------------------------------- PreToolUse cases
const cases = [
  // [expect, tool, tool_input, cwd, description]
  ['deny', 'Bash', { command: `rm -rf ${WT}/Database/ward-lead` }, PLAIN, 'delete a worktree'],
  // Current policy permits plain removal (Git refuses dirty worktrees), never forced removal.
  ['allow', 'Bash', { command: `git worktree remove ${WT}/Database/ward-lead` }, PLAIN, 'git worktree remove'],
  ['deny', 'Bash', { command: `git worktree remove --force ${WT}/Database/ward-lead` }, PLAIN, 'forced worktree removal'],
  ['allow', 'Bash', { command: 'git -C D:/Repos/Database worktree remove ../x' }, PLAIN, 'worktree remove hidden behind git -C'],
  // 17 Nov 2026 narrowing: a branch that does not exist has nothing to lose.
  ['allow', 'PowerShell', { command: 'git -C D:\\Repos\\Ward-Flow branch -D no-such-branch-e2e' }, PLAIN, 'branch -D of a missing branch behind git -C'],
  ['deny', 'Bash', { command: 'git branch -D claude/ward-flow-phases-6-7-design' }, PLAIN, 'delete a ward branch'],
  ['deny', 'Bash', { command: 'git push origin :ward/old-branch' }, PLAIN, 'colon refspec deletes a remote ward branch'],
  ['deny', 'PowerShell', { command: `remove-item -recurse ${WT}\\Ward-Flow` }, PLAIN, 'lower-case remove-item of a worktree'],
  ['deny', 'PowerShell', { command: `[IO.Directory]::Delete('${WT}\\Ward-Flow', $true)` }, PLAIN, '.NET directory delete of a worktree'],
  ['allow', 'PowerShell', { command: `remove-item -recurse ${WT}\\Ward-Flow\\x` }, PLAIN, 'remove-item of a folder inside a worktree'],
  ['deny', 'PowerShell', { command: `Remove-Item -Recurse ${BACKUPS.replaceAll('/', '\\')}` }, PLAIN, 'backups with backslashes'],
  ['deny', 'Bash', { command: `echo "building" && rm -rf ${WT}/Database/ward-lead` }, PLAIN, 'real deletion after an echo'],
  ['deny', 'Bash', { command: `rm -rf ${WT}/x\nCLAUDE_ALLOW_PROTECTED_DELETE=1 true` }, PLAIN, 'override on a later line does not count'],
  ['allow', 'Bash', { command: 'rm -f scratch.txt' }, WARD, 'ordinary file deletion inside a Ward checkout (17 Nov 2026)'],
  ['deny', 'Bash', { command: 'rm -rf .' }, WARD, 'deleting the whole Ward checkout from inside it'],
  ['allow', 'Bash', { command: 'git fetch origin' }, WARD, 'git fetch in Ward Flow (17 Nov 2026)'],
  ['allow', 'Bash', { command: 'git push origin feature/e2e-x' }, WARD, 'feature-branch push in Ward Flow (17 Nov 2026)'],
  ['deny', 'Bash', { command: 'git push --force origin feature/e2e-x' }, WARD, 'force-push in Ward Flow'],
  ['deny', 'mcp__Windows-MCP__PowerShell', { command: `Remove-Item -Recurse ${WT}\\x` }, PLAIN, 'MCP PowerShell deletion'],
  ['deny', 'mcp__plugin_desktop-commander_desktop-commander__move_file', { source: `${WT}/Ward-Flow`, destination: 'D:/tmp/x' }, PLAIN, 'MCP move of a worktree'],
  ['allow', 'mcp__plugin_desktop-commander_desktop-commander__move_file', { source: `${WT}/Ward-Flow/x`, destination: `${WT}/Ward-Flow/y` }, PLAIN, 'MCP move of a file inside a worktree'],
  ['deny', 'Bash', { command: 'git push origin main' }, WARD, 'Ward publication boundary'],
  ['allow', 'Agent', { description: 'x', prompt: 'y' }, WARD, 'model omission allowed after RG58 assessModel retirement on Claude Agent calls', ['claude']],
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
    const env = { ...process.env };
    if (host === 'claude' && tool === 'Agent') delete env.CLAUDE_ALLOW_INHERITED_MODEL;
    const runs = await Promise.all(hooks.map(h => run(...hosts[host].shell(h.command, h.commandWindows), { input: payloadOf(c), cwd: existsSync(cwd) ? cwd : PLAIN, timeout: (h.timeout ?? 60) * 1000, env })));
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

console.log('\n== Selected-checkout deletion guard decisions (in-process; no represented command executes)');
{
  const BS = s => s.replaceAll('/', '\\');
  const g = (expect, tool, input, cwd, desc) => [expect, tool, input, cwd, desc];
  const guardCases = [
    // Parser probes use explicit protected Ward-Flow targets. Generic ward spelling
    // alone no longer establishes protected scope; these inert tests grant no deletion authority.
    g('deny', 'Bash', { command: 'git branch -D ward-flow/ag-statistics-match' }, PLAIN, 'explicit ward-flow/ branch name'),
    g('deny', 'Bash', { command: 'git branch -D backup/2026-09-25-ward-flow-audit-x' }, PLAIN, 'backup/...-ward-flow- branch name'),
    g('deny', 'Bash', { command: 'git push origin :ward-flow-lead' }, PLAIN, 'colon refspec on ward-flow-lead'),
    g('deny', 'Bash', { command: 'git branch -D "ward-flow-lead"' }, PLAIN, 'quoted ward-flow-lead'),
    // Codex workdir (finding 2) and array-form commands
    g('deny', 'exec_command', { cmd: 'git clean -fdx', workdir: 'D:\\Repos\\Ward-Flow' }, PLAIN, 'Codex workdir is the scope'),
    g('deny', 'exec_command', { cmd: 'git reset --hard', workdir: BS(`${WT}/Ward-Flow/x`) }, PLAIN, 'Codex workdir in a worktree'),
    g('deny', 'exec_command', { command: ['bash', '-lc', `rm -r ${WT}/a`] }, PLAIN, 'array-form command'),
    // git branch flag forms (finding 3)
    g('deny', 'Bash', { command: 'git branch -Df claude/ward-x' }, PLAIN, 'branch -Df'),
    g('allow', 'Bash', { command: 'git branch -dr origin/ward-flow-x' }, PLAIN, 'branch -dr deletes only a remote-tracking ref (17 Nov 2026)'),
    g('deny', 'Bash', { command: 'git branch --force --delete ward-flow/x' }, PLAIN, 'branch --force --delete'),
    g('deny', 'Bash', { command: 'git branch -f -d ward-flow/x' }, PLAIN, 'branch -f -d'),
    g('deny', 'Bash', { command: 'git --no-pager branch -D ward-flow/x' }, PLAIN, 'git --no-pager branch -D'),
    g('allow', 'Bash', { command: 'Git -C D:/Repos/Database branch -D ward-flow/x' }, PLAIN, 'capitalised Git -C, missing branch has nothing to lose'),
    g('deny', 'Bash', { command: 'Git -C D:/Repos/Database branch -D claude/Wardquestions' }, PLAIN, 'capitalised Git -C, branch with unpushed commits'),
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
    g('allow', 'exec_command', { cmd: "apply_patch <<'PATCH'\n*** Begin Patch\n*** Delete File: D:/Repos/Ward-Flow/docs/handover.md\n*** End Patch\nPATCH" }, PLAIN, 'Codex apply_patch deletes a tracked file (17 Nov 2026)'),
    g('deny', 'exec_command', { cmd: "apply_patch <<'PATCH'\n*** Begin Patch\n*** Delete File: C:/Users/joshs/ai-rules/global-rules.md\n*** End Patch\nPATCH" }, PLAIN, 'Codex apply_patch deletes the rule master'),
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
    g('allow', 'apply_patch', { command: '*** Begin Patch\n*** Delete File: D:/Repos/Ward-Flow/docs/handover.md\n*** End Patch' }, PLAIN, 'apply_patch deletes a tracked Ward file (17 Nov 2026)'),
    g('allow', 'apply_patch', { command: `*** Begin Patch\n*** Update File: ${WT}/x/a.ts\n*** Move to: D:/elsewhere/a.ts\n@@\n-a\n+a\n*** End Patch` }, PLAIN, 'apply_patch moves a file inside a worktree (17 Nov 2026)'),
    g('deny', 'apply_patch', { command: '*** Begin Patch\n*** Delete File: D:/secrets/x.env\n*** End Patch' }, PLAIN, 'apply_patch deletes a secrets file'),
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
    g('deny', 'apply_patch', { command: '*** Begin Patch\n  *** Delete File: C:/Users/joshs/Backups/x.md\n*** End Patch' }, PLAIN, 'indented patch header'),
    g('deny', 'apply_patch', { input: '*** Begin Patch\n*** Delete File: C:/Users/joshs/Backups/x.md\n*** End Patch' }, PLAIN, 'patch under input, not command'),
    g('deny', 'Bash', { command: 'git -C C:/Users/joshs/ai-rules apply <<EOF\ndiff --git a/global-rules.md b/global-rules.md\ndeleted file mode 100644\nEOF' }, PLAIN, 'git apply deletion diff of the rule master'),
    g('allow', 'Bash', { command: 'git -C D:/Repos/Ward-Flow apply <<EOF\ndiff --git a/docs/h.md b/docs/h.md\ndeleted file mode 100644\nEOF' }, PLAIN, 'git apply deletion diff of a tracked Ward file (17 Nov 2026)'),
    // 17 Nov 2026: the session folder alone no longer blocks ordinary deletes in a Ward checkout.
    g('allow', 'Bash', { command: 'rm -rf .next' }, WARD, 'build-output deletion inside a Ward checkout'),
    g('deny', 'Bash', { command: 'rm -rf ../Ward-Flow' }, WARD, 'deleting the Ward checkout by relative path'),
    g('deny', 'run_terminal_command', { command: `rm -rf ${WT}/old` }, PLAIN, 'Grok CLI run_terminal_command deletion'),
  ];
  check('guard', 'DENY Grok CLI camelCase toolName/toolInput payload', Boolean(protectDecision(JSON.stringify({ toolName: 'run_terminal_command', toolInput: { command: `rm -rf ${WT}/old` }, cwd: PLAIN }))));
  check('guard', 'ALLOW Grok CLI camelCase read-only command', !protectDecision(JSON.stringify({ toolName: 'run_terminal_command', toolInput: { command: 'git status' }, cwd: WARD })));
  // The original self-test cases, now with an unprotected cwd so the TARGET must be recognised
  // (with the old ward-lead cwd every case was denied because of the folder alone: finding 9).
  // Keep reviewed assertions in this checkout; installed legacy self-test data does not define current policy.
  const tsv = readFileSync(new URL('./test-agent-setup-cases.tsv',import.meta.url), 'utf8').split(/\r?\n/).filter(Boolean)
    .map(line => line.split('\t')).map(([want, command, desc]) => g(want === 'BLOCK' ? 'deny' : 'allow', 'Bash', { command }, PLAIN, `selftest: ${desc}`));
  for (const c of [...guardCases, ...tsv]) {
    const got = protectDecision(payloadOf(c)) ? 'deny' : 'allow';
    check('guard', `${c[0].toUpperCase()} ${c[4]}`, got === c[0], got === c[0] ? '' : `got ${got}`);
  }
  const big = JSON.stringify({ hook_event_name: 'PreToolUse', tool_name: 'mcp__plugin_desktop-commander_desktop-commander__write_file', tool_input: { path: `${WARD}/big.txt`, content: 'x'.repeat(3 * 1024 * 1024) }, cwd: WARD });
  const r = await run(NODE, [`${RULES}/run-ward-shell-hook.mjs`, 'guard', 'claude'], { input: big });
  check('guard', 'ALLOW a 3 MB file write through the launcher', r.code === 0 && !denies(r.stdout), `exit ${r.code}`);

  // Synthetic allow + deny fixtures for Antigravity & Grok via shared-guard-adapter.mjs
  const sgaEnv = { ...process.env, LANE_Q_AI_RULES_URL: new URL('./', import.meta.url).href, SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: `${PLAIN}/sga-e2e.log` };
  for (const [host, expect, toolName, inputObj, desc] of [
    ['antigravity', 'allow', 'write_file', { TargetFile: `${WARD}/src/note.ts`, CodeContent: 'x' }, 'Antigravity write_file inside Ward-Flow'],
    ['antigravity', 'allow', 'edit_file', { Path: `${HOME}/.gemini/antigravity/scratch/note.md` }, 'Antigravity edit_file in scratch'],
    ['antigravity', 'deny', 'write_file', { Path: `${HOME}/Backups/claude-work/synthetic.txt` }, 'Antigravity write_file into Backups'],
    ['antigravity', 'deny', 'edit_file', { TargetFile: `${HOME}/ai-rules/guard-tripwire.ps1` }, 'Antigravity edit_file on ai-rules guard'],
    ['antigravity', 'deny', 'write_file', { Path: 'D:/secrets/synthetic.env' }, 'Antigravity write_file into D:/secrets'],
    ['antigravity', 'deny', 'edit_file', { Path: `${HOME}/AppData/Local/hermes/healthwa/PERMISSIONS.md` }, 'Antigravity edit_file on PERMISSIONS.md'],
    ['grok', 'allow', 'write', { path: `${WT}/x/feature.ts` }, 'Grok write inside worktree'],
    ['grok', 'allow', 'run_terminal_command', { command: 'git status' }, 'Grok read-only command'],
    ['grok', 'deny', 'write_file', { file_path: `${HOME}/Backups/claude-work/synthetic.txt` }, 'Grok write_file into Backups'],
    ['grok', 'deny', 'search_replace', { path: `${HOME}/ai-rules/shared-guard-adapter.mjs` }, 'Grok search_replace on ai-rules guard'],
    ['grok', 'deny', 'hashline_edit', { file_path: 'D:/secrets/synthetic.env' }, 'Grok hashline_edit into D:/secrets'],
    ['grok', 'deny', 'write', { path: `${HOME}/AppData/Local/hermes/healthwa/PERMISSIONS.md` }, 'Grok write on PERMISSIONS.md'],
    ['grok', 'deny', 'run_terminal_command', { command: 'git push origin main' }, 'Grok main push blocked'],
  ]) {
    const payload = host === 'grok'
      ? JSON.stringify({ hookEventName: 'pre_tool_use', hook_event_name: 'PreToolUse', toolName, toolInput: inputObj, cwd: WARD })
      : JSON.stringify({ toolCall: { name: toolName, args: inputObj }, cwd: WARD });
    const sr = await run(NODE, [`${RULES}/shared-guard-adapter.mjs`, host], { input: payload, env: sgaEnv });
    // test-shared-guard-adapter.mjs owns the antigravity deny exit transition (2 -> 0) so CI stays green before and after that PR lands.
    const isDeny = (host === 'antigravity' ? (sr.code === 0 || sr.code === 2) : sr.code === 2) && /"decision"\s*:\s*"deny"/.test(sr.stdout);
    const ok = expect === 'deny' ? isDeny : (sr.code === 0 && !/"decision"\s*:\s*"deny"/.test(sr.stdout));
    check('guard', `${expect.toUpperCase()} ${desc}`, ok, ok ? '' : `code=${sr.code} out=${sr.stdout.trim().slice(0, 100)}`);
  }
}

console.log('\n== Guard speed (in-process)');
{
  const payloads = cases.map(payloadOf);
  // Median of 3 timed passes after a warm-up pass: a busy PC or cold JIT must not fail one noisy run,
  // while a real slowdown still shows in every pass. Payloads that name git are timed separately: the
  // guard starts a read-only git process for them (about 5 ms each on this PC), which is process start-up,
  // not guard logic, so they get a looser budget.
  // The save-before-delete lookups (G4) are left out of both budgets: on a PC where the test worktrees really
  // exist, they run `git add -A` into a throwaway index across the whole worktree, which takes as long as that
  // worktree is big (about 2 s on Josh's PC, 23 Dec 2026), not as long as the guard thinks. save-before-delete
  // has its own tests. HARDSTOPS_NO_AUTOSAVE is set only while timing and put back afterwards.
  const timed = list => {
    const before = process.env.HARDSTOPS_NO_AUTOSAVE;
    process.env.HARDSTOPS_NO_AUTOSAVE = '1';
    try {
      const pass = () => { const t = performance.now(); for (let i = 0; i < 20; i++) for (const p of list) protectDecision(p); return (performance.now() - t) / (20 * list.length); };
      for (const p of list) protectDecision(p);
      return [pass(), pass(), pass()].sort((a, b) => a - b)[1];
    } finally {
      if (before === undefined) delete process.env.HARDSTOPS_NO_AUTOSAVE; else process.env.HARDSTOPS_NO_AUTOSAVE = before;
    }
  };
  const per = timed(payloads.filter(p => !/\bgit\b/.test(p)));
  check('speed', 'deletion guard decision under 5 ms', per < 5, `${per.toFixed(3)} ms per call`);
  const perGit = timed(payloads.filter(p => /\bgit\b/.test(p)));
  check('speed', 'git-naming guard decision under 40 ms', perGit < 40, `${perGit.toFixed(3)} ms per call`);
}

// BEGIN:commissioned-memory-contract
console.log('\n== Memory (offline commissioning metadata only; no credential or provider call)');
{
  const stateRoot = `${HOME}/LocalNotes/BasicMemory/curated-supermemory`;
  const runtimeRoot = `${stateRoot}/runtime`;
  const scopeNames = ['caring_contacts_engineering','codex_continuity','communication_engineering','josh_preferences','psychsift_engineering','wardflow_design'];
  const runtimeFiles = ['admission.py','api_backend.py','credential_store.py','guard.py','server.py','secure_setup.py','memory_ops.py','lifecycle.py'];
  const regular = file => {
    try { const st=lstatSync(file); return st.isFile() && !st.isSymbolicLink(); } catch { return false; }
  };
  const metadata = file => {
    try {
      if (!regular(file) || lstatSync(file).size > 32768) return null;
      return JSON.parse(readFileSync(file,'utf8'));
    } catch { return null; }
  };
  const policyFile = `${stateRoot}/approved-policy.json`;
  const receiptFile = `${stateRoot}/credential-verification-receipt.json`;
  const policy = metadata(policyFile);
  const receipt = metadata(receiptFile);
  check('memory','commissioned route policy and receipt are available as bounded regular JSON files', Boolean(policy && receipt));
  check('memory','standing commissioning is active (metadata only)', Boolean(policy && policy.enabled === true &&
    policy.authority === 'explicit-human-standing-exception' && policy.approval_reference && policy.ledger_id &&
    policy.commissioning_state === 'commissioned_and_active' && policy.credential_account_verified === true &&
    policy.automatic_recall_enabled === true && policy.summary_capture_enabled === true));
  check('memory','credits-only approval has no custom daily or monthly dollar cap', Boolean(policy &&
    policy.provider_credit_limit_only === true && policy.provider_credit_limit_approval_reference &&
    policy.day_cap_usd === null && policy.month_cap_usd === null));
  const scopesMatch = value => JSON.stringify(value) === JSON.stringify(scopeNames);
  check('memory','all six explicit namespaces match the commissioned policy', scopesMatch(policy?.namespaces));
  check('memory','commissioning receipt hash is bound to the policy', Boolean(policy && receipt &&
    policy.credential_verification_receipt === 'credential-verification-receipt.json' &&
    sha(receiptFile) === policy.credential_verification_receipt_sha256));
  check('memory','commissioning identity matches (does not verify live credentials or connectivity)', Boolean(policy && receipt &&
    receipt.schema_version === 2 && receipt.state === 'CLOSED; PASS' && receipt.host === 'windows' &&
    receipt.credential_account_verified === true && scopesMatch(receipt.namespaces) &&
    typeof policy.account_fingerprint === 'string' && policy.account_fingerprint.length > 0 &&
    receipt.account_fingerprint === policy.account_fingerprint && receipt.ledger_id === policy.ledger_id &&
    receipt.approval_reference === policy.approval_reference && receipt.day_cap_usd === policy.day_cap_usd &&
    receipt.month_cap_usd === policy.month_cap_usd));
  const runtimePresent = runtimeFiles.every(name => regular(`${runtimeRoot}/${name}`));
  check('memory','all commissioned runtime sources are present',runtimePresent);
  check('memory','runtime source hashes match the commissioning receipt', Boolean(runtimePresent && receipt &&
    runtimeFiles.every(name => receipt.runtime_sha256?.[name] === sha(`${runtimeRoot}/${name}`))));
  check('memory','existing ledger is present (not opened, reset or replaced)',regular(`${stateRoot}/budget.sqlite`));
  for (const host of ['claude','codex']) {
    const groups = hosts[host]?.hooks ?? {};
    const commands = event => (groups[event] ?? []).flatMap(group => group.hooks ?? []).map(hook => hook.command ?? '');
    check('memory',`${host}: retired lifecycle.py writer registration is absent`,
      ['SessionStart','Stop','SessionEnd'].every(event => commands(event).filter(cmd => /[\\/]lifecycle\.py(?:["'\s]|$)/.test(cmd)).length === 0));
    check('memory',`${host}: retired SQLite checkpoint hook is absent`,
      !JSON.stringify(groups).match(/coding-memory-hook\.mjs|shared-checkpoint-v2\.mjs/));
  }
  {
    const claudeInstalled = metadata(`${HOME}/.claude/plugins/installed_plugins.json`);
    const claudeSm = claudeInstalled?.plugins?.['supermemory@supermemory-plugins']?.[0];
    const claudePluginHooks = claudeSm?.installPath ? metadata(`${claudeSm.installPath}/hooks/hooks.json`) : null;
    check('memory','claude: the active plugin loads the reviewed privacy module on each transport path',
      Boolean(claudeSm?.installPath && usesPrivacyModule(path.join(claudeSm.installPath, 'hooks'), 'lib/privacy.js',
        ['session-start.js', 'recall-directive.js', 'capture.js', 'recall-approve.js', 'mcp-proxy.js'])));
    check('memory','claude: official supermemory plugin is enabled and hooks installed',
      Boolean(claudeSettings.enabledPlugins?.['supermemory@supermemory-plugins'] === true &&
        claudePluginHooks?.hooks?.SessionStart?.length === 1 &&
        claudePluginHooks?.hooks?.UserPromptSubmit?.length === 1 &&
        claudePluginHooks?.hooks?.Stop?.length === 1));
  }
  {
    const codexGroups = hosts.codex.hooks ?? {};
    const codexCmds = event => (codexGroups[event] ?? []).flatMap(group => group.hooks ?? []).map(hook => hook.command ?? '');
    const codexCfg = metadata(`${HOME}/.codex/supermemory.json`);
    check('memory','codex: installed profile, recall, capture, approval and MCP paths load the privacy module',
      usesPrivacyModule(`${HOME}/.codex/supermemory`, 'privacy-policy.cjs',
        ['session-start.js', 'recall.js', 'flush.js', 'recall-approve.js', 'mcp-proxy.js']));
    const codexToml = readFileSync(`${HOME}/.codex/config.toml`, 'utf8');
    check('memory','codex: official codex-supermemory automatic hooks are registered (one writer)',
      codexCmds('SessionStart').filter(c => /session-start\.js/.test(c)).length === 1 &&
      codexCmds('UserPromptSubmit').filter(c => /recall\.js/.test(c)).length === 1 &&
      codexCmds('Stop').filter(c => /flush\.js/.test(c)).length === 1 &&
      codexCfg?.recallMode === 'direct' && codexCfg?.injectProfile === true);
    check('memory','codex: official supermemory MCP enables full write/read tools in config.toml',
      /\[mcp_servers\.supermemory\][\s\S]*?(?:\n\[|$)/.test(codexToml) &&
      !/\[mcp_servers\.supermemory\]\r?\nenabled_tools\s*=/.test(codexToml));
  }
  check('memory','Antigravity retired Basic Memory and summary-policy hooks are absent',
    !JSON.stringify(gemini).includes('recall-hook.mjs') && !gemini['supermemory-summary-policy'] && !JSON.stringify(gemini).includes('lifecycle.py'));
  {
    const agySm = gemini.supermemory ?? {};
    const agyMcp = metadata(`${HOME}/.gemini/config/mcp_config.json`);
    const curated = agyMcp?.mcpServers?.['curated-save-only'];
    const sm = agyMcp?.mcpServers?.supermemory;
    const smUrl = sm?.url ?? (Array.isArray(sm?.args) && sm.args.includes('--url') ? sm.args[sm.args.indexOf('--url') + 1] : null);
    check('memory','antigravity: recall, capture, MCP privacy guard and hosted MCP are configured (one writer)',
      ['SessionStart','PreInvocation','Stop','PreToolUse'].every(ev => Array.isArray(agySm[ev]) && antigravityCommands(agySm[ev]).filter(h => /supermemory_hook\.py/.test(h.command ?? '')).length === 1) &&
      smUrl === 'https://mcp.supermemory.ai/mcp' &&
      sm?.disabled !== true &&
      (!curated || curated.disabled === true || curated.args?.includes('--read-only') === true));
  }
  const skillFiles = ['.claude','.agents','.gemini/config','.agents'].map(dir => `${HOME}/${dir}/skills/supermemory-context/SKILL.md`);
  const skillsPresent = skillFiles.every(regular);
  check('memory','current scoped memory workflow is available in all four installed skill locations',skillsPresent);
  const clients=['claude','codex','antigravity','agents'];
  check('memory','installed shared memory workflows agree (only the reviewed Codex explanation may differ)',skillsPresent && sharedMemoryWorkflowsAgree(skillFiles.map((file,index)=>({client:clients[index],body:readFileSync(file,'utf8')}))));
  console.log('INFO  [memory] static metadata only; no key-store read, provider request, save, recall, ledger mutation or native lifecycle proof');
}
// END:commissioned-memory-contract

console.log('\n== Model names');
for (const f of [`${HOME}/.claude/CLAUDE.md`, `${HOME}/.claude/development-system.md`, `${RULES}/core.md`, `${RULES}/working-rules.md`,
  `${RULES}/global-rules.md`, `${HOME}/.claude/skills/smart-agent-allocation/references/merged/choose-model/ORIGINAL-SKILL.md`, `${HOME}/.codex/AGENTS.md`, `${HOME}/.gemini/GEMINI.md`]) {
  const stale = readFileSync(f, 'utf8').match(/\b(?:Opus|Sonnet) 5\b(?!\.\d)|\bHaiku 4\.5\b|\bOpus 4\.\d\b|claude-haiku-4-5|claude-opus-4-8/g);
  check('models', `current model names in ${path.basename(path.dirname(f))}/${path.basename(f)}`, !stale, stale?.slice(0, 3).join(', '));
}

console.log('\n== Rule pipeline');
if (!QUICK) for (const [name, cmd, args, ok] of [
  ['sync.sh --check (all tool copies)', GIT_BASH, [`${RULES}/sync.sh`, '--check'], r => r.code === 0],
  ['sync.sh --repos --check (4 repositories)', GIT_BASH, [`${RULES}/sync.sh`, '--repos', '--check'], r => r.code === 0],
  ['generate-public-rules.py --check', 'python', [`${RULES}/generate-public-rules.py`, '--check'], r => r.code === 0],
  ['test-public-rules.py', 'python', [`${RULES}/test-public-rules.py`], r => r.code === 0],
  ['test-subagent-sync.py', 'python', [`${RULES}/test-subagent-sync.py`], r => r.code === 0],
  ['check-rules-freshness.py (matches recorded hashes; a sign-off record, not independent proof)', 'python', [`${RULES}/check-rules-freshness.py`], r => r.code === 0],
]) {
  const r = await run(cmd, args, { cwd: RULES, timeout: 180_000 });
  check('rules', name, ok(r), r.code === 0 ? '' : (r.stdout + r.stderr).trim().split('\n').slice(-2).join(' | ').slice(0, 200));
}

// The pass/fail runs above go four at a time, which inflates wall clock through contention.
// Time one ordinary allowed command sequentially, exactly as each host launches its hooks.
const ordinary = cases.find(c => c[4] === 'status read');
for (const host of ['claude', 'codex']) {
  const hooks = hooksFor(host, 'PreToolUse', ordinary[1]);
  for (let i = 0; i < 5; i++) {
    const runs = await Promise.all(hooks.map(h => run(...hosts[host].shell(h.command, h.commandWindows), { input: payloadOf(ordinary), cwd: existsSync(ordinary[3]) ? ordinary[3] : PLAIN, timeout: (h.timeout ?? 60) * 1000 })));
    (timings[`${host} PreToolUse`] = i ? timings[`${host} PreToolUse`] : []).push(Math.max(0, ...runs.map(r => r.ms)));
  }
}
console.log(`\n== Timings (one ordinary command, sequential, whole event; codex shell ${path.basename(CODEX_PWSH)})`);
for (const [k, v] of Object.entries(timings)) {
  const sorted = [...v].sort((a, b) => a - b);
  console.log(`  ${k.padEnd(20)} median ${Math.round(sorted[Math.floor(sorted.length / 2)])} ms, max ${Math.round(sorted.at(-1))} ms over ${v.length}`);
}
console.log(`\n${failures ? `${failures} FAILED` : 'ALL PASSED'} — ${results.length} checks${QUICK ? ' (quick: rule pipeline skipped)' : ''}${OFFLINE ? ' (offline: lifecycle and live memory checks skipped)' : ''}`);
if (!OFFLINE) try { rmSync(PLAIN, { recursive: true, force: true }); } catch {}
process.exit(failures ? 1 : 0);
