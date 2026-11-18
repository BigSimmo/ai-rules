# Copy-first document editing

Use a task-owned draft copy for routine authorised document edits when the document can be checked independently. This lets work continue while another chat owns or edits the original. Copying needs no takeover, acquires no original ownership and never creates another canonical document. Use a repository worktree when checks need the repository, dependencies or coupled files.

The shared rule is in `global-rules.md`, public reference heading "Autonomous document coordination" (portable scope), with private detail heading "3. Git and parallel work". The offline helper `document-drafts.py` keeps the baseline, draft and reconciliation evidence in one task-owned workspace outside the source checkout. It writes no originals and contacts no service. Python and Git are the only dependencies; Git is used for three-way reconciliation.

## Workflow for the agent

1. Verify the authorised project, exact document paths and destination audience. Choose the existing task scratch area; retain its workspace path in the existing task checkpoint. Copy only necessary documents, never a repository, secret files, private sessions or data outside the task's authority.
2. Prepare once and edit the files under `draft/`. Resume the same workspace; preparation preserves existing drafts. A readable source is needed for copying; access failures do not grant another route.
3. Reconcile against the current original. Compatible changes merge automatically. Conflicting versions remain in separate merge generations; inspect and resolve them explicitly. Earlier candidates remain recoverable.
4. Run proportionate document checks on the candidate. Reconcile again if the original or draft changes. Export only a conflict-free result whose source, draft and candidate still match the checked versions.
5. The single integrator uses the existing project claim/release or applicable standing-authority process, required documentation pipeline and serial writer. Check the exact exported source hash immediately before writing; changed inputs require fresh reconciliation. Exported metadata supplies no ownership release or new authority. Apply through the existing guarded integration path, then record the checked outcome and release only task-owned claims. Keep the task's recoverable drafts under its existing retention policy.

Agents carry out these steps within the authorised task. Do not ask Josh merely to create a copy, resume it, reconcile compatible edits or prepare a guarded proposal. Ask only about an unresolved substantive conflict or materially missing authority. Do not infer permission for governing-rule changes, protected history, deletion, publication, deployment, sensitive access or spending from a draft or export.

## Commands

Synthetic example; substitute the verified source checkout and existing task scratch paths:

```powershell
python C:/Users/joshs/ai-rules/document-drafts.py prepare C:/Work/Example C:/Work/TaskScratch/document-draft --task example-task --file docs/example.md
python C:/Users/joshs/ai-rules/document-drafts.py status C:/Work/TaskScratch/document-draft --source C:/Work/Example
python C:/Users/joshs/ai-rules/document-drafts.py reconcile C:/Work/TaskScratch/document-draft --source C:/Work/Example
python C:/Users/joshs/ai-rules/document-drafts.py export C:/Work/TaskScratch/document-draft --source C:/Work/Example
```

Edit `draft/docs/example.md`. For a conflict, inspect the candidate path reported by reconciliation, resolve that candidate and acknowledge the resolution explicitly:

```powershell
python C:/Users/joshs/ai-rules/document-drafts.py reconcile C:/Work/TaskScratch/document-draft --source C:/Work/Example --resolved docs/example.md
```

A manually edited clean candidate also needs an explicit review/resolution step before export; editing the draft and reconciling is the ordinary path. Export emits the existing guarded-writer JSON shape: absolute `path`, `before_sha256`, `after_base64`. The expected hash belongs to the latest original, rather than the initial baseline. Export is a prepared proposal, not application or publication.

Supported files are UTF-8 `.md`, `.txt`, `.rst` and `.adoc`, with exact relative paths, at most 100 files and 10 MiB total. The helper rejects traversal, hidden/sensitive/configuration paths, symlinks/reparse points, modified baselines, stale reconciliations and busy workspace locks. Never remove an uncertain lock by age; preserve it and report the actual conflict. Filename filtering is a tripwire, not proof that a document contains no sensitive data.

Different hosts can work on their own authorised source copies and coordinate metadata through available native task tools. A local draft path is not accessible to every chat. Use the supported coordinator send/read procedure for scoped requests and acknowledgements; keep source-file delivery, task acknowledgement and rule adoption distinct. No new collector, scheduler, registry, database or account access is part of this workflow.

Each merge generation preserves hash-checked source and draft input snapshots beside its candidate. Reviewed candidate edits are carried forward when one input changes. When both inputs change, inspect the retained inputs and candidate and explicitly acknowledge the result before export, even if no conflict markers appear. Older workspaces can capture snapshots by reconciling while the inputs still match; if inputs have already changed without snapshots, preserve all earlier work and reconcile the reviewed content in a fresh task-owned workspace. Never discard the earlier candidate merely to resume.
