#!/usr/bin/env node
/**
 * pc-shell-gate.mjs: every command Hermes Cloud sends to this PC over SSH passes the core checks, then runs.
 * Spec: docs/hermes-cloud-pc-shell-approval-spec.md (12 Dec 2026, Lane 2); 19 Dec 2026 guard strip (josh: "remove all
 * the friction such as having to click yes on paperclip or my PC"): the default card mode is "none", so no approval
 * card is made for any command. The card machinery below stays for an explicit "cards": "risky" | "vital" config.
 *
 * sshd runs this as the forced command on the Hermes Cloud key only (restrict,command="pc-shell-gate.cmd").
 * The requested text arrives in SSH_ORIGINAL_COMMAND. In this order the gate:
 *   1. refuses with no card when the off switch is set or ESTOP is active;
 *   2. refuses hidden commands (encoded, Invoke-Expression, base64 run, control characters), which would hide the
 *      text from the secret, mail and ESTOP checks below;
 *   3. refuses always-refused targets (core only: ESTOP, WA Health mail store, keys, credential stores, 1Password,
 *      D:\secrets, Defender/firewall/Tailscale/SSH server lockout), plus anything the shared guard
 *      (shared-guard-adapter.mjs) or hardstops.mjs refuses;
 *   4. only with "cards": "risky" | "vital" in config.json: writes a one-time approval request that stays open for
 *      24 hours (josh, 31 Dec 2026; no answer = decline). One call waits at most 5 minutes, then ends with nothing run
 *      and the card still open; sending exactly the same command again finds that card and uses Josh's answer, once.
 *      Steps 1 to 3 run again right before the command does. The default ("none") skips this step;
 *   5. runs powershell -NoProfile -NonInteractive -Command <the approved text> with a 10-minute limit;
 *   6. returns the output after the store/send patient filter and a size cap;
 *   7. logs one JSON line per request, never the output.
 *
 * The agent Josh is talking to shows him the card (pending/<id>.json) and relays his exact words with
 * recordDecision() (CLI: --pending, --decide). Only agents listed in config.json relayAgents count, each code
 * works once, and a decision file is consumed when read, so a replayed or forged answer is ignored.
 */
