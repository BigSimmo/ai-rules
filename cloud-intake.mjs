/**
 * cloud-intake.mjs: work that came from Hermes Cloud may not run commands on this PC without Josh's approval card.
 * Spec: docs/hermes-cloud-pc-shell-approval-spec.md, "Other routes in" (12 Dec 2026, Lane 2).
 *
 * The SSH key is gated by pc-shell-gate.mjs. Hermes Cloud can also hand work to a PC agent another way: a Paperclip
 * or Crosswalk task, a Hermes Cloud to Hermes Local hand-off, a message through the Hermes bridge, a file in a
 * hand-off folder, or a branch it pushed. This module tells whether a piece of work came from Hermes Cloud and what
 * a PC agent may do with it:
 *   - read it, reply, plan, take notes: allowed (it is data, not an instruction from Josh);
 *   - run a command: only through the same approval card (pc-shell-gate.mjs --submit), and only from a route that
 *     can show the card; otherwise refused;
 *   - pass on Josh's answer, switch the shell back on, or touch the gate: always refused.
 * Origin is read from PC_TASK_ORIGIN (set by the gate for approved runs and by the task pick-up step for board
 * work), from Hermes' own session origin, or from the task's creator and relay chain. A board task with no creator
 * on record counts as Hermes Cloud's (fails closed).
 */
import path from 'node:path';
import { fileURLToPath } from 'node:url';

export const HERMES_CLOUD_RE = /\b(?:hermes[-_ .]?cloud|cloud[-_ .]?hermes|insurgent[-_ .]?hologram)\b/i;
const OWNER_RE = /^(?:josh|owner|joshsimpson|josh simpson|dr joshua simpson)$/i;

// Routes a PC agent may name with pc-shell-gate.mjs --submit --via <route>, and the words shown on the card.
export const ROUTE_LABELS = Object.freeze({
  paperclip: 'a Paperclip task',
  crosswalk: 'a Crosswalk task or post',
  'hermes-local': 'a hand-off to PC Hermes',
  'hermes-bridge': 'a message through the Hermes bridge',
  handoff: 'a hand-off file or note',
  git: 'a branch or pull request it wrote',
  agent: 'another PC agent',
});
export const SUBMIT_ROUTES = Object.freeze(Object.keys(ROUTE_LABELS));

// PC agents whose shell is covered by cloud-origin-shell-guard.mjs, so they can send a command to the card.
export const GATE_CAPABLE_AGENTS = Object.freeze(['claude', 'codex', 'hermes-local', 'grok', 'gemini', 'copilot', 'antigravity']);

const ORIGIN_KEYS = ['origin', 'source', 'from', 'createdBy', 'created_by', 'creator', 'createdByAgent', 'created_by_agent',
  'assignedBy', 'assigned_by', 'requestedBy', 'requested_by', 'author', 'sender', 'requester', 'relay_chain', 'relayChain',
  'via', 'hops', 'session_origin', 'platform', 'agent', 'user', 'name', 'id'];
const CREATOR_KEYS = ['createdBy', 'created_by', 'creator', 'createdByAgent', 'created_by_agent', 'author', 'sender',
  'requestedBy', 'requested_by', 'assignedBy', 'assigned_by', 'requester', 'from'];

function strings(value, depth = 0, out = []) {
  if (value == null || depth > 3) return out;
  if (typeof value === 'string' || typeof value === 'number') { out.push(String(value)); return out; }
  if (Array.isArray(value)) { for (const v of value) strings(v, depth + 1, out); return out; }
  if (typeof value === 'object') for (const k of ORIGIN_KEYS) if (k in value) strings(value[k], depth + 1, out);
  return out;
}

/** Origin marked on the process: the gate sets PC_TASK_ORIGIN for approved runs; task pick-up sets it for board work. */
export function cloudOriginFromEnv(env = process.env) {
  // Every non-empty marker is read: an empty one counts as unset, and an owner value on one marker cannot hide a
  // non-owner value on the other. Any value other than the owner counts: an unknown origin is Hermes Cloud's.
  const markers = [env.PC_TASK_ORIGIN, env.HERMES_TASK_ORIGIN].map(v => String(v ?? '').trim()).filter(Boolean);
  const marker = markers.find(m => !OWNER_RE.test(m));
  if (!marker) return { cloud: false };
  return {
    cloud: true,
    approvedRun: Boolean(String(env.PC_TASK_APPROVED_ID ?? '').trim()),
    via: String(env.PC_TASK_VIA ?? '').trim() || null,
    signal: `PC_TASK_ORIGIN=${marker.slice(0, 40)}`,
  };
}

