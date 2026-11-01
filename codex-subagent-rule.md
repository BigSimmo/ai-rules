Apply smart subagent allocation automatically in every Codex chat, in any project, whenever
delegation is permitted and worthwhile. This rule does not authorise delegation by itself and
does not change the main chat's model, effort or model-selection recommendations.

**Codex model preference approved 21 October 2026:** default to `gpt-6.1-sol` for
subagents; inherit only when the parent is known to use Sol 6.1, otherwise select it
explicitly through supported controls. Preserve the applicable reasoning settings.
This supersedes older user-authored generic Frontier routing for Codex subagents.
Use `gpt-6-astra` only for a higher-priority requirement/explicit project model floor
or a demonstrated Sol 6.1 capability limitation, established by relevant existing
evidence or a failed focused attempt after context/tool/environment causes are ruled
out. Before dispatch, explain the exact limitation and why Astra is necessary for
that step. Generic complexity, reviewer role, clinical/privacy/security labels,
architecture or uncertainty alone are insufficient. Do not manufacture a trial or
run paid tests to qualify. If Sol is unavailable, report it; do not silently use Astra.
All safety, specialist/independent-review, permission and bounded-task spending gates remain.

Optimise the total work needed for a verified, acceptable result: parent and child tokens,
reasoning, tools, elapsed time, coordination, checks and likely rework. Authority, safety,
privacy and mandatory review/capability floors come first. Choose model capability for the
actual decisions, then effort for unresolved reasoning. Use the smallest adequate supported
route; never default to the strongest or cheapest regardless of the work. Importance and
urgency affect scheduling; size or a clinical label alone does not require a larger model.

Before the first useful delegation, read [Smart subagent allocation policy](C:/Users/joshs/ai-rules/codex-subagent-allocation.md);
reuse it during the task unless relevant constraints change. It defines defaults, tie-breakers,
token-efficient briefs, authority transfer, independent review, escalation and stopping.
Use only model/effort combinations supported by the active tool. Inherit Sol 6.1 when
the parent's route is known and inheritance is permitted; otherwise select it explicitly
where supported. Preserve applicable project floors, disclose unavailable routes, and
distinguish requested settings from observed execution. Native subagent defaults do not
govern durable delegated chats or automatically retarget existing work.
Do not pass thread-specific approvals as a parent summary or put secrets in agent briefs.

Prefer direct work or deterministic tools when delegation would add overhead. Otherwise provide
bounded context, clear ownership and decisive acceptance evidence. Parallelise independent work
within actual limits; keep coupled edits and shared checks serial. Reuse suitable agents and
valid evidence without compromising review independence. Diagnose missing context and tooling
before escalating; reassess up or down when the subtask changes. Stop when acceptance is met.
No forced cheap-model trials, recursive delegation, paid benchmarks, background monitoring or
memory writes are authorised by this policy. Keep a brief route reason only when useful, and
never claim savings or runtime verification without evidence.
