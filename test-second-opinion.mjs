// F92 second-opinion tests. Synthetic data only. Run: node test-second-opinion.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync, readdirSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { actionFingerprint, normalizeAction, unusualKinds, writeRecord, findValidApproval, assessSecondOpinion, secondOpinionMode, secondOpinionConfig } from './second-opinion.mjs';
import { loadSafetyConfig } from './safety-limits.mjs';
import { main } from './scripts/second_opinion.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ADAPTER = path.join(HERE, 'shared-guard-adapter.mjs');
const tmp = mkdtempSync(path.join(tmpdir(), 'second-opinion-'));
let n = 0;
const t = (name, fn) => { try { fn(); n++; } catch (e) { e.message = `${name}: ${e.message}`; throw e; } };
const WP = 'C:/Users/fixture-agent/work';
const act = { tool: 'bash', command: 'rm -rf  build/ dist/', input: {} };
const OUTSIDE = ['someone', 'outside.test'].join('@');

try {
  t('shipped config defaults to warn with a 30 minute expiry', () => {
    assert.equal(secondOpinionConfig().mode, 'warn');
    assert.equal(secondOpinionConfig().ttl_minutes, 30);
    assert.equal(secondOpinionMode({}, loadSafetyConfig()), 'warn');
  });
  t('mode: env override, unknown is warn, missing section is warn', () => {
    assert.equal(secondOpinionMode({ SECOND_OPINION_MODE: 'enforce', SHARED_GUARD_TEST: '1' }, {}), 'enforce');
    assert.equal(secondOpinionMode({ SECOND_OPINION_MODE: 'enforce' }, {}), 'warn');
    assert.equal(secondOpinionMode({ SECOND_OPINION_MODE: 'enforce' }, { secondOpinion: { mode: 'enforce' } }), 'enforce');
    assert.equal(secondOpinionMode({ SECOND_OPINION_MODE: 'OFF' }, {}), 'off');
    assert.equal(secondOpinionMode({ SECOND_OPINION_MODE: 'bogus' }, { secondOpinion: { mode: 'enforce' } }), 'warn');
    assert.equal(secondOpinionMode({}, { secondOpinion: { mode: 'enforce' } }), 'enforce');
    assert.equal(secondOpinionMode({}, {}), 'warn');
  });
  t('fingerprint is stable under outer whitespace, key order and tool case; changes with the action', () => {
    const a = actionFingerprint({ tool: 'Send_Message', command: '', input: { to: 'x', body: 'y' } });
    assert.equal(a, actionFingerprint({ tool: 'send_message', command: '  ', input: { body: 'y', to: 'x' } }));
    assert.notEqual(a, actionFingerprint({ tool: 'send_message', input: { to: 'z', body: 'y' } }));
    assert.equal(actionFingerprint(act), actionFingerprint({ ...act, command: `  ${act.command}  ` }));
    assert.match(a, /^[0-9a-f]{64}$/);
    assert.equal(normalizeAction({ tool: 'bash', command: 'x', input: { command: 'x' } }).args.command, undefined);
  });
  t('unusual kinds: bulk delete, settings change, outside address, guard file', () => {
    assert.ok(unusualKinds({ tool: 'bash', command: 'rm -rf build' }).includes('bulk_delete'));
    assert.ok(unusualKinds({ tool: 'delete_file', isRemove: true, fileTargets: ['a', 'b', 'c', 'd', 'e'] }).includes('bulk_delete'));
    assert.ok(unusualKinds({ tool: 'bash', command: 'gh api -X PUT repos/o/r/branches/main/protection' }).includes('settings_change'));
    assert.ok(unusualKinds({ tool: 'share_file' }).includes('settings_change'));
    assert.ok(unusualKinds({ tool: 'send_message', recipients: [OUTSIDE] }).includes('outside_address'));
    assert.ok(unusualKinds({ tool: 'edit', fileTargets: [`${WP}/hardstops.mjs`] }).includes('guard_file'));
    assert.deepEqual(unusualKinds({ tool: 'bash', command: 'ls -la' }), []);
    assert.deepEqual(unusualKinds({ tool: 'edit', fileTargets: [`${WP}/notes.txt`] }), []);
  });
  t('record refuses reviewer == actor, bad verdict, bad fingerprint, missing actor', () => {
    const f = actionFingerprint(act);
    assert.throws(() => writeRecord({ fingerprint: f, verdict: 'approve', reviewer: 'Agent-A', actor: 'agent-a', dir: tmp }), /different agent/);
    assert.throws(() => writeRecord({ fingerprint: f, verdict: 'maybe', reviewer: 'b', actor: 'a', dir: tmp }), /verdict/);
    assert.throws(() => writeRecord({ fingerprint: 'nope', verdict: 'approve', reviewer: 'b', actor: 'a', dir: tmp }), /fingerprint/);
    assert.throws(() => writeRecord({ fingerprint: f, verdict: 'approve', reviewer: 'b', actor: '', dir: tmp }), /actor/);
    assert.equal(readdirSync(tmp).length, 0);
  });
  const fp = actionFingerprint(act);
  const T0 = Date.UTC(2026, 11, 20, 1, 0, 0);
  t('valid approval: matching, unexpired, different agent', () => {
    writeRecord({ fingerprint: fp, verdict: 'approve', reviewer: 'agent-b', actor: 'agent-a', now: T0, dir: tmp });
    assert.equal(findValidApproval(fp, { actor: 'agent-a', now: T0 + 29 * 60000, dir: tmp }).ok, true);
  });
  t('expired after 30 minutes', () => assert.match(findValidApproval(fp, { actor: 'agent-a', now: T0 + 30 * 60000, dir: tmp }).why, /expired/));
  t('different action fingerprint finds nothing', () => assert.equal(findValidApproval(actionFingerprint({ tool: 'bash', command: 'rm -rf other' }), { actor: 'agent-a', now: T0, dir: tmp }).ok, false));
  t('the reviewer cannot be the current actor even if the record says otherwise', () => assert.match(findValidApproval(fp, { actor: 'agent-b', now: T0, dir: tmp }).why, /same agent/));
  t('a reject record does not approve', () => {
    const f2 = actionFingerprint({ tool: 'bash', command: 'rm -rf rejected' });
    writeRecord({ fingerprint: f2, verdict: 'reject', reviewer: 'agent-b', actor: 'agent-a', now: T0, dir: tmp });
    assert.match(findValidApproval(f2, { actor: 'agent-a', now: T0, dir: tmp }).why, /reject/);
  });
  t('a corrupt record is ignored, not a crash', () => {
    const f3 = actionFingerprint({ tool: 'bash', command: 'rm -rf broken' });
    writeFileSync(path.join(tmp, `${f3}.x.json`), '{not json');
    assert.equal(findValidApproval(f3, { actor: 'agent-a', dir: tmp }).ok, false);
  });
  t('assess: no trigger means not needed; trigger without record is missing; off skips', () => {
    assert.equal(assessSecondOpinion({ action: { tool: 'bash', command: 'ls' }, env: { SECOND_OPINION_DIR: tmp } }).needed, false);
    const miss = assessSecondOpinion({ action: { tool: 'bash', command: 'rm -rf nothing-recorded' }, actor: 'agent-a', env: { SECOND_OPINION_DIR: tmp } });
    assert.ok(miss.needed && !miss.ok && miss.mode === 'warn');
    assert.ok(!miss.reason.includes('nothing-recorded'), 'reason must not echo command text');
    assert.equal(assessSecondOpinion({ action: { tool: 'bash', command: 'rm -rf x' }, env: { SECOND_OPINION_MODE: 'off', SECOND_OPINION_DIR: tmp } }).needed, false);
  });
  t('fingerprint keeps exact command text, tool identity and cwd', () => {
    const fp = a => actionFingerprint({ tool: 'bash', ...a });
    assert.notEqual(fp({ command: 'chmod 600 "a  b"' }), fp({ command: 'chmod 600 "a b"' }));
    assert.notEqual(fp({ command: 'echo a\necho b' }), fp({ command: 'echo a echo b' }));
    assert.equal(fp({ command: '  echo a\r\necho b \n' }), fp({ command: 'echo a\necho b' }), 'only outer whitespace and CRLF are normalised');
    assert.notEqual(fp({ command: 'x', cwd: '/repo/a' }), fp({ command: 'x', cwd: '/repo/b' }));
    assert.equal(fp({ command: 'x', cwd: 'C:\\repo\\a\\' }), fp({ command: 'x', cwd: 'C:/repo/a' }));
    const mcp = server => actionFingerprint({ tool: `mcp__${server}__set_variables`, input: { k: 'v' }, cwd: '/r' });
    assert.notEqual(mcp('staging'), mcp('production'));
  });
  t('request reproduces the guard fingerprint from --tool, --cwd and --input-json', () => {
    const l = [];
    main(['request', '--tool', 'mcp__staging__set_variables', '--cwd', '/r', '--input-json', '{"k":"v"}'], {}, s => l.push(s));
    assert.ok(l.join('\n').includes(actionFingerprint({ tool: 'mcp__staging__set_variables', cwd: '/r', input: { k: 'v' } })));
    const l2 = [];
    main(['request', '--tool', 'mcp__production__set_variables', '--cwd', '/r', '--input-json', '{"k":"v"}'], {}, s => l2.push(s));
    assert.notEqual(l.join('\n').split('\n')[0], l2.join('\n').split('\n')[0]);
  });
  t('assess: an existing B3 finding alone triggers it', () => {
    const r = assessSecondOpinion({ action: { tool: 'write', command: '' }, triggers: ['blast-radius-warn'], actor: 'agent-a', env: { SECOND_OPINION_DIR: tmp } });
    assert.ok(r.needed && r.triggers.includes('blast-radius-warn'));
  });
  t('assess: a valid approval satisfies it', () => assert.equal(assessSecondOpinion({ action: act, actor: 'agent-a', now: T0 + 60000, env: { SECOND_OPINION_DIR: tmp } }).ok, true));

  // CLI
  const lines = [];
  const out = s => lines.push(s);
  t('request prints fingerprint and a redacted plain-English summary', () => {
    const tokenLike = ['gh', 'p_', 'Zz9Yy8Xx7W'.repeat(3)].join('');
    assert.equal(main(['request', '--actor', 'agent-a', `rm -rf build ${tokenLike}`], {}, out), 0);
    const text = lines.join('\n');
    assert.match(text, /fingerprint: [0-9a-f]{64}/); assert.match(text, /bulk_delete/); assert.match(text, /different agent/);
    assert.ok(!text.includes(tokenLike), 'secret must be removed');
    assert.ok(text.includes(actionFingerprint({ tool: 'bash', command: `rm -rf build ${tokenLike}` })));
  });
  t('record via CLI refuses reviewer == actor and writes a different reviewer', () => {
    const d = path.join(tmp, 'cli');
    assert.throws(() => main(['record', '--fingerprint', fp, '--verdict', 'approve', '--reviewer', 'agent-a', '--actor', 'agent-a', '--dir', d], {}, out), /different agent/);
    assert.equal(main(['record', '--fingerprint', fp, '--verdict', 'approve', '--reviewer', 'agent-b', '--dir', d], { SECOND_OPINION_ACTOR: 'agent-a' }, out), 0);
    assert.equal(findValidApproval(fp, { actor: 'agent-a', dir: d }).ok, true);
  });

  // Adapter wiring
  const adapterDir = path.join(tmp, 'adapter');
  const run = (payload, env = {}) => spawnSync(process.execPath, [ADAPTER, 'grok'], { input: JSON.stringify(payload), encoding: 'utf8', env: { ...process.env, HOME: 'C:/Users/fixture-agent', USERPROFILE: 'C:/Users/fixture-agent', SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: path.join(tmp, 'g.log'), HARDSTOPS_STRICT: '', SAFETY_LIMITS_MODE: '', SECOND_OPINION_MODE: '', SECOND_OPINION_DIR: adapterDir, AGENT_ID: '', ...env } });
  const big = { agent_id: 'agent-a', tool_name: 'apply_patch', tool_input: { input: '*** Begin Patch\n' + Array.from({ length: 51 }, (_, i) => `*** Add File: ${WP}/f${i}.txt\n+x`).join('\n') + '\n*** End Patch' } };
  t('adapter default (warn): logs missing second opinion with the fingerprint and does not block', () => {
    const r = run(big);
    assert.equal(r.status, 0, r.stderr); assert.match(r.stderr, /SAFETY WARN second-opinion-missing: .*Fingerprint [0-9a-f]{64}/);
  });
  let adapterFp;
  t('adapter enforce blocks without a record and when the reviewer is the actor', () => {
    const env = { SECOND_OPINION_MODE: 'enforce' };
    const first = run(big, env);
    assert.equal(first.status, 2); assert.match(first.stderr + first.stdout, /Second opinion needed/);
    adapterFp = /Fingerprint ([0-9a-f]{64})/.exec(first.stderr + first.stdout)[1];
    writeRecord({ fingerprint: adapterFp, verdict: 'approve', reviewer: 'agent-a', actor: 'agent-z', dir: adapterDir });
    assert.equal(run(big, env).status, 2, 'record naming the actor as reviewer must not pass');
  });
  t('adapter enforce passes once a different agent approved', () => {
    writeRecord({ fingerprint: adapterFp, verdict: 'approve', reviewer: 'agent-b', actor: 'agent-a', dir: adapterDir });
    const r = run(big, { SECOND_OPINION_MODE: 'enforce' });
    assert.equal(r.status, 0, r.stderr + r.stdout);
  });
  t('adapter fingerprint differs by cwd', () => {
    const fpOf = cwd => /Fingerprint ([0-9a-f]{64})/.exec(run({ ...big, cwd }).stderr)[1];
    assert.notEqual(fpOf('/work/one'), fpOf('/work/two'));
    assert.equal(fpOf('/work/one'), fpOf('/work/one'));
  });
  t('adapter off and an ordinary call are silent', () => {
    assert.doesNotMatch(run(big, { SECOND_OPINION_MODE: 'off' }).stderr, /second-opinion/);
    const ok = run({ agent_id: 'agent-a', tool_name: 'Write', tool_input: { file_path: `${WP}/ok.txt`, content: 'x' } }, { SECOND_OPINION_MODE: 'enforce' });
    assert.equal(ok.status, 0, ok.stderr); assert.doesNotMatch(ok.stderr, /second-opinion/);
  });
  console.log(`test-second-opinion: ${n} checks passed`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
