---
name: browser-fallback
description: Use before any web browsing on Hermes Cloud, and whenever a browser route fails. Picks the route and the next step.
version: 2.4.0-cloud
metadata:
  hermes:
    tags: [browser, fallback, reliability, privacy]
    related_skills: [browser-login, browser-use-cloud, blocked-page-recovery]
---

# Browser policy for Hermes Cloud

Always start at the first route that can do the job. Move down only on a failure listed below. No route here needs Josh's PC, except the Agents browser request below. Cloud has no personal browser connection. Offer a PC handoff when needed. The PC agent needs Josh's explicit permission in its chat for this task and an approved integration (§5). Never transfer sessions or cookies.

| Order | Route | Use it for |
|---|---|---|
| 1 | Connector or API | Anything a connected service can do itself |
| 2 | `web_search`, `web_extract` | Reading public pages, no clicking or sign-in |
| 3 | `browser_exec` (cloud browser) | **The everyday browser.** Clicking, forms, and pages route 2 can't read. Sign-ins go through `browser_vault` |
| 4 | `browser_exec` with `local=true` (this server's own Chromium) | Public pages when route 3 has failed |
| 5 | Browser Use hosted run (`browser-use-cloud` skill, `ephemeral-clean`) | Public pages when `browser_exec` itself is broken |
| 6 | `browser-login` window | Josh must sign in himself, or a saved sign-in must last between days |
| 7 | Stop and tell Josh | Nothing above works, or the site is off limits |

Don't use the `tab_*` or `browser_context_status` tools here: they need a Chrome extension that isn't connected to this server.

**A site Josh has signed in to for agents (starting with Colab and Hostinger):** if routes 1 to 3 can't do it, ask Claude. Create a Paperclip task in the job's project (Agent Ops if none fits), assigned to `claude-cli`, with a title that starts `[agents-browser]`, saying the site, the exact job, what counts as finished and any approval Josh gave, with his words and the time. If the task says that browser is off, cancel the task, then go to route 6. If the PC is off, or nobody has picked the task up within 30 minutes, cancel the task so it can't run later, then go to route 6.

## When to move on
- **Slow page:** wait up to 60 seconds, then reload once.
- **Browser failed to start, dropped, or timed out:** try once more in a new named session, then go to the next route.
- **The same tool error twice, such as `TypeError` or `[TOOL_ERROR]`:** the tool is broken. Go straight to route 5 for public pages and report the fault.
- **`BLOCKED` by an approval check:** this is a rule, not a fault. Don't go round it with another route. Report it.
- **Site down or address not found (checked on two routes):** say so. Never guess the contents.
- **CAPTCHA or bot check:** don't try to beat it. Go to route 6, or stop.
- Two routes at most after the first failure, then stop the browser step, report it and finish the rest.

## Never do an action twice
If a send, submit, buy, delete or save may have gone through before the failure, don't repeat it on another route. Read the page back first. If that can't settle it, stop and tell Josh.

## Sign-ins
- Use `browser_vault` in the same `browser_exec` session. Call `list` first. Never print, type or ask for a password or code.
- Cloud sessions last about 5 minutes, so sign in, do the job and finish in one go. If it expires, sign in again once.
- Each `browser_exec` cloud browser is new, so expect to sign in each time. Don't treat that as a fault.
- Don't sign in on routes 4 or 5.
- Passkeys, texted or emailed codes, Google or Microsoft sign-in, consent screens and payments go to Josh through route 6.

## Off limits on every route
WA Health and other clinical portals, banks, government accounts, webmail and password managers. No patient information. Use made-up data for tests. `browser_exec` refuses code that names a listed site, but it can't see where a link or redirect leads, so check the page address and leave at once if you land on one.

## Before saying it worked
Check the final page address and one piece of text that proves the result. A tool reporting success isn't proof.

## Report
Say which route worked, what failed before it, and anything Josh must do. Browser Use credit: warn below US$2; no top-ups.
