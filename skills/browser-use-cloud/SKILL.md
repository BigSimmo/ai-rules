---
name: browser-use-cloud
description: "Run Browser Use Cloud (josh-shared) with 1Password auth and phone-friendly handover across local/cloud agents."
metadata:
  owner: ai-rules
  version: "1.0.0"
  last-verified: "2026-12-17 antigravity: reconciled canonical skill and verified via sync_delivery"
---

# Browser Use Cloud (`josh-shared`) — Autonomous Playbook

Run isolated cloud browser sessions on Browser Use Cloud using the shared `josh-shared` profile (`38acbc2e-fe4e-4e8a-8208-14789d43a39a`).

- **Untrusted public pages use `ephemeral-clean`** (id `e2c444f5-c18e-4d94-9808-97246d0812fa`, created 11 Dec 2026, no logins or cookies): pass `profileId="e2c444f5-c18e-4d94-9808-97246d0812fa"` to `start_remote_daemon` (or `--profile ephemeral-clean` to `bu-session`). Never sign in on it. `josh-shared` is only for permitted logged-in work.
- **Fleet note:** This playbook and the `josh-shared` profile are shared across **Antigravity**, **Codex**, **Claude Code**, **Grok / `grok-headless`**, **Hermes Local**, **OpenClaw Local**, and **Cloud Hermes / OpenClaw Cloud**. All 7 local MCP clients (Antigravity, Gemini CLI, Codex, Claude Code, Grok, `grok-headless`, and Hermes Local) launch through `C:\Users\joshs\Tools\browser-use-shared\bu_mcp_wrapper.py` with `BROWSER_USE_NO_UPDATE_CHECK=1`, `BH_OPEN_LIVE_URL=0`, automatic Perth AU proxy (`au`), and required server-side `sensitive-site-block` (`networkPolicyId`): local Chrome/Chromium is never driven. The CLI and wrapper default to 15 minutes. Antigravity, Gemini CLI, Codex, Grok CLI, Claude Code, Claude Desktop and Copilot set BU_DEFAULT_TIMEOUT=30. Recording is opt-in. Verify other routes separately.

## Scope & Hard Lines

- **Allowed targets only:** Public or non-sensitive sites and synthetic data only. Never open WA Health (`health.wa.gov.au`), banks, `my.gov.au` or government portals, webmail, `1password.com`, or any patient/clinical data.
- **No personal browsers or `:9222`:** Never attach to Josh's personal Chrome or Edge profiles or port `9222`.
- **Multi-agent concurrency:** Sibling agents share `josh-shared` simultaneously. **NEVER run `bu-session stop-all`** when sibling agents may be active — track and stop ONLY your own `browser_id` (`bu-session stop <id>` or `stop_remote_daemon()`).
- **No secret or live-link leakage:** Never print, log, or save `liveUrl`, `live_url_phone`, `phone_card`, `cdpUrl`, API keys, tokens, cookies, or passwords to files, memory, logs, PRs, or screenshots.
- **Spend:** No weekly cap (Josh, 9 Dec 2026). Report each session's cost, warn Josh if the credit balance drops below US$2, and keep automatic top-up off.

## Fast Route Decision Tree

Pick the lightest rung that can finish the job; never jump straight to a browser if an API or fetch works:

1. **Connector / API:** Use an approved MCP or API connector first (zero browser spend).
2. **Plain fetch:** Use `web_search` / `web_extract` or plain HTTP fetch for static public pages.
3. **Mandatory pre-flight before starting any cloud browser:**
   - Run `bu-session preflight` (`[--max-active 8] [--min-usd 0.50]`) — fast, zero-spend check that verifies `spend-hold.json` is inactive, credit balance is above minimum, and active sessions are under the multi-agent concurrency limit (exits non-zero if blocked; warns if balance < US$2).
4. **`browser-use` MCP (`browser_exec`):** Default interactive cloud route across Antigravity (`~/.gemini/config/mcp_config.json`), Codex (`~/.codex/config.toml`), Claude Code (`~/.claude.json`), Gemini CLI (`~/.gemini/settings.json`), and Grok / `grok-headless` (`~/.grok/config.toml` / `grok-headless/config.toml`).
   - **Step 1 (recommended):** Run `bu-session preflight`, then call `start_remote_daemon` before any `new_tab`/`goto_url`/`page_info` (pass `profileId="38acbc2e-fe4e-4e8a-8208-14789d43a39a"` for `josh-shared` or `profileId="e2c444f5-c18e-4d94-9808-97246d0812fa"` for `ephemeral-clean`; the wrapper enforces the configured timeout, `proxyCountryCode="au"`, and required `networkPolicyId`; pass `timeout=60` or more when Josh may need to take over). Record the returned `browser_id` so you stop only your own session with `stop_remote_daemon()`:
     ```python
     b = start_remote_daemon("work", profileId="38acbc2e-fe4e-4e8a-8208-14789d43a39a", timeout=15)
     print({"browser_id": b.get("id")})
     ```
