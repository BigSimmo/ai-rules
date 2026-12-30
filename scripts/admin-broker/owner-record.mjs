// Signed owner approval record (v2) verifier for the admin broker (JOSA-1142, plan F2).
// A line-for-line JS port of approval_record.verify() in this repo (record format, canonical JSON, refusal order and
// codes), copied from the reviewed adapter port pc/adapters/owner-approval.mjs in BigSimmo/agent-estate. Ed25519
// public keys come only from a file named by OWNER_APPROVAL_PUBKEYS_PATH ({key_id: base64 raw 32-byte public key});
// no key is ever stored in this repository. Test vectors: scripts/admin-broker/fixtures/ (made by approval_record.py).
import { createHash, createPublicKey, verify as verifySignature } from "node:crypto";
import { dirname, join } from "node:path";
import { readFileSync } from "node:fs";

const V2_VERSION = 1;
const V2_AGENTS = new Set(["hermes-local", "hermes-cloud", "openclaw-local", "openclaw-cloud", "codex", "claude-cli",
  "dot", "grok-bot", "antigravity"]);
const V2_MAX_TTL_MS = 24 * 60 * 60 * 1000;
const V2_SKEW_MS = 5 * 60 * 1000;
// Same patterns as approval_record.py (re.I). The owner-only switches are never relayable.
const V2_ESTOP_RE = /\b(release|clear|lift)\b.{0,20}\bestop\b|\bestop\b.{0,20}\b(release|clear|lift)\b/i;
// Owner-only switches: matched on normalised text (v2Norm: NFKC then NFKD, casefold, format/zero-width chars and combining marks (Mn, Me) dropped, every
// non-alphanumeric run collapsed to one space). Any "resume"/"unpause" is refused for relay. Identifiers (targets,
// steps) are also checked with separators removed (OWNER_ONLY_FUSED), so estop_release / EStopRelease cannot hide.
const V2_OWNER_ONLY_RE =
  /\be ?stops?\b|\bemergency ?stops?\b|\bkill ?switch|\bstop all agents\b|\bagents? ?paus|\bun ?paus|\bresum(e|es|ed|ing)\b|\bre ?enabl|\bunfreez|\breactivat|\bturn \w+(?: \w+)? back on\b|\bpaused? agents?\b|\b(clear|lift|end|remove|release|cancel|drop)\b(?: \w+){0,4} paus/;
const OWNER_ONLY_FUSED = ["estop", "emergencystop", "killswitch", "stopallagents", "agentpause", "agentspause", "unpause", "resume",
  "reenabl", "unfreez", "reactivat", "pausedagent"];
const CARD_YES_RE = /^(yes|yep|yeah|y|ok|okay|approve|approved|go|go ahead|do it|proceed|confirm|confirmed|sure|please do)\b/;
const CARD_NO_RE = /\b(no|not|dont|don t|never|stop|wait|hold|cancel|decline|reject|later|maybe|undo)\b/;
const V2_HARD_LINES = new Set(["clinical-signoff", "wa-health-send", "patient-data", "secrets", "new-spend", "unrecoverable-delete"]);
const V2_CARD_ID_RE = /^[\w.:-]{3,128}$/;
const ED25519_SPKI_PREFIX = Buffer.from("302a300506032b6570032100", "hex");
const hasOwn = (o, k) => Object.prototype.hasOwnProperty.call(o, k);
const truthy = v => !(v === undefined || v === null || v === false || v === 0 || v === "" ||
  (Array.isArray(v) && !v.length) || (v && typeof v === "object" && !Array.isArray(v) && !Object.keys(v).length));

// Python str(x or ""): falsy values (None, 0, "", [], {}) become "".
const pyStr = x => (truthy(x) ? String(x) : "");
// Python str.casefold() beyond toLowerCase() for characters that fold to something with ASCII letters.
const CASEFOLD_EXTRA = { "\u00df": "ss", "\u1e9e": "ss", "\u01f0": "j\u030c", "\u1e96": "h\u0331", "\u1e97": "t\u0308",
  "\u1e98": "w\u030a", "\u1e99": "y\u030a", "\u1e9a": "a\u02be" };
