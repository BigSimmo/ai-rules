#!/usr/bin/env node
// Adversarial tests for onepassword-redact.mjs and onepassword-redact-hook.mjs.
// Fixtures are synthetic: card numbers are generated at runtime (Luhn), OTP seeds are obviously fake.
import test from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  isOnePasswordTool, normalizeName, sensitiveKind, sensitiveCategory,
  redactText, redactResponse, decide, WITHHELD_TEXT, REPLACED_NOTE, MAX_RESPONSE_CHARS,
} from './onepassword-redact.mjs';
import { runHook, hookOutput, hostOf, isPostToolEvent } from './onepassword-redact-hook.mjs';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const HOOK = path.join(HERE, 'onepassword-redact-hook.mjs');

// A Luhn-valid number built at runtime so this file never contains a PAN literal.
function luhnNumber(prefix, length = 16) {
  let body = String(prefix);
  while (body.length < length - 1) body += '0';
  body = body.slice(0, length - 1);
  let sum = 0, dbl = true;
  for (let i = body.length - 1; i >= 0; i--) {
    let d = body.charCodeAt(i) - 48;
    if (dbl) { d *= 2; if (d > 9) d -= 9; }
    sum += d; dbl = !dbl;
  }
  return body + String((10 - (sum % 10)) % 10);
}
function notLuhn(length = 16) {
  const n = '9'.repeat(length);
  return n; // 16 nines is not Luhn-valid
}

const FAKE_SEED = 'AB2DEFGH23JKLMN2'; // 16 chars, base32 alphabet, obviously fake
const FAKE_OTPURI = `otpauth://totp/Example:demo@example.invalid?secret=${FAKE_SEED}`;
const PASSWORD = ['hunter2', 'is', 'a', 'pw', 'not', 'otp'].join('-'); // built at runtime; synthetic
const USERNAME = 'demo@example.invalid';

const item = (fields, extra = {}) => ({
  id: 'aaaaaaaaaaaaaaaaaaaaaaaaaa',
  title: 'Example login',
  category: 'LOGIN',
  vault: { id: '7tagrg6hpcwf2ul6laiuv74egi', name: 'Agent API Keys' },
  fields,
  ...extra,
});
const field = (id, value, extra = {}) => ({ id, label: extra.label ?? id, type: extra.type ?? 'STRING', value, ...extra });

// ---------------------------------------------------------------- tool names

test('isOnePasswordTool: real names match, look-alikes and other servers do not', () => {
  for (const ok of [
    'mcp__1password__get_item', 'mcp__onepassword__resolve', 'mcp__agentvault__run', 'mcp__agentvault__list',
    'mcp_1password_get_item', 'mcp__OnePassword__GetItem', '1password', 'onepassword_get',
    ['plugin', '1password', 'get_item'].join('-'), 'mcp__op__item_get',
  ]) assert.equal(isOnePasswordTool(ok), true, ok);

  for (const no of [
    '', null, undefined, 'Bash', 'mcp__filesystem__read', 'mcp__openai__chat', 'mcp__shop__buy',
    'mcp__copy__item', 'mcp__hope__run', 'run', 'get_item',
  ]) assert.equal(isOnePasswordTool(no), false, String(no));
});

// ---------------------------------------------------------------- name tricks

test('sensitiveKind: zero-width, look-alike letters, case and punctuation still count as OTP/card/passkey', () => {
  assert.equal(sensitiveKind('totp'), 'otp');
  assert.equal(sensitiveKind('TOTP'), 'otp');
  assert.equal(sensitiveKind('one-time password'), 'otp');
  assert.equal(sensitiveKind('t\u200botp'), 'otp');
  assert.equal(sensitiveKind('ｔｏｔｐ'), 'otp'); // fullwidth
  assert.equal(sensitiveKind('tоtp'), 'otp'); // Cyrillic о
  assert.equal(sensitiveKind('otpauth'), 'otp');
  assert.equal(sensitiveKind('2FA code'), 'otp');
  assert.equal(sensitiveKind('credit card number'), 'card');
  assert.equal(sensitiveKind('CVV'), 'card');
  assert.equal(sensitiveKind('card_number'), 'card');
  assert.equal(sensitiveKind('passkey'), 'passkey');
  assert.equal(sensitiveKind('webauthn'), 'passkey');
  assert.equal(sensitiveKind('password'), null);
  assert.equal(sensitiveKind('username'), null);
  assert.equal(sensitiveKind('url'), null);
  assert.equal(sensitiveKind('credential'), null);
  assert.equal(sensitiveKind('notes'), null);
  assert.equal(sensitiveCategory('CREDIT_CARD'), 'card');
  assert.equal(sensitiveCategory('BANK_ACCOUNT'), 'card');
  assert.equal(sensitiveCategory('PASSKEY'), 'passkey');
  assert.equal(sensitiveCategory('LOGIN'), null);
});

