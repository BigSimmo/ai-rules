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
  ['secrets', /\b(?:secrets?|credentials?|passwords?|passphrase|api[\s_-]?keys?|access[\s_-]?tokens?|bearer|auth[\s_-]?tokens?|private[\s_-]?keys?|ssh[\s_-]?keys?|1password|op\s+(?:read|item|inject|run)|dpapi|auth-profiles?|keychain|vault|cmdkey|get-credential|convertfrom-securestring|securestring|id_rsa|id_ed25519)\b|(?:^|[^\w.])\.env\b|\bD:[\\/]secrets\b/i],
  ['mail', /\b(?:send-mailmessage|smtplib|smtpclient|sendmail|outlook\.application)\b|\.send\s*\(|\b(?:send|reply|forward)\b[\s\S]{0,120}\b(?:wa\s*health|health\.wa\.gov\.au|nmhs|smhs|emhs|cahs|wacha)\b/i],
  ['money', /\b(?:pay(?:ment|ments|ing)?|purchase|buy|refund|invoice|transfer\s+(?:money|funds|\$)|bank(?:ing)?|credit\s+card|top[\s-]?up|subscribe|billing|checkout|crypto|stripe)\b/i],
  ['estop', /\bestop\b|stop-all-agents|timed_resume|kill-?switch|release-hold|\/api\/estop/i],
  // Inline interpreter code (python -c, node -e/-p/--eval, perl/ruby -e) and encoded or evaluated commands are not
  // read as shell text, so they count as vital (fail closed; cubic review, PR 366).
  ['unreadable', /--command-b64\b|\b(?:python[23]?|py|perl|ruby|php)(?:\.exe)?\b[^;&|\n]*\s-[a-zA-Z]*[ce]\b|\b(?:node|deno|bun)(?:\.exe)?\s+(?:-[a-zA-Z-]+\s+)*(?:-e|-p|--eval|--print)\b|(?:^|\s)-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc\w*)\s+\S|\b(?:iex|invoke-expression|frombase64string|certutil\s+-decode|base64\s+(?:-d|--decode))\b|\b(?:powershell|pwsh|cmd|bash|sh|python|py|node)(?:\.exe)?\s+[^;&|\n]*(?:-c|\/c|-command|-e(?:val)?)\s+["'][^"']*\$\(/i],
]);

const EXEC_TOOLS = new Set(['exec', 'bash', 'shell', 'system.run']);

// Other ways a gateway run reaches Josh's PC besides exec (OpenClaw 2026.11.10, read from the hosted gateway 14 Dec
// 2026): the file-transfer tools (file_write, file_fetch, dir_list, dir_fetch), the `nodes` tool's raw `invoke`
// (invokeCommand + invokeParamsJson), the node's MCP tools (registered by the node, toolOwnerPluginId 'node-mcp',
// node command mcp.tools.call.v1) and agent.cli.claude.run.v1 (starts Claude CLI on the PC). Same rule as exec:
// in a run not proven to be Josh's, only vital-set actions and anything unreadable are refused.
const FILE_TOOLS = new Map([['file_write', 'write'], ['file_fetch', 'read'], ['dir_list', 'read'], ['dir_fetch', 'read']]);
const FILE_COMMANDS = new Map([['file.write', 'write'], ['file.create', 'write'], ['file.fetch', 'read'], ['file.stat', 'read'], ['dir.list', 'read'], ['dir.fetch', 'read'], ['fs.listdir', 'read']]);
const NODE_MCP_COMMAND = 'mcp.tools.call.v1';
const NODE_AGENT_RUN_COMMANDS = /^agent\.cli\.[a-z0-9_-]+\.run\.v\d+$/;
// For a path only the secrets and ESTOP classes apply: Josh allowed file edits anywhere else (13 Dec 2026), and a
// write never deletes. The secrets words already cover D:\secrets, .env, ssh keys, 1Password and credential files.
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
// switch the stop off or let a caller past it. Names are matched as whole path segments.
const GUARD_PATH_RE = new RegExp([
  String.raw`(?:^|[\\/])\.claude[\\/](?:settings(?:\.local)?\.json|hooks[\\/]|CLAUDE\.md$)`,
  String.raw`(?:^|[\\/])josh-estop-guard(?:[\\/]|$)`,
  String.raw`(?:^|[\\/])exec-approvals\.json$`,
  String.raw`(?:^|[\\/])ai-rules[\\/](?:hooks[\\/]|scripts[\\/]hooks[\\/]|core\.md$|global-rules\.md$)`,
  String.raw`(?:^|[\\/])\.paperclip[\\/]adapters[\\/]`,
  String.raw`(?:^|[\\/])pc-control[\\/]`,
  String.raw`(?:^|[\\/])approve-cloud\.ps1$`,
  String.raw`(?:^|[\\/])\.ssh[\\/]authorized_keys2?$`,
  String.raw`(?:^|[\\/])(?:[\w.]*[-_.])?(?:guard|estop|hardstop)(?:[-_.][\w.-]*)?\.(?:mjs|cjs|js|ps1|psm1|py|json|cmd|bat)$`,
  String.raw`stop[-_]all[-_]agents`,
].join('|'), 'i');

