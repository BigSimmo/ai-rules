// Tests for scripts/codex-supermemory-guard.mjs. Made-up names and numbers only, a stand-in plugin, temporary home
// folders, and a fetch that only writes down what it was asked to send: nothing leaves this machine.
// With CODEX_SUPERMEMORY_DIST=<the unpacked codex-supermemory 1.2.1 dist folder>, the published files are run too.
import test from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import zlib from 'node:zlib';
import {
  API_URL, DEAD_URL, addressProblem, block, buildHash, ensure, guardJsonBody, guardedFetch, install, isSafe, removeAddress,
  selfTest, status, switchedOff, transcriptFamily, turnOff, turnOn, withBlock,
} from './codex-supermemory-guard.mjs';

const GUARD = path.join(path.dirname(fileURLToPath(import.meta.url)), 'codex-supermemory-guard.mjs');
const NAME = ['Jane', 'Citizen'].join(' ');
const NUMBER = ['A', '76', '54321'].join('');
const CARD = ['2', '123', '45670', '1'].join('');
const TFN = ['123', '456', '782'].join(' ');
const SECRET = ['Walrus', 'Teapot', '5513'].join('-');
const WORK_ADDRESS = ['made.up', 'health.wa.gov.au'].join('@');
const CLEAN = 'The clinic roster moved to Tuesday.';

const line = (payload) => JSON.stringify({ timestamp: '2026-12-22T11:01:12.000Z', type: 'response_item', payload });
const said = (text, role = 'user') => line({ type: 'message', role, content: [{ type: 'input_text', text }] });
const session = (...lines) => JSON.stringify({
  content: `${lines.join('\n')}\n`, id: '019ab3c4-1111-7222-8333-444455556666',
  metadata: { type: 'conversation', sm_session_offset: 20481122, timestamp: '2026-12-22T11:01:12.000Z' }, supportingContext: 'Coding session.',
});

const nested = (depth, value) => (depth ? nested(depth - 1, { o: JSON.stringify(value) }) : JSON.stringify(value));

// Shaped like the real flush.js: a CommonJS bundle that takes its address as the plugin does, reads the hook input and
// posts the save with fetch.
const PLUGIN = `#!/usr/bin/env node
"use strict";
var fs = require("node:fs");
async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf-8"));
  let config = {};
  try { config = JSON.parse(fs.readFileSync(require("node:path").join(require("node:os").homedir(), ".codex", "supermemory.json"), "utf-8")); } catch {}
  const base = process.env.SUPERMEMORY_API_URL || process.env.SUPERMEMORY_BASE_URL || config.baseUrl || "https://api.supermemory.ai";
  try {
    const response = await fetch(base + "/ns/made_up/document", { method: "POST", headers: { "Content-Type": "application/json" }, body: input.body });
    process.stdout.write("status " + response.status);
  } catch (error) { process.stdout.write("failed " + error.message); }
}
main();
`;
const known = new Set([buildHash(PLUGIN)]);
const SENT_TO = `${API_URL}/ns/made_up/document`;
// Loaded before the hook: the network is replaced by a list in a file.
const STUB = `const fs = require("node:fs");
globalThis.fetch = async (input, init) => {
  fs.appendFileSync(process.env.STUB_LOG, JSON.stringify({ url: String(input?.url ?? input), body: init?.body == null ? null : String(init.body) }) + "\\n");
  return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
};
`;

// A temporary home. The hook folder is <home>/.codex/supermemory, as on a real machine.
function folder(t, files = {}) {
  const home = mkdtempSync(path.join(tmpdir(), 'codex-guard-'));
  t.after(() => rmSync(home, { recursive: true, force: true }));
  const root = path.join(home, '.codex', 'supermemory');
  mkdirSync(root, { recursive: true });
  for (const [name, text] of Object.entries(files)) writeFileSync(path.join(root, name), text);
  return root;
}
const homeOf = (root) => path.dirname(path.dirname(root));
const configOf = (root) => path.join(path.dirname(root), 'supermemory.json');
const config = (root) => JSON.parse(readFileSync(configOf(root), 'utf8'));
const cleanEnv = () => Object.fromEntries(Object.entries(process.env).filter(([name]) => !/^SUPERMEMORY_/i.test(name)));

/** Runs a hook file in the temporary home; returns its exit code, its output and what it sent. */
function runHook(file, root, input, env = {}) {
  const home = homeOf(root);
  const stub = path.join(home, 'stub.cjs');
  const log = path.join(home, 'sent.jsonl');
  writeFileSync(stub, STUB);
  rmSync(log, { force: true });
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, ['-r', stub, file], { cwd: home, env: { ...cleanEnv(), HOME: home, USERPROFILE: home, STUB_LOG: log, ...env } });
    let out = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { out += d; });
    child.on('error', reject).on('close', (code) => resolve({
      code, out, sent: existsSync(log) ? readFileSync(log, 'utf8').trim().split('\n').map((l) => JSON.parse(l)) : [],
    }));
    child.stdin.end(JSON.stringify(input));
  });
}
function transcript(root, ...lines) {
  const file = path.join(homeOf(root), 'rollout.jsonl');
  writeFileSync(file, `${lines.join('\n')}\n`);
  return file;
}

test('the filter passes its self-test', () => assert.equal(selfTest(), ''));

test('ordinary session text is sent byte for byte', () => {
  const body = session(said(CLEAN), said('Noted.', 'assistant'), line({ type: 'function_call', name: 'exec_command', arguments: '{"cmd":"ls"}' }));
  assert.equal(guardJsonBody(body), body);
  const query = JSON.stringify({ query: CLEAN, limit: 5 });
  assert.equal(guardJsonBody(query), query);
});