// ---------------------------------------------------------------- structured items

test('a login item: password, username and url stay; totp, otp and card fields go', () => {
  const pan = luhnNumber('400000', 16);
  const src = item([
    field('username', USERNAME),
    field('password', PASSWORD, { purpose: 'PASSWORD' }),
    field('url', 'https://example.invalid/login'),
    field('totp', FAKE_SEED, { type: 'OTP' }),
    field('cvv', '123', { type: 'CREDIT_CARD_VERIFICATION_NUMBER', label: 'CVV' }),
    field('cc', pan, { type: 'CREDIT_CARD_NUMBER', label: 'card number' }),
  ]);
  const { response, count } = redactResponse(src);
  assert.ok(count >= 3);
  assert.equal(response.fields[0].value, USERNAME);
  assert.equal(response.fields[1].value, PASSWORD);
  assert.equal(response.fields[2].value, 'https://example.invalid/login');
  assert.equal(response.fields[3].value, '[REDACTED:otp]');
  assert.equal(response.fields[4].value, '[REDACTED:card]');
  assert.equal(response.fields[5].value, '[REDACTED:card]');
  const dump = JSON.stringify(response);
  assert.ok(!dump.includes(FAKE_SEED));
  assert.ok(!dump.includes(pan));
  assert.ok(dump.includes(PASSWORD));
});

test('an innocuous label does not protect a field whose type is OTP or CREDIT_CARD_NUMBER', () => {
  const pan = luhnNumber('400000', 16);
  const src = item([
    field('extra', FAKE_SEED, { type: 'OTP', label: 'notes' }),
    field('extra2', pan, { type: 'CREDIT_CARD_NUMBER', label: 'reference' }),
  ]);
  const { response } = redactResponse(src);
  assert.equal(response.fields[0].value, '[REDACTED:otp]');
  assert.equal(response.fields[1].value, '[REDACTED:card]');
});

test('a CREDIT_CARD item keeps title and category, blanks values including notes', () => {
  const pan = luhnNumber('400000', 16);
  const src = item([
    field('number', pan),
    field('cvv', '999'),
  ], { title: 'Test card', category: 'CREDIT_CARD', notesPlain: `card ${pan}` });
  const { response } = redactResponse(src);
  assert.equal(response.title, 'Test card');
  assert.equal(response.category, 'CREDIT_CARD');
  assert.equal(response.fields[0].value, '[REDACTED:card]');
  assert.equal(response.notesPlain, '[REDACTED:card]');
  assert.ok(!JSON.stringify(response).includes(pan));
});

test('passkey fields and PASSKEY category items are blanked', () => {
  const src = item([
    field('passkey', 'pk-material-FAKE', { type: 'PASSKEY' }),
  ], { category: 'PASSKEY', title: 'Site passkey' });
  const { response } = redactResponse(src);
  assert.equal(response.title, 'Site passkey');
  assert.ok(JSON.stringify(response.fields).includes('[REDACTED:passkey]'));
  assert.ok(!JSON.stringify(response).includes('pk-material-FAKE'));
});

// ---------------------------------------------------------------- text / wrapping

test('otpauth URIs, including percent/base64/hex wrapping and zero-width splits, are redacted', () => {
  assert.match(redactText(`see ${FAKE_OTPURI}`).text, /\[REDACTED:otp\]/);
  assert.ok(!redactText(`see ${FAKE_OTPURI}`).text.includes(FAKE_SEED));

  const percent = encodeURIComponent(FAKE_OTPURI);
  const r1 = redactText(percent);
  assert.ok(r1.count >= 1);
  assert.ok(!r1.text.includes(FAKE_SEED));

  const b64 = Buffer.from(FAKE_OTPURI).toString('base64');
  const r2 = redactText(b64);
  assert.ok(r2.count >= 1);

  const b64url = Buffer.from(FAKE_OTPURI).toString('base64url');
  const r3 = redactText(b64url);
  assert.ok(r3.count >= 1);

  const hex = Buffer.from(FAKE_OTPURI).toString('hex');
  const r4 = redactText(hex);
  assert.ok(r4.count >= 1);

  const sneaky = `otpauth://totp/Ex`.split('').join('\u200b') + `ample:demo@example.invalid?secret=${FAKE_SEED}`;
  const r5 = redactText(sneaky);
  assert.ok(r5.count >= 1, r5.text);
  assert.ok(!r5.text.includes(FAKE_SEED));
});

