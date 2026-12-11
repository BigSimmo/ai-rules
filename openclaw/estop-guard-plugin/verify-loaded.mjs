#!/usr/bin/env node
// Rollout check: confirms the gateway config would load this plugin. Read-only; run on the gateway host.
//   node verify-loaded.mjs [/data/.openclaw/openclaw.json]
// It checks openclaw.json only (plugins.load.paths contains this plugin dir, and the plugin id is
// enabled). It cannot prove the running gateway loaded it: also look for the startup log line
// "[josh-estop-guard] ESTOP guard active" after restart, and do the marker-file test in the README.
import { readFileSync, realpathSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const PLUGIN_ID = 'josh-estop-guard';
const pluginDir = path.dirname(fileURLToPath(import.meta.url));
const cfgPath = process.argv[2] ?? '/data/.openclaw/openclaw.json';
const fail = (m) => { console.error(`FAIL: ${m}`); process.exit(1); };
const real = (p) => { try { return realpathSync(p); } catch { return path.resolve(p); } };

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

console.log(`OK: ${cfgPath} lists ${pluginDir} in plugins.load.paths and ${PLUGIN_ID} is enabled.`);
console.log('Still to confirm: startup log line after restart, and the marker-file block test (README step 4).');
