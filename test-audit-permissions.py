#!/usr/bin/env python3
"""Isolated unit tests for audit-permissions.py."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

REPO_ROOT = Path(__file__).resolve().parent
AUDITOR = REPO_ROOT / "audit-permissions.py"
REAL_MATRIX = REPO_ROOT / "permissions-matrix.json"

VALID_PERMISSIONS_MD = """# WA Health mail: permission record

## Hard rules (never)
- **Never send any email automatically.** **WA Health mail is strictly Draft-Only** (hard-blocked across all send tools and Telegram buttons — Josh sends WA Health emails himself from Outlook Drafts).
- **Never email WA Health IT** about this setup.
"""


def write_valid_home(home: Path, permissions_md_text: str = VALID_PERMISSIONS_MD, secret_canary: str = "") -> Path:
    (home / ".claude").mkdir(parents=True, exist_ok=True)
    (home / ".codex").mkdir(parents=True, exist_ok=True)
    (home / ".gemini" / "config").mkdir(parents=True, exist_ok=True)
    (home / ".grok").mkdir(parents=True, exist_ok=True)
    hermes_root = home / "AppData" / "Local" / "hermes"
    hermes_healthwa = hermes_root / "healthwa"
    hermes_healthwa.mkdir(parents=True, exist_ok=True)
    (hermes_root / "profiles" / "joshmail").mkdir(parents=True, exist_ok=True)
    (hermes_root / "profiles" / "questions").mkdir(parents=True, exist_ok=True)

    (home / ".claude" / "settings.json").write_text(
        json.dumps({"permissions": {"allow": ["Read"]}, "env": {"TEST_KEY": secret_canary}}),
        encoding="utf-8",
    )
    (home / ".codex" / "config.toml").write_text(
        f'model = "gpt-5"\n[env]\ntoken = "{secret_canary}"\n',
        encoding="utf-8",
    )
    (home / ".gemini" / "config" / "config.json").write_text(
        json.dumps({"apiKey": secret_canary, "approvalMode": "default"}),
        encoding="utf-8",
    )
    (home / ".grok" / "config.toml").write_text(
        f'permission_mode = "default"\n[env]\ntoken = "{secret_canary}"\n',
        encoding="utf-8",
    )
    (hermes_root / "config.yaml").write_text(
        f"model: default\napi_key: '{secret_canary}'\n",
        encoding="utf-8",
    )
    (hermes_root / "profiles" / "joshmail" / "config.yaml").write_text(
        f"model: default\napi_key: '{secret_canary}'\n",
        encoding="utf-8",
    )
    (hermes_root / "profiles" / "questions" / "config.yaml").write_text(
        f"model: default\napi_key: '{secret_canary}'\n",
        encoding="utf-8",
    )
    perm_path = hermes_healthwa / "PERMISSIONS.md"
    perm_path.write_text(permissions_md_text, encoding="utf-8")
    return perm_path


class AuditPermissionsTests(TestCase):
    def run_auditor(self, *extra_args: str, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
        env = {k: v for k, v in os.environ.items() if k != "HARDSTOPS_STRICT"}
        env.update(env_extra or {})
        return subprocess.run(
            [sys.executable, "-B", str(AUDITOR), *extra_args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )

    def test_hardstops_strict_is_flagged_so_the_old_gate_cannot_return_silently(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            perm_md = write_valid_home(home)
            args = ("--matrix", str(REAL_MATRIX), "--home", str(home), "--permissions-md", str(perm_md), "--json", "--check")
            off = self.run_auditor(*args)
            self.assertEqual(off.returncode, 0, off.stdout + off.stderr)
            self.assertFalse(json.loads(off.stdout)["hardstops_strict"])
            on = self.run_auditor(*args, env_extra={"HARDSTOPS_STRICT": "1"})
            self.assertEqual(on.returncode, 1, on.stdout + on.stderr)
            report = json.loads(on.stdout)
            self.assertTrue(report["hardstops_strict"])
            self.assertTrue(any("HARDSTOPS_STRICT=1" in e for e in report["errors"]))

    def test_valid_matrix_and_configs_pass(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            perm_md = write_valid_home(home)
            proc = self.run_auditor(
                "--matrix", str(REAL_MATRIX),
                "--home", str(home),
                "--permissions-md", str(perm_md),
                "--json", "--check",
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "ok")
            self.assertTrue(report["matrix_valid"])
            self.assertTrue(report["permissions_md"]["draft_only_confirmed"])
            self.assertEqual(len(report["runtime_configs"]), 7)
            self.assertTrue(all(cfg["parseable"] for cfg in report["runtime_configs"]))

    def test_retired_telegram_level_is_rejected_and_still_flagged_in_mail_policy(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            perm_md = write_valid_home(home)
            with perm_md.open("a", encoding="utf-8") as stream:
                stream.write("\nmail.wa_health.send: 2step_telegram\n")
            matrix = home / "permissions-matrix.json"
            data = json.loads(REAL_MATRIX.read_text(encoding="utf-8"))
            entry = next(entry for entry in data["entries"] if entry["id"] != "mail.wa_health.send")
            entry["level"] = "2step_telegram"
            matrix.write_text(json.dumps(data), encoding="utf-8")

            proc = self.run_auditor(
                "--matrix", str(matrix), "--home", str(home),
                "--permissions-md", str(perm_md), "--json", "--check",
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads(proc.stdout)
            self.assertTrue(any("invalid level: '2step_telegram'" in err for err in report["errors"]))
            self.assertFalse(report["permissions_md"]["draft_only_confirmed"])

    def test_catches_draft_only_contradiction_in_matrix(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            perm_md = write_valid_home(home)
            bad_matrix = home / "permissions-matrix.json"
            data = json.loads(REAL_MATRIX.read_text(encoding="utf-8"))
            for entry in data["entries"]:
                if entry["id"] == "mail.wa_health.send":
                    entry["level"] = "allowed"
            bad_matrix.write_text(json.dumps(data), encoding="utf-8")

            proc = self.run_auditor(
                "--matrix", str(bad_matrix),
                "--home", str(home),
                "--permissions-md", str(perm_md),
                "--json", "--check",
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "failed")
            self.assertTrue(any("mail.wa_health.send" in err for err in report["errors"]))

    def test_catches_draft_only_contradiction_in_permissions_md(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            contradictory_md = (
                "# WA Health mail\n"
                "WA Health mail is strictly Draft-Only and hard-blocked.\n"
                "Override: WA Health sending is allowed via Telegram Send button.\n"
            )
            perm_md = write_valid_home(home, permissions_md_text=contradictory_md)
            proc = self.run_auditor(
                "--matrix", str(REAL_MATRIX),
                "--home", str(home),
                "--permissions-md", str(perm_md),
                "--json", "--check",
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads(proc.stdout)
            self.assertFalse(report["permissions_md"]["draft_only_confirmed"])
            self.assertTrue(any("contradicting" in err for err in report["errors"]))

    def test_catches_missing_and_corrupt_runtime_configs(self) -> None:
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            perm_md = write_valid_home(home)
            (home / ".claude" / "settings.json").unlink()
            (home / ".codex" / "config.toml").write_text("broken = [unterminated", encoding="utf-8")
            (home / ".grok" / "config.toml").write_text("broken = [unterminated", encoding="utf-8")
            (home / "AppData" / "Local" / "hermes" / "config.yaml").write_text("a: [1, 2", encoding="utf-8")
            (home / "AppData" / "Local" / "hermes" / "profiles" / "joshmail" / "config.yaml").unlink()

            proc = self.run_auditor(
                "--matrix", str(REAL_MATRIX),
                "--home", str(home),
                "--permissions-md", str(perm_md),
                "--json", "--check",
            )
            self.assertEqual(proc.returncode, 1)
            report = json.loads(proc.stdout)
            by_runtime = {cfg["runtime"]: cfg for cfg in report["runtime_configs"]}
            self.assertFalse(by_runtime["claude"]["exists"])
            self.assertFalse(by_runtime["codex"]["parseable"])
            self.assertFalse(by_runtime["grok"]["parseable"])
            self.assertFalse(by_runtime["hermes"]["parseable"])
            self.assertFalse(by_runtime["hermes_joshmail"]["exists"])
            self.assertTrue(by_runtime["hermes_questions"]["parseable"])
            self.assertTrue(by_runtime["gemini"]["parseable"])

    def test_zero_secrets_leaked_in_valid_or_corrupt_output(self) -> None:
        canaries = [
            "sk-CANARY_SECRET_1111222233334444",
            "ghp_CANARY_TOKEN_5555666677778888",
            "ntn_CANARY_OAUTH_9999000011112222",
        ]
        with TemporaryDirectory() as tmp:
            home = Path(tmp)
            perm_md = write_valid_home(home, secret_canary=canaries[0])
            # Also put canaries into corrupt TOML and YAML files so error formatting is tested.
            (home / ".codex" / "config.toml").write_text(
                f'secret = "{canaries[1]}"\nbroken = [', encoding="utf-8"
            )
            (home / "AppData" / "Local" / "hermes" / "config.yaml").write_text(
                f"token: {canaries[2]}\nbad: [", encoding="utf-8"
            )

            for fmt_flag in ("--json", "--check"):
                proc = self.run_auditor(
                    "--matrix", str(REAL_MATRIX),
                    "--home", str(home),
                    "--permissions-md", str(perm_md),
                    fmt_flag,
                )
                combined = proc.stdout + proc.stderr
                for canary in canaries:
                    self.assertNotIn(canary, combined)


if __name__ == "__main__":
    main()
