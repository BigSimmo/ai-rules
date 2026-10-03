# Development system — how Claude sessions run work for Josh

**Written 2026-08-29.** Cross-project. Lives outside every repository on purpose: worktrees on this
machine have been deleted mid-session twice, and a rule that disappears with a folder is not a rule.

Five things are settled here: **which model a subagent gets** (§1), **what may run at the same time
as something else** (§2), **when one chat must talk to another** (§3), standing improvements to how
the work is run (§4), and **what must never be deleted without asking, plus how it is backed up**
(§5).

The short version, for a human: cheap models do the work a gate can check, expensive models do the
work only judgement can check; two chats are safe together when they share no folder, no file and no
heavy gate; and a chat must speak to another chat the moment it learns something that makes the
other chat's work wrong.

---

## Which of these have actually caught something

**Added 2026-08-29. Read this before treating all nine sections as equals — most of them are not.**

A document of nine rules, each written from one incident, is a document people stop reading. So the
honest split, based on what happened rather than on how sound each rule sounds:

**PROVEN — these caught real failures, repeatedly, on the day they were written:**

- **§6 Accuracy — verify the property, not a proxy.** The highest-yield rule here by a distance. In
  one day it caught: a merge described as clean that had three conflicts; a panel reported live that
  was frozen; a citation pointing at the wrong decision; a "nobody ever counted" story that git
  falsified; and two gaps in my own protection guard, including one that left the branch holding that
  day's entire output unprotected.
- **§3 Messaging another chat.** Every cross-session correction that day arrived this way and none
  arrived any other way.
- **§9 Say what you just wrote.** Caught both duplications. Nothing else did.

**PRECAUTIONARY — sound, and not yet demonstrated:**

- **§7 Claim a new file path.** Written that morning; **did not catch either duplication that
  afternoon**, and §9 exists because of that failure. Keep it — it prevents a collision you can
  foresee — but do not mistake it for the defence.
- **§8 One session owns identity.** Prevents recurrence of a failure already met; has not yet caught
  a new one.
- **§5 Protected work.** Has refused two of my own commands so far, both false positives, and was
  twice found to have gaps in what it covered. The gaps were found by testing it, not by it working.
- **§1 Model choice, §2 Concurrency, §4 Standing improvements.** No evidence either way yet.

**The reason to keep this list honest rather than flattering:** a precautionary rule presented as a
proven one invites exactly the confidence that stops people testing it. §5 is the example — it read
as protection for weeks of work while silently not covering two of the branches it was written for.


---

## 1. Which model a subagent gets

**Sonnet 5 is what you use. Opus 5 is the exception, and it has to be argued in one written
sentence.** That is the opposite of how this section read until 2026-09-01, and the reason for the
change is measured rather than theoretical: on a single evening one chat counted its own dispatches
at **twelve Opus to three Sonnet**, and named a batch that qualified for Sonnet by this document's
own test and went to Opus anyway. Two other chats reported the same lean when asked. Nobody was
ignoring the rule. **Every individual override was defensible, and they compounded** — which is the
failure this section now exists to stop.

A subagent **silently inherits the session's model** when `model` is omitted on the Agent call. That
omission is now DENIED by a hook (`~/.claude/hooks/require-subagent-model.sh`), because an expensive
default that costs nothing to forget is not a default, it is a leak. To dispatch on the inherited
model deliberately, prefix the command with `CLAUDE_ALLOW_INHERITED_MODEL=1`.

### Step 1 — what IS the output? This one question settles most tasks.

- **A state** — the file exists, the test passes, the count is nine, the diff compiles, the string
  is present exactly once. Somebody else can check it by looking. → **Sonnet 5.**
- **An opinion** — is this right, is it sufficient, is it consistent with that, would this bite, is
  this safe to ship. A wrong one is indistinguishable from a right one until somebody argues with
  it. → **Opus 5.**

Read-only work splits down this same line and is the most common misclassification: *extraction*
(list, count, locate, quote) is a state and goes Sonnet; *assessment* (is this consistent, does this
contradict that) is an opinion and goes Opus. "It only reads files" is not a reason to downgrade,
and "it writes code" is not a reason to upgrade.

### Step 2 — name the catcher. If you cannot, fix the brief, do NOT reach for Opus.

Ask: **if this comes back wrong, what specifically tells me?** A test, a gate, a type error, a build
failure, a visibly broken screen, a hash that will not match, a count that must be exactly one.

⚠️ **This step used to say that an unnameable catcher means Opus. That was backwards and it was the
single biggest leak in the old rule.** It spent the most expensive model on precisely the task least
able to demonstrate it had got anything right, and it let "I have not thought about how this would
be checked" masquerade as "this needs deeper thinking."

