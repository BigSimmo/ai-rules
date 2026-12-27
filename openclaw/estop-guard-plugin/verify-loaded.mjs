#!/usr/bin/env node
// Rollout / startup-watchdog check: confirms the gateway config, plugin files, and (with --log)
// the live startup log show josh-estop-guard active for the CURRENT gateway invocation.
// Read-only; run on the gateway host.
//   node verify-loaded.mjs [/data/.openclaw/openclaw.json] \
//     [--log /path/to/gateway.log] [--require-log] \
//     [--since <ISO-8601-with-tz> | --after-byte <offset> | --pid <pid>]
// Exit 0 only when every requested check passes; exit 1 otherwise (fail closed).
import { accessSync, constants, readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PLUGIN_ID = 'josh-estop-guard';
const STARTUP_LINE = '[josh-estop-guard] ESTOP guard active';
const RESTART_BOUNDARY_RE = /\b(?:(?:starting openclaw|openclaw gateway\b.*\bstarting|gateway starting|gateway started|started openclaw gateway)\b|listening on wss?:\/\/)/i;
const LOAD_ERROR_RE = /(?:failed to load|error loading|cannot find module|syntaxerror|typeerror)/i;
const ISO_TS_RE = /\b(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2}))\b/;
const STRICT_ISO_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/;
const REQUIRED_FILES = [
  'index.js',
  'openclaw.plugin.json',
  'estop-core.mjs',
  'cloud-origin-core.mjs',
  'cloud-intake.mjs',
  'hardstops.mjs',
  'patient-filter.mjs',
];
const pluginDir = path.dirname(fileURLToPath(import.meta.url));
const fail = (m) => { console.error(`FAIL: ${m}`); process.exit(1); };
const real = (p) => { try { return realpathSync(p); } catch { return path.resolve(p); } };

const args = process.argv.slice(2);
let cfgPath = '/data/.openclaw/openclaw.json';
let logPath = process.env.OPENCLAW_GATEWAY_LOG || '';
let requireLog = false;
let sinceRaw = process.env.OPENCLAW_GATEWAY_STARTED_AT || '';
let afterByteRaw = process.env.OPENCLAW_GATEWAY_LOG_OFFSET ?? '';
let pidRaw = process.env.OPENCLAW_GATEWAY_PID || '';

for (let i = 0; i < args.length; i += 1) {
  if (args[i] === '--log') {
    logPath = args[i + 1] ?? '';
    if (!logPath) fail('--log requires a file path');
    i += 1;
  } else if (args[i] === '--require-log') {
    requireLog = true;
  } else if (args[i] === '--since') {
    sinceRaw = args[i + 1] ?? '';
    if (!sinceRaw) fail('--since requires an ISO-8601 timestamp with timezone');
    i += 1;
  } else if (args[i] === '--after-byte') {
    afterByteRaw = args[i + 1] ?? '';
    if (afterByteRaw === '') fail('--after-byte requires a non-negative integer byte offset');
    i += 1;
  } else if (args[i] === '--pid') {
    pidRaw = args[i + 1] ?? '';
    if (!pidRaw) fail('--pid requires a positive integer PID');
    i += 1;
  } else if (!args[i].startsWith('--')) {
    cfgPath = args[i];
  } else {
    fail(`unknown argument: ${args[i]}`);
  }
}

let sinceMs = null;
if (sinceRaw) {
  const norm = sinceRaw.trim().replace(' ', 'T');
  const parsed = STRICT_ISO_RE.test(norm) ? Date.parse(norm.replace(/([+-]\d{2})(\d{2})$/, '$1:$2')) : NaN;
  if (!Number.isFinite(parsed)) fail(`invalid --since timestamp (need ISO-8601 with timezone): ${sinceRaw}`);
  sinceMs = parsed;
}

let afterByte = null;
if (afterByteRaw !== '') {
  if (!/^\d+$/.test(String(afterByteRaw).trim())) fail(`invalid --after-byte offset (need non-negative integer): ${afterByteRaw}`);
  afterByte = Number(String(afterByteRaw).trim());
  if (!Number.isSafeInteger(afterByte) || afterByte < 0) fail(`invalid --after-byte offset: ${afterByteRaw}`);
}

let pidRe = null;
if (pidRaw) {
  const pidStr = String(pidRaw).trim();
  if (!/^[1-9]\d*$/.test(pidStr)) fail(`invalid --pid (need positive integer): ${pidRaw}`);
  pidRe = new RegExp(`(?:\\bpid\\s*[=:]\\s*${pidStr}\\b|\\[${pidStr}\\]|\\(${pidStr}\\))`, 'i');
}

for (const name of REQUIRED_FILES) {
  const full = path.join(pluginDir, name);
  try { accessSync(full, constants.R_OK); } catch (e) { fail(`missing or unreadable plugin file ${name}: ${e.message}`); }
}
let manifest;
try { manifest = JSON.parse(readFileSync(path.join(pluginDir, 'openclaw.plugin.json'), 'utf8')); } catch (e) {
  fail(`cannot read/parse openclaw.plugin.json: ${e.message}`);
}
if (manifest?.id !== PLUGIN_ID) fail(`openclaw.plugin.json id must be ${PLUGIN_ID} (got: ${JSON.stringify(manifest?.id)})`);

