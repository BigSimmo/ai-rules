# Approved public projection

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

Run `python -B test-public-rules.py` for offline fixtures. Pattern checks cannot
prove semantic privacy; the reviewed explicit public section is the selection
boundary. Private sources and the private adapter manifest are never repository
delivery artifacts. Situational detail stays in separately reviewed optional
project-owned references, outside startup imports.

Repository rollout is pending. Preserve each repository's owned `AGENTS.md` and
`CLAUDE.md`. A Codex read directive is not a native import; verify that its referenced
text was actually opened, or embed the small generated text. Claude can use relative
native imports. Verify fresh cloud loading on the selected branch before claiming
activation. File equality is not model compliance or deployment evidence.

## Rollout amendment - 11 October 2026

Josh authorised cloud rollout to the four main repositories and bounded hosted verification. The approved selection now includes adaptive task handling, context checkpoints and explicit Supermemory/Basic Memory scope. Product names are public vocabulary; machine paths, personal identifiers, credentials and unreviewed bytes remain prohibited. The exact approved hash allowlist applies to both outputs. All sources and existing outputs are validated before generation. Local generation remains separate from repository delivery, merge and fresh hosted behaviour.