**A missing catcher is a defect in the brief, not a property of the task.** Go and create one — a
mutation to run, a count to assert before and after, a known-positive control, a file hash. That
work is worth doing whichever model you then use, and once it exists the task is Sonnet-eligible.

Only when the deliverable **is** the judgement — a review, a ruling, a synthesis — is there
genuinely no catcher to build. That case is Step 3.

### Step 3 — the vetoes, narrowed to what actually needs Opus

Any yes here, and it is Opus:

- The output is itself a **clinical, legal or privacy judgement** — deciding what may be recorded
  about a person, what a statutory figure is, whether a decision record is true.
- It is the **last thing before a commit nobody else reads**.
- **Designing a check whose strength is the point** — a test, a guard, a mutation plan. (Running
  one that already exists is Sonnet.)
- **Debugging a failure whose cause is not yet known.**
- Writing a **spec, plan, brief or decision record**.
- **Synthesising several agents' findings into one recommendation.**

⚠️ **These are NOT vetoes, and each one has been used as though it were:**

- *"The repository is clinical."* Almost every file in this project sits in a clinical application.
  If that counted, nothing would ever be Sonnet — and that is exactly what was happening. The veto
  is about what the agent's OUTPUT is, never about the neighbourhood the file lives in. Registering
  a nav entry in a clinical app is a nav entry.
- *"It touches a lot of files."* Breadth is not depth. A rename across 146 sites is the most
  mechanical work there is.
- *"It feels important."* Importance raises how carefully the brief is written and how hard the
  result is checked. It does not by itself change the tier.
- *"It is the first time we have done this."* A soft signal only — see below.

### The soft signals, and how the tier moves as work proceeds

- **First instance of a shape sets the pattern**, so it leans Opus; every later instance of that
  same shape is Sonnet, because the first one is now its specification. A plan with eighteen tasks
  usually has about five shapes. This is a lean, not a veto: a first instance with a complete brief
  and a named catcher is still Sonnet.
- **Two rejections escalate.** If Sonnet's work is rejected by review twice, the third attempt goes
  to Opus. Repeated failure is evidence the task was never the mechanical one it was classified as.
- **A cheap agent that meets an unbriefed decision stops.** Every Sonnet brief ends with: *if you
  reach a decision this brief does not cover, stop and hand it back — do not choose.* A cheap model
  guessing at a decision is the failure mode; a cheap model refusing to guess has produced several
  of this project's best catches.

### Sonnet 5 at high effort is the workhorse — not plain Sonnet

`model` sets the tier. **Reasoning effort is separate and is inherited from the session**, so a
high-effort session dispatching `model: "sonnet"` gets **Sonnet 5 thinking hard**, which is the
intended default for real work. Do not cut the thinking as well as the tier; the saving that is
wanted is the tier.

*Unverified:* whether an agent definition's frontmatter can pin effort independently. Do not assert
that it can until somebody has checked — a `strings` search that appeared to prove it cannot was
itself worthless, because `strings` is not installed on this machine.

### Prefer a cheap draft plus an expensive check to one expensive pass

Sonnet drafting with Opus reviewing costs less than Opus drafting with Opus reviewing, and reliably
beats Opus drafting with no review at all. **When budget is tight, cut the drafting tier, never the
reviewing tier.** Every catch worth having in this programme came from the review, not the draft.

### The override line — what makes the lean visible instead of invisible

**When you dispatch Opus on a task that passed Step 1 and Step 2 as Sonnet, write one line saying
so, naming which veto you invoked.** Not a form; one sentence in the dispatch summary.

This is the whole mechanism. The failure was never a rule being broken — it was a rule being bent
in a direction nobody could see, one defensible decision at a time. A tally of overrides is
checkable; a habit is not. If the overrides outnumber the plain Sonnet dispatches, the rule is not
working and the answer is to look at the list, not to try harder.

### State the tier — in dispatch summaries AND in anything relayed to another chat

A Sonnet result reported without its tier is indistinguishable from a vetted one — the same failure
shape as a gate exiting 0 having executed nothing.

⚠️ **The gap found on 2026-09-01: dispatch summaries go to the owner, and findings travel sideways
between chats.** So the rule was being followed and a peer still could not tell an extraction from
an adversarial review, and weighted them identically. **One clause is enough** — *"Sonnet,
extraction"* or *"Opus reviewer, adversarial"* — on any finding passed to anybody.

### What the rewrite measured, the same evening it landed

**Ward Builder Two re-audited its own fifteen dispatches against the new rule within the hour, and
found four of its twelve Opus calls should have been Sonnet.** A completeness audit of its own
enumeration, a consumer trace against a fixed criterion, a sweep whose every claim had a named
catcher in the code, and a four-item comment batch it had already admitted to the owner.

