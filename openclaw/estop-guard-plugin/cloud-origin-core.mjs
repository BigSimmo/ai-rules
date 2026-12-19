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
  return leaves == null ? { kind: 'unreadable', what } : { kind: 'leaves', name, leaves, cwds: cwdValues(obj) };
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

const isAbsolutePath = p => parsePath(p).root !== '';
const WHY = { secrets: 'a secret or credential store', estop: 'the emergency stop (only Josh releases it)', hidden: 'an encoded or evaluated command that would hide its target' };
const because = classes => classes.map(c => WHY[c] ?? c).join(' and ');

function decideNodeAction(action) {
  if (action.kind === 'unreadable') return refuse(`BLOCKED: the ${action.what} on Josh's PC could not be read (fail-closed).`);
  if (action.kind === 'file') {
    if (!action.paths.length || action.paths.some(x => typeof x !== 'string' || !x.trim())) {
      return refuse('BLOCKED: the file path on Josh\'s PC could not be read (fail-closed).');
    }
    const hits = new Set(action.paths.flatMap(x => pathCore(x)));
    if (!hits.size) return undefined;
    return refuse(`BLOCKED: this touches ${because([...hits])} on Josh's PC (core line).`);
  }
  const hits = new Set(coreInCommand([action.name, ...action.leaves].join(' ')));
  for (const leaf of action.leaves) {
    const local = leaf.replace(/^file:\/\/\/?/i, '');
    pathCore(local).forEach(v => hits.add(v));
    if (!isAbsolutePath(local)) for (const cwd of action.cwds) pathCore(`${cwd}/${local}`).forEach(v => hits.add(v));
  }
  if (!hits.size) return undefined;
  return refuse(`BLOCKED: this call on Josh's PC asks for ${because([...hits])} (core line).`);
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
    return action ? decideNodeAction(action) : undefined;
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
  const hits = coreInCommand(extra.length ? `${base} ${extra.join(' ')}` : base);
  if (!hits.length) return undefined;
  return refuse(`BLOCKED: this command on Josh's PC asks for ${because(hits)} (core line).`);
}
