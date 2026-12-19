// ReDoS and no-loosening regression for the canonical patient/secret filter (patient-filter.mjs).
// 1. Timing: every adversarial family at 500k characters must finish in under 500 ms in total.
// 2. Differential: the filter must give the same verdict, reasons and masked text as the pre-fix module kept in
//    tests/regression/fixtures/patient-filter-pre-redos.mjs (a byte copy of origin/main before the fix), on every
//    existing fixture and test string plus seeded random strings. "Stricter" is counted separately and fails the run
//    unless the text is listed in JUSTIFIED_STRICTER (empty: the rewrite keeps every match identical).
// All text is made up; nothing here is a real credential. Run: node --test tests/regression/patient-filter-redos.mjs
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

delete process.env.HARDSTOPS_STRICT;
const here = rel => fileURLToPath(new URL(rel, import.meta.url));
const next = await import('../../patient-filter.mjs');
const prev = await import('./fixtures/patient-filter-pre-redos.mjs');
const spec = next.loadPatientSpec();

const JUSTIFIED_STRICTER = new Set(); // texts where the fixed module may block more than the old one (none)

// ---------------------------------------------------------------- timing
const LIMIT_MS = 500;
const SIZE = 500_000;
const FAMILIES = {
  hyphens: '-', underscores: '_', spaces: ' ', dots: '.', commas: ',', colons: ':', equals: '=', newlines: '\n',
  'letter-hyphen': 'a-', 'letter-underscore': 'a_', 'letter-dot': 'a.', 'Patient-': 'Patient-', 'Pt-': 'Pt-', 'Re-': 'Re-',
  'Patient space': 'Patient ', 'capitalised words': 'Ab Ab ', 'capitalised comma': 'Ab, ', 'ALL CAPS words': 'AB AB ',
  'ALL CAPS comma': 'AB, ', 'labelled words': 'Name: Ab ', 'label hyphen': 'Name-', 'Given name': 'Given name ',
  'digit-hyphen': '1-', digits: '12 ', 'api hyphen': 'api-', 'token hyphen': 'token-', 'secret underscore': 'secret_',
  'password words': 'password ', 'password equals': 'password=', 'name before DOB': 'Ab DOB ', 'hyphen before DOB': 'Ab-Ab DOB-',
  'URL schemes': 'a://', 'scheme hyphen': 'a-a://', 'scheme colon': 'a://a:', 'scheme dots': 'a.b:', quote: '"',
  'assign quote': 'token="', backslash: '\\', 'UMRN words': 'UMRN ', Bearer: 'Bearer ', 'sk dash': 'sk-',
  'private key header': '-----BEGIN PRIVATE KEY-----',
};
for (const [name, unit] of Object.entries(FAMILIES)) {
  test(`timing: ${name} x ${SIZE} chars under ${LIMIT_MS} ms`, () => {
    const body = unit.repeat(Math.ceil(SIZE / unit.length)).slice(0, SIZE);
    const started = performance.now();
    for (const text of [body, `${body} UMRN A1234567`]) {
      next.checkCoreContent(text);
      next.checkPatientData(text, { tier: 'read', spec });
      next.redactPatientData(text, { tier: 'paperclip_write', spec });
    }
    next.findCoreSpans(body);
    const ms = performance.now() - started;
    assert.ok(ms < LIMIT_MS, `${name}: ${ms.toFixed(0)} ms (limit ${LIMIT_MS})`);
  });
}

