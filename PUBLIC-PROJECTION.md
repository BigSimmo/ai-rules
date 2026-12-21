# Approved public projection

The [Agent contract](AGENT-CONTRACT.md) governs shared work. This page describes how the public projection is generated.

The authoritative source is the explicitly public `global-rules-public` block in
`global-rules.md`. Private core/detail sections remain unchanged. The public core output
is `public/shared-working-rules.md`; the separately approved on-demand reference is
`public/shared-context-and-memory.md`. Both are generated from explicit public blocks; do not edit this generated file.

Use `bash sync.sh --public` to generate only this public output, or
`bash sync.sh --public --check` for a read-only equality check. Python 3 is required.
Neither command syncs installed clients or writes repositories. The ordinary
all-tool sync retains its existing scope and does not publish the public projection.

`adapter-manifest.json` records the approved public content hash and reviewed
private section hashes. Generation fails on source drift, changed output, malformed
markers, prohibited private patterns or content outside the approved byte allowlist.
It preserves an altered output for review instead of overwriting it. A future approved
wording change must update the public source and reviewed manifest hashes together,
with backups and validation; do not remove the checks to make generation pass.

For a reviewed wording upgrade, `refresh-manifest.py --write --reviewed "<review scope>" --public-reviewed`
records `approved_previous_outputs_sha256` only when an existing output matches its previously
approved hash. Unknown output edits or symlinks block the upgrade. The subsequent public generator
validates all sources/targets, stages replacements, uses atomic replacement per file and attempts
guarded rollback if a later replacement fails. Preserve any reported recovery file or rollback
conflict; this is not a filesystem-wide transaction. `--check` reports an approved pending upgrade
as drift and never writes. The manifest refresh records review, not independent verification.
Historical adapter block/version/loading fields are retained; source registration does not
rewrite them to imply fresh delivery. Current source identity and dated loading evidence
must be read with their separate scopes.

The repository target manifest declares every configured installation as required or optional.
A required missing repository, missing target or invalid managed marker fails. An optional absent
installation is explicitly skipped; a present installation still needs its owned targets. Shared
memory references may retain one nonempty `project-context-and-memory` marked addendum after the
exact shared prefix; unknown unmarked edits are preserved for review. Startup requires the full
spending contract in that existing reference before any billable run.

Repository context upgrades also accept the exact reviewed deployment hashes in
`approved_repository_previous_outputs_sha256`. This bounded lineage is separate from the
generator's immediate prior-output hash: a second local generation must not strand a repository
still using an earlier approved version. Reviewed public refreshes retain previously approved
context versions; initial lineage entries require comparison with exact approved historical
bytes. Unknown edits still block. No repository output is automatically enrolled in this list.

Run `python -B test-public-rules.py` for offline fixtures. Pattern checks cannot
prove semantic privacy; the reviewed explicit public section is the selection
boundary. Private sources and the private adapter manifest are never repository
delivery artifacts. Situational detail stays in separately reviewed optional
project-owned references, outside startup imports.

Repository delivery and fresh cloud loading are verified separately for each selected revision;
the dated rollout amendment below records its authorised scope, not universal activation.
Preserve each repository's owned `AGENTS.md` and
`CLAUDE.md`. A Codex read directive is not a native import; verify that its referenced
text was actually opened, or embed the small generated text. Claude can use relative
native imports. Verify fresh cloud loading on the selected branch before claiming
activation. File equality is not model compliance or deployment evidence.

## Rollout amendment - 11 October 2026

Josh authorised cloud rollout to the four main repositories and bounded hosted verification. The approved selection now includes adaptive task handling, context checkpoints and explicit Supermemory/Basic Memory scope. Product names are public vocabulary; machine paths, personal identifiers, credentials and unreviewed bytes remain prohibited. The exact approved hash allowlist applies to both outputs. All sources and existing outputs are validated before generation. Local generation remains separate from repository delivery, merge and fresh hosted behaviour.

## Pointer amendment - 21 December 2026 (friction item 41)

`public/shared-working-rules.md` (and the `<!-- BEGIN/END:shared-cloud-working-rules -->` block synced into repository `AGENTS.md` files) is now a short pointer to `ai-rules` `core.md` rather than a copied rule summary. `repository_rule_targets.py` keeps the markers and rejects oversized or non-pointer sources. `public/shared-context-and-memory.md` remains the synced repository context reference.
