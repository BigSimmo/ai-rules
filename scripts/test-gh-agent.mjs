import { test } from "node:test";
import assert from "node:assert/strict";
import { refuseApiWrite } from "./gh-agent.mjs";

test("typed gh commands pass", () => {
  assert.equal(refuseApiWrite(["pr", "create", "--title", "x", "-F", "body.md"]), null);
  assert.equal(refuseApiWrite(["--repo", "o/r", "pr", "close", "5"]), null);
  assert.equal(refuseApiWrite([]), null);
});

test("read-only gh api passes", () => {
  assert.equal(refuseApiWrite(["api", "repos/o/r"]), null);
  assert.equal(refuseApiWrite(["api", "-X", "GET", "repos/o/r", "--jq", ".name"]), null);
  assert.equal(refuseApiWrite(["api", "--method=HEAD", "repos/o/r"]), null);
});

test("gh api writes are refused", () => {
  for (const args of [
    ["api", "-X", "POST", "repos/o/r/pulls"],
    ["api", "-XDELETE", "repos/o/r/git/refs/heads/x"],
    ["api", "--method", "PATCH", "repos/o/r"],
    ["api", "--method=PUT", "repos/o/r"],
    ["api", "repos/o/r/pulls", "-f", "title=x"],
    ["api", "repos/o/r/pulls", "-ftitle=x"],
    ["api", "repos/o/r/rulesets/1", "--input", "a.json"],
    ["api", "graphql", "--raw-field", "query=mutation{}"],
    ["api", "-X"],
    ["--repo", "o/r", "api", "-X", "POST", "repos/o/r/pulls"],
    ["-R", "o/r", "api", "-f", "title=x", "repos/o/r/pulls"],
    ["--jq", ".name", "api", "-X", "DELETE", "repos/o/r/git/refs/heads/x"],
  ]) {
    assert.match(refuseApiWrite(args) ?? "", /refused/, args.join(" "));
  }
});
