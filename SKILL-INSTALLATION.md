# Create-only Windows skill installer (proposed, not commissioned)

`skill_install.py` prepares reviewed UTF-8/LF files in a **new** skill directory
and publishes `SKILL.md` last by an ordinary no-replace **file** rename. It never
imports or executes the skill, contacts a provider, changes permissions, replaces
an existing directory or resumes a partial installation.

The preceding whole-directory prototype could not publish while it held open
descendant files/directories: Windows returns access denied for that condition.
This implementation keeps the reviewed source files and installed support bytes
locked throughout publication and moves only the prepared entrypoint file.

## Limits that matter

This is **not an all-or-nothing directory installation**. A partial destination
exists before publication. A failure retains it, its claim and append-only receipt
for owner review. The next invocation refuses the existing target; it does not
delete, replace or automatically take over anything. Recovery means reconciling
the recorded identity, source hashes and current owner before a separately
authorised continuation. There is deliberately no automatic resume command.

Directory attribute handles protect identities against rename/substitution, but
do not freeze directory membership. Cooperating owners must serialize writes.
The stable claim coordinates users of the same scratch directory; it is not a
global lock, a security boundary or proof that another task released its claim.
The Python API requires an actual coordinator callback from its caller. The CLI
cannot install: it has no integration with the live ownership coordinator.

An unexpected insertion before the last scan prevents publication. An insertion
after that scan is detected only by the post-publication check. The receipt then
says `failed-after-publication`, with `published: true`; the installer never
reports whole-directory isolation or silently deletes the installed entrypoint. An external writer
can also supply its own entrypoint while our publication fails; the receipt
records the observed root-entrypoint presence independently of our publication.
An insertion after the post-publication scan can also escape that snapshot.
The result therefore says only `published-known-files-verified`, explicitly sets
`directory_membership_excluded: false`, and makes no native loader claim.
Do not commission this installer when kernel-enforced exclusion of every
uncoordinated directory change is required. No flag or permission change is
applied to disguise that limitation.

## API input and read-only CLI

The caller must review the exact source, ownership and destination first. Source,
scratch and destination must be distinct non-overlapping absolute local Windows
paths. Existing parents must contain no reparse points. Entry-point scratch and
destination must share a volume. Source content is bounded to 100 files/1 MiB,
and every file must match its exact SHA-256 and byte length. Simple scalar YAML
frontmatter must name the destination skill and supply its description. Case
aliases, nested `SKILL.md`, Windows reserved names and path escapes are rejected.

The manifest is JSON:

```json
{
  "source_revision": "reviewed immutable revision",
  "files": {
    "SKILL.md": {"sha256": "64 lowercase hex characters", "size": 123},
    "scripts/helper.py": {"sha256": "64 lowercase hex characters", "size": 456}
  }
}
```

The manifest example is illustrative. The callback-based Python API requires an
integrator to recheck its actual ownership coordinator immediately before
publication. `before_marker` provides a bounded controller checkpoint while
handles remain held; `before_publish` and `after_publish` support synthetic
fault injection. The test suite supplies synthetic owners, never live claims.

`python -B skill_install.py --inspect-contract` reports the unmet guarantees
without writes. A plain invocation refuses installation. No command-line flag
can substitute for the missing coordinator or grant task authority.

## Verification and remaining commissioning gates

Run `python -B test-skill-install.py -v -f` on Windows. Tests use only disposable
synthetic files under `TEMP`, retained for inspection. They do not execute a skill
or call Codex/models. They cover exact-byte creation, source/support/entrypoint
locks, existing targets and racing entrypoints, competing owners, interruption,
honest post-publication failure, unexpected insertions, identity pins, hashes,
frontmatter, path aliases, overlap and native junction rejection.

Codex's installed package metadata reports `0.163.0`. In the public matching tag
`rust-v0.163.0`, `codex-rs/ext/skills/src/loader/discovery.rs` selects files named
`SKILL.md` before loading skill metadata (Git blob
`ad68d3ba02d7e017d4fd4635672c95135996cea1`, source SHA-256
`c5c2901e47a52a30d6bf4cdea822cdcc0a05bd7f4e702ce27430e4ea06930494`).
This supports the marker design at source level; it does not prove the running
client's cache, discovery, implicit selection or helper execution. See the
[matching source](https://github.com/openai/codex/blob/rust-v0.163.0/codex-rs/ext/skills/src/loader/discovery.rs).

Before commissioning, resolve whether cooperating-owner coordination is accepted
in place of adversarial directory isolation. Then independently verify native
discovery before/after the marker and successful body loading using supported
list/read operations. No fresh model session, app server or skill execution is
needed or implied by this proposal. A cached registry is a reported loading gap,
never a reason to reinstall or change access settings.