test('keyword-adjacent base32 seeds and 6-digit codes are redacted; bare digits are not', () => {
  const seedHit = redactText(`totp seed: ${FAKE_SEED}`);
  assert.equal(seedHit.count, 1);
  assert.ok(!seedHit.text.includes(FAKE_SEED));

  const codeHit = redactText('otp code: 123 456');
  assert.equal(codeHit.count, 1);
  assert.ok(!codeHit.text.includes('123 456') && !codeHit.text.includes('123456'));

  const bare = redactText('the code is just 123456 with no keyword');
  assert.equal(bare.count, 0);
  assert.ok(bare.text.includes('123456'));
});

test('Luhn card numbers are redacted; a non-Luhn run of digits is kept; CVV needs a keyword', () => {
  const pan = luhnNumber('400000', 16);
  const spaced = pan.slice(0, 4) + ' ' + pan.slice(4, 8) + ' ' + pan.slice(8, 12) + ' ' + pan.slice(12);
  const dashed = pan.slice(0, 4) + '-' + pan.slice(4, 8) + '-' + pan.slice(8, 12) + '-' + pan.slice(12);
  for (const form of [pan, spaced, dashed]) {
    const r = redactText(`pay with ${form} today`);
    assert.ok(r.count >= 1, form);
    assert.ok(!r.text.includes(pan));
  }
  const dummy = notLuhn(16);
  const keep = redactText(`ref ${dummy}`);
  assert.equal(keep.count, 0);
  assert.ok(keep.text.includes(dummy));

  const cvv = redactText('cvv: 123');
  assert.equal(cvv.count, 1);
  const notCvv = redactText('room 123 is upstairs');
  assert.equal(notCvv.count, 0);
});

test('MCP text content that is a JSON string is redacted structurally, and the password stays', () => {
  const src = {
    content: [{ type: 'text', text: JSON.stringify(item([
      field('password', PASSWORD, { purpose: 'PASSWORD' }),
      field('totp', FAKE_SEED, { type: 'OTP' }),
    ])) }],
  };
  const { response } = redactResponse(src);
  const inner = JSON.parse(response.content[0].text);
  assert.equal(inner.fields[0].value, PASSWORD);
  assert.equal(inner.fields[1].value, '[REDACTED:otp]');
});

// ---------------------------------------------------------------- decide()

test('decide: non-1Password tools pass even when the body looks like a card; 1Password tools redact or withhold', () => {
  const pan = luhnNumber('400000', 16);
  assert.equal(decide({ toolName: 'mcp__filesystem__read', toolResponse: { text: pan } }).action, 'pass');
  const red = decide({ toolName: 'mcp__1password__get_item', toolResponse: item([field('totp', FAKE_SEED, { type: 'OTP' })]) });
  assert.equal(red.action, 'replace');
  assert.ok(red.kinds.includes('otp'));
  const clean = decide({ toolName: 'mcp__1password__get_item', toolResponse: item([field('password', PASSWORD)]) });
  assert.equal(clean.action, 'pass');
  const tooBig = decide({ toolName: 'mcp__agentvault__run', toolResponse: 'x'.repeat(MAX_RESPONSE_CHARS + 10) });
  assert.equal(tooBig.action, 'withhold');
});

// ---------------------------------------------------------------- hook I/O

test('hook: PreToolUse is ignored; PostToolUse on Codex blocks with the redacted body; Claude rewrites', () => {
  const body = item([field('password', PASSWORD), field('totp', FAKE_SEED, { type: 'OTP' })]);
  const pre = hookOutput({ hookEventName: 'PreToolUse', tool_name: 'mcp__1password__get_item', tool_input: {} }, ['node', HOOK, 'codex']);
  assert.equal(pre.stdout, '');

  const codex = hookOutput({ hookEventName: 'PostToolUse', tool_name: 'mcp__1password__get_item', tool_response: body }, ['node', HOOK, 'codex']);
  const cj = JSON.parse(codex.stdout);
  assert.equal(cj.decision, 'block');
  assert.ok(cj.reason.includes(REPLACED_NOTE));
  assert.ok(cj.reason.includes('[REDACTED:otp]'));
  assert.ok(cj.reason.includes(PASSWORD));
  assert.ok(!cj.reason.includes(FAKE_SEED));

  const claude = hookOutput({ hookEventName: 'PostToolUse', tool_name: 'mcp__1password__get_item', tool_response: body }, ['node', HOOK, 'claude']);
  const lj = JSON.parse(claude.stdout);
  assert.equal(lj.hookSpecificOutput.updatedMCPToolOutput.fields[1].value, '[REDACTED:otp]');
  assert.equal(lj.hookSpecificOutput.updatedMCPToolOutput.fields[0].value, PASSWORD);
});