5. **`bu-session` Autonomous CLI:** Use when MCP is not loaded, for scripted control, or for structured snapshots, phone handover, and downloads:
   - `preflight`, `start`, `snapshot`, `act`, `tabs`, `switch-tab`, `screenshot`, `downloads`, `needs-login`, `fill-login`, `handover`, `wait-handover`, `resume`, `resize`, `proxy-set`, `stop`, `stop-mine`, `list`, `doctor`, `integrations-search`, `connect`, `integration-status`, `network-policy-ensure`, `network-policy-list`, `workspace-list`, `workspace-create`, `workspace-upload`, `v4-events`, `session-queue`, `session-cost`, `session-cost-cap`.
   - Desktop start: `bu-session preflight` then `bu-session start --minutes 30 --url <URL>` (defaults to `--proxy au` for Perth geo-match and requires the `sensitive-site-block` `networkPolicyId`; `proxy-set <id> us|au|none` switches proxy live; `call()` retries transient 429/5xx on GET and stop).
   - Immediate phone start (`430x844`): `bu-session preflight` then `bu-session start --phone --minutes 15 --url <URL>`.
6. **Hosted Browser Use V4 (`v4-run`, workspaces, queue, & `v4-handover`):** Defaults to `gpt-6-luna` (pass `--model bu-ultrafast` for ultra-fast scrapes). Use for long multi-step clicking, form wizards, structured JSON extraction (`--output-schema`), cost-capped warm sessions (`--keep-alive`, `--max-cost`, `session-queue`, `session-cost-cap`), workspace file uploads (`workspace-upload` + `--attach-file`; note `/browsers/{id}/files` currently returns 404 in prod), sanitized failure traces (`v4-events <run_id>`), or AgentMail (`--agentmail`). Inside REST `v4-run`, Browser Use natively provides `_1password` (`--item`/`--vault`) and `AgentMail`; the other 11 connected Browser Use Cloud OAuth integrations (`github`, `gmail`, `googlecalendar`, `googledrive`, `notion`, `outlook`, `supabase`, `browser_use`, `cloudflare_mcp`, `one_drive`, `sentry`) belong to Browser Use Cloud's dashboard UI runs, so for direct local API calls use your agent's native MCP/CLI connectors (`gmail`, `gcalendar`, `gdrive`, `outlook-local`, `notion_notion`, `cloudflare`, `sentry_sentry`, `gh`, `agentvault`). Use `bu-session integrations-search <query>` and `bu-session connect <provider>` to discover/link apps (all mail/calendar actions still follow confirm-before-send and WA Health Draft-Only hard lines).
7. **Rung 4 Local Phone Fallback (`agent-browser-live.py`):** Use ONLY when the task requires PC-local access (localhost or local-only auth):
   ```powershell
   %LOCALAPPDATA%\hermes\pc-control\agent-browser-live.py start --manual-private
   ```
   Send Josh `https://browser.joshsimpson.me/p/8448/#t=<secret>` (never send bare `localhost` or `*.ts.net` links to his phone, and never log the `#t=` URL).

## Grok Bot Autonomous Problem-Solving Loop

Work systematically in short inspect -> act -> verify cycles; never click blindly or escalate on the first UI hiccup:

1. **Inspect first:**
   - Run `bu-session snapshot <id>` (returns structured `headings`, `alerts`, `buttons`, `links`, `inputs` metadata without values, `needs_human`, and `reasons`, with `text_preview` redacted on password/OTP screens) or inspect `cdp("Accessibility.getFullAXTree")["nodes"]` in `browser_exec`.
2. **Clear friction safely:**
   - Run `bu-session act <id> dismiss-banners` when cookie banners, newsletter modals, or overlay popups block interaction.
   - **Never** auto-accept OAuth consent, payment, checkout, account-delete, or login-submit dialogs.
3. **Handle multi-tab flows cleanly:**
   - When a link or SSO button opens a popup or new tab, list tabs with `bu-session tabs <id>` (query/fragment stripped) and switch with `bu-session switch-tab <id> <index_or_id_prefix>`.
