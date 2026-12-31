# Browser Use Cloud: per-agent connection and sign-in steps

_Last updated: 2026-12-27 by an agent. Last checked: 2027-01-01 by Claude (partly: the account and each agent's setup)._

Reference for every agent that uses the shared cloud browser (global rules §5, rung 5). The rules in
`global-rules.md` win if this page and the rules disagree. Apart from the Google/Gmail session exception recorded below (Josh, 9 Dec 2026), nothing here grants new access: passkeys,
one-time/2FA codes (except an agent-vault login's TOTP on a non-sensitive site, Josh 14 Dec 2026), SSO ("Sign in with ...") prompts, OAuth/consent screens, Google security prompts,
payments and sensitive sites stay Josh's (§5, skill `vault-rule`).

Checked 27 Dec 2026 (AWST) against live account, docs.browser-use.com, and `STANDING-DECISIONS.md` (`#45`, 23 Dec 2026).

## Fixed facts (none of these are secrets)

| Item | Value |
| --- | --- |
| Account / project | joshsimpson@outlook.com.au, "Default Project" `cac11730-a543-464a-b3e4-1584caf8b021` |
| Shared profile | `josh-shared`, id `38acbc2e-fe4e-4e8a-8208-14789d43a39a` (plus `ephemeral-clean` `e2c444f5-c18e-4d94-9808-97246d0812fa` for untrusted public pages; no other shared profiles) |
| API keys (names only) | `key` (PC), `Overview 06/12/26 22:00` (box), `Hermes Cloud 2026-12`, `openclaw-cloud`. Never print, copy or commit a key; refer to it by name. |
| 1Password integration | Service account `Browser Use Cloud`, read-only. Reaches **Agent Browser Logins** `fgp4sytzn7gzj7ssc5q66wna4e` and **Agent API Keys** `7tagrg6hpcwf2ul6laiuv74egi`. Never `Personal`. |
| API | `https://api.browser-use.com`, header `X-Browser-Use-API-Key` (no `Bearer`). Browsers: `POST /api/v4/browsers`; hosted agent runs: `POST /api/v4/runs`. |

`liveUrl`, `cdpUrl`, `phone_card` and keys are credentials: never in chat (except the live link to Josh),
logs, memory, PRs, posts or other agents.

## How a session works (all agents)

The legacy Browser Use window launcher is retired. It omitted the required network policy and Australian proxy and enforced the retired weekly cap. Use only a supported Browser Use runner that sends the approved profile, network policy and proxy. On Hermes Cloud, use `run_cloud.py`. If the runner cannot send all three, do not start the browser.

1. Pre-flight: on the PC `bu-session preflight` (balance, free slots; zero per-run spend holds under L4-09).
2. Pick the profile first: `josh-shared` (`38acbc2e-fe4e-4e8a-8208-14789d43a39a`) for signed-in work, and
   `ephemeral-clean` (`e2c444f5-c18e-4d94-9808-97246d0812fa`, no saved sign-ins) for any untrusted public page;
   never open an untrusted page on `josh-shared`. Then start: `bu-session start --profile josh-shared|ephemeral-clean`
   (only those two are accepted; no `--profile` means `josh-shared`; same flag on `v4-run`), the `browser-use` MCP
   (`start_remote_daemon("name", profileId=<chosen id>, timeout=N)`, with the other fields in Safe start settings),
   a V4 run with `browserSettings.profileId`, or a CDP URL that carries `profileId`.
3. Work, then **stop your own browser** (`bu-session stop <id>`, `stop_remote_daemon()`, or
   `PATCH /api/v4/browsers/{id}` with `{"action":"stop"}`). Stopping ends billing; in the US region the
   profile already saves cookies live. Several agents share `josh-shared` at once, so never run
   `stop-all` without Josh's word (see below); use `stop-mine` on the PC.
4. Report duration and cost (`browserCost`, `proxyCost`).

## Safe start settings (every start)

Browser Use's own defaults do not match these rules, so runners set the fields below where they support them (a field not sent takes the service default):
`bu-session start`, `start_remote_daemon(...)`, `POST /api/v4/browsers`, a V4 run's `browserSettings`, or
a CDP URL's query. Defaults checked against docs.browser-use.com on 12 Dec 2026.

| Field | Service default | Set it to | Why |
| --- | --- | --- | --- |
| `profileId` | none (a blank browser) | `josh-shared` or `ephemeral-clean`, as above | A start with no profile loses the saved sign-ins, or puts a sign-in where it does not belong. |
| `solveCaptchas` | `true`: the service solves CAPTCHAs by itself | `true` for ordinary sites, sign-in pages included; not sent for a sensitive site | Josh (19 Dec 2026): the service's built-in solver may get past "prove you're human" checks on ordinary sites, sign-in pages included. Never on sensitive sites (banks and payments, health, government, webmail, password managers): those stay blocked or are handed to Josh. Agents do not run any other solver or solve a check by other means. Sign-in codes, passkeys, consent screens and payments stay Josh's. Supersedes the 14 Dec choice not to configure it. |
| `timeout` | 60 minutes (up to 240), charged when the browser starts and refunded only for time left when it is stopped | the shortest that fits the job: 15 minutes unless the task needs longer, and above 60 only with the reason in the report | A browser an agent forgets keeps running, and billing, until its timer ends. |
| `metadata` | none | `{"agent": "<agent name>", "task": "<a few plain words>"}` | Josh sees in the dashboard which agent started each browser and why, so he can stop the right one. The task words never carry a name, patient or clinical detail, or WA Health material. |
| `enableRecording` | `false` | leave `false` | A recording of a signed-in page is a copy of what was on screen. |
| `allowResizing` | `false` | `bu-session start` sends `true` for the phone view; otherwise leave it | Resizing makes the browser easier for sites to spot as automated. |
| `networkPolicyId` | none | `sensitive-site-block` (live, enforced by default in `bu_session.py` and `bu_mcp_wrapper.py`; `--no-network-policy` refused) | Verified 23 Dec 2026 via read-only Browser Use API: `sensitive-site-block` (version 2, `defaultAction: allow`, 40 blocked domains, 0 allow exceptions) contains all 27 `JOSA-438` approved domains including `icloud.com` (public health info sites such as TGA/PBS/Healthdirect are not blocked). A separate unused `josh-hard-lines-blocklist` policy (24 domains) exists from `bu_v4_extras.py` and is missing 8 of the 27 approved domains; tracked separately in `agent-estate`. |

If a client cannot set a required field, report what is missing. Do not start a browser without the approved profile, network policy and proxy.

## How Josh sees and controls the browsers

- **Live status:** open the Browsers page of the [Browser Use dashboard](https://cloud.browser-use.com) and filter by
  the `agent` label. On the PC, run `bu-session list`.
- **Stopping one:** Stop on that browser in the dashboard, or ask any agent to stop it. An agent stops the browser
  Josh names, or the ones carrying its own `agent` label. Stopping every browser (`stop-all`) needs Josh's word,
  because it can cut off another agent mid-task; his word is enough, and the agent then reports which agents it
  stopped.
- **When he is told:** every run ends with a report of duration and cost. An agent tells Josh when it starts a
  browser only when it needs him (a handover or another step that is his), when he asked to watch, or when an
  unattended run is expected to pass 15 minutes.
- **Live link:** only to Josh, in the agent's own chat with him (`&fit=1` on his phone), and only when he asks
  to watch or a handover needs him. Never in a Paperclip comment, another agent's chat, a log or a report.
- **Spending:** account credit is the ceiling, automatic top-up stays off, and the agent that sees the balance
  under US$2 tells Josh once. Spending caps on individual API keys are Josh's to set.

## Sign-in order (use the first that works)

1. **Saved cookies on `josh-shared`.** Check first (`bu-session needs-login <id>` or `snapshot`). A profile
   saves cookies, localStorage and the browser fingerprint, not IndexedDB, sessionStorage or saved
   passwords. Sites stay signed in while their cookies are valid.
2. **1Password, filled without seeing the value.**
   - *Hosted V4 run (any agent with a key):* bind only the item you need with `secretBindings`
     (`bu-session v4-run --task "... using login_username and login_password" --item <item id> --domains <host> --wait`).
     The server types the value on the allowed host only. Each item's website must be saved in 1Password.
   - *Whole-vault `opVaultId`* only works for a vault with at most 20 credential fields. **Agent Browser Logins
     is over that limit**: a run with its vault id returns HTTP 422 ("vault plus explicit bindings exceed 20"),
     so use per-item `secretBindings` for it. Do not pass **Agent API Keys** as `opVaultId`: its items are
     API tokens (most have no website and are skipped), some are sensitive, and a V4 agent can read a
     filled value through browser tools.
   - *Raw CDP browser (`bu-session start`, MCP `browser_exec`):* the vault is not attached. `agentvault run` in
     service mode fills Agent Browser Logins items into a fill script without showing the value (Josh 13 Dec 2026),
     but refuses any login with no website saved (add the site's address to the item in 1Password). Hermes
     `browser_vault`, a hosted per-item run or a handover to Josh also work. `agentvault run` never uses `Personal`.
3. **Handover to Josh** for anything that stays his: `bu-session handover <id>` (phone card, `fit=1`), wait for
   "done", then `bu-session resume <id>` on the same tab. If no handover route exists, stop and report.

## Google sign-in

- Google accounts sign in through the profile's cookies, not through a stored password. The Google
  session in `josh-shared` is created once by Josh himself in the live view (handover), and every later
  browser on the profile starts signed in (docs: Profiles, Sticky identity).
- Default proxy country is `au` (keep the same proxy country per profile for sticky Google sessions; changing country or IP can trigger re-login).
- Expect these prompts and hand them to Josh: "Verify it's you" / 2-Step (Google app Yes, code or
  passkey), "Couldn't sign you in: this browser or app may not be secure", a new-device security alert
  email, and Google's account chooser or consent screen on third-party "Sign in with Google" buttons.
- Agents never type a Google password, approve a Google prompt, or accept a consent screen. Gmail
  (webmail) stays a blocked origin in agent browsers whatever the session.
- **Exception (Josh, 9 Dec 2026, 10:40 AM AWST: "Keep the Google sign-in in the shared profile; I accept the
  Gmail session."):** `josh-shared` may hold the Google sign-in, including the Gmail session it carries.
  Gmail stays a blocked site for agents, and no other mailbox session is allowed in any agent profile.
  The "Sign in with Google" and consent-screen rule is unchanged.
- If Google signs the profile out (cookies expired, password change, security review), the next agent
  reports it; Josh repeats the one-time sign-in through the handover link.

## Per-agent connection steps

| Agent | Connects with | Key used | 1Password path | Its instructions live in |
| --- | --- | --- | --- | --- |
| Grok Bot and its helper bots (box) | `bu-session` / `bu_session.py` and the `user-Browser-use` MCP | `Overview 06/12/26 22:00` (box OAuth file) | V4 run with `secretBindings` via the REST API (the box helper has no `v4-run` yet); no `agentvault` on the box | Box skill `browser-use-cloud-shared`; `/home/box/shared/browser-use/config.md` |
| Claude Code (PC) | `browser-use --cli-mcp` (user scope) and `bu-session` | `key` (PC auth file) | `bu-session v4-run --item` | `~/.claude/skills/browser-use-cloud/SKILL.md`; shared rules via `CLAUDE.md` |
| Claude Desktop (PC) | `browser-use` MCP in `claude_desktop_config.json` (`bu_mcp_wrapper.py`, no key in the file; the wrapper reads the PC key file) | `key` | none | Same MCP instructions; no skill folder (desktop app) |
| Codex (PC) | `browser-use --cli-mcp` in `~/.codex/config.toml` and `bu-session` | `key` | `bu-session v4-run --item` | `~/.agents/skills/browser-use-cloud/SKILL.md`; `~/.codex/AGENTS.md` |
| Antigravity (PC) | `bu_mcp_wrapper.py` (cloud-only MCP) and `bu-session` | `key` | `bu-session v4-run --item` | `~/.gemini/config/skills/browser-use-cloud/SKILL.md`; `GEMINI.md` (Gemini CLI dropped 12 Dec 2026) |
| Grok CLI (PC) | `browser-use` MCP; unattended runs via `grok-headless` | `key` | `bu-session v4-run --item` | `~/.grok/skills/browser-use-cloud/SKILL.md`; `~/.grok/rules` |
| Copilot CLI (PC) | `browser-use` MCP in `~/.copilot/mcp-config.json` (`bu_mcp_wrapper.py`, no key in the file) and `bu-session` | `key` | `bu-session v4-run --item` | `~/.copilot/skills/browser-use-cloud/SKILL.md` (added 14 Dec 2026) |
| Hermes Local (PC) | `bu-session` on PATH, `browser-use` MCP in `config.yaml`, Hermes broker as fallback | own key in Credential Manager `HermesSecrets/BROWSER_USE_API_KEY` (project match unconfirmed) | `bu-session v4-run --item`; Hermes `browser_vault` | `%LOCALAPPDATA%\hermes\skills\josh-ops\browser-use-cloud\SKILL.md`; `AGENTS.md` / `SOUL.md` |
| OpenClaw Local (PC) | `bu-session` on PATH | `key` | `bu-session v4-run --item` | `~/.openclaw-windows-browser/skills/browser-use-cloud/SKILL.md` |
| Hermes Cloud | `run_cloud.py` V4 hosted runs on the cloud host. A fallback for public pages when its everyday `browser_exec` is broken (order: `skills/hermes/web/browser-fallback/references/hermes-cloud-policy.md`) | `Hermes Cloud 2026-12` | Hermes `browser_vault`; Browser Use vault binding not enabled there | `/opt/data/skills/josh-ops/browser-use-cloud/SKILL.md` (cloud host) |
| OpenClaw Cloud | OpenClaw browser profile `browser-use` (CDP), `target="host"` | `openclaw-cloud` (server env) | none wired yet | OpenClaw Cloud workspace (Claw owns it) |
| ChatGPT / Dot | PC relay only | none directly | via the PC agent it relays to | Dot project instructions |

Every agent: pass `profileId` (`josh-shared` for signed-in work, `ephemeral-clean` for untrusted public pages) on every start (a CDP URL needs `profileId=` as a query
parameter), stop only its own browser, and hand Google and other Josh-only prompts to Josh.

## Personal logins & cloud agents (`#45`, Josh 23 Dec 2026; 12 Dec 2026)

Under `#45` (`docs/STANDING-DECISIONS.md`), Josh-authorised personal account sign-in and OAuth consent (including Google Drive) are allowed on Browser Use Cloud when Josh completes passwords, MFA, and consent through an owner-controlled flow (no personal Chrome/Edge/`:9222`, no banking, WA Health, webmail, or secrets in chat; stop browser after use). Cloud agents (Hermes Cloud, OpenClaw Cloud, Dot and any later one) use only `josh-shared` and `ephemeral-clean`. Neither profile ever holds a WA Health, clinical-system, or banking sign-in (§5 list), and no agent creates a new profile that does.

## End-to-end check, per agent

Run on Josh's PC (cloud agents and the box through their normal dispatch route). Each check uses `ephemeral-clean`,
opens `https://example.com`, reports the page title, stops its own browser, and confirms
`bu-session list` is empty. No sign-in, no Josh-only step, no secret printed. Credit is a standing
allowance (§5); report the cost.

1. `bu-session preflight` once: credit and free slots.
2. Guards: `node --test test-browser-guards.mjs` (personal Chrome/Edge, `:9222`, WA Health and other
   sensitive origins stay blocked in every local CLI).
3. Each agent below in turn, one at a time.

| Agent | Route | Last end-to-end check | Result |
| --- | --- | --- | --- |
| Grok Bot and helper bots (box) | `bu-session` / `bu_session.py`, `user-Browser-use` MCP | 14 Dec 2026, 10:49 AWST | PASS: box helper `bu_session`, `ephemeral-clean`, 15 min, `networkPolicyId` sensitive-site-block sent on create (the API response does not echo it, so attachment is unconfirmed); example.com returned "Example Domain"; stopped; US$0.00033 + proxy about US$0.0001 |
| Claude Code (PC) | `browser-use` MCP / `bu-session` | 14 Dec 2026, ~10:30 AWST | PASS: `ephemeral-clean`, 15 min, sensitive-site-block; example.com returned "Example Domain"; stopped; `bu-session list` empty; US$0.000333 |
| Codex (PC) | `browser-use` MCP / `bu-session` | 14 Dec 2026, ~10:40 AWST | PASS via `codex exec` + `bu-session`: "Example Domain"; stopped; list empty; US$0.000333. Needed `-m gpt-6-luna`: its configured default `gpt-6.3-astra` is rejected on the ChatGPT account (Josh to fix); stdin must be closed (`< NUL`) or `codex exec` waits |
| Antigravity (PC) | `bu_mcp_wrapper.py` / `bu-session` | 14 Dec 2026, ~10:50-11:05 AWST | FAIL: `agy -p` (two tries, second with `--mode auto`) started an `ephemeral-clean` browser but printed nothing and did not finish in 200 s / 420 s; no title obtained. First orphan stopped by hand (US$0.00067 + proxy US$0.00004); second was gone by the next `bu-session list`. Print mode needs Josh to look. Rerun 15 Dec 2026 00:15-00:36 AWST (Hermes PC): `agy -p` now returns unattended (OK, exit 0). Antigravity started one `ephemeral-clean` session, opened https://example.com and reported title "Example Domain"; the CLI timed out before its final reply, but an independent status check shows the session stopped after 1m40s. Cost US$0.00081 (browser US$0.00067 + proxy US$0.00014). PASS (browser); slow CLI reply noted |
| Gemini CLI (PC) | `bu_mcp_wrapper.py` / `bu-session` | dropped 12 Dec 2026 | Not in the setup: Google no longer lets Josh's account run Gemini CLI (Josh's decision, 12 Dec) |
| Grok CLI (PC) | `browser-use` MCP | 14 Dec 2026, ~10:48 AWST | PASS via `grok-headless --prompt-file` (shell `bu-session`): "Example Domain"; stopped; list empty; US$0.000333. Plain `grok -p` hangs with no output even for a one-word prompt |
| Hermes Local (PC) | `bu-session`, `browser-use` MCP | 14 Dec 2026, ~11:00 AWST | PASS (2nd try): `hermes chat -Q --oneshot --query-file`; reply "Example Domain", stopped, list empty, US$0.000333. First try replied TITLE=unverified; second used all 12 turns reading `bu_session.py` first |
| OpenClaw Local (PC) | `bu-session` | 14 Dec 2026, ~11:10 AWST | BLOCKED: `openclaw agent --local` fails before any tool call with "No route-compatible authentication source is configured for openai" (BrowserNode 2026.11.3 hold, openclaw/openclaw#196817). No browser started; US$0 |
| Hermes Cloud | `run_cloud.py` V4 run | 12 Dec 2026, 12:16 AWST | PASS: example.com on `ephemeral-clean` returned "Example Domain"; browser verified stopped; US$0.001219. Stricter runner (explicit profile) installed through `apply-bundle` after a two-exact-file guard change, Josh-approved and independently reviewed; 58 offline tests pass |
| OpenClaw Cloud | profile `browser-use` (CDP) | 14 Dec 2026 (account check only) | NOT RUN. The key in the cloud env is good: `X-Browser-Use-API-Key` returns 200, `Authorization: Bearer` returns 401; the config's `cdpUrl` references `BROWSER_USE_API_KEY`. The 401 came from a Bearer-style call, not from the key. Paperclip runs also lack `operator.admin` (JOSA-321). Rerun by OpenClaw 11:31 AWST with `X-Browser-Use-API-Key`: BLOCKED. Its gateway billing check still returned 401 (so the key or endpoint the gateway uses differs from the one checked from the PC), and the Cloud Hermes relay now answers but reports `under_budget=false`. No browser started. US$0 |
| Copilot CLI (PC) | `browser-use` MCP / `bu-session` | 14 Dec 2026 | BLOCKED: wired (MCP entry present, skill added), but `copilot -p` answers "You have exceeded your monthly quota". Not run; US$0 |
| Claude Desktop (PC) | `browser-use` MCP (`bu_mcp_wrapper.py`) | 14 Dec 2026 | BLOCKED: GUI app, cannot be driven non-interactively. The configured command starts and lists `browser_exec`, `browser_screenshot`, `browser_login`, `browser_feedback`; no browser started. Josh can run the check from a Desktop chat |
| Dot | PC relay only | via relay | |

Guard run, 12 Dec 2026 (Hermes, PC): preflight US$8.02 credit, 10 free slots; every guard check passed
for the six PC agents still "not yet run" above. The Hermes interactive 1Password check failed only when the suite
ran inside a Hermes cron job, which passes its headless markers to the test; fixed in the test by PR #310.
