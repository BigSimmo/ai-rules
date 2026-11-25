# Rules proposals

Agents never change the shared rules directly. `rules-watch.py` saves an agent's edit to a shared rules block here
(one file per edit, with the diff and an edit id). It also keeps the agent's added lines in that agent's own notes and
restores the shared block. Waiting and submitted files are local to the Windows rules checkout.

## Before switching over

Use Amendment 12 for the workflow and signer-enrollment change. The new path stays inactive until
the protected main branch contains Josh's approval-only public SSH key in `rules-approval-signers`.
Josh keeps the signing key on a device that agents cannot operate. Arrange an owner-controlled Git
checkout of this private repository on that device and configure Git's `user.signingKey` for the
approval key there. Before enrollment, finish the active legacy batch and update the Windows
batch worker to this version. Protect the tags under both `rules-decision/**` and
`rules-guard-acceptance/**`, and the branches under
`rules-batch/verified-*` on GitHub against updates and deletion, with creation allowed. The legacy
collector and PR gate apply until enrollment.
For the initial PR introducing this gate, CI still runs the legacy gate from protected `main`.
Its green result is not owner acceptance: keep the bootstrap PR in draft until there is separate,
explicit owner acceptance of the exact guard revision for merge.

## Reviewing from Codex Local or Insurgent Hologram

The Windows rules worker uses `python rules-batch.py prepare --proposal NAME.md` to prepare a waiting
item. Repeat `--proposal` for a selected group. For a hand-prepared exact single commit, use
`preview --revision SHA`. `--dry-run` shows the complete diff without publishing a preview branch.
The preview lists the exact changed files and provides a private GitHub link. The preview may
include generated copies. For public projection changes, the reviewed manifest transition must be
part of the preview. Both preview and release check the exact committed bytes with the trusted
generator from `main`; existing drift on `main` blocks projection changes until separately resolved.
The checked sections, output destinations and private approval hashes must match the protected
baseline. Changing the generator or that policy needs separate review, not an ordinary release.

Either chat can present the same link and decision. Run `python rules-batch.py owner-review --revision SHA`
in the owner checkout. It shows the full diff and asks for `approve-pr-now` or `reject`. The key
signs the choice together with the repository and exact revision. If a decision already exists,
the command shows it. The signed approval permits one PR opening
for the exact commit. Any merge needs its ordinary authority, required checks and independent
review of the exact head. Follow the existing merge-commit policy. Guard acceptance, deploying
merges, publishing copies outside this repository and other hard lines keep their own approval.
For a signed guard change, only the owner uses `python rules-batch.py owner-accept-guard --revision SHA`
and explicitly chooses `accept-guard`. CI checks this separate signature as well as the PR-opening decision.

Codex Local can ask Hermes Cloud to coordinate the release using the SHA. Hermes Cloud can pass
the same SHA to Codex Local over the existing PC handoff. The Windows rules worker runs
`python rules-batch.py release --revision SHA`, regardless of which chat started the request.
The worker and base-branch CI fetch and verify the same tag from GitHub. The handoff carries a
revision to check. Chat messages, forwarded approvals, transcripts and local batch files carry
no release authority. Use `decision --revision SHA` to check the recorded choice without opening
a PR. A retry of `release` returns the existing PR after checking its exact revision and repository.

The weekly `build` command can still send one bulk preview through Hermes local Telegram. Tell
either client which numbered items to include if you want a smaller preview. After enrollment
the Telegram fallback delivers the preview and signing instructions. A new approval still
requires the owner signer. If GitHub or the signer is unavailable, wait for the verified route
to return. The weekly `collect` and `apply` commands pick up signed decisions for outstanding
weekly previews, including earlier revisions. Local preview references store no approval. Report a
decision, a blocker or a result in the initiating chat.

The worker stops if another rules PR is open or if main has changed an affected file since
preview. Resolve the open PR or rebuild the affected preview, respectively. Check the live base,
head, CI and exact-revision review immediately before any authorised merge.
