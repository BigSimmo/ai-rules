// Live deletion guard for Claude Code and Codex (PreToolUse), run in-process by
// run-ward-shell-hook.mjs and ~/.codex/hooks/ward-boundary.mjs. Ported from
// ~/.claude/hooks/protect-ward-flow.sh (now frozen, never executed; read it for WHY each original
// rule exists), then hardened after an adversarial review on 2026-10-16. Existing behaviour and
// execution-envelope/literal-data distinctions are pinned by the maintained synthetic guard suites.
//
// Why the port (2026-10-16): the Bash version starts jq, sed and grep a dozen times per call, which
// took 2-7 s per checked command on this PC and came close to the hook timeout. This takes ~0.1 ms.
// Reject unsupported inputs on known execution routes; inspect other input lexically where possible.
// Unknown benign tools/data remain outside this guard. No command is executed; nothing is granted.

const DESTRUCTIVE_STEM = /rm|shred|unlink|del|erase|remove|prune|branch|clean|reset|checkout|restore|push|update-ref|find|truncate|mv|move|rename|trash|purge|robocopy|rimraf|discard|uncommitted|(?:^|[^A-Za-z0-9])(?:rd|ri|ren|rni|mi)(?:[^A-Za-z0-9]|$)/i;
// Fast pre-filter only: it decides nothing, it just skips the full checks when no protected word can
// be present. It must stay a superset of every full check below (including the worktree TOOL-NAME check,
// e.g. "ExitWorktree"), so it deliberately keeps plain substring matching. "development-system" was
// dropped (Stage 1, lane D): no full pattern ever used it, so it protected nothing. "secrets" was added.
const PROTECTED_STEM = /ward|worktree|nostalgic-vaughan|pr-2390-fix|care|claude-work|d--repos-database|outstanding-issues|backups|basicmemory|ai-rules|global-rules|localnotes|secrets/i;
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
  String.raw`git\s+clean`, String.raw`git\s+reset\s+--hard`, String.raw`git\s+checkout\s+--`,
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
const PROTECTED = new RegExp([
  // Ward names match from a name edge and may carry a suffix ("ward-flow-fix-x", "D--Repos-Ward-Flow").
  `${L}(?:ward-flow|ward_flow|wardflow|ward-management|ward-board)`, String.raw`${L}claude[/\\]+ward`,
  // 8 Nov 2026 overhaul: bare "ward"/"care plan" word matches removed (they blocked unrelated work).
  // wardquestions: branch claude/Wardquestions still exists. nostalgic-vaughan and pr-2390-fix still
  // exist on disk (D:/Worktrees/Database/pr-2390-fix and Claude project folders), so they stay.
  `${L}(?:wardquestions|ward-design|nostalgic-vaughan|pr-2390-fix|CarePlanHandoff)`,
  // Josh's own Backups folder, the Database project's Claude memory folder, the memory store and the
  // rule master. Narrow on purpose: a project's own "backups/", a Database scratchpad under
  // D:/Temp/claude, or a generated file in ai-rules (git-tracked) must not ask every time.
  String.raw`${L}joshs[/\\]+Backups${R}`, String.raw`\.claude[/\\]+projects[/\\]+D--Repos-Database[/\\]+memory`,
  `${L}BasicMemory`, String.raw`${L}global-rules\.md`, `${L}outstanding-issues`,
  // Stage 1 (lane D): the local secrets folder and everything in it, in Windows, drive-relative,
  // admin-share, Git Bash and WSL spellings. D:/Backups and D:/Ward Flow were added to the same rule
  // (Stage 1, lane F, under Josh's standing yes): both exist on disk and were unprotected.
  String.raw`${L}(?:D:[/\\]*|D\$[/\\]+|(?:/mnt/d|/d)[/\\]+)(?:secrets|Backups|Ward[ _-]Flow)${R}`,
].join('|'), 'i');
// Whole folders that are protected only when the command NAMES them as a target, not merely because
// it runs inside them: ai-rules has retained local history (deleting the folder loses that history)
// history) but `git restore core.md` inside it is routine.
const TARGET_ONLY = /joshs[/\\]+(ai-rules|LocalNotes)[/\\]*(["'\s;)]|$)|\.claude[/\\]+projects[/\\]+D--Repos-Database[/\\]*(["'\s;)]|$)/i;
// 8 Nov 2026 overhaul: plain `git worktree remove`/`prune` are allowed (git refuses a dirty worktree and
// the branch keeps its commits). Forced removal, moves and raw deletion of worktree folders stay blocked.
const WORKTREE = /\.claude[/\\]+worktrees|\.codex[/\\]+worktrees|D:[/\\]+Worktrees|\/d\/Worktrees|git\s+worktree\s+(move|remove\s+[^;&|\n]*(-f\b|--force))/i;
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

const WORKTREE_REASON = 'BLOCKED: this command deletes or moves a git worktree. Worktree removal has destroyed in-use work on this machine twice (2026-08-21), because a sweeping session cannot tell which worktrees other live chats are holding. A worktree can hold unpushed branches or uncommitted work that exists nowhere else.';
const PROTECTED_REASON = 'BLOCKED: this command deletes or moves protected work — Ward Flow source, tests, branches, handover and decision documents, Care Plan material, the standing rules, the memory store, or the backups. Unpushed branches and local-only documents have no remote copy to restore from. Older handover documents are protected too: they are the cold-start record of every decision the owner has made.';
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
  if (!raw.includes('\\u') && !raw.includes('\\U') && (!DESTRUCTIVE_STEM.test(raw) || !PROTECTED_STEM.test(raw))) return null;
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
  scan = perLine(scan, line => line.replace(GIT_OPTIONS, 'git '));
  const gitNormalised = scan;
  for (const [re, to] of REVERSIBLE) {
    if (re.source.includes('restore') && scan.includes('--worktree')) continue;
    scan = perLine(scan, line => line.replace(re, to));
  }
  if (!anyLine(scan, DESTRUCTIVE) && !(structured && anyLine(scan, STRUCTURED_DESTRUCTIVE))) return null;

  const scope = [commandText, gitNormalised, toolCwd, structured ? '' : sessionCwd].join('\n');
  if (anyLine(scope, WORKTREE)) return WORKTREE_REASON + OVERRIDE_NOTE;
  if (anyLine(scope, PROTECTED) || anyLine(`${commandText}\n${gitNormalised}`, TARGET_ONLY)) return PROTECTED_REASON + OVERRIDE_NOTE;
  return null;
}
