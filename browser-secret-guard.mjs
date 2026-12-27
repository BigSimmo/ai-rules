// Shared browser, sensitive-origin, and 1Password guard (Phase 2 Bucket B8, updated 30 Nov 2026).
// Blocks:
//   1. Chrome/Edge remote debugging attachment on port 9222 (kept 19 Dec 2026: it exposes Josh's signed-in browser, core 5)
//   2. Reads/copies/access of personal Chrome or Edge User Data profiles (Google\Chrome\User Data, Microsoft\Edge\User Data)
//   3. 1Password CLI secret extraction in agent shells (op read, op item get, op document get, op inject, op run)
//   4. Browser/URL/MCP calls targeting sensitive origins (WA Health, webmail, 1Password web, banks; government dropped 19 Dec 2026)
//   5. 1Password MCP server tools: a read-only call whose every named vault is positively non-Personal is allowed on every
//      host without asking (Josh, 19 Dec 2026 guard strip). Anything else asks where supported and is denied where the host
//      cannot ask; a host that opts in with allowNonPersonalVaultMcp (Codex) gets a deny instead of an ask (see scopedOnePasswordMcpDecision).
//      These raw routes stay gated because they can hand a value to the model. Since 7 Dec 2026 (Josh's decision) the
//      sanctioned agentvault connector is the fill-only route to every vault, Personal included on the PC through the
//      1Password app's own approval prompt; its calls still get the 9222, profile, op-secret and sensitive-site checks.
// Allows isolated agent browser profiles, ordinary public URLs (e.g. https://example.com),
// and non-secret op metadata commands (op --version, op whoami, op vault list).
import { readFileSync } from 'node:fs';
import { domainToUnicode } from 'node:url';
import { decodeEncodedCommands, deobfuscateShell, extractIexBodies, foldSimpleStringConcat } from './protect-ward-flow.mjs';

const DEFAULT_SHELL_PATTERNS = {
  cdp_port_9222_regex:
    '(?:--remote-debugging-port(?:=|\\s+|:)["\']?9222\\b|(?:https?|wss?)://(?:localhost|127\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}|0\\.0\\.0\\.0|\\[::1?\\]):9222(?:[/?#\\s"\']|$)|(?:localhost|127\\.\\d{1,3}\\.\\d{1,3}\\.\\d{1,3}|0\\.0\\.0\\.0|\\[::1?\\]):9222\\b)',
  personal_browser_profiles_regex:
    '(?:Google[\\\\/]+Chrome(?:\\s+(?:Beta|Dev|Canary|SxS))?[\\\\/]+(?:User(?:\\\\?\\s*|_)Data|USERDA~\\d)|Microsoft[\\\\/]+Edge(?:\\s+(?:Beta|Dev|Canary|SxS))?[\\\\/]+(?:User(?:\\\\?\\s*|_)Data|USERDA~\\d)|Mozilla[\\\\/]+Firefox[\\\\/]+Profiles)',
  onepassword_cli_secret_regex:
    '(?:^|[\\s;&|(`"\'={])(?:"(?:[^"\\r\\n]*[\\\\/])?op(?:\\.exe)?"|\'(?:[^\'\\r\\n]*[\\\\/])?op(?:\\.exe)?\'|(?:[A-Za-z]:[\\\\/][^\\s"\'`]*[\\\\/])?op(?:\\.exe)?["\']?)\\s+(?:(?:--?[A-Za-z0-9_][A-Za-z0-9_-]*(?:=[^\\s]+|\\s+[^\\s-][^\\s]*)?\\s+)*)(?:read|inject|run|item\\s+get|document\\s+get)\\b',
};

// Josh, 19 Dec 2026 (guard strip): government origins are no longer off-limits; WA Health and webmail
// (browser send would bypass the mail guard, core 4), 1Password and bank / payment pages stay refused (core 4, 5 and 6).
const DEFAULT_SENSITIVE_ORIGINS = {
  exact_or_subdomain: [
    'health.wa.gov.au',
    'outlook.office.com',
    'outlook.office365.com',
    'outlook.live.com',
    'mail.google.com',
    'outlook.cloud.microsoft',
    'm365.cloud.microsoft',
    'login.live.com',
    'mail.yahoo.com',
    'mail.proton.me',
    'mail.protonmail.com',
    'login.microsoftonline.com',
    '1password.com',
    '1password.ca',
    '1password.eu',
    'nab.com.au',
    'commbank.com.au',
    'anz.com',
    'anz.com.au',
    'westpac.com.au',
    'macquarie.com',
    'macquarie.com.au',
    'ing.com.au',
    'bendigobank.com.au',
    'suncorp.com.au',
    'bankwest.com.au',
    'stgeorge.com.au',
    'hsbc.com.au',
    'boq.com.au',
    'ubank.com.au',
    'bankofmelbourne.com.au',
    'banksa.com.au',
    // Josh, 10 Dec 2026: the loose 'bank' / 'banking' label and the bankof / onlinebank / netbank prefixes are replaced by exact hosts.
    'bankofamerica.com',
    'netbank.com.au',
  ],
  sensitive_host_labels: [
    '1password',
    'commbank',
    'westpac',
    'bankwest',
    'bendigobank',
    'ubank',
  ],
  sensitive_host_label_prefixes: [],
};

const DEFAULT_ALWAYS_ASK_MCP_SERVERS = ['1password', 'onepassword'];
// Names a Personal vault can carry (Personal, Private, Employee, Primary): any vault name containing one is refused.
const DEFAULT_PERSONAL_VAULT_MARKERS = ['personal', 'private', 'employee', 'primary'];
// Agent vaults named in vault-rule; any other vault is accepted by NAME only (an ID cannot be proven non-Personal).
const DEFAULT_ALLOWED_VAULT_IDS = ['7tagrg6hpcwf2ul6laiuv74egi', 'fgp4sytzn7gzj7ssc5q66wna4e'];

