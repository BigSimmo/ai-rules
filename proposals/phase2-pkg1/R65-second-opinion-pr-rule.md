# [R65] Cross-model second-opinion PR rule (draft for `working-rules.md`, not yet merged into it)

Why: the standing decision lets an agent merge its own PR only after "a second agent approved the exact commit". Today
nothing says the second agent should be a *different model family*, so two agents with the same blind spots can agree.

**Rule (draft wording):** The second-opinion review on a PR must come from a different model family than the author
(for example: author Claude -> reviewer Codex or Gemini; author Codex -> reviewer Claude or Gemini). The reviewer states
the exact commit SHA it read, runs or reads the receipt's checks, and posts approval or objections in the PR. If no
different family is available, the PR waits or Josh is told; same-family review does not count for a merge.

**Historical proposal.** The [Agent contract](../../AGENT-CONTRACT.md#rules) now governs guard changes and deploying merges. This proposal took no GitHub capability away from anyone;
it only names who may be the reviewer. Pair with `templates/pr-receipt.md` ("Second agent who reviewed the exact commit").
**Size:** ~90 words when folded in; `core.md` is full (5,500/5,500), so this goes in `working-rules.md`, not core.