// Mirror of approval_record._norm. Limits: NFKC/Cf tables come from Node's Unicode version, not Python's.
export function v2Norm(text) {
  let t = pyStr(text).normalize("NFKC").normalize("NFKD").toLowerCase().replace(/[\u00df\u1e9e\u01f0\u1e96-\u1e9a]/g, c => CASEFOLD_EXTRA[c]);
  t = t.replace(/[\p{Cf}\p{Mn}\p{Me}]/gu, "");  // Python: categories Cf, Mn, Me (not Mc), after NFKC, NFKD, casefold
  return t.replace(/[^0-9a-z]+/g, " ").trim().split(" ").filter(Boolean).join(" ");
}
// Mirror of approval_record.owner_only(*texts, idents=()).
export function ownerOnlyV2(texts = [], idents = []) {
  if ([...texts, ...idents].some(t => V2_OWNER_ONLY_RE.test(v2Norm(t)))) return true;
  return idents.some(i => { const n = v2Norm(i).replace(/ /g, ""); return OWNER_ONLY_FUSED.some(f => n.includes(f)); });
}
// json.dumps(x, ensure_ascii=False) (default separators ", " and ": ").
function pyDumps(v) {
  if (Array.isArray(v)) return `[${v.map(pyDumps).join(", ")}]`;
  if (v && typeof v === "object") return `{${Object.keys(v).map(k => `${JSON.stringify(k)}: ${pyDumps(v[k])}`).join(", ")}}`;
  return v === undefined ? "null" : JSON.stringify(v);
}

class V2Refused extends Error {
  constructor(code, detail = "") { super(detail ? `${code}: ${detail}` : code); this.code = code; }
}

const cmpCodePoints = (a, b) => {
  const x = Array.from(a, c => c.codePointAt(0)), y = Array.from(b, c => c.codePointAt(0));
  for (let i = 0; i < Math.min(x.length, y.length); i++) if (x[i] !== y[i]) return x[i] - y[i];
  return x.length - y.length;
};
function sortedJson(v) {
  if (Array.isArray(v)) return `[${v.map(sortedJson).join(",")}]`;
  if (v && typeof v === "object") {
    return `{${Object.keys(v).sort(cmpCodePoints).map(k => `${JSON.stringify(k)}:${sortedJson(v[k])}`).join(",")}}`;
  }
  return JSON.stringify(v);
}
// json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), body = rec minus sig.
export function canonicalV2(rec) {
  // Null prototype so an own top-level "__proto__" key is kept (Python keeps it, so an unsigned extra field must fail).
  const body = Object.create(null);
  for (const k of Object.keys(rec)) if (k !== "sig") body[k] = rec[k];
  return Buffer.from(sortedJson(body), "utf8");
}