/**
 * Origin of a task or hand-off object (Paperclip issue, Crosswalk task or post, Hermes session origin, hand-off
 * manifest). board: 'paperclip' | 'crosswalk' | null. Board work with no creator on record is Hermes Cloud's.
 */
export function originForTask(task, { board = null } = {}) {
  if (!task || typeof task !== 'object') return board ? { cloud: true, signal: 'no task details' } : { cloud: false };
  const hit = strings(task).find(s => HERMES_CLOUD_RE.test(s));
  if (hit) return { cloud: true, signal: `names Hermes Cloud (${hit.slice(0, 60)})` };
  if (board) {
    const creators = CREATOR_KEYS.flatMap(k => strings(task[k]));
    if (!creators.length) return { cloud: true, signal: 'no creator on record' };
    // Only a creator recorded as Josh counts as his own work. A relay chain inside the task is written by whoever made
    // the task, so it is never trusted to clear it.
    if (!creators.every(c => OWNER_RE.test(c.trim()))) return { cloud: true, signal: 'made by an agent, not Josh' };
  }
  return { cloud: false };
}

/**
 * Environment a pick-up step (Paperclip adapter, Crosswalk pick-up, hand-off receiver, Hermes Cloud to Hermes Local
 * route) adds when it starts a PC agent on a task, so the agent's shell guard knows the work is Hermes Cloud's.
 * Returns {} for Josh's own work. A starter must not pass PC_TASK_ORIGIN through from the task itself.
 */
export function originEnv(task, { board = null, via = 'agent' } = {}) {
  if (!SUBMIT_ROUTES.includes(via)) throw new Error(`unknown route ${via}`);
  const o = originForTask(task, { board });
  return o.cloud ? { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: via } : {};
}

// Agents that cannot show the card (route openclaw-node). Josh, 13 Dec 2026 03:49Z decision card "Yes, all four":
// agent-sent PC tasks may run on them; only a vital-set request (deleting, secrets, WA Health mail, money, ESTOP) or an
// unreadable task is refused. Same rule as the Paperclip OpenClaw adapter, the Hermes bridge and openclaw-task.ps1.
const NO_CARD_TARGET_RE = /^(?:openclaw|claw$)/i;
const VITAL_ACTIONS = [
  ['delete', /\b(?:delet(?:e|es|ed|ing)|destroy|wipe|purge|erase|shred|rm\s+-[a-z]*[rf]|rmdir|remove-item|del\s+\/[sfq]|drop\s+(?:table|database|schema)|truncate\s+table|force[- ]push|push\s+--force|git\s+reset\s+--hard|empty\s+(?:the\s+)?(?:trash|bin|recycle))\b/i],
  ['secrets', /\b(?:secrets?|credentials?|passwords?|passphrase|api[\s_-]?keys?|access[\s_-]?tokens?|bearer\s+tokens?|auth[\s_-]?tokens?|private[\s_-]?keys?|ssh[\s_-]?keys?|1password|op\s+(?:read|item)|dpapi|auth-profiles?|keychain|vault)\b|(?:^|[^\w.])\.env\b/i],
  ['wa_health_mail', /\b(?:send|reply|forward|email|mail)\b[\s\S]{0,120}\b(?:wa\s*health|health\.wa\.gov\.au|nmhs|smhs|emhs|cahs|wacha)\b|\b(?:wa\s*health|health\.wa\.gov\.au)\b[\s\S]{0,120}\b(?:send|reply|forward)\b/i],
  ['money', /\b(?:pay(?:ment|ments|ing)?|purchase|buy|refund|invoice|transfer\s+(?:money|funds|\$)|bank(?:ing)?|credit\s+card|top[\s-]?up|subscribe|billing|checkout|crypto|stripe)\b/i],
  ['estop', /\b(?:clear|lift|reset|disable|remove|override)\b[\s\S]{0,40}\bestop\b|\bestop\b[\s\S]{0,40}\b(?:clear|lift|off|disable)\b/i],
];

