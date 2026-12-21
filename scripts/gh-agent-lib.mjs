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
  return refuseApi(args.slice(sub + 1));
}

// Josh, 19 Dec 2026: direct GitHub writes are allowed, except ones that change branch rules, merge without
// review, or delete a repo. Everything else through `gh api` runs. Off-switch: GH_AGENT_API_WRITES=refuse
// brings back the old refusal of every raw `gh api` write.
const VALUE_FLAGS = new Set([
  "-X", "--method", "-f", "--raw-field", "-F", "--field", "-H", "--header", "--input", "-q", "--jq",
  "-t", "--template", "--cache", "--hostname", "-p", "--preview",
]);
const FIELD_FLAGS = new Set(["-f", "--raw-field", "-F", "--field"]);

// Branches nobody may move or delete through the refs API (that is a merge without a pull request).
const PROTECTED_REF = /^(?:main|master|review-base|phasea-estop|live)$/;
const GRAPHQL_DENIED =
  /\b(?:mergePullRequest|deleteRepository|transferRepository|updateRepository|archiveRepository|(?:create|update|delete)BranchProtectionRule|(?:create|update|delete)RepositoryRuleset|(?:create|update|delete)Ref|updateRefs|(?:create|update|delete)RepositoryRule|(?:update|delete)IpAllowListEntry)\b/i;