// Only a separately provisioned pin beside the broker's own trust file may
// verify an admin passkey. A mail passkey cannot be used here.
const PASSKEY_ID = "passkey-admin-v1";
function unb64url(value) {
  const raw = Buffer.from(value, "base64url");
  if (!raw.length || raw.toString("base64url") !== value) throw new Error("invalid encoding");
  return raw;
}
function passkeyOK(rec, request, { pin, releases }, now) {
  const said = v2Time(rec.said_at, "said_at"), expires = v2Time(rec.expires_at, "expires_at");
  if (pin.purpose !== "admin" || !/^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(pin.rp) ||
      request.hard_line || request.step !== "admin-run" || !/^admin-request:[a-f0-9]{8}:[a-f0-9]{64}$/.test(request.target) ||
      rec.kind !== "typed" || rec.risk !== "hard_line" || rec.words !== "run" || rec.question !== request.question ||
      rec.scope.steps.length !== 1 || rec.scope.targets.length !== 1 ||
      typeof rec.id !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(rec.id) || rec.msg_ref !== "phone:" + rec.id ||
      !/^[a-f0-9]{64}$/.test(rec.preview_sha256) || !(said <= now && now < expires && expires <= said + 120000) ||
      typeof rec.sig !== "string" || rec.sig.length > 10924) return false;
  const envelope = Buffer.from(rec.sig, "base64");
  if (envelope.toString("base64") !== rec.sig || envelope.length > 8192) return false;
  // The protected intake releases only the reserved, rechecked decision.
  const expected = createHash("sha256").update(canonicalV2(rec)).update("\0").update(envelope).digest();
  if (!readFileSync(join(releases, rec.id)).equals(expected)) return false;
  const utf8 = new TextDecoder("utf-8", { fatal: true });
  const proof = JSON.parse(utf8.decode(envelope));
  const raw = unb64url(proof.client), client = JSON.parse(utf8.decode(raw)), auth = unb64url(proof.auth);
  const challenge = createHash("sha256").update("pc-passkey-v1\0").update(canonicalV2(rec)).digest("base64url");
  if (!unb64url(pin.id).length || proof.id !== pin.id || client.type !== "webauthn.get" ||
      client.challenge !== challenge || client.origin !== "https://" + pin.rp ||
      (hasOwn(client, "crossOrigin") && client.crossOrigin !== false) || hasOwn(client, "topOrigin") ||
      auth.length !== 37 || !auth.subarray(0, 32).equals(createHash("sha256").update(pin.rp).digest()) ||
      ![5, 13, 29].includes(auth[32])) return false;
  const key = createPublicKey({ format: "der", type: "spki", key: unb64url(pin.spki) });
  return key.asymmetricKeyType === "ec" && key.asymmetricKeyDetails.namedCurve === "prime256v1" &&
    verifySignature("sha256", Buffer.concat([auth, createHash("sha256").update(raw).digest()]), key, unb64url(proof.signature));
}

// Missing/unreadable base trust file disables all approvals, including passkeys.
export function loadOwnerPublicKeys({ path: keyPath, env = process.env } = {}) {
  const keys = new Map();
  const file = keyPath || env.OWNER_APPROVAL_PUBKEYS_PATH;
  if (!file) return keys;
  let obj;
  try { obj = JSON.parse(readFileSync(file, "utf8")); } catch { return keys; }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return keys;
  try {
    const pin = JSON.parse(readFileSync(join(dirname(file), PASSKEY_ID + ".json"), "utf8"));
    if (pin?.purpose === "admin") keys.set(PASSKEY_ID, { pin, releases: join(dirname(file), "passkey-admin-releases") });
  } catch { /* No pin means no passkey approvals. */ }
  for (const [id, b64] of Object.entries(obj)) {
    if (id === PASSKEY_ID) continue;
    try {
      const raw = Buffer.from(String(b64), "base64");
      if (raw.length !== 32) continue;
      keys.set(id, createPublicKey({ key: Buffer.concat([ED25519_SPKI_PREFIX, raw]), format: "der", type: "spki" }));
    } catch { /* skip bad key */ }
  }
  return keys;
}

export function v2Time(value, what) {
  const s = String(value ?? "").trim().replace(" ", "T");
  if (!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})$/.test(s)) {
    throw new V2Refused("bad-time", /(Z|[+-]\d{2}:?\d{2})$/.test(s) ? what : `${what} has no timezone`);
  }
  const t = Date.parse(s.replace(/([+-]\d{2})(\d{2})$/, "$1:$2"));
  if (!Number.isFinite(t)) throw new V2Refused("bad-time", what);
  return t;
}