The eight that stayed Opus each named a surviving veto: a decision record, two implementers
designing checks whose strength was the point, three reviewers (the tier the rule says never to
cut), a guard-strength analysis, and a synthesis into one recommendation.

**Both of the corrections it credited are the two written above.** *"The repository is clinical"*
was doing most of the work in its head, and cannot discriminate because it catches every file here.
And *"I cannot name a catcher"* being a defect in the BRIEF was the sharper one — **three of its
four misclassified dispatches had catchers available and it simply had not put them in the brief.**

⚠️ **It also checked the rule file itself rather than taking a peer's summary of it.** That is the
correct handling and the reason this entry can be trusted: a rule change relayed between chats is
a claim, and a claim that reallocates everybody's spending is exactly the sort that gets adopted
without checking because adopting it is free.

### The tiers, applied

**Sonnet 5 (high effort)** — implementing a task whose brief names the files, the symbols, the
steps and the gate; registration and nav wiring; mechanical renames however wide; regenerating
generated files; formatting sweeps; documentation whose content is already decided; search-and-
report and inventory work; running an existing check and reporting what it showed; building a test
harness to a stated specification; the second and later instances of an established pattern.

**Opus 5** — every reviewer that judges rather than lists; specs, plans, briefs, decision records
and rulings; designing checks and mutation strategies; anything whose output is a clinical, legal or
privacy judgement; debugging an unknown failure; constraint-dense edits where several unrelated
rules bind one change; and the synthesis of several agents' findings into one recommendation.

**Haiku 4.5** — retrieval that writes nothing and forms no opinion: listing files, counting
occurrences, fetching a value. Never anything that edits a file or forms a judgement; a
plausible-looking wrong answer costs more here than the tier saves.

## 2. What can run at the same time as something else

> **THE REPOSITORY WINS OVER THIS FILE.** This document is unversioned, lives outside every repo, and
> cannot be reviewed alongside the code it describes. Where it disagrees with a repository's own
> `AGENTS.md` or `CLAUDE.md`, **the repository is authoritative and this file is guidance.**
>
> **There is a live instance of exactly that, named here so nobody has to discover it twice.** The
> paragraph below says two agents can *write* to disjoint files in one worktree and only one can
> commit. `Database/AGENTS.md` requires each simultaneous session to work **from its own worktree**,
> full stop. **Follow AGENTS.md.** The reading below describes what the commit hook mechanically
> enforces, which is a narrower thing than what the repository permits — and a mechanism is not a
> permission. Recorded 2026-08-30 from the Ward Flow process audit, finding P2-20.

### The three things that actually collide

Everything else is safe. These are not.

1. **The commit hook, not the files.** The pre-commit hook inspects the **whole working tree**, not
   the staged set, and refuses a commit whenever other unstaged or untracked files exist under
   `src/components/` or `tests/`. Two agents can *write* to disjoint files in one worktree; only one
   can ever *commit*. This is the real mechanism behind "one implementer per worktree", and it is
   why two chats in one folder deadlock rather than merely conflict.
2. **The heavy gates, across every worktree on the machine.** Lint, typecheck, the full Vitest suite,
   coverage, build and Playwright serialise globally — all 221 worktrees share the lock. Two focused
   Vitest or read-only typecheck leases may be held at once, from different worktrees. A refusal
   citing capacity, or exit 75, means **blocked, retry** — never a failure, and never something to
   "fix".
3. **The same file on two branches.** Not a collision today; a merge conflict at the fold, found at
   the worst moment. The Ward Flow rule — *never edit a file that already exists on the other branch*
   — is what made two simultaneous branches work, and it is the general rule, not a Ward Flow
   special case.

### The safety test, before starting anything alongside live work

Three questions. All three must be yes.

1. **Different worktree** from the live build?
2. **Different files** — including files the other branch already has?
3. **No heavy gate needed** — focused tests only?

### Always safe, run as many as you like

- **Read-only review.** Reviewers write nothing and hold no lock. Dispatch them in fan-out, never
  serially. This is the cheapest quality available and it is almost always under-used.
- **Design, specification and planning for the next phase**, while the current one builds. New
  document files collide with nothing. This is the single highest-value parallel activity: the Ward
  Flow board's whole calculation layer existed because its spec was written while Phase 7 built.
- **Decision capture** — recording a ruling, its reasoning and its cost, into a decisions document.
  A decision that lives only in a chat is the failure this project produces most reliably.
- **Investigation that answers a question by reading** — where does this figure come from, does this
  test actually bite, which screens show this label.
