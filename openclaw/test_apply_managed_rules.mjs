import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { test } from 'node:test';
import { reserveWrite, updateRules } from './apply_managed_rules.mjs';

const workspace = '/data/.openclaw/workspace';
const target = `${workspace}/SOUL.md`;
const before = 'old core';
const candidate = 'reviewed core';
const hash = text => createHash('sha256').update(text).digest('hex');
const evidence = {
  result: 'write-scope-verified', target, mergeCommit: 'c'.repeat(40),
  beforeSha256: hash(before), candidateSha256: hash(candidate),
};

function gateway({ live = before, duringWrite, reportedWorkspace = workspace } = {}) {
  let content = live;
  const calls = [];
  return {
    calls,
    request: async (method, args) => {
      calls.push(method);
      assert.equal(args.agentId, 'main');
      assert.equal(args.name, 'SOUL.md');
      if (method === 'agents.files.get') {
        return { agentId: 'main', workspace: reportedWorkspace,
          file: { path: target, name: 'SOUL.md', missing: false, content, hash: hash(content) } };
      }
      assert.equal(method, 'agents.files.set');
      assert.equal(args.expectedHash, evidence.beforeSha256);
      assert.equal(args.expectedWorkspace, workspace);
      assert.equal(args.content, candidate);
      if (duringWrite) return duringWrite(value => { content = value; });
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
  const result = await updateRules({ request, candidate, evidence, apply: true, reserve });
  assert.equal(result.result, 'confirmed');
  assert.deepEqual(calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
  assert.equal(readFileSync(join(root, evidence.mergeCommit, 'SOUL.before.md'), 'utf8'), before);
  assert.deepEqual(JSON.parse(readFileSync(join(root, evidence.mergeCommit, 'outcome.json'))), result);
  assert.throws(() => reserve(evidence, before), /already attempted/);
});

test('fails before dispatch when evidence, staged bytes or current workspace drift', async () => {
  const apply = true;
  const reserve = () => assert.fail('unexpected reservation');
  const { request, calls } = gateway({ live: 'newer file' });
  await assert.rejects(updateRules({ request, candidate, evidence, apply, reserve }), /live file changed/);
  assert.deepEqual(calls, ['agents.files.get']);
  await assert.rejects(updateRules({ request, candidate: 'swapped', evidence, apply, reserve }), /verified scope/);
  await assert.rejects(updateRules({ request, candidate, evidence: { ...evidence, result: 'evidence-verified' }, apply, reserve }), /verified scope/);
  assert.deepEqual(calls, ['agents.files.get']);
  const other = gateway({ reportedWorkspace: '/other' });
  await assert.rejects(updateRules({ request: other.request, candidate, evidence, apply, reserve }), /expected workspace/);
  assert.deepEqual(other.calls, ['agents.files.get']);
});

test('a concurrent update is left in place and the rejected request is never resent', async t => {
  const { reserve } = fixture(t);
  const { request, calls } = gateway({ duringWrite: setContent => {
    setContent('different writer');
    throw new Error('agent_file_conflict');
  } });
  const outcome = await updateRules({ request, candidate, evidence, apply: true, reserve });
  assert.equal(outcome.result, 'write-unconfirmed');
  assert.equal(outcome.liveSha256, hash('different writer'));
  assert.deepEqual(calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
});

test('a lost response is reconciled against readback without resending', async t => {
  const { reserve } = fixture(t);
  const { request, calls } = gateway({ duringWrite: setContent => {
    setContent(candidate);
    throw new Error('connection interrupted');
  } });
  assert.equal((await updateRules({ request, candidate, evidence, apply: true, reserve })).result, 'confirmed-after-write-error');
  assert.deepEqual(calls, ['agents.files.get', 'agents.files.set', 'agents.files.get']);
});
