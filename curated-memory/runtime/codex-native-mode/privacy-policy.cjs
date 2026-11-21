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
    const result = require("node:child_process").execFileSync(nativeInspectionPython(), [path.join(__dirname, "native-process-mode.py"), String(process.ppid)], {encoding:"utf8",timeout:3000,windowsHide:true,stdio:["ignore","pipe","ignore"]}).trim();
    ephemeralAncestor = result !== "REGULAR";
  } catch { ephemeralAncestor = true; }
  return ephemeralAncestor;
}

function isPrivateSession(payload = {}) {
  const enabled = value => value === true || value === 1 || /^(true|1|yes|on)$/i.test(String(value));
  const objects = [payload, payload.session, payload.metadata, payload.session_meta].filter(x => x && typeof x === "object");
  return objects.some(x => optedOut(x.prompt || x.input || "")) || objects.some(x => ["ephemeral", "temporary", "temporary_chat", "is_temporary", "incognito", "private", "privacy_mode"].some(k => enabled(x[k]))) || enabled(process.env.SUPERMEMORY_DISABLED) || hasEphemeralAncestor();
}
function optedOut(text) {
  if (typeof text !== "string") return false;
  return /\b(?:please\s+)?(?:do\s+not|don['�]t|never)\s+(?:remember\b|(?:store|save|capture)\s+(?:this\b(?!\s+(?:file|document|change|edit|code)\b)|(?:our|this|the)\s+(?:chat|conversation|session|message|information|data)\b|(?:it|anything)\s+(?:in|to)\s+(?:your\s+)?memory\b))/i.test(text) || /^\s*(?:(?:this\s+(?:is|(?:chat|conversation)\s+is)|keep\s+this)\s+)?off\s+the\s+record\b/i.test(text);
}
function excludedArguments(value) {
  if (typeof value === "string") return optedOut(value) || excludedContent(value);
  if (value && typeof value === "object") return Object.values(value).some(excludedArguments);
  return false;
}
function excludedContent(text) {
  // Conservative explicit labels only. No claim to detect unlabelled patient data.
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
        if (row.type === "event_msg" && payload.type === "user_message") return optedOut(payload.message) || /<\s*private\b/i.test(payload.message || "");
        if (row.type === "response_item" && payload.role === "user") { const text = (payload.content || []).map(x=>x.text||"").join(""); return optedOut(text) || /<\s*private\b/i.test(text); }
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