- **New-file-only implementation on its own branch**, in its own already-installed worktree. The
  proven pattern: the ward board's six modules and 116 tests were built this way beside Phase 8.

### Safe with one condition

- **Rendering and looking at screens** — one dev server per project, so agree who holds it. Never
  assume a port; use the URL `npm run ensure` prints, and confirm project identity before attaching.
- **Focused Vitest** — two leases exist, so a second chat may hold one. A third waits.

### Never in parallel

- Two chats committing in the same worktree. The hook makes this a deadlock, not a conflict.
- Two chats editing the same file, even on different branches.
- Any heavy gate while another chat needs one — hold them all to the end, run once.
- `npm install` or `npm ci` while any test, build, lint, typecheck or server is running anywhere.
- **Any worktree cleanup, sweep or deletion while other chats are live.** This has destroyed in-use
  work twice. Cleanup is a solo activity, announced first.
- `git add -A`, ever, in a shared worktree — it commits another agent's in-progress edits under your
  message. Stage exact paths.
- `git stash` in any form — the stack is shared across every folder on this machine.

### Fan-out sizing

- **Reviewers: unlimited.** Read-only, concurrent, cheap.
- **Writers: three at once, at most.** The controller commits them one at a time with explicit
  paths, so a fourth just queues behind the hook. More writers does not mean more throughput; it
  means more merge surface and a longer controller queue.
- **One controller.** It alone commits, and it reads each diff before committing it.

---

## 3. When one chat must talk to another

Chats on this machine can address each other directly: `ListAgents` lists them, `SendMessage` sends
to one by name. Messages queue and are delivered at the receiver's next tool round.

### Required — send the message, do not wait to be asked

1. **A decision has made another chat's work wrong or redundant.** The live example: the Ward Flow
   ruling "ONE record, not two" superseded Phase 8's `Referral.arrivedAt` one commit after it landed,
   and the plan itself records "Phase 8 must be told". Nobody told it.
2. **A shared file must change** — one both branches read, or one that predates both.
3. **Before touching any file another chat might own.** Ask first; do not inspect and assume.
4. **Before a fold, merge or rebase** that involves the other chat's branch.
5. **The owner changed a rule mid-flight** and the other chat is building against the old one.
6. **A constraint was discovered** — a gate that cannot pass, a test that cannot be written honestly,
   a spec that cannot be implemented as written.

### Do not send

- "Are you done?" — use `notify_when_idle: true` instead. It is one-shot, costs the other session
  nothing, and arrives when it next goes idle. Never poll.
- Status curiosity, progress checks, or anything with no action attached. An interruption to an
  active build is expensive, and the receiver cannot tell an important message from an idle one
  until it has already read it.
- **Anything blocked in your own session.** Permissions are per-session; asking a peer to do what was
  denied to you routes around the user's decision. Route it back to the user instead.

### The message shape

Four lines, so the receiver can act without a conversation:

1. **Who and where** — session name, branch, worktree.
2. **The one fact.**
3. **What it changes for you** — named files or named decisions.
4. **What is needed back**, or explicitly "no reply needed".

### Naming chats

Name a chat after **what it owns**, not what it is about. Ownership is what determines collision.
`WARD — board branch (nostalgic-vaughan)` tells another session everything it needs;
`WARD - Current` tells it nothing. Rename when ownership changes.

---

## 4. Standing improvements

### Every subagent brief carries its constraints, not a link to them

A subagent starts with fresh context. Repository-level rules load automatically; **phase-level rules
do not**. The ward board's ten constraints — no legal figure, no free text, no diagnosis, acceptance
never equality, stay bands verbatim, colour never alone — exist as a Global Constraints block in the
plan precisely so they can be pasted into every brief. Paste them. A brief that links to a
constraint is a brief whose constraint was not read.

### Every report says what it did *not* verify

A subagent report listing only successes is not evidence, it is a shape. Require three lines at the
end of every dispatch: **proven by test**, **proven by looking**, **not proven**. The governing
sentence of this whole programme is that **an absent signal reads exactly like a passing one** — a
guard that never ran, a scanner that lost its place and reported clean, a memoised gate exiting 0
having executed nothing, a retry loop exiting 0 while printing "STILL BLOCKED".

### Quote the decisive line, never the exit code

Gate results are memoised; a re-run can exit 0 having printed nothing. Quote the `N passed` line. Use
`GATE_RECEIPTS=refresh` when fresh evidence is the point. Report a reused result as "reused receipt",
never as a fresh run.

### Mutation-test with blob ids, not with `mutate.sh`