test('hook: unreadable 1Password output is withheld; unreadable other tools are left alone', () => {
  const withheld = runHook('{not json', ['node', HOOK, 'codex']);
  const wj = JSON.parse(withheld.stdout);
  assert.equal(wj.decision, 'block');
  assert.equal(wj.reason, WITHHELD_TEXT);

  const other = hookOutput({ hookEventName: 'PostToolUse', tool_name: 'Bash', tool_response: { text: FAKE_SEED } }, ['node', HOOK, 'codex']);
  assert.equal(other.stdout, '');
});

test('hook process: stdin JSON in, redacted JSON out, no seed in stdout', async () => {
  const body = item([field('totp', FAKE_SEED, { type: 'OTP' })]);
  const payload = JSON.stringify({ hookEventName: 'PostToolUse', tool_name: 'mcp__agentvault__run', tool_response: body });
  const out = await new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [HOOK, 'codex'], { stdio: ['pipe', 'pipe', 'pipe'] });
    let stdout = '', stderr = '';
    child.stdout.setEncoding('utf8'); child.stderr.setEncoding('utf8');
    child.stdout.on('data', d => { stdout += d; });
    child.stderr.on('data', d => { stderr += d; });
    child.on('close', code => resolve({ code, stdout, stderr }));
    child.on('error', reject);
    child.stdin.end(payload);
  });
  assert.equal(out.code, 0, out.stderr);
  assert.ok(!out.stdout.includes(FAKE_SEED));
  assert.ok(!out.stderr.includes(FAKE_SEED));
  assert.match(out.stdout, /REDACTED:otp/);
});

test('hook helpers: event and host detection', () => {
  assert.equal(isPostToolEvent({ hookEventName: 'PostToolUse' }), true);
  assert.equal(isPostToolEvent({ hook_event_name: 'PostToolUse' }), true);
  assert.equal(isPostToolEvent({ hookEventName: 'PreToolUse' }), false);
  assert.equal(hostOf({}, ['node', HOOK, 'claude']), 'claude');
  assert.equal(hostOf({}, ['node', HOOK, 'codex']), 'codex');
});

// ---------------------------------------------------------------- review follow-ups (PR 182)

test('an explicitly identified login password keeps its value even when it looks like a code or a card number', () => {
  const lookalikes = ['otp-123456', luhnNumber('400000', 16), 'totp seed: ' + FAKE_SEED];
  for (const pw of lookalikes) {
    const f = { id: 'password', type: 'CONCEALED', purpose: 'PASSWORD', value: pw };
    const { response } = redactResponse(item([f, field('totp', FAKE_SEED, { type: 'OTP' })]));
    assert.equal(response.fields[0].value, pw);
    assert.equal(response.fields[1].value, '[REDACTED:otp]');
  }
});

test('a field named password but typed as OTP, or inside a card item, is still redacted', () => {
  const asOtp = redactResponse(item([{ id: 'password', type: 'OTP', value: FAKE_SEED }]));
  assert.equal(asOtp.response.fields[0].value, '[REDACTED:otp]');
  const pan = luhnNumber('400000', 16);
  const card = redactResponse(item([{ id: 'password', value: pan }], { category: 'CREDIT_CARD' }));
  assert.ok(!JSON.stringify(card.response).includes(pan));
});

test('lowercase and chunked base32 seeds after a keyword are redacted; ordinary prose is not', () => {
  for (const text of [
    'totp seed: abcdefghijklmnop',
    'totp seed: ' + FAKE_SEED.toLowerCase(),
    'authenticator key: abcd efgh ijkl mnop',
    'otp secret: abcd-efgh-ijkl-mnop',
  ]) {
    const r = redactText(text);
    assert.ok(r.count >= 1, text);
    assert.ok(!/abcd[ -]?efgh|abcdefgh|ab2defgh/i.test(r.text), text);
  }
  for (const prose of ['seed: the quick brown fox jumps', 'otp secret: keep this safe please']) {
    assert.equal(redactText(prose).count, 0, prose);
  }
  const d = decide({ toolName: 'mcp__1password__get_item', toolResponse: 'totp seed: abcdefghijklmnop' });
  assert.equal(d.action, 'replace');
});
