> **Superseded 2026-09-16.** Josh's current rules are `C:/Users/joshs/ai-rules/core.md` and `C:/Users/joshs/ai-rules/working-rules.md`; read those instead. This file is kept as history. Where it differs from them, they win — notably, lessons are now saved to memory automatically.

# Local operating preferences

Start with the global `C:/Users/joshs/.codex/AGENTS.md`. It contains the core working
behaviour and safety boundaries, then points to the detailed policy for substantive
work. The current policy contains **38 integrated rules**, retaining original rule
identities 1–29. No special workflow phrases are required.

## Which file to use

| File | Purpose | Status |
| --- | --- | --- |
| [Consolidated policy](automatic-execution-policy-20260913.md) | Current detailed preferences, authority boundaries and conditional working methods | Maintained source of general preference wording |
| [Contextual judgment playbook](contextual-judgment-playbook-20260913.md) | Specialist considerations, workflow/option indexes, skill routes and separately scoped proposals | Selective reference; its repository review is dated evidence |
| [Integration review](integration-review-20260913.md) | Mapping of the approved additions and 30 manual adversarial scenarios | Historical evidence of that policy revision; not a runtime evaluation |
| [Original installation evidence](global-policy-installation-20260913.json) | Initial 28-rule installation, recorded hashes and CLI prompt-render observations | Historical; its hashes and restart-readiness statement do not attest to subsequently edited files |
| [Original persistence evidence](automatic-execution-persistence-20260913.json) | Earlier local persistence checks | Historical; consult its recorded scope and timestamp |
| [Original stress review](automatic-execution-stress-review-20260913.md) | Earlier policy review | Historical; the consolidated policy supersedes overlapping wording |
| [Original installer](install-global-policy.py) | One-time installer pinned to the initial 28-rule policy and guarded against duplicate installation | Historical setup utility; do not rerun it to refresh the current policy |

## How the pieces fit

- Global AGENTS.md supplies standalone core behaviour and the detailed-policy entry
  point. Repository AGENTS.md files own their project-specific instructions within
  the governing instruction hierarchy.
- Read the detailed policy once for substantive work when it is absent from context;
  reuse it during continuation. Straightforward tasks use the global core without
  another file read. Consult only relevant playbook sections.
- Memory provides continuity. It is not a competing rule set or blanket permission
  to retain future interactions. Memory changes use the authorised update-note
  mechanism, not direct edits to generated registries.
- The initial installation report records an additional configuration loader. That
  historical result is not a claim about the currently effective configuration or
  another host. Configuration and model settings are separate from documentation;
  they were not changed by this documentation overhaul.

## Make a future change safely

1. Establish the requested preference and check existing wording for overlap.
2. Edit the smallest authoritative source. Update the global summary only when its
   core guidance or entry point needs to change; avoid maintaining full duplicates.
3. Preserve authority, safety, required review, scope, evidence and explicit pause
   boundaries. Check interactions using relevant concrete scenarios.
4. Verify numbering, references and any changed loading mechanism appropriately.
   Structural checks are not proof that a model will follow every instruction.
5. If a memory update is authorised, record a concise supersession note. Preserve
   historical evidence and backups; do not rewrite old hashes or results as current.

## Application and recovery limits

Saving these files establishes local persistence. It does not prove that an
already-running task, another device, an overriding configuration or a separate
ChatGPT conversation loads the current contents. Do not promise hot reload,
retroactive enforcement, universal compliance or automatic background activity.
A restart is not itself proof of updated instruction loading.

The `backups/` directory holds dated local recovery material. Some older backups
include private configuration: keep them local and do not copy their contents into
prompts or repository files. Recover only the intended change after checking later
edits; do not overwrite current configuration with a historical full-file backup.
No off-device backup or application restart is performed by editing these documents.
