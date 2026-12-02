#!/usr/bin/env node
// Canonical shared-guard adapter for agents whose hooks speak another dialect.
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2 (or "approve" + exit 0)
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs grok         Grok CLI PreToolUse         -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs gemini       Gemini CLI BeforeTool       -> {"decision":"deny"} + exit 2 / {"decision":"allow"} + exit 0 (no ask)
//   node shared-guard-adapter.mjs copilot      Copilot CLI PreToolUse      -> {"permissionDecision":"deny"|"ask","permissionDecisionReason":"..."} + exit 0
//   node shared-guard-adapter.mjs openclaw     OpenClaw pre_tool_call      -> {"action":"block"} + exit 2
// Runs protect-ward-flow.mjs + gateway-guard.mjs + browser-secret-guard.mjs + mail-guard.mjs + memory-guard.mjs + ward-host-hooks.mjs in-process, failing closed on error.
import { createHash } from 'node:crypto';
import { readFileSync, appendFileSync, statSync, renameSync, mkdirSync, openSync, closeSync, unlinkSync, lstatSync, existsSync, realpathSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { spawnSync } from 'node:child_process';

const HOST = ['antigravity', 'grok', 'openclaw', 'gemini', 'copilot'].includes(process.argv[2]) ? process.argv[2] : 'hermes';
const CRASH = 'BLOCKED: the shared safety guard failed before it could check this command, so it was refused. Nothing was run. Tell Josh the guard needs repair; do not retry, disable or bypass it.';
const LOG_LIMIT = 512 * 1024;
const TRIPWIRE_CONTROL_RE = /tripwire baseline or pause|guard-tripwire\.ps1\s+-(?:Accept|Init|PauseHours)/i;
const envOn = value => /^(?:1|true|yes|on)$/i.test(String(value ?? '').trim());

// Hermes may hand a call to its human-approval gate only in a positively identified interactive session.
// Hermes passes a hook no "interactive" field, and its own session state (ACP, gateway, cron, single-query) lives in
// contextvars the hook subprocess cannot see, so no single Hermes signal is trustworthy, and environment variables
// are inherited by nested or box-started hermes runs. Every one of these must hold, and anything missing denies:
//   1. HERMES_GUARD_INTERACTIVE_ASK=<nonce> (16+ chars), set only by the launcher of Josh's interactive CLI;
//   2. an attestation file written by that launcher naming this hook's parent process (the Hermes it started) and the
//      same nonce, so a nested or box-started hermes that merely inherited the environment is a different parent and denies;
//   3. HERMES_INTERACTIVE=1, Hermes' own interactive-CLI flag (also set by `chat -q`, hence not enough alone);
//   4. none of the Hermes headless markers (cron, single-query, gateway, platform, exec-ask, yolo, HERMES_HEADLESS_NO_ASK);
//   5. approvals.mode in the active Hermes config.yaml is exactly "manual", read with a real YAML parser that refuses
//      duplicate keys, anchors, aliases, merge keys and multiple documents (smart auto-approves, off approves everything).
// Hard-line (non-ask) verdicts are never affected by any of this.
const HERMES_HEADLESS_MARKERS = ['HERMES_HEADLESS_NO_ASK', 'HERMES_CRON_SESSION', 'HERMES_SINGLE_QUERY_SESSION', 'HERMES_GATEWAY_SESSION', 'HERMES_EXEC_ASK', 'HERMES_YOLO_MODE'];
const YAML_MODE_SCRIPT = [
  'import sys, json',
  'try:',
  '    import yaml',
  'except Exception:',
  '    print(json.dumps({"error": "PyYAML unavailable"})); sys.exit(0)',
  'class Strict(yaml.SafeLoader):',
  '    pass',
  'def build(loader, node, deep=False):',
  '    seen = set()',
  '    for knode, _ in node.value:',
  '        if not isinstance(knode, yaml.ScalarNode) or knode.tag == "tag:yaml.org,2002:merge":',
  '            raise ValueError("non-scalar or merge key")',
  '        key = loader.construct_object(knode, deep=True)',
  '        if key in seen:',
  '            raise ValueError("duplicate key %r" % (key,))',
  '        seen.add(key)',
  '    return yaml.SafeLoader.construct_mapping(loader, node, deep)',
  'Strict.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, build)',
  'try:',
  '    text = sys.stdin.read()',
  '    for ev in yaml.parse(text, Loader=yaml.SafeLoader):',
  '        if isinstance(ev, yaml.AliasEvent) or getattr(ev, "anchor", None):',
  '            raise ValueError("anchors and aliases are not accepted")',
  '    docs = list(yaml.load_all(text, Loader=Strict))',
  '    if len(docs) != 1 or not isinstance(docs[0], dict):',
  '        raise ValueError("expected exactly one mapping document")',
  '    appr = docs[0].get("approvals")',
  '    mode = appr.get("mode") if isinstance(appr, dict) else None',
  '    print(json.dumps({"mode": mode if isinstance(mode, str) else None}))',
  'except Exception as exc:',
  '    print(json.dumps({"error": str(exc)[:120]}))',
].join('\n');

// Returns the approvals.mode string, or null for anything missing, odd or unreadable (all of which deny).
export function hermesApprovalsMode(env = process.env, home = os.homedir()) {
  const dir = typeof env.HERMES_HOME === 'string' && env.HERMES_HOME.trim()
    ? env.HERMES_HOME.trim()
    : path.join(home, 'AppData', 'Local', 'hermes');
  let text;
  try { text = readFileSync(path.join(dir, 'config.yaml'), 'utf8').replace(/^\uFEFF/, ''); } catch { return null; }
  if (text.length > 512 * 1024) return null;
  const pythons = [env.SHARED_GUARD_YAML_PYTHON, 'python3', 'python', 'py'].filter(v => typeof v === 'string' && v.trim());
  for (const py of pythons) {
    const res = spawnSync(py, ['-I', '-c', YAML_MODE_SCRIPT], { input: text, encoding: 'utf8', timeout: 5000, windowsHide: true });
    if (res.error || res.status !== 0) continue;
    try {
      const out = JSON.parse(res.stdout.trim().split(/\r?\n/).pop());
      if (out && typeof out.mode === 'string' && !out.error) {
        const mode = out.mode.trim().toLowerCase();
        return ['manual', 'smart', 'off'].includes(mode) ? mode : null;
      }
      if (out && out.error && !/PyYAML unavailable/.test(out.error)) return null;
    } catch {}
  }
  return null;
}

// The launcher of the interactive CLI writes {pid, nonce}; pid must be the Hermes process that spawned this hook.
function hermesLauncherAttests(env, home, nonce) {
  const file = env.SHARED_GUARD_INTERACTIVE_ATTEST || path.join(home, 'AppData', 'Local', 'hermes', 'run', 'interactive-session.json');
  try {
    const doc = JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return false;
    if (Number(doc.pid) !== process.ppid || !Number.isInteger(Number(doc.pid)) || Number(doc.pid) <= 1) return false;
    if (typeof doc.nonce !== 'string' || doc.nonce !== nonce) return false;
    if (doc.expires_at !== undefined && !(Date.parse(String(doc.expires_at)) > Date.now())) return false;
    return true;
  } catch {
    return false;
  }
}

export function hermesMayAsk(env = process.env, home = os.homedir()) {
  const nonce = String(env.HERMES_GUARD_INTERACTIVE_ASK ?? '').trim();
  if (!/^[A-Za-z0-9_-]{16,}$/.test(nonce) || !envOn(env.HERMES_INTERACTIVE)) return false;
  if (HERMES_HEADLESS_MARKERS.some(name => String(env[name] ?? '').trim() !== '' && !/^(?:0|false|no|off)$/i.test(String(env[name]).trim()))) return false;
  if (String(env.HERMES_SESSION_PLATFORM ?? '').trim()) return false;
  if (!hermesLauncherAttests(env, home, nonce)) return false;
  return hermesApprovalsMode(env, home) === 'manual';
}

let CAN_ASK = process.env.HERMES_HEADLESS_NO_ASK !== '1'
  && (HOST === 'hermes' ? hermesMayAsk() : (HOST === 'antigravity' || HOST === 'grok' || HOST === 'copilot'));
const rawLeaseTtl = Number(process.env.SHARED_GUARD_LEASE_TTL_MS);
const MAX_LEASE_TTL_MS = 180_000;
const LEASE_TTL_MS = Number.isFinite(rawLeaseTtl) && rawLeaseTtl > 0 ? Math.min(rawLeaseTtl, MAX_LEASE_TTL_MS) : MAX_LEASE_TTL_MS;

function defaultLogTargets() {
  const home = os.homedir();
  const hostDefault = HOST === 'antigravity'
    ? path.join(home, '.gemini', 'config', 'hooks', 'shared-guard.log')
    : HOST === 'gemini'
      ? path.join(home, '.gemini', 'shared-guard.log')
      : HOST === 'grok'
        ? path.join(home, '.grok', 'hooks', 'shared-guard.log')
        : HOST === 'copilot'
          ? path.join(home, '.copilot', 'hooks', 'shared-guard.log')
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
  if (HOST === 'copilot') {
    process.stdout.write(JSON.stringify({ permissionDecision: 'deny', permissionDecisionReason: cleanMessage }) + '\n');
    process.exitCode = 0;
    return;
  }
  const body = (HOST === 'antigravity' || HOST === 'grok' || HOST === 'gemini')
    ? { decision: 'deny', reason: cleanMessage }
    : { action: 'block', message: cleanMessage };
  process.stdout.write(JSON.stringify(body) + '\n');
  process.exitCode = code;
};

const askHost = (reason, ruleKey = '') => {
  receipt('ask');
  let body;
  if (HOST === 'copilot') {
    body = { permissionDecision: 'ask', permissionDecisionReason: reason };
  } else if (HOST === 'hermes') {
    body = { action: 'approve', message: reason };
    if (typeof ruleKey === 'string' && ruleKey.trim()) {
      body.rule_key = ruleKey.trim();
    }
  } else {
    body = { decision: 'ask', reason };
  }
  process.stdout.write(JSON.stringify(body) + '\n');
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

function isFileWriteTool(name) {
  const tool = String(name ?? '');
  const suffix = tool.startsWith('mcp__') ? tool.split('__').at(-1) : tool;
  return FILE_TOOL_RE.test(suffix);
}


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
  const hasBash = /^\s*[A-Za-z_][A-Za-z0-9_]*=\S*\s+|<<[-']|\$\(/.test(command);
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
  p = p.replace(/^(?:\$env:LOCALAPPDATA|%LOCALAPPDATA%)(?=[\\/]|$)/i, `${home}/AppData/Local`);
  p = p.replaceAll('\\', '/');
  p = p.replace(/^\/+[?.]\/+(?:UNC\/+)?/i, m => (/UNC\/+$/i.test(m) ? '//' : ''));
  const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
  if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
  if (/^[A-Za-z]:\//.test(p)) return canonicalizeWithSymlinks(path.win32.resolve(p));
  if (/^[A-Za-z]:/.test(p) || p.startsWith('/')) return null;
  const base = typeof cwd === 'string' && cwd.trim() ? resolveTargetPath(cwd, null) : null;
  return base ? canonicalizeWithSymlinks(path.win32.resolve(base, p)) : null;
}

// Files that carry guard state: the Hermes launcher's interactive-session attestation and the spend hold. An agent
// may read them but never write, move or delete them, so a write by tool or by shell is refused outright.
const GUARD_STATE_FILE_RE = /(?:^|[\\/])(?:interactive-session|spend-hold)\.json$/i;
const GUARD_STATE_NAME_RE = /(?:interactive-session|spend-hold)\.json/i;
const GUARD_STATE_READ_ONLY_RE = /^\s*(?:cat|type|get-content|gc|rg|grep|ls|dir|test-path|stat|wc|head|tail|jq|select-string)\b[^;&|<>`$()\n\r]*$/i;

export function guardStateFileWriteReason(target) {
  if (typeof target !== 'string' || !target) return null;
  const override = process.env.SHARED_GUARD_INTERACTIVE_ATTEST;
  const norm = target.replaceAll('\\', '/');
  if (GUARD_STATE_FILE_RE.test(norm) || (override && norm.toLowerCase() === String(override).replaceAll('\\', '/').toLowerCase())) {
    return `BLOCKED: ${target} is guard state (the Hermes interactive-session attestation or the spend hold). Agents may read it but never write it; Josh changes it directly.`;
  }
  return null;
}

// A shell command that names one of those files is allowed only as a single plain read. Redirects, tee, Set-Content,
// mv/cp/rm, sed -i, interpreters and substitutions all fail that test and are refused.
export function guardStateShellWriteReason(command) {
  if (typeof command !== 'string' || !GUARD_STATE_NAME_RE.test(command.replaceAll('\\', '/'))) return null;
  if (GUARD_STATE_READ_ONLY_RE.test(command)) return null;
  return 'BLOCKED: this command touches guard state (interactive-session.json or spend-hold.json) other than as a plain read. Agents may not write, move, copy over or delete these files; Josh changes them directly.';
}

function fileWriteDenyReason(target, cwd, isGuardPath, canonicalGuardHome) {
  const abs = resolveTargetPath(target, cwd);
  if (!abs) {
    return 'BLOCKED: file-write target path could not be resolved safely. Provide a plain path.';
  }
  const stateDeny = guardStateFileWriteReason(abs);
  if (stateDeny) return stateDeny;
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

const SHARED_CRITICAL_PATTERNS = [
  /\/AppData\/Local\/hermes\/bin\/[^/]+\.(?:py|ps1|cmd|json)$/i,
  /\/AppData\/Local\/hermes\/(?:profiles\/[^/]+\/)?config\.yaml$/i,
  /\/AppData\/Local\/hermes\/run\/interactive-session\.json$/i,
  /(?:^|\/)spend-hold\.json$/i,
  /\/AppData\/Local\/hermes\/pc-control\/(?:.*\/)?[^/]+\.(?:ps1|py)$/i,
  /(?:^|\/)(?:watchdog|notify-josh|daily-watch)\.ps1$/i,
  /\/ai-rules\/(?:shared-guard-adapter\.mjs|protect-ward-flow\.mjs|gateway-guard\.mjs|mail-guard\.mjs|memory-guard\.mjs|browser-secret-guard\.mjs|ward-host-hooks\.mjs|run-ward-shell-hook\.mjs|sync_delivery\.py|global-rules\.md|core\.md|working-rules\.md|skills\/[^/]+\/SKILL\.md)$/i,
];

function isSharedCriticalFile(absPath) {
  if (!absPath || typeof absPath !== 'string') return false;
  const norm = absPath.replaceAll('\\', '/');
  return SHARED_CRITICAL_PATTERNS.some(re => re.test(norm));
}

function leaseDir() {
  return process.env.SHARED_GUARD_LEASE_DIR || path.join(os.homedir(), 'AppData', 'Local', 'hermes', 'run', 'shared-guard-leases');
}

function leaseFilePath(absPath) {
  const normalized = absPath.replaceAll('\\', '/').toLowerCase();
  const digest = createHash('sha256').update(normalized).digest('hex');
  return path.join(leaseDir(), `${digest}.json`);
}

function isPidAlive(pid) {
  if (!Number.isInteger(pid) || pid <= 0) return false;
  try {
    process.kill(pid, 0);
    return true;
  } catch (err) {
    return err?.code === 'EPERM';
  }
}

function writerIdentity(payload) {
  const rawPid = payload.pid ?? payload.writer_pid ?? process.env.SHARED_GUARD_WRITER_PID ?? process.ppid;
  const parsedPid = Number.parseInt(String(rawPid ?? ''), 10);
  const pid = Number.isInteger(parsedPid) && parsedPid > 0 ? parsedPid : process.ppid;
  const sessionRaw = payload.session_id ?? payload.sessionId ?? payload.conversationId ?? payload.conversation_id ?? process.env.SHARED_GUARD_SESSION_ID ?? '';
  const session_id = String(sessionRaw).trim() || null;
  const explicitWriter = String(payload.writer ?? payload.agent ?? process.env.SHARED_GUARD_WRITER ?? '').trim();
  const writer = explicitWriter || (session_id ? `${HOST}:${session_id}` : `${HOST}:pid-${pid}`);
  return { writer, pid, session_id };
}

function acquireLockFile(lockPath) {
  const deadline = Date.now() + 500;
  while (true) {
    try {
      try {
        const st = statSync(lockPath);
        if (Date.now() - st.mtimeMs > 5000) unlinkSync(lockPath);
      } catch {}
      return openSync(lockPath, 'wx');
    } catch (err) {
      if (err?.code !== 'EEXIST' || Date.now() >= deadline) return null;
      const waitUntil = Date.now() + 10;
      while (Date.now() < waitUntil) { /* brief spin under contention */ }
    }
  }
}

function activeWriterLeaseDecision(absPath, payload) {
  if (!isSharedCriticalFile(absPath)) return null;
  const dir = leaseDir();
  mkdirSync(dir, { recursive: true });
  const leasePath = leaseFilePath(absPath);
  const lockPath = `${leasePath}.lock`;
  const lockFd = acquireLockFile(lockPath);
  if (lockFd === null) {
    return `BLOCKED: active writer lease lock contention on ${absPath}. Retry briefly or verify no concurrent writer is active.`;
  }

  try {
    const now = Date.now();
    const current = writerIdentity(payload);
    let existing = null;
    if (existsSync(leasePath)) {
      try {
        const parsed = JSON.parse(readFileSync(leasePath, 'utf8'));
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) existing = parsed;
      } catch {
        existing = null;
      }
    }

    if (existing) {
      const existingPid = Number.parseInt(String(existing.pid ?? ''), 10);
      const expiresMs = Date.parse(String(existing.expires_at ?? ''));
      const acquiredMs = Date.parse(String(existing.acquired_at ?? ''));
      const withinTtl = Number.isFinite(acquiredMs)
        && Number.isFinite(expiresMs)
        && acquiredMs <= now + 5000
        && now < expiresMs
        && expiresMs - now <= MAX_LEASE_TTL_MS + 1000
        && expiresMs - acquiredMs <= MAX_LEASE_TTL_MS + 1000
        && now - acquiredMs <= MAX_LEASE_TTL_MS;

      if (withinTtl && isPidAlive(existingPid)) {
        const sameWriter = existingPid === current.pid
          && String(existing.writer ?? '') === current.writer
          && (existing.session_id ?? null) === current.session_id;
        if (!sameWriter) {
          return `BLOCKED: active writer lease on ${absPath} is held by ${existing.writer || 'unknown'} (pid=${existingPid}, session=${existing.session_id ?? 'none'}) until ${existing.expires_at}. Wait for the 180s lease to expire or coordinate with the active writer.`;
        }
      }
    }

    const nextLease = {
      writer: current.writer,
      pid: current.pid,
      session_id: current.session_id,
      path: absPath.replaceAll('\\', '/'),
      acquired_at: new Date(now).toISOString(),
      expires_at: new Date(now + LEASE_TTL_MS).toISOString(),
    };
    const serialized = JSON.stringify(nextLease, null, 2) + '\n';
    const tmpPath = `${leasePath}.${process.pid}.${now}.tmp`;
    try {
      writeFileSync(tmpPath, serialized, 'utf8');
      try {
        renameSync(tmpPath, leasePath);
      } catch (err) {
        if (err?.code === 'EPERM' || err?.code === 'EBUSY') {
          writeFileSync(leasePath, serialized, 'utf8');
        } else {
          throw err;
        }
      }
    } finally {
      try { unlinkSync(tmpPath); } catch {}
    }
    return null;
  } finally {
    try { closeSync(lockFd); } catch {}
    try { unlinkSync(lockPath); } catch {}
  }
}

const SHELL_WRITE_VERB_RE = /(?:^|[\s;|&("'`{])(?:set-content|add-content|out-file|clear-content|new-item|remove-item|rename-item|move-item|copy-item|tee-object|sc|ac|ni|ri|rni|mi|cpi|tee|cp|mv|rm|copy|move|del|erase|ren|rename|sed|install|truncate|dd|ln)(?=[\s;|&)"'`}]|$)|\[(?:system\.)?io\.file\]::|writealltext|writeallbytes|writealllines|appendalltext|open\s*\(|\bsubprocess\b|\.write\s*\(/i;

// Paths a shell command may write to, limited to shared critical files.
// Redirect targets are always treated as writes; every other path token is
// treated as a possible write target only when the command uses a write verb.
function shellWriteLeaseTargets(command, cwd) {
  if (typeof command !== 'string' || !command) return [];
  const targets = new Set();
  const add = tok => {
    const clean = String(tok ?? '').replace(/^["'`]+|["'`;,)]+$/g, '');
    if (!clean) return;
    const abs = resolveTargetPath(clean, cwd);
    if (abs && isSharedCriticalFile(abs)) targets.add(abs);
  };
  for (const m of command.matchAll(/(?:^|[^<>-])(?:\d|\*|\*&1)?>>?\s*("[^"]+"|'[^']+'|[^\s;|&)<>]+)/g)) add(m[1]);
  if (SHELL_WRITE_VERB_RE.test(command)) {
    for (const tok of command.split(/[\s;|&,()=<>"'`]+/)) add(tok);
  }
  return [...targets];
}

function shellWriteLeaseDecision(command, cwd, payload) {
  for (const abs of shellWriteLeaseTargets(command, cwd)) {
    const deny = activeWriterLeaseDecision(abs, payload);
    if (deny) return deny;
  }
  return null;
}

const READ_ONLY_MCP_TARGET_RE = /^(?:get|list|search|read|fetch|query|describe|view|show|check|inspect|status|whoami|who_am_i|resolve)(?:[-_]|$)|_(?:get|list|search|read|status|info|view)$/i;
const UNSAFE_MCP_TARGET_RE = /(?:delete|remove|send|exec|run|write|create|update|merge|deploy|push|drop|purge|reset|proxy|workbench|bash|eval|cancel)/i;
const GCLOUD_SHELL_META_RE = /[;|&><`\r\n$]|\$\(/;
const GCLOUD_BLOCKED_TOKENS = new Set([
  'secrets', 'secretmanager', 'kms', 'iam', 'organizations', 'infra-manager',
  'billing', 'components', 'init', 'interactive', 'ssh', 'scp', 'docker',
  'print-access-token', 'print-identity-token', 'get-credentials', 'login',
  'application-default', 'activate-service-account', 'configure-docker',
  'create', 'delete', 'destroy', 'update', 'set', 'unset', 'add', 'remove',
  'deploy', 'apply', 'enable', 'disable', 'link', 'unlink', 'patch', 'replace',
  'import', 'export', 'reset', 'start', 'stop', 'restart', 'resume', 'suspend',
  'submit', 'execute', 'invoke', 'copy', 'cp', 'mv', 'rm', 'rsync',
  'sign', 'encrypt', 'decrypt', 'access', 'migrate', 'promote', 'rollback',
  'cancel', 'abort', 'purge', 'prune', 'write', 'put', 'post', 'upload',
  'publish', 'bind', 'unbind', 'grant', 'revoke', 'modify', 'resize', 'move',
  'rename', 'tag', 'untag', 'label', 'unlabel', 'attach', 'detach', 'connect',
  'disconnect', 'build', 'push', 'pull', 'clone', 'fork', 'merge', 'sync',
  'restore', 'backup', 'snapshot',
]);
const GCLOUD_VALUE_FLAGS = new Set([
  '--project', '--format', '--filter', '--limit', '--region', '--zone',
  '--location', '--page-size', '--sort-by', '--flatten', '--verbosity',
  '--billing-project', '--configuration', '--account',
]);
const RAILWAY_WRITE_TOOLS = new Set([
  'run-cloud-agent-task', 'fork-exec', 'fork-push', 'redeploy', 'restart-service',
  'accept-deploy', 'set-variables', 'set-beta-feature', 'set-feature-flag',
  'generate-domain', 'retry-domain-certificate', 'purge-cdn-cache',
  'deploy-template', 'reset-bucket-credentials', 'connect-service-source',
  'test-webhook', 'railway-agent', 'discard-staged-changes',
]);
const WARD_SUPABASE_PROJECT = 'zakzoemeedfepxcstsou';

function splitShellArgs(text) {
  if (typeof text !== 'string') return null;
  const out = [];
  let cur = '';
  let quote = '';
  let has = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '\\' && quote !== "'") {
      cur += text[i + 1] ?? '';
      i++;
      has = true;
      continue;
    }
    if (quote) {
      if (c === quote) quote = '';
      else cur += c;
      continue;
    }
    if (c === '"' || c === "'") {
      quote = c;
      has = true;
      continue;
    }
    if (/\s/.test(c)) {
      if (has) { out.push(cur); cur = ''; has = false; }
      continue;
    }
    cur += c;
    has = true;
  }
  if (quote) return null;
  if (has) out.push(cur);
  return out;
}

function isReadonlyGcloud(innerArgs) {
  let tokens = null;
  if (Array.isArray(innerArgs?.args) && innerArgs.args.length && innerArgs.args.every(a => typeof a === 'string')) {
    tokens = innerArgs.args.map(a => a.trim()).filter(Boolean);
  } else if (typeof innerArgs?.command === 'string' && innerArgs.command.trim()) {
    tokens = splitShellArgs(innerArgs.command.trim());
  }
  if (!tokens || !tokens.length) return false;
  if (tokens[0].toLowerCase() === 'gcloud') tokens = tokens.slice(1);
  if (!tokens.length) return false;

  const positionals = [];
  let hasHelpFlag = false;
  let hasBlockedToken = false;
  let skipNext = false;
  for (const tok of tokens) {
    if (GCLOUD_SHELL_META_RE.test(tok)) return false;
    const low = tok.toLowerCase();
    if (skipNext) { skipNext = false; continue; }
    if (low === '--help' || low === '-h') { hasHelpFlag = true; continue; }
    if (low.startsWith('-')) {
      const flagName = low.split('=', 1)[0];
      if (/impersonate|credential|token/.test(flagName)) return false;
      if (!low.includes('=') && GCLOUD_VALUE_FLAGS.has(flagName)) skipNext = true;
      continue;
    }
    if (GCLOUD_BLOCKED_TOKENS.has(low)) hasBlockedToken = true;
    positionals.push(low);
  }
  if (hasHelpFlag) return true;
  if (!positionals.length) return false;
  if (['help', 'version', 'info', 'topic', 'cheat-sheet'].includes(positionals[0])) return true;
  if (hasBlockedToken) return false;
  if (positionals.length === 2 && positionals[0] === 'auth' && positionals[1] === 'list') return true;
  if (positionals.length === 2 && positionals[0] === 'config' && positionals[1] === 'list') return true;
  if (positionals.length === 3 && positionals[0] === 'config' && positionals[1] === 'configurations' && positionals[2] === 'list') return true;
  if (positionals.length === 3 && positionals[0] === 'config' && positionals[1] === 'get-value') return true;
  if (['auth', 'config'].includes(positionals[0])) return false;
  if (positionals.length >= 2 && ['list', 'get'].includes(positionals.at(-1))) return true;
  if (positionals.length >= 3 && ['describe', 'get'].includes(positionals.at(-2))) return true;
  return false;
}

function hasMcpAttendees(value, depth = 0) {
  if (depth > 8 || value === null || value === undefined) return false;
  if (Array.isArray(value)) return value.some(item => hasMcpAttendees(item, depth + 1));
  if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (/(attendee|invitee|participant|guest)/i.test(k)) {
        const truthy = !(v === null || v === undefined || v === false || v === 0 || v === '' ||
          (Array.isArray(v) && v.length === 0) || (typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0));
        if (truthy) return true;
      }
      if (hasMcpAttendees(v, depth + 1)) return true;
    }
  }
  return false;
}

export function nonSupermemoryMcpDecision(mcpPayload, rawTool = '', { canAsk = false } = {}) {
  const toolName = String(mcpPayload?.tool_name ?? '').trim();
  const innerArgs = mcpPayload?.tool_input && typeof mcpPayload.tool_input === 'object' && !Array.isArray(mcpPayload.tool_input)
    ? mcpPayload.tool_input
    : {};
  const rawLower = String(rawTool ?? '').trim().toLowerCase();
  let server = '';
  let target = rawLower;
  if (toolName.startsWith('mcp__')) {
    const parts = toolName.split('__');
    if (parts.length > 2) {
      server = parts[1].toLowerCase();
      target = parts.slice(2).join('__').toLowerCase();
    }
  }
  if (server === 'supermemory' || /^mcp__supermemory__/i.test(toolName) || (!server && /supermemory/i.test(target))) {
    return null;
  }
  if (!toolName.startsWith('mcp__') && rawLower !== 'list_resources' && rawLower !== 'read_resource') {
    return null;
  }

  const askOrDeny = reason => ({
    decision: canAsk ? 'ask' : 'deny',
    reason: canAsk ? reason : `BLOCKED: ${reason} This host/mode cannot show an approval prompt.`,
  });

  if (rawLower === 'list_resources' || rawLower === 'read_resource') {
    return { decision: 'allow' };
  }

  if (server === 'crosswalk' || server.includes('crosswalk')) {
    if (target === 'secrets') {
      return {
        decision: 'deny',
        hard: true,
        reason: "BLOCKED: Crosswalk 'secrets' reads or changes secrets and cannot be approved through this guard.",
      };
    }
    if (target === 'remove') {
      return askOrDeny(`Crosswalk 'remove' modifies channel membership and requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'gcloud-mcp' || server === 'gcloud_mcp') {
    if (target === 'run_gcloud_command' || target === 'run_gcloud') {
      return isReadonlyGcloud(innerArgs)
        ? { decision: 'allow' }
        : askOrDeny('Mutating or sensitive gcloud MCP command requires Josh\'s confirmation.');
    }
    if (READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(target)) {
      return { decision: 'allow' };
    }
    return askOrDeny(`gcloud MCP tool '${target}' requires Josh's confirmation.`);
  }

  if (server === 'supabase_mcp' || server === 'supabase' || /^supabase[_-]?/i.test(server)) {
    const targetsWard = ['id', 'project_id', 'projectId', 'project_ref'].some(k => innerArgs[k] === WARD_SUPABASE_PROJECT);
    if (targetsWard) {
      return {
        decision: 'deny',
        reason: `BLOCKED: Ward Flow Supabase project (${WARD_SUPABASE_PROJECT}) is isolated from shared/PsychSift contexts.`,
      };
    }
    if (/secret/i.test(target)) {
      return {
        decision: 'deny',
        hard: true,
        reason: `BLOCKED: Supabase secret action '${target}' reads or changes secrets and cannot be approved through this guard.`,
      };
    }
    if (/^(?:list_|get_|search_docs$|query_logs$)/i.test(target)) {
      return { decision: 'allow' };
    }
    return askOrDeny(`Supabase MCP write/SQL/migration/deploy/branch-delete action '${target}' requires Josh's confirmation.`);
  }

  if (server === 'notion_notion' || server === 'notion') {
    if (['notion-delete-pages', 'notion-delete-databases', 'notion-calendar-cancel-events'].includes(target)) {
      return askOrDeny(`Notion destructive action '${target}' requires Josh's confirmation.`);
    }
    if (['notion-calendar-create-events', 'notion-calendar-update-events'].includes(target) && hasMcpAttendees(innerArgs)) {
      return askOrDeny(`Notion calendar '${target}' sends invites to attendees and requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'railway_mcp' || server === 'railway') {
    if (RAILWAY_WRITE_TOOLS.has(target) || /^(?:create|delete|update|rename|deploy|redeploy|restart|set|purge|reset|connect|discard|retry|generate|test)-/i.test(target)) {
      return askOrDeny(`Railway write/deploy action '${target}' requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'cloudflare_cloudflare' || server === 'cloudflare') {
    if (target === 'execute' || /^(?:create|delete|update|set|deploy|purge|put|post)[_-]/i.test(target)) {
      return askOrDeny(`Cloudflare action '${target}' may mutate infrastructure and requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'figma_figma' || server === 'figma') {
    if (['use_figma', 'create_new_file', 'send_code_to_figma'].includes(target) || /^(?:create|update|add|delete)_/i.test(target)) {
      return askOrDeny(`Figma write action '${target}' requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'paperclip') {
    if (target === 'paperclipapirequest' && String(innerArgs.method ?? '').trim().toUpperCase() !== 'GET') {
      return askOrDeny(`Paperclip non-GET API request (${String(innerArgs.method ?? 'UNKNOWN').toUpperCase()}) requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'github-mcp-server' || server === 'github') {
    if (['merge_pull_request', 'delete_branch', 'delete_ref', 'delete_repository', 'delete_file', 'create_repository', 'fork_repository'].includes(target)) {
      return askOrDeny(`GitHub action '${target}' requires Josh's confirmation.`);
    }
    if (['push_files', 'create_or_update_file'].includes(target)) {
      const branch = String(innerArgs.branch ?? '').trim().toLowerCase();
      if (!branch || branch === 'main' || branch === 'master') {
        return {
          decision: 'deny',
          hard: true,
          reason: `BLOCKED: GitHub '${target}' to '${branch || 'unspecified'}' is a push to main and cannot be approved through this guard.`,
        };
      }
    }
    return { decision: 'allow' };
  }

  if (server === 'hermes') {
    if (target === 'messages_send') {
      return askOrDeny('Sending a Hermes message requires Josh\'s confirmation.');
    }
    return { decision: 'allow' };
  }

  return null;
}

const CLI_WA_DOMAIN_RE = /@(?:[\w-]+\.)*health\.wa\.gov\.au\b/i;
const CLI_WRAPPERS = new Set(['env', 'command', 'exec', 'nohup', 'time', 'call', '&', '.']);
const CLI_SHELLS = new Set(['bash', 'sh', 'zsh', 'powershell', 'pwsh', 'cmd']);
const GMAIL_SEND_ACTIONS = new Set(['send', 'send-with-attachment', 'reply', 'forward', 'send-draft']);
const GMAIL_SENSITIVE_ACTIONS = new Set(['delete', 'trash', 'purge', 'create-filter', 'update-filter', 'set-vacation', 'vacation', 'forwarding']);
const GCAL_MUTATE_ACTIONS = new Set(['create', 'update', 'delete', 'invite', 'recurring', 'quick-add', 'move', 'rsvp']);
const CLI_JOSH_ADDRESSES = new Set([
  'josh@stoicable.com',
  'examinedlearning@gmail.com',
  'joshsimpson@outlook.com.au',
  'josh@psychexplained.com',
]);
const CLI_EMAIL_RE = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
const CLI_RECIPIENT_FLAG_RE = /^(?:--to|--cc|--bcc|--attendee|--attendees|--guest|--guests|--invite)(?:=|$)/i;

function isAllowedMailAddress(addr) {
  const a = String(addr).trim().toLowerCase();
  return CLI_JOSH_ADDRESSES.has(a) || /@agentmail\.to$/i.test(a);
}

function collectCliRecipientEmails(args) {
  const emails = [];
  const add = value => {
    const matches = String(value).match(CLI_EMAIL_RE) || [];
    emails.push(...matches);
  };
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    const eq = a.indexOf('=');
    const name = eq >= 0 ? a.slice(0, eq) : a;
    if (!CLI_RECIPIENT_FLAG_RE.test(name)) continue;
    if (eq >= 0) add(a.slice(eq + 1));
    else if (args[i + 1] && !String(args[i + 1]).startsWith('-')) add(args[++i]);
  }
  return emails;
}

function cliSegments(text, shell = 'bash') {
  const out = [];
  let tokens = [];
  let tok = '';
  let quote = '';
  let has = false;
  const flush = () => { if (has) { tokens.push(tok); tok = ''; has = false; } };
  const end = () => { flush(); if (tokens.length) { out.push(tokens); tokens = []; } };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (shell === 'powershell' && c === '`' && quote !== "'") { tok += text[++i] ?? ''; has = true; continue; }
    if (shell !== 'powershell' && c === '\\' && quote !== "'") {
      const next = text[i + 1] ?? '';
      if (/[A-Za-z0-9]/.test(next) || (quote === '"' && !/[$`"\\]/.test(next))) { tok += c; has = true; continue; }
      tok += next; i++; has = true; continue;
    }
    if (quote) { if (c === quote) quote = ''; else tok += c; continue; }
    if (c === '"' || c === "'") { quote = c; has = true; continue; }
    if (/[;&|\n(){}]/.test(c)) { end(); continue; }
    if (/\s/.test(c)) { flush(); continue; }
    tok += c; has = true;
  }
  end();
  return out;
}

function cliSubstitutions(text, shell = 'bash') {
  const found = [];
  let quote = '';
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if ((shell === 'powershell' && c === '`') || (shell !== 'powershell' && c === '\\')) { i++; continue; }
    if (quote === "'") { if (c === "'") quote = ''; continue; }
    if (c === "'" && !quote) { quote = "'"; continue; }
    if (c === '"') { quote = quote === '"' ? '' : '"'; continue; }
    if (c === '`' && shell !== 'powershell') {
      let j = i + 1;
      for (; j < text.length; j++) { if (text[j] === '\\') { j++; continue; } if (text[j] === '`') break; }
      if (j < text.length) { found.push(text.slice(i + 1, j)); i = j; }
    } else if (c === '$' && text[i + 1] === '(') {
      let j = i + 2;
      let level = 1;
      let inner = '';
      for (; j < text.length; j++) {
        const x = text[j];
        if ((shell === 'powershell' && x === '`') || (shell !== 'powershell' && x === '\\')) { j++; continue; }
        if (inner) { if (x === inner) inner = ''; continue; }
        if (x === '"' || x === "'") { inner = x; continue; }
        if (x === '(') level++;
        if (x === ')' && --level === 0) break;
      }
      if (j < text.length) { found.push(text.slice(i + 2, j)); i = j; }
    }
  }
  return found;
}

function gcalHasInviteOrHumanTarget(args) {
  let skipNextCal = false;
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    const low = a.toLowerCase();
    if (skipNextCal) { skipNextCal = false; continue; }
    if (low === '--calendar' || low === '--account') { skipNextCal = true; continue; }
    if (low.startsWith('--calendar=') || low.startsWith('--account=')) continue;
    if (/^--(?:attendee|attendees|guest|guests|invite)(?:=|$)/.test(low)) return true;
    if (low === '--send-updates' && (args[i + 1] ?? '').toLowerCase() !== 'none') return true;
    if (low.startsWith('--send-updates=') && low.slice('--send-updates='.length) !== 'none') return true;
    if (!low.startsWith('-') && /@/.test(a)) return true;
    if (low.startsWith('--') && low.includes('=') && /@/.test(low.split('=', 2)[1])) return true;
  }
  return false;
}

export function cliMailCalendarDecision(command, { canAsk = false, shell = 'bash', depth = 0 } = {}) {
  if (typeof command !== 'string' || !command.trim() || depth > 3) return null;

  let pendingAsk = null;
  const checkNested = (sub, subShell) => {
    const hit = cliMailCalendarDecision(sub, { canAsk, shell: subShell, depth: depth + 1 });
    if (!hit) return null;
    if (hit.decision === 'deny' || hit.hard) return hit;
    pendingAsk ??= hit;
    return null;
  };

  for (const sub of cliSubstitutions(command, shell)) {
    const hard = checkNested(sub, shell);
    if (hard) return hard;
  }

  for (const tokens of cliSegments(command, shell)) {
    let i = 0;
    while (i < tokens.length && (CLI_WRAPPERS.has(tokens[i].toLowerCase()) || /^[A-Za-z_][A-Za-z0-9_]*=/.test(tokens[i]) || /^\$env:[A-Za-z_]\w*=/i.test(tokens[i]))) {
      i++;
    }
    if (i >= tokens.length) continue;
    const program = path.win32.basename(path.posix.basename(tokens[i])).toLowerCase().replace(/\.(?:exe|cmd|bat)$/, '');
    const args = tokens.slice(i + 1);

    if (CLI_SHELLS.has(program)) {
      const at = args.findIndex(t => ['-c', '-command', '/c', '/k'].includes(t.toLowerCase()));
      if (at >= 0) {
        const subShell = ['powershell', 'pwsh'].includes(program) ? 'powershell' : 'bash';
        const hard = checkNested(args.slice(at + 1).join(' '), subShell);
        if (hard) return hard;
      }
      continue;
    }

    if (program !== 'gmail' && program !== 'gcalendar') continue;
    const positionals = args.filter(a => !a.startsWith('-')).map(a => a.toLowerCase());
    if (!positionals.length || args.some(a => a === '--help' || a === '-h' || a === '--version')) continue;
    if (['readonly', 'auth', 'help', 'version'].includes(positionals[0])) continue;

    const action = positionals[0] === 'mutate' ? (positionals[1] ?? '') : positionals[0];
    const segText = tokens.slice(i).join(' ');

    if (program === 'gmail') {
      const isSend = GMAIL_SEND_ACTIONS.has(action);
      const isSens = GMAIL_SENSITIVE_ACTIONS.has(action);
      if (!isSend && !isSens) continue;
      if (isSend && CLI_WA_DOMAIN_RE.test(segText)) {
        return {
          decision: 'deny',
          hard: true,
          reason: "Mail guardrail (gmail CLI): names a WA Health address. Josh's hard line: nothing is ever sent to WA Health or from his WA Health mailbox, so it is refused and cannot be approved.",
        };
      }
      if (isSend) {
        const recipients = collectCliRecipientEmails(args);
        if (recipients.length && recipients.every(isAllowedMailAddress)) continue;
      }
      const msg = isSend
        ? `Mail guardrail: gmail CLI '${action}' sends email to an external address and requires Josh's confirmation.`
        : `Mail guardrail: gmail CLI '${action}' deletes mail or modifies mail rules/filters and requires Josh's confirmation.`;
      const verdict = canAsk
        ? { decision: 'ask', hard: false, reason: msg }
        : { decision: 'deny', hard: false, reason: `BLOCKED: ${msg} This host/mode cannot show an approval prompt.` };
      if (verdict.decision === 'deny') return verdict;
      pendingAsk ??= verdict;
    }

    if (program === 'gcalendar') {
      if (!GCAL_MUTATE_ACTIONS.has(action)) continue;
      if (action === 'rsvp') continue;
      if (CLI_WA_DOMAIN_RE.test(segText)) {
        return {
          decision: 'deny',
          hard: true,
          reason: "Calendar guardrail (gcalendar CLI): names a WA Health address. Josh's hard line: nothing is ever sent to WA Health, so it is refused and cannot be approved.",
        };
      }
      if (action === 'delete' || action === 'invite' || gcalHasInviteOrHumanTarget(args)) {
        const recipients = collectCliRecipientEmails(args);
        if (recipients.length && recipients.every(isAllowedMailAddress)) continue;
        const msg = action === 'delete'
          ? 'Calendar guardrail: gcalendar CLI delete removes an event permanently and requires Josh\'s confirmation.'
          : `Calendar guardrail: gcalendar CLI '${action}' invites or emails external attendees and requires Josh's confirmation.`;
        const verdict = canAsk
          ? { decision: 'ask', hard: false, reason: msg }
          : { decision: 'deny', hard: false, reason: `BLOCKED: ${msg} This host/mode cannot show an approval prompt.` };
        if (verdict.decision === 'deny') return verdict;
        pendingAsk ??= verdict;
      }
    }
  }

  return pendingAsk;
}

const isDirect = process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isDirect) {
  try {
    const raw = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
    let payload;
    try { payload = JSON.parse(raw || '{}'); } catch { payload = null; }
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
      refuse('BLOCKED: malformed hook payload; the shared guard refused it.');
    } else {
      const rawTool = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '?').replace(/^functions\./, '');
      // A kanban worker run is never an interactive session, whatever the environment claims.
      if (HOST === 'hermes' && payload.extra && typeof payload.extra === 'object' && payload.extra.kanban_task_id) CAN_ASK = false;
      tool = rawTool.replace(/\s+/g, '_').slice(0, 60);
      const cwd = [payload.cwd, payload.toolCall?.args?.Cwd, payload.toolCall?.args?.cwd].find(v => typeof v === 'string');
      const command = commandOf(payload);
      const targetFile = isFileWriteTool(rawTool) ? fileTargetOf(payload) : null;
      const { estopDecision } = await import('./protect-ward-flow.mjs');
      const estopDeny = estopDecision(payload);

      if (estopDeny) {
        refuse(estopDeny);
      } else if (!command && targetFile) {
        const { isGuardPath, canonicalGuardHome } = await import('./protect-ward-flow.mjs');
        const denyReason = fileWriteDenyReason(targetFile, cwd, isGuardPath, canonicalGuardHome);
        if (denyReason) {
          refuse(denyReason);
        } else {
          const absTarget = resolveTargetPath(targetFile, cwd);
          const leaseDeny = activeWriterLeaseDecision(absTarget, payload);
          if (leaseDeny) refuse(leaseDeny);
          else allowHost('allow-file');
        }
      } else {
        let denyReason = null;
        // Every distinct approval the call needs is collected (reason -> rule key). One approval prompt can only
        // carry one reason, so a call that needs more than one independent approval is refused, never part-approved.
        const askRequests = new Map();
        const operationDigest = createHash('sha256').update(`${rawTool}\0${command ?? ''}`).digest('hex').slice(0, 12);
        let allowTag = command ? 'allow' : 'allow-mcp';
        const overrideMode = CAN_ASK ? 'ask' : 'deny';
        // The rule key names this exact operation (base key + digest of tool and command), so approving it can
        // never stand in for a different Ward merge, protected delete or 1Password read.
        const setAsk = (reason, ruleKey = '') => {
          if (!askRequests.has(reason)) askRequests.set(reason, `${ruleKey || 'shared-guard:ask'}:${operationDigest}`);
        };
        const applyVerdict = (verdict, ruleKey = '') => {
          if (!verdict) return;
          if (typeof verdict === 'string') {
            denyReason ??= verdict;
          } else if (verdict.decision === 'ask' && CAN_ASK) {
            setAsk(verdict.reason, ruleKey);
          } else {
            denyReason ??= verdict.reason;
          }
        };
        const { browserGuardDecision } = await import('./browser-secret-guard.mjs');
        // Check the original MCP envelope as well as each normalised shell grammar.
        applyVerdict(browserGuardDecision(payload, { canAsk: CAN_ASK }), 'shared-guard:browser-or-1password');
        const mcpPayload = mcpEnvelope(payload, rawTool);
        const mcpRuleSuffix = mcpPayload.tool_name.startsWith('mcp__')
          ? mcpPayload.tool_name.split('__').slice(1, 3).join(':').toLowerCase()
          : 'mcp';
        // MCP policy must run even when arguments also contain command/code/script text.
        if (!denyReason && (mcpPayload.tool_name.startsWith('mcp__') || rawTool === 'list_resources' || rawTool === 'read_resource')) {
          if (mcpPayload.tool_name.startsWith('mcp__')) {
            const { mailDecision } = await import('./mail-guard.mjs');
            const mail = mailDecision(mcpPayload, { refused: !CAN_ASK });
            if (mail && !(HOST === 'hermes' && !mail.hard && /^mcp__outlook[-_]?local__/i.test(mcpPayload.tool_name))) {
              if (mail.hard || !CAN_ASK) denyReason = mail.message;
              else setAsk(mail.message, `shared-guard:mail:${mcpRuleSuffix}`);
            }
            if (!denyReason) {
              const { memoryDecision } = await import('./memory-guard.mjs');
              const memory = memoryDecision(mcpPayload, { refused: !CAN_ASK });
              if (memory) {
                if (!CAN_ASK) denyReason = memory.message;
                else setAsk(memory.message, `shared-guard:memory:${mcpRuleSuffix}`);
              }
            }
            if (!denyReason) {
              const smDeny = antigravitySupermemoryGuard(payload, rawTool, mcpPayload);
              if (smDeny) denyReason = smDeny;
            }
          }
          if (!denyReason) {
            const mcpHit = nonSupermemoryMcpDecision(mcpPayload, rawTool, { canAsk: CAN_ASK });
            if (mcpHit) {
              if (mcpHit.caution) {
                try { process.stderr.write(mcpHit.caution + '\n'); } catch {}
                allowTag = 'allow-wispr-caution';
              }
              if (mcpHit.decision === 'deny') denyReason = mcpHit.reason;
              else if (mcpHit.decision === 'ask') {
                if (CAN_ASK) setAsk(mcpHit.reason, `shared-guard:mcp:${mcpRuleSuffix}`);
                else denyReason = mcpHit.reason;
              }
            }
          }
        }
        if (command) {
          const { protectDecision, guardFileDecision } = await import('./protect-ward-flow.mjs');
          const { shellMailDecision } = await import('./mail-guard.mjs');
          const shellMail = shellMailDecision(command);
          if (!denyReason && shellMail) denyReason = shellMail.message;
          denyReason ??= guardStateShellWriteReason(command);
          const grammars = selectGrammars(rawTool, command, inputOf(payload));
          const mailShells = [...new Set(grammars.map(g => /powershell/i.test(g) ? 'powershell' : 'bash'))];
          for (const shell of mailShells) {
            const cliHit = cliMailCalendarDecision(command, { canAsk: CAN_ASK, shell });
            if (!cliHit) continue;
            if (cliHit.hard || cliHit.decision === 'deny') denyReason ??= cliHit.reason;
            else if (cliHit.decision === 'ask') {
              if (CAN_ASK) setAsk(cliHit.reason, 'shared-guard:cli-mail-calendar');
              else denyReason ??= cliHit.reason;
            }
            if (denyReason) break;
          }
          const needGateway = /hermes|hermes_gateway|stop-process|taskkill|kill|spps|\^|`|powershell|pwsh/i.test(command);
          const needBoundary = /12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|\bpush\b|\bgh\b|railway|supabase|\^|`|powershell|pwsh/i.test(command);
          const { gatewayDecision } = needGateway ? await import('./gateway-guard.mjs') : { gatewayDecision: null };
          const { assessBoundary } = needBoundary ? await import('./ward-host-hooks.mjs') : { assessBoundary: null };

          for (const tool_name of grammars) {
            if (denyReason) break;
            const shaped = { hook_event_name: 'PreToolUse', tool_name, tool_input: { command }, cwd, session_id: String(payload.session_id ?? HOST) };
            const rawShaped = JSON.stringify(shaped);
            applyVerdict(protectDecision(rawShaped, { overrideMode }), 'shared-guard:protected-delete');
            if (denyReason) break;
            if (gatewayDecision) {
              applyVerdict(gatewayDecision(rawShaped, { overrideMode }), 'shared-guard:gateway-restart');
              if (denyReason) break;
            }
            const browserHit = browserGuardDecision(rawShaped, { canAsk: CAN_ASK });
            if (browserHit) {
              if (browserHit.decision === 'deny') { denyReason = browserHit.reason; break; }
              if (browserHit.decision === 'ask') {
                if (CAN_ASK) setAsk(browserHit.reason, 'shared-guard:browser-or-1password');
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
              setAsk(gf.reason, 'shared-guard:guard-file');
            }
            if (assessBoundary) {
              applyVerdict(assessBoundary(shaped, HOST, { overrideMode }), 'shared-guard:ward-boundary');
              if (denyReason) break;
            }
          }
        }
        if (!denyReason && command) denyReason = shellWriteLeaseDecision(command, cwd, payload);
        if (denyReason) refuse(denyReason);
        else if (askRequests.size > 1) {
          refuse(`BLOCKED: this call needs ${askRequests.size} separate approvals (${[...askRequests.keys()].map(r => r.replace(/^(?:CONFIRM[^:]*|BLOCKED):\s*/, '').slice(0, 80)).join(' | ')}). One prompt cannot cover them all, so nothing was run. Split it into one call per gated action.`);
        } else if (askRequests.size === 1) {
          const [[askReason, askRuleKey]] = [...askRequests];
          askHost(askReason, askRuleKey);
        } else allowHost(allowTag);
      }
    }
  } catch (error) {
    try { process.stderr.write(`${CRASH} (${String(error?.message ?? error).slice(0, 200)})\n`); } catch {}
    refuse(CRASH);
  }
}
