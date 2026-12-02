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
    .replace(/\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{8,}|(?:gh[pousr]_|github_pat_|glpat-|xox[baprs]-|AKIA|ASIA|sm_|sb_secret_|hf_|npm_|pypi-)[A-Za-z0-9_-]{8,}|AIza[A-Za-z0-9_-]{20,}|ops_[A-Za-z0-9_+/=-]{40,}|(?:pk|sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+)\b/g, "[REDACTED]")
    .replace(/--(?:password|passwd|pwd|passphrase|token|api-key|client-secret|credential)\s+(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s]+)/gi, "[REDACTED]")
    // Standalone schemes require token-shaped data; assignment/header forms
    // remain covered below even when short or otherwise non-token-shaped.
    .replace(/\b(?:Bearer|Basic)\s+(?=[A-Za-z0-9+/_=.:-]{16,}(?![A-Za-z0-9+/_=.:-]))(?=[A-Za-z0-9+/_=.:-]*[0-9+/_=.:-]|(?=[A-Za-z0-9+/_=.:-]*[A-Z])(?=[A-Za-z0-9+/_=.:-]*[a-z]))[A-Za-z0-9+/_=.:-]+/gi, "[REDACTED]")
    .replace(new RegExp(String.raw`(["']?` + credentialName + String.raw`["']?\s*(?:[:=]|\bis\b)\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\r\n]*)`, "gi"), "$1[REDACTED]");
}

const CODEX_RUNTIME_PYTHON_RE = /^C:\/Program Files\/WindowsApps\/OpenAI\.CodexPrimaryRuntime\.[^/]+\/dependencies\/python\/python\.exe$/i;

function isValidCodexPython(candidate) {
  if (typeof candidate !== "string") return false;
  const normalized = candidate.replace(/\\/g, "/");
  if (!CODEX_RUNTIME_PYTHON_RE.test(normalized)) return false;
  try {
    return require("node:fs").statSync(normalized).isFile();
  } catch {
    return false;
  }
}