function loadGuardConfig() {
  let parsed = null;
  try {
    const specUrl = new URL('./sensitive-patterns.json', import.meta.url);
    parsed = JSON.parse(readFileSync(specUrl, 'utf8'));
  } catch {
    // Fall back to embedded canonical rules so the guard never fails open if JSON cannot be read.
  }

  const g = parsed?.browser_and_secret_shell_guards;
  const o = parsed?.sensitive_origins;
  const m = parsed?.memory_policy;

  const exactOrSubdomain = Array.isArray(o?.exact_or_subdomain) && o.exact_or_subdomain.length
    ? o.exact_or_subdomain
    : DEFAULT_SENSITIVE_ORIGINS.exact_or_subdomain;
  const hostLabels = Array.isArray(o?.sensitive_host_labels) && o.sensitive_host_labels.length
    ? o.sensitive_host_labels
    : DEFAULT_SENSITIVE_ORIGINS.sensitive_host_labels;
  const hostLabelPrefixes = Array.isArray(o?.sensitive_host_label_prefixes)
    ? o.sensitive_host_label_prefixes
    : DEFAULT_SENSITIVE_ORIGINS.sensitive_host_label_prefixes;
  const opMcp = parsed?.onepassword_mcp_scope;
  const opMarkers = Array.isArray(opMcp?.personal_vault_name_markers) && opMcp.personal_vault_name_markers.length
    ? opMcp.personal_vault_name_markers : DEFAULT_PERSONAL_VAULT_MARKERS;
  const opIds = Array.isArray(opMcp?.allowed_vault_ids) ? opMcp.allowed_vault_ids : DEFAULT_ALLOWED_VAULT_IDS;
  const alwaysAskServers = Array.isArray(m?.always_ask_mcp_servers) && m.always_ask_mcp_servers.length
    ? m.always_ask_mcp_servers
    : DEFAULT_ALWAYS_ASK_MCP_SERVERS;

  return {
    cdp: new RegExp((g && g.cdp_port_9222_regex) || DEFAULT_SHELL_PATTERNS.cdp_port_9222_regex, 'i'),
    profile: new RegExp((g && g.personal_browser_profiles_regex) || DEFAULT_SHELL_PATTERNS.personal_browser_profiles_regex, 'i'),
    opSecret: new RegExp((g && g.onepassword_cli_secret_regex) || DEFAULT_SHELL_PATTERNS.onepassword_cli_secret_regex, 'i'),
    exactOrSubdomain: exactOrSubdomain.map(d => String(d).trim().toLowerCase()).filter(Boolean),
    hostLabels: new Set(hostLabels.map(l => String(l).trim().toLowerCase()).filter(Boolean)),
    hostLabelPrefixes: hostLabelPrefixes.map(p => String(p).trim().toLowerCase()).filter(Boolean),
    opPersonalMarkers: [...new Set([...DEFAULT_PERSONAL_VAULT_MARKERS, ...opMarkers].map(s => String(s).trim().toLowerCase()).filter(Boolean))],
    opAllowedVaultIds: new Set(opIds.map(s => String(s).trim().toLowerCase()).filter(Boolean)),
    alwaysAskServers: alwaysAskServers.map(s => String(s).trim().toLowerCase()).filter(Boolean),
  };
}

const CONFIG = loadGuardConfig();
// The one-step undo (same switch as hardstops.mjs): restores the always-ask on every 1Password MCP call.
const strictGuard = () => String(process.env.HARDSTOPS_STRICT ?? '').trim() === '1';

