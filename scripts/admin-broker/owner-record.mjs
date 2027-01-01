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
const CARD_YES_RE = /^(?:(?:i )?approve[ds]?|i confirm|yes|yep|yeah|y|ok|okay|go(?=$| (?:ahead|for it|now|with (?:it|this|that)|please)\b)|do it|proceed|confirm|confirmed|sure|please do|please (?:merge|approve|go ahead|proceed))\b/;
const CARD_SAFE_IDIOM_RE = /\bno need to ask(?: me)? again\b|\bdon t need to ask(?: me)? again\b/g;
const MARKED_IDIOM_RE = /\bno longer (?:needed|used|required)\b|\bwithout asking(?: me)?(?: again)?\b/g;
const CARD_NO_RE = /\b(no|nope|nah|not|dont|don t|wont|cant|\w+n t|do not|never|stop|wait|hold|cancel|decline|reject|later|maybe|unsure|undo)\b/;
const COND_RE = /\b(?:if|when|whenever|unless|assuming|provided|providing|pending|after|until|before|as soon as|as long as|so long as|subject to|on condition|conditional|contingent|depending|depends|in case|given(?! to\b)(?= \w)|tomorrow|tonight|this (?:evening|afternoon|weekend)|next (?:week|month|year|time|(?:mon|tues|wednes|thurs|fri|satur|sun)day)|(?:on |by )?(?:mon|tues|wednes|thurs|fri|satur|sun)day|in (?:the (?:morning|afternoon|evening)$|(?:an?|one|two|three|\d+) (?:minute|hour|day|week)s?)|on (?:green|pass|passing|success|approval)|the (?:moment|minute|second|instant) (?=\w)|at (?:\d{1,2}(?: \d\d)? ?(?:am|pm)|\d{1,2} \d\d|noon|midnight)|following (?:\w+ ){0,3}(?:reviews?|checks?|tests?|approval|ci|merge)|once(?! (?:only|now|please)$)(?= \w)|except|excluding|minus|apart from|other than|instead|but only|only (?:if|when|then|with|after|once(?= \w))|(?:ask|check|confirm|review|test)\b.* first)\b/;
const ONCE_RE = /^(?:yes )?(?:(?:i )?approve (?:it |this )?)?(?:(?:just|only) )?(?:this )?once(?: only)?$/;
const REFUSE_RE = /\b(?:abort|nothing|none|neither|nor|cannot|refuse|avoid|skip|forget|ignore|disregard|scrap|without|postpone|defer|delay|park|shelve|drop it|go back|(?:other|another|different|alternative) (?:option|one|choice|plan|way))\b/g;
const KEEP_RE = /\b(?:keep|leave|retain|preserve)\b((?: \w+)*)/g;
const KEEP_SAFE_RE = /\b(?:keep|retain) (?:the |a |my |our |all )?(?:old )?(?:backup|snapshot|log)s?$/;
const KEEP_AS_IS_RE = /^(?: (?:the|a|all|of|my|our))*(?:$| (?:it|this|that|them|these|those|things?|everything)\b|(?: (?:old|current|existing|same))+(?! (?:backup|snapshot|log|copy|copies)))| (?:as|off|out|alone|paused|stopped|disabled|unchanged|closed|same)\b/;
const RELAY_RE = /\b(?:relayed|forwarded|fwd|on behalf|for josh|(?:josh|he|owner) (?:said|says|wrote|approved|tapped))\b/;
const TAP_WORDS_RE = /\b(?:tapped|clicked|pressed)\b/;
const TAP_NEVER_RE = /\bguard|\bhard ?stop|\b(?:stop(?:s|ped|ping)?|estop|emergency|patients?|u?mrn|phi|medicare|clinical(?:ly)?|wa ?health|sign(?:s|ed|ing)? ?off|dos(?:e|es|age|ages)|prescri(?:be|bes|ption|ptions)|medications?|secrets?|passwords?|credentials?|tokens?|(?:api ?)?keys?|billing|bill|buy(?:s|ing)?|spend(?:s|ing)?|pay(?:s|ing|ments?)?|purchas(?:e|es|ing)|credits?|subscri(?:be|ption|ptions)|top ?up|purg(?:e|es|ing)|truncat(?:e|es|ing)|format(?:s|ting)?|reset(?:s|ting)?|wip(?:e|es|ing)|eras(?:e|es|ing)|remov(?:e|es|ing|al)|delet(?:e|es|ing|ion)|drop(?:s|ping)?|destroy(?:s|ing)?)\b/;
// Josh, 1 Jan 2027: thinking it over, asking for more, a question or "I saw this" is no yes, on a button or typed. Word lists can't know every
// phrase, so a button without the card's mark must also be a yes and nothing else, or a yes followed by what to do.
const OPENERS_RE = /^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )+/;
const REPORT_BACK_RE = / (?:(?:and|then|please) ){0,3}(?:(?:let me know|tell me) (?:how (?:it|this|that|they) (?:goes?|went|works? out)|(?:when|once) (?:it|this|that|they|both) (?:s |is |are |has |have )?(?:done|finished|live|merged|in|lands?|landed|finish(?:es|ed)?|works?|worked)|what happened|the (?:result|outcome))\b|(?:send|show|tell|give) me (?:about (?:it|this|that|them)\b|(?:the|a) (?:short )?(?:summary|results?|outcome|link|proof)\b))/g;
const HEDGE_RE = /\b(?:let (?:me|us|s) (?:just |first |quickly )?(?:think|see|look|check|read|review|consider|ponder|sleep|decide|discuss|talk|chat|know|ask|get|find|have|wait|hold|pause|double|reconsider)|(?<!you )think(?:ing)?|ponder\w*|mull\w*|sleep on|considering|reconsider\w*|revisit|deciding|undecided|unsure|unclear|uncertain|perhaps|probably|possibly|hmm+|worried|hesita(?:nt|te|ting)|confused|(?<!no )(?:concerns?|doubts?)(?! (?:removed|fixed))|i (?:guess|suppose|might|wonder)|i m wondering|second thoughts?|hang on|hold (?:on|off)|bear with|stand by|i (?:d|would) rather|(?:don t|do not|dunno) know|no idea|it depends|i hear you|when i (?:get|have|ve got) (?:a |some )?(?:chance|time|minute|moment)|approval (?:is )?pending|(?:^| )will (?:read|look|check|review|have a look)|(?:i|we) (?:\w+ )?(?:need|want|require|d like|would like|have) (?:to (?:\w+ )?(?:think|see|look|check|read|review|know|understand|ask|talk|discuss|consider|decide|speak)|(?:some |a (?:bit|little|few) )?(?:more|further|extra) (?:\w+ )?(?:info\w*|details?|context|time|questions?)|more\b(?! of)|info\w*|details|time|clarif\w*|(?:a |some |any )?(?:questions?|concerns?|doubts?))|(?:i|we) (?:ll|will|can|could|may|d|m going to|am going to|should|must)(?: \w+)? (?:look|see|check|read|review|consider|get back|decide|ask|come back|have a|take a|let you know|discuss|talk)|(?:still|just|m|am|re) (?:\w+ )?(?:looking|checking|reading|reviewing|asking|waiting)|looking (?:at|into) (?:it|this|that)|(?:more|further|extra|additional) (?:info|information|details?|context|explanation)|(?:send|show|give|tell|forward|email|message|ping|call|remind) (?:(?:it|this|that|them) to )?me|(?:can|could|should|shall) we|discuss(?:ing)? (?:it|this|that|first)|talk (?:about|it|first|to|with)|approved? by (?:nobody|no one|none)|explain\w*|but no$|(?:once|after|when|until) i (?:look|check|read|see|review|think|decide)|for later|on my list|put (?:it|this|that|them) on hold|keep me posted|for me to (?:read|see|look|check|review)|(?:summary|list|note) for me|share (?:the |some )?(?:more|details?|info\w*)|(?:a|time for a) (?:chat|call|meeting)|time to talk|(?:bring|raise) (?:it|this|that) up)\b/;
const ASKS_RE = /^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*(?:what|whats|why|how|who|where|which|when (?:is|will|do|does)|is (?:it|this|that|there)|are (?:you|they|there|we)|was|does|do (?:you|we|i)|did|has|have you|would|will (?:it|this|that)|should|can (?:i|it|we|this)|could (?:i|it|we|this)|approved by (?!me\b|josh\b)|(?:just )?(?:one|a) (?:sec|secs|second|moment|minute|tick)$|need (?:to|more|info\w*|details?|time)|(?:thanks? |thank you )?(?:understood|seen|received|looking|checking|reading|go on|a? ?question for you|soon|shortly|in a (?:bit|while))$)\b/;
const SEEN_RE = /\b(?:i (?:ve |have |just |already |had )*(?:saw|seen|see|read|got|noted|understand|understood|know|heard|received|noticed)|noted|got it|will do|thanks for|thank you for|good to know|makes sense|acknowledged?|interesting|fyi)\b/;
const GRANT_RE = /^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*(?:i )?(?:approve|agree|confirm)\b|\b(?:i (?:\w+ )?(?:approve|agree|confirm)|i m happy for|go ahead|proceed|do it|(?:merge|run|restart|install|deploy|start|publish|close) (?:it|them|this|both|all))\b/;
const TYPED_NO_START_RE = /^(?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*(?:nope|nah|no(?! (?:worries|problems?|objections?|need|issues?|concerns?|doubts?|more questions|questions|changes)\b)|maybe|unsure|later|wait|leave it|skip it|never(?! mind\b)|never mind|not(?! (?:a problem|an issue|only)\b)|(?:stop|cancel|hold|abort|forget|drop|skip|leave)(?: (?:it|that|this|everything))?$|(?:disapproved?|reject(?:ed)?|declined?|denied|refused?)\b)\b/;
const TYPED_DONT_RE = /^((?:(?:yes|yep|yeah|yup|y|ok|okay|sure|alright|right|fine|well|please|sorry|actually|but|and|so) )*)(?:don t|dont|do not)(?! (?:wait|stop|worry|hesitate|bother|ask|hold)\b)(.*)$/;
const TYPED_REFUSE_RE = /^(?:yes|yep|yeah|ok|okay|sure) \d+ (?:min(?:ute)?s?|hours?|days?|weeks?)$|\bi (?:\w+ )?(?:don t|do not|can t|cannot|won t|will not|wouldn t|m not|am not|didn t|haven t|have not|never) (?:\w+ )?(?:approv\w*|agree\w*|consent\w*|authori\w*|want (?:this|that|it)|sure|ready|happy|comfortable|convinced|think|decided)\b|\bi (?:\w+ )?(?:reject|decline|refuse|object|disapprove|oppose|revoke|withdraw)\b|\b(?:isn t|is not|wasn t|was not|not been|hasn t been) (?:\w+ )?approved\b|\b(?:but|and) not (?:yet|now|today|sure|ready)\b/;
// A button without the card's mark: a yes, small words, then nothing, something to do, or a plain choice.
const BUTTON_SAY_RE = /^(?:(?:yes|yep|yeah|y|ok|okay|sure|please|(?:i )?approve|approved|(?:i )?confirm|confirmed|i agree|agreed|go ahead|go for it|go(?! live\b)|do it|proceed)(?: |$))+(?:(?:(?:that s |that is |it s |it is |all |looks |sounds )(?:fine|good|great|perfect|right|correct)|fine|good|great|perfect|right|correct|it|this|that|these|those|both|them|all|everything|now|thanks|thank you|of (?:it|them|these|those)|one|ones|time|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:for )?\d+ (?:minutes?|hours?|days?|weeks?)|on (?:the|my) (?:pc|server|phone)|in the cloud|online|with (?:codex|claude|hermes|openclaw)|for this (?:week|month)|same as (?:last time|before)|with (?:an?|the|one) (?:undo|backup|restart|snapshot)|with (?:it|this|that)|for (?:it|this|that|all|both|now)|as (?:asked|recommended|suggested|planned|proposed|usual)|to (?:all|both|this|that|everything|it)(?: recommendations?)?|absolutely|definitely|certainly|of course|(?:just |only )?(?:this )?once(?: only)?)(?: |$))*(?:(?:(?:yes|yep|yeah|y|ok|okay|sure|please|(?:i )?approve|approved|(?:i )?confirm|confirmed|i agree|agreed|go ahead|go for it|go(?! live\b)|do it|proceed)|(?:(?:that s |that is |it s |it is |all |looks |sounds )(?:fine|good|great|perfect|right|correct)|fine|good|great|perfect|right|correct|it|this|that|these|those|both|them|all|everything|now|thanks|thank you|of (?:it|them|these|those)|one|ones|time|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|(?:for )?\d+ (?:minutes?|hours?|days?|weeks?)|on (?:the|my) (?:pc|server|phone)|in the cloud|online|with (?:codex|claude|hermes|openclaw)|for this (?:week|month)|same as (?:last time|before)|with (?:an?|the|one) (?:undo|backup|restart|snapshot)|with (?:it|this|that)|for (?:it|this|that|all|both|now)|as (?:asked|recommended|suggested|planned|proposed|usual)|to (?:all|both|this|that|everything|it)(?: recommendations?)?|absolutely|definitely|certainly|of course|(?:just |only )?(?:this )?once(?: only)?))(?: |$))*/;
const BUTTON_TAIL_RE = /^(?:(?:but|and|then|so|just|only|also|you (?:can|may)|now|first) )*(?:(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))\b(?! (?:me|of|to you|my mind|questions?)\b)|read only\b|permission (?:given|granted)\b|you have my (?:permission|approval|ok|okay)\b|(?:the |option |choice |number )?(?:first|second|third|last|recommended|a|b|c|d|\d+)(?: (?:one|option|choice))?$|(?:option|choice|number) \w+$|(?:the )?(?!(?:an)?other\b|bad\b|good\b|wrong\b|no\b|tough\b|hard\b|tricky\b)\w+ (?:option|one)$|(?:the )?cheapest$|start with (?:the |option )?(?:first|second|[a-d]|\d+)$|(?:ahead )?with (?:the )?(?:[a-d]$|recommended\b|option|choice|plan|number|(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b)))\b|(?:check|review|test|read|verify)(?: (?:it|this|that|them|both))?(?: and| then)+ (?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))\b(?! me\b))|^(?:just|only|but only) (?:the|this|these|those|for|on|in) (?!(?:details?|info\w*|plan|reasons?|context|question|answer|idea|point|summary)\b)\w/;
const BUTTON_APPROVE_RE = /^(?:(?:yes|yep|yeah|ok|okay|sure|please) )*(?:i )?(?:approve|confirm)\b/;
const BUTTON_OBJECT_RE = /^(?!(?:by|of|from|or|nor|nothing|nobody|none|yesterday|with|an?|my|your|some|i|we|you|he|she|they|is|was|but|and|what|why|how)\b|(?:the |these |those |this |that )?(?:details?|info\w*|reasons?|context|question|answer|idea|point)\b)\w/;
const I_OTHER_RE = /\b(?:i(?! (?:\w+ )?(?:approve|agree|confirm)\b)|we)\b/;
const TYPED_DO_RE = /^(?:(?:also|now|just|only|then|first|kindly|go ahead and|go and|feel free to) )*(?:(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))(?! (?:me|of|my mind|questions?|is|are|was|were|looks?|seems?|has|will|call|enough)\b)\b|go(?:$| (?:ahead|for it|now|live|with)\b)|proceed\b|(?:check|review|test|verify)(?: \w+)?(?: and| then)+ (?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))\b)/;
const TYPED_GRANT_RE = /\b(?:(?<!if )(?<!before )(?<!until )(?<!unless )(?<!whether )(?<!when )(?<!once )(?<!after )(?<!say )(?<!think )(?<!said )i (?:(?:do|hereby|also|now|fully|happily|just|formally|explicitly|therefore|still|only) )*(?:(?:approve|authori[sz]e|consent|permit)(?! (?:of|in)\b)|confirm(?=$| (?:it|this|that|the|yes|you|my|both|all|\w+ing)\b(?! (?:is|was|looks|seems)\b))|agree(?=$| (?:to|and|please|it|this|that|you|they|we)\b(?! (?:is|was|looks|seems)\b))|allow(?! that\b))|i (?:have|ve) (?:already |now )?approved|i (?:\w+ )?give (?:you )?(?:my |full |explicit )*(?:permission|approval|consent)|you have my (?:\w+ )?(?:permission|approval|consent|ok|okay)|permission (?:is )?(?:given|granted)|(?<!said )(?<!says )(?<!say )(?<!saying )(?<!should we )(?<!should i )go ahead|(?:is|are) (?:also |hereby )?(?:approved|authori[sz]ed)(?! by\b)|i (?:want|would like|d like) (?:you|it|this|them) (?:to )?(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))|happy for (?:you|it|this|them) to (?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b))|(?:you|claude|codex|hermes|openclaw|the agents?|agents|an agent) (?:can|may) (?:now |also |please |just )*(?:(?:merge|rerun|restart|install|reinstall|deploy|enable|disable|upgrade|publish|push|reopen|rebuild|add|apply|create|continue|carry on|keep|retain|reload|upload|download|rename|archive|migrate|replace|restore|revert|import|allow|grant|accept|include|submit|retry|repeat|register|refresh|lower|increase|reduce|commit|configure|adjust|edit|resolve|unblock|assign|convert|generate|prepare|email|wipe|delete|remove|erase|drop|rotate|finish|switch|turn|tidy|fix|send|buy|approve|land|permit|authorise|authorize|reinstate|uninstall|discard|dismiss|undo|destroy|overwrite|shrink|finalise|finalize|renew|leave|override)|(?:run|start|set|update|post|pull|close|open|clean|copy|move|use|make|build|change|write|save|complete|load|sync|index|scan|test|release|launch|ship|schedule|export|connect|link|put|mark|record|extend|raise|limit|stage|tag|label|patch|swap|queue|print|draft|try|bring|pause|format|reset|sign|clear|hide|show|lift|stop|cancel|trash|purge|mail|share|order|pay|charge|reply|forward|boot) (?:it|them|this|that|these|those|the|a|an|all|any|both|each|every\w*|my|our|your|old|new|only|just|prs?|pull|agent|agents|tests?|backups?|up|on|off|out|down the|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|and|then|live|again|now|josa|colab|codex|claude|hermes|openclaw|paperclip|docker|github|cloudflare|railway|supabase|cloud|server|worker|guard|production|staging|main|edge|emails?|boot|recovery|encryption|settings|[c-h]|disks?|drives?|caches?|ai rules|ward|psychsift|\w*\d\w*)(?!\w)|(?:run|start|update|post|build|ship|release|launch|sync|test|close)$|back (?:it|them|this|that|up|everything|all)\b|do (?:it|this|that|these|those|them|both|all|the|everything|so|as)\b|go(?= live\b)))\b|^approved?(?! by\b)\b/;
const TYPED_RULE_RE = /(?<!\bit )(?<!\bthis )(?<!\bthat )(?<!\bthey )(?<!\bwe )(?<!\bi )\b(?:(?:may|can) (?:also |now |only )*(?:go live|run|count|open|be (?:merged|installed|run|read|used|removed|deleted|kept|put|posted|opened|closed|moved|copied|restarted|shown|hidden|published|updated|added|uploaded))|must (?:also |always |only )*(?:need|be (?:cancelled|kept|hidden|removed|refused)))\b/;
const VAGUE_RE = /\b(?:(?<!no )(?<!not )worr(?:y|ies|ied|ying)|scar(?:y|es|ed)|(?:some|more) thought|(?:change|mind) my mind|my (?:list|words)|your (?:head|brain)|the discussion|(?:in|for) (?:principle|theory|discussion|later)|for (?:my|your|a|the) (?:review|discussion|opinion)|rubbish|scratch that|run (?:it|this|that|them) (?:by|past)|(?:raise|discuss|check|bring) (?:\w+ ){0,2}with(?! me\b)|(?:continue|keep|carry on) (?:looking|thinking|reading|checking|discussing|talking|the \w+sion)|move on(?! with)|(?:pull|try) the other one|(?:ask|email|call|ring|text|message|speak to|talk to|consult) (?!me\b|again\b|it\b|them\b|the\b|for\b|first\b|permission\b|codex\b|claude\b|hermes\b|openclaw\b)\w+(?: first)?$|(?:test|check|read|review|ask|look)(?! with me\b)(?: \w+){0,2} first$)\b|\b(?:is|are|looks?|seems?|feels?) (?:very |too |a bit |quite |so |rather )?(?:risky|scary|odd|weird|wrong|strange|unclear|bad|dangerous|unsafe)\b/;
const SOFT_RE = /^(?:(?:also|now|just|only|then|first|kindly) )*(create|continue|carry on|prepare|generate|assign|email|schedule|mark(?! [\w ]{1,60}\b(?:done|complete[d]?|closed|resolved|ready|merged)\b)|record|raise|write|make|draft|print|queue|use|change|load|try|test|share|reply|forward|bring|repeat|apply|build)\b(?!$| (?:again|now|please|to all)$| (?:it|them|this|that|these|those|both|all|everything)(?:$| (?:now|today|tonight|again|please|once|live|then|and)\b)| (?:the |an? )?(?:fix|patch|change|update|setting|label|option)s?\b| (?:the )?(?:\w+ )?(?:settings?|option|one)\b| (?:codex|claude|hermes|openclaw|colab)$| (?:it |them |this )?(?:to (?:a )?\d|and (?:merge|install|deploy|run|restart)\b))/;
const TYPED_YES_RE = /^(?=.*\b(?:y(?:es+|ep|eah?|up|se)?|k|ok|okay|sure|alright|please|pls|plz|absolutely|definitely|certainly|of course|fine|lgtm|looks good|sounds good|let s do it|lets do it|go ahe?d|do)\b)(?:(?:y(?:es+|ep|eah?|up|se)?|k|ok|okay|sure|alright|please|pls|plz|absolutely|definitely|certainly|of course|(?:that s |thats |that is )?fine(?: by me)?|lgtm|(?:looks|sounds) good(?: to me)?|let s do it|lets do it|go ahe?d|(?:please |pls |plz )?do(?= ?$)|you can(?= ?$)|oh|then|actually|thanks|thank you|thx|ta|cheers|asap|immediately|now) ?)+$/;
const TYPED_NAMES_RE = /^(?:but (?=just|only))?(?:(?:just|only|the|this|and|prs?|number|disks?|drives?|tasks?|https|github|com|pull) )*(?:prs?|disks?|drives?|tasks?)(?: please)?$/;
const TYPED_ASIDE_RE = /^(?:(?:no|not a|not an) (?:worries|problems?|objections?|issues?|concerns?|doubts?|need|changes)\b|(?:don t|do not|never|delete nothing|change nothing|nothing else|no (?:other|restarts?|more)|(?:with|without) (?:an?|the|any|one|two|no) (?:undo|backup|snapshot|restarts?))\b|(?:sure )?thing$|(?:cheers|thanks|thank you|of course|hi|hello|hey|claude|mate|josh)(?: \w+)?$)/;
const TYPED_LEAD_RE = /^(?:with|without|for|on|in|as|after|once|by|to|from|at|within|except|using)\b/;
// A tap never covers sending, nor (in a task's own title and description) these further ways to delete or pay.
const SEND_NEVER_RE = /\be ?mail(?:s|ed|ing)?\b|\bsend(?:s|ing)?\b(?! (?:(?:it|them|this|that) to )?me\b)|(?<!going )(?<!carry )(?<!straight )(?<!port )(?<!fast )\bforward(?:s|ing)? (?:it|this|that|them|the|a|an|my|all|to)\b|\b(?:sms|whatsapp)\b|\b(?:message|text|call|phone|ring|contact|notify|invite) (?:him|her|them|dr|mr|ms|mrs|mum|dad|my|everyone|(?:the |a )?(?:patients?|hospital|ward|team|clinic|family|doctors?|nurses?|pharmac\w*|gp|suppliers?|vendors?|sellers?|customers?|clients?|owner|landlord|bank|staff))\b|\brepl(?:y|ies|ying) to (?!me\b|josh\b|(?:this|the|that) (?:task|issue|comment|thread)\b)/;
const TASK_NEVER_RE = /\b(?:delet\w*|remov(?:ed|als)|eras(?:ed|ure)|wiped|purged|dropped|destroy\w*|rm|rmdir|unlink|uninstall\w*|overwrit\w*|shred\w*|empt(?:y|ies|ied|ying)|discard\w*|trash\w*|bins?|binned|binning|scrap(?:s|ped|ping)?|nuk(?:e|es|ed|ing)|expung\w*|obliterat\w*|prun(?:e|es|ed|ing)|rid of|(?:throw|thrown|throwing|toss|tossing|chuck|chucking) (?:\w+ ){0,4}(?:out|away)|clear(?:s|ed|ing)? (?:out|away|down|off|up|it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|clean(?:s|ed|ing)? out|clean(?:s|ed|ing)? up (?:old|unused|stale|disk|space|files)|archiv(?:e|es|ing) (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|(?:turn|turns|turned|turning|switch|switches|switching) off|disabl\w*|kill\w*|terminat\w*|halt\w*|shut(?:s|ting)? down|force(?:d|s)? ?push\w*|push\w* (?:\w+ ){0,5}(?:force|f)|force with lease|rebas\w*|(?:rewrit|squash)\w* (?:\w+ )?history|(?<!\bin )(?<!same )order(?:s|ed|ing)? (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|renew\w*|charg(?:e|es|ed|ing)|bought|paid|purchased|refund\w*|invoices?|donat\w*|deposit\w*|subscrib\w*|upgrade (?:the |our |my )?(?:plan|subscription|account)|book(?:s|ed|ing)? (?:a|an|the|my)|hir(?:e|es|ing)|rent(?:s|ing)?|credit card|debit card|bank|transfer (?:money|funds)|dollars?|euros?|bucks|cents|mail(?:s|ed|ing)? (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|posts?(?:ed|ing)? (?!(?:\w+ ){0,8}(?:on|to|in) (?:this|the) (?:task|issue|ticket|thread)\b)(?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|publish\w*|publication|shar(?:e|es|ed|ing) (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|shar(?:e|es|ed|ing) with|upload(?:s|ed|ing)?|submit(?:s|ted|ting)? (?:it|them|this|that|these|those|the|a|an|all|any|every\w*|my|our|old|unused|stale|some|another|new|more|to|from|\d+)|tweet\w*|broadcast\w*|announc\w*|fax\w*|dm)\b|haloperidol|valpro|epilim|lamotrigine|sertraline|agomelatine|bupropion|moclobemide|phenelzine|tranylcypromine|naltrexone|naloxone|methadone|buprenorphine|ketamine|methylphenidate|am(?:f|ph)etamine|modafinil|guanfacine|clonidine|benz?a?tropine|zopiclone|zolpidem|melatonin|promethazine|topiramate|gabapentin|pregabalin|acamprosate|disulfiram|thyroxine|donepezil|memantine|galantamine|rivastigmine|amisulpride|prazosin|morphine|codeine|oxycodone|fentanyl|paracetamol|ibuprofen|aspirin|warfarin|metformin|clozaril|clopine|acuphase|abilify|invega|seroquel|insulin|lithium|medic|drug|prescri|(?:apine|epine|epin|idone|prazine|azepam|zolam|oxetine|faxine|oxamine|citalopram|triptyline|ipramine|dosulepin|promazine|penthixol|pentixol|olol|sartan|statin|cillin|mycin|floxacin|prazole|oxaban|[a-z]{2}pril)\b|\bcharts?\b/;
const MONEY_RE = /[$\u20ac\u00a3\u00a5\u20b9]\s*\d|\b(?:a|au|us|nz|ca)\$|\b\d[\d,.]*\s?(?:dollars?|aud|usd|nzd|eur|gbp|inr|quid|pounds?|euros?)\b|\b(?:aud|usd|nzd|eur|gbp)\s?\d/;
// Hesitation, a question, or only "I have seen it". `said` is normalised text. Asking to hear back after a real go-ahead is fine.
const noReportBack = said => said.replace(REPORT_BACK_RE, (m, at) => (/ (?:how|when|once) /.test(m) || !/^(?:(?:yes|yep|yeah|ok|okay|sure|please|and|then)(?: |$))+$/.test(said.slice(0, at)) ? "" : m));
function unsure(said) {
  const label = noReportBack(said);
  return HEDGE_RE.test(label) || ASKS_RE.test(label) || (SEEN_RE.test(label) && !GRANT_RE.test(label));
}
// A button the card does not mark as approving. `label` is what comes before any condition.
function plainButton(said, steps) {
  const label = noReportBack(said), rest = label.replace(BUTTON_SAY_RE, "").trim();
  if (rest === label || I_OTHER_RE.test(rest)) return false;
  if (!rest || BUTTON_TAIL_RE.test(rest)) return true;
  const word = rest.replace(/^(?:(?:but|and|then|so|just|only|also|the|you can|you may) )+/, "").split(" ")[0];
  return (word.length > 2 && steps.includes(word)) || (BUTTON_APPROVE_RE.test(label) && BUTTON_OBJECT_RE.test(rest)
    && (!/\bconfirm$/.test(BUTTON_APPROVE_RE.exec(label)[0]) || steps.some(x => x.length > 2 && rest.split(" ").includes(x))));
}
// After a yes: only the name of what was asked ("just PR 13", "the disk"), or the asked step as "restarting".
function namesAsk(body, steps) {
  const left = body.split(" ").filter(w => !steps.includes(w)).join(" "), ing = /^(?!review|check|look|read|think|test)([a-z]{3,}?)ing\b/.exec(body);
  return left === "" || TYPED_NAMES_RE.test(left) || TYPED_NAMES_RE.test(left.replace(/( please)?$/, " pr")) || Boolean(ing && steps.includes(ing[1]));
}
// His typed words count only when they grant something: a bare yes, or a clause that approves or says what to do. Clauses are read in
// order. Courtesy, conditions and limits are passed over; the first clause with anything else in it must be the grant. A first sentence
// with no yes before it may hold the grant further on ("After the test, add it").
function typedGrant(words, steps) {
  let yes = false;
  words = String(words).replace(/[\u{1F44D}\u{1F44C}\u2705]/gu, " yes ");
  for (const [n, sentence] of String(words).split(/[.;!?\n]+(?=\s|$)|\n|\s[-\u2013\u2014]+\s|\u2014/).entries()) {
    for (const part of sentence.split(/[,:](?=\s|$)|[()]/)) {
      const clause = v2Norm(part).replace(CARD_SAFE_IDIOM_RE, " ").split(/\s+/).filter(Boolean).join(" ");
      if (!clause) continue;
      if (TYPED_YES_RE.test(yes ? `yes ${clause}` : clause)) { yes = true; continue; }
      const body = clause.replace(OPENERS_RE, ""), first = body.split(" ")[0];
      if (body !== clause && /^(?:y|yes|yep|yeah|yup|ok|okay|sure|alright)\b/.test(clause)) yes = true;
      const granted = TYPED_GRANT_RE.test(clause), soft = SOFT_RE.exec(body);
      if (!granted && (VAGUE_RE.test(clause) || (soft && !steps.includes(soft[1])))) return false;
      if (yes && namesAsk(body, steps)) return true;
      if (TYPED_DO_RE.test(body) || (first.length > 2 && !TYPED_ASIDE_RE.test(body) && steps.includes(first)) || granted
        || (!yes && n === 0 && /^(?:hide|show|move|copy|close|open)$/.test(clause) && v2Norm(sentence) !== clause)) return true;
      const whole = noReportBack(yes ? `yes ${body}` : clause), rest = whole.replace(BUTTON_SAY_RE, "").trim();
      if (!rest || (rest !== whole && (BUTTON_TAIL_RE.test(rest) || TYPED_DO_RE.test(rest.replace(OPENERS_RE, "")) || TYPED_ASIDE_RE.test(rest) || COND_RE.exec(rest)?.index === 0))) { yes = true; continue; }
      if (noReportBack(` ${clause}`).trim() === "" || TYPED_ASIDE_RE.test(body) || COND_RE.exec(body)?.index === 0 || (!yes && TYPED_LEAD_RE.test(body))) continue;
      return !yes && n === 0 && (TYPED_GRANT_RE.test(v2Norm(sentence)) || TYPED_RULE_RE.test(v2Norm(sentence)));
    }
  }
  return yes;
}
// True when his own typed words hesitate, ask or refuse, or grant nothing. Much narrower than the button rules: a long, ordinary approval may say
// "stop", "without" or "delete nothing".
export function typedRefused(words, step = "") {
  const said = v2Norm(words).replace(CARD_SAFE_IDIOM_RE, " ").split(/\s+/).filter(Boolean).join(" "), steps = v2Norm(step).split(" ").filter(Boolean);
  if (!said) return false;
  if (unsure(said) || TYPED_REFUSE_RE.test(said)) return true;
  if (/\?\s*$/.test(String(words)) && !/\b(?:i approve|approved|i confirm|go ahead|please)\b/.test(said)) return true;
  const start = TYPED_NO_START_RE.exec(said);
  if (start && !steps.includes(start[0].replace(OPENERS_RE, "").split(" ")[0])) return true;
  if (!typedGrant(words, steps)) return true;
  const dont = TYPED_DONT_RE.exec(said);
  if (!dont) return false;
  const what = dont[2].trim().split(" ")[0]; // "yes, don't merge it" refuses; "yes, but don't touch X" and "yes, don't delete anything" are a yes with a limit
  return !dont[1] || !(/\b(?:but|and) $/.test(dont[1]) || /\b(?:anything|anyone)\b/.test(dont[2])) || !what || ["do", "approve", "merge", "run", "proceed", "go", "start"].includes(what) || steps.includes(what);
}
// { reading: "yes" | "conditional" | "no", condition }. The condition is given even beside a "no". `step` may also name the target.
// `approves`: the card marks this button as an approving one, so it need not open with a yes. `typed`: his typed words, not a button.
export function readYes(text, step = "", approves = false, typed = false) {
  let raw = String(text ?? "");
  for (const name of String(step ?? "").split(/\s+/)) { // a joined-up name such as restart-after-update is not a condition
    if (/\w[-_/:.#]\w/.test(name)) raw = raw.replace(new RegExp(`(?<![\\w-])${name.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![\\w-])`, "gi"), " it ");
  }
  let label = v2Norm(raw).replace(CARD_SAFE_IDIOM_RE, " ");
  if (approves) label = label.replace(MARKED_IDIOM_RE, " ");
  label = label.split(/\s+/).filter(Boolean).join(" ");
  const steps = v2Norm(step).split(" ").filter(Boolean);
  // "Tell me once it is done" in his typed words asks to hear back; it is not a condition. Any other condition still is.
  const asked = typed ? noReportBack(label).trim() : label;
  const found = COND_RE.exec(asked);
  const condition = found ? asked.slice(found.index) : "";
  const no = { reading: "no", condition };
  if (raw.includes("?") || !/[a-z]/.test(label) || CARD_NO_RE.test(label) || !(approves || CARD_YES_RE.test(label))) return no;
  if (unsure(label) || (typed ? typedRefused(raw, step) : /\byet\b/.test(label) || VAGUE_RE.test(label))) return no;
  if (!approves && !typed && !plainButton(found ? label.slice(0, found.index).trim() : label, steps)) return no;
  if ((label.match(REFUSE_RE) || []).some(w => !w.split(" ").every(x => steps.includes(x)))) return no;
  if (!approves && !condition && asked.split(" ").includes("once") && !ONCE_RE.test(label)) return no;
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
// The ways one text can be read: as it is, and with markdown, tags, links and joining marks taken out ("**Del**ete", "de-lete").
// null when letters outside a to z remain once accents are off, or letters are coded or spaced out: a look-alike could hide a word.
function tapReadings(t) {
  const raw = String(t ?? "").normalize("NFKC"), plain = raw.normalize("NFKD").replace(/[\p{Cf}\p{Mn}\p{Me}]/gu, "");
  if (/[^a-zA-Z\P{L}]|[\u{1F110}-\u{1F1FF}]/u.test(plain) || /&(?:#\w+|shy|zwj|zwnj|zerowidthspace);/i.test(plain) || /(?:^| )(?:[a-z] ){3,}[a-z](?: |$)/.test(v2Norm(plain))) return null;
  const bare = plain.replace(/<[^>]*>/g, "").replace(/\]\([^)]*\)/g, "").replace(/[*_`~\\[\]]/g, "");
  return [v2Norm(plain), v2Norm(bare), v2Norm(bare.replace(/(?<=[a-zA-Z])[-.\u00b7\/](?=[a-zA-Z])/g, ""))];
}
// Why a tap can't cover this task ("" when it can). Its title and description say what the run will do; the card's own question
// ("Run JOSA-1 on OpenClaw?") does not. Text that was not loaded refuses. An empty description must be null or "".
export function tapTaskProblem(issue) {
  if (!issue || typeof issue !== "object" || typeof issue.title !== "string" || !v2Norm(issue.title) || !(issue.description === null || typeof issue.description === "string")) return "task text missing";
  const text = [issue.title, issue.description ?? ""];
  return text.some(t => tapNever(t) || MONEY_RE.test(t.normalize("NFKC").toLowerCase()) || tapReadings(t).some(r => TASK_NEVER_RE.test(r))) || ownerOnlyV2(text, []) ? "the task itself needs his typed words" : "";
}
function tapNever(t) {
  const readings = tapReadings(t);
  return !readings || readings.some(r => TAP_NEVER_RE.test(r) || SEND_NEVER_RE.test(r));
}
function tapGuard(rec, request, hard) {
  const card = rec.kind === "card" ? rec.card : {};
  const tapped = rec.kind === "card" || (rec.relay && typeof rec.relay === "object" && rec.relay.kind !== "typed");
  const never = [card.option, card.question, rec.words, rec.question, request.question, request.target, request.step].some(t => t && tapNever(t))
    || ((request.step === "openclaw-run" || hasOwn(request, "issue")) && tapTaskProblem(request.issue) !== "");
  if ((tapped && (hard || rec.risk === "hard_line" || never))
    || (hard && TAP_WORDS_RE.test(v2Norm(rec.words)))) throw new V2Refused("hard-line-needs-typed-words");
}
function wordsGuard(rec, request, { said, now, ownerAccounts }) {
  const relayed = checkRelay(rec, ownerAccounts), isCard = rec.kind === "card", mark = isCard && hasOwn(rec.card, "approves") ? rec.card.approves === true : null;
  const { reading, condition } = readYes(isCard ? rec.card.option : rec.words, `${request.step} ${request.target}`, mark === true, !isCard);
  if (![null, true].includes(mark) || (reading === "no" && (isCard || relayed))) throw new V2Refused(isCard ? "card-not-affirmative" : "relay-not-affirmative");
  if (!isCard && typedRefused(rec.words, `${request.step} ${request.target}`)) throw new V2Refused("words-not-affirmative");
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

