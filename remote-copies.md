# Remote copies of the rules

_Last updated: 2027-01-01 by Claude. Last checked: 2027-01-01 by Claude (partly: only one Notion register row opened; Hermes own instructions and old Crosswalk files not read)._

Copies of the shared rules kept outside this repository. The files here stay authoritative (Josh, 16 Nov 2026: "Keep
current sources"; Notion keeps versioned reference copies). This file was written for a daily Hermes Cloud remote-copies
check against `core.md` on the PC, but no such job was among Hermes Cloud's scheduled jobs on 31 Dec 2026, so nothing is
known to compare the copy automatically. On 1 Jan 2027 the Notion copy dated from 26 Dec (commit `ab948ba`), behind
`core.md`.

Formats: a Crosswalk copy is `BOARD/PATH`, UTF-8, LF line endings, exactly one final LF. A Notion copy is a page holding
exactly one fenced plain-text block whose first line is `RULES-COPY-V1`, followed by the mirrored text.

| Name | Kind | ID or URL | Rules section |
|---|---|---|---|
| Core rules reference copy | Notion | 4217889e8a2281cdbbd5e47c41b2f596 | core |

Not listed, because they are not text copies: the Notion "Agent rules register (mirror)" rows hold fingerprints and
status only (blank page bodies), and the Crosswalk `joshagentshq` files under `docs/agents/` are agent profiles. No
Crosswalk rules copy exists today.

When `core.md` changes (only through Josh's weekly rules batch), the agent applying the batch refreshes the Notion copy
in the same step.
