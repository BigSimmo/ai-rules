# Standing decisions

Use the [Agent contract](../AGENT-CONTRACT.md) for current authority and shared working rules. [Superseded decisions](../archive/standing-decisions.md) are historical.

## Work and approvals

- Paperclip holds agent assignments, handoffs, follow-ups, proof, deferred work, ideas and lessons. The owner’s own to-dos stay in Todoist. Notion holds documentation. The previous task routes are retired.
- Ask once in the originating chat for a decision reserved to the owner. Record the verified scope and time only through the authorised route. A changed target or revision needs a matching decision. Telegram is a one-way urgent pager.
- An independent agent reviews within the applicable review workflow. A board interaction already assigned to a human needs that assignee to act through the supported route.
- Agent repositories may use unsigned local commits. Keep the setting repository-local.

## Privacy and access

- Workplace mail is draft-only for sending. Keep patient information, credentials and work mail within their approved boundaries. A medical record number next to a likely patient name is refused or masked on store and send routes. Keep work mail out of memory.
- The workplace-mail text trim in Paperclip is on hold until the owner reviews it in late February 2027.
- Use agent vaults and agent identities. Keep personal vaults and browser profiles isolated. Keep the screen locked and use the agent’s own keys.
- 19 Dec 2026 13:51 AWST, Josh, on the master fix plan: "Keep mask and mail rule". One shared content filter, the same on every route (shell, MCP tools including new or unknown ones, Paperclip, Colab, notifications, Drive, Supermemory, extracted text, Hermes, cloud workers and the OpenClaw node), flags only: secrets (passwords, private keys, bearer/provider tokens, JWTs, URL passwords); bank account and card numbers; tax file, Medicare and passport numbers; a UMRN/MRN next to a likely patient name (a bare UMRN passes; routes that mask keep masking it). WA Health mail is never saved to Supermemory (a save rule, not content screening). Removed: clinical-word and clinical-description detectors, Colab's own checks (strict patient tier, secret-path ban), notification screens, Drive write checks, extracted-text and attachment checks, WA Health domain mentions and name+DOB heuristics outside the shared filter. `HARDSTOPS_STRICT=1` brings the older screens back. Code: `patient-filter.mjs` / `patient_filter.py`; parity test `tests/regression/core-filter-parity.mjs`.

## Costs and reporting

- Paperclip’s monthly cap is AUD 60. Railway alerts at 50%, 75% and 90%. The owner decides new spend.
- Keep non-urgent updates within 07:00–21:00 AWST and outside clinical shifts. Use the urgent route for safety, privacy and outage issues.
- One morning brief, a Sunday review with the scorecard and cost tracker, a monthly tidy-up and one Notion documentation page per product. Give every alert an owner.