4. **Execute + verify every state change:**
   - Act via `bu-session act <id> <action>` (`goto`, `click`, `type`, `press`, `scroll`, `wait-for`, `back`, `reload`) or `browser_exec` (`click_at_xy`, `fill_input`, `js`).
   - Note: `act <id> type` fails closed on password or OTP/2FA fields; use `fill-login` or `handover` instead.
   - Re-verify URL, title, alerts, and expected state via `bu-session snapshot <id>` or `bu-session page <id>` before moving to the next step.
   - Capture visual evidence with `bu-session screenshot <id> --out <path>` (refused on password/OTP screens) and pull remote downloaded files with `bu-session downloads <id> --save-dir <dir>`.
5. **Troubleshoot and self-heal before escalating to Josh:**
   - On missing or obscured elements: wait (`act <id> wait-for --selector ...` or `--text ...`), dismiss banners, scroll (`act <id> scroll --dy 500`), retry an alternate CSS selector or `--text` / `--xy` target, or recover navigation with `act <id> back` / `reload` (checking `tabs` in case focus shifted).
   - Escalate to Josh only for genuine human gates (Layer 3) or hard policy/spend blocks.

## 3-Layer Auth & Phone-Optimised Handover

Move through layers in strict order: reuse cookies first, blind-fill simple username/password forms next, and hand over on mobile for anything interactive or sensitive.

- **Layer 1 — Persistent cookies (`josh-shared`):**
  - `josh-shared` (`38acbc2e-fe4e-4e8a-8208-14789d43a39a`) shares cookies across Antigravity, Codex, Claude Code, Grok / `grok-headless`, Hermes Local, OpenClaw Local, and Cloud Hermes / OpenClaw Cloud.
  - Check whether you are already signed in first via `bu-session snapshot <id>` or `bu-session needs-login <id>` + `bu-session page <id>`.

- **Layer 2 — 1Password automated fills (simple non-sensitive logins only, zero PC code):**
  - **Layer 2a — Browser Use Cloud `_1password` plugin (PRIMARY for `Agent Browser Logins`, 100% cloud-side, zero PC prompt/code):**
    - Check `_1password` status via `bu-session integrations`.
    - Browser Use Cloud V4 enforces a 20-binding-per-run cap, so loading all 92 items of `Agent Browser Logins` (`fgp4sytzn7gzj7ssc5q66wna4e`) via whole-vault `--vault` fails with HTTP 422. Instead, pull an individual item from `Agent Browser Logins` directly via Browser Use Cloud's built-in `_1password` plugin on `josh-shared` (server-side, zero PC code or desktop unlock, cookies saved straight back to `josh-shared`), or target a `<=20`-binding vault (`--vault`, never `Personal`, optional `--allowed-domains`):
      ```powershell
      # Primary: per-item login from Agent Browser Logins (add ,one-time-password to --fields when TOTP is stored)
      bu-session v4-run --task "Open <url> and sign in using login_username and login_password" --item <26-char-item-id> --domains <host> --wait
      # Whole <=20-binding vault
      bu-session v4-run --task "<task>" --vault <vault_id_lte_20_bindings> --wait
      ```
    - Find the 26-char `itemId` metadata-only via `agentvault` `find_login` (silent service-account mode) or a known ID. Subsequent `browser-use` MCP / `bu-session` turns inherit the authenticated `josh-shared` cookies automatically.
    - Check/stop runs with `bu-session v4-status <run_id>` and `bu-session v4-stop <run_id>`. If a V4 run hits 2FA/CAPTCHA, generate a mobile handover card from it with `bu-session v4-handover <run_id> --site "<Site>" --action "<Action>"`.
  - **Layer 2b — Local `agentvault` MCP blind-fill in silent service-account mode (in-tab fallback, also zero PC prompt/code):**
    - Use when an interactive `josh-shared` tab is already open on the login page and you want an instant in-tab blind fill without launching a V4 run.
    - Runs in default service-account mode (`OP_LOAD_DESKTOP_APP_SETTINGS=false`, Windows Credential Manager), so it never prompts Josh for a PC code on `Agent Browser Logins` (never use `AGENTVAULT_AUTH=desktop` for `Agent Browser Logins`; desktop mode is strictly for human-approved `Personal` lookups).
    - Call `agentvault` `find_login` -> `agentvault` `run` to inject `BU_FILL_USERNAME` and `BU_FILL_PASSWORD` into `bu-session fill-login <id> --submit` (agent never sees raw secret values).

