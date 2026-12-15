"""Check remember Markdown links in the delivery layout without installing files.

Run with --installed-home PATH for separate, existence-only install checks.
Source-tree link checks are unchanged. No host paths or file contents are emitted.
"""
import argparse
import json
from pathlib import Path, PurePosixPath
import re

ROOT = Path(__file__).resolve().parents[1]
VARIANTS = ("remember", "remember-codex", "remember-openclaw")
SUPPORT = ("remember-hosts", "remember-batch-export-runner")
LINK = re.compile(r"\]\(([^)\s#]+)(?:#[^)]*)?\)")


def contract_entries(data):
    if data["version"] != 1:
        raise ValueError("Unsupported contract")
    entries = {e["name"]: e for e in data["skills"]}
    if len(entries) != len(data["skills"]):
        raise ValueError("Duplicate contract name")
    return entries


def support_links(text):
    refs = [relative(r) for r in LINK.findall(text)
            if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", r)]
    for required in ("references/hosts.md", "references/batch-export-runner.md"):
        if relative(required) not in refs:
            raise ValueError("Expected support reference absent")
    return refs


def relative(value):
    p = PurePosixPath(value)
    if not p.parts or p.is_absolute() or ".." in p.parts or "\\" in value or ":" in value:
        raise ValueError("Invalid contract path")
    return p


def check(root, entries, installed=None):
    rows = []
    supplied = set()
    for name in SUPPORT:
        entry = entries.get(name)
        if entry and (root / relative(entry["source"])).is_file():
            supplied.update(relative(t) for t in entry["targets"])
    for name in VARIANTS:
        item = entries[name]
        source = root / relative(item["source"])
        refs = support_links(source.read_text(encoding="utf-8"))
        if not refs or not item["targets"]:
            raise ValueError("No references or delivery targets")
        for index, target in enumerate(item["targets"], 1):
            skill = relative(target)
            if skill.name != "SKILL.md":
                raise ValueError("Expected a skill target")
            for ref in sorted(set(refs)):
                dest = skill.parent / ref
                state = "unchecked"
                if installed is not None:
                    state = "present" if (
                        (installed / skill).is_file() and (installed / dest).is_file()
                    ) else "missing"
                rows.append(dict(variant=name, target=index, reference=str(ref),
                                 links=refs.count(ref), source=(source.parent / ref).is_file(),
                                 declared=dest in supplied, installed=state))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installed-home", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads((ROOT / "skills-contract.json").read_text(encoding="utf-8"))
        entries = contract_entries(data)
        rows = check(ROOT, entries, args.installed_home)
    except (OSError, KeyError, ValueError, TypeError):
        print(json.dumps({"error": "Unable to verify the complete layout"}))
        return 2
    print(json.dumps(rows, indent=2))
    return int(any(not row["declared"] or row["installed"] == "missing" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
