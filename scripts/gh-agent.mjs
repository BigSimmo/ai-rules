#!/usr/bin/env node
// gh-agent: run the GitHub CLI as the "BigSimmo agents" GitHub App (bigsimmo-agents[bot]).
// The installation token comes from github-app-token.mjs and is set as GH_TOKEN for the
// child gh process only. It is never printed, logged or written to disk by this wrapper.
//
// Usage: node scripts/gh-agent.mjs <gh args...>   (or scripts/gh-agent.cmd / gh-agent.sh)
//
// Raw `gh api` writes stay refused here, matching the PC guard's read-only rule for the
// generic API route; use the typed commands (gh pr create/close/comment, gh issue ...).
import { spawnSync } from "node:child_process";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));

/** Returns a refusal reason for a raw `gh api` write, or null when the call may run. */
export function refuseApiWrite(args) {
  // Any "api" token counts, so a global flag with a value (gh -R o/r api ...) cannot hide the subcommand.
  // Conservative: a typed command that merely contains the word "api" plus -f/-X is refused too.
  const sub = args.indexOf("api");
  if (sub < 0) return null;
  const rest = args.slice(sub + 1);
  for (let i = 0; i < rest.length; i++) {
    const a = rest[i];
    if (/^(?:-[fF]|--(?:field|raw-field|input))(?:=|$)/.test(a) || /^-[fF]./.test(a)) {
      return "gh-agent: raw `gh api` writes (fields or --input) are refused; use a typed gh command.";
    }
    if (/^(?:-X|--method)(?:=|$)/.test(a) || /^-X./.test(a)) {
      const v = a === "-X" || a === "--method" ? rest[++i] : a.replace(/^(?:-X|--method)=?/, "");
      if (!/^(?:GET|HEAD)$/i.test(v ?? "")) {
        return `gh-agent: raw \`gh api\` method ${v ?? "(missing)"} is refused; use a typed gh command.`;
      }
    }
  }
  return null;
}

function main(args) {
  const refusal = refuseApiWrite(args);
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
  const res = spawnSync("gh", args, {
    stdio: "inherit",
    env: { ...process.env, GH_TOKEN: token, GITHUB_TOKEN: token },
    shell: false,
  });
  if (res.error) {
    process.stderr.write(`gh-agent: could not start gh (${res.error.code ?? "error"})\n`);
    return 1;
  }
  return res.status ?? 1;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.exitCode = main(process.argv.slice(2));
}
