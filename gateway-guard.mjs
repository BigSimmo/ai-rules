// Hermes local gateway guard (lane B, 22 Nov 2026; lane N's proposal, Josh's decision 25).
// Agents may not restart or stop the Hermes local gateway directly: three unannounced restarts overnight each cost
// about two minutes of Hermes, a skipped Crosswalk cycle and a shutdown notice on Josh's phone, and a gateway started
// from an agent shell can die when that shell exits. The safe route is hermes\scripts\Restart-HermesGateway.ps1.
// Refused only when the words run as a command (also inside powershell -Command / cmd /c / bash -c); text that only
// mentions them (a log search, an echo, a file) passes. Starting the gateway is never refused, and neither is
// `hermes gateway status`. Override: Josh's own approval, then prefix the command with CLAUDE_ALLOW_GATEWAY_RESTART=1.
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { decodeEncodedCommands, deobfuscateShell, extractIexBodies, foldSimpleStringConcat } from './protect-ward-flow.mjs';

const PID_FILE = 'C:/Users/joshs/AppData/Local/hermes/gateway.pid';
// Josh, 10 Dec 2026: a plain `hermes gateway restart` is allowed without a prompt inside the 02:00-04:00 Australia/Perth (UTC+8, no DST)
// window, at most once per window (state file below; if it cannot be read or written the restart stays refused). Stops, kills and
// restarts outside the window are unchanged.
// Kept under the Hermes run folder, which the state-file guards already protect from agent writes and deletes.
const WINDOW_STATE_FILE = () => process.env.GATEWAY_RESTART_WINDOW_FILE || 'C:/Users/joshs/AppData/Local/hermes/run/gateway-restart-window.json';
export function perthRestartWindowKey(now = new Date()) {
  const perth = new Date(now.getTime() + 8 * 3600_000); // UTC+8 shifted, read with UTC getters
  const hour = perth.getUTCHours();
  if (hour < 2 || hour >= 4) return null;
  return perth.toISOString().slice(0, 10); // one window per Perth calendar day
}
function plainRestartOnly(variants, pid) {
  const hit = variants.filter(v => refused(v, pid));
  // The allowance covers exactly ONE restart invocation: no chaining / substitution / newline, and `gateway restart` appears once.
  const single = v => !/[;&|\n\r`]|\$\(/.test(v.replace(/^\s*&\s+/, '')) && (v.match(/\bgateway\s+restart\b/gi) || []).length === 1;
  return hit.length > 0 && hit.every(v => single(v) && !/\b(?:stop|kill|taskkill|terminate|disable|unregister|delete)\b|\/end\b|stop-process|spps/i.test(v));
}
// The adapter evaluates the same command once per shell grammar; the same command is not charged to the window twice in one process.
const consumedInProcess = new Set();
function consumeRestartWindow(now, command) {
  // GATEWAY_RESTART_WINDOW=off switches the allowance off (tests set it so a run never spends the real window).
  if (String(process.env.GATEWAY_RESTART_WINDOW ?? '').toLowerCase() === 'off') return false;
  const key = perthRestartWindowKey(now);
  if (!key) return false;
  if (consumedInProcess.has(`${key}\0${command}`)) return true;
  const file = WINDOW_STATE_FILE();
  try {
    // Legacy state file (read-only now): a window already recorded there stays spent.
    try { if (JSON.parse(readFileSync(file, 'utf8'))?.window === key) return false; } catch (e) { if (e?.code !== 'ENOENT') return false; }
    // Atomic claim: one marker per window, named after the window key, created exclusively. EEXIST = allowance already spent;
    // any other error fails closed.
    mkdirSync(path.dirname(file), { recursive: true });
    const marker = `${file}.${key}.used`;
    try {
      writeFileSync(marker, JSON.stringify({ window: key, usedAtUtc: now.toISOString() }), { flag: 'wx' });
    } catch (e) { return false; }
    consumedInProcess.add(`${key}\0${command}`);
    return true;
  } catch { return false; }
}

const OVERRIDE = /^\s*(?:CLAUDE_ALLOW_GATEWAY_RESTART=1\s|\$env:CLAUDE_ALLOW_GATEWAY_RESTART\s*=\s*["']?1["']?\s*;)/;
export const GATEWAY_REASON = 'Blocked: do not restart or stop the Hermes gateway directly. Use ' +
  'C:\\Users\\joshs\\AppData\\Local\\hermes\\scripts\\Restart-HermesGateway.ps1 -Reason "..." -Announce, or ask lane N. ' +
  'If Hermes told you to restart it after a plugin install, that is the reason to give the script. ' +
  'Starting a stopped gateway (schtasks /Run /TN Hermes_Gateway) and `hermes gateway status` are allowed. ' +
  'If Josh explicitly approves a direct restart, prefix the command with CLAUDE_ALLOW_GATEWAY_RESTART=1; never edit or disable this hook.';

function gatewayPid() {
  try { const m = readFileSync(PID_FILE, 'utf8').match(/\d{2,}/); return m ? m[0] : null; } catch { return null; }
}

// Split into statement sequences (; & && || newlines), and within each statement split pipeline stages on single |.
function splitPipelines(text) {
  const stmts = [];
  let pipe = [], cur = '', q = null;
  const pushStage = () => { if (cur.trim()) pipe.push(cur.trim()); cur = ''; };
  const endStmt = () => { pushStage(); if (pipe.length) stmts.push(pipe); pipe = []; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) { cur += c; if (c === q) q = null; continue; }
    if (c === '"' || c === "'") { q = c; cur += c; continue; }
    if (c === '|' && text[i + 1] !== '|' && text[i - 1] !== '|') { pushStage(); continue; }
    if (c === '|' && text[i + 1] === '|') { endStmt(); i++; continue; }
    if ((c === '\n' || c === '\r') && pipe.length && !cur.trim()) continue;
    if (c === ';' || c === '&' || c === '\n' || c === '\r') { endStmt(); continue; }
    cur += c;
  }
  endStmt();
  return stmts;
}
function words(stmt) {
  return (stmt.match(/"[^"]*"|'[^']*'|\S+/g) ?? []);
}
const unquote = w => w.replace(/^(["'])([\s\S]*)\1$/, '$2');
const prog = w => unquote(w).replace(/^[&.]\s*/, '').replace(/\\/g, '/').split('/').pop().toLowerCase().replace(/\.(exe|cmd|bat|ps1)$/, '');
const WRAPPERS = new Set(['powershell', 'pwsh', 'cmd', 'bash', 'sh', 'start-process', 'invoke-expression', 'iex']);

function stmtRefused(stmt, pid, depth) {
  let w = words(stmt);
  while (w.length && /^[A-Za-z_][A-Za-z0-9_]*=/.test(w[0])) w = w.slice(1); // VAR=x prefixes
  if (w.length && w[0] === '&') w = w.slice(1);
  if (!w.length) return false;
  const p = prog(w[0]);
  const args = w.slice(1).map(unquote);
  const low = args.map(a => a.toLowerCase());
  if (WRAPPERS.has(p) && depth < 3) {
    // Re-check the text a wrapper runs (powershell -Command "...", cmd /c ..., bash -c '...').
    const inner = args.filter(a => !/^[-/](?:nop|noprofile|noninteractive|executionpolicy|bypass|windowstyle|hidden|c|command|k|filepath|argumentlist|wait|nonewwindow|verb|passthru)$/i.test(a))
      .join(' ').replace(/,/g, ' ');
    return refused(inner, pid, depth + 1);
  }
  if (p === 'hermes') {
    // Global options may come first: `hermes --profile default gateway restart` (lane Q review, 22 Nov).
    const i = low.indexOf('gateway');
    if (i >= 0 && low.slice(0, i).every(a => a.startsWith('-') || !/^(gateway|status|start)$/.test(a)) && /^(restart|stop)$/.test(low[i + 1] ?? '')) return true;
  }
  // Kills by name: Stop-Process -Name hermes, taskkill /IM hermes.exe (not python in general).
  if (/^(stop-process|spps|taskkill|kill|pkill)$/.test(p) && low.some(a => /^hermes(\.exe)?$/.test(a.replace(/^[$(`]+|[`)]+(?:\.id)?$/g, '')))) return true;
  if (/^python(3(\.\d+)?)?$|^py$/.test(p) && low.includes('-m') && low.some(a => /^hermes_cli(\.main)?$/.test(a))) {
    const i = low.indexOf('gateway'); if (i >= 0 && /^(restart|stop)$/.test(low[i + 1] ?? '')) return true;
  }
  const text = low.join(' ');
  if (p === 'schtasks' && /\/end\b/.test(text) && /hermes_gateway/.test(text)) return true;
  if ((p === 'stop-scheduledtask' || p === 'disable-scheduledtask' || p === 'unregister-scheduledtask') && /hermes_gateway/.test(text)) return true;
  if (pid && (p === 'stop-process' || p === 'kill' || p === 'taskkill' || p === 'spps') && args.some(a => a.replace(/^\/?pid[:=]?/i, '') === pid)) return true;
  if (p === 'wmic' && /process/i.test(text) && (text.includes('hermes') || (pid && text.includes(pid))) && /\b(?:terminate|delete)\b/i.test(text)) return true;
  if (/^(?:get-wmiobject|gwmi|get-ciminstance|gcim)$/i.test(p) && (text.includes('hermes') || (pid && text.includes(pid))) && /\.terminate\s*\(/i.test(text)) return true;
  if (/\.(?:terminate)\s*\(/i.test(stmt) && (text.includes('hermes') || (pid && text.includes(pid))) && /win32_process/i.test(stmt)) return true;
  return false;
}

function refused(text, pid, depth = 0) {
  for (const stages of splitPipelines(text)) {
    if (stages.some(s => stmtRefused(s, pid, depth))) return true;
    // `Get-Process hermes | Stop-Process` / `Get-CimInstance Win32_Process ... hermes ... | Invoke-CimMethod -MethodName Terminate`.
    const lookup = stages.findIndex(s => {
      const w = words(s);
      if (!w.length) return false;
      const p = prog(w[0]);
      if (/^(get-process|gps|ps)$/.test(p) && w.slice(1).some(a => /^hermes(\.exe)?$/i.test(unquote(a)))) return true;
      return /^(get-ciminstance|gcim|get-wmiobject|gwmi)$/.test(p) && /hermes/i.test(s);
    });
    if (lookup >= 0 && stages.slice(lookup + 1).some(s => {
      const w = words(s);
      if (!w.length) return false;
      const p = prog(w[0]);
      if (/^(stop-process|spps|kill)$/.test(p)) return true;
      if (p === 'invoke-cimmethod' && /\bterminate\b/i.test(s)) return true;
      if (p === 'remove-ciminstance') return true;
      return /\.terminate\s*\(/i.test(s);
    })) return true;
  }
  return false;
}

/** Returns the refusal reason (or { decision, reason } when override is present and overrideMode !== 'allow'), or null. `raw` is the hook's stdin JSON text. */
export function gatewayDecision(raw, { overrideMode = 'allow', now = new Date() } = {}) {
  let payload; try { payload = JSON.parse(raw); } catch { return null; }
  const input = payload?.tool_input ?? payload?.toolInput;
  if (!input || typeof input !== 'object') return null;
  const command = ['command', 'CommandLine', 'commandLine', 'script', 'cmd', 'code', 'powershell'].map(k => input[k]).find(v => typeof v === 'string');
  if (!command) return null;
  const hasOverride = OVERRIDE.test(command);
  if (hasOverride && overrideMode === 'allow') return null;
  const variants = [command];
  const dBash = deobfuscateShell(command, 'bash');
  if (dBash !== command) variants.push(dBash);
  const dPs = deobfuscateShell(command, 'powershell');
  if (dPs !== command && dPs !== dBash) variants.push(dPs);
  for (const shell of ['powershell', 'bash']) {
    for (const d of decodeEncodedCommands(command, shell).decoded) if (d && !variants.includes(d)) variants.push(d);
  }
  for (const v of [...variants]) {
    for (const body of extractIexBodies(v, 'powershell')) if (body && !variants.includes(body)) variants.push(body);
    if (v.includes('+') && /\b(?:powershell|pwsh|python[\d.]*|py|node)\b/i.test(v)) {
      const folded = foldSimpleStringConcat(v);
      if (folded !== v && !variants.includes(folded)) variants.push(folded);
    }
  }
  const pid = gatewayPid();
  if (!variants.some(v => refused(v, pid))) return null;
  if (!hasOverride && plainRestartOnly(variants, pid) && consumeRestartWindow(now, command)) return null;
  if (hasOverride) {
    return { decision: overrideMode === 'ask' ? 'ask' : 'deny', reason: GATEWAY_REASON };
  }
  return GATEWAY_REASON;
}
