import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import {
  closeSync, constants, existsSync, fstatSync, lstatSync, mkdirSync,
  openSync, readFileSync, readSync, rmSync, writeFileSync,
} from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';
import { checkStopPage } from '../scripts/check-stop-page.mjs';

const workspace = '/data/.openclaw/workspace';
const agentId = 'main';
const name = 'SOUL.md';
const target = `${workspace}/${name}`;
const maxBytes = 128 * 1024;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const isHash = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const operatorRoot = 'C:/Users/joshs/Tools/OpenClaw';
const journal = join(homedir(), 'Backups', 'claude-work', 'openclaw-codex-rules');
const windowsPython312 = 'C:/Users/joshs/AppData/Local/Programs/Python/Python312/python.exe';

class Blocked extends Error {}

export function readCandidate(path) {
  let stat;
  try {
    stat = lstatSync(path);
  } catch {
    throw new Blocked('expected a regular non-symlink staged file');
  }
  if (!stat.isFile() || stat.isSymbolicLink()) {
    throw new Blocked('expected a regular non-symlink staged file');
  }
  const flags = constants.O_RDONLY | (constants.O_NOFOLLOW || 0);
  let fd;
  try {
    fd = openSync(path, flags);
  } catch {
    throw new Blocked('expected a regular non-symlink staged file');
  }
  const bytes = Buffer.alloc(maxBytes + 1);
  try {
    if (!fstatSync(fd).isFile()) {
      throw new Blocked('expected a regular non-symlink staged file');
    }
    let size = 0;
    while (size < bytes.length) {
      const count = readSync(fd, bytes, size, bytes.length - size, null);
      if (!count) break;
      size += count;
    }
    if (size > maxBytes) throw new Blocked('staged file exceeds limit');
    return new TextDecoder('utf-8', { fatal: true, ignoreBOM: true }).decode(bytes.subarray(0, size));
  } finally {
    closeSync(fd);
  }
}

function resolvePython312() {
  const candidates = process.platform === 'win32'
    ? [
        ...(existsSync(windowsPython312) ? [[windowsPython312, []]] : []),
        ['py', ['-3.12']],
        ['python3.12', []],
        ['python', []],
      ]
    : [
        ['python3.12', []],
        ['python3', []],
        ['python', []],
      ];
  for (const [cmd, prefix] of candidates) {
    try {
      execFileSync(cmd, [...prefix, '-B', '-c', 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 12) else 1)'], {
        stdio: ['ignore', 'ignore', 'ignore'],
        timeout: 5000,
      });
      return [cmd, prefix];
    } catch {
      // Try next candidate interpreter.
    }
  }
  throw new Blocked('Python 3.12 is required for rule approval verification');
}

async function snapshot(request) {
  const result = await request('agents.files.get', { agentId, name });
  const file = result?.file;
  if (result?.agentId !== agentId || result.workspace !== workspace || file?.name !== name ||
      file.path !== target || file.missing !== false || typeof file.content !== 'string' ||
      !isHash(file.hash) || digest(file.content) !== file.hash) {
    throw new Blocked('gateway did not return the expected workspace and file hash');
  }
  return file;
}

