import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { handbookAgents, drift, laptopLine, weekly } from "./handbook-drift.mjs";
const md = readFileSync(new URL("../docs/AGENT-HANDBOOK.md", import.meta.url), "utf8");
const mk = (k, status = "idle", pc = true) => ({ urlKey: k, status, adapterConfig: pc ? { pcConfig: {} } : {} });
const routeFacts = ["hermes-cloud", "hermes-local", "claude-cli", "codex", "openclaw-cloud", "openclaw-local", "claude-desktop", "antigravity"]
  .map(urlKey => ({ urlKey, status: "idle", pcWorker: true }))
  .concat([{ urlKey: "dot", status: "idle", pcWorker: false }, { urlKey: "grokbot", status: "paused", pcWorker: true }]);
const live = routeFacts.map(a => mk(a.urlKey, a.status, a.pcWorker));
test("parses handbook slugs", () => assert.ok(handbookAgents(md).map((r) => r.slug).includes("dot")));
test("no drift on matching roster", () => assert.deepEqual(drift(md, live), []));
test("flags extra, missing, pause and error", () => {
  const d = drift(md, live.filter((a) => a.urlKey !== "codex").concat([mk("newbie"), { ...mk("dot", "error"), errorReason: "x" }]).filter((a, i, all) => all.findIndex((b) => b.urlKey === a.urlKey) === i || a.status === "error"));
  assert.ok(d.some((x) => x.includes("not live: codex")));
  assert.ok(d.some((x) => x.includes("not in handbook: newbie")));
});
test("laptop line excludes paused and non-PC agents", () => {
  const l = laptopLine(live);
  assert.match(l, /antigravity/); assert.match(l, /codex/); assert.doesNotMatch(l, /grokbot|dot/);
});
test("laptop line includes PC-door agents named in the handbook", () => {
  const l = laptopLine(live, md);
  assert.match(l, /codex/); assert.match(l, /dot \(PC door\)/); assert.doesNotMatch(l, /grokbot/);
  assert.match(laptopLine([mk("dot", "idle", false)], md), /: dot \(PC door\)\.$/);
  assert.doesNotMatch(laptopLine([mk("dot", "paused", false)], md), /dot/);
});
test("weekly inventory checks homes, worker routes and laptop jobs without raw configuration", () => {
  const inventory = weeklyFixture();
  const { agents } = inventory;
  inventory.jobs = ["Paperclip_Cloud_Watch"];
  assert.deepEqual(weekly(md, inventory).findings, []);
  assert.match(weekly(md, inventory).line, /Paperclip_Cloud_Watch/);
  agents.find(a => a.urlKey === "codex").pcWorker = false;
  assert.deepEqual(weekly(md, {...inventory,projects:["Lessons"]}).findings,
    ["Check Paperclip project mapping: Deferred","PC worker route differs for codex"]);
  delete agents[0].pcWorker;
  assert.throws(() => weekly(md, inventory), /Incomplete/);
});

const weeklyFixture = () => ({
  agents: routeFacts.map(a => ({ ...a })),
  projects: ["Deferred", "Lessons"],
  jobs: ["fixture_job"],
});

test("weekly flags an explicit cloud-to-PC mismatch and leaves unknown wake routes alone", () => {
  const cloudRoute = md.replace("PC worker | Active", "Cloud worker | Active");
  const cloudLinuxRoute = md.replace("PC worker | Active", "Cloud Linux worker | Active");
  const linuxRoute = md.replace("PC worker | Active", "Linux worker | Active");
  const unknownRoute = md.replace("PC worker | Active", "Wake route unknown (PC worker unverified) | Active");
  const inventory = weeklyFixture();
  const antigravity = (text) => handbookAgents(text).find(row => row.slug === "antigravity");

  assert.equal(antigravity(cloudRoute).pcWorker, false);
  assert.equal(antigravity(cloudLinuxRoute).pcWorker, false);
  assert.equal(antigravity(linuxRoute).pcWorker, null);
  assert.equal(antigravity(unknownRoute).pcWorker, null);
  assert.deepEqual(weekly(cloudRoute, inventory).findings, ["PC worker route differs for antigravity"]);
  assert.deepEqual(weekly(unknownRoute, inventory).findings, []);

  inventory.agents.find(a => a.urlKey === "antigravity").pcWorker = false;
  assert.deepEqual(weekly(cloudRoute, inventory).findings, []);
  inventory.agents.find(a => a.urlKey === "antigravity").pcWorker = null;
  assert.throws(() => weekly(unknownRoute, inventory), /Incomplete weekly inventory/);
});

