#!/usr/bin/env node
// Canonical shared-guard adapter for agents whose hooks speak another dialect.
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 2 (or "ask" + exit 0 for soft run_command guard-file edits)
//   node shared-guard-adapter.mjs grok         Grok CLI PreToolUse         -> {"decision":"deny"} + exit 2
//   node shared-guard-adapter.mjs gemini       Gemini CLI BeforeTool       -> {"decision":"deny"} + exit 2 / {"decision":"allow"} + exit 0
//   node shared-guard-adapter.mjs openclaw     OpenClaw pre_tool_call      -> {"action":"block"} + exit 2
// Runs protect-ward-flow.mjs + gateway-guard.mjs + ward-host-hooks.mjs in-process, failing closed on error.
import { readFileSync, appendFileSync, statSync, lstatSync, renameSync, mkdirSync, existsSync, realpathSync, openSync, closeSync, unlinkSync } from 'node:fs';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const path = require('node:path');
const os = require('node:os');

const HOST = ['antigravity', 'openclaw', 'grok', 'gemini'].includes(process.argv[2]) ? process.argv[2] : 'hermes';
const AI_RULES = process.env.LANE_Q_AI_RULES_URL || new URL('./', import.meta.url).href;
const CRASH = 'BLOCKED: the shared safety guard failed before it could check this command, so it was refused. Nothing was run. Tell Josh the guard needs repair; do not retry, disable or bypass it.';
const LOG_LIMIT = 512 * 1024;
const TRIPWIRE_CONTROL_RE = /tripwire baseline or pause|guard-tripwire\.ps1\s+-(?:Accept|Init|PauseHours)/i;
const FILE_TOOL_RE = /^(?:write_file|edit_file|replace|write_to_file|replace_file_content|multi_replace_file_content|write|create_file|search_replace|hashline_edit|str_replace_editor|Write|Edit|MultiEdit|NotebookEdit)$/i;

function defaultLogTargets() {
  const home = os.homedir();
  const hostDefault = HOST === 'antigravity'
    ? path.join(home, '.gemini', 'config', 'hooks', 'shared-guard.log')
    : HOST === 'gemini'
      ? path.join(home, '.gemini', 'shared-guard.log')
      : HOST === 'grok'
        ? path.join(home, '.grok', 'hooks', 'shared-guard.log')
      : HOST === 'hermes'
        ? path.join(home, 'AppData', 'Local', 'hermes', 'agent-hooks', 'shared-guard.log')
        : null;
  return [process.env.SHARED_GUARD_LOG, hostDefault, path.join(os.tmpdir(), 'shared-guard.log')].filter(Boolean);
}

function rotateIfLarge(target) {
  let size = 0;
  try {
    size = statSync(target).size;
  } catch {
    return;
  }
  if (size <= LOG_LIMIT) return;

  const lockPath = `${target}.rotate.lock`;
  let lockFd = null;
  try {
    try {
      const lockStat = statSync(lockPath);
      if (Date.now() - lockStat.mtimeMs > 10_000) unlinkSync(lockPath);
    } catch {}
    lockFd = openSync(lockPath, 'wx');
  } catch {
    return;
  }

  try {
    if (statSync(target).size > LOG_LIMIT) {
      const backup = `${target}.1`;
      try { unlinkSync(backup); } catch {}
      try {
        renameSync(target, backup);
      } catch {}
    }
  } catch {
  } finally {
    try { if (lockFd !== null) closeSync(lockFd); } catch {}
    try { unlinkSync(lockPath); } catch {}
  }
}

let tool = '?';
const receipt = decision => {
  const line = `${new Date().toISOString()} ${HOST} ${tool} ${decision}\n`;
  for (const target of defaultLogTargets()) {
    try {
      mkdirSync(path.dirname(target), { recursive: true });
      rotateIfLarge(target);
      appendFileSync(target, line);
      return;
    } catch {
      try {
        appendFileSync(target, line);
        return;
      } catch {}
    }
  }
};

