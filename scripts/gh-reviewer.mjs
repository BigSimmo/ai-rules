#!/usr/bin/env node
// gh-reviewer: post PR reviews as the separate "BigSimmo reviewer" GitHub App (bigsimmo-reviewer[bot]), so that an
// approval never comes from the author's identity. Only `gh pr review|comment|view|diff|checks|list` is allowed.
// If the reviewer App is not set up it fails; it never falls back to the agents App or to josh's login.
//
// Usage: node scripts/gh-reviewer.mjs pr review <n> -R o/r --comment --body $'REVIEW: APPROVE <full head sha>\nREVIEWER: <agent>'
// The approval counts only if the PR body has `AUTHOR-AGENT: <agent>` and REVIEWER names a different agent.
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { refuseReviewerArgs, STRIPPED_ENV } from "./gh-agent-lib.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));

function main(args) {
  const refusal = refuseReviewerArgs(args);
  if (refusal) {
    process.stderr.write(refusal + "\n");
    return 2;
  }
  const tok = spawnSync(process.execPath, [join(HERE, "github-app-token.mjs"), "--role", "reviewer", "token"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
  const token = (tok.stdout || "").trim();
  if (tok.status !== 0 || !token) {
    process.stderr.write(`gh-reviewer: ${(tok.stderr || "could not get a reviewer token").trim()}\n`);
    return 1;
  }
  const env = { ...process.env, GH_TOKEN: token, GITHUB_TOKEN: token };
  for (const name of STRIPPED_ENV) delete env[name];
  const res = spawnSync("gh", args, { stdio: "inherit", env, shell: false });
  if (res.error) {
    process.stderr.write(
      `gh-reviewer: could not start gh (${res.error.code ?? "error"}); gh.exe must be on PATH\n`,
    );
    return 1;
  }
  return res.status ?? 1;
}

process.exitCode = main(process.argv.slice(2));
