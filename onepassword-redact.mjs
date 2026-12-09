// Post-tool redaction for 1Password and agentvault MCP results.
//
// Purpose: one-time-password (TOTP/OTP) seeds and codes, card fields, bank fields and passkey material must never
// come back from a 1Password read, even when the item sits in a non-Personal vault (vault-rule v2.3.0: those stay
// Josh's). The PreToolUse guard cannot see responses, so this module inspects `tool_response` after the call.
//
// Pure functions, no I/O. The hook entry point is onepassword-redact-hook.mjs. Input is data only: nothing in a
// response is evaluated. Passwords, usernames and URLs are NOT touched, so permitted username/password sign-ins
// keep working.
//
// Limits (documented in HOOKS.md): it redacts what it can recognise (named fields, category, otpauth URIs including
// percent/base64/hex wrapping, keyword-adjacent base32 seeds and codes, Luhn-valid card numbers, CVV after a keyword).
// A seed or card number written in free text with no keyword, or split by words, can still pass. The structural fix
// stays upstream: a server that never returns those fields.

export const MAX_RESPONSE_CHARS = 2_000_000;
const MAX_DEPTH = 40;

// Any tool whose name mentions 1Password or agentvault, in any host's naming scheme (mcp__server__tool, mcp_server_tool,
// plugin-prefixed names), plus a server literally named "op".
export function isOnePasswordTool(toolName) {
  if (typeof toolName !== 'string' || !toolName) return false;
  const n = normalizeName(toolName);
  if (/1password|onepassword|agentvault/.test(n.replace(/[^a-z0-9]/g, ''))) return true;
  const m = /^mcp_{1,2}([a-z0-9_-]+?)__/.exec(n);
  return Boolean(m && m[1].split(/[_-]+/).includes('op'));
}

// ---------------------------------------------------------------- normalising names

const CONFUSABLES = new Map(Object.entries({
  '\u0430': 'a', '\u0435': 'e', '\u043e': 'o', '\u0440': 'p', '\u0441': 'c', '\u0445': 'x', '\u0456': 'i', '\u0443': 'y', '\u043a': 'k',
  '\u0442': 't', '\u0455': 's', '\u0501': 'd', '\u03bf': 'o', '\u03c1': 'p', '\u03b1': 'a', '\u03b5': 'e', '\u03c4': 't', '\u03b9': 'i',
}));
// Strip format characters (zero-width, bidi), fold width and compatibility forms, map common look-alike letters.
export function normalizeName(s) {
  let t = String(s).normalize('NFKC').replace(/[\p{Cf}\p{Mn}]/gu, '');
  t = Array.from(t, ch => CONFUSABLES.get(ch) ?? ch).join('');
  return t.toLowerCase();
}
function tokensOf(s) {
  const spaced = String(s).normalize('NFKC').replace(/[\p{Cf}\p{Mn}]/gu, '').replace(/([a-z])([A-Z])/g, '$1 $2');
  return normalizeName(spaced).split(/[^a-z0-9]+/).filter(Boolean);
}

const OTP_TOKENS = new Set(['totp', 'otp', 'hotp', '2fa', 'mfa', 'otpauth', 'seed', 'authenticator', 'authenticators']);
const CARD_TOKENS = new Set(['cvv', 'cvv2', 'cvc', 'cvc2', 'csc', 'ccnum', 'ccv', 'pin', 'iban', 'expiry', 'expiration', 'expires', 'expire', 'cardholder']);
const PASSKEY_TOKENS = new Set(['passkey', 'passkeys', 'webauthn', 'fido', 'fido2']);
const OTP_COMPACT = /(?:totp|otpauth|onetimepass|onetimecode|onetimepin|twofactor|twostep|multifactor|authenticatorapp|authenticatorkey|authenticatorsecret|mfasecret|mfaseed|otpseed|otpsecret|2fa|2factor)/;
const CARD_COMPACT = /(?:cardnumber|cardno|ccnumber|ccnum|creditcard|debitcard|securitycode|cardverification|verificationnumber|verificationvalue|validthru|validfrom|expirydate|expirationdate|expirymonth|expiryyear|routingnumber|accountnumber|banknumber|sortcode|cardpin|cardholder)/;
const PASSKEY_COMPACT = /(?:passkey|webauthn|fido2|privatekey|credentialid)/;

