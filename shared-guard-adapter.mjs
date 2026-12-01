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

function stripUnsupportedOverrideHints(message) {
  if (CAN_ASK || typeof message !== 'string') return message;
  return message
    .replace(/\s*If they explicitly approve, re-run the command prefixed with CLAUDE_ALLOW_PROTECTED_DELETE=1[\s\S]*?(?=\s*If this is inert|$)/g, ' This host/mode cannot accept an inline override prefix.')
    .replace(/\s*If Josh explicitly approves a direct restart, prefix the command with CLAUDE_ALLOW_GATEWAY_RESTART=1; never edit or disable this hook\./g, ' Never edit or disable this hook; this host/mode cannot accept an inline override prefix.')
    .replace(/\s*If he has approved this exact merge, start the command with WARD_ALLOW_PUSH=1[^.]*\./g, ' This host/mode cannot accept an inline override prefix.')
    .replace(/\b(?:CLAUDE_ALLOW_[A-Z0-9_]+|WARD_ALLOW_PUSH)\b/g, 'an explicit host approval');
}

const refuse = (message, code = 2) => {
  const cleanMessage = stripUnsupportedOverrideHints(message);
  receipt('refuse');
  try { process.stderr.write(cleanMessage + '\n'); } catch {}
  const body = (HOST === 'antigravity' || HOST === 'grok' || HOST === 'gemini')
    ? { decision: 'deny', reason: cleanMessage }
    : { action: 'block', message: cleanMessage };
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
    if (serverName) {
      let derived = mcpToolName;
      if (!derived && toolName.startsWith('mcp_')) {
        const localMatch = /^mcp_(outlook[-_]local)_(.+)$/i.exec(toolName);
        if (localMatch) {
          derived = localMatch[2];
        } else {
          const rest = toolName.slice(4);
          const prefix = serverName + '_';
          if (rest.toLowerCase().startsWith(prefix.toLowerCase())) {
            derived = rest.slice(prefix.length);
          } else {
            const idx = rest.indexOf('_');
            if (idx > 0) derived = rest.slice(idx + 1);
          }
        }
      } else if (!derived && toolName.includes('__')) {
        derived = toolName.split('__').slice(1).join('__');
      }
      toolName = `mcp__${serverName}__${derived || 'call'}`;
    } else if (toolName.startsWith('mcp_')) {
      const localMatch = /^mcp_(outlook[-_]local)_(.+)$/i.exec(toolName);
      if (localMatch) {
        toolName = `mcp__${localMatch[1]}__${localMatch[2]}`;
      } else {
        const rest = toolName.slice(4);
        const idx = rest.indexOf('_');
        if (idx > 0) toolName = `mcp__${rest.slice(0, idx)}__${rest.slice(idx + 1)}`;
      }
    } else if (toolName.includes('__')) {
      toolName = `mcp__${toolName}`;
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
  const hasBash = /^\s*[A-Za-z_][A-Za-z0-9_]*=\S*\s+|<<[-']/.test(command);
  if (hasPs && !hasBash) return ['PowerShell'];
  if (hasBash && !hasPs) return ['Bash'];
  return ['PowerShell', 'Bash'];
}

function* walkMcpStrings(value, depth = 0) {
  if (depth > 8 || value === null || value === undefined) return;
  if (typeof value === 'string') yield value;
  else if (Array.isArray(value)) {
    for (const item of value) yield* walkMcpStrings(item, depth + 1);
  } else if (typeof value === 'object') {
    for (const v of Object.values(value)) yield* walkMcpStrings(v, depth + 1);
  }
}

const SM_PHI_RE = /@(?:[\w-]+\.)*health\.wa\.gov\.au\b|(?<![\w.-])(?:[\w-]+\.)*health\.wa\.gov\.au\b|\/o=HealthWA\b|\bUMRN\b|Traceback \(most recent call last\):/i;
const SM_PLACEHOLDER_RE = /^(?:\[REDACTED(?::[^\]]+)?\]|<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|\$[A-Z_][A-Z0-9_]*|(?:your|example|placeholder|replace|insert|changeme|redacted)(?:[-_ ].*)?|password|token|api[-_]?key|secret|dummy|\*+|\.+)$/i;
const SM_PROVIDER_TOKEN_RE = /(?<![A-Za-z0-9_])(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|sm_[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|xapp-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[0-9A-Za-z_-]{35}|ops_[A-Za-z0-9_+/=-]{40,}|sb_secret_[A-Za-z0-9_-]{16,}|(?:pk|sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{30,}|pypi-[A-Za-z0-9_-]{30,})(?![A-Za-z0-9_-])/;
const SM_JWT_RE = /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}\b/;
const SM_PEM_RE = /-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----/;
const SM_BEARER_RE = /\bBearer\s+([A-Za-z0-9._~+/=-]{16,})(?![A-Za-z0-9._~+/=-])/gi;
const SM_URL_CRED_RE = /\b[a-z][a-z0-9+.-]*:\/\/([^\s/<>"'`]*:[^\s/<>"'`]*?)@/gi;
const SM_CRED_ASSIGN_RE = /\b(?:[A-Z][A-Z0-9]*_)*(?:API_?KEY|ACCESS_?KEY_?ID|SECRET_?ACCESS_?KEY|ACCESS_?TOKEN|AUTH_?TOKEN|TOKEN|PASSWORD|PASSWD|SECRET|CLIENT_?SECRET|PRIVATE_?KEY)["']?\s*[:=]\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s,;"'`<>]+)/gi;
const SM_CLI_SECRET_RE = /--(?:password|passwd|token|api[-_]?key|access[-_]?token|auth[-_]?token|secret|client[-_]?secret|private[-_]?key)(?:\s*=\s*|\s+)("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s,;"'`<>]+)/gi;
const SM_LOG_LINE_RE = /^\s*(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?(?:\s+\[?(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\]?\b|\s+\S+\s+(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\b)|\[(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\]\s+\S|at\s+\S+\s+\([^)]+:\d+:\d+\))/i;
const SM_SESSION_PRIVATE_RE = /(?:^|[\n.!?:;,]\s*)(?:please\s+)?(?:(?:let['’]s\s+)?(?:keep|make)\s+(?:this|the)\s+(?:chat|conversation|session)\s+(?:temporary|private|off\s+the\s+record)|this\s+(?:chat|conversation|session)\s+is\s+(?:temporary|private|off\s+the\s+record)|(?:this\s+is\s+)?off\s+the\s+record)\b|(?:^|[\n.!?:;,]\s*)(?:(?:\b(?:i|we|they|he|she|it|agents?|hermes|codex|claude|antigravity|grok))\s+)?(?:please\s+)?(?:do\s+not|don['’]t|never)\s+(?:save|remember|store|capture)\s+(?:this|the|our)\s+(?:chat|conversation|session)\b/i;

function smHasSecret(text) {
  if (!text || typeof text !== 'string') return false;
  if (SM_PEM_RE.test(text) || SM_PROVIDER_TOKEN_RE.test(text) || SM_JWT_RE.test(text)) return true;
  for (const m of text.matchAll(SM_BEARER_RE)) {
    if (!SM_PLACEHOLDER_RE.test(m[1])) return true;
  }
  for (const m of text.matchAll(SM_URL_CRED_RE)) {
    const pw = m[1].includes(':') ? m[1].split(':', 2)[1] : '';
    if (!SM_PLACEHOLDER_RE.test(pw)) return true;
  }
  for (const m of text.matchAll(SM_CRED_ASSIGN_RE)) {
    const raw = m[1];
    const val = (raw.startsWith('"') && raw.endsWith('"')) || (raw.startsWith("'") && raw.endsWith("'")) ? raw.slice(1, -1) : raw;
    if (val.length >= 8 && !SM_PLACEHOLDER_RE.test(val)) return true;
  }
  for (const m of text.matchAll(SM_CLI_SECRET_RE)) {
    const raw = m[1];
    const val = (raw.startsWith('"') && raw.endsWith('"')) || (raw.startsWith("'") && raw.endsWith("'")) ? raw.slice(1, -1) : raw;
    if (val.length >= 6 && !val.startsWith('-') && !SM_PLACEHOLDER_RE.test(val)) return true;
  }
  return false;
}

function smIsExcluded(text) {
  if (!text || typeof text !== 'string') return false;
  if (/<\/?private\b/i.test(text) || SM_PHI_RE.test(text) || smHasSecret(text)) return true;
  const unquoted = text
    .replace(/<cross-session-message\b[\s\S]*?(?:<\/cross-session-message>|$)/gi, ' ')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`[^`\n]{1,200}`/g, ' ')
    .replace(/"[^"\n]{1,200}"|“[^”\n]{1,200}”/g, ' ')
    .replace(/(?:^|[\s(\[:,])'[^'\n]{4,200}'/g, ' ');
  if (SM_SESSION_PRIVATE_RE.test(unquoted)) return true;
  const lines = text.split(/\r?\n/).filter(l => l.trim());
  if (lines.length >= 3) {
    const hits = lines.filter(l => SM_LOG_LINE_RE.test(l)).length;
    if (hits >= 3 && hits / lines.length > 0.5) return true;
  }
  return false;
}

function antigravitySupermemoryGuard(payload, rawTool, mcpPayload) {
  if (HOST !== 'antigravity') return null;
  const outer = inputOf(payload);
  const serverName = String(outer.ServerName ?? outer.serverName ?? outer.server_name ?? '').trim();
  const mcpToolName = String(outer.ToolName ?? outer.toolName ?? outer.tool_name ?? '').trim();
  const isSm = /^supermemory$/i.test(serverName)
    || /supermemory/i.test(mcpPayload.tool_name)
    || (rawTool === 'call_mcp_tool' && /supermemory/i.test(mcpToolName));
  if (!isSm) return null;

  const isTempEnv = process.env.SUPERMEMORY_DISABLED === '1' || process.env.SUPERMEMORY_TEMPORARY === '1';
  const isTempFlag = ['temporary', 'incognito', 'private', 'isTemporary', 'is_temporary'].some(k => payload[k] === true);
  const isTempPrompt = SM_SESSION_PRIVATE_RE.test(String(payload.lastUserInput ?? ''));
  let isTempState = false;
  try {
    const conv = String(payload.conversationId || 'default').replace(/[^a-zA-Z0-9_.-]/g, '_').slice(0, 96);
    const stateFile = path.join(os.homedir(), '.gemini', 'config', 'supermemory', 'state', `${conv}.json`);
    const st = JSON.parse(readFileSync(stateFile, 'utf8'));
    if (st && st.privacyBlocked === true) isTempState = true;
  } catch {}
  if (isTempEnv || isTempFlag || isTempPrompt || isTempState) {
    return 'BLOCKED: Supermemory is disabled for this private session.';
  }

  const texts = [...walkMcpStrings(mcpPayload.tool_input)];
  const combined = texts.length ? texts.join('\n') : JSON.stringify(mcpPayload.tool_input ?? {});
  const rawJson = JSON.stringify(mcpPayload.tool_input ?? {});
  if (texts.some(smIsExcluded) || smIsExcluded(combined) || smHasSecret(rawJson) || SM_PHI_RE.test(rawJson) || /<\/?private\b/i.test(rawJson)) {
    return 'BLOCKED: Sensitive or excluded memory input was blocked locally.';
  }
  return null;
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
  p = p.replace(/^\/+[?.]\/+(?:UNC\/+)?/i, m => (/UNC\/+$/i.test(m) ? '//' : ''));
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
    const { estopDecision } = await import('./protect-ward-flow.mjs');
    const estopDeny = estopDecision(payload);

    if (estopDeny) {
      refuse(estopDeny);
    } else if (!command && targetFile) {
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
        if (!denyReason) {
          const smDeny = antigravitySupermemoryGuard(payload, rawTool, mcpPayload);
          if (smDeny) denyReason = smDeny;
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
      const { shellMailDecision } = await import('./mail-guard.mjs');
      // Check the original MCP envelope as well as each normalised shell grammar.
      applyVerdict(browserGuardDecision(payload, { canAsk: CAN_ASK }));
      if (!denyReason) {
        const shellMail = shellMailDecision(command);
        if (shellMail) denyReason = shellMail.message;
      }
      const needGateway = /hermes|hermes_gateway|stop-process|taskkill|kill|spps|\^|`|powershell|pwsh/i.test(command);
      const needBoundary = /12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|\bpush\b|\bgh\b|railway|supabase|\^|`|powershell|pwsh/i.test(command);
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