let cfg;
try { cfg = JSON.parse(readFileSync(cfgPath, 'utf8')); } catch (e) { fail(`cannot read/parse ${cfgPath}: ${e.message}`); }

const paths = cfg?.plugins?.load?.paths;
if (!Array.isArray(paths)) fail('plugins.load.paths is missing or not an array');
if (!paths.some((p) => typeof p === 'string' && real(p) === real(pluginDir))) {
  fail(`plugins.load.paths does not contain ${pluginDir} (has: ${JSON.stringify(paths)})`);
}

// Config shape for "enabled" is unverified against OpenClaw: accept plugins.entries.<id>.enabled
// (true or absent counts as enabled unless explicitly false) or the id listed in plugins.enabled.
const entry = cfg?.plugins?.entries?.[PLUGIN_ID];
const listed = Array.isArray(cfg?.plugins?.enabled) && cfg.plugins.enabled.includes(PLUGIN_ID);
// A present entry must be an object whose enabled is absent or boolean true; anything else
// ("false", 0, null, arrays) may be rejected or ignored by the gateway, so do not print OK for it.
if (entry !== undefined && (entry === null || typeof entry !== 'object' || Array.isArray(entry)
  || (entry.enabled !== undefined && entry.enabled !== true))) {
  fail(`${PLUGIN_ID} entry is malformed or not enabled (enabled must be absent or true): ${JSON.stringify(entry)}`);
}
if (!entry && !listed) fail(`${PLUGIN_ID} is not enabled (no plugins.entries.${PLUGIN_ID} or plugins.enabled entry)`);

const remoteUrl = entry?.config?.remoteUrl;
if (remoteUrl !== undefined) {
  try {
    const parsed = new URL(String(remoteUrl));
    if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') throw new Error('must use http or https');
  } catch (e) {
    fail(`${PLUGIN_ID} config.remoteUrl is invalid: ${e.message}`);
  }
}

const hasInvocationBoundary = sinceMs !== null || afterByte !== null || pidRe !== null;
if (requireLog && !logPath) fail('--require-log set but no --log path or OPENCLAW_GATEWAY_LOG provided');
if (requireLog && !hasInvocationBoundary) {
  fail('--require-log requires a current-invocation boundary (--since <ISO>, --after-byte <offset>, or --pid <pid>) so historical log lines from prior restarts cannot satisfy startup verification');
}

if (logPath) {
  let rawBuf;
  try { rawBuf = readFileSync(logPath); } catch (e) { fail(`cannot read gateway log ${logPath}: ${e.message}`); }
  if (afterByte !== null) {
    if (afterByte > rawBuf.length) {
      fail(`gateway log ${logPath} is shorter (${rawBuf.length} bytes) than --after-byte ${afterByte} (log rotated or offset stale; refusing historical evidence)`);
    }
    rawBuf = rawBuf.subarray(afterByte);
  }
  const allLines = rawBuf.toString('utf8').split(/\r?\n/);

  // Scope to the latest gateway startup boundary in the inspected slice so a restart without a fresh
  // active line cannot inherit an older process's startup log line.
  let startIdx = 0;
  for (let i = 0; i < allLines.length; i += 1) {
    if (RESTART_BOUNDARY_RE.test(allLines[i])) startIdx = i;
  }
  const lines = allLines.slice(startIdx);

  const lineMatchesInvocation = (line) => {
    if (pidRe && !pidRe.test(line)) return false;
    if (sinceMs !== null) {
      const m = ISO_TS_RE.exec(line);
      if (!m) return false;
      const t = Date.parse(m[1].replace(' ', 'T').replace(/([+-]\d{2})(\d{2})$/, '$1:$2'));
      if (!Number.isFinite(t) || t < sinceMs) return false;
    }
    return true;
  };

  let lastActive = -1;
  let lastLoadError = -1;
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (line.includes(STARTUP_LINE) && lineMatchesInvocation(line)) lastActive = i;
    if (line.includes(PLUGIN_ID) && LOAD_ERROR_RE.test(line)) {
      // Any matching load error after lastActive (or scoped to this invocation) invalidates readiness.
      if (!hasInvocationBoundary || lineMatchesInvocation(line) || lastActive >= 0) {
        lastLoadError = i;
      }
    }
  }
  if (lastActive < 0) {
    fail(`gateway log ${logPath} is missing current-invocation "${STARTUP_LINE}" (OpenClaw fails open when this plugin does not load — treat as FAILED rollout)`);
  }
  if (lastLoadError > lastActive) {
    fail(`gateway log ${logPath} records a load error for ${PLUGIN_ID} after the last active line`);
  }
  console.log(`OK: ${cfgPath}, plugin files, and ${logPath} confirm ${PLUGIN_ID} is configured and active for the current invocation.`);
} else {
  console.log(`OK: ${cfgPath} lists ${pluginDir} in plugins.load.paths, runtime files are present, and ${PLUGIN_ID} is enabled.`);
  console.log('Still to confirm: current-invocation startup log line after restart (re-run with --log <gateway.log> --after-byte <offset> --require-log), and the marker-file block test (README step 5).');
}