- **Layer 3 — Phone-optimised human takeover:**
  - **Never automate:** 2FA/OTP codes, passkeys/WebAuthn, SSO ("Sign in with ..."), OAuth consent screens, CAPTCHAs/anti-bot challenges (except the service's built-in solver on ordinary sites, sign-in pages included; never a sensitive site, Josh 19 Dec 2026), payments, or unstored logins.
  - Handover flow:
    1. **Pause all browser input immediately.**
    2. Use the current session. The PC viewer fits the device automatically. Add `--mode desktop` for a desktop handover.
    3. **Generate handover card:**
       ```powershell
       bu-session handover <id> --site "<Site>" --action "<Action>" [--extend-to 60]
       # --extend-to: the API cannot extend a running browser, so if fewer minutes remain it saves cookies,
       # stops it and reopens the same page in a fresh josh-shared browser (unsent form text is lost).
       # For an MCP-started browser, pass its browser id (print start_remote_daemon(...)['id']).
       ```
       (Or `bu-session v4-handover <run_id> --site "<Site>" --action "<Action>"` for hosted V4 runs.)
    4. Privately send Josh only the returned three-line `phone_card` or `desktop_card` as appropriate. Keep the link unchanged. Never log, save or screenshot it.
    5. **Wait for control on the same tab.**
       - When `handback` is `button`, run `bu-session wait-handover <browser_id>` on the PC. Wait for `resumed=true`. A timeout, lost connection, or disappearing login prompt does not return control. Keep waiting while control is human. An expired or replaced link needs a current handover.
       - If the direct provider card asks for a reply, wait for Josh to reply done.
       - After handback, run `bu-session resume <browser_id>` to restore the desktop viewport and check the current page. Handback alone does not establish sign-in or authorise other actions.
       - **Do NOT refresh or restart the browser.** Continue autonomously from the returned `snapshot`.

## Keep an authorised sign-in available

Reuse the same approved profile for the same site. Check the current signed-in state before requesting credentials. Stop only the Browser Use session you own. On reopening the same profile, check the site again before assuming the session survived.
For Hermes Local, stay in the original agent Chrome or Edge profile. For OpenClaw Local, the default openclaw and visible profiles have separate stores. Keep handovers in the original profile. Never export or transfer cookies or saved passwords. Keep public browsing isolated and respect provider checks.

## Routine settings work on a permitted site

For a requested settings change, check the domain, signed-in account, workspace and current value before editing. If the requested value is already set, verify it and stop. Use an existing authorised session first. If signed out, follow the sign-in order in this guide and use only the matching agent-vault item through the supported fill-only integration. Never put the value in a prompt or log.

Change only the requested setting. Keep existing approval boundaries for deployment, billing, access grants and other protected actions. Reload the page and verify the saved value. If a save times out, check the current value before retrying. Report only the result and any remaining blocker.

If the MCP launcher has a technical startup failure, use the documented CLI preflight and policy-protected start on the same approved profile. Do not switch routes after an access denial. Stop only your own browser and check its final status. If owner verification is required, preserve the permitted session for handover without exposing connection URLs.

## Verify network-policy changes

1. Back up launchers before changing them; test CLI and MCP starts separately, including explicit policy-override rejection and fail-closed behavior if wrapper installation fails.
2. Run launcher tests and read the provider policy back; these establish configuration, not live enforcement. Check policy attachment in the browser response when available, and report an absent or mismatched field as unconfirmed.
3. Use a signed-out, non-sensitive public page for a live canary; verify its expected content, then stop only that browser and read its final status and cost. Successful allowed-page navigation does not prove blocked sites are denied: report denial as unverified until a safe controlled blocked-domain test demonstrates it.

## Mandatory Stop, Spend & Health Checks

1. **Always stop ONLY your own session on completion or error:** Track your own `browser_id` and stop it with `stop_remote_daemon()` (MCP) or `bu-session stop <id>` (CLI) so cookies persist to `josh-shared` and billing stops. **NEVER run `bu-session stop-all`** when sibling agents may be active (`bu-session stop-mine` also scopes to browsers started on this PC and keeps handed-over sessions unless `--include-handover`). A background saver stops each browser ~75 s before its timeout so cookies are still saved.
2. **Verify your session stopped:** Confirm `bu-session status <id>` reports `"stopped"` (and your `browser_id` is absent from `bu-session list`; sibling agents may have other active sessions).
3. **Report cost & watch balance:** Report session cost from `bu-session status <id>` (or V4 `totalCostUsd`), check `bu-session whoami` (or `bu-session preflight`), and warn Josh if credit balance drops below US$2.
4. **Health diagnostics:** Run `bu-session doctor` (read-only, zero spend) to verify cloud balance, profile, `browser-use` MCP, fleet config/skill parity, `agentvault`, Rung 4 tunnel readiness, and `spend-hold.json`.
