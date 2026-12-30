// Lane B, 22 Nov 2026: memory-delete guard (decision 26). Run: node test-memory-guard.mjs
import { memoryDecision, memoryReasons } from './memory-guard.mjs';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { existsSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
const HERE = path.dirname(fileURLToPath(import.meta.url));
const cases = [
  ['mcp__plugin_supermemory_supermemory__forget_memory', {}, 'stop'],
  ['mcp__cad11b2d-aee0-4a3b-976e-92f84ba0301b__forget_memory', {}, 'stop'],
  ['mcp__supermemory__delete_document', {}, 'stop'],
  ['mcp__memory__delete_entities', {}, 'stop'],
  ['mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: 'SUPERMEMORY_DELETE_MEMORY' }] }, 'stop'],
  // Lane Q's P8 cases (22 Nov): proxy-routed name, BasicMemory notes, action-style tool.
  ['mcp__codex_apps__supermemory_forget_memory', { id: 'x' }, 'stop'],
  ['mcp__basic-memory__delete_note', { id: 'x' }, 'stop'],
  ['mcp__supermemory__memory', { action: 'forget', id: 'x' }, 'stop'],
  ['mcp__supermemory__memory', { action: 'add', content: 'x' }, 'pass'],
  // PR 103 review: bulk and other delete spellings, reset, action lists; zeplin is not Zep.
  ['mcp__mem0__delete_all_memories', {}, 'stop'],
  ['mcp__supermemory__documents_delete_bulk', {}, 'stop'],
  ['mcp__basic-memory__delete_project', {}, 'stop'],
  ['mcp__mem0__reset', {}, 'stop'],
  ['mcp__supermemory__memory', { actions: [{ action: 'add' }, { action: ' forget' }] }, 'stop'],
  ['mcp__supermemory__memory', { operation: 'delete' }, 'stop'],
  ['mcp__supermemory__search_memory', { action: 'clear' }, 'pass'],
  ['mcp__zeplin__delete_comment', {}, 'pass'],
  ['mcp__supermemory__memory', { action: 'reset' }, 'stop'],
  ['mcp__supermemory__memory', { action: 'removeAll' }, 'stop'],
  ['mcp__supermemory__memory', { actions: ['forget'] }, 'stop'],
  ['mcp__supermemory__memory', { actions: ['add'] }, 'pass'],
  ['mcp__memory__create_entities', {}, 'pass'],
  ['mcp__basic-memory__read_note', { id: 'x' }, 'pass'],
  ['mcp__plugin_supermemory_supermemory__search_memory', {}, 'pass'],
  ['mcp__plugin_supermemory_supermemory__add_memory', {}, 'pass'],
  ['mcp__plugin_supermemory_supermemory__list_memories', {}, 'pass'],
  ['mcp__memory__read_graph', {}, 'pass'],
  ['mcp__8e01642f-cce1-439b-a6f4-b39ace2a9673__notion-delete-pages', {}, 'pass'],
  ['mcp__composio__COMPOSIO_MULTI_EXECUTE_TOOL', { tools: [{ tool_slug: 'GITHUB_DELETE_A_REPOSITORY' }] }, 'pass'],
  // Josh, 12 Dec 2026: narrowed server match and benign delete objects.
  ['mcp__memorystore-redis__delete_key', {}, 'pass'],
  ['mcp__memory\u00e9leak__delete_note', {}, 'pass'],
  ['mcp__nomemoryleak__delete_all', {}, 'pass'],
  ['mcp__memory-bank__delete_note', {}, 'stop'],
  ['mcp__openmemory__forget', {}, 'stop'],
  ['mcp__memory__memory_delete', {}, 'stop'],
  ['mcp__memory__delete_comment', {}, 'pass'],
  ['mcp__memory__remove_tag', {}, 'pass'],
  ['mcp__memory__remove_label', {}, 'pass'],
  ['mcp__supermemory__clear_cache', {}, 'pass'],
  ['mcp__supermemory__forget_memory', {}, 'stop'],
  // Josh, 13 Dec 2026 (batch A): the server name must contain a token exactly equal to a memory product.
  ['mcp__claudeMemory__delete_note', {}, 'stop'],
  ['mcp__basicmemory__delete_note', {}, 'stop'],
  ['mcp__zep-cloud__delete_session', {}, 'stop'],
  ['mcp__letta__delete_note', {}, 'stop'],
  ['mcp__memoryleak__delete_note', {}, 'pass'],
  ['mcp__supermemoryfoo__delete_note', {}, 'pass'],
  ['mcp__zeplin__delete_note', {}, 'pass'],
  ['mcp__lettabox__delete_note', {}, 'pass'],
];
let bad = 0;
for (const [t, i, want] of cases) {
  const got = memoryReasons(t, i).length ? 'stop' : 'pass';
  if (got !== want) bad++;
  console.log(`${got === want ? 'PASS' : 'FAIL'} ${want} ${t}`);
}
const forget = JSON.stringify({ tool_name: 'mcp__plugin_supermemory_supermemory__forget_memory', tool_input: { id: 'x' }, permission_mode: 'default' });
const bypass = JSON.stringify({ tool_name: 'mcp__plugin_supermemory_supermemory__forget_memory', tool_input: { id: 'x' }, permission_mode: 'bypassPermissions' });
const hookScript = path.join(HERE, 'run-ward-shell-hook.mjs');
const codexHook = path.join(os.homedir(), '.codex', 'hooks', 'ward-boundary.mjs');
let skipped = 0;
for (const [name, args, input, want] of [
  ['claude', [hookScript, 'guard', 'claude'], forget, 'ask'],
  ['claude bypass', [hookScript, 'guard', 'claude'], bypass, 'deny'],
  ['codex', [codexHook], forget, 'deny'],
]) {
  if (name === 'codex' && !existsSync(codexHook)) {
    skipped++;
    console.log(`SKIP codex host (${codexHook} not installed)`);
    continue;
  }
  const r = spawnSync(process.execPath, args, { input, encoding: 'utf8' });
  let got; try { got = JSON.parse(r.stdout.trim().split('\n').pop() || '{}').hookSpecificOutput?.permissionDecision ?? 'none'; } catch { got = 'unreadable'; }
  if (got !== want) bad++;
  console.log(`${got === want ? 'PASS' : 'FAIL'} ${name} host -> ${got} (want ${want})`);
}
// Josh, 11 Dec 2026: one shared rule. A bare UMRN passes; a UMRN next to a likely patient name is refused.
const phiBare = memoryDecision({ tool_name: 'mcp__supermemory__add_memory', tool_input: { content: { umrn: 'A1234567' } } });
if (phiBare?.hard) { bad++; console.log('FAIL memoryDecision nested bare umrn -> hard deny (want allowed)'); }
else console.log('PASS memoryDecision nested bare umrn -> allowed');
const phiNamed = memoryDecision({ tool_name: 'mcp__supermemory__add_memory', tool_input: { content: { name: 'Jane Citizen', umrn: 'A1234567' } } });
if (!phiNamed?.hard) { bad++; console.log('FAIL memoryDecision nested umrn + name -> not hard deny'); }
else console.log('PASS memoryDecision nested umrn + name -> hard deny');

const runAdapter = (content) => {
  const r = spawnSync(process.execPath, [path.join(HERE, 'shared-guard-adapter.mjs'), 'antigravity'], {
    input: JSON.stringify({ tool_name: 'mcp__supermemory__add_memory', tool_input: { content } }),
    encoding: 'utf8',
  });
  let decision; try { decision = JSON.parse(r.stdout.trim().split('\n').pop() || '{}').decision; } catch { decision = 'unreadable'; }
  return { status: r.status, decision };
};
const bareAdapter = runAdapter({ umrn: 'A1234567' });
if (bareAdapter.status !== 0 || bareAdapter.decision === 'deny') {
  bad++;
  console.log(`FAIL adapter nested bare umrn -> status=${bareAdapter.status} decision=${bareAdapter.decision} (want allowed)`);
} else console.log('PASS adapter nested bare umrn -> allowed');
const namedAdapter = runAdapter({ name: 'Jane Citizen', umrn: 'A1234567' });
if (namedAdapter.decision !== 'deny') { // Antigravity reports a deny in JSON with exit 0
  bad++;
  console.log(`FAIL adapter nested umrn + name -> status=${namedAdapter.status} decision=${namedAdapter.decision}`);
} else console.log('PASS adapter nested umrn + name -> deny');

const ran = cases.length + 7 - skipped;
console.log(bad ? `${bad} FAILED` : `ALL PASS (${ran}${skipped ? `, ${skipped} SKIP` : ''})`);
process.exit(bad ? 1 : 0);
