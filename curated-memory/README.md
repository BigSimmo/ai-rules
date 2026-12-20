# Commissioned memory source and native caller bridge

This directory versions the existing Windows curated-memory runtime source.
It contains no credentials, policy/account snapshots, ledger or stored memories.
The live commissioned runtime remains under
`C:/Users/joshs/LocalNotes/BasicMemory/curated-supermemory/runtime`.
Source publication and runtime installation are separate operations.

The native Codex PreToolUse hook can replace MCP arguments. The fixed
`native-memory-hook.py` entry point imports the commissioned runtime, validates
the actual primary session/cwd and namespace, and injects a 256-bit one-use
ticket. `memory_ops.dispatch` consumes the ticket atomically, verifies its
30-second expiry, operation and exact argument hash, and rechecks native scope
before any credential/ledger/provider access. Model-supplied tickets are removed
by the hook. Other hosts without this bridge retain fail-closed project recall.
Preferences remain available. Existing host-internal prefetch is unchanged.

Observed native children retain the parent's session ID and add `agent_id` and
`agent_type`. The hook rejects the presence of either field, including null,
before ticket minting. A primary-session lookup alone is insufficient. The
installed route passed a real child refusal and root metadata-scope check.

`memory_status` may receive a host-injected metadata-only ticket. Its verified
scope result proves native delivery and binding without reading memories.
It never substitutes for a provider search or save acceptance test.

Ticket files contain identifiers and argument hashes, not search text or keys.
Directory/file reparse paths, hardlinks, malformed/duplicate records, changed
arguments, cross-operation tickets, expiry and replay fail closed. Enumeration
and active counts are bounded; cleanup touches only expired strict ticket names.
Crash-left consumed records are non-replayable and count toward capacity.

This is cooperative protection against wrong caller/scope and fabricated model
arguments. Code and native state remain writable by the same OS account; it is
not a cryptographic boundary against hostile local software.

Default HTTPS runs in a transport child with credentials sent through stdin.
The parent retains reservations and acknowledged IDs, kills/reaps stalled DNS
or HTTP workers, and does not retry uncertain delivery. Complete responses
survive worker teardown stalls. Transport bounds do not prove a hard native
whole-hook timer including OS/process/filesystem/SQLite delays.

Saves pass the one shared patient filter (`patient_filter.py` in the repository root,
found beside the runtime or in the fixed ai-rules folders). A UMRN or MRN next to a
likely patient name is masked and the save goes ahead; if masking cannot clear it,
nothing is saved, and a missing filter refuses every save. The upload secret check no
longer blocks clinical wording or role markers; real secrets stay blocked.

`pilot_search.py` is a read-only lookup for the twelve-record Supermemory pilot and
never accepts chat text. `remember_session.py` prints only the current Codex
conversation's locally verified privacy mode. `codex-native-mode/` holds the pilot-only
Windows mode guard (see its own README); it is not the global Codex lifecycle policy.

Offline checks:

```text
python -B -m unittest discover -s curated-memory/tests -q
python -B -m unittest test_ward_provider_reads test_approval_provenance test_approval_binding -q
```

Deployment requires current expected-byte comparison, exact backups, the
commissioned re-pin tool's full reliability/integration/admission gates, and a
bounded live commissioning check. The fixed native entry point is delivered to
`C:/Users/joshs/ai-rules/native-memory-hook.py`; integrate its exact recall/status
matcher into the existing Codex PreToolUse adapter without replacing other guards.
Do not install local Windows hooks into a cloud environment and call it proof.

The separate operator-approval delivery uses `ward_provider_reads.py` plus
`approval_provenance.py` under `.codex/hooks/ward-operator-approval/`. New operator
registration requires version2 and an independently verified direct-human turn
whose exact approval names the canonical scope digest. Actor, subject, repository,
commands, timestamps and zero-spend boundary are bound; revoked scopes remain
tombstoned until expiry. `prepare --receipt` prints the complete proposal and
required approval without installing a grant. Existing unrelated task-specific
validators retain their own owner and scope; the native adapter rejects new
version1 operator records. No active version1 operator record existed at local
activation. Never retrofit another task's approval or grant.

This is an overlay installation contract. The installed adjacent legacy reader
belongs to a separate ongoing cloud-access task and was preserved. This branch's
adjacent reader is based on main and supports operator records only. Deploying
the whole branch over that installed reader would lose the peer's custom-kind
support: reconcile with its owner first. The inert Node test proves routing to
the original reader, not acceptance of an arbitrary custom kind. Local strong
operator delivery uses the separate fixed directory above.

The native Codex adapter's existing PreToolUse path routes only tool names
matching `^mcp__curated_save_only__(?:recall_context|memory_status)$` after replacing
hyphens with underscores. It executes the fixed Python312 interpreter with
`-E -s -B C:/Users/joshs/ai-rules/native-memory-hook.py`, forwarding the unchanged
native JSON envelope through stdin, with a 12-second timeout and 64KiB output
limit. It returns the helper's structured PreToolUse output; execution or parse
failure denies that call. Other tools continue through the existing guards.

Native rewrite, verified scope and one bounded project search were observed on
the local Codex desktop route. Registered Stop commands were stress-replayed at
their real 65-second shared budget, completing below 75 seconds with no workers
left. Those replays inject safe collaborators; actual native host timer enforcement,
cloud memory/authentication and cloud loading remain separate acceptance work.
