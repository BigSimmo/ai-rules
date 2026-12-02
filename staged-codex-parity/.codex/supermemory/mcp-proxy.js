#!/usr/bin/env node
const localPrivacy = require("./privacy-policy.cjs");
"use strict";
var __create = Object.create;
var __defProp = Object.defineProperty;
var __getOwnPropDesc = Object.getOwnPropertyDescriptor;
var __getOwnPropNames = Object.getOwnPropertyNames;
var __getProtoOf = Object.getPrototypeOf;
var __hasOwnProp = Object.prototype.hasOwnProperty;
var __esm = (fn, res) => function __init() {
  return fn && (res = (0, fn[__getOwnPropNames(fn)[0]])(fn = 0)), res;
};
var __copyProps = (to, from, except, desc) => {
  if (from && typeof from === "object" || typeof from === "function") {
    for (let key of __getOwnPropNames(from))
      if (!__hasOwnProp.call(to, key) && key !== except)
        __defProp(to, key, { get: () => from[key], enumerable: !(desc = __getOwnPropDesc(from, key)) || desc.enumerable });
  }
  return to;
};
var __toESM = (mod, isNodeMode, target) => (target = mod != null ? __create(__getProtoOf(mod)) : {}, __copyProps(
  // If the importer is in node compatibility mode or this is not an ESM
  // file that has been converted to a CommonJS file using a Babel-
  // compatible transform (i.e. "__esModule" has not been set), then set
  // "default" to the CommonJS "module.exports" for node compatibility.
  isNodeMode || !mod || !mod.__esModule ? __defProp(target, "default", { value: mod, enumerable: true }) : target,
  mod
));

// src/version.ts
var init_version = __esm({
  "src/version.ts"() {
    "use strict";
  }
});

// src/services/openUrl.ts
var init_openUrl = __esm({
  "src/services/openUrl.ts"() {
    "use strict";
  }
});

