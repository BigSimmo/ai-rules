import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { closeSync, mkdirSync, openSync, readFileSync, readSync, writeFileSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { parseArgs } from 'node:util';

const workspace = '/data/.openclaw/workspace';
const agentId = 'main';
const name = 'SOUL.md';
const target = `${workspace}/${name}`;
const maxBytes = 128 * 1024;
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const isHash = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
const operatorRoot = 'C:/Users/joshs/Tools/OpenClaw';
const journal = join(homedir(), 'Backups', 'claude-work', 'openclaw-codex-rules');

class Blocked extends Error {}

function readCandidate(path) {
  const fd = openSync(path, 'r');
  const bytes = Buffer.alloc(maxBytes + 1);
  try {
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

export function reserveWrite(root, receipt, before) {
  if (!/^[a-f0-9]{40}$/.test(receipt.mergeCommit)) throw new Blocked('invalid reviewed commit');
  mkdirSync(root, { recursive: true });
  const claim = join(root, receipt.mergeCommit);
  try {
    mkdirSync(claim, { mode: 0o700 });
  } catch (error) {
    if (error.code === 'EEXIST') throw new Blocked('a write was already attempted for this commit');
    throw error;
  }
  writeFileSync(join(claim, 'approval.json'), JSON.stringify(receipt, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
  writeFileSync(join(claim, 'SOUL.before.md'), before, { flag: 'wx', mode: 0o600 });
  return outcome => writeFileSync(join(claim, 'outcome.json'), JSON.stringify(outcome, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
}

export async function updateRules({ request, evidence, candidate, apply = false, reserve }) {
  const expectedResult = apply ? 'write-scope-verified' : 'evidence-verified';
  if (evidence.result !== expectedResult || evidence.target !== target ||
      !isHash(evidence.beforeSha256) || !isHash(evidence.candidateSha256) ||
      digest(candidate) !== evidence.candidateSha256) {
    throw new Blocked('staged candidate does not match the verified scope');
  }
  const before = await snapshot(request);
  if (before.hash !== evidence.beforeSha256) throw new Blocked('live file changed since staging');
  if (!apply) return { result: 'checked', liveSha256: before.hash, candidateSha256: evidence.candidateSha256 };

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
  const result = confirmed ? (writeError ? 'confirmed-after-write-error' : 'confirmed') : 'write-unconfirmed';
  const outcome = { result, liveSha256: after?.hash ?? null, candidateSha256: evidence.candidateSha256 };
  record(outcome);
  return outcome;
}

async function main() {
  const { values, positionals } = parseArgs({
    options: {
      apply: { type: 'boolean' },
      'session-id': { type: 'string' },
      'turn-id': { type: 'string' },
      'text-sha256': { type: 'string' },
      before: { type: 'string' },
      candidate: { type: 'string' },
    },
    allowPositionals: true,
  });
  const [mode] = positionals;
  const approvalArgs = ['session-id', 'turn-id', 'text-sha256', 'before', 'candidate'];
  if (positionals.length > 1 || (mode && mode !== 'probe') ||
      (mode ? Object.keys(values).length : !approvalArgs.every(key => values[key]))) {
    throw new Blocked('use probe or supply the Codex approval reference and staging files');
  }

  let evidence, candidate;
  if (mode !== 'probe') {
    const verifier = fileURLToPath(new URL('../openclaw_rule_approval.py', import.meta.url));
    const args = approvalArgs.flatMap(key => [`--${key}`, values[key]]);
    if (values.apply) args.push('--for-apply');
    try {
      evidence = JSON.parse(execFileSync('python', ['-B', verifier, ...args], {
        encoding: 'utf8', timeout: 40000, stdio: ['ignore', 'pipe', 'pipe'],
      }));
    } catch {
      throw new Blocked('Codex approval or staged files failed verification');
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
      : await updateRules({ request, evidence, candidate, apply: values.apply, reserve: (receipt, before) => reserveWrite(journal, receipt, before) });
    console.log(JSON.stringify(outcome));
    return outcome.result === 'write-unconfirmed' ? 1 : 0;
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
