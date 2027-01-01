# Which agent suits which job

_Last updated: 2027-01-02 by Claude. Model column added; long and timed jobs moved from Hermes Cloud, as Josh did on 31 Dec 2026._

One page for Josh and for every agent. Find the job, use the first choice, and fall back to the next one if it is paused or offline. Asked for by Josh on 24 Dec 2026.

**Before handing work on:** check the agent is not paused or in error in Paperclip. Whether something is working today changes too often for this page; the blueprint (`system-ledger`, private) and Paperclip hold that.

## By job

| Job | First choice | Next | Model | Why |
|---|---|---|---|---|
| Talk something through, plan, decide, approve | Claude, "AI System" project main chat | Any agent Josh is already chatting to | Balanced | It holds the list of what waits on Josh and passes work on |
| Big build with several steps | Claude project thread or Claude Code | Codex, then Antigravity | Balanced; Top for the design | Works in the cloud while the PC sleeps |
| Code change, failing check, pull request | Codex | Claude Code | Balanced | Strong at code; can work from GitHub alone |
| Independent review of someone else's change | An agent that did not write it: Codex for Claude's work, Claude for Codex's | Antigravity | Top | A reviewer must not be the author |
| Something on the PC: files, programs, installs | Hermes Local | Claude or Codex on the PC, then OpenClaw Local | Light, or Balanced for installs | Already lives there; needs the PC awake |
| Everyday PC chores from the cloud | Dot | Hermes Local | Light | Has its own limited account; no sign-ins, keys or clinical folders. Cannot be started on demand |
| Web pages with many clicks | OpenClaw Cloud | OpenClaw Local for jobs that need the PC browser | Balanced | Runs its own browser for a long time |
| Long job that must keep going, timed jobs, chasing stuck work | Claude project thread or scheduled task | OpenClaw Cloud | Balanced | Runs in the cloud, does not need the PC. Hermes Cloud still coordinates, but takes no new long or timed jobs |
| Quick question from the phone | Hermes on Telegram | Claude app | Light | Fastest reply |
| Email: sort, file, draft | Hermes Mail (on the PC) | Claude, with the mail connector | Light to sort, Balanced to draft | Send email only through a verified one-use draft route after Josh approves the exact message. This includes replies and other work accounts. Email from the WA Health mailbox is draft-only: Josh sends it himself. Never send email to WA Health about policy or access. Hold uncertain messages as drafts. |
| Clinical question | Any agent with the clinical library, giving the source page |  | Top | Open the original document before relying on a dose. Clinical sign-off is Josh's alone |
| Heavy computing: reading scans, large searches, model runs | Josh's Google Colab, started by any agent |  | Light (it only starts and checks the job) | Prepaid consumer Colab Pro+ units only; follow skill `colab-operator` for what may go there. Paid Cloud GPUs (`cloud-gpu`) and expensive cloud environments stay off by default and require Josh's express permission in chat every time before turning on |
| Second opinion on a plan or a document | Claude Duet | Codex | Top | Separate account; collects its jobs hourly in the daytime, so not for anything urgent |
| Web research and triage | Claude | Grok, when it has credit | Light to search, Balanced to write up |  |

## Cheapest suitable model

Start with the model in the table. The exact rules are in `working-rules.md` §2, and each app's own list of models wins over the examples here.

- **Light** (Haiku or its equal): look up, sort, copy, format, count, simple checks.
- **Balanced** (Sonnet or its equal): the default for everyday writing, coding, browser work and routine reviews.
- **Top** (Opus, Fable or their equals): clinical, privacy, security and safety judgement, required reviews, hard faults and big designs. Say why in one line.
- If the result isn't good enough, give better instructions or more effort first, then move up one step. Never use a lighter model on clinical or safety work to save money.
- **Codex:** only what Josh's plan includes, or credits he has already bought. When they run out, wait for the reset or pass the job on. Never buy credits, turn on automatic top-up or switch to a paid OpenAI key (Josh, 1 Jan 2027).

## Not for new work

- **Retired:** Gemini CLI as a job worker, OpenCode, Trae, Command Code, Crosswalk. GitHub Copilot is being removed.
- **Summarizer:** paused, never used. Do not assign or resume it.
- **Claude Desktop:** only when Josh is using it himself. It signs in to Paperclip as Josh, so it must never approve anything for him.
- **Cursor cloud agents:** banned in PsychSift.

## Rules that hold whoever does it

- One job, one owner. Give the goal, the files or area, and what "done" means.
- Ward Flow is made-up data only, and PsychSift, Ward Flow, Caring Contacts and Communication stay separate.
- This page chooses who does a job. It gives no agent new permission.
