> **Historical / superseded — 20261001.** This file is retained only as dated history, not current operating authority. Authoritative shared rules: `C:/Users/joshs/ai-rules/global-rules.md`; generated session core: `C:/Users/joshs/ai-rules/core.md`; relevant on-demand guidance: `C:/Users/joshs/ai-rules/working-rules.md`. Current user authorization, host hierarchy and scoped repository safeguards govern. Memory is permitted only under current platform rules and required authorization. Original bytes archived recoverably; see the supersession manifest.

# Contextual judgment: selective companion to the consolidated policy

Prepared on 13 September 2026 at the user's request and reconciled with the consolidated 38-rule policy. This is a selective reference; `automatic-execution-policy-20260913.md` holds the current general instructions. The historical review below remains dated evidence. This reference creates no mandatory checklist or authority to start additional projects.

## Automatic application rule

For a substantive task or a material change of direction, identify the user's actual intended outcome, the context-specific constraints and the main uncertainty or bottleneck. Select only the considerations below that could materially change the next decision, prevent a plausible consequential mistake or reduce total completion effort. Use the minimum relevant existing skills. Apply routine, authorised reasoning and methods directly; propose larger changes separately. Skip irrelevant considerations, including the entire reference for a straightforward task. Reconsider only when new evidence or constraints warrant it. Keep selection internal unless a material decision needs explanation. Do not create additional edits, tests, documents, agents, recurring jobs or process reviews merely to demonstrate compliance. Required review, safety, verification and acceptance criteria remain binding. Stop when the requested outcome is complete.

## What the review actually covered

Read-only inspection of the Ward Flow checkout at `D:/Worktrees/Database/ward-lead`: root guidance, recent Git history and worktree state; the PsychSift README and codebase index; Ward Flow's entry point, screen acceptance contract, feedback queue and lesson-audit report; verification and productivity guidance; RAG safeguards; selected Ward Flow source/test excerpts; and the lesson-audit implementation. Relevant recorded histories covered wrong-checkout startup, Ward Flow refinement and handoff, and PR consolidation.

At inspection, the checkout was on `codex/task-ward-flow-live-state-20260831` at `1ef9ed3975078b789e9b5d70b3f000c64edc3809`, with 224 changed/untracked status entries, including 45 untracked entries. This is an observation of a shared, changing checkout, not a finding that those changes are wrong or a durable inventory. No repository files were changed. No tests, app server, browser, providers, live GitHub/CI or deployments were exercised. This was a workflow and targeted source review, not an exhaustive code, security, clinical or production audit. Prior memory supplied historical patterns, not current operational proof.

## Evidence and interpretation

