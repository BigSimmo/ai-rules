#!/usr/bin/env node
/**
 * pc-monitor phone code: closing a program needs a 6-digit code from Josh's phone as well as his yes.
 * Josh, 12 Dec 2026, on the card "Should closing a program also need a code sent only to your phone?": "Add the phone code".
 *
 * Why: a close card's own code sits in a file on the PC, so any program running as Josh (an agent included) could read
 * it and pass on a yes he never gave. The phone code comes from an authenticator app on Josh's phone (1Password,
 * Google Authenticator or Microsoft Authenticator), so an agent cannot see it unless Josh types it in the chat.
 * Josh retired Telegram for approvals on 12 Dec 2026, so nothing is sent: the app makes the code (standard TOTP,
 * RFC 6238, 6 digits, 30 seconds), and pc-monitor checks it.
 *
 * The secret is kept only as a DPAPI file (phone-code.dpapi in the state folder). Only the pc-monitor server reads it,
 * when it checks a code; approve.mjs and the agents never do. A code works once, for one card, for about 2 minutes.
 *
 *   node pc-monitor/phone-code.mjs --setup      Josh runs this himself in a terminal, once. It shows the key to add
 *                                               to his authenticator app and asks for a code to prove it works.
 *   node pc-monitor/phone-code.mjs --setup --replace    Make a new key (the old one stops working).
 *   node pc-monitor/phone-code.mjs --status     Says whether the phone code is set up. Never shows the key.
 *
 * Setup refuses to run without a real terminal, so an agent's shell cannot make a key and read it.
 */
import { createHmac, randomBytes, timingSafeEqual } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { existsSync, readFileSync, renameSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import readline from 'node:readline';
import { pathToFileURL } from 'node:url';
import { ensureDirs, logAction, paths } from './approvals.mjs';

export const STEP_SECONDS = 30;
export const DIGITS = 6;
// Codes from the last 3 steps (about 90 seconds) and the next one are accepted: the agent needs time to pass Josh's
// words on, and the PC clock may be a little off. Each code still works only once.
export const PAST_STEPS = 3;
export const FUTURE_STEPS = 1;
export const CODE_RE = /^\d{6}$/;

const B32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

export function base32Encode(buf) {
  let bits = 0, value = 0, out = '';
  for (const byte of buf) {
    value = (value << 8) | byte; bits += 8;
    while (bits >= 5) { out += B32[(value >>> (bits - 5)) & 31]; bits -= 5; }
  }
  if (bits > 0) out += B32[(value << (5 - bits)) & 31];
  return out;
}

export function base32Decode(text) {
  const clean = String(text ?? '').toUpperCase().replace(/[\s=-]/g, '');
  let bits = 0, value = 0;
  const out = [];
  for (const ch of clean) {
    const i = B32.indexOf(ch);
    if (i < 0) throw new Error('not base32');
    value = (value << 5) | i; bits += 5;
    if (bits >= 8) { out.push((value >>> (bits - 8)) & 255); bits -= 8; }
  }
  return Buffer.from(out);
}

/** HOTP (RFC 4226) with SHA-1, as authenticator apps use. */
export function hotp(secret, counter, digits = DIGITS) {
  const msg = Buffer.alloc(8);
  msg.writeBigUInt64BE(BigInt(counter));
  const h = createHmac('sha1', secret).update(msg).digest();
  const o = h[h.length - 1] & 15;
  const n = ((h[o] & 127) << 24) | (h[o + 1] << 16) | (h[o + 2] << 8) | h[o + 3];
  return String(n % 10 ** digits).padStart(digits, '0');
}

export const stepAt = ms => Math.floor(ms / 1000 / STEP_SECONDS);
export const totp = (secret, ms, digits = DIGITS) => hotp(secret, stepAt(ms), digits);

/** Pulls a 6-digit code out of Josh's words ("yes 482 913", "482913"). Returns the code and the words without it. */
export function splitCode(words) {
  const w = String(words ?? '');
  const m = /(?<![\d])(\d{3})[ -]?(\d{3})(?![\d])/.exec(w);
  if (!m) return { code: null, rest: w.trim() };
  return { code: m[1] + m[2], rest: (w.slice(0, m.index) + ' ' + w.slice(m.index + m[0].length)).replace(/\s+/g, ' ').replace(/^[ ,.:;-]+|[ ,:;-]+$/g, '').trim() };
}

export function secretPath(env = process.env) {
  return path.join(paths(env).base, 'phone-code.dpapi');
}

function lastStepPath(env) {
  return path.join(paths(env).base, 'phone-code-last.json');
}

function readLastStep(env) {
  try { const j = JSON.parse(readFileSync(lastStepPath(env), 'utf8')); return Number.isInteger(j.step) ? j.step : -1; } catch { return -1; }
}

function writeLastStep(env, step) {
  const f = lastStepPath(env);
  const tmp = `${f}.${process.pid}.tmp`;
  writeFileSync(tmp, JSON.stringify({ step }));
  renameSync(tmp, f);
}

/**
 * Checks a code against the secret. A code is accepted once: the step it matched is remembered (in a file, so a
 * restart does not reopen it, and by the server itself through floor and onUse, so editing the file does not either)
 * and that step and every earlier one are refused from then on.
 */
export function checkCode(secret, code, { env = process.env, now = Date.now(), floor = -1, onUse = () => {} } = {}) {
  if (!secret || !secret.length || !CODE_RE.test(String(code ?? ''))) return false;
  const last = Math.max(readLastStep(env), floor);
  const here = stepAt(now);
  const given = Buffer.from(String(code));
  for (let s = here - PAST_STEPS; s <= here + FUTURE_STEPS; s++) {
    if (s <= last) continue;
    const want = Buffer.from(hotp(secret, s));
    if (want.length === given.length && timingSafeEqual(want, given)) {
      writeLastStep(env, s);
      onUse(s);
      return true;
    }
  }
  return false;
}

// DPAPI (current user) through PowerShell; the key passes on stdin and stdout, never on a command line.
function protectToFile(file, text) {
  const esc = file.replace(/'/g, "''");
  execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    `Add-Type -AssemblyName System.Security; $t = [Console]::In.ReadToEnd().Trim(); $b = [System.Security.Cryptography.ProtectedData]::Protect([Text.Encoding]::UTF8.GetBytes($t), $null, 'CurrentUser'); [IO.File]::WriteAllBytes('${esc}', $b)`],
  { encoding: 'utf8', windowsHide: true, timeout: 60_000, input: text });
}

