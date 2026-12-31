// Signed owner approval record (v2) verifier for the admin broker (JOSA-1142, plan F2).
// A line-for-line JS port of approval_record.verify() in this repo (record format, canonical JSON, refusal order and
// codes), copied from the reviewed adapter port pc/adapters/owner-approval.mjs in BigSimmo/agent-estate. Ed25519
// public keys come only from a file named by OWNER_APPROVAL_PUBKEYS_PATH ({key_id: base64 raw 32-byte public key});
// no key is ever stored in this repository. Test vectors: scripts/admin-broker/fixtures/ (made by approval_record.py).
import { createPublicKey, verify as edVerify } from "node:crypto";
import { readFileSync } from "node:fs";

const V2_VERSION = 1;
const V2_AGENTS = new Set(["hermes-local", "hermes-cloud", "openclaw-local", "openclaw-cloud", "codex", "claude-cli",
  "dot", "grok-bot", "antigravity"]);
const V2_MAX_TTL_MS = 24 * 60 * 60 * 1000;
const V2_SKEW_MS = 5 * 60 * 1000;
// Same patterns as approval_record.py (re.I). The owner-only switches are never relayable.
const V2_ESTOP_RE = /\b(release|clear|lift)\b.{0,20}\bestop\b|\bestop\b.{0,20}\b(release|clear|lift)\b/i;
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
// Mirror of approval_record.py (ai-rules): V2_OWNER_ONLY_RE always refuses. RESUME_RE ("resume", "re-enable", "lift the pause")
// refuses too, unless every use names an ordinary thing such as a download and nothing nearby could mean an agent or a
// stop (josh, 31 Dec 2026, 9:41 pm). An unknown name ("resume alpha") may be an agent, so it stays refused.
const V2_OWNER_ONLY_RE =
  /\be ?stops?\b|\bemergency ?stops?\b|\bkill ?switch|\bstop all agents\b|\bagents? ?paus|\bun ?paus|\bpaused? agents?\b/;
const RESUME_RE = new RegExp(
  String.raw`\bresum(e|es|ed|ing)\b|\bre ?enabl|\bunfreez|\breactivat|\bturn (?:(?:\w+ ){1,12}back on\b|back on \w)|\b(clear` +
  String.raw`|lift|end|remove|release|cancel|drop)\b(?: \w+){0,4} paus`);
const OWNER_ONLY_FUSED = ["estop", "emergencystop", "killswitch", "stopallagents", "agentpause", "agentspause", "unpause", "pausedagent"];
const RESUME_FUSED = ["resume", "reenabl", "unfreez", "reactivat"];
const ORDINARY_WORD =
  String.raw`(?:the|my|this|that|a|our|your|paused|failed|unfinished|dark|light|mode|night|library|file|photo|video|audio` +
  String.raw`|music|data|drive|cloud|web|search|daily|nightly|weekly|large|last|colour|color|keyboard|page)`;
const ORDINARY_NOUN =
  String.raw`(?:downloads?|downloading|uploads?|uploading|syncs?|syncing|backups?|copy|copying|imports?|importing|exports?` +
  String.raw`|exporting|index|indexing|build|playback|toggle|button|theme|animations?|reports?|transcription|autosave` +
  String.raw`|spellcheck|autocomplete|(?:dark|light|night) mode)`;
const ORDINARY_THING = `(?:(?:${ORDINARY_WORD}|${ORDINARY_NOUN}) ){0,5}${ORDINARY_NOUN}(?: (?:job|toggle|button|setting|option))?`;
const ORDINARY_THING_RE = new RegExp(`^${ORDINARY_THING}$`);
const ORDINARY_RESUME = String.raw`(?:(?:resum(?:e|es|ed|ing)|re ?enabl(?:e|es|ed|ing)|unfreez(?:e|es|ing)|reactivat(?:e|es|ed|ing)) ${ORDINARY_THING}` +
  `|turn ${ORDINARY_THING} back on|(?:clear|lift|end|remove|release|cancel|drop) (?:the |that |this )?pause (?:on|for|of) ${ORDINARY_THING})`;