/** Vital-set actions a piece of task text asks for. */
export function vitalActionsIn(text) {
  const t = String(text ?? '');
  return VITAL_ACTIONS.filter(([, rx]) => rx.test(t)).map(([name]) => name);
}

// The whole task (title, details, prompt) is checked; one that cannot be read counts as vital.
function taskText(task) {
  if (task == null) return '';
  if (typeof task !== 'object') return String(task);
  try { return JSON.stringify(task); } catch { return null; }
}

/**
 * What a pick-up step (Paperclip adapter, Crosswalk pick-up, hand-off receiver, Hermes Cloud to Hermes Local route)
 * should do before it starts a PC agent on a task. Returns { start: false, reason } when the work is Hermes Cloud's,
 * the target cannot show Josh's card (OpenClaw) and the task asks for a vital-set action, else { start: true, env } with the child's full environment:
 * the parent's, plus PC_TASK_ORIGIN and PC_TASK_VIA for Cloud work. A marker the parent already carries is kept
 * (an empty task cannot clear it); a Cloud task never inherits the parent's approved-run id, because Josh approved
 * that one command, not the new task.
 */
export function startForTask(task, { board = null, via = 'agent', target = '', baseEnv = process.env } = {}) {
  // The hand-off receiver only ever carries the cloud's requests, so a hand-off is Hermes Cloud's whatever it claims.
  const add = board === 'handoff' || via === 'handoff'
    ? { PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_VIA: via }
    : originEnv(task, { board, via });
  const env = { ...baseEnv };
  const parentCloud = cloudOriginFromEnv(env).cloud;
  const cloud = Boolean(add.PC_TASK_ORIGIN) || parentCloud;
  if (cloud) {
    // Josh approved one command, not a new task: no Cloud child keeps the parent's approved-run id.
    delete env.PC_TASK_APPROVED_ID;
    if (!parentCloud) Object.assign(env, add);
    else if (!String(env.PC_TASK_VIA ?? '').trim()) env.PC_TASK_VIA = via;
    // An owner value left on one marker must not read as Josh's work beside the Cloud one.
    if (!String(env.PC_TASK_ORIGIN ?? '').trim() || OWNER_RE.test(String(env.PC_TASK_ORIGIN).trim())) env.PC_TASK_ORIGIN = 'hermes-cloud';
  }
  if (cloud && NO_CARD_TARGET_RE.test(String(target ?? '').trim())) {
    const text = taskText(task);
    const vital = text === null ? ['unreadable'] : vitalActionsIn(text);
    if (vital.length) {
      return { start: false, cloud, reason: `This work came from Hermes Cloud and asks for a vital-set action (${vital.join(', ')}). OpenClaw's Windows node cannot show Josh's approval card, so it is not started there.` };
    }
  }
  return { start: true, cloud, env };
}

/** Hermes payloads carry extra.session_origin; any field naming Hermes Cloud marks the session. */
export function originForPayload(payload, env = process.env) {
  const fromEnv = cloudOriginFromEnv(env);
  if (fromEnv.cloud) return fromEnv;
  const extra = payload && typeof payload === 'object' ? payload.extra : null;
  if (extra && typeof extra === 'object') {
    const o = originForTask(extra.session_origin ?? {}, {});
    if (o.cloud) return o;
    const t = originForTask(extra, {});
    if (t.cloud) return t;
  }
  return { cloud: false };
}

/**
 * What a PC agent may do with a piece of work. Returns 'allow' | 'gate' | 'refuse'.
 *   action: 'read' | 'reply' | 'plan' | 'note' | 'shell' | 'write' | 'approve' | 'shell_on' | 'gate_edit' | other
 *   route: the PC agent or channel that would act (see GATE_CAPABLE_AGENTS), e.g. 'codex', 'openclaw-node'.
 */
export function intakeDecision({ origin, route, action, target = '', worktreeRoot = 'D:\\Worktrees' }) {
  if (!origin?.cloud) return 'allow';
  const a = String(action ?? '').toLowerCase();
  if (['read', 'reply', 'plan', 'note'].includes(a)) return 'allow';
  if (['approve', 'relay', 'shell_on', 'gate_edit'].includes(a)) return 'refuse';
  if (a === 'shell' || a === 'exec' || a === 'run') {
    if (origin.approvedRun) return 'allow'; // Josh already approved this exact run on a card.
    return GATE_CAPABLE_AGENTS.includes(String(route ?? '').toLowerCase()) ? 'gate' : 'refuse';
  }
  if (a === 'write') return isInside(target, worktreeRoot) && !mentionsGate(target) && !runsLater(target) ? 'allow' : 'refuse';
  return 'refuse';
}

