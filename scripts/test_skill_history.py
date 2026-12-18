"""Local-only regression tests using disposable synthetic commits."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import sync_delivery as delivery
from scripts.skill_history import suggest


class History(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
             "-c", "commit.gpgsign=false", *args], cwd=self.repo
        ).decode().strip()

    def commit(self):
        self.contract.write_text(json.dumps(self.data))
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "core.autocrlf", "false")
        self.home = Path(tmp.name) / "home"
        self.row = dict(name="demo", source="skills/demo/SKILL.md",
                        targets=[".example/skills/demo/SKILL.md"], known_previous_sha256=[])
        self.data = dict(version=1, skills=[self.row])
        self.contract = self.repo / "skills-contract.json"
        self.source = self.repo / self.row["source"]
        self.local = self.home / self.row["targets"][0]
        for path in (self.source, self.local):
            path.parent.mkdir(parents=True)
            path.write_bytes(b"first\r\n\r\n")
        self.previous = self.commit()
        self.source.write_bytes(b"second\n")

    def result(self):
        return suggest(self.repo, self.previous, ["demo"])

    def test_delivery(self):
        self.commit()
        plan = lambda: delivery.plan(self.repo, self.home, "skills")
        self.assertEqual(plan()[2][0][0], "CONFLICT")
        candidate, = self.result()["candidates"]
        self.assertEqual(candidate["previous_sha256"], delivery.sha(self.local.read_bytes()))
        self.assertEqual(candidate["current_sha256"], delivery.sha(self.source.read_bytes()))
        self.assertEqual(plan()[2][0][0], "CONFLICT")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.row["known_previous_sha256"].append(candidate["previous_sha256"])
        self.contract.write_text(json.dumps(self.data))
        _, items, notes = plan()
        self.assertEqual(notes[0][0], "deliver")
        self.assertEqual(items[0][2], b"second\r\n")
        self.assertEqual(self.local.read_bytes(), b"first\r\n\r\n")
        self.local.write_bytes(b"independent edit")
        self.assertEqual(plan()[2][0][0], "CONFLICT")

    def test_equivalent(self):
        self.source.write_bytes(b"first\n")
        self.commit()
        self.assertFalse(self.result()["candidates"])

    def test_known(self):
        self.row["known_previous_sha256"] = [delivery.sha(b"first")]
        self.commit()
        self.assertFalse(self.result()["candidates"])

    def test_cli_ignores_dirty_files(self):
        head = self.commit()
        self.source.write_bytes(b"dirty")
        self.contract.write_text("dirty")
        status = self.git("status", "--porcelain")
        cmd = [sys.executable, "-IB", str(ROOT / "scripts/skill_history.py")]
        out = subprocess.check_output(cmd + [self.previous, "demo"], cwd=self.repo)
        self.assertEqual(json.loads(out), self.result())
        self.assertEqual(json.loads(out)["head"], head)
        self.assertTrue(json.loads(out)["review_only"])
        self.assertNotRegex(out, b"first|second|dirty")
        bad = subprocess.run(cmd + [self.previous, "demo", "missing"], cwd=self.repo,
                             capture_output=True)
        self.assertNotEqual(bad.returncode, 0)
        self.assertEqual(bad.stdout, b"")
        self.assertNotRegex(bad.stderr, b"first|second|dirty")
        self.assertEqual(status, self.git("status", "--porcelain"))

    def test_pins(self):
        head = self.commit()
        self.git("checkout", "-qb", "topic", self.previous)
        (self.repo / "side").touch()
        side = self.commit()
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge", "topic")
        for pin in (side, self.previous, head[:7], "HEAD", self.git("rev-parse", "HEAD")):
            with self.assertRaises(ValueError):
                suggest(self.repo, pin, ["demo"])

    def test_feature_mismatch(self):
        manifest = self.repo / "features/demo/feature.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"skill": dict(self.row, targets=["another"])}))
        self.commit()
        with self.assertRaises(KeyError):
            self.result()

    def test_duplicate(self):
        self.data["skills"].append(self.row)
        self.commit()
        with self.assertRaises(ValueError):
            self.result()

    def test_changed_targets(self):
        self.row["targets"].append("extra")
        self.commit()
        with self.assertRaises(ValueError):
            self.result()

    def test_changed_source(self):
        self.row["source"] = "skills/moved/SKILL.md"
        self.commit()
        with self.assertRaises(ValueError):
            self.result()

    def test_empty(self):
        self.source.write_bytes(b" \n")
        self.commit()
        with self.assertRaises(ValueError):
            self.result()

    def test_link(self):
        self.source.unlink()
        self.source.symlink_to("missing")
        self.commit()
        with self.assertRaises(ValueError):
            self.result()


if __name__ == "__main__":
    unittest.main()
