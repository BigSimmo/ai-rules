// Core checks for tool calls that reach Josh's PC through the OpenClaw node (exec with host=node, node_exec, the
// file-transfer tools, `nodes invoke`, node MCP tools and agent runs on the PC). No PC hook sees these calls, so the
// gateway applies the same core lines every PC agent gets there:
//   - ESTOP: nothing on the node may release, rewrite or delete the emergency stop or its state files;
//   - secrets: no read or write of SSH keys, D:\\secrets, .env files, credential stores, browser cookie/login stores
//     or 1Password secret reads (op read/item/inject/run/document).
//
// Josh, 19 Dec 2026 (guard strip: "remove all the guards and rules you can ... while also ensuring you keep the core
// useful ones"; cloud origin gets "same core checks as every origin; no extra card/refusal"): the Cloud-origin check
// (decideCloudExec, its second before_tool_call hook, the run-origin test, the vital-set keyword refusals for delete,
// mail, money, bank, pay, secret words and inline code such as python -c, the guard-file paths, the folder-copy,
// unknown-node-command, exec-approvals and typing-into-a-shell refusals, and the pc-shell-gate submit line) is gone.
// What is left runs inside the ESTOP hook for every run, Josh's own included, because only Josh releases an ESTOP and
// no agent prints a secret. Encoded commands (-EncodedCommand, FromBase64String, Invoke-Expression) are still refused
// because they would hide an ESTOP or secret target; a malformed call (no readable command or path) fails closed.
//
// cloud-intake.mjs here is a byte copy of the repo-root file (cloud-origin-core.test.mjs checks it), so this folder
// can be copied to the gateway on its own.
//
// Josh, 19 Dec 2026 13:51 AWST ("Keep mask and mail rule"; the 14 Dec gap where node_exec skipped the shared guard): node
// exec (exec with host=node, node_exec, system.run on the PC node), the file-transfer tools, node MCP tools and any
// MCP-shaped or unknown tool now get the same core check every other route uses:
//   - a command run on the PC gets the shared hardstops (push to main, force-push, secret print, protected delete), the
//     same evaluateHardstops call the PC shell hook makes;
//   - the content a call carries (file_write content, node MCP arguments, MCP-shaped tool arguments) gets the one shared
//     core content filter (secrets, card/bank numbers, TFN/Medicare/passport numbers, a UMRN next to a likely patient
//     name). No extra ask, no free pass.
// hardstops.mjs and patient-filter.mjs here are byte copies of the repo-root files (the test checks them).
import os from 'node:os';
import { estopReadOnlyCall, evaluateHardstops } from './hardstops.mjs';
import { checkObjectPatientData, describeFilterReasons } from './patient-filter.mjs';

export const DEFAULTS = Object.freeze({
  enabled: true,
  // Where exec goes when a call names no host. 'node' fails closed; set 'gateway' only if the gateway config says so.
  defaultExecHost: 'node',
});

