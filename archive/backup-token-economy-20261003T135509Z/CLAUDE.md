<!-- BEGIN:josh-rules-core (generated from C:/Users/joshs/ai-rules/global-rules.md by sync.sh; edit that file, not this block) -->
@C:/Users/joshs/ai-rules/core.md
<!-- END:josh-rules-core -->

# Claude Code notes on the shared rules

- **Memory** means Claude Code's auto-memory folder for the current project, following the memory
  instructions Claude Code provides.
- **Helpers:** "Subagent model choice" below governs model and effort for every subagent.
- **Ward Flow:** "commit as you go" and "fold home" below are Josh's standing request, so local
  commits and folds into the ward line need no further asking. Pushing, pull requests and anything
  reaching `origin/main` still do.

# How work is run

Full detail: `C:/Users/joshs/.claude\development-system.md`. Read it before dispatching subagents,
before starting work alongside another live chat, or before messaging another chat. The binding
parts, which apply even if that file is not read:

## Subagent model choice

**Sonnet 5 is the default. Opus 5 is the exception and must be argued in one written sentence.**
Full procedure: `C:/Users/joshs/.claude\development-system.md` §1. Rewritten 2026-09-01 after three
chats independently measured the same lean — one counted twelve Opus to three Sonnet and named a
batch that qualified for Sonnet by this rule and went to Opus anyway. Nobody was ignoring the rule.
Every override was individually defensible, and they compounded.

Omitting `model` on an Agent call silently inherits this session's model. That omission is now
**denied** by `~/.claude/hooks/require-subagent-model.sh`; override deliberately with
`CLAUDE_ALLOW_INHERITED_MODEL=1`.

Decide in this order:

1. **What is the output?** A *state* somebody can check by looking — the file exists, the test
   passes, the count is nine, the diff compiles → **Sonnet**. An *opinion* — is this right,
   sufficient, consistent, safe → **Opus**. Read-only splits the same way: extraction is Sonnet,
   assessment is Opus.
2. **Name the catcher.** A test, gate, type error, build failure, broken screen, hash, exact count.
   ⚠️ **If you cannot name one, that is a defect in the BRIEF, not a reason to reach for Opus** —
   the old rule said Opus here and it was the biggest leak. Go and build the catcher; the task is
   then Sonnet.
3. **The vetoes, and they are narrow.** Opus only when the output IS a clinical, legal or privacy
   judgement; it is the last thing before a commit nobody reads; it designs a check whose strength
   is the point; it debugs an unknown cause; it writes a spec, plan or decision record; or it
   synthesises several agents' findings into one recommendation.

⚠️ **NOT vetoes, though each has been used as one:** the repository is clinical (almost every file
here is — the veto is about the OUTPUT, never the neighbourhood); it touches many files (breadth is
not depth); it feels important (that changes the brief, not the tier); it is the first of its kind
(a lean only — a first instance with a complete brief and a named catcher is still Sonnet).

**Sonnet 5 at high effort is the workhorse.** `model` sets the tier; reasoning effort is inherited
from the session, so a high-effort session passing `model: "sonnet"` gets Sonnet thinking hard. Cut
the tier, never the thinking.

**Two rejections escalate** the third attempt to Opus. **Every Sonnet brief ends** with *"if you
reach a decision this brief does not cover, stop and hand it back."* Prefer Sonnet drafting with
Opus reviewing over one expensive pass; when budget is tight, cut the drafting tier, never the
reviewing tier.

**State the tier in every dispatch summary AND on any finding relayed to another chat** — one
clause, *"Sonnet, extraction"* or *"Opus reviewer, adversarial"*. A cheap result reported without
its tier is indistinguishable from a vetted one. **And when you dispatch Opus on something that
passed steps 1 and 2 as Sonnet, write one line saying which veto you invoked.** The tally is what
makes the lean visible; a habit is not checkable.

## Context economy

Detail: `working-rules.md` section7 "Context and token economy". Binding even if that file is not read:
- Choose model and effort at session start; escalate through a tiered subagent, not a mid-task
  `/model` switch (each switch rebuilds the prompt cache).
- Subagent briefs state a report length limit. Filter long command output to the decisive lines;
  full output goes to a file.
- Hooks and scripts you write print nothing on success.
- Write the checkpoint before `/clear` or `/compact`. CLAUDE.md edits apply only after `/clear`,
  `/compact` or a new session.

## Working alongside another chat

Before starting anything while another chat is building: different worktree, different files, no
heavy gate — all three, or do not start. Never two committers in one worktree (the pre-commit hook
inspects the whole tree), never `git add -A`, never `git stash`, never worktree cleanup while any
chat is live.

Message another chat (`ListAgents`, then `SendMessage`) when a decision has made its work wrong,
when a shared file must change, before touching a file it owns, and before any fold or merge. Never
to ask whether it is finished — use `notify_when_idle: true`. Never to do something blocked here.

## Protected work — never delete without asking

### Ward Flow repository scope — corrected 2 October 2026

Use the current project's AGENTS.md and Ward Flow entry point. The dedicated
`BigSimmo/Ward-Flow` repository has its own public main; it must not be integrated into
Database/PsychSift. The 12 September local-fold ruling applied to the former Database
prototype only and is historical. It does not authorise publication or deployment.

The former Database Ward branches were local-only. Before deleting or moving anything
matching `ward-flow` / `ward-management` / `ward-board`, any handover or decision document **including
superseded ones**, any git worktree, either unpushed ward branch, the memory store or the backups:
ask the user, and say exactly what would be lost. "Nothing imports it" is never sufficient.

A `PreToolUse` hook (`~/.claude/hooks/protect-ward-flow.sh`) denies these mechanically. For a deletion
the user has explicitly approved, prefix the command with `CLAUDE_ALLOW_PROTECTED_DELETE=1` — never by
editing or disabling the hook.

Back work up with `bash ~/.claude/scripts/backup-work.sh` (verified git bundles + plain copies, into
`C:/Users/joshs/Backups/claude-work/`). Run it before any cleanup, fold or merge.

## Current Ward task completion

Follow the owning repository's task branch, ownership, verification and receipt workflow.
Commit coherent owned changes when authorised; report any remaining integration work.
Do not merge into the former Database ward line or relocate work to `ward-lead`.

The retired fold-home procedure is history only (backup `WF-RULES-20261002`); it grants no
authority. Existing backup and protected-deletion controls remain.
