#!/usr/bin/env node
// Canonical shared-guard adapter for agents whose hooks speak another dialect.
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs grok         Grok CLI PreToolUse         -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs gemini       Gemini CLI BeforeTool       -> {"decision":"deny"} + exit 2 / {"decision":"allow"} + exit 0 (no ask)
//   node shared-guard-adapter.mjs openclaw     OpenClaw pre_tool_call      -> {"action":"block"} + exit 2
// Runs protect-ward-flow.mjs + gateway-guard.mjs + browser-secret-guard.mjs + ward-host-hooks.mjs in-process, failing closed on error.
import { readFileSync, appendFileSync, statSync, renameSync, mkdirSync, openSync, closeSync, unlinkSync, lstatSync, existsSync, realpathSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

const HOST = ['antigravity', 'grok', 'openclaw', 'gemini'].includes(process.argv[2]) ? process.argv[2] : 'hermes';
const CRASH = 'BLOCKED: the shared safety guard failed before it could check this command, so it was refused. Nothing was run. Tell Josh the guard needs repair; do not retry, disable or bypass it.';
const LOG_LIMIT = 512 * 1024;
const TRIPWIRE_CONTROL_RE = /tripwire baseline or pause|guard-tripwire\.ps1\s+-(?:Accept|Init|PauseHours)/i;
const CAN_ASK = (HOST === 'antigravity' || HOST === 'grok') && process.env.HERMES_HEADLESS_NO_ASK !== '1';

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

// Lock/EPERM-safe log rotation for concurrent Windows runs: never throws, never fails closed,
// uses an exclusive lockfile so only one process rotates at a time and skips quietly on contention.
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
    // Reap stale lock older than 10s so a crashed rotator never blocks future rotation.
    try {
      const lockStat = statSync(lockPath);
      if (Date.now() - lockStat.mtimeMs > 10_000) unlinkSync(lockPath);
    } catch {}
    lockFd = openSync(lockPath, 'wx');
  } catch {
    // Another concurrent process is rotating right now; skip rotation safely.
    return;
  }

  try {
    // Re-check size after acquiring the lock.
    if (statSync(target).size > LOG_LIMIT) {
      const backup = `${target}.1`;
      try { unlinkSync(backup); } catch {}
      try {
        renameSync(target, backup);
      } catch {
        // On Windows, EPERM/EBUSY when another process holds an append handle is non-fatal; skip rotation.
      }
    }
  } catch {
    // Best-effort only.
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
      // Transient Windows EBUSY/EPERM during rotation: retry once, else try next fallback target.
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
  const body = (HOST === 'antigravity' || HOST === 'grok' || HOST === 'gemini')
    ? { decision: 'deny', reason: message }
    : { action: 'block', message };
  process.stdout.write(JSON.stringify(body) + '\n');
  process.exitCode = code;
};

const askHost = reason => {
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

const FILE_TOOL_RE = /^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|create_file|search_replace|hashline_edit|str_replace_editor)$/i;

function inputOf(payload) {
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  return [payload.tool_input, payload.toolInput, call.args, payload.args].find(v => v && typeof v === 'object') || {};
}

function commandOf(payload) {
  const input = inputOf(payload);
  return [input.command, input.CommandLine, input.commandLine, input.cmd, input.code, input.script, input.powershell].find(v => typeof v === 'string');
}