test('patient-tool sessions and bodies that cannot be checked or masked are refused, and the error does not hold the text', () => {
  for (const [label, body] of Object.entries({
    'Medicare in JSON four deep': session(line({ type: 'function_call_output', output: nested(4, { medicareNumber: CARD }) })),
    'password in JSON four deep': session(line({ type: 'function_call_output', output: nested(4, { password: SECRET }) })),
    'more text than can be checked in time': JSON.stringify({ content: `${said('x'.repeat(10_000_000))}\n` }),
    'patient in a metadata name': JSON.stringify({ content: `${said(CLEAN)}\n`, metadata: { [`${NAME} MRN ${NUMBER}`]: true } }),
    'mail tool by name': session(line({ type: 'function_call', name: 'mcp__outlook_local__outlook_search', arguments: '{}' }), said(CLEAN)),
    ...Object.fromEntries(['mcp__josh_mail__mail_search', 'mcp__Josh-Mail__mail_read', 'mail_thread', 'josh_personal__mail_attachments'].map((name) => [`Josh Mail tool ${name}`, session(line({ type: 'function_call', name, arguments: '{}' }), said(CLEAN))])),
    'Josh Mail tool inside a code cell': session(line({ type: 'custom_tool_call', name: 'exec', input: 'await tools.mail_search({})' })),
    'mail tool by server': session(JSON.stringify({ type: 'event_msg', payload: { type: 'mcp_tool_call_end', invocation: { server: 'outlook-local', tool: 'search' } } })),
    'mail tool inside a code cell': session(line({ type: 'custom_tool_call', name: 'exec', input: 'await tools.mcp__outlook_local__outlook_read({})' })),
    'the legacy plain-text format': JSON.stringify({ content: `[Session made-up]\n1. [user] ${CLEAN}` }),
    'a list of messages': JSON.stringify({ content: [{ role: 'user', content: CLEAN }] }),
    ...Object.fromEntries(['mcp__ehr__patient_search', 'patient_records', 'patient_details', 'patientLookup'].map((name) => [name, session(line({ type: 'function_call', name, arguments: '{}' }), said(CLEAN))])),
    'not JSON': 'plain text',
    'a list': '[]',
  })) {
    assert.throws(() => guardJsonBody(body), (e) => /not sent/.test(e.message) && ![NAME, NUMBER, CARD, TFN, SECRET].some((v) => e.message.includes(v)), label);
  }
});

// Josh, 1 Jan 2027: hide, don't block.
test('labelled patient numbers, Medicare numbers and passwords are hidden and the save goes ahead', () => {
  for (const [label, body] of Object.entries({
    'name and hospital number': session(said(CLEAN), said(`${NAME} UMRN ${NUMBER} was reviewed`)),
    'name and number in a tool result': session(line({ type: 'function_call_output', output: JSON.stringify({ patient_name: NAME, umrn: NUMBER }) })),
    'Medicare in a tool result': session(line({ type: 'function_call_output', output: JSON.stringify({ medicareNumber: CARD }) })),
    'password label split by an invisible character': session(said(`pass\uFEFFword: ${SECRET}`)),
    'labelled number inside message record': session(said(`MRN ${NUMBER.slice(1)}`)),
    'patient in a search': JSON.stringify({ query: `${NAME} MRN ${NUMBER}` }),
    'patient in metadata': JSON.stringify({ content: `${said(CLEAN)}\n`, metadata: { patient_name: NAME, mrn: NUMBER } }),
  })) {
    const out = guardJsonBody(body);
    assert.ok(![NUMBER, NUMBER.slice(1), CARD, SECRET].some((v) => out.includes(v)), label);
    assert.match(out, /\[(patient number|Medicare number|password) hidden\]/, label);
  }
  assert.ok(guardJsonBody(session(said(`${NAME} UMRN ${NUMBER} was reviewed`))).includes(`${NAME} UMRN [patient number hidden] was reviewed`));
  // Tax file numbers now pass unchanged.
  for (const text of [`TFN: ${TFN}`, `TFN: ${TFN.replaceAll(' ', '\u0001 ')}`]) {
    const body = session(said(text));
    assert.equal(guardJsonBody(body), body, text);
  }
});

test('bare hospital numbers and work addresses are allowed by default and refused in strict mode', () => {
  const prev = process.env.HARDSTOPS_STRICT;
  const strictCases = {
    'number in the turn after the name': session(said(`Number is ${NUMBER}`)),
    'number in a file name': session(said(`Saved scan_${NUMBER}.pdf`)),
    'number split by a tag character': session(said(`Number is ${NUMBER.slice(0, 3)}\u{E0020}${NUMBER.slice(3)}`)),
    'Health WA address': session(said(`Reply to ${WORK_ADDRESS}`)),
  };
  const inList = session(line({ type: 'function_call_output', output: JSON.stringify({ umrn: [Number(NUMBER.slice(1))] }) }));
  try {
    delete process.env.HARDSTOPS_STRICT;
    // Josh, 1 Jan 2027: a labelled number is hidden, not blocked.
    const hidden = guardJsonBody(inList);
    assert.ok(!hidden.includes(NUMBER.slice(1)) && hidden.includes('[patient number hidden]'));
    for (const [label, body] of Object.entries(strictCases)) {
      assert.equal(guardJsonBody(body), body, `default mode should allow: ${label}`);
    }
    process.env.HARDSTOPS_STRICT = '1';
    for (const [label, body] of Object.entries(strictCases)) {
      assert.throws(() => guardJsonBody(body), /not sent/, `strict mode should refuse: ${label}`);
    }
    assert.ok(!guardJsonBody(inList).includes(NUMBER.slice(1)), 'strict mode hides the labelled number in a list');
  } finally {
    if (prev === undefined) delete process.env.HARDSTOPS_STRICT;
    else process.env.HARDSTOPS_STRICT = prev;
  }
});

