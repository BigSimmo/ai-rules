#!/usr/bin/env node
// Mint a short-lived GitHub token for the "BigSimmo agents" GitHub App (App ID 6295516) so agents act on GitHub
// as bigsimmo-agents[bot], not as josh. W1 step 1 (master fix plan, 19 Dec 2026).
//
//   node github-app-token.mjs token              print an installation token (valid <= 1 h, cached, refreshed early)
//   node github-app-token.mjs credential get     git credential helper (github.com only); other actions are no-ops
//   node github-app-token.mjs check              mint a token and print the app slug + token expiry (never the token)
//   node github-app-token.mjs --role reviewer token|check    same, as the separate "BigSimmo reviewer" App
//
// git:  git config --global credential.https://github.com.helper "!node <path>/github-app-token.mjs credential"
//       (on Windows use forward slashes in <path>: git runs "!" helpers through sh, e.g. C:/Users/x/ai-rules/scripts/...)
// gh:   GH_TOKEN="$(node <path>/github-app-token.mjs token)" gh ...
//
// Config (env): GITHUB_APP_ID (default 6295516), GITHUB_APP_INSTALLATION_ID (default 194763546),
// GITHUB_APP_KEY_FILE (default ~/.ssh/agents/github-app-agents.pem), GITHUB_APP_CACHE (default
// ~/.cache/github-app-agents/token.json). The private key comes from 1Password (Agent API Keys, "GitHub App – agents")
// and must never be printed, committed or passed through chat.
//
// Reviewer role (JOSA-935): reviews must come from a different GitHub identity than the author's. It has its own
// settings (GITHUB_REVIEWER_APP_ID, GITHUB_REVIEWER_APP_INSTALLATION_ID, GITHUB_REVIEWER_APP_KEY_FILE,
// GITHUB_REVIEWER_APP_CACHE), never falls back to the agents App, and serves no git credentials (it cannot push).
// Its key is the 1Password item "GitHub App – reviewer" in Agent API Keys.
import { createSign } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync, chmodSync, renameSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { pathToFileURL } from "node:url";

export const DEFAULTS = {
  appId: "6295516",
  installationId: "194763546",
  keyFile: join(homedir(), ".ssh", "agents", "github-app-agents.pem"),
  cacheFile: join(homedir(), ".cache", "github-app-agents", "token.json"),
  api: "https://api.github.com",
};
// App ID and installation ID are not secret. Without its key file the role fails; it never uses the agents App.
export const REVIEWER_DEFAULTS = {
  appId: "6309367",
  installationId: "195149780",
  keyFile: join(homedir(), ".ssh", "agents", "github-app-reviewer.pem"),
  cacheFile: join(homedir(), ".cache", "github-app-reviewer", "token.json"),
};
const REFRESH_MARGIN_MS = 10 * 60 * 1000;

const b64url = (v) => Buffer.from(typeof v === "string" ? v : JSON.stringify(v)).toString("base64url");

export function makeJwt(appId, privateKeyPem, nowSec = Math.floor(Date.now() / 1000)) {
  // iat backdated 60 s for clock drift; GitHub caps exp at 10 min.
  const head = b64url({ alg: "RS256", typ: "JWT" });
  const body = b64url({ iat: nowSec - 60, exp: nowSec + 540, iss: String(appId) });
  const sig = createSign("RSA-SHA256").update(`${head}.${body}`).sign(privateKeyPem).toString("base64url");
  return `${head}.${body}.${sig}`;
}

export function config(env = process.env) {
  return {
    appId: env.GITHUB_APP_ID || DEFAULTS.appId,
    installationId: env.GITHUB_APP_INSTALLATION_ID || DEFAULTS.installationId,
    keyFile: env.GITHUB_APP_KEY_FILE || DEFAULTS.keyFile,
    cacheFile: env.GITHUB_APP_CACHE || DEFAULTS.cacheFile,
    // Only an https API URL may receive the JWT.
    api: /^https:\/\//.test(env.GITHUB_API_URL || "") ? env.GITHUB_API_URL : DEFAULTS.api,
  };
}

export function reviewerConfig(env = process.env) {
  const cfg = {
    appId: env.GITHUB_REVIEWER_APP_ID || REVIEWER_DEFAULTS.appId,
    installationId: env.GITHUB_REVIEWER_APP_INSTALLATION_ID || REVIEWER_DEFAULTS.installationId,
    keyFile: env.GITHUB_REVIEWER_APP_KEY_FILE || REVIEWER_DEFAULTS.keyFile,
    cacheFile: env.GITHUB_REVIEWER_APP_CACHE || REVIEWER_DEFAULTS.cacheFile,
    api: config(env).api,
  };
  if (!cfg.appId || !cfg.installationId) {
    throw new Error("reviewer App is not set up (GITHUB_REVIEWER_APP_ID and GITHUB_REVIEWER_APP_INSTALLATION_ID)");
  }
  const agents = config(env);
  if (cfg.appId === DEFAULTS.appId || cfg.appId === agents.appId || cfg.keyFile === agents.keyFile
      || cfg.cacheFile === agents.cacheFile) {
    throw new Error("reviewer App must differ from the agents App (app ID, key file and cache)");
  }
  return cfg;
}