function emitRuntimeMissingAlert(detail) {
  if (process.env.CODEX_SKIP_RUNTIME_ALERT === "1") return;
  const fs = require("node:fs"), path = require("node:path");
  const stampFile = path.join(__dirname, "state", "runtime-alert.state.json");
  const now = Date.now();
  try {
    const prev = JSON.parse(fs.readFileSync(stampFile, "utf8"));
    if (prev && typeof prev.lastAlertMs === "number" && (now - prev.lastAlertMs) < 3600 * 1000) return;
  } catch {}
  try {
    fs.mkdirSync(path.dirname(stampFile), { recursive: true });
    const tmp = `${stampFile}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify({ lastAlertMs: now, detail: String(detail || "") }), "utf8");
    fs.renameSync(tmp, stampFile);
  } catch {}
  try {
    const hhmm = new Date().toTimeString().slice(0, 5);
    const msg = `AMBER: Codex Supermemory runtime missing. Where: OpenAI.CodexPrimaryRuntime* not found (${String(detail || "unavailable").slice(0, 120)}). Since: ${hhmm}. What to do: Check Codex Desktop AppX install or native-runtime.json.`;
    const notifyPath = process.env.CODEX_NOTIFY_JOSH_PATH || "C:\\Users\\joshs\\AppData\\Local\\hermes\\pc-control\\notify-josh.ps1";
    require("node:child_process").execFileSync(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", notifyPath, msg],
      { encoding: "utf8", timeout: 3000, windowsHide: true, stdio: ["ignore", "ignore", "ignore"] }
    );
  } catch {}
}

function resolveCodexRuntimePython() {
  if (process.platform !== "win32") return null;
  if (process.env.CODEX_MOCK_APPX_LOCATION) {
    const cand = `${String(process.env.CODEX_MOCK_APPX_LOCATION).replace(/\\/g, "/").replace(/\/+$/, "")}/dependencies/python/python.exe`;
    return isValidCodexPython(cand) ? cand : null;
  }
  const { execFileSync } = require("node:child_process");
  const parseVer = s => {
    const m = /_(\d+)\.(\d+)\.(\d+)\.(\d+)_/.exec(s);
    return m ? m.slice(1).map(Number) : [0, 0, 0, 0];
  };
  const cmpVerDesc = (a, b) => {
    const va = parseVer(a), vb = parseVer(b);
    for (let i = 0; i < 4; i++) if (vb[i] !== va[i]) return vb[i] - va[i];
    return 0;
  };
  try {
    const baseKey = "HKCU\\Software\\Classes\\Local Settings\\Software\\Microsoft\\Windows\\CurrentVersion\\AppModel\\Repository\\Packages";
    const keysOut = execFileSync("reg.exe", ["query", baseKey, "/f", "OpenAI.CodexPrimaryRuntime", "/k"], { encoding: "utf8", timeout: 10000, windowsHide: true, stdio: ["ignore", "pipe", "ignore"] });
    const matches = keysOut.split(/\r?\n/).map(l => l.trim()).filter(l => /\\OpenAI\.CodexPrimaryRuntime\./i.test(l)).sort(cmpVerDesc);
    for (const subkey of matches) {
      try {
        const valOut = execFileSync("reg.exe", ["query", subkey, "/v", "PackageRootFolder"], { encoding: "utf8", timeout: 5000, windowsHide: true, stdio: ["ignore", "pipe", "ignore"] });
        const m = /PackageRootFolder\s+REG_SZ\s+(.+)/i.exec(valOut);
        if (m) {
          const cand = `${m[1].trim().replace(/\\/g, "/").replace(/\/+$/, "")}/dependencies/python/python.exe`;
          if (isValidCodexPython(cand)) return cand;
        }
      } catch {}
    }
  } catch {}
  try {
    const psCmd = "$p = Get-AppxPackage OpenAI.CodexPrimaryRuntime* | Sort-Object { try { [version]$_.Version } catch { [version]'0.0.0.0' } } -Descending | Select-Object -First 1; if ($p -and $p.InstallLocation) { Write-Output $p.InstallLocation }";
    const loc = execFileSync(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", psCmd],
      { encoding: "utf8", timeout: 10000, windowsHide: true, stdio: ["ignore", "pipe", "ignore"] }
    ).trim();
    if (!loc) return null;
    const cand = `${loc.replace(/\\/g, "/").replace(/\/+$/, "")}/dependencies/python/python.exe`;
    return isValidCodexPython(cand) ? cand : null;
  } catch {
    return null;
  }
}

function nativeInspectionPython(runtimeFile = process.env.CODEX_NATIVE_RUNTIME_JSON || require("node:path").join(__dirname, "native-runtime.json")) {
  const fs = require("node:fs");
  let config = {};
  try {
    config = JSON.parse(fs.readFileSync(runtimeFile, "utf8"));
  } catch {}
  const configured = config && typeof config.python === "string" ? config.python.replace(/\\/g, "/") : "";
  if (isValidCodexPython(configured)) return configured;

  const discovered = resolveCodexRuntimePython();
  if (discovered) {
    try {
      const next = {
        ...(config && typeof config === "object" && !Array.isArray(config) ? config : {}),
        selectedBy: (config && config.selectedBy) || "codex-app.load_workspace_dependencies",
        python: discovered,
      };
      const tmp = `${runtimeFile}.${process.pid}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify(next, null, 2), "utf8");
      fs.renameSync(tmp, runtimeFile);
    } catch {}
    return discovered;
  }
  emitRuntimeMissingAlert(configured || "native-runtime.json missing");
  throw Error("Native inspection runtime unavailable");
}
let ephemeralAncestor;
const ANCESTOR_TIMEOUT_MS = 8000;
const SESSION_CACHE_TTL_MS = 12 * 3600 * 1000;
const CACHE_REUSE_EVENTS = new Set(["UserPromptSubmit", "PreToolUse", "Stop"]);
function sessionPrivacyCachePath(sessionId) {
  if (typeof sessionId !== "string" || !sessionId.trim()) return null;
  const crypto = require("node:crypto");
  const path = require("node:path");
  const hash = crypto.createHash("sha256").update(sessionId.trim()).digest("hex").slice(0, 32);
  return path.join(__dirname, "state", `privacy-${hash}.json`);
}
function readCachedRegular(sessionId) {
  const cacheFile = sessionPrivacyCachePath(sessionId);
  if (!cacheFile) return false;
  try {
    const data = JSON.parse(require("node:fs").readFileSync(cacheFile, "utf8"));
    return Boolean(data && data.mode === "REGULAR" && typeof data.at === "number" && (Date.now() - data.at) >= 0 && (Date.now() - data.at) < SESSION_CACHE_TTL_MS);
  } catch {
    return false;
  }
}
function writeSessionRegularCache(sessionId, isRegular) {
  const cacheFile = sessionPrivacyCachePath(sessionId);
  if (!cacheFile) return;
  const fs = require("node:fs");
  const path = require("node:path");
  try {
    if (!isRegular) {
      if (typeof fs.unlinkSync === "function") fs.unlinkSync(cacheFile);
      return;
    }
    if (typeof fs.mkdirSync === "function" && typeof fs.writeFileSync === "function") {
      fs.mkdirSync(path.dirname(cacheFile), { recursive: true });
      const tmp = `${cacheFile}.${process.pid}.tmp`;
      fs.writeFileSync(tmp, JSON.stringify({ mode: "REGULAR", at: Date.now() }), { encoding: "utf8", mode: 0o600 });
      if (typeof fs.renameSync === "function") fs.renameSync(tmp, cacheFile);
      else fs.writeFileSync(cacheFile, JSON.stringify({ mode: "REGULAR", at: Date.now() }), { encoding: "utf8", mode: 0o600 });
    }
  } catch {}
}
function hasEphemeralAncestor(payload = {}) {
  const sid = typeof payload?.session_id === "string" ? payload.session_id.trim() : "";
  const ev = typeof payload?.hook_event_name === "string" ? payload.hook_event_name : "";
  if (sid && CACHE_REUSE_EVENTS.has(ev) && readCachedRegular(sid)) {
    return false;
  }
  if (ephemeralAncestor !== undefined) return ephemeralAncestor;
  if (process.platform !== "win32") return ephemeralAncestor = true;
  try {
    const path = require("node:path");
    const result = require("node:child_process").execFileSync(nativeInspectionPython(), [path.join(__dirname, "native-process-mode.py"), String(process.ppid)], {encoding:"utf8",timeout:ANCESTOR_TIMEOUT_MS,windowsHide:true,stdio:["ignore","pipe","ignore"]}).trim();
    ephemeralAncestor = result !== "REGULAR";
  } catch { ephemeralAncestor = true; }
  if (sid && ev === "SessionStart") {
    writeSessionRegularCache(sid, !ephemeralAncestor);
  }
  return ephemeralAncestor;
}