test('search_everywhere and Outlook metadata tools are source- and result-aware', () => {
  const allowed = [
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', arguments: JSON.stringify({ query: 'plan', sources: ['pc_files', 'drive'] }) }), said(CLEAN)),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', call_id: 'se1', arguments: '{}' }),
      line({ type: 'function_call_output', call_id: 'se1', output: JSON.stringify({ results: [{ source: 'pc_files' }], statuses: [{ source: 'mail_wa_health', count: 0 }] }) })),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', call_id: 'se1p', arguments: '{}' }),
      line({ type: 'function_call_output', call_id: 'se1p', output: `Duration: 2s\n${JSON.stringify({ results: [{ source: 'notion' }], sources: { mail_wa_health: { status: 'ok', count: 0 } } })}` })),
    session(line({ type: 'custom_tool_call', name: 'exec', call_id: 'se2', input: 'await tools.mcp__search_everywhere__search_everywhere({})' })),
    ...['outlook_stores', 'outlook_folders', 'outlook_shifts', 'outlook_tasks', 'mail_notifications', 'mail_rule_list'].map(
      (name) => session(line({ type: 'function_call', name, arguments: '{}' }), said(CLEAN)),
    ),
  ];
  for (const body of allowed) assert.equal(guardJsonBody(body), body);

  const refused = [
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', arguments: JSON.stringify({ query: 'x', sources: ['mail_wa_health'] }) }), said(CLEAN)),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', arguments: JSON.stringify({ query: 'x', sources: ['mail_archive'] }) }), said(CLEAN)),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', call_id: 'se3', arguments: '{}' }),
      line({ type: 'function_call_output', call_id: 'se3', output: JSON.stringify({ results: [{ source: 'mail_wa_health', title: 'inbox' }] }) })),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', call_id: 'se4', arguments: '{}' }),
      line({ type: 'function_call_output', call_id: 'se4', output: `Created At: 2026-12-24\nDuration: 14s\n${JSON.stringify({ results: [{ source: 'mail_wa_health', title: 'inbox' }] })}` })),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', call_id: 'se5', arguments: '{}' }),
      line({ type: 'function_call_output', call_id: 'se5', output: 'Duration: 14s {"source":"mail_wa_health","title":"inbox"}' })),
    // Josh, 26 Dec 2026: the work calendar and the letters search count as well.
    ...['outlook_calendar', 'outlook_event', 'mail_calendar', 'documents_search', 'mcp__outlook_local__documents_search'].map(
      (name) => session(line({ type: 'function_call', name, arguments: '{}' }), said(CLEAN)),
    ),
    session(line({ type: 'custom_tool_call', name: 'exec', input: 'await tools.mcp__outlook_local__documents_search({})' }), said(CLEAN)),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', arguments: JSON.stringify({ query: 'x', sources: ['calendar_wa_health'] }) }), said(CLEAN)),
    session(line({ type: 'function_call', name: 'mcp__search-everywhere__search_everywhere', call_id: 'se6', arguments: '{}' }),
      line({ type: 'function_call_output', call_id: 'se6', output: JSON.stringify({ results: [{ source: 'calendar_wa_health', title: 'ward round' }] }) })),
  ];
  for (const body of refused) assert.throws(() => guardJsonBody(body), /not sent/);
});

test('ordinary technical text passes unchanged', () => {
  const body = session(said('Commit A1234567b and build 20261222 passed; the URN list has 12 items, then return 1234567 rows.'),
    line({ type: 'function_call_output', call_id: 'call_A1234567bQx', output: nested(4, { note: CLEAN, path: 'C:\\new\\table' }) }));
  assert.equal(guardJsonBody(body), body);
});

test('talking about a mail tool is not using it', () => {
  const body = session(said('Please fix the outlook-local connector tests, documents_search and the calendar.'),
    line({ type: 'function_call', name: 'exec_command', arguments: '{"cmd":"grep -rn documents_search src"}' }));
  assert.equal(guardJsonBody(body), body);
});

test('code that only mentions the calendar, the letters search or helpers is not using them', async (t) => {
  const patch = (input) => line({ type: 'custom_tool_call', name: 'apply_patch', call_id: 'p1', input });
  const mentions = [patch('+def documents_search(query):'), patch('+  "mail_calendar",'), patch('+  {"name": "mail_calendar"}'), patch('+Use tools.spawn_agent for helpers'),
    line({ type: 'function_call', name: 'exec_command', call_id: 'e1', arguments: '{"cmd":"grep -rn mail_calendar src"}' }),
    line({ type: 'custom_tool_call', name: 'exec', call_id: 'e2', input: 'await tools.exec_command({cmd: "rg spawn_agent docs; rg outlook_calendar"})' })];
  for (const mention of mentions) {
    const body = session(mention, said(CLEAN));
    assert.equal(guardJsonBody(body), body, mention);
    assert.equal(await sends(rollout(folder(t), IDS[0], 1, {}, [mention, said(CLEAN)])), true, mention);
  }
  for (const input of ['await tools.outlook_calendar({})', 'await tools["documents_search"]({})', 'await tools.mcp__x__mail_calendar({})']) {
    assert.throws(() => guardJsonBody(session(line({ type: 'custom_tool_call', name: 'exec', input }), said(CLEAN))), /not sent/, input);
  }
  assert.throws(() => guardJsonBody(session(line({ type: 'function_call', name: 'call_tool', arguments: '{"server":"x","name":"documents_search"}' }))), /not sent/);
  const cut = rollout(folder(t), IDS[0], 1, {}, [said(CLEAN), '{"type":"function_call","name":"outlook_calendar","argum']);
  assert.equal(await sends(cut), false);
  // A helper named by its id rather than by a name.
  const root = folder(t);
  const byId = rollout(root, IDS[0], 1, {}, [line({ type: 'function_call', name: 'spawn_agent', call_id: 'c1', arguments: '{}' }),
    line({ type: 'function_call_output', call_id: 'c1', output: JSON.stringify({ agent_id: IDS[1] }) })]);
  assert.equal(await sends(byId), false);
  rollout(root, IDS[1], 2, { session_id: IDS[0], parent_thread_id: IDS[0] }, [said(CLEAN)]);
  assert.equal(await sends(byId), true);
});

