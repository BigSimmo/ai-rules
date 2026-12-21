// B3 safety tests (F99 F100 F41 F133 F132). Synthetic data only. Run: node test-safety-limits.mjs
import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, existsSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { assessBlastRadius, assessReadingOnly, assessLaneMix, safetyMode, turnReadsUntrusted, planFromCall, loadSafetyConfig } from './safety-limits.mjs';
import { dryRun, diffSnapshots } from './scripts/dry_run_copy.mjs';
import { digest, line, clean } from './scripts/audit_digest.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ADAPTER = path.join(HERE, 'shared-guard-adapter.mjs');
const tmp = mkdtempSync(path.join(tmpdir(), 'safety-'));
let n = 0;
const t = (name, fn) => { fn(); n++; };
const WP = 'C:/Users/fixture-agent/work';
const TOKEN = ['gh', 'p_', 'Zz9Yy8Xx7W'.repeat(3)].join('');

try {
  // F99
  t('blast radius allow at caps', () => assert.equal(assessBlastRadius({ files: 50, deletes: 20, messages: 10, repos: 1 }).decision, 'allow'));
  t('blast radius warn over a cap', () => { const v = assessBlastRadius({ files: 51 }); assert.equal(v.decision, 'warn'); assert.equal(v.dryRunFirst, undefined); });
  t('blast radius needs-approval over twice a cap', () => assert.equal(assessBlastRadius({ deletes: 41 }).decision, 'needs-approval'));
  t('blast radius repos >1', () => assert.equal(assessBlastRadius({ repos: 2 }).over[0].metric, 'repos'));
  t('blast radius enforce mode escalates any breach', () => assert.equal(assessBlastRadius({ messages: 11 }, { mode: 'enforce' }).decision, 'needs-approval'));
  t('blast radius missing or bad counts never warn', () => assert.equal(assessBlastRadius({ files: NaN, deletes: -3 }).decision, 'allow'));
  t('planFromCall counts recipients', () => assert.equal(planFromCall({ input: { to: 'a@x.test; b@x.test', cc: ['c@x.test'] } }).messages, 3));
  t('mode defaults to warn; unknown value is warn; env override', () => {
    assert.equal(safetyMode({}, { mode: 'warn' }), 'warn');
    assert.equal(safetyMode({ SAFETY_LIMITS_MODE: 'bogus' }, { mode: 'enforce' }), 'warn');
    assert.equal(safetyMode({ SAFETY_LIMITS_MODE: 'enforce', SHARED_GUARD_TEST: '1' }, { mode: 'warn' }), 'enforce');
    assert.equal(safetyMode({ SAFETY_LIMITS_MODE: 'enforce' }, { mode: 'warn' }), 'warn', 'env alone never switches to blocking');
    assert.equal(safetyMode({ SAFETY_LIMITS_MODE: 'enforce' }, { mode: 'enforce' }), 'enforce', 'ignored env keeps the configured mode');
    assert.equal(safetyMode({ SAFETY_LIMITS_MODE: 'off' }, { mode: 'warn' }), 'off');
    assert.equal(safetyMode({}, { mode: 'enforce' }), 'enforce', 'the reviewed config file may enforce');
    assert.equal(loadSafetyConfig().blast_radius.dry_run_required_over, undefined, 'no dry-run-required flag');
    assert.equal(loadSafetyConfig().mode, 'warn', 'shipped config must default to warn');
  });
  // F41
  t('reading-only flags write/merge/send/delete/deploy only when flagged', () => {
    assert.deepEqual(assessReadingOnly({ tool: 'Write' }, false).kinds, []);
    assert.deepEqual(assessReadingOnly({ tool: 'Write' }, true).kinds, ['write']);
    assert.ok(assessReadingOnly({ tool: 'mcp__gmail__send_message' }, true).kinds.includes('send'));
    assert.ok(assessReadingOnly({ command: 'gh pr merge 5' }, true).kinds.includes('merge'));
    assert.ok(assessReadingOnly({ tool: 'trash_message' }, true).kinds.includes('delete'));
    assert.ok(assessReadingOnly({ command: 'wrangler deploy' }, true).kinds.includes('deploy'));
    assert.deepEqual(assessReadingOnly({ tool: 'Read', command: 'ls -la' }, true).kinds, []);
  });
  t('harmless redirections are not file writes', () => {
    for (const c of ['ls 2>/dev/null', 'cat x 2>&1', 'cmd &>/dev/null', 'cmd >/dev/null 2>&1', 'cmd 1>/dev/null']) {
      assert.deepEqual(assessReadingOnly({ command: c }, true).kinds, [], c);
    }
    for (const c of ['echo x > out.txt', 'echo x >> out.txt', 'ls 2>/dev/null > out.txt', 'cat a | tee b']) {
      assert.ok(assessReadingOnly({ command: c }, true).kinds.includes('write'), c);
    }
  });
  t('turn flag from payload or env', () => {
    assert.equal(turnReadsUntrusted({ reading_untrusted_content: true }, {}), true);
    assert.equal(turnReadsUntrusted({}, { AGENT_READING_UNTRUSTED: '1' }), true);
    assert.equal(turnReadsUntrusted({}, {}), false);
  });
  // F133
  t('lane mix flags clinical path with system path', () => {
    assert.equal(assessLaneMix({ paths: ['PsychSift/notes.md', 'shared-guard-adapter.mjs'] }).mixed, true);
    assert.equal(assessLaneMix({ paths: ['PsychSift/a.md', 'PsychSift/b.md'] }).mixed, false);
    assert.equal(assessLaneMix({ paths: ['hooks/a.mjs', 'scripts/b.py'] }).mixed, false);
  });
  t('lane mix uses the patient filter on text, report holds no matched text', () => {
    const text = 'Reviewed patient Alex Testperson UMRN ' + '1234567 today. Also edit the guard adapter.';
    const v = assessLaneMix({ texts: [text] });
    assert.equal(v.mixed, true);
    assert.ok(!JSON.stringify(v).includes('Testperson') && !JSON.stringify(v).includes('1234567'));
  });
  // F100
  const root = path.join(tmp, 'repo'); mkdirSync(root);
  writeFileSync(path.join(root, 'keep.txt'), 'keep'); writeFileSync(path.join(root, 'gone.txt'), 'gone');
  t('dry run changes only the copy and reports the diff', () => {
    const r = dryRun({ target: root, argv: [process.execPath, '-e', "const fs=require('fs');fs.writeFileSync('new.txt','x');fs.unlinkSync('gone.txt');fs.appendFileSync('keep.txt','!')"] });
    assert.deepEqual(r.changes, { added: ['new.txt'], modified: ['keep.txt'], deleted: ['gone.txt'] });
    assert.equal(r.originalUntouched, true);
    assert.equal(readFileSync(path.join(root, 'keep.txt'), 'utf8'), 'keep');
    assert.ok(existsSync(path.join(root, 'gone.txt')) && !existsSync(path.join(root, 'new.txt')));
    assert.equal(r.copyPath, null);
  });
  t('dry run refuses absolute and escaping symlinks and never touches the external target', () => {
    const ext = path.join(tmp, 'external.txt'); writeFileSync(ext, 'before');
    for (const [name, dest] of [['abs-root', ext], ['rel-root', path.join('..', 'external.txt')]]) {
      const r2 = path.join(tmp, name); mkdirSync(r2); symlinkSync(dest, path.join(r2, 'linked.txt'));
      assert.throws(() => dryRun({ target: r2, argv: [process.execPath, '-e', "require('fs').writeFileSync('linked.txt','after')"] }), /unsafe symlink/);
      assert.equal(readFileSync(ext, 'utf8'), 'before');
    }
  });
  t('dry run allows a symlink that stays inside the target', () => {
    const r3 = path.join(tmp, 'inner'); mkdirSync(r3); writeFileSync(path.join(r3, 'a.txt'), 'a'); symlinkSync('a.txt', path.join(r3, 'l.txt'));
    assert.equal(dryRun({ target: r3, argv: [process.execPath, '-e', '0'] }).originalUntouched, true);
  });
  t('dry run rejects missing target and empty command', () => {
    assert.throws(() => dryRun({ target: path.join(tmp, 'nope'), argv: ['x'] }));
    assert.throws(() => dryRun({ target: root, argv: [] }));
    assert.deepEqual(diffSnapshots(new Map(), new Map()), { added: [], modified: [], deleted: [] });
  });
  t('dry run CLI exit and summary', () => {
    const r = spawnSync(process.execPath, [path.join(HERE, 'scripts', 'dry_run_copy.mjs'), '--target', root, '--', process.execPath, '-e', "require('fs').writeFileSync('q','1')"], { encoding: 'utf8' });
    assert.equal(r.status, 0); assert.match(r.stdout, /added: 1/); assert.match(r.stdout, /original not modified: verified/);
  });
  // F132
  t('audit digest renders plain English and removes secrets and patient-like text', () => {
    const led = path.join(tmp, 'l.jsonl');
    writeFileSync(led, [
      JSON.stringify({ id: 'EE-1', date_awst: '2026-12-01T14:05:00+08:00', actor: 'hermes', summary: `Merged PR 261 in agent-estate after review. key ${TOKEN}`, services_affected: ['agent-estate'], status: 'verified' }),
      JSON.stringify({ id: 'EE-2', date_awst: '2026-12-01T15:00:00+08:00', actor: 'codex', summary: 'Seen patient Alex Testperson UMRN ' + '1234567 on ward.', services_affected: ['none'] }),
      JSON.stringify({ id: 'EE-3', date_awst: '2026-11-30T09:00:00+08:00', actor: 'claude', summary: 'Older entry.' }),
      'not json',
    ].join('\n'));
    const text = digest([led], { date: '2026-12-01' });
    assert.match(text, /14:05 hermes: merged PR 261 in agent-estate after review/);
    assert.ok(!text.includes(TOKEN) && !text.includes('Testperson') && !text.includes('1234567'));
    assert.ok(!text.includes('Older entry'));
    assert.match(text, /1 unreadable ledger line/);
    assert.match(digest([led], { all: true }), /## 2026-11-30/);
    assert.match(clean(`token ${TOKEN}`), /secret removed/);
    assert.match(line({ date_awst: 'bad', summary: 'x' }), /--:--/);
  });
  // Adapter wiring: WARN by default, enforce on switch, never blocks an ordinary call.
  const run = (payload, env = {}) => spawnSync(process.execPath, [ADAPTER, 'grok'], { input: JSON.stringify(payload), encoding: 'utf8', env: { ...process.env, HOME: 'C:/Users/fixture-agent', USERPROFILE: 'C:/Users/fixture-agent', SHARED_GUARD_TEST: '1', SHARED_GUARD_LOG: path.join(tmp, 'g.log'), HARDSTOPS_STRICT: '', SAFETY_LIMITS_MODE: '', ...env } });
  const laneLog = path.join(tmp, 'f133.log');
  const runLane = (payload, mode) => run(payload, {
    SAFETY_LIMITS_MODE: mode,
    SECOND_OPINION_MODE: 'off',
    SHARED_GUARD_LOG: laneLog,
  });
  const laneDecision = (result) => `${result.stdout}\n${result.stderr}`;
  t('F133 blocks a single patch spanning both lanes', () => {
    const clinical = `*** Add File: ${WP}/PsychSift/F133-CLINICAL-PATCH.txt\n+Synthetic fixture.`;
    const system = `*** Add File: ${WP}/scripts/F133-SYSTEM-PATCH.txt\n+Synthetic fixture.`;
    const check = (...changes) => runLane({
      tool_name: 'apply_patch',
      tool_input: { input: ['*** Begin Patch', ...changes, '*** End Patch'].join('\n') },
    }, 'enforce');
    for (const change of [clinical, system]) {
      const allowed = check(change);
      assert.equal(allowed.status, 0, laneDecision(allowed));
      assert.doesNotMatch(laneDecision(allowed), /clinical-lane-mix/);
    }
    const blocked = check(clinical, system);
    assert.equal(blocked.status, 2);
    assert.match(laneDecision(blocked), /SAFETY BLOCK clinical-lane-mix/);
    assert.doesNotMatch(laneDecision(blocked), /F133-(?:CLINICAL|SYSTEM)-PATCH/);
    assert.doesNotMatch(readFileSync(laneLog, 'utf8'), /F133-(?:CLINICAL|SYSTEM)-PATCH/);
  });
  t('F133 memory save warns or blocks on mixed lanes without echoing fixture content', () => {
    const marker = 'F133_SYNTHETIC_MEMORY';
    const payload = {
      tool_name: 'call_mcp_tool',
      tool_input: {
        ServerName: 'memory', ToolName: 'save_memory',
        Arguments: { text: `Patient-adjacent fixture. Lane: system. ${marker}` },
      },
    };
    const warn = runLane(payload, 'warn');
    assert.equal(warn.status, 0);
    assert.match(laneDecision(warn), /SAFETY WARN clinical-lane-mix/);
    const enforce = runLane(payload, 'enforce');
    assert.equal(enforce.status, 2);
    assert.match(laneDecision(enforce), /SAFETY BLOCK clinical-lane-mix/);
    const receipt = readFileSync(laneLog, 'utf8');
    assert.match(receipt, /safety-warn-clinical-lane-mix/);
    assert.match(receipt, /safety-block-clinical-lane-mix/);
    assert.ok(![laneDecision(warn), laneDecision(enforce), receipt].some((output) => output.includes(marker)));

    for (const text of ['Patient-adjacent fixture.', 'Lane: system. Fixture only.']) {
      const singleLane = { ...payload, tool_input: { ...payload.tool_input, Arguments: { text } } };
      const allowed = runLane(singleLane, 'enforce');
      assert.equal(allowed.status, 0, laneDecision(allowed));
      assert.doesNotMatch(laneDecision(allowed), /clinical-lane-mix/);
    }
  });
  t('F133 commit checks the staged paths and ignores unstaged files', () => {
    const repo = path.join(tmp, 'f133-repo');
    const clinical = 'PsychSift/F133-CLINICAL-FIXTURE.txt';
    const system = 'scripts/F133-SYSTEM-FIXTURE.txt';
    mkdirSync(repo);
    const git = (...args) => {
      const result = spawnSync('git', args, { cwd: repo, encoding: 'utf8' });
      assert.equal(result.status, 0, result.error?.message ?? result.stderr);
    };
    git('init', '--quiet');
    for (const fixture of [clinical, system]) {
      const file = path.join(repo, fixture);
      mkdirSync(path.dirname(file), { recursive: true });
      writeFileSync(file, 'Synthetic fixture only.\n');
    }
    const payload = { tool_name: 'execute', tool_input: { command: 'git commit -m fixture', cwd: repo } };
    git('add', '--', system);
    const allowed = runLane(payload, 'enforce');
    assert.equal(allowed.status, 0, laneDecision(allowed));
    assert.doesNotMatch(laneDecision(allowed), /clinical-lane-mix/);

    git('add', '--', clinical);
    const blocked = runLane(payload, 'enforce');
    assert.equal(blocked.status, 2);
    assert.match(laneDecision(blocked), /SAFETY BLOCK clinical-lane-mix/);
    const receipt = readFileSync(laneLog, 'utf8');
    for (const fixture of [clinical, system]) {
      assert.ok(!laneDecision(blocked).includes(path.basename(fixture)));
      assert.ok(!receipt.includes(path.basename(fixture)));
    }
  });
  const big = { tool_name: 'apply_patch', tool_input: { input: '*** Begin Patch\n' + Array.from({ length: 51 }, (_, i) => `*** Add File: ${WP}/f${i}.txt\n+x`).join('\n') + '\n*** End Patch' } };
  t('adapter warns (does not block) over the file cap', () => {
    const r = run(big);
    assert.equal(r.status, 0, r.stderr); assert.match(r.stderr, /SAFETY WARN blast-radius-warn/);
  });
  t('adapter blocks over the cap only in enforce mode', () => {
    const r = run(big, { SAFETY_LIMITS_MODE: 'enforce' });
    assert.equal(r.status, 2); assert.match(r.stderr + r.stdout, /Blast radius/);
  });
  t('adapter off mode is silent', () => assert.doesNotMatch(run(big, { SAFETY_LIMITS_MODE: 'off' }).stderr, /SAFETY/));
  t('adapter warns for a write in a reading-untrusted turn', () => {
    const r = run({ tool_name: 'Write', reading_untrusted_content: true, tool_input: { file_path: `${WP}/ok.txt`, content: 'x' } });
    assert.equal(r.status, 0, r.stderr); assert.match(r.stderr, /SAFETY WARN reading-only-breach/);
  });
  t('apply_patch Delete File entries count toward the delete cap', () => {
    const del = { tool_name: 'apply_patch', tool_input: { input: '*** Begin Patch\n' + Array.from({ length: 21 }, (_, i) => `*** Delete File: ${WP}/d${i}.txt`).join('\n') + '\n*** End Patch' } };
    const r = run(del, { SAFETY_LIMITS_MODE: 'enforce' });
    assert.equal(r.status, 2, r.stderr); assert.match(r.stderr + r.stdout, /deletes 21 > cap 20/);
    assert.equal(planFromCall({ fileTargets: ['a'], deleteCount: 21 }).deletes, 21);
  });
  t('reading-only covers every adapter file-write alias', () => {
    for (const tool of ['write_to_file', 'replace_file_content', 'append_file', 'create_file', 'str_replace_based_edit_tool']) {
      const r = run({ tool_name: tool, reading_untrusted_content: true, tool_input: { file_path: `${WP}/ok.txt`, content: 'x' } }, { SAFETY_LIMITS_MODE: 'enforce' });
      assert.equal(r.status, 2, `${tool}: ${r.stderr}`); assert.match(r.stderr + r.stdout, /Reading-only/);
    }
  });
  t('wrapped MCP envelope is judged by its inner tool and arguments', () => {
    const wrapped = { tool_name: 'call_mcp_tool', reading_untrusted_content: true, tool_input: { ServerName: 'filesystem', ToolName: 'write_file', Arguments: { path: `${WP}/ok.txt`, content: 'x' } } };
    const r = run(wrapped, { SAFETY_LIMITS_MODE: 'enforce' });
    assert.equal(r.status, 2, r.stderr); assert.match(r.stderr + r.stdout, /Reading-only/);
    const calm = run({ ...wrapped, reading_untrusted_content: false }, { SAFETY_LIMITS_MODE: 'enforce' });
    assert.doesNotMatch(calm.stderr, /SAFETY/);
  });
  t('adapter ordinary call is untouched', () => {
    const r = run({ tool_name: 'Write', tool_input: { file_path: `${WP}/ok.txt`, content: 'x' } });
    assert.equal(r.status, 0); assert.doesNotMatch(r.stderr, /SAFETY/);
  });
  console.log(`test-safety-limits: ${n} checks passed`);
} finally {
  rmSync(tmp, { recursive: true, force: true });
}