// ---------------------------------------------------------------- differential
const TIERS = ['read', 'store_send', 'paperclip_write'];
function verdict(mod, text, strict) {
  if (strict) process.env.HARDSTOPS_STRICT = '1'; else delete process.env.HARDSTOPS_STRICT;
  try {
    const out = { core: mod.findCoreSpans(text) };
    for (const tier of TIERS) {
      const c = mod.checkPatientData(text, { tier, spec });
      const r = mod.redactPatientData(text, { tier, spec });
      out[tier] = { blocked: c.blocked, reasons: c.reasons, text: r.text, redacted: r.redacted, rr: r.reasons };
    }
    const obj = { subject: text, nested: { body: text } };
    out.object = mod.checkObjectPatientData(obj, { tier: 'paperclip_write', spec });
    out.mask = mod.redactObjectPatientData(obj, { tier: 'paperclip_write', spec, maskCore: true });
    return out;
  } finally {
    delete process.env.HARDSTOPS_STRICT;
  }
}
const asSet = a => new Set(a ?? []);
// 'same' | 'stricter' (new blocks more than old) | 'looser' (old blocked something new lets through) | 'different'
function compare(a, b) {
  if (JSON.stringify(a) === JSON.stringify(b)) return 'same';
  let stricter = false;
  let looser = false;
  for (const tier of TIERS) {
    const [x, y] = [a[tier], b[tier]];
    if (x.blocked && !y.blocked) looser = true;
    if (!x.blocked && y.blocked) stricter = true;
    for (const reason of x.reasons) if (!asSet(y.reasons).has(reason)) looser = true;
    for (const reason of y.reasons) if (!asSet(x.reasons).has(reason)) stricter = true;
  }
  const coreSpans = r => Object.entries(r.core).flatMap(([k, v]) => v.map(s => `${k}:${s}`));
  const [ca, cb] = [new Set(coreSpans(a)), new Set(coreSpans(b))];
  for (const s of ca) if (!cb.has(s)) looser = true;
  for (const s of cb) if (!ca.has(s)) stricter = true;
  if (looser) return 'looser';
  return stricter ? 'stricter' : 'different';
}