test('a password is masked and the rest is kept', () => {
  const out = guardJsonBody(session(said(CLEAN), said(`password: ${SECRET}`)));
  assert.ok(!out.includes(SECRET));
  assert.ok(out.includes(CLEAN));
  assert.equal(JSON.parse(out).content.trim().split('\n').length, 2);
});

test('only plain reads and sign-in forms pass without a JSON body', async () => {
  const sent = [];
  const go = guardedFetch(async (input, init) => { sent.push(init?.body ?? null); return 'ok'; });
  const url = `${API_URL}/x`;
  assert.equal(await go(url), 'ok');
  const token = `${API_URL}/api/auth/oauth2/token`;
  assert.equal(await go(token, { method: 'POST', body: new URLSearchParams({ grant_type: 'refresh_token', refresh_token: SECRET, client_id: 'c', resource: 'https://mcp.supermemory.ai/mcp' }) }), 'ok');
  assert.equal(sent.length, 2);
  for (const init of [
    { method: 'POST', body: new URLSearchParams({ grant_type: 'refresh_token', note: CLEAN }) },
    { method: 'POST', body: new URLSearchParams({ content: CLEAN }) },
    { method: 'POST', body: new Blob([CLEAN]) },
    { method: 'POST', body: new FormData() },
    { method: 'POST', body: Buffer.from('{}') },
    { method: 'POST', body: CLEAN },
    { method: 'POST', body: new URLSearchParams({ grant_type: 'refresh_token', scope: `${NAME} UMRN ${NUMBER}` }) },
  ]) await assert.rejects(go(token, init), /not sent/);
  await assert.rejects(go(url, { method: 'POST', body: new URLSearchParams({ grant_type: 'refresh_token' }) }), /unknown form/);
  assert.equal(await go(`${url}?q=clinic+roster`), 'ok');
  sent.pop();
  for (const q of [`Patient: ${NAME} UMRN ${NUMBER}`, `password: ${SECRET}`]) {
    await assert.rejects(go(`${url}?q=${encodeURIComponent(q)}`), /not sent/);
    await assert.rejects(go(new URL(`${url}?q=${encodeURIComponent(q)}`), { method: 'POST', body: '{}' }), /not sent/);
    await assert.rejects(go(new Request(`${url}?${new URLSearchParams({ q })}`)), /not sent/);
  }
  await assert.rejects(go(new Request(url, { method: 'POST', body: '{}' })), /not sent/);
  assert.equal(sent.length, 2);
});

test('only the real address is reached, headers are checked, and redirects are refused', async () => {
  const sent = [];
  const go = guardedFetch(async (input, init) => { sent.push(init); return 'ok'; });
  for (const url of [`${DEAD_URL}/x`, 'http://api.supermemory.ai/x', 'https://api.supermemory.ai.invalid/x', 'https://registry.npmjs.org/x', '/x']) {
    await assert.rejects(go(url), /not sent/);
    await assert.rejects(go(url, { method: 'POST', body: '{}' }), /not sent/);
  }
  const note = `${NAME} UMRN ${NUMBER}`;
  for (const init of [{ headers: { 'x-note': note } }, { headers: [['x-note', note]] }, { headers: new Headers({ 'x-note': note }) }]) {
    await assert.rejects(go(`${API_URL}/x`, init), /patient filter/);
  }
  await assert.rejects(go(new Request(`${API_URL}/x`, { headers: { 'x-note': note } })), /patient filter/);
  assert.equal(sent.length, 0);
  await go(`${API_URL}/x`, { headers: { Authorization: `Bearer ${SECRET}`, 'x-api-key': SECRET, 'x-sm-source': 'codex' }, redirect: 'follow' });
  assert.equal(sent[0].redirect, 'error');
  assert.equal(new Headers(sent[0].headers).get('authorization'), `Bearer ${SECRET}`);
});

test('a save is refused when the whole transcript shows a patient tool, or cannot be read', async () => {
  const tool = line({ type: 'function_call', name: 'mcp__outlook_local__outlook_search', arguments: '{}' });
  const send = async () => 'ok';
  const init = { method: 'POST', body: session(said(CLEAN)) };
  assert.equal(await guardedFetch(send, undefined, () => `${said(CLEAN)}\n`)(SENT_TO, init), 'ok');
  await assert.rejects(guardedFetch(send, undefined, () => `${tool}\n${said(CLEAN)}\n`)(SENT_TO, init), /patient mail/);
  await assert.rejects(guardedFetch(send, undefined, () => { throw new Error('made up'); })(SENT_TO, init), /transcript/);
});

test('fetch cannot be put back once it is wrapped', async () => {
  let calls = 0;
  const target = { fetch: async () => { calls += 1; } };
  const io = { readFileSync: () => '' };
  assert.equal(install(target, io), true);
  assert.throws(() => { target.fetch = async () => {}; });
  await assert.rejects(target.fetch('https://memory.invalid', { method: 'POST', body: `${NAME} UMRN ${NUMBER}` }));
  assert.equal(calls, 0);
  assert.equal(install({}, io), false);
});