// 'otp'|'card'|'passkey'|null for a field name, label, type, purpose or key.
export function sensitiveKind(name) {
  if (typeof name !== 'string' || !name) return null;
  const toks = tokensOf(name);
  const compact = toks.join('');
  if (toks.some(t => OTP_TOKENS.has(t)) || OTP_COMPACT.test(compact)) return 'otp';
  if (toks.some(t => PASSKEY_TOKENS.has(t)) || PASSKEY_COMPACT.test(compact)) return 'passkey';
  if (toks.some(t => CARD_TOKENS.has(t)) || CARD_COMPACT.test(compact)) return 'card';
  // 1Password field types
  if (/^(?:creditcardnumber|creditcardtype|monthyear|ccnumber)$/.test(compact)) return 'card';
  return null;
}
const SENSITIVE_CATEGORY_RE = /(?:creditcard|debitcard|paymentcard|bankaccount|bankcard|passkey)/;
export function sensitiveCategory(name) {
  if (typeof name !== 'string') return null;
  const compact = tokensOf(name).join('');
  if (SENSITIVE_CATEGORY_RE.test(compact)) return /passkey/.test(compact) ? 'passkey' : 'card';
  return null;
}

// ---------------------------------------------------------------- text redaction

const mark = kind => `[REDACTED:${kind}]`;
const OTPAUTH_RE = /otpauth(?:-migration)?:(?:\/\/|%2f%2f|\\\/\\\/)[^\s"'<>\\]*/gi;
const KEYWORD_SEED_RE = /((?:totp|hotp|otp|2fa|mfa|2[\s_-]*step|two[\s_-]*step|two[\s_-]*factor|authenticator|one[\s_-]*time|seed|secret[\s_-]*key)(?:[\s_-]*verification)?(?:[\s_-]*(?:code|seed|secret|key|value|token|uri))?[^A-Za-z0-9\n]{0,14})((?:[A-Za-z2-7]{2,8}[\s-]?){3,}[A-Za-z2-7]*=*)/gi;
const KEYWORD_CODE_RE = /((?:totp|hotp|otp|2fa|mfa|2[\s_-]*step|two[\s_-]*step|two[\s_-]*factor|one[\s_-]*time(?:[\s_-]*(?:password|code|pin|passcode))?|verification[\s_-]*code|authenticator[\s_-]*code|passcode|security[\s_-]*code)(?:[\s_-]*verification)?(?:[\s_-]*(?:code|seed|secret|key|value|pin|passcode|token))?[^A-Za-z0-9\n]{0,14})(\d{3}[\s-]?\d{3,5})(?!\d)/gi;
const KEYWORD_CVV_RE = /((?:cvv2?|cvc2?|csc|ccv|card[\s_-]*verification(?:[\s_-]*(?:value|code))?|verification[\s_-]*(?:number|value))[^A-Za-z0-9\n]{0,14})(\d{3,4})(?!\d)/gi;
const CARD_RUN_RE = /(?<!\d)(?:\d[ \-.\u00a0]?){12,18}\d(?!\d)/g;

function luhn(digits) {
  let sum = 0, dbl = false;
  for (let i = digits.length - 1; i >= 0; i--) {
    let d = digits.charCodeAt(i) - 48;
    if (dbl) { d *= 2; if (d > 9) d -= 9; }
    sum += d; dbl = !dbl;
  }
  return sum % 10 === 0;
}
// A keyword-adjacent Base32 seed. Case does not matter for an unbroken token or for evenly chunked groups (the way
// authenticator apps show a seed). Loose mixed-case words with spaces need a digit, so ordinary prose is left alone.
const isSeedLike = s => {
  const t = s.replace(/[\s=-]/g, '');
  if (t.length < 16 || !/^[A-Za-z2-7]+$/.test(t)) return false;
  if (/^[A-Z2-7]+$/.test(t) || /[2-7]/.test(t)) return true;
  const parts = s.replace(/=+$/, '').trim().split(/[\s-]+/).filter(Boolean);
  if (parts.length === 1) return true;
  const size = parts[0].length;
  return parts.length >= 4 && size >= 4 && parts.slice(0, -1).every(p => p.length === size) && parts[parts.length - 1].length <= size;
};

function decodeCandidates(str) {
  const out = [];
  if (/%[0-9a-f]{2}/i.test(str)) { try { out.push(decodeURIComponent(str)); } catch { /* not valid percent-encoding */ } }
  for (const m of str.matchAll(/[A-Za-z0-9+/_-]{24,}={0,2}/g)) {
    try { out.push(Buffer.from(m[0].replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString('utf8')); } catch { /* ignore */ }
  }
  for (const m of str.matchAll(/(?<![0-9a-f])(?:[0-9a-f]{2}){12,}(?![0-9a-f])/gi)) {
    try { out.push(Buffer.from(m[0], 'hex').toString('utf8')); } catch { /* ignore */ }
  }
  return out;
}

// Returns { text, count, kinds } with every recognised OTP/card/passkey item in `str` replaced.
export function redactText(str) {
  if (typeof str !== 'string' || !str) return { text: str, count: 0, kinds: [] };
  const kinds = new Set();
  let count = 0;
  const hit = k => { count += 1; kinds.add(k); };
  // Detect on a cleaned copy (zero-width characters removed, full-width forms folded) so tricks cannot split a pattern.
  const clean = str.normalize('NFKC').replace(/[\p{Cf}]/gu, '');
  let t = clean;
  t = t.replace(OTPAUTH_RE, () => { hit('otp'); return mark('otp'); });
  t = t.replace(KEYWORD_SEED_RE, (m, lead, seed) => (isSeedLike(seed) ? (hit('otp'), lead + mark('otp')) : m));
  t = t.replace(KEYWORD_CODE_RE, (m, lead) => { hit('otp'); return lead + mark('otp'); });
  t = t.replace(KEYWORD_CVV_RE, (m, lead) => { hit('card'); return lead + mark('card'); });
  t = t.replace(CARD_RUN_RE, run => {
    const digits = run.replace(/\D/g, '');
    if (digits.length >= 13 && digits.length <= 19 && luhn(digits)) { hit('card'); return mark('card'); }
    return run;
  });
  // Wrapped forms: percent-encoded, base64/base64url or hex strings that decode to something we would have redacted.
  for (const dec of decodeCandidates(t)) {
    if (/otpauth(?:-migration)?:/i.test(dec)) {
      hit('otp');
      return { text: mark('otp'), count, kinds: [...kinds] };
    }
  }
  const changed = t !== clean;
  return { text: changed ? t : str, count, kinds: [...kinds] };
}

// ---------------------------------------------------------------- structured redaction

const DESCRIPTOR_KEYS = new Set(['id', 'label', 'name', 'title', 'type', 'fieldtype', 'field_type', 'kind', 'purpose', 'reference', 'section', 'category', 'categoryname', 'vault']);
const ITEM_SAFE_KEYS = new Set([...DESCRIPTOR_KEYS, 'version', 'created_at', 'updated_at', 'createdat', 'updatedat', 'tags', 'state', 'favorite', 'last_edited_by', 'lasteditedby', 'itemid', 'item_id']);
const DESCRIPTOR_SOURCES = ['id', 'label', 'name', 'title', 'type', 'fieldtype', 'field_type', 'kind', 'purpose', 'key'];
const SENSITIVE_VALUE_KEYS = ['value', 'totp', 'otp', 'secret', 'seed', 'uri', 'data', 'text', 'code', 'number', 'content', 'password'];

class Stats {
  constructor() { this.count = 0; this.kinds = new Set(); }
  hit(kind, n = 1) { this.count += n; this.kinds.add(kind); }
}

function lowerKeys(obj) { return Object.keys(obj).map(k => [k, normalizeName(k)]); }

function descriptorKind(obj) {
  for (const [k, lk] of lowerKeys(obj)) {
    if (!DESCRIPTOR_SOURCES.includes(lk)) continue;
    const v = obj[k];
    if (typeof v === 'string') { const kind = sensitiveKind(v); if (kind) return kind; }
  }
  return null;
}
function categoryKind(obj) {
  for (const [k, lk] of lowerKeys(obj)) {
    if (!['category', 'categoryname', 'templateuuid', 'item_type', 'itemtype', 'type'].includes(lk)) continue;
    if (typeof obj[k] === 'string') { const kind = sensitiveCategory(obj[k]); if (kind) return kind; }
  }
  return null;
}

// Replace every leaf under `node` (except descriptor-safe keys when `keep` is given) with a marker.
function blank(node, kind, st, keep, depth = 0) {
  if (depth > MAX_DEPTH) { st.hit(kind); return mark(kind); }
  if (node === null || node === undefined) return node;
  if (Array.isArray(node)) return node.map(n => blank(n, kind, st, keep, depth + 1));
  if (typeof node === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(node)) {
      if (keep && keep.has(normalizeName(k)) && (typeof v === 'string' || typeof v === 'number' || typeof v === 'boolean' || v === null)) {
        out[k] = typeof v === 'string' ? redactText(v).text : v;
      } else if (keep && keep.has(normalizeName(k)) && typeof v === 'object') out[k] = walk(v, st, depth + 1);
      else out[k] = blank(v, kind, st, keep, depth + 1);
    }
    return out;
  }
  if (node === '' || node === false) return node;
  st.hit(kind);
  return mark(kind);
}

// True for a field object whose id, label, name or purpose is exactly "password" (and which is not typed as OTP/card/passkey).
function isLoginPasswordField(obj) {
  if (!lowerKeys(obj).some(([, lk]) => lk === 'value')) return false;
  return lowerKeys(obj).some(([k, lk]) => ['id', 'label', 'name', 'purpose'].includes(lk) && typeof obj[k] === 'string' && normalizeName(obj[k]).trim() === 'password');
}

function walk(node, st, depth = 0) {
  if (depth > MAX_DEPTH) { st.hit('otp'); return mark('otp'); }
  if (node === null || node === undefined) return node;
  if (Array.isArray(node)) return node.map(n => walk(n, st, depth + 1));
  if (typeof node === 'string') return walkString(node, st, depth);
  if (typeof node === 'number') {
    const digits = String(Math.trunc(Math.abs(node)));
    if (Number.isInteger(node) && digits.length >= 13 && digits.length <= 19 && luhn(digits)) { st.hit('card'); return mark('card'); }
    return node;
  }
  if (typeof node !== 'object') return node;
  // An item in a sensitive category (card, bank, passkey): everything except identifying metadata goes.
  const cat = categoryKind(node);
  if (cat && (Object.keys(node).some(k => ['fields', 'sections', 'notesplain', 'notes', 'value'].includes(normalizeName(k))))) {
    return blank(node, cat, st, ITEM_SAFE_KEYS);
  }
  // A field object whose id, label, type or purpose names an OTP, card or passkey field.
  const dk = descriptorKind(node);
  if (dk && lowerKeys(node).some(([, lk]) => SENSITIVE_VALUE_KEYS.includes(lk))) return blank(node, dk, st, DESCRIPTOR_KEYS);
  // A field that explicitly identifies itself as the login password keeps its value exactly: a password can contain
  // text that looks like a code or a card number, and permitted username/password sign-ins must keep working.
  if (!dk && isLoginPasswordField(node)) {
    const kept = {};
    for (const [k, v] of Object.entries(node)) {
      if (['value', 'password'].includes(normalizeName(k)) && typeof v === 'string') {
        const cleanVal = v.normalize('NFKC').replace(/[\p{Cf}]/gu, '');
        OTPAUTH_RE.lastIndex = 0;
        if (OTPAUTH_RE.test(cleanVal)) {
          OTPAUTH_RE.lastIndex = 0;
          st.hit('otp');
          kept[k] = cleanVal.replace(OTPAUTH_RE, () => mark('otp'));
        } else if (decodeCandidates(cleanVal).some(dec => /otpauth(?:-migration)?:/i.test(dec))) {
          st.hit('otp');
          kept[k] = mark('otp');
        } else {
          kept[k] = v;
        }
      } else {
        const kk = sensitiveKind(k);
        kept[k] = kk && !DESCRIPTOR_KEYS.has(normalizeName(k)) ? blank(v, kk, st, null) : walk(v, st, depth + 1);
      }
    }
    return kept;
  }
  const out = {};
  for (const [k, v] of Object.entries(node)) {
    const kk = sensitiveKind(k);
    const lk = normalizeName(k);
    if (kk && !DESCRIPTOR_KEYS.has(lk)) out[k] = blank(v, kk, st, null);
    else out[k] = walk(v, st, depth + 1);
  }
  return out;
}

function walkString(s, st, depth) {
  // Text that is itself JSON (MCP text content usually is) gets the structural pass.
  const trimmed = s.trim();
  if (depth < 6 && trimmed.length > 1 && (trimmed[0] === '{' || trimmed[0] === '[')) {
    try {
      const parsed = JSON.parse(trimmed);
      const before = st.count;
      const red = walk(parsed, st, depth + 1);
      if (st.count !== before) return JSON.stringify(red, null, 2);
      return s;
    } catch { /* plain text: fall through */ }
  }
  const r = redactText(s);
  if (r.count) { for (const k of r.kinds) st.hit(k, 1); return r.text; }
  return s;
}

// Redact an MCP call result (or any JSON value). Returns { response, count, kinds }.
export function redactResponse(response) {
  const st = new Stats();
  const raw = typeof response === 'string' ? response : JSON.stringify(response ?? null);
  if (raw.length > MAX_RESPONSE_CHARS) throw new Error('response too large to inspect');
  const out = walk(response, st, 0);
  return { response: out, count: st.count, kinds: [...st.kinds] };
}

// The decision a hook acts on. Fails closed for 1Password tools: if the result cannot be inspected, it is withheld.
export function decide({ toolName, toolResponse }) {
  if (!isOnePasswordTool(toolName)) return { action: 'pass' };
  try {
    const r = redactResponse(toolResponse);
    if (!r.count) return { action: 'pass' };
    return { action: 'replace', response: r.response, count: r.count, kinds: r.kinds };
  } catch {
    return { action: 'withhold' };
  }
}

export const WITHHELD_TEXT = '[1Password output withheld: the redaction hook could not inspect it. No value was shown. Ask Josh if you need this item.]';
export const REPLACED_NOTE = 'Redacted by the 1Password output hook: one-time-password, card, bank and passkey material is never returned. Usernames, passwords and URLs are unchanged.';