const FILE_EDIT_TOOL_RE = /^(?:Write|Edit|MultiEdit|NotebookEdit|write_file|edit_file|replace|replace_file_content|multi_replace_file_content|write_to_file|write|search_replace|hashline_edit|apply_patch|functions\.apply_patch)$/i;
const SHELL_TOOL_RE = /^(?:Bash|PowerShell|exec_command|functions\.exec_command|run_command|run_shell_command|ShellTool|run_terminal_command|terminal|execute_code|process|mcp__Windows-MCP__Shell|mcp__Windows-MCP__PowerShell)$/i;
const EXEMPT_NON_BROWSER_SERVER_RE = /^(?:supermemory|outlook[-_]?local|crosswalk|paperclip|notion(?:_notion)?|github(?:-mcp-server)?|clinical[-_]?rag|gcloud[-_]?mcp|cloudflare(?:_cloudflare)?|railway[-_]?mcp|context7(?:_context7)?|deepwiki)$/i;
// These servers are not browsers, but they take URLs and they may never be a way round the sensitive-site and
// port-9222 denies, so those two checks always run for them whether or not a browser keyword appears in the call.
const ALWAYS_CHECK_SERVER_RE = /^(?:external[-_]?agents|edge[-_]?hub|sentry|hermes)$/i;
const MAIL_URL_CHECK_SERVER_RE = /^(?:gmail|mail)$/i;
// The sanctioned agent-vault connector (agentvault/agentvault-mcp.mjs; Josh's decision, 3 Dec 2026). It is the one
// explicit allow entry for vault access: matched only from the tool's own mcp__agentvault__ prefix (whole name), and only
// AFTER the 1Password always-ask check, so any name that also carries 1password/onepassword is still refused. It gets
// no exemption: the op-secret, 9222, personal-profile and sensitive-site checks always run on its arguments.
export const SANCTIONED_VAULT_SERVER = 'agentvault';
const SCHEME_URL_RE = /\b(?:https?|wss?):\/\/(?:[^\s"'<>\/?#@]*@)?(\[[0-9a-f:]+\]|[^\s"'<>\/:?#]+)(?::(\d{1,5}))?/gi;
const HOST_PORT_RE = /(?<![\w@.\/-])((?:\d{1,3}\.){3}\d{1,3}|localhost|(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}):(\d{2,5})(?![\w])/gi;
const BROWSER_TOOL_OR_SERVER_RE = /(?:chrome|browser|playwright|puppeteer|devtools|browserbase|browser[-_]?use|selenium|cua|computer[-_]?use|node_repl|read_url|open_url|navigate|goto|firecrawl|web[-_]?(?:fetch|extract|scrape|crawl)|(?:^|__)(?:fetch|webfetch|fetch[-_]?(?:url|page|webpage)|read[-_]?web[-_]?page|read[-_]?url[-_]?content|get[-_]?webpage)(?:$|__)|http[-_]?(?:get|fetch|request))/i;
const URL_ARG_KEY_RE = /^(?:url|uri|href|target_?url|page_?url|start_?url|origin|domain|host|website|endpoint)$/i;
const URL_OR_DOMAIN_RE = /(?:https?|wss?):\/\/([^\s/"'<>:?#]+)|(?<![@\w.-])((?:xn--[a-z0-9-]+|[a-z0-9\u0080-\uffff](?:[a-z0-9\u0080-\uffff-]{0,61}[a-z0-9\u0080-\uffff])?\.)+(?:com\.au|gov\.au|org\.au|net\.au|com|org|net|ca|eu|au))\b/gi;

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
    return { toolName: '', serverName: '', mcpToolName: '', input: {}, command: payload };
  }
  const call = payload.toolCall && typeof payload.toolCall === 'object' ? payload.toolCall : {};
  const rawToolName = String(payload.tool_name ?? payload.toolName ?? call.name ?? '').trim();
  const outerInput = [payload.tool_input, payload.toolInput, call.args, payload.args].find(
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

  const cmd = [outerInput.command, outerInput.CommandLine, outerInput.commandLine, outerInput.cmd, outerInput.code, outerInput.script, outerInput.powershell]
    .find(v => typeof v === 'string') || '';

  // The only server name an exemption may trust is the one in the tool's own mcp__<server>__ prefix. A ServerName,
  // server_name or serverName argument is caller-controlled text and must never relax a check.
  const prefixMatch = /^mcp__([^_](?:[^_]|_(?!_))*)__/.exec(rawToolName);
  const prefixServer = prefixMatch ? prefixMatch[1] : '';
  // Every server name the call claims, in any form: mcp__srv__tool, mcp_srv_tool, srv/tool and the ServerName
  // envelope arguments. These can only ADD checks (ALWAYS_CHECK_SERVER_RE); none of them can grant an exemption.
  const claimedServers = new Set();
  // Known names are matched case-insensitively and with underscores inside them (mcp_external_agents_query,
  // MCP_hermes_fetch). Matching a name only adds checks; no claimed name can grant an exemption.
  const single = /^mcp_{1,2}(external[-_]?agents|edge[-_]?hub|sentry|hermes|gmail|mail)(?=_)/i.exec(rawToolName);
  if (single) claimedServers.add(single[1]);
  for (const v of [prefixServer, serverName, outerInput.ServerName, outerInput.serverName, outerInput.server_name, input.ServerName, input.serverName, input.server_name]) {
    if (typeof v === 'string' && v.trim()) claimedServers.add(v.trim());
  }
  return { toolName: rawToolName, serverName, prefixServer, claimedServers: [...claimedServers], mcpToolName, input, command: cmd };
}

const CONFUSABLES = {
  '\u0430': 'a', '\u0435': 'e', '\u0456': 'i', '\u043e': 'o', '\u0440': 'p', '\u0441': 'c', '\u0443': 'y',
  '\u0445': 'x', '\u0455': 's', '\u0458': 'j', '\u04bb': 'h', '\u043a': 'k', '\u043c': 'm', '\u0442': 't',
  '\u0432': 'b', '\u0570': 'h', '\u0578': 'n', '\u0585': 'o', '\u03b1': 'a', '\u03b5': 'e', '\u03b9': 'i',
  '\u03bf': 'o', '\u03c1': 'p', '\u03ba': 'k', '\u0131': 'i',
};

function normalizeHostForSensitivity(rawHost) {
  let s = String(rawHost || '').trim().replace(/^\.+/, '');
  if (s.includes('@')) s = s.slice(s.lastIndexOf('@') + 1);
  s = s.replace(/\[[^\]]*\]/, m => m).replace(/(?<!\]):\d+$/, '').replace(/\.+$/, '');
  if (s.includes('xn--')) {
    try { s = domainToUnicode(s) || s; } catch { /* keep raw */ }
  }
  s = s.normalize('NFKC').toLowerCase();
  let folded = '';
  for (const ch of s) folded += CONFUSABLES[ch] || ch;
  return folded.normalize('NFD').replace(/[\u0300-\u036f]/g, '');
}

function isSensitiveHost(host) {
  const h = normalizeHostForSensitivity(host);
  if (!h) return false;
  for (const dom of CONFIG.exactOrSubdomain) {
    if (h === dom || h.endsWith('.' + dom)) return true;
  }
  for (const label of h.split('.').filter(Boolean)) {
    if (CONFIG.hostLabels.has(label)) return true;
    if (CONFIG.hostLabelPrefixes.some(pref => label.startsWith(pref))) return true;
  }
  return false;
}

function* walkStrings(value, keyHint = '', depth = 0) {
  if (depth > 8 || value === null || value === undefined) return;
  if (typeof value === 'string') {
    yield [keyHint, value];
  } else if (Array.isArray(value)) {
    for (const item of value) yield* walkStrings(item, keyHint, depth + 1);
  } else if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) yield* walkStrings(v, k, depth + 1);
  }
}

function findSensitiveOrigin(input) {
  for (const [keyHint, text] of walkStrings(input)) {
    if (!text) continue;
    URL_OR_DOMAIN_RE.lastIndex = 0;
    let m;
    while ((m = URL_OR_DOMAIN_RE.exec(text)) !== null) {
      const candidate = (m[1] || m[2] || '').trim().toLowerCase();
      if (isSensitiveHost(candidate)) return candidate;
    }
    const trimmed = text.trim();
    if (trimmed.includes('://')) {
      try {
        const parsed = new URL(trimmed);
        if (isSensitiveHost(parsed.hostname)) return parsed.hostname.toLowerCase();
      } catch {
        // Ignore unparseable URL strings after regex scan above.
      }
    } else if (URL_ARG_KEY_RE.test(keyHint) && isSensitiveHost(trimmed)) {
      return trimmed.toLowerCase();
    }
  }
  return null;
}

