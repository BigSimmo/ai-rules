import { test } from "node:test";
import assert from "node:assert/strict";
import { refuseArgs, refuseReviewerArgs, STRIPPED_ENV } from "./gh-agent-lib.mjs";

test("typed gh commands pass", () => {
  assert.equal(refuseArgs(["pr", "create", "--title", "x", "-F", "body.md"]), null);
  assert.equal(refuseArgs(["--repo", "o/r", "pr", "close", "5"]), null);
  assert.equal(refuseArgs(["issue", "list", "-R", "o/r"]), null);
  assert.equal(refuseArgs([]), null);
});

test("read-only gh api passes", () => {
  assert.equal(refuseArgs(["api", "repos/o/r"]), null);
  assert.equal(refuseArgs(["api", "-X", "GET", "repos/o/r", "--jq", ".name"]), null);
  assert.equal(refuseArgs(["api", "--method=HEAD", "repos/o/r"]), null);
  assert.equal(refuseArgs(["api", "-iXGET", "repos/o/r"]), null);
  assert.equal(refuseArgs(["api", "-i", "repos/o/r", "-q", ".x"]), null);
});

test("gh api writes are refused, including short-flag clusters", () => {
  for (const args of [
    ["api", "-X", "POST", "repos/o/r/pulls"],
    ["api", "-XDELETE", "repos/o/r/git/refs/heads/x"],
    ["api", "-X=PUT", "repos/o/r"],
    ["api", "--method", "PATCH", "repos/o/r"],
    ["api", "--method=PUT", "repos/o/r"],
    ["api", "repos/o/r/pulls", "-f", "title=x"],
    ["api", "repos/o/r/pulls", "-ftitle=x"],
    ["api", "repos/o/r/rulesets/1", "--input", "a.json"],
    ["api", "graphql", "--raw-field", "query=mutation{}"],
    ["api", "graphql", "-F", "query=@q.graphql"],
    ["api", "-iX", "POST", "repos/o/r"],
    ["api", "-iXPOST", "repos/o/r"],
    ["api", "-if", "k=v", "repos/o/r"],
    ["api", "-iF", "k=v", "repos/o/r"],
    ["api", "-X"],
    ["--repo", "o/r", "api", "-X", "POST", "repos/o/r/pulls"],
    ["-R", "o/r", "api", "-f", "title=x", "repos/o/r/pulls"],
    ["--jq", ".name", "api", "-X", "DELETE", "repos/o/r/git/refs/heads/x"],
  ]) {
    assert.match(refuseArgs(args) ?? "", /refused/, args.join(" "));
  }
});

test("token-exposing commands are refused", () => {
  for (const args of [
    ["auth", "token"],
    ["-R", "o/r", "auth", "token"],
    ["auth", "status", "--show-token"],
    ["pr", "list", "--show-token"],
    ["alias", "set", "x", "!echo $GH_TOKEN"],
    ["extension", "exec", "x"],
    ["ext", "install", "o/r"],
    ["config", "set", "git_protocol", "ssh"],
  ]) {
    assert.match(refuseArgs(args) ?? "", /refused/, args.join(" "));
  }
});

test("enterprise and App variables are stripped from gh's environment", () => {
  assert.ok(STRIPPED_ENV.includes("GH_ENTERPRISE_TOKEN"));
  assert.ok(STRIPPED_ENV.includes("GITHUB_APP_KEY_FILE"));
});

test("gh-reviewer allows only PR review commands", () => {
  for (const args of [["pr", "review", "5", "--approve", "-b", "ok"], ["pr", "comment", "5", "-F", "b.md"], ["pr", "diff", "5"]]) {
    assert.equal(refuseReviewerArgs(args), null);
  }
  for (const args of [[], ["pr"], ["pr", "merge", "5"], ["pr", "create"], ["pr", "close", "5"], ["issue", "create"],
    ["api", "repos/o/r"], ["-R", "o/r", "pr", "review", "5"], ["auth", "token"], ["repo", "delete", "o/r"]]) {
    assert.match(refuseReviewerArgs(args) ?? "", /only `gh pr/, args.join(" "));
  }
});
