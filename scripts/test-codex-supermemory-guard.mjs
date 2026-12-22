// Tests for scripts/codex-supermemory-guard.mjs. Made-up names and numbers only, a stand-in plugin, and a local server
// in place of Supermemory: nothing leaves this machine.
import test from 'node:test';
import assert from 'node:assert/strict';
import { chmodSync, copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import {
  block, buildHash, ensure, guardJsonBody, guardedFetch, install, isSafe, selfTest, status, switchedOff, turnOff, turnOn, withBlock,
} from './codex-supermemory-guard.mjs';

const GUARD = path.join(path.dirname(fileURLToPath(import.meta.url)), 'codex-supermemory-guard.mjs');
const NAME = ['Jane', 'Citizen'].join(' ');
const NUMBER = ['A', '76', '54321'].join('');
const CARD = ['2', '123', '45670', '1'].join('');
const TFN = ['123', '456', '782'].join(' ');
const SECRET = ['Walrus', 'Teapot', '5513'].join('-');
const CLEAN = 'The clinic roster moved to Tuesday.';

const line = (payload) => JSON.stringify({ timestamp: '2026-12-22T11:01:12.000Z', type: 'response_item', payload });
const said = (text, role = 'user') => line({ type: 'message', role, content: [{ type: 'input_text', text }] });
const session = (...lines) => JSON.stringify({
  content: `${lines.join('\n')}\n`, id: '019ab3c4-1111-7222-8333-444455556666',
  metadata: { type: 'conversation', sm_session_offset: 20481122, timestamp: '2026-12-22T11:01:12.000Z' }, supportingContext: 'Coding session.',
});

const nested = (depth, value) => (depth ? nested(depth - 1, { o: JSON.stringify(value) }) : JSON.stringify(value));

// Shaped like the real flush.js: a CommonJS bundle that reads the hook input and posts the transcript with fetch.
const PLUGIN = `#!/usr/bin/env node
"use strict";
var fs = require("node:fs");
async function main() {
  const input = JSON.parse(fs.readFileSync(0, "utf-8"));
  try {
    const response = await fetch(process.env.TEST_URL, { method: "POST", headers: { "Content-Type": "application/json" }, body: input.body });
    process.stdout.write("status " + response.status);
  } catch (error) { process.stdout.write("failed " + error.message); }
}
main();
`;
const known = new Set([buildHash(PLUGIN)]);

function folder(t, files = {}) {
  const root = mkdtempSync(path.join(tmpdir(), 'codex-guard-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  for (const [name, text] of Object.entries(files)) writeFileSync(path.join(root, name), text);
  return root;
}
async function server(t) {
  const got = [];
  const s = createServer((req, res) => {
    let body = '';
    req.on('data', (d) => { body += d; }).on('end', () => { got.push(body); res.end('{}'); });
  });
  await new Promise((r) => s.listen(0, '127.0.0.1', r));
  t.after(() => s.close());
  return { got, url: `http://127.0.0.1:${s.address().port}/ns/made_up/document` };
}
const runHook = (file, body, url) => new Promise((resolve, reject) => {
  const child = spawn(process.execPath, [file], { env: { ...process.env, TEST_URL: url } });
  let out = '';
  child.stdout.on('data', (d) => { out += d; });
  child.stderr.on('data', (d) => { out += d; });
  child.on('error', reject).on('close', (code) => resolve({ code, out }));
  child.stdin.end(JSON.stringify({ body }));
});

test('the filter passes its self-test', () => assert.equal(selfTest(), ''));

test('ordinary session text is sent byte for byte', () => {
  const body = session(said(CLEAN), said('Noted.', 'assistant'), line({ type: 'function_call', name: 'exec_command', arguments: '{"cmd":"ls"}' }));
  assert.equal(guardJsonBody(body), body);
  const query = JSON.stringify({ query: CLEAN, limit: 5 });
  assert.equal(guardJsonBody(query), query);
});

test('patients, ID numbers and patient-tool sessions are refused, and the error does not hold the text', () => {
  for (const [label, body] of Object.entries({
    'name and hospital number': session(said(CLEAN), said(`${NAME} UMRN ${NUMBER} was reviewed`)),
    'name and number in a tool result': session(line({ type: 'function_call_output', output: JSON.stringify({ patient_name: NAME, umrn: NUMBER }) })),
    'Medicare in a tool result': session(line({ type: 'function_call_output', output: JSON.stringify({ medicareNumber: CARD }) })),
    'tax file number': session(said(`TFN: ${TFN}`)),
    'tax file number split by control characters': session(said(`TFN: ${TFN.replaceAll(' ', '\u0001 ')}`)),
    'password label split by an invisible character': session(said(`pass\uFEFFword: ${SECRET}`)),
    'Medicare in JSON four deep': session(line({ type: 'function_call_output', output: nested(4, { medicareNumber: CARD }) })),
    'password in JSON four deep': session(line({ type: 'function_call_output', output: nested(4, { password: SECRET }) })),
    'number in the turn after the name': session(said(`Number is ${NUMBER}`)),
    'labelled number with no name': session(said(`MRN ${NUMBER.slice(1)}`)),
    'labelled number inside a list, no name': session(line({ type: 'function_call_output', output: JSON.stringify({ umrn: [Number(NUMBER.slice(1))] }) })),
    'patient in a metadata name': JSON.stringify({ content: `${said(CLEAN)}\n`, metadata: { [`${NAME} MRN ${NUMBER}`]: true } }),
    'patient in a search': JSON.stringify({ query: `${NAME} MRN ${NUMBER}` }),
    'patient in metadata': JSON.stringify({ content: `${said(CLEAN)}\n`, metadata: { patient_name: NAME, mrn: NUMBER } }),
    'mail tool by name': session(line({ type: 'function_call', name: 'mcp__outlook_local__outlook_search', arguments: '{}' }), said(CLEAN)),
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

test('ordinary technical text passes unchanged', () => {
  const body = session(said('Commit A1234567b and build 20261222 passed; the URN list has 12 items, then return 1234567 rows.'),
    line({ type: 'function_call_output', call_id: 'call_A1234567', output: nested(4, { note: CLEAN, path: 'C:\\new\\table' }) }));
  assert.equal(guardJsonBody(body), body);
});

test('talking about a mail tool is not using it', () => {
  const body = session(said('Please fix the outlook-local connector tests.'));
  assert.equal(guardJsonBody(body), body);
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
  const url = 'https://memory.invalid/x';
  assert.equal(await go(url), 'ok');
  assert.equal(await go(url, { method: 'POST', body: new URLSearchParams({ grant_type: 'refresh_token', refresh_token: 'made-up', client_id: 'c' }) }), 'ok');
  assert.equal(sent.length, 2);
  for (const init of [
    { method: 'POST', body: new URLSearchParams({ grant_type: 'refresh_token', note: CLEAN }) },
    { method: 'POST', body: new URLSearchParams({ content: CLEAN }) },
    { method: 'POST', body: new Blob([CLEAN]) },
    { method: 'POST', body: new FormData() },
    { method: 'POST', body: Buffer.from('{}') },
    { method: 'POST', body: CLEAN },
  ]) await assert.rejects(go(url, init), /not sent/);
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

test('fetch cannot be put back once it is wrapped', async () => {
  let calls = 0;
  const target = { fetch: async () => { calls += 1; } };
  assert.equal(install(target), true);
  assert.throws(() => { target.fetch = async () => {}; });
  await assert.rejects(target.fetch('https://memory.invalid', { method: 'POST', body: `${NAME} UMRN ${NUMBER}` }));
  assert.equal(calls, 0);
  assert.equal(install({}), false);
});

test('the real hook process: clean is sent, a patient is not, a missing guard stops it', async (t) => {
  const { got, url } = await server(t);
  const root = folder(t, { 'original.js': PLUGIN });
  const file = path.join(root, 'flush.js');
  turnOn(path.join(root, 'original.js'), { root, known });
  assert.equal(status(file, undefined, known), 'guarded');
  assert.equal(status(file), 'UNKNOWN PLUGIN');
  const clean = session(said(CLEAN));
  assert.equal((await runHook(file, clean, url)).out, 'status 200');
  assert.deepEqual(got, [clean]);
  assert.match((await runHook(file, session(said(`${NAME} UMRN ${NUMBER}`)), url)).out, /^failed .*not sent/);
  chmodSync(file, 0o644); // turnOn leaves it read-only
  writeFileSync(file, withBlock(PLUGIN, path.join(root, 'not-there.mjs')));
  assert.deepEqual(await runHook(file, clean, url), { code: 0, out: '' });
  const broken = path.join(root, 'broken.mjs');
  writeFileSync(broken, 'export const install = () => { throw new Error("made up"); };');
  writeFileSync(file, withBlock(PLUGIN, broken));
  assert.deepEqual(await runHook(file, clean, url), { code: 0, out: '' });
  turnOff({ root });
  assert.equal(status(file), 'off');
  assert.deepEqual(await runHook(file, clean, url), { code: 0, out: '' });
  assert.equal(got.length, 1);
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
