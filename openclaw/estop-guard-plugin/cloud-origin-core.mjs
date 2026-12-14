// Pure logic for the gateway's Cloud-origin node-exec check (route openclaw-node in cloud-intake.mjs).
//
// OpenClaw runs its agent loop on the hosted gateway. A run that Hermes Cloud (or anyone but Josh) starts there can
// send `exec` with host=node, which becomes `system.run` on the Windows node: the node runs with security full and
// ask off, and no PC hook sees the command. Josh, 13 Dec 2026 03:49Z decision card "Yes, all four" (agent-sent PC
// tasks allowed on OpenClaw, keeping the vital set): in a run not proven to be Josh's, a node exec runs unless it is a
// vital-set action (deleting, secrets, mail sends, money, the emergency stop) or cannot be read (an encoded or
// evaluated command). Those are refused, and the refusal names the pc-shell-gate submit line that puts the command on
// Josh's approval card. Anything this check cannot read counts as Hermes Cloud's work (fails closed).
//
// The vital-set words match the PC adapter's list (~/.paperclip/adapters/run-openclaw.mjs, VITAL_ACTIONS), with
// command forms added. Text checks can be dodged by a determined caller; they are the line Josh chose here.
//
// cloud-intake.mjs here is a byte copy of the repo-root file (cloud-origin-core.test.mjs checks it), so this folder
// can be copied to the gateway on its own.
import { HERMES_CLOUD_RE, isGateSubmit, submitLine } from './cloud-intake.mjs';

export const DEFAULTS = Object.freeze({
  enabled: true,
  // Where exec goes when a call names no host. 'node' fails closed; set 'gateway' only if the gateway config says so.
  defaultExecHost: 'node',
  ownerDeviceIds: [],
  cloudDeviceIds: [],
  cloudSessionKeyPatterns: [],
  pcNode: '',
  pcGate: '',
});