const refuse = (message, code = 2) => {
  receipt('refuse');
  try { process.stderr.write(message + '\n'); } catch {}
  const body = ['antigravity', 'grok', 'gemini'].includes(HOST)
    ? { decision: 'deny', reason: message }
    : { action: 'block', message };
  process.stdout.write(JSON.stringify(body) + '\n');
  process.exitCode = code;
};

const askAntigravity = reason => {
  receipt('ask');
  process.stdout.write(JSON.stringify({ decision: 'ask', reason }) + '\n');
  process.exitCode = 0;
};

const allowHost = (tag = 'allow') => {
  receipt(tag);
  if (HOST === 'gemini') {
    process.stdout.write(JSON.stringify({ decision: 'allow' }) + '\n');
  }
  process.exitCode = 0;
};

function inputOf(payload) {
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  return [payload.tool_input, payload.toolInput, call.args, payload.args]
    .find(v => v && typeof v === 'object' && !Array.isArray(v)) || {};
}

function commandOf(input) {
  return [input.command, input.CommandLine, input.commandLine, input.cmd, input.code, input.script]
    .find(v => typeof v === 'string');
}

function fileTargetOf(toolName, input) {
  const short = String(toolName || '').split('__').pop();
  if (!FILE_TOOL_RE.test(short)) return null;
  return [input.TargetFile, input.target_file, input.Path, input.path, input.file_path, input.filePath, input.notebook_path, input.destination, input.dest]
    .find(v => typeof v === 'string' && v.trim()) || null;
}

function canonicalizeWithSymlinks(absWinPath) {
  let cur = path.win32.resolve(absWinPath);
  const tail = [];
  while (cur) {
    let isLink = false;
    try { isLink = lstatSync(cur).isSymbolicLink(); } catch {}
    if (existsSync(cur) || isLink) {
      try {
        const real = (realpathSync.native ? realpathSync.native(cur) : realpathSync(cur)).replace(/^\\\\\?\\/, '');
        const joined = tail.length ? path.win32.join(real, ...tail.reverse()) : real;
        return joined.replaceAll('\\', '/');
      } catch {
        return null;
      }
    }
    const parent = path.win32.dirname(cur);
    if (!parent || parent === cur) break;
    const base = path.win32.basename(cur);
    if (base) tail.push(base);
    cur = parent;
  }
  return absWinPath.replaceAll('\\', '/');
}

