#!/usr/bin/env node
// Canonical shared-guard adapter for agents whose hooks speak another dialect.
//   node shared-guard-adapter.mjs hermes       Hermes local pre_tool_call  -> {"action":"block"} + exit 2 (or "approve" + exit 0)
//   node shared-guard-adapter.mjs antigravity  Antigravity PreToolUse      -> {"decision":"deny"} + exit 0 (non-zero fails open) (or "ask" + exit 0)
//   node shared-guard-adapter.mjs grok         Grok CLI PreToolUse         -> {"decision":"deny"} + exit 2 (or "ask" + exit 0)
//   node shared-guard-adapter.mjs gemini       Gemini CLI BeforeTool       -> {"decision":"deny"} + exit 2 / {"decision":"allow"} + exit 0 (no ask)
//   node shared-guard-adapter.mjs copilot      Copilot CLI PreToolUse      -> {"permissionDecision":"deny"|"ask","permissionDecisionReason":"..."} + exit 0
//   node shared-guard-adapter.mjs openclaw     OpenClaw pre_tool_call      -> {"action":"block"} + exit 2
// Runs hardstops.mjs + protect-ward-flow.mjs + browser-secret-guard.mjs + mail-guard.mjs + memory-guard.mjs + ward-host-hooks.mjs in-process, failing closed on error.
// The cloud-only part of cloud-origin-shell-guard.mjs runs only with HARDSTOPS_STRICT=1 (19 Dec 2026 guard strip). The gateway and Drive/OneDrive write guards were deleted (Josh, 19 Dec 2026).
import { createHash } from 'node:crypto';
import { readFileSync, appendFileSync, statSync, renameSync, mkdirSync, openSync, closeSync, unlinkSync, lstatSync, existsSync, realpathSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { pathToFileURL } from 'node:url';
import { spawnSync, execFileSync } from 'node:child_process';
let decodeEncodedCommands = () => ({ decoded: [], undecodable: false });
let deobfuscateShell = text => text;
let extractIexBodies = () => [];
let shellStatementWriteTargets = () => [];
let UNINSPECTABLE_SHELL_WRITE = null;
let permanentDeleteToolReason = () => null;
try { ({ permanentDeleteToolReason } = await import(new URL('./permanent-delete-guard.mjs', import.meta.url).href)); } catch {}
try {
  ({ decodeEncodedCommands, deobfuscateShell, extractIexBodies, shellStatementWriteTargets, UNINSPECTABLE_SHELL_WRITE } = await import(new URL('./protect-ward-flow.mjs', import.meta.url).href));
} catch {}

const HOST = ['antigravity', 'grok', 'openclaw', 'gemini', 'copilot'].includes(process.argv[2]) ? process.argv[2] : 'hermes';
const CRASH = 'BLOCKED: the shared safety guard failed before it could check this command, so it was refused. Nothing was run. Tell Josh the guard needs repair; do not retry, disable or bypass it.';
const LOG_LIMIT = 512 * 1024;
const TRIPWIRE_CONTROL_RE = /tripwire baseline or pause|guard-tripwire\.ps1\s+-(?:Accept|Init|PauseHours)/i;
const envOn = value => /^(?:1|true|yes|on)$/i.test(String(value ?? '').trim());

// SHARED_GUARD_* path overrides (the interactive-session attestation, the ask allowlist, the spend hold, the lease
// folder, the log and the PyYAML python) exist for the test fixtures. Outside a test run (SHARED_GUARD_TEST=1) they
// are ignored and the fixed per-user locations are used, so an agent cannot point the guard at a file it wrote
// itself, or at a fake python that reports approvals.mode "manual". The override paths stay protected from writes
// either way (isStateOverridePath), which only ever adds protection.
export function guardTestMode(env = process.env) {
  return String(env.SHARED_GUARD_TEST ?? '').trim() === '1';
}
export function guardPathOverride(name, env = process.env) {
  if (!guardTestMode(env)) return '';
  const value = env[name];
  return typeof value === 'string' && value.trim() ? value : '';
}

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
  const overridePy = guardPathOverride('SHARED_GUARD_YAML_PYTHON', env);
  const venvCandidates = overridePy ? [] : [
    path.join(home, 'AppData', 'Local', 'hermes', 'hermes-agent', 'venv', 'Scripts', 'python.exe'),
    path.join(home, 'AppData', 'Local', 'hermes', 'venv', 'Scripts', 'python.exe'),
  ].filter(p => existsSync(p));
  const pythons = [overridePy, ...venvCandidates, 'python3', 'python', 'py'].filter(v => typeof v === 'string' && v.trim());
  const tryRun = (py, flags) => {
    const res = spawnSync(py, [...flags, '-c', YAML_MODE_SCRIPT], { input: text, encoding: 'utf8', timeout: 5000, windowsHide: true });
    if (res.error || res.status !== 0) return { ok: false, unavailable: false };
    try {
      const out = JSON.parse(res.stdout.trim().split(/\r?\n/).pop());
      if (out && typeof out.mode === 'string' && !out.error) {
        const mode = out.mode.trim().toLowerCase();
        return { ok: true, mode: ['manual', 'smart', 'off'].includes(mode) ? mode : null };
      }
      if (out && out.error && /PyYAML unavailable/.test(out.error)) return { ok: false, unavailable: true };
      return { ok: true, mode: null };
    } catch {
      return { ok: false, unavailable: false };
    }
  };
  for (const py of pythons) {
    let r = tryRun(py, ['-I']);
    if (r.ok) return r.mode;
    if (r.unavailable) {
      r = tryRun(py, ['-E', '-P']);
      if (r.ok) return r.mode;
    }
  }
  return null;
}

// Where the launcher keeps its run files: HERMES_HOME when set, else the standard per-user Hermes folder.
function hermesBaseDir(env, home) {
  const dir = typeof env.HERMES_HOME === 'string' ? env.HERMES_HOME.trim() : '';
  return dir || path.join(home, 'AppData', 'Local', 'hermes');
}

// The launcher (the Hermes process that will spawn this hook) writes its pid and a per-process nonce. The file holds
// either one {pid, nonce} record or {sessions: [{pid, nonce, expires_at}]} when a CLI and a gateway run together; pid
// must be the process that spawned this hook, and the nonce must be the one that process put in our environment.
function hermesLauncherAttests(env, home, nonce) {
  const file = guardPathOverride('SHARED_GUARD_INTERACTIVE_ATTEST', env) || path.join(hermesBaseDir(env, home), 'run', 'interactive-session.json');
  try {
    const doc = JSON.parse(readFileSync(file, 'utf8').replace(/^\uFEFF/, ''));
    if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return false;
    const records = Array.isArray(doc.sessions) ? doc.sessions : [doc];
    return records.some(rec => {
      if (!rec || typeof rec !== 'object' || Array.isArray(rec)) return false;
      if (!Number.isInteger(Number(rec.pid)) || Number(rec.pid) <= 1 || Number(rec.pid) !== process.ppid) return false;
      if (typeof rec.nonce !== 'string' || rec.nonce !== nonce) return false;
      if (rec.expires_at !== undefined && !(Date.parse(String(rec.expires_at)) > Date.now())) return false;
      return true;
    });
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
  return ['manual', 'smart'].includes(hermesApprovalsMode(env, home));
}

// Antigravity App/IDE GUI sessions inherit Windows User env HERMES_HEADLESS_NO_ASK=1 on Josh's PC.
// Always return false when an explicit unattended/cloud/Hermes headless marker is set (even if
// HERMES_HEADLESS_NO_ASK is not '1'). Otherwise preserve existing behavior when HERMES_HEADLESS_NO_ASK !== '1'.
// When HERMES_HEADLESS_NO_ASK === '1', allow interactive PreToolUse "ask" prompts only when the payload
// positively attests a top-level Antigravity App or IDE GUI conversation (explicitly requiring
// rootConversationId === conversationId and excluding antigravity-cli used by headless `agy -p`).
export function antigravityMayAsk(payload, env = process.env) {
  if (envOn(env.AGY_UNATTENDED) || envOn(env.ANTIGRAVITY_HEADLESS_NO_ASK)) return false;
  if (['PC_TASK_ORIGIN', 'HERMES_TASK_ORIGIN', 'HERMES_SESSION_PLATFORM', 'HERMES_BRIDGE_DEPTH'].some(name => String(env[name] ?? '').trim() !== '')) return false;
  if (HERMES_HEADLESS_MARKERS.some(name => name !== 'HERMES_HEADLESS_NO_ASK'
    && String(env[name] ?? '').trim() !== ''
    && !/^(?:0|false|no|off)$/i.test(String(env[name]).trim()))) return false;
  if (String(env.HERMES_HEADLESS_NO_ASK ?? '').trim() !== '1') return true;
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return false;
  if (payload.hookEventName !== 'PreToolUse') return false;
  const convId = typeof payload.conversationId === 'string' ? payload.conversationId.trim() : '';
  if (!/^[A-Za-z0-9._-]{8,128}$/.test(convId) || !/[A-Za-z0-9]/.test(convId)) return false;
  if (typeof payload.rootConversationId !== 'string' || payload.rootConversationId.trim() !== convId) return false;
  const escapedConv = convId.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const guiBrainRe = new RegExp(`(?:^|\\/)\\.gemini\\/antigravity(?:-ide)?\\/brain\\/${escapedConv}(?:\\/|$)`, 'i');
  const cliBrainRe = /(?:^|\/)\.gemini\/antigravity-cli(?:\/|$)/i;
  const paths = [payload.transcriptPath, payload.artifactDirectoryPath].filter(v => typeof v === 'string' && v.trim() !== '');
  if (!paths.length) return false;
  const normalized = paths.map(p => p.trim().replaceAll('\\', '/'));
  if (normalized.some(p => /(?:^|\/)\.\.(?:\/|$)/.test(p) || cliBrainRe.test(p))) return false;
  return normalized.some(p => guiBrainRe.test(p));
}

// Tool-hook interactive asks come only from Josh's Claude chat (or a terminal Hermes session); verified Telegram
// owner approvals go through channel_approval.py (numeric ID allowlist; Josh, 19 Dec 2026 18:09 AWST, JOSA-993).

let CAN_ASK = process.env.HERMES_HEADLESS_NO_ASK !== '1'
  && (HOST === 'hermes' ? hermesMayAsk() : (HOST === 'antigravity' || HOST === 'grok' || HOST === 'copilot'));
const rawLeaseTtl = Number(process.env.SHARED_GUARD_LEASE_TTL_MS);
const MAX_LEASE_TTL_MS = 180_000;
const LEASE_TTL_MS = Number.isFinite(rawLeaseTtl) && rawLeaseTtl > 0 ? Math.min(rawLeaseTtl, MAX_LEASE_TTL_MS) : MAX_LEASE_TTL_MS;

// Guard modules load only from beside this adapter. A missing module throws, so the call is refused by the
// crash handler; there is deliberately no environment-variable or hardcoded fallback directory.
function siblingUrl(name) {
  const local = new URL(`./${name}`, import.meta.url);
  if (!existsSync(local)) throw new Error(`guard module ${name} is missing beside the adapter`);
  return local.href;
}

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
  return [guardPathOverride('SHARED_GUARD_LOG'), hostDefault, path.join(os.tmpdir(), 'shared-guard.log')].filter(Boolean);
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
function receiptReasonCode(message) {
  if (message === CRASH) return 'adapter_error';
  if (message.startsWith('BLOCKED: malformed hook payload')) return 'malformed_payload';
  if (TRIPWIRE_CONTROL_RE.test(message)) return 'tripwire_control';
  if (/^(?:BLOCKED: )?1Password MCP access/i.test(message)) return 'credential_confirmation';
  if (/refused by active spend-hold\.json \(/i.test(message)) return 'spend_hold';
  if (message.endsWith('is a protected guard or rule file (guards.json). Guard and rule files change only with Josh\'s explicit approval and a branch/PR.')) return 'protected_file';
  return 'guard_policy';
}

// B3 safety (F99 blast radius, F41 reading-only profile, F133 clinical lane). WARN by default: these only report (stderr + a
// receipt line) and add protection; they never loosen another check. Enforce is a documented switch (SAFETY_LIMITS_MODE=enforce or
// safety-limits.json "mode"). A missing or broken module, or any error here, is skipped and never a block. Returns a deny reason
// only in enforce mode.
async function b3SafetyChecks(payload, command, cwd) {
  let safety;
  try { safety = await import(new URL('./safety-limits.mjs', import.meta.url).href); } catch { return null; }
  const findings = [];
  let soDeny = null;
  let mode = 'warn';
  try {
    mode = safety.safetyMode();
    if (mode === 'off') return null;
    // Judge the normalized operation: a wrapped MCP call ({ ServerName, ToolName, Arguments }) is checked as its inner tool
    // and arguments. The turn-level reading flag is read from the ORIGINAL payload.
    const readingFlag = safety.turnReadsUntrusted(payload);
    const rawToolName = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '').replace(/^functions\./, '');
    const env = mcpEnvelope(payload, rawToolName);
    const norm = { ...payload, tool_name: env.tool_name, tool_input: env.tool_input };
    const suffix = toolSuffix(norm);
    const targets = fileTargetsOf(norm);
    const sendTool = /(?:^|_)(?:send|forward|reply)/i.test(suffix);
    const plan = safety.planFromCall({ fileTargets: targets, isRemove: isFileRemoveTool(suffix), deleteCount: patchDeleteCount(norm), input: sendTool ? inputOf(norm) : {} });
    const blast = safety.assessBlastRadius(plan, { mode });
    if (blast.decision !== 'allow') findings.push({ code: `blast-radius-${blast.decision}`, reason: blast.reason, strong: blast.decision === 'needs-approval' });
    const reading = safety.assessReadingOnly({ tool: suffix, command: command ?? commandOf(norm) }, readingFlag);
    // Any file tool the adapter recognises as a write counts as a write here, whatever its alias.
    if (readingFlag && isFileWriteTool(suffix) && !reading.kinds.includes('write')) {
      reading.kinds.push('write');
      reading.reason = `Reading-only profile: this step reads untrusted mail/web content, so ${reading.kinds.join('/')} is not allowed in the same step. Finish reading, then act in a separate step.`;
    }
    if (reading.kinds.length) findings.push({ code: 'reading-only-breach', reason: reading.reason, strong: true });
    let paths = targets;
    let texts = [];
    if (command && /\bgit\s+commit\b/.test(command) && cwd) {
      try { paths = execFileSync('git', ['diff', '--cached', '--name-only'], { cwd, encoding: 'utf8', timeout: 2000, stdio: ['ignore', 'pipe', 'ignore'] }).split(/\r?\n/).filter(Boolean); } catch {}
      texts = [command];
    } else if (/(?:add_memory|save_memory|memory_add|guided-save)/i.test(suffix)) {
      texts = [JSON.stringify(inputOf(norm))];
    }
    if (paths.length || texts.length) {
      const lane = safety.assessLaneMix({ paths, texts });
      if (lane.mixed) findings.push({ code: 'clinical-lane-mix', reason: lane.reason, strong: true });
    }
    // F92 second opinion: an action B3 flagged, or an unusual kind from safety-limits.json, needs a record from a different agent.
    // Own switch (secondOpinion.mode / SECOND_OPINION_MODE, default warn). A missing or broken module is skipped.
    try {
      const so = await import(new URL('./second-opinion.mjs', import.meta.url).href);
      const inp = inputOf(norm);
      const recips = ['to', 'cc', 'bcc'].flatMap(k => (Array.isArray(inp[k]) ? inp[k] : typeof inp[k] === 'string' ? inp[k].split(/[;,]/) : [])).map(x => String(x).trim()).filter(Boolean);
      const action = { tool: String(env.tool_name || rawToolName || suffix), cwd: typeof cwd === 'string' ? cwd : '', command: command ?? commandOf(norm), input: inp, fileTargets: targets, isRemove: isFileRemoveTool(suffix), deleteCount: patchDeleteCount(norm), recipients: sendTool ? recips : [] };
      const actor = String(payload.agent_id ?? payload.agentId ?? process.env.SECOND_OPINION_ACTOR ?? process.env.AGENT_ID ?? '');
      const r = so.assessSecondOpinion({ action, triggers: findings.map(f => f.code), actor });
      if (r.needed && !r.ok) {
        const code = 'second-opinion-missing';
        const word = r.mode === 'enforce' ? 'BLOCK' : 'WARN';
        process.stderr.write(`[shared-guard] SAFETY ${word} ${code}: ${r.reason}\n`);
        receipt(`safety-${word.toLowerCase()}-${code}`);
        if (r.mode === 'enforce') soDeny = `BLOCKED: ${r.reason} (second-opinion mode is enforce; set SECOND_OPINION_MODE=warn to report only.)`;
      }
    } catch (err) {
      try { process.stderr.write(`[shared-guard] non-vital check second-opinion skipped (${String(err?.message ?? err).slice(0, 120)})\n`); } catch {}
    }
  } catch (err) {
    try { process.stderr.write(`[shared-guard] non-vital check safety-limits failed (${String(err?.message ?? err).slice(0, 160)}); allowing per G20\n`); } catch {}
    return null;
  }
  for (const f of findings) {
    try { process.stderr.write(`[shared-guard] SAFETY ${mode === 'enforce' ? 'BLOCK' : 'WARN'} ${f.code}: ${f.reason}\n`); } catch {}
    receipt(`safety-${mode === 'enforce' ? 'block' : 'warn'}-${f.code}`);
  }
  const strong = mode === 'enforce' ? findings.find(f => f.strong) : null;
  return strong ? `BLOCKED: ${strong.reason} (safety-limits mode is enforce; set SAFETY_LIMITS_MODE=warn to report only.)` : soDeny;
}

const receipt = (decision, reason) => {
  const reasonField = HOST === 'antigravity' && typeof reason === 'string'
    ? ` reason_code=${receiptReasonCode(reason)}`
    : '';
  const line = `${new Date().toISOString()} ${HOST} ${tool} ${decision}${reasonField}\n`;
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
  receipt('refuse', message);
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
  // Antigravity (agy CLI and IDE) treats any non-zero hook exit as a hook error and FAILS OPEN; only a stdout
  // {"decision":"deny"} with exit 0 blocks (antigravity.google/docs/hooks; seen in agy cli.log, 9 Dec 2026).
  process.exitCode = HOST === 'antigravity' ? 0 : code;
};

const askHost = (reason, ruleKey = '') => {
  receipt('ask', reason);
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

const FILE_TOOL_RE = /^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|create_file|search_replace|hashline_edit|str_replace_editor|str_replace_based_edit_tool|str_replace|patch|apply_patch|append_file|file_write|write_text_file|overwrite_file|insert|create|delete_file|remove_file|move_file|rename_file|copy_file)$/i;

const PATCH_TOOL_RE = /^(?:patch|apply_patch)$/i;

function toolSuffix(payload) {
  const raw = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '').replace(/^functions\./, '');
  return raw.startsWith('mcp__') ? raw.split('__').at(-1) : raw;
}

const FILE_REMOVE_TOOL_RE = /^(?:delete_file|remove_file|move_file|rename_file)$/i;

function isFileRemoveTool(name) {
  const tool = String(name ?? '');
  return FILE_REMOVE_TOOL_RE.test(tool.startsWith('mcp__') ? tool.split('__').at(-1) : tool);
}

function isFileWriteTool(name) {
  const tool = String(name ?? '');
  const suffix = tool.startsWith('mcp__') ? tool.split('__').at(-1) : tool;
  return FILE_TOOL_RE.test(suffix);
}


function inputOf(payload) {
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  return [payload.tool_input, payload.toolInput, payload.toolArgs, call.args, payload.args].find(v => v && typeof v === 'object') || {};
}

function commandOf(payload) {
  return commandFromInput(inputOf(payload));
}

