#!/usr/bin/env node
// Launcher for agentvault-mcp.mjs on Windows. It reads the service-account token from Windows Credential Manager
// (Generic credential "agentvault/OP_SERVICE_ACCOUNT_TOKEN", via credman-token.ps1 -Action Read, stdout piped into this
// process only) and hands it to the server as the server's own environment. The token is never written to a file or
// the machine/user environment, never printed, and is not put in this process's environment: only the copy passed
// to serve() carries it, and agentvault-mcp.mjs already keeps it out of `run` children and redacts it.
// If Credential Manager has no entry, an OP_SERVICE_ACCOUNT_TOKEN inherited from the environment is used as before.
// agentvault-mcp.mjs itself is unchanged: every security check (SERVICE_ACCOUNT only, desktop off, pinned vaults,
// env stripping, redaction) still lives there.
import { execFileSync } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { serve } from './agentvault-mcp.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
export const CREDENTIAL_TARGET = 'agentvault/OP_SERVICE_ACCOUNT_TOKEN';
export const HELPER = path.join(HERE, 'credman-token.ps1');
const NOT_FOUND = 3;

/** Read the token from Credential Manager. Returns the string, or null when there is no entry. Throws a value-free Error otherwise. */
export function readCredentialToken({ exec = execFileSync, env = process.env, helper = HELPER } = {}) {
  const root = env.SystemRoot || env.SYSTEMROOT || 'C:\\Windows';
  const ps = path.win32.join(root, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
  try {
    const out = exec(ps, ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', helper, '-Action', 'Read'],
      { encoding: 'utf8', timeout: 30000, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 64 * 1024 });
    const t = String(out).trim();
    return t || null;
  } catch (e) {
    if (e && e.status === NOT_FOUND) return null;
    // Never forward e: its message, stdout and stderr could carry output from the helper.
    throw new Error(`Credential Manager read failed (exit ${typeof e?.status === 'number' ? e.status : 'unknown'}).`);
  }
}

/** Build the environment for serve(): a copy of env, with the Credential Manager token (if any) set on the copy only. */
export function resolveEnv({ env = process.env, platform = process.platform, read = readCredentialToken, warn = () => {} } = {}) {
  const out = { ...env };
  // Desktop mode (AGENTVAULT_AUTH=desktop) signs in through the 1Password app, so no token is read or kept.
  if (String(env.AGENTVAULT_AUTH ?? '').trim().toLowerCase() === 'desktop') {
    for (const name of Object.keys(out)) if (name.toUpperCase() === 'OP_SERVICE_ACCOUNT_TOKEN') delete out[name];
    return { env: out, source: 'desktop-app' };
  }
  let source = env.OP_SERVICE_ACCOUNT_TOKEN ? 'environment' : 'none';
  if (platform === 'win32') {
    let t = null;
    try {
      t = read();
    } catch (e) {
      warn(String(e?.message ?? 'Credential Manager read failed.'));
      for (const name of Object.keys(out)) {
        if (name.toUpperCase() === 'OP_SERVICE_ACCOUNT_TOKEN') delete out[name];
      }
      source = 'none';
    }
    if (t) { out.OP_SERVICE_ACCOUNT_TOKEN = t; source = 'credential-manager'; }
  }
  return { env: out, source };
}

if (/(?:^|\/)launch-agentvault\.mjs$/i.test((process.argv[1] ?? '').replaceAll('\\', '/'))) {
  const { env, source } = resolveEnv({ warn: m => process.stderr.write(`agentvault launcher: ${m}\n`) });
  process.stderr.write(`agentvault launcher: token source = ${source}\n`);
  serve({ env });
}