function resolveTargetPath(target, cwd) {
  if (typeof target !== 'string' || !target.trim()) return null;
  let p = target.trim();
  const home = os.homedir().replaceAll('\\', '/');
  p = p.replace(/^(?:~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)/i, home);
  p = p.replaceAll('\\', '/');
  const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
  if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
  if (/^[A-Za-z]:\//.test(p)) return canonicalizeWithSymlinks(path.win32.resolve(p));
  if (/^[A-Za-z]:/.test(p) || p.startsWith('/')) return null;
  const base = typeof cwd === 'string' && cwd.trim() ? resolveTargetPath(cwd, null) : null;
  return base ? canonicalizeWithSymlinks(path.win32.resolve(base, p)) : null;
}

function fileWriteDenyReason(target, cwd, isGuardPath, canonicalGuardHome) {
  const abs = resolveTargetPath(target, cwd);
  if (!abs) {
    return 'BLOCKED: file-write target path could not be resolved safely. Provide a plain path.';
  }
  const homeEsc = canonicalGuardHome().replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  if (/^D:\/secrets(?:\/|$)/i.test(abs)) {
    return `BLOCKED: ${abs} is inside D:/secrets (protected secrets store). Ask Josh explicitly before modifying secrets.`;
  }
  if (/(?:^|\/)healthwa\/PERMISSIONS\.md$/i.test(abs)) {
    return `BLOCKED: ${abs} is the WA Health permissions record (PERMISSIONS.md), which cannot be modified without Josh's explicit approval.`;
  }
  if (/^(?:C:\/Users\/[^/]+|D:)\/Backups(?:\/|$)/i.test(abs) && !/\/agent-estate\/(?:lanes|claims)\//i.test(abs)) {
    return `BLOCKED: ${abs} is inside Backups, which keeps the only copy of past work. Write new files outside Backups or use an approved snapshot tool.`;
  }
  if (/^D:\/(?:Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff)(?:\/|$)/i.test(abs) ||
      new RegExp(`^${homeEsc}/(?:LocalNotes/BasicMemory|\\.grok/hooks)(?:/|$)`, 'i').test(abs) ||
      /\.claude\/projects\/[^/]+\/memory(?:\/|$)/i.test(abs)) {
    return `BLOCKED: ${abs} is a protected local store/folder. Ask Josh explicitly before modifying it.`;
  }
  if (isGuardPath(abs)) {
    return `BLOCKED: ${abs} is a protected guard or rule file (guards.json). Guard and rule files change only with Josh's explicit approval and a branch/PR.`;
  }
  return null;
}

try {
  const raw = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
  let payload;
  try { payload = JSON.parse(raw || '{}'); } catch { payload = null; }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    refuse('BLOCKED: malformed hook payload; the shared guard refused it.');
  } else {
    tool = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '?').replace(/\s+/g, '_').slice(0, 60);
    const input = inputOf(payload);
    const cwd = [payload.cwd, input.workdir, input.cwd, input.Cwd].find(v => typeof v === 'string');
    const command = commandOf(input);
    const fileTarget = fileTargetOf(tool, input);

    if (command) {
      const [{ protectDecision, guardFileDecision }, { gatewayDecision }, { assessBoundary }] = await Promise.all([
        import(AI_RULES + 'protect-ward-flow.mjs'),
        import(AI_RULES + 'gateway-guard.mjs'),
        import(AI_RULES + 'ward-host-hooks.mjs'),
      ]);
      let denyReason = null;
      let askReason = null;
      // The command may run in PowerShell or Git Bash on Windows: check both grammars.
      for (const tool_name of ['PowerShell', 'Bash']) {
        const shaped = { hook_event_name: 'PreToolUse', tool_name, tool_input: { command }, cwd, session_id: String(payload.session_id ?? HOST) };
        const rawShaped = JSON.stringify(shaped);
        denyReason = protectDecision(rawShaped) || gatewayDecision(rawShaped) || null;
        if (denyReason) break;
        const gf = guardFileDecision(rawShaped);
        if (gf?.reason) {
          if (TRIPWIRE_CONTROL_RE.test(gf.reason) || HOST !== 'antigravity') {
            denyReason = gf.reason.replace(
              'Guard files change only',
              'This agent cannot ask from a hook, so this is refused. Tell Josh what you wanted to change. Guard files change only',
            );
            break;
          }
          askReason ??= gf.reason;
        }
        if (/\bpush\b|\bgh\b|railway|supabase/i.test(command)) {
          denyReason = assessBoundary(shaped, 'codex', {}) || null;
          if (denyReason) break;
        }
      }
      if (denyReason) refuse(denyReason);
      else if (askReason) askAntigravity(askReason);
      else allowHost('allow');
    } else if (fileTarget) {
      const { isGuardPath, canonicalGuardHome } = await import(AI_RULES + 'protect-ward-flow.mjs');
      const denyReason = fileWriteDenyReason(fileTarget, cwd, isGuardPath, canonicalGuardHome);
      if (denyReason) refuse(denyReason);
      else allowHost('allow');
    } else if (tool.includes('__')) {
      const [{ protectDecision }, { assessBoundary }] = await Promise.all([
        import(AI_RULES + 'protect-ward-flow.mjs'),
        import(AI_RULES + 'ward-host-hooks.mjs'),
      ]);
      const mcpTool = tool.startsWith('mcp__') ? tool : `mcp__${tool}`;
      const shaped = { hook_event_name: 'PreToolUse', tool_name: mcpTool, tool_input: input, cwd, session_id: String(payload.session_id ?? HOST) };
      const denyReason = protectDecision(JSON.stringify(shaped)) || assessBoundary(shaped, 'codex', {}) || null;
      if (denyReason) refuse(denyReason);
      else allowHost('allow');
    } else {
      allowHost('pass-no-command');
    }
  }
} catch (error) {
  try { process.stderr.write(`${CRASH} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
  refuse(CRASH);
}