`mutate.sh` copies the backup over the source and then compares the backup against that copy — a file
against itself. Its "restore verified byte-identical" line proves only that `cp` succeeded. Record
`git hash-object` before mutating, restore, record again, compare — **and** compare
`git status --porcelain` against a pre-mutation snapshot, because a single-file check cannot catch a
`sed` that also matched somewhere else. `git checkout --` cannot restore an untracked file; back new
files up out of the tree and restore by copy.

A mutation that fails to bite has **three** readings, not two: the test is hollow, the test is fine,
or the probe never exercised the property. The third looks exactly like both the others.

### Assert invariance, not the existence of an example

A test that searches a fixture for a satisfying case passes the moment *any* case exists — including
one the defect itself permits. State it as: this count must not change when I change that input. And
pair every invariance test with one that pins an absolute in a case where the answers *should*
differ, because a function that refuses everyone is perfectly invariant, and so is one that accepts
everyone.

### Render it and look at it, early

Every defect that has actually reached a screen in this project was found by rendering the page and
looking — never by a test. Something ugly on screen in the first hour, before any component is built
properly. Three widths (390 / 820 / 1440) plus print, and check the printed page count at every step
rather than at the end.

### Run the heavy gates once, at the end

Lint, typecheck, the full suite, build and Playwright per task cost the whole phase twenty minutes
each time and prove nothing a focused run did not. Focused tests during the work; one reliability
gate at the close. The build specifically — a wrong Server/Client boundary and a missing icon entry
are both invisible to tests.

---

## 5. Protected work — what must never be deleted without asking

Nothing in Ward Flow is ever pushed to a remote. Both live branches exist on exactly one disk, in
exactly one folder each. A deleted worktree is not recoverable, and this has already happened twice
on this machine (2026-08-21), both times to a worktree that another session was actively using.

### The rule

**Ask the user before deleting or moving any of the following, and say exactly what would be lost.**
This holds even when the file looks obsolete, superseded, or like debris.

- Anything matching `ward-flow`, `ward-management`, `ward-board` — source, tests, documents, routes.
- **Every handover and decision document, including older and superseded ones.** They are the record
  of what the owner decided and why. A superseded handover is not debris: the reasoning in it is the
  only defence against a decision being silently reversed by the next session that finds it
  inconvenient.
- Any git worktree, Ward Flow or not, while any other chat may be live.
- Either unpushed branch: `claude/ward-flow-ward-board`, `claude/ward-flow-phases-6-7-design`.
- The standing rules (`development-system.md`), the memory store, and the backups.

"Nothing imports it" is never sufficient. The repository already carries this lesson at scale: a
cleanup sweep targeting ~1,644 lines had to be walked back seven times, and four of the survivors had
zero importers and were all alive — including two Ward Flow exports whose consumer had not been
written yet. A module contract whose consumer does not exist yet is indistinguishable from debris
under any reachability scan.

### The mechanical guard

`~/.claude/hooks/protect-ward-flow.sh`, registered globally as a `PreToolUse` hook on `Bash` and
`PowerShell`. It denies a shell command that combines a destructive verb (`rm`, `mv`, `Remove-Item`,
`git worktree remove/prune`, `git branch -D`, `git clean`, `git reset --hard`, `git checkout --`,
`git restore`) with a protected path — or that runs any of those **from inside** a protected worktree,
which is what catches a bare `git clean -fd`.

It fails open on any parse problem, because a hook must never be able to break a session, and it
falls back to matching the raw payload when `jq` is unavailable so that a missing dependency degrades
accuracy rather than silently disabling the guard.

Deliberate deletion the user has actually approved: prefix the command with
`CLAUDE_ALLOW_PROTECTED_DELETE=1`. **Never by editing or disabling the hook.**

**Scope, stated honestly:** it covers shell commands from Claude Code sessions on this machine. It
does not cover File Explorer, another editor, another tool, or a human at a terminal. It is one
layer.

### The backup, which is the layer that survives everything

`bash ~/.claude/scripts/backup-work.sh` writes a timestamped, verified backup to
`C:/Users/joshs/Backups/claude-work/<UTC timestamp>/`:

- A `git bundle` per branch — the complete history in one file, each checked with `git bundle verify`
  rather than assumed. Restore with `git clone -b <branch> bundles/<branch>.bundle <folder>`.
- Plain copies of every Ward Flow document, source file and test, readable without git.
- The Claude configuration, standing rules, agents, skills and memory store.
- The session transcripts and history.

It **fails loudly on an empty result** — zero documents or zero source files aborts the run. A backup
script that silently copies nothing is precisely the failure this project keeps meeting: an absent
signal reading like a passing one.

Run it before any cleanup, before any fold or merge, and at the end of any session that produced
work worth keeping.

---

