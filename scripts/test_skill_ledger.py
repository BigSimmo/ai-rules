#!/usr/bin/env python3
"""Tests for scripts/skill_ledger.py. Synthetic data only, in temporary folders."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
import skill_ledger as L  # noqa: E402

FAKE_KEY = "sk-" + "A1b2C3d4E5f6G7h8J9k0"  # built at runtime so this file itself is not a match
TODAY = dt.date(2026, 12, 14)


def skill(name: str, extra_fm: str = "", body: str = "Body.\n", desc: str = "Does a thing.") -> str:
    return f"---\nname: {name}\ndescription: {desc}\n{extra_fm}---\n\n# {name}\n\n{body}"


class Repo:
    def __init__(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="skill-ledger-test-"))
        for f in ("sensitive-patterns.json", "patient_filter.py"):
            shutil.copy(REPO / f, self.tmp / f)
        (self.tmp / "skills").mkdir()
        self.contract: list[dict] = []
        self.write_contract()

    def add(self, rel: str, text: str) -> Path:
        p = self.tmp / "skills" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    def sync(self, name: str, source: str, targets: list[str]) -> None:
        self.contract.append({"name": name, "source": source, "targets": targets})
        self.write_contract()

    def write_contract(self) -> None:
        (self.tmp / "skills-contract.json").write_text(json.dumps({"version": 1, "skills": self.contract}))

    def check(self):
        return L.check(self.tmp, today=TODAY)

    def close(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)


class LedgerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.r = Repo()

    def tearDown(self) -> None:
        self.r.close()

    def test_ledger_fields_and_agents_from_contract(self):
        self.r.add("alpha/SKILL.md", skill("alpha", 'metadata:\n  owner: codex\n  version: "1.2.0"\n'
                                           '  last-verified: "2026-12-01 claude-code: ran it"\n'
                                           '  agents-extra: claude-ai\n'))
        self.r.sync("alpha", "skills/alpha/SKILL.md", [".claude/skills/alpha/SKILL.md", ".agents/skills/alpha/SKILL.md",
                                                       "hermes-cloud-mirror/skills/alpha/SKILL.md"])
        row = L.build_ledger(self.r.tmp)[0]
        self.assertEqual(row["owner"], "codex")
        self.assertEqual(row["version"], "1.2.0")
        self.assertEqual(row["agents_synced"], ["claude-code", "codex", "copilot", "gemini-cli", "hermes-cloud"])
        self.assertEqual(row["agents_extra"], ["claude-ai"])
        errors, warnings = self.r.check()
        self.assertEqual(errors, [])
        self.assertEqual(warnings, [])

    def test_hermes_tree_defaults_and_candidates_ignored(self):
        self.r.add("hermes/ops/beta/SKILL.md", skill("beta", "version: 2.0.0\n"))
        self.r.add("_candidates/hermes-local/gamma/SKILL.md", skill("gamma"))
        rows = L.build_ledger(self.r.tmp)
        self.assertEqual([r["name"] for r in rows], ["beta"])
        self.assertEqual(rows[0]["owner"], "hermes-local")
        self.assertEqual(rows[0]["agents_extra"], ["hermes-local"])
        self.assertEqual(rows[0]["version"], "2.0.0")

    def test_local_candidates_are_ignored_and_refused_if_tracked_or_delivered(self):
        candidate = self.r.add("_candidates/codex/demo/SKILL.md", skill("demo"))

        def git(*args):
            return subprocess.run(["git", *args], cwd=self.r.tmp, capture_output=True, check=True)

        git("init", "--quiet")
        shutil.copy(REPO / ".gitignore", self.r.tmp)
        rel = candidate.relative_to(self.r.tmp).as_posix()
        git("check-ignore", "--quiet", rel)
        self.assertEqual(self.r.check()[0], [])

        git("add", "--force", rel)
        self.r.sync("demo", rel, [".codex/skills/demo/SKILL.md"])
        errors, _ = self.r.check()
        self.assertEqual(errors, [
            "Local skill candidates must not be tracked by Git",
            "skills-contract.json: sources must be canonical files inside the repository",
        ])

    def test_legacy_candidate_paths_still_receive_repository_screening(self):
        self.r.add("_candidates/codex/demo/SKILL.md", skill("demo", body=f"Example {FAKE_KEY}"))
        self.assertTrue(any(error.startswith("SCREEN skills/_candidates/") for error in self.r.check()[0]))

    def test_invalid_yaml_and_bad_fields_are_errors(self):
        self.r.add("a/SKILL.md", "---\nname: a\ndescription: Brief: answer first: bad\n---\n")
        self.r.add("b/SKILL.md", skill("B_bad"))
        self.r.add("c/SKILL.md", skill("c", 'metadata:\n  agents-extra: "nobody"\n  version: banana\n'
                                       '  last-verified: "yesterday"\n'))
        errors, _ = self.r.check()
        text = "\n".join(errors)
        self.assertIn("not valid YAML", text)
        self.assertIn("not a valid Agent Skills name", text)
        self.assertIn("unknown agent 'nobody'", text)
        self.assertIn("not a version", text)
        self.assertIn("last-verified must start", text)

    def test_stale_and_future_verification(self):
        self.r.add("old/SKILL.md", skill("old", 'metadata:\n  last-verified: "2026-01-01 josh: read it"\n'))
        self.r.add("new/SKILL.md", skill("new", 'metadata:\n  last-verified: "2027-01-01 josh: read it"\n'))
        errors, warnings = self.r.check()
        self.assertTrue(any("in the future" in e for e in errors))
        self.assertTrue(any("days ago" in w for w in warnings))

    def test_upload_agents_need_spec_only_keys_and_no_reserved_names(self):
        self.r.add("claude-helper/SKILL.md", skill("claude-helper", 'version: 1.0.0\nmetadata:\n  agents-extra: "claude-ai"\n'))
        errors, _ = self.r.check()
        text = "\n".join(errors)
        self.assertIn("non-spec keys ['version']", text)
        self.assertIn("reject names containing", text)

    def test_folder_name_mismatch_and_clash_warn(self):
        self.r.add("one/SKILL.md", skill("one"))
        self.r.add("two/SKILL.md", skill("two"))
        self.r.sync("one", "skills/one/SKILL.md", [".agents/skills/shared/SKILL.md"])
        self.r.sync("two", "skills/two/SKILL.md", [".codex/skills/shared/SKILL.md"])
        _, warnings = self.r.check()
        text = "\n".join(warnings)
        self.assertIn("installed in folder 'shared' but named 'one'", text)
        self.assertIn("possible clash: codex may load skill folder 'shared'", text)

    def test_missing_contract_source_is_error(self):
        self.r.sync("ghost", "skills/ghost/SKILL.md", [".claude/skills/ghost/SKILL.md"])
        errors, _ = self.r.check()
        self.assertTrue(any("does not exist" in e for e in errors))

    def test_screening_blocks_secret_and_patient_text_without_echoing_it(self):
        self.r.add("leaky/SKILL.md", skill("leaky", body=f"Use key {FAKE_KEY}\n"))
        self.r.add("ward/SKILL.md", skill("ward", body="Patient Jane Citizen UMRN 1234567 needs review.\n"))
        errors, _ = self.r.check()
        text = "\n".join(errors)
        self.assertIn("SCREEN skills/leaky/SKILL.md: secret:openai_or_anthropic_key", text)
        self.assertIn("SCREEN skills/ward/SKILL.md: patient:", text)
        self.assertNotIn(FAKE_KEY, text)
        self.assertNotIn("1234567", text)

    def test_allow_list_is_bound_to_exact_hash(self):
        p = self.r.add("doc/SKILL.md", skill("doc", body=f"Example {FAKE_KEY}\n"))
        entry = {"path": "skills/doc/SKILL.md", "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
                 "findings": ["secret~openai_or_anthropic_key", "patient~secret"], "reason": "test example"}
        (self.r.tmp / "skills" / "screen-allow.json").write_text(json.dumps({"allow": [entry]}))
        errors, _ = self.r.check()
        self.assertEqual([e for e in errors if e.startswith("SCREEN")], [])
        p.write_text(p.read_text() + "edited\n")
        errors, _ = self.r.check()
        self.assertTrue(any(e.startswith("SCREEN skills/doc/SKILL.md") for e in errors))

    def test_non_text_suffixes_are_screened_too(self):
        self.r.add("keys/SKILL.md", skill("keys"))
        self.r.add("keys/assets/creds.pem", "-----BEGIN PRIVATE KEY-----\nabc\n")
        errors, _ = self.r.check()
        self.assertTrue(any(e.startswith("SCREEN skills/keys/assets/creds.pem: secret:private_key_block") for e in errors))

    def test_allow_entry_without_reason_is_refused(self):
        (self.r.tmp / "skills" / "screen-allow.json").write_text(json.dumps(
            {"allow": [{"path": "x", "sha256": "0", "findings": []}]}))
        with self.assertRaises(ValueError):
            self.r.check()


class HarvestTests(unittest.TestCase):
    def setUp(self) -> None:
        self.r = Repo()
        self.r.add("known/SKILL.md", skill("known"))
        self.agent = Path(tempfile.mkdtemp(prefix="agent-skills-")).resolve()
        self.local = tempfile.TemporaryDirectory(prefix="skill-staging-")
        self.candidates = Path(self.local.name).resolve() / "candidates"

    def tearDown(self) -> None:
        self.r.close()
        shutil.rmtree(self.agent, ignore_errors=True)
        self.local.cleanup()

    def put(self, rel: str, text: str) -> None:
        p = self.agent / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def test_new_changed_same_and_held_back(self):
        self.put("known/SKILL.md", skill("known"))                        # same
        self.put("cat/known2/SKILL.md", skill("known", body="Better.\n"))  # changed
        self.put("fresh/SKILL.md", skill("fresh"))                        # new
        self.put("fresh/notes.md", "helper notes\n")
        self.put("leak/SKILL.md", skill("leak", body=f"token {FAKE_KEY}\n"))  # held back
        self.put(".hidden/SKILL.md", skill("hidden"))                     # ignored
        rep = L.harvest("hermes-local", self.agent, None, apply=False, root=self.r.tmp,
                        candidate_root=self.candidates)
        self.assertEqual(rep["same"], 1)
        self.assertEqual([e["name"] for e in rep["changed"]], ["known"])
        self.assertEqual([e["name"] for e in rep["new"]], ["fresh"])
        self.assertEqual([e["name"] for e in rep["held_back"]], ["leak"])
        self.assertNotIn(FAKE_KEY, json.dumps(rep))
        self.assertEqual(rep["staged"], [])
        self.assertFalse(self.candidates.exists())

    def test_apply_stages_only_screened_copies(self):
        self.put("fresh/SKILL.md", skill("fresh"))
        self.put("leak/SKILL.md", skill("leak", body=f"token {FAKE_KEY}\n"))
        rep = L.harvest("openclaw-cloud", self.agent, None, apply=True, root=self.r.tmp, candidate_root=self.candidates)
        dest = self.candidates / "openclaw-cloud"
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ["fresh"])
        meta = json.loads((dest / "fresh" / "HARVEST.json").read_text())
        self.assertEqual(meta["kind"], "new")
        self.assertEqual(rep["staged"], [str(dest / "fresh")])
        # Staged candidates never enter the ledger or the delivered set.
        self.assertEqual([r["name"] for r in L.build_ledger(self.r.tmp)], ["known"])

    def test_changed_supporting_file_counts_as_changed(self):
        self.r.add("known/scripts/helper.py", "print('v1')\n")
        self.put("known/SKILL.md", skill("known"))
        self.put("known/scripts/helper.py", "print('v2')\n")
        self.put("known2/SKILL.md", skill("known"))  # same SKILL.md, fewer files: still the same
        rep = L.harvest("codex", self.agent, None, apply=False, root=self.r.tmp)
        self.assertEqual([e["name"] for e in rep["changed"]], ["known"])
        self.assertEqual(rep["same"], 1)

    def test_apply_does_not_follow_symlinks(self):
        outside = Path(tempfile.mkdtemp(prefix="outside-"))
        try:
            (outside / "private.txt").write_text("not for the repo\n")
            self.put("linky/SKILL.md", skill("linky"))
            (self.agent / "linky" / "escape").symlink_to(outside, target_is_directory=True)
            (self.agent / "linky" / "file-link.txt").symlink_to(outside / "private.txt")
            L.harvest("hermes-local", self.agent, None, apply=True, root=self.r.tmp, candidate_root=self.candidates)
            dest = self.candidates / "hermes-local" / "linky"
            self.assertEqual(sorted(p.name for p in dest.iterdir()), ["HARVEST.json", "SKILL.md"])
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_symlink_only_folder_is_skipped_and_held_back_removes_stale_copy(self):
        (self.agent / "onlylink").mkdir()
        (self.agent / "onlylink" / "SKILL.md").symlink_to(self.r.tmp / "skills" / "known" / "SKILL.md")
        self.put("leak/SKILL.md", skill("leak"))
        L.harvest("hermes-local", self.agent, None, apply=True, root=self.r.tmp, candidate_root=self.candidates)
        staged = self.candidates / "hermes-local" / "leak"
        self.assertTrue(staged.is_dir())
        self.put("leak/SKILL.md", skill("leak", body=f"token {FAKE_KEY}\n"))
        rep = L.harvest("hermes-local", self.agent, None, apply=True, root=self.r.tmp, candidate_root=self.candidates)
        self.assertEqual([e["name"] for e in rep["held_back"]], ["leak"])
        self.assertFalse(staged.exists())
        self.assertFalse(any(e["name"] == "known" for e in rep["new"] + rep["changed"]))

    def test_default_location_uses_per_user_application_data(self):
        self.put("fresh/SKILL.md", skill("fresh"))
        data_dir = Path(self.local.name).resolve()
        env_var = "LOCALAPPDATA" if os.name == "nt" else "XDG_DATA_HOME"
        with mock.patch.dict(os.environ, {env_var: str(data_dir)}):
            report = L.harvest("codex", self.agent, None, True, self.r.tmp)
        candidate = data_dir / "skill-ledger" / "candidates" / "codex" / "fresh"
        self.assertEqual(report["staged"], [str(candidate)])
        self.assertTrue((candidate / "SKILL.md").is_file())

    def test_rejects_repository_staging_unsafe_names_and_linked_destination(self):
        self.put("fresh/SKILL.md", skill("fresh"))
        self.put("reserved/SKILL.md", skill("nul"))
        legacy = self.r.add("_candidates/codex/old/SKILL.md", skill("old"))
        with self.assertRaisesRegex(ValueError, "outside version control"):
            L.harvest("codex", self.agent, None, True, self.r.tmp,
                      candidate_root=self.r.tmp / "other")
        report = L.harvest("codex", self.agent, None, True, self.r.tmp,
                           candidate_root=self.candidates)
        self.assertEqual([e["why"] for e in report["skipped"]], ["invalid name"])
        self.assertTrue(legacy.is_file())
        self.r.sync("fresh", report["staged"][0] + "/SKILL.md", [".codex/skills/fresh/SKILL.md"])
        self.assertIn("skills-contract.json: sources must be canonical files inside the repository",
                      self.r.check()[0])

        outside = self.candidates.parent / "untouched"
        outside.mkdir()
        link = self.candidates / "hermes-local"
        link.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "source folder must not use a link"):
            L.harvest("codex", link, None, False, self.r.tmp)
        with self.assertRaisesRegex(ValueError, "must not use links"):
            L.harvest("hermes-local", self.agent, None, True, self.r.tmp,
                      candidate_root=self.candidates)
        self.assertEqual(list(outside.iterdir()), [])

    def test_since_filter_and_unknown_agent(self):
        self.put("fresh/SKILL.md", skill("fresh"))
        rep = L.harvest("codex", self.agent, dt.date.today() + dt.timedelta(days=1), apply=False, root=self.r.tmp)
        self.assertEqual(rep["new"], [])
        with self.assertRaises(ValueError):
            L.harvest("not-an-agent", self.agent, None, apply=False, root=self.r.tmp)


class StampAndScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.r = Repo()

    def tearDown(self) -> None:
        self.r.close()

    def test_stamp_sets_fields_and_bumps(self):
        p = self.r.add("a/SKILL.md", skill("a", 'metadata:\n  owner: ai-rules\n  version: "1.2.3"\n  hermes:\n    tags: [x]\n'))
        L.stamp("a", "claude-code: ran it", "minor", None, root=self.r.tmp, today=TODAY)
        row = L.build_ledger(self.r.tmp)[0]
        self.assertEqual(row["version"], "1.3.0")
        self.assertEqual(row["last_verified"], "2026-12-14 claude-code: ran it")
        L.stamp("a", "codex: re-ran", "patch", "josh", root=self.r.tmp, today=TODAY)
        row = L.build_ledger(self.r.tmp)[0]
        self.assertEqual((row["version"], row["owner"], row["last_verified"]), ("1.3.1", "josh", "2026-12-14 codex: re-ran"))
        fm, err = L.read_frontmatter(p.read_text())
        self.assertIsNone(err)
        self.assertEqual(fm["metadata"]["hermes"], {"tags": ["x"]})
        self.assertEqual(self.r.check()[0], [])

    def test_stamp_adds_metadata_block_and_needs_unique_target(self):
        self.r.add("b/SKILL.md", skill("b"))
        L.stamp("skills/b/SKILL.md", "josh: read it", "patch", None, root=self.r.tmp, today=TODAY)
        self.assertEqual(L.build_ledger(self.r.tmp)[0]["version"], "0.0.1")
        self.r.add("c/SKILL.md", skill("b"))
        with self.assertRaises(ValueError):
            L.stamp("b", "josh: x", None, None, root=self.r.tmp)
        with self.assertRaises(ValueError):
            L.stamp("skills/c/SKILL.md", "no colon here", None, None, root=self.r.tmp)

    def test_scan_counts_recent_agent_skills(self):
        home = Path(tempfile.mkdtemp(prefix="home-"))
        try:
            d = home / "AppData/Local/hermes/skills/mine"
            d.mkdir(parents=True)
            (d / "SKILL.md").write_text(skill("mine"))
            leak = home / ".claude/skills/leak"
            leak.mkdir(parents=True)
            (leak / "SKILL.md").write_text(skill("leak", body=f"{FAKE_KEY}\n"))
            t = L.scan(home, 7, root=self.r.tmp)
            self.assertEqual((t["new"], t["changed"], t["held_back"]), (1, 0, 1))
            self.assertEqual(t["by_agent"]["hermes-local"]["new"], ["mine"])
            self.assertIn(".grok/skills", t["missing_dirs"])
            self.assertNotIn(FAKE_KEY, json.dumps(t))
        finally:
            shutil.rmtree(home, ignore_errors=True)


class PackageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.r = Repo()
        self.out = Path(tempfile.mkdtemp(prefix="skill-zip-"))

    def tearDown(self) -> None:
        self.r.close()
        shutil.rmtree(self.out, ignore_errors=True)

    def test_zip_has_folder_root(self):
        self.r.add("tidy/SKILL.md", skill("tidy", 'metadata:\n  owner: josh\n'))
        self.r.add("tidy/references/a.md", "ref\n")
        self.r.add("tidy/.git/config", "hidden\n")
        z = L.package("tidy", self.out, root=self.r.tmp)
        with zipfile.ZipFile(z) as zf:
            self.assertEqual(sorted(zf.namelist()), ["tidy/SKILL.md", "tidy/references/a.md"])

    def test_refuses_non_spec_keys_and_screen_hits(self):
        self.r.add("hermesy/SKILL.md", skill("hermesy", "version: 1.0.0\n"))
        with self.assertRaises(ValueError):
            L.package("hermesy", self.out, root=self.r.tmp)
        self.r.add("leaky/SKILL.md", skill("leaky", body=f"{FAKE_KEY}\n"))
        with self.assertRaises(ValueError):
            L.package("leaky", self.out, root=self.r.tmp)
        self.r.add("broken/SKILL.md", "---\nname: broken\ndescription: Bad: yaml: here\n---\n")
        with self.assertRaises(ValueError):
            L.package("broken", self.out, root=self.r.tmp)
        self.r.add("other-folder/SKILL.md", skill("renamed"))
        with self.assertRaises(ValueError):
            L.package("renamed", self.out, root=self.r.tmp)
        self.r.add("claude-tips/SKILL.md", skill("claude-tips"))
        with self.assertRaises(ValueError):
            L.package("claude-tips", self.out, root=self.r.tmp)


class RealRepoTest(unittest.TestCase):
    def test_hermes_delegation_links(self):
        ops = REPO / "skills/hermes/josh-ops"
        target = (ops / "delegation/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("name: delegation", target.splitlines())
        for name in ("caring-preset", "evidence-on-request", "openclaw-control",
                     "overnight-queue", "psychsift-preset", "review-preset"):
            with self.subTest(name=name):
                guide = (ops / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertNotIn("smart-agent-delegation", guide)
                header = guide.split("---", 2)[1]
                links = re.search(r"(?m)^\s*related_skills:\s*\[([^\]]*)\]", header)
                self.assertIsNotNone(links, name)
                self.assertIn("delegation", [item.strip() for item in links.group(1).split(",")])

    def test_repository_ledger_has_no_errors(self):
        errors, _ = L.check(REPO)
        self.assertEqual(errors, [])


class GenerateSkillsIndexTests(unittest.TestCase):
    def test_fails_fast_when_pyyaml_missing_without_writing(self):
        import importlib.util
        import io

        spec = importlib.util.spec_from_file_location(
            "generate_skills_index_under_test", HERE / "generate-skills-index.py"
        )
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        fake_rows = [{"source": "skills/demo/SKILL.md", "frontmatter_error": "PyYAML missing"}]
        with tempfile.TemporaryDirectory(prefix="skills-index-pyyaml-") as td:
            sentinel = Path(td) / "INDEX.md"
            sentinel.write_text("ORIGINAL\n", encoding="utf-8")
            with mock.patch.object(L, "build_ledger", return_value=fake_rows), \
                 mock.patch.object(mod, "INDEX_PATH", sentinel):
                for argv in (["--check"], []):
                    stderr = io.StringIO()
                    with mock.patch.object(sys, "stderr", stderr):
                        rc = mod.main(argv)
                    self.assertEqual(rc, 1)
                    self.assertIn("PyYAML missing", stderr.getvalue())
                    self.assertNotIn("DRIFT:", stderr.getvalue())
                    self.assertEqual(sentinel.read_text(encoding="utf-8"), "ORIGINAL\n")


if __name__ == "__main__":
    unittest.main()
