---
name: browser-fallback
description: Use when a browser step is blocked or fails and you must choose the next rung of the browser ladder.
version: 1.0.0
metadata:
  hermes:
    tags: [browser, fallback, browser-use, cost-cap, privacy]
    related_skills: [browser-login, hermes-browser-operations, blocked-page-recovery]
---

# Browser ladder

Use the first browser that can do the job. Step down only when the one above has really failed, not at the first hiccup.

## The ladder (rules section 5; start at the top, stop at the first rung that works)
0. A connector for the service.
1. Your own plain fetch or search.
2. Your own throwaway browser for a public page that needs clicking (empty profile, no sign-ins).
3. The one agent browser on this machine (OpenClaw's), headless, for sign-ins Josh chose or longer jobs. Hand it the task through the `openclaw-control` skill.
4. The same browser with its window, on Josh's request or for his take-over.
5. Browser Use Cloud when rungs 1 to 4 are blocked by the site.
6. Stop and put it on Josh's list.
Never attach to Josh's own Chrome or Edge, never copy their cookies, never fill a login from a vault. Two agents never drive the desktop at once.

## When to step down
- Blocked by a bot wall, WAF, 403/429 or CAPTCHA that `blocked-page-recovery` did not fix: go to the next rung.
- Browser Use Cloud fails, is capped out, or the site refuses it: rung 6 (tell Josh).
- A broken browser (crashed, stale session) is fixed with `hermes-browser-operations` first; that is a repair, not a step down.

## Browser Use Cloud limits
- At most **$5 a week** in total. **No automatic top-up**, ever.
- Set a **cost cap on every job** before it starts. Check the week's spend first; if the cap is reached, go to rung 6 and say so.
- Never raise the cap or top up. Tell Josh instead.

## Stay on the agent browser
- Any site that needs Josh's sign-ins stays on the agent browser (rung 3 or 4). Do not move a signed-in job to Browser Use Cloud.
- If a sign-in is missing, put it on Josh's list (`browser-login`: Josh signs in himself). Never ask for or accept a password in chat.

## Never on the fallbacks
- Browser Use Cloud may be used for public or synthetic clinical material when the task and route are otherwise permitted.
- Never send patient data, WA Health material, banking data or personal sign-in data to Browser Use Cloud. If a task needs that information, use only a separately authorised route or stop and tell Josh.
- Use synthetic data for automated tests.

## Report
Say which step you used and why you left the one above, in one line. If you stopped at a cap or a rule, say that plainly.
