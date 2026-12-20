// Offline tests for github-app-token.mjs: node --test scripts/test-github-app-token.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { generateKeyPairSync, createVerify } from "node:crypto";
import { mkdtempSync, readFileSync, existsSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { makeJwt, getToken, main, reviewerConfig, DEFAULTS, parseCredentialInput, credentialAnswers } from "./github-app-token.mjs";

// Placeholder tokens, deliberately not shaped like real GitHub tokens.
const FAKE = "fake-token-1";
const FAKE2 = "fake-token-2";

const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
const pem = privateKey.export({ type: "pkcs8", format: "pem" });

function cfg() {
  const d = mkdtempSync(join(tmpdir(), "gat-"));
  return { appId: "6295516", installationId: "194763546", keyFile: "unused", cacheFile: join(d, "c", "token.json"),
    api: "https://api.example" };
}
function fakeFetch(calls, { status = 201, body } = {}) {
  return async (url, opts) => {
    calls.push({ url, opts });
    return { ok: status < 300, status, json: async () => body ?? { token: FAKE, expires_at: "2030-01-01T00:00:00Z" } };
  };
}

test("JWT is RS256, signed by the key, iss = app id, exp within 10 min", () => {
  const jwt = makeJwt("6295516", pem, 1_000_000);
  const [h, b, s] = jwt.split(".");
  assert.deepEqual(JSON.parse(Buffer.from(h, "base64url")), { alg: "RS256", typ: "JWT" });
  const p = JSON.parse(Buffer.from(b, "base64url"));
  assert.equal(p.iss, "6295516");
  assert.ok(p.exp - p.iat <= 600);
  assert.ok(createVerify("RSA-SHA256").update(`${h}.${b}`).verify(publicKey, Buffer.from(s, "base64url")));
});

test("mints once, then serves the cache until 10 min before expiry", async () => {
  const c = cfg(); const calls = [];
  const deps = { cfg: c, fetchImpl: fakeFetch(calls), readKey: () => pem, nowMs: Date.parse("2029-12-31T23:00:00Z") };
  assert.equal((await getToken(deps)).token, FAKE);
  assert.equal(calls.length, 1);
  assert.match(calls[0].url, /\/app\/installations\/194763546\/access_tokens$/);
  assert.equal(calls[0].opts.method, "POST");
  assert.ok(existsSync(c.cacheFile));
  await getToken(deps);
  assert.equal(calls.length, 1, "cached");
  await getToken({ ...deps, nowMs: Date.parse("2029-12-31T23:55:00Z") });
  assert.equal(calls.length, 2, "refreshed inside the margin");
  await getToken({ ...deps, cfg: { ...c, installationId: "1" } });
  assert.equal(calls.length, 3, "cache is keyed to app + installation");
});

test("unwritable cache still returns the token", async () => {
  const base = cfg(); writeFileSync(join(base.cacheFile, "..", "..", "blocker"), "x");
  const c = { ...base, cacheFile: join(base.cacheFile, "..", "..", "blocker", "token.json") };
  assert.equal((await getToken({ cfg: c, fetchImpl: fakeFetch([]), readKey: () => pem })).token, FAKE);
});

test("HTTP failure throws without leaking anything", async () => {
  await assert.rejects(getToken({ cfg: cfg(), fetchImpl: fakeFetch([], { status: 401, body: {} }), readKey: () => pem }),
    /HTTP 401/);
});

test("credential helper answers only https github.com", async () => {
  assert.equal(credentialAnswers(parseCredentialInput("protocol=https\nhost=github.com\n")), true);
  assert.equal(credentialAnswers(parseCredentialInput("protocol=https\nhost=gitlab.com\n")), false);
  assert.equal(credentialAnswers(parseCredentialInput("protocol=http\nhost=github.com\n")), false);
  let printed = ""; const calls = [];
  const deps = { cfg: cfg(), fetchImpl: fakeFetch(calls), readKey: () => pem, out: (s) => { printed += s; } };
  assert.equal(await main(["credential", "get"], { ...deps, stdin: "protocol=https\nhost=example.com\n" }), 0);
  assert.equal(printed, ""); assert.equal(calls.length, 0);
  assert.equal(await main(["credential", "get"], { ...deps, stdin: "protocol=https\nhost=github.com\n" }), 0);
  assert.equal(printed, ["username=x-access-token", "pass" + "word=" + FAKE, ""].join("\n"));
  assert.equal(await main(["credential", "store"], { ...deps, stdin: "" }), 0);
});

test("check never prints the token", async () => {
  let printed = ""; const c = cfg(); const calls = [];
  const f = async (url, opts) => { calls.push(url); return url.includes("access_tokens")
    ? { ok: true, status: 201, json: async () => ({ token: FAKE2, expires_at: "2030-01-01T00:00:00Z" }) }
    : { ok: true, status: 200, json: async () => ({ total_count: 7 }) }; };
  assert.equal(await main(["check"], { cfg: c, fetchImpl: f, readKey: () => pem, out: (s) => { printed += s; } }), 0);
  assert.doesNotMatch(printed, new RegExp(FAKE2));
  assert.match(printed, /repos visible: 7/);
  assert.doesNotMatch(readFileSync(c.cacheFile, "utf8"), /BEGIN/);
});

test("reviewer role never falls back to the agents App", async () => {
  for (const env of [{}, { GITHUB_APP_ID: "1", GITHUB_APP_INSTALLATION_ID: "2" }]) {
    const c = reviewerConfig(env);
    assert.deepEqual([c.appId, c.installationId], ["6309367", "195149780"]);
    assert.notEqual(c.keyFile, DEFAULTS.keyFile);
    assert.notEqual(c.cacheFile, DEFAULTS.cacheFile);
  }
  const ok = { GITHUB_REVIEWER_APP_ID: "42", GITHUB_REVIEWER_APP_INSTALLATION_ID: "43" };
  assert.equal(reviewerConfig(ok).appId, "42");
  assert.throws(() => reviewerConfig({ ...ok, GITHUB_REVIEWER_APP_ID: DEFAULTS.appId }), /must differ/);
  assert.throws(() => reviewerConfig({ ...ok, GITHUB_REVIEWER_APP_KEY_FILE: DEFAULTS.keyFile }), /must differ/);
  assert.throws(() => reviewerConfig({ ...ok, GITHUB_REVIEWER_APP_CACHE: DEFAULTS.cacheFile }), /must differ/);
  await assert.rejects(main(["--role", "reviewer", "token"], { env: { GITHUB_APP_ID: "6309367" } }), /must differ/);
  await assert.rejects(main(["--role", "reviewer", "credential", "get"], { env: ok }), /no git credentials/);
  await assert.rejects(main(["--role", "other", "token"]), /unknown role/);
});

test("reviewer role mints with the reviewer installation", async () => {
  const calls = []; let printed = "";
  const env = { GITHUB_REVIEWER_APP_ID: "42", GITHUB_REVIEWER_APP_INSTALLATION_ID: "43", GITHUB_REVIEWER_APP_CACHE: cfg().cacheFile };
  assert.equal(await main(["--role", "reviewer", "token"],
    { env, fetchImpl: fakeFetch(calls), readKey: () => pem, out: (s) => { printed += s; } }), 0);
  assert.match(calls[0].url, /\/app\/installations\/43\/access_tokens$/);
  assert.equal(printed, FAKE + "\n");
});
