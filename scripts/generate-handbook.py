#!/usr/bin/env python3
"""Generate the onboarding digest inside docs/AGENT-HANDBOOK.md (the one handbook).

The digest (between the GENERATED markers) is built from: core.md (the global rules core),
core-facts.md, skills/INDEX.md (shared, synced skills), the agent roster in handbook section 2,
and the "how to get rules and memory" pointers below. Everything else in the handbook stays
hand-written. Never reads secrets or paths outside this repository.

  python -B scripts/generate-handbook.py            # rewrite the generated block
  python -B scripts/generate-handbook.py --check    # exit 1 when the block is stale
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HANDBOOK = ROOT / "docs" / "AGENT-HANDBOOK.md"
BEGIN = "<!-- GENERATED:onboarding-digest BEGIN (scripts/generate-handbook.py; do not hand-edit) -->"
END = "<!-- GENERATED:onboarding-digest END -->"

GET_RULES = """\
- **Rules:** `ai-rules` is the one home. Read `core.md` first, then `working-rules.md` for detail and `hard-lines.md` for the stops. Cloud agents get the same files by `scripts/cloud-rules-pull.sh`; PC agents by `sync.sh` (check with `sync.sh --check`).
- **Facts newer than memory:** `core-facts.md`, then `docs/STANDING-DECISIONS.md` (newest entry wins).
- **Skills:** `skills/INDEX.md` lists them; `docs/SKILL-LEDGER.md` says how they are delivered and checked.
- **Look things up, do not guess:** `lookup-guide.md` (Context7 and official docs; never send patient or private content in a query).
- **Rules as they were:** `python -B scripts/rules_at.py "<date, Perth time>"` shows what changed since then; add `--branch NAME` to prepare a revert for a normal PR.
- **Memory:** Supermemory for notes and preferences (skip it in private chats and for WA Health mail; stamp source and date). New lessons go to the Paperclip `Lessons` project. A recalled memory is a lead: check it against `core-facts.md` and the live source before acting."""


def read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def core_rules() -> str:
    lines = read("core.md").splitlines()
    body = [("#### " + l[3:]) if l.startswith("## ") else l
            for l in lines if not l.startswith("# ") and not l.startswith("<!--")]
    return "\n".join(body).strip()


def core_facts() -> str:
    out = []
    for l in read("core-facts.md").splitlines():
        if l.startswith("# "):
            continue
        out.append(l)
    return "\n".join(out).strip()


def shared_skills() -> str:
    rows = []
    for line in read("skills/INDEX.md").splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 10 or cells[8] != "yes":  # Synced column
            continue
        rows.append((cells[0], cells[1], cells[-1]))
    rows.sort()
    return "\n".join(f"- {n} ({tier}): {desc}" for n, tier, desc in rows)


def roster() -> str:
    md = read("docs/AGENT-HANDBOOK.md")
    sec = md.split("\n## 2.", 1)[1].split("\n## 3.", 1)[0]
    out = []
    for line in sec.splitlines():
        if not line.startswith("|") or "---" in line or line.startswith("| Agent"):
            continue
        c = [x.strip() for x in line.strip().strip("|").split("|")]
        if len(c) >= 4:
            out.append(f"- {c[0]}: {c[1]} (runs on {c[2]}; woken by {c[3]})")
    return "\n".join(out)


def build() -> str:
    parts = [
        BEGIN, "",
        "## 9. Onboarding digest (generated)", "",
        "A new agent reads this section once. It is rebuilt from the sources named in each part; "
        "`python -B scripts/generate-handbook.py --check` fails when it is stale.", "",
        "### Global rules core (from `core.md`)", "", core_rules(), "",
        "### Core facts (from `core-facts.md`)", "", core_facts(), "",
        "### Shared skills (from `skills/INDEX.md`)", "", shared_skills(), "",
        "### Agent roster (from section 2)", "", roster(), "",
        "### How to get rules and memory", "", GET_RULES, "",
        END,
    ]
    return "\n".join(parts)


def apply(text: str, block: str) -> str:
    if BEGIN in text and END in text:
        pre, rest = text.split(BEGIN, 1)
        _, post = rest.split(END, 1)
        return pre + block + post
    return text.rstrip("\n") + "\n\n" + block + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="Exit 1 if the generated block is stale")
    args = ap.parse_args(argv)
    cur = HANDBOOK.read_text(encoding="utf-8")
    new = apply(cur, build())
    if args.check:
        if new != cur:
            print("STALE: docs/AGENT-HANDBOOK.md onboarding digest is out of date; run python -B scripts/generate-handbook.py")
            return 1
        print("OK: docs/AGENT-HANDBOOK.md onboarding digest is up to date")
        return 0
    HANDBOOK.write_text(new, encoding="utf-8")
    print(f"Wrote onboarding digest to {HANDBOOK.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