function unprotectFile(file) {
  const esc = file.replace(/'/g, "''");
  return execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
    `Add-Type -AssemblyName System.Security; $b = [IO.File]::ReadAllBytes('${esc}'); [Console]::Out.Write([Text.Encoding]::UTF8.GetString([System.Security.Cryptography.ProtectedData]::Unprotect($b, $null, 'CurrentUser')).Trim())`],
  { encoding: 'utf8', windowsHide: true, timeout: 60_000 }).trim();
}

/**
 * The phone code as pc-monitor's server uses it. isSetUp() only looks for the key file, so a card can be refused
 * early; verify() reads the key the first time it is needed and keeps it for the life of the server. A key file
 * swapped while the server runs is not picked up (a new key needs a server restart), and the server remembers the
 * last step used itself, so neither file can be edited to reopen a code.
 */
export function createPhoneCode({ env = process.env, loadSecret = file => base32Decode(unprotectFile(file)) } = {}) {
  let cached = null;
  let lastUsed = -1;
  return {
    isSetUp: () => existsSync(secretPath(env)),
    verify(code, now = Date.now()) {
      if (!cached) {
        const file = secretPath(env);
        if (!existsSync(file)) return false;
        try { cached = loadSecret(file); } catch { cached = null; return false; }
      }
      return checkCode(cached, code, { env, now, floor: lastUsed, onUse: s => { lastUsed = s; } });
    },
  };
}

export function otpauthUri(secretB32, label = 'Josh PC') {
  return `otpauth://totp/pc-monitor:${encodeURIComponent(label)}?secret=${secretB32}&issuer=pc-monitor&algorithm=SHA1&digits=${DIGITS}&period=${STEP_SECONDS}`;
}

function ask(rl, q) {
  return new Promise(resolve => rl.question(q, a => resolve(a)));
}

/** Setup, for Josh at a real terminal. Exported so the tests can check that it refuses without one. */
export async function setup({ env = process.env, replace = false, tty = Boolean(process.stdin.isTTY && process.stdout.isTTY), input = process.stdin, output = process.stdout, save = protectToFile, now = () => Date.now() } = {}) {
  if (!tty) return { code: 3, out: 'Refused: phone code setup only runs in a terminal Josh is using himself, so no agent can make the key and read it.' };
  const file = secretPath(env);
  if (existsSync(file) && !replace) return { code: 1, out: 'The phone code is already set up. To make a new key (the old one stops working), run with --setup --replace.' };
  ensureDirs(env);
  const secret = randomBytes(20);
  const b32 = base32Encode(secret);
  const rl = readline.createInterface({ input, output });
  try {
    output.write([
      '',
      'Add this key to the authenticator app on your phone (1Password: edit the item and add a one-time password;',
      'Google or Microsoft Authenticator: add account, enter a setup key, time based).',
      '',
      `  Key:     ${b32.match(/.{1,4}/g).join(' ')}`,
      `  Account: pc-monitor`,
      '',
      'Or paste this link where the app asks for one:',
      `  ${otpauthUri(b32)}`,
      '',
    ].join('\n'));
    for (let tries = 0; tries < 3; tries++) {
      const typed = String(await ask(rl, 'Type the 6-digit code your phone now shows: ')).replace(/\s+/g, '');
      const ok = [-1, 0, 1].some(d => hotp(secret, stepAt(now()) + d) === typed);
      if (ok) {
        const tmp = `${file}.new`;
        save(tmp, b32);
        renameSync(tmp, file);
        writeLastStep(env, stepAt(now()) + 1); // the code typed here cannot also approve a close
        logAction({ caller: 'Josh (terminal)', tool: 'phone_code_setup', outcome: replace ? 'replaced' : 'set up' }, { env });
        output.write(replace
          ? '\nDone. Run pc-monitor\\install.ps1 again so the running server picks up the new key; until then it keeps the old one.\n'
          : '\nDone. Closing a program now needs your yes and the code from your phone.\n');
        return { code: 0, out: 'set up' };
      }
      output.write('That code does not match. Check the key was typed exactly and the phone clock is right.\n');
    }
    return { code: 1, out: 'Not set up: no matching code after 3 tries. Nothing was saved.' };
  } finally {
    rl.close();
  }
}

if (process.argv[1] && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url) {
  const args = process.argv.slice(2);
  if (args[0] === '--status') {
    process.stdout.write((existsSync(secretPath()) ? 'The phone code is set up.' : 'The phone code is not set up yet. Josh runs: node pc-monitor/phone-code.mjs --setup') + '\n');
    process.exit(0);
  }
  if (args[0] !== '--setup') {
    process.stdout.write('usage: phone-code.mjs --setup [--replace] | --status\n');
    process.exit(2);
  }
  setup({ replace: args.includes('--replace') }).then(r => {
    if (r.code !== 0 && r.out !== 'set up') process.stdout.write(r.out + '\n');
    process.exit(r.code);
  });
}