// src/services/auth.ts
function isAuthRequired(error) {
  return error instanceof AuthError && error.code === "AUTH_REQUIRED";
}
function authRequired() {
  return new AuthError(
    "Supermemory authentication required. Run `npx codex-supermemory login`.",
    "AUTH_REQUIRED"
  );
}
function readJson(file) {
  try {
    const value = JSON.parse(fs.readFileSync(file, "utf-8"));
    return value && typeof value === "object" && !Array.isArray(value) ? value : null;
  } catch {
    return null;
  }
}
function loadCredentialData() {
  const data = readJson(CREDENTIALS_FILE);
  return data?.type === "oauth" || data?.apiKey ? data : null;
}
function loadCredentials() {
  const data = loadCredentialData();
  return data?.type === "oauth" ? void 0 : data?.apiKey;
}
function writeJson(file, data) {
  fs.mkdirSync(SUPERMEMORY_DIR, { recursive: true, mode: 448 });
  const temporary = `${file}.${(0, import_node_crypto.randomUUID)()}.tmp`;
  try {
    fs.writeFileSync(temporary, JSON.stringify(data, null, 2), { mode: 384, flag: "wx" });
    fs.renameSync(temporary, file);
  } finally {
    fs.rmSync(temporary, { force: true });
  }
}
function recoverAbandonedLock() {
  let recovery;
  let linked = false;
  try {
    const original = fs.statSync(LOCK_FILE);
    recovery = `${LOCK_FILE}.${original.dev}.${original.ino}.recovery`;
    fs.linkSync(LOCK_FILE, recovery);
    linked = true;
    const snapshot = fs.statSync(recovery);
    if (snapshot.ino !== original.ino || snapshot.dev !== original.dev) return;
    const owner = readJson(recovery);
    let abandoned = false;
    if (owner && Number.isInteger(owner.pid) && owner.pid > 0) {
      try {
        process.kill(owner.pid, 0);
      } catch (error) {
        abandoned = error.code === "ESRCH";
      }
    } else {
      abandoned = Date.now() - snapshot.mtimeMs > 10 * 6e4;
    }
    if (abandoned) {
      const current = fs.statSync(LOCK_FILE);
      if (current.ino === original.ino && current.dev === original.dev) fs.unlinkSync(LOCK_FILE);
    }
  } catch (error) {
    if (!["ENOENT", "EEXIST"].includes(error.code ?? "")) throw error;
  } finally {
    if (linked && recovery) fs.rmSync(recovery, { force: true });
  }
}
async function withAuthLock(action, timeoutMs) {
  fs.mkdirSync(SUPERMEMORY_DIR, { recursive: true, mode: 448 });
  const deadline = Date.now() + timeoutMs;
  let descriptor;
  while (descriptor === void 0) {
    try {
      descriptor = fs.openSync(LOCK_FILE, "wx", 384);
    } catch (error) {
      if (error.code !== "EEXIST") throw error;
      recoverAbandonedLock();
      if (Date.now() >= deadline) throw new Error("Supermemory authentication is busy. Try again.");
      await new Promise((resolve) => setTimeout(resolve, 50));
    }
  }
  try {
    fs.writeFileSync(descriptor, JSON.stringify({ pid: process.pid }));
    return await action(Math.max(1, deadline - Date.now()));
  } finally {
    fs.closeSync(descriptor);
    fs.rmSync(LOCK_FILE, { force: true });
  }
}
function secureUrl(value) {
  const url = new URL(value);
  const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.username || url.password || url.hash || url.search || url.protocol !== "https:" && !(url.protocol === "http:" && loopback)) {
    throw new Error("OAuth requires HTTPS (HTTP is allowed only for loopback development).");
  }
  return url.toString().replace(/\/+$/, "");
}
function getOAuthConfig(baseUrl, mcpUrl) {
  const apiBaseUrl = secureUrl(baseUrl);
  return {
    apiBaseUrl,
    issuer: secureUrl(process.env.SUPERMEMORY_OAUTH_ISSUER || `${apiBaseUrl}/api/auth`),
    resource: secureUrl(mcpUrl)
  };
}
function sameConfig(credentials, config) {
  return credentials?.apiBaseUrl === config.apiBaseUrl && credentials?.issuer === config.issuer && credentials?.resource === config.resource;
}
function issuerEndpoint(value, issuer) {
  const endpoint = secureUrl(value);
  if (new URL(endpoint).origin !== new URL(issuer).origin) {
    throw new Error("OAuth endpoint does not belong to the configured issuer.");
  }
  return endpoint;
}
async function oauthRequest(url, options) {
  const response = await fetch(url, { ...options, redirect: "error" });
  const body = await response.json().catch(() => null);
  const data = body && typeof body === "object" ? body : {};
  if (!response.ok) {
    const code = ["invalid_grant", "invalid_client", "access_denied"].includes(String(data.error)) ? String(data.error) : "oauth_request_failed";
    throw new AuthError(
      `Supermemory authorization failed (${code}, HTTP ${response.status}).`,
      code
    );
  }
  return data;
}
async function exchangeToken(client, parameters, signal, previous) {
  const data = await oauthRequest(issuerEndpoint(client.tokenEndpoint, client.issuer), {
    method: "POST",
    signal,
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: new URLSearchParams({
      client_id: client.clientId,
      resource: client.resource,
      ...parameters
    })
  });
  const refreshToken = data.refresh_token ?? previous?.refreshToken;
  if (typeof data.access_token !== "string" || !data.access_token || typeof data.token_type !== "string" || data.token_type.toLowerCase() !== "bearer" || typeof data.expires_in !== "number" || !Number.isFinite(data.expires_in) || data.expires_in <= 0 || typeof refreshToken !== "string" || !refreshToken) {
    throw new Error("OAuth returned an invalid token response.");
  }
  signal.throwIfAborted();
  writeJson(CREDENTIALS_FILE, {
    ...client,
    type: "oauth",
    accessToken: data.access_token,
    refreshToken,
    expiresAt: Date.now() + data.expires_in * 1e3,
    savedAt: (/* @__PURE__ */ new Date()).toISOString()
  });
  fs.rmSync(LOGGED_OUT_FILE, { force: true });
  return data.access_token;
}
function refreshCredentials(config) {
  if (pendingRefresh) return pendingRefresh;
  const refresh = withAuthLock(async (remaining) => {
    const credentials = loadCredentialData();
    if (credentials?.type !== "oauth" || !sameConfig(credentials, config)) throw authRequired();
    if (credentials.accessToken && credentials.expiresAt > Date.now() + REFRESH_SKEW)
      return credentials.accessToken;
    if (!credentials.refreshToken) throw authRequired();
    try {
      return await exchangeToken(
        credentials,
        {
          grant_type: "refresh_token",
          refresh_token: credentials.refreshToken
        },
        AbortSignal.timeout(remaining),
        credentials
      );
    } catch (error) {
      if (error instanceof AuthError && ["invalid_grant", "invalid_client"].includes(error.code)) {
        const { accessToken: _access, refreshToken: _refresh, ...registration } = credentials;
        writeJson(CREDENTIALS_FILE, registration);
        if (error.code === "invalid_client") fs.rmSync(CLIENT_FILE, { force: true });
        throw authRequired();
      }
      throw error;
    }
  }, REFRESH_REQUEST_TIMEOUT).finally(() => {
    pendingRefresh = null;
  });
  refresh.catch(() => {
  });
  pendingRefresh = refresh;
  return refresh;
}
function waitFor(promise, timeoutMs) {
  let timer;
  const expired = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const error = new AuthError("Supermemory token refresh is still in progress.", "AUTH_PENDING");
      error.name = "TimeoutError";
      reject(error);
    }, timeoutMs);
  });
  return Promise.race([promise, expired]).finally(() => clearTimeout(timer));
}
async function getAccessToken(config, timeoutMs = REFRESH_TIMEOUT) {
  const saved = loadCredentialData();
  if (saved?.type !== "oauth" || !sameConfig(saved, config)) throw authRequired();
  if (saved.accessToken && saved.expiresAt > Date.now() + REFRESH_SKEW) return saved.accessToken;
  return waitFor(refreshCredentials(config), timeoutMs);
}
async function settleAuth() {
  while (pendingRefresh) {
    await pendingRefresh.catch(() => {
    });
  }
}
var fs, import_node_path, import_node_os, import_node_crypto, SUPERMEMORY_DIR, CREDENTIALS_FILE, CLIENT_FILE, LOCK_FILE, LOGGED_OUT_FILE, AUTH_PORT, REDIRECT_URI, REFRESH_TIMEOUT, REFRESH_REQUEST_TIMEOUT, REFRESH_SKEW, configuredAuthTimeout, AUTH_TIMEOUT, AuthError, pendingRefresh;
var init_auth = __esm({
  "src/services/auth.ts"() {
    "use strict";
    fs = __toESM(require("node:fs"), 1);
    import_node_path = require("node:path");
    import_node_os = require("node:os");
    import_node_crypto = require("node:crypto");
    init_version();
    init_openUrl();
    SUPERMEMORY_DIR = (0, import_node_path.join)((0, import_node_os.homedir)(), ".codex", "supermemory");
    CREDENTIALS_FILE = (0, import_node_path.join)(SUPERMEMORY_DIR, "credentials.json");
    CLIENT_FILE = (0, import_node_path.join)(SUPERMEMORY_DIR, "oauth-client.json");
    LOCK_FILE = (0, import_node_path.join)(SUPERMEMORY_DIR, "auth.lock");
    LOGGED_OUT_FILE = (0, import_node_path.join)(SUPERMEMORY_DIR, ".logged-out");
    AUTH_PORT = 19877;
    REDIRECT_URI = `http://127.0.0.1:${AUTH_PORT}/callback`;
    REFRESH_TIMEOUT = 3e3;
    REFRESH_REQUEST_TIMEOUT = 1e4;
    REFRESH_SKEW = 6e4;
    configuredAuthTimeout = Number(process.env.SUPERMEMORY_AUTH_TIMEOUT);
    AUTH_TIMEOUT = Number.isFinite(configuredAuthTimeout) && configuredAuthTimeout > 0 ? configuredAuthTimeout : 5 * 6e4;
    AuthError = class extends Error {
      constructor(message, code) {
        super(message);
        this.code = code;
      }
    };
    pendingRefresh = null;
  }
});