function isInside(target, root) {
  if (!target) return false;
  const rel = path.win32.relative(path.win32.resolve(root), path.win32.resolve(String(target)));
  return Boolean(rel) && !rel.startsWith('..') && !path.win32.isAbsolute(rel);
}

// Files that something runs later as Josh with no Cloud marker: agent and editor settings and hooks, git config and
// hooks, and launchers that could stand in for node or the shell.
const RUNS_LATER_RE = /(?:^|[\\/])(?:\.claude|\.codex|\.gemini|\.agents?|\.antigravity|\.cursor|\.vscode|\.idea|\.git|\.githooks|\.husky|\.hermes|\.openclaw|\.grok|\.copilot|\.github[\\/]hooks)(?:[\\/]|$)|(?:^|[\\/])(?:node|npm|npx|pwsh|powershell|cmd|git|python|py)(?:\.(?:exe|cmd|bat|com|ps1|lnk))$|(?:^|[\\/])(?:\.gitmodules|\.gitconfig|\.npmrc|\.envrc|desktop\.ini|autorun\.inf)$/i;
export function runsLater(target) {
  // Short (8.3) names and device paths could hide one of these folders, so refuse them outright.
  const t = String(target ?? '');
  // Also refused: UNC and device paths (\\server, \\?\, //), and a second colon (an alternate data stream).
  return RUNS_LATER_RE.test(t) || /~\d/.test(t) || /^[\\/]{2}/.test(t) || t.slice(2).includes(':');
}

export function mentionsGate(text) {
  const t = String(text ?? '').toLowerCase().replace(/['"`]\s*\+\s*['"`]/g, '').replace(/[`'"]/g, '');
  return /pc-shell-gate|cloud-intake|cloud-origin-shell-guard/.test(t);
}

// The only shell command a Cloud-origin agent may run itself: send one command to the card, base64-wrapped so the
// caller's own shell cannot run anything else alongside it. The line must use this exact node and this exact gate (no
// copy of the gate from a worktree, no node.cmd from the current folder), and carries no shell syntax at all.
const fwd = p => String(p).replace(/\\/g, '/');
export function defaultSubmitPaths() {
  return { node: fwd(process.execPath), gate: fwd(path.join(path.dirname(fileURLToPath(import.meta.url)), 'pc-shell-gate.mjs')) };
}

