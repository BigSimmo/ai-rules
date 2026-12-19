# Proposed model tiers for agent work

**Draft for owner review.** This proposal describes a routing policy. It has no runtime effect.

## Proposed shared rule

Choose the least expensive approved model and reasoning effort that can complete the assigned work and its verification. Classify by consequence and complexity, including for read-only work. Respect explicit model choices, project requirements, existing review independence, and access and spending limits.

| Tier | Work | Routing |
| --- | --- | --- |
| Heavy | Ambiguous planning, risky code, consequential reviews, or coupled failures | Use a capable approved model with effort matched to the risk. Keep consequential judgement with the accountable agent. |
| Standard | Normal coding and ordinary multi-step diagnosis | Use the approved workhorse model at ordinary effort. Start here when the evidence or impact makes light insufficient. |
| Light | Small low-risk diffs, simple read-only checks, bounded probes, and factual summaries | Use a faster approved model at low effort where supported. Use a deterministic command for a mechanical check. Escalate if the diff has wider dependencies, evidence is missing or a finding needs deeper judgement. |

Preserve the user's interactive model selection. Prefer a single task-scoped or subagent override where the installed client supports it. Choose the model and effort separately when the client exposes both. Delegate only when a bounded assignment saves work after verification and coordination. Pass the worker the minimum context and the evidence needed to verify the result. Reuse that evidence when escalating.

Select the tier before launch. Where the runner cannot select a model per job, use its existing approved route and record the routing gap. Keep read-only tool permissions independent of model choice. An infrastructure fallback handles availability. Any retry at a different tier still has to meet the task's risk, data and spending constraints.

Work modes such as `ask`, `planning` and `review` describe how a task runs. Select the model tier from the task's risk and scope. A read-only review of consequential changes still uses the required reviewer and capability tier. When a wrapper derives a default from work mode, pass a supported task-scoped override for consequential work.

## Measuring the result

For a later cost review, compare a complete pre-change week with a comparable week and group by runner and workload. Count eligible runs and capture the actual model, effort, input, output and cache usage, failed or repeated work, and provider charges where available. Use aggregates and preserve the distinction between token or quota savings and a reduction in billed spend. Report an estimate only where the workload and cost are attributable.
