---
name: browser-fallback
description: Use when the Hermes browser is blocked or fails and you must choose the next browser step.
version: 1.0.0
metadata:
  hermes:
    tags: [browser, fallback, browser-use, cost-cap, privacy]
    related_skills: [browser-login, hermes-browser-operations, blocked-page-recovery]
---

# Browser fallback order

Use the first browser that can do the job. Step down only when the one above has really failed, not at the first hiccup.

## The order (frozen by Josh)
1. **Hermes browser.** The lasting profile with its cookies and sign-ins. Default for everything.
2. **Browser Use Cloud.** Hosted browser with stealth, proxies and CAPTCHA solving. Second step.
3. **Josh's Chrome or Edge.** On the PC, only when 1 and 2 cannot do it.
4. **OpenClaw.** Last. Hand it the task through the `openclaw-control` skill.

## When to step down
- Hermes browser blocked by a bot wall, WAF, 403/429 or CAPTCHA that `blocked-page-recovery` did not fix: go to Browser Use Cloud.
- Browser Use Cloud fails, is capped out, or the site refuses it: go to Josh's Chrome or Edge.
- Josh's Chrome or Edge cannot do it: go to OpenClaw.
- A broken Hermes browser (crashed, stale session) is fixed with `hermes-browser-operations` first; that is a repair, not a step down.

## Browser Use Cloud limits
- At most **$5 a week** in total. **No automatic top-up**, ever.
- Set a **cost cap on every job** before it starts. Check the week's spend first; if the cap is reached, skip to step 3 and say so.
- Never raise the cap or top up. Tell Josh instead.

## Stay on the Hermes browser
- Any site that needs Josh's logins stays on the Hermes browser. Do not move a signed-in job to Browser Use Cloud.
- If a login is missing, use `browser-login` (Josh logs in) or the `vault-rule` route. Never ask for or accept a password in chat.

## Never on the fallbacks
- No clinical sites and no patient data on Browser Use Cloud, Josh's browser or OpenClaw. If a task touches either, stop and ask Josh.
- Synthetic data only when testing.

## Report
Say which step you used and why you left the one above, in one line. If you stopped at a cap or a rule, say that plainly.