export const CORE_COMMANDS = Object.freeze([
  ['secrets', new RegExp(String.raw`(?:^|[^\w.])\.(?:env|ssh|netrc|npmrc)\b|(?:^|[^\w.])_netrc\b|\bid_(?:rsa|ed25519|ecdsa|dsa)\b|\bD:[\\/]secrets\b`
    + String.raw`|\bop\s+(?:read|item|inject|run|document)\b|\bcmdkey\b|\bvaultcmd\b|get-storedcredential|convertfrom-securestring|\.dpapi\b|\.kdbx\b`
    + String.raw`|[\\/]microsoft[\\/](?:credentials|protect|vault)\b`
    // Credential files by name (PR 376): agent CLI sign-ins, GitHub CLI and Docker logins, and the Chrome/Edge profile
    // files that hold saved passwords and session cookies.
    + String.raw`|\.codex[\\/]auth\.json\b|\.gemini[\\/]oauth_creds\.json\b|(?:^|[\\/])(?:gh|GitHub CLI)[\\/]hosts\.ya?ml\b|\.docker[\\/]config\.json\b`
    + String.raw`|(?:Google[\\/]Chrome(?:\s(?:Beta|Dev|SxS))?|Chromium|Microsoft[\\/]Edge(?:\s(?:Beta|Dev|SxS))?)[\\/]User\sData[\\/](?:[^\\/\n"'|&;<>]+[\\/]){0,3}(?:Login\sData|Cookies|Local\sState)\b`
    + String.raw`|\b(?:google-chrome(?:-beta|-unstable)?|chromium|microsoft-edge(?:-beta|-dev)?)[\\/](?:[^\\/\n"'|&;<>]+[\\/]){0,3}(?:Login\sData|Cookies|Local\sState)\b`, 'i')],
  ['estop', /\bestop\b|stop-all-agents|timed_resume|kill-?switch|release-hold|\/api\/estop|estop-edge-cache|(?:^|[\\/\s])holds\.json\b/i],
  ['hidden', /\b(?:powershell|pwsh)(?:\.exe)?\b[^;&|\n]*\s[-\/\u2013\u2014](?:e|ec|en|enc|enco|encod|encode|encoded|encodedc\w*)\s+\S|\b(?:iex|invoke-expression|frombase64string|certutil\s+-decode)\b/i],
]);
const PATH_CLASSES = new Set(['secrets', 'estop']);
const PATH_CORE_COMMANDS = CORE_COMMANDS.filter(([name]) => PATH_CLASSES.has(name));

const EXEC_TOOLS = new Set(['exec', 'bash', 'shell', 'system.run']);
// Tools whose only job is running a shell command on a paired node, so they always target the PC.
const NODE_EXEC_TOOLS = new Set(['node_exec', 'nodes_exec', 'node.exec', 'node_run', 'nodes_run']);
const FILE_TOOLS = new Map([['file_write', 'write'], ['file_fetch', 'read'], ['dir_list', 'read'], ['dir_fetch', 'folder']]);
const FILE_COMMANDS = new Map([['file.write', 'write'], ['file.create', 'write'], ['file.fetch', 'read'], ['file.stat', 'read'], ['dir.list', 'read'], ['dir.fetch', 'folder'], ['fs.listdir', 'read']]);

const list = v => (Array.isArray(v) ? v.map(String).filter(Boolean) : []);

export function settings(cfg = {}) {
  const c = cfg?.cloudGuard && typeof cfg.cloudGuard === 'object' ? cfg.cloudGuard : {};
  return {
    enabled: c.enabled !== false,
    defaultExecHost: c.defaultExecHost === 'gateway' || c.defaultExecHost === 'sandbox' ? c.defaultExecHost : 'node',
  };
}

/** True when this exec call would run on the paired node (the PC) rather than on the gateway or in a sandbox. */
export function targetsNode(params, s = settings()) {
  const p = params && typeof params === 'object' ? params : {};
  const host = p.host == null ? 'auto' : String(p.host).toLowerCase();
  if (host === 'node' || (p.node != null && String(p.node).trim())) return true;
  if (host === 'auto') return s.defaultExecHost === 'node';
  if (p.elevated === true) return s.defaultExecHost === 'node';
  return host !== 'gateway' && host !== 'sandbox'; // an unknown host value counts as the node
}

/** The core classes a command asks for (empty when none). */
export function coreInCommand(command) {
  const text = String(command ?? '');
  return CORE_COMMANDS.filter(([, re]) => re.test(text)).map(([name]) => name);
}

