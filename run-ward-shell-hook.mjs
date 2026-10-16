#!/usr/bin/env node
// Windows hook bridge: invoke the existing protection/advisory scripts through Git Bash.
// Input remains data. No payload command is evaluated and no new permission is granted.
import { readFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
const scripts = new Set([
  "protect-ward-flow",
  "require-subagent-model",
  "session-start-ownership",
  "ward-fold-debt",
]);
const script = process.argv[2];
if (!scripts.has(script) || process.argv.length !== 3) {
  process.stderr.write("Unknown Ward hook bridge target\n");
  process.exit(2);
}
const input = readFileSync(0, "utf8");
if (Buffer.byteLength(input) > 1024 * 1024) {
  process.stderr.write("Ward hook payload exceeds the bounded bridge input\n");
  process.exit(2);
}
const DESTRUCTIVE_STEMS =
  /rm|shred|unlink|del|erase|remove|prune|branch|clean|reset|checkout|restore|push|update-ref|find|truncate|mv|move|rename|trash|purge/i;
const PROTECTED_STEMS =
  /ward|worktree|nostalgic-vaughan|pr-2390-fix|care|development-system|claude-work|d--repos-database|outstanding-issues/i;
if (
  script === "protect-ward-flow" &&
  !input.includes("\\u") &&
  !input.includes("\\U") &&
  (!DESTRUCTIVE_STEMS.test(input) || !PROTECTED_STEMS.test(input))
) {
  process.exit(0);
}
const directAdapters = {
  "require-subagent-model": "model",
  "session-start-ownership": "ownership",
  "ward-fold-debt": "ward-context",
};
const adapter = directAdapters[script];
const result = adapter
  ? spawnSync(
      process.execPath,
      ["C:/Users/joshs/ai-rules/ward-host-hooks.mjs", "--host", "codex", "--adapter", adapter],
      { input, encoding: "utf8", timeout: 15_000, maxBuffer: 1024 * 1024, windowsHide: true },
    )
  : spawnSync(
      "C:/Program Files/Git/bin/bash.exe",
      [`C:/Users/joshs/.codex/hooks/${script}.sh`],
      { input, encoding: "utf8", timeout: 15_000, maxBuffer: 1024 * 1024, windowsHide: true },
    );
if (result.stdout) process.stdout.write(result.stdout);
if (result.stderr) process.stderr.write(result.stderr);
if (result.error) process.stderr.write(`Ward hook launch failed: ${result.error.code ?? "unknown"}\n`);
process.exit(result.status ?? 2);