// src/config.ts
function loadRawConfig() {
  if ((0, import_node_fs.existsSync)(CONFIG_FILE)) {
    try {
      const content = (0, import_node_fs.readFileSync)(CONFIG_FILE, "utf-8");
      return { config: JSON.parse(content), existed: true };
    } catch {
      return { config: {}, existed: true };
    }
  }
  return { config: {}, existed: false };
}
function resolveCaptureEveryNTurns(config) {
  if (config.captureEveryNTurns !== void 0) return config.captureEveryNTurns;
  if (config.autoSaveEveryTurns !== void 0) return config.autoSaveEveryTurns;
  if (configExisted) return 3;
  return DEFAULTS.captureEveryNTurns;
}
function resolveRecallMode(config) {
  if (["direct", "off", "advisory"].includes(config.recallMode ?? "")) {
    return config.recallMode;
  }
  if (config.autoRecallEveryPrompt !== void 0) {
    return config.autoRecallEveryPrompt ? "direct" : "off";
  }
  return DEFAULTS.recallMode;
}
function getApiKey() {
  if (process.env.SUPERMEMORY_CODEX_API_KEY) return process.env.SUPERMEMORY_CODEX_API_KEY;
  if (fileConfig.apiKey) return fileConfig.apiKey;
  return loadCredentials();
}
async function getAuthToken(timeoutMs, apiBaseUrl) {
  const apiKey = getApiKey();
  if (apiKey) return apiKey;
  if (loadCredentialData()?.type !== "oauth") throw authRequired();
  return getAccessToken(getOAuthConfig(apiBaseUrl ?? getBaseUrl(), getMcpUrl()), timeoutMs);
}
function normalizeBaseUrl(baseUrl) {
  if (typeof baseUrl !== "string" || !baseUrl.trim()) return null;
  const trimmed = baseUrl.trim();
  try {
    const url = new URL(trimmed);
    if (url.protocol !== "http:" && url.protocol !== "https:") return null;
    return trimmed;
  } catch {
    return null;
  }
}
function getBaseUrl() {
  const configured = process.env.SUPERMEMORY_API_URL || process.env.SUPERMEMORY_BASE_URL || fileConfig.baseUrl || loadCredentialData()?.apiBaseUrl || DEFAULT_BASE_URL;
  const normalized = normalizeBaseUrl(configured);
  if (!normalized) {
    throw new Error("Invalid baseUrl: expected an absolute http(s) URL");
  }
  return normalized;
}
function getMcpUrl() {
  if (process.env.SUPERMEMORY_MCP_URL) {
    const configured = normalizeBaseUrl(process.env.SUPERMEMORY_MCP_URL);
    if (!configured) throw new Error("Invalid SUPERMEMORY_MCP_URL");
    return configured;
  }
  const api = new URL(getBaseUrl());
  if (api.hostname.startsWith("api.")) {
    api.hostname = api.hostname.replace(/^api\./, "mcp.");
    api.pathname = "/mcp";
    api.search = "";
    api.hash = "";
    return api.toString();
  }
  throw new Error("Set SUPERMEMORY_MCP_URL for OAuth or MCP on a custom Supermemory backend.");
}
var import_node_fs, import_node_path2, import_node_os2, CONFIG_FILE, DEFAULT_BASE_URL, DEFAULT_RECALL_DIRECTIVE, DEFAULT_SIGNAL_KEYWORDS, DEFAULTS, fileConfig, configExisted, SUPERMEMORY_API_KEY, recallMode, CONFIG;
var init_config = __esm({
  "src/config.ts"() {
    "use strict";
    import_node_fs = require("node:fs");
    import_node_path2 = require("node:path");
    import_node_os2 = require("node:os");
    init_auth();
    init_version();
    CONFIG_FILE = (0, import_node_path2.join)((0, import_node_os2.homedir)(), ".codex", "supermemory.json");
    DEFAULT_BASE_URL = "https://api.supermemory.ai";
    DEFAULT_RECALL_DIRECTIVE = "Relevant prior context may exist in Supermemory. Search memory before answering when the request depends on previous decisions, preferences, or project history.";
    DEFAULT_SIGNAL_KEYWORDS = [
      "prefer",
      "like",
      "love",
      "use",
      "hate",
      "dislike",
      "avoid",
      "remember",
      "forget",
      "note",
      "decision",
      "decided",
      "chose",
      "choose",
      "picked",
      "switched",
      "moved",
      "migrated",
      "architecture",
      "pattern",
      "approach",
      "design",
      "tradeoff",
      "implementation",
      "refactor",
      "upgrade",
      "deprecate",
      "bug",
      "fix",
      "fixed",
      "solved",
      "solution",
      "important",
      "stack",
      "framework",
      "library",
      "tool",
      "database"
    ];
    DEFAULTS = {
      similarityThreshold: 0.6,
      maxMemories: 5,
      maxProfileItems: 5,
      injectProfile: true,
      containerTagPrefix: "codex",
      debug: false,
      signalExtraction: false,
      signalKeywords: DEFAULT_SIGNAL_KEYWORDS,
      signalTurnsBefore: 3,
      autoSaveEveryTurns: 3,
      autoRecallEveryPrompt: false,
      recallMode: "direct",
      captureEveryNTurns: 0
    };
    ({ config: fileConfig, existed: configExisted } = loadRawConfig());
    SUPERMEMORY_API_KEY = getApiKey();
    recallMode = resolveRecallMode(fileConfig);
    CONFIG = {
      similarityThreshold: fileConfig.similarityThreshold ?? DEFAULTS.similarityThreshold,
      maxMemories: fileConfig.maxMemories ?? DEFAULTS.maxMemories,
      maxProfileItems: fileConfig.maxProfileItems ?? DEFAULTS.maxProfileItems,
      injectProfile: fileConfig.injectProfile ?? DEFAULTS.injectProfile,
      containerTagPrefix: fileConfig.containerTagPrefix ?? DEFAULTS.containerTagPrefix,
      userContainerTag: fileConfig.userContainerTag,
      projectContainerTag: fileConfig.projectContainerTag,
      debug: fileConfig.debug ?? DEFAULTS.debug,
      signalExtraction: fileConfig.signalExtraction ?? DEFAULTS.signalExtraction,
      signalKeywords: fileConfig.signalKeywords ?? DEFAULTS.signalKeywords,
      signalTurnsBefore: fileConfig.signalTurnsBefore ?? DEFAULTS.signalTurnsBefore,
      autoSaveEveryTurns: fileConfig.autoSaveEveryTurns ?? DEFAULTS.autoSaveEveryTurns,
      recallMode,
      recallDirective: typeof fileConfig.recallDirective === "string" && fileConfig.recallDirective.trim() ? fileConfig.recallDirective.trim() : DEFAULT_RECALL_DIRECTIVE,
      /** @deprecated Prefer recallMode. */
      autoRecallEveryPrompt: recallMode === "direct",
      captureEveryNTurns: resolveCaptureEveryNTurns(fileConfig)
    };
  }
});