export const VITAL_COMMANDS = Object.freeze([
  ['delete', /\b(?:delet(?:e|es|ed|ing)|destroy|wipe|purge|erase|shred|rmdir|rd|del|rm|ri|remove-item|remove-itemproperty|clear-content|clear-recyclebin|format(?:-volume)?|diskpart|unlink|truncate|drop\s+(?:table|database|schema)|reg\s+delete|uninstall(?:-\w+)?)\b|\bgit\s+(?:clean|reset\s+--hard|branch\s+-D|push\b[^;&|\n]*(?:--force|\s-f\b|\s\+))|\bcipher\s+\/w|\bempty\s+(?:the\s+)?(?:trash|bin|recycle)|\b(?:os\.(?:remove|unlink|rmdir|removedirs)|shutil\.(?:rmtree|move)|(?:unlink|rm|rmdir)Sync|fs\.(?:promises\.)?(?:rm|unlink|rmdir)|send2trash)\b|\.(?:unlink|rmdir|rmtree)\s*\(|\[(?:System\.)?IO\.(?:File|Directory)\]::Delete/i],
  ['secrets', new RegExp(String.raw`\b(?:secrets?|credentials?|passwords?|passphrase|api[\s_-]?keys?|access[\s_-]?tokens?|bearer|auth[\s_-]?tokens?|private[\s_-]?keys?|ssh[\s_-]?keys?|1password|op\s+(?:read|item|inject|run)|dpapi|auth-profiles?|keychain|vault|cmdkey|get-credential|convertfrom-securestring|securestring|id_rsa|id_ed25519)\b|(?:^|[^\w.])\.(?:env|ssh|netrc|npmrc)\b|(?:^|[^\w.])_netrc\b|\bD:[\\/]secrets\b`
    // Credential files by name (review follow-up, PR 376): agent CLI sign-ins, GitHub CLI and Docker logins, and the
    // Chrome/Edge profile files that hold saved passwords and session cookies.
    + String.raw`|\.codex[\\/]auth\.json\b|\.gemini[\\/]oauth_creds\.json\b|(?:^|[\\/])(?:gh|GitHub CLI)[\\/]hosts\.ya?ml\b|\.docker[\\/]config\.json\b`
    + String.raw`|(?:Google[\\/]Chrome(?:\s(?:Beta|Dev|SxS))?|Chromium|Microsoft[\\/]Edge(?:\s(?:Beta|Dev|SxS))?)[\\/]User\sData[\\/](?:[^\\/\n"'|&;<>]+[\\/]){0,3}(?:Login\sData|Cookies|Local\sState)\b`
    + String.raw`|\b(?:google-chrome(?:-beta|-unstable)?|chromium|microsoft-edge(?:-beta|-dev)?)[\\/](?:[^\\/\n"'|&;<>]+[\\/]){0,3}(?:Login\sData|Cookies|Local\sState)\b`, 'i')],
  ['mail', /\b(?:send-mailmessage|smtplib|smtpclient|sendmail|outlook\.application)\b|\.send\s*\(|\b(?:send|reply|forward)\b[\s\S]{0,120}\b(?:wa\s*health|health\.wa\.gov\.au|nmhs|smhs|emhs|cahs|wacha)\b/i],
  ['money', /\b(?:pay(?:ment|ments|ing)?|purchase|buy|refund|invoice|transfer\s+(?:money|funds|\$)|bank(?:ing)?|credit\s+card|top[\s-]?up|subscribe|billing|checkout|crypto|stripe)\b/i],
  ['estop', /\bestop\b|stop-all-agents|timed_resume|kill-?switch|release-hold|\/api\/estop/i],
  // Inline interpreter code (python -c, node -e/-p/--eval, perl/ruby -e) and encoded or evaluated commands are not
  // read as shell text, so they count as vital (fail closed; cubic review, PR 366).
  ['unreadable', /--command-b64\b|\b(?:python[23]?|py|perl|ruby|php)(?:\.exe)?\b[^;&|\n]*\s-[a-zA-Z]*[ce]\b|\b(?:node|deno|bun)(?:\.exe)?\s+(?:-[a-zA-Z-]+\s+)*(?:-e|-p|--eval|--print)\b|(?:^|\s)-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc\w*)\s+\S|\b(?:iex|invoke-expression|frombase64string|certutil\s+-decode|base64\s+(?:-d|--decode))\b|\b(?:powershell|pwsh|cmd|bash|sh|python|py|node)(?:\.exe)?\s+[^;&|\n]*(?:-c|\/c|-command|-e(?:val)?)\s+["'][^"']*\$\(/i],
]);

const EXEC_TOOLS = new Set(['exec', 'bash', 'shell', 'system.run']);
// Tools whose only job is running a shell command on a paired node, so they always target the PC (no host
// parameter). node_exec ({node, command}) is what OpenClaw 2026.11.10 picked on 14 Dec 2026 for "run X on the PC
// node", directly and from code-mode (tools.node_exec); it was outside this check until then.
const NODE_EXEC_TOOLS = new Set(['node_exec', 'nodes_exec', 'node.exec', 'node_run', 'nodes_run']);

// Other ways a gateway run reaches Josh's PC besides exec (OpenClaw 2026.11.10, read from the hosted gateway 14 Dec
// 2026): the file-transfer tools (file_write, file_fetch, dir_list, dir_fetch), the `nodes` tool's raw `invoke`
// (invokeCommand + invokeParamsJson), the node's MCP tools (registered by the node, toolOwnerPluginId 'node-mcp',
// node command mcp.tools.call.v1) and agent.cli.claude.run.v1 (starts Claude CLI on the PC). Same rule as exec:
// in a run not proven to be Josh's, only vital-set actions and anything unreadable are refused.
// dir_fetch copies a whole folder, so it is its own op ('folder', see folderCopyRisk).
const FILE_TOOLS = new Map([['file_write', 'write'], ['file_fetch', 'read'], ['dir_list', 'read'], ['dir_fetch', 'folder']]);
const FILE_COMMANDS = new Map([['file.write', 'write'], ['file.create', 'write'], ['file.fetch', 'read'], ['file.stat', 'read'], ['dir.list', 'read'], ['dir.fetch', 'folder'], ['fs.listdir', 'read']]);
// For a path only the secrets and ESTOP classes apply: Josh allowed file edits anywhere else (13 Dec 2026), and a
// write never deletes. The secrets words already cover D:\secrets, .env, anything under .ssh, 1Password and
// credential files.
const PATH_CLASSES = new Set(['secrets', 'estop']);
// process actions that type into a running shell; a Cloud run could drive a node shell someone else started.
const PROCESS_INPUT_ACTIONS = /^(?:write|send[-_]?keys|submit|paste|input|stdin)$/i;

const list = v => (Array.isArray(v) ? v.map(String).filter(Boolean) : []);

export function settings(cfg = {}) {
  const c = cfg?.cloudGuard && typeof cfg.cloudGuard === 'object' ? cfg.cloudGuard : {};
  return {
    enabled: c.enabled !== false,
    defaultExecHost: c.defaultExecHost === 'gateway' || c.defaultExecHost === 'sandbox' ? c.defaultExecHost : 'node',
    ownerDeviceIds: list(c.ownerDeviceIds),
    cloudDeviceIds: list(c.cloudDeviceIds),
    cloudSessionKeyPatterns: list(c.cloudSessionKeyPatterns),
    pcNode: typeof c.pcNode === 'string' ? c.pcNode : '',
    pcGate: typeof c.pcGate === 'string' ? c.pcGate : '',
  };
}

/** Who started this run. Josh only when OpenClaw itself proves it (requester.senderIsOwner) and no Cloud sign shows. */
export function runOrigin(ctx, s = settings()) {
  const r = ctx?.requester && typeof ctx.requester === 'object' ? ctx.requester : null;
  const sessionKey = String(ctx?.sessionKey ?? '');
  const labels = [sessionKey, r?.channel, r?.accountId, r?.senderId, ctx?.agentId].filter(v => typeof v === 'string');
  if (labels.some(v => HERMES_CLOUD_RE.test(v))) return { cloud: true, signal: 'names Hermes Cloud' };
  for (const p of s.cloudSessionKeyPatterns) {
    let re;
    try { re = new RegExp(p, 'i'); } catch { return { cloud: true, signal: 'unreadable cloudSessionKeyPatterns entry' }; }
    if (re.test(sessionKey)) return { cloud: true, signal: 'session key matches a Cloud pattern' };
  }
  if (r?.deviceId && s.cloudDeviceIds.includes(String(r.deviceId))) return { cloud: true, signal: 'Hermes Cloud device' };
  if (!r || r.senderIsOwner !== true) return { cloud: true, signal: 'requester not proven to be Josh' };
  if (r.deviceId && s.ownerDeviceIds.length && !s.ownerDeviceIds.includes(String(r.deviceId))) {
    return { cloud: true, signal: 'device is not one of Josh\'s' };
  }
  return { cloud: false, signal: 'Josh' };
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

/** The vital-set actions a command asks for (empty when none). */
export function vitalInCommand(command) {
  const text = String(command ?? '');
  return VITAL_COMMANDS.filter(([, re]) => re.test(text)).map(([name]) => name);
}

const refuse = blockReason => ({ block: true, blockReason });

// Files that hold the guards, the approval path or remote trust count as the emergency stop: rewriting them would
// switch the stop off or let a caller past it. Matched on the path parsePath gives back (forward slashes, dot
// segments resolved, streams and trailing dots gone); names are matched as whole path segments.
const GUARD_PATH_RE = new RegExp([
  String.raw`(?:^|[\\/])\.claude[\\/](?:settings(?:\.local)?\.json|hooks(?:[\\/]|$)|CLAUDE\.md$)`,
  String.raw`(?:^|[\\/])\.codex[\\/](?:hooks(?:[\\/]|$)|hooks\.json$|config\.toml$|AGENTS\.md$)`,
  String.raw`(?:^|[\\/])(?:josh-estop-guard|estop-guard-plugin)(?:[\\/]|$)`,
  String.raw`(?:^|[\\/])exec-approvals\.json$`,
  String.raw`(?:^|[\\/])OpenClawTray[\\/]settings\.json$`,
  String.raw`(?:^|[\\/])\.openclaw[\\/](?:openclaw\.json$|plugins(?:[\\/]|$))`,
  String.raw`(?:^|[\\/])ai-rules[\\/](?:hooks(?:[\\/]|$)|scripts[\\/]hooks(?:[\\/]|$)|core\.md$|global-rules\.md$)`,
  // The ai-rules guards themselves, by name wherever the repo is checked out (review, PR 376).
  String.raw`(?:^|[\\/])(?:hardstops\.(?:mjs|py)|pc-shell-gate(?:-keys)?\.(?:mjs|ps1)|cloud-intake\.mjs|cloud-origin-shell-guard\.mjs|cloud_origin_env\.py|run-ward-shell-hook\.mjs|ward-host-hooks\.mjs|protect-ward-flow\.mjs|emergency_stop_holds\.py|native-memory-hook\.py|onepassword-redact-hook\.mjs)$`,
  String.raw`(?:^|[\\/])\.paperclip[\\/]adapters(?:[\\/]|$)`,
  String.raw`(?:^|[\\/])pc-control(?:[\\/]|$)`,
  String.raw`(?:^|[\\/])approve-cloud\.ps1$`,
  String.raw`(?:^|[\\/])\.ssh[\\/]authorized_keys2?$`,
  // Other agents' settings and Windows start-up hooks: a write there outlives the run.
  String.raw`(?:^|[\\/])\.gemini[\\/](?:settings\.json|GEMINI\.md|trustedFolders\.json)$`,
  String.raw`(?:^|[\\/])\.?hermes[\\/](?:config\.yaml$|plugins(?:[\\/]|$))`,
  String.raw`(?:^|[\\/])(?:WindowsPowerShell|PowerShell)[\\/][\w.]*profile\.ps1$`,
  String.raw`(?:^|[\\/])Start Menu[\\/]Programs[\\/]Startup(?:[\\/]|$)`,
  String.raw`stop[-_]all[-_]agents`,
].join('|'), 'i');

// A script or config named for a guard ("shell-guard.mjs", "cloud-origin-shell-guard.mjs", "estop.json",
// "hardstops.py"): one of the words split out of the name by - _ or . is a guard word. Read word by word, so a long
// name cannot make the check slow; "routeGuard.js" is one word and is not a guard file.
const GUARD_NAME_WORDS = new Set(['guard', 'guards', 'estop', 'hardstop', 'hardstops']);
const GUARD_NAME_EXT = /\.(?:mjs|cjs|js|ps1|psm1|py|json|cmd|bat)$/i;
const isGuardName = name => {
  const ext = GUARD_NAME_EXT.exec(name);
  return Boolean(ext) && name.slice(0, ext.index).toLowerCase().split(/[-_.]/).some(w => GUARD_NAME_WORDS.has(w));
};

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

const PATH_VITAL_COMMANDS = VITAL_COMMANDS.filter(([name]) => PATH_CLASSES.has(name));

const SHORT_NAME_RE = /~\d+(?:\.|$)/;

/**
 * The vital-set classes a path touches. strict (the default, for file-tool paths and path-like argument values) also
 * counts a path it cannot place as unreadable: an 8.3 short name ("CLAUDE~1" hides the real name), a ".." above the
 * start, or a segment of only dots and spaces. shortNames (on whenever strict is) counts only the 8.3 short names, and
 * only in segments with no whitespace (a real short name has none), so a bare value joined under a working folder
 * ({cwd: ".claude", path: "SETTIN~1.JSO"}) is judged on the joined path, not on the bare value (review, PR 376).
 */
export function pathVital(p, { strict = true, shortNames = strict } = {}) {
  const { path: s, segs, climbed, unclear } = parsePath(p);
  const hits = [];
  const short = strict ? segs.some(seg => SHORT_NAME_RE.test(seg)) : shortNames && segs.some(seg => !/\s/.test(seg) && SHORT_NAME_RE.test(seg));
  if ((strict && (climbed || unclear)) || short) hits.push('unreadable');
  for (const [name, re] of PATH_VITAL_COMMANDS) if (re.test(s)) hits.push(name);
  if (!hits.includes('estop') && (GUARD_PATH_RE.test(s) || (segs.length && isGuardName(segs[segs.length - 1])))) hits.push('estop');
  return hits;
}

/**
 * Why a whole-folder copy (dir_fetch, dir.fetch) from a run not proven to be Josh's is refused. The copy reads every
 * file under the folder and the gateway cannot see what is there, so the folder is checked against the guarded
 * locations both ways: the folder is or is inside one, or holds one (a drive or filesystem root, a home folder,
 * Users, AppData, Documents, or a folder such as .claude, .codex or ai-rules that holds guard files). Any other folder could still hold a .env or key file that would be refused on its own, so it is
 * refused too (fail closed, review PR 376); single files go through file_fetch and their own check.
 */
// Folders that hold guard files or agent settings (GUARD_PATH_RE): a copy of one, or of anything inside it, is refused.
const GUARDED_FOLDER_NAMES = new Set(['.claude', '.codex', '.gemini', '.hermes', 'hermes', '.openclaw', 'openclawtray',
  '.paperclip', 'ai-rules', 'josh-estop-guard', 'estop-guard-plugin', 'pc-control', 'windowspowershell', 'powershell', 'start menu']);

export function folderCopyRisk(p) {
  const { root, segs, climbed, unclear } = parsePath(p);
  const vital = pathVital(p);
  if (vital.length) return `the folder is or is inside a vital-set location (${vital.join(', ')})`;
  const low = segs.map(x => x.toLowerCase());
  if (!low.length) return `the folder is a drive or filesystem root (${root || 'current folder'}), which holds Josh's keys, secrets and guards`;
  const home = (low[0] === 'users' || low[0] === 'home' || low[0] === 'documents and settings') && low.length <= 2;
  const appData = low[0] === 'users' && low[2] === 'appdata' && low.length <= 4;
  if (home || appData || (root === '/' && low[0] === 'root' && low.length === 1)) {
    return 'the folder holds Josh\'s home folder or app data (.ssh, .claude, .codex, agent settings and guards)';
  }
  if (low.some(x => GUARDED_FOLDER_NAMES.has(x)) || (low[0] === 'users' && low.length === 3 && low[2] === 'documents')) {
    return 'the folder is, or holds, a folder of guard or agent settings files';
  }
  if (climbed || unclear) return 'the folder could not be placed';
  return 'a whole-folder copy cannot be checked file by file (it could hold a .env or key file)';
}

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

// Node commands (or node MCP tools) that change what the node itself allows: the same as editing exec-approvals.json.
const NODE_POLICY_COMMANDS = /^system[._]execapprovals[._]set$/i;
const NODE_UPLOAD_COMMANDS = /^terminal[._]upload$/i;
// terminal.upload names its target in more than one field; every one given is checked, so a harmless `path` cannot
// hide a guarded `destination` (review, PR 376).
const UPLOAD_PATH_KEYS = ['path', 'destination', 'dest', 'target', 'targetPath', 'remotePath', 'to', 'file', 'filePath'];
const NODE_MCP_COMMANDS = /^mcp\.tools\.call\.v\d+$/;
const NODE_AGENT_RUN_COMMANDS = /^agent\.cli\.[a-z0-9_.-]+\.run(?:\.v\d+)?$/;
// Node commands a run not proven to be Josh's may send through `nodes invoke` (review, PR 376: anything else fails
// closed, so a new file, fs, mcp, agent or system command is refused until it is added here on purpose):
// - passed as they are: they read the device or show something on it and touch no file (device.*, system.which,
//   system.notify, camera.*, screen.*, location.*, canvas.* except canvas.eval, mcp.tools.list.v*);
// - computer.act and canvas.eval carry typed text or code, so their values get the same check as node MCP calls;
// - browser.proxy (documented in openclaw/README.md) passes, but a local file path in its values gets the path check.
const SAFE_NODE_COMMANDS = /^(?:device\.[a-z0-9_.]+|system\.(?:which|notify)|camera\.[a-z0-9_.]+|screen\.[a-z0-9_.]+|location\.[a-z0-9_.]+|canvas\.(?!eval$)[a-z0-9_.]+|mcp\.tools\.list\.v\d+)$/;
const CHECKED_NODE_COMMANDS = /^(?:computer\.act|canvas\.eval)$/;
const BROWSER_NODE_COMMANDS = /^browser\.proxy$/;
const LOCAL_PATH_RE = /^(?:file:\/\/\/?|[A-Za-z]:[\\/]|\\\\|~[\\/])|\\/i;

const fileAction = (op, paths) => ({ kind: 'file', op, paths });
const leafAction = (kind, name, obj, what) => {
  const leaves = leavesOf(obj);
  return leaves == null ? { kind: 'unreadable', what } : { kind, name, leaves, cwds: cwdValues(obj) };
};

/**
 * What a non-exec tool call asks the PC node to do, or null when it does not reach the node.
 * { kind: 'file', op: 'read'|'write'|'folder', paths } | { kind: 'mcp'|'agent'|'browser', name, leaves, cwds } |
 * { kind: 'policy', what } | { kind: 'unreadable'|'unknown', what }
 */
export function nodeAction(toolName, params, ctx) {
  const tool = String(toolName ?? '').trim().toLowerCase();
  const p = params && typeof params === 'object' ? params : {};
  if (FILE_TOOLS.has(tool)) return fileAction(FILE_TOOLS.get(tool), [p.path]);
  if (String(ctx?.toolOwnerPluginId ?? '') === 'node-mcp') {
    if (NODE_POLICY_COMMANDS.test(tool)) return { kind: 'policy', what: tool };
    return leafAction('mcp', String(toolName), p, 'node MCP call');
  }
  if (tool !== 'nodes' || String(p.action ?? '').trim().toLowerCase() !== 'invoke') return null;
  const command = String(p.invokeCommand ?? '').trim().toLowerCase();
  const inner = parseJson(p.invokeParamsJson);
  if (inner == null) return { kind: 'unreadable', what: `node command ${command || '(none)'}` };
  if (NODE_POLICY_COMMANDS.test(command)) return { kind: 'policy', what: command };
  if (FILE_COMMANDS.has(command)) return fileAction(FILE_COMMANDS.get(command), [inner.path]);
  if (NODE_UPLOAD_COMMANDS.test(command)) {
    const given = UPLOAD_PATH_KEYS.filter(k => inner[k] !== undefined && inner[k] !== null).map(k => inner[k]);
    return fileAction('write', given);
  }
  if (NODE_MCP_COMMANDS.test(command)) return leafAction('mcp', command, inner, command);
  if (NODE_AGENT_RUN_COMMANDS.test(command)) return leafAction('agent', command, inner, command);
  if (CHECKED_NODE_COMMANDS.test(command)) return leafAction('mcp', command, inner, command);
  if (BROWSER_NODE_COMMANDS.test(command)) return leafAction('browser', command, inner, command);
  if (SAFE_NODE_COMMANDS.test(command)) return null;
  return { kind: 'unknown', what: command || '(none)' };
}

const isAbsolutePath = p => parsePath(p).root !== '';

function decideNodeAction(action, origin) {
  const who = `this run was not started by Josh (${origin.signal})`;
  if (action.kind === 'unreadable') {
    return refuse(`BLOCKED: ${who} and the ${action.what} on Josh's PC could not be read (fail-closed).`);
  }
  if (action.kind === 'unknown') {
    return refuse(`BLOCKED: ${who} and node command ${action.what} is not on the list of node commands such a run may send (fail-closed). Ask Josh to do it himself.`);
  }
  if (action.kind === 'policy') {
    return refuse(`BLOCKED: ${who} and ${action.what} would change what Josh's PC node allows (ESTOP class). Ask Josh to do it himself.`);
  }
  if (action.kind === 'file') {
    if (!action.paths.length || action.paths.some(x => typeof x !== 'string' || !x.trim())) {
      return refuse(`BLOCKED: ${who} and the file path on Josh's PC could not be read (fail-closed).`);
    }
    if (action.op === 'folder') {
      return refuse(`BLOCKED: ${who} and it asks to copy a whole folder off Josh's PC: ${folderCopyRisk(action.paths[0])}. Fetch single files instead, or ask Josh.`);
    }
    const vital = new Set(action.paths.flatMap(x => pathVital(x)));
    if (!vital.size) return undefined;
    const verb = action.op === 'write' ? 'write to' : 'read';
    return refuse(`BLOCKED: ${who} and it asks to ${verb} a vital-set file (${[...vital].join(', ')}) on Josh's PC. Ask Josh to do it himself.`);
  }
  // MCP calls, computer.act and agent runs: the tool name and argument values, joined with spaces so flags read as
  // shell text, plus a path check on every value, whatever its length, alone and under each working-folder value
  // (an MCP file tool can name a guard file). Values that look like paths are checked strictly; a value joined under a
  // working folder always gets the 8.3 short-name check. Natural-language
  // prompts can still word a vital action so no rule sees it; that is the same limit as run-openclaw.mjs's task-text
  // check, which Josh chose. browser.proxy values get only the path check, and only when they look like local paths.
  const vital = new Set(action.kind === 'browser' ? [] : vitalInCommand([action.name, ...action.leaves].join(' ')));
  for (const leaf of action.leaves) {
    if (action.kind === 'browser' && !LOCAL_PATH_RE.test(leaf)) continue;
    const local = action.kind === 'browser' ? leaf.replace(/^file:\/\/\/?/i, '') : leaf;
    const strict = /[\\/]/.test(local);
    pathVital(local, { strict }).forEach(v => vital.add(v));
    if (!isAbsolutePath(local)) {
      // The joined path always gets the short-name check: "SETTIN~1.JSO" alone looks like a plain word, but under
      // ".claude" it can be settings.json (review follow-up, PR 376).
      for (const cwd of action.cwds) pathVital(`${cwd}/${local}`, { strict, shortNames: true }).forEach(v => vital.add(v));
    }
  }
  if (!vital.size) return undefined;
  const what = action.kind === 'agent' ? 'an agent run on Josh\'s PC' : action.kind === 'browser' ? 'a PC browser call' : 'a PC MCP tool call';
  return refuse(`BLOCKED: ${who} and ${what} asks for a vital-set action (${[...vital].join(', ')}), which OpenClaw cannot put on his approval card. Ask Josh to do it himself.`);
}

/** Returns undefined (no objection) or a before_tool_call block result. */
export function decideCloudExec({ toolName, params, ctx, cfg } = {}) {
  const s = settings(cfg);
  if (!s.enabled) return undefined;
  const tool = String(toolName ?? '').trim().toLowerCase();
  const isNodeExec = NODE_EXEC_TOOLS.has(tool);
  const isExec = isNodeExec || EXEC_TOOLS.has(tool);
  const isProcessInput = tool === 'process' && PROCESS_INPUT_ACTIONS.test(String(params?.action ?? ''));
  if (!isExec && !isProcessInput) {
    const action = nodeAction(toolName, params, ctx);
    if (!action) return undefined;
    const origin = runOrigin(ctx, s);
    return origin.cloud ? decideNodeAction(action, origin) : undefined;
  }
  if (isExec && !isNodeExec && !targetsNode(params, s)) return undefined;
  const origin = runOrigin(ctx, s);
  if (!origin.cloud) return undefined;
  if (isProcessInput) {
    return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}), so it cannot type into a running shell. Start a new exec instead.`);
  }
  const base = params?.command ?? params?.cmd;
  if (typeof base !== 'string' || !base.trim()) {
    return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}) and the command on Josh's PC could not be read (fail-closed).`);
  }
  // Separate argument lists (args/argv) are part of the command: scan them too, and refuse any that are not plain
  // strings, so a vital or encoded part cannot hide outside `command` (review of PR 407, 14 Dec 2026).
  const extra = [];
  for (const key of ['args', 'argv', 'arguments']) {
    const v = params?.[key];
    if (v === undefined || v === null) continue;
    const list = Array.isArray(v) ? v : [v];
    if (!list.every(a => typeof a === 'string' || typeof a === 'number')) {
      return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}) and the command's ${key} on Josh's PC could not be read (fail-closed).`);
    }
    extra.push(...list.map(String));
  }
  const command = extra.length ? `${base} ${extra.join(' ')}` : base;
  const paths = s.pcNode && s.pcGate ? { node: s.pcNode, gate: s.pcGate } : null;
  if (paths && !extra.length && isGateSubmit(command, paths)) return undefined;
  // No low-risk shortcut: a plain read of a secret or the ESTOP file is still a vital-set action (review, PR 366).
  const vital = vitalInCommand(command);
  if (!vital.length) return undefined;
  let how = 'Ask Josh to run it himself.';
  if (paths) {
    try { how = `To put it on Josh's approval card, run exactly this instead: ${submitLine(command, 'agent', paths)}`; } catch { /* keep the plain refusal */ }
  }
  return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}) and the command asks for a vital-set action (${vital.join(', ')}), which OpenClaw cannot put on his approval card. ${how}`);
}