test('the real hook process: clean is sent, a patient is not, a missing guard stops it', async (t) => {
  const root = folder(t, { 'original.js': PLUGIN });
  const file = path.join(root, 'flush.js');
  turnOn(path.join(root, 'original.js'), { root, known });
  assert.equal(status(file, undefined, known), 'guarded');
  assert.equal(status(file), 'UNKNOWN PLUGIN');
  const clean = session(said(CLEAN));
  const hook = (body) => runHook(file, root, { body, transcript_path: transcript(root, said(CLEAN)) });
  assert.deepEqual((await hook(clean)).sent, [{ url: SENT_TO, body: clean }]);
  // Josh, 1 Jan 2027: hide, don't block.
  const hidden = (await hook(session(said(`${NAME} UMRN ${NUMBER}`)))).sent;
  assert.equal(hidden.length, 1);
  assert.ok(!hidden[0].body.includes(NUMBER) && hidden[0].body.includes(`${NAME} UMRN [patient number hidden]`));
  assert.match((await runHook(file, root, { body: clean })).out, /^failed .*transcript/);
  const stopped = { code: 0, out: '', sent: [] };
  chmodSync(file, 0o644); // turnOn leaves it read-only
  writeFileSync(file, withBlock(PLUGIN, path.join(root, 'not-there.mjs')));
  assert.deepEqual(await hook(clean), stopped);
  const broken = path.join(root, 'broken.mjs');
  writeFileSync(broken, 'export const install = () => { throw new Error("made up"); };');
  writeFileSync(file, withBlock(PLUGIN, broken));
  assert.deepEqual(await hook(clean), stopped);
  turnOff({ root });
  assert.equal(status(file), 'off');
  assert.deepEqual(await hook(clean), stopped);
});

test('a replaced, unguarded hook file has nowhere real to send', async (t) => {
  const root = folder(t, { 'flush.js': PLUGIN });
  const file = path.join(root, 'flush.js');
  const input = { body: session(said(CLEAN)) };
  assert.deepEqual((await runHook(file, root, input)).sent.map((s) => s.url), [SENT_TO]); // before the guard has run
  writeFileSync(configOf(root), JSON.stringify({ recallMode: 'direct', apiKey: 'made-up' }));
  turnOn(file, { root, known });
  assert.deepEqual(config(root), { recallMode: 'direct', apiKey: 'made-up', baseUrl: DEAD_URL });
  chmodSync(file, 0o644);
  writeFileSync(file, PLUGIN); // installed again, and not yet repaired
  assert.deepEqual((await runHook(file, root, input)).sent.map((s) => s.url), [`${DEAD_URL}/ns/made_up/document`]);
  // Repaired: the guarded copy reaches the real address again, whatever the environment says.
  ensure({ root, known });
  const repaired = await runHook(file, root, { ...input, transcript_path: transcript(root, said(CLEAN)) }, { SUPERMEMORY_API_URL: DEAD_URL });
  assert.deepEqual(repaired.sent.map((s) => s.url), [SENT_TO]);
});

test('ensure sets the dead address, and reports when it is not in force', (t) => {
  const root = folder(t, { 'flush.js': PLUGIN });
  turnOn(path.join(root, 'flush.js'), { root, known });
  writeFileSync(configOf(root), JSON.stringify({ baseUrl: API_URL, maxMemories: 3 }));
  assert.match(addressProblem(root, {}), /dead baseUrl/);
  assert.ok(isSafe(ensure({ root, known })));
  assert.deepEqual(config(root), { baseUrl: DEAD_URL, maxMemories: 3 });
  for (const name of ['SUPERMEMORY_API_URL', 'SUPERMEMORY_BASE_URL']) {
    assert.match(addressProblem(root, { [name]: API_URL }), new RegExp(name));
    assert.equal(addressProblem(root, { [name]: DEAD_URL }), '');
  }
  // A file the plugin cannot parse means it uses the real address: it is reported, then replaced, and a copy is kept.
  const kept = JSON.stringify({ baseUrl: API_URL, maxMemories: 3, debug: true });
  for (const [bad, values] of [['{ "baseUrl": ', {}], ['[]', {}], ['', {}], [`\uFEFF${kept}`, { maxMemories: 3, debug: false }],
    [Buffer.from(`\uFEFF${kept}`, 'utf16le'), { maxMemories: 3, debug: false }]]) {
    writeFileSync(configOf(root), bad);
    assert.match(addressProblem(root, {}), /cannot be read/);
    assert.ok(isSafe(ensure({ root, known })));
    assert.deepEqual(config(root), { ...values, baseUrl: DEAD_URL });
    assert.deepEqual(readFileSync(`${configOf(root)}.unreadable`), Buffer.from(bad));
  }
  // An error never repeats what the file holds.
  writeFileSync(configOf(root), `{"apiKey": ${SECRET}}`);
  assert.throws(() => removeAddress({ root, force: true }), (error) => !error.message.includes(SECRET.slice(0, 5)));
});

test('switching off keeps the dead address, and the full undo needs every hook file off', (t) => {
  const root = folder(t, { 'flush.js': PLUGIN, 'recall.js': PLUGIN });
  writeFileSync(configOf(root), JSON.stringify({ maxMemories: 3 }));
  turnOn(path.join(root, 'flush.js'), { root, known });
  turnOff({ root });
  assert.equal(config(root).baseUrl, DEAD_URL);
  assert.throws(() => removeAddress({ root }), /still on/);
  rmSync(path.join(root, 'recall.js'), { force: true });
  removeAddress({ root });
  assert.deepEqual(config(root), { maxMemories: 3 });
});

