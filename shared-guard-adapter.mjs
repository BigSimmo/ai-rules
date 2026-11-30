#!/usr/bin/env node
// Canonical shared-guard adapter for agents whose hooks speak another dialect.
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs grok         Grok CLI PreToolUse         -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs gemini       Gemini CLI BeforeTool       -> {"decision":"deny"} + exit 2 / {"decision":"allow"} + exit 0 (no ask)
//   node shared-guard-adapter.mjs openclaw     OpenClaw pre_tool_call      -> {"action":"block"} + exit 2
// Runs protect-ward-flow.mjs + gateway-guard.mjs + browser-secret-guard.mjs + ward-host-hooks.mjs in-process, failing closed on error.
import { readFileSync, appendFileSync, statSync, renameSync, mkdirSync, openSync, closeSync, unlinkSync } from 'node:fs';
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

const FILE_TOOL_RE = /^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|search_replace|hashline_edit)$/i;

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
  return [input.TargetFile, input.target_file, input.Path, input.file_path, input.notebook_path, input.path, input.file].find(v => typeof v === 'string');
}

function normalizedAbs(target, cwd) {
  try {
    const resolved = path.isAbsolute(target) ? path.resolve(target) : path.resolve(cwd || process.cwd(), target);
    return resolved.replaceAll('\\', '/');
  } catch {
    return String(target || '').replaceAll('\\', '/');
  }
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
      let denyReason = null;
      let askReason = null;
      const abs = normalizedAbs(targetFile, cwd);
      if (/^d:\/secrets(?:\/|$)/i.test(abs)) {
        denyReason = `BLOCKED: editing or writing inside D:/secrets (${abs}) is forbidden without Josh's explicit approval.`;
      } else if (/\/hermes\/healthwa\/permissions\.md$/i.test(abs)) {
        denyReason = `BLOCKED: ${abs} is Josh's canonical WA Health permissions boundary and must not be modified by an agent.`;
      } else {
        const { guardFileDecision } = await import('./protect-ward-flow.mjs');
        const gf = guardFileDecision(JSON.stringify({ tool_name: rawTool, tool_input: { file_path: targetFile }, cwd }));
        if (gf?.reason) {
          if (TRIPWIRE_CONTROL_RE.test(gf.reason) || !CAN_ASK) {
            denyReason = gf.reason.replace(
              'Guard files change only',
              'This agent cannot ask from a hook, so this is refused. Tell Josh what you wanted to change. Guard files change only',
            );
          } else {
            askReason = gf.reason;
          }
        }
      }
      if (denyReason) refuse(denyReason);
      else if (askReason) askHost(askReason);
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
      const needGateway = /hermes|hermes_gateway|stop-process|taskkill|kill|spps/i.test(command);
      const needBoundary = /12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|\bpush\b|\bgh\b|railway|supabase/i.test(command);
      const { gatewayDecision } = needGateway ? await import('./gateway-guard.mjs') : { gatewayDecision: null };
      const { assessBoundary } = needBoundary ? await import('./ward-host-hooks.mjs') : { assessBoundary: null };

      const grammars = selectGrammars(rawTool, command, inputOf(payload));
      for (const tool_name of grammars) {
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
