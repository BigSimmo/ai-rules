function stripPrivateContent(content) {
  // A partial opener or unmatched opener hides the remainder. Track nesting so
  // an inner closing tag cannot expose an outer private block.
  const tags = /<\s*(\/?)\s*private\b[^>]*(?:>|$)/gi;
  let output = "", cursor = 0, depth = 0, match;
  while ((match = tags.exec(content)) !== null) {
    if (!match[1]) {
      if (depth === 0) {
        output += content.slice(cursor, match.index) + "[REDACTED]";
      }
      depth++;
    } else if (depth > 0) {
      depth--;
      if (depth === 0) cursor = tags.lastIndex;
    } else {
      output += content.slice(cursor, match.index);
      cursor = tags.lastIndex;
    }
  }
  return depth > 0 ? output : output + content.slice(cursor);
}
function sanitizeCaptureContent(content) {
  // Pure, deterministic, no logging or transport. Deliberately conservative for
  // explicit credential assignments; this is not a detector of arbitrary secrets.
  const credentialName = String.raw`\b(?:[A-Za-z][A-Za-z0-9]*[_-])*(?:password|passwd|pwd|passphrase|credentials?|secret|client[_ -]?secret|api[_ -]?key|access[_ -]?key|(?:access[_ -]?|refresh[_ -]?|auth[_ -]?)?token|authorization)\b`;
  return stripPrivateContent(content)
    .replace(new RegExp(credentialName + String.raw`["']?\s*:\s*[|>][-+]?[^\r\n]*\r?\n(?:[ \t]+[^\r\n]*(?:\r?\n|$))+`, "gi"), "[REDACTED]\n")
    .replace(/-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z0-9 ]*PRIVATE KEY-----|$)/g, "[REDACTED]")
    .replace(/\b[a-z][a-z0-9+.-]*:\/\/[^\s/@]+@[^\s<>"']*/gi, "[REDACTED]")
    .replace(/\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{8,}|(?:gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA|ASIA|sm_|sb_secret_|hf_|npm_|pypi-)[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{20,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b/g, "[REDACTED]")
    .replace(/--(?:password|passwd|pwd|passphrase|token|api-key|client-secret|credential)\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s]+)/gi, "[REDACTED]")
    // Standalone schemes require token-shaped data; assignment/header forms
    // remain covered below even when short or otherwise non-token-shaped.
    .replace(/\b(?:Bearer|Basic)\s+(?=[A-Za-z0-9+/_=.:-]{16,}(?![A-Za-z0-9+/_=.:-]))(?=[A-Za-z0-9+/_=.:-]*[0-9+/_=.:-]|(?=[A-Za-z0-9+/_=.:-]*[A-Z])(?=[A-Za-z0-9+/_=.:-]*[a-z]))[A-Za-z0-9+/_=.:-]+/gi, "[REDACTED]")
    .replace(new RegExp(String.raw`(["']?` + credentialName + String.raw`["']?\s*(?:[:=]|\bis\b)\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\r\n]*)`, "gi"), "$1[REDACTED]");
}

// Maintained repair source: ai-rules/curated-memory/runtime/codex-native-mode/privacy-policy.cjs.
// Runtime paths are selected through codex-app.load_workspace_dependencies.
function nativeInspectionPython() {
  const fs = require("node:fs"), path = require("node:path");
  const config = JSON.parse(fs.readFileSync(path.join(__dirname, "native-runtime.json"), "utf8"));
  const configured = config.python;
  if (typeof configured !== "string" || !/^C:\/Program Files\/WindowsApps\/OpenAI\.CodexPrimaryRuntime\.[^/]+\/dependencies\/python\/python\.exe$/i.test(configured.replace(/\\/g, "/")) || !fs.statSync(configured).isFile()) throw Error("Native inspection runtime unavailable");
  return configured;
}
let ephemeralAncestor;
function hasEphemeralAncestor() {
  if (ephemeralAncestor !== undefined) return ephemeralAncestor;
  if (process.platform !== "win32") return ephemeralAncestor = false;
  try {
    const path = require("node:path");
    const result = require("node:child_process").execFileSync(nativeInspectionPython(), [path.join(__dirname, "pilot-native-process-mode.py"), String(process.ppid)], {encoding:"utf8",timeout:3000,windowsHide:true,stdio:["ignore","pipe","ignore"]}).trim();
    ephemeralAncestor = result !== "REGULAR";
  } catch { ephemeralAncestor = true; }
  return ephemeralAncestor;
}

const CODEX_WRAPPER_TAG_RE = /^<(INSTRUCTIONS|environment_context|permissions instructions|collaboration_mode|turn_aborted|supermemory-(?:context|recall|containers)|cwd|shell|subagents)(?:\s[^>]*)?>/i;
function isHostInjectedBlock(text) {
  if (typeof text !== "string") return false;
  let rest = text.trim();
  while (rest.length > 0) {
    const agentsHeader = /^#\s*AGENTS\.md instructions[^\n]*\n+\s*(?=<INSTRUCTIONS(?:\s[^>]*)?>)/i.exec(rest);
    if (agentsHeader) { rest = rest.slice(agentsHeader[0].length); continue; }
    const tagMatch = CODEX_WRAPPER_TAG_RE.exec(rest);
    if (tagMatch) {
      const closeMatch = new RegExp("</" + tagMatch[1] + "\\s*>", "i").exec(rest.slice(tagMatch[0].length));
      if (!closeMatch) return false;
      rest = rest.slice(tagMatch[0].length + closeMatch.index + closeMatch[0].length).trimStart();
      continue;
    }
    const commentOpen = /^<!--\s*BEGIN:[^>]*-->/i.exec(rest);
    if (commentOpen) {
      const commentClose = /<!--\s*END:[^>]*-->/i.exec(rest.slice(commentOpen[0].length));
      if (!commentClose) return false;
      rest = rest.slice(commentOpen[0].length + commentClose.index + commentClose[0].length).trimStart();
      continue;
    }
    return false;
  }
  return true;
}
function stripQuotedCode(text) {
  if (typeof text !== "string") return "";
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`[^`\n]{1,200}`/g, " ");
}
function hasPrivateTagRaw(text) {
  return /<\s*private\b/i.test(stripQuotedCode(text));
}
function isPrivateSession(payload = {}) {
  const enabled = value => value === true || value === 1 || /^(true|1|yes|on)$/i.test(String(value));
  const objects = [payload, payload.session, payload.metadata, payload.session_meta].filter(x => x && typeof x === "object");
  return objects.some(x => { const raw = x.prompt || x.input || ""; return optedOut(stripQuotedCode(raw)) || hasPrivateTagRaw(raw); }) || objects.some(x => ["ephemeral", "temporary", "temporary_chat", "is_temporary", "incognito", "private", "privacy_mode"].some(k => enabled(x[k]))) || enabled(process.env.SUPERMEMORY_DISABLED) || hasEphemeralAncestor();
}
function optedOut(text) {
  if (typeof text !== "string") return false;
  const targetRef = String.raw`(?:(?:a\s+(?:record|copy|note)\s+of|(?:any\s+)?(?:details|notes|facts|parts|excerpts|information|data|context)\s+(?:from|of|in|about)|any\s+of)\s+)?(?:(?:our|this|the)\s+(?:chat|conversation|session|message|thread|above|following|last|next)\b|this\b(?!\s+(?:file|document|change|edit|code)\b)|what\s+(?:I|we)\b|that|it\b|these|those|anything|our\b|my\b|me\b)|(?:(?:our|this|the)\s+)?(?:chat|conversation|session|message|thread)(?:['\u2019]s)?\s+(?:details|notes|facts|information|data|context|content)\b|(?:(?:any|these|those)\s+)?(?:details|information|data)\s*(?:[.!]|$)`;
  const directDirective = new RegExp(
    String.raw`(?<!\b(?:I|they|he|she|it|who|which|that|agents?|Hermes|Codex|Claude|it\s+)\s+)\b(?:please\s+)?(?:(?:you|please(?:\s+(?:make|be)\s+sure)?|(?:make|be)\s+sure(?:\s+you)?)\s+(?:to\s+not|not\s+to)|do\s+not|don['\u2019]t|never)\s+(?:(?:remember|record|keep)\s+(?:this\b|${targetRef})|(?:store|save|capture)\s+(?:this\b(?!\s+(?:file|document|change|edit|code)\b)|(?:our|this|the)\s+(?:chat|conversation|session|message|information|data)\b|(?:it|anything)\s+(?:in|to)\s+(?:your\s+)?memory\b|${targetRef}))`,
    "i"
  );
  return directDirective.test(text) || /(?:^|[.!?\n]\s*|\bplease\s+)(?:do\s+not|don['\u2019]t)\s+(?:save|remember|store)\s*(?:[.!]|$)/i.test(text) || /^\s*(?:(?:this\s+(?:is|(?:chat|conversation)\s+is)|keep\s+this)\s+)?off\s+the\s+record\b/i.test(text);
}
let _patientFilterCache;
function loadPatientFilter() {
  if (_patientFilterCache !== undefined) return _patientFilterCache;
  const path = require("node:path");
  const candidates = [
    path.resolve(__dirname, "../../../patient-filter.mjs"),
    path.resolve("C:/Users/joshs/ai-rules/patient-filter.mjs"),
  ];
  for (const cand of candidates) {
    try {
      const mod = require(cand);
      if (mod && typeof mod.checkPatientData === "function" && typeof mod.checkObjectPatientData === "function") {
        return (_patientFilterCache = mod);
      }
    } catch { /* try next candidate */ }
  }
  return (_patientFilterCache = null);
}
function hasSharedFilterBlock(value) {
  const mod = loadPatientFilter();
  if (!mod) return true; // fail closed when shared filter is unavailable
  try {
    const tier = mod.PATIENT_WRITE_TIER || "paperclip_write";
    return Boolean(
      typeof value === "string"
        ? mod.checkPatientData(value, { tier }).blocked
        : mod.checkObjectPatientData(value, { tier }).blocked,
    );
  } catch {
    return true; // fail closed on filter error
  }
}
function excludedArguments(value) {
  if (hasSharedFilterBlock(value)) return true;
  if (typeof value === "string") return optedOut(value) || excludedContent(value);
  if (value && typeof value === "object") return Object.values(value).some(excludedArguments);
  return false;
}
function excludedContent(text) {
  if (typeof text !== "string") return false;
  if (hasSharedFilterBlock(text)) return true;
  // Conservative explicit labels retained alongside the shared core filter.
  return /(?:\b(?:patient|clinical|medical)\s+(?:information|data|record|notes?|history)\s*:|\b(?:raw\s+logs?|bulk\s+(?:transcript|repository))\s*:|^\s*\d{4}-\d\d-\d\d[T ][^\n]*\b(?:ERROR|WARN|DEBUG|INFO)\b)/im.test(text);
}
function safeRecall(text) {
  if (typeof text !== "string" || optedOut(text) || excludedContent(text)) return "";
  return sanitizeCaptureContent(text).trim();
}
function privateTranscript(path) {
  if (!path) return false;
  try {
    return require("node:fs").readFileSync(path, "utf8").split(/\r?\n/).some(line => {
      try { const row = JSON.parse(line); if (row.type === "session_meta" && isPrivateSession(row.payload || row)) return true;
        const payload = row.payload || {};
        if (row.type === "event_msg" && payload.type === "user_message") { const raw = payload.message || ""; return optedOut(stripQuotedCode(raw)) || hasPrivateTagRaw(raw); }
        if (row.type === "response_item" && payload.role === "user") { const parts = Array.isArray(payload.content) ? payload.content : []; return parts.some(x => { const raw = x && typeof x.text === "string" ? x.text : ""; if (!raw || isHostInjectedBlock(raw)) return false; return optedOut(stripQuotedCode(raw)) || hasPrivateTagRaw(raw); }); }
        return false; } catch { return false; }
    });
  } catch { return true; }
}
module.exports = {isPrivateSession, privateTranscript, safeRecall, excludedContent, sanitizeCaptureContent};

function sanitizeArguments(value) {
  if (typeof value === "string") return safeRecall(value);
  if (Array.isArray(value)) return value.map(sanitizeArguments);
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([k,v])=>[k,/^(?:password|passwd|pwd|secret|credentials?|api[_-]?key|(?:access[_-]?|refresh[_-]?|auth[_-]?)?token|authorization)$/i.test(k) ? "[REDACTED]" : sanitizeArguments(v)]));
  return value;
}
module.exports.sanitizeArguments = sanitizeArguments;
module.exports.hasEphemeralAncestor = hasEphemeralAncestor;

module.exports.excludedArguments = excludedArguments;
module.exports.optedOut = optedOut;