function splitPipesOutsideQuotes(text) {
  const parts = [];
  let cur = '', quote = '';
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (c === '\\' && quote && quote !== "'" && (text[i + 1] === quote || text[i + 1] === '\\')) {
      cur += c + text[i + 1];
      i++;
      continue;
    }
    if (quote) { if (c === quote) quote = ''; cur += c; continue; }
    if (c === '"' || c === "'") { quote = c; cur += c; continue; }
    if (c === '|') {
      if (text[i + 1] === '|') return null;
      parts.push(cur.trim());
      cur = '';
      continue;
    }
    cur += c;
  }
  if (quote) return null;
  parts.push(cur.trim());
  return parts;
}

function splitStatementsOutsideQuotes(text) {
  const out = [];
  let cur = '', q = '';
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === q && (q === "'" || text[i - 1] !== '\\')) q = '';
      cur += c;
      continue;
    }
    if (c === '"' || c === "'") { q = c; cur += c; continue; }
    if (c === ';' || c === '\r' || c === '\n') {
      if (cur.trim()) out.push(cur.trim());
      cur = '';
      continue;
    }
    if ((c === '&' || c === '|') && text[i + 1] === c) {
      if (cur.trim()) out.push(cur.trim());
      cur = '';
      i++;
      continue;
    }
    cur += c;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
}