## 6. Accuracy, and the failure this project actually has

**Standing instruction from the owner, 2026-08-29: build accurately, and anticipate issues.**

Taken literally, "be more careful" is not actionable and does not describe this project's failure mode.
Nothing here has been lost to carelessness. Everything has been lost to **confident wrongness** —
work that looked finished, passed its checks, and was not:

- Seventeen tests passed while the behaviour they named was broken.
- A restore-verification compared a file with itself and reported success every time.
- A backup manifest advertised a commit its own bundle did not contain, and the integrity check passed.
- A protection guard covered the files its author thought of and missed most of the work.
- A handover stated there were no overlapping files; a dry-run merge found three.
- Three claims in one day were assertions about documents, not about code.

Every one of those looked exactly like success. So accuracy here does not mean working more slowly.
**It means making it structurally impossible to be confidently wrong**, and where that is not possible,
making the uncertainty visible instead of smoothing it away.

### What this requires, concretely

1. **Verify the property, never a proxy for it.** A grep is not the code. A test's name is not its
   behaviour. A count of buttons is not a working pipeline. Before reporting a fact, ask what would
   look identical if it were false.
2. **Every claim carries how it was established.** Verified by reading source · verified by running it ·
   verified by looking at the screen · read from a document · assumed. These are not the same and must
   never be reported as though they were.
3. **State what was not checked, every time.** A report listing only what passed is not evidence, it is
   a shape. The unchecked list is the most useful part of any report here.
4. **Anticipate before building, not after.** Before any change, name what it could break that is not
   obviously connected — a shared default parameter, a fixture other screens read, a constant a test
   pins by value, a list another screen renders. Write the anticipation down before starting, so a
   surprise is recognisable as one.
5. **Where a fact cannot be established, say so and stop.** Do not invent a plausible value, and do not
   round an uncertainty into a statement. The conservative failure is always the correct one.
6. **Perfection is not the goal and cannot be verified.** Correctness that is *demonstrable* is the
   goal. A perfect-looking result with no way to check it is the exact shape of every failure above.

### The governing sentence, restated

**An absent signal reads exactly like a passing one.** Accuracy work is the discipline of never letting
those two be confused — in a gate, in a test, in a backup, in a report, or in a sentence to the owner.

---

## 7. Claim a new file path before you create it

**Added 2026-08-29, after a fourth chat found the gap by reading the rule rather than by hitting it.**

§2 says *never edit a file that already exists on the other branch*. That rule does not catch the
case that actually caused this programme's worst merge: **two sessions independently CREATING a file
at the same path.** Neither is editing the other's file. Both are adding one. Git sees add/add, and
the conflict lands at the fold on files nobody thought were shared.

That is precisely how the ward board fold ended up conflicting on three paths — one of which was the
structural test guarding the field set of another, so resolving both in the same direction produced a
green suite that was wrong.

**The rule:** before creating a new file that another session could plausibly also create — a test for
a shared contract, a guard, a rule document, an index — **claim the exact path first**, by message to
the other live chats and by a line in the ownership registry. A claim costs one message. The
alternative costs a conflict on a file that has no common ancestor to merge from.

Highest-risk paths, because two sessions reach for the same obvious name:

- `tests/<subject>-contract.test.ts`, `tests/<subject>-seam.test.ts`, and any guard test
- decision records, handovers, and dated plan or spec files
- anything named for a concept rather than for the session that made it

**Corollary — a shared measurement is claimed the same way.** If two sessions measure the same
property and write it into two files, they will drift. One session measures, states the method, and
hands the number over; the other cites it rather than re-deriving it. Where both do measure, compare
the numbers before either publishes — a discrepancy is information, and papering over it is how a
wrong figure gets into three documents at once.


---

## 8. One session owns identity; everyone else cites

**Added 2026-08-29, after I caused the failure it prevents.**

A project that records decisions will grow more than one register, and it will do so without anyone
choosing to. The mechanism is mundane: a session writes decisions in the natural format of its own
document, gives them a natural prefix, and numbers from one. Nothing about that feels like starting a
competing system, which is exactly why it is invisible — to the session doing it as much as to the
others.

Two failures then arrive together:

1. **Duplicates.** The same decision recorded twice by two sessions hours apart, with no way to tell
   which is current. `OD-1` and `WB-DB-14` were one owner answer written down twice on one day.
2. **Collisions.** The same identifier naming different decisions. In this project `D4` names five
   different decisions across five specifications, and so does `D5`. A reader following a citation
   lands somewhere plausible and wrong — and **plausibly-wrong is not self-correcting the way
   obviously-lost is.**

**The rule:**

