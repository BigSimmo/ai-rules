# Which agent suits which job

_Last updated: 2026-12-30 by an agent. Last checked: 2027-01-01 by Claude (partly: still names Hermes Cloud for long jobs; Josh moved its jobs away on 31 Dec 2026)._

One page for Josh and for every agent. Find the job, use the first choice, and fall back to the next one if it is paused or offline. Asked for by Josh on 24 Dec 2026.

**Before handing work on:** check the agent is not paused or in error in Paperclip. Whether something is working today changes too often for this page; the blueprint (`system-ledger`, private) and Paperclip hold that.

## By job

| Job | First choice | Next | Why |
|---|---|---|---|
| Talk something through, plan, decide, approve | Claude, "AI System" project main chat | Any agent Josh is already chatting to | It holds the list of what waits on Josh and passes work on |
| Big build with several steps | Claude project thread or Claude Code | Codex, then Antigravity | Works in the cloud while the PC sleeps |
| Code change, failing check, pull request | Codex | Claude Code | Strong at code; can work from GitHub alone |
| Independent review of someone else's change | An agent that did not write it: Codex for Claude's work, Claude for Codex's | Antigravity | A reviewer must not be the author |
| Something on the PC: files, programs, installs | Hermes Local | Claude or Codex on the PC, then OpenClaw Local | Already lives there; needs the PC awake |
| Everyday PC chores from the cloud | Dot | Hermes Local | Has its own limited account; no sign-ins, keys or clinical folders. Cannot be started on demand |
| Web pages with many clicks | OpenClaw Cloud | OpenClaw Local for jobs that need the PC browser | Runs its own browser for a long time |
| Long job that must keep going, timed jobs, chasing stuck work | Hermes Cloud | OpenClaw Cloud | Always on, does not need the PC |
| Quick question from the phone | Hermes on Telegram | Claude app | Fastest reply |
| Email: sort, file, draft | Hermes Mail (on the PC) | Claude, with the mail connector | Send email only through a verified one-use draft route after Josh approves the exact message. This includes replies and other work accounts. Email from the WA Health mailbox is draft-only: Josh sends it himself. Never send email to WA Health about policy or access. Hold uncertain messages as drafts. |
| Clinical question | Any agent with the clinical library, giving the source page | | Open the original document before relying on a dose. Clinical sign-off is Josh's alone |
| Heavy computing: reading scans, large searches, model runs | Josh's Google Colab, started by any agent | | Prepaid consumer Colab Pro+ units only; follow skill `colab-operator` for what may go there. Paid Cloud GPUs (`cloud-gpu`) and expensive cloud environments stay off by default and require Josh's express permission in chat every time before turning on |
| Second opinion on a plan or a document | Claude Duet | Codex | Separate account; collects its jobs hourly in the daytime, so not for anything urgent |
| Web research and triage | Claude | Grok, when it has credit | |

## Not for new work

- **Retired:** Gemini CLI as a job worker, OpenCode, Trae, Command Code, Crosswalk. GitHub Copilot is being removed.
- **Summarizer:** paused, never used. Do not assign or resume it.
- **Claude Desktop:** only when Josh is using it himself. It signs in to Paperclip as Josh, so it must never approve anything for him.
- **Cursor cloud agents:** banned in PsychSift.

## Rules that hold whoever does it

- One job, one owner. Give the goal, the files or area, and what "done" means.
- Ward Flow is made-up data only, and PsychSift, Ward Flow, Caring Contacts and Communication stay separate.
- This page chooses who does a job. It gives no agent new permission.
