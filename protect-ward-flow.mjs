// Live deletion guard for Claude Code and Codex (PreToolUse), run in-process by
// run-ward-shell-hook.mjs and ~/.codex/hooks/ward-boundary.mjs. Ported from
// ~/.claude/hooks/protect-ward-flow.sh (now frozen, never executed; read it for WHY each original
// rule exists), then hardened after an adversarial review on 2026-10-16. Existing behaviour and
// execution-envelope/literal-data distinctions are pinned by the maintained synthetic guard suites.
//
// Why the port (2026-10-16): the Bash version starts jq, sed and grep a dozen times per call, which
// took 2-7 s per checked command on this PC and came close to the hook timeout. This takes ~0.1 ms.
// Reject unsupported inputs on known execution routes; inspect other input lexically where possible.
// Unknown benign tools/data remain outside this guard. No payload command is executed; nothing is
// granted. The guard may run a few read-only git queries (status, rev-list, ls-remote, clean -n) to
// learn whether a branch delete or discard would lose work.
//
// 17 Nov 2026 narrowing (Josh: "Narrow the deletion guard"). It now protects only what the hard line
// names: (1) the protected roots (Backups, D:/secrets, memory stores, the rule master and the
// local-only non-git folders listed in PROTECTED) wherever a command names them; (2) deleting or
// moving a whole worktree or repository checkout; (3) deleting a branch whose commits exist nowhere
// else; (4) git clean / reset --hard / whole-tree restore that would throw away uncommitted work.
// Ordinary file deletes, moves and single-file restores inside a worktree or Ward Flow checkout pass.
// The session folder only resolves relative paths; it is never a reason to block on its own.
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { appendFileSync, existsSync, lstatSync, mkdirSync, readFileSync, readdirSync, realpathSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';
import { findPermanentWipe, mayNeedContext } from './command-context.mjs';
import { deleteAliasHelper, diskWipeReason, onlyNamesAWipe, PERMANENT_STEM, permanentDeleteCommandReason, permanentDeleteToolReason, splitHeredocs, unscannedDeleteReason } from './permanent-delete-guard.mjs';
import { autosaveEnabled, checkoutSaved, commitsSaved, saveCommand, workingCopySaved, worktreeIgnoredContentAtRisk, worktreeRemovalSaved } from './save-before-delete.mjs';

// Fast pre-filter only: it decides nothing, it skips the full checks when no destructive word appears.
const DESTRUCTIVE_STEM = /rm|shred|unlink|del|erase|remove|prune|branch|clean|reset|checkout|restore|push|update-ref|find|truncate|mv|move|rename|trash|purge|robocopy|rimraf|discard|uncommitted|\b(?:apply|am)\b|(?:^|[^A-Za-z0-9])(?:rd|ri|ren|rni|mi)(?:[^A-Za-z0-9]|$)/i;
// Whole-name boundaries for the protected-name patterns (Stage 1, lane D): a protected name must start
// at a name edge, so "ward-flow" no longer matches "reward-flow" and "global-rules.md" no longer matches
// "notglobal-rules.md". A JSON escape (backslash + n, r, t, b or f) or a URL escape (%2F, %5C, ...)
// directly before the name also counts as an edge, because the decoded text has a separator there.
// A name may still continue after a separator ("ward-flow-fix-x", "D--Repos-Ward-Flow", "Ward-Flow/src"):
// those suffixes are real protected folders and branches.
const L = String.raw`(?:(?<![A-Za-z0-9])|(?<=\\[nrtbf])|(?<=\\u[0-9A-Fa-f]{4})|(?<=%[0-9A-Fa-f]{2}))`;
const R = String.raw`(?![A-Za-z0-9])`;

// Every pattern is applied one line at a time, like grep and sed, so \s never meets a newline.
const LEAD = String.raw`(^|[;&|\s"'(])`;
const DESTRUCTIVE = new RegExp([
  String.raw`${LEAD}(rm|rmdir|rd|ri|shred|unlink|del|erase|move|ren|rni|mi)(\s|$)`,
  'Remove-Item', 'Move-Item', 'Rename-Item', 'rm -rf', 'rm -fr',
  String.raw`git(?:\.exe)?\s+worktree\s+(remove|prune|move)`,
  // Flag forms stay inside one command: `[^;&|\s]` stops a match at the next ; & or |.
  String.raw`git\s+branch\s+([^;&|\s]+\s+)*(-[a-zA-Z]*[dD][a-zA-Z]*|--delete)(\s|$)`,
  String.raw`git\s+clean`, String.raw`git\s+reset\s+--hard`, String.raw`git\s+checkout\s+--`, String.raw`git\s+checkout\s+(?:\S+\s+)*(?:\.|:/)(\s|$)`,
  String.raw`git\s+restore`, String.raw`git\s+push\s[^;&|]*--delete`, String.raw`git\s+push([^;&|]*)?\s-d(\s|$)`,
  String.raw`git\s+push\s[^;&|]*\s:\S`, String.raw`git\s+update-ref\s+-d`,
  String.raw`find\s[^;&|]*-delete`, String.raw`find\s[^;&|]*-exec\s+rm`, String.raw`truncate\s+-s\s*0`,
  // Codex apply_patch deletes and renames files with these header lines.
  String.raw`^\s*\*\*\*\s+(Delete File|Move to):`,
  // `git apply` diffs say the same thing in git's own words.
  String.raw`^\s*deleted file mode\s`, String.raw`^\s*rename (from|to)\s`, String.raw`^\s*\+\+\+\s+\/dev\/null(?:\s|$)`,
  String.raw`(^|\s)mv\s`,
  String.raw`\[(System\.)?IO\.(Directory|File)\]::(Delete|Move)`, String.raw`robocopy[^;&|]*/(mir|purge|mov|move)(\s|$)`,
  'rimraf', 'rmtree', 'rmSync', 'rmdirSync', 'unlinkSync', 'renameSync',
  String.raw`os\.remove(?:dirs)?\s*\(`,
  String.raw`\.unlink\s*\(`, String.raw`\.rmdir\s*\(`,
  String.raw`\bfs\.(?:promises\.)?(?:rm|rmdir|unlink|rename)\s*\(`,
  String.raw`\bpromises\.(?:rm|rmdir|unlink|rename)\s*\(`,
  String.raw`\bfs(?:\.promises)?\s*\[\s*['"](?:rm|rmSync|rmdir|rmdirSync|unlink|unlinkSync|rename|renameSync)['"]\s*\]\s*\(`,
  String.raw`(?:\b|\.)promises\s*\[\s*['"](?:rm|rmdir|unlink|rename)['"]\s*\]\s*\(`,
].join('|'), 'i');
const STRUCTURED_DESTRUCTIVE = /[Dd]elete|[Rr]emove|[Rr]ename|[Tt]rash|[Mm]ove([^a-zA-Z]|$)|[Uu]nlink|[Ee]rase|[Pp]urge/i;
const GIT_OPTIONS = /git(\.exe)?(\s+(?:(?:-C|-c)\s*|--(?:git-dir|work-tree|namespace|config-env|exec-path)(?:\s+|=))("[^"]*"|'[^']*'|\S+)|\s+(--no-pager|-P|-p|--paginate|--bare|--no-replace-objects|--literal-pathspecs))+\s+/gi;
// Protected roots: anything in them, wherever a command NAMES them (or the tool's own working folder
// is inside them). 17 Nov 2026: the Ward-name, wardquestions, nostalgic-vaughan, pr-2390-fix and
// outstanding-issues entries were dropped. Those paths and branches still exist, but they are git
// checkouts, git-tracked files or branches, now covered by the structural checks below (whole
// checkout, unpushed branch, uncommitted work) instead of by name. Kept by name: the non-git,
// local-only folders (D:/Ward Flow, D:/Ward-Flow-Mockups, D:/CarePlanHandoff, D:/Archive), every
// Claude project memory folder (was only D--Repos-Database), BasicMemory and the rule master.
const PROTECTED = new RegExp([
  String.raw`${L}joshs[/\\]+Backups${R}`,
  // Windows, drive-relative, admin-share, Git Bash and WSL spellings of the D: roots.
  String.raw`${L}(?:D:[/\\]*|D\$[/\\]+|(?:/mnt/d|/d)[/\\]+)(?:secrets|Backups|Archive|Ward[ _-]Flow|Ward-Flow-Mockups|CarePlanHandoff)${R}`,
  String.raw`\.claude[/\\]+projects[/\\]+[^/\\\s"';&|]+[/\\]+memory${R}`,
  `${L}BasicMemory${R}`, String.raw`${L}global-rules\.md`,
].join('|'), 'i');
// Whole folders that are protected only when the command NAMES them as the target, not things inside
// them: ai-rules has local history (deleting the folder loses it) but `git restore core.md` inside it is
// routine. A Claude project folder holds that project's memory and transcripts.
// Checked against each resolved deletion target (not the raw text), so `cd ~/ai-rules && rm x` passes.
const HOME = homedir().replaceAll('\\', '/').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
// Josh, 13 Dec 2026 (batch A): ai-rules protection is the folder itself and its .git folder; files inside stay deletable/movable.
// JOSA-1035: the home-rooted names block on any host. Besides this host's own home they match josh's Windows
// home, a POSIX /home/<user> or /Users/<user> home and /root, so a Linux or WSL run cannot read them as unrelated paths.
const ANY_HOME = String.raw`(?:${HOME}|[A-Za-z]:/Users/joshs|/home/[^/]+|/Users/[^/]+|/root)`;
const TARGET_ONLY = new RegExp(String.raw`^${ANY_HOME}/(?:ai-rules(?:/\.git(?:/.*)?)?|LocalNotes|Backups|\.claude|\.codex)$|/\.claude/projects(?:/[^/]+)?$`, 'i');
const WORKTREE_GIT_MOVE = /git(?:\.exe)?\s+worktree\s+move/i;
// A forcing flag on `git worktree remove`: --force and git's accepted abbreviations (--f, --fo, --for, --forc),
// or a short-flag cluster holding f (-f, -ff, -qf). It must start a word, so a path such as D:/wf-wt/pr-5 is not one.
// The letters before the first f exclude f, so a very long run of f is read once, not once per letter.
const WORKTREE_FORCE_FLAG = String.raw`(?:^|[\s"'])(?:--f(?:o(?:r(?:c(?:e)?)?)?)?|-[A-EG-Za-eg-z]*f[A-Za-z]*)(?=$|[\s"'\\;&|)])`;
// Strict mode (HARDSTOPS_STRICT=1 / HARDSTOPS_NO_AUTOSAVE=1) blocks a worktree move and a forced removal from the plain
// text, wherever it sits (xargs, find -exec, eval, a non-shell tool's arguments), because the command parser that
// decides forced removals in autosave mode does not see through every wrapper (independent review of PR 918).
// So in the default (autosave) mode a removal wrapped in xargs, eval or find -exec is NOT caught.
const WORKTREE_GIT = new RegExp(String.raw`git(?:\.exe)?\s+worktree\s+(?:move|remove(?=[^;&|\n]*${WORKTREE_FORCE_FLAG}))`, 'i');
// A plain (unforced) removal. Git refuses a dirty worktree, so on its own it is not a protected-root delete: the
// protected-root checks skip it (as on main) and the parser still checks ignored files, nested repos and a detached HEAD.
// The scrub stops at a command substitution ($( ), backticks, <( ), >( )), so a delete hidden in one is still checked.
const PLAIN_WORKTREE_REMOVE = new RegExp(String.raw`git(?:\.exe)?\s+worktree\s+remove(?![^;&|\n]*${WORKTREE_FORCE_FLAG})(?:[^;&|\n\`$<>]|\$(?!\()|[<>](?!\())*`, 'gi');
const SHELL_SHAPED = /[Pp]ower[Ss]hell|[Bb]ash|[Ss]hell|[Ee]xec|[Tt]erminal|[Cc]ommand|FileSystem|[Pp]rocess|[Cc]omputer|[Mm]ove_file|[Dd]elete_file|[Dd]elete_directory|[Rr]emove_directory|[Rr]ename_file|[Ww]orktree/;
// These browser/UI tool names are excluded from lexical disk-command inspection to avoid treating
// page text as disk operations. Their actual terminal/execution capabilities need host-specific proof.
const NOT_DISK = /Claude_Browser|claude-in-chrome|Control_Chrome|computer-use/;
// Identify actual quote spans rather than regex-matching across other quote types.
// Only bounded prose/search argument positions are masked. Command substitutions
// were extracted first; pipelines retain their text unless every consumer is the
// narrowly recognized module-qualified PowerShell output selector below.
function stripProse(text, shell) {
  let quote='', start=0, segment=0;
  const spans=[], pipes=[];
  for(let i=0;i<text.length;i++) {
    const c=text[i];
    if((shell==='powershell'&&c==='`')||(shell!=='powershell'&&c==='\\'&&quote!=="'")){i++;continue;}
    if(quote){if(c===quote){spans.push({start,end:i+1,prefix:text.slice(segment,start)});quote='';}continue;}
    if(c==='"'||c==="'"){quote=c;start=i;continue;}
    if(c==='|')pipes.push(i);
    if(/[;&\n]/.test(c))segment=i+1;
  }
  if(pipes.length && !(shell==='powershell' && pipes.every(i=>
    /^\s*Microsoft\.PowerShell\.Utility\\Select-Object\s+-(?:First|Last)\s+\d{1,5}\s*$/i
      .test(text.slice(i+1).split(/[;&\n]/,1)[0]))))return text;
  const edits=spans.filter(({prefix})=>{
    const p=prefix.trimStart();
    return /^(?:echo|printf|Write-Output|Write-Host)(?:\s+-[A-Za-z]+)*\s+$/i.test(p)||
      /^(?:grep|rg|findstr)(?:\s+-(?:[A-Za-z]+|-(?:fixed-strings|line-number|ignore-case|regexp)))*\s+$/i.test(p)||
      /(?:^|\s)(?:-[A-Za-z]*m|--message|-Pattern)\s+$/i.test(p);
  });
  for(const {start,end} of edits.reverse())text=text.slice(0,start)+'PROSE'+text.slice(end);
  return text;
}
// Reversible, version-controlled changes that read like deletions.
const REVERSIBLE = [[/git(?:\.exe)?\s+worktree\s+prune(?![^;&|\n]*(\s-f+\b|--force))[^;&|\n]*/g, 'git WORKTREE-SAFE'], [/git\s+restore\s+--staged/g, 'git UNSTAGE-ONLY'], [/git\s+mv(\s)/g, 'git TRACKED-RENAME$1'], [/\b(npm|pnpm|yarn)\s+(rm|remove|uninstall|un|r)(\s|$)/g, '$1 PACKAGE-REMOVE$3']];
// Anchored to the start of the whole command. The PowerShell form exists because `NAME=1 cmd` is a
// syntax error there, which made the advertised override unusable from the PowerShell tool.
const OVERRIDE = /^\s*(CLAUDE_ALLOW_PROTECTED_DELETE=1\s|\$env:CLAUDE_ALLOW_PROTECTED_DELETE\s*=\s*["']?1["']?\s*;)/;

const WORKTREE_REASON = 'BLOCKED: this command deletes or moves a whole git worktree or repository checkout (or a folder of them), or force-removes a worktree. Worktree removal has destroyed in-use work on this machine twice (2026-08-21), because a sweeping session cannot tell which worktrees other live chats are holding. A worktree can hold unpushed branches or uncommitted work that exists nowhere else. Deleting or moving individual files inside a checkout is allowed; plain `git worktree remove <path>` is allowed (git refuses a dirty worktree).';
const PROTECTED_REASON = 'BLOCKED: this command deletes or moves a protected root: Josh\'s Backups, D:/secrets, D:/Backups, D:/Archive, a Claude memory folder, BasicMemory, the rule master (ai-rules, global-rules.md), or a local-only folder with no git copy (D:/Ward Flow, D:/Ward-Flow-Mockups, D:/CarePlanHandoff). These have no remote copy to restore from.';
const BRANCH_REASON = 'BLOCKED: this deletes a branch whose commits exist on no other branch or remote (or the hook could not confirm that they do). Unpushed commits deleted with the branch are unrecoverable in practice. Push the branch first, or for a remote branch run `git fetch` and make sure its commits are on another branch.';
const DISCARD_REASON = 'BLOCKED: this git command would throw away uncommitted work (git clean with files to remove, reset --hard with local changes, or a whole-folder checkout/restore over modified files), or the hook could not check. Commit, stash or back up the changes first. Restoring a single named file is allowed.';
// Josh, 19 Dec 2026 (guard strip: "remove all the guards and rules you can ... while also ensuring you keep the core
// useful ones"): the worktree, branch-delete and discard-work checks, the guard-file and tripwire asks, the Edge Hub
// offline pause and the production-window switch refusal are off by default. HARDSTOPS_STRICT=1 (the one-step undo)
// turns every one of them back on. ESTOP, protected roots (Backups, ai-rules incl .git, D:/secrets, memory, D:/Archive,
// Ward Flow) and Ward/PsychSift isolation are core and never depend on this switch.
const STRICT = () => process.env.HARDSTOPS_STRICT === '1';
const OVERRIDE_NOTE = ' Ask the user before deleting any of this, and say exactly what would be lost. If they explicitly approve, re-run the command prefixed with CLAUDE_ALLOW_PROTECTED_DELETE=1 (in PowerShell: $env:CLAUDE_ALLOW_PROTECTED_DELETE=1; ) — never by editing or disabling this hook. THE OVERRIDE MUST BE THE VERY FIRST TOKEN OF THE COMMAND: the check is anchored, so a leading "cd ...;" defeats it and the refusal repeats. Use an absolute path instead of cd-ing first. If this is inert test or example text rather than a real deletion, save it in a test file and run that file instead of passing it inline; do not use the override for that.';

const lines = text => text.split(/\r?\n/);
// Bounded lexical inspection only: never evaluate a command. Inspect expansions BEFORE
// removing prose/patch data. Single quotes suppress expansion in shell source; quotes in
// an unquoted Bash heredoc body do not. PowerShell backticks are escapes, not commands.
function substitutions(text, shell, heredoc = false) {
  const found = []; let quote = '';
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if ((shell === 'powershell' && c === '`') || (shell !== 'powershell' && c === '\\')) { i++; continue; }
    if (!heredoc) {
      if (quote === "'") { if (c === "'") quote = ''; continue; }
      if (c === "'" && !quote) { quote = "'"; continue; }
      if (c === '"') { quote = quote === '"' ? '' : '"'; continue; }
    }
    if (c === '`' && shell !== 'powershell') {
      let j = i + 1;
      for (; j < text.length; j++) { if (text[j] === '\\') { j++; continue; } if (text[j] === '`') break; }
      if (j < text.length) { found.push(text.slice(i + 1, j)); i = j; }
    } else if (c === '$' && text[i + 1] === '(') {
      let j = i + 2, level = 1, inner = '';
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
  return found.join('\n');
}
// A patch body is file CONTENT: code that mentions "move" or "delete" is not a deletion. Only the
// `*** ...` header lines (Delete File, Move to, Update File) say what the patch does to files.
// For Codex's apply_patch TOOL the whole input is a patch, so every body line goes. For a shell
// command, only the body of an `apply_patch <<'WORD'` here-document goes (up to its WORD line):
// a bare "*** Begin Patch" line in a shell script is not a patch, and stripping after it would let
// a real deletion hide inside a fake patch.
function stripPatchBodies(text, wholeIsPatch, shell) {
  let terminator = wholeIsPatch ? '\u0000never' : null;
  let expands = false;
  const executable = [];
  let expansionLines = [];
  const flushExpansion = () => {
    if (expansionLines.length) executable.push(substitutions(expansionLines.join('\n'), 'bash', true));
    expansionLines = [];
  };
  const stripped = lines(text).map(line => {
    if (terminator === null) {
      // apply_patch must be the command word that owns the here-document, the line must hold
      // exactly one `<<`, and the WORD is everything up to whitespace or a quote (END-PATCH too).
      const heredoc = line.split('<<').length === 2 && /(^|[;&|(]\s*)apply_patch\s*<<-?\s*(["']?)([^\s'"]+)\2/.exec(line);
      // A recognized shell heredoc keeps the existing exec_command compatibility
      // route even when the host's default shell is unspecified/PowerShell.
      if (heredoc) { terminator = heredoc[3]; expands = !heredoc[2]; }
      executable.push(substitutions(line, shell));
      return line;
    }
    if (!wholeIsPatch && line.trim() === terminator) { flushExpansion(); terminator = null; return line; }
    if (expands) expansionLines.push(line);
    return /^\s*\*\*\*\s/.test(line) ? line : '';
  }).join('\n');
  flushExpansion();
  return { stripped, executable: executable.join('\n') };
}

// Lane Q, 22 Nov 2026: a Bash here-document fed to `cat` or `tee` (printed, or written or appended to a
// file, and not piped on) is file CONTENT, like a patch body: a log note that says "remove" or "move" is not
// a deletion (this was most of the week's false alarms). Its body is set aside only when nothing else in the
// same command could run that content: no shell, interpreter, eval, source, xargs or start word outside the
// bodies. `$(...)` and backticks in an unquoted body are still inspected, because the shell runs those while
// building the text. PowerShell here-strings keep the conservative treatment (owner policy).
const DATA_HEREDOC = /(^|[;&(]\s*)(?:cat|tee)\b[^|<;&]*<<-?\s*(["']?)([A-Za-z_][\w.-]*)\2(?![^|]*\|)/;
const RUNS_CONTENT = /\b(?:bash|sh|zsh|dash|ksh|pwsh|powershell(?:\.exe)?|cmd(?:\.exe)?|node|deno|bun|python[\d.]*|py|perl|ruby|php|source|eval|exec|xargs|iex|Invoke-Expression|Start-Process|Invoke-Item|chmod|wsl|env|nohup|schtasks|crontab|git\s+apply|git\s+am|patch)\b|(?:^|[;&|]\s*)\.\s+\S/i;
function stripDataHeredocs(text, shell) {
  if (shell === 'powershell' || !text.includes('<<')) return { text, executable: '' };
  let terminator = null, expands = false;
  const outside = [], kept = [], expansion = [];
  for (const line of lines(text)) {
    if (terminator === null) {
      const m = line.split('<<').length === 2 && DATA_HEREDOC.exec(line);
      if (m) { terminator = m[3]; expands = !m[2]; }
      outside.push(line); kept.push(line);
      continue;
    }
    if (line.trim() === terminator) { terminator = null; outside.push(line); kept.push(line); continue; }
    if (expands) expansion.push(line);
    kept.push('');
  }
  // An unterminated body, or a command that could run what it writes, keeps full inspection.
  if (terminator !== null || RUNS_CONTENT.test(outside.join('\n'))) return { text, executable: '' };
  return { text: kept.join('\n'), executable: expansion.length ? substitutions(expansion.join('\n'), 'bash', true) : '' };
}

// Share the established patch-body treatment; do not infer PowerShell here-string dataflow.
// A body can be captured, wrapped or piped into execution later in the same request.
// 22 Nov 2026 (lane B, after an independent review): the here-document shortcut above is OFF. A `<<` inside a
// comment or quotes, or a body run through process substitution, hid a real Backups delete from inspection.
// Kept for a stricter rewrite; set HEREDOC_DATA = true only with the reviewer's bypass cases as tests.
const HEREDOC_DATA = false;
export function prepareCommandForInspection(text, wholeIsPatch, shell) {
  if (wholeIsPatch || !HEREDOC_DATA) return stripPatchBodies(text, wholeIsPatch, shell);
  const data = stripDataHeredocs(text, shell);
  const prepared = stripPatchBodies(data.text, wholeIsPatch, shell);
  return { stripped: prepared.stripped, executable: [prepared.executable, data.executable].filter(Boolean).join('\n') };
}

const EXECUTION_TOOL = /^(?:Bash|PowerShell|run_command|run_terminal_command|exec_command|functions\.exec_command|mcp__Windows-MCP__PowerShell|mcp__Windows-MCP__Shell|mcp__(?:plugin_desktop-commander_desktop-commander|desktop-commander|desktop_commander|Desktop_Commander)__start_process|mcp__[aA][gG][eE][nN][tT][vV][aA][uU][lL][tT]__[rR][uU][nN])$/;
const MALFORMED_EXECUTION_TOOL = /"(?:tool_name|toolName)"\s*:\s*"(?:Bash|PowerShell|run_command|run_terminal_command|exec_command|functions\.exec_command|mcp__Windows-MCP__PowerShell|mcp__Windows-MCP__Shell|mcp__(?:plugin_desktop-commander_desktop-commander|desktop-commander|desktop_commander|Desktop_Commander)__start_process|mcp__[aA][gG][eE][nN][tT][vV][aA][uU][lL][tT]__[rR][uU][nN])"(?:\s*[,}]|\s*$)/;
// The agentvault connector's run tool executes its `command` string in the `shell` it names (agentvault/agentvault-mcp.mjs),
// so every guard inspects it exactly like a shell call. Any letter case counts (that only adds checks);
// mcp__agentvault_x__run is a different server and gets no special treatment.
export const AGENTVAULT_RUN_TOOL = /^mcp__agentvault__run$/i;
// Desktop Commander's interactive endpoint carries process text in its own field.
export const DESKTOP_PROCESS_INPUT = /^mcp__(?:plugin_desktop-commander_desktop-commander|desktop-commander|desktop_commander|Desktop_Commander)__interact_with_process$/;
export const MAX_EXECUTABLE_CHARS = 64_000;
const ENVELOPE_REASON = 'BLOCKED: this execution request cannot be safely inspected. Send a valid hook/tool object with one supported string command, split executable source above 64000 characters into reviewable steps, and use the supported file/patch route for literal content. No command was run and no approval assertion changes this inspection requirement.';

// Preserve the original executable-field compatibility, with one selection for every guard.
// `shell` describes the interpreter; it cannot replace missing executable source.
export function executionCommandInput(input, {processInput = false} = {}) {
  const fields = processInput ? ['input','command','CommandLine','commandLine','script','cmd','code','powershell'] : ['command','CommandLine','commandLine','script','cmd','code','powershell'];
  const values = fields.filter(key => input[key] !== undefined && input[key] !== null).map(key => input[key]);
  return {command:values[0], conflicting:values.some(value => value !== values[0])};
}

export function inspectionShellKind(tool, input) {
  return /powershell/i.test(tool) || /powershell|pwsh/i.test(input.shell || '') ||
    (['exec_command', 'functions.exec_command', 'mcp__Windows-MCP__Shell'].includes(tool) && !input.shell && process.platform === 'win32') ? 'powershell' : 'bash';
}

function executionEnvelopeDecision(payload) {
  const tool = payload?.tool_name ?? payload?.toolName;
  if (typeof tool !== 'string' || !(EXECUTION_TOOL.test(tool) || DESKTOP_PROCESS_INPUT.test(tool))) return null;
  const input = payload.tool_input ?? payload.toolInput;
  if (!input || typeof input !== 'object' || Array.isArray(input)) return ENVELOPE_REASON;
  const {command, conflicting} = executionCommandInput(input, {processInput: DESKTOP_PROCESS_INPUT.test(tool)});
  if (typeof command !== 'string' || !command.trim()) return ENVELOPE_REASON;
  if (conflicting) return ENVELOPE_REASON;
  const shell = inspectionShellKind(tool, input);
  if (command.length <= MAX_EXECUTABLE_CHARS) return null;
  const prepared = prepareCommandForInspection(command, false, shell);
  return prepared.stripped.length + prepared.executable.length > MAX_EXECUTABLE_CHARS ? ENVELOPE_REASON : null;
}
const perLine = (text, fn) => lines(text).map(fn).join('\n');
const anyLine = (text, re) => lines(text).some(line => re.test(line));
const jqText = value => (typeof value === 'string' ? value : JSON.stringify(value));
const present = value => value != null && value !== false;

const ENCODED_CMD_FLAG_RE = /^-(?:e|ec|en|enc|enco|encod|encode|encoded|encodedc|encodedco|encodedcom|encodedcomm|encodedcomma|encodedcomman|encodedcommand)$/i;
const PS_COMMAND_FLAG_RE = /^-(?:c|co|com|comm|comma|comman|command)$/i;
const ENCODED_CMD_REASON = 'BLOCKED: obfuscated or undecodable PowerShell -EncodedCommand cannot be safely inspected. Pass a plain PowerShell command instead.';

/** Fold simple `'a' + 'b'` / `"a" + "b"` string literal concatenations inside inline code or iex bodies. */
export function foldSimpleStringConcat(text) {
  if (typeof text !== 'string' || !text.includes('+')) return text;
  let cur = text;
  for (let pass = 0; pass < 8; pass++) {
    const next = cur.replace(/(['"])((?:\\.|(?!\1)[^\\])*)\1\s*\+\s*(['"])((?:\\.|(?!\3)[^\\])*)\3/g, (_, q1, a, _q3, b) => {
      const joined = a + b;
      if (q1 === "'" && !joined.includes("'")) return `'${joined}'`;
      return `"${joined.replace(/(?<!\\)"/g, '\\"')}"`;
    });
    if (next === cur) break;
    cur = next;
  }
  return cur;
}

/** Extract dynamic execution payloads from PowerShell iex / Invoke-Expression / &('...') calls. */
export function extractIexBodies(text, shell = 'powershell') {
  if (typeof text !== 'string' || !text) return [];
  const hasDynamicExec = /\b(?:iex|Invoke-Expression)\b|(?:^|[;\n|&])\s*[&.]\s*\(/i.test(text);
  if (!hasDynamicExec && shell !== 'powershell') return [];
  if (!hasDynamicExec) return [];
  const folded = foldSimpleStringConcat(text);
  const vars = new Map();
  for (const m of folded.matchAll(/(?:^|[;\r\n"'])\s*\$([A-Za-z_]\w*)\s*=\s*(['"])([\s\S]*?)\2(?=\s*(?:[;\r\n]|$))/g)) {
    vars.set(m[1].toLowerCase(), m[3]);
  }
  const bodies = [];
  for (const m of folded.matchAll(/\b(?:iex|Invoke-Expression)\s+(?:\(\s*)?(['"])([\s\S]*?)\1(?:\s*\))?/gi)) {
    if (m[2].trim()) bodies.push(m[2]);
  }
  for (const m of folded.matchAll(/\b(?:iex|Invoke-Expression)\s+\$([A-Za-z_]\w*)\b/gi)) {
    const v = vars.get(m[1].toLowerCase());
    if (v) bodies.push(v);
  }
  for (const m of folded.matchAll(/(?:^|[;\r\n"'])\s*\(?\s*(['"])([\s\S]*?)\1\s*\)?\s*\|\s*(?:iex|Invoke-Expression)\b/gi)) {
    if (m[2].trim()) bodies.push(m[2]);
  }
  for (const m of folded.matchAll(/(?:^|[;\r\n|&"'])\s*[&.]\s*\(\s*(['"])([^'"\r\n]+)\1\s*\)([^\r\n;|&"]*)/g)) {
    const stmt = `${m[2]}${m[3] || ''}`.trim();
    if (stmt) bodies.push(stmt);
  }
  for (const m of folded.matchAll(/(?:^|[;\r\n|&"'])\s*[&.]\s*\$([A-Za-z_]\w*)\b([^\r\n;|&"]*)/g)) {
    const v = vars.get(m[1].toLowerCase());
    if (v) bodies.push(`${v}${m[2] || ''}`.trim());
  }
  return [...new Set(bodies)];
}

/** Extract folded inline-code bodies from `node -e`, `python -c`, `powershell -Command`, etc. */
function extractInlineCodeBodies(text, shell) {
  if (typeof text !== 'string' || !text.includes('+')) return [];
  const bodies = [];
  for (const tokens of segments(text, shell)) {
    const at = programOf(tokens);
    if (!at || !INLINE_CODE_RUNNERS.has(at.program)) continue;
    for (let k = 0; k < at.args.length; k++) {
      if (!/^-(?:e|c|command)$/i.test(at.args[k])) continue;
      const code = at.args[k + 1];
      if (typeof code === 'string' && code.includes('+')) {
        const folded = foldSimpleStringConcat(code);
        if (folded !== code) bodies.push(folded);
      }
      k++;
    }
  }
  return bodies;
}

/** Join lines ended by a continuation: Bash backslash or PowerShell backtick. Comments, single quotes and PowerShell
 *  here-strings do not continue; a mark that ends a comment is dropped. Callers check the result AS WELL AS the unjoined
 *  text, never instead of it, so a joined line can add a refusal but never hide one. */
export function foldLineContinuations(text, shell = 'bash') {
  if (typeof text !== 'string') return text;
  const ps = shell === 'powershell', mark = ps ? '`' : '\\';
  let res = text;
  if (text.includes(`${mark}\n`) || text.includes(`${mark}\r\n`)) {
    res = '';
    let quote = '', wordStart = true;
    const copyTo = (from, end) => { res += text.slice(from, end < 0 ? text.length : end); return (end < 0 ? text.length : end) - 1; };
    for (let i = 0; i < text.length; i++) {
      const c = text[i], single = c === "'" || (ps && /[\u2018-\u201b]/.test(c)), double = c === '"' || (ps && /[\u201c-\u201e]/.test(c));
      if (quote === "'") { if (single) quote = ''; res += c; continue; }
      if (c === mark) {
        const skip = text[i + 1] === '\n' ? 1 : text[i + 1] === '\r' && text[i + 2] === '\n' ? 2 : 0;
        if (!skip) { res += c + (text[i + 1] ?? ''); wordStart = false; }
        i += skip || 1;
        continue;
      }
      if (quote) { if (double) quote = ''; res += c; continue; }
      if (ps && c === '@' && /^@['"][ \t]*\r?\n/.test(text.slice(i, i + 200))) {
        const close = text.indexOf(`\n${text[i + 1]}@`, i + 2);
        i = copyTo(i, close < 0 ? -1 : close + 3); wordStart = false; continue;
      }
      if (ps && c === '<' && text[i + 1] === '#') {
        const close = text.indexOf('#>', i + 2);
        i = copyTo(i, close < 0 ? -1 : close + 2); wordStart = true; continue;
      }
      if (c === '#' && wordStart) {
        // The mark that ends a comment is dropped too, so no later reader takes the next line for part of the comment.
        const end = text.indexOf('\n', i), stop = end < 0 ? text.length : end;
        res += text.slice(i, stop).replace(ps ? /[`\r]+$/ : /[\\\r]+$/, '');
        i = stop - 1; continue;
      }
      if (single || double) { quote = single ? "'" : '"'; res += c; wordStart = false; continue; }
      wordStart = (ps ? /[\s;&|(){},=]/ : /[\s;&|()<>]/).test(c);
      res += c;
    }
  }
  return !ps && /\b(?:powershell|pwsh)(?:\.exe)?\b/i.test(res) ? foldLineContinuations(res, 'powershell') : res;
}

/** Normalize cmd `^`, PowerShell backticks, Bash unquoted `\`, and in-word empty quotes. */
export function deobfuscateShell(text, shell = 'bash') {
  if (typeof text !== 'string' || !text) return text;
  let out = text;
  const hasCmdWrapper = /\bcmd(?:\.exe)?(?:\s+\/\S+)*\s+\/[ck]\b/i.test(out);
  if (out.includes('^')) {
    let res = '', quote = '';
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (quote === "'") {
        if (c === "'") quote = '';
        res += c;
        continue;
      }
      if (c === "'" && !quote) { quote = "'"; res += c; continue; }
      if (c === '"') { quote = quote === '"' ? '' : '"'; res += c; continue; }
      if (c === '^' && (!quote || hasCmdWrapper) && (i === 0 || out[i - 1] !== '\\') &&
          i + 1 < out.length && /[A-Za-z0-9_.\-/\\:]/.test(out[i + 1])) {
        continue;
      }
      res += c;
    }
    out = res;
  }
  if (out.includes('`') && (shell === 'powershell' || /\b(?:powershell|pwsh)(?:\.exe)?\b/i.test(out))) {
    // Strip PowerShell backtick escapes outside single quotes.
    let res = '', quote = '';
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (quote === "'") {
        if (c === "'") quote = '';
        res += c;
        continue;
      }
      if (c === "'" && !quote) { quote = "'"; res += c; continue; }
      if (c === '"') { quote = quote === '"' ? '' : '"'; res += c; continue; }
      if (c === '`' && i + 1 < out.length && /[A-Za-z0-9_.\-/\\:]/.test(out[i + 1])) {
        continue;
      }
      res += c;
    }
    out = res;
  }
  // Strip unquoted Bash backslash escapes inside non-Windows-path tokens (e.g. `r\m -r\f`).
  if (shell !== 'powershell' && out.includes('\\')) {
    let res = '', quote = '', tokStart = 0;
    const isWinPathTok = idx => {
      const slice = out.slice(tokStart).split(/[\s;&|()<>]/, 1)[0];
      return /^[A-Za-z]:\\|^\\\\/.test(slice);
    };
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (quote === "'") {
        if (c === "'") quote = '';
        res += c;
        continue;
      }
      if (c === '"') {
        quote = quote === '"' ? '' : '"';
        res += c;
        continue;
      }
      if (c === "'" && !quote) { quote = "'"; res += c; continue; }
      if (!quote && /[\s;&|()<>]/.test(c)) tokStart = i + 1;
      if (!quote && c === '\\' && i + 1 < out.length && /[A-Za-z0-9_.\-/ ]/.test(out[i + 1]) && !isWinPathTok(i)) {
        continue;
      }
      res += c;
    }
    out = res;
  }
  // Collapse in-word empty quotes (`r""m`, `r''m`, `g""it`), leaving standalone `""` / `--flag=""` / PS `''` intact.
  if (out.includes('""') || out.includes("''")) {
    let res = '', quote = '';
    for (let i = 0; i < out.length; i++) {
      const c = out[i];
      if (!quote && (c === '"' || c === "'") && out[i + 1] === c) {
        const prev = i > 0 ? out[i - 1] : '';
        const next = i + 2 < out.length ? out[i + 2] : '';
        if (prev !== '=' && ((prev && /[A-Za-z0-9_.\-/\\]/.test(prev)) || (next && /[A-Za-z0-9_.\-/\\]/.test(next)))) {
          i++;
          continue;
        }
      }
      if (quote) {
        if (shell === 'powershell' && quote === "'" && c === "'" && out[i + 1] === "'") {
          res += "''";
          i++;
          continue;
        }
        if (c === quote) quote = '';
        res += c;
        continue;
      }
      if (c === '"' || c === "'") { quote = c; res += c; continue; }
      res += c;
    }
    out = res;
  }
  return out;
}


function hasEncodedCommandFlag(text) {
  if (typeof text !== 'string' || !text) return false;
  const norm = deobfuscateShell(text, 'powershell');
  return segments(norm, 'powershell').some(tokens => tokens.some(token => ENCODED_CMD_FLAG_RE.test(token)));
}

function decodeUtf16LeBase64(token) {
  if (typeof token !== 'string') return null;
  const raw = token.trim().replace(/^["']|["']$/g, '');
  if (!raw || /[$`%\s]/.test(raw) || !/^[A-Za-z0-9+/]+={0,2}$/.test(raw)) return null;
  const padded = raw.length % 4 === 0 ? raw : raw + '='.repeat(4 - (raw.length % 4));
  let buf;
  try { buf = Buffer.from(padded, 'base64'); } catch { return null; }
  if (!buf || buf.length < 2 || buf.length % 2 !== 0) return null;
  const decoded = buf.toString('utf16le');
  if (!decoded.trim() || decoded.includes('\u0000')) return null;
  // Reject binary garbage (allow printable UTF-16 plus tab/LF/CR).
  if (/[\x00-\x08\x0B\x0C\x0E-\x1F]/.test(decoded)) return null;
  return decoded;
}

/** Extract and base64-decode PowerShell -EncodedCommand / -enc / -ec / -e payloads.
 *  Returns { decoded: string[], undecodable: boolean }. */
export function decodeEncodedCommands(text, shell = 'powershell', depth = 0) {
  const result = { decoded: [], undecodable: false };
  if (typeof text !== 'string' || !text || depth > 2) return result;
  const norm = deobfuscateShell(text, shell);
  if (!/\b(?:powershell|pwsh)(?:\.exe)?\b/i.test(norm)) return result;
  for (const tokens of segments(norm, shell)) {
    const at = programOf(tokens);
    if (!at) continue;
    const { program, args } = at;
    if (READ_ONLY.has(program) || TEXT_WRITERS.has(program)) continue;
    if (program === 'powershell' || program === 'pwsh') {
      for (let k = 0; k < args.length; k++) {
        if (/^-(?:f|fi|fil|file)$/i.test(args[k])) break;
        if (!ENCODED_CMD_FLAG_RE.test(args[k])) continue;
        const payload = args[k + 1];
        const dec = decodeUtf16LeBase64(payload);
        if (!dec) {
          result.undecodable = true;
        } else {
          result.decoded.push(dec);
          if (depth < 2 && /\b(?:powershell|pwsh)(?:\.exe)?\b/i.test(deobfuscateShell(dec, 'powershell'))) {
            const nested = decodeEncodedCommands(dec, 'powershell', depth + 1);
            result.decoded.push(...nested.decoded);
            if (nested.undecodable) result.undecodable = true;
          } else if (depth >= 2 && hasEncodedCommandFlag(dec)) {
            result.undecodable = true;
          }
        }
        k++;
      }
      for (let k = 0; k < args.length; k++) {
        if (/^-(?:f|fi|fil|file)$/i.test(args[k])) break;
        if (!PS_COMMAND_FLAG_RE.test(args[k])) continue;
        const inner = args[k + 1];
        if (typeof inner !== 'string' || !inner) {
          result.undecodable = true;
          continue;
        }
        if (depth < 2) {
          const nested = decodeEncodedCommands(inner, 'powershell', depth + 1);
          result.decoded.push(...nested.decoded);
          if (nested.undecodable) result.undecodable = true;
        } else if (hasEncodedCommandFlag(inner)) {
          result.undecodable = true;
        }
        k++;
      }
    } else if (program === 'cmd' || program === 'bash' || program === 'sh' || program === 'zsh') {
      const idx = args.findIndex(a => ['-c', '/c', '/k'].includes(a.toLowerCase()));
      if (idx >= 0) {
        const inner = decodeEncodedCommands(args.slice(idx + 1).join(' '), program === 'cmd' ? 'powershell' : 'bash', depth + 1);
        result.decoded.push(...inner.decoded);
        if (inner.undecodable) result.undecodable = true;
      }
    }
  }
  return result;
}

// ---- ESTOP & Kill-Switch Self-Release Guard (C6 + Phase A1 ESTOP v2) ---------------------------
const KILL_SWITCH_SELF_RELEASE_RE = /(?:^|\s)-ReleaseKillSwitch(?=$|\s)|(?:^|[\s"'/\\])release-kill-switch(?=$|[\s"'.)])|stop-all-agents(?:\.ps1)?\b[^;&|\n]*\s-Release(?=$|\s)|timed_resume(?:\.py)?\b[^;&|\n]*\s+release(?=$|\s)|(?:^|[\s"'/\\])estop(?:\.mjs)?\b[^;&|\n]*\s+release(?=$|\s)|(?:^|[;&|\s])hermes(?:\.exe)?\s+resume(?=$|\s)|emergency_stop_holds(?:\.py)?\b[^;&|\n]*\brelease-hold\b|(?:^|[\s"'/\\])release-hold(?:\.sh|\.ps1)?(?=$|[\s"'])|\/api\/estop\/(?:go|release)\b|\/api\/kill-switch\/(?:restore|enable)\b|(?:wrangler|cf)\s+kv\b[^;&|\n]*(?:estop:global|config:remote_pc_bridge_enabled)|edge-hub(?:\.ps1)?\b[^;&|\n]*(?:estop-go|estop-release|restore)/i;
// JOSA-979: an agent may pause (any agent can set a stop) but never resume a paused agent or touch the pause files; only Josh clears them.
const AGENT_PAUSE_TAMPER_RE = /agent-pause[\s\S]*resume|resume[\s\S]*agent-pause|agent-pauses|agent-pause\*/i;
const ESTOP_TARGET_FILE_RE = /(?:[/\\]hermes[/\\](?:ESTOP|scripts[/\\]state[/\\](?:(?:stop-all-agents|timed_resume)\.json|estop-edge-cache\.json(?:\.attempt\.json|\.lock)?))|(?:^|[\s"'/\\])(?:(?:stop-all-agents|timed_resume)\.json|estop-edge-cache\.json(?:\.attempt\.json|\.lock)?)(?=$|[\s"';&|)])|(?:^|[\s"'/\\])holds\.json(?=$|[\s"';&|)]))/i;
const ESTOP_FILE_DELETE_RE = /(?:(?:^|[;&|\s])(?:(?:rm|del|erase|remove-item|ri|unlink|mv|move|move-item|mi|ren|rename|rename-item|rni|rmdir|unlinkSync|rmSync|rmdirSync|set-content|sc|out-file|tee|tee-object|truncate|cp|copy|copy-item)\b|(?:\w+\.)*(?:promises\.)?(?:unlink|rmdir|rm|unlinkSync|rmSync|rmdirSync|writeFileSync|writeFile)\s*\(|os\.(?:remove|unlink|rmdir)|(?:pathlib\.)?Path\s*\([^;&|\n)]*\)\s*\.(?:unlink|rmdir|rmtree|write_text|write_bytes)|\[(?:System\.)?IO\.File\]::WriteAll(?:Text|Bytes))|>{1,2}\s*)[^;&|\n]*(?:[/\\]hermes[/\\](?:ESTOP|scripts[/\\]state[/\\](?:(?:stop-all-agents|timed_resume)\.json|estop-edge-cache\.json(?:\.attempt\.json|\.lock)?))|(?:(?:stop-all-agents|timed_resume|holds)\.json|estop-edge-cache\.json(?:\.attempt\.json|\.lock)?))/i;
const ESTOP_PLAIN_EXPIRY_RE = /(?:expires(?:_at)?|auto-resume)[:=\s]+(\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?(?:\s*(?:Z|UTC|GMT|AWST|WST|ACST|ACDT|AEST|AEDT|[+-]\d{2}:?\d{2}))?)/i;

// ---- ESTOP lifetime rules (Phase A1 unified estop.v2) ------------------------------------------
// A stop with no end of its own holds until Josh lifts it, however old it is (Josh, 19 Dec 2026). A timed stop ends at its own time.
// estop.v2 still records hard_max_at because the format requires it, but no reader ends a stop by it.
// Corrupt or tampered stop files ALWAYS fail closed (HARD STOP) with ZERO automatic lapse.
// Offline Edge Hub cache >=5 min stale: ordinary work continues with warning; unattended send/spend/delete pauses.
export const ESTOP_MAX_TIMED_MS = 7 * 24 * 3_600_000; // the longest timed stop scripts/estop.mjs will write
export const ESTOP_REMINDER_MS = 12 * 3_600_000;
export const ESTOP_OFFLINE_PAUSE_MS = 5 * 60_000;
export const ESTOP_RELEASE_COMMAND = 'node scripts/estop.mjs release';
const AWST_OFFSET_MIN = 480; // Josh's zone (UTC+8, no daylight saving); used when a time names no zone.
const TZ_OFFSET_MIN = { Z: 0, UTC: 0, GMT: 0, AWST: 480, WST: 480, ACST: 570, ACDT: 630, AEST: 600, AEDT: 660 };
const MONTHS = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];

export function fmtAwstIso(ms) {
  return new Date(ms + AWST_OFFSET_MIN * 60_000).toISOString().replace(/\.\d{3}Z$/, '+08:00');
}

/** Deterministic SHA-256 digest over the canonical estop.v2 tuple (excludes last_reminded_at). */
export function computeEstopDigest(obj) {
  const tuple = [
    obj.schema_version,
    obj.active,
    obj.mode,
    obj.stop_id,
    obj.reason,
    obj.source,
    obj.set_by,
    obj.created_at,
    obj.expires_at ?? null,
    obj.hard_max_at,
    obj.reminder_interval_hours,
  ];
  return createHash('sha256').update(JSON.stringify(tuple)).digest('hex');
}

/** True when filePath targets a protected ESTOP/state file that agents may never write or edit. */
export function isEstopProtectedPath(filePath) {
  if (typeof filePath !== 'string' || !filePath.trim()) return false;
  const norm = filePath.trim().replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
  if (/(?:^|\/)hermes\/estop$/.test(norm)) return true;
  if (/(?:^|\/)agent-pauses?(?:\/|$)/.test(norm)) return true; // JOSA-979: per-agent pause files
  const base = norm.split('/').pop();
  if (base === 'stop-all-agents.json' || base === 'timed_resume.json' || base === 'estop-edge-cache.json' || base === 'estop-edge-cache.json.attempt.json' || base === 'estop-edge-cache.json.lock' || base === 'holds.json') {
    return true;
  }
  const envHold = String(process.env.EMERGENCY_HOLD_STATE ?? '').trim();
  if (envHold) {
    const envNorm = envHold.replaceAll('\\', '/').replace(/\/+$/, '').toLowerCase();
    const envBase = envNorm.split('/').pop();
    if (norm === envNorm || (envBase && base === envBase)) return true;
  }
  return false;
}

/** Parses ISO-8601 and common AWST/Australian date-times to epoch ms, or null. Zone-less times are AWST. */
export function parseEstopTime(value) {
  if (typeof value === 'number') {
    if (!Number.isFinite(value) || value <= 0) return null;
    if (value > 1e11) return Math.round(value); // epoch milliseconds
    if (value > 1e9) return Math.round(value * 1000); // epoch seconds
    return null;
  }
  if (typeof value !== 'string') return null;
  let s = value.trim();
  if (!s || s.length > 80) return null;
  let offsetMin = AWST_OFFSET_MIN;
  // A numeric offset only counts after a time of day, so "2026-12-03" and "03-12-2026" keep their dashes.
  const tz = (s.includes(':')
    ? /\s*(Z|UTC|GMT|AWST|WST|ACST|ACDT|AEST|AEDT|[+-]\d{2}(?::?\d{2})?)$/i
    : /\s*(Z|UTC|GMT|AWST|WST|ACST|ACDT|AEST|AEDT)$/i).exec(s);
  if (tz) {
    const t = tz[1].toUpperCase();
    if (t in TZ_OFFSET_MIN) offsetMin = TZ_OFFSET_MIN[t];
    else {
      const sign = t[0] === '-' ? -1 : 1;
      const digits = t.slice(1).replace(':', '');
      const hh = Number(digits.slice(0, 2)); const mm = Number(digits.slice(2) || '0');
      if (hh > 14 || mm > 59) return null;
      offsetMin = sign * (hh * 60 + mm);
    }
    s = s.slice(0, tz.index).trim();
  }
  let y; let mo; let d; let rest;
  let m = /^(\d{4})-(\d{1,2})-(\d{1,2})(?:(?:T|\s+)(.*))?$/.exec(s);
  if (m) { y = +m[1]; mo = +m[2]; d = +m[3]; rest = m[4]; } else if ((m = /^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})(?:,?\s+(.*))?$/.exec(s))) {
    d = +m[1]; mo = +m[2]; y = +m[3]; rest = m[4]; // Australian day-first
  } else if ((m = /^(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})(?:,?\s+(?:at\s+)?(.*))?$/i.exec(s))) {
    d = +m[1]; mo = MONTHS.indexOf(m[2].slice(0, 3).toLowerCase()) + 1; y = +m[3]; rest = m[4];
  } else if ((m = /^([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})(?:,?\s+(?:at\s+)?(.*))?$/i.exec(s))) {
    mo = MONTHS.indexOf(m[1].slice(0, 3).toLowerCase()) + 1; d = +m[2]; y = +m[3]; rest = m[4];
  } else return null;
  let hh = 0; let mi = 0; let ss = 0; let ms = 0;
  if (rest !== undefined && rest.trim()) {
    const t = /^(\d{1,2}):(\d{2})(?::(\d{2})(?:[.,](\d{1,9}))?)?\s*(am|pm)?$/i.exec(rest.trim());
    if (!t) return null;
    hh = +t[1]; mi = +t[2]; ss = t[3] ? +t[3] : 0; ms = t[4] ? Math.round(Number(`0.${t[4]}`) * 1000) : 0;
    if (t[5]) {
      if (hh < 1 || hh > 12) return null;
      hh = (hh % 12) + (t[5].toLowerCase() === 'pm' ? 12 : 0);
    }
  }
  if (mo < 1 || mo > 12 || d < 1 || d > 31 || hh > 23 || mi > 59 || ss > 59) return null;
  const utc = Date.UTC(y, mo - 1, d, hh, mi, ss, ms);
  const check = new Date(utc);
  if (check.getUTCDate() !== d || check.getUTCMonth() !== mo - 1) return null; // e.g. 31 Feb
  const out = utc - offsetMin * 60_000;
  return Number.isFinite(out) ? out : null;
}

/** true/false for booleans and the usual strings and numbers; undefined when absent or unrecognised. */
export function normalizeActive(v) {
  if (typeof v === 'boolean') return v;
  if (typeof v === 'number') return v === 1 ? true : v === 0 ? false : undefined;
  if (typeof v === 'string') {
    const s = v.trim().toLowerCase();
    if (['true', 'yes', 'y', '1', 'on', 'active'].includes(s)) return true;
    if (['false', 'no', 'n', '0', 'off', 'inactive', 'released', 'expired'].includes(s)) return false;
  }
  return undefined;
}

/** Reads a stop file's text. kind: empty | json | text | corrupt. Never throws. */
export function parseEstopContent(text) {
  const t = typeof text === 'string' ? text.replace(/^\uFEFF/, '') : '';
  if (!t.trim()) return { kind: 'empty', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
  let obj;
  try { obj = JSON.parse(t); } catch { obj = undefined; }
  if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
    const hasV2Field = 'schema_version' in obj || 'integrity' in obj || 'hard_max_at' in obj
      || 'stop_id' in obj || 'reminder_interval_hours' in obj || 'mode' in obj;
    if (hasV2Field && obj.schema_version !== 2) {
      return { kind: 'corrupt', corruptReason: 'invalid_schema', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
    }
    if (obj.schema_version === 2) {
      const createdMs = parseEstopTime(obj.created_at);
      const hardMaxMs = parseEstopTime(obj.hard_max_at);
      const hasValidTypes = typeof obj.active === 'boolean' && createdMs !== null && hardMaxMs !== null
        && (obj.expires_at === null || obj.expires_at === undefined || parseEstopTime(obj.expires_at) !== null);
      if (!hasValidTypes) {
        return { kind: 'corrupt', corruptReason: 'invalid_schema', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
      }
      const ig = obj.integrity;
      if (!ig || ig.alg !== 'sha256' || typeof ig.value !== 'string' || !/^[0-9a-f]{64}$/.test(ig.value)) {
        return { kind: 'corrupt', corruptReason: 'invalid_schema', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
      }
      if (ig.value !== computeEstopDigest(obj)) {
        return { kind: 'corrupt', corruptReason: 'integrity_mismatch', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
      }
      const expiryMs = obj.expires_at != null ? parseEstopTime(obj.expires_at) : null;
      return {
        kind: 'json',
        schemaVersion: 2,
        mode: obj.mode ?? 'until_cleared',
        active: obj.active,
        createdMs,
        expiryMs,
        hardMaxMs,
        reason: typeof obj.reason === 'string' ? obj.reason.slice(0, 120) : null,
      };
    }
    const rawExpiry = obj.expires_at ?? obj.expiresAt;
    return {
      kind: 'json',
      schemaVersion: 1,
      active: normalizeActive(obj.active),
      createdMs: parseEstopTime(obj.created_at),
      expiryMs: parseEstopTime(rawExpiry),
      hardMaxMs: parseEstopTime(obj.hard_max_at),
      reason: typeof obj.reason === 'string' ? obj.reason.slice(0, 120) : null,
    };
  }
  if (/^\s*[{[]/.test(t)) return { kind: 'corrupt', corruptReason: 'invalid_json', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null }; // torn or invalid JSON
  const m = ESTOP_PLAIN_EXPIRY_RE.exec(t);
  return { kind: 'text', active: undefined, expiryMs: m ? parseEstopTime(m[1]) : null, hardMaxMs: null, createdMs: null, reason: t.trim().slice(0, 120) || null };
}

function defaultEstopPath() {
  if (process.env.HERMES_ESTOP_PATH) return process.env.HERMES_ESTOP_PATH;
  const localAppData = process.env.LOCALAPPDATA || path.join(homedir(), 'AppData', 'Local');
  return path.join(localAppData, 'hermes', 'ESTOP');
}

export function estopStateCandidates({ estopPath, stateDir } = {}) {
  const target = estopPath ?? defaultEstopPath();
  const baseDir = path.dirname(target);
  const sDir = stateDir ?? path.join(baseDir, 'scripts', 'state');
  return {
    target,
    edgeCache: path.join(sDir, 'estop-edge-cache.json'),
    state: [path.join(sDir, 'stop-all-agents.json'), path.join(baseDir, 'stop-all-agents.json')],
    all: [
      path.join(sDir, 'stop-all-agents.json'), path.join(sDir, 'timed_resume.json'),
      path.join(baseDir, 'stop-all-agents.json'), path.join(baseDir, 'timed_resume.json'),
    ],
  };
}

const fmtAwst = ms => new Date(ms + AWST_OFFSET_MIN * 60_000).toISOString().replace('T', ' ').slice(0, 16) + ' AWST';

function blockedMessage(label, reason, expiryMs) {
  const suffix = reason ? ` (${reason})` : '';
  const end = expiryMs === null ? '' : `, or until ${fmtAwst(expiryMs)}`;
  return `BLOCKED: Global emergency stop (${label}) is active${suffix}. All agent tool calls are paused until Josh releases the hold (${ESTOP_RELEASE_COMMAND}, /go in Telegram, or stop-all-agents.ps1 -Release)${end}.`;
}

/** Classifies a tool payload for the offline >=5 min Edge Hub ESTOP policy. */
export function classifyToolRisk(rawOrPayload) {
  let payload = rawOrPayload;
  if (typeof rawOrPayload === 'string') {
    try { payload = JSON.parse(rawOrPayload); } catch { payload = null; }
  }
  const toolName = String(payload?.tool_name ?? payload?.toolName ?? payload?.toolCall?.name ?? '');
  const { command } = commandFromPayload(rawOrPayload);
  const isUnattended = process.env.HERMES_HEADLESS_NO_ASK === '1'
    || process.env.OPENCLAW_UNATTENDED === '1'
    || Boolean(process.env.PAPERCLIP_RUN_ID)
    || Boolean(process.env.PAPERCLIP_WORKER_LEASE_ID)
    || Boolean(payload?.extra && typeof payload.extra === 'object' && payload.extra.kanban_task_id);
  let actionClass = 'ordinary';
  if (/(?:send[_-]?(?:mail|email|message|sms|telegram)|messages_send|outlook.*send|gmail.*send|slack.*post|webhook)/i.test(toolName)
      || /\b(?:sendmail|send-mailmessage|gmail.*send|telegram.*send|curl\b[^;&|\n]*api\.telegram\.org)/i.test(command)) {
    actionClass = 'send';
  } else if (/(?:browser[_-]?use|billing|stripe|cloud[_-]?run|colab)/i.test(toolName)
      || /\b(?:bu-session|colab\s+run|gcloud\s+run\s+jobs\s+execute|gcloud\s+billing)/i.test(command)) {
    actionClass = 'spend';
  } else if (STRUCTURED_DESTRUCTIVE.test(toolName)
      || (command && (anyLine(command, DESTRUCTIVE) || (STRICT() && /\b(?:git\s+push|cf\s+deploy|wrangler\s+deploy|railway\s+up)\b/i.test(command))))) {
    // 19 Dec 2026 guard strip: git push, cf/wrangler deploy and railway up count as "delete" only under HARDSTOPS_STRICT=1.
    actionClass = 'delete';
  }
  return { actionClass, isUnattended };
}

/**
 * Reads the PC's copy of the hub stop (estop-edge-cache.json, written by scripts/estop_hub_mirror.py). Returns the parsed copy, or
 * undefined when there is no file. Throws on anything the writer would not produce, so odd content blocks in every reader.
 * The same function is in hardstops.mjs, and hardstops.py has the same rules: change all three together.
 */
const ESTOP_FRESHNESS_MS = 5 * 60_000;
const ESTOP_FRESHNESS_REASON = 'BLOCKED: Edge Hub ESTOP freshness unverified (new effects held)';
const HUB_RECEIPT_TIME_RE = /^20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/;
function strictClearCacheText(text) {
  try {
    if (text.includes('\\')) return false; // writer clear primitives are unescaped
    const keys = [...text.matchAll(/"([a-z_]+)"\s*:/g)].map(m => m[1]);
    const required = ['last_success_at', 'estop'];
    const permitted = [...required, 'hub_time'];
    if (keys.length < 2 || keys.length > 3 || new Set(keys).size !== keys.length
        || required.some(k => !keys.includes(k)) || keys.some(k => !permitted.includes(k))) return false;
    const clear = JSON.parse(text);
    if (!clear || typeof clear !== 'object' || Array.isArray(clear) || Object.keys(clear).length !== keys.length
        || required.some(k => !Object.hasOwn(clear, k)) || Object.keys(clear).some(k => !permitted.includes(k))
        || clear.estop !== null) return false;
    if (typeof clear.last_success_at !== 'string' || !HUB_RECEIPT_TIME_RE.test(clear.last_success_at)
        || parseEstopTime(clear.last_success_at) === null) return false;
    if (Object.hasOwn(clear, 'hub_time') && (typeof clear.hub_time !== 'string'
        || !clear.hub_time.endsWith('Z') || !HUB_RECEIPT_TIME_RE.test(clear.hub_time)
        || parseEstopTime(clear.hub_time) === null)) return false;
    return true;
  } catch { return false; }
}

function freshMirrorClear(mirrorPath, cache, cacheSha, now) {
  try {
    const last = parseEstopTime(cache.last_success_at);
    if (last === null || now - last < 0 || now - last > ESTOP_FRESHNESS_MS) return false;
    const receiptPath = mirrorPath + '.attempt.json';
    const stat = lstatSync(receiptPath);
    if (!stat.isFile() || stat.size > 2048) return false;
    const bytes = readFileSync(receiptPath);
    if (bytes.length > 2048) return false;
    const text = new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes);
    if (text.includes('\\')) return false; // all legitimate receipt fields are unescaped ASCII
    // Writer schema is flat and primitive; field inventory/count prevents duplicate/escaped-key ambiguity.
    const keys = [...text.matchAll(/"([a-z0-9_]+)"\s*:/g)].map(m => m[1]);
    const required = ['started_at', 'completed_at', 'duration_ms', 'outcome', 'stage', 'error_kind', 'cache_sha256'];
    if (keys.length !== required.length || new Set(keys).size !== required.length || required.some(k => !keys.includes(k))) return false;
    if (!/"duration_ms"\s*:\s*(?:0|[1-9]\d*)\s*[,}]/.test(text)) return false;
    const r = JSON.parse(text);
    if (!r || typeof r !== 'object' || Array.isArray(r) || Object.keys(r).length !== required.length || required.some(k => !Object.hasOwn(r, k))) return false;
    if (r.outcome !== 'success' || r.stage !== 'committed' || r.error_kind !== null) return false;
    if (typeof r.cache_sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(r.cache_sha256) || !cacheSha || r.cache_sha256 !== cacheSha) return false;
    if (![r.started_at, r.completed_at].every(v => typeof v === 'string' && HUB_RECEIPT_TIME_RE.test(v))) return false;
    const begin = parseEstopTime(r.started_at), completed = parseEstopTime(r.completed_at);
    return Number.isInteger(r.duration_ms) && r.duration_ms >= 0 && r.duration_ms <= 45_000
      && begin !== null && completed !== null && begin <= last && last <= completed && completed <= now
      && completed - begin <= 45_000;
  } catch { return false; }
}

function readHubCopy(file, evidence) {
  let stat;
  try {
    stat = lstatSync(file); // a dangling link counts as present, and so as unreadable
  } catch (err) {
    if (err?.code === 'ENOENT') return undefined;
    throw err;
  }
  if (!stat.isFile() || stat.size > 8192) throw new Error('hub copy must be a bounded regular file');
  const bytes = readFileSync(file);
  if (evidence) evidence.cache_sha256 = createHash('sha256').update(bytes).digest('hex');
  if (bytes.length > 8192) throw new Error('hub copy too large');
  const text = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
  if (evidence) evidence.strictClearValid = strictClearCacheText(text);
  if (text.includes('[') || text.split('{').length > 4 || /\d{20}/.test(text) || /"\s*:\s*-?\d+[.eE]/.test(text)) throw new Error('hub copy has an unexpected shape');
  const copy = JSON.parse(text);
  if (!copy || typeof copy !== 'object' || !('estop' in copy)) throw new Error('hub copy is incomplete');
  const isTime = value => typeof value === 'string' && /^20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})$/.test(value);
  if (!isTime(copy.last_success_at)) throw new Error('hub copy has no valid time');
  for (const key of ['created_at', 'expires_at', 'hard_max_at']) {
    const value = copy.estop?.[key];
    if (value !== null && value !== undefined && !isTime(value)) throw new Error('hub copy has no valid time');
  }
  return copy;
}

function evaluateEdgeCache({ edgeCachePath, now, isUnattended, actionClass, warn, requireFreshMirroredEstop = false }) {
  const evidence = {};
  let cache;
  try {
    cache = readHubCopy(edgeCachePath, requireFreshMirroredEstop === true ? evidence : undefined);
  } catch (err) {
    return `BLOCKED: Edge Hub ESTOP cache (${path.basename(edgeCachePath)}) is unreadable, corrupt or tampered (fail-closed, ${err?.code || err?.message}).`;
  }
  if (cache === undefined) {
    if (requireFreshMirroredEstop === true) return ESTOP_FRESHNESS_REASON;
    if (process.env.ESTOP_EDGE_REQUIRED === '1') {
      // 19 Dec 2026 guard strip: alert only, unless HARDSTOPS_STRICT=1.
      warn(STRICT()
        ? 'WARNING: Edge Hub ESTOP cache missing while ESTOP_EDGE_REQUIRED=1; ordinary work continues, unattended send/spend/delete is paused.'
        : 'WARNING: Edge Hub ESTOP cache missing while ESTOP_EDGE_REQUIRED=1; work continues (alert only). The local ESTOP is still enforced.');
      if (STRICT() && (isUnattended || ['send', 'spend', 'delete'].includes(actionClass))) {
        return 'BLOCKED: Edge Hub ESTOP unreachable (cache missing); unattended send/spend/delete paused until connectivity returns or Josh overrides.';
      }
    }
    return null;
  }
  if (cache.estop !== null) {
    if (typeof cache.estop !== 'object' || Array.isArray(cache.estop)) {
      return `BLOCKED: Edge Hub ESTOP cache payload is corrupt or tampered (fail-closed, invalid_schema).`;
    }
    if (cache.estop.schema_version !== 2) {
      return `BLOCKED: Edge Hub ESTOP cache payload is corrupt or tampered (fail-closed, invalid_schema_version).`;
    }
    const parsed = parseEstopContent(JSON.stringify(cache.estop));
    if (parsed.kind !== 'json' || parsed.schemaVersion !== 2) {
      return `BLOCKED: Edge Hub ESTOP cache payload is corrupt or tampered (fail-closed, ${parsed.corruptReason || 'corrupt'}).`;
    }
    if (parsed.active === true) {
      // Never expired here, whatever its times say: only a newer answer from the hub replaces an active copy.
      const suffix = parsed.reason ? ` (${parsed.reason})` : '';
      return `BLOCKED: Global emergency stop (Edge Hub ESTOP) is active${suffix}. All agent tool calls are paused until Josh resumes at the hub and this PC reads that answer.`;
    }
  }
  const lastOkMs = parseEstopTime(cache.last_success_at);
  if (lastOkMs === null) {
    return `BLOCKED: Edge Hub ESTOP cache has invalid last_success_at (fail-closed, invalid_schema).`;
  }
  if (requireFreshMirroredEstop === true && (cache.estop !== null || evidence.strictClearValid !== true || !freshMirrorClear(edgeCachePath, cache, evidence.cache_sha256, now))) return ESTOP_FRESHNESS_REASON;
  if (requireFreshMirroredEstop === true) return null;
  const staleMs = now - lastOkMs;
  if (staleMs >= ESTOP_OFFLINE_PAUSE_MS) {
    const mins = Math.max(5, Math.floor(staleMs / 60_000));
    // 19 Dec 2026 guard strip: an offline Edge Hub is an alert only, unless HARDSTOPS_STRICT=1. A cached active ESTOP
    // (above), a corrupt cache and the local ESTOP file still block.
    warn(STRICT()
      ? `WARNING: Edge Hub ESTOP unreachable for ${mins}m; ordinary work continues, unattended send/spend/delete is paused.`
      : `WARNING: Edge Hub ESTOP unreachable for ${mins}m; work continues (alert only). The local ESTOP is still enforced.`);
    if (STRICT() && (isUnattended || ['send', 'spend', 'delete'].includes(actionClass))) {
      return `BLOCKED: Edge Hub ESTOP unreachable for >=5 min (${mins}m); unattended send/spend/delete paused until connectivity returns or Josh overrides.`;
    }
  }
  return null;
}

function activeEstopReason({ estopPath, stateDir, edgeCachePath, now = Date.now(), isUnattended = false, actionClass = 'ordinary', requireFreshMirroredEstop = false, warn = msg => { try { process.stderr.write(`${msg}\n`); } catch {} } } = {}) {
  if (requireFreshMirroredEstop === true && (
    (edgeCachePath == null && estopPath != null && !String(estopPath).trim())
    || (edgeCachePath != null && !String(edgeCachePath).trim())
  )) {
    return ESTOP_FRESHNESS_REASON;
  }
  const { target, state, edgeCache } = estopStateCandidates({ estopPath, stateDir });

  let estopStat = null;
  try {
    estopStat = lstatSync(target);
  } catch (err) {
    if (err?.code !== 'ENOENT') {
      return `BLOCKED: Global emergency stop (ESTOP) status could not be verified (fail-closed). All agent tool calls are paused until Josh inspects the ESTOP path or releases the hold (${ESTOP_RELEASE_COMMAND}).`;
    }
  }

  if (estopStat) {
    let info = { kind: 'empty', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
    try {
      info = parseEstopContent(readFileSync(target, 'utf8'));
    } catch {
      info = { kind: 'corrupt', corruptReason: 'unreadable', active: undefined, expiryMs: null, hardMaxMs: null, createdMs: null, reason: null };
    }
    if (info.kind === 'corrupt') {
      return `BLOCKED: Global emergency stop (ESTOP) is corrupt or tampered (fail-closed, ${info.corruptReason || 'corrupt'}). All agent tool calls are paused indefinitely until Josh inspects or releases the hold (${ESTOP_RELEASE_COMMAND}).`;
    }
    // An ESTOP that says it is not active is released; fall through to the state-file check.
    if (info.active !== false) {
      let expiryMs = info.expiryMs;
      if (expiryMs === null && info.schemaVersion !== 2) {
        // Legacy ESTOP with no usable expiry: check sibling state JSON written at/after ESTOP.
        for (const candidate of estopStateCandidates({ estopPath, stateDir }).all) {
          let st;
          try { st = lstatSync(candidate); } catch { continue; }
          if (st.mtimeMs + 60_000 < estopStat.mtimeMs) continue;
          try {
            const parsed = parseEstopContent(readFileSync(candidate, 'utf8'));
            if (parsed.reason && !info.reason) info.reason = parsed.reason;
            if (parsed.expiryMs !== null) { expiryMs = parsed.expiryMs; break; }
          } catch {}
        }
      }
      if (expiryMs === null || now < expiryMs) return blockedMessage('ESTOP', info.reason, expiryMs);
    }
  }

  // No active ESTOP file: honour an explicit active, unexpired stop-all-agents.json state file.
  for (const candidate of state) {
    try { lstatSync(candidate); } catch (err) {
      if (err?.code === 'ENOENT') continue;
      return `BLOCKED: Global emergency stop state (stop-all-agents.json) could not be verified (fail-closed).`;
    }
    let info;
    try { info = parseEstopContent(readFileSync(candidate, 'utf8')); } catch { info = { kind: 'corrupt', corruptReason: 'unreadable' }; }
    if (info.kind === 'corrupt' || info.kind === 'empty') {
      return `BLOCKED: Global emergency stop state (stop-all-agents.json) is corrupt or tampered (fail-closed, ${info.corruptReason || info.kind}). All agent tool calls are paused indefinitely until Josh inspects or releases it (${ESTOP_RELEASE_COMMAND}).`;
    }
    if (info.active !== true) continue;
    if (info.expiryMs === null || now < info.expiryMs) return blockedMessage('stop-all-agents', info.reason, info.expiryMs);
  }

  // Check synced Edge Hub ESTOP cache (offline 5m policy).
  const cachePath = edgeCachePath ?? edgeCache;
  if (!cachePath && requireFreshMirroredEstop === true) return ESTOP_FRESHNESS_REASON;
  if (cachePath) {
    const edgeDeny = evaluateEdgeCache({ edgeCachePath: cachePath, now, isUnattended, actionClass, warn, requireFreshMirroredEstop });
    if (edgeDeny) return edgeDeny;
  }
  return null;
}

/** Inspects the stop files without enforcing anything; used by scripts/estop.mjs status. */
export function estopStatus(opts = {}) {
  const reason = activeEstopReason({ ...opts, warn: () => {} });
  // `corrupt` is read from the guard's own fixed opening words, before any stop reason text a person typed, so a
  // reason that happens to say "corrupt or tampered" cannot change the result (cubic review, PR 283).
  const corrupt = Boolean(reason) && /^BLOCKED: [\w .-]*(?:\([\w.-]+\))?[\w .-]*?\bis corrupt or tampered \(fail-closed\b/.test(reason);
  return { blocked: Boolean(reason), reason, corrupt };
}

function commandFromPayload(rawOrPayload) {
  let payload = rawOrPayload;
  if (typeof rawOrPayload === 'string') {
    try { payload = JSON.parse(rawOrPayload); } catch { return { command: rawOrPayload, shell: 'bash' }; }
  }
  if (!payload || typeof payload !== 'object') return { command: '', shell: 'bash' };
  const tool = String(payload.tool_name ?? payload.toolName ?? payload.toolCall?.name ?? '');
  const input = payload.tool_input ?? payload.toolInput ?? payload.toolCall?.args ?? payload.args;
  if (!input || typeof input !== 'object' || Array.isArray(input)) return { command: '', shell: 'bash' };
  const command = ['command', 'CommandLine', 'commandLine', 'cmd', 'script', 'code', 'powershell', 'input']
    .map(k => input[k]).find(v => typeof v === 'string') ?? '';
  return { command, shell: inspectionShellKind(tool, input) };
}

function estopFileWriteTarget(rawOrPayload) {
  let payload = rawOrPayload;
  if (typeof rawOrPayload === 'string') {
    try { payload = JSON.parse(rawOrPayload); } catch { return null; }
  }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) return null;
  const tool = String(payload.tool_name ?? payload.toolName ?? payload.toolCall?.name ?? '').replace(/^functions\./, '');
  const suffix = tool.startsWith('mcp__') ? tool.split('__').at(-1) : tool;
  const input = payload.tool_input ?? payload.toolInput ?? payload.toolCall?.args ?? payload.args;
  const cwd = (input && typeof input === 'object' && !Array.isArray(input) ? (input.workdir ?? input.cwd) : null) ?? payload.cwd ?? null;
  const matchesEstop = candidate => {
    if (typeof candidate !== 'string' || !candidate.trim()) return false;
    if (isEstopProtectedPath(candidate)) return true;
    const abs = absolutePath(candidate, cwd);
    return Boolean(abs && isEstopProtectedPath(abs));
  };
  if (/^(?:apply_patch|patch)$/i.test(suffix)) {
    const bodies = typeof input === 'string'
      ? [input]
      : (input && typeof input === 'object' && !Array.isArray(input)
        ? ['command', 'input', 'patch', 'diff', 'patch_text'].map(k => input[k]).filter(v => typeof v === 'string')
        : []);
    for (const body of bodies) {
      for (const m of body.matchAll(/^\s*\*\*\*\s+(?:(?:Add|Update|Delete)\s+File|Move\s+to):\s*(.+?)\s*$/gm)) {
        if (matchesEstop(m[1])) return m[1];
      }
      for (const m of body.matchAll(/^--- (?:[ab]\/)?(\S.*?)(?:\t.*)?\r?\n\+\+\+ (?:[ab]\/)?(\S.*?)(?:\t.*)?$/gm)) {
        for (const v of [m[1], m[2]]) if (v !== '/dev/null' && matchesEstop(v)) return v;
      }
    }
    if (input && typeof input === 'object' && !Array.isArray(input)) {
      for (const key of ['TargetFile', 'target_file', 'Path', 'path', 'file_path', 'filePath', 'notebook_path', 'file']) {
        if (typeof input[key] === 'string' && matchesEstop(input[key])) return input[key];
      }
    }
    return null;
  }
  if (!/^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|create_file|search_replace|hashline_edit|str_replace_editor)$/i.test(suffix)) {
    return null;
  }
  if (!input || typeof input !== 'object' || Array.isArray(input)) return null;
  for (const key of ['TargetFile', 'target_file', 'Path', 'path', 'file_path', 'filePath', 'notebook_path', 'file']) {
    if (typeof input[key] === 'string' && matchesEstop(input[key])) return input[key];
  }
  return null;
}

// What a git statement does, apart from the words it carries (draft for Josh's approval, 31 Dec 2026): a commit message is dropped, and a
// history or code search (`git log --grep`, `git grep`) is empty. Null for anything else, so the whole statement is checked as before: a
// redirect, a variable, an escape, a curly quote, a comment or a here-string (each can end a quote early), an unknown shell, an assignment before git, a
// git option before the verb, or a pager or file the search would run or write.
const GIT_LOOK_VERBS = new Set(['log', 'show', 'diff', 'grep', 'blame', 'shortlog']);
function gitStatementWithoutWords(stmt, shell) {
  if ((shell !== 'bash' && shell !== 'powershell') || /[`$%^\u2018-\u201f]|@['"]|\\["']/.test(stmt)) return null;
  if (/[<>]/.test(stmt.replace(/"[^"]*"|'[^']*'/g, ''))) return null;
  // cmd does not read single quotes as quotes, so nothing in such a message may be able to start a new command.
  if (stmt.includes("'") && /[;&|<>\n]/.test(stmt)) return null;
  const segs = segments(stmt, shell);
  if (segs.length !== 1 || segs[0][0] !== 'git' || segs[0].some(t => t.startsWith('#'))) return null;
  const tokens = segs[0][1] === '-C' && segs[0][2] ? ['git', ...segs[0].slice(3)] : segs[0];
  const verb = tokens[1];
  const args = tokens.slice(2);
  if (GIT_LOOK_VERBS.has(verb)) return args.some(a => /^--?o|^-[A-Za-z]*O|^--(?:ext|textc)/.test(a)) ? null : '';
  if (verb !== 'commit') return null;
  const rest = [];
  for (let i = 0; i < args.length; i++) {
    if (/^(?:-[aqsv]*m|--message)$/.test(args[i])) { i++; continue; }
    if (/^--message=/.test(args[i])) continue;
    rest.push(args[i]);
  }
  return ['git commit', ...rest].join(' ');
}

/** Fail-closed ESTOP + kill-switch self-release check for all agent hooks (C6 + A1). */
export function estopDecision(rawOrPayload, opts = {}) {
  const risk = classifyToolRisk(rawOrPayload);
  const activeDeny = activeEstopReason({
    ...opts,
    actionClass: opts.actionClass ?? risk.actionClass,
    isUnattended: opts.isUnattended ?? risk.isUnattended,
  });
  if (activeDeny) {
    // Josh, 10 Dec 2026: an unreadable or corrupt ESTOP state raises an alert/log entry; clearly read-only checks still run, writes stay blocked.
    estopCorruptAlert(activeDeny, opts.estopAlertPath ?? path.join(path.dirname(estopStateCandidates({ estopPath: opts.estopPath }).target), 'estop-alerts.log'));
    let toolNameForRisk = '';
    try {
      const pl = typeof rawOrPayload === 'string' ? JSON.parse(rawOrPayload) : rawOrPayload;
      toolNameForRisk = String(pl?.tool_name ?? pl?.toolName ?? pl?.toolCall?.name ?? '');
    } catch {}
    const readOnly = estopReadOnlyCall({ toolName: toolNameForRisk, command: commandFromPayload(rawOrPayload).command });
    // Trusted adapter option; a payload read-only assertion does not authorise effects while freshness is unknown.
    if (!readOnly || (opts.requireFreshMirroredEstop === true && opts.authorisedEstopReadOnly !== true)) return activeDeny;
  }
  const estopTarget = estopFileWriteTarget(rawOrPayload);
  if (estopTarget) {
    return `BLOCKED: agents cannot self-release or overwrite ESTOP/state files (${estopTarget}). Only Josh may release an active hold or kill switch.`;
  }
  const { command, shell } = commandFromPayload(rawOrPayload);
  if (!command) return null;
  const norm = deobfuscateShell(command, shell);
  const enc = decodeEncodedCommands(norm, shell);
  const texts = [command, norm, ...enc.decoded];
  const cmdShell = /"shell"\s*:\s*"[^"]*cmd/i.test(typeof rawOrPayload === 'string' ? rawOrPayload : JSON.stringify(rawOrPayload));
  // cubic review, PR 283: also check the command with quotes and backslashes removed (`'prod'.mjs`, `"scripts/pr"od.mjs`),
  // and the commands nested in `$(...)`/backticks, which run even when the outer command is read-only (`echo $(...)`).
  // Split statements and exempt READ_ONLY / TEXT_WRITERS BEFORE quote/backslash stripping so quoted `\|` in `rg` never splits into a pipe.
  for (const text of texts) {
    if (!/release|kill|estop|stop-all-agents|timed_resume|resume|holds\.json|edge-hub|kv|prod|agent-pause|[*?\[][^\s]*\.mjs/i.test(text) && !/agent-pause|resume|holds\.json|stop-all-agents|timed_resume/i.test(text.replace(/["'\\]/g, ''))) continue;
    const textStmts = statements(text, shell);
    for (const whole of textStmts) {
      const stmt = (cmdShell ? null : gitStatementWithoutWords(whole, shell)) ?? whole;
      const hasRedirect = />{1,2}/.test(stmt);
      const segs = segments(stmt, shell).map(programOf).filter(Boolean);
      if (!hasRedirect && segs.length && segs.every(s => READ_ONLY.has(s.program) || TEXT_WRITERS.has(s.program))) continue;
      // Inline shell quotes/backslashes can split a word (agent-'pauses', re'su'me); test the de-quoted form too.
      const unquoted = stmt.replace(/["'\\]/g, '');
      if (KILL_SWITCH_SELF_RELEASE_RE.test(stmt) || ESTOP_FILE_DELETE_RE.test(stmt) || AGENT_PAUSE_TAMPER_RE.test(stmt)
        || ESTOP_FILE_DELETE_RE.test(unquoted) || AGENT_PAUSE_TAMPER_RE.test(unquoted)) {
        return 'BLOCKED: agents cannot self-release a kill switch or emergency stop (-ReleaseKillSwitch, release-kill-switch, stop-all-agents.ps1 -Release, timed_resume release, estop.mjs release, release-hold, /api/estop/go, KV mutations, hermes resume, or modifying/removing ESTOP files). Only Josh may release an active hold or kill switch.';
      }
    }
  }
  return null;
}

// Josh, 10 Dec 2026: while ESTOP is active, clearly read-only checks (status, list, read file, git status/log/diff and the like) are
// allowed so Josh and the agent can still inspect the estate. Anything that writes, deletes, sends, runs code, redirects output, or that
// this check cannot positively classify as read-only stays blocked (fail-closed). Mirrored in protect-ward-flow.mjs and hardstops.py.
const ESTOP_RO_TOOL_RE = /^(?:Read|Glob|Grep|LS|NotebookRead|TodoRead|read_file|read_many_files|list_dir|list_directory|glob|grep_search|find_by_name|view_file|view_file_outline|search_file_content)$/i;
const ESTOP_RO_MCP_RE = /^mcp__[^_].*__(?:get|list|status|describe|whoami)(?:[-_a-z0-9]*)$/i;
const ESTOP_RO_MCP_UNSAFE_RE = /(?:secret|credential|password|token|key|send|delete|remove|write|create|update|exec|run|merge|deploy|push|drop|purge|reset|cancel|release|resume)/i;
const ESTOP_RO_PROGRAMS = new Set(['ls', 'dir', 'cat', 'head', 'tail', 'pwd', 'wc', 'stat', 'grep', 'rg', 'findstr', 'select-string', 'sls', 'get-childitem', 'gci', 'get-content', 'gc', 'type', 'test-path', 'get-item', 'gi', 'tree', 'du', 'which', 'where', 'whoami', 'get-date', 'get-location', 'hostname', 'uname']);
const ESTOP_RO_GIT = new Set(['status', 'log', 'diff', 'show', 'rev-parse', 'rev-list', 'ls-files', 'blame', 'describe', 'shortlog']);
// Look-only searches of mail, tasks and memory, by exact tool name (draft for Josh's approval, 31 Dec 2026). A name not listed stays refused.
const ESTOP_RO_SEARCH_TOOLS = new Set([
  'mcp__josh_mail__mail_search', 'mcp__Josh_Mail_MCP__mail_search', 'mcp__claude_ai_Josh_Mail_MCP__mail_search',
  'mcp__Josh_Personal_MCP__mail_outlook_search', 'mcp__outlook_local__outlook_search', 'mcp__Microsoft_365__outlook_email_search',
  'mcp__Paperclip__paperclip_search_tasks', 'mcp__Paperclip__paperclip_read_task', 'mcp__Todoist__find-tasks', 'mcp__Todoist__find-tasks-by-date',
  'mcp__supermemory__search_memory', 'mcp__Supermemory__search_memory', 'mcp__plugin_supermemory_supermemory__search_memory',
  'mcp__memory__memory_read', 'mcp__memory__memory_search',
]);
export function estopReadOnlyCall({ toolName = '', command = '' } = {}) {
  const tool = String(toolName ?? '');
  const cmd = typeof command === 'string' ? command : '';
  if (!cmd.trim()) {
    if (ESTOP_RO_TOOL_RE.test(tool) || ESTOP_RO_SEARCH_TOOLS.has(tool)) return true;
    return ESTOP_RO_MCP_RE.test(tool) && !ESTOP_RO_MCP_UNSAFE_RE.test(tool);
  }
  if (/[<>`$(){}]|\r/.test(cmd) || cmd.length > 2000) return false;
  // A backslash, a quote or a look-alike dash inside an option ("\--output", "-"-output) would hide it from the checks below.
  if (/(?:^|\s)(?:\\+-|-[^\s=]*[\\"'])|["']-[^"'\s]*["'][^\s;|&]|[\u2010-\u2015\u2018-\u201f]/.test(cmd)) return false;
  const stmts = cmd.split(/&&|\|\||[;|&\n]/).map(s => s.trim()).filter(Boolean);
  if (!stmts.length) return false;
  for (const stmt of stmts) {
    const tokens = stmt.match(/"[^"]*"|'[^']*'|\S+/g)?.map(t => t.replace(/^(["'])([\s\S]*)\1$/, '$2')) ?? [];
    if (!tokens.length || /^\w+=/.test(tokens[0])) return false;
    // The program must be a bare command name: no path, no script/launcher extension (a bare `name.exe` is fine).
    if (/[\\/]/.test(tokens[0]) || /\.(?:ps1|cmd|bat|sh|py|mjs|js)$/i.test(tokens[0])) return false;
    const program = tokens[0].toLowerCase().replace(/\.exe$/, '');
    const args = tokens.slice(1);
    const low = args.map(a => a.toLowerCase());
    if (ESTOP_RO_PROGRAMS.has(program)) {
      if ((program === 'rg' || program === 'grep') && low.some(a => /^--pre\b|^--pre-glob\b/.test(a))) return false;
      continue;
    }
    if (program === 'cd') {
      // Moving to one folder changes nothing by itself; what follows is judged on its own.
      if (args.length !== 1 || /^-./.test(args[0])) return false;
      continue;
    }
    if (program === 'sort') {
      // Order flags only: no file to read or write (-o, --output, Windows /O) and no helper program (--compress-program).
      if (!args.every((a, i) => /^-[bdfgiMnRrsuVz]+$/.test(a) || /^-k\d+[\d.,bdfgiMnRrV]*$/.test(a) || a === '-k'
        || (args[i - 1] === '-k' && /^\d+[\d.,bdfgiMnRrV]*$/.test(a)))) return false;
      continue;
    }
    if (program === 'find') {
      if (low.some(a => /^-(?:delete|exec|execdir|ok|okdir|fprint\w*|fls)$/.test(a))) return false;
      continue;
    }
    if (program === 'git') {
      let i = 0;
      while (low[i] === '--no-pager') i++;
      // Original-case args tell `-C <dir>` (allowed) from `-c <config>` (rejected).
      if (args[i] === '-c' || ['--git-dir', '--work-tree', '--exec-path'].includes(low[i])) return false;
      if (args[i] === '-C') i += 2;
      while (low[i] === '--no-pager') i++;
      const sub = low[i];
      if (low.some(a => /^(?:--output|-o)(?:=|$)|^--ext-diff$|^--textconv$/.test(a))) return false;
      if (ESTOP_RO_GIT.has(sub)) continue;
      if (sub === 'branch' && low.slice(i + 1).every(a => ['-a', '-r', '-v', '-vv', '--list', '--show-current', '--all', '--remotes'].includes(a))) continue;
      if (sub === 'remote' && low.slice(i + 1).every(a => a === '-v')) continue;
      return false;
    }
    if (program === 'hermes') {
      const text = low.join(' ');
      if (/^(?:status|gateway status|cron list|sessions list)$/.test(text)) continue;
      return false;
    }
    if (program === 'node') {
      // Exactly `node scripts/estop.mjs status` (or ./scripts/estop.mjs, or an absolute .../ai-rules/scripts/estop.mjs): no Node option, no extra
      // token, no chaining, no env prefix (rejected above).
      const script = low[0]?.replace(/\\/g, '/') ?? '';
      const scriptOk = /^(?:\.\/)?scripts\/estop\.mjs$/.test(script) || (!/(?:^|\/)\.\.(?:\/|$)/.test(script) && /^(?:[a-z]:)?\/(?:[^/]+\/)*ai-rules\/scripts\/estop\.mjs$/.test(script));
      if (stmts.length === 1 && tokens.length === 3 && low[1] === 'status' && scriptOk) continue;
      return false;
    }
    return false;
  }
  return true;
}
const ESTOP_CORRUPT_RE = /corrupt|unreadable|malformed|invalid_schema|integrity|could not be verified|tamper/i;
/** Best-effort alert for an unreadable or corrupt ESTOP state file: stderr plus a line in an alerts log beside the state (at most one per minute). */
export function estopCorruptAlert(reason, alertPath) {
  if (!ESTOP_CORRUPT_RE.test(String(reason ?? ''))) return false;
  let recent = false;
  try { if (alertPath) recent = Date.now() - statSync(alertPath).mtimeMs < 60_000; } catch {}
  // stderr shares the 60-second gate with the alert-file write.
  if (!recent) try { process.stderr.write(`GUARD-ALERT: ESTOP state file is unreadable or corrupt (${String(reason).slice(0, 160)}). Writes stay blocked; read-only checks are allowed. Josh needs to inspect it.\n`); } catch {}
  try {
    if (alertPath) {
      if (!recent) {
        mkdirSync(path.dirname(alertPath), { recursive: true });
        appendFileSync(alertPath, `${new Date().toISOString()} ESTOP state unreadable/corrupt: ${String(reason).slice(0, 300)}\n`);
      }
    }
  } catch {}
  return true;
}

/** The text the permanent-delete class reads when a command holds here-documents that are only text; null when it holds none. */
function withoutHeredocText(command, shell) {
  if (shell === 'powershell' || !command.includes('<<')) return null;
  const split = splitHeredocs(command, { segments, substitutions });
  if (split.text === command) return null;
  let text = split.expansions ? `${split.text}\n${split.expansions}` : split.text;
  const extra = [deobfuscateShell(text, shell), ...decodeEncodedCommands(text, shell).decoded];
  text = [text, ...extra.filter(t => t !== text)].join('\n');
  text = [text, ...extractIexBodies(text, shell)].join('\n');
  text = [text, ...extractInlineCodeBodies(text, shell)].join('\n');
  const prepared = prepareCommandForInspection(text, false, shell);
  return `${stripProse(perLine(prepared.stripped, line => line.replace(/^\s*#.*$/, '')), shell)}\n${prepared.executable}`;
}

/** The permanent-delete rule for one step found by command-context.mjs. Two script habits are not a permanent delete: an
 *  age-limited backup clean-up, and a test that drops the scratch database it named itself. */
function contextRule(text, shell) {
  if (/^rclone delete\b.*\s--min-age[\s=]/.test(text) || /\bdrop\s+database\s+(?:if\s+exists\s+)?["`]?\$/i.test(text)) return null;
  return permanentDeleteCommandReason(text, shell, { segments, substitutions });
}

/** Returns the denial reason (or { decision, reason } when an override assertion is present and overrideMode !== 'allow'), or null to allow. `raw` is the hook's stdin text. */
export function protectDecision(raw, options = {}) {
  const verdict = decideAsWritten(raw, options);
  if (verdict || typeof raw !== 'string' || !LONG_PATH.test(raw)) return verdict;
  // Windows also accepts a path as \\?\D:\folder. Checked again as D:\folder, so the long form is held to the same rules.
  const short = value => (typeof value === 'string' ? value.replace(LONG_PATH_START, '') : Array.isArray(value) ? value.map(short) : value && typeof value === 'object' ? Object.fromEntries(Object.entries(value).map(([k, v]) => [k, short(v)])) : value);
  try { return decideAsWritten(JSON.stringify(short(JSON.parse(raw))), options); } catch { return verdict; }
}
const LONG_PATH = /[\\/]\?[\\/]+[A-Za-z]:/, LONG_PATH_START = /(?<![\w\\/])[\\/]{2,4}\?[\\/]{1,2}(?=[A-Za-z]:[\\/])/g;

function decideAsWritten(raw, { overrideMode = 'allow' } = {}) {
  if (typeof raw !== 'string' || !raw) return null;
  let payload = null;
  try { payload = JSON.parse(raw); } catch {
    if (MALFORMED_EXECUTION_TOOL.test(raw)) return ENVELOPE_REASON;
  }
  const envelopeDeny = executionEnvelopeDecision(payload);
  if (envelopeDeny) return envelopeDeny;
  // Permanent-delete class, MCP tools: they carry no command line, so no prefix can approve them. A host that can ask
  // asks Josh; any other refuses. A fault here never blocks: the checks below still run.
  const mcpName = String(payload?.tool_name ?? payload?.toolName ?? '');
  if (mcpName.startsWith('mcp__')) {
    let permanent = null;
    try { permanent = permanentDeleteToolReason(mcpName, payload.tool_input ?? payload.toolInput); } catch {}
    if (permanent) return overrideMode === 'ask' ? { decision: 'ask', reason: permanent } : `BLOCKED: ${permanent}`;
  }
  // A line continued with a backslash can split or hide the word too, so it always gets the full check.
  // A script or a relative delete can hide the word this filter looks for, so those only skip the older checks below.
  const noDestructiveWord = !/\\\\(?:\\r)?\\n/.test(raw) && !raw.includes('\\u') && !raw.includes('\\U') && !raw.includes('^') && !raw.includes('`') && !raw.includes('""') && !raw.includes("''") && !/(?:^|[\s;|&("'])[A-Za-z0-9_.-]+\\+[A-Za-z0-9_.-]/i.test(raw) && !/['"]\s*\+\s*['"]/.test(raw) && !/powershell|pwsh/i.test(raw) && !DESTRUCTIVE_STEM.test(raw) && !PERMANENT_STEM.test(raw.replace(/\\[nrtbf]/g, ' '));
  const quick = noDestructiveWord && !mayNeedContext(raw);
  const rawToolName = payload && typeof payload === 'object' && !Array.isArray(payload) ? (payload.tool_name ?? payload.toolName) : undefined;
  const rawToolInput = payload && typeof payload === 'object' && !Array.isArray(payload) ? (payload.tool_input ?? payload.toolInput) : undefined;
  const parsed = present(rawToolName) && rawToolName !== '';
  const toolName = parsed ? jqText(rawToolName).replace(/^functions\.apply_patch$/, 'apply_patch') : '';
  const input = parsed && toolName === 'apply_patch' && typeof rawToolInput === 'string' ? {command:rawToolInput} : parsed && rawToolInput && typeof rawToolInput === 'object' && !Array.isArray(rawToolInput) ? rawToolInput : {};
  // An MCP tool does not run in the session's folder, so the session cwd is not its scope.
  const sessionCwd = parsed && present(payload.cwd) && !toolName.startsWith('mcp__') ? jqText(payload.cwd) : '';
  // The tool's own working folder (Codex exec_command `workdir`, desktop-commander `cwd`) always is.
  const toolCwd = parsed ? [input.workdir, input.cwd].filter(present).map(jqText).join('\n') : '';
  let commandText = '';
  let structured = false;
  if (parsed) {
    // Codex documents the patch under `command`; `input` and `patch` are read too in case a version differs.
    if (EXECUTION_TOOL.test(toolName) || DESKTOP_PROCESS_INPUT.test(toolName)) {
      commandText = executionCommandInput(input, {processInput: DESKTOP_PROCESS_INPUT.test(toolName)}).command;
    }
    else {
      const keys = ['command', 'script', 'cmd', 'code', 'shell', 'powershell', ...(toolName === 'apply_patch' ? ['input', 'patch'] : [])];
      for (const key of keys) {
        if (present(input[key])) { commandText = jqText(input[key]); break; }
      }
    }
    // Windows-MCP `Type` can type into a terminal window, so its text is read as a command line.
    if (!commandText && /^Windows-MCP$/.test(toolName.split('__')[1] ?? '') && toolName.endsWith('__Type') && present(input.text)) commandText = jqText(input.text);
    if (NOT_DISK.test(toolName)) return null;
    if (!commandText) {
      if (!SHELL_SHAPED.test(toolName.split('__').pop())) return null;
      commandText = `${toolName} ${JSON.stringify(rawToolInput === undefined ? null : rawToolInput)}`;
      structured = true;
    }
  }
  if (!commandText) commandText = raw;
  const hasOverride = OVERRIDE.test(commandText);
  if (hasOverride && overrideMode === 'allow') return null;

  const computeReason = () => {
    if (quick && structured) return null;
    let executable = '';
    let shell = 'bash';
    const original = commandText;
    if (!structured) {
      shell = inspectionShellKind(toolName, input);
      const encoded = decodeEncodedCommands(commandText, shell);
      // The shared disk rules read the command exactly as it was sent, and any encoded command inside it.
      if (toolName !== 'apply_patch') {
        let wipe = null;
        const texts = onlyNamesAWipe(original, { bash: toolName === 'Bash' }) ? [] : [original];
        try { for (const text of [...texts, ...encoded.decoded]) wipe ??= diskWipeReason(text); }
        catch { wipe = 'PERMANENT DELETE CHECK: this command is too long to check for a disk wipe. Split it into shorter commands.'; }
        if (wipe) return `BLOCKED: ${wipe}${OVERRIDE_NOTE}`;
        if (texts.length && (shell === 'powershell' || /\b(?:powershell|pwsh)\b/i.test(original))) {
          const helper = deleteAliasHelper(original, shell) ?? encoded.decoded.map(t => deleteAliasHelper(t)).find(Boolean);
          if (helper) return `BLOCKED: ${helper}.${OVERRIDE_NOTE}`;
        }
      }
      if (quick) return null;
      if (encoded.undecodable) return ENCODED_CMD_REASON;
      const deobf = deobfuscateShell(commandText, shell);
      if (deobf !== commandText) commandText = `${commandText}\n${deobf}`;
      if (encoded.decoded.length) commandText = `${commandText}\n${encoded.decoded.join('\n')}`;
      const iexBodies = extractIexBodies(commandText, shell);
      if (iexBodies.length) commandText = `${commandText}\n${iexBodies.join('\n')}`;
      const inlineFolded = extractInlineCodeBodies(commandText, shell);
      if (inlineFolded.length) commandText = `${commandText}\n${inlineFolded.join('\n')}`;
      const prepared = prepareCommandForInspection(commandText, toolName === 'apply_patch', shell);
      commandText = prepared.stripped; executable = prepared.executable;
    }

    // Worktree tools (ExitWorktree, ccd clean_up/discard_kept_worktree) name no path: block the forms
    // that throw away uncommitted work.
    // Kept on 19 Dec 2026 (guard strip): losing unpushed or uncommitted work is an irreversible delete (core 7).
    if (structured && /worktree/i.test(toolName) && /"discard_changes":true|"include_uncommitted":true|discard_kept/i.test(commandText)) {
      // G4: the tool names no path, so the tool's own folder (or the session folder) must hold a fresh save.
      const wt = absolutePath((toolCwd.split('\n')[0] || sessionCwd) ?? '', null);
      if (!(wt && existsSync(wt) && worktreeRemovalSaved(wt))) return needSave(WORKTREE_REASON, wt) + OVERRIDE_NOTE;
    }

    let scan = commandText;
    if (!structured) {
      scan = perLine(scan, line => line.replace(/^\s*#.*$/, ''));
      scan = stripProse(scan, shell);
    }
    // Permanent-delete class, command lines (drives, disks, online resources, Drive and the bin). Same approval path as
    // the protected roots. A fault here never blocks an ordinary command: the older checks below still apply.
    if (!structured) {
      let permanent = null;
      let text = `${scan}\n${executable}`;
      // Here-document bodies that nothing runs (a commit message, a pull request body, a file) are text, so this class
      // reads the command without them. If they cannot be told apart the full text above is read.
      try { text = withoutHeredocText(original, shell) ?? text; } catch {}
      try { permanent = permanentDeleteCommandReason(text, shell, { segments, substitutions }); } catch {}
      if (permanent) return `BLOCKED: ${permanent}${OVERRIDE_NOTE}`;
      // The same rule, for what the text alone does not show: a relative delete in a known folder, and local scripts.
      if (toolName !== 'apply_patch' && parsed && mayNeedContext(original)) {
        let found = null;
        try {
          found = findPermanentWipe(original, { shell, cwd: toolCwd.split('\n')[0] || sessionCwd,
            isPermanentWipe: contextRule, unscannedWipe: unscannedDeleteReason, 
            isScriptWipe: (text, language) => diskWipeReason(text) ?? (language === 'powershell' ? deleteAliasHelper(text) : null) });
        } catch {}
        if (found?.reason) return `BLOCKED: ${found.reason}${found.script ? ` It is inside the script ${found.script}.` : ''}${found.folder ? ` The working folder at that step is ${found.folder}.` : ''}${OVERRIDE_NOTE}`;
      }
    }
    if (noDestructiveWord) return null;
    // These are executable source fragments, so do not pass them through prose stripping.
    scan += '\n' + executable;
    // The structural checks need git's own -C folder, so they read the text before option normalising.
    const scanForStructure = scan;
    scan = perLine(scan, line => line.replace(GIT_OPTIONS, 'git '));
    const gitNormalised = scan;
    for (const [re, to] of REVERSIBLE) {
      if (re.source.includes('restore') && scan.includes('--worktree')) continue;
      scan = perLine(scan, line => line.replace(re, to));
    }
    const base = toolCwd.split('\n')[0] || sessionCwd;
    const hasGitApply = !structured && /\bgit\s+(?:apply|am)\b/i.test(gitNormalised);
    if (hasGitApply) {
      const applyDeny = gitApplyProtectedDecision(scanForStructure, shell, base);
      if (applyDeny) return applyDeny + OVERRIDE_NOTE;
    }
    // A plain removal inside a wrapper the parser below cannot read (xargs, eval, bash -c "...") is still matched as text
    // (only a folder with its own .git counts, so /dev/null is not taken for one):
    // a clean DETACHED worktree can be the only reference to unpushed commits (Codex review of PR 721).
    if (!structured && autosaveEnabled()) {
      for (const m of scanForStructure.matchAll(/\bgit\s+((?:-C\s+\S+\s+)?)worktree\s+remove\b([^;&|\n]*)/gi)) {
        if (/(?:^|\s)(?:-f+|--force)\b/.test(m[2])) continue; // forced removal goes through gitDecision, which also reads inside these wrappers
        const cDir = (m[1].match(/-C\s+(\S+)/)?.[1] ?? '').replace(/^["']|["']$/g, '');
        const dir = cDir ? absolutePath(cDir, base) : base;
        for (const word of m[2].trim().split(/\s+/)) {
          const target = word && !word.startsWith('-') ? absolutePath(word.replace(/^["']+|["']+$/g, ''), dir) : null;
          if (!target || !existsSync(`${target}/.git`)) continue;
          const atRisk = worktreeIgnoredContentAtRisk(target);
          if (atRisk) return `BLOCKED: removing this worktree may discard local-only ignored files or a nested repository. ${atRisk}${OVERRIDE_NOTE}`;
          if (detachedHeadAtRisk(target)) return needSave(WORKTREE_REASON, target) + OVERRIDE_NOTE;
        }
      }
    }
    const destructiveIn = text => anyLine(text, DESTRUCTIVE) || (structured && anyLine(text, STRUCTURED_DESTRUCTIVE)) || (INLINE_INPUT_READ.test(text) && INLINE_RECURSIVE_DELETE.test(text));
    if (!destructiveIn(scan)) return null;

    // G4: in autosave mode `git worktree remove --force` is decided by gitDecision (fresh save needed); `move` and
    // strict mode keep the plain-text block.
    if (anyLine(gitNormalised, autosaveEnabled() ? WORKTREE_GIT_MOVE : WORKTREE_GIT)) return WORKTREE_REASON + OVERRIDE_NOTE;
    // Nothing destructive but plain worktree removals: a non-shell tool is allowed as on main (the parser cannot read it);
    // a command line skips the protected-root checks and goes to the parser's ignored-file and detached-HEAD checks.
    const onlyPlainWorktreeRemoval = !destructiveIn(perLine(scan, line => line.replace(PLAIN_WORKTREE_REMOVE, 'git WORKTREE-SAFE')));
    if (onlyPlainWorktreeRemoval && structured) return null;
    // Protected roots count when the command names them or the tool's own folder is inside them.
    // The session folder alone never makes a command protected (17 Nov 2026).
    const archiveSource = !structured ? literalArchiveSource(commandText, shell) : null;
    // 21 Nov 2026 (lane B, stage 1.7): a protected name counts only inside the same statement as the
    // deleting or moving word. Before this, a search of Backups and an unrelated `Remove-Item` elsewhere in
    // the command were blocked together. Structured tools and the tool's own folder keep the whole-text rule.
    if (!onlyPlainWorktreeRemoval) {
      if (toolCwd && anyLine(toolCwd, PROTECTED)) return PROTECTED_REASON + OVERRIDE_NOTE;
      if (structured || archiveSource !== null) {
        const named = [archiveSource ?? commandText, archiveSource ?? gitNormalised].join('\n');
        if (anyLine(named, PROTECTED)) return PROTECTED_REASON + OVERRIDE_NOTE;
      } else if (namedProtectedDecision(scanForStructure, shell, base)) {
        return PROTECTED_REASON + OVERRIDE_NOTE;
      }
    }
    // Relative paths resolve against the tool's folder, else the session folder.
    if (structured) {
      for (const value of stringValues(rawToolInput)) {
        const deny = targetDecision(value, base);
        if (deny) return deny + OVERRIDE_NOTE;
      }
      return null;
    }
    // Only this proven one-command archive drops its new destination from deletion targets.
    // Source/checkouts still go through the same structural checks; other guards see the original.
    const deny = archiveSource === null
      ? structuralDecision(scanForStructure, base, shell, 0)
      : targetDecision(archiveSource, base);
    return deny ? deny + OVERRIDE_NOTE : null;
  };

  const written = commandText;
  let reason = computeReason();
  if (!reason && !structured && toolName !== 'apply_patch') {
    const joined = foldLineContinuations(written, inspectionShellKind(toolName, input));
    if (joined !== written) { commandText = joined; reason = computeReason(); }
  }
  if (!reason) return null;
  if (hasOverride) {
    return { decision: overrideMode === 'ask' ? 'ask' : 'deny', reason };
  }
  return reason;
}

// ---- Statement-level protected-root check (21 Nov 2026, lane B) ----------------------------------
// A statement ends at ; & | or a newline outside quotes. Parentheses and braces do NOT end it, so
// `Remove-Item -Path (Join-Path C:/Users/joshs/Backups x)` is still one statement and still blocked.
// A PowerShell here-string (@'...'@ / @"..."@) stays inside its statement; triple-quoted Python/JS blocks split on
// newlines, so reading/copying into Backups never merges with an unrelated temp-file cleanup on a later line.
function splitStatements(text, shell, splitPipes = true) {
  const out = []; let cur = '', quote = '', triple = '', parenDepth = 0;
  const flush = () => { if (cur.trim()) out.push(cur); cur = ''; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    // A PowerShell here-string is data inside the statement that contains it: its body stays attached to that
    // statement (`Remove-Item -Recurse -Path @'<newline>D:/Backups/x<newline>'@` and `$p = @'...'@; Remove-Item $p`
    // must still see the path). The statement ends at the next ; & | or newline after the closing `'@`.
    if (shell === 'powershell' && !quote && !triple && c === '@' && (text[i + 1] === "'" || text[i + 1] === '"') &&
        (text[i + 2] === '\n' || (text[i + 2] === '\r' && text[i + 3] === '\n'))) {
      const closeAt = text.indexOf('\n' + text[i + 1] + '@', i + 2);
      if (closeAt < 0) { cur += text.slice(i); break; }   // unterminated: keep the rest in this statement (fail closed)
      cur += text.slice(i, closeAt + 3); i = closeAt + 2; continue;
    }
    if (triple) {
      if (c === '\n') {
        if (parenDepth === 0) { flush(); continue; }
        cur += c; continue;
      }
      if (text.startsWith(triple, i)) { cur += triple; triple = ''; parenDepth = 0; i += 2; continue; }
      if (c === '(') parenDepth++;
      else if (c === ')' && parenDepth > 0) parenDepth--;
      cur += c; continue;
    }
    if ((shell === 'powershell' && c === '`') || (shell !== 'powershell' && c === '\\' && quote !== "'")) { cur += c + (text[i + 1] ?? ''); i++; continue; }
    if (quote) { if (c === quote) quote = ''; cur += c; continue; }
    if (text.startsWith('"""', i) || text.startsWith("'''", i)) { triple = text.slice(i, i + 3); cur += triple; i += 2; continue; }
    if (c === '"' || c === "'") { quote = c; cur += c; continue; }
    // A newline inside an open unquoted parenthesis belongs to one multiline call (`Remove-Item -Recurse (\n  Join-Path
    // 'D:/Backups' 'x'\n)`), so it must not split the statement and hide the protected path from the verb (3 Dec 2026).
    if (c === '(') parenDepth++;
    else if (c === ')' && parenDepth > 0) parenDepth--;
    if (c === '\n' && parenDepth > 0) { cur += c; continue; }
    if (splitPipes ? /[;&|\n]/.test(c) : /[;&\n]/.test(c)) { flush(); continue; }
    cur += c;
  }
  flush();
  return out;
}
function statements(text, shell) {
  return splitStatements(text, shell, true);
}
// Programs that only read or search. A delete or move word in their arguments is a pattern or a file
// name, not an action (`Select-String -Path C:/Users/joshs/Backups/x -Pattern rm`).
const READ_ONLY = new Set(['grep', 'rg', 'findstr', 'select-string', 'sls', 'get-childitem', 'gci', 'ls', 'dir', 'cat',
  'get-content', 'gc', 'type', 'test-path', 'where-object', 'where', '?', 'select-object', 'select', 'measure-object',
  'head', 'tail', 'wc', 'echo', 'write-output', 'write-host', 'get-item', 'gi', 'resolve-path', 'get-filehash',
  'format-table', 'ft', 'format-list', 'fl', 'out-string', 'tree', 'stat', 'less', 'more', 'du', 'join-path',
  'split-path', 'get-date', 'out-null', 'compare-object', 'sha256sum', 'md5sum', 'printf']);
// Programs that only write text into a file or the console (22 Nov 2026, lane B): a delete or move word inside
// their text is data ("lane F can move the token" in a log line). They cannot delete or move anything themselves.
const TEXT_WRITERS = new Set(['add-content', 'ac', 'set-content', 'out-file', 'write-output', 'write-host', 'echo', 'printf', 'tee-object']);
const MOVERS = new Set(['mv', 'move', 'move-item', 'mi', 'ren', 'rename', 'rename-item', 'rni']);
// Content stays inside these roots when a move starts and ends in the same one.
const MOVE_ROOTS = () => [`${homedir().replaceAll('\\', '/')}/Backups`, 'D:/Backups', 'D:/secrets', 'D:/Archive'];
function programOf(tokens) {
  let i = 0;
  while (i < tokens.length && (WRAPPERS.has(tokens[i].toLowerCase()) || /^\w+=/.test(tokens[i]) || /^\$env:\w+=/i.test(tokens[i]))) i++;
  return i < tokens.length ? { program: path.win32.basename(path.posix.basename(tokens[i])).toLowerCase().replace(/\.exe$/, ''), args: tokens.slice(i + 1) } : null;
}
function rootOf(p) {
  if (!p) return null;
  return MOVE_ROOTS().find(r => p.toLowerCase().startsWith(r.toLowerCase() + '/')) ?? null;
}
// True only for a plain move or rename whose sources and destination are all inside one protected root,
// below its top, with no wildcard or variable, onto a name that does not exist yet (nothing overwritten).
export function moveWithinProtected(program, args, cwd) {
  if (!MOVERS.has(program) || args.some(a => /[*?[\]$`%{}()]/.test(a))) return false;
  const named = {}, plain = [];
  const ps = ['move-item', 'mi', 'rename-item', 'rni'].includes(program);
  for (let k = 0; k < args.length; k++) {
    const a = args[k];
    if (ps && /^-/.test(a)) {
      const key = a.toLowerCase();
      if (/^-(?:literalpath|lp|path|pspath)$/.test(key)) { named.src = args[++k]; continue; }
      if (/^-(?:dest|destination)$/.test(key)) { named.dest = args[++k]; continue; }
      if (key === '-newname') { named.newName = args[++k]; continue; }
      if (/^-(?:force|verbose|confirm:?\$?false)$/.test(key)) continue;
      return false;
    }
    if (!ps && /^-/.test(a)) { if (/^-[nvi]+$|^--(?:no-clobber|verbose)$/.test(a)) continue; return false; }
    if (!ps && /^\/[a-z]$/i.test(a)) { if (/^\/y$/i.test(a)) return false; continue; }
    plain.push(a);
  }
  const rename = ['ren', 'rename', 'rename-item', 'rni'].includes(program);
  let sources, dest;
  if (ps) {
    const src = named.src ?? plain.shift();
    sources = src ? [src] : [];
    dest = rename ? (named.newName ?? plain.shift()) : (named.dest ?? plain.shift());
    if (plain.length) return false;
  } else {
    if (plain.length < 2) return false;
    dest = plain.pop(); sources = plain;
  }
  if (!sources.length || !dest) return false;
  const absSources = sources.map(s => absolutePath(s, cwd)?.replace(/\/+$/, ''));
  if (absSources.some(s => !s)) return false;
  const root = rootOf(absSources[0]);
  if (!root || absSources.some(s => rootOf(s) !== root)) return false;
  for (const s of absSources) {
    let absDest;
    if (rename) { if (/[\\/]/.test(dest)) return false; absDest = `${path.posix.dirname(s)}/${dest}`; }
    else absDest = absolutePath(dest, cwd)?.replace(/\/+$/, '');
    if (!absDest || rootOf(absDest) !== root) return false;
    let final = absDest;
    try { if (statSync(absDest).isDirectory()) final = `${absDest}/${path.posix.basename(s)}`; } catch {}
    if (final.toLowerCase() === s.toLowerCase()) return false;
    try { lstatSync(final); return false; } catch (error) { if (error.code !== 'ENOENT') return false; }
  }
  return true;
}
const INLINE_INPUT_READ = /\bsys\.(?:argv|stdin)\b|\bargv\b|\bos\.(?:environ|getenv)\b|\bgetenv\b|\benviron\b|\bprocess\.(?:env|argv|stdin)\b|\bstdin\b|\binput\s*\(|readFileSync\s*\(\s*(?:0|['"]\/dev\/stdin['"])|\$env:|\$args\b|\bRead-Host\b|\[Console\]::In|\$input\b/i;
// Recursive or whole-directory deletes. A single-file unlink (os.remove, fs.unlink, rm without -r, Remove-Item
// without -Recurse) does not match, so the argv/env/stdin backstop does not block ordinary file cleanup.
const INLINE_RECURSIVE_DELETE = /(?:shutil\.)?rmtree|\bos\.removedirs\b|\brimraf\b|(?:^|[^A-Za-z])(?:Remove-Item|ri)\b[\s\S]*-(?:Recurse|r)\b|-(?:Recurse|r)\b[\s\S]*(?:Remove-Item|ri)\b|\brm\s+-[a-zA-Z]*[rR]|\b(?:del|erase|rd|rmdir)\s+\/s\b|\[(?:System\.)?IO\.Directory\]::Delete\s*\([^)]*,\s*\$?true\b|(?:System\.)?Directory\.Delete\s*\([^)]*,\s*true\b|(?:\bfs(?:\.promises)?\.)?(?:rm|rmSync|rmdir|rmdirSync)\s*\([\s\S]*?recursive\s*:\s*true|\bpromises\.(?:rm|rmdir)\s*\([\s\S]*?recursive\s*:\s*true/i;
const INLINE_CODE_RUNNERS = new Set(['node', 'deno', 'bun', 'python', 'python3', 'py', 'bash', 'sh', 'zsh', 'powershell', 'pwsh']);
const INLINE_SCRIPT_LANG_RUNNERS = new Set(['node', 'deno', 'bun', 'python', 'python3', 'py']);
const INLINE_PRINT_ONLY_RE = /^\s*(?:console\.(?:log|info|warn|error|debug)|print)\s*\(/i;
const INLINE_RUNTIME_DANGER_RE = /\b(?:subprocess|os\.(?:system|popen)|child_process|execSync|execFile|spawn|shutil\.|fs\.|promises\.|rimraf|rmtree|rmSync|rmdirSync|unlinkSync|renameSync|os\.(?:remove|unlink|rmdir|rename))\b|(?<![.\w])(?:eval|exec)\s*\(|\bgetattr\s*\(\s*Path\b|\bgetattr\s*\((?:[^()]|\([^()]*\))*?,\s*['"](?:unlink|rmdir|rm(?:dir|tree|sync)?|rename(?:sync)?|replace|write(?:_text|_bytes|file(?:sync)?|sync)?|open(?:sync)?|remove|rmtree|system|popen|spawn(?:sync)?|exec(?:file(?:sync)?|sync)?)['"]|\.(?:unlink|rmdir|rm|rename|write_text|write_bytes)\s*\(|\bPath\.replace\s*\(|\.replace\s*\((?!\s*(?:(?:year|month|day|hour|minute|second|microsecond|tzinfo|fold)\s*=|\{))(?:[^,()]|\([^)]*\))*\)|\.open\s*\((?:[^()]|\([^()]*\))*?['"](?:[wax](?:[tb]\+?|\+[tb]?)?|[tb](?:[wax]\+?|\+[wax])|\+(?:[wax][tb]?|[tb][wax])|r(?:[tb]\+|\+[tb]?)|[tb](?:r\+|\+r)|\+(?:r[tb]?|[tb]r))\\?['"]/i;

function inlineCodeScriptSafe(stmt, seg, shell) {
  if (!INLINE_CODE_RUNNERS.has(seg.program)) return false;
  const flagIdx = seg.args.findIndex(a => /^-(?:e|c|command)$/i.test(a));
  if (flagIdx < 0) return false;
  const code = seg.args[flagIdx + 1];
  if (typeof code !== 'string' || !code) return false;
  const outside = stmt.replace(code, '');
  if (PROTECTED.test(outside)) return false;
  if (INLINE_INPUT_READ.test(code) && INLINE_RECURSIVE_DELETE.test(code)) return false;
  if (/(?<![.\w])(?:eval|exec)\b|\b(?:Function|Invoke-Expression|iex|chdir|set-location|sl|pushd|push-location|def|function)\b|=>|(?:const|let|var)\s*[\[{]/i.test(code)) return false;
  const isScriptLang = INLINE_SCRIPT_LANG_RUNNERS.has(seg.program);
  const subShell = ['powershell', 'pwsh'].includes(seg.program) ? 'powershell' : 'bash';
  const protectedVars = new Set();
  for (const sub of statements(code, subShell)) {
    const normal = sub.replace(GIT_OPTIONS, 'git ');
    const subAssign = /^(?:\s*(?:const|let|var|export|local|declare|set)\s+)?(?:\$env:|\$)?([A-Za-z_]\w*)\s*=(?!=)([\s\S]*)$/i.exec(sub.trim());
    if (subAssign) {
      const varName = subAssign[1].toLowerCase();
      const rhs = subAssign[2];
      const rhsHasProtected = PROTECTED.test(rhs) || [...rhs.matchAll(/\b([A-Za-z_]\w*)\b/g)].some(m => protectedVars.has(m[1].toLowerCase()));
      if (rhsHasProtected) protectedVars.add(varName);
    }
    if (DESTRUCTIVE.test(sub) || DESTRUCTIVE.test(normal)) {
      if (isScriptLang && INLINE_PRINT_ONLY_RE.test(sub) && !INLINE_RUNTIME_DANGER_RE.test(sub)) continue;
      if (PROTECTED.test(sub)) return false;
      const subSegs = segments(sub, subShell).map(programOf).filter(Boolean);
      if (subSegs.length && subSegs.every(s => READ_ONLY.has(s.program) || TEXT_WRITERS.has(s.program))) continue;
      if ([...sub.matchAll(/\b([A-Za-z_]\w*)\b/g)].some(m => protectedVars.has(m[1].toLowerCase()))) return false;
    }
  }
  return true;
}
function stripDiffPath(raw) {
  let s = String(raw ?? '').trim().replace(/^["']|["']$/g, '').split('\t')[0].trim();
  if (s === '/dev/null') return '/dev/null';
  return s.replace(/^[ab]\//, '');
}

function diffDeletesProtected(diffText, targetDir, isReverse) {
  let entry = null;
  const checkEntry = e => {
    if (!e || !e.deleted) return false;
    if (e.header.some(h => PROTECTED.test(h))) return true;
    for (const rel of e.paths) {
      if (!rel || rel === '/dev/null') continue;
      if (PROTECTED.test(rel)) return true;
      const resolved = targetDir ? absolutePath(rel, targetDir) : absolutePath(rel, '');
      if (resolved && (PROTECTED.test(resolved) || TARGET_ONLY.test(resolved))) return true;
    }
    return false;
  };
  for (const ln of lines(diffText)) {
    const dg = /^diff\s+--git\s+(.+)$/i.exec(ln);
    if (dg) {
      if (checkEntry(entry)) return true;
      entry = { header: [ln], paths: [], deleted: false, seenMinus: false, seenPlus: false };
      for (const m of dg[1].matchAll(/(?:"([^"]+)"|'([^']+)'|(\S+))/g)) {
        const p = stripDiffPath(m[1] ?? m[2] ?? m[3]);
        if (p && p !== '/dev/null') entry.paths.push(p);
      }
      continue;
    }
    const minus = /^---\s+(.+?)(?:\t.*)?$/.exec(ln);
    if (minus) {
      if (!entry || entry.seenMinus || entry.seenPlus) {
        if (checkEntry(entry)) return true;
        entry = { header: [], paths: [], deleted: false, seenMinus: false, seenPlus: false };
      }
      entry.seenMinus = true;
      entry.header.push(ln);
      const p = stripDiffPath(minus[1]);
      if (p === '/dev/null') {
        if (isReverse) entry.deleted = true;
      } else if (p) {
        entry.paths.push(p);
      }
      continue;
    }
    const plus = /^\+\+\+\s+(.+?)(?:\t.*)?$/.exec(ln);
    if (plus) {
      entry ??= { header: [], paths: [], deleted: false, seenMinus: false, seenPlus: false };
      entry.seenPlus = true;
      entry.header.push(ln);
      const p = stripDiffPath(plus[1]);
      if (p === '/dev/null') {
        entry.deleted = true;
      } else if (p) {
        entry.paths.push(p);
      }
      continue;
    }
    if (/^\s*deleted file mode\s/i.test(ln)) {
      entry ??= { header: [], paths: [], deleted: false, seenMinus: false, seenPlus: false };
      entry.deleted = true;
      entry.header.push(ln);
      continue;
    }
    if (isReverse && /^\s*new file mode\s/i.test(ln)) {
      entry ??= { header: [], paths: [], deleted: false, seenMinus: false, seenPlus: false };
      entry.deleted = true;
      entry.header.push(ln);
      continue;
    }
    const ren = /^\s*rename (?:from|to)\s+(.+)$/i.exec(ln);
    if (ren) {
      entry ??= { header: [], paths: [], deleted: false, seenMinus: false, seenPlus: false };
      entry.deleted = true;
      entry.header.push(ln);
      const p = stripDiffPath(ren[1]);
      if (p && p !== '/dev/null') entry.paths.push(p);
    }
  }
  return checkEntry(entry);
}

const GIT_APPLY_VAL_FLAGS = new Set(['-p', '-C', '--directory', '--include', '--exclude', '--whitespace']);

function gitApplyProtectedDecision(scanForStructure, shell, base) {
  let curDir = base || '';
  for (const chunk of statementChunks(scanForStructure, shell)) {
    const rawSegs = segments(chunk, shell);
    for (const rawSeg of rawSegs) {
      const seg = programOf(rawSeg);
      if (!seg) continue;
      const hasPipeStdin = Boolean(rawSeg.piped);
      if (['cd', 'pushd', 'chdir', 'set-location', 'sl'].includes(seg.program) && seg.args[0]) {
        const next = absolutePath(seg.args[0], curDir);
        if (next) curDir = next;
        continue;
      }
      if (seg.program !== 'git') continue;
      let repoDir = curDir;
      let i = 0;
      const args = seg.args;
      while (i < args.length && args[i].startsWith('-')) {
        const a = args[i];
        if (a === '-C') { repoDir = absolutePath(args[i + 1] ?? '', repoDir) || repoDir; i += 2; continue; }
        if (a.startsWith('-C') && a.length > 2) { repoDir = absolutePath(a.slice(2), repoDir) || repoDir; i++; continue; }
        if (a === '--work-tree') { repoDir = absolutePath(args[i + 1] ?? '', repoDir) || repoDir; i += 2; continue; }
        if (a.startsWith('--work-tree=')) { repoDir = absolutePath(a.slice(12), repoDir) || repoDir; i++; continue; }
        if (['-c', '--git-dir', '--namespace', '--config-env', '--exec-path'].includes(a)) { i += 2; continue; }
        i++;
      }
      const sub = args[i];
      if (sub !== 'apply' && sub !== 'am') continue;
      const rest = args.slice(i + 1);
      let targetDir = repoDir;
      let isReverse = false;
      const patchFiles = [];
      for (let k = 0; k < rest.length; k++) {
        const a = rest[k];
        if (a === '--reverse' || (/^-[A-Za-z]+$/.test(a) && a.includes('R'))) { isReverse = true; continue; }
        if (a === '--directory' && rest[k + 1]) {
          targetDir = absolutePath(rest[++k], repoDir) || targetDir;
          continue;
        }
        if (a.startsWith('--directory=')) {
          targetDir = absolutePath(a.slice(12), repoDir) || targetDir;
          continue;
        }
        if (GIT_APPLY_VAL_FLAGS.has(a)) { k++; continue; }
        if (a.startsWith('-')) continue;
        if (/^<<?/.test(a)) {
          if (a.startsWith('<') && !a.startsWith('<<')) {
            const pf = a.length > 1 ? a.slice(1) : rest[++k];
            if (pf) patchFiles.push({ file: pf, fromRedirect: true });
          }
          continue;
        }
        patchFiles.push({ file: a, fromRedirect: false });
      }
      // Also detect `< file` stdin redirects in the raw chunk (not `<<` heredoc).
      for (const m of chunk.matchAll(/(?<!<)<(?!<)\s*(?:"([^"]+)"|'([^']+)'|([^\s;&|<>]+))/g)) {
        const pf = m[1] ?? m[2] ?? m[3];
        if (pf && !patchFiles.some(x => x.file === pf)) patchFiles.push({ file: pf, fromRedirect: true });
      }
      // 1. Check inline patch text in the whole command (e.g. heredoc).
      if (diffDeletesProtected(scanForStructure, targetDir, isReverse)) return PROTECTED_REASON;
      // 2. Check external patch files (Hole 5).
      let readsStdin = hasPipeStdin;
      let checkedExternalFile = false;
      for (const { file, fromRedirect } of patchFiles) {
        if (file === '-' || /^\/dev\/stdin$/i.test(file)) { readsStdin = true; continue; }
        const candidates = fromRedirect
          ? [absolutePath(file, curDir), absolutePath(file, repoDir)]
          : [absolutePath(file, repoDir), absolutePath(file, curDir)];
        const existing = candidates.find(p => p && existsSync(p));
        if (!existing) {
          if (targetDir && (PROTECTED.test(targetDir) || TARGET_ONLY.test(targetDir))) return PROTECTED_REASON;
          continue;
        }
        try {
          const content = readFileSync(existing, 'utf8').slice(0, 512 * 1024);
          checkedExternalFile = true;
          if (diffDeletesProtected(content, targetDir, isReverse)) return PROTECTED_REASON;
        } catch {
          if (targetDir && (PROTECTED.test(targetDir) || TARGET_ONLY.test(targetDir))) return PROTECTED_REASON;
        }
      }
      // 3. Fail closed when piped/stdin diff targets a protected root without a readable patch file.
      if (readsStdin && !checkedExternalFile && targetDir && (PROTECTED.test(targetDir) || TARGET_ONLY.test(targetDir))) {
        return PROTECTED_REASON;
      }
    }
  }
  return null;
}

function namedProtectedDecision(text, shell, cwd) {
  for (const stmt of statements(text, shell)) {
    const normal = stmt.replace(GIT_OPTIONS, 'git ');
    if (!(DESTRUCTIVE.test(stmt) || DESTRUCTIVE.test(normal)) || !PROTECTED.test(stmt)) continue;
    const segs = segments(stmt, shell).map(programOf).filter(Boolean);
    if (segs.length && segs.every(s => READ_ONLY.has(s.program) || TEXT_WRITERS.has(s.program))) continue;
    if (segs.length === 1 && moveWithinProtected(segs[0].program, segs[0].args, cwd)) continue;
    if (segs.length === 1 && inlineCodeScriptSafe(stmt, segs[0], shell)) continue;
    return true;
  }
  return false;
}

// ---- Guard files (21 Nov 2026, lane B, stage 1.7; Josh approved the guard list) --------------------
// Guard files change only with Josh's yes. Claude Code answers "ask" (Josh sees a prompt); Codex, which
// cannot ask, is denied. The list is the tripwire's guards.json, plus whole guard folders, plus a fixed
// fallback in case the list cannot be read. Overwriting an existing file in Backups with a whole-file
// Write also asks (the lane boards and claims are the agents' own working files and are exempt).
const HOME_FWD = () => homedir().replaceAll('\\', '/');
// Use the same filesystem identity as the adapter when Windows supplies an alias
// for the profile. Retain the original spelling for non-canonicalized callers.
let canonicalGuardHomeCache;
export function canonicalGuardHome() {
  if (canonicalGuardHomeCache) return canonicalGuardHomeCache;
  try {
    canonicalGuardHomeCache = realpathSync.native(homedir()).replaceAll('\\', '/').replace(/^\/\/\?\//, '');
  } catch { canonicalGuardHomeCache = HOME_FWD(); }
  return canonicalGuardHomeCache;
}
const GUARD_ROOTS = () => [...new Set([HOME_FWD(), canonicalGuardHome()])];
const GUARD_LIST_FILE = () => `${HOME_FWD()}/Backups/claude-work/agent-estate/tripwire/guards.json`;
const GUARD_DIRS = () => GUARD_ROOTS().flatMap(home => [
  `${home}/.claude/hooks`, `${home}/.codex/hooks`, `${home}/Backups/claude-work/agent-estate/tripwire`]);
const GUARD_FALLBACK = ['.claude/settings.json', '.codex/hooks.json', '.codex/config.toml', '.codex/browser/config.toml',
  'ai-rules/sync.sh', 'ai-rules/run-ward-shell-hook.mjs',
  'ai-rules/ward-host-hooks.mjs', 'ai-rules/protect-ward-flow.mjs', 'ai-rules/permanent-delete-guard.mjs', 'ai-rules/command-context.mjs', 'ai-rules/save-before-delete.mjs', 'ai-rules/shared-guard-adapter.mjs', 'ai-rules/safety-limits.mjs', 'ai-rules/safety-limits.json',
  'ai-rules/browser-secret-guard.mjs', 'ai-rules/sensitive-patterns.json', 'ai-rules/agentvault/agentvault-mcp.mjs',
  'ai-rules/hermes-mail-guard-adapter.mjs', 'ai-rules/guard-tripwire.ps1',
  'ai-rules/daily-rules-check.ps1', 'ai-rules/hardstops.mjs', 'ai-rules/hardstops.py',
  'ai-rules/patient-filter.mjs', 'ai-rules/patient_filter.py', 'ai-rules/mail-guard.mjs',
  'ai-rules/light-filter.mjs', 'ai-rules/light-finder.mjs', 'ai-rules/light-guard.mjs', 'ai-rules/light_filter.py', 'ai-rules/light_guard.py',
  'ai-rules/onepassword-redact.mjs', 'ai-rules/pc-shell-gate.mjs', 'ai-rules/pc-shell-gate.cmd', 'ai-rules/pc-shell-gate-keys.ps1', 'ai-rules/cloud-intake.mjs', 'ai-rules/cloud-origin-shell-guard.mjs',
  'ai-rules/hooks-src/supermemory_hook.py', 'ai-rules/check-rules-approval.py',
  '.claude/rules/hardstops.md',
  '.gemini/settings.json', '.gemini/config/config.json',
  '.grok/hooks/supermemory.json', '.grok/hooks/supermemory_hook.py', '.openclaw-windows-browser/openclaw.json',
  'AppData/Local/hermes/config.yaml', 'AppData/Local/hermes/healthwa/PERMISSIONS.md', 'AppData/Local/hermes/hermes-agent/tools/file_tools_write_guards.py'];
// Distinctive guard file names, recognised in a shell command even without a folder.
const GUARD_NAMES = /(?:^|[\\/\s"'=(])(?:protect-ward-flow\.mjs|permanent-delete-guard\.mjs|command-context\.mjs|save-before-delete\.mjs|run-ward-shell-hook\.mjs|ward-host-hooks\.mjs|browser-secret-guard\.mjs|agentvault-mcp\.mjs|sensitive-patterns\.json|guard-tripwire\.ps1|pc-shell-gate\.mjs|pc-shell-gate\.cmd|pc-shell-gate-keys\.ps1|cloud-intake\.mjs|cloud-origin-shell-guard\.mjs|daily-rules-check\.ps1|file_tools_write_guards\.py|guard-gmail-send\.py|ward-boundary\.mjs|PERMISSIONS\.md)(?=$|[\s"';)|&])/i;
let guardSetCache;
export function guardPaths() {
  if (guardSetCache) return guardSetCache;
  const set = new Set(GUARD_ROOTS().flatMap(home => GUARD_FALLBACK.map(p => `${home}/${p}`.toLowerCase())));
  try {
    const list = JSON.parse(readFileSync(GUARD_LIST_FILE(), 'utf8').replace(/^\uFEFF/, ''));
    for (const g of Array.isArray(list) ? list : []) if (typeof g?.Path === 'string') set.add(g.Path.replaceAll('\\', '/').toLowerCase());
  } catch {}
  return (guardSetCache = set);
}
// Josh, 12 Dec 2026: "I want to be able to edit the agent behaviour ... And instructions". Agent instruction and
// behaviour files (rule text, startup files, persona files, skills) are no longer guard files, even when the local
// guards.json still lists them: any agent may edit them without asking. Hook scripts, hook wiring (settings.json,
// hooks.json, config.toml), hardstops, the hard-line list (hard-lines.md, .claude/rules/hardstops.md) and
// sensitive-patterns.json stay guarded. Deleting or moving the rule master stays protected (PROTECTED_REASON).
export const INSTRUCTION_FILE = /(?:^|\/)(?:(?:CLAUDE|AGENTS|GEMINI|GROK|SOUL|MEMORY|copilot-instructions)\.md|ai-rules\/(?:global-rules|core|working-rules|hermes-profile|codex-subagent-rule|chat-preferences|claude-operating-reference|lookup-guide)\.md|ai-rules\/rules\/[^/]+\.md|skills\/(?:[^/]+\/)*SKILL\.md|\.claude\/rules\/(?!hardstops\.md$)[^/]+\.md)$/i;
export function isInstructionFile(p) {
  if (!p || typeof p !== 'string') return false;
  const norm = p.replaceAll('\\', '/');
  if (/(?:^|\/)(?:hard-lines|hardstops|PERMISSIONS)\.md$/i.test(norm)) return false;
  return INSTRUCTION_FILE.test(norm);
}
export function isGuardPath(p) {
  const n = absolutePath(p, null)?.toLowerCase();
  if (!n) return false;
  if (isInstructionFile(n)) {
    const r = realPathFor(n);
    if (!r || isInstructionFile(r)) return false;
  }
  const real = realPathFor(n)?.toLowerCase();
  const candidates = real && real !== n ? [n, real] : [n];
  return candidates.some(c =>
    guardPaths().has(c) || GUARD_DIRS().some(d => c === d.toLowerCase() || c.startsWith(d.toLowerCase() + '/'))
  );
}
function isBackupsOverwrite(p) {
  const raw = absolutePath(p, null);
  const real = raw ? (realPathFor(raw) ?? raw) : null;
  const n = real;
  if (!n || !/^(?:C:\/Users\/[^/]+|D:)\/Backups\//i.test(n)) return false;
  if (/\/agent-estate\/(?:lanes|claims)\//i.test(n)) return false;
  // Lane Q, 22 Nov 2026: the rest of agent-estate is the lanes' live working area too (boards, designs, scripts,
  // morning lists); rewriting those asked six times this week. Snapshots, evidence, fixtures, live tests and the
  // tripwire's own files stay protected: they are the copies of past work this gate exists for.
  if (/\/claude-work\/agent-estate\//i.test(n) &&
      !/\/[^/]*(?:snapshot|evidence|fixture|live-test|tripwire|good|quarantine|prepared|backup)[^/]*\//i.test(n.replace(/^.*?\/agent-estate/i, ''))) return false;
  try { return statSync(n).isFile(); } catch { return false; }
}
const FILE_TOOLS = /^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|search_replace|hashline_edit)$/i;
// Write targets in a shell statement: what a redirect, copy, move, rename, delete or in-place edit would
// change. Copying FROM a guard file, or running or reading one, is not a change.
const COPIERS = new Set(['cp', 'copy', 'copy-item', 'cpi', 'robocopy', 'xcopy', 'install']);
const MOVE_OR_DELETE = new Set(['mv', 'move', 'move-item', 'mi', 'ren', 'rename', 'rename-item', 'rni', 'rm', 'del',
  'erase', 'remove-item', 'ri', 'rmdir', 'rd', 'unlink', 'shred', 'truncate']);
const WRITERS = new Set(['set-content', 'sc', 'add-content', 'ac', 'out-file', 'clear-content', 'clc', 'new-item', 'ni',
  'tee', 'tee-object', 'sed', 'perl']);
const CODE_WRITE = /WriteAll(?:Text|Bytes|Lines)|AppendAll(?:Text|Lines)|\]::(?:Copy|Move|Delete|Replace)|writeFileSync|appendFileSync|copyFileSync|renameSync|rmSync|unlinkSync|write_text|write_bytes|shutil\.(?:copy|move)|os\.(?:replace|rename|remove|unlink|rmdir)|open\([^)]*,\s*(?:mode\s*=\s*)?['"][rbt]*[wax+][rwaxbt+]*['"]|fs\.(?:promises\.)?(?:writeFile|appendFile|copyFile|rename|rm|rmdir|unlink)\s*\(|\bpromises\.(?:writeFile|appendFile|copyFile|rename|rm|rmdir|unlink)\s*\(|\.unlink\s*\(|\.rmdir\s*\(/i;
const GIT_REWRITE = /git\s+(?:checkout|restore|apply|am|stash|reset|mv|rm|switch|merge|pull|rebase|cherry-pick|revert)\b/i;
// Redirects that discard output are not writes.
const HARMLESS_REDIRECT = /\d?>>?\s*(?:&\d|\$null|\/dev\/null|nul\b)/gi;
// sed and perl only change a file in place (-i, -pi, -i.bak, --in-place) or through a sed w/W command;
// otherwise they just print (lane Q, 22 Nov 2026: "sed -n 1,5p <guard file>" was refused as a change).
// Redirects (> file) are still caught above, whatever the program.
// Hardened 22 Nov 2026 after review: an allow-list of plainly read-only forms, everything else is a writer.
// sed: only -n/-E/-r/-s/-u/-z flags (no --i... abbreviations), and scripts that only print (Np, /re/p, $p, ranges)
// or substitute with g/i/p/number flags. perl: only -n/-p/-l/-a/-E/-e style flags with inline code that contains
// no in-place, file, process or module operation; a script file or -M/-I makes it a writer.
const SED_FLAG_OK = /^-(?:[nErsuz]+|e)$/;
// Addresses may not contain a backslash (GNU sed reads `\/` differently and a `w` command can hide behind it).
const SED_SCRIPT_OK = /^(?:(?:\d+|\$|\/[^\/\\]*\/)(?:,(?:\d+|\$|\/[^\/\\]*\/))?)?\s*!?\s*p$|^s(.)(?:(?!\1).|\\\1)*\1(?:(?!\1).|\\\1)*\1[gIip0-9]*$/;
// perl (second review, 22 Nov): an allow-list of words, not a deny-list. Every word in the inline code must be one
// of these, and the code may not use ${...}, $^..., backticks or package names. Anything else counts as a write.
const PERL_WORDS = new Set(['print', 'say', 'if', 'unless', 'and', 'or', 'not', 's', 'tr', 'y', 'm', 'chomp', 'chop',
  'lc', 'uc', 'length', 'next', 'last', 'split', 'join', 'eq', 'ne', 'lt', 'gt', 'le', 'ge', 'x', 'g', 'i']);
function perlCodeReadOnly(code) {
  if (/\$\{|\$\^|`|::|\bq[qxw]?\s*[^\w\s]/.test(code)) return false;
  const words = code.replace(/\\./g, ' ').match(/[A-Za-z_]\w*/g) ?? [];
  return words.every(w => PERL_WORDS.has(w) || /^_$|^\d/.test(w));
}
const PERL_DANGER = { test: code => !perlCodeReadOnly(code) };
function readOnlyStream(program, args) {
  if (program === 'sed') {
    let scripts = 0;
    for (let k = 0; k < args.length; k++) {
      const a = args[k];
      if (a === '-e') { if (!SED_SCRIPT_OK.test(args[++k] ?? '')) return false; scripts++; continue; }
      if (a.startsWith('-')) { if (!SED_FLAG_OK.test(a)) return false; continue; }
      if (!scripts) { if (!SED_SCRIPT_OK.test(a)) return false; scripts++; }
    }
    return true;
  }
  if (program === 'perl') {
    let code = false;
    for (let k = 0; k < args.length; k++) {
      const a = args[k];
      if (/^-[nplaE]*[eE]$/.test(a)) { const c = args[++k] ?? ''; if (PERL_DANGER.test(c)) return false; code = true; continue; }
      if (a.startsWith('-')) { if (!/^-[nplaw]+$/.test(a)) return false; continue; }
      if (!code) return false; // a script file: its code cannot be inspected
    }
    return code;
  }
  return false;
}
function writeTargets(stmt, shell) {
  const targets = [];
  for (const tokens of segments(stmt, shell)) {
    const at = programOf(tokens);
    if (!at) continue;
    const { program, args } = at;
    const plain = [];
    for (let k = 0; k < args.length; k++) {
      const a = args[k];
      const outEq = /^--output=(.+)$/i.exec(a);
      if (outEq) { targets.push(outEq[1]); continue; }
      if (/^--output$/i.test(a) && args[k + 1]) { targets.push(args[++k]); continue; }
      if (/^-(?:dest|destination|path|literalpath|lp|filepath|newname)$/i.test(a)) { plain.push(args[++k] ?? ''); continue; }
      // curl -o FILE / -oFILE and wget -O FILE / -OFILE / --output-document[=]FILE write their download to FILE.
      if (program === 'curl' || program === 'curl.exe') {
        if (a === '-o' && args[k + 1]) { targets.push(args[++k]); continue; }
        const short = /^-o(.+)$/.exec(a);
        if (short) { targets.push(short[1]); continue; }
      }
      if (program === 'wget' || program === 'wget.exe') {
        if (/^(?:-O|--output-document)$/.test(a) && args[k + 1]) { targets.push(args[++k]); continue; }
        const attachedOut = /^(?:-O|--output-document=)(.+)$/.exec(a);
        if (attachedOut) { targets.push(attachedOut[1]); continue; }
      }
      if (/^-/.test(a) || /^\/[a-z]+$/i.test(a)) continue;
      plain.push(a);
    }
    if (COPIERS.has(program)) {
      const stop = args.indexOf('--');
      const options = stop < 0 ? args : args.slice(0, stop);
      const named = options.findIndex(a => /^-(?:dest|destination)$/i.test(a) || /^(?:-t|--target-directory)$/.test(a));
      const attached = options.find(a => /^--target-directory=.+|^-t[^-].*/.test(a));
      targets.push(named >= 0 ? args[named + 1] : attached ? attached.replace(/^(?:--target-directory=|-t)/, '') : plain.at(-1));
    } else if (MOVE_OR_DELETE.has(program) || (WRITERS.has(program) && !readOnlyStream(program, args))) targets.push(...plain);
  }
  if (CODE_WRITE.test(stmt) || GIT_REWRITE.test(stmt)) targets.push(...(stmt.match(EMBEDDED_PATH) ?? []), ...segments(stmt, shell).flat());
  return targets.filter(t => typeof t === 'string' && t);
}

export const UNINSPECTABLE_SHELL_WRITE = '\0uninspectable-shell-write';
export function shellStatementWriteTargets(command, shell, depth = 0) {
  // Nesting this deep cannot be inspected for writes: report a sentinel so the lease check refuses rather than skips it.
  if (depth > 4) return [UNINSPECTABLE_SHELL_WRITE];
  const targets = new Set();
  const nested = (text, grammar) => {
    for (const target of shellStatementWriteTargets(text, grammar, depth + 1)) targets.add(target);
  };
  const expanded = substitutions(command, shell);
  if (expanded) nested(expanded, shell);
  for (const statement of statements(command, shell)) {
    const cleaned = statement.replace(HARMLESS_REDIRECT, ' ').replace(
      /"(?:\\.|[^"\\])*"|'[^']*'|(?:\d|\*)*>>?\s*("[^"]+"|'[^']+'|[^\s;&|<>]+)/g,
      (text, target) => {
        if (target === undefined) return text;
        targets.add(target.replace(/^["']|["']$/g, ''));
        return ' ';
      },
    );
    const timeout = /^\s*timeout(?:\.exe)?\s+(?:(?:--foreground|--preserve-status|--verbose)\s+|(?:-k|--kill-after|-s|--signal)(?:=|\s+)\S+\s+)*(?:--\s+)?\d+(?:\.\d+)?[smhd]?\s+(.+)$/is.exec(cleaned);
    if (timeout) { nested(timeout[1], shell); continue; }
    for (const target of writeTargets(cleaned, shell)) targets.add(target);
    for (const tokens of segments(cleaned, shell)) {
      const at = programOf(tokens);
      if (at?.program === 'dd') for (const arg of at.args) if (arg.startsWith('of=')) targets.add(arg.slice(3));
      if (at?.program === 'ln' && at.args.length > 1) targets.add(at.args.at(-1));
      if (at && SHELLS.has(at.program)) {
        const bodyAt = at.args.findIndex(arg => /^(?:-c|-command|\/c)$/i.test(arg));
        if (bodyAt >= 0) nested(at.args.slice(bodyAt + 1).join(' '), ['powershell', 'pwsh'].includes(at.program) ? 'powershell' : 'bash');
      }
    }
  }
  return [...targets];
}
// Accepting a change, re-baselining or pausing the tripwire was Josh's decision (lane B review, 21 Nov 2026). Since the
// 19 Dec 2026 guard strip agents may run -Accept, -Init and -PauseHours (deploy runs -Accept); HARDSTOPS_STRICT=1 restores it.
const TRIPWIRE_CONTROL = /guard-tripwire(?:\.ps1)?\b[^;&|\n]*\s-(?:Accept|Init|PauseHours)\b/i;
export function guardShellDecision(command, shell, cwd) {
  const hit = guardShellDecisionAsWritten(command, shell, cwd);
  if (hit) return hit;
  const joined = foldLineContinuations(command, shell);
  return joined === command ? null : guardShellDecisionAsWritten(joined, shell, cwd);
}
function guardShellDecisionAsWritten(command, shell, cwd) {
  if (typeof command !== 'string' || !command) return null;
  const encoded = decodeEncodedCommands(command, shell);
  if (encoded.undecodable) return 'an obfuscated PowerShell -EncodedCommand';
  const deobf = deobfuscateShell(command, shell);
  if (deobf !== command) command = `${command}\n${deobf}`;
  if (encoded.decoded.length) command = `${command}\n${encoded.decoded.join('\n')}`;
  const iexBodies = extractIexBodies(command, shell);
  if (iexBodies.length) command = `${command}\n${iexBodies.join('\n')}`;
  const inlineFolded = extractInlineCodeBodies(command, shell);
  if (inlineFolded.length) command = `${command}\n${inlineFolded.join('\n')}`;
  // Lane Q, 22 Nov 2026: text in a cat/tee here-document is content, not a write to the files it names.
  // The redirect line itself (cat > <file> <<E) stays in the command, so writing INTO a guard file is still caught.
  // Command substitutions in an unquoted body still run, so they are checked like any other statement.
  if (HEREDOC_DATA) {
    const data = stripDataHeredocs(command, shell);
    command = data.executable ? `${data.text}\n${data.executable}` : data.text;
  }
  const body = statements(command, shell);
  // Statement splitting is not a shell parser. Only grant a relative-path
  // exception for flat syntax with no earlier shell-side directory changes.
  const flat = !/[(){}\r\n`$]/.test(command.trim().replace(/"[^"\\\r\n`$]*"|'[^'\r\n]*'/g, '""'));
  let effectiveCwd = cwd;
  let provenRedirectCwd = flat ? cwd : null;
  for (const stmt of body) {
    if (STRICT() && TRIPWIRE_CONTROL.test(stmt)) return 'the tripwire baseline or pause (guard-tripwire.ps1 -Accept, -Init or -PauseHours)';
    const shellCwd = effectiveCwd;
    let stmtCwd = shellCwd;
    const redirects = [];
    // The parent shell opens redirections before running the command.
    const cleaned = stmt.replace(HARMLESS_REDIRECT, ' ').replace(
      /"(?:\\.|[^"\\])*"|'[^']*'|\d*>>?\s*("[^"]+"|'[^']+'|[^\s;&|<>]+)/g,
      (text, target) => {
        if (target === undefined) return text;
        redirects.push([target.replace(/^["']|["']$/g, ''), provenRedirectCwd]);
        return ' ';
      },
    );
    const segs = segments(cleaned, shell).map(programOf).filter(Boolean);
    const isReadonlyInspectStmt = redirects.length === 0 && !/[>]/.test(cleaned) && !/\$\(|`/.test(cleaned)
      && !/(?:^|\s)--(?:pre|output)(?:=|\s|$)|\bGIT_EXTERNAL_DIFF\b/i.test(cleaned)
      && segs.length > 0 && segs.every(s =>
        (['rg', 'grep', 'egrep', 'fgrep', 'ag', 'findstr', 'select-string', 'sls'].includes(s.program) && !s.args.some(a => /^-exec(?:dir)?$|^--(?:pre|pre-glob)(?:=|$)/i.test(a)))
        || (s.program === 'git' && /^(?:log|show|diff|grep|status|blame)$/i.test(s.args.find(a => !a.startsWith('-')) || '') && !s.args.some(a => /^-(?:c|-config-env|-output)$/i.test(a) || a.startsWith('--output=')))
      );
    for (const tokens of segments(cleaned, shell)) {
      const at = programOf(tokens);
      if (!at) continue;
      if (CD.has(at.program)) {
        const target = at.args.find(a => !a.startsWith('-'));
        if (target) effectiveCwd = absolutePath(target, effectiveCwd);
        else if (at.args.includes('-')) effectiveCwd = null;
        else effectiveCwd = HOME_FWD();
        stmtCwd = effectiveCwd;
      } else if (at.program === 'git') {
        for (let k = 0; k < at.args.length; k++) {
          const a = at.args[k];
          if (!a.startsWith('-')) break;
          if (a === '-C') { stmtCwd = absolutePath(at.args[k + 1] ?? '', stmtCwd); k++; }
          else if (a.startsWith('-C') && a.length > 2) stmtCwd = absolutePath(a.slice(2), stmtCwd);
          else if (['-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--exec-path'].includes(a)) k++;
        }
      }
    }
    // Keep the prior conservative scan for redirects in nested command text.
    // Their relative paths are not provably in the outer shell's worktree.
    for (const m of cleaned.matchAll(/>>?\s*("[^"]+"|'[^']+'|[^\s;&|]+)/g)) {
      const target = m[1].replace(/^["']|["']$/g, '');
      redirects.push([target, shellCwd], [target, null]);
    }
    const chdirCalls = [...cleaned.matchAll(/(?:os\.chdir|process\.chdir)\s*\(\s*(?:(['"])([^'"]+)\1\s*\))?/gi)];
    const commandCwds = [stmtCwd, ...chdirCalls.map(m => absolutePath(m[2], stmtCwd))];
    if (chdirCalls.length > 1) commandCwds.push(null); // Relative changes can chain inside the child.
    // Later statements retain a proven shell cwd only after simple child invocations.
    if (!/^(?:python(?:\d+(?:\.\d+)?)?\s+-c|node(?:js)?\s+-e)\s+(?:"[^"\\`$]*"|'[^']*')\s*$/i.test(stmt.trim())) provenRedirectCwd = null;
    if (isReadonlyInspectStmt) continue;
    for (const [t, targetCwd] of [
      ...redirects,
      ...writeTargets(cleaned, shell).flatMap(t => commandCwds.map(base => [t, base])),
    ]) {
      if (GUARD_NAMES.test(` ${t}`)) return t;
      // 12 Dec 2026: global-rules.md is an instruction file agents may edit; only guard files are checked below.
      if (!/[\\/.]/.test(t)) continue;
      const abs = absolutePath(t, targetCwd);
      const real = abs ? realPathFor(abs) : null;
      if (abs && isGuardPath(abs)) return abs;
      if (real && real !== abs && (isGuardPath(real) || GUARD_NAMES.test(` ${real}`))) return real;
    }
  }
  return null;
}
const GUARD_REASON = target => `GUARD FILE: this changes ${target}, which is on Josh's approved guard list (agent-estate/tripwire/guards.json). Guard files change only with Josh's yes in this conversation and a snapshot first. Do not retry it another way (shell, script, copy, git) and do not edit the hook or the list to get past this.`;
const BACKUPS_WRITE_REASON = target => `BACKUPS: this overwrites the existing file ${target} inside Backups. Backups keep the only copy of past work, so overwriting needs Josh's yes. Write a new file beside it instead, or ask.`;
const WA_PERMISSIONS_RE = /(?:^|\/)healthwa\/+PERMISSIONS\.md$/i;
const WA_PERMISSIONS_REASON = target => `WA HEALTH PERMISSIONS: this changes ${target}, the record of the WA Health mail permissions (draft-only). It changes only with Josh's yes in this conversation.`;

/** Stage 1.7 ask-gate. Returns { reason } when the call needs Josh's yes, else null. The host decides what to do:
 *  Claude Code asks Josh; Codex denies.
 *  Josh, 19 Dec 2026 (guard strip): guard files are no longer an ask by default. Guard changes reach main through
 *  reviewed PRs and live copies are updated by deploy (which runs guard-tripwire.ps1 -Accept). Still asked by default:
 *  overwriting an existing file in Backups (a protected root, core 7) and the WA Health permission record
 *  healthwa/PERMISSIONS.md (it records the WA Health draft-only line, core 4). HARDSTOPS_STRICT=1 restores the full
 *  guard-file ask. */
export function guardFileDecision(raw) {
  return STRICT() ? strictGuardFileDecision(raw) : coreGuardFileDecision(raw);
}

function coreGuardFileDecision(raw) {
  let payload; try { payload = JSON.parse(raw); } catch { return null; }
  if (!payload || typeof payload !== 'object') return null;
  const tool = String(payload.tool_name ?? payload.toolName ?? '').replace(/^functions\./, '');
  const input = payload.tool_input ?? payload.toolInput;
  const cwd = typeof payload.cwd === 'string' ? payload.cwd : null;
  const fileTool = tool.startsWith('mcp__') ? tool.split('__').at(-1) : tool;
  if (FILE_TOOLS.test(fileTool) && input && typeof input === 'object') {
    const target = input.TargetFile ?? input.target_file ?? input.Path ?? input.file_path ?? input.notebook_path ?? input.path ?? input.file;
    if (typeof target !== 'string') return null;
    const abs = absolutePath(target, cwd) ?? target;
    const real = realPathFor(abs);
    if ([target, abs, real].some(v => v && WA_PERMISSIONS_RE.test(String(v).replaceAll('\\', '/')))) return { reason: WA_PERMISSIONS_REASON(abs) };
    if (/^(?:write|write_file|write_to_file)$/i.test(fileTool) && isBackupsOverwrite(abs)) return { reason: BACKUPS_WRITE_REASON(abs) };
    return null;
  }
  if (tool === 'apply_patch') {
    const text = typeof input === 'string' ? input : jqText(input?.command ?? input?.input ?? input?.patch ?? '');
    for (const m of text.matchAll(/^\s*\*\*\*\s+(?:Update File|Add File|Delete File|Move to):\s*(.+?)\s*$/gm)) {
      if (WA_PERMISSIONS_RE.test(m[1].replaceAll('\\', '/'))) return { reason: WA_PERMISSIONS_REASON(m[1]) };
    }
    return null;
  }
  if ((EXECUTION_TOOL.test(tool) || DESKTOP_PROCESS_INPUT.test(tool)) && input && typeof input === 'object') {
    const { command } = executionCommandInput(input, {processInput: DESKTOP_PROCESS_INPUT.test(tool)});
    const shell = inspectionShellKind(tool, input);
    const prepared = prepareCommandForInspection(String(command ?? ''), false, shell);
    const text = `${prepared.stripped}\n${prepared.executable}`;
    const named = `${text}\n${deobfuscateShell(text, shell)}`.replaceAll('\\', '/');
    if (!/healthwa\/+PERMISSIONS\.md/i.test(named)) return null;
    const hit = guardShellDecision(text, shell, input.workdir ?? input.cwd ?? cwd);
    if (hit) return { reason: WA_PERMISSIONS_REASON(hit) };
  }
  return null;
}

function strictGuardFileDecision(raw) {
  let payload; try { payload = JSON.parse(raw); } catch { return null; }
  if (!payload || typeof payload !== 'object') return null;
  const tool = String(payload.tool_name ?? payload.toolName ?? '').replace(/^functions\./, '');
  const input = payload.tool_input ?? payload.toolInput;
  const cwd = typeof payload.cwd === 'string' ? payload.cwd : null;
  const fileTool = tool.startsWith('mcp__') ? tool.split('__').at(-1) : tool;
  if (FILE_TOOLS.test(fileTool) && input && typeof input === 'object') {
    const target = input.TargetFile ?? input.target_file ?? input.Path ?? input.file_path ?? input.notebook_path ?? input.path ?? input.file;
    if (typeof target !== 'string') return null;
    const abs = absolutePath(target, cwd) ?? target;
    const real = realPathFor(abs);
    if (isGuardPath(abs) || (real && real !== abs && (isGuardPath(real) || GUARD_NAMES.test(` ${real}`)))) {
      return { reason: GUARD_REASON(real && real !== abs ? real : abs) };
    }
    if (/(?:^|[\\/])healthwa[\\/]PERMISSIONS\.md$/i.test(String(target).replaceAll('\\', '/')) ||
        /(?:^|[\\/])healthwa[\\/]PERMISSIONS\.md$/i.test(String(abs).replaceAll('\\', '/')) ||
        (real && /(?:^|[\\/])healthwa[\\/]PERMISSIONS\.md$/i.test(String(real).replaceAll('\\', '/')))) {
      return { reason: GUARD_REASON(abs) };
    }
    if (/^(?:write|write_file|write_to_file)$/i.test(fileTool) && isBackupsOverwrite(abs)) return { reason: BACKUPS_WRITE_REASON(abs) };
    return null;
  }
  if (tool === 'apply_patch') {
    const text = typeof input === 'string' ? input : jqText(input?.command ?? input?.input ?? input?.patch ?? '');
    for (const m of text.matchAll(/^\s*\*\*\*\s+(?:Update File|Add File|Delete File|Move to):\s*(.+?)\s*$/gm)) {
      const abs = absolutePath(m[1], input?.workdir ?? cwd);
      const real = abs ? realPathFor(abs) : null;
      if (abs && isGuardPath(abs)) return { reason: GUARD_REASON(abs) };
      if (real && real !== abs && (isGuardPath(real) || GUARD_NAMES.test(` ${real}`))) return { reason: GUARD_REASON(real) };
    }
    return null;
  }
  if ((EXECUTION_TOOL.test(tool) || DESKTOP_PROCESS_INPUT.test(tool)) && input && typeof input === 'object') {
    const { command } = executionCommandInput(input, {processInput: DESKTOP_PROCESS_INPUT.test(tool)});
    const prepared = prepareCommandForInspection(String(command ?? ''), false, inspectionShellKind(tool, input));
    const hit = guardShellDecision(`${prepared.stripped}\n${prepared.executable}`, inspectionShellKind(tool, input), input.workdir ?? input.cwd ?? cwd);
    if (hit) return { reason: GUARD_REASON(hit) };
  }
  return null;
}

// ---- Structural checks (17 Nov 2026) -------------------------------------------------------------
// Tokenise one shell command line into segments without evaluating anything. Quotes group words;
// separators inside quotes are data. In Bash a backslash escapes the next character except before a
// letter or digit (kept literal so a Windows path such as D:\Worktrees\x stays recognisable).
function segments(text, shell) {
  // Each segment records whether it reads a pipe from the previous one (`a | b`, not `a || b`).
  // `marks` says, per token, what quoting removal would hide: `comment` when an unquoted # starts it, and `redirect`,
  // the position of its first unquoted < or > (-1 when there is none).
  const out = []; let tokens = [], marks = [], token = '', quote = '', has = false, piped = false, mark = { comment: false, redirect: -1 };
  const flush = () => { if (has) { tokens.push(token); marks.push(mark); token = ''; has = false; mark = { comment: false, redirect: -1 }; } };
  const end = () => { flush(); if (tokens.length) { tokens.piped = piped; tokens.marks = marks; out.push(tokens); tokens = []; marks = []; } };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (shell === 'powershell' && c === '`' && quote !== "'") { token += text[++i] ?? ''; has = true; continue; }
    if (shell !== 'powershell' && c === '\\' && quote !== "'") {
      const next = text[i + 1] ?? '';
      if (/[A-Za-z0-9]/.test(next) || (quote === '"' && !/[$`"\\]/.test(next))) { token += c; has = true; continue; }
      token += next; i++; has = true; continue;
    }
    if (quote) { if (c === quote) quote = ''; else token += c; continue; }
    if (c === '"' || c === "'") { quote = c; has = true; continue; }
    if (/[;&|\n(){}]/.test(c)) { end(); piped = c === '|' && text[i + 1] !== '|' && text[i - 1] !== '|'; continue; }
    if (/\s/.test(c)) { flush(); continue; }
    if (c === '#' && !has) mark.comment = true;
    if ((c === '<' || c === '>') && mark.redirect < 0) mark.redirect = token.length;
    token += c; has = true;
  }
  end();
  return out;
}

const WRAPPERS = new Set(['sudo', 'command', 'exec', 'then', 'do', 'if', 'else', 'elif', 'time', 'nohup', 'env', '&', '.', 'call']);
const COMMAND_RUNNERS = new Set(['xargs', 'find', 'timeout', 'nice', 'ionice', 'stdbuf', 'setsid', 'flock', 'script', 'su', 'doas', 'start-process']);
// These join their words and run them as a command line; a shell, su, flock or script does so only after -c.
const TEXT_RUNNERS = new Set(['eval', 'iex', 'invoke-expression', 'watch', 'parallel']);
const CD = new Set(['cd', 'set-location', 'sl', 'pushd', 'chdir', 'push-location']);
const SHELLS = new Set(['bash', 'sh', 'zsh', 'powershell', 'pwsh', 'cmd']);

function statementChunks(text, shell) {
  return splitStatements(text, shell, false);
}

// Parent and child arguments of a Join-Path / [IO.Path]::Combine / path.join call, as raw tokens.
function unquoteArg(a) { return String(a).replace(/^(['"])([\s\S]*)\1$/, '$2'); }
function joinCallArgs(rhs) {
  const call = /(?:\[(?:System\.)?IO\.Path\]::Combine|\bpath\.(?:win32\.|posix\.)?join)\s*\(([^)]*)\)/i.exec(rhs);
  let tokens;
  if (call) tokens = call[1].match(/'[^']*'|"[^"]*"|[^\s,]+/g) ?? [];
  else {
    const jp = /\bJoin-Path\b([^;|)]*)/i.exec(rhs);
    if (!jp) return null;
    tokens = (jp[1].match(/'[^']*'|"[^"]*"|[^\s,]+/g) ?? []).filter(t => !/^-(?:Path|ChildPath|AdditionalChildPath|Resolve)$/i.test(t));
  }
  if (tokens.length < 2) return null;
  return { parent: tokens[0], children: tokens.slice(1) };
}

/** A worktree removal carried by a runner. Quoted text is a command only where a shell or eval runs it: the words of a
 *  search (`xargs grep "git worktree remove --force"`) are not. */
function wrappedWorktreeRemoval(tokens, start, cwd, shell, depth, envRepo) {
  let active = true, runsText = false, inner = shell;
  for (let k = start; k < tokens.length; k++) {
    const word = tokens[k], name = path.win32.basename(word).toLowerCase().replace(/\.exe$/, '');
    if (/^-(?:exec|ok)(?:dir)?$/.test(word)) { active = true; runsText = false; continue; }
    if (!active) continue;
    // A search or print program reads the rest as text. After an option the word may be that option's value, so go on.
    if (READ_ONLY.has(name) && !tokens[k - 1]?.startsWith('-')) { active = false; continue; }
    if (name === 'find') active = false;
    else if (name === 'git' && tokens.includes('worktree', k + 1)) {
      const deny = gitDecision(tokens.slice(k + 1), cwd, envRepo, tokens.marks.slice(k + 1));
      if (deny) return deny;
    } else if (TEXT_RUNNERS.has(name)) return structuralDecision(tokens.slice(k + 1).join(' '), cwd, shell, depth + 1);
    else if (SHELLS.has(name) || ['su', 'flock', 'script'].includes(name)) {
      inner = ['powershell', 'pwsh'].includes(name) ? 'powershell' : 'bash'; runsText = inner === 'powershell' ? 'yes' : 'after -c';
    } else if (runsText) {
      const attached = /^(?:--command=|-c(?=.*\s))/.exec(word)?.[0] ?? '';
      if (runsText === 'after -c' && !attached) { if (/^(?:-[a-z]*c[a-z]*|--command|\/[ck])$/i.test(word)) runsText = 'yes'; }
      else if ((attached || !word.startsWith('-')) && /\bworktree\b/i.test(tokens.slice(k).join(' '))) {
        const deny = structuralDecision([word.slice(attached.length), ...tokens.slice(k + 1)].join(' '), cwd, inner, depth + 1);
        if (deny) return deny;
        runsText = false;
      }
    }
  }
  return null;
}

function structuralDecision(text, base, shell, depth) {
  if (depth > 2) return null;
  // Delete calls written as code ([IO.Directory]::Delete('x'), shutil.rmtree, fs.rmSync) can span
  // several shell segments, so their whole line is searched for absolute paths.
  for (const line of lines(text)) {
    if (!CODE_DELETE.test(line)) continue;
    // 22 Nov 2026 (lane B): a code-delete word inside a search or read (`Select-String -Pattern "rmtree"`)
    // is text, not code. Only statements that are not wholly read-only programs are scanned.
    const live = statements(line, shell).filter(stmt => {
      if (!CODE_DELETE.test(stmt)) return false;
      const segs = segments(stmt, shell).map(programOf).filter(Boolean);
      if (segs.length && segs.every(s => READ_ONLY.has(s.program))) return false;
      if (segs.length === 1 && inlineCodeScriptSafe(stmt, segs[0], shell)) return false;
      return true;
    });
    for (const stmt of live) for (const candidate of stmt.match(EMBEDDED_PATH) ?? []) { const deny = targetDecision(candidate, base); if (deny) return deny; }
  }
  let cwd = base, pipeline = [];
  const assignedVars = new Map();
  const unscopedAssignPaths = [];
  const loopStack = [];
  // Review fix (13 Dec 2026): GIT_DIR/GIT_WORK_TREE set anywhere in the command (VAR=x git ..., export, $env:) keeps git strict.
  let gitEnvSeen = /(?:^|[\s;&|(])(?:\$env:)?GIT_(?:DIR|WORK_TREE)\s*=/i.test(text);
  for (const stmt of statementChunks(text, shell)) {
    const trimmedStmt = stmt.trim();
    const stmtPaths = stmt.match(EMBEDDED_PATH) ?? [];
    const opensLoop = /^(?:for|foreach|while|until)\b|\|\s*(?:for|foreach|while|until)\b/i.test(trimmedStmt);
    const closesLoop = /^(?:done(?=$|\s)|\}\s*$)/i.test(trimmedStmt);
    const assignText = trimmedStmt.replace(/^(?:(?:for|foreach|while|until|if)\b[^{]*|\s*(?:try|else|finally)\s*)\{\s*/i, '');
    const assignMatch = /^(?:(?:export|local|declare|readonly|typeset|set)\s+)?(?:\$env:|\$)?([A-Za-z_]\w*)\s*=(?!=)([\s\S]*)$/i.exec(assignText);
    if (opensLoop && !closesLoop) {
      const loopHeader = trimmedStmt.split(/\{|\bdo\b/i, 1)[0];
      loopStack.push(loopHeader.match(EMBEDDED_PATH) ?? []);
    }
    if ((!opensLoop || trimmedStmt.includes('{')) && assignMatch) {
      const varName = assignMatch[1].toLowerCase();
      const rhs = assignMatch[2];
      const rhsRefs = [...rhs.matchAll(/(?:\$env:|\$\{?|\b%)([A-Za-z_]\w*)/gi)].map(m => m[1].toLowerCase());
      const rhsIdRefs = CODE_DELETE.test(text) ? [...rhs.matchAll(/\b([A-Za-z_]\w*)\b/g)].map(m => m[1].toLowerCase()) : [];
      let combined = [...new Set([...stmtPaths, ...[...rhsRefs, ...rhsIdRefs].flatMap(v => assignedVars.get(v) ?? [])])];
      // Joining a non-empty child subpath onto a non-protected parent (e.g. Join-Path 'C:/Users/joshs' "$rel/SKILL.md"
      // or Join-Path $dir '.tmp') produces a child path, not the parent directory itself; keep protected roots
      // (whose entire subtree is protected) and direct worktree-container children (e.g. Join-Path D:/Worktrees $x).
      if (/\bJoin-Path\b|\[(?:System\.)?IO\.Path\]::Combine|\bpath\.(?:win32\.|posix\.)?join\b/i.test(rhs)) {
        // Nesting is decided from the child argument(s) only, never from the parent: a quoted parent such as
        // 'D:/Worktrees' contains a slash but `Join-Path 'D:/Worktrees' 'repo'` is still a whole checkout (3 Dec 2026).
        const joined = joinCallArgs(rhs);
        const hasNestedChild = !!joined && (joined.children.length > 1 || joined.children.some(c => {
          const v = unquoteArg(c).replace(/^[\\/]+|[\\/]+$/g, '');
          return /[\\/]/.test(v) || /\.(?:tmp|md|txt|json|js|mjs|cjs|py|ps1)$/i.test(v);
        }));
        combined = combined.filter(p => {
          const norm = absolutePath(p, cwd)?.replace(/\/+$/, '');
          if (!norm) return true;
          if (PROTECTED.test(norm) || TARGET_ONLY.test(norm)) return true;
          if (hasNestedChild) return false;
          return ROOT_SHAPE.test(norm) && !/\/(?:Worktrees|Repos|\.claude\/worktrees|\.codex\/worktrees)\/[^/]+$/i.test(norm);
        });
        // Resolve a fully literal join so a direct checkout target (D:/Worktrees/repo) is still checked as itself.
        if (joined && [joined.parent, ...joined.children].every(a => a && !/[$%`]/.test(a))) {
          combined.push([joined.parent, ...joined.children].map(a => unquoteArg(a).replace(/[\\/]+$/, '')).join('/'));
        }
      }
      // A reassignment may sit inside a conditional, a try block or after && / || that statement splitting cannot
      // see, so it adds possible paths rather than replacing the earlier binding (fail closed, 3 Dec 2026).
      assignedVars.set(varName, [...new Set([...(assignedVars.get(varName) ?? []), ...combined])]);
    } else if (/\b(?:eval|Invoke-Expression|iex|Set-Variable|sv)\b/i.test(trimmedStmt)) {
      unscopedAssignPaths.push(...stmtPaths);
    }
    const chdirCall = /^(?:os\.chdir|process\.chdir)\s*\(\s*(['"])([^'"]+)\1\s*\)/i.exec(trimmedStmt);
    if (chdirCall) cwd = absolutePath(chdirCall[2], cwd) ?? cwd;
    if (CODE_DELETE.test(trimmedStmt)) {
      const liveCode = statements(trimmedStmt, shell).filter(s => CODE_DELETE.test(s) && !segments(s, shell).map(programOf).filter(Boolean).every(p => READ_ONLY.has(p.program)));
      for (const s of liveCode) {
        for (const id of s.match(/\b[A-Za-z_]\w*\b/g) ?? []) {
          for (const candidate of assignedVars.get(id.toLowerCase()) ?? []) {
            const deny = targetDecision(candidate, cwd);
            if (deny) return deny;
          }
        }
        for (const m of s.matchAll(/\(\s*(['"])([^'"]+)\1/g)) {
          const deny = targetDecision(m[2], cwd);
          if (deny) return deny;
        }
      }
    }
    for (const tokens of segments(stmt, shell)) {
      // Paths named earlier in the same pipeline reach a later deleting command (`ls x | xargs rm -rf`).
      if (!tokens.piped) pipeline = [];
      const upstream = pipeline;
      pipeline = [...pipeline, ...tokens.filter(t => !t.startsWith('-')), ...(tokens.join(' ').match(EMBEDDED_PATH) ?? [])].slice(-64);
      let i = 0;
      while (i < tokens.length && (WRAPPERS.has(tokens[i].toLowerCase()) || /^\w+=/.test(tokens[i]) || /^\$env:\w+=/i.test(tokens[i]))) i++;
      if (i >= tokens.length) continue;
      const program = path.win32.basename(path.posix.basename(tokens[i])).toLowerCase().replace(/\.exe$/, '');
      const args = tokens.slice(i + 1);
      if (CD.has(program) || /^(?:os\.chdir|process\.chdir)$/i.test(program)) { const target = args.find(t => !t.startsWith('-')); if (target) cwd = absolutePath(target, cwd) ?? cwd; continue; }
      if (program === 'git') { const deny = gitDecision(args, cwd, gitEnvSeen || tokens.slice(0, i).some(t => /^(?:\$env:)?GIT_(?:DIR|WORK_TREE)=/i.test(t)), tokens.marks.slice(i + 1)); if (deny) return deny; continue; }
      // A runner that carries its own command (eval, bash -lc "...", xargs, timeout, sudo -u x): the forced removal of a
      // worktree inside it needs the same fresh save as one typed directly.
      if (autosaveEnabled() && (COMMAND_RUNNERS.has(program) || TEXT_RUNNERS.has(program) || SHELLS.has(program) || program.startsWith('-') || program === '+') && /\bworktree\b/i.test(args.join(' '))) {
        const deny = wrappedWorktreeRemoval(tokens, i, cwd, shell, depth, gitEnvSeen);
        if (deny) return deny;
      }
      if (SHELLS.has(program) || ((program === 'invoke-expression' || program === 'iex') && tokens.piped)) {
        const at = SHELLS.has(program) ? args.findIndex(t => ['-c', '-command', '/c', '/k'].includes(t.toLowerCase())) : -1;
        if (at >= 0) {
          const deny = structuralDecision(args.slice(at + 1).join(' '), cwd, ['powershell', 'pwsh'].includes(program) ? 'powershell' : 'bash', depth + 1);
          if (deny) return deny;
          continue;
        }
        // 26 Nov 2026 (Josh's yes, lane C1): text piped into a shell with no -c is executed by it, so earlier
        // multi-word pipeline text (`echo "rm -rf X" | bash` or `... | Invoke-Expression` / `iex`) is inspected as a command.
        if (tokens.piped) {
          const pipeShell = (program === 'invoke-expression' || program === 'iex' || ['powershell', 'pwsh'].includes(program)) ? 'powershell' : shell;
          for (const innerText of upstream) {
            if (!/\s/.test(innerText)) continue;
            const deny = structuralDecision(innerText, cwd, pipeShell, depth + 1);
            if (deny) return deny;
          }
          // iex can also carry its own command text (`ls D:/secrets | iex 'rm $_'`), so it still gets the checks below.
          if (SHELLS.has(program)) continue;
        }
      }
      if (INLINE_CODE_RUNNERS.has(program)) {
        const at = args.findIndex(t => /^-(?:e|c)$/i.test(t));
        if (at >= 0 && typeof args[at + 1] === 'string' && args[at + 1]) {
          const code = args[at + 1];
          // argv/env/stdin plus a recursive or whole-directory delete: the target is not in the text, so
          // refuse here rather than only withholding the inline-script exemption (3 Dec 2026).
          if (INLINE_INPUT_READ.test(code) && INLINE_RECURSIVE_DELETE.test(code)) return PROTECTED_REASON;
          const segObj = programOf(tokens);
          if (segObj && INLINE_SCRIPT_LANG_RUNNERS.has(segObj.program) && !tokens.piped && inlineCodeScriptSafe(stmt, segObj, shell)) {
            continue;
          }
          const subShell = ['powershell', 'pwsh'].includes(program) ? 'powershell' : 'bash';
          const deny = structuralDecision(code, cwd, subShell, depth + 1);
          if (deny) return deny;
          // A path piped into the script is a deletion target (`echo D:/Backups/x | node -e '...readFileSync(0)...'`).
          // Do not skip it: the previous revision continued here and allowed a protected path that main blocks.
          if (tokens.piped && !READ_ONLY.has(program)) {
            for (const candidate of upstream) {
              const pipedDeny = targetDecision(candidate, cwd);
              if (pipedDeny) return pipedDeny;
            }
          }
          continue;
        }
      }
      const line = tokens.slice(i).join(' ');
      // A plain worktree removal was checked above and by git itself, so on its own it is no reason to check the paths.
      if (!DESTRUCTIVE.test(line.replace(PLAIN_WORKTREE_REMOVE, 'git WORKTREE-SAFE')) && !/^(?:os\.(?:remove|rename|unlink|rmdir)|fs\.(?:promises\.)?(?:rm|rmdir|unlink|rename)|shutil\.(?:rmtree|move))$/i.test(program)) continue;
      // 21 Nov 2026 (lane B): a read-only program's delete word is an argument, and a move that stays
      // inside one protected root onto a new name loses nothing. Neither is a deletion target.
      if (READ_ONLY.has(program) && !args.some(a => /\$|%\w+%|\{\}/.test(a))) continue;
      if (TEXT_WRITERS.has(program)) continue;
      if (moveWithinProtected(program, args, cwd)) continue;
      const targets = deletionTargets(program, args, line);
      // Paths from earlier in a pipeline reach only a program that acts on its input (`ls x | rm`), not a
      // search such as `Get-ChildItem C:/Users/joshs/Backups | Select-String del`.
      if (tokens.piped && !READ_ONLY.has(program)) targets.push(...upstream);
      // A target held in a variable cannot be resolved: sweep the current statement, any bound variable
      // references (falling back to unscoped eval/Set-Variable paths only for unbound variables), and active loops.
      if (args.some(a => /\$|%\w+%|\{\}/.test(a))) {
        // References come from the raw statement: tokenizing splits `${b}` into pieces and would lose the name.
        const varRefs = [...stmt.matchAll(/(?:\$env:|\$\{?|\b%)([A-Za-z_]\w*)/gi)].map(m => m[1].toLowerCase());
        const varPaths = varRefs.flatMap(v => (assignedVars.has(v) ? assignedVars.get(v) : unscopedAssignPaths));
        targets.push(...stmtPaths, ...varPaths, ...loopStack.flat());
      }
      for (const candidate of targets) {
        const deny = targetDecision(candidate, cwd);
        if (deny) return deny;
      }
    }
    if (!opensLoop && closesLoop && loopStack.length) loopStack.pop();
  }
  return null;
}

function realPathFor(p) {
  if (!p) return null;
  const norm = s => s.replaceAll('\\', '/').replace(/^\/\/\?\//, '').replace(/\/+$/, '');
  try {
    return norm(realpathSync(p));
  } catch {
    let cur = p;
    const tail = [];
    for (let i = 0; i < 32; i++) {
      const parent = path.posix.dirname(cur);
      if (!parent || parent === cur) break;
      tail.unshift(path.posix.basename(cur));
      cur = parent;
      try {
        const base = norm(realpathSync(cur));
        return base ? `${base}/${tail.join('/')}` : null;
      } catch {}
    }
    return null;
  }
}

// G4: a single checkout folder (it holds .git itself; not a folder of checkouts, not D:/Worktrees or D:/Repos)
// may be removed once a fresh save holds its working copy and every branch.
function savedCheckoutFolder(p) {
  try { return !!p && statSync(p).isDirectory() && hasGit(p) && checkoutSaved(p); } catch { return false; }
}

function targetDecision(candidate, cwd) {
  const p = absolutePath(candidate, cwd)?.replace(/\/+$/, '');
  const realP = realPathFor(p);
  // A relative target (`cd D:/secrets && rm a.txt`) is checked after it is resolved, too.
  if (p && (TARGET_ONLY.test(p) || PROTECTED.test(p))) return PROTECTED_REASON;
  if (realP && realP !== p && (TARGET_ONLY.test(realP) || PROTECTED.test(realP))) return PROTECTED_REASON;
  if (isCheckoutRoot(candidate, cwd) && !savedCheckoutFolder(p)) return needSave(WORKTREE_REASON, p);
  if (realP && realP !== p && isCheckoutRoot(realP, cwd) && !savedCheckoutFolder(realP)) return needSave(WORKTREE_REASON, realP);
  return null;
}

function literalArchiveSource(command, shell) {
  if (shell !== 'powershell' || /[$`%*?\[\]{}();|&\r\n#]/.test(command)) return null;
  // Exactly the two named operands: no wrappers, switches, wildcard expansion or overwrite flags.
  const literal = String.raw`(?:'[^']*'|"[^"]*"|[^\s'"]+)`;
  const match = new RegExp(String.raw`^\s*(?:Move-Item|Microsoft\.PowerShell\.Management\\Move-Item)\s+-LiteralPath\s+(${literal})\s+-Destination\s+(${literal})\s*$`, 'i').exec(command);
  if (!match) return null;
  const operands = match.slice(1).map(value => /^["']/.test(value) ? value.slice(1, -1) : value);
  if (operands.some(value => !/^[A-Za-z]:[\\/]/.test(value) || /:/.test(value.slice(2)))) return null;
  const destination = absolutePath(operands[1], null);
  if (!/^(?:C:\/Users\/joshs|D:)\/Backups\/.+/i.test(destination ?? '')) return null;
  // A present/unknown destination could replace protected work or move into an existing folder.
  try { lstatSync(destination); return null; } catch (error) { if (error.code !== 'ENOENT') return null; }
  return operands[0];
}

// Paths a deleting/moving command may act on: its plain arguments plus absolute paths written inside
// code (e.g. node -e "fs.rmSync('D:/Worktrees/x')"). `find` acts on its start folder only when no
// filter narrows what it deletes.
const EMBEDDED_PATH = /(?:(?:[\\/]{2,}[?.][\\/]+)?[A-Za-z]:[\\/]+|\/(?:mnt\/)?[a-z]\/|~[\\/])[^\s"'`;&|,()<>[\]{}]*|\.(?:claude|codex)[\\/]+worktrees[^\s"'`;&|,()<>[\]{}]*/g;
const CODE_DELETE = /\[(?:System\.)?IO\.(?:Directory|File)\]::(?:Delete|Move)|rmtree|rmSync|rmdirSync|unlinkSync|renameSync|rimraf|shutil\.move|os\.(?:remove|rename|unlink|rmdir)|\.unlink\s*\(|\.rmdir\s*\(|\bfs\.(?:promises\.)?(?:rm|rmdir|unlink|rename)\s*\(|\bpromises\.(?:rm|rmdir|unlink|rename)\s*\(|\bfs(?:\.promises)?\s*\[\s*['"](?:rm|rmSync|rmdir|rmdirSync|unlink|unlinkSync|rename|renameSync)['"]\s*\]\s*\(|(?:\b|\.)promises\s*\[\s*['"](?:rm|rmdir|unlink|rename)['"]\s*\]\s*\(/i;
function deletionTargets(program, args, line) {
  let plain = args.filter(a => a && !/^-/.test(a));
  if (program === 'find') {
    if (args.some(a => /^-(?:i?name|i?path|i?regex|type|mtime|mmin|newer|size|empty|wholename)$/.test(a))) return [];
    plain = args.slice(0, Math.max(0, args.findIndex(a => a.startsWith('-')))).filter(Boolean);
    if (!args.some(a => a.startsWith('-'))) plain = args;
  }
  return [...new Set([...plain, ...(line.match(EMBEDDED_PATH) ?? [])])].slice(0, 64);
}

function stringValues(value, out = [], depth = 0) {
  if (depth > 6 || out.length > 64) return out;
  if (typeof value === 'string') out.push(value);
  else if (value && typeof value === 'object') for (const item of Object.values(value)) stringValues(item, out, depth + 1);
  return out;
}

const TEMP_PATH = /(?:^|\/)(?:temp|tmp)(?:\/|$)/i;
// A worktree container (D:/Worktrees, D:/Repos, ~/.claude/worktrees, ~/.codex/worktrees) or a folder
// directly inside one. Matched even when the path does not exist, so the check needs no disk state.
// Codex keeps each checkout one level deeper (~/.codex/worktrees/<id>/<repo>).
const ROOT_SHAPE = /^[A-Za-z]:\/(?:Worktrees|Repos)(?:\/[^/]+)?$|\/\.claude\/worktrees(?:\/[^/]+)?$|\/\.codex\/worktrees(?:\/[^/]+){0,2}$/i;

const WORKTREE_ROOT = /^[A-Za-z]:\/Worktrees\/[^/]+\/[^/]+$/i;
const FILE_LOOKING = /\.[A-Za-z][A-Za-z0-9]{0,7}$/;

// Resolve a literal path argument to an absolute Windows path with forward slashes, or null when it
// is not a plain literal (variables, substitutions) or a relative path has no folder to resolve from.
function absolutePath(value, cwd) {
  if (typeof value !== 'string' || !value || value.length > 1024) return null;
  let p = value.trim();
  if (/%[0-9A-Fa-f]{2}/.test(p)) { try { p = decodeURIComponent(p); } catch {} }
  const home = homedir().replaceAll('\\', '/');
  p = p.replace(/^(?:~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)/i, home);
  p = p.replace(/^(?:\$env:LOCALAPPDATA|%LOCALAPPDATA%)(?=[\\/]|$)/i, `${home}/AppData/Local`);
  if (/[$`%]/.test(p) || p.includes('\n')) return null;
  p = p.replaceAll('\\', '/');
  p = p.replace(/^\/+[?.]\/+(?:UNC\/+)?/i, m => (/UNC\/+$/i.test(m) ? '//' : ''));
  const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
  if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
  if (/^[A-Za-z]:\//.test(p)) return path.win32.resolve(p).replaceAll('\\', '/');
  if (/^[A-Za-z]:/.test(p)) return null; // drive-relative
  // JOSA-1035: a POSIX path (~/x, /home/<user>/x) is kept as a normalised POSIX path so the home-rooted checks can match it.
  if (p.startsWith('/')) return p.startsWith('//') ? null : path.posix.normalize(p);
  const from = absolutePath(cwd, null);
  if (!from) return null;
  return from.startsWith('/') ? path.posix.resolve(from, p) : path.win32.resolve(from, p).replaceAll('\\', '/');
}

const hasGit = dir => { try { return existsSync(`${dir}/.git`); } catch { return false; } };
// True when the path is a whole checkout (it holds .git), a folder of checkouts, or a worktree container.
function isCheckoutRoot(value, cwd) {
  let candidate = value;
  // A bare "everything" glob acts on the folder itself.
  if (/(?:^|[\\/])(?:\*|\.\*|\*\.\*)$/.test(candidate)) candidate = candidate.replace(/[\\/]?(?:\*|\.\*|\*\.\*)$/, '') || '.';
  if (/[*?[]/.test(candidate)) return false;
  const p = absolutePath(candidate, cwd)?.replace(/\/+$/, '');
  if (!p || /^[A-Za-z]:$/.test(p)) return !!p; // a whole drive
  let stat = null;
  try { stat = statSync(p); } catch {}
  if (ROOT_SHAPE.test(p) && !stat?.isFile()) return true;
  // JOSA-1035: D:/Worktrees/<repo>/<name> is a worktree root. It blocks without reading the disk (no .git needed, even
  // when it does not exist). Only a file-looking name, or an existing folder inside a checkout, is ordinary work.
  if (WORKTREE_ROOT.test(p) && !stat?.isFile() && !FILE_LOOKING.test(p) && !(stat?.isDirectory() && !hasGit(p) && hasGit(path.posix.dirname(p)))) return true;
  if (!stat?.isDirectory() || TEMP_PATH.test(p)) return false;
  if (hasGit(p)) return true;
  try {
    let seen = 0;
    for (const entry of readdirSync(p, { withFileTypes: true })) {
      if (++seen > 500) break;
      if (entry.isDirectory() && hasGit(`${p}/${entry.name}`)) return true;
    }
  } catch {}
  return false;
}

// Josh, 13 Dec 2026 (batch A): git says "not a git repository" -> there is no uncommitted work or unpushed branch to lose, so clean/reset/checkout/branch-delete are allowed.
// Any other failure (unknown folder, git missing, timeout) still refuses. A custom --git-dir/--work-tree/GIT_DIR keeps today's strictness.
let gitCustomRepo = false; // set by gitDecision when the command names --git-dir/--work-tree
function notAGitRepo(dir) {
  if (!dir || gitCustomRepo || process.env.GIT_DIR || process.env.GIT_WORK_TREE) return false;
  try {
    execFileSync('git', ['-C', dir, 'rev-parse', '--is-inside-work-tree'], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], timeout: 5000,
      env: { ...process.env, LC_ALL: 'C', LANGUAGE: 'C', GIT_OPTIONAL_LOCKS: '0', GIT_TERMINAL_PROMPT: '0' } });
    return false;
  } catch (e) { return /not a git repository/i.test(String(e?.stderr || '')); }
}

function gitRead(dir, args, timeout = 5000) {
  try {
    return execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout, maxBuffer: 1_000_000,
      env: { ...process.env, GIT_OPTIONAL_LOCKS: '0', GIT_TERMINAL_PROMPT: '0' } });
  } catch { return null; }
}

// Commits on the branch that no other local branch and no remote-tracking ref holds.
function localBranchAtRisk(dir, name) {
  if (!dir || gitRead(dir, ['rev-parse', '--git-dir']) === null) return !notAGitRepo(dir);
  const branch = name.replace(/^refs\/heads\//, '');
  if (gitRead(dir, ['rev-parse', '--verify', '--quiet', `refs/heads/${branch}`]) === null) return false; // nothing to lose
  const count = gitRead(dir, ['rev-list', '--count', `refs/heads/${branch}`, '--not', '--remotes', `--exclude=${branch}`, '--branches']); // --exclude takes the name without refs/heads/
  return count === null || Number(count.trim()) !== 0;
}

// The remote branch's CURRENT tip (one live ls-remote) must be held locally and reachable from another
// branch or remote-tracking ref. A branch already gone from the remote has nothing to lose.
function remoteBranchAtRisk(dir, remote, name) {
  if (!dir || !remote) return true;
  if (notAGitRepo(dir)) return false;
  const branch = name.replace(/^refs\/heads\//, '');
  const listing = gitRead(dir, ['ls-remote', remote, `refs/heads/${branch}`], 20000);
  if (listing === null) return true;
  const sha = listing.split(/\r?\n/).map(l => l.split('\t')).find(([, ref]) => ref === `refs/heads/${branch}`)?.[0];
  if (!sha) return false;
  if (!/^[0-9a-f]{40}$/.test(sha) || gitRead(dir, ['cat-file', '-e', `${sha}^{commit}`]) === null) return true;
  const count = gitRead(dir, ['rev-list', '--count', sha, '--not', `--exclude=${remote}/${branch}`, '--remotes', '--branches']);
  return count === null || Number(count.trim()) !== 0;
}

// A checkout/restore over a folder, glob or the whole tree, when those paths have modified files.
function pathspecDiscards(dir, specs) {
  if (!dir) return true;
  if (notAGitRepo(dir)) return false;
  const wide = specs.some(s => /^(?:\.|\.\/|:\/|:\/\*|\*)$/.test(s) || /[*?[]/.test(s) || s.startsWith(':(') ||
    (() => { try { return statSync(absolutePath(s, dir) ?? '').isDirectory(); } catch { return false; } })());
  if (!wide) return false;
  const status = gitRead(dir, ['status', '--porcelain', '--untracked-files=no', '--', ...specs]);
  return status === null || status.trim() !== '';
}

// G4 (Josh, 19 Dec 2026): losing unpushed or uncommitted work is allowed once a fresh save exists (see
// save-before-delete.mjs); without one the old block stays and names the one-line save command. The guard only
// READS saves and never writes, pushes or runs the save itself. HARDSTOPS_NO_AUTOSAVE=1 restores the plain block.
function needSave(reason, dir) {
  if (!autosaveEnabled() || !dir) return reason;
  return `${reason} SAVE FIRST (then re-run the same command, no approval needed): ${saveCommand(dir)} . It copies every branch and the uncommitted files into Backups. Ignored files (such as .env) and nested git repositories are not in a save, so removing a whole folder that still holds them stays blocked: move them out (or push the nested repository) first. Only if that save fails, ask the user.`;
}
// True when the worktree's HEAD is detached and holds commits no branch, remote branch or fresh save has.
// Unreadable state counts as at risk (fail closed).
function detachedHeadAtRisk(dir) {
  const branch = gitRead(dir, ['symbolic-ref', '--quiet', 'HEAD']);
  if (branch && branch.trim()) return false;
  const head = gitRead(dir, ['rev-parse', '--verify', '--quiet', 'HEAD'])?.trim();
  if (!head) return true;
  if (commitsSaved(dir, [head])) return false;
  const count = gitRead(dir, ['rev-list', '--count', head, '--not', '--branches', '--remotes'])?.trim();
  return count !== '0';
}
function branchSaved(dir, name) {
  const sha = gitRead(dir, ['rev-parse', '--verify', '--quiet', `refs/heads/${name.replace(/^refs\/heads\//, '')}`]);
  return !!sha && commitsSaved(dir, [sha.trim()]);
}
function remoteBranchSaved(dir, remote, name) {
  const branch = name.replace(/^refs\/heads\//, '');
  const listing = gitRead(dir, ['ls-remote', remote, `refs/heads/${branch}`], 20000);
  const sha = listing?.split(/\r?\n/).map(l => l.split('\t')).find(([, ref]) => ref === `refs/heads/${branch}`)?.[0];
  return !!sha && commitsSaved(dir, [sha]);
}

function resolveWorktreeTarget(spec, dir, gitArgs = []) {
  const candidate = absolutePath(spec, dir);
  if (!candidate || existsSync(candidate) || !dir || !spec) return candidate;
  const normSpec = String(spec).replaceAll('\\', '/').replace(/\/+$/, '');
  if (!normSpec || /^[A-Za-z]:$|^\/?$/.test(normSpec)) return candidate;
  const list = gitRead(dir, [...gitArgs, 'worktree', 'list', '--porcelain']);
  if (!list) return candidate;
  const fold = process.platform === 'win32' ? s => s.toLowerCase() : s => s;
  const needle = fold(normSpec);
  const matches = list.split(/\r?\n/)
    .filter(line => line.startsWith('worktree '))
    .map(line => line.slice(9).replaceAll('\\', '/').replace(/\/+$/, ''))
    .filter(wt => fold(wt) === needle || fold(wt).endsWith('/' + needle));
  return matches.length === 1 ? matches[0] : candidate;
}

// The words git itself receives. A redirection (`2>/dev/null`, `> out.txt`, `2>$null`, `path>file`) or a trailing comment
// is not an operand; counting one as a second path left the real worktree unchecked. `marks` comes from segments(): a quoted
// '#h' or 'a>b' is an ordinary word.
function withoutRedirections(args, marks) {
  const out = [];
  for (let k = 0; k < args.length; k++) {
    if (marks[k].comment) break;
    const at = marks[k].redirect;
    if (at < 0) { out.push(args[k]); continue; }
    const before = args[k].slice(0, at);
    if (before && !/^(?:\d+|\*)$/.test(before)) out.push(before);
    if (/^[<>]+$/.test(args[k].slice(at))) k++; // the file name is the next word
  }
  return out;
}

const SHORT_FLAGS = f => /^-[A-Za-z]+$/.test(f);
function gitDecision(args, cwd, envRepo, marks) {
  // 19 Dec 2026 guard strip: git worktree remove/move, branch delete, clean, reset --hard and whole-folder
  // Kept on 19 Dec 2026 (guard strip): these lose unpushed or uncommitted work, an irreversible delete (core 7).
  let i = 0, dir = cwd, gitDirRaw = null;
  gitCustomRepo = envRepo || args.some(a => /^--(?:git-dir|work-tree)(?:=|$)/.test(a));
  while (i < args.length && args[i].startsWith('-')) {
    const a = args[i];
    if (a === '-C') { dir = absolutePath(args[i + 1] ?? '', dir); i += 2; continue; }
    if (a.startsWith('-C') && a.length > 2) { dir = absolutePath(a.slice(2), dir); i++; continue; }
    if (a === '--git-dir') { gitDirRaw = args[i + 1] ?? ''; i += 2; continue; }
    if (a.startsWith('--git-dir=')) { gitDirRaw = a.slice(10); i++; continue; }
    if (['-c', '--work-tree', '--namespace', '--config-env', '--exec-path'].includes(a)) { i += 2; continue; }
    i++;
  }
  const sub = args[i], rest = args.slice(i + 1);
  const flags = rest.filter(a => a.startsWith('-')), plain = rest.filter(a => !a.startsWith('-'));
  if (sub === 'worktree') {
    const words = withoutRedirections(rest, marks.slice(i + 1));
    if (words[0] === 'move') return WORKTREE_REASON;
    if (words[0] !== 'remove') return null;
    const endOfOptions = words.indexOf('--');
    const options = endOfOptions < 0 ? words.slice(1) : words.slice(1, endOfOptions);
    const paths = options.filter(a => !a.startsWith('-')).concat(endOfOptions < 0 ? [] : words.slice(endOfOptions + 1));
    const gitDirArgs = gitDirRaw ? ['--git-dir', absolutePath(gitDirRaw, dir) ?? gitDirRaw] : [];
    const targets = paths.map(p => resolveWorktreeTarget(p, dir, gitDirArgs));
    const target = targets.length === 1 ? targets[0] : null;
    // A forcing flag counts wherever it stands, even after a # or a redirection: misreading one there would drop the save.
    const forced = [...options, ...rest].some(a => (a.startsWith('--f') && '--force'.startsWith(a)) || (SHORT_FLAGS(a) && a.includes('f')));
    if (forced) {
      return target && existsSync(target) && worktreeRemovalSaved(target) ? null : needSave(WORKTREE_REASON, target);
    }
    // Git refuses dirty working copies but can discard ignored files and a detached HEAD. More than one word may be a
    // variable or an option value this parser cannot tell from a path, so each one that is a folder is checked.
    for (const wt of targets) {
      if (!wt || !existsSync(wt)) continue;
      const atRisk = worktreeIgnoredContentAtRisk(wt);
      if (atRisk) return `BLOCKED: removing this worktree may discard local-only ignored files or a nested repository. ${atRisk}`;
      if (detachedHeadAtRisk(wt)) return needSave(WORKTREE_REASON, wt);
    }
    // The last word is checked for a detached HEAD even when it looked like part of a comment or a redirection.
    const last = plain.length > 1 ? absolutePath(plain[plain.length - 1], dir) : null;
    if (last && existsSync(`${last}/.git`) && detachedHeadAtRisk(last)) return needSave(WORKTREE_REASON, last);
    return null;
  }
  if (sub === 'branch') {
    const deleting = flags.some(f => f === '--delete' || (SHORT_FLAGS(f) && /[dD]/.test(f)));
    if (!deleting || flags.some(f => f === '--remotes' || (SHORT_FLAGS(f) && f.includes('r')))) return null; // -r: tracking refs only
    return plain.some(name => localBranchAtRisk(dir, name) && !branchSaved(dir, name)) ? needSave(BRANCH_REASON, dir) : null;
  }
  if (sub === 'update-ref' && rest.includes('-d')) {
    const ref = plain[0] ?? '';
    return ref.startsWith('refs/heads/') && localBranchAtRisk(dir, ref) && !branchSaved(dir, ref) ? needSave(BRANCH_REASON, dir) : null;
  }
  if (sub === 'push') {
    const deleting = flags.some(f => f === '--delete' || f === '-d');
    const colon = plain.slice(1).filter(a => a.startsWith(':') && a.length > 1);
    if (!deleting && !colon.length) return null;
    const [remote, ...refs] = plain;
    const branches = deleting ? refs : colon.map(a => a.slice(1));
    if (!branches.length) return null;
    return branches.some(b => remoteBranchAtRisk(dir, remote, b) && !remoteBranchSaved(dir, remote, b)) ? needSave(BRANCH_REASON, dir) : null;
  }
  if (sub === 'clean') {
    if (!flags.some(f => f === '--force' || (SHORT_FLAGS(f) && f.includes('f')))) return null;
    if (!dir) return DISCARD_REASON;
    if (notAGitRepo(dir)) return null;
    const ignoredToo = rest.some(a => SHORT_FLAGS(a) && /[xX]/.test(a)); // ignored files are not in a save
    const dry = ['clean', '-n'];
    for (let k = 0; k < rest.length; k++) {
      const a = rest[k];
      if (a === '-e' || a === '--exclude') { dry.push(a, rest[++k] ?? ''); continue; }
      if (a.startsWith('--exclude=')) { dry.push(a); continue; }
      if (SHORT_FLAGS(a)) { for (const letter of a.slice(1)) if ('dxX'.includes(letter)) dry.push(`-${letter}`); continue; }
      if (a.startsWith('-')) continue;
      dry.push(a);
    }
    const out = gitRead(dir, dry); // dry run: lists exactly what clean would remove
    return out === null || out.trim() !== '' ? (!ignoredToo && workingCopySaved(dir) ? null : needSave(DISCARD_REASON, dir)) : null;
  }
  if (sub === 'reset') {
    if (!rest.includes('--hard')) return null;
    if (!dir) return DISCARD_REASON;
    if (notAGitRepo(dir)) return null;
    const status = gitRead(dir, ['status', '--porcelain', '--untracked-files=no']);
    return status === null || status.trim() !== '' ? (workingCopySaved(dir) ? null : needSave(DISCARD_REASON, dir)) : null;
  }
  if (sub === 'checkout') {
    const dash = rest.indexOf('--');
    const specs = dash >= 0 ? rest.slice(dash + 1) : (plain.length && plain.every(a => a === '.' || a === ':/') ? plain : null);
    return specs?.length && pathspecDiscards(dir, specs) && !workingCopySaved(dir) ? needSave(DISCARD_REASON, dir) : null;
  }
  if (sub === 'restore') {
    if (rest.some(a => a === '--staged' || a === '-S') && !rest.some(a => a === '--worktree' || a === '-W')) return null;
    const specs = [];
    for (let k = 0; k < rest.length; k++) {
      const a = rest[k];
      if (a === '-s' || a === '--source') { k++; continue; }
      if (a.startsWith('-')) continue;
      specs.push(a);
    }
    return specs.length && pathspecDiscards(dir, specs) && !workingCopySaved(dir) ? needSave(DISCARD_REASON, dir) : null;
  }
  return null;
}
