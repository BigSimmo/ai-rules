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
const PROTECTED_STEM = /ward|worktree|nostalgic-vaughan|pr-2390-fix|care|development-system|claude-work|d--repos-database|outstanding-issues|backups|basicmemory|ai-rules/i;

// Every pattern is applied one line at a time, like grep and sed, so \s never meets a newline.
const LEAD = String.raw`(^|[;&|\s"'(])`;
const DESTRUCTIVE = new RegExp([
  String.raw`${LEAD}(rm|rmdir|rd|ri|shred|unlink|del|erase|move|ren|rni|mi)(\s|$)`,
  'Remove-Item', 'Move-Item', 'Rename-Item', 'rm -rf', 'rm -fr',
  String.raw`git\s+worktree\s+(remove|prune|move)`,
  String.raw`git\s+branch\s+(\S+\s+)*(-[a-zA-Z]*[dD]|--delete)`,
  String.raw`git\s+clean`, String.raw`git\s+reset\s+--hard`, String.raw`git\s+checkout\s+--`,
  String.raw`git\s+restore`, String.raw`git\s+push\s+.*--delete`, String.raw`git\s+push(\s.*)?\s-d(\s|$)`,
  String.raw`git\s+push\s[^;&|]*\s:\S`, String.raw`git\s+update-ref\s+-d`,
  String.raw`find\s.*-delete`, String.raw`find\s.*-exec\s+rm`, String.raw`truncate\s+-s\s*0`,
  String.raw`(^|\s)mv\s`,
  String.raw`\[(System\.)?IO\.(Directory|File)\]::(Delete|Move)`, String.raw`robocopy[^;&|]*/(mir|purge|mov|move)(\s|$)`,
  'rimraf', 'rmtree', 'rmSync', 'rmdirSync', 'unlinkSync', 'renameSync',
].join('|'), 'i');
const STRUCTURED_DESTRUCTIVE = /[Dd]elete|[Rr]emove|[Rr]ename|[Tt]rash|[Mm]ove([^a-zA-Z]|$)|[Uu]nlink|[Ee]rase|[Pp]urge/i;
const GIT_OPTIONS = /git(\.exe)?(\s+(-C|-c|--git-dir|--work-tree|--namespace)(\s+|=)("[^"]*"|'[^']*'|\S+)|\s+(--no-pager|-P|-p|--paginate|--bare|--no-replace-objects|--literal-pathspecs))+\s+/gi;
const PROTECTED = new RegExp([
  'ward-flow', 'ward_flow', 'wardflow', 'ward-management', 'ward-board', String.raw`claude[/\\]+ward`,
  'wardquestions', 'ward-design', String.raw`([/\\]|^|\s)ward-`, String.raw`(^|[^a-z0-9])ward([-_/.]|$)`,
  'nostalgic-vaughan', 'pr-2390-fix', 'care.?plan', 'CarePlanHandoff', String.raw`development-system\.md`,
  String.raw`Backups[/\\]+claude-work`, String.raw`(^|[^a-z0-9])Backups([^a-z0-9]|$)`, 'D--Repos-Database',
  'BasicMemory', String.raw`(^|[^a-z0-9])ai-rules([^a-z0-9]|$)`, 'outstanding-issues',
].join('|'), 'i');
const WORKTREE = /\.claude[/\\]+worktrees|\.codex[/\\]+worktrees|D:[/\\]+Worktrees|\/d\/Worktrees|git\s+worktree\s+(remove|prune|move)/i;
const SHELL_SHAPED = /[Pp]ower[Ss]hell|[Bb]ash|[Ss]hell|[Ee]xec|[Tt]erminal|[Cc]ommand|FileSystem|[Pp]rocess|[Cc]omputer|[Mm]ove_file|[Dd]elete_file|[Dd]elete_directory|[Rr]emove_directory|[Rr]ename_file|[Ww]orktree/;
// Browser and computer-use tools act on pages and windows, never on this disk (computer-use cannot
// type into a terminal). Without this, testing the Ward app ("Removes the card from the ward-board")
// read as a deletion.
const NOT_DISK = /Claude_Browser|claude-in-chrome|Control_Chrome|computer-use/;
// `git commit -m "move helper"`, `grep -rn "Remove-Item" docs`: the quoted text is data, not a command.
const PROSE = [
  /(^|[;&|\s])(echo|printf)(\s+-[A-Za-z]+)?\s+"[^"]*"/g, /(^|[;&|\s])(echo|printf)(\s+-[A-Za-z]+)?\s+'[^']*'/g,
  /(^|\s)(-m|--message|-Pattern)\s+"[^"]*"/g, /(^|\s)(-m|--message|-Pattern)\s+'[^']*'/g,
  /(^|[;&|\s])(grep|rg|findstr|Select-String)((\s+-[A-Za-z-]+)*)\s+"[^"]*"/g, /(^|[;&|\s])(grep|rg|findstr|Select-String)((\s+-[A-Za-z-]+)*)\s+'[^']*'/g,
];
// ...unless that text is piped into a shell, where it IS the command.
const PIPED_TO_SHELL = /\|\s*(bash|sh|zsh|pwsh|powershell|cmd|iex|Invoke-Expression)\b/i;
// Reversible, version-controlled changes that read like deletions.
const REVERSIBLE = [[/git\s+restore\s+--staged/g, 'git UNSTAGE-ONLY'], [/git\s+mv(\s)/g, 'git TRACKED-RENAME$1'], [/\b(npm|pnpm|yarn)\s+(rm|remove|uninstall|un|r)(\s|$)/g, '$1 PACKAGE-REMOVE$3']];
// Anchored to the start of the whole command. The PowerShell form exists because `NAME=1 cmd` is a
// syntax error there, which made the advertised override unusable from the PowerShell tool.
const OVERRIDE = /^\s*(CLAUDE_ALLOW_PROTECTED_DELETE=1\s|\$env:CLAUDE_ALLOW_PROTECTED_DELETE\s*=\s*["']?1["']?\s*;)/;

const WORKTREE_REASON = 'BLOCKED: this command deletes or moves a git worktree. Worktree removal has destroyed in-use work on this machine twice (2026-08-21), because a sweeping session cannot tell which worktrees other live chats are holding. A worktree can hold unpushed branches or uncommitted work that exists nowhere else.';
const PROTECTED_REASON = 'BLOCKED: this command deletes or moves protected work — Ward Flow source, tests, branches, handover and decision documents, Care Plan material, the standing rules, the memory store, or the backups. Unpushed branches and local-only documents have no remote copy to restore from. Older handover documents are protected too: they are the cold-start record of every decision the owner has made.';
const OVERRIDE_NOTE = ' Ask the user before deleting any of this, and say exactly what would be lost. If they explicitly approve, re-run the command prefixed with CLAUDE_ALLOW_PROTECTED_DELETE=1 (in PowerShell: $env:CLAUDE_ALLOW_PROTECTED_DELETE=1; ) — never by editing or disabling this hook. THE OVERRIDE MUST BE THE VERY FIRST TOKEN OF THE COMMAND: the check is anchored, so a leading "cd ...;" defeats it and the refusal repeats. Use an absolute path instead of cd-ing first.';

const lines = text => text.split(/\r?\n/);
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
    for (const key of ['command', 'script', 'cmd', 'code', 'shell', 'powershell']) {
      if (present(input[key])) { commandText = jqText(input[key]); break; }
    }
    if (NOT_DISK.test(toolName)) return null;
    if (!commandText) {
      if (!SHELL_SHAPED.test(toolName.split('__').pop())) return null;
      commandText = `${toolName} ${JSON.stringify(payload.tool_input === undefined ? null : payload.tool_input)}`;
      structured = true;
    }
  }
  if (!commandText) commandText = raw;

  if (OVERRIDE.test(commandText)) return null;

  // Worktree tools (ExitWorktree, ccd clean_up/discard_kept_worktree) name no path: block the forms
  // that throw away uncommitted work.
  if (structured && /worktree/i.test(toolName) && /"discard_changes":true|"include_uncommitted":true|discard_kept/i.test(commandText)) return WORKTREE_REASON + OVERRIDE_NOTE;

  let scan = commandText;
  if (!structured && !PIPED_TO_SHELL.test(scan)) {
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
  if (anyLine(scope, PROTECTED)) return PROTECTED_REASON + OVERRIDE_NOTE;
  return null;
}