function v2Shape(rec) {
  if (!rec || typeof rec !== "object" || Array.isArray(rec) || rec.v !== V2_VERSION) throw new V2Refused("bad-version");
  if (!(truthy(rec.claude_msg_id) || truthy(rec.msg_ref))) throw new V2Refused("missing-field", "claude_msg_id|msg_ref");
  for (const f of ["id", "kind", "said_at", "expires_at", "scope", "risk", "key_id", "sig"]) {
    if (!truthy(rec[f])) throw new V2Refused("missing-field", f);
  }
  const sc = rec.scope;
  if (!(sc && typeof sc === "object" && Array.isArray(sc.targets) && Array.isArray(sc.steps) && sc.targets.length && sc.steps.length)) {
    throw new V2Refused("bad-scope");
  }
  if (rec.kind === "typed") {
    if (!String(rec.words ?? "").trim()) throw new V2Refused("missing-field", "words");
  } else if (rec.kind === "card") {
    const cd = rec.card;
    if (!(cd && typeof cd === "object" && V2_CARD_ID_RE.test(String(cd.id ?? "")) && truthy(cd.question) && truthy(cd.option))) {
      throw new V2Refused("bad-card");
    }
  } else throw new V2Refused("bad-kind");
  if (rec.risk !== "low" && rec.risk !== "hard_line") throw new V2Refused("bad-risk");
}

// Mirror of approval_record.verify(). request = {target, step, hard_line?, question?}; the agent's own classifier
// supplies hard_line. opts: publicKeys (Map from loadOwnerPublicKeys), agent, now (ms), acted (Set of "id|target|step").
// Returns { ok: true, record, reason: null, code: null } or { ok: false, reason, record: null }.
export function verifyOwnerApprovalV2(rec, request = {}, { publicKeys, agent, now = Date.now(), acted = null } = {}) {
  try {
    if (!V2_AGENTS.has(agent)) throw new V2Refused("unknown-agent", String(agent));
    v2Shape(rec);
    const pub = publicKeys instanceof Map ? publicKeys.get(rec.key_id) : undefined;
    if (!pub) throw new V2Refused("unknown-key");
    let sigOk = false;
    try {
      const b64 = String(rec.sig);
      if (rec.key_id === PASSKEY_ID) {
        sigOk = passkeyOK(rec, request, pub, now);
      } else if (/^[A-Za-z0-9+/]*={0,2}$/.test(b64) && b64.length % 4 === 0) {
        sigOk = verifySignature(null, canonicalV2(rec), pub, Buffer.from(b64, "base64"));
      }
    } catch { sigOk = false; }
    if (!sigOk) throw new V2Refused("bad-signature");
    const said = v2Time(rec.said_at, "said_at"), exp = v2Time(rec.expires_at, "expires_at");
    if (exp <= now) throw new V2Refused("expired");
    if (said > now + V2_SKEW_MS) throw new V2Refused("bad-time", "said_at in the future");
    if (exp - said > V2_MAX_TTL_MS) throw new V2Refused("ttl-too-long");
    const text = truthy(rec.words) ? String(rec.words) : pyDumps(rec.card ?? null);
    if (V2_ESTOP_RE.test(text) || request.step === "estop-release"
      || ownerOnlyV2([text, request.question, rec.question], [...rec.scope.steps, ...rec.scope.targets, request.target, request.step])) throw new V2Refused("estop-josh-only");
    const hard = request.hard_line ?? null;
    if (hard !== null && !V2_HARD_LINES.has(hard)) throw new V2Refused("unknown-hard-line", String(hard));
    if ((hard || rec.risk === "hard_line") && rec.kind !== "typed") throw new V2Refused("hard-line-needs-typed-words");
    // A record signed as low risk never covers a request the agent classes as a hard line (mirror of approval_record).
    if (hard && rec.risk !== "hard_line") throw new V2Refused("hard-line-needs-hard-line-record");
    if (!rec.scope.targets.includes(request.target) || !rec.scope.steps.includes(request.step)) throw new V2Refused("scope-mismatch");
    if (rec.kind === "card" && (!CARD_YES_RE.test(v2Norm(rec.card.option)) || CARD_NO_RE.test(v2Norm(rec.card.option)))) throw new V2Refused("card-not-affirmative");
    if (rec.kind === "card" && request.question !== rec.card.question) throw new V2Refused("card-question-mismatch");
    if (acted && acted.has(`${rec.id}|${request.target}|${request.step}`)) throw new V2Refused("already-used");
    return { ok: true, reason: null, record: rec };
  } catch (e) {
    if (e instanceof V2Refused) return { ok: false, reason: e.code, detail: e.message, record: null };
    throw e;
  }
}