function refuseApi(rest, env = process.env) {
  let method = null;
  let hasBody = false;
  let endpoint = null;
  const fields = [];
  for (let i = 0; i < rest.length; i++) {
    const a = rest[i];
    if (a.startsWith("--")) {
      const eq = a.indexOf("=");
      const name = eq < 0 ? a : a.slice(0, eq);
      const val = () => (eq < 0 ? rest[++i] : a.slice(eq + 1));
      if (name === "--method") method = String(val() ?? "").toUpperCase();
      else if (name === "--input") { val(); hasBody = true; fields.push("@input"); }
      else if (FIELD_FLAGS.has(name)) { fields.push(String(val() ?? "")); hasBody = true; }
      else if (VALUE_FLAGS.has(name)) val();
      continue;
    }
    if (/^-[^-]/.test(a)) {
      // Short-flag cluster (pflag accepts -iX POST, -iXPOST, -if k=v): scan each letter.
      const cluster = a.slice(1);
      for (let j = 0; j < cluster.length; j++) {
        const c = cluster[j];
        if (c === "f" || c === "F") {
          const inline = cluster.slice(j + 1).replace(/^=/, "");
          fields.push(inline || String(rest[++i] ?? ""));
          hasBody = true;
          break;
        }
        if (c === "X") {
          method = String(cluster.slice(j + 1).replace(/^=/, "") || rest[++i] || "").toUpperCase();
          break;
        }
        if ("HqtpR".includes(c) && j === cluster.length - 1) { i++; break; }
      }
      continue;
    }
    if (endpoint === null) endpoint = a;
  }
  if (method === "") return "gh-agent: raw `gh api` method (missing) is refused; use a typed gh command.";
  if (env.GH_AGENT_API_WRITES === "refuse") {
    if (method && !/^(?:GET|HEAD)$/i.test(method)) return `gh-agent: raw \`gh api\` method ${method} is refused; use a typed gh command.`;
    if (hasBody) return "gh-agent: raw `gh api` writes (fields or --input) are refused; use a typed gh command.";
    return null;
  }
  let path = String(endpoint ?? "").replace(/^https?:\/\/[^/]+\//i, "").replace(/[?#].*$/, "").replace(/^\/+|\/+$/g, "").toLowerCase();
  // Percent-encoded names (refs/heads/%6Dain, double-encoded too) are decoded before any check.
  for (let i = 0; i < 3 && /%[0-9a-f]{2}/.test(path); i++) {
    try { path = decodeURIComponent(path).toLowerCase(); } catch { return "gh-agent: a raw write with a malformed encoded path is refused."; }
  }
  const isGraphql = path === "graphql";
  const effective = method ?? (isGraphql || hasBody ? "POST" : "GET");
  if (/^(?:GET|HEAD)$/.test(effective) && !isGraphql) return null;
  if (isGraphql) {
    // A graphql call is always a POST; only mutations matter. A query read from a file or --input cannot be checked.
    if (fields.some((f) => /^query=@/.test(f) || f === "@input")) {
      return "gh-agent: graphql query from a file or --input cannot be checked for branch-rule, merge or repo-delete mutations, so it is refused; pass it inline.";
    }
    const text = fields.join("\n");
    if (GRAPHQL_DENIED.test(text)) {
      return "gh-agent: graphql mutations that change branch rules or repo settings, merge, move refs or delete a repo are refused.";
    }
    return null;
  }
  // gh fills `{branch}` from the local checkout, so the real target cannot be checked here.
  if (/\{branch\}|%7bbranch%7d/.test(path)) {
    return "gh-agent: raw writes with a `{branch}` placeholder are refused; name the branch.";
  }
  const seg = path.split("/");
  const repoScoped = seg[0] === "repos" && seg.length >= 3;
  const rest3 = seg.slice(3).join("/");
  if (effective === "DELETE" && repoScoped && seg.length === 3) {
    return "gh-agent: deleting a repository is refused.";
  }
  if (/(?:^|\/)rulesets(?:\/|$)/.test(path) || /(?:^|\/)branches\/.+\/protection(?:\/|$)/.test(path)
      || /(?:^|\/)protection(?:\/|$)/.test(path)) {
    return "gh-agent: writes to rulesets or branch protection are refused.";
  }
  if (repoScoped && seg.length === 3) {
    return "gh-agent: writes to repository settings are refused.";
  }
  if (repoScoped && /^(?:actions\/permissions|actions\/oidc|actions\/variables|security_and_analysis|private-vulnerability-reporting|vulnerability-alerts|automated-security-fixes|transfer$|autolinks|keys|hooks|interaction-limits|collaborators|invitations|environments|teams)/.test(rest3)) {
    return "gh-agent: writes to repository settings, access or environments are refused.";
  }
  if (/(?:^|\/)secrets(?:\/|$)/.test(path)) {
    return "gh-agent: writes to Actions, Dependabot or Codespaces secrets are refused.";
  }
  if (repoScoped && /^branches\/(.+)\/rename$/.test(rest3)) {
    const name = rest3.replace(/^branches\//, "").replace(/\/rename$/, "");
    if (PROTECTED_REF.test(name)) return "gh-agent: renaming a protected branch is refused.";
  }
  if (repoScoped && /^contents(?:\/|$)/.test(rest3)) {
    // A contents write lands on the default branch unless it names another one: that is a push to main.
    if (fields.some((f) => f === "@input")) return "gh-agent: a contents write from --input cannot be checked for its branch, so it is refused.";
    const branch = fields.map((f) => /^branch=(.*)$/i.exec(f)?.[1]).find((v) => v !== undefined);
    if (!branch || branch.startsWith("@") || PROTECTED_REF.test(branch.replace(/^refs\/heads\//i, "").toLowerCase())) {
      return "gh-agent: a contents write must name a non-protected branch (`-f branch=<feature-branch>`); writing to main or the default branch is refused.";
    }
  }
  if (repoScoped && /^pulls\/[^/]+\/merge$/.test(rest3)) {
    return "gh-agent: the merge endpoint is refused (cannot check here that review is satisfied); use `gh pr merge` after the review approval.";
  }
  if (repoScoped && rest3 === "merges") {
    return "gh-agent: the branch merge endpoint is refused (it merges without a pull request or review).";
  }
  if (repoScoped && /^git\/refs\/heads\/(.+)$/.test(rest3)) {
    const ref = rest3.replace(/^git\/refs\/heads\//, "");
    if (PROTECTED_REF.test(ref)) return "gh-agent: moving or deleting a protected branch through the refs API is refused.";
    if (effective === "POST" && fields.some((f) => /^ref=refs\/heads\/(?:main|master|review-base|phasea-estop|live)$/i.test(f))) {
      return "gh-agent: creating a protected branch name through the refs API is refused.";
    }
  }
  if (repoScoped && rest3 === "git/refs" && fields.some((f) => /^ref=refs\/heads\/(?:main|master|review-base|phasea-estop|live)$/i.test(f))) {
    return "gh-agent: creating a protected branch name through the refs API is refused.";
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