export function reserveWrite(root, receipt, before, { writeFile = writeFileSync } = {}) {
  if (!/^[a-f0-9]{40}$/.test(receipt.mergeCommit)) throw new Blocked('invalid reviewed commit');
  mkdirSync(root, { recursive: true });
  const claim = join(root, receipt.mergeCommit);
  try {
    mkdirSync(claim, { mode: 0o700 });
  } catch (error) {
    if (error.code === 'EEXIST') throw new Blocked('a write was already attempted for this commit');
    throw error;
  }
  try {
    writeFile(join(claim, 'approval.json'), JSON.stringify(receipt, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
    writeFile(join(claim, 'SOUL.before.md'), before, { flag: 'wx', mode: 0o600 });
  } catch (error) {
    // Clean up an empty or partial claim directory created before any live write was attempted.
    try { rmSync(claim, { recursive: true, force: true }); } catch {}
    throw error;
  }
  return outcome => writeFile(join(claim, 'outcome.json'), JSON.stringify(outcome, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
}

export async function rollbackRules({
  request, beforeContent, beforeSha256, candidateSha256, current, checkEstop = checkStopPage,
}) {
  if (typeof beforeContent !== 'string' || !isHash(beforeSha256) || !isHash(candidateSha256) ||
      digest(beforeContent) !== beforeSha256) {
    throw new Blocked('invalid rollback preimage or hashes');
  }
  const live = current ?? await snapshot(request);
  if (live?.hash !== candidateSha256) {
    return {
      result: 'rollback-skipped-hash-mismatch',
      liveSha256: live?.hash ?? null,
      candidateSha256,
      beforeSha256,
    };
  }
  let estop;
  try {
    estop = await checkEstop();
  } catch {
    throw new Blocked('refusing rollback write: emergency stop check failed');
  }
  if (estop?.state !== 'go') {
    const why = estop?.state === 'stopped' ? 'emergency stop is active' : 'emergency stop state is unreadable';
    throw new Blocked(`refusing rollback write: ${why}`);
  }
  try {
    await request('agents.files.set', {
      agentId, name, content: beforeContent, expectedHash: candidateSha256, expectedWorkspace: workspace,
    });
  } catch {
    // Never blindly resend a rollback write; reconcile via readback below.
  }
  let afterRollback;
  try {
    afterRollback = await snapshot(request);
  } catch {
    // Unreadable after rollback attempt; report unconfirmed.
  }
  return {
    result: afterRollback?.hash === beforeSha256 ? 'rolled-back' : 'rollback-unconfirmed',
    liveSha256: afterRollback?.hash ?? null,
    candidateSha256,
    beforeSha256,
  };
}

export async function updateRules({
  request, evidence, candidate, apply = false, reserve, checkEstop = checkStopPage, verifyAfter,
}) {
  const expectedResult = apply ? 'write-scope-verified' : 'evidence-verified';
  if (evidence.result !== expectedResult || evidence.target !== target ||
      !isHash(evidence.beforeSha256) || !isHash(evidence.candidateSha256) ||
      digest(candidate) !== evidence.candidateSha256) {
    throw new Blocked('staged candidate does not match the verified scope');
  }
  const before = await snapshot(request);
  if (before.hash !== evidence.beforeSha256) throw new Blocked('live file changed since staging');
  if (!apply) return { result: 'checked', liveSha256: before.hash, candidateSha256: evidence.candidateSha256 };

  // OC-CORE-05: Fail-closed Hub ESTOP check before reserving or issuing any live write.
  let estop;
  try {
    estop = await checkEstop();
  } catch {
    throw new Blocked('refusing live write: emergency stop check failed');
  }
  if (estop?.state !== 'go') {
    const why = estop?.state === 'stopped' ? 'emergency stop is active' : 'emergency stop state is unreadable';
    throw new Blocked(`refusing live write: ${why}`);
  }

  const record = reserve(evidence, before.content);
  let writeError = false;
  try {
    await request('agents.files.set', {
      agentId, name, content: candidate, expectedHash: before.hash, expectedWorkspace: workspace,
    });
  } catch {
    writeError = true;
  }

  let after;
  try {
    after = await snapshot(request);
  } catch {
    // An interrupted request may already have committed. Never resend it.
  }
  const confirmed = after?.hash === evidence.candidateSha256;
  let outcome;
  if (confirmed && typeof verifyAfter === 'function') {
    let postOk = false;
    try {
      const check = await verifyAfter(after);
      postOk = check === true || check?.ok === true;
    } catch {
      postOk = false;
    }
    if (!postOk) {
      let rollback;
      try {
        rollback = await rollbackRules({
          request,
          beforeContent: before.content,
          beforeSha256: before.hash,
          candidateSha256: evidence.candidateSha256,
          current: after,
          checkEstop,
        });
      } catch (err) {
        outcome = {
          result: 'rollback-blocked-estop',
          liveSha256: after?.hash ?? null,
          candidateSha256: evidence.candidateSha256,
          beforeSha256: before.hash,
          error: err instanceof Blocked ? err.message : 'rollback blocked',
        };
        record(outcome);
        return outcome;
      }
      outcome = {
        result: rollback.result,
        liveSha256: rollback.liveSha256,
        candidateSha256: evidence.candidateSha256,
        beforeSha256: before.hash,
        rollback,
      };
      record(outcome);
      return outcome;
    }
  }
  const result = confirmed ? (writeError ? 'confirmed-after-write-error' : 'confirmed') : 'write-unconfirmed';
  outcome = {
    result,
    liveSha256: after?.hash ?? null,
    candidateSha256: evidence.candidateSha256,
    ...(!confirmed ? { preimageUnchanged: after?.hash === evidence.beforeSha256 } : {}),
  };
  record(outcome);
  return outcome;
}

async function main() {
  const { values, positionals } = parseArgs({
    options: {
      apply: { type: 'boolean' },
      pr: { type: 'string' },
      commit: { type: 'string' },
      'session-id': { type: 'string' },
      'turn-id': { type: 'string' },
      'text-sha256': { type: 'string' },
      before: { type: 'string' },
      candidate: { type: 'string' },
    },
    allowPositionals: true,
  });
  const [mode] = positionals;
  const prArgs = ['pr', 'commit'];
  const legacyArgs = ['session-id', 'turn-id', 'text-sha256'];
  const fileArgs = ['before', 'candidate'];
  const hasPr = prArgs.some(key => values[key] !== undefined);
  const hasLegacy = legacyArgs.some(key => values[key] !== undefined);

  if (positionals.length > 1 || (mode && mode !== 'probe')) {
    throw new Blocked('use probe, --pr/--commit, or legacy Codex approval flags with --before and --candidate');
  }
  if (mode) {
    if (Object.keys(values).length) {
      throw new Blocked('probe accepts no flags');
    }
  } else {
    if (hasPr && hasLegacy) {
      throw new Blocked('do not mix --pr/--commit with legacy Codex approval flags');
    }
    if (!fileArgs.every(key => values[key])) {
      throw new Blocked('supply --before and --candidate staging files');
    }
    if (hasPr) {
      if (!prArgs.every(key => values[key])) {
        throw new Blocked('supply both --pr and --commit');
      }
      if (!/^[1-9][0-9]{0,8}$/.test(values.pr) || !/^[a-f0-9]{40}$/.test(values.commit)) {
        throw new Blocked('invalid pull request number or commit SHA');
      }
    } else if (!legacyArgs.every(key => values[key])) {
      throw new Blocked('use probe, --pr/--commit, or supply all legacy Codex approval flags');
    }
  }

  let evidence, candidate;
  if (mode !== 'probe') {
    const verifier = fileURLToPath(new URL('../openclaw_rule_approval.py', import.meta.url));
    const [pythonCmd, pythonPrefix] = resolvePython312();
    const selectedArgs = hasPr ? [...prArgs, ...fileArgs] : [...legacyArgs, ...fileArgs];
    const args = selectedArgs.flatMap(key => [`--${key}`, values[key]]);
    if (values.apply) args.push('--for-apply');
    try {
      evidence = JSON.parse(execFileSync(pythonCmd, [...pythonPrefix, '-B', verifier, ...args], {
        encoding: 'utf8', timeout: 40000, stdio: ['ignore', 'pipe', 'pipe'],
      }));
    } catch {
      throw new Blocked(hasPr ? 'Merged PR or staged files failed verification' : 'Codex approval or staged files failed verification');
    }
    candidate = readCandidate(values.candidate);
  }

  const settings = JSON.parse(readFileSync(`${operatorRoot}/CloudConnection/config.json`, 'utf8').replace(/^\uFEFF/, ''));
  if (settings.upstream_host !== 'joshsimpson.me') throw new Blocked('unexpected OpenClaw gateway host');
  const { connectOpenClawGateway } = await import(pathToFileURL(`${operatorRoot}/Integrations/gateway/gateway_identity.mjs`).href);
  const client = await connectOpenClawGateway({ sharedStateMode: values.apply ? undefined : 'read-only', attempts: 1 });
  try {
    const request = client.request.bind(client);
    const outcome = mode === 'probe'
      ? { result: 'reachable', liveSha256: (await snapshot(request)).hash }
      : await updateRules({
          request,
          evidence,
          candidate,
          apply: values.apply,
          reserve: (receipt, before) => reserveWrite(journal, receipt, before),
        });
    console.log(JSON.stringify(outcome));
    const okResults = new Set(['reachable', 'checked', 'confirmed', 'confirmed-after-write-error']);
    return okResults.has(outcome.result) ? 0 : 1;
  } finally {
    await client.stopAndWait().catch(() => {});
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  try {
    process.exitCode = await main();
  } catch (error) {
    console.error(error instanceof Blocked ? error.message : 'OpenClaw operation failed. Check the local receipt and live hash before any retry.');
    process.exitCode = 1;
  }
}