function mcpEnvelope(payload, rawTool) {
  const outer = inputOf(payload);
  const serverName = String(outer.ServerName ?? outer.serverName ?? outer.server_name ?? '').trim();
  const mcpToolName = String(outer.ToolName ?? outer.toolName ?? outer.tool_name ?? '').trim();
  let actualInput = outer;
  if ('Arguments' in outer) {
    const rawInner = outer.Arguments;
    if (typeof rawInner === 'string') {
      try {
        const parsedInner = JSON.parse(rawInner);
        actualInput = parsedInner && typeof parsedInner === 'object' ? parsedInner : { _raw: rawInner };
      } catch {
        actualInput = { _raw: rawInner };
      }
    } else if (rawInner && typeof rawInner === 'object') {
      actualInput = rawInner;
    }
  }
  let toolName = rawTool;
  if (!toolName.startsWith('mcp__')) {
    if (serverName && mcpToolName) {
      toolName = `mcp__${serverName}__${mcpToolName}`;
    } else if (toolName.startsWith('mcp_')) {
      const localMatch = /^mcp_(outlook[-_]local)_(.+)$/i.exec(toolName);
      if (localMatch) {
        toolName = `mcp__${localMatch[1]}__${localMatch[2]}`;
      } else {
        const rest = toolName.slice(4);
        const idx = rest.indexOf('_');
        if (idx > 0) toolName = `mcp__${rest.slice(0, idx)}__${rest.slice(idx + 1)}`;
      }
    }
  }
  return { tool_name: toolName, tool_input: actualInput };
}

