import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import { spawnSync } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const stagedDir = path.resolve(here, '../.codex/supermemory');
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'mcp-proxy-staged-'));

try {
  for (const name of ['mcp-proxy.js', 'privacy-policy.cjs', 'native-process-mode.py']) {
    fs.copyFileSync(path.join(stagedDir, name), path.join(tmpDir, name));
  }
  const stateDir = path.join(tmpDir, 'state');
  fs.mkdirSync(stateDir, { recursive: true });
  const threadId = 'thread-regular-parity-test';
  const hash = crypto.createHash('sha256').update(threadId).digest('hex').slice(0, 32);
  fs.writeFileSync(path.join(stateDir, `privacy-${hash}.json`), JSON.stringify({ mode: 'REGULAR', at: Date.now() }), 'utf8');

  // 1. With CODEX_THREAD_ID matching the 12h REGULAR cache, mcp-proxy passes privacy gate and reaches excludedArguments check (no network).
  const msg = JSON.stringify({
    jsonrpc: '2.0',
    id: 1,
    method: 'tools/call',
    params: { name: 'addMemory', arguments: { content: 'Do not remember this' } },
  });
  const regularRes = spawnSync(process.execPath, [path.join(tmpDir, 'mcp-proxy.js')], {
    input: msg + '\n',
    encoding: 'utf8',
    env: { ...process.env, CODEX_THREAD_ID: threadId },
  });
  assert.equal(regularRes.status, 0, regularRes.stderr);
  const regularOut = JSON.parse(regularRes.stdout.trim());
  assert.equal(regularOut.error.code, -32003);
  assert.match(regularOut.error.message, /Excluded content is not sent to Supermemory/);

  // 2. Without REGULAR cache / with SUPERMEMORY_DISABLED=1, mcp-proxy blocks as private session.
  const privateRes = spawnSync(process.execPath, [path.join(tmpDir, 'mcp-proxy.js')], {
    input: msg + '\n',
    encoding: 'utf8',
    env: { ...process.env, CODEX_THREAD_ID: 'uncached-private-thread', SUPERMEMORY_DISABLED: '1' },
  });
  assert.equal(privateRes.status, 0, privateRes.stderr);
  const privateOut = JSON.parse(privateRes.stdout.trim());
  assert.equal(privateOut.error.code, -32003);
  assert.match(privateOut.error.message, /Supermemory is disabled for this private session/);

  console.log('PASS mcp-proxy staged CODEX_THREAD_ID privacy cache checks');
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
