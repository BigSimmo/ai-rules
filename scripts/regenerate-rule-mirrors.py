#!/usr/bin/env python3
"""Regenerate derived rule mirrors from global-rules.md. Never writes adapter-manifest hashes.

Use this in the same pull request that edits global-rules.md:
  python scripts/regenerate-rule-mirrors.py
  python refresh-manifest.py --write --private-change-reviewed --path global-rules.md --reviewed "..."
  python generate-public-rules.py

--check writes nothing and fails if a generated mirror differs from its source section.
Hash recording stays a reviewed sign-off step in refresh-manifest.py.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(argv: list[str]) -> int:
    completed = subprocess.run([sys.executable, "-B", *argv], cwd=ROOT)
    return completed.returncode


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="report drift; write nothing")
    args = parser.parse_args()
    mode = ["--check"] if args.check else []
    delivery = run([str(ROOT / "sync_delivery.py"), "--scope", "local", *mode])
    if delivery != 0:
        print("Derived mirrors differ from global-rules.md. Run: python scripts/regenerate-rule-mirrors.py")
        return delivery
    public = run([str(ROOT / "generate-public-rules.py"), *(["--check"] if args.check else [])])
    if public != 0:
        print(
            "Public projection is blocked until reviewed hashes match. After review: "
            "python refresh-manifest.py --write --private-change-reviewed "
            "[--public-reviewed] --path global-rules.md --path core.md --path working-rules.md "
            '--reviewed "<who reviewed what>"'
        )
        return public
    freshness = run([str(ROOT / "check-rules-freshness.py"), "--repo-only"])
    return freshness


if __name__ == "__main__":
    raise SystemExit(main())