function selectGrammars(rawTool, command, input) {
  const shellHint = String(input?.shell ?? '').trim();
  if (/^(?:powershell|pwsh)$/i.test(shellHint)) return ['PowerShell'];
  if (/^(?:bash|sh|zsh)$/i.test(shellHint)) return ['Bash'];
  if (/powershell/i.test(rawTool)) return ['PowerShell'];
  if (/^bash$/i.test(rawTool)) return ['Bash'];
  const hasPs = /\$env:|(?:^|[\s;|&])(?:Remove-Item|Move-Item|Rename-Item|Get-Content|Get-ChildItem|Select-String|Select-Object|Write-Output|Write-Host|Stop-Process|Set-Location)\b|\[(?:System\.)?IO\.|\s-(?:LiteralPath|Destination|Recurse|Pattern|NoProfile|ExecutionPolicy|WindowStyle|Passthru|Command|FilePath|ArgumentList|Wait|NoNewWindow|Confirm|ErrorAction)\b/i.test(command);
  const hasBash = /^\s*[A-Za-z_][A-Za-z0-9_]*=\S*\s+|<<[-']|\$\(/.test(command);
  if (hasPs && !hasBash) return ['PowerShell'];
  if (hasBash && !hasPs) return ['Bash'];
  return ['PowerShell', 'Bash'];
}

function fileTargetOf(payload) {
  const input = inputOf(payload);
  return [input.TargetFile, input.target_file, input.Path, input.path, input.file_path, input.filePath, input.notebook_path, input.destination, input.dest, input.file]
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
    const rawTool = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '?').replace(/^functions\./, '');
    tool = rawTool.replace(/\s+/g, '_').slice(0, 60);
    const cwd = [payload.cwd, payload.toolCall?.args?.Cwd, payload.toolCall?.args?.cwd].find(v => typeof v === 'string');
    const command = commandOf(payload);
    const targetFile = FILE_TOOL_RE.test(rawTool) ? fileTargetOf(payload) : null;

    if (!command && targetFile) {
      const { isGuardPath, canonicalGuardHome } = await import('./protect-ward-flow.mjs');
      const denyReason = fileWriteDenyReason(targetFile, cwd, isGuardPath, canonicalGuardHome);
      if (denyReason) refuse(denyReason);
      else allowHost('allow-file');
    } else if (!command) {
      let denyReason = null;
      let askReason = null;
      const { browserGuardDecision } = await import('./browser-secret-guard.mjs');
      const browserHit = browserGuardDecision(payload, { canAsk: CAN_ASK });
      if (browserHit) {
        if (browserHit.decision === 'ask' && CAN_ASK) askReason ??= browserHit.reason;
        else denyReason = browserHit.reason;
      }
      const mcpPayload = mcpEnvelope(payload, rawTool);
      if (!denyReason && mcpPayload.tool_name.startsWith('mcp__')) {
        const { mailDecision } = await import('./mail-guard.mjs');
        const mail = mailDecision(mcpPayload, { refused: !CAN_ASK });
        if (mail && !(HOST === 'hermes' && !mail.hard && /^mcp__outlook[-_]?local__/i.test(mcpPayload.tool_name))) {
          if (mail.hard || !CAN_ASK) denyReason = mail.message;
          else askReason ??= mail.message;
        }
        if (!denyReason) {
          const { memoryDecision } = await import('./memory-guard.mjs');
          const memory = memoryDecision(mcpPayload, { refused: !CAN_ASK });
          if (memory) {
            if (!CAN_ASK) denyReason = memory.message;
            else askReason ??= memory.message;
          }
        }
      }
      if (denyReason) refuse(denyReason);
      else if (askReason) askHost(askReason);
      else allowHost('allow-mcp');
    } else {
      let denyReason = null;
      let askReason = null;
      const overrideMode = CAN_ASK ? 'ask' : 'deny';
      const applyVerdict = verdict => {
        if (!verdict) return;
        if (typeof verdict === 'string') {
          denyReason ??= verdict;
        } else if (verdict.decision === 'ask' && CAN_ASK) {
          askReason ??= verdict.reason;
        } else {
          denyReason ??= verdict.reason;
        }
      };
      const { protectDecision, guardFileDecision } = await import('./protect-ward-flow.mjs');
      const { browserGuardDecision } = await import('./browser-secret-guard.mjs');
      // Check the original MCP envelope as well as each normalised shell grammar.
      applyVerdict(browserGuardDecision(payload, { canAsk: CAN_ASK }));
      const needGateway = /hermes|hermes_gateway|stop-process|taskkill|kill|spps/i.test(command);
      const needBoundary = /12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|\bpush\b|\bgh\b|railway|supabase/i.test(command);
      const { gatewayDecision } = needGateway ? await import('./gateway-guard.mjs') : { gatewayDecision: null };
      const { assessBoundary } = needBoundary ? await import('./ward-host-hooks.mjs') : { assessBoundary: null };

      const grammars = selectGrammars(rawTool, command, inputOf(payload));
      for (const tool_name of grammars) {
        if (denyReason) break;
        const shaped = { hook_event_name: 'PreToolUse', tool_name, tool_input: { command }, cwd, session_id: String(payload.session_id ?? HOST) };
        const rawShaped = JSON.stringify(shaped);
        applyVerdict(protectDecision(rawShaped, { overrideMode }));
        if (denyReason) break;
        if (gatewayDecision) {
          applyVerdict(gatewayDecision(rawShaped, { overrideMode }));
          if (denyReason) break;
        }
        const browserHit = browserGuardDecision(rawShaped, { canAsk: CAN_ASK });
        if (browserHit) {
          if (browserHit.decision === 'deny') { denyReason = browserHit.reason; break; }
          if (browserHit.decision === 'ask') {
            if (CAN_ASK) askReason ??= browserHit.reason;
            else { denyReason = browserHit.reason; break; }
          }
        }
        const gf = guardFileDecision(rawShaped);
        if (gf?.reason) {
          if (TRIPWIRE_CONTROL_RE.test(gf.reason) || !CAN_ASK) {
            denyReason = gf.reason.replace(
              'Guard files change only',
              'This agent cannot ask from a hook, so this is refused. Tell Josh what you wanted to change. Guard files change only',
            );
            break;
          }
          askReason ??= gf.reason;
        }
        if (assessBoundary) {
          applyVerdict(assessBoundary(shaped, 'codex', { overrideMode }));
          if (denyReason) break;
        }
      }
      if (denyReason) refuse(denyReason);
      else if (askReason) askHost(askReason);
      else allowHost('allow');
    }
  }
} catch (error) {
  try { process.stderr.write(`${CRASH} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
  refuse(CRASH);
}