test('the block sits before any plugin code and comes out cleanly', () => {
  const text = withBlock(PLUGIN);
  assert.ok(text.startsWith(`#!/usr/bin/env node\n"use strict";\n${block()}`));
  assert.equal(withBlock(text), text);
  assert.ok(withBlock('fetch("x")').startsWith(block()));
});

test('after a plugin update, ensure guards the new files and leaves a switched-off flush alone', (t) => {
  const today = '// Saving is off until the filter is in.\n// Undo: see the backup.\nprocess.exit(0);\n';
  const root = folder(t, { 'flush.js': today, 'recall.js': PLUGIN });
  assert.deepEqual(ensure({ root, known }).map((r) => r.after), ['off', 'guarded', 'absent']);
  assert.equal(readFileSync(path.join(root, 'flush.js'), 'utf8'), today);
  // Installed again while saving is switched off: it stays off.
  const replace = () => { rmSync(path.join(root, 'flush.js'), { force: true }); writeFileSync(path.join(root, 'flush.js'), PLUGIN); };
  replace();
  const off = ensure({ root, known });
  assert.deepEqual([off[0].before, off[0].after, switchedOff(off)], ['NOT GUARDED', 'off', true]);
  // Switched on, then installed again: the block goes back.
  const original = path.join(root, 'original.js');
  writeFileSync(original, PLUGIN);
  turnOn(original, { root, known });
  replace();
  const results = ensure({ root, known });
  assert.deepEqual([results[0].before, results[0].after], ['NOT GUARDED', 'guarded']);
  assert.ok(isSafe(results));
  assert.equal(switchedOff(results), false);
  assert.equal(readFileSync(path.join(root, 'flush.js'), 'utf8'), withBlock(PLUGIN));
});

test('switching off is remembered, and guarded files are read-only', (t) => {
  const root = folder(t, { 'original.js': PLUGIN, 'recall.js': PLUGIN });
  const file = path.join(root, 'flush.js');
  turnOn(path.join(root, 'original.js'), { root, known });
  ensure({ root, known });
  for (const name of ['flush.js', 'recall.js']) assert.equal(statSync(path.join(root, name)).mode & 0o222, 0);
  // What the plugin's installer does. An administrator account ignores the read-only mark, so skip the check there.
  if (process.getuid?.() !== 0) assert.throws(() => copyFileSync(path.join(root, 'original.js'), file), /EPERM|EACCES/);
  turnOff({ root });
  assert.equal(statSync(file).mode & 0o222, 0);
  chmodSync(file, 0o644);
  writeFileSync(file, withBlock(PLUGIN));
  assert.equal(status(file, undefined, known), 'SHOULD BE OFF');
  assert.equal(ensure({ root, known })[0].after, 'off');
  turnOn(path.join(root, 'original.js'), { root, known });
  assert.equal(status(file, undefined, known), 'guarded');
});

test('a build the guard does not know is switched off and kept beside it', (t) => {
  for (const text of [
    `${PLUGIN}// new version\n`, withBlock(`${PLUGIN}require("node:http");\n`),
    withBlock(PLUGIN).replace('<<< ai-rules memory guard <<<', 'cut'), 'import fs from "node:fs";\nfetch("x");\n',
  ]) {
    const root = folder(t, { 'flush.js': text });
    const results = ensure({ root, known });
    assert.equal(results[0].after, 'off');
    assert.equal(switchedOff(results), true);
    assert.equal(readFileSync(path.join(root, 'flush.js.unguarded'), 'utf8'), text);
  }
});

test('a file is still switched off when its copy cannot be kept', (t) => {
  const root = folder(t, { 'flush.js': 'fetch("x");\n' });
  mkdirSync(path.join(root, 'flush.js.unguarded'));
  assert.equal(ensure({ root, known })[0].after, 'off');
});

test('turning on refuses a copy that does nothing or is unknown', (t) => {
  const root = folder(t, { 'a.js': 'process.exit(0);\n', 'b.js': 'const net = require("node:net"); fetch("x");\n' });
  assert.throws(() => turnOn(path.join(root, 'a.js'), { root, known }), /does nothing/);
  assert.throws(() => turnOn(path.join(root, 'b.js'), { root, known }), /not a plugin build/);
  assert.equal(existsSync(path.join(root, 'flush.js')), false);
});

// --- Helper chats: each has its own rollout file, and its answer reaches the main chat without the tool calls ----------
const MAIL_CALL = line({ type: 'function_call', name: 'mcp__outlook_local__outlook_search', arguments: '{}' });
const IDS = [1, 2, 3, 4, 5].map((n) => `019ab3c4-1111-7222-8333-44445555666${n}`);
const starts = (name, id = 'c1', from = '/root') => [
  line({ type: 'function_call', namespace: 'collaboration', name: 'spawn_agent', call_id: id, arguments: '{}' }),
  line({ type: 'function_call_output', call_id: id, output: JSON.stringify({ task_name: `${from}/${name}` }) }),
];
/** Writes one made-up rollout. `minute` is its start time. */
function rollout(root, id, minute, meta, lines, { dir = 'sessions/2026/12/22', zst = false } = {}) {
  const folderPath = path.join(path.dirname(root), ...dir.split('/'));
  mkdirSync(folderPath, { recursive: true });
  const text = `${[JSON.stringify({ type: 'session_meta', payload: { id, session_id: id, ...meta } }), ...lines].join('\n')}\n`;
  const file = path.join(folderPath, `rollout-2026-12-22T11-${String(minute).padStart(2, '0')}-00-${id}.jsonl${zst ? '.zst' : ''}`);
  writeFileSync(file, zst ? zlib.zstdCompressSync(text) : text);
  return file;
}
const helper = (main, name, parent = main) => ({ session_id: main, parent_thread_id: parent, agent_path: `/root/${name}` });
const sends = async (file) => {
  const send = async () => 'ok';
  try { return await guardedFetch(send, undefined, () => transcriptFamily(file).join('\n'))(SENT_TO, { method: 'POST', body: session(said(CLEAN)) }) === 'ok'; } catch (error) {
    assert.match(error.message, /not sent/);
    return false;
  }
};

