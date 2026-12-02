const assert = require('node:assert/strict');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const srcPolicy = path.resolve(__dirname, '../.codex/supermemory/privacy-policy.cjs');
const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'privacy-policy-staged-'));

try {
  // Copy privacy-policy.cjs into an isolated temp dir so state/ writes stay isolated from the worktree.
  const isolatedPolicyPath = path.join(tmpDir, 'privacy-policy.cjs');
  fs.copyFileSync(srcPolicy, isolatedPolicyPath);
  const policy = require(isolatedPolicyPath);

  const transcript = path.join(tmpDir, 'session.jsonl');
  const clean1 = JSON.stringify({ type: 'event_msg', payload: { type: 'user_message', message: 'Hello world' } }) + '\n';
  const clean2 = JSON.stringify({ type: 'event_msg', payload: { type: 'user_message', message: 'Second clean message' } }) + '\n';
  const privLine = JSON.stringify({ type: 'event_msg', payload: { type: 'user_message', message: 'Keep <private>secret</private> out' } }) + '\n';

  // 1. Initial read + state cache creation
  fs.writeFileSync(transcript, clean1, 'utf8');
  assert.equal(policy.privateTranscript(transcript), false);
  const stateFiles = fs.readdirSync(path.join(tmpDir, 'state'));
  assert.equal(stateFiles.length, 1);
  assert.match(stateFiles[0], /^transcript-[0-9a-f]{32}\.json$/);

  // 2. Cache hit (same mtime + size)
  const cachedRecord = JSON.parse(fs.readFileSync(path.join(tmpDir, 'state', stateFiles[0]), 'utf8'));
  assert.equal(cachedRecord.size, Buffer.byteLength(clean1, 'utf8'));
  assert.equal(cachedRecord.offset, Buffer.byteLength(clean1, 'utf8'));
  assert.equal(cachedRecord.isPrivate, false);
  assert.equal(policy.privateTranscript(transcript), false);

  // 3. Append clean line -> incremental offset advances
  fs.appendFileSync(transcript, clean2, 'utf8');
  assert.equal(policy.privateTranscript(transcript), false);
  const afterAppend = JSON.parse(fs.readFileSync(path.join(tmpDir, 'state', stateFiles[0]), 'utf8'));
  assert.equal(afterAppend.size, Buffer.byteLength(clean1 + clean2, 'utf8'));
  assert.equal(afterAppend.offset, afterAppend.size);
  assert.equal(afterAppend.isPrivate, false);

  // 4. Append private marker -> returns true and caches isPrivate=true
  fs.appendFileSync(transcript, privLine, 'utf8');
  assert.equal(policy.privateTranscript(transcript), true);
  const afterPrivate = JSON.parse(fs.readFileSync(path.join(tmpDir, 'state', stateFiles[0]), 'utf8'));
  assert.equal(afterPrivate.isPrivate, true);

  // 5. Truncation/rotation of a clean transcript -> shorter file containing private marker is re-scanned from 0
  const transcript2 = path.join(tmpDir, 'session-trunc.jsonl');
  fs.writeFileSync(transcript2, clean1 + clean2, 'utf8');
  assert.equal(policy.privateTranscript(transcript2), false);
  // Truncate to a smaller size containing a private marker
  fs.writeFileSync(transcript2, privLine, 'utf8');
  assert.ok(Buffer.byteLength(privLine, 'utf8') < Buffer.byteLength(clean1 + clean2, 'utf8'));
  assert.equal(policy.privateTranscript(transcript2), true);

  // 6. Read error fail-closed (missing file / unreadable)
  assert.equal(policy.privateTranscript(path.join(tmpDir, 'does-not-exist.jsonl')), true);

  // 7. Concurrent truncation mid-read fail-closed (readSync returns 0 bytes before expected st.size)
  const vm = require('node:vm');
  const source = fs.readFileSync(isolatedPolicyPath, 'utf8');
  const mod = { exports: {} };
  vm.runInNewContext(source, {
    module: mod,
    exports: mod.exports,
    process: { platform: 'win32', ppid: 100, pid: 999, env: {} },
    __dirname: tmpDir,
    Buffer,
    require(name) {
      if (name === 'node:fs') {
        return {
          statSync: () => ({ size: 100, mtimeMs: 12345, ino: 1 }),
          readFileSync: () => { throw Object.assign(Error('no cache'), { code: 'ENOENT' }); },
          openSync: () => 42,
          readSync: () => 0,
          closeSync: () => {},
        };
      }
      return require(name);
    },
  });
  assert.equal(mod.exports.privateTranscript('mid-read-trunc.jsonl'), true);

  console.log(JSON.stringify({ ok: true, cacheTests: 7 }));
} finally {
  fs.rmSync(tmpDir, { recursive: true, force: true });
}
