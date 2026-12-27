#!/usr/bin/env node
// Rollout / startup-watchdog check: confirms the gateway config, plugin files, and (with --log)
// the live startup log show josh-estop-guard active. Read-only; run on the gateway host.
//   node verify-loaded.mjs [/data/.openclaw/openclaw.json] [--log /path/to/gateway.log] [--require-log]
// Exit 0 only when every requested check passes; exit 1 otherwise (fail closed).
import { accessSync, constants, readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PLUGIN_ID = 'josh-estop-guard';
const STARTUP_LINE = '[josh-estop-guard] ESTOP guard active';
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
for (let i = 0; i < args.length; i += 1) {
  if (args[i] === '--log') {
    logPath = args[i + 1] ?? '';
    if (!logPath) fail('--log requires a file path');
    i += 1;
  } else if (args[i] === '--require-log') {
    requireLog = true;
  } else if (!args[i].startsWith('--')) {
    cfgPath = args[i];
  } else {
    fail(`unknown argument: ${args[i]}`);
  }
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

if (requireLog && !logPath) fail('--require-log set but no --log path or OPENCLAW_GATEWAY_LOG provided');
if (logPath) {
  let logText;
  try { logText = readFileSync(logPath, 'utf8'); } catch (e) { fail(`cannot read gateway log ${logPath}: ${e.message}`); }
  const lines = logText.split(/\r?\n/);
  let lastActive = -1;
  let lastLoadError = -1;
  for (let i = 0; i < lines.length; i += 1) {
    if (lines[i].includes(STARTUP_LINE)) lastActive = i;
    if (lines[i].includes(PLUGIN_ID) && /(?:failed to load|error loading|cannot find module|syntaxerror|typeerror)/i.test(lines[i])) {
      lastLoadError = i;
    }
  }
  if (lastActive < 0) {
    fail(`gateway log ${logPath} is missing "${STARTUP_LINE}" (OpenClaw fails open when this plugin does not load — treat as FAILED rollout)`);
  }
  if (lastLoadError > lastActive) {
    fail(`gateway log ${logPath} records a load error for ${PLUGIN_ID} after the last active line`);
  }
  console.log(`OK: ${cfgPath}, plugin files, and ${logPath} confirm ${PLUGIN_ID} is configured and active.`);
} else {
  console.log(`OK: ${cfgPath} lists ${pluginDir} in plugins.load.paths, runtime files are present, and ${PLUGIN_ID} is enabled.`);
  console.log('Still to confirm: startup log line after restart (or re-run with --log <gateway.log> --require-log), and the marker-file block test (README step 5).');
}