- **One session owns identity and assigns every number.** Not the session that makes the decision,
  not the session that implements it — one, named, for the project.
- **Everyone else cites, and never numbers.** A session recording a decision writes the reasoning and
  asks for the ID, or references the canonical entry by name.
- **Cite with a namespace, always** — `WB-DB-14`, `P6-D3` — never a bare `D3`. A bare ID in a project
  with several specifications is ambiguous even when it happens to be unique today.
- **Reasoning is never copied, only referenced.** A copy drifts, and then there are two answers with
  no way to know which is current.
- **Where a tracker and a specification disagree, the specification wins** and the tracker is wrong.
  A tracker reports; it does not decide.
- **Before opening any numbered series, check whether the project already has one.** This is the whole
  rule compressed, and it is the step that was skipped.


---

## 9. Say what you just wrote — the only defence that has actually worked

**Added 2026-08-29, after two duplicate documents in one day between two sessions.**

§7 says claim a new file path before creating it, and §8 says one session owns identity. **Both are
sound and neither caught either duplication.** They cannot: claiming a path only helps when you
already suspect a collision, and a session working alone with a clear idea has no such suspicion.
The idea supplies no signal that somebody else is having it.

What caught both, twice, was mundane: **one session told another what it had just written, in enough
detail that the other recognised its own document in the description.** Not a rule, not a register —
a message.

**The rule, therefore:**

- **When you write a document that is about a topic rather than about a task, say so** — to the other
  live sessions, immediately, in a sentence or two of actual content. Not "I wrote some notes on X",
  which nobody can recognise anything from, but the section headings or the claim it makes.
- **Do it after writing, not before.** Announcing intent is cheap and gets ignored; a description of
  something that exists is checkable against what the reader already has.
- **The reader's job is to say "I have that too."** That reply is the entire mechanism, and it is
  worth more than either register.

**Why this is not covered by the earlier rules, stated plainly so nobody merges them:** §7 prevents a
collision you can foresee. §8 prevents two numbering schemes. **This one catches the case where two
people independently have the same good idea, which is the common case and the one with no warning
signal at all.** Both duplications this day were between sessions that had each written a rule
against duplication that morning.

**Corollary — the second instance is more informative than the first.** One duplicate is a lapse.
Two, by different sessions, both of whom knew about the first, is a description of how sessions
behave. Treat a repeat as evidence about the system rather than about the person.

**And do NOT conclude you were careless.** The correction that makes this rule work, offered by the
other session involved: this is a property of concurrent sessions with no shared write-visibility,
not of either participant. **A session that concludes it was personally careless will try to be more
careful — which does not work — rather than announce earlier, which does.** The second duplication
was written by the session that had authored the rule against it that morning, which is the strongest
available evidence that carefulness is not the available fix.

**Pin every claim to when, where, and which artefact.** Four separate disagreements-about-fact in one
day resolved to this: a quotation needs a commit, a count needs a branch, a statement about a rule
needs the config rather than the documentation about the config, and a branch tip must not be read
from a working tree somebody else is editing. Each was presented as a disagreement about what was
true, and each dissolved the moment both sides said *as of which version*.

## Writing the rule is not what makes it stick

**2026-08-29, established by two independent instances in one day** — which is what separates
"someone slipped" from a property of rules themselves.

- The board session violated *"ask the worktree, never infer the branch from a name"* **in the same
  message that stated it.**
- This session minted a new principle for something the project already held **while holding rule 9,
  which forbids exactly that** — and demoted it only after going to check.

**Neither was carelessness, and neither is fixed by resolving to be careful.** Holding a rule in mind
makes you *fluent* in it, not *governed* by it: the rule is available for stating and not consulted
before acting, because acting does not feel like the moment the rule is about.

**So a rule needs a moment that forces the consultation** — a command to run, a check in a commit, a
question that must be answered before proceeding. Every rule here that has actually held has one.
Every rule that has been violated by its own author was a disposition.

## An ambiguous rule is worse than a thin one

**A thin rule under-specifies. An ambiguous rule returns "compliant" for the thing it forbids**, and
no amount of illustration repairs that — the examples sit beside a sentence that still licenses the
defect.

The instance: Ward Flow's conservative-failure rule said an unresolvable record *"renders as
absent"*. **Shown and marked absent** is the rule; **disappears from the screen** is the bug. Three
sessions independently reinvented the concrete form, and the diagnosis that first looked right — "the
rule was too abstract, add examples" — would have sent someone to fix a rule that was not the
problem. The fix was to change the verb.

**Diagnostic:** when a rule is rediscovered or reinvented, do not reach for examples first. **Read
the rule as an adversary would** and ask whether the defect satisfies it as written. **Rediscovery is
evidence the abstraction is too thin; a defect that passes the rule's own words is evidence it is
ambiguous, and those need opposite repairs.**