// Windows writes "x.json.", "x.json " and "x.json::$DATA" to x.json, and "\\?\" prefixes skip normalising; an 8.3
// short name ("CLAUDE~1") hides the real name, so a path with one cannot be read (fail closed).
export function normalisePath(p) {
  let s = String(p ?? '').trim().replace(/^(?:\\\\|\/\/)[?.][\\/]/, '').replace(/\\/g, '/');
  for (let i = 0; i < 3; i += 1) s = s.replace(/[. ]+$/, '').replace(/::\$DATA$/i, '').replace(/:[^/:]*:\$DATA$/i, '');
  return s.split('/').map(seg => seg.replace(/[. ]+$/, '')).join('/');
}

export const pathVital = p => {
  const s = normalisePath(p);
  if (/(?:^|\/)[^/]*~\d+(?:\.[^/]*)?(?:\/|$)/.test(s)) return ['unreadable'];
  const hits = vitalInCommand(s).filter(name => PATH_CLASSES.has(name));
  if (GUARD_PATH_RE.test(s) && !hits.includes('estop')) hits.push('estop');
  return hits;
};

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

// Node commands (or node MCP tools) that change what the node itself allows: the same as editing exec-approvals.json.
const NODE_POLICY_COMMANDS = /^system[._]execapprovals[._]set$/i;
const NODE_UPLOAD_COMMANDS = /^terminal[._]upload$/i;

/**
 * What a non-exec tool call asks the PC node to do, or null when it does not reach the node.
 * { kind: 'file', op, path } | { kind: 'mcp'|'agent', name, leaves } | { kind: 'policy', what } | { kind: 'unreadable', what }
 */
export function nodeAction(toolName, params, ctx) {
  const tool = String(toolName ?? '').trim().toLowerCase();
  const p = params && typeof params === 'object' ? params : {};
  if (FILE_TOOLS.has(tool)) return { kind: 'file', op: FILE_TOOLS.get(tool), path: p.path };
  if (String(ctx?.toolOwnerPluginId ?? '') === 'node-mcp') {
    if (NODE_POLICY_COMMANDS.test(tool)) return { kind: 'policy', what: tool };
    const leaves = leavesOf(p);
    return leaves == null ? { kind: 'unreadable', what: 'node MCP call' } : { kind: 'mcp', name: String(toolName), leaves };
  }
  if (tool !== 'nodes' || String(p.action ?? '').trim().toLowerCase() !== 'invoke') return null;
  const command = String(p.invokeCommand ?? '').trim().toLowerCase();
  const inner = parseJson(p.invokeParamsJson);
  if (inner == null) return { kind: 'unreadable', what: `node command ${command || '(none)'}` };
  if (NODE_POLICY_COMMANDS.test(command)) return { kind: 'policy', what: command };
  if (FILE_COMMANDS.has(command)) return { kind: 'file', op: FILE_COMMANDS.get(command), path: inner.path };
  if (NODE_UPLOAD_COMMANDS.test(command)) return { kind: 'file', op: 'write', path: inner.path ?? inner.destination ?? inner.dest };
  if (command === NODE_MCP_COMMAND || NODE_AGENT_RUN_COMMANDS.test(command)) {
    const leaves = leavesOf(inner);
    if (leaves == null) return { kind: 'unreadable', what: command };
    return { kind: command === NODE_MCP_COMMAND ? 'mcp' : 'agent', name: command, leaves };
  }
  return null; // other node commands (status, screen, browser) are outside the vital set
}