// Only these small words may stand around it. Anything else ("tonight; alpha next", "back on for alpha") could name an agent.
const LEAD_WORD =
  String.raw`(?:yes|yep|yeah|ok|okay|sure|please|just|you|can|could|may|i|we|approve|approved|confirm|confirmed|go|ahead|to` +
  String.raw`|let|us|now|question|merge|install|deploy|rebuild|publish|the|this|that|which|my|change|fix|pull|request)`;
const TAIL_WORD = "(?:now|please|again|tonight|today|tomorrow)";
const SMALL_WORDS_RE = new RegExp(`^(?:(?:${LEAD_WORD}|${TAIL_WORD})(?: |$))*$`);
const ORDINARY_TEXT_RE = new RegExp(
  `^(?:${LEAD_WORD} )*${ORDINARY_RESUME}(?: ${TAIL_WORD})*(?: option (?:yes|yep|ok|okay|approve|approved|confirm|confirmed))?$`);
// As typed, each text is one plain sentence, after at most a leading yes: a mark or line break inside it could start a
// second target, and so could the colon in "cloud:sync".
const PLAIN_RAW_RE = /^[ \t\r\n]*(?:(?:yes|yep|yeah|ok|okay|sure|please)[,.!]? )?(?:[A-Za-z0-9]| (?! )|(?<=[A-Za-z0-9])-(?=[A-Za-z0-9]))*[.!?]?[ \t\r\n]*$/i;
const CARD_RAW_RE = /^\{"question": ?"([^"]*)", ?"option": ?"([^"]*)"\}$/;
const PLAIN_IDENT_RE = /^(?:[A-Za-z0-9 ]|(?<=[A-Za-z0-9])[-_](?=[A-Za-z0-9]))*$/;
const NOT_ORDINARY_RE = new RegExp(
  String.raw`\b(?:and|plus|also|too|then|with|along|or|well|but|agents?|bots?|fleet|workers?|runners?|every\w*|all|them|both` +
  String.raw`|others?|teams?|systems?|estate|services?|guards?|filters?|hooks?|approvals?|permissions?|access|stop\w*` +
  String.raw`|halt\w*|freeze|frozen|heartbeats?|schedul\w*|queues?|dispatch\w*|automations?|autonomy|local|paperclip` +
  String.raw`|switchboard|hermes|openclaw|codex|claude|dot|grok\w*|antigravity|gemini|duet|chatgpt)\b`);
const PLAIN_STEPS = ["merge", "install", "deploy", "rebuild", "publish"];
const PR_REF_RE = /^[A-Za-z0-9._-]+[/][A-Za-z0-9._-]+#[0-9]+$/;
const AGENT_FUSED_RE = /agent|fleet|worker|paperclip|switchboard|hermes|openclaw|codex|claude|grok|antigravity|gemini|duet/;

function ordinaryResume(texts, idents, rawTexts, raw) {
  if ([...texts, ...idents].some((t) => NOT_ORDINARY_RE.test(t)) || idents.some((i) => AGENT_FUSED_RE.test(i.replace(/ /g, "")))) return false;
  const parts = rawTexts.flatMap((t) => CARD_RAW_RE.exec(t)?.slice(1) ?? [t]);
  if (!parts.every((p) => PLAIN_RAW_RE.test(p)) || !raw.every((r) => PLAIN_IDENT_RE.test(r) || PR_REF_RE.test(r))) return false;
  // Every text must be such a sentence from end to end, or a plain yes in small words.
  if (!texts.every((t) => ORDINARY_TEXT_RE.test(t) || SMALL_WORDS_RE.test(t))) return false;
  // Whatever the words say, every identifier must itself be ordinary: the target is what would really be resumed. A merge,
  // install or build of a named pull request that only mentions such a thing is no resume either, as long as no
  // identifier has resume wording itself.
  const resumes = idents.some((i) => RESUME_RE.test(i) || RESUME_FUSED.some((f) => i.replace(/ /g, "").includes(f)));
  const whole = new RegExp(`^(?:${ORDINARY_RESUME})$`);
  const skip = /^(?:resume|re ?enable|unfreeze|reactivate)$/;
  return (idents.some((i) => i && !skip.test(i)) || !idents.some(Boolean)) && idents.every((i, n) => !i || skip.test(i) ||
    ORDINARY_THING_RE.test(i) || whole.test(i) || (!resumes && (PLAIN_STEPS.includes(i) || PR_REF_RE.test(raw[n]))));
}

export function ownerOnlyV2(texts = [], idents = []) {
  const ts = texts.map((t) => v2Norm(t || "")), ids = idents.map((i) => v2Norm(i || ""));
  const fused = ids.map((i) => i.replace(/ /g, ""));
  if ([...ts, ...ids].some((t) => V2_OWNER_ONLY_RE.test(t)) || fused.some((i) => OWNER_ONLY_FUSED.some((f) => i.includes(f)))) return true;
  if ([...ts, ...ids].some((t) => RESUME_RE.test(t)) || fused.some((i) => RESUME_FUSED.some((f) => i.includes(f)))) return !ordinaryResume(ts, ids, texts.map((t) => String(t || "")), idents.map((i) => String(i || "")));
  return false;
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

// Keys: option path, else OWNER_APPROVAL_PUBKEYS_PATH. Missing/unreadable/bad file → empty map (nothing verifies).
export function loadOwnerPublicKeys({ path: keyPath, env = process.env } = {}) {
  const keys = new Map();
  const file = keyPath || env.OWNER_APPROVAL_PUBKEYS_PATH;
  if (!file) return keys;
  let obj;
  try { obj = JSON.parse(readFileSync(file, "utf8")); } catch { return keys; }
  if (!obj || typeof obj !== "object" || Array.isArray(obj)) return keys;
  for (const [id, b64] of Object.entries(obj)) {
    try {
      const raw = Buffer.from(String(b64), "base64");
      if (raw.length !== 32) continue;
      keys.set(id, createPublicKey({ key: Buffer.concat([ED25519_SPKI_PREFIX, raw]), format: "der", type: "spki" }));
    } catch { /* skip bad key */ }
  }
  return keys;
}

// >>> owner yes rules: identical in ai-rules scripts/admin-broker/owner-record.mjs and agent-estate pc/adapters/owner-approval.mjs,
// >>> and a port of approval_record.py. Change all three together; owner_yes_cases.json is the shared test table.
// Josh, 31 Dec 2026 22:04 AWST: "my tap on an approval button counts whatever its length, including "Approve once"; my yes with a
// condition counts once that condition is met; and my yes passed on by an agent counts once it's traced to my original
// message. Hard lines still need my typed words."
// What a tap means comes from the card first: its signed `approves` says whether the button is an approving one. The words can only
// take that away (a refusal, a condition). A card without the mark is read by its words alone, much more narrowly.
// What a tap means comes from the card first: its signed `approves` says whether the button is an approving one. The words can only
// take that away (a refusal, a condition). A card without the mark is read by its words alone, much more narrowly.
// What a tap means comes from the card first: its signed `approves` says whether the button is an approving one. The words can only
// take that away (a refusal, a condition). A card without the mark is read by its words alone, much more narrowly.
const CARD_YES_RE = /^(?:(?:i )?approve[ds]?|i confirm|yes|yep|yeah|y|ok|okay|go(?=$| (?:ahead|for it|now|with (?:it|this|that)|please)\b)|do it|proceed|confirm|confirmed|sure|please do|please (?:merge|approve|go ahead|proceed))\b/;
const CARD_SAFE_IDIOM_RE = /\bno need to ask(?: me)? again\b|\bdon t need to ask(?: me)? again\b/g;
const MARKED_IDIOM_RE = /\bno longer (?:needed|used|required)\b|\bwithout asking(?: me)?(?: again)?\b/g;
const CARD_NO_RE = /\b(no|nope|nah|not|dont|don t|wont|cant|\w+n t|do not|never|stop|wait|hold|cancel|decline|reject|later|maybe|unsure|undo)\b/;
const COND_RE = /\b(?:if|when|whenever|unless|assuming|provided|providing|pending|after|until|before|as soon as|as long as|so long as|subject to|on condition|conditional|contingent|depending|depends|in case|given(?! to\b)(?= \w)|tomorrow|tonight|this (?:evening|afternoon|weekend)|next (?:week|month|year|time|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|(?:on |by )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|in (?:the (?:morning|afternoon|evening)$|(?:an?|one|two|three|\d+) (?:minute|hour|day|week)s?)|on (?:green|pass|passing|success|approval)|following (?:\w+ ){0,3}(?:reviews?|checks?|tests?|approval|ci|merge)|once(?! (?:only|now|please)$)(?= \w)|except|excluding|minus|apart from|other than|instead|but only|only (?:if|when|then|with|after|once(?= \w))|(?:ask|check|confirm|review|test)\b.* first)\b/;
const ONCE_RE = /^(?:yes )?(?:(?:i )?approve (?:it |this )?)?(?:(?:just|only) )?(?:this )?once(?: only)?$/;
const REFUSE_RE = /\b(?:abort|nothing|none|neither|nor|cannot|refuse|avoid|skip|forget|ignore|disregard|scrap|without|postpone|defer|delay|park|shelve|drop it|go back|(?:other|another|different|alternative) (?:option|one|choice|plan|way))\b/g;
const KEEP_RE = /\b(?:keep|leave|retain|preserve)\b((?: \w+)*)/g;
const KEEP_SAFE_RE = /\b(?:keep|retain) (?:the |a |my |our |all )?(?:old )?(?:backup|snapshot|log)s?$/;
const KEEP_AS_IS_RE = /^(?: (?:the|a|all|of|my|our))*(?:$| (?:it|this|that|them|these|those|things?|everything)\b|(?: (?:old|current|existing|same))+(?! (?:backup|snapshot|log|copy|copies)))| (?:as|off|out|alone|paused|stopped|disabled|unchanged|closed|same)\b/;
const RELAY_RE = /\b(?:relayed|forwarded|fwd|on behalf|for josh|(?:josh|he|owner) (?:said|says|wrote|approved|tapped))\b/;
const TAP_WORDS_RE = /\b(?:tapped|clicked|pressed)\b/;
const TAP_NEVER_RE = /\bguard|\bhard ?stop|\b(?:stop(?:s|ped|ping)?|estop|emergency|patients?|u?mrn|phi|medicare|clinical(?:ly)?|wa ?health|secrets?|passwords?|credentials?|tokens?|(?:api ?)?keys?|billing|bill|buy(?:s|ing)?|spend(?:s|ing)?|pay(?:s|ing|ments?)?|purchas(?:e|es|ing)|credits?|subscri(?:be|ption|ptions)|top ?up|purg(?:e|es|ing)|truncat(?:e|es|ing)|wip(?:e|es|ing)|eras(?:e|es|ing)|remov(?:e|es|ing|al)|delet(?:e|es|ing|ion)|drop(?:s|ping)?|destroy(?:s|ing)?)\b/;
// { reading: "yes" | "conditional" | "no", condition }. The condition is given even beside a "no". `step` may also name the target.
// `approves`: the card marks this button as an approving one, so it need not open with a yes.
export function readYes(text, step = "", approves = false) {
  let raw = String(text ?? "");
  for (const name of String(step ?? "").split(/\s+/)) { // a joined-up name such as restart-after-update is not a condition
    if (/\w[-_/:.#]\w/.test(name)) raw = raw.replace(new RegExp(`(?<![\\w-])${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w-])`, "gi"), " it ");
  }
  let label = v2Norm(raw).replace(CARD_SAFE_IDIOM_RE, " ");
  if (approves) label = label.replace(MARKED_IDIOM_RE, " ");
  label = label.split(/\s+/).filter(Boolean).join(" ");
  const steps = v2Norm(step).split(" ").filter(Boolean);
  const found = COND_RE.exec(label);
  const condition = found ? label.slice(found.index) : "";
  const no = { reading: "no", condition };
  if (raw.includes("?") || !/[a-z]/.test(label) || CARD_NO_RE.test(label) || !(approves || CARD_YES_RE.test(label))) return no;
  if ((label.match(REFUSE_RE) || []).some(w => !w.split(" ").every(x => steps.includes(x)))) return no;
  if (!approves && !condition && label.split(" ").includes("once") && !ONCE_RE.test(label)) return no;
  const kept = [...label.matchAll(KEEP_RE)].map(m => m[1]);
  if (kept.length && !approves && !(kept.length === 1 && KEEP_SAFE_RE.test(label))) return no;
  for (const rest of kept) { // "keep it off" is a no; "keep the backup" is a yes unless the step is about the backup
    if (KEEP_AS_IS_RE.test(rest) || rest.split(" ").some(w => w.length > 3 && steps.some(x => x.includes(w.replace(/s+$/, ""))))) return no;
  }
  return { reading: condition ? "conditional" : "yes", condition };
}
// How a condition was seen to be met. A fixed list: free text such as "CI failed" is never read as proof. Details go in `ref`.
const CONDITION_HOW = ["checks-passed", "review-approved", "time-reached", "step-done", "owner-confirmed"];
// met = {condition, met: true, how, at, ref?}: all of his condition word for word, that it is met, how and when, after his yes.
export function conditionMet(condition, met, saidMs, nowMs) {
  if (!met || typeof met !== "object" || met.met !== true || typeof met.condition !== "string" || v2Norm(met.condition) !== condition
    || !CONDITION_HOW.includes(met.how)) return false;
  let at;
  try { at = v2Time(met.at, "condition_met.at"); } catch { return false; }
  return saidMs < at && at <= nowMs + V2_SKEW_MS;
}
// False when the record is not a relay, true when it is traced; throws when it can't be traced. `relay` (inside the signature) =
// {message_id, place, account, words, kind: "typed" | "tap"}. The record's own words must be his exact words, so every other
// check reads what he said and not what an agent wrote about it.
function checkRelay(rec, ownerAccounts) {
  const said = rec.kind === "typed" ? rec.words : rec.card?.option;
  if (!hasOwn(rec, "relay") && !RELAY_RE.test(v2Norm(said))) return false;
  const r = rec.relay;
  if (!r || typeof r !== "object" || !["message_id", "place", "account", "words"].every(k => typeof r[k] === "string" && r[k].trim())
    || r.kind !== (rec.kind === "typed" ? "typed" : "tap") || ![...(ownerAccounts ?? [])].includes(r.account)
    || r.words !== said || RELAY_RE.test(v2Norm(said)) || r.message_id.trim().length < 4) {
    throw new V2Refused("relay-not-traced", "needs his message id, its place, his verified account and his exact words as the record's own words");
  }
  return true;
}
// Steps of verify() that read his words. tapGuard runs with the hard-line checks, wordsGuard after the scope check.
function tapGuard(rec, request, hard) {
  const card = rec.kind === "card" ? rec.card : {};
  const tapped = rec.kind === "card" || (rec.relay && typeof rec.relay === "object" && rec.relay.kind !== "typed");
  const never = [card.option, card.question, rec.words, rec.question, request.question, request.target, request.step].some(t => t && TAP_NEVER_RE.test(v2Norm(t)));
  if ((tapped && (hard || rec.risk === "hard_line" || never))
    || (hard && TAP_WORDS_RE.test(v2Norm(rec.words)))) throw new V2Refused("hard-line-needs-typed-words");
}
function wordsGuard(rec, request, { said, now, ownerAccounts }) {
  const relayed = checkRelay(rec, ownerAccounts), isCard = rec.kind === "card", mark = isCard && hasOwn(rec.card, "approves") ? rec.card.approves === true : null;
  const { reading, condition } = readYes(isCard ? rec.card.option : rec.words, `${request.step} ${request.target}`, mark === true);
  if (![null, true].includes(mark) || (reading === "no" && (isCard || relayed))) throw new V2Refused(isCard ? "card-not-affirmative" : "relay-not-affirmative");
  if (isCard && request.question !== rec.card.question) throw new V2Refused("card-question-mismatch");
  if (condition && !conditionMet(condition, request.condition_met, said, now)) throw new V2Refused("condition-not-met-yet", condition);
  return condition ? { condition_met: { ...request.condition_met } } : {};
}
// <<< owner yes rules
// Mirror of approval_record.card_says_yes.
export const cardSaysYes = (option, step = "", approves = null) => [null, true].includes(approves)
  && readYes(option, step, approves === true).reading === "yes" && !RELAY_RE.test(v2Norm(option));

export function v2Time(value, what) {
  const s = String(value ?? "").trim().replace(" ", "T");
  const m = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d+)?)?(Z|[+-]\d{2}:?\d{2})$/.exec(s);
  if (!m) {
    throw new V2Refused("bad-time", /(Z|[+-]\d{2}:?\d{2})$/.test(s) ? what : `${what} has no timezone`);
  }
  const [y, mo, d, h, mi, sec = 0] = m.slice(1, 7).map((v) => (v === undefined ? 0 : Number(v)));
  const zone = m[7];
  if (mo < 1 || mo > 12 || d < 1 || h > 23 || mi > 59 || sec > 59 || d > new Date(Date.UTC(y, mo, 0)).getUTCDate()) {
    throw new V2Refused("bad-time", what);
  }
  if (zone !== "Z") {
    const zh = Number(zone.slice(1, 3));
    const zmi = Number(zone.slice(-2));
    if (zh > 23 || zmi > 59) throw new V2Refused("bad-time", what);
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

// Mirror of approval_record.verify(). request = {target, step, hard_line?, question?, condition_met?}; the agent's own classifier
// supplies hard_line. opts: publicKeys (Map from loadOwnerPublicKeys), agent, now (ms), acted (Set of "id|target|step").
// Returns { ok: true, record, reason: null, code: null } or { ok: false, reason, record: null }.
export function verifyOwnerApprovalV2(rec, request = {}, { publicKeys, agent, now = Date.now(), acted = null, ownerAccounts = [] } = {}) {
  try {
    if (!V2_AGENTS.has(agent)) throw new V2Refused("unknown-agent", String(agent));
    v2Shape(rec);
    const pub = publicKeys instanceof Map ? publicKeys.get(rec.key_id) : undefined;
    if (!pub) throw new V2Refused("unknown-key");
    let sigOk = false;
    try {
      const b64 = String(rec.sig);
      if (/^[A-Za-z0-9+/]*={0,2}$/.test(b64) && b64.length % 4 === 0) {
        sigOk = edVerify(null, canonicalV2(rec), pub, Buffer.from(b64, "base64"));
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
    tapGuard(rec, request, hard);
    // A record signed as low risk never covers a request the agent classes as a hard line (mirror of approval_record).
    if (hard && rec.risk !== "hard_line") throw new V2Refused("hard-line-needs-hard-line-record");
    if (!rec.scope.targets.includes(request.target) || !rec.scope.steps.includes(request.step)) throw new V2Refused("scope-mismatch");
    const met = wordsGuard(rec, request, { said, now, ownerAccounts });
    if (acted && acted.has(`${rec.id}|${request.target}|${request.step}`)) throw new V2Refused("already-used");
    return { ok: true, reason: null, record: rec, ...met };
  } catch (e) {
    if (e instanceof V2Refused) return { ok: false, reason: e.code, detail: e.message, record: null };
    throw e;
  }
}

