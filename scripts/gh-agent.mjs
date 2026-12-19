#!/usr/bin/env node
// gh-agent: run the GitHub CLI as the "BigSimmo agents" GitHub App (bigsimmo-agents[bot]).
// The installation token comes from github-app-token.mjs and is set as GH_TOKEN for the
// child gh process only. It is never printed, logged or written to disk by this wrapper.
//
// Usage: node scripts/gh-agent.mjs <gh args...>   (or scripts/gh-agent.cmd / gh-agent.sh)
//
// Refused (see gh-agent-lib.mjs): raw `gh api` writes, matching the PC guard's read-only
// rule for the generic API route, and gh commands that could print or store the token
// (auth, alias, extension, config, --show-token). Use typed commands (gh pr/issue ...).
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { refuseArgs, STRIPPED_ENV } from "./gh-agent-lib.mjs";

const HERE = dirname(fileURLToPath(import.meta.url));

function main(args) {
  const refusal = refuseArgs(args);
  if (refusal) {
    process.stderr.write(refusal + "\n");
    return 2;
  }
  const tok = spawnSync(process.execPath, [join(HERE, "github-app-token.mjs"), "token"], {
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
  const token = (tok.stdout || "").trim();
  if (tok.status !== 0 || !token) {
    process.stderr.write("gh-agent: could not get an app token (run github-app-token.mjs check)\n");
    return 1;
  }
  const env = { ...process.env, GH_TOKEN: token, GITHUB_TOKEN: token };
  for (const name of STRIPPED_ENV) delete env[name];
  const res = spawnSync("gh", args, { stdio: "inherit", env, shell: false });
  if (res.error) {
    process.stderr.write(
      `gh-agent: could not start gh (${res.error.code ?? "error"}); gh.exe must be on PATH\n`,
    );
    return 1;
  }
  return res.status ?? 1;
}

process.exitCode = main(process.argv.slice(2));
