// Live deletion guard for Claude Code and Codex (PreToolUse), run in-process by
// run-ward-shell-hook.mjs and ~/.codex/hooks/ward-boundary.mjs. Ported from
// ~/.claude/hooks/protect-ward-flow.sh (now frozen, never executed; read it for WHY each original
// rule exists), then hardened after an adversarial review on 2026-10-16. Its behaviour is pinned by
// the expected-results table in test-agent-setup-e2e.mjs: change the two together.
//
// Why the port (2026-10-16): the Bash version starts jq, sed and grep a dozen times per call, which
// took 2-7 s per checked command on this PC and came close to the hook timeout. This takes ~0.1 ms.
// Fails OPEN on unreadable payloads, like the original. No command is executed; nothing is granted.

const DESTRUCTIVE_STEM = /rm|shred|unlink|del|erase|remove|prune|branch|clean|reset|checkout|restore|push|update-ref|find|truncate|mv|move|rename|trash|purge|robocopy|rimraf|discard|uncommitted|(?:^|[^A-Za-z0-9])(?:rd|ri|ren|rni|mi)(?:[^A-Za-z0-9]|$)/i;
const PROTECTED_STEM = /ward|worktree|nostalgic-vaughan|pr-2390-fix|care|development-system|claude-work|d--repos-database|outstanding-issues|backups|basicmemory|ai-rules|global-rules|localnotes/i;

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
  'ward-flow', 'ward_flow', 'wardflow', 'ward-management', 'ward-board', String.raw`claude[/\\]+ward`,
  'wardquestions', 'ward-design', String.raw`([/\\]|^|\s)ward-`, String.raw`(^|[^a-z0-9])ward([-_/]|$)`,
  'nostalgic-vaughan', 'pr-2390-fix', 'care.?plan', 'CarePlanHandoff', String.raw`development-system\.md`,
  // Josh's own Backups folder, the Database project's Claude memory folder, the memory store and the
  // rule master. Narrow on purpose: a project's own `backups/`, a Database scratchpad under
  // D:/Temp/claude, or a generated file in ai-rules (git-tracked) must not ask every time.
  String.raw`joshs[/\\]+Backups`, String.raw`\.claude[/\\]+projects[/\\]+D--Repos-Database[/\\]+memory`,
  'BasicMemory', String.raw`global-rules\.md`, 'outstanding-issues',
].join('|'), 'i');
// Whole folders that are protected only when the command NAMES them as a target, not merely because
// it runs inside them: ai-rules is a git repository with no remote (deleting the folder loses its
// history) but `git restore core.md` inside it is routine.
const TARGET_ONLY = /joshs[/\\]+(ai-rules|LocalNotes)[/\\]*(["'\s;)]|$)|\.claude[/\\]+projects[/\\]+D--Repos-Database[/\\]*(["'\s;)]|$)/i;
const WORKTREE = /\.claude[/\\]+worktrees|\.codex[/\\]+worktrees|D:[/\\]+Worktrees|\/d\/Worktrees|git\s+worktree\s+(remove|prune|move)/i;
const SHELL_SHAPED = /[Pp]ower[Ss]hell|[Bb]ash|[Ss]hell|[Ee]xec|[Tt]erminal|[Cc]ommand|FileSystem|[Pp]rocess|[Cc]omputer|[Mm]ove_file|[Dd]elete_file|[Dd]elete_directory|[Rr]emove_directory|[Rr]ename_file|[Ww]orktree/;
// Browser and computer-use tools act on pages and windows, never on this disk (computer-use cannot
// type into a terminal). Without this, testing the Ward app ("Removes the card from the ward-board")
// read as a deletion.
const NOT_DISK = /Claude_Browser|claude-in-chrome|Control_Chrome|computer-use/;
// `git commit -m "move helper"`, `grep -rn "Remove-Item" docs`: the quoted text is data, not a command.
// A quoted region that itself contains the other quote character is never stripped: that is how
// `grep 'commit -m "' . && rm -rf <x> && git log --format="%s"` hid a deletion inside "prose".
const PROSE = [
  /(^|[;&|\s])(echo|printf)(\s+-[A-Za-z]+)?\s+"[^"']*"/g, /(^|[;&|\s])(echo|printf)(\s+-[A-Za-z]+)?\s+'[^'"]*'/g,
  /(^|\s)(-m|--message|-Pattern)\s+"[^"']*"/g, /(^|\s)(-m|--message|-Pattern)\s+'[^'"]*'/g,
  /(^|[;&|\s])(grep|rg|findstr|Select-String)((\s+-[A-Za-z-]+)*)\s+"[^"']*"/g, /(^|[;&|\s])(grep|rg|findstr|Select-String)((\s+-[A-Za-z-]+)*)\s+'[^'"]*'/g,
];
// ...and nothing is stripped from a command with a pipe: piped text can become the command
// (`echo "rm -rf <x>" | /bin/sh`, `| xargs sh -c`), and listing every shell name proved leaky.
const PIPED = /\|/;
// Reversible, version-controlled changes that read like deletions.
const REVERSIBLE = [[/git\s+restore\s+--staged/g, 'git UNSTAGE-ONLY'], [/git\s+mv(\s)/g, 'git TRACKED-RENAME$1'], [/\b(npm|pnpm|yarn)\s+(rm|remove|uninstall|un|r)(\s|$)/g, '$1 PACKAGE-REMOVE$3']];
// Anchored to the start of the whole command. The PowerShell form exists because `NAME=1 cmd` is a
// syntax error there, which made the advertised override unusable from the PowerShell tool.
const OVERRIDE = /^\s*(CLAUDE_ALLOW_PROTECTED_DELETE=1\s|\$env:CLAUDE_ALLOW_PROTECTED_DELETE\s*=\s*["']?1["']?\s*;)/;

const WORKTREE_REASON = 'BLOCKED: this command deletes or moves a git worktree. Worktree removal has destroyed in-use work on this machine twice (2026-08-21), because a sweeping session cannot tell which worktrees other live chats are holding. A worktree can hold unpushed branches or uncommitted work that exists nowhere else.';
const PROTECTED_REASON = 'BLOCKED: this command deletes or moves protected work — Ward Flow source, tests, branches, handover and decision documents, Care Plan material, the standing rules, the memory store, or the backups. Unpushed branches and local-only documents have no remote copy to restore from. Older handover documents are protected too: they are the cold-start record of every decision the owner has made.';
const OVERRIDE_NOTE = ' Ask the user before deleting any of this, and say exactly what would be lost. If they explicitly approve, re-run the command prefixed with CLAUDE_ALLOW_PROTECTED_DELETE=1 (in PowerShell: $env:CLAUDE_ALLOW_PROTECTED_DELETE=1; ) — never by editing or disabling this hook. THE OVERRIDE MUST BE THE VERY FIRST TOKEN OF THE COMMAND: the check is anchored, so a leading "cd ...;" defeats it and the refusal repeats. Use an absolute path instead of cd-ing first.';

const lines = text => text.split(/\r?\n/);
// A patch body is file CONTENT: code that mentions "move" or "delete" is not a deletion. Only the
// `*** ...` header lines (Delete File, Move to, Update File) say what the patch does to files.
// For Codex's apply_patch TOOL the whole input is a patch, so every body line goes. For a shell
// command, only the body of an `apply_patch <<'WORD'` here-document goes (up to its WORD line):
// a bare "*** Begin Patch" line in a shell script is not a patch, and stripping after it would let
// a real deletion hide inside a fake patch.
function stripPatchBodies(text, wholeIsPatch) {
  let terminator = wholeIsPatch ? '\u0000never' : null;
  return lines(text).map(line => {
    if (terminator === null) {
      // apply_patch must be the command word that owns the here-document, the line must hold
      // exactly one `<<`, and the WORD is everything up to whitespace or a quote (END-PATCH too).
      const heredoc = line.split('<<').length === 2 && /(^|[;&|(]\s*)apply_patch\s*<<-?\s*(["']?)([^\s'"]+)\2/.exec(line);
      if (heredoc) terminator = heredoc[3];
      return line;
    }
    if (!wholeIsPatch && line.trim() === terminator) { terminator = null; return line; }
    return /^\s*\*\*\*\s/.test(line) ? line : '';
  }).join('\n');
}
const perLine = (text, fn) => lines(text).map(fn).join('\n');
const anyLine = (text, re) => lines(text).some(line => re.test(line));
const jqText = value => (typeof value === 'string' ? value : JSON.stringify(value));
const present = value => value != null && value !== false;

/** Returns the denial reason, or null to allow. `raw` is the hook's stdin text. */
export function protectDecision(raw) {
  if (typeof raw !== 'string' || !raw) return null;
  if (!raw.includes('\\u') && !raw.includes('\\U') && (!DESTRUCTIVE_STEM.test(raw) || !PROTECTED_STEM.test(raw))) return null;

  let payload = null;
  try { payload = JSON.parse(raw); } catch {}
  const parsed = payload && typeof payload === 'object' && !Array.isArray(payload) && present(payload.tool_name) && payload.tool_name !== '';
  const toolName = parsed ? jqText(payload.tool_name) : '';
  const input = parsed && payload.tool_input && typeof payload.tool_input === 'object' && !Array.isArray(payload.tool_input) ? payload.tool_input : {};
  // An MCP tool does not run in the session's folder, so the session cwd is not its scope.
  const sessionCwd = parsed && present(payload.cwd) && !toolName.startsWith('mcp__') ? jqText(payload.cwd) : '';
  // The tool's own working folder (Codex exec_command `workdir`, desktop-commander `cwd`) always is.
  const toolCwd = parsed ? [input.workdir, input.cwd].filter(present).map(jqText).join('\n') : '';
  let commandText = '';
  let structured = false;
  if (parsed) {
    // Codex documents the patch under `command`; `input` and `patch` are read too in case a version differs.
    const keys = ['command', 'script', 'cmd', 'code', 'shell', 'powershell', ...(toolName === 'apply_patch' ? ['input', 'patch'] : [])];
    for (const key of keys) {
      if (present(input[key])) { commandText = jqText(input[key]); break; }
    }
    // Windows-MCP `Type` can type into a terminal window, so its text is read as a command line.
    if (!commandText && /^Windows-MCP$/.test(toolName.split('__')[1] ?? '') && toolName.endsWith('__Type') && present(input.text)) commandText = jqText(input.text);
    if (NOT_DISK.test(toolName)) return null;
    if (!commandText) {
      if (!SHELL_SHAPED.test(toolName.split('__').pop())) return null;
      commandText = `${toolName} ${JSON.stringify(payload.tool_input === undefined ? null : payload.tool_input)}`;
      structured = true;
    }
  }
  if (!commandText) commandText = raw;
  if (!structured) commandText = stripPatchBodies(commandText, toolName === 'apply_patch');

  if (OVERRIDE.test(commandText)) return null;

  // Worktree tools (ExitWorktree, ccd clean_up/discard_kept_worktree) name no path: block the forms
  // that throw away uncommitted work.
  if (structured && /worktree/i.test(toolName) && /"discard_changes":true|"include_uncommitted":true|discard_kept/i.test(commandText)) return WORKTREE_REASON + OVERRIDE_NOTE;

  let scan = commandText;
  if (!structured && !PIPED.test(scan)) {
    scan = perLine(scan, line => line.replace(/^\s*#.*$/, ''));
    for (const re of PROSE) scan = perLine(scan, line => line.replace(re, '$1$2 PROSE'));
  }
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