function stripSearchPatternOnly(stmt) {
  const tokens = stmt.match(/"(?:\\.|[^"])*"|'(?:[^']*)'|\S+/g);
  if (!tokens || tokens.length < 2) return stmt;
  const prog = tokens[0].replace(/^["']|["']$/g, '').replace(/^.*[\\/]/, '').replace(/\.exe$/i, '').toLowerCase();
  const isGitGrep = prog === 'git' && /\bgrep\b/i.test(stmt);
  const isSearch = /^(?:rg|grep|egrep|fgrep|ag|findstr|select-string|sls)$/.test(prog) || isGitGrep;
  if (!isSearch) return stmt;
  const out = [];
  let blanked = false;
  let afterSearchVerb = !isGitGrep;
  for (let i = 0; i < tokens.length; i++) {
    const t = tokens[i];
    if (!afterSearchVerb) {
      out.push(t);
      if (t.toLowerCase() === 'grep') afterSearchVerb = true;
      continue;
    }
    if (i === 0) { out.push(t); continue; }
    if (/^-(?:e|regexp|pattern)$/i.test(t) || /^--(?:regexp|pattern)$/i.test(t)) {
      out.push(t);
      if (i + 1 < tokens.length) { out.push('PATTERN'); i++; blanked = true; }
      continue;
    }
    if (/^--(?:regexp|pattern)=/i.test(t)) {
      out.push('--regexp=PATTERN');
      blanked = true;
      continue;
    }
    if (/^["']?-/.test(t)) {
      if (/^-(?:[ABCDmgt]|-max-count|-after-context|-before-context|-context|-glob|-type)$/.test(t)) {
        if (i + 1 >= tokens.length) return stmt;
        out.push(t, tokens[++i]);
        continue;
      }
      // Unknown switches and file-taking search modes (-f/--file/--files/-Path) keep every operand visible.
      if (!/^(?:-[EFGPHIhiIlLnNqRrSsuvwxoc]+|--(?:fixed-strings|ignore-case|line-number|recursive|quiet|hidden|no-ignore))$/.test(t) && !/^-SimpleMatch$/i.test(t)) return stmt;
      out.push(t);
      continue;
    }
    if (!blanked) {
      out.push('PATTERN');
      blanked = true;
      continue;
    }
    out.push(t);
  }
  return out.join(' ');
}

function isPureReadOnlyInspect(command) {
  if (typeof command !== 'string') return false;
  const trimmed = command.trim();
  if (!trimmed || /\$\(|`|[;&<>\r\n]/.test(trimmed)) return false;
  if (/(?:^|\s)--pre(?:-glob)?(?:[\s=]|$)/i.test(trimmed.replace(/["'`]/g, ''))) return false; // rg --pre runs a program
  const parts = splitPipesOutsideQuotes(trimmed);
  if (!parts || parts.some(p => !p)) return false;
  const [head, ...tail] = parts;
  const headOk = /^(?:rg|grep|findstr|select-string|sls|echo|write-output|write-host)\b/i.test(head)
    || /^git(?:\.exe)?(?:\s+-C\s+(?:"[^"]*"|'[^']*'|\S+))?\s+(?:grep|log|diff|show|status)\b/i.test(head);
  if (headOk) {
    return tail.every(stage => (
      /^head(?:\s+(?:-(?:n|lines)(?:\s+|=)\d+|-\d+|-n\d+))*$/i.test(stage)
      || /^(?:(?:Microsoft\.PowerShell\.Utility\\)?Select-Object|select)(?:\s+-(?:First|Last|Skip)\s+\d+)+$/i.test(stage)
    ));
  }
  if (/^(?:Get-Content|gc|cat)\b/i.test(head) && tail.length >= 1) {
    return tail.some(s => /^(?:Select-String|sls|findstr|grep|rg)\b/i.test(s))
      && tail.every(s => /^(?:Select-String|sls|findstr|grep|rg|(?:Microsoft\.PowerShell\.Utility\\)?Select-Object|select|head)\b/i.test(s));
  }
  return false;
}

// Josh, 12 Dec 2026: harmless searches that merely mention "op read" (grep, rg, git grep ...) were blocked.
// A pipeline whose every stage starts with a plain read/search/format program never runs `op`, so the words are data.
// Command substitution, process substitution, backticks and xargs/exec-style stages are not covered and stay checked.
const SEARCH_STAGE_HEAD = /^(?:rg|grep|egrep|fgrep|findstr|select-string|sls|head|tail|sort|uniq|wc|cut|tr|nl|cat|type|gc|get-content|(?:Microsoft\.PowerShell\.Utility\\)?select-object|select|measure-object|format-table|ft|out-string|git(?:\.exe)?(?:\s+-C\s+(?:"[^"]*"|'[^']*'|\S+))?\s+(?:grep|log|diff|show|status|blame))(?:\s|$)/i;
function isSearchOnlyPipeline(stmt) {
  if (typeof stmt !== 'string') return false;
  const trimmed = stmt.trim();
  if (!trimmed || /\$\(|`|<\(|>\(|[\r\n]/.test(trimmed)) return false;
  // PowerShell scriptblocks ({ ... }, @{ e = { ... } }) run code inside Select-Object/Format-Table/Measure-Object.
  if (/[{}]/.test(trimmed)) return false;
  // A single & (background/separator) or ; starts another command; only the 2>&1 style redirect is allowed.
  if (/[;&]/.test(trimmed.replace(/\d?>&\d/g, ''))) return false;
  if (/(?:^|\s)--pre(?:-glob)?(?:[\s=]|$)|--ext-diff|--textconv|(?:^|\s)-c\s/i.test(trimmed.replace(/["'`]/g, ''))) return false;
  const parts = splitPipesOutsideQuotes(trimmed);
  if (!parts || !parts.length || parts.some(p => !p)) return false;
  return parts.every(p => SEARCH_STAGE_HEAD.test(p.trim()));
}

function checkShellCommand(command) {
  if (!command || typeof command !== 'string') return null;
  const variants = [command];
  const dBash = deobfuscateShell(command, 'bash');
  if (dBash !== command) variants.push(dBash);
  const dPs = deobfuscateShell(command, 'powershell');
  if (dPs !== command && dPs !== dBash) variants.push(dPs);
  for (const shell of ['powershell', 'bash']) {
    const enc = decodeEncodedCommands(command, shell);
    for (const d of enc.decoded) if (d && !variants.includes(d)) variants.push(d);
  }
  for (const v of [...variants]) {
    for (const body of extractIexBodies(v, 'powershell')) if (body && !variants.includes(body)) variants.push(body);
    if (v.includes('+') && /\b(?:python[\d.]*|py|node|deno|bun|powershell|pwsh)\b/i.test(v)) {
      const folded = foldSimpleStringConcat(v);
      if (folded !== v && !variants.includes(folded)) variants.push(folded);
    }
  }

  for (const variant of variants) {
    for (const stmt of splitStatementsOutsideQuotes(variant)) {
      const readOnlyInspect = isPureReadOnlyInspect(stmt);

      if (CONFIG.cdp.test(stmt) && !readOnlyInspect) {
        return {
          decision: 'deny',
          category: 'cdp',
          reason:
            'BLOCKED: attaching to or launching browser remote debugging on port 9222 is forbidden. ' +
            "Josh's hard rule: never attach to personal browsers or port 9222. Use an isolated agent browser profile on a dedicated port instead.",
        };
      }

      const profileTarget = readOnlyInspect ? stripSearchPatternOnly(stmt) : stmt;
      if (CONFIG.profile.test(profileTarget)) {
        return {
          decision: 'deny',
          category: 'profile',
          reason:
            'BLOCKED: accessing personal Chrome or Edge User Data profiles (Google\\Chrome\\User Data or Microsoft\\Edge\\User Data) is forbidden. ' +
            'Use only isolated agent browser profiles (such as agent-browser-profile).',
        };
      }

      if (CONFIG.opSecret.test(stmt) && !readOnlyInspect && !isSearchOnlyPipeline(stmt)) {
        return {
          decision: 'deny',
          category: 'op_cli',
          reason:
            'BLOCKED: 1Password secret retrieval commands (op read / op item get / op document get / op inject / op run) are forbidden in agent shells. ' +
            'Use the agentvault connector instead (list/find_login for metadata, run to fill a value into one command without seeing it); ' +
            'non-secret checks like `op --version` or `op vault list` remain allowed.',
        };
      }
    }
  }

  return null;
}

// ---------------------------------------------------------------------------------------------------------------
// Scoped 1Password MCP access (opt-in, Codex). Default is DENY: the call is allowed only when it is a read-only
// tool on the 1Password server AND names at least one vault AND every vault it names is positively non-Personal.
// A PreToolUse hook sees only the request, never the response, so the vault must be provable from the arguments.
const OP_MCP_SERVER_RE = /^(?:1password|onepassword)$/;
const OP_READ_TOOL_RE = /^(?:get|read|resolve|find|search|list)[_-](?:item|items|login|logins|credential|credentials|secret_reference)$/i;
const OP_FORBIDDEN_TEXT_RE = /(?:totp|\botp\b|one[-_\s]?time|onetime|2fa|mfa|passkey|webauthn|credit|debit|\bcards?\b|cvv|cvc|payment|\bbank|checkout|\biban\b|\bbsb\b)/i;
const OP_VAULT_KEY_RE = /vault/i;
const OP_ALL_VAULTS_KEY_RE = /(?:all|every|any)[_-]?vaults?|include[_-]?all|account[_-]?wide/i;
const OP_REF_RE = /op:\/\/([^/\s"'<>]*)/gi;
const OP_ID_RE = /^[a-z0-9]{26}$/;
const OP_UUID_RE = /^[0-9a-f]{8}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{4}-?[0-9a-f]{12}$/i;

function normaliseVaultName(value) {
  let s = String(value ?? '');
  try { s = decodeURIComponent(s); } catch { /* keep raw */ }
  return s.normalize('NFKC').replace(/[\u0000-\u001f\u007f-\u009f\u00ad\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff]/g, '')
    .replace(/["'`]/g, '').trim().toLowerCase().replace(/\s+/g, ' ');
}

function vaultIdentifierVerdict(raw) {
  // Returns true only for a vault that is positively non-Personal.
  const v = normaliseVaultName(raw);
  if (!v || ['all', '*', 'any', 'default', 'none', 'null', 'undefined', 'true', 'false', 'current', 'auto'].includes(v)) return false;
  // A vault named by ID cannot be proven non-Personal from the text, so only configured IDs are accepted.
  if (OP_ID_RE.test(v) || OP_UUID_RE.test(v)) return CONFIG.opAllowedVaultIds.has(v);
  // A name with a non-ASCII character could be a look-alike of a Personal vault: refuse it.
  if (/[^\x20-\x7e]/.test(v)) return false;
  if (CONFIG.opPersonalMarkers.some(marker => v.includes(marker))) return false;
  return true;
}

function collectVaultIdentifiers(value, out, depth = 0, keyHint = '') {
  // out.ids: values found under a vault-like key or in an op:// reference; out.bad: structures that cannot be read.
  if (depth > 8 || value === null || value === undefined) {
    if (OP_VAULT_KEY_RE.test(keyHint)) out.bad = true;
    return;
  }
  if (typeof value === 'string') {
    if (OP_VAULT_KEY_RE.test(keyHint)) out.ids.push(value);
    OP_REF_RE.lastIndex = 0;
    let m;
    while ((m = OP_REF_RE.exec(value)) !== null) out.ids.push(m[1]);
    return;
  }
  if (Array.isArray(value)) {
    if (OP_VAULT_KEY_RE.test(keyHint) && value.length === 0) out.bad = true;
    for (const item of value) collectVaultIdentifiers(item, out, depth + 1, keyHint);
    return;
  }
  if (typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      if (OP_VAULT_KEY_RE.test(k) && typeof v !== 'string' && !Array.isArray(v) && !(v && typeof v === 'object')) out.bad = true;
      if (OP_ALL_VAULTS_KEY_RE.test(k) && v) out.bad = true;
      collectVaultIdentifiers(v, out, depth + 1, k);
    }
    return;
  }
  if (OP_VAULT_KEY_RE.test(keyHint)) out.bad = true;
}

/**
 * Decide a 1Password MCP call for a host that opted in. Returns null when allowed, otherwise a deny reason.
 * Fail-closed: no vault named, a vault that is not positively non-Personal, a TOTP/card/payment/passkey reference,
 * or a tool that is not a plain read all refuse.
 */
function scopedOnePasswordMcpDecision(ctx) {
  const deny = why => `BLOCKED: 1Password MCP is limited to read-only access in a vault positively identified as non-Personal (${why}). ` +
    'Name the vault explicitly (for example vault "Agent Browser Logins"). Personal, passkeys, one-time codes, SSO, consent screens and payment steps stay Josh\'s.';
  const server = String(ctx.prefixServer || '').trim().toLowerCase();
  if (!OP_MCP_SERVER_RE.test(server)) return deny('unrecognised server route');
  if ((ctx.claimedServers ?? []).some(name => !OP_MCP_SERVER_RE.test(String(name).trim().toLowerCase()))) return deny('mixed server claims');
  // The tool name comes only from the host's own mcp__<server>__<tool> name, never from a ToolName argument.
  const routed = /^mcp__[^_](?:[^_]|_(?!_))*__(.+)$/.exec(String(ctx.toolName || ''));
  const tool = routed ? routed[1].trim() : '';
  if (!OP_READ_TOOL_RE.test(tool)) return deny('tool is not a plain read');
  if (OP_FORBIDDEN_TEXT_RE.test(tool)) return deny('payment, card, passkey or one-time-code tool');
  for (const [key, text] of walkStrings(ctx.input)) {
    if (OP_FORBIDDEN_TEXT_RE.test(text) || OP_FORBIDDEN_TEXT_RE.test(key)) return deny('payment, card, passkey or one-time-code reference');
  }
  const found = { ids: [], bad: false };
  collectVaultIdentifiers(ctx.input, found);
  if (found.bad) return deny('vault argument is unreadable or account-wide');
  if (!found.ids.length) return deny('no vault named');
  if (!found.ids.every(vaultIdentifierVerdict)) return deny('vault is not positively non-Personal');
  return null;
}

function isAlwaysAskServer(toolName, serverName, mcpToolName) {
  const s = serverName.toLowerCase();
  const t = toolName.toLowerCase();
  const mt = mcpToolName.toLowerCase();
  return CONFIG.alwaysAskServers.some(name => (
    s === name
    || s.includes(name)
    || ((t.startsWith('mcp_') || t.includes('__') || Boolean(s)) && (t.includes(name) || mt.includes(name)))
  ));
}

/**
 * Inspect a shell command or tool payload for forbidden personal-browser, 1Password, or sensitive-origin access.
 * Returns null if allowed, or { decision: 'deny' | 'ask', category: string, reason: string }.
 */

// ---- browser_exec code analysis (Grok Bot, 9 Dec 2026, Josh's approval) ----
// browser_exec runs agent-written Python in the browser-use MCP server, so a sensitive host can be built at run time
// ('health' + '.wa.gov.au', chr(), base64, hex, reversed, ''.join([...])) and the code can read key files or env vars.
// Best-effort static decoding of string literals; it adds denies only and never relaxes another check.
const BX_KEY_FILE_RE = /(?:auth\.json|oauth_creds\.json|mcp_oauth_tokens\.json|credentials\.json|\.dpapi\b|\.netrc\b|id_rsa|id_ed25519|[\\/]\.ssh[\\/]|Login Data|[\\/]Cookies\b|Local State|(?:^|[\\/'"])\.env\b|browser[-_]harness|keyring|win32cred|CredRead|cmdkey|\bop\s+(?:read|item\s+get)|1password)/i;
const BX_ENV_NAME_RE = /\b[A-Z0-9_]*(?:API_KEY|_TOKEN|SECRET|PASSWORD)[A-Z0-9_]*\b/g;
const BX_ENV_NAME_EXCLUDE_RE = /^(?:.*_)?(?:MAX_TOKENS|TOKEN_COUNT|PUBLIC_KEY|KEYBOARD(?:_|$))|_(?:SELECTOR|FIELD|INPUT|LABEL|BUTTON|PLACEHOLDER|COUNT|SIZE|LEN|LENGTH|LIMIT|TYPE|NAME|MODE|ID|PATH|URL)$/i;
const BX_ENV_DUMP_RE = /\bos\.environ\b(?!\s*\[\s*['"]BH_OPEN_LIVE_URL['"]\s*\]\s*=)|\bos\.getenv\s*\(|\benviron\.(?:copy|items|keys|values|get)\b|\bfrom\s+os\s+import\s+[^#\n]*\b(?:environ|getenv)\b|(?<!\w\.)(?:\benviron\s*\[(?!\s*['"]BH_OPEN_LIVE_URL['"]\s*\]\s*=)|\bgetenv\s*\()|\bprintenv\b|Get-ChildItem\s+env:|\bos\.system\s*\(|\bos\.popen\s*\(|\bsubprocess\b/i;

function hasBxSecretEnvName(text) {
  BX_ENV_NAME_RE.lastIndex = 0;
  let m;
  while ((m = BX_ENV_NAME_RE.exec(text)) !== null) {
    if (!BX_ENV_NAME_EXCLUDE_RE.test(m[0])) return true;
  }
  return false;
}

function evalSafeIntExpr(expr) {
  const clean = String(expr || '').trim();
  if (!clean || !/^[0-9a-fA-FxXoObB+\-*/()\s]+$/.test(clean)) return null;
  const tokens = clean.match(/0[xX][0-9a-fA-F]+|0[oO][0-7]+|0[bB][01]+|\d+|\/\/|[+\-*/()]/g);
  if (!tokens || tokens.join('').replace(/\s+/g, '') !== clean.replace(/\s+/g, '')) return null;
  let pos = 0;
  function parseExpr() {
    let val = parseTerm();
    if (val === null) return null;
    while (pos < tokens.length && (tokens[pos] === '+' || tokens[pos] === '-')) {
      const op = tokens[pos++];
      const rhs = parseTerm();
      if (rhs === null) return null;
      val = op === '+' ? val + rhs : val - rhs;
    }
    return val;
  }
  function parseTerm() {
    let val = parseFactor();
    if (val === null) return null;
    while (pos < tokens.length && (tokens[pos] === '*' || tokens[pos] === '//' || tokens[pos] === '/')) {
      const op = tokens[pos++];
      const rhs = parseFactor();
      if (rhs === null || rhs === 0) return null;
      val = op === '*' ? val * rhs : Math.trunc(val / rhs);
    }
    return val;
  }
  function parseFactor() {
    const t = tokens[pos];
    if (!t) return null;
    if (t === '+') { pos++; return parseFactor(); }
    if (t === '-') { pos++; const f = parseFactor(); return f === null ? null : -f; }
    if (t === '(') {
      pos++;
      const inner = parseExpr();
      if (inner === null || tokens[pos] !== ')') return null;
      pos++;
      return inner;
    }
    pos++;
    const n = Number(t);
    return Number.isInteger(n) ? n : null;
  }
  const res = parseExpr();
  return pos === tokens.length && res !== null && Number.isInteger(res) && res >= 0 && res <= 0x10FFFF ? res : null;
}
function bxPyUnescape(t) {
  return t
    .replace(/\\x([0-9a-f]{2})/gi, (_, h) => String.fromCharCode(parseInt(h, 16)))
    .replace(/\\u([0-9a-f]{4})/gi, (_, h) => String.fromCharCode(parseInt(h, 16)))
    .replace(/\\([0-7]{1,3})/g, (_, o) => String.fromCharCode(parseInt(o, 8)));
}
function bxDecodings(lit) {
  const out = [lit, lit.split('').reverse().join('')];
  try { out.push(decodeURIComponent(lit)); } catch { /* not percent-encoded */ }
  const b64 = lit.replace(/\s+/g, '');
  if (b64.length >= 8 && /^[A-Za-z0-9+/_-]+={0,2}$/.test(b64)) {
    try { out.push(Buffer.from(b64.replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString('latin1')); } catch { /* ignore */ }
  }
  if (lit.length >= 8 && /^(?:[0-9a-f]{2})+$/i.test(lit)) out.push(Buffer.from(lit, 'hex').toString('latin1'));
  return out;
}
const BX_COMPACT_DOMAINS = () => CONFIG.exactOrSubdomain.map(d => d.replace(/[^a-z0-9]/g, '')).filter(d => d.length >= 9);
export function browserExecCodeDecision(code) {
  if (typeof code !== 'string' || !code.trim()) return null;
  let src = code.replace(/\bchr\s*\(\s*([0-9a-fA-FxXoObB+\-*/()\s]{1,40})\s*\)/g, (full, expr) => {
    const val = evalSafeIntExpr(expr);
    return val === null ? full : `'${String.fromCodePoint(val)}'`;
  });
  const lits = [];
  const LIT_RE = /(?:\b[rbuf]{1,2})?('''|"""|'|")((?:\\[\s\S]|(?!\1)[\s\S])*?)\1/g;
  let m;
  while ((m = LIT_RE.exec(src)) !== null) lits.push(bxPyUnescape(m[2]));
  const texts = [];
  for (const l of lits) texts.push(...bxDecodings(l));
  const joined = lits.join('');
  texts.push(...bxDecodings(joined), lits.join('.'), lits.slice().reverse().join(''));
  for (const t of texts) {
    URL_OR_DOMAIN_RE.lastIndex = 0;
    let mm;
    while ((mm = URL_OR_DOMAIN_RE.exec(t)) !== null) {
      const cand = (mm[1] || mm[2] || '').trim().toLowerCase();
      if (isSensitiveHost(cand)) {
        return { decision: 'deny', category: 'sensitive_origin', reason: `BLOCKED: browser_exec code builds a sensitive origin (${cand}). 1Password and banking origins are off-limits to agent browser automation.` };
      }
    }
  }
  const compact = [code, ...texts].map(t => t.toLowerCase().replace(/[^a-z0-9]/g, '')).join('|');
  for (const d of BX_COMPACT_DOMAINS()) {
    if (compact.includes(d)) {
      return { decision: 'deny', category: 'sensitive_origin', reason: `BLOCKED: browser_exec code assembles a sensitive origin (${d}). Sensitive origins are off-limits to agent browser automation.` };
    }
  }
  const all = [code, src, ...texts].join('\n');
  if (BX_KEY_FILE_RE.test(all) || hasBxSecretEnvName([code, ...lits].join('\n'))) {
    return { decision: 'deny', category: 'secret_access', reason: 'BLOCKED: browser_exec code may not read key, credential, cookie or token files, or secret environment variables.' };
  }
  if (BX_ENV_DUMP_RE.test(code)) {
    return { decision: 'deny', category: 'secret_access', reason: 'BLOCKED: browser_exec code may not read or dump environment variables or run shell commands (only os.environ["BH_OPEN_LIVE_URL"] = "1" is allowed).' };
  }
  return null;
}

export function browserGuardDecision(rawOrPayload, { canAsk = false, allowNonPersonalVaultMcp = false } = {}) {
  const parsed = parsePayload(rawOrPayload);
  if (!parsed) return null;

  const ctx = getToolContext(parsed);

  if (ctx.command) {
    const shellHit = checkShellCommand(ctx.command);
    if (shellHit) return shellHit;
  }

  const cleanToolName = ctx.toolName.replace(/^functions\./, '');
  if (FILE_EDIT_TOOL_RE.test(cleanToolName)) {
    return null;
  }

  if (isAlwaysAskServer(ctx.toolName, ctx.serverName, ctx.mcpToolName)) {
    const scopedDeny = scopedOnePasswordMcpDecision(ctx);
    if (allowNonPersonalVaultMcp) {
      return scopedDeny ? { decision: 'deny', category: 'onepassword_mcp_scope', reason: scopedDeny } : null;
    }
    if (!scopedDeny && !strictGuard()) return null;
    return {
      decision: canAsk ? 'ask' : 'deny',
      category: 'always_ask_mcp',
      reason: canAsk
        ? '1Password MCP access always requires explicit confirmation from Josh. The agentvault connector is the fill-only route to vault items.'
        : 'BLOCKED: 1Password MCP access requires Josh\'s explicit confirmation, which this host/mode cannot prompt from a hook. Use the agentvault connector (fill-only) for vault items.',
    };
  }

  // Inspect MCP/URL/browser tool arguments for sensitive origins (skip pure shell tools and exempt mail/memory/repo tools).
  const isShellTool = SHELL_TOOL_RE.test(cleanToolName) && Boolean(ctx.command);
  const isExemptServer = ctx.prefixServer && EXEMPT_NON_BROWSER_SERVER_RE.test(ctx.prefixServer);
  // Any letter case adds the checks; adding checks is never an exemption.
  const sanctionedVault = ctx.prefixServer.toLowerCase() === SANCTIONED_VAULT_SERVER;
  const alwaysChecked = sanctionedVault || (ctx.claimedServers ?? []).some(name => ALWAYS_CHECK_SERVER_RE.test(name));
  const isBrowserOrUrlCall = !isShellTool && (alwaysChecked || (!isExemptServer && (
    BROWSER_TOOL_OR_SERVER_RE.test(ctx.toolName)
    || BROWSER_TOOL_OR_SERVER_RE.test(ctx.serverName)
    || BROWSER_TOOL_OR_SERVER_RE.test(ctx.mcpToolName)
  )));

  if (isBrowserOrUrlCall) {
    const hitsProtectedEndpoint = [...walkStrings(ctx.input)].some(([key, value]) => {
      if (CONFIG.cdp.test(value)) return true;
      if (!URL_ARG_KEY_RE.test(key)) return false;
      try { return new URL(value).port === '9222'; } catch { return false; }
    });
    if (hitsProtectedEndpoint) {
      return {
        decision: 'deny',
        category: 'cdp',
        reason: 'BLOCKED: browser access to the protected remote-debugging port is forbidden.',
      };
    }
    if (/browser_exec/i.test(`${ctx.mcpToolName} ${ctx.toolName}`) && typeof ctx.input?.code === 'string') {
      const bx = browserExecCodeDecision(ctx.input.code);
      if (bx) return bx;
    }
    const matchedOrigin = findSensitiveOrigin(ctx.input);
    if (matchedOrigin) {
      return {
        decision: 'deny',
        category: 'sensitive_origin',
        reason:
          `BLOCKED: browser/URL access to sensitive origin (${matchedOrigin}) is forbidden. ` +
          'WA Health, webmail, 1Password and banking origins are off-limits to agent browser automation.',
      };
    }
  }

  // Mail servers are not browsers, so the keyword heuristic never fires for them, but a URL handed to one can still
  // point at the debugging port or a sensitive site (mcp__gmail__get with http://127.0.0.1:9222/json). For them the
  // two checks run on URL-SHAPED values only (scheme://host[:port] or host:port) anywhere in the arguments. A bare
  // domain in an email body (no scheme, no port) is ordinary text and is left alone.
  const mailLike = (ctx.claimedServers ?? []).some(name => MAIL_URL_CHECK_SERVER_RE.test(name));
  if (!isShellTool && !isBrowserOrUrlCall && mailLike) {
    for (const [, value] of walkStrings(ctx.input)) {
      for (const re of [SCHEME_URL_RE, HOST_PORT_RE]) {
        re.lastIndex = 0;
        let m;
        while ((m = re.exec(value)) !== null) {
          const host = m[1] ?? '';
          const port = m[2] ?? '';
          if (port === '9222') {
            return { decision: 'deny', category: 'cdp', reason: 'BLOCKED: URL access to the protected remote-debugging port is forbidden.' };
          }
          if (isSensitiveHost(host)) {
            return {
              decision: 'deny',
              category: 'sensitive_origin',
              reason: `BLOCKED: URL access to sensitive origin (${host.toLowerCase()}) is forbidden. 1Password and banking origins are off-limits to agent URL fetching.`,
            };
          }
        }
      }
    }
  }

  return null;
}

/**
 * Backwards-compatible wrapper returning a BLOCKED reason string or null if allowed.
 */
export function browserSecretDecision(rawOrPayload) {
  return browserGuardDecision(rawOrPayload, { canAsk: false })?.reason ?? null;
}