function harvestStrings(value, out) {
  if (typeof value === 'string') out.push(value);
  else if (Array.isArray(value)) {
    if (value.length && value.every(v => typeof v === 'string') && value.length <= 8) out.push(value.join(''));
    for (const v of value) harvestStrings(v, out);
  } else if (value && typeof value === 'object') for (const v of Object.values(value)) harvestStrings(v, out);
}
function unescapeLiteral(s) {
  return s.replace(/\\(u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|.)/g, (_, e) => {
    if (e[0] === 'u' && e.length === 5) return String.fromCharCode(parseInt(e.slice(1), 16));
    if (e[0] === 'x' && e.length === 3) return String.fromCharCode(parseInt(e.slice(1), 16));
    return { n: '\n', t: '\t', r: '\r', 0: '\0' }[e] ?? e;
  });
}
function corpus() {
  const out = [];
  for (const f of ['safety-gate-cases.json', 'patient-filter-canary.json', 'patient-filter-paperclip-write.json', 'guard-canary.json', 'mail-send-guard-canary.json']) {
    harvestStrings(JSON.parse(readFileSync(here(`../../fixtures/${f}`), 'utf8')), out);
  }
  for (const c of JSON.parse(readFileSync(here('../../fixtures/safety-gate-cases.json'), 'utf8'))) {
    if (c.secret_parts) out.push(c.secret_parts.join(''));
    if (c.payload) out.push(Object.values(c.payload).join('\n'));
  }
  // String literals of the existing filter tests are made-up samples too.
  for (const f of ['test-patient-filter.mjs', 'scripts/test-supermemory-patient-filter.mjs', 'tests/regression/core-filter-parity.mjs', 'test-shared-guard-adapter.mjs', 'test-hardstops.mjs']) {
    let src;
    try { src = readFileSync(here(`../../${f}`), 'utf8'); } catch { continue; }
    for (const m of src.matchAll(/'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"/g)) out.push(unescapeLiteral(m[1] ?? m[2]));
  }
  return [...new Set(out)].filter(s => s.length >= 4 && s.length <= 4000);
}

function rng(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const labels = ['password', 'passwd', 'pwd', 'secret', 'token', 'api_key', 'api-key', 'apikey', 'access_token', 'access-key-id', 'secret_access_key', 'auth_token', 'refresh-token', 'client_secret', 'private_key', 'next_page_token', 'cursor-token', 'PASSWORD', 'Api_Key', 'Token'];
const prefixes = ['my_', 'db-', 'x1_', '1_', '1-', 'A-', 'aws_', 'prod-', 'a', 'B2_', '_', '-', 'Ab-', 'ab_cd_'];
const seps = [' ', '  ', '\n', '\t', ',', ';', '.', ':', '=', ': ', ' = ', '="', "='", '"', "'", '\\', '-', '_', '/', '(', ')', '|', '\u00a0', '[', '<', '>', '`'];
const values = ['Hunter2-Example!', 'abcdefgh12345', 'short', '"quoted secret value"', "'single quoted value'", '${PLACEHOLDER}', 'process.env.X', 'op://Vault/Item/field', 'your-password-here', '********', '<redacted>', 'x'.repeat(20), '"unterminated', 'a:b:c', 'a=b'];
const names = ['Jane', 'Citizen', 'Avery', 'Example', 'Ab', 'AB', 'CITIZEN', 'Mary-Ann', "O'Neil", 'O\u2019Neil', 'Garc\u00eda', 'smith', 'john', 'Re', 'Pt', 'Patient', 'Client', 'Name', 'Surname', 'Given', 'Mr', 'Mrs', 'Dr', 'Hospital', 'Royal', 'Perth', 'Ward'];
const ids = ['UMRN', 'MRN', 'URN', 'DOB', 'D.O.B.', 'D.O.B', 'dob', 'umrn', 'A1234567', 'a1234567', 'G7654321', '1234567', '123456', 'UMRN: A1234567', 'MRN 1234567', 'date of birth', '01/02/1990'];
const labelWords = ['Patient:', 'Pt:', 'Name:', 'name:', 'Patient name:', 'Surname:', 'Given name:', 'Re:', 'Fwd:', 'From:', 'To:', 'Dear', 'patient -', 'RE,'];
const urls = ['http://', 'https://u:p@h', 'ftp://', 'a://', 'x-y://', 'db://user:pa55word@', 'ht+tp://', '1://', '_a://', '://', '://a:b@', 'x.y.z://u:s3cret!@', 'mongodb://root:hunter2@host', '@', '@'];
const misc = ['Bearer ', 'sk-', 'ghp_', 'eyJ', '-----BEGIN PRIVATE KEY-----', '-----END PRIVATE KEY-----', 'TFN 123 456 782', 'Medicare 2950 12345 1', 'Passport PA1234567', 'BSB 062-000', 'account no 12345678', 'IBAN GB82 WEST 1234 5698 7654 32', '4111 1111 1111 1111', '--password ', '--token=', 'Q7xT2mVb9KdL4sNw8RcY1pZf6HjE3uAo5GiX'];
const pools = [labels, labels, prefixes, prefixes, seps, seps, seps, values, names, names, names, ids, ids, labelWords, urls, misc];
function randomText(r) {
  const n = 1 + Math.floor(r() * 24);
  let s = '';
  for (let i = 0; i < n; i += 1) {
    const pool = pools[Math.floor(r() * pools.length)];
    s += pool[Math.floor(r() * pool.length)];
    if (r() < 0.45) s += ' ';
  }
  return s;
}

test('differential: new filter equals the pre-fix filter on fixtures, test strings and 5,000 seeded random strings', () => {
  const r = rng(20261219);
  const texts = corpus();
  const fixtureCount = texts.length;
  for (let i = 0; i < 5000; i += 1) texts.push(randomText(r));
  const counts = { same: 0, stricter: 0, looser: 0, different: 0 };
  const bad = [];
  for (const [i, text] of texts.entries()) {
    for (const strict of [false, true]) {
      const kind = compare(verdict(next, text, strict), verdict(prev, text, strict));
      counts[kind] += 1;
      if (kind !== 'same' && !(kind === 'stricter' && JUSTIFIED_STRICTER.has(text))) {
        if (bad.length < 5) bad.push(`${kind} #${i}${strict ? ' (strict)' : ''}: ${JSON.stringify(text)}`);
      }
    }
  }
  console.log(`differential: ${fixtureCount} corpus strings + 5000 random, 2 modes each -> ${JSON.stringify(counts)}`);
  assert.deepEqual(bad, [], `filter output changed:\n${bad.join('\n')}`);
  assert.equal(counts.looser, 0);
  assert.ok(fixtureCount >= 100, `corpus too small (${fixtureCount})`);
});

// Cases written to hit each rewritten matcher's boundaries; expectations come from the pre-fix module, not by hand.
const EDGE_CASES = [
  'x_password=Hunter2Example1', '1_password=Hunter2Example1', '1-password=Hunter2Example1', 'a-b-password: Hunter2Example1',
  'a_1_password=Hunter2Example1', 'my_api_key = "Hunter2 Example1"', 'db-secret_access_key=abcdefghijk', 'access_token=abcdefghijk',
  'x-access-token="abcdefghij"y_token=abcdefghijk', 'password=a_password=abcdefghij', 'password="unterminated Hunter2Example1',
  'next_page_token=abcdefghijk', 'ab_cd_PASSWORD :abcdefghij', "Ab_token='abcdefghijk'", '_token=abcdefghijk', '-token=abcdefghijk',
  '\u00e9-token=abcdefghijk', '\u00e9a_token=abcdefghijk', '9a-token=abcdefghijk', 'a-9-token=abcdefghijk', 'x\u00a0token=abcdefghijk',
  'a-http://u:pa55word@host', '1http://u:pa55word@host', '_http://u:pa55word@host', 'x-http://u:pa55word@host', 'http://u:pa55word@host',
  'ab.cd+ef://user:s3cret!@host', 'a://a://u:pass@h', 'http://u:@host', 'http://u:p', '\u00e9://u:pa55@h', '1.a://u:pa55@h',
  'Jane DOB 01/02/1990 UMRN A1234567', 'Jane, DOB UMRN A1234567', 'Mary-Ann DOB UMRN A1234567', "O'Neil (DOB) UMRN A1234567",
  'x-Jane DOB A1234567', '1-Jane DOB A1234567', '_Jane DOB A1234567', 'a-Jane DOB A1234567', 'UMRN DOB A1234567', 'DOB-Jane DOB A1234567',
  'Jane D.O.B. A1234567', 'Jane D.O.B A1234567', 'Jane DOBS A1234567', 'Jane DOB-Ann Ann DOB A1234567', 'J DOB A1234567', 'Jo\u00a0DOB A1234567',
  'Jane ( DOB A1234567', 'Jane  ,  dob A1234567',
  '-----BEGIN PRIVATE KEY-----', '-----BEGIN RSA PRIVATE KEY-----\nabc\n-----END RSA PRIVATE KEY-----',
  '-----BEGIN PRIVATE KEY----- x -----BEGIN PRIVATE KEY----- y -----END PRIVATE KEY----- z', '-----END PRIVATE KEY----- -----BEGIN PRIVATE KEY-----',
  '-----BEGIN PRIVATE KEY-----a-----END PRIVATE KEY-----b-----BEGIN EC PRIVATE KEY-----c', '-----BEGIN PRIVATE KEY---------END PRIVATE KEY-----',
];
test('differential: edge cases for the rewritten matchers', () => {
  const bad = [];
  for (const text of EDGE_CASES) {
    for (const strict of [false, true]) {
      const kind = compare(verdict(next, text, strict), verdict(prev, text, strict));
      if (kind !== 'same') bad.push(`${kind}: ${JSON.stringify(text)}`);
    }
  }
  assert.deepEqual(bad, []);
});
