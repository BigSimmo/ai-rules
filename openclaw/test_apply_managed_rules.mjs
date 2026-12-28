import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { existsSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { readCandidate, reserveWrite, rollbackRules, updateRules } from './apply_managed_rules.mjs';

const workspace = '/data/.openclaw/workspace';
const target = `${workspace}/SOUL.md`;
const before = 'old core';
const candidate = 'reviewed core';
const hash = text => createHash('sha256').update(text).digest('hex');
const estopGo = async () => ({ state: 'go', why: 'not stopped' });
const evidence = {
  result: 'write-scope-verified', target, mergeCommit: 'c'.repeat(40),
  beforeSha256: hash(before), candidateSha256: hash(candidate),
};

function gateway({ live = before, duringWrite, reportedWorkspace = workspace } = {}) {
  let content = live;
  const calls = [];
  return {
    calls,
    getContent: () => content,
    request: async (method, args) => {
      calls.push(method);
      assert.equal(args.agentId, 'main');
      assert.equal(args.name, 'SOUL.md');
      if (method === 'agents.files.get') {
        return { agentId: 'main', workspace: reportedWorkspace,
          file: { path: target, name: 'SOUL.md', missing: false, content, hash: hash(content) } };
      }
      assert.equal(method, 'agents.files.set');
      assert.equal(args.expectedWorkspace, workspace);
      if (duringWrite) return duringWrite(value => { content = value; }, args);
      assert.equal(args.expectedHash, hash(content));
      content = args.content;
    },
  };
}

function fixture(t) {
  const root = mkdtempSync(join(tmpdir(), 'openclaw-rules-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  return { root, reserve: (receipt, content) => reserveWrite(root, receipt, content) };
}

test('checks the live preimage without reserving or writing by default', async () => {
  const { request, calls } = gateway();
  const result = await updateRules({ request, candidate, evidence: { ...evidence, result: 'evidence-verified' } });
  assert.equal(result.result, 'checked');
  assert.deepEqual(calls, ['agents.files.get']);
});

test('one approval writes the fixed file with native preconditions and saves the readback', async t => {
  const { root, reserve } = fixture(t);
  const { request, calls } = gateway();
  const result = await updateRules({ request, candidate, evidence, apply: true, reserve, checkEstop: estopGo });
  assert.equal(result.result, 'confirmed');
  assert.deepEqual(calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
  assert.equal(readFileSync(join(root, evidence.mergeCommit, 'SOUL.before.md'), 'utf8'), before);
  assert.deepEqual(JSON.parse(readFileSync(join(root, evidence.mergeCommit, 'outcome.json'))), result);
  assert.throws(() => reserve(evidence, before), /already attempted/);
});

test('fails closed before reserving or writing when Hub ESTOP is stopped, unreadable, or throws', async () => {
  const reserve = () => assert.fail('unexpected reservation while ESTOP blocks');
  for (const [label, checkEstop] of [
    ['stopped', async () => ({ state: 'stopped', why: 'halt' })],
    ['unreadable', async () => ({ state: 'unreadable', why: 'timeout' })],
    ['empty', async () => ({})],
    ['throws', async () => { throw new Error('network error'); }],
  ]) {
    const { request, calls } = gateway();
    await assert.rejects(
      updateRules({ request, candidate, evidence, apply: true, reserve, checkEstop }),
      /emergency stop/,
      label,
    );
    assert.deepEqual(calls, ['agents.files.get'], label);
  }
});

test('fails before dispatch when evidence, staged bytes or current workspace drift', async () => {
  const apply = true;
  const reserve = () => assert.fail('unexpected reservation');
  const { request, calls } = gateway({ live: 'newer file' });
  await assert.rejects(updateRules({ request, candidate, evidence, apply, reserve, checkEstop: estopGo }), /live file changed/);
  assert.deepEqual(calls, ['agents.files.get']);
  await assert.rejects(updateRules({ request, candidate: 'swapped', evidence, apply, reserve, checkEstop: estopGo }), /verified scope/);
  await assert.rejects(updateRules({ request, candidate, evidence: { ...evidence, result: 'evidence-verified' }, apply, reserve, checkEstop: estopGo }), /verified scope/);
  assert.deepEqual(calls, ['agents.files.get']);
  const other = gateway({ reportedWorkspace: '/other' });
  await assert.rejects(updateRules({ request: other.request, candidate, evidence, apply, reserve, checkEstop: estopGo }), /expected workspace/);
  assert.deepEqual(other.calls, ['agents.files.get']);
});

test('a concurrent update is left in place and the rejected request is never resent', async t => {
  const { reserve } = fixture(t);
  const { request, calls } = gateway({ duringWrite: setContent => {
    setContent('different writer');
    throw new Error('agent_file_conflict');
  } });
  const outcome = await updateRules({ request, candidate, evidence, apply: true, reserve, checkEstop: estopGo });
  assert.equal(outcome.result, 'write-unconfirmed');
  assert.equal(outcome.liveSha256, hash('different writer'));
  assert.equal(outcome.preimageUnchanged, false);
  assert.deepEqual(calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
});

test('a lost response is reconciled against readback without resending', async t => {
  const { reserve } = fixture(t);
  const { request, calls } = gateway({ duringWrite: setContent => {
    setContent(candidate);
    throw new Error('connection interrupted');
  } });
  assert.equal((await updateRules({ request, candidate, evidence, apply: true, reserve, checkEstop: estopGo })).result, 'confirmed-after-write-error');
  assert.deepEqual(calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
});

test('readCandidate rejects symlinks and non-regular paths', t => {
  const dir = mkdtempSync(join(tmpdir(), 'openclaw-sym-'));
  t.after(() => rmSync(dir, { recursive: true, force: true }));
  const realFile = join(dir, 'real.md');
  const linkFile = join(dir, 'link.md');
  writeFileSync(realFile, candidate, 'utf8');
  symlinkSync(realFile, linkFile);
  assert.equal(readCandidate(realFile), candidate);
  assert.throws(() => readCandidate(linkFile), /non-symlink/);
  assert.throws(() => readCandidate(dir), /non-symlink/);
});

test('reserveWrite cleans up empty or partial claim directory if writing fails', t => {
  const { root } = fixture(t);
  const claim = join(root, evidence.mergeCommit);
  let writes = 0;
  assert.throws(
    () => reserveWrite(root, evidence, before, {
      writeFile: (file, data, opts) => {
        writes += 1;
        if (writes === 1) throw new Error('disk full');
        writeFileSync(file, data, opts);
      },
    }),
    /disk full/,
  );
  assert.equal(existsSync(claim), false);
  assert.throws(
    () => reserveWrite(root, evidence, before, {
      writeFile: (file, data, opts) => {
        if (file.endsWith('SOUL.before.md')) throw new Error('disk full');
        writeFileSync(file, data, opts);
      },
    }),
    /disk full/,
  );
  assert.equal(existsSync(claim), false);
});

test('rollbackRules and post-verify rollback guard writes with expectedHash === candidateSha256', async t => {
  const { reserve } = fixture(t);
  const gwOk = gateway();
  const rolled = await updateRules({
    request: gwOk.request,
    candidate,
    evidence,
    apply: true,
    reserve,
    checkEstop: estopGo,
    verifyAfter: async () => false,
  });
  assert.equal(rolled.result, 'rolled-back');
  assert.equal(rolled.liveSha256, evidence.beforeSha256);
  assert.equal(gwOk.getContent(), before);
  assert.deepEqual(gwOk.calls, ['agents.files.get', 'agents.files.set', 'agents.files.get', 'agents.files.set', 'agents.files.get']);

  const gwChanged = gateway({ live: 'concurrent other write' });
  const skipped = await rollbackRules({
    request: gwChanged.request,
    beforeContent: before,
    beforeSha256: evidence.beforeSha256,
    candidateSha256: evidence.candidateSha256,
    checkEstop: estopGo,
  });
  assert.equal(skipped.result, 'rollback-skipped-hash-mismatch');
  assert.equal(gwChanged.getContent(), 'concurrent other write');
  assert.deepEqual(gwChanged.calls, ['agents.files.get']);

  const { reserve: reserveBlocked } = fixture(t);
  let estopState = 'go';
  const gwBlocked = gateway();
  const blocked = await updateRules({
    request: gwBlocked.request,
    candidate,
    evidence,
    apply: true,
    reserve: reserveBlocked,
    checkEstop: async () => ({ state: estopState }),
    verifyAfter: async () => {
      estopState = 'stopped';
      return false;
    },
  });
  assert.equal(blocked.result, 'rollback-blocked-estop');
  assert.equal(blocked.liveSha256, evidence.candidateSha256);
  assert.equal(gwBlocked.getContent(), candidate);
  assert.deepEqual(gwBlocked.calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
});