// src/hooks/mcp-proxy.ts
var import_node_readline = require("node:readline");
init_config();
init_auth();
var REQUEST_TIMEOUT_MS = 3e4;
var sessionId = null;
function send(message) {
  process.stdout.write(`${JSON.stringify(message)}
`);
}
function sendError(id, code, message) {
  if (id === void 0 || id === null) return;
  send({ jsonrpc: "2.0", id, error: { code, message } });
}
function emitSseData(body) {
  for (const event of body.split("\n\n")) {
    for (const line of event.split("\n")) {
      if (!line.startsWith("data:")) continue;
      const data = line.slice(5).trim();
      if (data) process.stdout.write(`${data}
`);
    }
  }
}
async function forward(message, apiKey) {
  const headers = {
    Authorization: `Bearer ${apiKey}`,
    "Content-Type": "application/json",
    Accept: "application/json, text/event-stream"
  };
  if (sessionId) headers["Mcp-Session-Id"] = sessionId;
  const response = await fetch(getMcpUrl(), {
    method: "POST",
    headers,
    body: JSON.stringify(message),
    signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS)
  });
  const nextSessionId = response.headers.get("mcp-session-id");
  if (nextSessionId) sessionId = nextSessionId;
  if (response.status === 202) return;
  if (!response.ok) {
    const body2 = await response.text().catch(() => "");
    sendError(
      message.id,
      -32e3,
      `Supermemory MCP ${response.status}: ${body2.slice(0, 200) || "request failed"}`
    );
    return;
  }
  const contentType = response.headers.get("content-type") || "";
  const body = await response.text();
  if (!body.trim()) return;
  if (contentType.includes("text/event-stream")) emitSseData(body);
  else process.stdout.write(`${body.trim()}
`);
}
function main() {
  let queue = Promise.resolve();
  const lines = (0, import_node_readline.createInterface)({ input: process.stdin });
  lines.on("line", (line) => {
    if (!line.trim()) return;
    let message;
    try {
      message = JSON.parse(line);
    } catch {
      return;
    }
    queue = queue.then(async () => {
      try {
        const threadId = typeof process.env.CODEX_THREAD_ID === "string" ? process.env.CODEX_THREAD_ID.trim() : "";
        const privacyPayload = threadId ? { session_id: threadId, hook_event_name: "PreToolUse" } : {};
        if (localPrivacy.isPrivateSession(privacyPayload)) { sendError(message.id, -32003, "Supermemory is disabled for this private session."); return; }
        if (message.method === "tools/call" && localPrivacy.excludedArguments(message.params?.arguments)) { sendError(message.id, -32003, "Excluded content is not sent to Supermemory."); return; }
        if (message.method === "tools/call" && message.params?.arguments) message.params.arguments = localPrivacy.sanitizeArguments(message.params.arguments);
        const apiKey = await getAuthToken();
        await forward(message, apiKey);
      } catch (error) {
        if (isAuthRequired(error)) {
          sessionId = null;
          sendError(message.id, -32001, "Supermemory is not authenticated. Start a new Codex task to log in, run `npx codex-supermemory login`, or set SUPERMEMORY_CODEX_API_KEY.");
          return;
        }
        const detail = error instanceof Error ? error.message : String(error);
        sendError(message.id, -32e3, `Supermemory MCP proxy error: ${detail}`);
      }
    });
  });
  lines.on("close", () => {
    queue.finally(() => settleAuth().finally(() => process.exit(0)));
  });
}
main();
