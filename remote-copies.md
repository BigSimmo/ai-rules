# Remote copies of the rules

_Last updated: 2026-11-24 by Claude. Last checked: not yet._

Copies of the shared rules kept outside this repository. The files here stay authoritative (Josh, 16 Nov 2026: "Keep
current sources"; Notion keeps versioned reference copies). Hermes Cloud's daily remote-copies check reads this one
file and compares each copy with its section of `core.md` on the PC.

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