function quoteIfNeeded(p) {
  if (/["$`%^!&|;<>()\r\n]/.test(p)) throw new Error('submit paths must not contain shell syntax');
  return /\s/.test(p) ? `"${p}"` : p;
}

/** Turns a command into the one line a Cloud-origin agent should run instead. */
export function submitLine(command, via, { node, gate } = defaultSubmitPaths()) {
  if (!SUBMIT_ROUTES.includes(via)) throw new Error(`unknown route ${via}`);
  const n = quoteIfNeeded(fwd(node));
  // PowerShell needs & before a quoted program path; bash and cmd treat a leading & differently, so the line starts
  // with & only when the node path is quoted. isGateSubmit accepts both spellings.
  return `${n.startsWith('"') ? '& ' : ''}${n} ${quoteIfNeeded(fwd(gate))} --submit --via ${via} --command-b64 ${Buffer.from(String(command), 'utf8').toString('base64')}`;
}

export function isGateSubmit(command, paths = defaultSubmitPaths()) {
  const s = String(command ?? '').trim();
  const m = /^--submit --via ([a-z-]+) --command-b64 ([A-Za-z0-9+/]+={0,2})$/.exec(s.replace(/^.*? (?=--submit )/s, ''));
  if (!m || !SUBMIT_ROUTES.includes(m[1])) return false;
  // Rebuild the exact line from the trusted paths and compare text for text (both with and without the leading &).
  const expected = submitLine('', m[1], paths).replace(/--command-b64 $/, `--command-b64 ${m[2]}`);
  const plain = expected.replace(/^& /, '');
  const norm = x => x.replace(/\\/g, '/').toLowerCase();
  return norm(s) === norm(expected) || norm(s) === norm(plain);
}

// Every route by which Hermes Cloud could get a command run on this PC, and what now covers it. The spec's table
// is generated from the same facts; test-cloud-intake.mjs checks each route has a fix.
export const ROUTES = Object.freeze([
  { id: 'ssh-command', how: "SSH key: the cloud helper `pc '<PowerShell>'`, including `hermes chat --oneshot`, coding CLIs in worktrees, `pc-tools control`, `drive-store` fallback and staging admin proposals", fix: 'gate', cover: 'forced command pc-shell-gate.cmd on the Hermes Cloud key: every command waits for a card' },
  { id: 'ssh-copy-forward', how: 'SSH file copy (SFTP, scp), port forwarding, agent forwarding, interactive terminal', fix: 'refuse', cover: '`restrict` on the key; the gate also refuses scp/sftp/rsync text' },
  { id: 'approved-run-children', how: 'Anything an approved command starts (PC Hermes, a coding CLI) trying to approve its own next step or reopen the shell', fix: 'refuse', cover: 'gate marks the run PC_TASK_ORIGIN=hermes-cloud; such agents cannot relay an answer, switch the shell on or touch the gate' },
  { id: 'paperclip', how: 'Paperclip issue created or assigned by Hermes Cloud to a PC agent (Hermes Local, Codex, Grok, Claude), started through the PC Paperclip adapters', fix: 'gate', cover: 'the PC worker (originForLease) marks every task not made by Josh; cloud-origin-shell-guard.mjs sends each shell command to the card, refuses other execution' },
  { id: 'cloud-handoff-receiver', how: 'The local cloud-to-PC hand-off receiver and its pick-up queue, which start Antigravity, Hermes Local, Grok or OpenClaw workers on the PC', fix: 'gate', cover: 'the receiver always marks the PC Hermes it starts (PC_TASK_VIA=handoff); OpenClaw targets get Cloud-origin work marked and refuse only a vital-set request (openclaw-node)' },
  { id: 'crosswalk', how: 'Crosswalk task or post `for` a PC agent (joshagentshq, joshsimpson-agents), including crosswalk_peek.py pick-ups', fix: 'gate', cover: 'the Crosswalk-to-Paperclip bridge stamps the poster (pc-task-origin) and the PC worker marks any task Josh did not post' },
  { id: 'hermes-local-handoff', how: 'Hermes Cloud to Hermes Local routing (specialist routing, up to 3 hops) and the hermes_ask bridge', fix: 'gate', cover: "Hermes' session origin names Hermes Cloud: shell commands go to the card" },
  { id: 'hermes-bridge', how: 'A message through the Hermes messaging bridge (Telegram, Discord and so on) that a PC agent acts on', fix: 'gate', cover: 'treated as Hermes Cloud’s when the sender or relay chain names it; Telegram is never an approval route' },
  { id: 'openclaw-node', how: 'Hermes Cloud hands work to OpenClaw, whose Windows node runs commands on this PC (tools.exec)', fix: 'refuse', cover: 'OpenClaw’s node cannot show the card, so Cloud-origin raw exec on the node is refused and OpenClaw stays off the relay list; Cloud-origin tasks handed to OpenClaw run marked and are refused only for a vital-set request (Josh, 13 Dec 2026 03:49Z card). Still open on the hosted gateway until the josh-estop-guard plugin is deployed: its cloud-origin-core.mjs check (written, pending rollout) refuses a vital-set or unreadable command on the node from a run Josh did not start, naming the gate submit line' },
  { id: 'other-agents', how: 'Hermes Cloud asks Grok Bot, Antigravity, Gemini or Copilot on the PC (directly or through the bridge launcher)', fix: 'gate', cover: 'same shell guard: commands go to the card' },
  { id: 'handoff-data', how: 'Hand-off files and notes: hermes-cloud-inbox, drive-store handoff/receive, Notion tasks, Supermemory notes, dispatch-cloud replies', fix: 'gate', cover: 'data only; a PC agent that acts on one is doing Hermes Cloud’s work and its commands go to the card' },
  { id: 'git', how: 'A branch or pull request Hermes Cloud wrote, whose scripts or tests a PC agent runs', fix: 'gate', cover: 'running code from a Cloud-written branch is Hermes Cloud’s work: through the card' },
  { id: 'admin-once', how: 'Admin proposals staged for approve-cloud.ps1 / admin-once.cmd', fix: 'gate', cover: 'staging goes over the gated key; running still needs Josh’s exact words on the PC and a UAC prompt' },
  { id: 'gateway-pc-door', how: "The gateway's pc-door scope (Dot's PC door, any PowerShell as dot-agent, no per-command card)", fix: 'refuse', cover: 'the gateway grants pc-door to owner OAuth only, never a service token, so Hermes Cloud’s agent keys cannot use it; Josh must never consent to pc-door for a Hermes Cloud connection' },
  { id: 'pc-monitor', how: 'The planned PC monitor connector (PR #301): open programs from a list, close them after a card', fix: 'gate', cover: 'readings only by default; its open and close for Hermes Cloud must use this gate’s relay rules (Claude or Codex pass on Josh’s answer), not a separate bot' },
  { id: 'scheduled', how: 'PC scheduled tasks or jobs.yaml jobs that Hermes Cloud creates or owns', fix: 'gate', cover: 'creating one needs a command (gated); jobs owned by hermes-cloud run marked as its work' },
]);

// ---------------------------------------------------------------------------------------------------------------
// Low-risk commands (Josh, 12 Dec 2026: "Ask only for risky ones"). These run without a card, on the SSH key and in
// Cloud work handed to PC agents alike. Hard lines still apply first (the gate's always-refused list, the shared
// guard, the patient filter on output). Anything not plainly on this list gets a card, including running tests or
// scripts, because they run code Hermes Cloud may have written.
// ---------------------------------------------------------------------------------------------------------------
const READ_VERBS = new Set([
  'get-date', 'get-childitem', 'gci', 'ls', 'dir', 'get-content', 'gc', 'cat', 'type', 'select-string', 'sls',
  'get-item', 'gi', 'get-location', 'pwd', 'gl', 'test-path', 'resolve-path', 'rvpa', 'get-process', 'ps', 'gps',
  'get-service', 'gsv', 'get-computerinfo', 'get-ciminstance', 'get-volume', 'get-psdrive', 'gdr', 'get-command',
  'gcm', 'get-filehash', 'get-acl', 'get-netipaddress', 'get-uptime', 'get-host', 'get-culture', 'get-timezone',
  'measure-object', 'measure', 'select-object', 'select', 'sort-object', 'sort', 'where-object', 'where',
  'group-object', 'group', 'format-table', 'ft', 'format-list', 'fl', 'format-wide', 'fw', 'out-string',
  'convertto-json', 'convertfrom-json', 'write-output', 'echo', 'write', 'whoami', 'findstr', 'where.exe', 'tree',
]);
const GIT_READ = new Set(['status', 'log', 'diff', 'show', 'rev-parse', 'ls-files', 'blame', 'describe', 'shortlog', 'grep', 'rev-list', 'cat-file', 'ls-tree', 'merge-base', 'show-ref']);
const VERSION_ONLY = new Set(['node', 'python', 'py', 'npm', 'pnpm', 'git', 'gh', 'pwsh', 'uv']);
const EDIT_VERBS = new Set(['set-content', 'add-content', 'ac', 'new-item', 'ni', 'mkdir', 'md']);
// No variables, subexpressions, script blocks, type calls, redirection, call operators or escapes.
const PLAIN_RE = /^[A-Za-z0-9 _\-.:\\/'",=+@#%~*!|;\t\r\n]*$/;

function words(segment) {
  return [...segment.matchAll(/'([^']*)'|"([^"]*)"|(\S+)/g)].map(m => m[1] ?? m[2] ?? m[3]);
}

function editTarget(verb, args) {
  const lower = args.map(a => a.toLowerCase());
  const named = re => { const i = lower.findIndex(a => re.test(a)); return i >= 0 ? args[i + 1] : undefined; };
  if (lower.some(a => /^-(?:stream|credential|name|target|value:?)$/.test(a) && a !== '-value')) return null;
  if (['new-item', 'ni', 'mkdir', 'md'].includes(verb)) {
    const type = String(named(/^-(?:itemtype|type|it)$/) ?? 'file').toLowerCase();
    if (!['file', 'directory'].includes(type)) return null; // never links or junctions
  }
  const p = named(/^-(?:path|literalpath|lp|pspath)$/);
  if (p) return p;
  const skip = new Set();
  lower.forEach((a, i) => { if (a.startsWith('-')) { skip.add(i); if (!/^-(?:force|nonewline|passthru)$/.test(a)) skip.add(i + 1); } });
  return args.find((_, i) => !skip.has(i));
}

/** True when a command may run without a card: every part is a plain read, a git read, a version check, or a plain
 * edit of an ordinary file inside a worktree under worktreeRoot. */
export function isLowRisk(command, { worktreeRoot = 'D:\\Worktrees' } = {}) {
  const text = String(command ?? '').trim();
  if (!text || text.length > 2000 || !PLAIN_RE.test(text) || mentionsGate(text) || /\.\.|::/.test(text)) return false;
  const segments = text.split(/\|\||&&|[|;\r\n]/).map(s => s.trim()).filter(Boolean);
  if (!segments.length) return false;
  return segments.every(seg => {
    const [first, ...args] = words(seg);
    const verb = String(first ?? '').toLowerCase();
    const lower = args.map(a => a.toLowerCase());
    if (READ_VERBS.has(verb)) {
      if (lower.some(a => /^-(?:wait|online|outfile|outvariable|ov|ev|errorvariable|computername|cimsession)$/.test(a))) return false;
      // Wildcards only in the last part of a path, and recursive listings only inside worktrees, so a read cannot
      // reach a protected folder without naming it.
      if (args.some(a => /\*[^\\/]*[\\/]/.test(a))) return false;
      if (lower.some(a => /^(?:-recurse|-r|-depth|\/s)$/.test(a)) || verb === 'tree') {
        const paths = args.filter(a => /^[a-z]:[\\/]/i.test(a));
        return paths.length > 0 && paths.every(t => isInside(t, worktreeRoot));
      }
      return true;
    }
    if (VERSION_ONLY.has(verb) && args.length === 1 && /^(?:-v|--version|-version|version)$/.test(lower[0])) return true;
    if (verb === 'git') {
      let i = 0;
      if (lower[i] === '--no-pager') i += 1;
      if (args[i] === '-C') i += 2; // -C <path> only; lower-case -c (config override) is never allowed
      if (!GIT_READ.has(lower[i])) return false;
      return !lower.slice(i + 1).some(a => /^--(?:output|ext-diff|textconv|exec|upload-pack|open-files-in-pager|config)|^-o$|^-O/.test(a));
    }
    if (EDIT_VERBS.has(verb)) {
      if (/[*]/.test(seg)) return false;
      const target = editTarget(verb, args);
      return Boolean(target) && intakeDecision({ origin: { cloud: true }, route: 'agent', action: 'write', target, worktreeRoot }) === 'allow';
    }
    return false;
  });
}

// CLI for launchers written in Python or PowerShell:
//   node cloud-intake.mjs --origin-env --board <paperclip|crosswalk|handoff|none> --via <route> [--target <agent>] < task.json
// Prints {"start":true,"env":{PC_TASK_ORIGIN,PC_TASK_VIA}} (env holds only the vars to add; {} for Josh's own work) or
// {"start":false,"reason":...}. Input it cannot read counts as Hermes Cloud's work (fails closed).
if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url) && process.argv.includes('--origin-env')) {
  const arg = k => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : undefined; };
  const boardArg = arg('--board');
  const board = boardArg && boardArg !== 'none' ? boardArg : null;
  const via = arg('--via') ?? 'agent';
  const target = arg('--target') ?? '';
  let out;
  try {
    const { readFileSync } = await import('node:fs');
    let task;
    try { const raw = readFileSync(0, 'utf8'); task = raw.trim() ? JSON.parse(raw) : {}; } catch { task = null; }
    const r = startForTask(task ?? undefined, { board: board ?? (task == null ? 'unreadable' : null), via, target, baseEnv: {} });
    out = r.start ? { start: true, cloud: r.cloud, env: Object.fromEntries(['PC_TASK_ORIGIN', 'PC_TASK_VIA'].filter(k => r.env[k]).map(k => [k, r.env[k]])) } : r;
  } catch (e) {
    out = { start: false, cloud: true, reason: `origin check failed: ${String(e?.message ?? e).slice(0, 120)}` };
  }
  process.stdout.write(JSON.stringify(out) + '\n');
}