| Observed evidence | Interpretation and useful response |
| --- | --- |
| [Ward Flow's screen contract](D:/Worktrees/Database/ward-lead/docs/ward-flow/SCREEN-DEFINITION-OF-DONE.md) records a previous build whose tests passed while its screens differed from the drawings. | Select evidence that can detect the user's actual concern. For layout work, prove a representative rendered screen early; DOM counts cannot stand in for visual fidelity. This review did not re-test those historical results. |
| [The Ward Flow entry point](D:/Worktrees/Database/ward-lead/docs/ward-flow/README.md) assigns design authority to drawings and behaviour authority to the engine. Root guidance also separates local Ward Flow from the hosted clinical application. | Authority is specific to a question. Resolve which product, branch and source governs the current decision; a generic repository default or old ruling may be inapplicable. |
| [The feedback queue](D:/Worktrees/Database/ward-lead/docs/ward-flow/plans/REQUEST-QUEUE.md) distinguishes implementation from outstanding visual acceptance across overlapping work. | Delivery coordination and closing acceptance gaps can be more valuable than starting more implementation. This is a candidate bottleneck, not a measured productivity claim. |
| [RAG safeguards](D:/Worktrees/Database/ward-lead/docs/rag-behaviour/README.md) document an offline-green change that regressed live cases. | Match the proof to the failure mechanism and inspect meaningful individual cases, not just aggregate success. Live evaluation still needs its own authority. |
| [The lesson auditor](D:/Worktrees/Database/ward-lead/scripts/ward-flow/audit-lessons.mjs) checks file structure, path presence, word-set overlap and predefined scope-marker patterns. | These are useful mechanical checks, but they do not establish semantic agreement or continuing truth. A well-formed lesson can still teach the wrong approach. |
| Historical startup notes describe successful checks on the wrong Ward Flow snapshot. | The identity of what was examined is part of the evidence. A working app or passing command can answer the wrong question. Historical branch names and counts are not current instructions. |

One concrete source-only concern: `checkContradictions()` starts each axis with `resolved = true` and changes it only when a referenced lesson exists but lacks a matching marker. A missing referenced lesson does not make that axis unresolved. The function's result therefore does not establish that every named lesson was available for the scope check. This was identified by reading the implementation; no reproducer was executed and no fix was made. It is a candidate for a separate narrow repair, not evidence that particular lessons are currently missing.

## Selective considerations

These extend the 29 behaviours with practical decision techniques. Several deliberately apply an existing principle to a recurring context; they are not claimed to be entirely new rules. Read the relevant rows, not every row on every task.

| ID and consideration | When it helps | Appropriate application |
| --- | --- | --- |
| C01. Identify authority for the specific question | Multiple products, branches, designs, engines or historical rulings coexist. | Establish which source governs design, behaviour, data and operations separately. Follow the instruction hierarchy; surface material unresolved conflicts without silently rewriting the sources. |
| C02. Work backwards from the user's decision | A request names a dashboard, report, feature or answer. | Identify what the person needs to understand or do next, under what conditions, and what would prevent a wrong decision. Use that to judge completeness and information hierarchy. |
| C03. Investigate the uncertainty most likely to change the plan | There are several plausible diagnoses or an expensive implementation choice. | Choose a small, authorised observation that distinguishes the competing explanations. Do not gather facts merely because they are available. Keep assumptions provisional until supported. |
| C04. Consider eliminating the need for the work | A proposed feature or recurring manual procedure seems expensive or cumbersome. | Briefly consider a simpler existing capability, clearer default, earlier validation or removal of duplicated input. Present a material alternative without replacing the user's objective or removing features without authority. |
| C05. Prove one representative example before multiplying it | A shared pattern will be replicated across screens, components, sources or documents. | Validate one example that includes the important difficult case, not only the easiest case. Propagate after the pattern has credible acceptance. A pilot does not replace required proof of individual outputs. |
| C06. Check relationships that must stay true | The same fact appears in several views or data changes pass through several layers. | Identify relevant invariants: one action should update the right views, totals should reconcile over the same population, stale objects should not resurrect, and identity should remain consistent. Use existing contracts before adding tests. |
| C07. Examine transitions and interruptions | Async UI, auth, uploads, movement workflows or persistence change. | Consider the relevant transition: retry, cancel, refresh, reconnect, role change, stale response, repeated submission or returning after an interruption. Select plausible risks; do not automatically run the entire matrix. |
| C08. Preserve the meaning of uncertainty | An interface or answer displays status, absence, estimates, dates or confidence. | Keep unknown, not recorded, zero, none, stale, unavailable, estimated and synthetic distinct. Check what the wording asserts, not only what it renders. Do not invent clinical thresholds or legal conclusions. |
| C09. Account for human working conditions | A workflow is used on a phone, during handover, under time pressure or with accessibility needs. | Consider scanning, interruptions, recognition, recovery, navigation continuity, keyboard access and disclosure of important context. Follow the current design contract; do not invent a redesign under the name of usability. |
| C10. Seek a different source of evidence for a consequential claim | A test or review could repeat the implementation's own assumptions. | Where justified, use an independent oracle, a known counterexample, or a focused negative control that can expose the relevant error. Do not make broad mutation testing or another reviewer mandatory for low-risk work. |
| C11. Find the missing proof that blocks real completion | Work is described as almost done or repeatedly returns for repair. | Identify the uncovered acceptance claim, such as visual fidelity, reachability, restore usability or provider behaviour. Prioritise closing that gap when authorised instead of collecting more already-covered evidence. |
| C12. Look beyond averages and totals | Search evaluation, latency, workflow counts or accessibility results are aggregated. | Inspect the meaningful failing cases or slices: role, device, source class, state and tail latency where appropriate. Establish comparable populations and conditions. Never weaken a gate because the average improved. |
| C13. Optimise the path to integrated completion | Several tasks overlap or compete for the same files, gates or reviewer. | Prefer the next action that unblocks accepted integration; account for queueing, contention and rework. Respect ownership and explicit ordering. Do not pause, reprioritise or modify other tasks without authority. |
| C14. Put feedback before expensive replication | Many similar outputs will depend on a design or interpretation that remains uncertain. | Surface the high-impact choice early with a concrete example. Reuse an accepted decision while it remains valid; new feedback changes the affected portion instead of restarting everything. |
| C15. Trace which conclusions a change invalidates | A drawing, fixture, schema, shared helper or requirement changes. | Identify affected consumers and acceptance evidence using existing maps and receipts. Retain unrelated valid work. Do not build a new dependency graph or evidence registry for a small task. |
| C16. Diagnose from cause to observed effect | A failure spans UI, service, worker, storage or a runner. | Trace the smallest relevant chain from input to the point of divergence. Use available, sanitised observations. If essential visibility is missing, propose focused instrumentation within scope; never log sensitive content for convenience. |
| C17. Turn user corrections into precise context | The user corrects an interpretation, design or working method. | Extract the specific acceptance example, distinction or constraint and use it in subsequent related decisions. Do not promote a one-off preference into a universal rule or persist it without authorisation. |
| C18. Treat lessons as conditional claims | A remembered rule influences a substantive decision or conflicts with current evidence. | Check the relevant source, applicability and falsifying evidence. A filename, scope keyword or successful index check is not proof of truth. Recommend reconciliation of a demonstrated conflict rather than accumulating another opposing rule. |
| C19. Transfer principles without importing incident-specific machinery | Moving between projects, products, platforms or domains. | Reuse a validated principle at the right level, then verify the new context. Do not copy project-specific ports, gates, model requirements or clinical restrictions into an unrelated workflow. |
| C20. Test the recipient's route to using the result | Delivering an export, handoff, local artifact or recovery package. | Check that the intended recipient can identify the entry point and use the artifact in the intended environment. When recovery is in scope, opening an archive is weaker than proving it contains what a safe restore needs. Do not expose secrets or perform destructive restore tests. |
| C21. Automate only a stable, worthwhile recurring decision | A repeatable task has demonstrated manual cost or preventable errors. | Prefer an existing tool or event hook. Define inputs, ownership, success, failure, duplicate-run behaviour and stop conditions before proposing automation. Creation, scheduling and external actions need applicable authority; this preference creates no background activity. |
| C22. Make disagreement useful | A requested route appears likely to miss the goal or create avoidable cost. | State the concrete trade-off, evidence and recommended alternative briefly. Distinguish a domain decision for the user from an implementation choice the agent can resolve. Do not agree merely to maintain momentum, or repeatedly reopen an informed user decision. |

## General-purpose options for conversations and everyday tasks

These are retrieval cues for the consolidated policy, not a second set of instructions. Apply only relevant methods. The policy is the current wording if an older example appears to conflict. The original ten options remain covered:

| Option | Integrated rules |
| --- | --- |
| G01. Adapt to audience and intended use | 3, 20 |
| G02. Compare choices and recommend | 31 |
| G03. Explore creatively, then converge | 31 |
| G04. Use concrete examples | 31 |
| G05. Produce ready-to-use output | 5 |
| G06. Anticipate the immediate practical need | 5 |
| G07. Consider switching and maintenance costs | 8, 37 |
| G08. Preserve the user's language | 30 |
| G09. Make material dependencies visible | 3, 36 |
| G10. Choose the clearest sufficient format | 20 |

## Automatic, adaptable workflow suggestions

Recognise these contexts without requiring special phrases. Apply and combine useful methods within the active request; adapt depth, format and proof to the situation. The integrated rules carry the safeguards and current wording. No workflow is a mandatory additional stage, permission for external actions, or authority to create another task. Advice, diagnosis, pauses, explicit shortcuts and existing ownership retain their scope.

| Workflow | Recognise this context | Integrated rules |
| --- | --- | --- |
| W01. Turn rough input into action | Evolving thoughts, mixed notes or connected requests | 3, 4, 36 |
| W02. Support a decision | Alternatives, trade-offs or a choice of direction | 31, 32 |
| W03. Resume existing work | Continuation, handoff or return after interruption | 6, 11, 18 |
| W04. Surface what needs the user | A decision, preference, access requirement or authority only the user can supply | 4, 20, 24 |
| W05. Remove an immediate blocker | A requested repair or obstacle during authorised work | 9, 15 |
| W06. Check the real experience | Relevant interface or user-journey work | 13, 33 |
| W07. Batch related chores | Already-authorised tasks share setup or cause | 10, 16 |
| W08. Deliver a ready-to-use result | A requested draft, document, formula, plan or artifact | 5, 20 |
| W09. Research towards the decision | Evidence is needed for the requested answer or choice | 24, 34 |
| W10. Finish and hand over | Completion, a requested handoff or a pause | 18, 22, 38 |
| W11. Prepare for a discussion | Preparation for a meeting or important conversation | 20, 35 |
| W12. Distil a conversation | Long material obscures commitments, decisions or open questions | 26, 35 |
| W13. Review immediate priorities | The user asks what is next or the active task has competing paths | 36 |
| W14. Suggest a reusable template | Demonstrated repetition with a stable structure | 6, 8, 37 |

## Existing skills to select by the actual problem

Use the current session's available catalog and applicable repository guidance before invocation. These are candidate routes from the catalog reviewed here, not an instruction to load them all or guarantees about future availability.

| Actual uncertainty | Candidate skill route | Selection boundary |
| --- | --- | --- |
| Wrong diagnosis or repeated unsuccessful fixes | `systematic-debugging` or `diagnosing-bugs` | Choose one relevant workflow; retain a concrete hypothesis and focused evidence. |
| Domain relationships, lifecycle or conflicting statuses | `domain-modeling` or `state-management-review` | Model the affected relationships; do not refactor the whole domain. |
| User journey, interruption, discoverability or accessibility | `ux-review`, `accessibility-review`, or `responsive-design-review` | Pick the concern the task can actually change; browser proof remains separate. |
| Visual work with an authoritative drawing | Repository `ui` guidance plus a relevant design skill | Read the local design contract first. Generic design taste cannot override it. |
| Search, grounding, provenance or governed ingestion | Repository `rag`, `sources`, `ingest` or clinical workflow | Preserve protected-surface and provider boundaries; use only the relevant domain. |
| Auth, personal data or tenant/role boundaries | `auth-review`, `privacy`, or a scoped security skill | Define the actual boundary being reviewed; do not create an unsolicited broad audit. |
| Cross-cutting architecture or repeated coupling | `architecture-review` or `codebase-design` | Use for a demonstrated structural problem, not routine polish. |
| Delivery queue, CI contention or evidence handoff | Repository PR workflow, `ci-review`, or `handoff` | Existing authority, ownership and required review determine what may run. |
| Repeated process worth packaging | `skill-creator` when explicitly commissioned | First establish that an existing skill cannot cover it and that maintenance cost is worthwhile. |

## Larger ideas worth considering for future commissioned work

These are proposals, not implemented capabilities, automatically created tasks or permission to change the repository.

1. **A first-example acceptance pack.** Extend Ward Flow's existing screen verification record with one carefully chosen accepted example showing the actual mockup and build, important states and exact scope. Use it to settle a shared pattern before a wide rollout. Do not create a parallel visual ledger.
2. **A small set of high-yield synthetic journeys.** Choose representative user decisions that cross screens and include the most consequential state transition or interruption. Reuse existing fixtures. This could expose inconsistent facts that isolated component checks miss; usefulness still needs demonstration.
3. **A view of what prevents completion.** Derive a compact view from existing request/progress records showing blocked acceptance, shared owners and the next integration prerequisite. The aim is fewer unfinished results, not another status system or a count of agent activity.
4. **A narrow semantic review of the most influential lessons.** Start with lessons actively driving decisions, not all historical notes. Check contradictory meaning and missing inputs; separately repair the auditor's missing-lesson classification if commissioned. Structural checks should report their actual scope.
5. **A portable context package for crossing tools.** Reuse the existing fresh-chat entry points to provide a small, sanitised brief with intent, authoritative sources, ownership, acceptance and next action. Verify it works without access to unstated local paths. Do not copy the whole conversation or private data.
6. **A recovery rehearsal for local-only work.** Within an explicitly authorised backup task, verify which committed and uncommitted assets are protected and prove a non-destructive recovery in a separate location. Do not assume a Git bundle includes working-tree or untracked files, and do not turn this proposal into automatic upload or cleanup.
7. **Latency judged by the first useful, trustworthy result.** For answer performance work, distinguish time to first useful verified content, full answer time, retry cost and quality. Begin with existing offline traces; live provider measurements need authority. Do not optimise a spinner or partial-output metric while degrading trustworthy content.
8. **A check of whether a process control earns its cost.** When a particular guard repeatedly blocks legitimate work, inspect its intended failure mode, actual detections and false positives. Propose a narrowly better control with equivalent protection; do not remove required safeguards or initiate a general process audit.

Highest-yield starting candidates for this checkout, as an inference from the inspected material: representative visual acceptance, clearer visibility of outstanding acceptance across active work, and semantic verification of influential lessons. There are no measured savings or proven priority rankings from this read-only review.

## Storage and application limits

The short selection instruction lives in `C:/Users/joshs/.codex/AGENTS.md`; this reference holds detail so global instructions do not become another long checklist. The foundational rule identities 1–29 are retained in the current 38-rule policy. A small memory update records the user's request and the general selection preference, not transient repository status.

Files saved locally do not prove that already-running tasks, other devices, other platforms or separate ChatGPT conversations load them. Use what is actually available in the current context. No perpetual self-improvement, automatic future memory writing, background monitoring, tool installation, model change, provider use or repository modification is authorised by this reference.
