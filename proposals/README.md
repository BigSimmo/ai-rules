# Rules proposals

Agents do not edit installed copies of the shared rules directly; they change `global-rules.md` through a pull request
(since 9 Dec 2026 an agent may merge its own rule-text PR after checks, review and resolved threads). `rules-watch.py`
saves an edit made to a shared rules block here with its diff and edit ID. The sync restores the shared block and
preserves existing notes outside it. Proposed wording stays here for the weekly rules batch (plan Amendment 12), where
Josh approves or rejects each change, or until an agent promotes it through a rule-text PR. Waiting and submitted
files are untracked.