// Reading, searching or writing about the emergency stop's code is not lifting it, and .env.example holds no secrets (draft for Josh's
// approval, 31 Dec 2026). The stop's own state (the ESTOP file and its .json files) and every real .env stay refused, read or write.
const STOP_STATE_RE = /(?:stop-all-agents|timed_resume|estop-edge-cache|(?:^|[^\w])holds)[^\s"'\\/]*\.json/i;
const lastSegment = token => {
  const { segs, climbed, unclear } = parsePath(token);
  return climbed || unclear ? '' : segs.at(-1) ?? '';
};
const isEnvExample = token => /^[\w.:\\/ -]+$/.test(token) && lastSegment(token) === '.env.example';

/** For a command that can only look: which core classes it still touches. Null when it is not positively look-only. */
function coreInLook(command) {
  if (!estopReadOnlyCall({ command }) || /[%^*?~\n]/.test(command)) return null;
  // Plain letters only, and none of the programs whose options can run or write something (find -exec, tree -o, rg --pre).
  if (/[^\t\x20-\x7e]/.test(command) || /(?:^|[;|&])\s*(?:find|tree|rg)(?:\.exe)?(?=\s|$)/i.test(command)) return null;
  // A quote inside a word ("ES""TOP") would hide a name from the checks below: only whole quoted words are read.
  if (/["']/.test(command.replace(/(^|\s|--grep=)(?:"[^"']*"|'[^"']*')(?=[\s;|&]|$)/g, '$1'))) return null;
  let stop = STOP_STATE_RE.test(command);
  const kept = [];
  for (const stmt of command.split(/&&|\|\||[;|&]/)) {
    const tokens = stmt.match(/"[^"]*"|'[^']*'|\S+/g) ?? [];
    const words = tokens.map(t => t.replace(/^(["'])([\s\S]*)\1$/, '$2'));
    const grep = /^(?:grep|rg)(?:\.exe)?$/i.test(words[0] ?? '');
    // The word being searched for is not a file. Only flags that take no value may come before it.
    let pattern = grep ? words.findIndex((w, i) => i > 0 && !w.startsWith('-')) : -1;
    if (pattern > 0 && !words.slice(1, pattern).every(w => /^-[rRniIwlLcHhsqoFPv]+$/.test(w))) pattern = -1;
    if (words.some(w => /^--(?:reg|fil)|^-[a-z]*[ef]/i.test(w)) && grep) pattern = -1;
    words.forEach((word, i) => {
      if (i === pattern || word.startsWith('--grep=') || words[i - 1] === '--grep') return;
      if ([word, ...word.split(/[=:,]/)].some(part => /^estop$/i.test(parsePath(part).segs.at(-1) ?? ''))) stop = true;
      if (/(?:^|[\\/])estop[\\/]/i.test(word)) stop = true;
    });
    kept.push(...words.map(w => (isEnvExample(w) ? 'x' : w)));
  }
  const rest = kept.join(' ');
  return CORE_COMMANDS.filter(([name, re]) => (name === 'estop' ? stop : re.test(rest))).map(([name]) => name);
}

// `git commit` with plain quoted messages: the message is words, so the stop check reads the command without it. Double quotes, or single
// quotes with nothing a shell could act on, and nothing that expands, so cmd, PowerShell and bash all read the message the same way.
const COMMIT_WORDS_RE = /^(\s*(?:cd\s+[\w.:\\/-]+\s+&&\s+)?git(?:\s+-C\s+[\w.:\\/-]+)?\s+commit(?:\s+(?:-[asqv]+|--amend|--signoff))*)((?:\s+(?:-[asqv]*m|--message)(?:\s+|=)(?:"[^"\\`$%^!\r\n\u201c-\u201f]*"|'[^'"\\`$%^!;&|<>()\r\n\u2018-\u201b]*'))+)(?=\s|$)/;

/** The core classes of a command that runs on the PC, judged by what it does rather than by the words it holds. */
function coreInNodeCommand(command) {
  const hits = coreInCommand(command);
  if (!hits.some(name => PATH_CLASSES.has(name))) return hits;
  const look = coreInLook(command);
  if (look) return look;
  const wordless = command.replace(COMMIT_WORDS_RE, '$1 -m x');
  return hits.filter(name => name !== 'estop' || coreInCommand(wordless).includes('estop'));
}

const refuse = blockReason => ({ block: true, blockReason });

/**
 * Resolves a path the way Windows would before it is matched (review, PR 376): "\\?\" prefixes go, "\" becomes "/",
 * repeated separators collapse, "." and ".." segments are resolved, any NTFS stream on any segment (":$DATA",
 * "::$INDEX_ALLOCATION", ":$I30:$INDEX_ALLOCATION", ":name") is dropped, and trailing dots and spaces come off each
 * segment. `climbed` is set when a ".." goes above the start and `unclear` when a segment is only dots and spaces
 * (other than "." and ".."); callers treat either as unreadable (fail closed).
 */
export function parsePath(p) {
  let s = String(p ?? '').trim().replace(/^(?:\\\\|\/\/)[?.][\\/]/, '').replace(/\\/g, '/');
  let root = '';
  let m;
  if ((m = /^([A-Za-z]:)(\/?)/.exec(s))) root = m[1] + m[2];
  else if ((m = /^\/+/.exec(s))) root = m[0].length >= 2 ? '//' : '/';
  else if ((m = /^~(?:\/|$)/.exec(s))) root = '~/';
  if (m) s = s.slice(m[0].length);
  const segs = [];
  let climbed = false;
  let unclear = false;
  for (const raw of s.split('/')) {
    const seg = raw.replace(/:[\s\S]*$/, '');
    if (seg === '' || seg === '.') continue;
    if (seg === '..') {
      if (segs.length) segs.pop(); else climbed = true;
      continue;
    }
    if (/^[. ]+$/.test(seg)) { unclear = true; continue; }
    const name = seg.replace(/[. ]+$/, '');
    if (name) segs.push(name);
  }
  return { path: root + segs.join('/'), root, segs, climbed, unclear };
}

export const normalisePath = p => parsePath(p).path;

const parseJson = text => {
  if (text == null || (typeof text === 'string' && text === '')) return {};
  if (typeof text !== 'string') return null;
  try {
    const v = JSON.parse(text);
    return v && typeof v === 'object' ? v : null;
  } catch { return null; }
};

/** Every string (and number) value in a params object, in order; keys are left out (a key such as "format" is not an action). */
export function stringLeaves(v, out = [], depth = 0) {
  if (depth > 12 || out.length > 2000) throw new Error('params too deep or too large to read');
  if (typeof v === 'string') out.push(v);
  else if (typeof v === 'number' || typeof v === 'boolean') out.push(String(v));
  else if (Array.isArray(v)) v.forEach(x => stringLeaves(x, out, depth + 1));
  else if (v && typeof v === 'object') Object.values(v).forEach(x => stringLeaves(x, out, depth + 1));
  return out;
}

const leavesOf = v => { try { return stringLeaves(v); } catch { return null; } };

// Working-folder values in MCP or agent arguments: a bare name such as "settings.json" is checked against each one
// too, so {cwd: ".../.claude", path: "settings.json"} reads as .claude/settings.json (review, PR 376).
const CWD_KEY = /^(?:cwd|workdir|work_?dir|working_?dir(?:ectory)?|dir|directory|folder|root|base_?dir|base_?path)$/i;
function cwdValues(v, out = [], depth = 0) {
  if (depth > 12 || !v || typeof v !== 'object') return out;
  for (const [k, x] of Object.entries(v)) {
    if (typeof x === 'string' && CWD_KEY.test(k) && x.trim()) out.push(x);
    else if (x && typeof x === 'object') cwdValues(x, out, depth + 1);
  }
  return out;
}


/** The same for a file that is only read: source code named after the stop, and .env.example, are ordinary files. */
const STOP_SOURCE_RE = /^[\w.-]+\.(?:[cm]?[jt]sx?|py|md)$/i;
function readPathCore(p) {
  const hits = pathCore(p);
  const name = lastSegment(p);
  if (!hits.length || !(STOP_SOURCE_RE.test(name) || name === '.env.example')) return hits;
  if (name !== '.env.example' && pathCore(name).includes('secrets')) return hits;
  return pathCore(`${parsePath(p).path.slice(0, -name.length)}x`);
}

/** The core classes a path touches (secrets, estop), after Windows path tricks are resolved. */
export function pathCore(p) {
  const { path: s } = parsePath(p);
  return PATH_CORE_COMMANDS.filter(([, re]) => re.test(s) || re.test(`${s}/`)).map(([name]) => name);
}

const NODE_UPLOAD_COMMANDS = /^terminal[._]upload$/i;
const UPLOAD_PATH_KEYS = ['path', 'destination', 'dest', 'target', 'targetPath', 'remotePath', 'to', 'file', 'filePath'];
const LEAF_NODE_COMMANDS = /^(?:mcp\.tools\.call\.v\d+|agent\.cli\.[a-z0-9_.-]+\.run(?:\.v\d+)?|computer\.act|canvas\.eval|browser\.proxy)$/;

const fileAction = (op, paths) => ({ kind: 'file', op, paths });
const leafAction = (name, obj, what) => {
  const leaves = leavesOf(obj);
  return leaves == null ? { kind: 'unreadable', what } : { kind: 'leaves', name, leaves, cwds: cwdValues(obj), obj };
};

/**
 * What a non-exec tool call asks the PC node to do, or null when it does not reach the node (or carries nothing a
 * core check reads). { kind: 'file', op, paths } | { kind: 'leaves', name, leaves, cwds } | { kind: 'unreadable', what }
 */
export function nodeAction(toolName, params, ctx) {
  const tool = String(toolName ?? '').trim().toLowerCase();
  const p = params && typeof params === 'object' ? params : {};
  if (FILE_TOOLS.has(tool)) return fileAction(FILE_TOOLS.get(tool), [p.path]);
  if (String(ctx?.toolOwnerPluginId ?? '') === 'node-mcp') return leafAction(String(toolName), p, 'node MCP call');
  if (tool !== 'nodes' || String(p.action ?? '').trim().toLowerCase() !== 'invoke') return null;
  const command = String(p.invokeCommand ?? '').trim().toLowerCase();
  const inner = parseJson(p.invokeParamsJson);
  if (inner == null) return { kind: 'unreadable', what: `node command ${command || '(none)'}` };
  if (FILE_COMMANDS.has(command)) return fileAction(FILE_COMMANDS.get(command), [inner.path]);
  if (NODE_UPLOAD_COMMANDS.test(command)) {
    const given = UPLOAD_PATH_KEYS.filter(k => inner[k] !== undefined && inner[k] !== null).map(k => inner[k]);
    return fileAction('write', given);
  }
  if (LEAF_NODE_COMMANDS.test(command)) return leafAction(command, inner, command);
  return null;
}

// The shared hardstops for a command that runs on the PC. The gateway has its own ESTOP check (estop-core.mjs), so the
// PC ESTOP path is not read here, and the production-write log goes nowhere on the gateway.
const HARDSTOP_OPTS = Object.freeze({ estopPath: '', prodLogPath: os.devNull, env: { HERMES_PROD_LOG_PATH: os.devNull } });
export function sharedHardstops(command, toolName = 'exec') {
  const v = evaluateHardstops({ command: String(command ?? ''), toolName: String(toolName ?? 'exec'), toolInput: {} }, { ...HARDSTOP_OPTS });
  return v && v.allowed === false ? refuse(`${v.reason} (shared hardstops, OpenClaw node)`) : undefined;
}

/** The one shared core content filter over a tool call's arguments; undefined when clean. */
export function coreContent(params, label = 'this call') {
  if (params == null || typeof params !== 'object') return undefined;
  const r = checkObjectPatientData(params, { tier: 'paperclip_write' });
  if (!r.blocked) return undefined;
  return refuse(`BLOCKED: core content filter: ${label} on Josh's PC carries ${describeFilterReasons(r.reasons)} (${r.reasons.join(', ')}). Remove it and try again.`);
}

// A tool that looks like an MCP tool or comes from an MCP plugin. These get the core content check by default (an unknown
// or newly added tool is not a free pass and gets no extra ask).
const MCP_TOOL_RE = /^mcp[_.]|__/i;
export function isMcpShapedTool(toolName, ctx) {
  return MCP_TOOL_RE.test(String(toolName ?? '')) || /mcp/i.test(String(ctx?.toolOwnerPluginId ?? ''));
}

const isAbsolutePath = p => parsePath(p).root !== '';
const WHY = { secrets: 'a secret or credential store', estop: 'the emergency stop (only Josh releases it)', hidden: 'an encoded or evaluated command that would hide its target' };
const because = classes => classes.map(c => WHY[c] ?? c).join(' and ');

function decideNodeAction(action, params) {
  if (action.kind === 'unreadable') return refuse(`BLOCKED: the ${action.what} on Josh's PC could not be read (fail-closed).`);
  if (action.kind === 'file') {
    if (!action.paths.length || action.paths.some(x => typeof x !== 'string' || !x.trim())) {
      return refuse('BLOCKED: the file path on Josh\'s PC could not be read (fail-closed).');
    }
    const hits = new Set(action.paths.flatMap(x => (action.op === 'read' ? readPathCore(x) : pathCore(x))));
    if (hits.size) return refuse(`BLOCKED: this touches ${because([...hits])} on Josh's PC (core line).`);
    return action.op === 'write' ? coreContent(params, 'this file transfer') : undefined;
  }
  const hits = new Set(coreInCommand([action.name, ...action.leaves].join(' ')));
  for (const leaf of action.leaves) {
    const local = leaf.replace(/^file:\/\/\/?/i, '');
    pathCore(local).forEach(v => hits.add(v));
    if (!isAbsolutePath(local)) for (const cwd of action.cwds) pathCore(`${cwd}/${local}`).forEach(v => hits.add(v));
  }
  if (hits.size) return refuse(`BLOCKED: this call on Josh's PC asks for ${because([...hits])} (core line).`);
  for (const key of ['command', 'cmd', 'script']) {
    const c = action.obj?.[key];
    if (typeof c === 'string' && c.trim()) {
      const hs = sharedHardstops(c, action.name);
      if (hs) return hs;
    }
  }
  return coreContent(action.obj, `the ${action.name} call`);
}

/** Returns undefined (no objection) or a before_tool_call block result. Applies to every run, whoever started it. */
export function decideCoreNode({ toolName, params, ctx, cfg } = {}) {
  const s = settings(cfg);
  if (!s.enabled) return undefined;
  const tool = String(toolName ?? '').trim().toLowerCase();
  const isNodeExec = NODE_EXEC_TOOLS.has(tool);
  const isExec = isNodeExec || EXEC_TOOLS.has(tool);
  if (!isExec) {
    const action = nodeAction(toolName, params, ctx);
    if (action) {
      const p = params && typeof params === 'object' ? params : {};
      const inner = String(p.action ?? '').toLowerCase() === 'invoke' ? parseJson(p.invokeParamsJson) : p;
      return decideNodeAction(action, inner ?? p);
    }
    return isMcpShapedTool(toolName, ctx) ? coreContent(params, `the ${String(toolName).slice(0, 60)} call`) : undefined;
  }
  if (!isNodeExec && !targetsNode(params, s)) return undefined;
  const base = params?.command ?? params?.cmd;
  if (typeof base !== 'string' || !base.trim()) return refuse('BLOCKED: the command on Josh\'s PC could not be read (fail-closed).');
  const extra = [];
  for (const key of ['args', 'argv', 'arguments']) {
    const v = params?.[key];
    if (v === undefined || v === null) continue;
    const items = Array.isArray(v) ? v : [v];
    if (!items.every(a => typeof a === 'string' || typeof a === 'number')) {
      return refuse(`BLOCKED: the command's ${key} on Josh's PC could not be read (fail-closed).`);
    }
    extra.push(...items.map(String));
  }
  const full = extra.length ? `${base} ${extra.join(' ')}` : base;
  const hits = coreInNodeCommand(full);
  if (hits.length) return refuse(`BLOCKED: this command on Josh's PC asks for ${because(hits)} (core line).`);
  // The shared content filter also reads the command text (secrets; a name next to a UMRN/MRN), JOSA-953 review.
  const content = coreContent({ command: full }, 'this command');
  if (content) return content;
  return sharedHardstops(full, tool);
}