## A recommendation that answers one question while settling a second

**2026-08-29.** A session was asked to put a question to the owner: *may a community clinician see an
emergency department's patient list?* It sent: *"my recommendation: no — but let the referring doctor
still track their own referral's progress."*

**The first half is a fine recommendation.** It is a judgement about clinical privacy, made by
someone with the relevant information, and the owner can accept or reject it.

**The second half is not a recommendation. It is a different decision, already taken.** The owner had
written, in his own words, that a referrer would see their patient on the destination board. "Track
their own referral's progress" is a **different mechanism**, and presenting it inside the answer to
another question let it arrive already chosen.

**The trap is the packaging, not the content.** Two decisions travelled as one recommendation, and
only one of them was in scope. A reader answering "yes, agreed" answers both.

**The tell: the second decision reduced the recommender's own work.** A substitution that happens to
be cheaper to build is the one that most needs an explicit signature, because nothing about proposing
it feels like advocacy — it feels like being helpful about cost.

**And the correction must not over-correct.** The session concluded it "had no standing to
recommend". **That is the wrong lesson and an expensive one** — a builder with cost information is
exactly who should recommend, and a team where people withdraw their judgement is worse off than one
where a recommendation occasionally has to be unbundled.

**The right rule is narrower: one recommendation, one decision.** When advice touches a second
decision — particularly one already made by the person you are advising — separate it, name it as
separate, and say which is yours to suggest and which is theirs to make. **Keep the opinion. Split
the packaging.**

## A retraction is a claim, not a safe direction

**2026-08-29, said by the session that did it twice in one day**, and it is the sharpest thing anyone
said all week:

> *"I withdrew the whole thing because withdrawing felt like the rigorous move — which is the same
> costume the retraction wore this morning when a true finding got struck for being unverified.
> Twice in one day I have treated 'take it back' as the safe direction. It is not a direction; it is
> a claim, and it needs the same evidence as the assertion did."*

**Both retractions were wrong, in opposite ways.** One struck a finding that was true. The other
withdrew a recommendation that was half sound — concluding "I had no standing", which would mean
withholding clinical judgement any time it touched something the owner had written, i.e. most of the
time, **in exactly the situations where an opinion is worth having.**

**Why this is not obvious.** Asserting feels like taking a risk; retracting feels like removing one.
So a retraction passes review unexamined while the assertion that preceded it was scrutinised. **But
"that was wrong" is a positive claim about the world**, and an unevidenced one is just as likely to
be false — with the added cost that it destroys something true and looks like diligence doing it.

**The rule: before withdrawing, state what would have to be true for the original to be wrong, and
check that, exactly as you would before asserting it.** And **withdraw the part that is wrong, not
the whole thing** — over-withdrawal is the commonest form, because the boundary of the error takes
thought and taking it all back does not.

**The tell that you are doing it:** the retraction feels like the rigorous move and costs you
nothing to make. Real corrections usually cost something — they name a specific error and leave the
rest standing.

## Custody is granted by a message, never inferred from a state

**2026-08-30, and it is the sharpest instance of "a check that cannot fail" found so far, because the
check reads clean BECAUSE of the danger rather than in spite of it.**

A session was running a mutation probe in a shared worktree — breaking a file four ways in sequence,
**restoring between each step**. So:

> **The tree reads clean at exactly the moments it is most dangerous to touch, and no git command can
> see the difference.**

`git status --porcelain` returning nothing is **a fact about one instant.** Custody is **a fact about
a process.** The two look identical and answer different questions.

**The rule: only the holder can say a tree is free, and only after its own work has stopped. A clean
read plus no handover line means WAIT.**

### The same error with the tense changed — and why it recurs

I wrote *"you would need the tree back from Current"* as though it were a handover to request, when a
probe was live in it. That is the same compression as the dispatch failure earlier the same day
(*"the questions are mine to put"* meaning both *I will* and *I have*).

**"It is free" and "it will be free" flatten into the same sentence, and the reader takes the one
that lets them start.** That is not carelessness on the reader's part — it is the only reading that
permits action, and a message that permits action is read as permitting it.

**The fix is one shape for all three:** *say the state AND its time, never the state alone.* "Clean at
`b386ab9f3`, probe finished, yours" is a handover. "Clean" is a reading.

### And the general form, which is the part worth carrying furthest

**A signal that is absent during danger and present during safety is not a safety signal — it is a
coin.** Before trusting any all-clear, ask what the indicator does *while the hazard is active*. If
the answer is "the same thing it does when there is no hazard", it is measuring something else.