test("actual PC-door wording keeps Dot's worker route unknown and laptop dependency visible", () => {
  const dot = handbookAgents(md).find(row => row.slug === "dot");
  assert.equal(dot.pcDoor, true);
  assert.equal(dot.pcWorker, null);
  const inventory = weeklyFixture();
  assert.match(weekly(md, inventory).line, /dot \(PC door\)/);
  inventory.agents.find(a => a.urlKey === "dot").pcWorker = true;
  assert.deepEqual(weekly(md, inventory).findings, []);
});

test("weekly rejects a slug array even when coercion hides a route mismatch", () => {
  const inventory = weeklyFixture();
  const codex = inventory.agents.find(a => a.urlKey === "codex");
  codex.urlKey = ["codex"];
  codex.pcWorker = false;
  assert.throws(() => weekly(md, inventory), /Incomplete weekly inventory/);
});

test("weekly rejects a status array even when coercion hides an error", () => {
  const inventory = weeklyFixture();
  inventory.agents.find(a => a.urlKey === "codex").status = ["error"];
  assert.throws(() => weekly(md, inventory), /Incomplete weekly inventory/);
});

test("weekly rejects a non-string job", () => {
  const inventory = weeklyFixture();
  inventory.jobs = [["fixture_job"]];
  assert.throws(() => weekly(md, inventory), /Incomplete weekly inventory/);
});

test("weekly rejects duplicate slugs before a later idle entry can mask an error", () => {
  const inventory = weeklyFixture();
  const codex = inventory.agents.find(a => a.urlKey === "codex");
  inventory.agents.unshift({ ...codex, status: "error" });
  assert.throws(() => weekly(md, inventory), /Incomplete weekly inventory/);
});

test("legacy drift surfaces duplicate slugs and preserves the error from either row", () => {
  const bad = live.map(a => a.urlKey === "codex" ? { ...a, status: "error" } : a);
  const findings = drift(md, [...bad, mk("CODEx")]);
  assert.ok(findings.includes("Duplicate live agent slug"));
  assert.ok(findings.includes("Live agent in error: codex"));
});

test("laptop report rejects conflicting rows before filtering paused seats", () => {
  assert.throws(() => laptopLine([mk("codex", "paused"), mk(" Codex ")], md), /Duplicate live agent slug/);
  assert.match(laptopLine([mk(" dot ", "idle", false)], md), /dot \(PC door\)/);
});

test("legacy readers reject malformed agent fields and retain the name fallback", () => {
  for (const read of [agents => drift(md, agents), agents => laptopLine(agents, md)]) {
    for (const agent of [mk(["codex"]), mk("codex", ["error"]), mk(" "), mk("dot", "")]) {
      assert.throws(() => read([agent]), /Invalid agent inventory/);
    }
  }
  assert.match(laptopLine([{ name: "Fixture worker", status: "idle", adapterConfig: { pcConfig: {} } }], md),
    /Fixture worker/);
});

test("an unknown route preserves the rest of the report and cannot count as a PC worker", () => {
  const inventory = weeklyFixture();
  Object.assign(inventory.agents.find(a => a.urlKey === "dot"), { status: "error", pcWorker: "unknown" });
  inventory.agents.find(a => a.urlKey === "codex").pcWorker = "unknown";
  const {findings, line} = weekly(md, inventory);
  assert.deepEqual(findings.sort(), [
    "Live agent in error: dot", "PC worker route unverified for codex", "PC worker route unverified for dot"
  ]);
  assert.match(line, /dot \(PC door\)/);
  assert.doesNotMatch(line, /codex/);
});
