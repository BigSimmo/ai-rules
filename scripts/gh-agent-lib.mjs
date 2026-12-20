// Argument checks for gh-agent.mjs. Kept apart so tests can import them without
// running the wrapper. Every check fails closed: when unsure, refuse.

// Subcommands that can print or persist the injected token (gh auth token,
// auth status --show-token, aliases or extensions running shell code, config).
const REFUSED_SUBCOMMANDS = new Set(["auth", "alias", "extension", "extensions", "ext", "config"]);

/** Returns a refusal reason, or null when the gh call may run as the app. */
export function refuseArgs(args) {
  if (args.some((a) => a === "--show-token" || a.startsWith("--show-token="))) {
    return "gh-agent: --show-token is refused (it would print the app token).";
  }
  // Any matching token counts, so a global flag with a value (gh -R o/r api ...) cannot hide
  // the subcommand. Conservative: a typed command that merely contains one of these words
  // as a value is refused too.
  const risky = args.find((a) => REFUSED_SUBCOMMANDS.has(a));
  if (risky) {
    return `gh-agent: \`gh ${risky}\` is refused (it can expose or store the app token).`;
  }
  const sub = args.indexOf("api");
  if (sub < 0) return null;
  const rest = args.slice(sub + 1);
  const refuseMethod = (v) =>
    /^(?:GET|HEAD)$/i.test(v ?? "")
      ? null
      : `gh-agent: raw \`gh api\` method ${v || "(missing)"} is refused; use a typed gh command.`;
  for (let i = 0; i < rest.length; i++) {
    const a = rest[i];
    if (a.startsWith("--")) {
      if (/^--(?:field|raw-field|input)(?:=|$)/.test(a)) {
        return "gh-agent: raw `gh api` writes (fields or --input) are refused; use a typed gh command.";
      }
      if (/^--method(?:=|$)/.test(a)) {
        const r = refuseMethod(a === "--method" ? rest[++i] : a.slice("--method=".length));
        if (r) return r;
      }
      continue;
    }
    if (/^-[^-]/.test(a)) {
      // Short-flag cluster (pflag accepts -iX POST, -iXPOST, -if k=v): scan each letter.
      const cluster = a.slice(1);
      for (let j = 0; j < cluster.length; j++) {
        const c = cluster[j];
        if (c === "f" || c === "F") {
          return "gh-agent: raw `gh api` writes (fields) are refused; use a typed gh command.";
        }
        if (c === "X") {
          const inline = cluster.slice(j + 1).replace(/^=/, "");
          const r = refuseMethod(inline || rest[++i]);
          if (r) return r;
          break;
        }
      }
    }
  }
  return null;
}

// The reviewer identity only reads PRs and posts reviews or comments. An allowlist: anything else is refused.
const REVIEWER_PR_COMMANDS = new Set(["review", "comment", "view", "diff", "checks", "list"]);

/** Extra check for gh-reviewer: `pr <command>` must come first, so no global flag can hide the subcommand. */
export function refuseReviewerArgs(args) {
  if (args[0] !== "pr" || !REVIEWER_PR_COMMANDS.has(args[1])) {
    return `gh-reviewer: only \`gh pr ${[...REVIEWER_PR_COMMANDS].join("|")}\` is allowed (put \`pr <command>\` first).`;
  }
  return refuseArgs(args);
}

// Variables gh would prefer over GH_TOKEN, or App settings it has no need for.
export const STRIPPED_ENV = [
  "GH_ENTERPRISE_TOKEN",
  "GITHUB_ENTERPRISE_TOKEN",
  "GITHUB_APP_ID",
  "GITHUB_APP_INSTALLATION_ID",
  "GITHUB_APP_KEY_FILE",
  "GITHUB_APP_CACHE",
  "GITHUB_REVIEWER_APP_ID",
  "GITHUB_REVIEWER_APP_INSTALLATION_ID",
  "GITHUB_REVIEWER_APP_KEY_FILE",
  "GITHUB_REVIEWER_APP_CACHE",
];