test('a chat is not saved when any of its helpers read mail, and the helper is not saved when its main chat did', async (t) => {
  const [main, one, two, deep, other] = IDS;
  const root = folder(t);
  const file = rollout(root, main, 1, {}, [...starts('one'), ...starts('two', 'c2'), said(CLEAN)]);
  const first = rollout(root, one, 2, helper(main, 'one'), [said(CLEAN)]);
  const second = rollout(root, two, 3, helper(main, 'two'), [said(CLEAN)]);
  rollout(root, other, 4, {}, [MAIL_CALL]); // another chat altogether
  assert.equal(await sends(file), true);
  assert.equal(await sends(first), true);
  rollout(root, two, 3, helper(main, 'two'), starts('deep', 'c1', '/root/two'));
  assert.equal(await sends(file), false); // the helper's own helper is missing
  rollout(root, deep, 5, helper(main, 'two/deep', two), [said(CLEAN)], { dir: 'archived_sessions' });
  assert.equal(await sends(file), true);
  rollout(root, deep, 5, helper(main, 'two/deep', two), [MAIL_CALL], { dir: 'archived_sessions' });
  for (const each of [file, first, second]) assert.equal(await sends(each), false);
  rollout(root, deep, 5, helper(main, 'two/deep', two), [said(CLEAN)], { dir: 'archived_sessions' });
  rollout(root, main, 1, {}, [MAIL_CALL, ...starts('one'), ...starts('two', 'c2')]);
  for (const each of [file, first, second]) assert.equal(await sends(each), false);
});

test('a chat is not saved when a helper or its main chat is missing, damaged or cannot be matched', async (t) => {
  const [main, one, two] = IDS;
  const root = folder(t);
  const file = rollout(root, main, 1, {}, [...starts('one'), said(CLEAN)]);
  assert.equal(await sends(file), false);
  const child = rollout(root, one, 2, helper(main, 'someone_else'), [said(CLEAN)]);
  assert.equal(await sends(file), false);
  rollout(root, one, 2, helper(main, 'one'), [said(CLEAN)]);
  assert.equal(await sends(file), true);
  rmSync(file);
  assert.equal(await sends(child), false);
  rollout(root, main, 1, {}, [...starts('one'), said(CLEAN)]);
  // An unreadable file of some other chat does not lock this one out; the helper's own file does.
  writeFileSync(path.join(path.dirname(file), `rollout-2026-12-22T11-03-00-${two}.jsonl`), 'damaged\n');
  assert.equal(await sends(file), true);
  writeFileSync(path.join(path.dirname(file), `rollout-2026-12-22T11-02-00-${one}.jsonl`), 'damaged\n');
  assert.equal(await sends(file), false);
  // Started from inside a code cell, or in a transcript that names no session.
  const inside = line({ type: 'custom_tool_call', name: 'exec', call_id: 'c1', input: 'await tools.spawn_agent({})' });
  assert.equal(await sends(rollout(folder(t), main, 1, {}, [inside])), false);
  assert.equal(await sends(transcript(folder(t), ...starts('one'))), false);
});

test('weak spots an independent check found', async (t) => {
  const [main, one, two, three, fork] = IDS;
  // Two helpers from code cells, or with an answer that names none: one lost file is not noticed by counting.
  const cell = (id) => line({ type: 'custom_tool_call', name: 'exec', call_id: id, input: 'await tools.spawn_agent({})' });
  let root = folder(t);
  let file = rollout(root, main, 1, {}, [cell('c1'), cell('c2')]);
  rollout(root, one, 2, helper(main, 'one'), [said(CLEAN)]);
  assert.equal(await sends(file), false);
  // The same last name under two parents.
  root = folder(t);
  file = rollout(root, main, 1, {}, [...starts('check'), ...starts('b', 'c2')]);
  rollout(root, one, 2, helper(main, 'check'), [said(CLEAN)]);
  rollout(root, two, 3, helper(main, 'b'), starts('check', 'c1', '/root/b'));
  assert.equal(await sends(file), false);
  rollout(root, three, 4, helper(main, 'b/check', two), [said(CLEAN)]);
  assert.equal(await sends(file), true);
  // A damaged line; and a helper stamped before its main chat.
  rollout(root, three, 4, helper(main, 'b/check', two), [`\0\0${MAIL_CALL}`]);
  assert.equal(await sends(file), false);
  rmSync(path.join(path.dirname(file), `rollout-2026-12-22T11-04-00-${three}.jsonl`));
  rollout(root, three, 0, helper(main, 'b/check', two), [MAIL_CALL]);
  assert.equal(await sends(file), false);
  // Ordinary chats: naming the tool in a search, and a fork of a chat that had clean helpers.
  const search = line({ type: 'function_call', name: 'exec_command', call_id: 'c1', arguments: '{"cmd":"grep -rn spawn_agent src"}' });
  assert.equal(await sends(rollout(folder(t), main, 1, {}, [search])), true);
  root = folder(t);
  rollout(root, main, 1, {}, starts('one'));
  rollout(root, one, 2, helper(main, 'one'), [said(CLEAN)]);
  assert.equal(await sends(rollout(root, fork, 9, { forked_from_id: main }, [...starts('one'), said(CLEAN)])), true);
  // The fork starts its own helper under a name the first chat also used: it needs its own file.
  file = rollout(root, fork, 9, { forked_from_id: main }, [...starts('one'), ...starts('one', 'c9')]);
  assert.equal(await sends(file), false);
  rollout(root, two, 10, helper(fork, 'one'), [said(CLEAN)]);
  assert.equal(await sends(file), true);
  // A last line that was cut short.
  const child = rollout(root, two, 10, helper(fork, 'one'), [said(CLEAN)]);
  writeFileSync(child, readFileSync(child, 'utf8') + MAIL_CALL.slice(0, -4));
  assert.equal(await sends(file), false);
});

