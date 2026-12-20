// Lane-2 PreToolUse write guard for OneDrive and examinedlearning@gmail.com Google Drive/Docs/Sheets/Slides.
// Exports checkDriveWriteGuard(payload) returning null if allowed or { decision: 'deny', category, reason } if blocked.
import { existsSync, lstatSync, realpathSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { deobfuscateShell, decodeEncodedCommands } from './protect-ward-flow.mjs';

const APPROVED_30TB_COLAB_FOLDER_ID = '1NkQRZMaNstGn7fkrolecpqp0IGy9kqLf';
const ONEDRIVE_REDIRECT_GUIDANCE = 'Use drive-store or G:\\My Drive\\AI-Agent-Storage (josh@stoicable.com) instead.';
const EXAMINEDLEARNING_GUIDANCE = 'Use gws-stoicable or AGY_ACCOUNT=josh@stoicable.com (AGY_ACCOUNT=account-2 for gsheets).';

const ONEDRIVE_ENV_RE = /(?:%|(?:\$env:|\$\{?))OneDrive(?:Commercial|Consumer)?(?=%|\b|\})/i;
const ONEDRIVE_SEGMENT_RE = /(?:^|\/)onedrive(?:\s+-\s+[^/]+)?(?:\/|$)/i;

const FILE_WRITE_TOOL_RE = /^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|create_file|search_replace|hashline_edit|str_replace_editor|str_replace_based_edit_tool|str_replace|patch|apply_patch|append_file|file_write|write_text_file|overwrite_file|insert|create|delete_file|remove_file|move_file|rename_file|copy_file|write_multiple_files|edit_block|create_directory|delete_directory)$/i;
const PATCH_TOOL_RE = /^(?:patch|apply_patch)$/i;
const COPY_ONLY_TOOL_RE = /^(?:copy_file)$/i;

const FILE_DEST_KEYS = [
  'TargetFile', 'target_file', 'Path', 'path', 'file_path', 'filePath', 'filepath',
  'notebook_path', 'destination', 'dest', 'file', 'new_path', 'target_path', 'destination_path',
  'directory', 'dir',
];
const FILE_SOURCE_KEYS = ['source', 'src', 'source_path', 'old_path', 'from'];

const SHELL_TOOL_RE = /^(?:Bash|PowerShell|exec_command|run_command|run_shell_command|ShellTool|run_terminal_command|terminal|execute_code|process|start_process|interact_with_process|Shell)$/i;
const READONLY_SHELL_PROGRAMS = new Set([
  'get-childitem', 'gci', 'test-path', 'select-string', 'sls', 'get-content', 'gc',
  'get-item', 'gi', 'get-itemproperty', 'resolve-path', 'split-path', 'dir', 'ls',
  'cat', 'head', 'tail', 'rg', 'grep', 'egrep', 'fgrep', 'findstr', 'stat', 'file',
  'wc', 'diff', 'echo', 'printf', 'write-output', 'write-host', 'git', 'where',
  'which', 'test', '[', 'select-object', 'where-object', 'format-table',
  'measure-object', 'sort-object', 'true', 'false', 'pwd', 'man', 'less', 'more',
  'popd',
]);

const EXEMPT_ONEDRIVE_SCRIPTS = new Set([
  'check-onedrive-sync.ps1',
  'ward-flow-offsite-backup-v3.sh',
]);

const SHELL_WRAPPERS = new Set([
  'sudo', 'doas', 'time', 'env', 'command', 'nohup', 'call', 'start', 'exec',
  'timeout', 'nice', 'ionice', 'chrt', 'stdbuf', 'setsid', 'xargs', 'builtin',
  'wsl', 'then', 'do', 'else', '&', '.',
]);
const SHELL_PROGS = new Set(['bash', 'sh', 'zsh', 'dash', 'ksh', 'powershell', 'pwsh', 'cmd', 'iex', 'invoke-expression']);
const INTERPRETER_PROGS = new Set(['python', 'python3', 'py', 'node', 'nodejs', 'deno', 'bun', 'perl', 'ruby']);

const WRITE_DELETE_MOVE_CMDS = new Set([
  'tee', 'tee-object', 'sponge', 'set-content', 'sc', 'add-content', 'ac', 'out-file',
  'clear-content', 'clc', 'new-item', 'ni', 'mkdir', 'md', 'touch', 'truncate',
  'install', 'ln', 'mklink', 'set-itemproperty', 'rm', 'del', 'erase', 'rd', 'rmdir',
  'remove-item', 'ri', 'unlink', 'shred', 'rimraf', 'trash', 'mv', 'move', 'move-item',
  'mi', 'ren', 'rename', 'rename-item', 'rni',
]);
const COPY_CMDS = new Set(['cp', 'copy', 'copy-item', 'cpi', 'xcopy', 'robocopy', 'rsync', 'scp']);
const DOWNLOAD_CMDS = new Set(['curl', 'wget', 'iwr', 'irm', 'invoke-webrequest', 'invoke-restmethod', 'start-bitstransfer', 'aria2c']);

const COMPOSIO_ONEDRIVE_READONLY_RE = /^(?:GET|LIST|SEARCH|FIND|READ|DOWNLOAD|FETCH|DESCRIBE|CHECK|VIEW|INFO|METADATA|WHOAMI|STATUS)(?:_|$)/i;
const COMPOSIO_ONEDRIVE_MUTATE_RE = /(?:^|_)(?:CREATE|UPLOAD|WRITE|UPDATE|PUT|POST|PATCH|MOVE|COPY|DELETE|REMOVE|TRASH|PURGE|RENAME|MKDIR|REPLACE|APPEND|INSERT|SHARE|PERMISSION|RESTORE|SET|ADD|DISCONNECT|REVOKE)(?:_|$)/i;

const DRIVE_CLI_PROGS = new Set(['gdrive', 'gdocs', 'gsheets', 'gslides']);
const DRIVE_MUTATE_VERB_RE = /^(?:mutate|create|upload|update|write|append|insert|replace|delete|trash|untrash|move|copy|mkdir|share|unshare|rename|patch|edit|put|remove|clear|batch[-_]?update|add|set|import)(?:[-_]|$)/i;
const DRIVE_VALUE_FLAGS = new Set([
  '--account', '-a', '--parent', '-p', '--parents', '--title', '-t', '--query', '-q',
  '--format', '--fields', '--mime-type', '--mime', '--name', '-n', '--folder',
  '--out', '-o', '--output', '--sheet', '--range', '--tab', '--id', '--file', '-f',
  '--body', '--text', '--content', '--values', '--type', '--role', '--email',
  '--limit', '--page-size', '--order-by', '--drive-id', '--team-drive',
]);