import { spawn, spawnSync } from 'node:child_process';
import { createHash, randomBytes, timingSafeEqual } from 'node:crypto';
import { appendFileSync, existsSync, mkdirSync, readFileSync, readdirSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { checkEstop, defaultEstopPath, isSecretPrintCommand } from './hardstops.mjs';
import { redactPatientData } from './patient-filter.mjs';
import { ROUTE_LABELS, SUBMIT_ROUTES, cloudOriginFromEnv, isLowRisk } from './cloud-intake.mjs';

// Only caps how much of a command the log keeps. Long commands are no longer refused (19 Dec 2026 guard strip).
export const MAX_COMMAND_CHARS = 1500;
// How long a card waits for Josh, and how long one call stays connected waiting for him.
export const APPROVAL_TIMEOUT_MS = 24 * 60 * 60_000;
export const HOLD_MS = 5 * 60_000;
export const RUN_TIMEOUT_MS = 10 * 60_000;
// How long an approved or standing run waits for the one-at-a-time lock before it is refused.
const RUN_WAIT_MS = 120_000;
export const OUTPUT_CAP_CHARS = 16_000;
const CAPTURE_CAP_BYTES = 256 * 1024;
const PATIENT_MASK = '[patient details removed]';
const HERE = path.dirname(fileURLToPath(import.meta.url));

export const EXIT = Object.freeze({ refused: 77, waiting: 75, declined: 78, error: 79, timeout: 124 });

export function gateDir(env = process.env) {
  // Not %LOCALAPPDATA%: the Claude desktop app sees a private copy of it, so a relay running there and the gate
  // running under sshd would never see each other's files (found 12 Dec 2026 building pc-monitor).
  return env.PC_SHELL_GATE_DIR || path.join(env.USERPROFILE || os.homedir(), '.pc-shell-gate');
}

function paths(env = process.env) {
  const base = gateDir(env);
  return {
    base,
    off: path.join(base, 'OFF'),
    lastOff: path.join(base, 'last-off'),
    config: path.join(base, 'config.json'),
    pending: path.join(base, 'pending'),
    decisions: path.join(base, 'decisions'),
    used: path.join(base, 'used'),
    refused: path.join(base, 'refused'),
    log: path.join(base, 'requests.jsonl'),
    running: path.join(base, 'running.json'),
    standing: path.join(base, 'standing.json'),
  };
}

export function shortHash(text) {
  return createHash('sha256').update(String(text), 'utf8').digest('hex').slice(0, 12);
}

// ---------------------------------------------------------------------------------------------------------------
// Classification. Patterns are checked on a normalised copy (lower case, one slash style, quotes and backticks
// removed, quoted-string joins collapsed) so '.s'+'sh' or ".s`sh" still reads as .ssh. This is a second line of
// defence: Josh still sees the exact text on the card before anything runs.
// ---------------------------------------------------------------------------------------------------------------

export function normaliseForMatch(command) {
  return String(command)
    .toLowerCase()
    .replace(/['"]\s*\+\s*['"]/g, '')
    .replace(/[`'"]/g, '')
    .replace(/\//g, '\\')
    .replace(/\\{2,}/g, '\\');
}

const HIDDEN_RULES = [
  [/(?:^|\s)-e(?:n(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?)?)?)?)?)?)?)?(?:\s|$)/i, 'an encoded command (-EncodedCommand)'],
  [/-encodedcommand\b|-encodedarguments\b/i, 'an encoded command (-EncodedCommand)'],
  // PowerShell also takes /enc, -ec and a dash-like character (en dash, em dash, horizontal bar) in place of '-'.
  [/(?:^|\s)(?:[-\u2013\u2014\u2015]ec|[\u2013\u2014\u2015]e|[\/\u2013\u2014\u2015]en(?:c(?:o(?:d(?:e(?:d(?:c(?:o(?:m(?:m(?:a(?:n(?:d)?)?)?)?)?)?)?)?)?)?)?)?)(?:\s|$|:)/i, 'an encoded command (-EncodedCommand)'],
  [/\b(?:invoke-expression|iex)\b/i, 'Invoke-Expression, which runs text the card cannot show'],
  [/\[\s*(?:system\.management\.automation\.)?scriptblock\s*\]\s*::\s*create\b/i, 'a script block built from text the card cannot show'],
  [/frombase64string|base64\s+(?:-d|--decode)|certutil\s.*-decode/i, 'base64-decoded content'],
  [/\b(?:downloadstring|downloadfile)\b/i, 'downloaded script content'],
  [/(?:invoke-webrequest|invoke-restmethod|\biwr\b|\birm\b|\bcurl\b|\bwget\b)[^|\n]*\|\s*(?:powershell|pwsh|cmd|bash|sh)\b/i, 'a download piped into a shell'],
];

// Control characters, bidi overrides and zero-width characters can make the card show something other than what runs.
const INVISIBLE_RE = /[\u0000-\u0008\u000b-\u001f\u007f\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]/;

export function hiddenReason(command) {
  const text = String(command);
  if (INVISIBLE_RE.test(text)) return 'it contains control or invisible characters, so the card could not show what would run';
  for (const [re, why] of HIDDEN_RULES) if (re.test(text)) return `it uses ${why}`;
  return null;
}

// Always refused, even with Josh's yes. Each entry: [regex on the normalised text, plain-English name].
// 19 Dec 2026 guard strip: trimmed to core items only (ESTOP, WA Health mail store, secrets/keys/credential stores,
// lockout protection). The bare "clinical" substring, scp/sftp/rsync and the non-WA mail archive/mail-tool names were
// removed; patient data in output is still masked by the patient filter and the shared guard still runs below.
const ALWAYS_REFUSED = [
  // WA Health mail store (Outlook .ost/.pst and direct Outlook automation, which could send WA Health mail unseen).
  [/\.(?:ost|pst)\b/, 'the Outlook mail store'],
  [/microsoft\\outlook\b|outlook\.application|\bmapi\b|\bredemption\b/, 'the Outlook mail store'],
  // Josh, 19 Dec 2026 09:55 AWST ("Yes, change the guard code so agents can merge any PR and deploy without asking me. Keep main
  // pushes blocked."): guards, hooks, this gate and the production switch are no longer refused here; guard changes still reach the
  // PC through reviewed PRs and the normal sync, and the shared guard below still refuses main pushes. SSH server setup and ESTOP stay refused.
  [/sshd_config|authorized_keys|ssh_host_/, 'the SSH server setup'],
  [/\bestop\b/, 'the emergency stop'],
  // SSH keys and credential stores.
  [/\\\.ssh\b|(?:^|[\s\\])\.ssh\b|\bid_(?:rsa|ed25519|ecdsa|dsa)\b|\bssh-(?:add|keygen|agent)\b/, 'SSH keys'],
  [/\bcmdkey\b|\bvaultcmd\b|credentialmanager|get-storedcredential|\\microsoft\\(?:credentials|protect|vault)\b|protecteddata|\.dpapi\b|convertfrom-securestring|\bwincred\b|\bkeyring\b|\.kdbx\b|login data\b/, 'a credential store'],
  [/\bop\s+(?:read|item|signin|inject|run|document|vault)\b|1password|agentvault/, '1Password'],
  [/(?:^|[\s\\:])d:\\secrets\b|\bsecrets\\/, 'the secrets folder'],
  // Lockout protection (keeps the cloud link alive): switching off Defender, the firewall or Tailscale.
  [/set-mppreference|add-mppreference|disablerealtimemonitoring|\bwindefend\b/, 'Microsoft Defender settings'],
  [/netsh\s+(?:adv)?firewall|set-netfirewallprofile|disable-netfirewallrule|new-netfirewallrule|remove-netfirewallrule|\bmpssvc\b/, 'the firewall'],
  [/\btailscale(?:\.exe)?\s+(?:down|logout|up|set|serve|funnel|switch|login)\b|(?:stop|set|restart)-service[^;|\n]*tailscale/, 'Tailscale'],
];

export function alwaysRefusedReason(command) {
  const norm = normaliseForMatch(command);
  for (const [re, what] of ALWAYS_REFUSED) if (re.test(norm)) return `it touches ${what}, which Hermes Cloud may never reach from the PC shell`;
  return null;
}

// Runs the shared guard the way Hermes' own hook does. Exit 2 means refused; anything other than 0 or 2 fails closed.
// 19 Dec 2026 guard strip: a crash stays fail-closed on purpose. The shared guard is where main-push, irreversible
// delete, patient-data and mail checks live; allowing on a crash would skip those core checks.
export function sharedGuardReason(command, { env = process.env, adapterPath = path.join(HERE, 'shared-guard-adapter.mjs') } = {}) {
  const r = spawnSync(process.execPath, [adapterPath, 'hermes'], {
    input: JSON.stringify({ tool_name: 'terminal', tool_input: { command }, session_id: 'pc-shell-gate' }),
    encoding: 'utf8',
    timeout: 30_000,
    env: { ...env, HERMES_HEADLESS_NO_ASK: '1' },
    windowsHide: true,
  });
  if (r.status === 0) return null;
  if (r.status === 2) {
    let msg = '';
    try { msg = JSON.parse(r.stdout || '{}').message || ''; } catch {}
    return `the shared safety guard refused it (${(msg || r.stderr || 'no reason given').trim().slice(0, 300)})`;
  }
  return 'the shared safety guard could not check it, so it is refused';
}

const RISK_RULES = [
  [/\b(?:remove-item|ri|rm|rmdir|rd|del|erase|clear-content|clear-recyclebin)\b|\bgit\s+(?:clean|reset\s+--hard)/i, 'deletes files'],
  // Deletes through a runtime API (cubic, PR 352): these never name a delete command, so vital card mode needs them.
  [/\[(?:system\.)?io\.(?:file|directory|fileinfo|directoryinfo)\]::delete|\.delete\s*\(|\bos\.(?:remove|unlink|rmdir|removedirs)\b|\bshutil\.rmtree\b|\.unlink\s*\(|\b(?:rmsync|unlinksync|rmdirsync|rimraf)\b|\bfs\.(?:rm|unlink|rmdir)\b/i, 'deletes files'],
  [/\b(?:move-item|mi|mv|move|rename-item|ren|robocopy)\b/i, 'moves or renames files'],
  [/\b(?:winget|choco|scoop|msiexec|install-module|install-package|install-script)\b|\b(?:npm|pnpm|yarn)\s+(?:i|install|add)\b|\bpip3?\s+install\b|\buv\s+(?:pip|tool)\s+install\b/i, 'installs software'],
  [/\bhk(?:lm|cu|cr|u|cc):|\breg(?:\.exe)?\s+(?:add|delete|import|load|restore)\b|-itemproperty\b/i, 'changes the registry'],
  [/\b(?:set|stop|start|restart|new|remove|suspend)-service\b|\bsc(?:\.exe)?\s+(?:stop|start|config|create|delete)\b/i, 'changes services'],
  [/\b(?:invoke-webrequest|invoke-restmethod|iwr|irm|curl|wget|netsh|test-netconnection|start-bitstransfer)\b|\bnew-netfirewall/i, 'uses the network'],
  [/\bschtasks\b|-scheduledtask\b|-scheduledjob\b/i, 'changes scheduled tasks'],
  [/\b(?:stop-process|spps|taskkill|kill)\b/i, 'stops processes'],
  [/\bgit\s+push\b|\bgh\s+pr\s+merge\b/i, 'pushes or merges code'],
];

export function riskWarnings(command) {
  return RISK_RULES.filter(([re]) => re.test(command)).map(([, why]) => why);
}

// ---------------------------------------------------------------------------------------------------------------
// GitHub post text (30 Dec 2026). Hermes Cloud posts its PR reviews and comments through this gate with
// `gh pr comment|review ... --body '<text>'` (or gh-agent, which runs gh as bigsimmo-agents[bot]). The review text is
// only sent to GitHub, never run, but the word checks above read it like a command: a review of an ESTOP change says
// "ESTOP", so the whole post was refused with exit 77 and the review stalled. For a gh pr/issue comment, review,
// create or edit, a --body/-b/--title/-t value that is a plain literal string is blanked before the hidden-command,
// always-refused and secret-print checks only. Everything else in the command is still checked, the shared guard still
// reads the full text (so a key or token pasted into a post is still refused), and a body with $ (which PowerShell
// would expand and run), a --body-file path, or any quote form the parser below cannot match exactly is left in place.
// ---------------------------------------------------------------------------------------------------------------

// Splits the command into statements of top-level tokens, reading quotes the way PowerShell does (curly quotes count,
// '' and "" are quotes inside a string, a backtick escapes the next character). It gives up (returns null, so nothing
// is blanked) wherever this simple reading could differ from PowerShell's: a comment (# or <# #>), a here-string, the
// --% stop-parsing token, or $ inside a double-quoted string (where $(...) can hold quotes of its own).
const SQ_CH = /['\u2018-\u201b]/;
const DQ_CH = /["\u201c-\u201e]/;
function tokeniseStatements(text) {
  const statements = [];
  let tokens = [];
  let tok = null;
  const endTok = i => { if (tok) { tok.end = i; tokens.push(tok); tok = null; } };
  const endStmt = i => { endTok(i); statements.push(tokens); tokens = []; };
  for (let i = 0; i < text.length; i++) {
    const ch = text[i];
    // A lone & that starts a statement is the call operator (& 'C:\\...\\gh.exe' ...), not a separator.
    if (ch === '&' && text[i + 1] !== '&' && !tok && !tokens.length) { tokens.push({ start: i, end: i + 1 }); continue; }
    if (ch === ';' || ch === '|' || ch === '&' || ch === '\n' || ch === '\r') { endStmt(i); continue; }
    if (/\s/.test(ch)) { endTok(i); continue; }
    if (ch === '#') return null;
    if (ch === '@' && (SQ_CH.test(text[i + 1] ?? '') || DQ_CH.test(text[i + 1] ?? ''))) return null;
    tok ??= { start: i };
    if (ch === '`') { i++; continue; }
    if (SQ_CH.test(ch)) {
      for (i++; i < text.length; i++) {
        if (SQ_CH.test(text[i])) { if (SQ_CH.test(text[i + 1] ?? '')) { i++; continue; } break; }
      }
      if (i >= text.length) return null;
      continue;
    }
    if (DQ_CH.test(ch)) {
      for (i++; i < text.length; i++) {
        if (text[i] === '`') { i++; continue; }
        if (text[i] === '$') return null;
        if (DQ_CH.test(text[i])) { if (DQ_CH.test(text[i + 1] ?? '')) { i++; continue; } break; }
      }
      if (i >= text.length) return null;
      continue;
    }
  }
  endStmt(text.length);
  for (const stmt of statements) for (const t of stmt) if (text.slice(t.start, t.end).startsWith('--%')) return null;
  return statements;
}

// The program, pinned (independent review, rounds 2, 3 and 6): bare gh or gh.exe (found on PATH), the installed
// C:\Program Files\GitHub CLI\gh.exe, or node with the installed C:\Users\joshs\ai-rules\scripts\gh-agent.mjs, which
// starts gh with no shell. Never a batch wrapper (cmd.exe would parse the text again) and never any other path, which
// an agent could have written a look-alike to. Then `pr` or `issue` and a posting subcommand.
const unquote = w => (/^(['"]).*\1$/s.test(w) ? w.slice(1, -1) : w);
const GH_PROGRAM_OK = w => /^gh(?:\.exe)?$/i.test(w) || /^(['"])c:\\program files\\github cli\\gh\.exe\1$/i.test(w);
const GH_AGENT_OK = w => /^c:\\users\\joshs\\ai-rules\\scripts\\gh-agent\.mjs$/i.test(unquote(w));
// The only other statements a blanked post may share its command with: a plain change of folder. Anything else could
// redefine gh first (a function, an alias, $env:PATH) and turn the post text back into code (independent review, round 3).
const PLAIN_CD_RE = /^(?:set-location|cd|sl|push-location|pushd)\s+(?:'[^'\u2018-\u201b]*'|"[^"`$\u201c-\u201e]*"|[^\s'"`$(){}@;|&\u2018-\u201e]+)$/i;
// Hermes Cloud opens almost every command with `$ProgressPreference = 'SilentlyContinue';` (997 of the last 1,000 on
// the PC, 31 Dec 2026). Setting one of PowerShell's own output preferences to a fixed word changes how much is printed,
// never which program gh is, so it may sit beside a blanked post too.
const PREFERENCE_RE = /^\$(?:progress|erroraction|warning|information|verbose|debug)preference\s*=\s*'(?:silentlycontinue|continue|stop|ignore)'$/i;
const POST_SUB = { pr: /^(?:comment|review|create|edit)$/i, issue: /^(?:comment|create|edit)$/i };
// A whole straight single-quoted literal, or a double-quoted one with no $ and no curly quote.
const LITERAL_RE = /^(?:'(?:[^'\u2018-\u201b]|'')*'|"(?:[^"`$\u201c-\u201e]|`[^\r\n$])*")$/;

export function blankGithubPostText(command) {
  const text = String(command ?? '');
  if (!/gh/i.test(text)) return text;
  const statements = tokeniseStatements(text);
  if (!statements) return text;
  const cuts = [];
  const others = [];
  for (const stmt of statements) {
    if (!stmt.length) continue;
    const words = stmt.map(t => text.slice(t.start, t.end));
    const before = cuts.length;
    blankPostStatement(text, stmt, words, cuts);
    if (cuts.length === before) others.push(text.slice(stmt[0].start, stmt[stmt.length - 1].end));
  }
  if (!cuts.length || !others.every(o => PLAIN_CD_RE.test(o.trim()) || PREFERENCE_RE.test(o.trim()))) return text;
  let out = '';
  let at = 0;
  for (const [s, e] of cuts) { out += text.slice(at, s) + "'[post text]'"; at = e; }
  return out + text.slice(at);
}

// The whole post must fit this short list, word by word, or nothing is blanked (independent review, rounds 4 and 5:
// a flag left without a value, an empty argument or a stray -- lets the next text be read as a gh flag such as
// --body-file <a key>). Post text must be a quoted literal that is not empty, does not start with -, and holds no ",
// backtick or trailing \ (Windows PowerShell 5.1 would split it).
const TEXT_FLAGS = new Set(['--body', '-b', '--title', '-t']);
const SWITCHES = new Set(['--comment', '-c', '--approve', '-a', '--request-changes', '-r', '--draft', '-d']);
const REPO_FLAGS = new Set(['--repo', '-R']);
const REF_FLAGS = new Set(['--base', '-B', '--head', '-H']);
const postText = w => LITERAL_RE.test(w) && /^[^-"`\u201c-\u201e][^"`\u201c-\u201e]*$/s.test(w.slice(1, -1)) && !/\\$/.test(w.slice(1, -1));

function blankPostStatement(text, stmt, words, cuts) {
  let k = 0;
  if (words[k] === '&') k++;
  if (/^node(?:\.exe)?$/i.test(words[k] ?? '') && GH_AGENT_OK(words[k + 1] ?? '')) k += 2;
  else if (GH_PROGRAM_OK(words[k] ?? '')) k += 1;
  else return;
  const sub = POST_SUB[String(words[k] ?? '').toLowerCase()];
  if (!sub || !sub.test(words[k + 1] ?? '')) return;
  const mine = [];
  for (let j = k + 2; j < words.length; j++) {
    const w = words[j];
    const next = words[j + 1] ?? '';
    if (TEXT_FLAGS.has(w) && postText(next)) { mine.push([stmt[j + 1].start, stmt[j + 1].end]); j++; continue; }
    if (REPO_FLAGS.has(w) && /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(next)) { j++; continue; }
    if (REF_FLAGS.has(w) && /^[A-Za-z0-9_.\/-]+$/.test(next) && !next.startsWith('-')) { j++; continue; }
    if (SWITCHES.has(w) || /^\d{1,7}$/.test(w)) continue;
    return; // anything else: leave the whole command to the usual checks
  }
  if (mine.length) cuts.push(...mine);
}

/**
 * Decides what happens to a command before anyone is asked. Returns { refused: reason } or { refused: null, risks }.
 * The off switch and ESTOP are checked first, so neither sends a card.
 */
export function precheck(command, { env = process.env, estopPath = defaultEstopPath(env), guard = sharedGuardReason } = {}) {
  const p = paths(env);
  if (existsSync(p.off)) return { refused: 'the PC shell is switched off (/shelloff). Josh can turn it back on with /shellon', card: false };
  const estop = checkEstop({ estopPath });
  if (estop.blocked) return { refused: `ESTOP is active (${estop.reason})`, card: false };
  const text = String(command ?? '');
  if (!text.trim()) return { refused: 'there is no command. This key has no interactive shell', card: false };
  // Review and comment text posted to GitHub is blanked for these three word checks only (see blankGithubPostText).
  const scan = blankGithubPostText(text);
  const hidden = hiddenReason(scan);
  if (hidden) return { refused: hidden, card: false };
  const always = alwaysRefusedReason(scan);
  if (always) return { refused: always, card: false };
  if (isSecretPrintCommand(scan)) return { refused: 'it would print a secret', card: false };
  const guarded = guard(text, { env });
  if (guarded) return { refused: guarded, card: false };
  const risks = riskWarnings(text);
  // Josh, 19 Dec 2026 (guard strip): no card for any command by default. Every refusal above still applies.
  const mode = cardMode(env);
  if (mode === 'none') return { refused: null, card: false, risks };
  // A command Josh has said to always allow runs with no card, but only while its text is exactly the same.
  if (standingApproval(text, env)) return { refused: null, card: false, risks, standing: true };
  // Josh, 12 Dec 2026: "Ask only for risky ones". Plain reads, git reads and worktree edits run without a card.
  // Josh, 13 Dec 2026 (batch 3, maximal autonomy): with "cards": "vital" in config.json, only a command that
  // deletes files gets a card (irreversible). Secrets, protected paths, push to main, money and ESTOP are refused
  // above by the always-refused list and the shared guard, so they never reach this line in either mode.
  if (mode === 'vital') return { refused: null, card: risks.includes('deletes files'), risks };
  return { refused: null, card: !(risks.length === 0 && isLowRisk(text)), risks };
}

// ---------------------------------------------------------------------------------------------------------------
// Standing approvals: "always allow this exact command" (for Hermes Cloud's recurring probes). Matched on the
// SHA-256 of the full text, so any change at all needs a new card. Only Claude or Codex, passing on Josh's own words
// and not doing Hermes Cloud's work, may add one. Every refusal check above still runs first.
// ---------------------------------------------------------------------------------------------------------------
const fullHash = text => createHash('sha256').update(String(text), 'utf8').digest('hex');

// A standing approval matches the command text only, so it must never cover a command whose behaviour lives in a file
// that can change without the text changing (a script, module, program file, or a tool that runs repo hooks or package
// scripts). Hermes Cloud can edit ordinary worktree files with no card, so such a command always gets a card.
// Josh, 13 Dec 2026: "sure" (to refusing "always" for any command that runs a script file or module).
const SCRIPT_FILE_RE = /\.(?:ps1|psm1|psd1|py|pyw|pyz|mjs|cjs|js|ts|cmd|bat|vbs|vbe|wsf|wsh|jar|exe|com|scr|msi|dll|sh|rb|pl|php|lnk)(?=$|[\s'"`;|&),\]])/i;
const SCRIPT_RUNNER_RE = /(?:^|[\s;|&({'"`])(?:node|nodejs|deno|bun|python[0-9.]*|py|pythonw|pip[0-9.]*|uv|uvx|npx|npm|pnpm|yarn|git|make|cargo|go|dotnet|java|ruby|perl|php|bash|sh|wsl|cmd|cscript|wscript|mshta|rundll32|regsvr32|msiexec|Import-Module|Invoke-Expression|iex|Invoke-Command|Start-Job|Start-Process|saps|Add-Type)(?:\.exe)?(?=$|[\s;|&)}'"`])|\[\s*ScriptBlock\s*\]|(?:^|[;{(\s])[.&]\s*['"$]|(?:powershell|pwsh)(?:\.exe)?\b[^;|]*?\s-(?:File|FilePath|f)\b/i;
// .NET routes that load or start code from a file, and the call operator / dot-sourcing at a statement start.
const DOTNET_RUN_RE = /\[\s*(?:System\.)?(?:Diagnostics\.Process(?:StartInfo)?|Reflection\.Assembly|Activator|AppDomain|Runtime\.InteropServices\.[\w.]*|Management\.Automation\.(?:PowerShell|ScriptBlock|Runspaces|Language|PSParser|CommandInvocationIntrinsics)[\w.]*)\s*\]|::\s*(?:Load(?:File|From)?|Start|CreateInstance|InvokeScript)\s*\(|(?:^|[;{(|=\n])\s*&(?!&)|(?:^|[;{(|\n])\s*\.\s+\S/i;
// Built-in commands a standing approval may use. Anything else at the start of a statement (an unlisted program, a
// module command that PowerShell would load from a module folder, an alias someone could redefine) means a card.
const INLINE_COMMANDS = new Set(['add-content', 'clear-content', 'compare-object', 'convertfrom-json', 'convertto-csv', 'convertto-json', 'copy-item',
  'export-csv', 'foreach-object', 'format-list', 'format-table', 'get-childitem', 'get-ciminstance', 'get-content', 'get-date', 'get-filehash',
  'get-item', 'get-itemproperty', 'get-location', 'get-process', 'get-service', 'group-object', 'join-path', 'measure-object', 'move-item',
  'new-item', 'out-file', 'out-null', 'out-string', 'remove-item', 'rename-item', 'resolve-path', 'select-object', 'select-string', 'set-content',
  'sort-object', 'split-path', 'start-sleep', 'test-netconnection', 'test-path', 'where-object', 'write-host', 'write-output', 'invoke-webrequest',
  'invoke-restmethod', 'hostname', '%', '?']);
const PS_KEYWORDS = new Set(['if', 'elseif', 'else', 'foreach', 'for', 'while', 'do', 'until', 'switch', 'try', 'catch', 'finally', 'return',
  'throw', 'break', 'continue', 'in', 'trap', 'param', 'begin', 'process', 'end', 'exit']);
const STR = '\u0001';

function inlineOnlyReason(text, depth = 0) {
  let t = String(text ?? '');
  if (depth > 3) return 'it nests PowerShell too deeply to check';
  if (/@['"]/.test(t)) return 'it uses a here-string, which the gate cannot check';
  // A nested `powershell -Command "<inline>"` is checked the same way; any other powershell/pwsh use means a card.
  let nestedWhy = null;
  t = t.replace(/(?:^|(?<=[\s;|&({]))(?:powershell|pwsh)(?:\.exe)?((?:\s+-(?:NoProfile|NonInteractive|NoLogo))*)\s+-Command\s+(?:"((?:[^"`]|`.)*)"|'((?:[^']|'')*)')/gi, (m, _f, dq, sq) => {
    nestedWhy ??= inlineOnlyReason(dq ?? sq.replace(/''/g, "'"), depth + 1);
    return STR;
  });
  if (nestedWhy) return nestedWhy;
  // Code inside a string ("...$(...)...") is checked like any other statement; nested brackets there mean a card.
  for (const dq of t.matchAll(/"(?:[^"`]|`.)*"/g)) {
    const rest = dq[0].replace(/\$\(([^()]*)\)/g, (m, inner) => { nestedWhy ??= inlineOnlyReason(inner, depth + 1); return ''; });
    if (nestedWhy) return nestedWhy;
    if (/\$\(/.test(rest)) return 'it runs code inside a string ($(...)), which the gate cannot check';
  }
  t = t.replace(/'(?:[^']|'')*'/g, STR).replace(/"(?:[^"`]|`.)*"/g, STR);
  if (/['"]/.test(t)) return 'it has an unclosed quote';
  for (let seg of t.split(/[;|{}()\n]|&&/)) {
    seg = seg.trim();
    for (;;) {
      const assign = seg.match(/^\$[\w:]+\s*(?:\[[^\]]*\])?\s*[-+*/]?=\s*(.*)$/s);
      if (assign) { seg = assign[1].trim(); continue; }
      const key = seg.match(/^[A-Za-z_]\w*\s*=(?!=)\s*(.*)$/s); // a hashtable entry: @{ name = value }
      if (key) { seg = key[1].trim(); continue; }
      const kw = seg.match(/^([A-Za-z]+)\b\s*(.*)$/s);
      if (kw && PS_KEYWORDS.has(kw[1].toLowerCase())) { seg = kw[2].trim(); continue; }
      break;
    }
    if (!seg) continue;
    const word = (seg.match(/^[^\s,]+/) ?? [''])[0];
    if (!word) continue;
    if (/^[$\[@\u0001\d!,=+*/<>:-]/.test(word) || /^\.[A-Za-z_]/.test(word)) continue; // values, operators, .Member
    if (INLINE_COMMANDS.has(word.toLowerCase())) continue;
    return `it runs "${word.slice(0, 40)}", which is not on the gate's list of built-in commands`;
  }
  return null;
}

export function scriptRunReason(text) {
  const t = String(text ?? '');
  // Also test with adjacent strings joined ('run.p' + 's1'), so a path cannot be split to dodge the checks.
  const joined = t.replace(/(['"`])\s*\+\s*(['"`])/g, '').replace(/['"`]/g, ' ');
  for (const v of [t, joined]) {
    if (SCRIPT_FILE_RE.test(v)) return 'it names a script or program file, which can change without the command text changing';
    if (SCRIPT_RUNNER_RE.test(v) || DOTNET_RUN_RE.test(v)) return 'it runs a script, module or tool whose behaviour lives in files that can change without the command text changing';
  }
  if (/-join\b|\[\s*char\s*\]|::\s*Concat\s*\(|-replace\b[^;|]*[.&]/i.test(t) && /[.&]\s*[$(]|Invoke-|Start-/i.test(t)) return 'it builds text at run time and may run it';
  return inlineOnlyReason(t);
}

export function readStanding(env = process.env) {
  try {
    const list = JSON.parse(readFileSync(paths(env).standing, 'utf8'));
    return Array.isArray(list) ? list.filter(e => e && /^[0-9a-f]{64}$/.test(e.sha256)) : [];
  } catch { return []; }
}

export function standingApproval(text, env = process.env) {
  if (scriptRunReason(text)) return null; // never skips a card for a script-running command, even if one was recorded
  const h = fullHash(text);
  return readStanding(env).find(e => e.sha256 === h) ?? null;
}

// Bound to a live card: the command text comes from the pending card (never from the caller), and the same call
// records Josh's yes for that card through recordDecision, so the card is consumed exactly like a one-off approval.
export function addStanding({ id, code, by, words, chat, saidAt }, { env = process.env, now = Date.now() } = {}) {
  if (cloudOriginFromEnv(env).cloud) return { ok: false, why: "an agent doing Hermes Cloud's work cannot pass on Josh's answer" };
  const cfg = readConfig(env);
  if (!cfg || !isRelayAgent(cfg, by)) return { ok: false, why: 'only Claude or Codex may pass on Josh’s answer' };
  if (!/\balways\b/i.test(answerText(words) ?? '') || decisionFromWords(words) !== 'approve') {
    return { ok: false, why: 'Josh’s words must say yes and always (for example "yes, always allow it")' };
  }
  if (!ID_RE.test(String(id))) return { ok: false, why: 'name the card (its id and code) Josh answered' };
  const p = paths(env);
  let req;
  try { req = JSON.parse(readFileSync(path.join(p.pending, `${id}.json`), 'utf8')); } catch { return { ok: false, why: 'that card is not pending (answered, expired or unknown)' }; }
  const text = String(req.command ?? '');
  if (!text.trim()) return { ok: false, why: 'no command' };
  const scripted = scriptRunReason(text);
  if (scripted) return { ok: false, why: `"always" cannot cover this command: ${scripted}. Answer the card with a one-off yes or no instead` };
  const decided = recordDecision({ id, code, by, words, chat, saidAt }, { env, now });
  if (!decided.ok) return { ok: false, why: decided.reason };
  ensureDirs(p);
  const list = readStanding(env).filter(e => e.sha256 !== fullHash(text));
  list.push({ sha256: fullHash(text), hash: shortHash(text), text, by: relayAgentId(by), chat: chat ?? null, words: String(words), at: new Date(now).toISOString() });
  writeFileSync(p.standing, JSON.stringify(list, null, 2));
  logLine({ command: text, hash: shortHash(text), outcome: 'standing-added', reason: `${relayAgentId(by)}: ${String(words).slice(0, 120)}` }, { env });
  return { ok: true, hash: shortHash(text) };
}

export function removeStanding(hash, { env = process.env, now = Date.now() } = {}) {
  const p = paths(env);
  ensureDirs(p);
  const list = readStanding(env);
  const keep = list.filter(e => e.hash !== hash && e.sha256 !== hash);
  // The "always" also answered its card; that answer goes too, so nothing of it is left to use.
  writeFileSync(p.standing, JSON.stringify(keep, null, 2));
  for (const e of list) if (!keep.includes(e)) dropCommand(e.sha256, { env, now });
  return list.length - keep.length;
}

// ---------------------------------------------------------------------------------------------------------------
// Approval: one-time request files, decisions recorded only for the configured approver.
// ---------------------------------------------------------------------------------------------------------------

// Josh, 12 Dec 2026: Claude and Codex are the only agents that may pass on his yes or no. PC Hermes, OpenClaw,
// Hermes Cloud and every other agent stay off. This list is the shipped default and the ceiling: config.json can
// narrow it (for example to ["claude"]) but can never add another agent.
export const ALLOWED_RELAY_AGENTS = Object.freeze(['claude', 'codex']);

export function relayAgentId(by) {
  return String(by ?? '').trim().toLowerCase();
}

export function readConfig(env = process.env) {
  const p = paths(env);
  let cfg = { relayAgents: [...ALLOWED_RELAY_AGENTS] };
  if (existsSync(p.config)) {
    try {
      cfg = JSON.parse(readFileSync(p.config, 'utf8').replace(/^\uFEFF/, ''));
    } catch {
      return null; // A damaged config fails closed: nobody can relay until it is fixed.
    }
  }
  const list = cfg?.relayAgents ?? cfg?.approverIds;
  const ids = Array.isArray(list) ? [...new Set(list.map(relayAgentId).filter(id => ALLOWED_RELAY_AGENTS.includes(id)))] : [];
  if (!ids.length) return null;
  return { ...cfg, approverIds: ids };
}

// "none" (default since 19 Dec 2026): no card for any command; the refusals in precheck still apply.
// "risky": a card for anything that is not a plain low-risk read. "vital": a card only for deletes.
// A damaged or missing config keeps the default.
export function cardMode(env = process.env) {
  const p = paths(env);
  if (!existsSync(p.config)) return 'none';
  try {
    const cfg = JSON.parse(readFileSync(p.config, 'utf8').replace(/^\uFEFF/, ''));
    return cfg?.cards === 'vital' || cfg?.cards === 'risky' ? cfg.cards : 'none';
  } catch {
    return 'none';
  }
}

function isRelayAgent(cfg, by) {
  return Boolean(cfg) && cfg.approverIds.includes(relayAgentId(by));
}

function ensureDirs(p) {
  for (const d of [p.base, p.pending, p.decisions, p.used]) mkdirSync(d, { recursive: true });
}

export function cardText({ command, cwd, hash, risks, via }) {
  const lines = [
    via ? `Hermes Cloud (through ${via}) wants to run this on your PC:` : 'Hermes Cloud wants to run this on your PC:',
    '',
    command,
    '',
    `Folder: ${cwd}`,
    `Check: ${hash}`,
  ];
  if (risks?.length) lines.push(`Warning: this ${risks.join(', ')}.`);
  lines.push('Anything it leaves running is stopped when it finishes.');
  lines.push('', 'Approve or Decline. No answer in 24 hours = Decline. A yes covers this exact command, once, within those 24 hours.');
  return lines.join('\n');
}

export function createRequest({ command, cwd, risks = [], via = null }, { env = process.env, now = Date.now(), timeoutMs = APPROVAL_TIMEOUT_MS } = {}) {
  const p = paths(env);
  ensureDirs(p);
  const id = `${now.toString(36)}-${randomBytes(4).toString('hex')}`;
  const code = randomBytes(16).toString('hex');
  const hash = shortHash(command);
  const request = { id, code, command, cwd, hash, risks, via, created: now, expires: now + timeoutMs };
  request.card = cardText(request);
  writeFileSync(path.join(p.pending, `${id}.json`), JSON.stringify(request), { flag: 'wx' });
  return request;
}

const ID_RE = /^[a-z0-9]+-[0-9a-f]{8}$/;

function readCards(env) {
  const dir = paths(env).pending;
  return (existsSync(dir) ? readdirSync(dir) : []).flatMap(name => {
    try {
      const c = JSON.parse(readFileSync(path.join(dir, name), 'utf8'));
      return ID_RE.test(c.id) && name === `${c.id}.json` ? [c] : [];
    } catch { return []; }
  });
}

/** The open card for exactly this command, folder and route, if an earlier call left one. */
function openCard({ command, cwd, via }, { env, now }) {
  return readCards(env).find(c => c.command === command && c.cwd === cwd && (c.via ?? null) === (via ?? null)
    && /^[0-9a-f]{32}$/.test(c.code) && c.created <= now && c.expires - c.created <= APPROVAL_TIMEOUT_MS && !takenBack(c, { env, now, ignoreNo: true })) ?? null;
}

/** Closes matching cards and any answer to them that has not been used. */
function dropCards(match, env) {
  for (const c of readCards(env)) if (match(c)) {
    closeRequest(c, env);
    rmSync(path.join(paths(env).decisions, `${c.id}.json`), { force: true });
  }
}
// Drops every yes to this command, also on a card that another run is holding in memory: the time is kept beside the cards.
function dropCommand(sha256, { env, now }) {
  try { noteNo(sha256, { env, now }); } finally { dropCards(c => fullHash(c.command) === sha256, env); }
}

// A no, or the shell being switched off, outlives the card: it is kept beside the cards and read right before a command runs,
// so it counts even when the yes has already been picked up or the card is put aside behind another command.
function noteNo(id, { env, now }) {
  const dir = paths(env).refused;
  mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `${id}.json`);
  let at = now;   // the later time wins, so a slow call can't move a note back
  try { const old = JSON.parse(readFileSync(file, 'utf8')).at; if (Number.isFinite(old) && old > at) at = old; } catch {}
  // Written whole or not at all: half a note could not be read.
  const part = `${file}.${process.pid}.${randomBytes(4).toString('hex')}.part`;
  writeFileSync(part, JSON.stringify({ id, at, expires: at + APPROVAL_TIMEOUT_MS }));
  renameSync(part, file);
}
/** Why a yes to this card can no longer be used, or null. */
function takenBack(request, { env, now, ignoreNo = false }) {
  const p = paths(env);
  if (now > request.expires) return 'his yes was more than 24 hours ago';
  if (!ignoreNo && existsSync(path.join(p.refused, `${request.id}.json`))) return 'Josh said no to it';
  const command = path.join(p.refused, `${fullHash(request.command ?? '')}.json`);
  if (existsSync(command)) {
    let at;
    try { at = JSON.parse(readFileSync(command, 'utf8')).at; } catch {}
    if (!Number.isFinite(at) || at >= request.created) return 'the yes to it was dropped after this was asked';
  }
  if (existsSync(p.lastOff)) {
    const at = Number(readFileSync(p.lastOff, 'utf8'));
    if (!Number.isFinite(at) || at >= request.created) return 'the PC shell was switched off after this was asked';
  }
  return null;
}

function safeEqualHex(a, b) {
  const x = Buffer.from(String(a), 'utf8');
  const y = Buffer.from(String(b), 'utf8');
  return x.length === y.length && timingSafeEqual(x, y);
}

// Josh, 12 Dec 2026: "For approval… it should be whatever agent I am talking to!" So the answer is relayed by the
// agent Josh is chatting with: his exact words, the chat, the time he said them, and the request it answers.
// A relaying agent must be listed in config.json relayAgents. Hermes Cloud is the requester: it is not listed by
// default, and it cannot reach this function over the gated key anyway (the gate refuses any command naming itself).
const APPROVE_WORDS_RE = /^\s*(?:yes|y|approve[ds]?|ok(?:ay)?|go(?: ahead)?|run it|do it|allow(?:ed)?|confirm(?:ed)?)\b/i;
const DECLINE_WORDS_RE = /^\s*(?:no|n|decline[ds]?|deny|denied|stop|don'?t|cancel|reject(?:ed)?)\b/i;

// A card tap Josh made in his Claude app, relayed by the Claude thread that posted the card (Josh, 14 Dec 2026), is
// recorded as `[card <card-id> <YYYY-MM-DD HH:MM AWST>] <card question> -> <chosen option label>`. The chosen label is
// read like typed words. A quote that starts `[card` but lacks the card id, time, question or option is not a decision.
const CARD_QUOTE_RE = /^\s*\[card ([A-Za-z0-9_.:-]{3,80}) (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) AWST\] (\S[^]*?) -> (\S[^\r\n]*?)\s*$/;
export function parseCardQuote(words) {
  const w = String(words ?? '');
  const m = CARD_QUOTE_RE.exec(w);
  if (!m) return null;
  // Fail closed: exactly one " -> " after the header, and none inside the option, so a trailing "-> ok later" cannot reshape the choice.
  if (w.slice(w.indexOf('AWST] ') + 6).split(' -> ').length !== 2 || m[4].includes('->')) return null;
  return { cardId: m[1], at: m[2], question: m[3], option: m[4] };
}
/** The part of Josh's answer that carries the choice: the tapped option label for a card quote, else the typed words. */
function answerText(words) {
  const w = String(words ?? '');
  if (/^\s*\[card\b/i.test(w)) return parseCardQuote(w)?.option ?? null;
  return w;
}

export function decisionFromWords(words) {
  const w = answerText(words);
  if (w === null) return null;
  if (DECLINE_WORDS_RE.test(w)) return 'decline';
  if (APPROVE_WORDS_RE.test(w)) return 'approve';
  return null;
}

/**
 * Called by the agent Josh is talking to once he answers the card. Records the decision only if the relaying agent
 * is listed, Josh's exact words are given and read as a clear yes or no, the words were said after the card was
 * made and before it expired, the request is still pending, and the one-time code matches. Returns { ok, reason }.
 */
export function recordDecision({ id, code, by, words, chat, saidAt }, { env = process.env, now = Date.now() } = {}) {
  const p = paths(env);
  // An agent doing Hermes Cloud's work (a Paperclip or Crosswalk task, a Cloud hand-off) cannot pass on an answer.
  if (cloudOriginFromEnv(env).cloud) return { ok: false, reason: "an agent doing Hermes Cloud's work cannot pass on Josh's answer" };
  const cfg = readConfig(env);
  if (!cfg) return { ok: false, reason: 'no relaying agent is configured' };
  if (!isRelayAgent(cfg, by)) return { ok: false, reason: 'this agent is not allowed to relay approvals (only Claude and Codex)' };
  if (!ID_RE.test(String(id))) return { ok: false, reason: 'bad request id' };
  if (!String(chat ?? '').trim()) return { ok: false, reason: 'name the chat Josh answered in' };
  const decision = decisionFromWords(words);
  if (!decision) return { ok: false, reason: "Josh's words are not a clear yes or no; ask him again" };
  const pendingFile = path.join(p.pending, `${id}.json`);
  if (!existsSync(pendingFile)) {
    if (decision !== 'decline') return { ok: false, reason: 'request is not pending (answered, expired or unknown)' };
    const running = activeRun(env)?.id === id;
    noteNo(id, { env, now });
    return running ? { ok: false, reason: 'that command is already running; the no stops any later use' }
      : { ok: true, reason: 'decline', note: 'noted: it will not run from now on, but it may already have run' };
  }
  let req;
  try { req = JSON.parse(readFileSync(pendingFile, 'utf8')); } catch { return { ok: false, reason: 'request unreadable' }; }
  if (now > req.expires) return { ok: false, reason: 'request expired' };
  const said = Number(saidAt ?? now);
  if (!Number.isFinite(said) || said < req.created || said > req.expires || said > now) return { ok: false, reason: 'Josh answered outside this card\'s 24 hours' };
  if (!safeEqualHex(code, req.code)) return { ok: false, reason: 'code does not match' };
  ensureDirs(p);
  let noteFailed = false;   // the no is still recorded on the card below
  if (decision === 'decline') { try { noteNo(id, { env, now }); } catch { noteFailed = true; } }
  else if (takenBack(req, { env, now })) return { ok: false, reason: 'this request already has an answer' };
  const record = { id, code, decision, by: relayAgentId(by), chat: String(chat).slice(0, 200), words: String(words).slice(0, 500), saidAt: said, at: now, expires: req.expires };
  try {
    // A no may replace a yes that has not been used yet; nothing else replaces an answer.
    writeFileSync(path.join(p.decisions, `${id}.json`), JSON.stringify(record), { flag: decision === 'decline' ? 'w' : 'wx' });
  } catch {
    return { ok: false, reason: 'this request already has an answer' };
  }
  if (noteFailed) return { ok: false, reason: 'the no is on the card, but it could not be saved for a command already on its way; switch the PC shell off if it must not run' };
  return { ok: true, reason: decision };
}

/**
 * Reads and consumes the decision for a request. The decision file is moved to used/ first, so it can only ever be
 * read once. Every field is checked again here, so a decision file written by anything other than recordDecision
 * still has to name a configured approver, this request's code and an answer time before expiry.
 */
export function takeDecision(request, { env = process.env } = {}) {
  const p = paths(env);
  const file = path.join(p.decisions, `${request.id}.json`);
  if (!existsSync(file)) return null;
  const usedFile = path.join(p.used, `${request.id}.json`);
  // Claim the decision with an exclusive create, not a rename: on Windows a rename replaces an existing used/ file,
  // which would let a replayed answer be read twice.
  let raw;
  try { raw = readFileSync(file, 'utf8'); } catch { return { decision: 'decline', why: 'decision unreadable' }; }
  rmSync(file, { force: true });
  try { writeFileSync(usedFile, raw, { flag: 'wx' }); } catch { return { decision: 'decline', why: 'decision already used' }; }
  let d;
  try { d = JSON.parse(raw); } catch { return { decision: 'decline', why: 'decision unreadable' }; }
  const cfg = readConfig(env);
  if (!isRelayAgent(cfg, d.by)) return { decision: 'decline', why: 'decision not from an approver' };
  if (d.id !== request.id || !safeEqualHex(d.code, request.code)) return { decision: 'decline', why: 'decision does not match this request' };
  if (typeof d.at !== 'number' || d.at > request.expires) return { decision: 'decline', why: 'decision came after the time limit' };
  if (decisionFromWords(d.words) !== 'approve' || d.decision !== 'approve') return { decision: 'decline', why: d.decision === 'decline' ? 'Josh declined this command' : "Josh's words were not a clear yes" };
  return { decision: 'approve', by: d.by, chat: d.chat };
}

function closeRequest(request, env) {
  const p = paths(env);
  rmSync(path.join(p.pending, `${request.id}.json`), { force: true });
}

// Hermes Cloud to Hermes Local over the key (`hermes chat --oneshot ...`): the PC Hermes it starts, and every agent that
// one starts through the Hermes bridge, is marked PC_TASK_VIA=hermes-local (spec "Other routes in", 13 Dec 2026).
const HERMES_CHAT_RE = /(?:^|[;|&\n])\s*(?:&\s*)?(?:"[^"]*[\\/]|'[^']*[\\/]|[^\s"';|&]*[\\/])?hermes(?:\.exe|\.cmd|\.ps1)?["']?\s+(?:-p\s+\S+\s+)?chat\b/i;

export function approvedRunEnv(env, request, command = request?.command) {
  const out = { ...env, PC_TASK_ORIGIN: 'hermes-cloud', PC_TASK_APPROVED_ID: request.id };
  if (!String(out.PC_TASK_VIA ?? '').trim()) {
    if (HERMES_CHAT_RE.test(String(command ?? ''))) out.PC_TASK_VIA = 'hermes-local';
    else delete out.PC_TASK_VIA;
  }
  return out;
}

const sleep = ms => new Promise(r => setTimeout(r, ms));

/** Waits for the answer for up to holdMs. "waiting" means no answer yet and the card is still open. */
export async function waitForDecision(request, { env = process.env, pollMs = 1000, holdMs = HOLD_MS, clock = () => Date.now() } = {}) {
  const pendingFile = path.join(paths(env).pending, `${request.id}.json`);
  const holdUntil = clock() + holdMs;
  for (;;) {
    if (clock() > request.expires) {
      closeRequest(request, env);
      return { decision: 'decline', why: 'no answer in 24 hours' };
    }
    // Another approved command started and put this card aside (see claimRun), or this card's own answer was just used.
    if (!existsSync(pendingFile)) return { decision: 'decline', why: 'another approved command started; send this one again when it has finished' };
    const d = takeDecision(request, { env });
    if (d) {
      closeRequest(request, env);
      return d;
    }
    if (clock() >= holdUntil) return { decision: 'waiting' };
    await sleep(pollMs);
  }
}

// One approved command at a time. While it runs, no new card is made and every other waiting card is taken off the disk, so
// nothing the approved command starts (an agent, a script) can find a card and pass on an answer to it. This process keeps
// them in memory and puts them back when the command has finished; if it dies first, they stay closed.
const setAside = new Map();
function pidAlive(pid) {
  try { process.kill(pid, 0); return true; } catch (e) { return e.code === 'EPERM'; }
}

export function activeRun(env = process.env) {
  const p = paths(env);
  if (!existsSync(p.running)) return null;
  try {
    const r = JSON.parse(readFileSync(p.running, 'utf8'));
    if (Number.isInteger(r.pid) && pidAlive(r.pid) && Date.now() - r.started < RUN_TIMEOUT_MS + 60_000) return r;
  } catch {}
  return null;   // left by a run that died: claimRun replaces it
}

// kind 'standing' (a "yes, always" command) holds the same one-at-a-time lock but leaves waiting cards open: its text
// is fixed and Josh has already seen it, and Hermes Cloud runs these every few seconds, so closing cards on each one
// would make every card for Josh fail. A carded ('approved') run still closes every other waiting card.
export function claimRun(request, { env = process.env, pid = process.pid, kind = 'approved' } = {}) {
  const p = paths(env);
  ensureDirs(p);
  // Only the call holding this short-lived file may replace a lock left by a dead run, so two calls can't both take it.
  const claiming = `${p.running}.claim`;
  try { writeFileSync(claiming, String(pid), { flag: 'wx' }); } catch {
    try { if (Date.now() - statSync(claiming).mtimeMs > 600_000) rmSync(claiming, { force: true }); } catch {}
    return false;
  }
  try {
    if (activeRun(env)) return false;
    rmSync(p.running, { force: true });
    writeFileSync(p.running, JSON.stringify({ id: request.id, pid, kind, started: Date.now() }), { flag: 'wx' });
    if (kind !== 'standing') {
      setAside.set(request.id, readCards(env).filter(c => c.id !== request.id));
      for (const name of readdirSync(p.pending)) if (name !== `${request.id}.json`) rmSync(path.join(p.pending, name), { force: true });
    }
    return true;
  } catch { return false; } finally { rmSync(claiming, { force: true }); }
}

// Waits for the lock instead of failing at once. A standing run waits behind any run; a carded run waits only behind
// standing runs (short, fixed scripts) and is refused if another carded run holds the lock.
export async function waitClaim(request, { env = process.env, kind = 'approved', waitMs = RUN_WAIT_MS, pollMs = 250, clock = () => Date.now() } = {}) {
  const until = clock() + waitMs;
  for (;;) {
    if (claimRun(request, { env, kind })) return true;
    const holder = activeRun(env);
    if (kind !== 'standing' && holder && holder.kind !== 'standing') return false;
    if (clock() >= until) return false;
    await new Promise(r => setTimeout(r, pollMs));
  }
}

export function releaseRun(request, { env = process.env, now = Date.now() } = {}) {
  const p = paths(env);
  try {
    const r = JSON.parse(readFileSync(p.running, 'utf8'));
    if (r.id !== request.id) return;
    // Not one he has since said no to, and none after a stop: switching the shell off closes every card, these too.
    if (!existsSync(p.off)) for (const c of setAside.get(request.id) ?? []) if (!takenBack(c, { env, now })) writeFileSync(path.join(p.pending, `${c.id}.json`), JSON.stringify(c), { flag: 'wx' });
  } catch {} finally {
    setAside.delete(request.id);
  }
  try { if (JSON.parse(readFileSync(p.running, 'utf8')).id === request.id) rmSync(p.running, { force: true }); } catch {}
}

// Removes stale request and decision files so the folders do not grow. Old used/ files are kept for a day.
export function sweep({ env = process.env, now = Date.now() } = {}) {
  const p = paths(env);
  for (const dir of [p.pending, p.decisions, p.used, p.refused]) {
    if (!existsSync(dir)) continue;
    for (const name of readdirSync(dir)) {
      const f = path.join(dir, name);
      try {
        const j = JSON.parse(readFileSync(f, 'utf8'));
        const t = j.expires ?? j.at ?? 0;
        if (now - t > (dir === p.used ? 86_400_000 : 60_000)) rmSync(f, { force: true });
      } catch {
        // An unreadable no still counts as a no, so it stays for a day.
        try { if (dir !== p.refused || now - statSync(f).mtimeMs > 86_400_000) rmSync(f, { force: true }); } catch {}
      }
    }
  }
}

// ---------------------------------------------------------------------------------------------------------------
// Running and output.
// ---------------------------------------------------------------------------------------------------------------

export function filterOutput(text, { cap = OUTPUT_CAP_CHARS } = {}) {
  const filtered = redactPatientData(String(text ?? ''), { tier: 'store_send', replacement: PATIENT_MASK });
  let out = filtered.text;
  let truncated = false;
  if (out.length > cap) { out = out.slice(0, cap); truncated = true; }
  if (truncated) out += `\n[output cut at ${cap} characters]`;
  return { text: out, redacted: filtered.redacted, truncated };
}

export function runPowerShell(command, { cwd = os.homedir(), timeoutMs = RUN_TIMEOUT_MS, shell = 'powershell.exe', env = process.env } = {}) {
  return new Promise(resolve => {
    const started = Date.now();
    const child = spawn(shell, ['-NoProfile', '-NonInteractive', '-Command', command], { cwd, env, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
    const chunks = [];
    let size = 0;
    const take = b => { if (size < CAPTURE_CAP_BYTES) { chunks.push(b.subarray(0, CAPTURE_CAP_BYTES - size)); size += b.length; } };
    child.stdout.on('data', take);
    child.stderr.on('data', take);
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(child.pid), '/T', '/F'], { windowsHide: true });
      else child.kill('SIGKILL');
    }, timeoutMs);
    child.on('error', err => { clearTimeout(timer); resolve({ code: EXIT.error, output: `could not start PowerShell: ${err.message}`, ms: Date.now() - started, timedOut }); });
    child.on('close', code => {
      clearTimeout(timer);
      const leftovers = stopLeftovers(child.pid, started);
      resolve({ leftovers, code: timedOut ? EXIT.timeout : (code ?? EXIT.error), output: Buffer.concat(chunks).toString('utf8'), ms: Date.now() - started, timedOut });
    });
  });
}

/**
 * Stops anything the approved command started that is still running when it finishes, so nothing it left behind can
 * wait for Josh's next card. Windows keeps each process's parent id after the parent exits, so the tree is rebuilt
 * from the root process, limited to processes created since the run began. Returns how many were stopped.
 */
export function stopLeftovers(rootPid, startedMs) {
  if (process.platform !== 'win32' || !Number.isInteger(rootPid)) return 0;
  const since = new Date(startedMs - 2000).toISOString();
  const script = [
    `$since = [datetime]::Parse('${since}').ToUniversalTime()`,
    '$all = @(Get-CimInstance Win32_Process | Where-Object { $_.CreationDate -and $_.CreationDate.ToUniversalTime() -ge $since })',
    `$ids = @{ ${rootPid} = $true }`,
    'do { $grew = $false; foreach ($p in $all) { if ($ids.ContainsKey([int]$p.ParentProcessId) -and -not $ids.ContainsKey([int]$p.ProcessId)) { $ids[[int]$p.ProcessId] = $true; $grew = $true } } } while ($grew)',
    `$ids.Remove(${rootPid}); $n = 0`,
    'foreach ($id in $ids.Keys) { try { Stop-Process -Id $id -Force -ErrorAction Stop; $n++ } catch {} }',
    '$n',
  ].join('; ');
  const r = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { encoding: 'utf8', windowsHide: true, timeout: 60_000 });
  return Number.parseInt(String(r.stdout ?? '').trim(), 10) || 0;
}

export function logLine(entry, { env = process.env } = {}) {
  const p = paths(env);
  mkdirSync(p.base, { recursive: true });
  const command = typeof entry.command === 'string'
    ? redactPatientData(entry.command, { tier: 'store_send', replacement: PATIENT_MASK }).text.slice(0, MAX_COMMAND_CHARS + 50)
    : undefined;
  // Never the output: only these fields are written.
  const line = {
    ts: new Date(entry.ts ?? Date.now()).toISOString(),
    id: entry.id ?? null,
    hash: entry.hash ?? null,
    command,
    cwd: entry.cwd ?? null,
    via: entry.via ?? null,
    outcome: entry.outcome,
    risks: entry.risks ?? undefined,
    reason: entry.reason ?? null,
    exit: entry.exit ?? null,
    ms: entry.ms ?? null,
  };
  appendFileSync(p.log, JSON.stringify(line) + '\n');
}

// ---------------------------------------------------------------------------------------------------------------
// Off switch (/shelloff, /shellon). The relay calls these for the approver only; Josh can also run them on the PC.
// ---------------------------------------------------------------------------------------------------------------

export function setShellOff(off, { env = process.env } = {}) {
  const p = paths(env);
  mkdirSync(p.base, { recursive: true });
  if (off) {
    writeFileSync(p.off, new Date().toISOString());
    writeFileSync(p.lastOff, String(Date.now()));
    dropCards(() => true, env);   // a yes given before the stop does not count after it
  }
  else rmSync(p.off, { force: true });
  return off ? 'PC shell is off. Hermes Cloud commands are refused with no card until /shellon.' : 'PC shell is on. Commands run after the core checks (no card unless config.json sets cards).';
}

export function handleControlCommand(text, by, { env = process.env } = {}) {
  if (cloudOriginFromEnv(env).cloud) return null;
  const cfg = readConfig(env);
  if (!isRelayAgent(cfg, by)) return null;
  const t = String(text).trim().toLowerCase();
  if (t === '/shelloff') return setShellOff(true, { env });
  if (t === '/shellon') return setShellOff(false, { env });
  return null;
}

// ---------------------------------------------------------------------------------------------------------------
// Main: one SSH request.
// ---------------------------------------------------------------------------------------------------------------

/**
 * notify(request) hands the card to the approval relay. With the file relay it does nothing extra: the relay
 * watches pending/. Returns { exit, stdout, stderr }.
 */
export async function handleRequest(command, {
  env = process.env,
  cwd = os.homedir(),
  notify = async () => {},
  guard = sharedGuardReason,
  run = runPowerShell,
  estopPath = defaultEstopPath(env),
  pollMs = 1000,
  timeoutMs = APPROVAL_TIMEOUT_MS,
  holdMs = HOLD_MS,
  clock = () => Date.now(),
  via = null,
  runWaitMs = RUN_WAIT_MS,
} = {}) {
  const started = clock();
  try { sweep({ env, now: started }); } catch {}
  const pre = precheck(command, { env, estopPath, guard });
  const hash = shortHash(command ?? '');
  if (pre.refused) {
    try { dropCommand(fullHash(command ?? ''), { env, now: started }); } catch {}   // an earlier yes to it no longer counts
    logLine({ command, hash, cwd, via, outcome: 'refused', reason: pre.refused }, { env });
    return { exit: EXIT.refused, stdout: '', stderr: `REFUSED by the PC shell gate: ${pre.refused}. Nothing was run.\n` };
  }
  if (!pre.card) {
    const auto = { id: `auto-${shortHash(`${command}${started}`).slice(0, 8)}` };
    // A standing approval holds the one-approved-command-at-a-time lock for its whole run, and waits its turn.
    if (pre.standing && !(await waitClaim(auto, { env, kind: 'standing', waitMs: runWaitMs, pollMs: Math.min(pollMs, 250), clock }))) {
      logLine({ command, hash, cwd, via, outcome: 'refused', reason: 'another approved command is still running' }, { env });
      return { exit: EXIT.refused, stdout: '', stderr: 'REFUSED by the PC shell gate: another approved command is still running. Ask again when it has finished. Nothing was run.\n' };
    }
    let res;
    try {
      res = await run(command, { cwd, env: approvedRunEnv(env, auto, command) });
    } finally {
      if (pre.standing) releaseRun(auto, { env, now: clock() });
    }
    const out = filterOutput(res.output);
    logLine({ id: auto.id, command, hash, cwd, via, outcome: pre.standing ? 'standing' : (pre.risks?.length ? 'no-card' : 'low-risk'), risks: pre.risks?.length ? pre.risks : undefined, reason: res.timedOut ? 'stopped at the 10-minute limit' : null, exit: res.code, ms: res.ms }, { env });
    return { exit: res.code, stdout: out.text, stderr: res.timedOut ? 'Stopped at the 10-minute limit.\n' : '' };
  }
  const busy = activeRun(env);
  if (busy && busy.kind !== 'standing') {
    logLine({ command, hash, cwd, via, outcome: 'refused', reason: 'another approved command is still running' }, { env });
    return { exit: EXIT.refused, stdout: '', stderr: 'REFUSED by the PC shell gate: another approved command is still running. Ask again when it has finished. Nothing was run.\n' };
  }
  if (!readConfig(env)) {
    logLine({ command, hash, cwd, via, outcome: 'refused', reason: 'approval route not set up' }, { env });
    return { exit: EXIT.refused, stdout: '', stderr: 'REFUSED by the PC shell gate: the approval route is not set up, so nothing can be approved. Nothing was run.\n' };
  }
  let request = openCard({ command, cwd, via }, { env, now: started });
  if (!request) {
    request = createRequest({ command, cwd, risks: pre.risks, via }, { env, now: started, timeoutMs });
    try {
      await notify(request);
    } catch {
      // The card may still reach Josh through the pending file; the timeout covers a lost card.
    }
  }
  const d = await waitForDecision(request, { env, pollMs, holdMs, clock });
  if (d.decision === 'waiting') {
    logLine({ id: request.id, command, hash, cwd, via, outcome: 'waiting', reason: 'no answer yet; the card stays open' }, { env });
    return { exit: EXIT.waiting, stdout: '', stderr: `WAITING: Josh has not answered yet. Nothing was run. His card stays open until ${new Date(request.expires).toISOString()}. `
      + 'To use his answer, send exactly the same command again; any change needs a new card.\n' };
  }
  if (d.decision !== 'approve') {
    logLine({ id: request.id, command, hash, cwd, via, outcome: 'declined', reason: d.why ?? 'declined by Josh' }, { env });
    return { exit: EXIT.declined, stdout: '', stderr: `DECLINED: ${d.why ?? 'Josh declined this command'}. Nothing was run.\n` };
  }
  // Everything the approved command starts is marked as Hermes Cloud's work, so nothing inside it can pass on an
  // answer, switch the shell back on or touch the gate (cloud-intake.mjs, cloud-origin-shell-guard.mjs).
  if (!(await waitClaim(request, { env, kind: 'approved', waitMs: runWaitMs, pollMs: Math.min(pollMs, 250), clock }))) {
    logLine({ id: request.id, command, hash, cwd, via, outcome: 'refused', reason: 'another approved command started first' }, { env });
    return { exit: EXIT.refused, stdout: '', stderr: 'REFUSED by the PC shell gate: another approved command started first. Ask again. Nothing was run.\n' };
  }
  let res;
  try {
    // His yes can be hours old: the stop, the off switch and every refusal are checked again right before it runs.
    // The no is read last, with nothing between it and the start.
    const why = precheck(command, { env, estopPath, guard }).refused ?? takenBack(request, { env, now: clock() });
    if (why) {
      logLine({ id: request.id, command, hash, cwd, via, outcome: 'refused', reason: why }, { env });
      return { exit: EXIT.refused, stdout: '', stderr: `REFUSED by the PC shell gate: ${why}. Nothing was run.\n` };
    }
    res = await run(command, { cwd, env: approvedRunEnv(env, request, command) });
  } finally {
    releaseRun(request, { env, now: clock() });
  }
  const out = filterOutput(res.output);
  logLine({ id: request.id, command, hash, cwd, via, outcome: 'approved', reason: res.timedOut ? 'stopped at the 10-minute limit' : null, exit: res.code, ms: res.ms }, { env });
  return { exit: res.code, stdout: out.text, stderr: res.timedOut ? 'Stopped at the 10-minute limit.\n' : '' };
}

/**
 * Hermes Cloud's `pc` helper sends every command as exactly
 * `powershell -NoProfile -NonInteractive -EncodedCommand <base64 of UTF-16LE text>`. That one envelope is opened here,
 * so the card shows, and every check runs on, the plain text. Anything else is passed through unchanged, so any other
 * encoded form (or one nested inside the decoded text) is still refused as hidden.
 */
// Hermes Cloud's helper also adds -ExecutionPolicy Bypass (seen live, 12 Dec 2026).
const ENVELOPE_RE = /^\s*(?:powershell(?:\.exe)?)\s+-NoProfile\s+-NonInteractive(?:\s+-ExecutionPolicy\s+Bypass)?\s+-EncodedCommand\s+['"]?([A-Za-z0-9+/]+={0,2})['"]?\s*$/i;
export function unwrapCloudEnvelope(sshCommand) {
  const raw = String(sshCommand ?? '');
  const m = ENVELOPE_RE.exec(raw);
  if (!m) return raw;
  const buf = Buffer.from(m[1], 'base64');
  if (buf.length % 2 || buf.toString('base64').replace(/=+$/, '') !== m[1].replace(/=+$/, '')) return raw;
  return buf.toString('utf16le');
}

async function main() {
  const args = process.argv.slice(2);
  if (args[0] === '--off' || args[0] === '--on') {
    // Anyone may switch the shell off; switching it back on is refused to an agent doing Hermes Cloud's work.
    if (args[0] === '--on') {
      // Switching back on is a relay action: --by must name Claude or Codex, and not while doing Hermes Cloud's work.
      const i = args.indexOf('--by');
      const msg = handleControlCommand('/shellon', i > 0 ? args[i + 1] : '');
      if (!msg) {
        process.stderr.write("REFUSED: only Claude or Codex (--by claude|codex), not doing Hermes Cloud's work, may switch the PC shell back on.\n");
        return EXIT.refused;
      }
      process.stdout.write(msg + '\n');
      return 0;
    }
    process.stdout.write(setShellOff(args[0] === '--off') + '\n');
    return 0;
  }
  // For a PC agent doing work that came from Hermes Cloud (a Paperclip or Crosswalk task, a Cloud hand-off): the
  // command goes through the same checks and the same approval card as an SSH request.
  //   node pc-shell-gate.mjs --submit --via paperclip -- <command>
  if (args[0] === '--submit') {
    const sep = args.indexOf('--');
    const viaIdx = args.indexOf('--via');
    const via = viaIdx > 0 && (sep < 0 || viaIdx < sep) ? args[viaIdx + 1] : null;
    const b64Idx = args.indexOf('--command-b64');
    let command = sep > 0 ? args.slice(sep + 1).join(' ') : '';
    if (b64Idx > 0 && (sep < 0 || b64Idx < sep)) {
      // Base64 only carries the text past the caller's own shell; the card shows the decoded text in full and every
      // check runs on the decoded text.
      const raw = String(args[b64Idx + 1] ?? '');
      command = /^[A-Za-z0-9+/]+={0,2}$/.test(raw) ? Buffer.from(raw, 'base64').toString('utf8') : '';
    }
    if (!SUBMIT_ROUTES.includes(String(via))) {
      process.stderr.write(`REFUSED: --submit needs --via one of ${SUBMIT_ROUTES.join(', ')}. Nothing was run.\n`);
      return EXIT.refused;
    }
    const r = await handleRequest(command, { cwd: process.cwd(), via: ROUTE_LABELS[via] });
    if (r.stdout) process.stdout.write(r.stdout);
    if (r.stderr) process.stderr.write(r.stderr);
    return r.exit;
  }
  // For the agent Josh is talking to (on this PC): list cards waiting for him, then relay his answer.
  if (args[0] === '--pending') {
    const p = paths();
    const now = Date.now();
    const cards = existsSync(p.pending) ? readdirSync(p.pending).map(n => {
      try { const r = JSON.parse(readFileSync(path.join(p.pending, n), 'utf8')); return r.expires >= now ? { id: r.id, code: r.code, card: r.card, answered: existsSync(path.join(p.decisions, `${r.id}.json`)), expires: new Date(r.expires).toISOString() } : null; } catch { return null; }
    }).filter(Boolean) : [];
    process.stdout.write(JSON.stringify(cards, null, 2) + '\n');
    return 0;
  }
  if (args[0] === '--always' || args[0] === '--forget' || args[0] === '--standing') {
    const opt = name => { const i = args.indexOf(`--${name}`); return i > 0 ? args[i + 1] : undefined; };
    if (args[0] === '--standing') {
      for (const e of readStanding()) process.stdout.write(`${e.hash}  ${e.at}  ${e.by}  ${e.text.replace(/\s+/g, ' ').slice(0, 160)}\n`);
      return 0;
    }
    if (args[0] === '--forget') { process.stdout.write(`removed ${removeStanding(args[1])}\n`); return 0; }
    const r = addStanding({ id: args[1], code: opt('code'), by: opt('by'), words: opt('words'), chat: opt('chat'), saidAt: opt('said-at') ? Date.parse(opt('said-at')) : undefined });
    process.stdout.write(JSON.stringify(r) + '\n');
    return r.ok ? 0 : 1;
  }
  if (args[0] === '--decide') {
    const opt = name => { const i = args.indexOf(`--${name}`); return i > 0 ? args[i + 1] : undefined; };
    const r = recordDecision({ id: args[1], code: opt('code'), by: opt('by'), chat: opt('chat'), words: opt('words'), saidAt: opt('said-at') ? Date.parse(opt('said-at')) : undefined });
    process.stdout.write(JSON.stringify(r) + '\n');
    return r.ok ? 0 : 1;
  }
  const command = unwrapCloudEnvelope(process.env.SSH_ORIGINAL_COMMAND);
  const r = await handleRequest(command);
  if (r.stdout) process.stdout.write(r.stdout);
  if (r.stderr) process.stderr.write(r.stderr);
  return r.exit;
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  main().then(code => process.exit(code), () => { process.stderr.write('REFUSED: the PC shell gate failed, so nothing was run.\n'); process.exit(EXIT.error); });
}
