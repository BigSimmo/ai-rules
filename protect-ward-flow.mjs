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
import { existsSync, lstatSync, readdirSync, statSync } from 'node:fs';
import { homedir } from 'node:os';
import path from 'node:path';

// Fast pre-filter only: it decides nothing, it skips the full checks when no destructive word appears.
const DESTRUCTIVE_STEM = /rm|shred|unlink|del|erase|remove|prune|branch|clean|reset|checkout|restore|push|update-ref|find|truncate|mv|move|rename|trash|purge|robocopy|rimraf|discard|uncommitted|(?:^|[^A-Za-z0-9])(?:rd|ri|ren|rni|mi)(?:[^A-Za-z0-9]|$)/i;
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
  String.raw`git\s+worktree\s+(remove|prune|move)`,
  // Flag forms stay inside one command: `[^;&|\s]` stops a match at the next ; & or |.
  String.raw`git\s+branch\s+([^;&|\s]+\s+)*(-[a-zA-Z]*[dD][a-zA-Z]*|--delete)(\s|$)`,
  String.raw`git\s+clean`, String.raw`git\s+reset\s+--hard`, String.raw`git\s+checkout\s+--`, String.raw`git\s+checkout\s+(?:\S+\s+)*(?:\.|:/)(\s|$)`,
  String.raw`git\s+restore`, String.raw`git\s+push\s[^;&|]*--delete`, String.raw`git\s+push([^;&|]*)?\s-d(\s|$)`,
  String.raw`git\s+push\s[^;&|]*\s:\S`, String.raw`git\s+update-ref\s+-d`,
  String.raw`find\s[^;&|]*-delete`, String.raw`find\s[^;&|]*-exec\s+rm`, String.raw`truncate\s+-s\s*0`,
  // Codex apply_patch deletes and renames files with these header lines.
  String.raw`^\s*\*\*\*\s+(Delete File|Move to):`,
  // `git apply` diffs say the same thing in git's own words.
  String.raw`^\s*deleted file mode\s`, String.raw`^\s*rename (from|to)\s`,
  String.raw`(^|\s)mv\s`,
  String.raw`\[(System\.)?IO\.(Directory|File)\]::(Delete|Move)`, String.raw`robocopy[^;&|]*/(mir|purge|mov|move)(\s|$)`,
  'rimraf', 'rmtree', 'rmSync', 'rmdirSync', 'unlinkSync', 'renameSync',
].join('|'), 'i');
const STRUCTURED_DESTRUCTIVE = /[Dd]elete|[Rr]emove|[Rr]ename|[Tt]rash|[Mm]ove([^a-zA-Z]|$)|[Uu]nlink|[Ee]rase|[Pp]urge/i;
const GIT_OPTIONS = /git(\.exe)?(\s+(-C|-c|--git-dir|--work-tree|--namespace)(\s+|=)("[^"]*"|'[^']*'|\S+)|\s+(--no-pager|-P|-p|--paginate|--bare|--no-replace-objects|--literal-pathspecs))+\s+/gi;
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
const TARGET_ONLY = new RegExp(String.raw`^${HOME}/(?:ai-rules|LocalNotes|\.claude|\.codex)$|/\.claude/projects(?:/[^/]+)?$`, 'i');
// 8 Nov 2026 overhaul: plain `git worktree remove`/`prune` are allowed (git refuses a dirty worktree and
// the branch keeps its commits). Forced removal and moves stay blocked.
const WORKTREE_GIT = /git\s+worktree\s+(move|remove\s+[^;&|\n]*(-f\b|--force))/i;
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
      /(?:^|\s)(?:-m|--message|-Pattern)\s+$/i.test(p);
  });
  for(const {start,end} of edits.reverse())text=text.slice(0,start)+'PROSE'+text.slice(end);
  return text;
}
// Reversible, version-controlled changes that read like deletions.
const REVERSIBLE = [[/git\s+worktree\s+(remove|prune)(?![^;&|\n]*(\s-f\b|--force))[^;&|\n]*/g, 'git WORKTREE-SAFE'], [/git\s+restore\s+--staged/g, 'git UNSTAGE-ONLY'], [/git\s+mv(\s)/g, 'git TRACKED-RENAME$1'], [/\b(npm|pnpm|yarn)\s+(rm|remove|uninstall|un|r)(\s|$)/g, '$1 PACKAGE-REMOVE$3']];
// Anchored to the start of the whole command. The PowerShell form exists because `NAME=1 cmd` is a
// syntax error there, which made the advertised override unusable from the PowerShell tool.
const OVERRIDE = /^\s*(CLAUDE_ALLOW_PROTECTED_DELETE=1\s|\$env:CLAUDE_ALLOW_PROTECTED_DELETE\s*=\s*["']?1["']?\s*;)/;

const WORKTREE_REASON = 'BLOCKED: this command deletes or moves a whole git worktree or repository checkout (or a folder of them), or force-removes a worktree. Worktree removal has destroyed in-use work on this machine twice (2026-08-21), because a sweeping session cannot tell which worktrees other live chats are holding. A worktree can hold unpushed branches or uncommitted work that exists nowhere else. Deleting or moving individual files inside a checkout is allowed; plain `git worktree remove <path>` is allowed (git refuses a dirty worktree).';
const PROTECTED_REASON = 'BLOCKED: this command deletes or moves a protected root: Josh\'s Backups, D:/secrets, D:/Backups, D:/Archive, a Claude memory folder, BasicMemory, the rule master (ai-rules, global-rules.md), or a local-only folder with no git copy (D:/Ward Flow, D:/Ward-Flow-Mockups, D:/CarePlanHandoff). These have no remote copy to restore from.';
const BRANCH_REASON = 'BLOCKED: this deletes a branch whose commits exist on no other branch or remote (or the hook could not confirm that they do). Unpushed commits deleted with the branch are unrecoverable in practice. Push the branch first, or for a remote branch run `git fetch` and make sure its commits are on another branch.';
const DISCARD_REASON = 'BLOCKED: this git command would throw away uncommitted work (git clean with files to remove, reset --hard with local changes, or a whole-folder checkout/restore over modified files), or the hook could not check. Commit, stash or back up the changes first. Restoring a single named file is allowed.';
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

// Share the established patch-body treatment; do not infer PowerShell here-string dataflow.
// A body can be captured, wrapped or piped into execution later in the same request.
export function prepareCommandForInspection(text, wholeIsPatch, shell) {
  return stripPatchBodies(text, wholeIsPatch, shell);
}

const EXECUTION_TOOL = /^(?:Bash|PowerShell|run_terminal_command|exec_command|functions\.exec_command|mcp__Windows-MCP__PowerShell|mcp__(?:plugin_desktop-commander_desktop-commander|desktop-commander|desktop_commander|Desktop_Commander)__start_process)$/;
const MALFORMED_EXECUTION_TOOL = /"(?:tool_name|toolName)"\s*:\s*"(?:Bash|PowerShell|run_terminal_command|exec_command|functions\.exec_command|mcp__Windows-MCP__PowerShell|mcp__(?:plugin_desktop-commander_desktop-commander|desktop-commander|desktop_commander|Desktop_Commander)__start_process)"(?:\s*[,}]|\s*$)/;
export const MAX_EXECUTABLE_CHARS = 64_000;
const ENVELOPE_REASON = 'BLOCKED: this execution request cannot be safely inspected. Send a valid hook/tool object with one supported string command, split executable source above 64000 characters into reviewable steps, and use the supported file/patch route for literal content. No command was run and no approval assertion changes this inspection requirement.';

// Preserve the original executable-field compatibility, with one selection for every guard.
// `shell` describes the interpreter; it cannot replace missing executable source.
export function executionCommandInput(input) {
  const fields = ['command','script','cmd','code','powershell'];
  const values = fields.filter(key => input[key] !== undefined && input[key] !== null).map(key => input[key]);
  return {command:values[0], conflicting:values.some(value => value !== values[0])};
}

export function inspectionShellKind(tool, input) {
  return /powershell/i.test(tool) || /powershell|pwsh/i.test(input.shell || '') ||
    (['exec_command','functions.exec_command'].includes(tool) && !input.shell && process.platform === 'win32') ? 'powershell' : 'bash';
}

function executionEnvelopeDecision(payload) {
  const tool = payload?.tool_name ?? payload?.toolName;
  if (typeof tool !== 'string' || !EXECUTION_TOOL.test(tool)) return null;
  const input = payload.tool_input ?? payload.toolInput;
  if (!input || typeof input !== 'object' || Array.isArray(input)) return ENVELOPE_REASON;
  const {command, conflicting} = executionCommandInput(input);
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

/** Returns the denial reason, or null to allow. `raw` is the hook's stdin text. */
export function protectDecision(raw) {
  if (typeof raw !== 'string' || !raw) return null;
  let payload = null;
  try { payload = JSON.parse(raw); } catch {
    if (MALFORMED_EXECUTION_TOOL.test(raw)) return ENVELOPE_REASON;
  }
  const envelopeDeny = executionEnvelopeDecision(payload);
  if (envelopeDeny) return envelopeDeny;
  if (!raw.includes('\\u') && !raw.includes('\\U') && !DESTRUCTIVE_STEM.test(raw)) return null;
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
    if (EXECUTION_TOOL.test(toolName)) commandText = executionCommandInput(input).command;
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
  if (OVERRIDE.test(commandText)) return null;
  let executable = '';
  let shell = 'bash';
  if (!structured) {
    shell = inspectionShellKind(toolName, input);
    const prepared = prepareCommandForInspection(commandText, toolName === 'apply_patch', shell);
    commandText = prepared.stripped; executable = prepared.executable;
  }

  // Worktree tools (ExitWorktree, ccd clean_up/discard_kept_worktree) name no path: block the forms
  // that throw away uncommitted work.
  if (structured && /worktree/i.test(toolName) && /"discard_changes":true|"include_uncommitted":true|discard_kept/i.test(commandText)) return WORKTREE_REASON + OVERRIDE_NOTE;

  let scan = commandText;
  if (!structured) {
    scan = perLine(scan, line => line.replace(/^\s*#.*$/, ''));
    scan = stripProse(scan, shell);
  }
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
  if (!anyLine(scan, DESTRUCTIVE) && !(structured && anyLine(scan, STRUCTURED_DESTRUCTIVE))) return null;

  if (anyLine(gitNormalised, WORKTREE_GIT)) return WORKTREE_REASON + OVERRIDE_NOTE;
  // Protected roots count when the command names them or the tool's own folder is inside them.
  // The session folder alone never makes a command protected (17 Nov 2026).
  const archiveSource = !structured ? literalArchiveSource(commandText, shell) : null;
  const named = [archiveSource ?? commandText, archiveSource ?? gitNormalised, toolCwd].join('\n');
  if (anyLine(named, PROTECTED)) return PROTECTED_REASON + OVERRIDE_NOTE;
  // Relative paths resolve against the tool's folder, else the session folder.
  const base = toolCwd.split('\n')[0] || sessionCwd;
  if (structured) {
    for (const value of stringValues(rawToolInput)) {
      const deny = targetDecision(value, base);
      if (deny) return deny + OVERRIDE_NOTE;
    }
    return null;
  }
  // Only this proven one-command archive drops its new destination from deletion targets.
  // Source/checkouts still go through the same structural checks; other guards see the original.
  const structuralInput = archiveSource === null ? scanForStructure : `Move-Item -LiteralPath '${archiveSource}'`;
  const deny = structuralDecision(structuralInput, base, shell, 0);
  return deny ? deny + OVERRIDE_NOTE : null;
}

// ---- Structural checks (17 Nov 2026) -------------------------------------------------------------
// Tokenise one shell command line into segments without evaluating anything. Quotes group words;
// separators inside quotes are data. In Bash a backslash escapes the next character except before a
// letter or digit (kept literal so a Windows path such as D:\Worktrees\x stays recognisable).
function segments(text, shell) {
  // Each segment records whether it reads a pipe from the previous one (`a | b`, not `a || b`).
  const out = []; let tokens = [], token = '', quote = '', has = false, piped = false;
  const flush = () => { if (has) { tokens.push(token); token = ''; has = false; } };
  const end = () => { flush(); if (tokens.length) { tokens.piped = piped; out.push(tokens); tokens = []; } };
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
    token += c; has = true;
  }
  end();
  return out;
}

const WRAPPERS = new Set(['sudo', 'command', 'exec', 'then', 'do', 'if', 'else', 'elif', 'time', 'nohup', 'env', '&', '.', 'call']);
const CD = new Set(['cd', 'set-location', 'sl', 'pushd', 'chdir', 'push-location']);
const SHELLS = new Set(['bash', 'sh', 'zsh', 'powershell', 'pwsh', 'cmd']);

function structuralDecision(text, base, shell, depth) {
  if (depth > 2) return null;
  // Delete calls written as code ([IO.Directory]::Delete('x'), shutil.rmtree, fs.rmSync) can span
  // several shell segments, so their whole line is searched for absolute paths.
  for (const line of lines(text)) {
    if (!CODE_DELETE.test(line)) continue;
    for (const candidate of line.match(EMBEDDED_PATH) ?? []) { const deny = targetDecision(candidate, base); if (deny) return deny; }
  }
  let cwd = base, pipeline = [];
  for (const tokens of segments(text, shell)) {
    // Paths named earlier in the same pipeline reach a later deleting command (`ls x | xargs rm -rf`).
    if (!tokens.piped) pipeline = [];
    const upstream = pipeline;
    pipeline = [...pipeline, ...tokens.filter(t => !t.startsWith('-')), ...(tokens.join(' ').match(EMBEDDED_PATH) ?? [])].slice(-64);
    let i = 0;
    while (i < tokens.length && (WRAPPERS.has(tokens[i].toLowerCase()) || /^\w+=/.test(tokens[i]) || /^\$env:\w+=/i.test(tokens[i]))) i++;
    if (i >= tokens.length) continue;
    const program = path.win32.basename(path.posix.basename(tokens[i])).toLowerCase().replace(/\.exe$/, '');
    const args = tokens.slice(i + 1);
    if (CD.has(program)) { const target = args.find(t => !t.startsWith('-')); if (target) cwd = absolutePath(target, cwd) ?? cwd; continue; }
    if (program === 'git') { const deny = gitDecision(args, cwd); if (deny) return deny; continue; }
    if (SHELLS.has(program)) {
      const at = args.findIndex(t => ['-c', '-command', '/c', '/k'].includes(t.toLowerCase()));
      if (at >= 0) {
        const deny = structuralDecision(args.slice(at + 1).join(' '), cwd, ['powershell', 'pwsh'].includes(program) ? 'powershell' : 'bash', depth + 1);
        if (deny) return deny;
        continue;
      }
    }
    const line = tokens.slice(i).join(' ');
    if (!DESTRUCTIVE.test(line)) continue;
    const targets = deletionTargets(program, args, line);
    if (tokens.piped) targets.push(...upstream);
    // A target held in a variable cannot be resolved: consider every absolute path in the request.
    if (args.some(a => /\$|%\w+%|\{\}/.test(a))) targets.push(...(text.match(EMBEDDED_PATH) ?? []));
    for (const candidate of targets) {
      const deny = targetDecision(candidate, cwd);
      if (deny) return deny;
    }
  }
  return null;
}

function targetDecision(candidate, cwd) {
  const p = absolutePath(candidate, cwd)?.replace(/\/+$/, '');
  // A relative target (`cd D:/secrets && rm a.txt`) is checked after it is resolved, too.
  if (p && (TARGET_ONLY.test(p) || PROTECTED.test(p))) return PROTECTED_REASON;
  return isCheckoutRoot(candidate, cwd) ? WORKTREE_REASON : null;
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
const EMBEDDED_PATH = /(?:[A-Za-z]:[\\/]|\/(?:mnt\/)?[a-z]\/|~[\\/])[^\s"'`;&|,()<>[\]{}]*|\.(?:claude|codex)[\\/]+worktrees[^\s"'`;&|,()<>[\]{}]*/g;
const CODE_DELETE = /\[(?:System\.)?IO\.(?:Directory|File)\]::(?:Delete|Move)|rmtree|rmSync|rmdirSync|unlinkSync|renameSync|rimraf|shutil\.move|os\.(?:remove|rename|unlink|rmdir)/i;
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

// Resolve a literal path argument to an absolute Windows path with forward slashes, or null when it
// is not a plain literal (variables, substitutions) or a relative path has no folder to resolve from.
function absolutePath(value, cwd) {
  if (typeof value !== 'string' || !value || value.length > 1024) return null;
  let p = value.trim();
  if (/%[0-9A-Fa-f]{2}/.test(p)) { try { p = decodeURIComponent(p); } catch {} }
  const home = homedir().replaceAll('\\', '/');
  p = p.replace(/^(?:~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)/i, home);
  if (/[$`%]/.test(p) || p.includes('\n')) return null;
  p = p.replaceAll('\\', '/');
  const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
  if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
  if (/^[A-Za-z]:\//.test(p)) return path.win32.resolve(p).replaceAll('\\', '/');
  if (/^[A-Za-z]:/.test(p) || p.startsWith('/')) return null; // drive-relative or unknown POSIX root
  const from = absolutePath(cwd, null);
  return from ? path.win32.resolve(from, p).replaceAll('\\', '/') : null;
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

function gitRead(dir, args, timeout = 5000) {
  try {
    return execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'], timeout, maxBuffer: 1_000_000,
      env: { ...process.env, GIT_OPTIONAL_LOCKS: '0', GIT_TERMINAL_PROMPT: '0' } });
  } catch { return null; }
}

// Commits on the branch that no other local branch and no remote-tracking ref holds.
function localBranchAtRisk(dir, name) {
  if (!dir || gitRead(dir, ['rev-parse', '--git-dir']) === null) return true;
  const branch = name.replace(/^refs\/heads\//, '');
  if (gitRead(dir, ['rev-parse', '--verify', '--quiet', `refs/heads/${branch}`]) === null) return false; // nothing to lose
  const count = gitRead(dir, ['rev-list', '--count', `refs/heads/${branch}`, '--not', '--remotes', `--exclude=${branch}`, '--branches']); // --exclude takes the name without refs/heads/
  return count === null || Number(count.trim()) !== 0;
}

// The remote branch's CURRENT tip (one live ls-remote) must be held locally and reachable from another
// branch or remote-tracking ref. A branch already gone from the remote has nothing to lose.
function remoteBranchAtRisk(dir, remote, name) {
  if (!dir || !remote) return true;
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
  const wide = specs.some(s => /^(?:\.|\.\/|:\/|:\/\*|\*)$/.test(s) || /[*?[]/.test(s) || s.startsWith(':(') ||
    (() => { try { return statSync(absolutePath(s, dir) ?? '').isDirectory(); } catch { return false; } })());
  if (!wide) return false;
  const status = gitRead(dir, ['status', '--porcelain', '--untracked-files=no', '--', ...specs]);
  return status === null || status.trim() !== '';
}

const SHORT_FLAGS = f => /^-[A-Za-z]+$/.test(f);
function gitDecision(args, cwd) {
  let i = 0, dir = cwd;
  while (i < args.length && args[i].startsWith('-')) {
    const a = args[i];
    if (a === '-C') { dir = absolutePath(args[i + 1] ?? '', dir); i += 2; continue; }
    if (a.startsWith('-C') && a.length > 2) { dir = absolutePath(a.slice(2), dir); i++; continue; }
    if (['-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--exec-path'].includes(a)) { i += 2; continue; }
    i++;
  }
  const sub = args[i], rest = args.slice(i + 1);
  const flags = rest.filter(a => a.startsWith('-')), plain = rest.filter(a => !a.startsWith('-'));
  if (sub === 'worktree') {
    if (rest[0] === 'move' || (rest[0] === 'remove' && rest.some(a => a === '--force' || (SHORT_FLAGS(a) && a.includes('f'))))) return WORKTREE_REASON;
    return null;
  }
  if (sub === 'branch') {
    const deleting = flags.some(f => f === '--delete' || (SHORT_FLAGS(f) && /[dD]/.test(f)));
    if (!deleting || flags.some(f => f === '--remotes' || (SHORT_FLAGS(f) && f.includes('r')))) return null; // -r: tracking refs only
    return plain.some(name => localBranchAtRisk(dir, name)) ? BRANCH_REASON : null;
  }
  if (sub === 'update-ref' && rest.includes('-d')) {
    const ref = plain[0] ?? '';
    return ref.startsWith('refs/heads/') && localBranchAtRisk(dir, ref) ? BRANCH_REASON : null;
  }
  if (sub === 'push') {
    const deleting = flags.some(f => f === '--delete' || f === '-d');
    const colon = plain.slice(1).filter(a => a.startsWith(':') && a.length > 1);
    if (!deleting && !colon.length) return null;
    const [remote, ...refs] = plain;
    const branches = deleting ? refs : colon.map(a => a.slice(1));
    if (!branches.length) return null;
    return branches.some(b => remoteBranchAtRisk(dir, remote, b)) ? BRANCH_REASON : null;
  }
  if (sub === 'clean') {
    if (!flags.some(f => f === '--force' || (SHORT_FLAGS(f) && f.includes('f')))) return null;
    if (!dir) return DISCARD_REASON;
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
    return out === null || out.trim() !== '' ? DISCARD_REASON : null;
  }
  if (sub === 'reset') {
    if (!rest.includes('--hard')) return null;
    if (!dir) return DISCARD_REASON;
    const status = gitRead(dir, ['status', '--porcelain', '--untracked-files=no']);
    return status === null || status.trim() !== '' ? DISCARD_REASON : null;
  }
  if (sub === 'checkout') {
    const dash = rest.indexOf('--');
    const specs = dash >= 0 ? rest.slice(dash + 1) : (plain.length && plain.every(a => a === '.' || a === ':/') ? plain : null);
    return specs?.length && pathspecDiscards(dir, specs) ? DISCARD_REASON : null;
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
    return specs.length && pathspecDiscards(dir, specs) ? DISCARD_REASON : null;
  }
  return null;
}