function decideNodeAction(action, origin) {
  const who = `this run was not started by Josh (${origin.signal})`;
  if (action.kind === 'unreadable') {
    return refuse(`BLOCKED: ${who} and the ${action.what} on Josh's PC could not be read (fail-closed).`);
  }
  if (action.kind === 'policy') {
    return refuse(`BLOCKED: ${who} and ${action.what} would change what Josh's PC node allows (ESTOP class). Ask Josh to do it himself.`);
  }
  if (action.kind === 'file') {
    if (typeof action.path !== 'string' || !action.path.trim()) {
      return refuse(`BLOCKED: ${who} and the file path on Josh's PC could not be read (fail-closed).`);
    }
    const vital = pathVital(action.path);
    if (!vital.length) return undefined;
    const verb = action.op === 'write' ? 'write to' : 'read';
    return refuse(`BLOCKED: ${who} and it asks to ${verb} a vital-set file (${vital.join(', ')}) on Josh's PC. Ask Josh to do it himself.`);
  }
  // MCP calls and agent runs: the tool name and argument values, joined with spaces so flags read as shell text, plus
  // a path check on each value (an MCP file tool can name a guard file). Natural-language prompts can still word a
  // vital action so no rule sees it; that is the same limit as run-openclaw.mjs's task-text check, which Josh chose.
  const text = [action.name, ...action.leaves].join(' ');
  const vital = new Set(vitalInCommand(text));
  for (const leaf of action.leaves) {
    if (/[\\/]/.test(leaf) && leaf.length < 1024) pathVital(leaf).forEach(v => vital.add(v));
  }
  if (!vital.size) return undefined;
  const what = action.kind === 'mcp' ? 'a PC MCP tool call' : 'an agent run on Josh\'s PC';
  return refuse(`BLOCKED: ${who} and ${what} asks for a vital-set action (${[...vital].join(', ')}), which OpenClaw cannot put on his approval card. Ask Josh to do it himself.`);
}

/** Returns undefined (no objection) or a before_tool_call block result. */
export function decideCloudExec({ toolName, params, ctx, cfg } = {}) {
  const s = settings(cfg);
  if (!s.enabled) return undefined;
  const tool = String(toolName ?? '').toLowerCase();
  const isExec = EXEC_TOOLS.has(tool);
  const isProcessInput = tool === 'process' && PROCESS_INPUT_ACTIONS.test(String(params?.action ?? ''));
  if (!isExec && !isProcessInput) {
    const action = nodeAction(toolName, params, ctx);
    if (!action) return undefined;
    const origin = runOrigin(ctx, s);
    return origin.cloud ? decideNodeAction(action, origin) : undefined;
  }
  if (isExec && !targetsNode(params, s)) return undefined;
  const origin = runOrigin(ctx, s);
  if (!origin.cloud) return undefined;
  if (isProcessInput) {
    return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}), so it cannot type into a running shell. Start a new exec instead.`);
  }
  const command = params?.command ?? params?.cmd;
  if (typeof command !== 'string' || !command.trim()) {
    return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}) and the command on Josh's PC could not be read (fail-closed).`);
  }
  const paths = s.pcNode && s.pcGate ? { node: s.pcNode, gate: s.pcGate } : null;
  if (paths && isGateSubmit(command, paths)) return undefined;
  // No low-risk shortcut: a plain read of a secret or the ESTOP file is still a vital-set action (review, PR 366).
  const vital = vitalInCommand(command);
  if (!vital.length) return undefined;
  let how = 'Ask Josh to run it himself.';
  if (paths) {
    try { how = `To put it on Josh's approval card, run exactly this instead: ${submitLine(command, 'agent', paths)}`; } catch { /* keep the plain refusal */ }
  }
  return refuse(`BLOCKED: this run was not started by Josh (${origin.signal}) and the command asks for a vital-set action (${vital.join(', ')}), which OpenClaw cannot put on his approval card. ${how}`);
}