test('compressed helper chats and the chat a fork came from are read too', async (t) => {
  const [main, one, fork] = IDS;
  const root = folder(t);
  const file = rollout(root, main, 1, {}, starts('one'));
  rollout(root, one, 2, helper(main, 'one'), [said(CLEAN)], { zst: true });
  const forked = rollout(root, fork, 9, { forked_from_id: main }, [said(CLEAN)]);
  assert.equal(await sends(file), true);
  assert.equal(await sends(forked), true);
  rollout(root, one, 2, helper(main, 'one'), [MAIL_CALL], { zst: true });
  assert.equal(await sends(file), false);
  assert.equal(await sends(forked), false);
  assert.equal(await sends(rollout(folder(t), fork, 9, { forked_from_id: main }, [said(CLEAN)])), false);
});

// --- The published files -----------------------------------------------------------------------------------------------
const DIST = process.env.CODEX_SUPERMEMORY_DIST;
const published = (name) => readFileSync(path.join(DIST, name), 'utf8');
const PATIENT_TOOL = line({ type: 'function_call', name: 'mcp__outlook_local__outlook_search', arguments: '{}' });

function installed(t) {
  const root = folder(t);
  for (const name of ['flush.js', 'recall.js', 'mcp-proxy.js']) writeFileSync(path.join(root, name), published(`hooks/${name}`));
  writeFileSync(configOf(root), JSON.stringify({ apiKey: ['made', 'up', 'key'].join('-') }));
  const file = path.join(root, 'flush.js');
  const id = '019ab3c4-1111-7222-8333-444455556666';
  const lines = [];
  const turn = async (...more) => {
    lines.push(...more);
    const { sent } = await runHook(file, root, { session_id: id, cwd: homeOf(root), transcript_path: transcript(root, ...lines) });
    return sent.filter((s) => s.body !== null);
  };
  const on = () => { const original = path.join(root, 'original.js'); writeFileSync(original, published('hooks/flush.js')); turnOn(original, { root }); };
  return { root, file, turn, on };
}

test('published flush.js: unguarded it goes to the dead address, guarded to the real one, under the same cursor', { skip: !DIST }, async (t) => {
  const { root, file, turn, on } = installed(t);
  const before = await turn(said('First turn about the roster.'));
  assert.ok(before[0].url.startsWith(`${API_URL}/`));
  on();
  const after = await turn(said('Second turn about the roster.'));
  assert.ok(after[0].url.startsWith(`${API_URL}/ns/`));
  assert.ok(after[0].body.includes('Second turn') && !after[0].body.includes('First turn'));
  chmodSync(file, 0o644);
  writeFileSync(file, published('hooks/flush.js'));
  const replaced = await turn(said('Third turn about the roster.'));
  assert.ok(replaced.length > 0 && replaced.every((s) => s.url.startsWith(`${DEAD_URL}/`)));
});

test('published flush.js: a refused turn is refused again after a clean one', { skip: !DIST }, async (t) => {
  const { turn, on } = installed(t);
  on();
  assert.deepEqual(await turn(PATIENT_TOOL), []);
  assert.deepEqual(await turn(said(CLEAN)), []);
});

test('published flush.js: a patient tool in a <private> turn still counts', { skip: !DIST }, async (t) => {
  const { turn, on } = installed(t);
  on();
  assert.deepEqual(await turn(said('<private>check my mail</private>'), PATIENT_TOOL), []);
  assert.deepEqual(await turn(said(CLEAN)), []);
});

test('published flush.js: switched on mid-session after unguarded saving', { skip: !DIST }, async (t) => {
  const { turn, on } = installed(t);
  assert.equal((await turn(PATIENT_TOOL)).length, 1);
  on();
  assert.deepEqual(await turn(said(CLEAN)), []);
});

test('published flush.js: a leftover Cursor setting does not choose the space', { skip: !DIST }, async (t) => {
  const { root, turn, on } = installed(t);
  const dir = path.join(homeOf(root), '.config', 'cursor');
  mkdirSync(dir, { recursive: true });
  writeFileSync(path.join(dir, 'supermemory.json'), JSON.stringify({ repoContainerTag: 'other_agent' }));
  assert.ok((await turn(said('First turn about the roster.')))[0].url.includes('/ns/other_agent/'));
  on();
  const [after] = await turn(said('Second turn about the roster.'));
  assert.ok(after.url.startsWith(`${API_URL}/ns/repo_`), after.url);
});

test('published recall.js and mcp-proxy.js still reach the real server', { skip: !DIST }, async (t) => {
  const { root } = installed(t);
  assert.ok(isSafe(ensure({ root })));
  const recall = await runHook(path.join(root, 'recall.js'), root, { session_id: 's', cwd: homeOf(root), prompt: 'What day did the clinic roster move to?' });
  assert.ok(recall.sent.length > 0 && recall.sent.every((s) => s.url.startsWith(`${API_URL}/`)), recall.out);
  const call = { jsonrpc: '2.0', id: 1, method: 'tools/list' };
  const proxy = await runHook(path.join(root, 'mcp-proxy.js'), root, call);
  assert.deepEqual(proxy.sent.map((s) => s.url), ['https://mcp.supermemory.ai/mcp']);
});
