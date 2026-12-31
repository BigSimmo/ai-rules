# Create-only Windows skill installer (coordinated publication)

_Last updated: 2026-11-05 by an agent. Last checked: 2027-01-01 by Claude (partly: PC installed package, Codex app behaviour, Windows tests and source revision 9dad109c not checked)._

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

`CoordinatedOwner` exclusively creates a retained owner/target reservation at one
coordinator-supplied path, independently of installer scratch. Its native handle
pins the record bytes and identity through the transaction. Acquisition refuses
an existing reservation, and `check()` refuses use after the context closes.
Every cooperating installer must use the same record path for that target.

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
fault injection. Bind the actual installation to the reserved target and owner:

```python
with CoordinatedOwner(coordinator_record, target, owner) as reservation:
    result = install(source, reservation.target, scratch, reviewed_manifest,
                     reservation.owner, reservation.check,
                     before_marker=inspect_before_publication)
```

The coordinator record is metadata, not a permission grant. Its path and owner
must come from the existing task's authorised coordination, and not from a new
claim inferred from another owner's silence. The tests supply synthetic owners;
the approved local installation described below used its actual retained task
reservation and rechecked it at each installation checkpoint.

`python -B skill_install.py --inspect-contract` reports the unmet guarantees
without writes. A plain invocation refuses installation. No command-line flag
can substitute for the missing coordinator or grant task authority.

## Verification and observed installation

Run `python -B test-skill-install.py -v -f` on Windows. Tests use only disposable
synthetic files under `TEMP`, retained for inspection. They do not execute a skill
or call Codex/models. They cover exact-byte creation, source/support/entrypoint
locks, existing targets and racing entrypoints, competing owners, interruption,
honest post-publication failure, unexpected insertions, identity pins, hashes,
frontmatter, path aliases, overlap and native junction rejection.
The 29-test suite also covers retained exact-target reservations, competing
acquisition independently of scratch, held-record mutation/substitution refusal,
invalid reservations and checks after release.