function stripInjectedWrappers(text) {
  if (typeof text !== "string") return "";
  return text
    .replace(/<system-reminder\b[^>]*>[\s\S]*?<\/system-reminder>/gi, "")
    .replace(/<supermemory-(?:context|recall|containers)\b[^>]*>[\s\S]*?<\/supermemory-(?:context|recall|containers)>/gi, "")
    .replace(/<environment_context\b[^>]*>[\s\S]*?<\/environment_context>/gi, "")
    .replace(/<INSTRUCTIONS\b[^>]*>[\s\S]*?<\/INSTRUCTIONS>/gi, "")
    .replace(/<(?:cwd|shell|permissions instructions|collaboration_mode|turn_aborted|subagents)\b[^>]*>[\s\S]*?<\/(?:cwd|shell|permissions instructions|collaboration_mode|turn_aborted|subagents)>/gi, "")
    .replace(/<!--\s*BEGIN:[^>]*-->[\s\S]*?<!--\s*END:[^>]*-->/gi, "")
    .replace(/^\s*#\s*AGENTS\.md instructions[^\n]*\n*/gim, "");
}
function stripQuotedCode(text) {
  if (typeof text !== "string") return "";
  return text
    .replace(/```[\s\S]*?```/g, " ")
    .replace(/`[^`\n]{1,200}`/g, " ");
}
function hasPrivateTag(text) {
  return /<\s*private\b/i.test(stripQuotedCode(stripInjectedWrappers(text)));
}
function isPrivateSession(payload = {}) {
  const enabled = value => value === true || value === 1 || /^(true|1|yes|on)$/i.test(String(value));
  const objects = [payload, payload.session, payload.metadata, payload.session_meta].filter(x => x && typeof x === "object");
  return objects.some(x => optedOut(stripQuotedCode(stripInjectedWrappers(x.prompt || x.input || "")))) || objects.some(x => ["ephemeral", "temporary", "temporary_chat", "is_temporary", "incognito", "private", "privacy_mode"].some(k => enabled(x[k]))) || enabled(process.env.SUPERMEMORY_DISABLED) || hasEphemeralAncestor(payload);
}
function optedOut(text) {
  if (typeof text !== "string") return false;
  return /(?<!\b(?:I|they|he|she|it|who|which|that|agents?|Hermes|Codex|Claude|it\s+)\s+)\b(?:please\s+)?(?:(?:you|please(?:\s+(?:make|be)\s+sure)?|(?:make|be)\s+sure(?:\s+you)?)\s+(?:to\s+not|not\s+to)|do\s+not|don['\u2019]t|never)\s+(?:(?:remember|record|keep)\s+(?:a\s+(?:record|copy|note)\s+of\s+)?(?:any\s+of\s+)?(?:this|that|it\b|these|those|anything|what\s+(?:I|we)\b|our\b|my\b|me\b|the\s+(?:chat|conversation|session|message|thread|above|following|last|next)\b)|(?:store|save|capture)\s+(?:this\b(?!\s+(?:file|document|change|edit|code)\b)|(?:our|this|the)\s+(?:chat|conversation|session|message|information|data)\b|(?:it|anything)\s+(?:in|to)\s+(?:your\s+)?memory\b|(?:a\s+(?:record|copy|note)\s+of\s+)?(?:any\s+of\s+)?(?:that|it\b|these|those|anything|what\s+(?:I|we)\b|our\b|my\b|me\b|the\s+(?:chat|conversation|session|message|thread|above|following|last|next)\b)))|(?:^|[.!?\n]\s*|\bplease\s+)(?:do\s+not|don['\u2019]t)\s+(?:save|remember|store)\s*(?:[.!]|$)/i.test(text) || /^\s*(?:(?:this\s+(?:is|(?:chat|conversation)\s+is)|keep\s+this)\s+)?off\s+the\s+record\b/i.test(text);
}
function excludedArguments(value) {
  if (typeof value === "string") return optedOut(value) || excludedContent(value);
  if (value && typeof value === "object") return Object.values(value).some(excludedArguments);
  return false;
}
function excludedContent(text) {
  // Conservative explicit labels only. No claim to detect unlabelled patient data.
  return /(?:\b(?:raw\s+logs?|bulk\s+(?:transcript|repository))\s*:|^\s*\d{4}-\d\d-\d\d[T ][^\n]*\b(?:ERROR|WARN|DEBUG|INFO)\b|@health\.wa\.gov\.au|\b(?:UMRN|MRN|URN)\s*[:#]?\s*\d{5,}\b|\bops_[A-Za-z0-9_+/=-]{40,}|\b(?:pk|sk|rk)_live_[A-Za-z0-9]{16,})/im.test(text); // F24/F32 (lane Q/S, 22 Nov 2026)
}
function safeRecall(text) {
  if (typeof text !== "string" || optedOut(text) || excludedContent(text)) return "";
  return sanitizeCaptureContent(text).trim();
}
function transcriptLineIsPrivate(line) {
  try {
    const row = JSON.parse(line);
    if (row.type === "session_meta" && isPrivateSession(row.payload || row)) return true;
    const payload = row.payload || {};
    if (row.type === "event_msg" && payload.type === "user_message") {
      const visible = stripInjectedWrappers(payload.message || "");
      return optedOut(stripQuotedCode(visible)) || hasPrivateTag(visible);
    }
    if (row.type === "response_item" && payload.role === "user") {
      const raw = (payload.content || []).map(x => x.text || "").join("");
      const visible = stripInjectedWrappers(raw);
      return optedOut(stripQuotedCode(visible)) || hasPrivateTag(visible);
    }
    return false;
  } catch {
    return false;
  }
}
function transcriptCachePath(transcriptPath) {
  const crypto = require("node:crypto");
  const path = require("node:path");
  const resolved = path.resolve(String(transcriptPath));
  const hash = crypto.createHash("sha256").update(resolved).digest("hex").slice(0, 32);
  return path.join(__dirname, "state", `transcript-${hash}.json`);
}
function readTranscriptCache(cacheFile) {
  try {
    const data = JSON.parse(require("node:fs").readFileSync(cacheFile, "utf8"));
    if (
      data &&
      typeof data === "object" &&
      typeof data.size === "number" &&
      typeof data.mtimeMs === "number" &&
      typeof data.offset === "number" &&
      typeof data.isPrivate === "boolean"
    ) {
      return data;
    }
  } catch {}
  return null;
}
function writeTranscriptCache(cacheFile, record) {
  const fs = require("node:fs");
  const path = require("node:path");
  try {
    if (typeof fs.mkdirSync !== "function" || typeof fs.writeFileSync !== "function") return;
    fs.mkdirSync(path.dirname(cacheFile), { recursive: true });
    const tmp = `${cacheFile}.${process.pid}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(record), { encoding: "utf8", mode: 0o600 });
    if (typeof fs.renameSync === "function") fs.renameSync(tmp, cacheFile);
    else fs.writeFileSync(cacheFile, JSON.stringify(record), { encoding: "utf8", mode: 0o600 });
  } catch {}
}
function privateTranscript(transcriptPath) {
  if (!transcriptPath) return false;
  const fs = require("node:fs");
  try {
    const st = typeof fs.statSync === "function" ? fs.statSync(transcriptPath) : null;
    if (!st || typeof st.size !== "number" || typeof st.mtimeMs !== "number" || typeof fs.openSync !== "function" || typeof fs.readSync !== "function") {
      return fs.readFileSync(transcriptPath, "utf8").split(/\r?\n/).some(transcriptLineIsPrivate);
    }
    const cacheFile = transcriptCachePath(transcriptPath);
    const cached = readTranscriptCache(cacheFile);
    const sameInode = typeof st.ino !== "number" || cached === null || typeof cached.ino !== "number" || cached.ino === st.ino;
    const truncatedOrRotated = cached !== null && (!sameInode || st.size < cached.size || st.size < cached.offset);

    if (cached && !truncatedOrRotated) {
      if (cached.size === st.size && cached.mtimeMs === st.mtimeMs) {
        return cached.isPrivate;
      }
      if (cached.isPrivate) {
        writeTranscriptCache(cacheFile, { size: st.size, mtimeMs: st.mtimeMs, ino: st.ino, offset: cached.offset, isPrivate: true });
        return true;
      }
    }

    const startOffset = (cached && !truncatedOrRotated) ? cached.offset : 0;
    const toRead = st.size - startOffset;
    let isPrivate = false;
    let nextOffset = startOffset;

    if (toRead > 0) {
      const fd = fs.openSync(transcriptPath, "r");
      try {
        const buf = Buffer.allocUnsafe(toRead);
        let totalRead = 0;
        while (totalRead < toRead) {
          const n = fs.readSync(fd, buf, totalRead, toRead - totalRead, startOffset + totalRead);
          if (n <= 0) {
            return true;
          }
          totalRead += n;
        }
        const chunk = buf.toString("utf8");
        const lastNewlineByte = buf.lastIndexOf(0x0a);
        nextOffset = lastNewlineByte >= 0 ? startOffset + lastNewlineByte + 1 : startOffset;
        isPrivate = chunk.split(/\r?\n/).some(transcriptLineIsPrivate);
      } finally {
        try { if (typeof fs.closeSync === "function") fs.closeSync(fd); } catch {}
      }
    }

    writeTranscriptCache(cacheFile, {
      size: st.size,
      mtimeMs: st.mtimeMs,
      ino: st.ino,
      offset: nextOffset,
      isPrivate,
    });
    return isPrivate;
  } catch {
    return true;
  }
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

module.exports.nativeInspectionPython = nativeInspectionPython;
module.exports.resolveCodexRuntimePython = resolveCodexRuntimePython;