const CODE_WRITE_HINT_RE = /(?:(?<![.\w])open(?:Sync)?\s*\(\s*[^,)]+,\s*(?!['"](?:r[btU]?|[btU]r|U)['"]\s*[,)])(?!mode\s*=\s*['"](?:r[btU]?|[btU]r|U)['"]\s*[,)])|\.open(?:Sync)?\s*\(\s*(?!\s*\))(?!['"](?:r[btU]?|[btU]r|U)['"]\s*[,)])|\.write(?:all(?:text|bytes|lines)|file|line|Sync)?\s*\(|append(?:all(?:text|bytes|lines)|file)?\s*\(|\b(?:write_text|write_bytes|writeFile|appendFile|copyFile|cp|createWriteStream|rm|rmdir|unlink|rename|mkdir|makedirs|truncate|touch|remove|rmtree)(?:Sync)?\s*\(|\bshutil\.(?:copy\w*|move)\s*\(|\bos\.(?:remove|unlink|rmdir|rename|replace|mkdir|makedirs)\s*\(|\.(?:write_text|write_bytes|unlink|rmdir|mkdir|touch|rename)\s*\(|\.replace\s*\(\s*[^,)]+\s*\)|Set-Content|Add-Content|Out-File|New-Item|Remove-Item|Move-Item|Copy-Item|Rename-Item|\[(?:System\.)?IO\.(?:File|Directory)\]::(?:WriteAll\w+|AppendAll\w+|Copy|Move|Delete|CreateDirectory))/i;
const CODE_ARG_KEYS = ['code', 'script', 'source', 'python', 'python_code', 'javascript', 'js', 'snippet', 'cell', 'program', 'src'];

function parsePayload(rawOrPayload) {
  if (typeof rawOrPayload === 'string') {
    const trimmed = rawOrPayload.trim();
    if (trimmed.startsWith('{')) {
      try {
        const obj = JSON.parse(trimmed);
        return obj && typeof obj === 'object' && !Array.isArray(obj) ? obj : null;
      } catch {
        return rawOrPayload;
      }
    }
    return rawOrPayload;
  }
  if (rawOrPayload && typeof rawOrPayload === 'object' && !Array.isArray(rawOrPayload)) {
    return rawOrPayload;
  }
  return null;
}

function getToolContext(payload) {
  if (typeof payload === 'string') {
    return { toolName: '', serverName: '', mcpToolName: '', outerInput: {}, input: {}, command: payload, cwd: null };
  }
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  const rawToolName = String(payload.tool_name ?? payload.toolName ?? call.name ?? '').trim().replace(/^functions\./, '');
  const outerInput = [payload.tool_input, payload.toolInput, payload.toolArgs, call.args, payload.args].find(
    v => v && typeof v === 'object' && !Array.isArray(v),
  ) || {};

  let serverName = String(outerInput.ServerName ?? outerInput.serverName ?? outerInput.server_name ?? '').trim();
  let mcpToolName = String(outerInput.ToolName ?? outerInput.toolName ?? outerInput.tool_name ?? '').trim();

  let input = outerInput;
  if ('Arguments' in outerInput) {
    const rawInner = outerInput.Arguments;
    if (typeof rawInner === 'string') {
      try {
        const parsedInner = JSON.parse(rawInner);
        input = parsedInner && typeof parsedInner === 'object' ? parsedInner : { _raw: rawInner };
      } catch {
        input = { _raw: rawInner };
      }
    } else if (rawInner && typeof rawInner === 'object') {
      input = rawInner;
    }
  }

  if (!serverName) {
    if (rawToolName.startsWith('mcp__')) {
      const parts = rawToolName.split('__');
      if (parts.length > 2) {
        serverName = parts[1];
        mcpToolName ||= parts.slice(2).join('__');
      }
    } else if (rawToolName.startsWith('mcp_')) {
      const rest = rawToolName.slice(4);
      const idx = rest.indexOf('_');
      if (idx > 0) {
        serverName = rest.slice(0, idx);
        mcpToolName ||= rest.slice(idx + 1);
      }
    } else if (rawToolName.includes('__')) {
      const parts = rawToolName.split('__');
      serverName = parts[0];
      mcpToolName ||= parts.slice(1).join('__');
    } else if (rawToolName.includes('/')) {
      const parts = rawToolName.split('/');
      serverName = parts[0];
      mcpToolName ||= parts.slice(1).join('/');
    }
  }

  const baseTool = rawToolName.startsWith('mcp__') ? rawToolName.split('__').at(-1) : rawToolName;
  const effectiveCmdTool = mcpToolName || baseTool;
  const cmdKeys = PATCH_TOOL_RE.test(effectiveCmdTool)
    ? ['command', 'CommandLine', 'commandLine', 'cmd', 'powershell']
    : ['command', 'CommandLine', 'commandLine', 'cmd', 'code', 'script', 'powershell'];
  if (/interact_with_process/i.test(effectiveCmdTool)) cmdKeys.push('input');
  const cmdSources = input !== outerInput ? [outerInput, input] : [outerInput];
  let cmd = '';
  for (const src of cmdSources) {
    const found = cmdKeys.map(k => src?.[k]).find(v => typeof v === 'string' && v.trim());
    if (found) { cmd = found; break; }
  }
  const cwd = [
    payload.cwd, call.args?.Cwd, call.args?.cwd,
    outerInput.cwd, outerInput.Cwd, outerInput.workdir, outerInput.working_directory, outerInput.workingDirectory,
    input.cwd, input.Cwd, input.workdir, input.working_directory, input.workingDirectory,
  ].find(v => typeof v === 'string' && v.trim()) || null;

  return { toolName: rawToolName, baseTool, serverName, mcpToolName, outerInput, input, command: cmd, cwd };
}

function normalizeSlashPath(raw, cwd = null) {
  if (typeof raw !== 'string') return null;
  let p = raw.trim().replace(/^["'`]+|["'`]+$/g, '');
  if (!p) return null;
  if (/%[0-9A-Fa-f]{2}/.test(p)) {
    try { p = decodeURIComponent(p); } catch {}
  }
  p = p.replace(/^file:\/\/\/?/i, '');
  const home = os.homedir().replaceAll('\\', '/');
  p = p.replace(/^(?:~|\$HOME|\$env:USERPROFILE|%USERPROFILE%)(?=[\\/]|$)/i, home);
  p = p.replace(/^(?:\$env:LOCALAPPDATA|%LOCALAPPDATA%)(?=[\\/]|$)/i, `${home}/AppData/Local`);
  p = p.replaceAll('\\', '/');
  p = p.replace(/^\/+[?.]\/+(?:UNC\/+)?/i, m => (/UNC\/+$/i.test(m) ? '//' : ''));
  const mount = /^\/(?:mnt\/)?([a-zA-Z])(?:\/|$)(.*)$/.exec(p);
  if (mount) p = `${mount[1].toUpperCase()}:/${mount[2]}`;
  if (/^[A-Za-z]:\//.test(p) || p.startsWith('//') || p.startsWith('/')) return p;
  if (cwd) {
    if (cwd === '__ONEDRIVE__') return `C:/OneDrive/${p.replace(/^\.\//, '')}`;
    const normCwd = normalizeSlashPath(cwd, null);
    if (normCwd) {
      if (/^[A-Za-z]:\//.test(normCwd) || normCwd.startsWith('//')) {
        return path.win32.resolve(normCwd, p).replaceAll('\\', '/');
      }
      if (normCwd.startsWith('/')) {
        return path.posix.resolve(normCwd, p);
      }
    }
  }
  return p;
}

function canonicalRealPath(absWinPath) {
  if (!absWinPath || !/^[A-Za-z]:\//.test(absWinPath)) return null;
  let cur = path.win32.resolve(absWinPath);
  const tail = [];
  for (let i = 0; i < 40 && cur; i++) {
    let isLink = false;
    try { isLink = lstatSync(cur).isSymbolicLink(); } catch {}
    if (existsSync(cur) || isLink) {
      try {
        const real = (realpathSync.native ? realpathSync.native(cur) : realpathSync(cur)).replace(/^\\\\\?\\/, '');
        const joined = tail.length ? path.win32.join(real, ...tail.reverse()) : real;
        return joined.replaceAll('\\', '/');
      } catch {
        return null;
      }
    }
    const parent = path.win32.dirname(cur);
    if (!parent || parent === cur) break;
    const base = path.win32.basename(cur);
    if (base) tail.push(base);
    cur = parent;
  }
  return null;
}

export function isOneDrivePath(rawTarget, cwd = null) {
  if (typeof rawTarget !== 'string' || !rawTarget.trim()) return false;
  if (ONEDRIVE_ENV_RE.test(rawTarget)) return true;
  const norm = normalizeSlashPath(rawTarget, cwd);
  if (!norm) return false;
  if (ONEDRIVE_SEGMENT_RE.test(norm)) return true;
  const real = canonicalRealPath(norm);
  if (real && ONEDRIVE_SEGMENT_RE.test(real)) return true;
  return false;
}

function oneDriveDeny(detail) {
  return {
    decision: 'deny',
    category: 'onedrive_write',
    reason: `BLOCKED: writes or mutations targeting OneDrive (${detail}) are forbidden. ${ONEDRIVE_REDIRECT_GUIDANCE}`,
  };
}

function examinedLearningDeny(detail, guidance) {
  return {
    decision: 'deny',
    category: 'examinedlearning_drive_write',
    reason: `BLOCKED: ${detail}. ${guidance}`,
  };
}

function collectPatchTargets(input) {
  const out = [];
  for (const key of ['input', 'patch', 'diff', 'patch_text']) {
    const body = input[key];
    if (typeof body !== 'string') continue;
    if (/^\*\*\* (?:Begin Patch|(?:Add|Update|Delete) File:)/m.test(body)) {
      for (const m of body.matchAll(/^(?:\*\*\* (?:Add|Update|Delete) File:|\*\*\* Move to:)\s*(.+?)\s*$/gm)) {
        out.push(m[1]);
      }
    }
    for (const m of body.matchAll(/^--- (?:[ab]\/)?(\S.*?)(?:\t.*)?\r?\n\+\+\+ (?:[ab]\/)?(\S.*?)(?:\t.*)?$/gm)) {
      for (const v of [m[1], m[2]]) if (v !== '/dev/null') out.push(v);
    }
  }
  return out;
}

function checkFileToolOneDrive(ctx) {
  const { toolName, baseTool, serverName, mcpToolName, input, cwd } = ctx;
  const effectiveTool = mcpToolName || baseTool || toolName;
  const isWinMcpFs = /^windows[-_]?mcp$/i.test(serverName) && /^filesystem$/i.test(effectiveTool);

  if (isWinMcpFs) {
    const mode = String(input.mode ?? '').trim().toLowerCase();
    if (/^(?:read|list|info|search|exists|stat|get)$/.test(mode)) return null;
    const keys = mode === 'copy'
      ? FILE_DEST_KEYS
      : [...FILE_DEST_KEYS, ...FILE_SOURCE_KEYS];
    for (const k of keys) {
      const v = input[k];
      if (typeof v === 'string' && isOneDrivePath(v, cwd)) return oneDriveDeny(v);
    }
    return null;
  }

  if (!FILE_WRITE_TOOL_RE.test(effectiveTool)) return null;

  const opMode = String(input.command ?? input.action ?? input.mode ?? '').trim().toLowerCase();
  if (/^(?:str_replace_editor|str_replace_based_edit_tool)$/i.test(effectiveTool) &&
      /^(?:view|read|list|ls|get|info|stat|inspect|show)$/.test(opMode)) {
    return null;
  }

  const targets = [];
  for (const k of FILE_DEST_KEYS) {
    if (typeof input[k] === 'string' && input[k].trim()) targets.push(input[k]);
  }
  if (!COPY_ONLY_TOOL_RE.test(effectiveTool)) {
    for (const k of FILE_SOURCE_KEYS) {
      if (typeof input[k] === 'string' && input[k].trim()) targets.push(input[k]);
    }
  }
  for (const arrKey of ['files', 'edits', 'items']) {
    if (!Array.isArray(input[arrKey])) continue;
    for (const item of input[arrKey]) {
      if (!item || typeof item !== 'object') continue;
      for (const k of [...FILE_DEST_KEYS, ...(COPY_ONLY_TOOL_RE.test(effectiveTool) ? [] : FILE_SOURCE_KEYS)]) {
        if (typeof item[k] === 'string' && item[k].trim()) targets.push(item[k]);
      }
    }
  }
  if (PATCH_TOOL_RE.test(effectiveTool)) {
    targets.push(...collectPatchTargets(input));
  }

  for (const t of targets) {
    if (isOneDrivePath(t, cwd)) return oneDriveDeny(t);
  }
  return null;
}

function classifyOneDriveSlug(slug, forceOneDriveServer = false) {
  if (typeof slug !== 'string' || !slug.trim()) return null;
  const trimmed = slug.trim();
  const m = /^ONE_?DRIVE_(.+)$/i.exec(trimmed);
  let action = m ? m[1] : null;
  if (!action && forceOneDriveServer) action = trimmed;
  if (!action) return null;
  if (COMPOSIO_ONEDRIVE_MUTATE_RE.test(action) || !COMPOSIO_ONEDRIVE_READONLY_RE.test(action)) {
    return oneDriveDeny(`Composio OneDrive action ${trimmed}`);
  }
  return null;
}

function checkMcpOneDrive(ctx) {
  const { toolName, serverName, mcpToolName, input } = ctx;
  const serverLower = serverName.toLowerCase();
  const isOneDriveServer = /^one[-_]?drive$/i.test(serverLower);
  const isComposioLike = serverLower.includes('composio') || /composio/i.test(toolName);

  const candidates = [];
  if (mcpToolName) candidates.push(mcpToolName);
  if (toolName.startsWith('mcp__')) candidates.push(toolName.split('__').slice(2).join('__'));
  else if (toolName.startsWith('mcp_')) {
    const rest = toolName.slice(4);
    const idx = rest.indexOf('_');
    if (idx > 0) candidates.push(rest.slice(idx + 1));
  }
  for (const key of ['tool_slug', 'slug', 'action', 'tool']) {
    if (typeof input[key] === 'string') candidates.push(input[key]);
  }
  for (const listKey of ['tools', 'actions']) {
    if (!Array.isArray(input[listKey])) continue;
    for (const item of input[listKey]) {
      if (typeof item === 'string') candidates.push(item);
      else if (item && typeof item === 'object') {
        for (const key of ['tool_slug', 'slug', 'action', 'name', 'tool']) {
          if (typeof item[key] === 'string') candidates.push(item[key]);
        }
      }
    }
  }

  for (const c of candidates) {
    const hit = classifyOneDriveSlug(c, isOneDriveServer);
    if (hit) return hit;
  }
  if (isComposioLike || isOneDriveServer) {
    const rawMatch = String(toolName).match(/\bONE_?DRIVE_[A-Z0-9_]+/i);
    if (rawMatch) {
      const hit = classifyOneDriveSlug(rawMatch[0], false);
      if (hit) return hit;
    }
  }
  return null;
}

function stripQuotes(w) {
  return String(w ?? '').replace(/^(["'])([\s\S]*)\1$/, '$2');
}

function progName(word) {
  const clean = stripQuotes(word).replace(/^[({]+/, '').replace(/[)}]+$/, '');
  const base = path.win32.basename(path.posix.basename(clean)).toLowerCase();
  return base.replace(/\.(?:exe|cmd|bat|ps1)$/i, '');
}

function scriptFileName(word) {
  const clean = stripQuotes(word).replace(/^[({]+/, '').replace(/[)}]+$/, '');
  return path.win32.basename(path.posix.basename(clean)).toLowerCase();
}

function extractHereString(seg) {
  let quote = '';
  for (let i = 0; i < seg.length - 2; i++) {
    const c = seg[i];
    if (quote) {
      if (c === '\\' && quote !== "'") { i++; continue; }
      if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") { quote = c; continue; }
    if (c === '<' && seg[i + 1] === '<' && seg[i + 2] === '<') {
      let j = i + 3;
      while (j < seg.length && /\s/.test(seg[j])) j++;
      if (j >= seg.length) return null;
      const start = j;
      if (seg[j] === '"' || seg[j] === "'") {
        const q = seg[j++];
        let out = '';
        while (j < seg.length) {
          if (seg[j] === '\\' && q !== "'") { out += seg[j + 1] ?? ''; j += 2; continue; }
          if (seg[j] === q) break;
          out += seg[j++];
        }
        return out;
      }
      while (j < seg.length && !/[\s;|&]/.test(seg[j])) j++;
      return seg.slice(start, j);
    }
  }
  return null;
}

function findHeredocSpecsOnLine(line) {
  const specs = [];
  let quote = '';
  for (let i = 0; i < line.length - 1; i++) {
    const c = line[i];
    if (quote) {
      if (c === '\\' && quote !== "'") { i++; continue; }
      if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") { quote = c; continue; }
    if (c === '<' && line[i + 1] === '<') {
      if (line[i + 2] === '<') { i += 2; continue; } // here-string <<<, not heredoc
      let j = i + 2;
      let stripTabs = false;
      if (line[j] === '-') { stripTabs = true; j++; }
      while (j < line.length && (line[j] === ' ' || line[j] === '\t')) j++;
      let delim = '';
      if (line[j] === "'" || line[j] === '"') {
        const q = line[j++];
        while (j < line.length && line[j] !== q) delim += line[j++];
        if (line[j] === q) j++;
      } else {
        while (j < line.length && /[A-Za-z0-9_.-]/.test(line[j])) delim += line[j++];
      }
      if (delim) specs.push({ delim, stripTabs });
      i = j - 1;
    }
  }
  return specs;
}

function splitLineIntoSegments(line, shell = 'bash') {
  const out = [];
  let cur = '';
  let quote = '';
  let pipedFromPrev = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (quote) {
      cur += c;
      if (shell === 'powershell' && c === '`' && quote !== "'") { cur += line[++i] ?? ''; continue; }
      if (shell !== 'powershell' && c === '\\' && quote !== "'") { cur += line[++i] ?? ''; continue; }
      if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") { quote = c; cur += c; continue; }
    if (c === ';' || c === '&' || c === '|') {
      const isSinglePipe = c === '|' && line[i + 1] !== '|';
      if (c === '|' && line[i + 1] === '|') i++;
      else if (c === '&' && line[i + 1] === '&') i++;
      if (cur.trim()) out.push({ text: cur.trim(), pipedFromPrev });
      cur = '';
      pipedFromPrev = isSinglePipe;
      continue;
    }
    cur += c;
  }
  if (cur.trim()) out.push({ text: cur.trim(), pipedFromPrev });
  return out;
}

function extractShellUnits(command, shell = 'bash') {
  const units = [];
  let i = 0;
  const n = command.length;
  while (i < n) {
    let line = '';
    let quote = '';
    while (i < n) {
      const c = command[i];
      if (quote) {
        line += c;
        if (shell === 'powershell' && c === '`' && quote !== "'") { line += command[++i] ?? ''; i++; continue; }
        if (shell !== 'powershell' && c === '\\' && quote !== "'") { line += command[++i] ?? ''; i++; continue; }
        if (c === quote) quote = '';
        i++;
        continue;
      }
      if (c === '"' || c === "'") { quote = c; line += c; i++; continue; }
      if (c === '\r' || c === '\n') {
        if (c === '\r' && command[i + 1] === '\n') i++;
        i++;
        break;
      }
      line += c;
      i++;
    }

    const specs = findHeredocSpecsOnLine(line);
    const heredocBodies = [];
    for (const spec of specs) {
      const bodyLines = [];
      while (i < n) {
        let rawLine = '';
        while (i < n && command[i] !== '\n' && command[i] !== '\r') rawLine += command[i++];
        if (i < n && command[i] === '\r' && command[i + 1] === '\n') i += 2;
        else if (i < n) i++;
        const trimmedEnd = rawLine.replace(/\s+$/, '');
        const candidate = spec.stripTabs ? trimmedEnd.replace(/^\t+/, '') : trimmedEnd;
        if (candidate === spec.delim) break;
        bodyLines.push(rawLine);
      }
      heredocBodies.push(bodyLines.join('\n'));
    }

    const heredoc = heredocBodies.length ? heredocBodies.join('\n') : null;
    for (const seg of splitLineIntoSegments(line, shell)) {
      units.push({
        text: seg.text,
        pipedFromPrev: seg.pipedFromPrev,
        heredoc,
        hereString: extractHereString(seg.text),
      });
    }
  }
  return units;
}

function hasScriptFileArg(args, isShell = false) {
  const valueFlags = isShell
    ? new Set(['-o', '+o'])
    : new Set(['-w', '-x', '-m', '-r', '--require', '--import', '--loader']);
  for (let k = 0; k < args.length; k++) {
    const a = args[k];
    if (!a || a === '-' || a === '--') continue;
    if (/^(?:\d+)?(?:<<-?|<<<|<|>>?|&>)$/.test(a)) { k++; continue; }
    if (/^(?:\d+)?(?:<<|<<<|<|>|&>)/.test(a)) continue;
    if (a.startsWith('-')) {
      if (valueFlags.has(a.toLowerCase())) k++;
      continue;
    }
    return true;
  }
  return false;
}

function tokenizeSegment(seg, shell = 'bash') {
  const tokens = [];
  let cur = '';
  let quote = '';
  let has = false;
  const push = () => { if (has) { tokens.push(cur); cur = ''; has = false; } };
  for (let i = 0; i < seg.length; i++) {
    const c = seg[i];
    if (shell === 'powershell' && c === '`' && quote !== "'") {
      cur += seg[++i] ?? '';
      has = true;
      continue;
    }
    if (shell !== 'powershell' && c === '\\' && quote !== "'") {
      const next = seg[i + 1] ?? '';
      if (/[A-Za-z0-9_.\-]/.test(next) || (quote === '"' && !/[$`"\\]/.test(next))) {
        cur += c;
        has = true;
        continue;
      }
      cur += next;
      i++;
      has = true;
      continue;
    }
    if (quote) {
      if (c === quote) quote = '';
      else cur += c;
      continue;
    }
    if (c === '"' || c === "'") {
      quote = c;
      has = true;
      continue;
    }
    if (/\s/.test(c)) { push(); continue; }
    cur += c;
    has = true;
  }
  push();
  return tokens;
}

function substitutionBodies(command, shell = 'bash') {
  const bodies = [];
  let quote = '';
  for (let i = 0; i < command.length; i++) {
    const c = command[i];
    if ((shell === 'powershell' && c === '`') || (shell !== 'powershell' && c === '\\' && quote !== "'")) {
      i++;
      continue;
    }
    if (quote === "'") { if (c === "'") quote = ''; continue; }
    if (c === "'" && !quote) { quote = "'"; continue; }
    if (c === '"') { quote = quote === '"' ? '' : '"'; continue; }
    if (c === '`' && shell !== 'powershell') {
      let j = i + 1;
      for (; j < command.length; j++) {
        if (command[j] === '\\') { j++; continue; }
        if (command[j] === '`') break;
      }
      if (j < command.length) { bodies.push(command.slice(i + 1, j)); i = j; }
      continue;
    }
    const two = command.slice(i, i + 2);
    if (two === '$(' || two === '<(' || two === '>(') {
      let j = i + 2;
      let level = 1;
      let innerQ = '';
      for (; j < command.length; j++) {
        const x = command[j];
        if ((shell === 'powershell' && x === '`') || (shell !== 'powershell' && x === '\\' && innerQ !== "'")) { j++; continue; }
        if (innerQ) { if (x === innerQ) innerQ = ''; continue; }
        if (x === '"' || x === "'") { innerQ = x; continue; }
        if (x === '(') level++;
        else if (x === ')' && --level === 0) break;
      }
      if (j < command.length) { bodies.push(command.slice(i + 2, j)); i = j; }
    }
  }
  return bodies;
}

function expandDriveVars(command) {
  const vars = new Map();
  const assignRe = /(?:^|[\s;&|(])(?:export\s+|declare\s+(?:-\w+\s+)?|set\s+)?\$(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:"([^"\n]*)"|'([^'\n]*)'|([^\s;&|)]+))|(?:^|[\s;&|(])(?:export\s+|set\s+)?([A-Za-z_][A-Za-z0-9_]*)=(?:"([^"\n]*)"|'([^'\n]*)'|([^\s;&|)]+))/gi;
  for (const m of command.matchAll(assignRe)) {
    const name = m[1] ?? m[5];
    const value = m[2] ?? m[3] ?? m[4] ?? m[6] ?? m[7] ?? m[8] ?? '';
    if (!name || /^AGY_ACCOUNT$/i.test(name)) continue;
    if (/onedrive|1NkQRZMaNstGn7fkrolecpqp0IGy9kqLf/i.test(value)) {
      vars.set(name, value);
    }
  }
  if (!vars.size) return command;
  let out = command;
  for (const [name, value] of vars) {
    const esc = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    out = out.replace(new RegExp(`\\$\\{${esc}\\}|\\$env:${esc}\\b|\\$${esc}\\b|%${esc}%`, 'gi'), () => value);
  }
  return out;
}

function redirectTargets(segment) {
  const targets = [];
  let quote = '';
  for (let i = 0; i < segment.length; i++) {
    const ch = segment[i];
    if (quote) { if (ch === quote) quote = ''; continue; }
    if (ch === '"' || ch === "'") { quote = ch; continue; }
    if (ch !== '>') continue;
    if (segment[i - 1] === '<' || segment[i - 1] === '-') continue;
    let j = i + 1;
    while (segment[j] === '>' || segment[j] === '|') j++;
    if (segment[j] === '&') { i = j; continue; }
    while (segment[j] === ' ' || segment[j] === '\t') j++;
    let q = '';
    if (segment[j] === '"' || segment[j] === "'") q = segment[j++];
    let word = '';
    for (; j < segment.length; j++) {
      if (q ? segment[j] === q : /[\s;&|<>]/.test(segment[j])) break;
      word += segment[j];
    }
    if (word && !/^(?:\$null|\/dev\/null|nul)$/i.test(word)) {
      targets.push(word);
    }
    i = Math.max(i, j - 1);
  }
  return targets;
}

function isExemptOneDriveScriptSegment(program, args) {
  if (EXEMPT_ONEDRIVE_SCRIPTS.has(`${program}.ps1`) || EXEMPT_ONEDRIVE_SCRIPTS.has(`${program}.sh`)) return true;
  if (EXEMPT_ONEDRIVE_SCRIPTS.has(scriptFileName(program))) return true;
  if (/^(?:powershell|pwsh|bash|sh|zsh|cmd)$/i.test(program)) {
    const hasInline = args.some(a => /^-(?:c|command|encodedcommand|enc|ec|e)$/i.test(a) || /^\/[ck]$/i.test(a));
    if (hasInline) return false;
    return args.some(a => EXEMPT_ONEDRIVE_SCRIPTS.has(scriptFileName(a)));
  }
  return false;
}

function isGwsStoicableSegment(program, args) {
  if (program === 'gws-stoicable') return true;
  if (/^(?:powershell|pwsh|cmd)$/i.test(program)) {
    const hasInline = args.some(a => /^-(?:c|command|encodedcommand|enc|ec|e)$/i.test(a) || /^\/[ck]$/i.test(a));
    if (hasInline) return false;
    return args.some(a => /^gws-stoicable(?:\.(?:ps1|cmd|bat))?$/i.test(scriptFileName(a)));
  }
  return false;
}

function parseAgyAssignment(segment) {
  const psMatch = /^\s*\$env:AGY_ACCOUNT\s*=\s*(?:"([^"\n]*)"|'([^'\n]*)'|([^\s;&|]+))\s*$/i.exec(segment);
  if (psMatch) return (psMatch[1] ?? psMatch[2] ?? psMatch[3] ?? '').trim();
  const shMatch = /^\s*(?:export\s+|set\s+)?AGY_ACCOUNT\s*=\s*(?:"([^"\n]*)"|'([^'\n]*)'|([^\s;&|]+))\s*$/i.exec(segment);
  if (shMatch) return (shMatch[1] ?? shMatch[2] ?? shMatch[3] ?? '').trim();
  if (/^\s*(?:unset\s+AGY_ACCOUNT|Remove-Item\s+(?:-Path\s+)?Env:AGY_ACCOUNT)\s*$/i.test(segment)) return '';
  return null;
}

function extractDriveSubcommands(args) {
  const positionals = [];
  let skipNext = false;
  for (let i = 0; i < args.length; i++) {
    const a = stripQuotes(args[i]);
    if (skipNext) { skipNext = false; continue; }
    if (!a) continue;
    if (a.startsWith('-')) {
      const eq = a.indexOf('=');
      const flag = (eq >= 0 ? a.slice(0, eq) : a).toLowerCase();
      if (eq < 0 && DRIVE_VALUE_FLAGS.has(flag)) skipNext = true;
      continue;
    }
    positionals.push(a);
  }
  return positionals;
}

function checkDriveCliSegment(program, args, segmentText, state) {
  const hasBypassFlag = args.some(a => {
    const low = stripQuotes(a).toLowerCase();
    return low === '--help' || a === '-h' || low === '--version' || low === '-dryrun' || low === '--dry-run';
  });
  if (hasBypassFlag) return null;

  const positionals = extractDriveSubcommands(args);
  if (!positionals.length) return null;
  const firstPos = positionals[0].toLowerCase();
  if (firstPos === 'readonly' || firstPos === 'help' || firstPos === 'version') return null;

  // Inspect up to the first 3 subcommand positionals (e.g. "files upload" or "spreadsheets values append").
  const subcommands = positionals.slice(0, 3).filter(p => !/[\\/.]/.test(p));
  const mutatingVerb = subcommands.find(p => DRIVE_MUTATE_VERB_RE.test(p));
  if (!mutatingVerb) return null;

  let accountFlag = null;
  for (let i = 0; i < args.length; i++) {
    const raw = stripQuotes(args[i]);
    const low = raw.toLowerCase();
    if (low.startsWith('--account=')) accountFlag = raw.slice('--account='.length).trim();
    else if ((low === '--account' || low === '-a') && args[i + 1]) accountFlag = stripQuotes(args[i + 1]).trim();
  }

  const hasInlineOverride = state.segmentAgyAccount !== null;
  const hasCmdOverride = state.cmdAgyAccount !== null;
  const commandAccount = hasInlineOverride
    ? state.segmentAgyAccount
    : (accountFlag !== null ? accountFlag : (hasCmdOverride ? state.cmdAgyAccount : null));
  const effectiveAccount = (commandAccount !== null ? commandAccount : (state.envAgyAccount || '')).trim().toLowerCase();

  if (effectiveAccount === 'examinedlearning@gmail.com') {
    const hasApprovedColabTarget = segmentText.includes(APPROVED_30TB_COLAB_FOLDER_ID)
      || /(?:^|\s)--colab-30tb(?=\s|$|=)/i.test(segmentText);
    if (hasApprovedColabTarget) return null;
    return examinedLearningDeny(
      `mutating ${program} (${mutatingVerb}) with AGY_ACCOUNT=examinedlearning@gmail.com is only allowed for the approved 30 TB Colab folder (${APPROVED_30TB_COLAB_FOLDER_ID} or --colab-30tb)`,
      'Use drive-store, G:\\My Drive\\AI-Agent-Storage, or gws-stoicable (josh@stoicable.com) instead.',
    );
  }

  if ((program === 'gdocs' || program === 'gsheets' || program === 'gslides') && !effectiveAccount) {
    return examinedLearningDeny(
      `direct mutating ${program} (${mutatingVerb}) without AGY_ACCOUNT= or gws-stoicable defaults to examinedlearning@gmail.com`,
      EXAMINEDLEARNING_GUIDANCE,
    );
  }

  return null;
}

function checkDotNetOrDriveStoreOneDrive(program, args, segmentText, cwd) {
  if (program === 'drive-store' || program === 'gdrive') {
    for (let i = 0; i < args.length; i++) {
      const a = stripQuotes(args[i]);
      if (/^(?:--out|-o|--output)$/i.test(a) && args[i + 1] && isOneDrivePath(args[i + 1], cwd)) {
        return oneDriveDeny(args[i + 1]);
      }
      if (/^--out=/i.test(a)) {
        const val = a.slice('--out='.length);
        if (isOneDrivePath(val, cwd)) return oneDriveDeny(val);
      }
    }
  }
  if (/\[(?:System\.)?IO\.(?:File|Directory)\]::(?:WriteAll\w+|AppendAll\w+|Copy|Move|Delete|CreateDirectory)/i.test(segmentText)) {
    const copyMatch = /\[(?:System\.)?IO\.File\]::Copy\s*\(\s*([^,)]+),\s*([^,)]+)/i.exec(segmentText);
    if (copyMatch) {
      if (isOneDrivePath(copyMatch[2], cwd)) return oneDriveDeny(copyMatch[2]);
    } else if (/onedrive/i.test(segmentText)) {
      const strArgs = [...segmentText.matchAll(/(["'])((?:\\.|(?!\1)[^\\])*)\1/g)].map(m => m[2]);
      const hit = strArgs.find(s => isOneDrivePath(s, cwd));
      if (hit) return oneDriveDeny(hit);
    }
  }
  return null;
}

const INLINE_LIT_RE = /^(?:[rbuRBU]{0,2})(["'])((?:\\.|(?!\1)[^\\])*)\1$/;
const READONLY_OPEN_MODE_RE = /^(?:r[btU]?|[btU]r|U)$/;
const PATH_READONLY_METHOD_RE = /^\.(?:read_text|read_bytes|exists|is_file|is_dir|is_symlink|stat|lstat|iterdir|glob|rglob|resolve|expanduser|absolute|as_posix|as_uri|name|stem|suffix|suffixes|parent|parents|parts|anchor|drive|root|samefile|match)$/i;

function extractBalancedParenBody(str, openParenIdx) {
  let depth = 0;
  let quote = '';
  for (let i = openParenIdx; i < str.length; i++) {
    const c = str[i];
    if (quote) {
      if (c === '\\') { i++; continue; }
      if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") { quote = c; continue; }
    if (c === '(') depth++;
    else if (c === ')') {
      depth--;
      if (depth === 0) return { body: str.slice(openParenIdx + 1, i), endIdx: i };
    }
  }
  return { body: str.slice(openParenIdx + 1), endIdx: str.length - 1 };
}

function splitInlineArgs(argList) {
  const parts = [];
  let cur = '';
  let quote = '';
  let depth = 0;
  for (let i = 0; i < argList.length; i++) {
    const c = argList[i];
    if (quote) {
      cur += c;
      if (c === '\\') { cur += argList[++i] ?? ''; continue; }
      if (c === quote) quote = '';
      continue;
    }
    if (c === '"' || c === "'") { quote = c; cur += c; continue; }
    if (c === '(' || c === '[' || c === '{') { depth++; cur += c; continue; }
    if (c === ')' || c === ']' || c === '}') { depth = Math.max(0, depth - 1); cur += c; continue; }
    if (c === ',' && depth === 0) {
      if (cur.trim()) parts.push(cur.trim());
      cur = '';
      continue;
    }
    cur += c;
  }
  if (cur.trim()) parts.push(cur.trim());
  return parts;
}

function checkInlineTargetExpr(expr, cwd, fallbackTarget) {
  const cleaned = String(expr ?? '').trim().replace(/^[A-Za-z_][A-Za-z0-9_]*\s*=\s*/, '');
  const litMatch = INLINE_LIT_RE.exec(cleaned);
  if (!litMatch) return oneDriveDeny(fallbackTarget);
  if (isOneDrivePath(litMatch[2], cwd)) return oneDriveDeny(litMatch[2]);
  return null;
}

function maskCheckedSpans(str, spans) {
  if (!spans.length) return str;
  const chars = str.split('');
  for (const [start, end] of spans) {
    const s = Math.max(0, start);
    const e = Math.min(chars.length, end);
    for (let i = s; i < e; i++) chars[i] = ' ';
  }
  return chars.join('');
}

function isInsideSpans(idx, spans) {
  return spans.some(([s, e]) => idx >= s && idx < e);
}

function extendEndOverChainedMethod(code, endIdx, methodRe) {
  const after = code.slice(endIdx + 1);
  const cm = methodRe.exec(after);
  if (!cm) return endIdx + 1;
  const openIdx = endIdx + 1 + cm[0].length - 1;
  const { endIdx: chainEnd } = extractBalancedParenBody(code, openIdx);
  return chainEnd + 1;
}

function checkInlineCode(code, cwd, envAgyAccount) {
  if (typeof code !== 'string' || !code.trim()) return null;

  const cwdInOneDrive = Boolean(cwd && (cwd === '__ONEDRIVE__' || isOneDrivePath(cwd)));

  // 1. Inline code writing/deleting/copying/moving to OneDrive (explicit path, env var, or relative target inside OneDrive cwd).
  // Inspects every mutating/open call-site directly (no brittle outer regex gate) and masks checked spans before a residual fallback check.
  if (cwdInOneDrive || /onedrive/i.test(code) || ONEDRIVE_ENV_RE.test(code)) {
    const fallbackTarget = ONEDRIVE_ENV_RE.test(code)
      ? 'OneDrive environment path'
      : (cwdInOneDrive ? cwd : 'OneDrive');
    const checkedSpans = [];
    const safeHandleVars = new Set();

    // 1a. Copy calls: only destination (2nd arg / dst=) is mutated; 1st arg is read-only source.
    const copyCallRe = /(?:\b(?:shutil\.)?copy(?:2|file|tree)?|\b(?:fs(?:Promises)?\.)?(?:copyFile(?:Sync)?|cp(?:Sync)?)|File\]::Copy)\s*\(/gi;
    for (const m of code.matchAll(copyCallRe)) {
      const { body, endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
      const args = splitInlineArgs(body);
      if (args.length < 2) { checkedSpans.push([m.index, endIdx + 1]); continue; } // e.g. dict.copy()
      const dstArg = args.find(a => /^(?:dst|dest|destination)\s*=/i.test(a)) ?? args[1];
      const hit = checkInlineTargetExpr(dstArg, cwd, fallbackTarget);
      if (hit) return hit;
      checkedSpans.push([m.index, endIdx + 1]);
    }

    // 1b. Move/rename/replace calls: both source (removed) and destination are mutated (exclude 2-arg str.replace).
    const moveCallRe = /(?:\b(?:shutil\.)?move|\bos\.(?:rename|replace)|(?<![.\w])(?:rename|replace)|\b(?:fs(?:Promises)?\.)?rename(?:Sync)?|File\]::Move)\s*\(/gi;
    for (const m of code.matchAll(moveCallRe)) {
      const { body, endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
      const args = splitInlineArgs(body);
      if (args.length < 2) continue;
      const srcHit = checkInlineTargetExpr(args[0], cwd, fallbackTarget);
      if (srcHit) return srcHit;
      const dstHit = checkInlineTargetExpr(args[1], cwd, fallbackTarget);
      if (dstHit) return dstHit;
      checkedSpans.push([m.index, endIdx + 1]);
    }

    // 1c. Chained .rename(dst) / single-arg .replace(dst) (avoids 2-arg str.replace(a, b)).
    const pathChainMoveRe = /\.(?:rename|replace)\s*\(/gi;
    for (const m of code.matchAll(pathChainMoveRe)) {
      if (isInsideSpans(m.index, checkedSpans)) continue;
      const { body, endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
      const args = splitInlineArgs(body);
      if (args.length !== 1) { checkedSpans.push([m.index, endIdx + 1]); continue; }
      const hit = checkInlineTargetExpr(args[0], cwd, fallbackTarget);
      if (hit) return hit;
      checkedSpans.push([m.index, endIdx + 1]);
    }

    // 1d. Path(...) constructors (evaluated before openCallRe so Path(...).open(...) is handled & masked first).
    const pathCtorRe = /(?:\b(?:Pure(?:Posix|Windows)?)?Path)\s*\(/g;
    const hasAnyWriteHint = CODE_WRITE_HINT_RE.test(code);
    for (const m of code.matchAll(pathCtorRe)) {
      const { body, endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
      const after = code.slice(endIdx + 1);
      const chainMatch = /^\s*(\.[A-Za-z_][A-Za-z0-9_]*)(?:\s*\()?/i.exec(after);
      const method = chainMatch ? chainMatch[1] : '';
      if (method && PATH_READONLY_METHOD_RE.test(method)) {
        const spanEnd = chainMatch[0].endsWith('(')
          ? extractBalancedParenBody(code, endIdx + 1 + chainMatch[0].length - 1).endIdx + 1
          : endIdx + 1 + chainMatch[0].length;
        checkedSpans.push([m.index, spanEnd]);
        continue;
      }
      if (/^\.open$/i.test(method) && chainMatch && chainMatch[0].endsWith('(')) {
        const openStart = endIdx + 1 + chainMatch[0].length - 1;
        const { body: openBody, endIdx: openEnd } = extractBalancedParenBody(code, openStart);
        const openArgs = splitInlineArgs(openBody);
        const modeArg = openArgs.find(a => /^mode\s*=/i.test(a)) ?? (openArgs.length && !/^[A-Za-z_][A-Za-z0-9_]*\s*=/.test(openArgs[0]) ? openArgs[0] : null);
        const modeLit = modeArg ? INLINE_LIT_RE.exec(modeArg.replace(/^mode\s*=\s*/i, '').trim()) : null;
        if (!modeArg || (modeLit && READONLY_OPEN_MODE_RE.test(modeLit[2]))) {
          checkedSpans.push([m.index, openEnd + 1]);
          continue;
        }
      }
      if (!method && !hasAnyWriteHint) {
        checkedSpans.push([m.index, endIdx + 1]);
        continue;
      }
      const parts = splitInlineArgs(body);
      if (!parts.length) return oneDriveDeny(fallbackTarget);
      const resolvedParts = [];
      for (const p of parts) {
        const lm = INLINE_LIT_RE.exec(p);
        if (!lm) return oneDriveDeny(fallbackTarget);
        resolvedParts.push(lm[2]);
      }
      const joined = resolvedParts.join('/');
      if (isOneDrivePath(joined, cwd)) return oneDriveDeny(joined);
      const spanEnd = extendEndOverChainedMethod(
        code,
        endIdx,
        /^\s*\.(?:write_text|write_bytes|unlink|rmdir|mkdir|touch|open)\s*\(/i,
      );
      checkedSpans.push([m.index, spanEnd]);
    }

    // 1e. open / openSync calls (standalone, require('fs').openSync, fs.open, fs.promises.open, io.open, codecs.open, os.open, etc.).
    const openCallRe = /\bopen(?:Sync)?\s*\(/gi;
    for (const m of code.matchAll(openCallRe)) {
      if (isInsideSpans(m.index, checkedSpans)) continue;
      const { body, endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
      const args = splitInlineArgs(body);
      if (!args.length) { checkedSpans.push([m.index, endIdx + 1]); continue; }
      const modeArg = args.find(a => /^(?:mode|flags)\s*=/i.test(a))
        ?? (args.length >= 2 && !/^[A-Za-z_][A-Za-z0-9_]*\s*=/.test(args[1]) ? args[1] : null);
      const cleanedMode = modeArg ? modeArg.replace(/^(?:mode|flags)\s*=\s*/i, '').trim() : null;
      const modeLit = cleanedMode ? INLINE_LIT_RE.exec(cleanedMode) : null;
      if (!modeArg || (modeLit && READONLY_OPEN_MODE_RE.test(modeLit[2]))) {
        checkedSpans.push([m.index, endIdx + 1]);
        continue;
      }
      const hit = checkInlineTargetExpr(args[0], cwd, fallbackTarget);
      if (hit) return hit;
      const after = code.slice(endIdx + 1);
      const asMatch = /^\s+as\s+([A-Za-z_][A-Za-z0-9_]*)\b/.exec(after);
      if (asMatch) safeHandleVars.add(asMatch[1]);
      const before = code.slice(Math.max(0, m.index - 40), m.index);
      const assignMatch = /([A-Za-z_][A-Za-z0-9_]*)\s*=\s*$/.exec(before);
      if (assignMatch) safeHandleVars.add(assignMatch[1]);
      const spanEnd = extendEndOverChainedMethod(
        code,
        endIdx,
        /^\s*\.(?:write|writelines|truncate|close)\s*\(/i,
      );
      checkedSpans.push([m.index, spanEnd]);
    }

    // 1f. Single-target mutating calls (writeFile, unlink, remove, rmtree, mkdir, .NET WriteAll*, etc.).
    const singleMutateCallRe = /(?:\b(?:writeFile|appendFile|rm|rmdir|unlink|mkdir|truncate)(?:Sync)?|\bcreateWriteStream|\b(?:os\.)?(?:remove|unlink|rmdir|makedirs|mkdir)|\b(?:shutil\.)?rmtree|\bWriteAll(?:Text|Bytes|Lines)|\bAppendAll(?:Text|Lines)|\bCreateDirectory|\bFile\]::Delete)\s*\(/gi;
    for (const m of code.matchAll(singleMutateCallRe)) {
      if (isInsideSpans(m.index, checkedSpans)) continue;
      const { body, endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
      const args = splitInlineArgs(body);
      if (!args.length) continue;
      const hit = checkInlineTargetExpr(args[0], cwd, fallbackTarget);
      if (hit) return hit;
      checkedSpans.push([m.index, endIdx + 1]);
    }

    // Mask writes on handles proven to come from verified non-OneDrive open(...) calls.
    for (const v of safeHandleVars) {
      const handleWriteRe = new RegExp(String.raw`\b${v}\.(?:write|writelines|truncate)\s*\(`, 'g');
      for (const m of code.matchAll(handleWriteRe)) {
        const { endIdx } = extractBalancedParenBody(code, m.index + m[0].length - 1);
        checkedSpans.push([m.index, endIdx + 1]);
      }
    }

    // Residual fallback: any remaining unchecked write hint fails closed independently of other parsed calls.
    const residual = maskCheckedSpans(code, checkedSpans);
    if (CODE_WRITE_HINT_RE.test(residual)) return oneDriveDeny(fallbackTarget);
  }

  // 2. Inline code invoking Composio ONE_DRIVE_* mutating slugs.
  if (/composio/i.test(code)) {
    for (const m of code.matchAll(/\bONE_?DRIVE_[A-Z0-9_]+/gi)) {
      const hit = classifyOneDriveSlug(m[0], false);
      if (hit) return hit;
    }
  }

  // 3. Inline code spawning gdrive/gdocs/gsheets/gslides or shell commands.
  const spawnRe = /(?:subprocess\.(?:run|call|check_call|check_output|Popen)|os\.(?:system|popen|exec\w*|spawn\w*)|spawn(?:Sync)?|exec(?:Sync|File|FileSync)?|Start-Process)\s*\(([^)]{0,600})/gi;
  for (const m of code.matchAll(spawnRe)) {
    const lits = [...m[1].matchAll(/(["'])((?:\\.|(?!\1)[^\\])*)\1/g)].map(x => x[2]);
    if (!lits.length) continue;
    const joined = lits.length === 1 || /\s/.test(lits[0])
      ? lits[0]
      : lits.map(s => (/\s/.test(s) ? `"${s}"` : s)).join(' ');
    const hit = checkShellText(joined, 'bash', cwd, envAgyAccount, 1);
    if (hit) return hit;
  }

  return null;
}

function checkShellText(command, shell, initialCwd, envAgyAccount, depth = 0) {
  if (typeof command !== 'string' || !command.trim() || depth > 5) return null;

  const expanded = expandDriveVars(command);
  for (const sub of substitutionBodies(expanded, shell)) {
    const hit = checkShellText(sub, shell, initialCwd, envAgyAccount, depth + 1);
    if (hit) return hit;
  }

  const state = {
    cwd: initialCwd,
    cmdAgyAccount: null,
    envAgyAccount: envAgyAccount || null,
    segmentAgyAccount: null,
  };

  // PowerShell here-strings piped directly into an interpreter or shell: @'\n...\n'@ | python
  for (const hm of expanded.matchAll(/@(['"])\r?\n([\s\S]*?)\r?\n\1@\s*\|\s*([A-Za-z0-9_./\\-]+)/g)) {
    const targetProg = progName(hm[3]);
    if (INTERPRETER_PROGS.has(targetProg)) {
      const hit = checkInlineCode(hm[2], state.cwd, state.cmdAgyAccount || state.envAgyAccount);
      if (hit) return hit;
    } else if (SHELL_PROGS.has(targetProg)) {
      const isPs = targetProg === 'powershell' || targetProg === 'pwsh';
      const hit = checkShellText(hm[2], isPs ? 'powershell' : 'bash', state.cwd, state.cmdAgyAccount || state.envAgyAccount, depth + 1);
      if (hit) return hit;
    }
  }

  let lastPipedText = null;
  for (const unit of extractShellUnits(expanded, shell)) {
    const seg = unit.text;
    const pipedStdin = unit.pipedFromPrev ? lastPipedText : null;
    lastPipedText = null;

    const assigned = parseAgyAssignment(seg);
    if (assigned !== null) {
      state.cmdAgyAccount = assigned;
      if (!assigned) state.envAgyAccount = '';
      continue;
    }

    for (const target of redirectTargets(seg)) {
      if (isOneDrivePath(target, state.cwd)) return oneDriveDeny(target);
    }

    const tokens = tokenizeSegment(seg, shell);
    if (!tokens.length) continue;

    let i = 0;
    state.segmentAgyAccount = null;
    while (i < tokens.length) {
      const tok = tokens[i];
      const low = progName(tok);
      if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(tok)) {
        const eq = tok.indexOf('=');
        if (tok.slice(0, eq).toUpperCase() === 'AGY_ACCOUNT') {
          state.segmentAgyAccount = stripQuotes(tok.slice(eq + 1)).trim();
        }
        i++;
        continue;
      }
      if (/^\$env:[A-Za-z_][A-Za-z0-9_]*=/i.test(tok)) {
        const eq = tok.indexOf('=');
        if (tok.slice(5, eq).toUpperCase() === 'AGY_ACCOUNT') {
          state.segmentAgyAccount = stripQuotes(tok.slice(eq + 1)).trim();
        }
        i++;
        continue;
      }
      if (SHELL_WRAPPERS.has(low)) {
        i++;
        // Skip option tokens of wrappers like env -i / timeout 30 / sudo -u x
        if (low === 'env' || low === 'timeout' || low === 'sudo' || low === 'nice') {
          while (i < tokens.length && (/^-/.test(tokens[i]) || (low === 'timeout' && /^\d/.test(tokens[i])))) {
            i++;
          }
        }
        continue;
      }
      break;
    }
    if (i >= tokens.length) continue;

    const program = progName(tokens[i]);
    const args = tokens.slice(i + 1);

    if (program === 'echo' || program === 'printf' || program === 'write-output') {
      lastPipedText = args.filter(a => !/^-[neE]+$/.test(a)).map(stripQuotes).join(' ');
    }

    if (program === 'cd' || program === 'set-location' || program === 'sl' || program === 'pushd' || program === 'chdir') {
      const dest = args.find(a => a && !a.startsWith('-'));
      if (dest) {
        if (isOneDrivePath(dest, state.cwd)) state.cwd = '__ONEDRIVE__';
        else state.cwd = normalizeSlashPath(dest, state.cwd) ?? state.cwd;
      }
      continue;
    }

    if (isExemptOneDriveScriptSegment(program, args)) continue;
    if (isGwsStoicableSegment(program, args)) continue;

    if (program === 'start-process' || program === 'saps') {
      const spTokens = [];
      for (let k = 0; k < args.length; k++) {
        const a = stripQuotes(args[k]);
        if (!a) continue;
        if (/^-(?:filepath|file)$/i.test(a) && args[k + 1]) { spTokens.push(args[++k]); continue; }
        if (/^-(?:argumentlist|args)$/i.test(a) && args[k + 1]) {
          spTokens.push(stripQuotes(args[++k]).replace(/[,{}]/g, ' '));
          continue;
        }
        if (/^-(?:workingdirectory|verb|windowstyle|redirectstandard\w+|credential|wait|nonewwindow|passthru)$/i.test(a)) {
          if (!/^-(?:wait|nonewwindow|passthru)$/i.test(a)) k++;
          continue;
        }
        if (!a.startsWith('-')) spTokens.push(a);
      }
      if (spTokens.length) {
        const hit = checkShellText(spTokens.join(' '), 'powershell', state.cwd, state.segmentAgyAccount || state.cmdAgyAccount || state.envAgyAccount, depth + 1);
        if (hit) return hit;
      }
      continue;
    }

    if (SHELL_PROGS.has(program)) {
      const effAgy = state.segmentAgyAccount || state.cmdAgyAccount || state.envAgyAccount;
      if (program === 'iex' || program === 'invoke-expression') {
        const hit = checkShellText(args.join(' '), 'powershell', state.cwd, effAgy, depth + 1);
        if (hit) return hit;
        continue;
      }
      const isPs = program === 'powershell' || program === 'pwsh';
      const isCmd = program === 'cmd';
      const subShell = isPs ? 'powershell' : 'bash';
      const cIdx = args.findIndex(a => {
        if (isPs) return /^-(?:c|co|com|comm|comma|comman|command)$/i.test(a);
        if (isCmd) return /^\/[ck]$/i.test(a);
        return /^-[A-Za-z]*c[A-Za-z]*$/.test(a);
      });
      if (cIdx >= 0) {
        const hit = checkShellText(args.slice(cIdx + 1).join(' '), subShell, state.cwd, effAgy, depth + 1);
        if (hit) return hit;
        continue;
      }
      if (!hasScriptFileArg(args, true)) {
        for (const stdinBody of [unit.heredoc, unit.hereString, pipedStdin]) {
          if (!stdinBody) continue;
          const hit = checkShellText(stdinBody, subShell, state.cwd, effAgy, depth + 1);
          if (hit) return hit;
        }
      }
    }

    if (INTERPRETER_PROGS.has(program)) {
      const effAgy = state.segmentAgyAccount || state.cmdAgyAccount || state.envAgyAccount;
      const cIdx = args.findIndex(a => /^-(?:c|e|-eval)$/i.test(a));
      if (cIdx >= 0) {
        const hit = checkInlineCode(args.slice(cIdx + 1).join(' '), state.cwd, effAgy);
        if (hit) return hit;
        continue;
      }
      const mIdx = args.indexOf('-m');
      if (mIdx >= 0 && /^composio$/i.test(args[mIdx + 1] ?? '')) {
        for (const m of seg.matchAll(/\bONE_?DRIVE_[A-Z0-9_]+/gi)) {
          const hit = classifyOneDriveSlug(m[0], false);
          if (hit) return hit;
        }
        continue;
      }
      if (!hasScriptFileArg(args, false)) {
        for (const stdinBody of [unit.heredoc, unit.hereString, pipedStdin]) {
          if (!stdinBody) continue;
          const hit = checkInlineCode(stdinBody, state.cwd, effAgy);
          if (hit) return hit;
        }
      }
    }

    if (READONLY_SHELL_PROGRAMS.has(program)) {
      const dnHit = checkDotNetOrDriveStoreOneDrive(program, args, seg, state.cwd);
      if (dnHit) return dnHit;
      continue;
    }

    // Composio CLI or HTTP calls to backend.composio.dev
    if (program === 'composio' || (program === 'npx' && args.some(a => /^composio$/i.test(stripQuotes(a)))) ||
        (DOWNLOAD_CMDS.has(program) && /backend\.composio\.dev/i.test(seg))) {
      for (const m of seg.matchAll(/\bONE_?DRIVE_[A-Z0-9_]+/gi)) {
        const hit = classifyOneDriveSlug(m[0], false);
        if (hit) return hit;
      }
    }

    // Rule 2: Google Drive / Docs / Sheets / Slides CLI account guard
    if (DRIVE_CLI_PROGS.has(program)) {
      const driveHit = checkDriveCliSegment(program, args, seg, state);
      if (driveHit) return driveHit;
    }

    const extraOneDriveHit = checkDotNetOrDriveStoreOneDrive(program, args, seg, state.cwd);
    if (extraOneDriveHit) return extraOneDriveHit;

    // Rule 1b: Shell commands writing/copying/moving/deleting/downloading into a OneDrive path
    if (WRITE_DELETE_MOVE_CMDS.has(program)) {
      for (let k = 0; k < args.length; k++) {
        const a = stripQuotes(args[k]);
        if (!a) continue;
        if (/^-(?:value|inputobject|encoding|itemtype|filter|include|exclude|separator|delimiter)$/i.test(a)) {
          k++;
          continue;
        }
        if (/^-(?:value|inputobject|encoding|itemtype|filter|include|exclude|separator|delimiter)=/i.test(a)) {
          continue;
        }
        if (/^-(?:path|literalpath|filepath|destination|target|newname)$/i.test(a)) {
          const val = args[++k];
          if (val && isOneDrivePath(val, state.cwd)) return oneDriveDeny(val);
          continue;
        }
        if (/^-(?:path|literalpath|filepath|destination|target|newname)=/i.test(a)) {
          const val = a.slice(a.indexOf('=') + 1);
          if (isOneDrivePath(val, state.cwd)) return oneDriveDeny(val);
          continue;
        }
        if (a.startsWith('-') || /^\/[A-Za-z]$/.test(a)) continue;
        if (isOneDrivePath(a, state.cwd)) return oneDriveDeny(a);
      }
    }

    if (COPY_CMDS.has(program)) {
      let dest = null;
      const operands = [];
      for (let k = 0; k < args.length; k++) {
        const a = stripQuotes(args[k]);
        if (!a) continue;
        if (/^(?:-Destination|-t|--target-directory)$/i.test(a)) {
          dest = args[++k] ?? null;
          continue;
        }
        if (/^(?:-Destination=|-t=|--target-directory=)/i.test(a)) {
          dest = a.slice(a.indexOf('=') + 1);
          continue;
        }
        if (a.startsWith('-') || (program === 'robocopy' && /^\/[A-Za-z0-9:+-]+$/.test(a)) || (program === 'xcopy' && /^\/[A-Za-z]$/.test(a))) {
          continue;
        }
        operands.push(a);
      }
      if (!dest) {
        dest = program === 'robocopy' ? operands[1] : operands[operands.length - 1];
      }
      if (dest && isOneDrivePath(dest, state.cwd)) return oneDriveDeny(dest);
    }

    if (DOWNLOAD_CMDS.has(program)) {
      const operands = [];
      let explicitOut = null;
      let explicitDir = null;
      let curlRemoteName = false;
      let stdoutOnly = false;
      let wgetSpider = false;
      const isCurl = program === 'curl';
      const isWget = program === 'wget';
      const isAria = program === 'aria2c';

      for (let k = 0; k < args.length; k++) {
        const a = stripQuotes(args[k]);
        if (!a) continue;
        if (isCurl) {
          if (a === '-o' || a === '--output') { explicitOut = stripQuotes(args[++k] ?? ''); continue; }
          if (a.startsWith('--output=')) { explicitOut = stripQuotes(a.slice(9)); continue; }
          if (/^-o.+/.test(a)) { explicitOut = a.slice(2); continue; }
          if (a === '--output-dir') { explicitDir = stripQuotes(args[++k] ?? ''); continue; }
          if (a.startsWith('--output-dir=')) { explicitDir = stripQuotes(a.slice(13)); continue; }
          if (a === '-O' || a === '--remote-name' || a === '--remote-name-all' || a === '-J' || a === '--remote-header-name' ||
              /^-[A-Za-z]*[OJ][A-Za-z]*$/.test(a)) {
            curlRemoteName = true;
            continue;
          }
        } else if (isWget) {
          if (a === '--spider') { wgetSpider = true; continue; }
          if (a === '-O' || a === '--output-document') {
            const val = stripQuotes(args[++k] ?? '');
            if (val === '-') stdoutOnly = true; else explicitOut = val;
            continue;
          }
          if (a.startsWith('--output-document=')) {
            const val = stripQuotes(a.slice(18));
            if (val === '-') stdoutOnly = true; else explicitOut = val;
            continue;
          }
          if (/^-[A-Za-z]*O(.+)$/.test(a)) {
            const val = a.slice(a.indexOf('O') + 1);
            if (val === '-') stdoutOnly = true; else explicitOut = val;
            continue;
          }
          if (/^-[A-Za-z]*O$/.test(a)) {
            const val = stripQuotes(args[++k] ?? '');
            if (val === '-') stdoutOnly = true; else explicitOut = val;
            continue;
          }
          if (a === '-P' || a === '--directory-prefix') { explicitDir = stripQuotes(args[++k] ?? ''); continue; }
          if (a.startsWith('--directory-prefix=')) { explicitDir = stripQuotes(a.slice(19)); continue; }
          if (/^-P.+/.test(a)) { explicitDir = a.slice(2); continue; }
        } else if (isAria) {
          if (a === '-o' || a === '--out') { explicitOut = stripQuotes(args[++k] ?? ''); continue; }
          if (a.startsWith('--out=')) { explicitOut = stripQuotes(a.slice(6)); continue; }
          if (a === '-d' || a === '--dir') { explicitDir = stripQuotes(args[++k] ?? ''); continue; }
          if (a.startsWith('--dir=')) { explicitDir = stripQuotes(a.slice(6)); continue; }
        } else {
          if (/^(?:-OutFile|-Destination)$/i.test(a)) { explicitOut = stripQuotes(args[++k] ?? ''); continue; }
          if (/^(?:-OutFile=|-Destination=)/i.test(a)) { explicitOut = stripQuotes(a.slice(a.indexOf('=') + 1)); continue; }
        }
        if (a.startsWith('-')) continue;
        operands.push(a);
      }

      const effectiveDir = explicitDir ? (normalizeSlashPath(explicitDir, state.cwd) ?? explicitDir) : state.cwd;
      if (explicitDir && isOneDrivePath(explicitDir, state.cwd)) return oneDriveDeny(explicitDir);
      if (explicitOut && explicitOut !== '-' && isOneDrivePath(explicitOut, effectiveDir)) return oneDriveDeny(explicitOut);
      if (isCurl && curlRemoteName && !explicitOut && effectiveDir && (effectiveDir === '__ONEDRIVE__' || isOneDrivePath(effectiveDir))) {
        return oneDriveDeny(explicitDir || state.cwd);
      }
      if ((isWget && !wgetSpider && !stdoutOnly && !explicitOut) || (isAria && !explicitOut)) {
        if (operands.length && effectiveDir && (effectiveDir === '__ONEDRIVE__' || isOneDrivePath(effectiveDir))) {
          return oneDriveDeny(explicitDir || state.cwd);
        }
      }
      if (program === 'start-bitstransfer') {
        const dest = explicitOut || operands[1];
        if (dest && isOneDrivePath(dest, state.cwd)) return oneDriveDeny(dest);
        if (!dest && operands.length && state.cwd && (state.cwd === '__ONEDRIVE__' || isOneDrivePath(state.cwd))) {
          return oneDriveDeny(state.cwd);
        }
      }
    }

    if ((program === 'sed' || program === 'perl' || program === 'ruby') &&
        args.some(a => /^(?:-[A-Za-z]*i[A-Za-z]*(?:\.\w+)?|--in-place(?:=.*)?)$/.test(a))) {
      for (const a of args) {
        if (!a.startsWith('-') && isOneDrivePath(a, state.cwd)) return oneDriveDeny(a);
      }
    }

    if (program === 'dd') {
      for (const a of args) {
        if (/^of=/i.test(a) && isOneDrivePath(a.slice(3), state.cwd)) return oneDriveDeny(a.slice(3));
      }
    }
  }

  return null;
}

function checkShellCommand(command, cwd, env = process.env) {
  if (typeof command !== 'string' || !command.trim()) return null;
  const envAgy = typeof env?.AGY_ACCOUNT === 'string' ? env.AGY_ACCOUNT.trim() : '';

  const deobfPs = deobfuscateShell(command, 'powershell');
  const deobfBash = deobfuscateShell(command, 'bash');
  const encoded = decodeEncodedCommands(deobfPs, 'powershell');

  const variants = [
    [command, 'powershell'],
    [command, 'bash'],
  ];
  if (deobfPs !== command) variants.push([deobfPs, 'powershell']);
  if (deobfBash !== command) variants.push([deobfBash, 'bash']);
  for (const dec of encoded.decoded) variants.push([dec, 'powershell']);

  for (const [variant, shell] of variants) {
    const hit = checkShellText(variant, shell, cwd, envAgy, 0);
    if (hit) return hit;
  }
  return null;
}

function collectCodeArgs(input) {
  const out = [];
  const visit = (obj, depth) => {
    if (!obj || typeof obj !== 'object' || depth > 2) return;
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v === 'string' && CODE_ARG_KEYS.includes(k.toLowerCase())) out.push(v);
      else if (v && typeof v === 'object' && !Array.isArray(v) && /^(?:arguments|args|input|params|parameters)$/i.test(k)) {
        visit(v, depth + 1);
      }
    }
  };
  visit(input, 0);
  return out;
}

/**
 * Inspect a PreToolUse hook payload for prohibited OneDrive writes/mutations or unpinned
 * examinedlearning@gmail.com Drive/Docs/Sheets/Slides writes.
 * Returns null if allowed, or { decision: 'deny', category: string, reason: string }.
 */
export function checkDriveWriteGuard(rawOrPayload, { env = process.env } = {}) {
  const parsed = parsePayload(rawOrPayload);
  if (!parsed) return null;

  const ctx = getToolContext(parsed);

  const fileHit = checkFileToolOneDrive(ctx);
  if (fileHit) return fileHit;

  const mcpHit = checkMcpOneDrive(ctx);
  if (mcpHit) return mcpHit;

  if (ctx.command) {
    const shellHit = checkShellCommand(ctx.command, ctx.cwd, env);
    if (shellHit) return shellHit;
  }

  for (const code of collectCodeArgs(ctx.input)) {
    const codeHit = checkInlineCode(code, ctx.cwd, typeof env?.AGY_ACCOUNT === 'string' ? env.AGY_ACCOUNT.trim() : '');
    if (codeHit) return codeHit;
  }

  return null;
}