The standalone PATH package reports `0.163.0`, but it is not the running app's
binary. A read-only `--version` probe of the actual running binary reported
`codex-cli 0.166.0-alpha.6`. The following loader analysis therefore uses the
matching public tag `rust-v0.166.0-alpha.6`, not the standalone installation.
Its [discovery implementation](https://github.com/openai/codex/blob/rust-v0.166.0-alpha.6/codex-rs/ext/skills/src/loader/discovery.rs)
selects exact `SKILL.md` filenames. The actual user root scan counted 706
directories, 2,358 entries and 150 skill entrypoints through depth 6, with no
reparse entries or read errors. This is below the loader's 2,000-directory and
20,000-entry caps; the new entrypoint is directly below the skill root. Scan
limits do not explain this package's earlier omission.

On 5 November 2026 the user explicitly accepted cooperating-owner coordination
and the possibility of detecting concurrent additions after marker publication.
A task-owned controller then installed the one reviewed five-file
`check-contract-drift` package from revision
`9dad109c972b64b8ef723d82dbe409ca2103e7e9` (11,860 bytes) under the existing user
skill root. All installed hashes matched the unchanged source. The controller
derived its target and owner from the held reservation; no helper, model, app
server, permission or unrelated skill/settings changes were used.

Before publishing `SKILL.md`, the supported native registry omitted this package
while the four support files were present. The first full post-publication scan
still omitted it, and a direct supported skill read reported `skill package is
not available`. This was an initial catalog/body-loading gap, not proof that the
installed files failed. No disabling skill-specific configuration was found.
The existing app's supported Skills Refresh control was then used without
starting a new session or changing settings. The Skills view remained on
`Loading skills…` with Refresh disabled, while the sidebar reported
`Failed to load plugins`. A subsequent complete 35-page registry read still had
691 entries and no exact-name match. The direct body read was not repeated after
`skill package is not available`; no new availability evidence justified it.
The registry also reported three pre-existing missing plugin capability roots;
their relationship to this loading failure is unproven. No plugin was removed,
reinstalled or reconfigured. Detailed observations are in the local task receipt.

After the PC became available again, a complete supported registry read returned
707 entries over 36 pages and included exactly one `check-contract-drift` at the
already installed path. Its supported native body read returned all 2,265
characters / 2,271 UTF-8 bytes, exactly matching the unchanged installed source
(SHA-256 `db2c05a1d9dd3e6a7cbd01b972b867fa543431ed416eddfd05ef20518775d029`).
The existing app's Skills view also loaded and showed one installed **Check
Contract Drift** result. The earlier general plugin-loading error was no longer
present in that view. One unrelated missing Readwise capability-root warning
remained in the registry.

These fresh observations close the discovery and body-loading gap. The precise
service/cache invalidation that caused recovery was not observed. No repeat
installation, task-initiated restart, new assistant session, app server, access
change or package mutation was needed. The root path, scan bounds and exact
package bytes are now independently verified. The final current-session workflow
check below separately exercised skill selection and helper execution.

One non-blocking source issue remains: the reviewed `agents/openai.yaml` declares
product `api`, whereas this running version's
[Product enum](https://github.com/openai/codex/blob/rust-v0.166.0-alpha.6/codex-rs/protocol/src/protocol.rs)
permits only `chatgpt`, `codex` and `atlas`. Both
[host](https://github.com/openai/codex/blob/rust-v0.166.0-alpha.6/codex-rs/ext/skills/src/loader/metadata.rs)
and [executor](https://github.com/openai/codex/blob/rust-v0.166.0-alpha.6/codex-rs/ext/skills/src/loader/environment.rs)
loaders discard invalid optional metadata and continue loading the skill body.
That behaviour is consistent with the observed successful listing/read, so the
tag is not a demonstrated cause of the earlier omission. The exact reviewed
five-file package remains intact. Correcting its source metadata requires a
separately reviewed package revision; it was not authorised by the read-only
diagnostic continuation. The standalone installer CLI remains read-only.

## Final current-session workflow check

The user separately authorised the deferred invocation test. An existing reviewer
received a synthetic producer/consumer compatibility request without a skill
name, discovered the installed catalog through supported list/read operations,
and selected `check-contract-drift`. It reported that its earlier context named
the broader `api-review`, but had not supplied this skill's name. This is an
existing-session selection canary, not a blind fresh-chat guarantee or proof
that every future request will select the same skill.

`test-skill-invocation.py` then executed the actual installed helper with existing
Python against eight task-owned synthetic contracts. It pins the reviewed helper
hash, holds all five installed files read-only, writes only a new evidence
directory, checks verdicts as well as exit status, and confirms unchanged package
bytes afterward. It does not install, alter settings or invoke an external model.

| Synthetic case | Expected and observed verdict | Exit |
| --- | --- | --- |
| Unchanged supported contract | compatible-within-supported-subset | 0 |
| Accepted request enum expanded | compatible-within-supported-subset | 0 |
| Response enum expanded | breaking | 0 |
| Both enums expanded | breaking, response direction only | 0 |
| Required request field added | breaking | 0 |
| Operation removed | breaking | 0 |
| Unsupported pattern constraint | manual-review-required | 0 |
| Invalid empty enum | error | 2 |

All eight passed. Producer revisions were synthetic v1/v2 and the affected
consumer was synthetic v1. The old request `queued` stays accepted; new response
`active` violates the old consumer's `[queued]` enum. The test makes no transport,
authentication, generated-client, real-service or deployment claim.

To repeat deliberately, supply `--skill-root <absolute-installed-root>`,
`--evidence <new-absolute-directory>` and `--expected-helper-sha256
<reviewed-hash>` to `python -B test-skill-invocation.py`. Existing evidence is
refused, so an uncertain run must be inspected rather than silently repeated.
The authorised installed helper hash for this run was
`91cb00faabce47a5af36503af0eb128bb435d66033f1a4ece963ffb824bd1b77`.
