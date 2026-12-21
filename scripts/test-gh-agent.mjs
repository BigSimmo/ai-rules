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

test("ordinary gh api writes now pass (Josh, 19 Dec 2026)", () => {
  for (const args of [
    ["api", "-X", "POST", "repos/o/r/pulls"],
    ["api", "-XDELETE", "repos/o/r/git/refs/heads/feature-x"],
    ["api", "-X=PUT", "repos/o/r/contents/a.txt", "-f", "branch=feature-x", "-f", "content=eA=="],
    ["api", "-X", "POST", "repos/o/r/branches/feature-x/rename", "-f", "new_name=feature-y"],
    ["api", "-X", "PATCH", "repos/o/r/git/refs/heads/feature%2Fx", "-f", "sha=abc"],
    ["api", "--method", "PATCH", "repos/o/r/issues/3"],
    ["api", "repos/o/r/pulls", "-f", "title=x"],
    ["api", "repos/o/r/pulls", "-ftitle=x"],
    ["api", "graphql", "-f", "query=mutation{addComment(input:{}){clientMutationId}}"],
    ["api", "-iX", "POST", "repos/o/r/issues"],
    ["api", "-if", "k=v", "repos/o/r/issues"],
    ["--repo", "o/r", "api", "-X", "POST", "repos/o/r/pulls"],
    ["api", "-X", "POST", "repos/o/r/issues/3/comments", "-f", "body=hi"],
    ["api", "-X", "PUT", "repos/o/r/pulls/5/update-branch"],
  ]) {
    assert.equal(refuseArgs(args), null, args.join(" "));
  }
});

test("branch-rule, merge and repo-delete writes stay refused", () => {
  for (const args of [
    ["api", "-X", "DELETE", "repos/o/r"],
    ["api", "-X", "DELETE", "/repos/o/r/"],
    ["api", "-X", "PATCH", "repos/o/r", "-f", "private=false"],
    ["api", "repos/o/r", "-f", "has_issues=false"],
    ["api", "-X", "POST", "repos/o/r/rulesets", "--input", "a.json"],
    ["api", "-X", "PUT", "repos/o/r/rulesets/1", "--input", "a.json"],
    ["api", "-X", "DELETE", "orgs/o/rulesets/1"],
    ["api", "-X", "PUT", "repos/o/r/branches/main/protection", "--input", "a.json"],
    ["api", "-X", "DELETE", "repos/o/r/branches/main/protection"],
    ["api", "-X", "PUT", "repos/o/r/pulls/5/merge"],
    ["api", "repos/o/r/pulls/5/merge", "-f", "merge_method=squash"],
    ["api", "-X", "POST", "repos/o/r/merges", "-f", "base=main", "-f", "head=x"],
    ["api", "-X", "PATCH", "repos/o/r/git/refs/heads/main", "-f", "sha=abc", "-F", "force=true"],
    ["api", "-X", "DELETE", "repos/o/r/git/refs/heads/main"],
    ["api", "-X", "PATCH", "repos/{owner}/{repo}/git/refs/heads/{branch}", "-f", "sha=abc", "-F", "force=true"],
    ["api", "-X", "DELETE", "repos/o/r/git/refs/heads/{branch}"],
    ["api", "-X", "PATCH", "repos/o/r/git/refs/heads/%6Dain", "-f", "sha=abc", "-F", "force=true"],
    ["api", "-X", "DELETE", "repos/o/r/git/refs/heads/%256Dain"],
    ["api", "-X", "PUT", "repos/o/r/contents/a.txt", "-f", "message=m", "-f", "content=eA=="],
    ["api", "-X", "PUT", "repos/o/r/contents/a.txt", "-f", "message=m", "-f", "content=eA==", "-f", "branch=main"],
    ["api", "-X", "PUT", "repos/o/r/contents/a.txt", "-f", "branch=refs/heads/main", "-f", "content=eA=="],
    ["api", "-X", "PUT", "repos/o/r/contents/a.txt", "--input", "body.json"],
    ["api", "-X", "DELETE", "repos/o/r/contents/a.txt", "-f", "sha=abc"],
    ["api", "-X", "PUT", "repos/o/r/collaborators/someone", "-f", "permission=admin"],
    ["api", "-X", "PUT", "repos/o/r/actions/secrets/TOKEN", "-f", "encrypted_value=x"],
    ["api", "-X", "PUT", "orgs/o/actions/secrets/TOKEN", "-f", "encrypted_value=x"],
    ["api", "-X", "PUT", "repos/o/r/environments/production", "--input", "env.json"],
    ["api", "-X", "POST", "repos/o/r/branches/main/rename", "-f", "new_name=old"],
    ["api", "-X", "POST", "repos/o/r/git/refs", "-f", "ref=refs/heads/main", "-f", "sha=abc"],
    ["api", "-X", "PUT", "repos/o/r/actions/permissions", "-F", "enabled=false"],
    ["api", "graphql", "-f", "query=mutation{mergePullRequest(input:{pullRequestId:\"x\"}){clientMutationId}}"],
    ["api", "graphql", "-f", "query=mutation{deleteRepository(input:{repositoryId:\"x\"}){clientMutationId}}"],
    ["api", "graphql", "-f", "query=mutation{updateBranchProtectionRule(input:{}){clientMutationId}}"],
    ["api", "graphql", "-F", "query=@q.graphql"],
    ["api", "--input", "q.json", "graphql"],
    ["api", "-X"],
  ]) {
    assert.match(refuseArgs(args) ?? "", /refused/, args.join(" "));
  }
});

test("GH_AGENT_API_WRITES=refuse restores the old refusal of all raw writes", () => {
  const prev = process.env.GH_AGENT_API_WRITES;
  process.env.GH_AGENT_API_WRITES = "refuse";
  try {
    assert.match(refuseArgs(["api", "-X", "POST", "repos/o/r/issues"]) ?? "", /refused/);
    assert.match(refuseArgs(["api", "repos/o/r/issues", "-f", "title=x"]) ?? "", /refused/);
    assert.equal(refuseArgs(["api", "repos/o/r"]), null);
  } finally {
    if (prev === undefined) delete process.env.GH_AGENT_API_WRITES; else process.env.GH_AGENT_API_WRITES = prev;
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