const cacheKey = (cfg) => `${cfg.api}|${cfg.appId}|${cfg.installationId}`;

function readCache(cfg, nowMs) {
  try {
    const c = JSON.parse(readFileSync(cfg.cacheFile, "utf8"));
    if (c && c.key === cacheKey(cfg) && typeof c.token === "string"
        && Date.parse(c.expires_at) - nowMs > REFRESH_MARGIN_MS) return c;
  } catch { /* missing or corrupt cache: mint a new token */ }
  return null;
}

function writeCache(file, data) {
  // A cache failure (read-only dir, full disk) must never cost a freshly minted token; temp file + rename is atomic.
  try {
    mkdirSync(dirname(file), { recursive: true });
    const tmp = `${file}.${process.pid}.tmp`;
    writeFileSync(tmp, JSON.stringify(data), { mode: 0o600 });
    try { chmodSync(tmp, 0o600); } catch { /* Windows: profile ACLs apply */ }
    renameSync(tmp, file);
  } catch { /* run uncached */ }
}

export async function getToken({ cfg = config(), fetchImpl = globalThis.fetch, nowMs = Date.now(), readKey } = {}) {
  const cached = readCache(cfg, nowMs);
  if (cached) return cached;
  const pem = (readKey || ((f) => readFileSync(f, "utf8")))(cfg.keyFile);
  const jwt = makeJwt(cfg.appId, pem, Math.floor(nowMs / 1000));
  const res = await fetchImpl(`${cfg.api}/app/installations/${cfg.installationId}/access_tokens`, {
    method: "POST",
    headers: { Authorization: `Bearer ${jwt}`, Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "bigsimmo-agents-token" },
  });
  if (!res.ok) throw new Error(`GitHub refused the app token request: HTTP ${res.status}`);
  const j = await res.json();
  if (typeof j.token !== "string" || !j.expires_at) throw new Error("GitHub returned no token");
  const out = { token: j.token, expires_at: j.expires_at };
  writeCache(cfg.cacheFile, { ...out, key: cacheKey(cfg) });
  return out;
}

export function parseCredentialInput(text) {
  const kv = {};
  for (const line of String(text).split(/\r?\n/)) {
    const i = line.indexOf("=");
    if (i > 0) kv[line.slice(0, i)] = line.slice(i + 1);
  }
  return kv;
}

// Only answer for https://github.com, so the helper never hands the token to another host.
export function credentialAnswers(kv) {
  return (kv.protocol || "https") === "https" && kv.host === "github.com";
}

async function readStdin() {
  let s = "";
  for await (const chunk of process.stdin) s += chunk;
  return s;
}

export async function main(argv = process.argv.slice(2), deps = {}) {
  if (argv[0] === "--role") {
    const role = argv[1];
    if (role !== "agents" && role !== "reviewer") throw new Error(`unknown role: ${role ?? "(missing)"}`);
    argv = argv.slice(2);
    if (role === "reviewer") {
      if (argv[0] === "credential") throw new Error("the reviewer role serves no git credentials");
      deps = { ...deps, cfg: deps.cfg || reviewerConfig(deps.env) };
    }
  }
  const [cmd, action] = argv;
  const out = deps.out || ((s) => process.stdout.write(s));
  if (cmd === "token") {
    out((await getToken(deps)).token + "\n");
    return 0;
  }
  if (cmd === "credential") {
    if (action !== "get") return 0; // store/erase: nothing to keep, tokens are minted on demand
    const kv = parseCredentialInput(deps.stdin ?? (await readStdin()));
    if (!credentialAnswers(kv)) return 0;
    const t = await getToken(deps);
    out(`username=x-access-token\npassword=${t.token}\n`);
    return 0;
  }
  if (cmd === "check") {
    const t = await getToken(deps);
    const fetchImpl = deps.fetchImpl || globalThis.fetch;
    const cfg = deps.cfg || config();
    const res = await fetchImpl(`${cfg.api}/installation/repositories?per_page=1`, {
      headers: { Authorization: `token ${t.token}`, Accept: "application/vnd.github+json", "User-Agent": "bigsimmo-agents-token" },
    });
    const j = res.ok ? await res.json() : {};
    out(`ok: app token valid until ${t.expires_at}; installation repos visible: ${j.total_count ?? "unknown (HTTP " + res.status + ")"}\n`);
    return res.ok ? 0 : 1;
  }
  process.stderr.write("usage: github-app-token.mjs [--role agents|reviewer] token | credential get | check\n");
  return 2;
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  main().then((c) => process.exit(c), (e) => { process.stderr.write(`github-app-token: ${e.message}\n`); process.exit(1); });
}