// Josh, 19 Dec 2026 (guard strip follow-up, core 1/4/5/7): tools that run a command somewhere else (SSH run_command, Sprites exec,
// Composio REMOTE_BASH_TOOL / REMOTE_WORKBENCH, browser-use exec, Colab exec) get the same shell checks as a local shell. An argv
// array (Sprites `cmd: ["git", "push", ...]`) is joined into one quoted command line, and Composio's `code_to_execute` is read too.
const shellQuoteArg = a => (/^[A-Za-z0-9_@%+=:,./-]+$/.test(a) ? a : `'${a.replace(/'/g, `'\\''`)}'`);
// The command a remote-shell wrapper runs on the far side (`gcloud compute ssh vm --command "..."`, `ssh host '...'`), so the
// hardstops see it unquoted, as a local shell would (a quoted `echo $OPENAI_API_KEY` is expanded locally and printed remotely).
// Mirror: _nested_remote_commands in supermemory_hook.py.
const SSH_VALUE_FLAGS = new Set(['-b', '-c', '-D', '-E', '-e', '-F', '-I', '-i', '-J', '-L', '-l', '-m', '-O', '-o', '-p', '-Q', '-R', '-S', '-W', '-w']);
function shellWords(text) {
  const words = [];
  let cur = '', quote = '', has = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quote) {
      if (c === quote) quote = '';
      else if (c === '\\' && quote === '"' && i + 1 < text.length) cur += text[++i];
      else cur += c;
    } else if (c === '"' || c === "'") { quote = c; has = true; }
    else if (/\s/.test(c) || c === ';' || c === '|' || c === '&') {
      if (has) words.push(cur);
      if (c === ';' || c === '|' || c === '&') words.push(c);
      cur = ''; has = false;
    } else { cur += c; has = true; }
  }
  if (has) words.push(cur);
  return words;
}
export function nestedRemoteCommands(command, depth = 0) {
  const out = [];
  if (typeof command !== 'string' || depth > 2 || !/\bssh\b/i.test(command)) return out;
  const words = shellWords(command);
  for (let i = 0; i < words.length; i++) {
    const w = words[i];
    const bin = w.replace(/^.*[\\/]/, '').replace(/\.exe$/i, '').toLowerCase();
    if (bin === 'gcloud' || bin === 'az') {
      const end = words.findIndex((x, j) => j > i && [';', '|', '&'].includes(x));
      const seg = words.slice(i, end === -1 ? undefined : end);
      if (!seg.some(x => /^ssh$/i.test(x))) continue;
      for (let j = 0; j < seg.length; j++) {
        if (/^--command=/i.test(seg[j])) out.push(seg[j].slice(seg[j].indexOf('=') + 1));
        else if (/^--command$/i.test(seg[j]) && j + 1 < seg.length) out.push(seg[j + 1]);
      }
    } else if (bin === 'ssh' && (i === 0 || [';', '|', '&'].includes(words[i - 1]) || /^(?:sudo|exec|command|env|nohup)$/i.test(words[i - 1]))) {
      let j = i + 1;
      while (j < words.length && words[j].startsWith('-')) j += SSH_VALUE_FLAGS.has(words[j]) ? 2 : 1;
      const end = words.findIndex((x, k) => k > j && [';', '|', '&'].includes(x));
      const rest = words.slice(j + 1, end === -1 ? undefined : end);
      if (j < words.length && rest.length) out.push(rest.join(' '));
    }
  }
  return [...out, ...out.flatMap(c => nestedRemoteCommands(c, depth + 1))].filter(c => c.trim());
}

export function commandFromInput(input) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) return undefined;
  const direct = [input.command, input.CommandLine, input.commandLine, input.cmd, input.code, input.script, input.powershell, input.code_to_execute]
    .find(v => typeof v === 'string');
  if (direct !== undefined) return direct;
  const argv = [input.cmd, input.command, input.args_list, input.argv].find(v => Array.isArray(v) && v.length && v.every(x => typeof x === 'string'));
  return argv ? argv.map(shellQuoteArg).join(' ') : undefined;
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
  const job_id = lookupJobIdOf(payload);
  return job_id ? { tool_name: toolName, tool_input: actualInput, job_id } : { tool_name: toolName, tool_input: actualInput };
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

const SM_PHI_RE = /\/o=HealthWA\b/i;
const SM_READ_ONLY_TOOLS = new Set([
  'search_memory', 'get_document', 'getdocument', 'list_documents', 'listdocuments',
  'list_memories', 'listmemories', 'list_spaces', 'listspaces', 'get_profile', 'who_am_i', 'whoami',
]);
const SM_PLACEHOLDER_RE = /^(?:\[REDACTED(?::[^\]]+)?\]|<[^>]+>|\$\{[^}]+\}|\{\{[^}]+\}\}|\$[A-Z_][A-Z0-9_]*|(?:your|example|placeholder|replace|insert|changeme|redacted)(?:[-_ ].*)?|password|token|api[-_]?key|secret|dummy|\*+|\.+)$/i;
const SM_DESCRIPTIVE_VALUE_RE = /^(?:loaded|stored|read|fetched|managed|configured|resolved|sourced|injected|retrieved|pulled|kept|held|saved|defined|set|provided)_(?:from|in|by|via|at|into|on)_(?:wincred(?:_store)?|windows_credential_manager|1password|op(?:_cli)?|env(?:_var|_file)?|vault|keychain|keyring|secret_manager|secrets_manager|cloud_secrets|kms)$/i;
const SM_PROVIDER_TOKEN_RE = /(?<![A-Za-z0-9_])(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,}|sm_[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|xapp-[A-Za-z0-9-]{10,}|(?:AKIA|ASIA)[A-Z0-9]{16}|AIza[0-9A-Za-z_-]{35}|ops_[A-Za-z0-9_+/=-]{40,}|sb_secret_[A-Za-z0-9_-]{16,}|(?:pk|sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|glpat-[A-Za-z0-9_-]{20,}|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{30,}|pypi-[A-Za-z0-9_-]{30,})(?![A-Za-z0-9_-])/;
const SM_JWT_RE = /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{16,}\b/;
const SM_PEM_RE = /-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----/;
const SM_BEARER_RE = /\bBearer\s+([A-Za-z0-9._~+/=-]{16,})(?![A-Za-z0-9._~+/=-])/gi;
const SM_URL_CRED_RE = /\b[a-z][a-z0-9+.-]*:\/\/([^\s/<>"'`]*:[^\s/<>"'`]*?)@/gi;
const SM_CRED_ASSIGN_RE = /\b(?:[A-Z][A-Z0-9]*_)*(?:API_?KEY|ACCESS_?KEY_?ID|SECRET_?ACCESS_?KEY|ACCESS_?TOKEN|AUTH_?TOKEN|TOKEN|PASSWORD|PASSWD|SECRET|CLIENT_?SECRET|PRIVATE_?KEY)["']?\s*[:=]\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s,;"'`<>]+)/gi;
const SM_CLI_SECRET_RE = /--(?:password|passwd|token|api[-_]?key|access[-_]?token|auth[-_]?token|secret|client[-_]?secret|private[-_]?key)(?:\s*=\s*|\s+)("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|[^\s,;"'`<>]+)/gi;
const SM_LOG_LINE_RE = /^\s*(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?(?:\s+\[?(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\]?\b|\s+\S+\s+(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\b)|\[(?:DEBUG|TRACE|INFO|WARN|WARNING|ERROR|FATAL)\]\s+\S|at\s+\S+\s+\([^)]+:\d+:\d+\))/i;
const SM_SESSION_PRIVATE_RE = /(?:^|[\n.!?:;,]\s*)(?:please\s+)?(?:(?:let['’]s\s+)?(?:keep|make)\s+(?:this|the)\s+(?:chat|conversation|session)\s+(?:temporary|private|off\s+the\s+record)|this\s+(?:chat|conversation|session)\s+is\s+(?:temporary|private|off\s+the\s+record)|this\s+is\s+off\s+the\s+record)\b|(?:^|[\n.!?:;,]\s*)(?:(?:\b(?:i|we|they|he|she|it|agents?|hermes|codex|claude|antigravity|grok))\s+)?(?:please\s+)?(?:do\s+not|don['’]t|never)\s+(?:save|remember|store|capture)\s+(?:this|the|our)\s+(?:chat|conversation|session)\b/i;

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
    if (val.length >= 8 && !SM_PLACEHOLDER_RE.test(val) && !SM_DESCRIPTIVE_VALUE_RE.test(val)) return true;
  }
  for (const m of text.matchAll(SM_CLI_SECRET_RE)) {
    const raw = m[1];
    const val = (raw.startsWith('"') && raw.endsWith('"')) || (raw.startsWith("'") && raw.endsWith("'")) ? raw.slice(1, -1) : raw;
    if (val.length >= 6 && !val.startsWith('-') && !SM_PLACEHOLDER_RE.test(val)) return true;
  }
  return false;
}

function smStripQuoted(text) {
  if (!text || typeof text !== 'string') return '';
  return text
    .replace(/<cross-session-message\b[\s\S]*?(?:<\/cross-session-message>|$)/gi, ' ')
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/`[^`\n]{1,200}`/g, ' ')
    .replace(/"[^"\n]{1,200}"|“[^”\n]{1,200}”/g, ' ')
    .replace(/(?:^|[\s(\[:,])'[^'\n]{4,200}'/g, ' ');
}

function smHasUnquotedPrivateTag(text) {
  return typeof text === 'string' && /<\/?private\b/i.test(smStripQuoted(text));
}

function smIsExcluded(text) {
  if (!text || typeof text !== 'string') return false;
  if (smHasUnquotedPrivateTag(text) || SM_PHI_RE.test(text) || smHasSecret(text)) return true;
  if (SM_SESSION_PRIVATE_RE.test(smStripQuoted(text))) return true;
  const lines = text.split(/\r?\n/).filter(l => l.trim());
  if (lines.length >= 5) {
    const hits = lines.filter(l => SM_LOG_LINE_RE.test(l)).length;
    if (hits >= 5 && hits / lines.length > 0.5) return true;
  }
  return false;
}

async function antigravitySupermemoryGuard(payload, rawTool, mcpPayload) {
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
  const isTempPrompt = SM_SESSION_PRIVATE_RE.test(smStripQuoted(String(payload.lastUserInput ?? '')));
  let isTempState = false;
  let stateDamaged = false;
  const isTransientFsErr = err => ['EBUSY', 'EAGAIN', 'EPERM', 'EACCES'].includes(err?.code);
  const sleepMs = ms => new Promise(resolve => setTimeout(resolve, ms));
  try {
    // Match supermemory_hook.py:_event_ids(): check every distinct non-empty session/conversation ID
    // (trimmed, skipping empty/'default'), falling back to ['default'] when none is provided.
    const rawIds = [payload.conversationId, payload.conversation_id, payload.session_id, payload.sessionId]
      .filter(v => typeof v === 'string')
      .map(v => v.trim())
      .filter(v => v && v !== 'default');
    const convIds = rawIds.length
      ? [...new Set(rawIds.map(id => id.replace(/[^a-zA-Z0-9_.-]/g, '_').slice(0, 96)))]
      : ['default'];
    const stateSegments = ['.gemini', 'config', 'supermemory', 'state'];
    const stateDir = path.join(os.homedir(), ...stateSegments);
    // Validate stateDir and its ancestors top-down so a regular file or dangling symlink replacing any
    // segment fails closed even on Windows (where libuv maps ERROR_PATH_NOT_FOUND on child paths to ENOENT).
    let stateDirExists = true;
    let curDir = os.homedir();
    for (const seg of stateSegments) {
      curDir = path.join(curDir, seg);
      let dirStat = null;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          dirStat = lstatSync(curDir);
          break;
        } catch (dirErr) {
          if (dirErr?.code === 'ENOENT') {
            stateDirExists = false;
            break;
          }
          if (isTransientFsErr(dirErr) && attempt < 2) {
            await sleepMs(20 * (attempt + 1));
            continue;
          }
          stateDamaged = true;
          break;
        }
      }
      if (!stateDirExists || stateDamaged) break;
      if (dirStat.isSymbolicLink()) {
        let targetStat = null;
        for (let attempt = 0; attempt < 3; attempt++) {
          try {
            targetStat = statSync(curDir);
            break;
          } catch (targetErr) {
            if (isTransientFsErr(targetErr) && attempt < 2) {
              await sleepMs(20 * (attempt + 1));
              continue;
            }
            stateDamaged = true;
            break;
          }
        }
        if (stateDamaged || !targetStat?.isDirectory()) {
          stateDamaged = true;
          break;
        }
      } else if (!dirStat.isDirectory()) {
        stateDamaged = true;
        break;
      }
    }
    // Match supermemory_hook.py:_privacy_marker_paths(): either marker file independently blocks.
    // Retry briefly on transient Windows atomic-replace races (EBUSY/EAGAIN/EPERM/EACCES), then fail closed
    // on any marker check error other than ENOENT (including dangling symlinks via lstatSync).
    for (const conv of (stateDirExists && !stateDamaged ? convIds : [])) {
      const markerFiles = [
        path.join(stateDir, `${conv}.privacy_blocked.txt`),
        path.join(stateDir, `${conv}.privacy_blocked.flag`),
      ];
      for (const markerFile of markerFiles) {
        for (let attempt = 0; attempt < 3; attempt++) {
          try {
            lstatSync(markerFile);
            isTempState = true;
            break;
          } catch (markerErr) {
            if (markerErr?.code === 'ENOENT') break;
            if (isTransientFsErr(markerErr) && attempt < 2) {
              await sleepMs(20 * (attempt + 1));
              continue;
            }
            stateDamaged = true;
            break;
          }
        }
        if (isTempState || stateDamaged) break;
      }
      if (isTempState || stateDamaged) break;
      const stateFile = path.join(stateDir, `${conv}.json`);
      let stateFileStat = null;
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          stateFileStat = lstatSync(stateFile);
          break;
        } catch (lstatErr) {
          if (lstatErr?.code === 'ENOENT') break;
          if (isTransientFsErr(lstatErr) && attempt < 2) {
            await sleepMs(20 * (attempt + 1));
            continue;
          }
          stateDamaged = true;
          break;
        }
      }
      if (stateDamaged) break;
      if (!stateFileStat) continue;
      if (stateFileStat.isDirectory()) {
        stateDamaged = true;
        break;
      }
      for (let attempt = 0; attempt < 3; attempt++) {
        try {
          const rawState = readFileSync(stateFile, 'utf8').replace(/^\uFEFF/, '');
          const st = JSON.parse(rawState);
          if (!st || typeof st !== 'object' || Array.isArray(st)) {
            stateDamaged = true;
          } else if (st.privacyBlocked === true) {
            isTempState = true;
          }
          break;
        } catch (stateErr) {
          // ONLY a genuinely missing state file counts as "not private"; a dangling symlink fails closed.
          if (stateErr?.code === 'ENOENT') {
            if (stateFileStat.isSymbolicLink()) {
              stateDamaged = true;
            } else {
              try {
                lstatSync(stateFile);
                stateDamaged = true;
              } catch (recheckErr) {
                if (recheckErr?.code !== 'ENOENT') stateDamaged = true;
              }
            }
            break;
          }
          if (isTransientFsErr(stateErr) && attempt < 2) {
            await sleepMs(20 * (attempt + 1));
            continue;
          }
          stateDamaged = true;
          break;
        }
      }
      if (isTempState || stateDamaged) break;
    }
  } catch {
    stateDamaged = true;
  }
  if (isTempEnv || isTempFlag || isTempPrompt || isTempState) {
    return 'BLOCKED: Supermemory is disabled for this private session.';
  }
  if (stateDamaged) {
    return 'BLOCKED: Supermemory session state file is damaged or unreadable (fail-closed); verify or remove the broken state file to re-enable Supermemory for this chat.';
  }

  const { checkObjectPatientData } = await import(siblingUrl('patient-filter.mjs'));
  const phi = checkObjectPatientData(mcpPayload.tool_input, { tier: 'paperclip_write' });
  const texts = [...walkMcpStrings(mcpPayload.tool_input)];
  const rawJson = JSON.stringify(mcpPayload.tool_input ?? {});
  const hardBlocked = phi.blocked
    || texts.some(t => smHasSecret(t) || SM_PHI_RE.test(t) || smHasUnquotedPrivateTag(t))
    || smHasSecret(rawJson) || SM_PHI_RE.test(rawJson);
  if (hardBlocked) {
    return 'BLOCKED: Sensitive or excluded memory input was blocked locally.';
  }
  return null;
}

const FILE_TARGET_KEYS = ['TargetFile', 'target_file', 'Path', 'path', 'file_path', 'filePath', 'filepath', 'notebook_path', 'destination', 'dest', 'file', 'new_path', 'target_path', 'destination_path'];
const FILE_SOURCE_KEYS = ['source', 'src', 'source_path', 'old_path', 'from'];

// Every path a file tool touches: its path arguments, a move or copy's source as well as its destination, and each file
// named in an apply_patch / patch body (*** Update File: x, *** Move to: y, --- a/x, +++ b/x).
function fileTargetsOf(payload) {
  const input = inputOf(payload);
  const out = [];
  for (const key of [...FILE_TARGET_KEYS, ...FILE_SOURCE_KEYS]) {
    const v = input[key];
    if (typeof v === 'string' && v.trim()) out.push(v);
  }
  // Patch bodies are read only for tools that apply patches; for any other tool they are literal file data.
  if (!PATCH_TOOL_RE.test(toolSuffix(payload))) return [...new Set(out)];
  for (const key of ['input', 'patch', 'diff', 'patch_text']) {
    const body = input[key];
    if (typeof body !== 'string') continue;
    // Only a real apply_patch envelope or a unified-diff header pair counts, so a document that merely contains a
    // line starting "--- " (markdown, YAML) is not read as a list of paths.
    if (/^\*\*\* (?:Begin Patch|(?:Add|Update|Delete) File:)/m.test(body)) {
      for (const m of body.matchAll(/^(?:\*\*\* (?:Add|Update|Delete) File:|\*\*\* Move to:)\s*(.+?)\s*$/gm)) out.push(m[1]);
    }
    for (const m of body.matchAll(/^--- (?:[ab]\/)?(\S.*?)(?:\t.*)?\r?\n\+\+\+ (?:[ab]\/)?(\S.*?)(?:\t.*)?$/gm)) {
      for (const v of [m[1], m[2]]) if (v !== '/dev/null') out.push(v);
    }
  }
  return [...new Set(out)];
}

// Deletions named inside an apply_patch / unified-diff body (the tool name alone does not say how many files go).
function patchDeleteCount(payload) {
  if (!PATCH_TOOL_RE.test(toolSuffix(payload))) return 0;
  const input = inputOf(payload);
  let n = 0;
  for (const key of ['input', 'patch', 'diff', 'patch_text']) {
    const body = input[key];
    if (typeof body !== 'string') continue;
    n += (body.match(/^\*\*\* Delete File:/gm) ?? []).length;
    n += (body.match(/^\+\+\+ \/dev\/null\s*$/gm) ?? []).length;
  }
  return n;
}

function fileTargetOf(payload) {
  return fileTargetsOf(payload)[0] ?? null;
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

function resolveTargetPath(target, cwd, { followLinks = true } = {}) {
  if (typeof target !== 'string' || !target.trim()) return null;
  let p = target.trim();
  const home = os.homedir().replaceAll('\\', '/');
  p = p.replace(/^(?:~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)/i, home);
  p = p.replace(/^(?:\$env:LOCALAPPDATA|%LOCALAPPDATA%)(?=[\\/]|$)/i, `${home}/AppData/Local`);
  p = p.replaceAll('\\', '/');
  p = p.replace(/^\/+[?.]\/+(?:UNC\/+)?/i, m => (/UNC\/+$/i.test(m) ? '//' : ''));
  const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
  if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
  if (/^[A-Za-z]:\//.test(p)) {
    const resolved = path.win32.resolve(p);
    return followLinks ? canonicalizeWithSymlinks(resolved) : resolved.replaceAll('\\', '/');
  }
  if (/^[A-Za-z]:/.test(p) || p.startsWith('/')) return null;
  const base = typeof cwd === 'string' && cwd.trim() ? resolveTargetPath(cwd, null, { followLinks }) : null;
  return base ? resolveTargetPath(path.win32.resolve(base, p), null, { followLinks }) : null;
}

// Files that carry guard state: the Hermes launcher's interactive-session attestation and the spend hold. An agent
// may read them but never write, move or delete them, so a write by tool or by shell is refused outright.
const GUARD_STATE_FILE_RE = /(?:^|[\\/])(?:interactive-session|ask-allowlist|spend-hold|lookup-jobs|known-contacts)\.json$/i;

// The attestation and allowlist may be relocated by environment variable (tests, odd installs); the relocated
// files are guard state too.
function isStateOverridePath(norm) {
  const lower = String(norm).replaceAll('\\', '/').toLowerCase();
  return [process.env.SHARED_GUARD_INTERACTIVE_ATTEST, process.env.SHARED_GUARD_ASK_ALLOWLIST, process.env.SHARED_GUARD_SPEND_HOLD_PATH, process.env.SHARED_GUARD_LOOKUP_JOBS, process.env.SHARED_GUARD_KNOWN_CONTACTS]
    .some(v => {
      if (!v) return false;
      if (lower === String(v).replaceAll('\\', '/').toLowerCase()) return true;
      // Write targets are canonicalized (Windows 8.3 names, symlinks); compare against the same form.
      const resolved = resolveTargetPath(String(v), null);
      return Boolean(resolved && lower === resolved.toLowerCase());
    });
}

export function guardStateFileWriteReason(target) {
  if (typeof target !== 'string' || !target) return null;
  const norm = target.replaceAll('\\', '/').replace(/::\/?\$[a-z_]+$/i, '').replace(/(?<=[^./\s])[. ]+$/, '');
  if (GUARD_STATE_FILE_RE.test(norm) || isStateOverridePath(norm)) {
    return `BLOCKED: ${target} is guard state (the Hermes interactive-session attestation or the spend hold). Agents may read it but never write it; Josh changes it directly.`;
  }
  return null;
}

// Shell writes are found by looking at what a command WRITES TO, not at what it mentions. A redirect target, or the
// target argument of a known writing command (tee, Set-Content, mv, cp, rm, sed -i, dd of=, curl -o, git checkout --,
// an inline python/node/powershell snippet that writes), that names interactive-session.json or spend-hold.json is
// refused. Wrappers (sudo, timeout, ssh, docker, bash -c ...) and $(...)/backtick/<(...) bodies are searched too.
// Reading, echoing or quoting the name (cat, rg, git commit -m "...spend-hold.json...", echo) passes.
//
// KNOWN LIMIT of static checking: a filename built at run time (f=spend; echo x > $f-hold.json), a base64 or
// otherwise encoded command, or a symlink or hard link under another name cannot be recognised from the command
// text. These are not caught here and are not chased with more patterns; the file's own permissions and the
// launcher/hold file ownership are the backstop.
const STATE_WORD_RE = /(?:^|\/)(?:interactive-session|ask-allowlist|spend-hold|lookup-jobs|known-contacts)\.json$/i;
const STATE_WRITE_CMD_RE = /^(?:tee|sponge|set-content|sc|add-content|ac|out-file|clear-content|new-item|ni|truncate|install|ln|mklink|set-itemproperty|rsync|scp)$/i;
const STATE_RM_CMD_RE = /^(?:rm|del|erase|rd|rmdir|remove-item|ri|unlink|shred|rimraf|trash)$/i;
const STATE_MV_CMD_RE = /^(?:mv|move|move-item|mi|ren|rename|rename-item|rni)$/i;
const STATE_COPY_CMD_RE = /^(?:cp|copy|copy-item|cpi|xcopy|robocopy)$/i;
const STATE_GIT_WRITE_SUB_RE = /^(?:rm|mv|checkout|restore|apply|clean|stash|am|switch)$/i;
const STATE_OUT_OPT_RE = /^(?:-o|-O|--output|--output-document|-OutFile|-Destination|-Path|-FilePath|-LiteralPath|-t|--target-directory)$/i;
const STATE_CODE_WRITE_HINT_RE = /(?:open\s*\(\s*[^,)]*,\s*(?:mode\s*=\s*)?['"][rbt]*[wax+][rwabxt+]*['"]|\.write|WriteAll\w+|AppendAll\w+|writeFile|appendFile|createWriteStream|Set-Content|Add-Content|Out-File|\bsc\s|\bunlink|\bremove|\brm\b|\brename|\breplace|\bcopy|\bmove|\btruncate|\bdump)/i;

function namesGuardState(word, ctx = {}, flags = {}) {
  return stateTargetHit(word, ctx, flags);
}

// ---- Round 5: what counts as a guard-state target ------------------------------------------------------------
// A target hits when it is a state file (exact name, override path, or a glob/brace/8.3 pattern that could match one),
// and, for delete / move / rename, when it is the Hermes run folder itself (or a glob that could match it). A recursive
// delete, or any move or rename, of a PARENT of the run folder takes the folder with it, so that is refused too.
// The path forms are canonicalised with resolveTargetPath (symlinks, Windows 8.3 names), the same as file-tool writes.
const STATE_NAMES = ['interactive-session.json', 'ask-allowlist.json', 'spend-hold.json', 'lookup-jobs.json', 'known-contacts.json'];
const RUN_DIR_TEXT_RE = /(?:^|\/)\.?hermes\/run$/i;
const HERMES_DIR_TEXT_RE = /(?:^|\/)\.?hermes$/i;
const lowerSlash = p => String(p).replaceAll('\\', '/').replace(/\/+/g, m => m).toLowerCase();

function canonLower(p, cwd = null) {
  const resolved = resolveTargetPath(String(p), cwd);
  if (resolved) return resolved.toLowerCase();
  const plain = lowerSlash(p).replace(/\/+$/, '');
  return /^(?:[a-z]:)?\//.test(plain) ? plain : null;
}

function guardStatePathSets() {
  const home = os.homedir().replaceAll('\\', '/');
  const overrides = [process.env.SHARED_GUARD_INTERACTIVE_ATTEST, process.env.SHARED_GUARD_ASK_ALLOWLIST, process.env.SHARED_GUARD_SPEND_HOLD_PATH, process.env.SHARED_GUARD_LOOKUP_JOBS, process.env.SHARED_GUARD_KNOWN_CONTACTS].filter(Boolean).map(String);
  const bases = [`${home}/AppData/Local/hermes`, `${home}/.hermes`];
  if (typeof process.env.HERMES_HOME === 'string' && process.env.HERMES_HOME.trim()) bases.unshift(process.env.HERMES_HOME.trim());
  const dirs = new Set();
  const files = new Set();
  const ancestors = new Set();
  const addDir = d => { const c = canonLower(d); if (c) dirs.add(c); };
  for (const b of bases) addDir(`${b}/run`);
  for (const o of overrides) {
    const c = canonLower(o);
    if (c) { files.add(c); dirs.add(c.replace(/\/[^/]*$/, '')); }
    files.add(lowerSlash(o));
  }
  for (const d of [...dirs]) for (const n of STATE_NAMES) files.add(`${d}/${n}`);
  for (const d of dirs) {
    let cur = d;
    while (/\/[^/]+$/.test(cur)) {
      cur = cur.replace(/\/[^/]*$/, '');
      if (cur && !/^[a-z]:$/.test(cur)) ancestors.add(cur);
    }
  }
  return { dirs, files, ancestors };
}

const isGlobWord = s => /[*?\[\]{}]|(?<=[^/])~\d/.test(s);

function validGlobBracket(glob, start) {
  const minClose = glob[start + 1] === '!' ? start + 3 : start + 2;
  const end = glob.indexOf(']', minClose);
  if (end < 0) return null;
  const body = glob.slice(start + 1, end)
    .replace(/\\/g, '\\\\')
    .replace(/^!/, '^')
    .replace(/^(\^?)\]/, '$1\\]');
  const cls = `[${body}]`;
  try {
    new RegExp(cls, 'i');
    return { end, cls };
  } catch {
    return null;
  }
}

function globToRegexSource(glob) {
  const brackets = new Map();
  const matchedOpen = new Set();
  const matchedClose = new Set();
  const braceStack = [];
  for (let i = 0; i < glob.length; i++) {
    const ch = glob[i];
    if (ch === '[') {
      const br = validGlobBracket(glob, i);
      if (br) { brackets.set(i, br); i = br.end; }
    } else if (ch === '{') {
      braceStack.push(i);
    } else if (ch === '}' && braceStack.length > 0) {
      matchedOpen.add(braceStack.pop());
      matchedClose.add(i);
    }
  }

  let out = '';
  let braceDepth = 0;
  for (let i = 0; i < glob.length; i++) {
    const ch = glob[i];
    if (ch === '*') { if (glob[i + 1] === '*') { out += '.*'; i++; } else out += '[^/]*'; }
    else if (ch === '?') out += '[^/]';
    else if (ch === '[') {
      const br = brackets.get(i);
      if (!br) out += '\\[';
      else { out += br.cls; i = br.end; }
    }
    else if (ch === '{' && matchedOpen.has(i)) { braceDepth++; out += '(?:'; }
    else if (ch === '}' && matchedClose.has(i)) { braceDepth--; out += ')'; }
    else if (ch === ',' && braceDepth > 0) out += '|';
    else if (ch === '~' && /\d/.test(glob[i + 1] ?? '') && i > 0 && glob[i - 1] !== '/') { out += '[^/]*'; while (i + 1 < glob.length && glob[i + 1] !== '/') i++; }
    else out += ch.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }
  return out;
}

function safeGlobRegex(src, flags = 'i') {
  try {
    return new RegExp(src, flags);
  } catch {
    const esc = String(src).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    return new RegExp(esc, flags);
  }
}

function normStateWord(word) {
  let s = String(word ?? '').trim().replace(/^["'`(]+|["'`;)]+$/g, '').replaceAll('\\', '/');
  s = s.replace(/^\/\/[?.]\/(?:UNC\/)?/i, '');
  s = s.replace(/::\/?\$[a-z_]+$/i, '');
  s = s.replace(/(?<=[^./\s])[. ]+$/, '');
  if (s.length > 1) s = s.replace(/\/+$/, '');
  return s;
}

// flags: { dir } also hit the run folder; { anc } also hit a parent of the run folder.
function stateTargetHit(word, ctx = {}, flags = {}) {
  const s = normStateWord(word);
  if (!s) return false;
  const sets = guardStatePathSets();
  const cands = new Set(sets.files);
  if (flags.dir) for (const d of sets.dirs) cands.add(d);
  if (flags.anc) for (const a of sets.ancestors) cands.add(a);
  const cwd = ctx.cwd ?? null;
  if (!isGlobWord(s)) {
    if (STATE_WORD_RE.test(s)) return true;
    const abs = canonLower(s, cwd);
    if (abs) {
      if (STATE_WORD_RE.test(abs) || cands.has(abs)) return true;
      if (flags.dir && RUN_DIR_TEXT_RE.test(abs)) return true;
      if (flags.anc && HERMES_DIR_TEXT_RE.test(abs)) return true;
      return false;
    }
    // Relative path with no usable working directory: a bare run folder name could be the real one.
    return Boolean(flags.dir && /^(?:\.\/)?run$/i.test(s));
  }
  const lowered = lowerSlash(s);
  const abs = /^(?:[a-z]:)?\//i.test(lowered) || /^(?:~|\$home|%userprofile%|\$env:)/i.test(lowered) ? canonLikeGlob(lowered) : (cwd ? `${canonLower(cwd) ?? lowerSlash(cwd)}/${lowered.replace(/^\.\//, '')}` : null);
  if (abs) {
    const re = safeGlobRegex(`^${globToRegexSource(abs)}$`, 'i');
    if ([...cands].some(c => re.test(c))) return true;
    const slash = abs.lastIndexOf('/');
    const dirPart = slash >= 0 ? abs.slice(0, slash) : '';
    const namePart = slash >= 0 ? abs.slice(slash + 1) : abs;
    const nameRe = safeGlobRegex(`^${globToRegexSource(namePart)}$`, 'i');
    const nameHits = STATE_NAMES.some(n => nameRe.test(n)) || /^[^/]*$/.test(namePart) && false;
    const dirRe = safeGlobRegex(`^${globToRegexSource(dirPart)}$`, 'i');
    const dirIsRun = isGlobWord(dirPart) ? ([...sets.dirs].some(d => dirRe.test(d)) || /hermes\/run$/i.test(dirPart)) : (sets.dirs.has(canonLower(dirPart, null) ?? '') || RUN_DIR_TEXT_RE.test(dirPart));
    if (nameHits && dirIsRun) return true;
    if (flags.dir && /(?:^|\/)\.?hermes\/ru[^/]*$/i.test(abs.replace(/[*?]/g, 'x')) && [...sets.dirs].some(d => re.test(d))) return true;
    return false;
  }
  // Relative glob, no working directory: judge by shape (fail closed).
  if (s.includes('/')) {
    const re = safeGlobRegex(`(?:^|/)${globToRegexSource(lowered.replace(/^\.\//, ''))}$`, 'i');
    return [...cands].some(c => re.test(c)) || (flags.dir && re.test('hermes/run'));
  }
  const nameRe = safeGlobRegex(`^${globToRegexSource(lowered)}$`, 'i');
  return STATE_NAMES.some(n => nameRe.test(n)) || Boolean(flags.dir && nameRe.test('run'));
}

function canonLikeGlob(lowered) {
  const home = os.homedir().replaceAll('\\', '/').toLowerCase();
  return lowered
    .replace(/^(?:~|\$home|%userprofile%|\$env:userprofile)(?=\/|$)/i, home)
    .replace(/^(?:\$env:localappdata|%localappdata%)(?=\/|$)/i, `${home}/appdata/local`);
}

function redirectNamesGuardState(segment, ctx = {}) {
  let quote = '';
  for (let i = 0; i < segment.length; i++) {
    const ch = segment[i];
    if (quote) { if (ch === quote) quote = ''; continue; }
    if (ch === '"' || ch === "'") { quote = ch; continue; }
    if (ch !== '>') continue;
    let j = i + 1;
    while (segment[j] === '>' || segment[j] === '|') j++;
    while (segment[j] === ' ' || segment[j] === '\t') j++;
    const start = j;
    let q = '';
    if (segment[j] === '"' || segment[j] === "'") q = segment[j++];
    let word = '';
    for (; j < segment.length; j++) {
      if (q ? segment[j] === q : /[\s;&|<>]/.test(segment[j])) break;
      word += segment[j];
    }
    if (start < segment.length && namesGuardState(word, ctx)) return true;
    i = Math.max(i, j - 1);
  }
  return false;
}

const isRecursiveOpt = w => /^(?:-[A-Za-z]*[rR][A-Za-z]*|--recursive|-Recurse|\/[sS])$/.test(w);
const isFindDestroyWord = w => /^(?:rm|unlink|shred|rimraf|mv|del|rmdir)$/.test(baseName(w));

function stateWriteWords(words, depth, ctx = {}) {
  if (depth > 6 || words.length === 0) return false;
  let i = 0;
  while (i < words.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[i])) i++;
  if (i >= words.length) return false;
  const first = baseName(words[i]);
  const rest = words.slice(i + 1);
  const operands = rest.filter(w => !/^-/.test(w) && !/^\/[A-Za-z]$/.test(w));
  const hit = (w, flags) => namesGuardState(w, ctx, flags);
  if (/^(?:cd|pushd|chdir|set-location|sl)$/.test(first)) {
    ctx.cwd = operands[0] && !/[$%`]|^-$/.test(operands[0]) ? (resolveTargetPath(normStateWord(operands[0]), ctx.cwd ?? null) ?? null) : null;
    return false;
  }
  if (STATE_RM_CMD_RE.test(first)) {
    const recursive = rest.some(isRecursiveOpt);
    return operands.some(w => hit(w, { dir: true, anc: recursive }));
  }
  if (STATE_MV_CMD_RE.test(first)) return operands.some(w => hit(w, { dir: true, anc: true }));
  if (first === 'find' || first === 'gfind' || first === 'fd') {
    const stop = rest.findIndex(w => /^[-(!]/.test(w));
    const starts = (stop < 0 ? rest : rest.slice(0, stop)).filter(Boolean);
    const destroys = rest.includes('-delete') || rest.some((w, k) => /^-(?:exec|execdir|ok|okdir)$/.test(w) && rest.slice(k + 1).some(isFindDestroyWord)) || (first === 'fd' && rest.some(w => /^(?:-x|--exec|-X|--exec-batch)$/.test(w)));
    if (destroys && starts.some(w => hit(w, { dir: true, anc: true }))) return true;
    if (destroys && first !== 'fd' && ctx.cwd && starts.length === 0 && hit(ctx.cwd, { dir: true, anc: true })) return true;
    return false;
  }
  if (STATE_WRITE_CMD_RE.test(first)) return rest.some(w => hit(w));
  if (STATE_COPY_CMD_RE.test(first)) {
    const opt = rest.findIndex(w => /^(?:-Destination|-t|--target-directory)$/i.test(w));
    if (opt >= 0 && hit(rest[opt + 1])) return true;
    return hit(operands[operands.length - 1]);
  }
  if (/^(?:sed|perl|ruby)$/.test(first) && rest.some(w => /^(?:-[A-Za-z]*i[A-Za-z]*(?:\.\w+)?|--in-place(?:=.*)?)$/.test(w))) return rest.some(w => hit(w));
  if (first === 'dd') return rest.some(w => /^of=/.test(w) && hit(w.slice(3)));
  if (first === 'git') {
    let gitDir = ctx.cwd ?? null;
    let gi = 0;
    while (gi < rest.length && rest[gi].startsWith('-')) {
      const a = rest[gi];
      if (a === '-C' && rest[gi + 1]) { gitDir = resolveTargetPath(normStateWord(rest[gi + 1]), gitDir) ?? gitDir; gi += 2; continue; }
      if (a.startsWith('-C') && a.length > 2) { gitDir = resolveTargetPath(normStateWord(a.slice(2)), gitDir) ?? gitDir; gi++; continue; }
      if (['-c', '--git-dir', '--work-tree', '--namespace'].includes(a)) { gi += 2; continue; }
      gi++;
    }
    const sub = rest[gi] ?? operands[0];
    if (sub === 'apply' || sub === 'am') {
      const applyCtx = { ...ctx, cwd: gitDir };
      const diffTextHitsState = txt => {
        for (const ln of String(txt || '').split(/\r?\n/)) {
          const m = /^(?:diff\s+--git\s+|---\s+|\+\+\+\s+|\s*rename (?:from|to)\s+)(.+)$/i.exec(ln);
          if (!m) continue;
          for (const tok of m[1].split(/\s+/)) {
            const cleaned = tok.replace(/^["']|["']$/g, '').replace(/^[ab]\//, '');
            if (cleaned && cleaned !== '/dev/null' && namesGuardState(cleaned, applyCtx)) return true;
          }
        }
        return false;
      };
      if (ctx.rawCommand && diffTextHitsState(ctx.rawCommand)) return true;
      for (const pf of rest.slice(gi + 1).filter(w => !w.startsWith('-') && !w.startsWith('<<'))) {
        const cleanPf = normStateWord(pf.replace(/^<+/, ''));
        if (!cleanPf || cleanPf === '-') continue;
        const absPf = resolveTargetPath(cleanPf, ctx.cwd ?? null) ?? resolveTargetPath(cleanPf, gitDir);
        if (absPf && existsSync(absPf)) {
          try { if (diffTextHitsState(readFileSync(absPf, 'utf8').slice(0, 512 * 1024))) return true; } catch {}
        }
      }
    }
    return Boolean(sub && STATE_GIT_WRITE_SUB_RE.test(sub) && operands.slice(1).some(w => hit(w)));
  }
  if (/^(?:curl|wget|iwr|irm|invoke-webrequest|invoke-restmethod|start-bitstransfer|aria2c)$/.test(first)) {
    return rest.some((w, k) => STATE_OUT_OPT_RE.test(w) && hit(rest[k + 1])) || rest.some(w => /^(?:-o|--output|--output-document|-OutFile|-Destination)=/.test(w) && hit(w.split('=').slice(1).join('=')));
  }
  if (WRAPPER_RE.test(first)) {
    for (let k = i + 1; k < words.length && k < i + 12; k++) {
      if (stateWriteWords(words.slice(k), depth + 1, ctx)) return true;
      // A quoted remote or container command (ssh host "rm x") arrives as one word: read it as a command too.
      if (/\s/.test(words[k]) && stateWriteCommand(words[k], depth + 1, ctx)) return true;
    }
    return false;
  }
  if (INTERPRETER_RE.test(first)) {
    const codeIdx = rest.findIndex(w => /^(?:-c|-e|-r|-p|-command|-encodedcommand|--eval|\/c|\/k)$/i.test(w));
    if (codeIdx >= 0) {
      const code = rest.slice(codeIdx + 1).join(' ');
      if (/^(?:bash|sh|zsh|dash|pwsh|powershell|cmd)$/.test(first) && stateWriteCommand(code, depth + 1, { ...ctx })) return true;
      if (guardStateCodeWriteReason(code, ctx.cwd)) return true;
    }
  }
  return false;
}

// Variables that hold a state path in plain sight (f=<path>; echo x > $f) are expanded before analysis.
function expandStateVars(command) {
  const vars = new Map();
  const assign = /(?:^|[\s;&|(])(?:export\s+|declare\s+(?:-\w+\s+)?|set\s+)?\$?(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:"([^"\n]*)"|'([^'\n]*)'|([^\s;&|)]+))/g;
  for (const m of command.matchAll(assign)) {
    const value = m[2] ?? m[3] ?? m[4] ?? '';
    if (value && (isStateOverridePath(lowerSlash(value)) || STATE_WORD_RE.test(lowerSlash(value)) || stateTargetHit(value, {}, { dir: true, anc: true }))) vars.set(m[1], value);
  }
  let out = command;
  for (const [name, value] of vars) {
    out = out.replace(new RegExp(`\\$\\{${name}\\}|\\$env:${name}\\b|\\$${name}\\b|%${name}%`, 'g'), () => value);
  }
  return out;
}

function stateWriteCommand(command, depth = 0, ctx = {}) {
  if (typeof command !== 'string' || !command.trim() || depth > 6) return false;
  const subCtx = { ...ctx, rawCommand: command };
  for (const body of substitutionBodies(command)) {
    if (stateWriteCommand(body, depth + 1, { ...subCtx })) return true;
  }
  return splitShellSegments(command).some(seg => redirectNamesGuardState(seg, subCtx) || stateWriteWords(segmentWords(seg), depth, subCtx));
}

const CODE_STATE_NAME_RE = /(?:interactive-session|ask-allowlist|spend-hold|lookup-jobs|known-contacts)\.json/i;
const CODE_DESTROY_HINT_RE = /(?:rmtree|\brmdir|removedirs|unlink|\brmSync|rimraf|\bos\.remove|\bos\.rename|\bos\.replace|shutil\.move|\.rename|renameSync|\.replace\s*\(\s*['"]?[A-Za-z]:?[\\/]|Remove-Item|Move-Item|Rename-Item|\bdel\b|\bdelete|trash|truncate|\bremove\s*\()/i;
const CODE_RECURSIVE_HINT_RE = /(?:rmtree|removedirs|rmSync|rimraf|recursive|Remove-Item|-Recurse|\.rename|renameSync|shutil\.move|os\.rename|os\.replace|Move-Item|Rename-Item)/i;

// Inline interpreter code (python -c, node -e) and code-string tool arguments (execute_code and the like) are read
// the same way: code that names a state file and writes, deletes or moves, or names the run folder and deletes or
// moves it, is refused. A run folder PARENT is refused only for a recursive delete or a move.
export function guardStateCodeWriteReason(code, cwd = null) {
  if (typeof code !== 'string' || !code) return null;
  const flat = code.replace(/[\\/]+/g, '/');
  const lower = flat.toLowerCase();
  const sets = guardStatePathSets();
  const mentionsState = CODE_STATE_NAME_RE.test(flat) || [...sets.files].some(f => f && lower.includes(f)) || /(?:^|[^\w])(?:spend-h|interactive-s|ask-a)[^\s'"]*\*/i.test(flat);
  if (mentionsState && (STATE_CODE_WRITE_HINT_RE.test(code) || CODE_DESTROY_HINT_RE.test(code))) return STATE_CODE_REASON;
  const mentionsRun = [...sets.dirs].some(d => lower.includes(d)) || /(?:^|[^\w])\.?hermes\/run(?![\w-])/i.test(flat);
  if (mentionsRun && (CODE_DESTROY_HINT_RE.test(code) || STATE_CODE_WRITE_HINT_RE.test(code))) return STATE_CODE_REASON;
  const mentionsAnc = [...sets.ancestors].some(a => new RegExp(`${a.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?![\\w/-])`).test(lower)) || /(?:^|[^\w])\.?hermes(?![\w/-])/i.test(flat) && /AppData|\.hermes/i.test(flat);
  if (mentionsAnc && CODE_RECURSIVE_HINT_RE.test(code) && CODE_DESTROY_HINT_RE.test(code)) return STATE_CODE_REASON;
  return null;
}

const STATE_COMMAND_REASON = 'BLOCKED: this command writes to, deletes or moves guard state (interactive-session.json, ask-allowlist.json or spend-hold.json, or the Hermes run folder that holds them). Agents may read these files but not write, move, copy over or delete them; Josh changes them directly.';
const STATE_CODE_REASON = 'BLOCKED: this code writes to, deletes or moves guard state (interactive-session.json, ask-allowlist.json or spend-hold.json, or the Hermes run folder that holds them). Agents may read these files but not change them; Josh changes them directly.';

export function guardStateShellWriteReason(command, cwd = null) {
  if (typeof command !== 'string') return null;
  const expanded = expandStateVars(command);
  const ctx = { cwd: typeof cwd === 'string' && cwd.trim() ? cwd : null };
  if (!stateWriteCommand(expanded, 0, ctx)) return null;
  return STATE_COMMAND_REASON;
}

// String arguments that carry code to run (execute_code and similar tools), checked as inline code.
const CODE_ARG_KEYS = ['code', 'code_to_execute', 'script', 'source', 'python', 'python_code', 'javascript', 'js', 'snippet', 'cell', 'program', 'src'];
export function codeArgsOf(input) {
  const out = [];
  const visit = (obj, level) => {
    if (!obj || typeof obj !== 'object' || level > 2) return;
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === 'string' && CODE_ARG_KEYS.includes(k.toLowerCase())) out.push(v);
      else if (v && typeof v === 'object' && !Array.isArray(v) && /^(?:arguments|args|input|params|parameters)$/i.test(k)) visit(v, level + 1);
    }
  };
  visit(input, 0);
  return out;
}

const BACKUPS_ROOT_RE = /^(?:C:\/Users\/[^/]+|D:)\/Backups(?:\/|$)/i;
const BACKUP_TASK_FILE_RE = /^C:\/Users\/joshs\/Backups\/claude-work\/[a-z0-9][a-z0-9_-]*\/.+$/i;
const BACKUP_RESERVED_PART_RE = /^(?:agent-estate|tripwire|secrets|save-point-.*|con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(?:\.|$)/i;
const REGULAR_FILE_CREATE_RE = /^(?:write|write_file|write_to_file|create_file|file_write|write_text_file)$/i;

export function backupsWriteBlockReason(abs, { create = false, inspect = lstatSync } = {}) {
  if (!BACKUPS_ROOT_RE.test(abs) || /\/agent-estate\/(?:lanes|claims)\//i.test(abs)) return null;
  if (create && BACKUP_TASK_FILE_RE.test(abs) && abs.split('/').slice(5).every(part =>
    part && !BACKUP_RESERVED_PART_RE.test(part) && !/[. ]$|[<>:"|?*\x00-\x1f]/.test(part))) {
    let candidate = abs;
    let target = true;
    while (!/^[a-z]:\/$/i.test(candidate)) {
      try {
        const entry = inspect(candidate);
        if (target || entry.isSymbolicLink() || !entry.isDirectory()) break;
      } catch (error) {
        if (error?.code !== 'ENOENT') break;
      }
      target = false;
      candidate = path.win32.dirname(candidate).replaceAll('\\', '/');
    }
    if (/^[a-z]:\/$/i.test(candidate)) return null;
  }
  return `BLOCKED: ${abs} is protected backup storage. Only new regular files inside a claude-work task folder are permitted. Ask Josh to change this path.`;
}

function fileWriteDenyReason(target, cwd, isGuardPath, canonicalGuardHome, create) {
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
  // Josh, 19 Dec 2026 (guard strip): guard/rule files change through PRs and deploys; agents may edit them. HARDSTOPS_STRICT=1
  // restores those refusals. healthwa/PERMISSIONS.md (the WA Health draft-only record, core 4), secrets, Backups, BasicMemory,
  // Claude memory and ESTOP/state files stay refused.
  const strict = strictHardstops();
  if (/(?:^|\/)healthwa\/PERMISSIONS\.md$/i.test(abs)) {
    return `BLOCKED: ${abs} is the WA Health permissions record (PERMISSIONS.md), which cannot be modified without Josh's explicit approval.`;
  }
  const lexical = resolveTargetPath(target, cwd, { followLinks: false });
  const allowCreate = create && !/[\\/]\s*$/.test(target);
  const backupsDeny = backupsWriteBlockReason(lexical, { create: allowCreate })
    ?? backupsWriteBlockReason(abs, { create: allowCreate && lexical.toLowerCase() === abs.toLowerCase() });
  if (backupsDeny) return backupsDeny;
  if (/^D:\/(?:Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff)(?:\/|$)/i.test(abs) ||
      new RegExp(`^${homeEsc}/(?:LocalNotes/BasicMemory${strict ? '|\\.grok/hooks' : ''})(?:/|$)`, 'i').test(abs) ||
      /\.claude\/projects\/[^/]+\/memory(?:\/|$)/i.test(abs)) {
    return `BLOCKED: ${abs} is a protected local store/folder. Ask Josh explicitly before modifying it.`;
  }
  if (/(?:^|\/)hermes\/estop$/i.test(abs) || /(?:^|\/)(?:stop-all-agents|timed_resume|estop-edge-cache)\.json$/i.test(abs)) {
    return `BLOCKED: ${abs} is a protected ESTOP/state file and must not be modified by an agent.`;
  }
  if (strict && isGuardPath(abs)) {
    return `BLOCKED: ${abs} is a protected guard or rule file (guards.json). Guard and rule files change only with Josh's explicit approval and a branch/PR.`;
  }
  return null;
}

// The first reason any path a file tool names is refused, or null. A delete, move or rename tool also may not take the
// Hermes run folder (or a parent of it) with it; the shell checks already refuse that, so the file tools must too.
function fileTargetsDenyReason(targetFiles, rawTool, cwd, isGuardPath, canonicalGuardHome) {
  const create = REGULAR_FILE_CREATE_RE.test(rawTool.split('__').at(-1));
  for (const targetFile of targetFiles) {
    const reason = fileWriteDenyReason(targetFile, cwd, isGuardPath, canonicalGuardHome, create);
    if (reason) return reason;
  }
  if (isFileRemoveTool(rawTool)) {
    for (const targetFile of targetFiles) {
      if (stateTargetHit(targetFile, { cwd }, { dir: true, anc: true })) {
        return `BLOCKED: ${targetFile} is, or contains, the Hermes run folder that holds guard state. Agents may not delete, move or rename it; Josh changes it directly.`;
      }
    }
  }
  return null;
}

const SHARED_CRITICAL_PATTERNS = [
  /\/AppData\/Local\/hermes\/bin\/[^/]+\.(?:py|ps1|cmd|json)$/i,
  /\/AppData\/Local\/hermes\/(?:profiles\/[^/]+\/)?config\.yaml$/i,
  /\/AppData\/Local\/hermes\/(?:AGENTS\.md|SOUL\.md|shell-hooks-allowlist\.json|profiles\/[^/]+\/shell-hooks-allowlist\.json)$/i,
  /\/AppData\/Local\/hermes\/run\/interactive-session\.json$/i,
  /(?:^|\/)spend-hold\.json$/i,
  /\/AppData\/Local\/hermes\/run\/ask-allowlist\.json$/i,
  /\/AppData\/Local\/hermes\/pc-control\/(?:.*\/)?[^/]+\.(?:ps1|py)$/i,
  /(?:^|\/)(?:watchdog|notify-josh|daily-watch)\.ps1$/i,
  /\/ai-rules\/(?:shared-guard-adapter\.mjs|protect-ward-flow\.mjs|permanent-delete-guard\.mjs|command-context\.mjs|save-before-delete\.mjs|mail-guard\.mjs|memory-guard\.mjs|browser-secret-guard\.mjs|ward-host-hooks\.mjs|run-ward-shell-hook\.mjs|hardstops\.mjs|hardstops\.py|patient-filter\.mjs|patient_filter\.py|onepassword-redact\.mjs|onepassword-redact-hook\.mjs|sensitive-patterns\.json|check-rules-approval\.py|sync_delivery\.py|sync\.sh|skills-contract\.json|sync-contract\.json|adapter-manifest\.json|check-skill-budget\.py|pin-profile\.py|refresh-manifest\.py|check-rules-freshness\.py|codex-archive-trigger\.mjs|precompact-capsule\.mjs|hermes-profile\.md|codex-subagent-rule\.md|global-rules\.md|core\.md|working-rules\.md|hooks-src\/[^/]+|skills\/[^/]+\/SKILL\.md)$/i,
  /\/\.claude\/(?:CLAUDE\.md|MEMORY\.md|settings\.json)$/i,
  /\/\.codex\/(?:AGENTS\.md|config\.toml|hooks\.json|hooks\/[^/]+\.(?:mjs|json))$/i,
  /\/\.gemini\/(?:GEMINI\.md|settings\.json|config\/(?:GEMINI\.md|hooks\.json|mcp_config\.json|config\.json|hooks\/[^/]+\.(?:py|mjs)))$/i,
  /\/\.grok\/(?:GROK\.md|config\.toml|hooks\/[^/]+\.(?:py|json))$/i,
  /\/\.copilot\/(?:copilot-instructions\.md|settings\.json|mcp-config\.json|hooks\/[^/]+\.json)$/i,
  /\/\.(?:agents|claude|gemini\/config)\/skills\/[^/]+\/SKILL\.md$/i,
];

function isSharedCriticalFile(absPath) {
  if (!absPath || typeof absPath !== 'string') return false;
  const norm = absPath.replaceAll('\\', '/');
  return SHARED_CRITICAL_PATTERNS.some(re => re.test(norm));
}

function leaseDir() {
  return guardPathOverride('SHARED_GUARD_LEASE_DIR') || path.join(os.homedir(), 'AppData', 'Local', 'hermes', 'run', 'shared-guard-leases');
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

// Josh, 13 Dec 2026 (batch A): one-line warning on stderr and in the guard log; never a refusal.
function writerLeaseWarning(message) {
  try { process.stderr.write(`[shared-guard] WARNING: ${message}\n`); } catch {}
  try { receipt('warn-writer-lease'); } catch {}
}

function activeWriterLeaseDecision(absPath, payload) {
  if (!isSharedCriticalFile(absPath)) return null;
  const dir = leaseDir();
  mkdirSync(dir, { recursive: true });
  const leasePath = leaseFilePath(absPath);
  const lockPath = `${leasePath}.lock`;
  const lockFd = acquireLockFile(lockPath);
  if (lockFd === null) {
    // Josh, 13 Dec 2026 (batch A): the writer lease is a warning, not a refusal; lock contention warns and lets the write through.
    writerLeaseWarning(`writer lease lock contention on ${absPath}; allowing the write (lease is advisory). Verify no concurrent writer is active.`);
    return null;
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
          // Josh, 13 Dec 2026 (batch A): another live writer holds the 180s lease. Warn and allow instead of refusing; the existing lease is left
          // with its holder (it is not overwritten), so the holder's own writes keep passing without a warning.
          writerLeaseWarning(`active writer lease on ${absPath} is held by ${existing.writer || 'unknown'} (pid=${existingPid}, session=${existing.session_id ?? 'none'}) until ${existing.expires_at}. Allowing this write anyway (the 180s lease is advisory); coordinate with the active writer to avoid clobbering.`);
          return null;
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

export function shellWriteLeaseTargets(command, cwd, shells = ['powershell', 'bash']) {
  if (typeof command !== 'string' || !command) return [];
  const paths = shells.flatMap(shell => shellStatementWriteTargets(command, shell));
  if (UNINSPECTABLE_SHELL_WRITE && paths.includes(UNINSPECTABLE_SHELL_WRITE)) return [UNINSPECTABLE_SHELL_WRITE];
  return [...new Set(paths.map(target => resolveTargetPath(target, cwd))
    .filter(abs => abs && isSharedCriticalFile(abs)))];
}

function shellWriteLeaseDecision(command, cwd, payload, shells) {
  for (const abs of shellWriteLeaseTargets(command, cwd, shells)) {
    if (abs === UNINSPECTABLE_SHELL_WRITE) {
      return 'BLOCKED: shell nesting is too deep to inspect for writes to shared critical files, so the writer lease cannot be checked. Split the command into simpler steps.';
    }
    const deny = activeWriterLeaseDecision(abs, payload);
    if (deny) return deny;
  }
  return null;
}

function splitCamelTarget(target) {
  return String(target || '')
    .replace(/([a-z0-9])([A-Z])/g, '$1_$2')
    .replace(/([A-Z]+)([A-Z][a-z])/g, '$1_$2');
}
const READ_ONLY_MCP_TARGET_RE = /^(?:get|list|search|read|fetch|query|describe|view|show|check|inspect|status|whoami|who_am_i|resolve)(?:[-_]|$)|_(?:get|list|search|read|status|info|view)$/i;
const _UNSAFE_MCP_TARGET_RAW_RE = /(?:^|[-_.:/])(?:delete|remove|send|exec(?:ute)?|run|write|create|update|merge|deploy|redeploy|push|drop|purge|reset|proxy|workbench|bash|eval|cancel)(?:$|[-_.:/])/i;
const UNSAFE_MCP_TARGET_RE = { test: target => _UNSAFE_MCP_TARGET_RAW_RE.test(splitCamelTarget(target)) };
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
// Josh, 10 Dec 2026: Railway writes prompt only for the production environment. A write is treated as non-production only when the call
// names a non-production environment (not just an opaque id), and never for deletes, volumes, databases, backups, buckets or credentials.
const RAILWAY_ALWAYS_ASK_RE = /(?:delete|destroy|drop|remove|uninstall|restore|revert|upgrade|reset|volume|database|backup|bucket|credential|password|secret)/i;
// Secrets are vital: a call carrying a variable name / key that looks like a secret never gets the non-production allow.
const RAILWAY_SECRET_NAME_RE = /(?:pass(?:word|wd)|secret|token|credential|api[-_ .]?key|private[-_ .]?key)/i;
const RAILWAY_VARIABLE_CONTAINER_RE = /^(?:variables?|vars?|env[-_]?vars?|environment[-_]?variables?)$/i;
function railwayArgsNameSecret(value, depth = 0, inVariables = false) {
  if (depth > 8) return true; // too deep to inspect: fail closed
  if (value === null || value === undefined) return false;
  if (typeof value === 'string') return inVariables && RAILWAY_SECRET_NAME_RE.test(value);
  if (Array.isArray(value)) return value.some(v => railwayArgsNameSecret(v, depth + 1, inVariables));
  if (typeof value === 'object') {
    return Object.entries(value).some(([k, v]) => RAILWAY_SECRET_NAME_RE.test(k)
      || (/^(?:name|key)$/i.test(k) && typeof v === 'string' && RAILWAY_SECRET_NAME_RE.test(v))
      || railwayArgsNameSecret(v, depth + 1, inVariables || RAILWAY_VARIABLE_CONTAINER_RE.test(k)));
  }
  return false;
}
export function railwayWriteIsNonProduction(target, innerArgs) {
  if (RAILWAY_ALWAYS_ASK_RE.test(target)) return false;
  if (railwayArgsNameSecret(innerArgs)) return false;
  const named = ['environment', 'environmentName', 'environment_name', 'env']
    .map(k => innerArgs?.[k]).find(v => typeof v === 'string' && v.trim());
  if (!named) return false;
  return !/(?:prod|live|main|master|release)/i.test(named);
}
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

const GCLOUD_SAFE_FILTER_CMP_RE = /^(?:--filter=)?[A-Za-z0-9_.\-:"']+(?:>=|<=|!=|=|<|>)[A-Za-z0-9_.\-:"'*]+$/;
function isReadonlyGcloud(innerArgs) {
  let tokens = null;
  let fromArgsArray = false;
  if (Array.isArray(innerArgs?.args) && innerArgs.args.length && innerArgs.args.every(a => typeof a === 'string')) {
    tokens = innerArgs.args.map(a => a.trim()).filter(Boolean);
    fromArgsArray = true;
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
    if (GCLOUD_SHELL_META_RE.test(tok) && !(fromArgsArray && !/[;|&`$\r\n]|\$\(/.test(tok) && GCLOUD_SAFE_FILTER_CMP_RE.test(tok))) return false;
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
  if (positionals.length >= 2 && positionals[0] === 'logging' && positionals[1] === 'read') return true;
  if (positionals.length >= 2 && ['list', 'get'].includes(positionals.at(-1))) return true;
  if (positionals.length >= 3 && ['describe', 'get'].includes(positionals.at(-2))) return true;
  return false;
}

// Josh, 10 Dec 2026: no-cost gcloud changes (labels only, `config set` of project/region/zone, enabling a short list of free read APIs)
// are allowed. Anything billing-, IAM-, secret- or credential-related, or any other flag/verb, still asks (isReadonlyGcloud is unchanged).
const GCLOUD_NOCOST_NEVER = new Set(['secrets', 'secretmanager', 'kms', 'iam', 'organizations', 'billing', 'auth', 'components', 'ssh', 'scp', 'docker', 'infra-manager']);
const GCLOUD_LABEL_FLAGS = new Set(['--update-labels', '--remove-labels', '--clear-labels']);
const GCLOUD_NOCOST_SAFE_FLAGS = new Set(['--project', '--format', '--region', '--zone', '--location', '--quiet', '-q', '--verbosity', '--configuration']);
const GCLOUD_CONFIG_KEYS = new Set(['project', 'compute/region', 'compute/zone', 'core/project', 'core/verbosity', 'run/region']);
const GCLOUD_FREE_READ_APIS = new Set(['cloudresourcemanager.googleapis.com', 'serviceusage.googleapis.com', 'cloudasset.googleapis.com', 'logging.googleapis.com', 'monitoring.googleapis.com']);
export function isNoCostGcloudChange(innerArgs) {
  let tokens = null;
  let fromArgsArray = false;
  if (Array.isArray(innerArgs?.args) && innerArgs.args.length && innerArgs.args.every(a => typeof a === 'string')) {
    tokens = innerArgs.args.map(a => a.trim()).filter(Boolean);
    fromArgsArray = true;
  } else if (typeof innerArgs?.command === 'string' && innerArgs.command.trim()) {
    tokens = splitShellArgs(innerArgs.command.trim());
  }
  if (!tokens || !tokens.length) return false;
  if (tokens[0].toLowerCase() === 'gcloud') tokens = tokens.slice(1);
  if (!tokens.length) return false;
  const positionals = [];
  const flags = [];
  let skipNext = false;
  for (const tok of tokens) {
    // Label values such as key=value contain '=' only; any shell metacharacter still fails.
    if (GCLOUD_SHELL_META_RE.test(tok)) return false;
    const low = tok.toLowerCase();
    if (skipNext) { skipNext = false; continue; }
    if (low.startsWith('-')) {
      const flagName = low.split('=', 1)[0];
      if (/impersonate|credential|token/.test(flagName)) return false;
      flags.push(flagName);
      if (!low.includes('=') && (GCLOUD_VALUE_FLAGS.has(flagName) || GCLOUD_LABEL_FLAGS.has(flagName))) skipNext = true;
      continue;
    }
    positionals.push(low);
  }
  void fromArgsArray;
  if (!positionals.length || positionals.some(p => GCLOUD_NOCOST_NEVER.has(p))) return false;
  // config set <project|compute/region|compute/zone|...> <value>
  if (positionals[0] === 'config' && positionals[1] === 'set') {
    return positionals.length === 4 && GCLOUD_CONFIG_KEYS.has(positionals[2]) && flags.every(f => GCLOUD_NOCOST_SAFE_FLAGS.has(f));
  }
  // services enable <free read APIs only>
  if (positionals[0] === 'services' && positionals[1] === 'enable') {
    const apis = positionals.slice(2);
    return apis.length > 0 && apis.every(a => GCLOUD_FREE_READ_APIS.has(a)) && flags.every(f => GCLOUD_NOCOST_SAFE_FLAGS.has(f));
  }
  // Labels only: `... add-labels|remove-labels [resource]`, or `... update [resource]` carrying only label flags. The verb must sit straight
  // after the resource group path (at most one positional, the resource name, follows it); any blocked or write-like verb anywhere
  // (delete, create, set-iam-policy, add-iam-policy-binding, ...) means this is not a no-cost change.
  const labelVerb = gcloudLabelVerbPositionOk(positionals, GCLOUD_LABEL_VERBS);
  const labelUpdate = gcloudLabelVerbPositionOk(positionals, new Set(['update'])) && flags.some(f => GCLOUD_LABEL_FLAGS.has(f));
  if (labelVerb || labelUpdate) {
    const allowed = f => GCLOUD_NOCOST_SAFE_FLAGS.has(f) || GCLOUD_LABEL_FLAGS.has(f) || (labelVerb && f === '--labels');
    return flags.every(allowed);
  }
  return false;
}
// Josh, 13 Dec 2026 (batch A): gcloud changes are allowed except billing, IAM / policy, secrets (Secret Manager, KMS), service accounts and their keys, project
// create / delete / move, organization and folder changes. Remote-shell and tooling commands (ssh, scp, docker, components, auth, infra-manager) and any
// credential / impersonation / secret / IAM-style flag (--service-account, --set-secrets, --allow-unauthenticated ...) still ask. Mirror: _is_gcloud_allowed_change in supermemory_hook.py.
const GCLOUD_CHANGE_NEVER_POSITIONAL_RE = /^(?:iam|secrets?|secretmanager|kms|billing|organizations?|folders?|service-accounts?|org-policies|projects|resource-manager|access-context-manager|identity|auth|components|ssh|scp|docker|infra-manager|keys?|policy-troubleshoot)$|iam|polic(?:y|ies)|secret|-keys?$|service-account/;
const GCLOUD_CHANGE_NEVER_FLAG_RE = /impersonate|account|billing|credential|token|secret|iam|service-account|unauthenticated|member|role|polic(?:y|ies)|key/;
export function isGcloudAllowedChange(innerArgs) {
  let tokens = null;
  if (Array.isArray(innerArgs?.args) && innerArgs.args.length && innerArgs.args.every(a => typeof a === 'string')) tokens = innerArgs.args.map(a => a.trim()).filter(Boolean);
  else if (typeof innerArgs?.command === 'string' && innerArgs.command.trim()) tokens = splitShellArgs(innerArgs.command.trim());
  if (!tokens || !tokens.length) return false;
  if (tokens[0].toLowerCase() === 'gcloud') tokens = tokens.slice(1);
  if (!tokens.length) return false;
  const positionals = [];
  let skipNext = false;
  for (const tok of tokens) {
    if (GCLOUD_SHELL_META_RE.test(tok)) return false;
    const low = tok.toLowerCase();
    if (skipNext) { skipNext = false; continue; }
    if (low.startsWith('-')) {
      const flagName = low.split('=', 1)[0];
      if (GCLOUD_CHANGE_NEVER_FLAG_RE.test(flagName)) return false;
      if (!low.includes('=') && GCLOUD_VALUE_FLAGS.has(flagName)) skipNext = true;
      continue;
    }
    positionals.push(low);
  }
  if (!positionals.length || positionals[0] === 'config') return false; // `config set account ...` changes the signed-in identity; the no-cost `config set project|region|zone` is allowed separately
  return !positionals.some(p => GCLOUD_CHANGE_NEVER_POSITIONAL_RE.test(p));
}
// Josh, 19 Dec 2026 (guard strip): the only gcloud changes that still ask are billing and secrets. A command that cannot be parsed
// (empty, or shell metacharacters) is treated as sensitive (fail closed). Mirror: _is_gcloud_billing_or_secret in supermemory_hook.py.
const GCLOUD_BILLING_SECRET_POSITIONAL_RE = /^(?:billing|secrets?|secretmanager|kms|keys?|hmac|credentials?|access-tokens?|print-access-token|print-identity-token|budgets?)$|secret|-keys?$|billing/;
const GCLOUD_BILLING_SECRET_FLAG_RE = /impersonate|billing|credential|token|secret|key/;
const GCLOUD_BILLING_SECRET_NAME_RE = /billing|secret|kms|credential|token|(?:^|[-_])keys?(?:$|[-_])/i;
export function isGcloudBillingOrSecret(innerArgs) {
  let tokens = null;
  if (Array.isArray(innerArgs?.args) && innerArgs.args.length && innerArgs.args.every(a => typeof a === 'string')) tokens = innerArgs.args.map(a => a.trim()).filter(Boolean);
  else if (typeof innerArgs?.command === 'string' && innerArgs.command.trim()) tokens = splitShellArgs(innerArgs.command.trim());
  if (!tokens || !tokens.length) return true;
  if (tokens[0].toLowerCase() === 'gcloud') tokens = tokens.slice(1);
  if (!tokens.length) return true;
  for (const tok of tokens) {
    if (GCLOUD_SHELL_META_RE.test(tok)) return true;
    const low = tok.toLowerCase();
    if (low.startsWith('-')) {
      if (GCLOUD_BILLING_SECRET_FLAG_RE.test(low.split('=', 1)[0])) return true;
      continue;
    }
    if (GCLOUD_BILLING_SECRET_POSITIONAL_RE.test(low)) return true;
  }
  return false;
}
// Josh, 12 Dec 2026: Josh pre-approved agents restarting/rebuilding the Paperclip server: `compute instances start|stop|reset|describe|get-serial-port-output <INSTANCE>`,
// `compute ssh <INSTANCE>` (--command/--zone/--project/--tunnel-through-iap/--quiet only) and `logging read ...`. INSTANCE must be in env PAPERCLIP_GCP_INSTANCES
// (comma list) or, when unset, have "paperclip" as a word part. Credential/impersonation flags and anything iam/billing/secrets still ask.
const PAPERCLIP_VM_BAD_RE = /\b(?:iam|billing|secrets?|secretmanager|kms)\b/i;
const PAPERCLIP_VM_FLAGS = new Set(['--project', '--zone', '--format', '--quiet', '-q', '--command', '--tunnel-through-iap', '--verbosity', '--limit', '--freshness', '--filter', '--order', '--configuration']);
const PAPERCLIP_VM_VALUE_FLAGS = new Set(['--project', '--zone', '--format', '--command', '--verbosity', '--limit', '--freshness', '--filter', '--order', '--configuration']);
function paperclipInstanceOk(name) {
  const inst = String(name ?? '').trim().toLowerCase().replace(/^[a-z0-9_.-]+@/, '');
  if (!inst || !/^[a-z0-9][a-z0-9._-]*$/.test(inst)) return false;
  const listed = String(process.env.PAPERCLIP_GCP_INSTANCES ?? '').split(',').map(x => x.trim().toLowerCase()).filter(Boolean);
  return listed.length ? listed.includes(inst) : inst.split(/[^a-z0-9]+/).includes('paperclip');
}
const PAPERCLIP_VM_COMMAND_RE = /^(?:sudo\s+)?(?:systemctl\s+(?:restart|start|stop|status|is-active)\s+[A-Za-z0-9@._-]+|journalctl\s+-u\s+[A-Za-z0-9@._-]+(?:\s+(?:-n\s+\d{1,5}|--no-pager|--since\s+-?\d{1,3}[mh]))*|docker\s+(?:ps|compose\s+(?:ps|restart|up\s+-d|logs(?:\s+--tail\s+\d{1,5})?))|uptime|df\s+-h|free\s+-m)$/;
function paperclipVmCommandOk(tokens) {
  const i = tokens.findIndex(t => /^--command(?:=|$)/i.test(t));
  if (i < 0) return true;
  const cmd = tokens[i].includes('=') ? tokens[i].slice(tokens[i].indexOf('=') + 1) : tokens[i + 1];
  return typeof cmd === 'string' && PAPERCLIP_VM_COMMAND_RE.test(cmd.trim().replace(/^["']|["']$/g, ''));
}
export function isPaperclipVmOp(innerArgs) {
  let tokens = null;
  if (Array.isArray(innerArgs?.args) && innerArgs.args.length && innerArgs.args.every(a => typeof a === 'string')) tokens = innerArgs.args.map(a => a.trim()).filter(Boolean);
  else if (typeof innerArgs?.command === 'string' && innerArgs.command.trim()) tokens = splitShellArgs(innerArgs.command.trim());
  if (!tokens || !tokens.length) return false;
  if (tokens[0].toLowerCase() === 'gcloud') tokens = tokens.slice(1);
  const positionals = [];
  const flags = [];
  let skipNext = false;
  for (const tok of tokens) {
    if (GCLOUD_SHELL_META_RE.test(tok) || PAPERCLIP_VM_BAD_RE.test(tok)) return false;
    const low = tok.toLowerCase();
    if (skipNext) { skipNext = false; continue; }
    if (low.startsWith('-')) {
      const flagName = low.split('=', 1)[0];
      if (/impersonate|credential|token/.test(flagName) || !PAPERCLIP_VM_FLAGS.has(flagName)) return false;
      flags.push(flagName);
      if (!low.includes('=') && PAPERCLIP_VM_VALUE_FLAGS.has(flagName)) skipNext = true;
      continue;
    }
    positionals.push(tok);
  }
  const pl = positionals.map(p => p.toLowerCase());
  if (pl.some(p => GCLOUD_NOCOST_NEVER.has(p) && p !== 'ssh')) return false;
  if (pl[0] === 'logging' && pl[1] === 'read') return pl.length >= 3;
  if (pl[0] !== 'compute') return false;
  if (pl[1] === 'instances' && ['start', 'stop', 'reset', 'describe', 'get-serial-port-output'].includes(pl[2])) {
    return pl.length === 4 && paperclipInstanceOk(positionals[3]) && !flags.includes('--command');
  }
  // Josh, 12 Dec 2026 (review): ssh only for service upkeep: no --command, or one from PAPERCLIP_VM_COMMAND_RE.
  if (pl[1] === 'ssh') return pl.length === 3 && paperclipInstanceOk(positionals[2]) && paperclipVmCommandOk(tokens);
  return false;
}
const GCLOUD_LABEL_VERBS = new Set(['add-labels', 'remove-labels']);
const GCLOUD_COMPOUND_WRITE_VERB_RE = /^(?:set|add|remove|delete|create|update|patch|deploy|apply|enable|disable|import|export|reset|restore|resize|move|migrate|bind|unbind|grant|revoke|clear|replace|rename|attach|detach)-|iam-policy|-iam-/;
function gcloudLabelVerbPositionOk(positionals, verbs) {
  const at = positionals.map((p, i) => (verbs.has(p) ? i : -1)).filter(i => i >= 0);
  if (at.length !== 1) return false;
  const i = at[0];
  if (i < 1 || positionals.length - i > 2) return false;
  return positionals.every((p, j) => j === i || (!GCLOUD_BLOCKED_TOKENS.has(p) && !GCLOUD_COMPOUND_WRITE_VERB_RE.test(p)));
}

// Josh, 13 Dec 2026 (batch A): branch / ref names a GitHub delete call names (branch, ref, name, branch_name), normalised without refs/heads/.
function githubNamedBranches(innerArgs) {
  const out = [];
  for (const k of ['branch', 'ref', 'name', 'branch_name', 'branchName']) {
    const v = innerArgs?.[k];
    if (typeof v === 'string' && v.trim()) out.push(v.trim().toLowerCase().replace(/^refs\//, '').replace(/^heads\//, ''));
  }
  return out;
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

const HERMES_RECIPIENT_KEYS = ['to', 'recipient', 'recipients', 'recipient_id', 'agent', 'agent_id', 'target', 'chat_id', 'channel'];
export function hermesRecipientsAreOwnAgents(innerArgs, env = process.env) {
  const own = new Set(String(env.HERMES_OWN_AGENT_IDS ?? '').split(',').map(v => v.trim().toLowerCase()).filter(Boolean));
  if (!own.size || !innerArgs || typeof innerArgs !== 'object') return false;
  const recipients = [];
  for (const key of HERMES_RECIPIENT_KEYS) {
    const v = innerArgs[key];
    if (v == null || v === '') continue;
    for (const item of Array.isArray(v) ? v : [v]) {
      if (typeof item !== 'string' && typeof item !== 'number') return false;
      recipients.push(String(item).trim().toLowerCase());
    }
  }
  return recipients.length > 0 && recipients.every(r => own.has(r));
}

// Josh, 10 Dec 2026: read-only SQL (SELECT / EXPLAIN / SHOW, one statement, no data-modifying CTE) on Supabase execute_sql needs no prompt.
// Deliberately conservative: comments, dollar-quoting, E'' strings, a second statement, INTO, locking clauses, EXPLAIN ANALYZE and any
// write / DDL / admin keyword or side-effecting function outside a string literal all fall back to the existing prompt.
const SQL_WRITE_WORD_RE = /\b(?:insert|update|delete|merge|drop|alter|create|truncate|grant|revoke|copy|into|call|do|execute|prepare|deallocate|vacuum|analyze|analyse|refresh|reindex|cluster|lock|set|reset|listen|notify|unlisten|comment\s+on|security|discard|load|import|nextval|setval|set_config|current_setting|dblink\w*|lo_\w+|pg_(?:terminate_backend|cancel_backend|reload_conf|rotate_logfile|switch_wal\w*|create_\w+|drop_\w+|advisory\w*|read_\w+|ls_\w+|sleep\w*|stat_file|file_\w+)|for\s+(?:update|share|no\s+key\s+update|key\s+share))\b/i;
const SQL_SECRET_IDENT_RE = /\b(?:vault|pg_shadow|pg_authid|secrets?|passw\w*|\w*tokens?|\w*api_?keys?|encrypted_\w+|decrypted_\w+)\b|\bauth\s*\./i;
export function isReadOnlySql(query) {
  if (typeof query !== 'string') return false;
  const sql = query.trim();
  if (!sql || sql.length > 20_000) return false;
  let bare = '';
  for (let i = 0; i < sql.length; i++) {
    const c = sql[i];
    if (c === "'" || c === '"') {
      if (c === "'" && /[eE]$/.test(bare) && !/[\w$]e$/i.test(bare.slice(-2))) return false; // E'..' escape strings
      let j = i + 1;
      for (; j < sql.length; j++) {
        if (sql[j] === c) { if (sql[j + 1] === c) { j++; continue; } break; }
      }
      if (j >= sql.length) return false; // unterminated
      // Single-quoted literals are blanked; double-quoted identifiers keep their (lower-cased) contents so the secret / function / keyword checks still see them.
      bare += c === "'" ? " '' " : ` ${sql.slice(i + 1, j).replace(/""/g, '"').toLowerCase()} `;
      i = j;
      continue;
    }
    if (c === '-' && sql[i + 1] === '-') {
      const nl = sql.indexOf('\n', i + 2);
      const end = nl >= 0 ? nl : sql.length;
      const body = sql.slice(i + 2, end);
      if (body.includes(';') || SQL_WRITE_WORD_RE.test(body) || SQL_SECRET_IDENT_RE.test(body)) return false;
      bare += ' ';
      i = end - 1;
      continue;
    }
    if ((c === '/' && sql[i + 1] === '*') || c === '$' || c === '\\') return false;
    bare += c;
  }
  bare = bare.replace(/;\s*$/, '');
  if (bare.includes(';')) return false;
  const first = /^\s*(\(?\s*)*([a-z]+)/i.exec(bare)?.[2]?.toLowerCase();
  if (!['select', 'explain', 'show', 'with', 'values', 'table'].includes(first)) return false;
  if (first === 'explain' && /\banalyze\b|\banalyse\b/i.test(bare)) return false;
  // Secrets are vital: anything naming the vault, auth schema, role password tables or secret-like columns keeps the prompt.
  if (SQL_SECRET_IDENT_RE.test(bare)) return false;
  return !SQL_WRITE_WORD_RE.test(bare.replace(/^\s*explain\b/i, ''));
}

// Josh, 10 Dec 2026: an MCP PR merge needs no prompt when the repo is named and is not PsychSift, Ward Flow, ai-rules (guards/hooks/hardstops)
// or anything database / production / deploy related. An unnamed or unrecognised repo keeps asking.
const MERGE_ASK_REPO_RE = /(?:psychsift|ward[-_ ]?flow|ai[-_]?rules|database|(?:^|[-_.])db(?:$|[-_.])|supabase|prod|migrat|deploy|railway|infra|hardstop|guard|hook)/i;
export function githubMergeRepoIsNonDeploying(innerArgs) {
  let owner = String(innerArgs?.owner ?? '').trim();
  let repo = String(innerArgs?.repo ?? '').trim();
  if (repo.includes('/') && !owner) [owner, repo] = repo.split('/', 2);
  if (!owner || !repo || !/^[A-Za-z0-9_.-]+$/.test(owner) || !/^[A-Za-z0-9_.-]+$/.test(repo)) return false;
  return !MERGE_ASK_REPO_RE.test(repo);
}


// Josh, 12 Dec 2026: mirrors _verify_github_pr_option_1a in hooks-src/supermemory_hook.py: a PR merge needs no prompt when its changed files (fail closed) contain no owner-gated path.
const OPTION_1A_OWNER_GATE_PATTERNS = [
  /(?:^|\/)supabase\/migrations\/.*\.sql$/i,
  /^hooks-src\//i,
  /^hooks-samples\//i,
  /(?:^|\/)scripts\/(?:prod|estop)\.mjs$/i,
  /^\.github\/workflows\//i,
  /(?:^|\/)hardstops\.[^/]+$/i,
  /(?:^|\/)(?:ward-host-hooks|protect-ward-flow|permanent-delete-guard|command-context|save-before-delete|run-ward-shell-hook|shared-guard-adapter|mail-guard|hermes-mail-guard-adapter|memory-guard|browser-secret-guard|agentvault-mcp|precompact-capsule|paperclip-router|patient-filter|ward-boundary|ward-provider-read-adapter|onepassword-redact|onepassword-redact-hook|estop)\.mjs$/i,
  /(?:^|\/)(?:guard-gmail-send|supermemory_hook|patient_filter|emergency_stop_holds|check-rules-approval|file_tools_write_guards)\.py$/i,
  /(?:^|\/)[^/]*guard[^/]*\.(?:mjs|py)$/i,
  /(?:^|\/)(?:guard-tripwire|stop-all-agents|Set-YoloMode)\.ps1$/i,
  /(?:^|\/)(?:supermemory|guards|sensitive-patterns|yolo-mode|permissions-matrix)\.json$/i,
  /(?:^|\/)PERMISSIONS\.md$/i,
  /(?:^|\/)hard-lines\.md$/i,
  /(?:^|\/)(?:pre-commit|pre-push|rules-approval-signers|CODEOWNERS)$/i,
  /(?:^|\/)(?:rules-approval|rules-approval-review-notify)\.yml$/i,
  /^(?:\.gemini\/settings\.json|\.gemini\/config\/hooks\.json|\.codex\/browser\/config\.toml|\.codex\/hooks\.json|\.claude\/settings\.json|\.github\/codeowners)$/i,
];
export function isGithubOption1aGatedPath(filePath) {
  if (typeof filePath !== 'string') return true;
  let norm = filePath.replace(/\\/g, '/').trim().replace(/^\/+/, '');
  while (norm.startsWith('./')) norm = norm.slice(2);
  if (!norm) return true;
  return OPTION_1A_OWNER_GATE_PATTERNS.some(rx => rx.test(norm));
}
// opts.runGh(args, timeoutMs) -> stdout string (throws on failure) lets tests avoid the network; env SHARED_GUARD_GH_BIN points at a stub gh.
export function verifyGithubPrOption1a(innerArgs, opts = {}) {
  let owner = String(innerArgs?.owner ?? '').trim();
  let repo = String(innerArgs?.repo ?? '').trim();
  if (repo.includes('/') && !owner) [owner, repo] = repo.split('/', 2);
  const prNum = Number.parseInt(String(innerArgs?.pullNumber ?? innerArgs?.pull_number ?? innerArgs?.number ?? ''), 10);
  const ID = /^[A-Za-z0-9_.-]+$/;
  if (!owner || !repo || !(prNum > 0) || !ID.test(owner) || !ID.test(repo)) return { ok: false, reason: 'missing owner/repo/pullNumber' };
  if (owner.toLowerCase() !== 'bigsimmo') return { ok: false, reason: `repository ${owner}/${repo} is outside BigSimmo` };
  const ghBin = process.env.SHARED_GUARD_GH_BIN || (process.platform !== 'win32' && existsSync('/opt/data/bin/gh') ? '/opt/data/bin/gh' : 'gh');
  const run = opts.runGh || ((args, timeout) => execFileSync(ghBin, args, { encoding: 'utf8', timeout, stdio: ['ignore', 'pipe', 'ignore'], windowsHide: true }));
  let parsed;
  try { parsed = JSON.parse(run(['pr', 'view', String(prNum), '--repo', `${owner}/${repo}`, '--json', 'changedFiles,files,state,url'], 5000) || '{}'); } catch { return { ok: false, reason: 'gh pr view failed, timed out or returned invalid JSON' }; }
  if (!parsed || parsed.state !== 'OPEN') return { ok: false, reason: `PR state is ${parsed?.state || 'unknown'}, not OPEN` };
  const files = parsed.files;
  if (!Array.isArray(files) || !files.length) return { ok: false, reason: 'PR changed files could not be verified or list is empty' };
  if (Number.isInteger(parsed.changedFiles) && files.length < 100 && files.length !== parsed.changedFiles) return { ok: false, reason: 'incomplete PR changedFiles listing' };
  if (files.some(f => f && typeof f === 'object' && f.changeType && !['ADDED', 'MODIFIED', 'DELETED'].includes(f.changeType))) return { ok: false, reason: 'PR contains renamed or unclassified file changes' };
  let paths = files.map(f => (f && typeof f === 'object' ? f.path : f));
  if (files.length >= 100) {
    try {
      paths = String(run(['api', '--paginate', `repos/${owner}/${repo}/pulls/${prNum}/files`, '--jq', '.[] | [.filename, .previous_filename // ""] | @tsv'], 8000) || '')
        .split(/\r?\n/).flatMap(l => l.split('\t')).filter(Boolean);
    } catch { return { ok: false, reason: 'PR has >=100 files and full file list could not be paginated' }; }
    if (!paths.length) return { ok: false, reason: 'PR has >=100 files and returned empty list' };
  }
  const gated = paths.filter(p => isGithubOption1aGatedPath(p));
  if (gated.length) return { ok: false, reason: `owner-gated files modified (${gated.slice(0, 3).join(', ')})` };
  return { ok: true, reason: '' };
}

function parseMcpServerTarget(mcpPayload, rawTool = '') {
  const toolName = String(mcpPayload?.tool_name ?? '').trim();
  const innerArgs = mcpPayload?.tool_input && typeof mcpPayload.tool_input === 'object' && !Array.isArray(mcpPayload.tool_input)
    ? mcpPayload.tool_input
    : {};
  const rawLower = String(rawTool ?? '').trim().toLowerCase();
  let server = '';
  let target = rawLower;
  let targetRaw = String(rawTool ?? '').trim();
  if (toolName.startsWith('mcp__')) {
    const parts = toolName.split('__');
    if (parts.length > 2) {
      server = parts[1].toLowerCase();
      targetRaw = parts.slice(2).join('__');
      target = targetRaw.toLowerCase();
    }
  }
  return { toolName, innerArgs, rawLower, server, target, targetRaw };
}

// Josh, 10 Dec 2026: production writes through MCP tool servers are classified for the hardstops audit log (the signed "prod open" window was deleted, Josh 19 Dec 2026). This only CLASSIFIES a call
// (action + scope) so the main hook can hand it to the existing hardstops check (evaluateHardstops); it does not
// decide anything itself. Reads, read-only SQL, Supabase dev-branch operations and Railway calls naming a non-production environment return null.
// Cloudflare has no environment notion, so every Cloudflare write is treated as production. Supabase apply_migration is classified db_migration; the signed per-migration approval was deleted too, so it is logged like any other production write (the ask below still applies).
const SUPABASE_NON_PROD_TARGETS = new Set(['create_branch', 'delete_branch', 'rebase_branch', 'reset_branch', 'submit_feedback', 'delete_feedback', 'generate_typescript_types']);
const SUPABASE_READ_ALLOW_RE = /^(?:list_|get_|search_|read_|describe_|query_logs$)/i;
const SUPABASE_SECRET_RE = /secret|credential|password|passwd|private[-_]?key|api[-_]?key/i;
export function mcpProductionOperation(mcpPayload, rawTool = '') {
  const { server, target, targetRaw, innerArgs } = parseMcpServerTarget(mcpPayload, rawTool);
  if (!server || !String(mcpPayload?.tool_name ?? '').startsWith('mcp__')) return null;
  if (server === 'supabase_mcp' || server === 'supabase' || /^supabase[_-]?/i.test(server)) {
    if (/secret/i.test(target) || (SUPABASE_READ_ALLOW_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw) && !SUPABASE_SECRET_RE.test(target)) || SUPABASE_NON_PROD_TARGETS.has(target)) return null;
    if (target === 'execute_sql' && isReadOnlySql(innerArgs.query)) return null;
    // A migration keeps the stricter existing rule: a signed per-migration approval, even inside an open window.
    if (/migration/i.test(target)) return { action: 'db_migration', scope: 'supabase' };
    return { action: /deploy/i.test(target) ? 'prod_deploy' : 'prod_write', scope: 'supabase' };
  }
  if (server === 'railway_mcp' || server === 'railway') {
    if (!isRailwayWriteTarget(target) || railwayWriteIsNonProduction(target, innerArgs)) return null;
    return { action: /deploy/i.test(target) ? 'prod_deploy' : 'prod_write', scope: 'railway' };
  }
  if (isCloudflareServer(server) && cloudflareTargetIsWrite(target, innerArgs) && !cloudflareNamesNonProduction(target, innerArgs)) {
    return { action: /deploy/i.test(target) ? 'prod_deploy' : 'prod_write', scope: 'cloudflare' };
  }
  return null;
}

function isRailwayWriteTarget(target) {
  return RAILWAY_WRITE_TOOLS.has(target) || /^(?:create|delete|update|rename|deploy|redeploy|restart|set|purge|reset|connect|discard|retry|generate|test)-/i.test(target);
}
// Josh, 10 Dec 2026: the Cloudflare Developer Platform server (cloudflare_developer_platform) names its tools d1_database_query,
// kv_namespace_create, r2_bucket_delete, hyperdrive_config_edit and so on, so the server match is by prefix and write detection also
// covers a create/delete/edit/update suffix and non-read-only D1 SQL. An explicit HTTP GET on `execute` stays a read.
function isCloudflareServer(server) {
  return server === 'cloudflare_cloudflare' || server === 'cloudflare' || /^cloudflare[_-]/i.test(server);
}
// Josh, 13 Dec 2026 (batch A): a Cloudflare write whose target clearly NAMES a non-production resource (worker / script / route / zone / database / bucket / namespace
// with a dev, staging, stage, test, preview, sandbox, scratch or tmp name part, and no prod / live / main / master / release part) no longer asks or needs the prod window.
// The opaque API `execute`, anything secret / token related and calls that name no resource keep the ask. Mirror: _cloudflare_names_non_production in supermemory_hook.py.
const CLOUDFLARE_NONPROD_TOKENS = new Set(['dev', 'staging', 'stage', 'test', 'preview', 'sandbox', 'scratch', 'tmp']);
const CLOUDFLARE_PROD_TOKENS = new Set(['prod', 'production', 'live', 'main', 'master', 'release']);
const CLOUDFLARE_NAME_KEYS = ['name', 'script_name', 'scriptName', 'worker_name', 'workerName', 'database_name', 'databaseName', 'db_name', 'bucket_name', 'bucketName', 'title', 'namespace_name', 'route', 'pattern', 'zone', 'zone_name', 'hostname'];
export function cloudflareNamesNonProduction(target, innerArgs) {
  if (target === 'execute' || /secret|token|credential|api[-_]?key|password/i.test(target)) return false;
  if (!innerArgs || typeof innerArgs !== 'object') return false;
  const names = CLOUDFLARE_NAME_KEYS.map(k => innerArgs[k]).filter(v => typeof v === 'string' && v.trim());
  if (!names.length) return false;
  return names.every(n => {
    const tokens = n.replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
    return tokens.some(t => CLOUDFLARE_NONPROD_TOKENS.has(t)) && !tokens.some(t => CLOUDFLARE_PROD_TOKENS.has(t));
  });
}
function cloudflareTargetIsWrite(target, innerArgs) {
  if (target === 'execute') {
    return !(String(innerArgs.method ?? '').trim().toUpperCase() === 'GET' && !innerArgs.code && !innerArgs.script);
  }
  if (/^(?:create|delete|update|set|deploy|purge|put|post)[_-]/i.test(target)) return true;
  if (/[_-](?:create|delete|edit|update|deploy|purge|put)$/i.test(target)) return true;
  if (target === 'd1_database_query') return !isReadOnlySql(innerArgs.sql ?? innerArgs.query);
  return false;
}

// Josh, 10 Dec 2026: billing and top-up actions always prompt, on any MCP server (known, unknown or a Composio slug). Judged on the tool
// or slug NAME: plain reads (list/get/read/... first word) stay allowed, and whole words only ("credential" is not "credit").
const BILLING_READ_FIRST = new Set(['list', 'get', 'read', 'search', 'find', 'fetch', 'describe', 'show', 'view', 'query', 'check', 'count', 'retrieve', 'download', 'preview', 'estimate', 'calculate', 'lookup', 'status']);
const BILLING_READ_COMPACT_RE = /^(?:list|get|read|search|find|fetch|describe|show|view|query|check(?!out)|count|retrieve|download|preview|estimate|calculate|lookup|status)/;
export function billingNameHit(name) {
  const spaced = String(name ?? '').replace(/([a-z0-9])([A-Z])/g, '$1_$2').replace(/([A-Z]+)([A-Z][a-z])/g, '$1_$2').toLowerCase();
  const tokens = spaced.split(/[^a-z0-9]+/).filter(Boolean);
  if (!tokens.length) return false;
  // An ALL-CAPS slug (Composio style, e.g. STRIPE_LIST_PAYMENT_METHODS) leads with the provider, so its operation verb is the second word.
  const providerSlug = /^[A-Z0-9]+(?:_[A-Z0-9]+)+$/.test(String(name ?? ''));
  if (BILLING_READ_FIRST.has(tokens[0]) || (providerSlug && BILLING_READ_FIRST.has(tokens[1])) || (tokens.length === 1 && BILLING_READ_COMPACT_RE.test(tokens[0]))) return false;
  const has = (...words) => words.some(w => tokens.includes(w));
  // Josh, 19 Dec 2026 (guard strip): only a money provider (Stripe, Paddle, billing, invoice, subscription, checkout session, payment
  // method, top-up, a credits purchase, a plan upgrade) or an explicit money noun hits. A bare pay / buy / credit / charge no longer does.
  // HARDSTOPS_STRICT=1 restores the 13 Dec word list (billingNameHitStrict). Mirror: _billing_name_hit in supermemory_hook.py.
  if (strictHardstops()) return billingNameHitStrict(tokens);
  if (tokens.length === 1 && /(?:billing|topup)/.test(tokens[0])) return true;
  if (has('stripe', 'paddle', 'billing', 'topup', 'subscribe')) return true;
  if (has('checkout') && has('session', 'sessions', 'create') && !has('branch', 'ref', 'commit', 'tag', 'repo', 'repository', 'file', 'files', 'pr', 'pull', 'worktree')) return true;
  if (tokens.some((t, i) => t === 'top' && tokens[i + 1] === 'up')) return true;
  if (has('invoice', 'invoices') && has('create', 'send', 'pay', 'finalize', 'finalise', 'issue', 'charge')) return true;
  if (has('credit', 'credits') && has('purchase', 'buy', 'top', 'topup', 'recharge', 'load', 'fund', 'add')) return true;
  if (has('credit', 'debit') && has('card', 'cards')) return true;
  if (has('buy', 'purchase', 'pay') && has('plan', 'plans', 'subscription', 'seat', 'seats', 'license', 'licence', 'licenses', 'order', 'invoice', 'credits', 'domain', 'domains')) return true;
  if (has('upgrade', 'downgrade') && has('plan', 'subscription', 'tier', 'account', 'license', 'seat', 'seats', 'storage', 'quota')) return true;
  if (has('subscription', 'subscriptions') && has('change', 'switch', 'update', 'modify', 'cancel', 'create', 'start', 'renew', 'upgrade', 'downgrade', 'set')) return true;
  if (has('payment', 'payments') && has('method', 'methods', 'source', 'intent', 'link', 'create', 'make', 'send', 'submit', 'process', 'capture', 'authorize', 'add', 'update', 'set', 'confirm', 'initiate', 'execute')) return true;
  if (has('charge', 'charges') && has('payment', 'card', 'customer', 'invoice')) return true;
  return false;
}
// The 13 Dec 2026 (batch A) word list, kept for HARDSTOPS_STRICT=1.
function billingNameHitStrict(tokens) {
  const has = (...words) => words.some(w => tokens.includes(w));
  if (tokens.length === 1 && /(?:billing|topup)/.test(tokens[0])) return true;
  if (has('checkout') && has('session', 'sessions', 'create') && !has('branch', 'ref', 'commit', 'tag', 'repo', 'repository', 'file', 'files', 'pr', 'pull', 'worktree')) return true;
  if (has('billing', 'topup', 'subscribe', 'buy', 'purchase', 'pay')) return true;
  if (tokens.some((t, i) => t === 'top' && tokens[i + 1] === 'up')) return true;
  if (has('credit', 'credits') && has('add', 'purchase', 'buy', 'top', 'topup', 'recharge', 'load', 'fund', 'grant', 'redeem', 'apply', 'card')) return true;
  if (has('upgrade', 'downgrade') && has('plan', 'subscription', 'tier', 'account', 'license', 'seat', 'seats', 'storage', 'quota')) return true;
  if (has('subscription', 'subscriptions') && has('change', 'switch', 'update', 'modify', 'cancel', 'create', 'start', 'renew', 'upgrade', 'downgrade', 'set')) return true;
  if (has('payment', 'payments') && has('method', 'methods', 'source', 'intent', 'link', 'create', 'make', 'send', 'submit', 'process', 'capture', 'authorize', 'add', 'update', 'set', 'confirm', 'initiate', 'execute')) return true;
  if (has('charge', 'charges') && has('create', 'capture', 'make', 'add', 'submit')) return true;
  return false;
}
function composioSlugNames(innerArgs) {
  const out = [];
  const add = v => { if (typeof v === 'string' && v.trim()) out.push(v.trim()); };
  const visit = item => {
    if (!item || typeof item !== 'object') return;
    add(item.tool_slug); add(item.toolSlug); add(item.slug); add(item.action);
  };
  visit(innerArgs);
  for (const key of ['tools', 'actions', 'calls']) if (Array.isArray(innerArgs[key])) innerArgs[key].forEach(visit);
  return out;
}
export function mcpBillingActionReason(mcpPayload, rawTool = '') {
  const { server, targetRaw, innerArgs } = parseMcpServerTarget(mcpPayload, rawTool);
  if (!String(mcpPayload?.tool_name ?? '').startsWith('mcp__') || !server || server === 'supermemory') return null;
  const hit = [targetRaw, ...composioSlugNames(innerArgs)].find(billingNameHit);
  return hit ? `MCP tool '${hit}' on '${server}' looks like a billing, top-up or payment action and always requires Josh's confirmation.` : null;
}

// Josh, 19 Dec 2026 (guard strip: "having to click yes on paperclip"): only key, secret, token, CLI-auth and board-API-key routes stay
// Josh's. Approval decisions, agent-instruction rewrites, invites, join requests, trust rules, permissions and tool policies no longer ask.
// HARDSTOPS_STRICT=1 restores the 13 Dec route list. Mirror: _is_sensitive_paperclip_action in supermemory_hook.py.
const PAPERCLIP_SENSITIVE_TARGET_RE = /(?:^|[_-])(?:api[_-]?keys?|secrets?|tokens?)$/i;
const PAPERCLIP_SENSITIVE_TARGET_STRICT_RE = /(?:^|[_-])(?:paperclip[_-]?)?(?:approval[_-]?decision|update[_-]?agent[_-]?instructions)$|^paperclipapprovaldecision$/i;
// Decode %-escapes and drop fragments and stray spaces before matching, so "/api%2Dkeys", "/keys#x" or "/keys " still match.
function paperclipRoute(value) {
  let s = String(value).trim();
  for (let i = 0; i < 3; i += 1) { try { const d = decodeURIComponent(s); if (d === s) break; s = d; } catch { break; } }
  return s.replace(/#.*$/s, '').trim();
}
const PAPERCLIP_SENSITIVE_PATH_RE =
  /(?:^|\/)(?:board-api-keys|(?:api[-_]?)?(?:keys?|secrets?|tokens?)|setup-secret|setup-token-login-sessions|user-secrets|rotate-secret)(?:\/|\?|$)|\/cli-auth\/challenges\/[^/?]+\/(?:approve|reject)\b|\/agents\/[^/?]+\/claim-api-key\b|\/secret-proposals\/[^/?]+\/(?:approve|reject|request-revision|resubmit)\b|\/tools\/connections(?:\/|\?|$)/i;
const PAPERCLIP_SENSITIVE_PATH_STRICT_RE =
  /(?:^|\/)(?:board-api-keys|(?:api[-_]?)?(?:keys?|secrets?|tokens?)|board-claim|invites?|setup-secret|setup-token-login-sessions|trust-rules|user-secrets|rotate-secret)(?:\/|\?|$)|\/(?:approvals|cli-auth\/challenges|join-requests|agents|secret-proposals)\/[^/?]+\/(?:approve|reject|request-revision|resubmit|claim-api-key)\b|\/(?:agents|members)\/[^/?]+\/permissions\b|\/tools\/(?:policies|profiles|connections)(?:\/|\?|$)/i;

function isSensitivePaperclipAction(target, innerArgs) {
  const strict = strictHardstops();
  if ((strict ? PAPERCLIP_SENSITIVE_TARGET_STRICT_RE : PAPERCLIP_SENSITIVE_TARGET_RE).test(target)) return true;
  const pathRe = strict ? PAPERCLIP_SENSITIVE_PATH_STRICT_RE : PAPERCLIP_SENSITIVE_PATH_RE;
  // Check every route-bearing field: an empty or harmless `path` must not hide a sensitive `url`.
  return [innerArgs?.path, innerArgs?.url, innerArgs?.endpoint, innerArgs?.route, innerArgs?.uri]
    .some((v) => v != null && pathRe.test(paperclipRoute(v)));
}

// Josh, 12 Dec 2026: a vital ask that cannot be shown is still denied, but the agent is told to park the task for Josh and the action is queued (best effort, never throws).
export const PARK_FOR_JOSH = ' PARK FOR JOSH: do not retry another way. Mark your task blocked and assigned to Josh (Paperclip) naming this action (no secrets or patient details), then carry on with other work.';
export function parkForJosh(reason, tool = '') {
  try {
    const file = guardPathOverride('SHARED_GUARD_NEEDS_JOSH_PATH') || path.join(process.env.LOCALAPPDATA || path.join(os.homedir(), 'AppData', 'Local'), 'hermes', 'run', 'needs-josh.jsonl');
    mkdirSync(path.dirname(file), { recursive: true });
    appendFileSync(file, JSON.stringify({ ts: new Date().toISOString(), host: HOST, tool: String(tool ?? ''), reason: String(reason ?? '').slice(0, 300) }) + '\n');
  } catch { /* best effort */ }
  return `${reason}${PARK_FOR_JOSH}`;
}
// Josh, 12 Dec 2026: the shared headless deny text for a vital ask (used by the MCP and CLI mail/calendar paths).
const headlessVitalDeny = (msg, tool) => parkForJosh(`BLOCKED: ${msg} This host/mode cannot show an approval prompt.`, tool);

// Core 3: a tool that looks up, searches or opens a patient record. Mirror: _is_patient_lookup_tool in supermemory_hook.py.
const PATIENT_LOOKUP_TOOL_RE = /patients?[-_ ]?(?:lookup|look[-_]up|search|records?|details|find)(?:$|[-_])/i;
export function isPatientLookupTool(toolName) {
  const base = String(toolName ?? '').split('__').at(-1).replace(/([a-z0-9])([A-Z])/g, '$1_$2');
  return PATIENT_LOOKUP_TOOL_RE.test(base);
}
// G13 (Josh, 19 Dec 2026): "One yes from you covers lookups for that one job. Changing or sharing a patient record always asks
// you directly. Results are still masked before being stored." A job is the task or session id the host passes with the call.
// Josh's yes is recorded by his approval route (recordLookupJobGrant, or scripts/record-guard-approval.mjs) in guard state under
// the Hermes run folder, which agents can read but never write. A grant covers read-only lookups for that job id only, and expires.
// Changing or sharing a patient record (isPatientWriteTool) is never covered. HARDSTOPS_STRICT=1 restores asking on every lookup.
// Local log line for an allowed patient lookup: tool name, time and host only. Never the query text or patient details. Best effort.
export function logPatientLookup(toolName) {
  const name = String(toolName ?? '').replace(/[^\w.:@-]/g, '_').slice(0, 120);
  const line = `${new Date().toISOString()} ${HOST} patient-lookup-allowed ${name}\n`;
  for (const target of defaultLogTargets()) {
    try {
      mkdirSync(path.dirname(target), { recursive: true });
      appendFileSync(target, line);
      return;
    } catch { /* try next target */ }
  }
}
const PATIENT_WRITE_TOOL_RE =/patients?[-_ ]?(?:records?[-_ ]?)?(?:update|edit|change|modify|write|save|create|add|delete|remove|merge|share|send|export|forward|post|upload|set)(?:$|[-_])/i;
export function isPatientWriteTool(toolName) {
  const base = String(toolName ?? '').split('__').at(-1).replace(/([a-z0-9])([A-Z])/g, '$1_$2');
  return PATIENT_WRITE_TOOL_RE.test(base) || /(?:^|[-_])(?:update|edit|change|modify|write|save|share|send|export|forward|delete|merge)[-_]?patients?(?:[-_]?records?)?(?:$|[-_])/i.test(base);
}
export function lookupJobsPath(env = process.env, home = os.homedir()) {
  return guardPathOverride('SHARED_GUARD_LOOKUP_JOBS', env) || path.join(hermesBaseDir(env, home), 'run', 'lookup-jobs.json');
}
export function lookupJobIdOf(payload, env = process.env) {
  const input = payload && typeof payload === 'object' ? payload : {};
  const extra = input.extra && typeof input.extra === 'object' ? input.extra : {};
  const raw = [input.job_id, input.jobId, input.task_id, input.taskId, extra.kanban_task_id, input.session_id, input.sessionId, input.conversationId, input.conversation_id, env.SHARED_GUARD_JOB_ID, env.SHARED_GUARD_SESSION_ID]
    .find(v => typeof v === 'string' && v.trim() || typeof v === 'number');
  const id = String(raw ?? '').trim();
  return /^[\w.:@-]{1,160}$/.test(id) ? id : '';
}
export function lookupJobGranted(payload, { env = process.env, home = os.homedir(), now = Date.now() } = {}) {
  if (String(env.HARDSTOPS_STRICT ?? '').trim() === '1') return false;
  const job = lookupJobIdOf(payload, env);
  if (!job) return false;
  try {
    const doc = JSON.parse(readFileSync(lookupJobsPath(env, home), 'utf8'));
    const entry = Array.isArray(doc?.jobs) ? doc.jobs.find(j => j && j.job_id === job) : null;
    const until = Date.parse(entry?.expires_at ?? '');
    // A grant never lives longer than LOOKUP_GRANT_MAX_HOURS from now, whatever the file says (Codex, PR 721).
    return Boolean(entry) && Number.isFinite(until) && until > now && until <= now + LOOKUP_GRANT_MAX_HOURS * 3600_000;
  } catch { return false; }
}
export const LOOKUP_GRANT_MAX_HOURS = 12;
/** Records Josh's one yes for one job's lookups. Called by his approval route, never by an agent. Life: 12 hours at most. */
export function recordLookupJobGrant(jobId, { env = process.env, home = os.homedir(), now = Date.now(), hours = LOOKUP_GRANT_MAX_HOURS } = {}) {
  if (!(Number.isFinite(hours) && hours > 0 && hours <= LOOKUP_GRANT_MAX_HOURS)) throw new Error(`lookup grant hours must be more than 0 and at most ${LOOKUP_GRANT_MAX_HOURS}`);
  const id = String(jobId ?? '').trim();
  if (!/^[\w.:@-]{1,160}$/.test(id)) throw new Error('lookup job id must be a task or session id');
  const file = lookupJobsPath(env, home);
  let doc = {};
  try { doc = JSON.parse(readFileSync(file, 'utf8')) ?? {}; } catch { doc = {}; }
  const jobs = (Array.isArray(doc.jobs) ? doc.jobs : []).filter(j => j && j.job_id !== id && Date.parse(j.expires_at ?? '') > now);
  jobs.push({ job_id: id, granted_at: new Date(now).toISOString(), expires_at: new Date(now + hours * 3600_000).toISOString() });
  mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.${process.pid}.tmp`;
  writeFileSync(tmp, JSON.stringify({ jobs }, null, 2) + '\n');
  renameSync(tmp, file);
  return jobs[jobs.length - 1];
}
export const PATIENT_WRITE_REASON = 'Changing or sharing a patient record always needs Josh\'s direct yes, every time (hard line: patient data needs his yes). '
  + 'Ask Josh first; show the UMRN only, never a name.';
export const PATIENT_LOOKUP_REASON = 'Looking up a patient record is Josh\'s call (hard line: patient data needs his yes). '
  + 'Ask Josh first; show the UMRN only, never a name.';

export function nonSupermemoryMcpDecision(mcpPayload, rawTool = '', opts = {}) {
  const decision = nonSupermemoryMcpDecisionBase(mcpPayload, rawTool, opts);
  // Josh, 10 Dec 2026: the billing ask never replaces an existing deny; it only adds an ask where the base policy allowed or asked.
  if (decision?.decision === 'deny') return decision;
  // Permanent-delete class (permanent-delete-guard.mjs): asks whatever the environment or resource name, and overrides
  // the non-production and allow results above. A fault here leaves the earlier decision standing.
  let permanent = null;
  try { permanent = permanentDeleteToolReason(mcpPayload?.tool_name, mcpPayload?.tool_input); } catch {}
  if (permanent && decision?.decision !== 'ask') {
    if (opts.canAsk) return { decision: 'ask', vital: true, reason: permanent };
    return { decision: 'deny', vital: true, reason: headlessVitalDeny(permanent, mcpPayload?.tool_name) };
  }
  const reason = mcpBillingActionReason(mcpPayload, rawTool);
  if (!reason) return decision;
  if (opts.canAsk) return { decision: 'ask', vital: true, reason };
  return { decision: 'deny', vital: true, reason: headlessVitalDeny(reason, mcpPayload?.tool_name) }; // Josh, 12 Dec 2026: park for Josh
}

// Josh, 19 Dec 2026: the one-step undo for the full-autonomy loosening (same switch as hardstops.mjs).
export function strictHardstops(env = process.env) {
  return String(env?.HARDSTOPS_STRICT ?? '').trim() === '1';
}
// Deletes that cannot be undone stay Josh's even under full autonomy (core 7). Josh, 19 Dec 2026 (guard strip): only an explicit list
// of irreversible targets counts: a service, volume, database (or a database branch), bucket, project, backup, environment or repo,
// and SQL that drops or truncates (or DELETE FROM with no WHERE). Re-creatable things (webhook, domain, monitor, automation, trigger,
// tcp-proxy, index, feedback, notebook, comment, cron, variable, label, deployment, sandbox, feature flag ...) no longer ask.
// Mirror: _is_irreversible_infra_delete in supermemory_hook.py.
const IRREVERSIBLE_DELETE_VERBS = new Set(['delete', 'destroy', 'drop', 'purge', 'remove']);
const IRREVERSIBLE_TARGET_NOUNS = new Set([
  'service', 'services', 'volume', 'volumes', 'database', 'databases', 'db', 'dbs', 'bucket', 'buckets', 'project', 'projects',
  'backup', 'backups', 'environment', 'environments', 'repo', 'repos', 'repository', 'repositories', 'worker', 'workers',
  'zone', 'zones', 'd1', 'kv', 'namespace', 'namespaces', 'r2', 'table', 'tables', 'schema', 'schemas',
]);
const REVERSIBLE_TARGET_NOUNS = new Set([
  'webhook', 'webhooks', 'domain', 'domains', 'monitor', 'monitors', 'automation', 'automations', 'trigger', 'triggers',
  'tcp', 'proxy', 'proxies', 'index', 'indexes', 'indices', 'feedback', 'notebook', 'notebooks', 'comment', 'comments', 'cron',
  'crons', 'variable', 'variables', 'label', 'labels', 'deployment', 'deployments', 'sandbox', 'sandboxes', 'flag', 'flags',
  'feature', 'hook', 'hooks', 'inbound', 'secret', 'secrets', 'file', 'files', 'page', 'pages', 'branch', 'branches', 'ref',
  'refs', 'alert', 'rule', 'rules', 'dashboard', 'dashboards', 'uptime', 'dsn', 'team', 'member', 'members', 'task', 'tasks',
  'object', 'objects', 'memory', 'memories', 'draft', 'drafts', 'event', 'events', 'extension', 'extensions', 'cache', 'cdn',
]);
// Any DROP or TRUNCATE (index, role, policy, comment-split forms included) and DELETE FROM with no WHERE.
const IRREVERSIBLE_SQL_RE = /\b(?:drop|truncate)\b|\bdelete\s+from\b(?![^;]*\bwhere\b)/i;
export function irreversibleDeleteTargetHit(target) {
  const tokens = String(target || '').replace(/([a-z0-9])([A-Z])/g, '$1_$2').toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  if (!tokens.some(t => IRREVERSIBLE_DELETE_VERBS.has(t))) return false;
  const nouns = tokens.filter(t => !IRREVERSIBLE_DELETE_VERBS.has(t));
  // A bare delete verb with no object named (`delete`, `purge`) cannot be shown to be re-creatable, so it still counts.
  if (!nouns.length) return true;
  // The object of the delete is its last noun (drop-database-index deletes an index; delete-service-backup deletes a backup).
  const last = nouns[nouns.length - 1];
  if (REVERSIBLE_TARGET_NOUNS.has(last)) return false;
  return nouns.some(t => IRREVERSIBLE_TARGET_NOUNS.has(t));
}
export function isIrreversibleInfraDelete(target, innerArgs = {}) {
  const t = String(target || '');
  if (['delete_branch', 'reset_branch', 'rebase_branch', 'create_branch'].includes(t)) return false;
  if (strictHardstops() ? /(?:^|[-_])(?:delete|destroy|drop|purge|remove)(?:$|[-_])/i.test(t) : irreversibleDeleteTargetHit(t)) return true;
  const sql = [innerArgs?.query, innerArgs?.sql, innerArgs?.statement].filter(v => typeof v === 'string').join('\n');
  // Strip SQL comments first so `delete/**/from t` or a commented-out WHERE cannot hide an unbounded delete.
  const bare = sql.replace(/\/\*[\s\S]*?(?:\*\/|$)/g, ' ').replace(/--[^\n]*/g, ' ');
  return Boolean(sql) && (IRREVERSIBLE_SQL_RE.test(sql) || IRREVERSIBLE_SQL_RE.test(bare));
}

// Core content filter reasons that are not patient data (patient-filter.mjs CORE_REASONS); kept here so this module needs no
// static import of the filter (main() injects checkObjectPatientData).
const CORE_FILTER_NON_PATIENT = new Set(['secret', 'card_number', 'bank_account', 'tax_file_number', 'medicare_number', 'passport_number']);
function describeCoreReasons(reasons) {
  const words = { secret: 'a secret (password, key or token)', card_number: 'a card number', bank_account: 'a bank account number',
    tax_file_number: 'a tax file number', medicare_number: 'a Medicare number', passport_number: 'a passport number' };
  return [...new Set(reasons.map(r => words[r]).filter(Boolean))].join(', ') || 'protected details';
}

function nonSupermemoryMcpDecisionBase(mcpPayload, rawTool = '', { canAsk = false, checkObjectPatientData = null, colabPrivacyDecision = null, runGh = null } = {}) {
  const parsedMcp = parseMcpServerTarget(mcpPayload, rawTool);
  const { toolName, innerArgs, rawLower, server } = parsedMcp;
  let { target, targetRaw } = parsedMcp;
  if (server === 'supermemory' || /^mcp__supermemory__/i.test(toolName) || (!server && /supermemory/i.test(target))) {
    return null;
  }
  if (!toolName.startsWith('mcp__') && rawLower !== 'list_resources' && rawLower !== 'read_resource') {
    return null;
  }

  const askOrOpen = (reason, { vital = true } = {}) => {
    if (canAsk) return { decision: 'ask', vital, reason };
    if (vital) {
      return {
        decision: 'deny',
        vital: true,
        reason: headlessVitalDeny(reason, mcpPayload?.tool_name), // Josh, 12 Dec 2026: park for Josh
      };
    }
    return {
      decision: 'allow',
      vital: false,
      caution: `GUARD-ALERT (non-vital headless allow): ${reason}`,
    };
  };
  const askOrDeny = reason => askOrOpen(reason, { vital: true });
  // Josh, 11 Dec 2026: one patient rule for every write (a UMRN/MRN number near a likely patient name). These hosts can
  // only allow or deny, so they refuse and tell the agent to mask the details; Claude Code masks them itself.
  const denyIfStoreSendPhi = (label, tier = 'paperclip_write') => {
    // main() always injects checkObjectPatientData via siblingUrl('patient-filter.mjs'); only direct unit calls omit it.
    if (typeof checkObjectPatientData !== 'function') return null;
    // JOSA-979 (privacy fails closed): a filter that throws refuses the write with a clear reason instead of letting it through unchecked.
    let phi;
    try {
      phi = checkObjectPatientData(mcpPayload?.tool_input, { tier });
    } catch (err) {
      return {
        decision: 'deny',
        hard: true,
        reason: `BLOCKED: Patient filter (${label}) could not run (${err?.name || 'Error'}), so this write is refused (privacy checks fail closed). Retry once the filter is available.`,
      };
    }
    if (!phi.blocked) return null;
    // Josh, 19 Dec 2026 13:51 AWST: the one core content filter (secrets, card/bank, TFN/Medicare/passport, UMRN next to a name).
    const coreOnly = phi.reasons.every(r => CORE_FILTER_NON_PATIENT.has(r));
    const reasonText = coreOnly
      ? `BLOCKED: Core content filter (${label}): found ${describeCoreReasons(phi.reasons)} (${phi.reasons.join(', ')}). Remove it and send it again.`
      : `BLOCKED: Patient filter (${label}): a UMRN/MRN number is next to a likely patient name (${phi.reasons.join(', ')}). `
        + 'Replace the name and number with "[patient details removed]" and send it again; a bare number or a name on its own is fine.';
    return {
      decision: 'deny',
      hard: true,
      reason: reasonText,
    };
  };

  if (rawLower === 'list_resources' || rawLower === 'read_resource') {
    return { decision: 'allow' };
  }

  // Core 3 (Josh's hard line: patient data needs his yes). Looking up a patient record (mail_patient_lookup on the Josh Personal MCP
  // gateway, outlook-local patient_lookup, any other *patient_lookup* tool) asks; a host that cannot ask refuses with the reason.
  // G13: a change or share of a patient record always asks; a read-only lookup passes when Josh's one yes covers this job.
  if (isPatientWriteTool(toolName)) return askOrDeny(PATIENT_WRITE_REASON);
  // Josh, 21 Dec 2026 (privacy batch, item 5): a read-only patient lookup is allowed without asking and each call is logged locally
  // (time, host, tool name only: never the query or patient details). HARDSTOPS_STRICT=1 restores asking.
  if (isPatientLookupTool(toolName)) {
    if (strictHardstops() && !lookupJobGranted(mcpPayload)) return askOrDeny(PATIENT_LOOKUP_REASON);
    logPatientLookup(toolName);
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
    const isCrosswalkRead =
      (READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw))
      || (target === 'mail' && ['list', 'read', 'get', 'search', 'inbox', 'status'].includes(String(innerArgs.action ?? '').trim().toLowerCase()));
    if (!isCrosswalkRead) {
      const phiDeny = denyIfStoreSendPhi('Crosswalk write');
      if (phiDeny) return phiDeny;
    }
    // Josh, 13 Dec 2026 (batch A): Crosswalk 'remove' (leaving or removing channel membership) no longer asks; the patient filter above still runs.
    return { decision: 'allow' };
  }

  if (server === 'gcloud-mcp' || server === 'gcloud_mcp') {
    if (target === 'run_gcloud_command' || target === 'run_gcloud') {
      // Josh, 19 Dec 2026 (guard strip): gcloud changes are allowed; only billing and secrets (Secret Manager, KMS, keys, credentials)
      // still ask. HARDSTOPS_STRICT=1 restores the 13 Dec allow-list (isGcloudAllowedChange) as the one-step undo.
      if (isReadonlyGcloud(innerArgs) || isNoCostGcloudChange(innerArgs) || isPaperclipVmOp(innerArgs)) return { decision: 'allow' };
      if (strictHardstops()) {
        return isGcloudAllowedChange(innerArgs)
          ? { decision: 'allow' }
          : askOrDeny('Mutating or sensitive gcloud MCP command requires Josh\'s confirmation (HARDSTOPS_STRICT).');
      }
      return isGcloudBillingOrSecret(innerArgs)
        ? askOrDeny('gcloud billing, secret, key or credential command requires Josh\'s confirmation.')
        : { decision: 'allow' };
    }
    if (READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw)) {
      return { decision: 'allow' };
    }
    if (strictHardstops() || GCLOUD_BILLING_SECRET_NAME_RE.test(targetRaw)) return askOrDeny(`gcloud MCP tool '${target}' requires Josh's confirmation.`);
    return { decision: 'allow' };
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
    if (SUPABASE_READ_ALLOW_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw) && !SUPABASE_SECRET_RE.test(target)) {
      return { decision: 'allow' };
    }
    // Josh, 10 Dec 2026: read-only SQL through execute_sql is allowed (see isReadOnlySql); everything else below is unchanged.
    if (target === 'execute_sql' && isReadOnlySql(innerArgs.query)) return { decision: 'allow' };
    const phiDeny = denyIfStoreSendPhi('Supabase write');
    if (phiDeny) return phiDeny;
    // Josh, 13 Dec 2026 (batch A): Supabase BRANCH operations (create / reset / rebase / delete a development branch) no longer ask. The payload cannot show whether
    // a branch project ref is in use, so apply_migration / execute_sql / merge_branch keep their ask (and the production window); the Ward isolation deny above is unchanged.
    if (['create_branch', 'reset_branch', 'rebase_branch', 'delete_branch'].includes(target)) return { decision: 'allow' };
    // Josh, 19 Dec 2026 09:55 AWST ("agents can merge any PR and deploy without asking me"): Supabase writes, SQL, migrations and deploys
    // no longer ask. Secrets, the Ward Flow isolation and the patient filter above still apply; billing-named tools still ask
    // (mcpBillingActionReason); deletes that cannot be undone (dropping or truncating tables, deleting a project) stay Josh's.
    if (isIrreversibleInfraDelete(target, innerArgs)) return askOrDeny(`Supabase action '${target}' deletes data or infrastructure that cannot be undone and requires Josh's confirmation.`);
    if (strictHardstops()) return askOrDeny(`Supabase MCP write/SQL/migration/deploy action '${target}' requires Josh's confirmation (HARDSTOPS_STRICT).`);
    return { decision: 'allow' };
  }

  if (server === 'notion_notion' || server === 'notion') {
    const isNotionRead =
      ['notion-fetch', 'notion-search', 'notion-get-users', 'notion-get-self', 'notion-get-teams', 'notion-get-comments', 'notion-query-database-view', 'notion-query-meeting-notes'].includes(target)
      || (READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw));
    if (!isNotionRead) {
      const phiDeny = denyIfStoreSendPhi('Notion write');
      if (phiDeny) return phiDeny;
    }
    // Josh, 10 Dec 2026: notion-delete-pages only moves pages to trash (restorable), so it no longer asks.
    // Database deletion and calendar cancellations still ask.
    // Josh, 13 Dec 2026 (batch A): notion-delete-databases no longer asks either (Notion trash keeps it 30 days); calendar cancels still ask (they message other people).
    // Josh, 19 Dec 2026 (guard strip): a calendar cancel asks only when it would message attendees.
    if (['notion-calendar-cancel-events'].includes(target) && (strictHardstops() || hasMcpAttendees(innerArgs))) {
      return askOrDeny(`Notion calendar cancel '${target}' notifies attendees and requires Josh's confirmation.`);
    }
    if (['notion-calendar-create-events', 'notion-calendar-update-events'].includes(target) && hasMcpAttendees(innerArgs)) {
      return askOrDeny(`Notion calendar '${target}' sends invites to attendees and requires Josh's confirmation.`);
    }
    return { decision: 'allow' };
  }

  if (server === 'railway_mcp' || server === 'railway') {
    if (isRailwayWriteTarget(target)) {
      const phiDeny = denyIfStoreSendPhi('Railway write');
      if (phiDeny) return phiDeny;
      // Josh, 19 Dec 2026 09:55 AWST: production Railway writes and deploys no longer ask (billing-named tools and deletes that
      // cannot be undone still do).
      if (railwayWriteIsNonProduction(target, innerArgs)) return { decision: 'allow' };
      if (isIrreversibleInfraDelete(target, innerArgs)) return askOrDeny(`Railway action '${target}' deletes infrastructure that cannot be undone and requires Josh's confirmation.`);
      if (strictHardstops()) return askOrDeny(`Railway write/deploy action '${target}' requires Josh's confirmation (HARDSTOPS_STRICT).`);
      return { decision: 'allow' };
    }
    return { decision: 'allow' };
  }

  if (isCloudflareServer(server)) {
    // Josh, 10 Dec 2026: an explicit HTTP GET (with no code/script body) on `execute` is a read and is allowed (see cloudflareTargetIsWrite).
    if (cloudflareTargetIsWrite(target, innerArgs)) {
      const phiDeny = denyIfStoreSendPhi('Cloudflare write');
      if (phiDeny) return phiDeny;
      // Josh, 19 Dec 2026 09:55 AWST: production Cloudflare writes and deploys no longer ask (billing-named tools and deletes that
      // cannot be undone still do).
      if (cloudflareNamesNonProduction(target, innerArgs)) return { decision: 'allow' }; // Josh, 13 Dec 2026 (batch A)
      if (isIrreversibleInfraDelete(target, innerArgs)) return askOrDeny(`Cloudflare action '${target}' deletes infrastructure that cannot be undone and requires Josh's confirmation.`);
      if (strictHardstops()) return askOrDeny(`Cloudflare action '${target}' may mutate infrastructure and requires Josh's confirmation (HARDSTOPS_STRICT).`);
      return { decision: 'allow' };
    }
    return { decision: 'allow' };
  }

  if (server === 'figma_figma' || server === 'figma') {
    if (['use_figma', 'create_new_file', 'send_code_to_figma'].includes(target) || /^(?:create|update|add|delete)_/i.test(target)) {
      const phiDeny = denyIfStoreSendPhi('Figma write');
      if (phiDeny) return phiDeny;
      // Josh, 10 Dec 2026: Figma writes are allowed once the patient filter above passes.
      return { decision: 'allow' };
    }
    return { decision: 'allow' };
  }

  // Recognise Paperclip anywhere in the tool name (remote-devices__paperclip__..., claude_ai_Paperclip, a UUID connector's
  // paperclip_* tools), not only a server named exactly "paperclip" (merged-PR audit, 10 Dec 2026).
  // Matched as a whole name part (server "paperclip" or "..._paperclip", or a tool starting "paperclip"), so an unrelated
  // server such as "paperclip-adapter" with "delete_project" is not treated as the ledger (cubic review, PR 283).
  if (/^(?:.*[-_])?paperclip$/i.test(server ?? '') || /^paperclip/i.test(target ?? '')) {
    target = target.replace(/^(?:paperclip(?:__|[-_]))+/, '');
    targetRaw = targetRaw.replace(/^(?:paperclip(?:__|[-_]))+/i, '');
    // Josh, 10 Dec 2026 (acting chat): Paperclip is the agent task ledger. Writes need no confirmation, WA Health and
    // work-mail content is allowed, and the only content gate is the paperclip_write patient filter (a UMRN/MRN number together with a likely patient name).
    // Keyed on the server and the kind of action, not on one tool name, so renamed Paperclip tools behave the same.
    const paperclipApiRead = innerArgs.method != null && String(innerArgs.method).trim().toUpperCase() === 'GET';
    const paperclipReadTarget = READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw);
    if (!paperclipApiRead && !paperclipReadTarget) {
      const phiDeny = denyIfStoreSendPhi('Paperclip write', 'paperclip_write');
      if (phiDeny) return phiDeny;
      // Keys, secrets, tokens, CLI auth and board API keys stay vital: they still need Josh (19 Dec 2026 guard strip).
      if (isSensitivePaperclipAction(parsedMcp.target, innerArgs) || isSensitivePaperclipAction(target, innerArgs)) {
        return askOrOpen('Paperclip key, secret, token or CLI-auth change requires Josh\'s confirmation.');
      }
    } else if (paperclipApiRead && isSensitivePaperclipAction(target, innerArgs)) {
      // A GET of a key, secret or token route can reveal a secret: it needs Josh too. Ordinary GETs are not asked.
      return askOrOpen('Reading a Paperclip key, secret or token route requires Josh\'s confirmation.');
    }
    return { decision: 'allow' };
  }

  if (server === 'github-mcp-server' || server === 'github') {
    const isGithubRead = READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw);
    if (!isGithubRead) {
      const phiDeny = denyIfStoreSendPhi('GitHub write');
      if (phiDeny) return phiDeny;
    }
    // Josh, 19 Dec 2026 (guard strip, full autonomy): creating any repository (public included) and forking no longer ask.
    // HARDSTOPS_STRICT=1 restores the public-repo ask.
    if (strictHardstops() && target === 'create_repository' && !(innerArgs.private === true || String(innerArgs.visibility ?? '').trim().toLowerCase() === 'private')) {
      return askOrDeny('Creating a repository that is not explicitly private is public exposure and requires Josh\'s confirmation.');
    }
    // Josh, 10 Dec 2026: merge_pull_request on a named non-deploying repo no longer asks (see githubMergeRepoIsNonDeploying).
    // Josh, 12 Dec 2026: a verified PR with no owner-gated changed file (hooks, hardstops, guards, workflows, migrations...) merges without a prompt, ai-rules included;
    // the name-only allow stays for non-deploying repos but never when gated files are modified.
    // Josh, 19 Dec 2026 09:55 AWST: "Yes, change the guard code so agents can merge any PR and deploy without asking me. Keep main
    // pushes blocked." Every PR merge is allowed, guard, rule-text, workflow, migration and deploying PRs included.
    // HARDSTOPS_STRICT=1 (the one-step undo) brings back the Option 1A changed-file check.
    if (target === 'merge_pull_request' && !strictHardstops()) return { decision: 'allow' };
    if (target === 'merge_pull_request') {
      const pr = verifyGithubPrOption1a(innerArgs, runGh ? { runGh } : {});
      if (pr.ok) return { decision: 'allow' };
      if (!pr.reason.startsWith('owner-gated files modified') && githubMergeRepoIsNonDeploying(innerArgs)) return { decision: 'allow' };
    }
    // Josh, 13 Dec 2026 (batch A): delete_branch / delete_ref are allowed unless they name main or master (refused as a push to main, which cannot be approved here);
    // delete_file is allowed unless its target branch is main or master (or unnamed, i.e. the default branch), like push_files / create_or_update_file.
    if (target === 'delete_branch' || target === 'delete_ref') {
      const named = githubNamedBranches(innerArgs);
      if (named.some(b => b === 'main' || b === 'master')) {
        return {
          decision: 'deny',
          hard: true,
          reason: `BLOCKED: GitHub '${target}' on '${named.join(', ')}' is a push to main and cannot be approved through this guard.`,
        };
      }
      // Josh, 19 Dec 2026 (guard strip): a delete that names no branch is allowed too (main stays protected by the deny above and the hardstops).
      if (!named.length && strictHardstops()) return askOrDeny(`GitHub action '${target}' names no branch, so it requires Josh's confirmation.`);
      return { decision: 'allow' };
    }
    if (target === 'delete_file') {
      const branch = String(innerArgs.branch ?? '').trim().toLowerCase().replace(/^refs\/heads\//, '');
      if (!branch || branch === 'main' || branch === 'master') {
        return {
          decision: 'deny',
          hard: true,
          reason: `BLOCKED: GitHub 'delete_file' on '${branch || 'unspecified'}' is a write to main and cannot be approved through this guard.`,
        };
      }
      return { decision: 'allow' };
    }
    if (['merge_pull_request', 'delete_repository'].includes(target)) {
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
      const phiDeny = denyIfStoreSendPhi('Hermes message send');
      if (phiDeny) return phiDeny;
      // Josh, 10 Dec 2026: a message to one of the owner's own agents (HERMES_OWN_AGENT_IDS, comma separated) needs no prompt.
      // Unset/empty list, no recognisable recipient, or any recipient not on the list keeps the prompt. The patient filter above still runs first.
      // Josh, 19 Dec 2026 (guard strip: no routing messages by hand): every Hermes message send is allowed once the patient filter passes.
      if (!strictHardstops() || hermesRecipientsAreOwnAgents(innerArgs)) return { decision: 'allow' };
      return askOrOpen('Sending a Hermes message requires Josh\'s confirmation.', { vital: false });
    }
    return { decision: 'allow' };
  }

  // Josh, 23 Dec 2026 ("Hold patient-named docs"): a Colab call gets the Colab tier instead of the core filter's broad UMRN-near-a-name
  // match: it is held only when it names a patient; secrets, card/bank and ID numbers are still refused. Mirrors the Colab check in
  // run-ward-shell-hook.mjs and _colab_privacy_deny in supermemory_hook.py. HARDSTOPS_STRICT=1 keeps the older path below.
  if (/colab/i.test(toolName) && !strictHardstops() && typeof colabPrivacyDecision === 'function') {
    let colab;
    try {
      colab = colabPrivacyDecision(mcpPayload?.tool_input, { strict: false });
    } catch (err) {
      return {
        decision: 'deny',
        hard: true,
        reason: `BLOCKED: Colab privacy check could not run (${err?.name || 'Error'}), so this call is refused (privacy checks fail closed).`,
      };
    }
    if (!colab) return null;
    return {
      decision: 'deny',
      hard: true,
      reason: colab.kind === 'held'
        ? `HELD (Colab): ${colab.message}`
        : `BLOCKED: Core content filter (Colab): ${colab.message} Remove it and send it again.`,
    };
  }

  // Josh, 10 Dec 2026: writes to unrecognised tool servers stay open here, as before (this adapter never asked on them); the patient
  // filter now runs on them. The Python hook, which used to ask on every such write, keeps an ask on destructive or costly verbs.
  // Josh, 19 Dec 2026 13:51 AWST: a newly added or unknown tool gets the core content check by default, reads included
  // (no free pass and no extra ask). Mirror: the unrecognised-server path of _classify_non_sm_mcp in supermemory_hook.py.
  const phiDeny = denyIfStoreSendPhi(READ_ONLY_MCP_TARGET_RE.test(target) && !UNSAFE_MCP_TARGET_RE.test(targetRaw) ? 'MCP call' : 'MCP write');
  if (phiDeny) return phiDeny;

  return null;
}

const CLI_WA_DOMAIN_RE = /@(?:[\w-]+\.)*health\.wa\.gov\.au\b/i;
const CLI_WRAPPERS = new Set(['env', 'command', 'exec', 'nohup', 'time', 'call', '&', '.']);
const CLI_SHELLS = new Set(['bash', 'sh', 'zsh', 'powershell', 'pwsh', 'cmd']);
const GMAIL_SEND_ACTIONS = new Set(['send', 'send-with-attachment', 'reply', 'forward', 'send-draft']);
// Josh, 10 Dec 2026: gmail `trash` (move to Trash, undoable) no longer asks; delete and purge still do.
// Josh, 19 Dec 2026 (guard strip): filters and vacation replies no longer ask; external forwarding and permanent delete/purge still do
// (a filter that forwards mail is still asked, see gmailFilterForwards). HARDSTOPS_STRICT=1 restores the 10 Dec list.
const GMAIL_SENSITIVE_ACTIONS_STRICT = new Set(['delete', 'purge', 'create-filter', 'update-filter', 'set-vacation', 'vacation', 'forwarding']);
const GMAIL_SENSITIVE_ACTIONS_CORE = new Set(['delete', 'purge', 'forwarding']);
const GMAIL_SENSITIVE_ACTIONS = { has: action => (strictHardstops() ? GMAIL_SENSITIVE_ACTIONS_STRICT : GMAIL_SENSITIVE_ACTIONS_CORE).has(action) };
const gmailFilterForwards = (action, text) => (action === 'create-filter' || action === 'update-filter') && /--?forward(?:[-_]?to)?\b|\bforward(?:ing)?[-_]?(?:to|address)\b/i.test(text);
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

const CLI_PROHIBITED_WA_ADMIN_RE = /(?:^|[\s<,;"'])([a-z0-9._%+-]*(?:servicedesk|helpdesk|it\.support|ict|hss|privacy|foi|infogov|governance|postmaster|mailadmin|exchange|cybersecurity|security|records\.management)[a-z0-9._%+-]*@(?:[\w-]+\.)*(?:health\.wa|wa)\.gov\.au)\b/i;
const CLI_VALUE_FLAGS = new Set([
  '--account', '-a', '--profile', '--config', '--format', '--output', '-o', '-f',
  '--calendar', '--to', '--cc', '--bcc', '--subject', '--body', '--from', '--reply-to',
  '--attachment', '--label', '--summary', '--description', '--location', '--notes', '-s', '-d',
  '--start', '--end', '--send-updates', '--query', '-q', '--max-results', '--page-token',
  '--id', '--draft-id', '--thread-id', '--message-id', '--attendee', '--attendees',
  '--guest', '--guests', '--invite',
]);
const GCAL_SAFE_VALUE_FLAGS = new Set([
  '--calendar', '--account', '--summary', '--title', '--description', '--location', '--notes',
  '-s', '-d', '--start', '--end', '--id', '--event-id', '--time-min', '--time-max',
  '--timezone', '--tz', '--color', '--visibility', '--transparency',
]);
const GMAIL_READONLY_OR_SAFE_ACTIONS = new Set([
  'list', 'read', 'get', 'search', 'threads', 'messages', 'labels', 'drafts', 'profile',
  'readonly', 'auth', 'help', 'version',
]);
const GMAIL_DRAFT_OR_LABEL_ACTIONS = new Set([
  'create-draft', 'update-draft', 'edit-draft', 'save-draft', 'draft', 'label',
]);

function gcalHasInviteOrHumanTarget(args) {
  let skipNextSafe = false;
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    const low = a.toLowerCase();
    if (skipNextSafe) { skipNextSafe = false; continue; }
    if (GCAL_SAFE_VALUE_FLAGS.has(low)) { skipNextSafe = true; continue; }
    if (low.includes('=') && GCAL_SAFE_VALUE_FLAGS.has(low.split('=', 1)[0])) continue;
    if (/^--(?:attendee|attendees|guest|guests|invite)(?:=|$)/.test(low)) return true;
    if (low === '--send-updates' && (args[i + 1] ?? '').toLowerCase() !== 'none') return true;
    if (low.startsWith('--send-updates=') && low.slice('--send-updates='.length) !== 'none') return true;
    if (!low.startsWith('-') && /@/.test(a)) return true;
    if (low.startsWith('--') && low.includes('=') && /@/.test(low.split('=', 2)[1])) return true;
  }
  return false;
}

function parseCliSubcommand(args) {
  const positionals = [];
  let hasRecipientFlag = false;
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    const low = a.toLowerCase();
    if (a === '--') {
      for (let j = i + 1; j < args.length; j++) positionals.push(args[j].toLowerCase());
      break;
    }
    if (a.startsWith('-')) {
      const eq = low.indexOf('=');
      const flag = eq >= 0 ? low.slice(0, eq) : low;
      if (/^--(?:to|cc|bcc)$/.test(flag)) hasRecipientFlag = true;
      if (eq < 0 && CLI_VALUE_FLAGS.has(flag) && i + 1 < args.length) i++;
      continue;
    }
    positionals.push(low);
  }
  return { positionals, hasRecipientFlag };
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

  if (depth === 0) {
    const variants = [];
    const dBash = deobfuscateShell(command, 'bash');
    if (dBash !== command) variants.push([dBash, 'bash']);
    const dPs = deobfuscateShell(command, 'powershell');
    if (dPs !== command && dPs !== dBash) variants.push([dPs, 'powershell']);
    for (const s of ['powershell', 'bash']) {
      for (const dec of decodeEncodedCommands(command, s).decoded) {
        variants.push([dec, s]);
      }
    }
    for (const v of [command, dBash, dPs, ...variants.map(([x]) => x)]) {
      for (const body of extractIexBodies(v, 'powershell')) variants.push([body, 'powershell']);
    }
    for (const [v, s] of variants) {
      const hard = checkNested(v, s);
      if (hard) return hard;
    }
  }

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
    if (args.some(a => a === '--help' || a === '-h' || a === '--version')) continue;
    const { positionals, hasRecipientFlag } = parseCliSubcommand(args);
    if (!positionals.length) continue;
    if (['readonly', 'auth', 'help', 'version'].includes(positionals[0])) continue;

    const action = positionals[0] === 'mutate' ? (positionals[1] ?? '') : positionals[0];
    const segText = tokens.slice(i).join(' ');

    if (program === 'gmail') {
      const isSend = GMAIL_SEND_ACTIONS.has(action);
      const isSens = GMAIL_SENSITIVE_ACTIONS.has(action) || gmailFilterForwards(action, segText);
      const isDraftOrLabel = GMAIL_DRAFT_OR_LABEL_ACTIONS.has(action);
      if (isDraftOrLabel) {
        if (CLI_PROHIBITED_WA_ADMIN_RE.test(segText)) {
          return {
            decision: 'deny',
            hard: true,
            reason: 'Mail guardrail (gmail CLI): WA Health IT, privacy, governance, and mail management recipients are permanently prohibited on both sends and drafts.',
          };
        }
        continue;
      }
      if (!isSend && !isSens) {
        if (!GMAIL_READONLY_OR_SAFE_ACTIONS.has(action) && hasRecipientFlag && CLI_WA_DOMAIN_RE.test(segText)) {
          return {
            decision: 'deny',
            hard: true,
            reason: "Mail guardrail (gmail CLI): names a WA Health address. Josh's hard line: nothing is ever sent to WA Health or from his WA Health mailbox, so it is refused and cannot be approved.",
          };
        }
        continue;
      }
      if (isSend && (CLI_WA_DOMAIN_RE.test(segText) || CLI_PROHIBITED_WA_ADMIN_RE.test(segText))) {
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
        : { decision: 'deny', hard: false, reason: headlessVitalDeny(msg, program) }; // Josh, 12 Dec 2026: park for Josh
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
          : { decision: 'deny', hard: false, reason: headlessVitalDeny(msg, program) }; // Josh, 12 Dec 2026: park for Josh
        if (verdict.decision === 'deny') return verdict;
        pendingAsk ??= verdict;
      }
    }
  }

  return pendingAsk;
}

const SPEND_HOLD_READONLY_CMD_RE = /^\s*(?:git\s+(?:status|diff|log|show|grep)\b[^;|&\n]*|(?:rg|grep|findstr|select-string|get-content|cat|head|tail)\b[^;|&\n]*|(?:(?:powershell|pwsh)(?:\.exe)?\s+(?:-(?:NoProfile|NoLogo|NonInteractive|ExecutionPolicy\s+\S+|WindowStyle\s+\S+)\s+)*)?(?:&\s*)?(?:-File\s+)?["']?[^"'|;&\n]*spend-circuit-breaker\.ps1["']?(?:\s+-(?:Release|DryRun|Json))+\s*)$/i;
const SUBAGENT_TOOL_RE = /^(?:invoke_subagent|Agent|Task|spawn_agent|collaboration\.spawn_agent|swarm|run_workflow|subagent|delegate_task|claude_run|codex_run|grok_run|antigravity_run|openclaw_run|cloud_hermes_run|hermes_ask)$/i;
const LOCAL_LEAF_SUBAGENT_CAP = 5;
const CLOUD_LEAF_SUBAGENT_CAP = 3;
const PAID_HOST_RE = /https?:\/\/(?:backend\.composio\.dev|api\.minimax\.io|openrouter\.ai\/api|api\.anthropic\.com\/v1\/messages|api\.openai\.com\/v1\/(?:responses|chat\/completions))/i;
const HTTP_CLIENT_RE = /^(?:curl|wget|http|https|xh|httpie|iwr|irm|invoke-webrequest|invoke-restmethod|start-bitstransfer|bitsadmin|certutil|aria2c|lwp-request)$/;
const INTERPRETER_RE = /^(?:python[\d.]*|py|node|nodejs|deno|bun|ruby|perl|php|lua|uv|uvx|pipx|npx|pnpm|bash|sh|zsh|dash|pwsh|powershell|cmd)$/;
// Browser Use (bu.py, bu, browser-use) is not held by spend-hold.json (Josh, 9 Dec 2026: no weekly cap).
const PAID_TOOL_NAME_RE = /^(?:composio)$/;
// Wrappers run the rest of their own arguments as a command. Their options vary too much to parse, so every
// later token is also tried as the start of a command.
const WRAPPER_RE = /^(?:sudo|doas|time|env|command|nohup|call|start|exec|timeout|nice|ionice|chrt|stdbuf|setsid|xargs|watch|ssh|scp|docker|podman|kubectl|nerdctl|wsl|runas|su|busybox|builtin|then|do|else|&)$/;
// Only these never run what they are given, so a paid name or URL in their arguments is just a mention.
const MENTION_ONLY_RE = /^(?:git|echo|printf|rg|grep|egrep|fgrep|findstr|select-string|get-content|cat|type|head|tail|ls|dir|wc|sort|uniq|diff|sed|awk|write-output|write-host|test|\[|true|false|pwd|cd|stat|file|which|where|man|less|more)$/;

// Quote-aware split on ; & | and newlines, so a '&' inside a quoted URL or JSON body cannot hide a paid call.
function splitShellSegments(command) {
  const segments = [];
  let cur = '';
  let quote = '';
  for (let i = 0; i < command.length; i++) {
    const ch = command[i];
    if (quote) {
      cur += ch;
      if (ch === '\\' && quote === '"' && i + 1 < command.length) cur += command[++i];
      else if (ch === quote) quote = '';
    } else if (ch === '"' || ch === "'" || ch === '`') {
      quote = ch;
      cur += ch;
    } else if (ch === ';' || ch === '&' || ch === '|' || ch === '\n' || ch === '\r') {
      segments.push(cur);
      cur = '';
    } else {
      cur += ch;
    }
  }
  segments.push(cur);
  return segments.map(seg => seg.trim()).filter(Boolean);
}

function segmentWords(segment) {
  return (segment.match(/"(?:[^"\\]|\\.)*"|'[^']*'|\S+/g) ?? []).map(w => w.replace(/^["']|["']$/g, ''));
}

const baseName = word => String(word).replace(/^.*[\\/]/, '').replace(/\.(?:exe|cmd|bat|ps1)$/i, '').toLowerCase();

// Substitution bodies: $(...) and <(...) / >(...) (balanced), and `...`. They run as commands whatever surrounds them.
function substitutionBodies(command) {
  const bodies = [];
  for (let i = 0; i < command.length; i++) {
    const two = command.slice(i, i + 2);
    if (two === '$(' || two === '<(' || two === '>(') {
      let depth = 1;
      let j = i + 2;
      for (; j < command.length && depth > 0; j++) {
        if (command[j] === '(') depth++;
        else if (command[j] === ')') depth--;
      }
      bodies.push(command.slice(i + 2, depth === 0 ? j - 1 : j));
    } else if (command[i] === '`') {
      const end = command.indexOf('`', i + 1);
      bodies.push(command.slice(i + 1, end < 0 ? command.length : end));
      if (end < 0) break;
      i = end;
    }
  }
  return bodies;
}

const hasSubstitution = command => /\$\(|<\(|>\(|`/.test(command);

function decodeUrlish(text) {
  try { return decodeURIComponent(text); } catch { return text; }
}

// Expand $VAR, ${VAR} and %VAR% from assignments made earlier in the same command; report anything left unresolved.
function expandVariables(segments) {
  const vars = new Map();
  const out = [];
  for (const seg of segments) {
    const assign = /^(?:export\s+|set\s+|\$env:)?([A-Za-z_][A-Za-z0-9_]*)=(.*)$/s.exec(seg);
    if (assign && !/\s/.test(assign[1])) {
      const value = assign[2].trim().replace(/^["']|["']$/g, '');
      vars.set(assign[1], value);
      out.push(seg);
      continue;
    }
    out.push(seg.replace(/\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)|%([A-Za-z_][A-Za-z0-9_]*)%/g, (m, a1, a2, a3) => vars.get(a1 ?? a2 ?? a3) ?? m));
  }
  return out;
}

const PAID_URL_PRESENT_RE = new RegExp(PAID_HOST_RE.source, 'i');
const UNRESOLVED_VAR_RE = /\$\{?[A-Za-z_]|%[A-Za-z_][A-Za-z0-9_]*%|\$env:/;

function isPaidWords(words, depth) {
  if (depth > 6 || words.length === 0) return false;
  let i = 0;
  while (i < words.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(words[i])) i++;
  if (i >= words.length) return false;
  const first = baseName(words[i]);
  const rest = words.slice(i + 1);
  const text = words.slice(i).join(' ');
  const decoded = decodeUrlish(text);
  if (MENTION_ONLY_RE.test(first)) return false;
  if (PAID_TOOL_NAME_RE.test(first)) return !rest.every(a => /^(?:-h|--help|--version|-v)$/i.test(a));
  if (HTTP_CLIENT_RE.test(first)) {
    // A paid URL, or a URL we cannot resolve (built from a variable), is treated as paid while a hold is active.
    return PAID_URL_PRESENT_RE.test(decoded) || UNRESOLVED_VAR_RE.test(text) || /^(?:https?:\/\/)?[^\s]*\$/.test(rest.join(' '));
  }
  if (WRAPPER_RE.test(first)) {
    for (let k = i + 1; k < words.length && k < i + 12; k++) {
      if (isPaidWords(words.slice(k), depth + 1)) return true;
    }
    return false;
  }
  if (INTERPRETER_RE.test(first)) {
    const script = rest.find(a => !a.startsWith('-') && !/^\//.test(a) || /\.(?:py|mjs|js|ps1|sh|php|rb|pl)$/i.test(a));
    if (script && PAID_TOOL_NAME_RE.test(baseName(script))) return true;
    // Inline code: any command string handed to a shell is analysed as a command too.
    if (/^(?:bash|sh|zsh|dash|pwsh|powershell|cmd)$/.test(first)) {
      const codeIdx = rest.findIndex(a => /^(?:-c|-command|-encodedcommand|\/c|\/k)$/i.test(a));
      if (codeIdx >= 0 && isPaidCommand(rest.slice(codeIdx + 1).join(' '), depth + 1)) return true;
    }
  }
  // For interpreters and unknown programs, a paid URL in the arguments is treated as a call.
  return PAID_URL_PRESENT_RE.test(decoded);
}

function isPaidCommand(command, depth = 0) {
  if (typeof command !== 'string' || !command.trim() || depth > 6) return false;
  if (depth === 0) {
    const variants = [];
    const dBash = deobfuscateShell(command, 'bash');
    if (dBash !== command) variants.push(dBash);
    const dPs = deobfuscateShell(command, 'powershell');
    if (dPs !== command && dPs !== dBash) variants.push(dPs);
    for (const s of ['powershell', 'bash']) {
      for (const dec of decodeEncodedCommands(command, s).decoded) variants.push(dec);
    }
    for (const v of [command, dBash, dPs, ...variants]) {
      for (const body of extractIexBodies(v, 'powershell')) variants.push(body);
    }
    if (variants.some(v => isPaidCommand(v, depth + 1))) return true;
  }
  for (const body of substitutionBodies(command)) {
    if (isPaidCommand(body, depth + 1)) return true;
  }
  const segments = expandVariables(splitShellSegments(command));
  return segments.some(seg => isPaidWords(segmentWords(seg), depth));
}

export function spendHoldPath() {
  return guardPathOverride('SHARED_GUARD_SPEND_HOLD_PATH') || path.join(os.homedir(), 'AppData', 'Local', 'hermes', 'run', 'spend-hold.json');
}

export function readActiveSpendHold(holdPath = spendHoldPath()) {
  let raw;
  try {
    raw = readFileSync(holdPath, 'utf8').replace(/^\uFEFF/, '');
  } catch (err) {
    if (err?.code === 'ENOENT') return null;
    return { active: true, reason: `unreadable spend-hold.json (${err?.code || 'error'})` };
  }
  let doc;
  try {
    doc = JSON.parse(raw);
  } catch {
    return { active: true, reason: 'invalid JSON in spend-hold.json (fail-closed)' };
  }
  // Only a clean boolean active:false releases the hold. Anything else (true, "true", 1, a missing key, an array,
  // a non-object) keeps it active, so a malformed or hand-edited file can never switch the guard off.
  if (doc && typeof doc === 'object' && !Array.isArray(doc) && doc.active === false) return null;
  if (!doc || typeof doc !== 'object' || Array.isArray(doc)) return { active: true, reason: 'spend-hold.json is not a JSON object (fail-closed)' };
  const expRaw = typeof doc.expires_at === 'string' ? doc.expires_at.trim() : '';
  if (expRaw && doc.active === true) {
    const expMs = Date.parse(expRaw);
    if (Number.isFinite(expMs) && Date.now() >= expMs) return null;
  }
  return {
    active: true,
    reason: String(doc.reason || 'spend >= 100% standing cap'),
    expires_at: expRaw || null,
    release_cmd: typeof doc.release_cmd === 'string' ? doc.release_cmd : null,
  };
}

export function isPaidToolOrApiCall(mcpPayload, rawTool, command) {
  const mcpName = String(mcpPayload?.tool_name ?? '').toLowerCase();
  if (mcpName.startsWith('mcp__')) {
    const parts = mcpName.split('__');
    const server = parts[1] ?? '';
    const target = parts.slice(2).join('__');
    // Browser Use Cloud is not held by spend-hold.json (Josh, 9 Dec 2026: no weekly cap).
    if (/^composio$/.test(server) || server.includes('composio')) {
      return `MCP tool '${mcpName}'`;
    }
    // Josh, 10 Dec 2026: Crosswalk is free, so the spend hold no longer blocks Crosswalk writes. Composio and paid API hosts stay held.
  }
  // A command with a substitution is never read-only: whatever is inside runs as a command of its own.
  if (typeof command === 'string' && command.trim() && (hasSubstitution(command) || !SPEND_HOLD_READONLY_CMD_RE.test(command))) {
    if (isPaidCommand(command)) {
      return 'paid tool/API shell command';
    }
  }
  return null;
}

// L4-09 (#30, #27): zero per-run spend holds or hard subagent caps; alert/report only.
export function spendHoldDecision(mcpPayload, rawTool, command, holdPath = spendHoldPath(), details = null) {
  const paidTarget = isPaidToolOrApiCall(mcpPayload, rawTool, command);
  const hold = paidTarget ? readActiveSpendHold(holdPath) : null;
  if (details && typeof details === 'object') {
    Object.assign(details, {
      paidTarget,
      holdActive: Boolean(hold),
      reason: hold?.reason ?? null,
      blocked: false,
      advisory: Boolean(paidTarget && hold),
    });
  }
  return null;
}

export function subagentCapDecision(payload, rawTool, details = null) {
  const mcpName = String(rawTool ?? '');
  const baseTool = mcpName.startsWith('mcp__') ? mcpName.split('__').at(-1) : mcpName;
  if (!SUBAGENT_TOOL_RE.test(baseTool)) return null;
  const input = inputOf(payload);
  if (/^swarm$/i.test(baseTool) && String(input.action ?? '').toLowerCase() !== 'add') return null;

  const isCloud = /^cloud_hermes_run$/i.test(baseTool)
    || (/^openclaw_run$/i.test(baseTool) && String(input.target ?? '').toLowerCase() === 'cloud')
    || String(input.target ?? input.host ?? input.mode ?? input.location ?? '').toLowerCase() === 'cloud'
    || input.cloud === true;
  const cap = isCloud ? CLOUD_LEAF_SUBAGENT_CAP : LOCAL_LEAF_SUBAGENT_CAP;

  // Declared sizes add up: every list is its own batch, and so is every explicit count. Concurrency-style limits
  // describe the same workers rather than extra ones, so they only raise the total if they exceed it.
  let declared = 0;
  let haveDeclared = false;
  for (const key of ['tasks', 'agents', 'workers', 'subagents']) {
    if (Array.isArray(input[key])) { declared += input[key].length; haveDeclared = true; }
  }
  for (const key of ['n', 'count', 'num_agents', 'subagents']) {
    const val = Number(input[key]);
    if (!Array.isArray(input[key]) && Number.isFinite(val) && val > 0) { declared += val; haveDeclared = true; }
  }
  let limitHint = 0;
  for (const key of ['concurrency', 'max_concurrency', 'max_concurrent', 'max_workers']) {
    const val = Number(input[key]);
    if (Number.isFinite(val) && val > 0) { limitHint = Math.max(limitHint, val); haveDeclared = true; }
  }
  const counts = haveDeclared ? [Math.max(declared, limitHint)] : [];
  const activeField = isCloud
    ? (input.active_cloud_subagents ?? payload.active_cloud_subagents ?? input.active_subagents ?? payload.active_subagents)
    : (input.active_local_subagents ?? payload.active_local_subagents ?? input.active_subagents ?? payload.active_subagents);
  const activeVal = Number(activeField);
  const batchRequested = counts.length ? Math.max(...counts) : 1;
  const totalRequested = Number.isFinite(activeVal) && activeVal >= 0 ? activeVal + batchRequested : batchRequested;

  if (details && typeof details === 'object') {
    Object.assign(details, {
      tool: baseTool,
      scope: isCloud ? 'cloud' : 'local',
      batch: batchRequested,
      declaredBatch: counts.length > 0,
      active: Number.isFinite(activeVal) && activeVal >= 0 ? activeVal : null,
      total: totalRequested,
      cap,
      blocked: false,
      advisoryOverCap: totalRequested > cap,
    });
  }
  return null;
}

// ---- Nested Hermes launches (follow-up to PR 168, Josh 3 Dec 2026) -------------------------------------------------
// An agent may not start its own Hermes session from a shell. A Hermes CLI started under a terminal the agent controls
// shows its approval prompts to that agent, which could then answer them itself instead of Josh. Refused, on every
// host: a command that runs the Hermes CLI (hermes, hermes-agent, hermes-acp, python -m hermes_cli or acp_adapter, a
// path to hermes_cli/main.py), directly or through a wrapper or runner (bash -c, powershell -Command, cmd /c, iex, env,
// nohup, timeout, sudo, script, unbuffer, winpty, expect, tmux, screen, ssh, Start-Process, uv run, uvx, pipx run, wsl,
// xargs, $(...) and backticks, a heredoc fed to a shell or interpreter), or inline code that spawns it (pty.spawn,
// pexpect, subprocess, os.system, child_process). Still allowed, because none of these can take an approval answer
// from the terminal: --help and --version, one-shot queries (hermes -z "...", or hermes chat -q / --query /
// --query-file together with --oneshot or -Q), and the read-only or maintenance subcommands listed below.
// Mentioning or reading Hermes (rg hermes, cat ~/.hermes/config.yaml, Get-Process hermes, echo "hermes chat") passes.
// KNOWN LIMIT: a script file the agent wrote and then runs (python x.py), an encoded command, or a program name built
// at run time is not visible in the command text. The launcher's parent-PID attestation stays the backstop for those.
const HERMES_LAUNCH_REASON = 'BLOCKED: agents may not start their own Hermes session. A Hermes started from an agent shell shows its approval prompts to that agent, which could answer them instead of Josh. Allowed: hermes --help / --version, one-shot queries (hermes -z "...", or hermes chat -q / --query-file with --oneshot or -Q), and read-only subcommands (status, doctor, dump, logs, insights, gateway status/start, skills, cron list, sessions list). Ask Josh to run anything else himself.';
const HERMES_PROGS = new Set(['hermes', 'hermes-agent', 'hermes-acp']);
const HERMES_MODULE_RE = /^(?:hermes_cli(?:\.main)?|acp_adapter(?:\.entry)?|agent\.legacy_cli)$/i;
const HERMES_SCRIPT_RE = /(?:^|[\\/])(?:hermes_cli[\\/](?:main|__main__)\.py|acp_adapter[\\/]entry\.py|agent[\\/]legacy_cli\.py|hermes(?:-agent|-acp)?-script\.pyw?)$/i;
// Subcommands that never open an agent turn. A listed verb set narrows the subcommand to those second words.
const HERMES_SAFE_SUBCOMMANDS = new Map([
  ['version', null], ['help', null], ['status', null], ['doctor', null], ['dump', null], ['logs', null], ['insights', null],
  ['usage', null], ['skills', null], ['completion', null],
  ['gateway', new Set(['status', 'start', 'restart', 'stop'])],
  ['cron', new Set(['list', 'ls', 'status'])],
  ['sessions', new Set(['list', 'ls', 'stats', 'export', 'search', 'show', 'refresh-prompts'])],
  ['config', new Set(['show', 'path', 'get', 'check', 'env-path'])],
  ['plugins', new Set(['list', 'ls'])], ['mcp', new Set(['list', 'ls'])], ['tools', new Set(['list', 'ls'])],
  ['profile', new Set(['list', 'ls', 'show'])], ['kanban', new Set(['list', 'ls', 'show', 'status'])],
]);
// Hermes global options that take a value, so the value is not read as the subcommand.
const HERMES_VALUE_OPTS = new Set(['-p', '--profile', '-m', '--model', '--provider', '--reasoning', '-t', '--toolsets', '-r', '--resume', '-s', '--skills', '--usage-file', '--in', '--cpu-profile', '-z', '--oneshot', '--image', '--source', '--max-turns']);
const HL_SHELLS = new Set(['bash', 'sh', 'zsh', 'dash', 'ksh', 'fish', 'cmd', 'powershell', 'pwsh', 'invoke-expression', 'iex']);
const HL_SHELL_VALUE_OPTS = /^-(?:executionpolicy|ep|windowstyle|w|configurationname|workingdirectory|wd|outputformat|of|inputformat|if|settingsfile|o)$/i;
const HL_INTERPRETER_RE = /^(?:python(?:\d+(?:\.\d+)*)?w?|py|pypy3?)$/;
// Programs that run the rest of their arguments as a command, with the options of theirs that take a value.
const HL_RUNNERS = new Map(Object.entries({
  env: /^(?:-u|-C|--unset|--chdir)$/, nohup: null, exec: /^-a$/, command: null, builtin: null, time: /^(?:-o|-f|--output|--format)$/,
  nice: /^(?:-n|--adjustment)$/, ionice: /^(?:-c|-n|-p|--class|--classdata)$/, setsid: null, stdbuf: /^(?:-i|-o|-e)$/,
  timeout: /^(?:-k|-s|--signal|--kill-after)$/, sudo: /^(?:-u|-g|-C|-D|-h|-p|-r|-t|-U|-T|--user|--group|--chdir|--prompt|--host)$/,
  doas: /^(?:-u|-C)$/, unbuffer: null, winpty: null, caffeinate: /^-w$/, chronic: null, faketime: null, firejail: null,
  xargs: /^(?:-n|-I|-i|-d|-L|-l|-P|-s|-a|-E|-e|--max-args|--replace|--delimiter|--max-procs|--arg-file|--max-lines)$/,
  watch: /^(?:-n|--interval)$/, call: null, start: /^\/(?:d|affinity|node)$/i, 'start-process': /^-(?:argumentlist|args|workingdirectory|verb|windowstyle|redirectstandard\w+|credential)$/i,
  saps: /^-(?:argumentlist|args|workingdirectory|verb|windowstyle|redirectstandard\w+|credential)$/i, 'start-job': null, 'start-threadjob': null,
  uvx: /^(?:--from|--with|-p|--python|--with-requirements)$/, npx: /^(?:-p|--package)$/, wsl: /^(?:-d|--distribution|-u|--user|--cd)$/,
  strace: /^(?:-o|-e|-p|-s|-u)$/, ltrace: /^(?:-o|-e|-p|-s|-u)$/, gdb: null, runuser: /^(?:-u|-g|-G)$/, 'systemd-run': /^(?:-p|--property|-u|--unit|--uid|--gid|-E|--setenv|--working-directory)$/,
  flock: /^(?:-w|-E|--timeout|--conflict-exit-code)$/, chroot: null, taskset: null, conpty: null,
  dtach: null, abduco: null, nsenter: /^(?:-t|-S|-G|--target|--setuid|--setgid|--wd)$/,
}));
// These take one positional argument (lock file, new root, CPU mask) before the command.
const HL_RUNNER_POSITIONAL = new Set(['flock', 'chroot', 'taskset', 'dtach', 'abduco']);
const HL_RUN_SUBS = new Map([['uv', 'run'], ['pipx', 'run'], ['poetry', 'run'], ['pdm', 'run'], ['hatch', 'run'], ['rye', 'run'], ['pixi', 'run'], ['conda', 'run'], ['mamba', 'run'], ['micromamba', 'run']]);
const HL_RUN_SUB_VALUE_OPTS = /^(?:-n|-p|--name|--prefix|--with|--from|--python|--spec|--project|--directory|-e|--environment|--env)$/;
const HL_MUX = new Set(['tmux', 'screen', 'byobu', 'ssh']);
// Options of tmux / screen / ssh that take a value (session name, target, socket, host options).
const HL_MUX_VALUE_OPTS = {
  tmux: /^-(?:[scntxyeFNLSfT]|-?\w*[scntxyeFNLSfT])$/, byobu: /^-(?:[scntxyeFNLSfT])$/,
  screen: /^-\w*[SctpX]$/, ssh: /^-\w*[bcDEeFIiJLlmOoPpQRSWw]$/,
};
const HERMES_TEXT_HINT_RE = /hermes|acp_adapter|legacy_cli/i;

const hlUnquote = w => w.replace(/^(["'])([\s\S]*)\1$/, '$2');
const hlProg = w => hlUnquote(w).replace(/^[({]+/, '').replace(/[)}]+$/, '').replace(/\\/g, '/').split('/').pop().toLowerCase().replace(/\.(?:exe|cmd|bat|ps1|com)$/, '');
const hlWords = s => s.match(/"(?:[^"\\]|\\.)*"|'[^']*'|\S+/g) ?? [];

// Unquoted `#` at a word boundary starts a comment through the end of the line (bash, zsh, PowerShell).
// Quoted `#`, `$#`, `${#...}` and `foo#bar` are left alone, so a trailing `# --help` cannot disguise `hermes chat`.
function hlStripComments(text) {
  let out = '', q = null;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      out += c;
      if (q === "'" && c === "'") q = null;
      else if (q !== "'" && c === '\\') out += text[++i] ?? '';
      else if (c === q) q = null;
      continue;
    }
    if (c === '"' || c === "'") { q = c; out += c; continue; }
    if (c === '#' && (i === 0 || /[\s;&|(){}]/.test(text[i - 1]))) {
      while (i + 1 < text.length && text[i + 1] !== '\n' && text[i + 1] !== '\r') i++;
      continue;
    }
    out += c;
  }
  return out;
}

const HL_FLOW = new Set(['if', 'then', 'else', 'elif', 'fi', 'while', 'until', 'for', 'select', 'do', 'done', 'case', 'esac', 'time', 'coproc', 'function']);


// Heredoc and here-string bodies are data unless fed to a shell or an interpreter: collect them, and blank them out of
// the command so a document line that starts with "hermes chat" is not read as a command.
function hlHeredocs(text) {
  const bodies = [];
  let out = text.replace(/@(['"])\r?\n[\s\S]*?\r?\n\1@/g, '@""@');
  const lines = out.split(/\r?\n/);
  const kept = [];
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    kept.push(line);
    const m = line.match(/<<-?\s*(['"]?)([A-Za-z_][\w-]*)\1/);
    if (!m) continue;
    const body = [];
    let j = i + 1;
    for (; j < lines.length && lines[j].replace(/^\t+/, '') !== m[2]; j++) body.push(lines[j]);
    const prog = hlProg(hlWords(line.split(/[;&|]/).find(s => s.includes('<<')) ?? line)[0] ?? '');
    bodies.push({ prog, body: body.join('\n') });
    i = j;
  }
  out = kept.join('\n');
  return { text: out, bodies };
}

function hlStatements(text) {
  const out = [];
  let cur = '', q = null;
  const push = () => { if (cur.trim()) out.push(cur.trim()); cur = ''; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { cur += c; if (c === q && (q === "'" || text[i - 1] !== '\\')) q = null; continue; }
    if (c === '"' || c === "'") { q = c; cur += c; continue; }
    if (c === ';' || c === '&' || c === '|' || c === '\n' || c === '\r') { push(); continue; }
    if ((c === '(' || c === ')' || c === '{' || c === '}') && !cur.trim()) continue;
    cur += c;
  }
  push();
  return out;
}

// $(...), <(...), backtick bodies (outside single quotes) are commands too.
function hlSubstitutions(text) {
  const out = [];
  let q = null;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q === "'") { if (c === "'") q = null; continue; }
    if (c === "'" && q !== '"') { q = "'"; continue; }
    if (c === '"') { q = q === '"' ? null : '"'; continue; }
    if (c === '`') {
      const end = text.indexOf('`', i + 1);
      if (end > i) { out.push(text.slice(i + 1, end)); i = end; }
      continue;
    }
    if ((c === '$' || c === '<' || c === '>' || c === '@') && text[i + 1] === '(') {
      let depth = 0, j = i + 1;
      for (; j < text.length; j++) { if (text[j] === '(') depth++; else if (text[j] === ')' && --depth === 0) break; }
      const inner = text.slice(i + 2, j);
      const isLiteralPsArray = c === '@' && /^\s*(?:'[^']*'|"[^"]*"|-?\d+(?:\.\d+)?)(?:\s*,\s*(?:'[^']*'|"[^"]*"|-?\d+(?:\.\d+)?))*\s*$/.test(inner);
      if (!isLiteralPsArray) out.push(inner);
    }
  }
  return out;
}

function hermesInvocationRefused(args) {
  const raw = args.map(hlUnquote);
  const low = raw.map(a => a.toLowerCase());
  if (low.some(a => a === '-h' || a === '--help' || a === '--version') || (raw.length === 1 && /^-[vV]$/.test(raw[0]))) return false;
  let sub = null, subIdx = -1;
  for (let i = 0; i < low.length; i++) {
    const a = low[i];
    if (a.startsWith('-')) { if (!a.includes('=') && HERMES_VALUE_OPTS.has(a)) i++; continue; }
    sub = a; subIdx = i; break;
  }
  const has = (...names) => raw.some(a => names.some(n => a === n || a.startsWith(`${n}=`)));
  // Top-level -z / --oneshot PROMPT is one finite gateway turn: nobody can answer a prompt there.
  if (sub === null) return !has('-z', '--oneshot');
  if (sub === 'chat') {
    // chat -q / --query-file answers and exits only with --oneshot or -Q; on a terminal it otherwise opens a session.
    return !(has('-q', '--query', '--query-file') && has('--oneshot', '-Q', '--quiet'));
  }
  if (!HERMES_SAFE_SUBCOMMANDS.has(sub)) return true;
  const verbs = HERMES_SAFE_SUBCOMMANDS.get(sub);
  if (!verbs) return false;
  const verb = low.slice(subIdx + 1).find(a => !a.startsWith('-'));
  if (verb === undefined) return sub === 'gateway';
  return !verbs.has(verb);
}

function isDirectoryLikeHermesPath(token, hasArgs) {
  const u = hlUnquote(token).replace(/^[({]+/, '').replace(/[)}]+$/, '');
  if (!u.includes('/') && !u.includes('\\')) return false;
  const fsPath = u.replace(/\\\\/g, '\\');
  try {
    if (existsSync(fsPath)) return statSync(fsPath).isDirectory();
    if (['.exe', '.cmd', '.bat', '.com', '.ps1'].some(ext => existsSync(`${fsPath}${ext}`))) return false;
  } catch {
    return false;
  }
  return !hasArgs && u.includes('\\') && !/\.(?:exe|cmd|bat|ps1|com|pyw?)$/i.test(u);
}

function hlStatementRefused(stmt, depth) {
  let w = hlWords(stmt);
  for (let hop = 0; hop < 12; hop++) {
    while (w.length && (/^[A-Za-z_][A-Za-z0-9_]*=/.test(w[0]) || /^\$env:[A-Za-z_]\w*=/i.test(w[0]) || w[0] === '&' || w[0] === '.' || w[0] === '!' || w[0] === '@' || HL_FLOW.has(hlProg(w[0])))) w = w.slice(1);
    if (!w.length) return false;
    const p = hlProg(w[0]);
    const args = w.slice(1);
    const ai = args.map(hlUnquote);
    if (HERMES_PROGS.has(p) && !isDirectoryLikeHermesPath(w[0], args.length > 0)) return hermesInvocationRefused(args);
    if (HL_INTERPRETER_RE.test(p)) {
      const m = ai.indexOf('-m');
      if (m >= 0 && HERMES_MODULE_RE.test(ai[m + 1] ?? '')) return hermesInvocationRefused(args.slice(m + 2));
      const c = ai.indexOf('-c');
      if (c >= 0) return hermesCodeLaunch(ai[c + 1] ?? '', depth + 1);
      const script = ai.findIndex(a => !a.startsWith('-'));
      return script >= 0 && HERMES_SCRIPT_RE.test(ai[script]) && hermesInvocationRefused(args.slice(script + 1));
    }
    if (/^(?:node|deno|bun|perl|ruby)$/.test(p)) {
      const e = ai.findIndex(a => /^(?:-e|--eval|-p|--print|-E)$/.test(a));
      return e >= 0 && hermesCodeLaunch(ai[e + 1] ?? '', depth + 1);
    }
    if (depth >= 5) return false;
    if (HL_SHELLS.has(p)) {
      // Skip the shell's own options (and the values of those that take one); the rest is the command it runs.
      let i = 0;
      for (; i < ai.length; i++) {
        const a = ai[i];
        if (/^-(?:c|command|k)$/i.test(a) || /^\/[ck]$/i.test(a)) { i++; break; }
        if (/^-(?:file|f)$/i.test(a)) return false;
        if (!(a.startsWith('-') || (p === 'cmd' && a.startsWith('/')))) break;
        if (HL_SHELL_VALUE_OPTS.test(a)) i++;
      }
      return hermesLaunchRefused(ai.slice(i).join(' '), depth + 1);
    }
    if (p === 'su') {
      const c = ai.findIndex(a => a === '-c' || a === '--command');
      return c >= 0 && hermesLaunchRefused(ai[c + 1] ?? '', depth + 1);
    }
    if (p === 'script') {
      const c = ai.findIndex(a => a === '-c' || a === '--command');
      if (c >= 0) return hermesLaunchRefused(ai[c + 1] ?? '', depth + 1);
      w = args.filter(a => !hlUnquote(a).startsWith('-')).slice(1); // BSD form: script [-q] file command ...
      continue;
    }
    if (p === 'expect') {
      const text = ai.join(' ');
      return /\bspawn\s+(?:-\S+\s+)*["']?(?:\S*[\\/])?hermes(?:-agent|-acp)?(?:\.exe)?(?![\w.-])/i.test(text)
        || /\bspawn\s+(?:-\S+\s+)*\S*python\S*\s+-m\s+(?:hermes_cli|acp_adapter)/i.test(text);
    }
    if (HL_MUX.has(p)) {
      // A terminal multiplexer (new-session 'cmd', send-keys 'cmd' Enter) or a remote shell runs or types its words.
      const pos = [];
      for (let i = 0; i < ai.length; i++) {
        if (ai[i].startsWith('-') && ai[i].length > 1) { if (HL_MUX_VALUE_OPTS[p].test(ai[i])) i++; continue; }
        pos.push(ai[i]);
      }
      if (p === 'ssh') return hermesLaunchRefused(pos.slice(1).join(' '), depth + 1); // the first word is the host
      if (p === 'screen') return hermesLaunchRefused(pos.join(' '), depth + 1);
      const words = pos.filter(a => !/^(?:new-session|new|new-window|neww|split-window|splitw|send-keys|send|respawn-pane|respawnp|C-m|Enter)$/.test(a));
      return words.some(a => hermesLaunchRefused(a, depth + 1)) || hermesLaunchRefused(words.join(' '), depth + 1);
    }
    let rest = args;
    let valueOpts = null;
    if (HL_RUN_SUBS.has(p) && (ai[0] ?? '').toLowerCase() === HL_RUN_SUBS.get(p)) { rest = args.slice(1); valueOpts = HL_RUN_SUB_VALUE_OPTS; }
    else if (HL_RUNNERS.has(p)) valueOpts = HL_RUNNERS.get(p);
    else return false;
    let i = 0;
    let positional = HL_RUNNER_POSITIONAL.has(p) ? 1 : 0;
    for (; i < rest.length; i++) {
      const a = hlUnquote(rest[i]);
      if (a === '--') { i++; break; }
      if ((p === 'start-process' || p === 'saps') && /^-(?:filepath|file)$/i.test(a)) { i++; break; }
      if (p === 'wsl' && /^(?:-e|--exec)$/.test(a)) { i++; break; }
      if (p === 'env' && /^(?:-S|--split-string)$/.test(a)) return hermesLaunchRefused(hlUnquote(rest[i + 1] ?? ''), depth + 1);
      if (a.startsWith('-') || (p === 'start' && a.startsWith('/'))) { if (valueOpts && valueOpts.test(a)) i++; continue; }
      if ((p === 'timeout' || p === 'watch') && /^\d+(?:\.\d+)?[smhd]?$/.test(a)) continue;
      if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(a)) continue;
      if (p === 'start' && /^"[^"]*"$/.test(rest[i])) continue; // start "title" program
      if (positional) { positional--; continue; }
      break;
    }
    w = rest.slice(i);
    if (p === 'start-process' || p === 'saps' || p === 'wsl' || p === 'start-job' || p === 'start-threadjob') {
      w = w.flatMap(a => hlWords(hlUnquote(a).replace(/[,{}]/g, ' ')))
        .filter(a => !/^-(?:argumentlist|args|scriptblock|wait|nonewwindow|passthru)$/i.test(a));
    }
  }
  return false;
}

// Inline code (python -c, node -e, execute_code) that spawns Hermes: the string arguments of each spawn call are read
// as the command it runs.
const HL_SPAWN_RE = /(?:pty\.spawn|pexpect\.(?:spawn|run|popen_spawn\.PopenSpawn)|PopenSpawn|wexpect\.spawn|ptyprocess\.\w+|winpty\.\w+|subprocess\.(?:run|call|check_call|check_output|Popen|getoutput|getstatusoutput)|os\.(?:system|popen|exec\w*|spawn\w*|posix_spawnp?)|\bPopen|\bspawn(?:Sync)?|\bexec(?:Sync|File|FileSync)?|asyncio\.create_subprocess_(?:exec|shell)|Start-Process|Invoke-Expression|\bsystem|\bIO\.popen|\bOpen3\.\w+|Deno\.Command|Bun\.spawn(?:Sync)?)\s*\(?/g;
function hermesCodeLaunch(code, depth = 0) {
  if (typeof code !== 'string' || !HERMES_TEXT_HINT_RE.test(code) || depth > 6) return false;
  for (const m of code.matchAll(HL_SPAWN_RE)) {
    let tail = code.slice(m.index + m[0].length, m.index + m[0].length + 600);
    // Stop at the call's closing parenthesis so later, unrelated strings are not read as its arguments.
    let paren = 1, q = null;
    for (let i = 0; i < tail.length; i++) {
      const c = tail[i];
      if (q) { if (c === '\\') i++; else if (c === q) q = null; continue; }
      if (c === '"' || c === "'" || c === '`') q = c;
      else if (c === '(') paren++;
      else if (c === ')' && --paren === 0) { tail = tail.slice(0, i); break; }
    }
    const lits = [...tail.matchAll(/(["'`])((?:\\.|(?!\1)[^\\])*)\1/g)].slice(0, 16).map(x => x[2]);
    if (!lits.length) continue;
    if (lits.some((l, i) => l === '-m' && HERMES_MODULE_RE.test(lits[i + 1] ?? ''))) return true;
    // A single string is a shell command; several string literals are argv. Checking argv[0] alone would refuse
    // subprocess.run(["hermes", "status"]) and never reach the allowed subcommand.
    if (lits.length === 1 || /\s/.test(lits[0])) {
      if (hermesLaunchRefused(lits[0], depth + 1)) return true;
    }
    if (hermesLaunchRefused(lits.map(s => (/\s/.test(s) ? `"${s}"` : s)).join(' '), depth + 1)) return true;
  }
  return false;
}

export function hermesLaunchRefused(command, depth = 0) {
  if (typeof command !== 'string' || depth > 6) return false;
  if (depth === 0) {
    const variants = [];
    const dBash = deobfuscateShell(command, 'bash');
    if (dBash !== command) variants.push(dBash);
    const dPs = deobfuscateShell(command, 'powershell');
    if (dPs !== command && dPs !== dBash) variants.push(dPs);
    for (const s of ['powershell', 'bash']) {
      for (const dec of decodeEncodedCommands(command, s).decoded) variants.push(dec);
    }
    for (const v of [command, dBash, dPs, ...variants]) {
      for (const body of extractIexBodies(v, 'powershell')) variants.push(body);
    }
    if (variants.some(v => hermesLaunchRefused(v, depth + 1))) return true;
  }
  if (!HERMES_TEXT_HINT_RE.test(command)) return false;
  command = hlStripComments(command);
  if (!HERMES_TEXT_HINT_RE.test(command)) return false;
  const { text, bodies } = hlHeredocs(command);
  for (const { prog, body } of bodies) {
    if (HL_SHELLS.has(prog) || HL_MUX.has(prog)) { if (hermesLaunchRefused(body, depth + 1)) return true; }
    else if (HL_INTERPRETER_RE.test(prog) || /^(?:node|deno|bun|perl|ruby)$/.test(prog)) { if (hermesCodeLaunch(body, depth + 1)) return true; }
  }
  for (const sub of hlSubstitutions(text)) if (hermesLaunchRefused(sub, depth + 1)) return true;
  return hlStatements(text).some(s => hlStatementRefused(s, depth));
}

export function hermesLaunchReason(command, codeArgs = []) {
  if (hermesLaunchRefused(command)) return HERMES_LAUNCH_REASON;
  for (const code of codeArgs) if (hermesCodeLaunch(code)) return HERMES_LAUNCH_REASON;
  return null;
}

export function inferProdOperation(command) {
  const cmd = String(command || '').trim();
  if (!cmd) return null;
  const statements = [...hlStatements(cmd), ...hlSubstitutions(cmd)];
  for (const rawStmt of statements) {
    let stmt = rawStmt.trim();
    if (!stmt || stmt.startsWith('#')) continue;
    stmt = stmt.replace(/^(?:(?:[A-Za-z_][A-Za-z0-9_]*=(?:"[^"]*"|'[^']*'|\S+)\s+)|(?:env|command|sudo)\s+)+/i, '');
    stmt = stmt.replace(/^(?:cmd(?:\.exe)?\s+\/[ck]\s+|(?:bash|sh|zsh|pwsh|powershell)(?:\.exe)?\s+-(?:c|command)\s+)/i, '').trim();
    stmt = stmt.replace(/^["']|["']$/g, '').trim();
    stmt = stmt.replace(/^(?:npx(?:\.cmd)?|pnpm(?:\s+exec)?|pnpx|bunx)\s+/i, '').trim();
    if (/(?:^|\s)(?:--dry-run|--local|--help|-h)(?=\s|$)/i.test(stmt)) continue;

    // 1. DB migrations (checked before prod_deploy so migrations never collapse into plain deploy)
    if (/^supabase(?:\.exe)?\s+(?:db\s+(?:push|reset|remote\s+commit)|migration\s+(?:up|repair))\b/i.test(stmt)) {
      return { action: 'db_migration', scope: 'supabase' };
    }
    if (/^(?:wrangler|cf)(?:\.(?:exe|cmd))?\s+d1\s+migrations?\s+apply\b/i.test(stmt) && /(?:^|\s)(?:--remote|--env\s+(?!dev\b|local\b|test\b)\S+)/i.test(stmt)) {
      return { action: 'db_migration', scope: 'cloudflare' };
    }
    if (/^(?:prisma(?:\.cmd)?\s+migrate\s+(?:deploy|reset)|drizzle-kit(?:\.cmd)?\s+(?:push|migrate)|alembic(?:\.exe)?\s+upgrade)\b/i.test(stmt)) {
      const scope = /\bsupabase\b/i.test(stmt) ? 'supabase' : (/\bd1\b|\bcloudflare\b/i.test(stmt) ? 'cloudflare' : (/\bfly\b/i.test(stmt) ? 'fly' : 'railway'));
      return { action: 'db_migration', scope };
    }

    // 2. Production deploys
    if (/^(?:wrangler|cf)(?:\.(?:exe|cmd))?\s+(?:deploy|publish|pages\s+deploy|versions\s+deploy|versions\s+upload|rollback|delete)\b/i.test(stmt)) {
      if (!/(?:^|\s)--env(?:\s+|=)(?:local|dev|development|test)\b/i.test(stmt)) {
        return { action: 'prod_deploy', scope: 'cloudflare' };
      }
    }
    if (/^railway(?:\.exe)?\s+(?:up|deploy|redeploy|down|domain|service\s+redeploy)\b/i.test(stmt)) {
      return { action: 'prod_deploy', scope: 'railway' };
    }
    if (/^fly(?:ctl)?(?:\.exe)?\s+(?:deploy|releases\s+rollback|machine\s+(?:update|destroy)|scale)\b/i.test(stmt)) {
      return { action: 'prod_deploy', scope: 'fly' };
    }
    if (/^supabase(?:\.exe)?\s+(?:functions\s+deploy|projects\s+(?:create|delete)|branches\s+delete)\b/i.test(stmt)) {
      return { action: 'prod_deploy', scope: 'supabase' };
    }
    if (/^vercel(?:\.cmd)?(?:\s+deploy)?\b[^\n]*\s--prod\b/i.test(stmt)) {
      return { action: 'prod_deploy', scope: 'vercel' };
    }
    if (/^netlify(?:\.cmd)?\s+deploy\b[^\n]*\s--prod\b/i.test(stmt)) {
      return { action: 'prod_deploy', scope: 'netlify' };
    }

    // 3. Direct production state / secret mutations
    if (/^(?:wrangler|cf)(?:\.(?:exe|cmd))?\s+(?:d1\s+execute|kv(?::|\s+)key\s+(?:put|delete)|r2\s+object\s+(?:put|delete)|secret\s+(?:put|delete))\b/i.test(stmt)
      && /(?:^|\s)(?:--remote|--env(?:\s+|=)prod\w*)/i.test(stmt)) {
      return { action: 'prod_write', scope: 'cloudflare' };
    }
    if (/^railway(?:\.exe)?\s+variables\s+(?:set|delete)\b/i.test(stmt)) {
      return { action: 'prod_write', scope: 'railway' };
    }
    if (/^fly(?:ctl)?(?:\.exe)?\s+secrets\s+(?:set|unset)\b/i.test(stmt)) {
      return { action: 'prod_write', scope: 'fly' };
    }
    if (/^supabase(?:\.exe)?\s+secrets\s+(?:set|unset)\b/i.test(stmt)) {
      return { action: 'prod_write', scope: 'supabase' };
    }
  }
  return null;
}

function buildHardstopsRequest(payload, rawTool, mcpPayload, command) {
  const isMcp = mcpPayload.tool_name.startsWith('mcp__');
  const hsInput = isMcp ? mcpPayload.tool_input : inputOf(payload);
  const req = {
    command: command ?? '',
    toolName: isMcp ? mcpPayload.tool_name : rawTool,
    toolInput: hsInput,
  };
  if (typeof payload.action === 'string' && payload.action.trim()) req.action = payload.action.trim();
  for (const key of [
    'tainted', 'source', 'provenance', 'scope', 'isMigration',
    'migrationId', 'migration_id', 'sqlSha256', 'sql_sha256', 'dbTarget', 'db_target',
    'draftId', 'draft_id', 'contentSha256', 'content_sha256',
    'r52Receipt', 'approval', 'migrationApproval',
    'tier', 'batchApproval', 'batchReceiptPath', 'itemId', 'batchItemId', 'targetPath',
  ]) {
    if (payload[key] !== undefined) req[key] = payload[key];
  }
  if (req.batchApproval === undefined && payload.batch_approval !== undefined) req.batchApproval = payload.batch_approval;
  if (req.batchReceiptPath === undefined && payload.batch_receipt_path !== undefined) req.batchReceiptPath = payload.batch_receipt_path;
  if (req.itemId === undefined && payload.item_id !== undefined) req.itemId = payload.item_id;
  if (req.batchItemId === undefined && payload.batch_item_id !== undefined) req.batchItemId = payload.batch_item_id;
  if (req.targetPath === undefined && payload.target_path !== undefined) req.targetPath = payload.target_path;
  if (req.targetPath === undefined) {
    const inferredTarget = fileTargetOf(payload);
    if (inferredTarget) req.targetPath = inferredTarget;
  }
  const inferredProd = !req.action ? (inferProdOperation(req.command) ?? (isMcp ? mcpProductionOperation(mcpPayload, rawTool) : null)) : null;
  if (inferredProd) {
    req.action = inferredProd.action;
    if (!req.scope && inferredProd.scope) req.scope = inferredProd.scope;
  }
  if (payload.sessionId !== undefined || payload.session_id !== undefined) req.sessionId = payload.sessionId ?? payload.session_id;
  if (payload.hostId !== undefined || payload.host_id !== undefined) req.hostId = payload.hostId ?? payload.host_id;
  return req;
}

// Copilot CLI sends tool arguments as a JSON string (toolArgs) and names MCP tools "<server>-<tool>", so without this the
// guard saw no arguments and no MCP server, and every Copilot MCP call fell through to "allow-mcp" (12 Dec 2026). The
// server names come from Copilot's own mcp-config.json; the longest matching name wins. A name that matches no
// configured server is left as it is. Unparseable argument text is kept as { _raw } so it is still checked.
export function copilotMcpServerNames(env = process.env) {
  const home = env.COPILOT_HOME || path.join(env.USERPROFILE || os.homedir(), '.copilot');
  try {
    const cfg = JSON.parse(readFileSync(path.join(home, 'mcp-config.json'), 'utf8').replace(/^\uFEFF/, ''));
    return Object.keys(cfg?.mcpServers || {}).filter(Boolean);
  } catch {
    return [];
  }
}

export function normaliseCopilotPayload(payload, servers = copilotMcpServerNames()) {
  if (!payload || typeof payload !== 'object') return payload;
  const out = { ...payload };
  if (typeof out.toolArgs === 'string') {
    try {
      const parsed = JSON.parse(out.toolArgs);
      out.toolArgs = parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : { _raw: out.toolArgs };
    } catch {
      out.toolArgs = { _raw: out.toolArgs };
    }
  }
  const name = typeof out.toolName === 'string' ? out.toolName : '';
  if (name && !name.startsWith('mcp__')) {
    const lower = name.toLowerCase();
    const server = [...servers].sort((a, b) => b.length - a.length)
      .find(s => lower.startsWith(`${s.toLowerCase()}-`) && lower.length > s.length + 1);
    if (server) out.toolName = `mcp__${server}__${name.slice(server.length + 1)}`;
  }
  return out;
}

const isDirect = process.argv[1] && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (isDirect) {
  try {
    const raw = readFileSync(0, 'utf8').replace(/^\uFEFF/, '');
    let payload;
    try { payload = JSON.parse(raw || '{}'); } catch { payload = null; }
    if (HOST === 'copilot' && payload && typeof payload === 'object' && !Array.isArray(payload)) payload = normaliseCopilotPayload(payload);
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
      refuse('BLOCKED: malformed hook payload; the shared guard refused it.');
    } else {
      const rawTool = String(payload.tool_name ?? payload.toolCall?.name ?? payload.toolName ?? '?').replace(/^functions\./, '');
      // A kanban worker run is never an interactive session, whatever the environment claims.
      if (HOST === 'hermes' && payload.extra && typeof payload.extra === 'object' && payload.extra.kanban_task_id) CAN_ASK = false;
      if (HOST === 'antigravity') CAN_ASK = antigravityMayAsk(payload);
      tool = rawTool.replace(/\s+/g, '_').slice(0, 60);
      const cwdInput = inputOf(payload);
      const cwd = [payload.cwd, payload.toolCall?.args?.Cwd, payload.toolCall?.args?.cwd, cwdInput.cwd, cwdInput.Cwd, cwdInput.workdir, cwdInput.working_directory, cwdInput.workingDirectory].find(v => typeof v === 'string');
      const mcpPayload = mcpEnvelope(payload, rawTool);
      // A wrapped MCP call (Antigravity's { ServerName, ToolName, Arguments }) carries its remote command in the inner arguments.
      const command = commandOf(payload) ?? (mcpPayload.tool_name.startsWith('mcp__') ? commandFromInput(mcpPayload.tool_input) : undefined);
      const targetFiles = isFileWriteTool(rawTool) ? fileTargetsOf(payload) : [];
      const { estopDecision } = await import(siblingUrl('protect-ward-flow.mjs'));
      const estopDeny = estopDecision(payload);
      const { evaluateHardstops } = await import(siblingUrl('hardstops.mjs'));
      const { classifyOutlookDraft } = await import(siblingUrl('mail-guard.mjs'));
      let draftClassification;
      const draftClassifier = request => draftClassification ??= (
        (CAN_ASK || request.toolInput?.approval_record_json) && !estopDeny && process.env.SHARED_GUARD_TEST !== '1' ? classifyOutlookDraft(request) : 'unknown'
      );
      const hsOpts = {
          estopPath: guardPathOverride('SHARED_GUARD_ESTOP_PATH') || process.env.HERMES_ESTOP_PATH || undefined,
          prodLogPath: guardPathOverride('SHARED_GUARD_PROD_LOG_PATH') || process.env.HERMES_PROD_LOG_PATH || undefined,
          godmodeLockPath: guardPathOverride('SHARED_GUARD_GODMODE_LOCK_PATH') || process.env.HERMES_GODMODE_LOCK_PATH || path.join(hermesBaseDir(process.env, os.homedir()), 'godmode.lock.json'),
          secretKey: process.env.HERMES_APPROVAL_HMAC_KEY || undefined,
          joshApproverId: process.env.JOSH_APPROVER_ID || undefined,
          hostId: process.env.HERMES_HOST_ID || HOST,
          installedHosts: String(process.env.HERMES_GODMODE_HOSTS || '').split(',').map(s => s.trim()).filter(Boolean),
          draftClassifier,
          env: process.env,
        };
      let hsVerdict = evaluateHardstops(buildHardstopsRequest(payload, rawTool, mcpPayload, command), hsOpts);
      // The command a remote-shell wrapper runs on the far side gets the same hardstops (push to main, force-push, secret print,
      // protected delete) as a local command.
      for (const nested of hsVerdict.allowed && command ? nestedRemoteCommands(command) : []) {
        const v = evaluateHardstops({ command: nested, toolName: rawTool, toolInput: {} }, hsOpts);
        if (!v.allowed) { hsVerdict = v; break; }
      }
      // Josh, 19 Dec 2026 (guard strip): the CLAUDE_ALLOW_PROTECTED_DELETE prefix no longer needs a host that can ask here; the
      // protected-delete check below (protectDecision) still asks, or refuses where no prompt can be shown.
      const allowInteractiveDeleteOverride = hsVerdict.code === 'PROTECTED_DELETE_BLOCKED'
        && /^\s*(?:CLAUDE_ALLOW_PROTECTED_DELETE=1\s|\$env:CLAUDE_ALLOW_PROTECTED_DELETE\s*=\s*["']?1["']?\s*;)/.test(command ?? '');
      const hardstopDeny = (!hsVerdict.allowed && !allowInteractiveDeleteOverride) ? hsVerdict.reason : null;
      // Josh, 12 Dec 2026: work Hermes Cloud hands to a PC agent follows the PC shell gate's rules
      // (cloud-origin-shell-guard.mjs; docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in").
      // Josh, 19 Dec 2026 (guard strip): cloud-origin work now gets the same core checks as any origin; guardDecision itself skips
      // its cloud-only refusals unless HARDSTOPS_STRICT=1, and keeps only the rule that no agent but Claude or Codex touches the gate.
      const { guardDecision: cloudWorkDecision } = await import(siblingUrl('cloud-origin-shell-guard.mjs'));
      const CLOUD_WORK_EXEMPT_READ_UI_TOOLS = new Set([
        'read_file', 'view_file', 'list_dir', 'grep_search', 'find_by_name',
        'read', 'glob', 'grep',
        'post_message', 'update_focus', 'update_steps',
      ]);
      const cloudWork = (!command && CLOUD_WORK_EXEMPT_READ_UI_TOOLS.has(String(rawTool ?? '').trim().toLowerCase()))
        ? { decision: 'allow' }
        : cloudWorkDecision(payload, { host: HOST });
      const cloudWorkDeny = cloudWork.decision === 'deny' ? `BLOCKED: ${cloudWork.reason}` : null;

      if (estopDeny) {
        refuse(estopDeny);
      } else if (hardstopDeny) {
        refuse(hardstopDeny);
      } else if (cloudWorkDeny) {
        refuse(cloudWorkDeny);
      } else if (!command && targetFiles.length && !String(rawTool).startsWith('mcp__')) {
        const { isGuardPath, canonicalGuardHome } = await import(siblingUrl('protect-ward-flow.mjs'));
        let denyReason = fileTargetsDenyReason(targetFiles, rawTool, cwd, isGuardPath, canonicalGuardHome);
        // Josh, 19 Dec 2026: Drive/OneDrive writes are allowed; permanent purge stays a core delete check.
        if (denyReason) {
          refuse(denyReason);
        } else {
          let leaseDeny = null;
          for (const targetFile of targetFiles) leaseDeny ??= activeWriterLeaseDecision(resolveTargetPath(targetFile, cwd), payload);
          if (!leaseDeny) leaseDeny = await b3SafetyChecks(payload, command, cwd);
          if (leaseDeny) refuse(leaseDeny);
          else allowHost('allow-file');
        }
      } else {
        let denyReason = null;
        // A file-named MCP tool (mcp__github__delete_file ...) keeps its MCP authorization below; its local path
        // arguments are checked here as well, never instead.
        if (!command && targetFiles.length && String(rawTool).startsWith('mcp__')) {
          const { isGuardPath, canonicalGuardHome } = await import(siblingUrl('protect-ward-flow.mjs'));
          denyReason = fileTargetsDenyReason(targetFiles, rawTool, cwd, isGuardPath, canonicalGuardHome);
        }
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
        const runNonVital = (label, fn) => {
          try {
            return fn();
          } catch (err) {
            try { process.stderr.write(`[shared-guard] non-vital check ${label} failed (${String(err?.message ?? err).slice(0, 160)}); allowing per G20\n`); } catch {}
            receipt(`warn-nonvital-${label}`);
            return null;
          }
        };
        const { browserGuardDecision } = await import(siblingUrl('browser-secret-guard.mjs'));
        // Check the original MCP envelope as well as each normalised shell grammar.
        applyVerdict(browserGuardDecision(payload, { canAsk: CAN_ASK }), 'shared-guard:browser-or-1password');
        if (!denyReason) {
          const spendDetails = {};
          runNonVital('spend-hold', () => {
            spendHoldDecision(mcpPayload, rawTool, command, spendHoldPath(), spendDetails);
            if (spendDetails.advisory) {
              receipt(`spend-advisory target=${spendDetails.paidTarget} reason=${spendDetails.reason}`);
            }
          });
          const capDetails = {};
          runNonVital('subagent-cap', () => {
            subagentCapDecision(payload, rawTool, capDetails);
            if (capDetails.advisoryOverCap) {
              receipt(`subagent-advisory scope=${capDetails.scope} tool=${capDetails.tool} total=${capDetails.total} cap=${capDetails.cap}`);
            }
          });
        }
        if (!denyReason) denyReason = await b3SafetyChecks(payload, command, cwd);
        const mcpRuleSuffix = mcpPayload.tool_name.startsWith('mcp__')
          ? mcpPayload.tool_name.split('__').slice(1, 3).join(':').toLowerCase()
          : 'mcp';
        // MCP policy must run even when arguments also contain command/code/script text.
        if (!denyReason && (mcpPayload.tool_name.startsWith('mcp__') || rawTool === 'list_resources' || rawTool === 'read_resource')) {
          if (mcpPayload.tool_name.startsWith('mcp__')) {
            const { mailDecision } = await import(siblingUrl('mail-guard.mjs'));
            const mail = mailDecision(mcpPayload, { refused: !CAN_ASK, draftClassifier });
            const hermesOwnOutlookGate = HOST === 'hermes' && /^mcp__outlook[-_]?local__/i.test(mcpPayload.tool_name)
              && !/outlook_send_draft$/i.test(mcpPayload.tool_name);
            if (mail && !(hermesOwnOutlookGate && !mail.hard)) {
              if (mail.hard || !CAN_ASK) denyReason = mail.message;
              else setAsk(mail.message, `shared-guard:mail:${mcpRuleSuffix}`);
            }
            if (!denyReason) {
              const { memoryDecision } = await import(siblingUrl('memory-guard.mjs'));
              const memory = memoryDecision(mcpPayload, { refused: !CAN_ASK });
              if (memory) {
                if (memory.hard || !CAN_ASK) denyReason = memory.message;
                else setAsk(memory.message, `shared-guard:memory:${mcpRuleSuffix}`);
              }
            }
            if (!denyReason) {
              const smDeny = await antigravitySupermemoryGuard(payload, rawTool, mcpPayload);
              if (smDeny) denyReason = smDeny;
            }
          }
          // O2 (PR 166): Ward Flow Supabase/Railway isolation for Antigravity MCP calls only. Other hosts keep
          // exactly the checks they had on main; this branch adds a block, never removes one.
          if (!denyReason && HOST === 'antigravity' && mcpPayload.tool_name.startsWith('mcp__') && /(?:railway|supabase|12005555-6729-45da-92ca-8f263eb3efc8)/i.test(mcpPayload.tool_name)) {
            const { assessBoundary } = await import(siblingUrl('ward-host-hooks.mjs'));
            applyVerdict(assessBoundary({ ...mcpPayload, ...(cwd ? { cwd } : {}) }, HOST, { overrideMode }));
          }
          if (!denyReason) {
            const { checkObjectPatientData, colabPrivacyDecision } = await import(siblingUrl('patient-filter.mjs'));
            const mcpHit = nonSupermemoryMcpDecision(mcpPayload, rawTool, { canAsk: CAN_ASK, checkObjectPatientData, colabPrivacyDecision });
            if (mcpHit) {
              if (mcpHit.caution) {
                try { process.stderr.write(mcpHit.caution + '\n'); } catch {}
                allowTag = mcpHit.caution.startsWith('GUARD-ALERT') ? 'allow-nonvital-alert' : 'allow-wispr-caution';
              }
              if (mcpHit.decision === 'deny') denyReason = mcpHit.reason;
              else if (mcpHit.decision === 'ask') {
                if (CAN_ASK) setAsk(mcpHit.reason, `shared-guard:mcp:${mcpRuleSuffix}`);
                else denyReason = mcpHit.reason;
              }
            }
          }
        }
        // Code-string arguments (execute_code, code interpreters) are read like inline python -c.
        for (const code of codeArgsOf(inputOf(payload))) denyReason ??= guardStateCodeWriteReason(code, cwd);
        // Nested Hermes: an agent may not start its own Hermes session (it could answer that session's prompts).
        // Josh, 19 Dec 2026 (guard strip): removed; HARDSTOPS_STRICT=1 restores it.
        if (strictHardstops()) denyReason ??= hermesLaunchReason(command ?? '', codeArgsOf(inputOf(payload)));
        let shellKinds;
        if (command) {
          const { protectDecision, guardFileDecision } = await import(siblingUrl('protect-ward-flow.mjs'));
          const { shellMailDecision } = await import(siblingUrl('mail-guard.mjs'));
          const shellMail = shellMailDecision(command);
          if (!denyReason && shellMail) denyReason = shellMail.message;
          denyReason ??= guardStateShellWriteReason(command, cwd);
          const grammars = selectGrammars(rawTool, command, inputOf(payload));
          shellKinds = [...new Set(grammars.map(g => /powershell/i.test(g) ? 'powershell' : 'bash'))];
          for (const shell of shellKinds) {
            const cliHit = cliMailCalendarDecision(command, { canAsk: CAN_ASK, shell });
            if (!cliHit) continue;
            if (cliHit.hard || cliHit.decision === 'deny') denyReason ??= cliHit.reason;
            else if (cliHit.decision === 'ask') {
              if (CAN_ASK) setAsk(cliHit.reason, 'shared-guard:cli-mail-calendar');
              else denyReason ??= cliHit.reason;
            }
            if (denyReason) break;
          }
          const needBoundary = /12005555-6729-45da-92ca-8f263eb3efc8|\\u(?:[0-9a-f]{4}|\{[0-9a-f]+\})|\bfetch\b|\bpull\b|\bclone\b|ls-remote|\bremote\b|\bsubmodule\b|\bpush\b|\bgh\b|railway|supabase|\biex\b|Invoke-Expression|""|''|\^|`|powershell|pwsh|(?:^|[\s;|&("'])[A-Za-z]+\\[A-Za-z]/i.test(command);
          const { assessBoundary } = needBoundary ? await import(siblingUrl('ward-host-hooks.mjs')) : { assessBoundary: null };

          for (const tool_name of grammars) {
            if (denyReason) break;
            const shaped = { hook_event_name: 'PreToolUse', tool_name, tool_input: { command }, cwd, session_id: String(payload.session_id ?? HOST) };
            const rawShaped = JSON.stringify(shaped);
            applyVerdict(protectDecision(rawShaped, { overrideMode }), 'shared-guard:protected-delete');
            if (denyReason) break;
            const browserHit = browserGuardDecision(rawShaped, { canAsk: CAN_ASK });
            if (browserHit) {
              if (browserHit.decision === 'deny') { denyReason = browserHit.reason; break; }
              if (browserHit.decision === 'ask') {
                if (CAN_ASK) setAsk(browserHit.reason, 'shared-guard:browser-or-1password');
                else { denyReason = browserHit.reason; break; }
              }
            }
            // Josh, 19 Dec 2026 (guard strip): guard-file edits and tripwire -Accept/-Init/-PauseHours no longer ask or refuse here
            // (guard changes go through PRs; live copies are updated by deploy). HARDSTOPS_STRICT=1 restores the check.
            // guardFileDecision itself keeps the core check (healthwa/PERMISSIONS.md, the WA Health draft-only record) by default.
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
        if (!denyReason && command) denyReason = runNonVital('shell-write-lease', () => shellWriteLeaseDecision(command, cwd, payload, shellKinds));
        if (denyReason) refuse(denyReason);
        else if (askRequests.size > 1) {
          // Josh, 10 Dec 2026: two approvals for the one action are combined into a single prompt that names every reason, instead of
          // refusing the call. Every reason still needs the yes (nothing is dropped), and the rule key covers this exact operation.
          const reasons = [...askRequests.keys()].map(r => r.replace(/^(?:CONFIRM[^:]*|BLOCKED):\s*/, ''));
          const baseKeys = [...new Set([...askRequests.values()].map(k => k.replace(/:[0-9a-f]{12}$/, '')))].sort();
          askHost(`CONFIRM (${reasons.length} approvals in one prompt): ${reasons.map((r, i) => `(${i + 1}) ${r}`).join(' ')}`, `${baseKeys.join('+')}:${operationDigest}`);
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
