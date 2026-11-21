# Evals: review-steering skill

The bundled [evals.json](evals.json) is the behavioral case set for [review-steering](../ORIGINAL-SKILL.md). Each case supplies an `id`, `category`, `prompt`, and `expected.assertions`; assess behavior against each applicable assertion, not exact wording.

Before changing the skill, inspect these cases and establish the expected behavior and baseline. After a change, compare the same applicable cases and record passes, failures and unrun cases. Keep positive and negative cases; an unrun case is not a pass.

The JSON preserves original-package metadata, including its old skill path and skill-creator/CONTRIBUTING instructions. Those are historical provenance, not proof that that runner, path or policy is installed here. Select the current owning repository's evaluation instructions and already supported host tooling before running or extending cases. If those prerequisites are unavailable, report evaluation as unrun and continue static review; this README neither installs a runner nor authorizes provider/model calls.
