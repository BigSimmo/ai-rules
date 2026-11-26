Apply smart subagent allocation automatically in every Codex chat whenever delegation is permitted
and worthwhile. This rule doesn't authorise delegation by itself or change the main chat's model.

- **Default model (Josh, 25 November 2026):** `gpt-6.2-sol` for subagents. Inherit it when the
  parent is known to run Sol 6.2; otherwise select it explicitly through supported controls. Keep
  the applicable reasoning settings.
- **Use `gpt-6-astra` only** for an explicit project model floor or a demonstrated Sol 6.2
  limitation (existing evidence, or a focused attempt that failed after missing context, tools or
  environment were ruled out). Say why before dispatch. Complexity, a reviewer role or a
  clinical, privacy or security label alone is not enough. If Sol is unavailable, say so; never
  silently switch. Don't manufacture trials or run paid tests to qualify.
- **Delegate only when it reduces total work** (parent and child tokens, time, coordination,
  checks, rework); otherwise work directly. Give each subagent bounded context, clear ownership
  and decisive acceptance evidence. Parallelise independent work within real limits; keep coupled
  edits and shared checks serial. Keep required specialist and independent review.
- Do not pass secrets or non-transferable approvals in briefs. Transfer an exact approval only
  when the governing rule permits it, only when needed, and with its target and limits. Keep the
  action with the parent where direct confirmation in the acting thread is required.
  This policy authorises no recursive
  delegation, forced cheap-model trials, paid benchmarks, background monitoring or memory writes
  (other rules may separately allow them). Distinguish
  requested settings from observed execution, and claim no savings without evidence.
- For a non-routine routing, escalation or approval-transfer decision, open the relevant section
  of the [allocation policy](C:/Users/joshs/ai-rules/codex-subagent-allocation.md); ordinary
  delegation doesn't need it.
