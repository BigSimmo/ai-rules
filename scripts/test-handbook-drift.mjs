import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { handbookAgents, drift, laptopLine, weekly } from "./handbook-drift.mjs";
const md = readFileSync(new URL("../docs/AGENT-HANDBOOK.md", import.meta.url), "utf8");
const mk = (k, status = "idle", pc = true) => ({ urlKey: k, status, adapterConfig: pc ? { pcConfig: {} } : {} });
const live = ["hermes-cloud", "hermes-local", "claude-cli", "codex", "openclaw-cloud", "openclaw-local", "claude-desktop", "dot"].map((k) => mk(k, "idle", k !== "dot"))
  .concat([mk("antigravity"), mk("grokbot", "paused")]);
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
  const agents = live.map(a => ({urlKey:a.urlKey, status:a.status, pcWorker:!!a.adapterConfig.pcConfig}));
  const inventory = {agents, projects:["Deferred","Lessons"], jobs:["Paperclip_Cloud_Watch"]};
  assert.deepEqual(weekly(md, inventory).findings, []);
  assert.match(weekly(md, inventory).line, /Paperclip_Cloud_Watch/);
  agents.find(a => a.urlKey === "codex").pcWorker = false;
  assert.deepEqual(weekly(md, {...inventory,projects:["Lessons"]}).findings,
    ["Check Paperclip project mapping: Deferred","PC worker route differs for codex"]);
  delete agents[0].pcWorker;
  assert.throws(() => weekly(md, inventory), /Incomplete/);
});
