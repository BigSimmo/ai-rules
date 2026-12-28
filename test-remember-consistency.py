#!/usr/bin/env python3
"""Every entry point uses the same Remember policy and shared host reference."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SOURCE = "skills/remember/SKILL.md"
VARIANTS = [SOURCE]
REMOVED = ["skills/remember-codex/SKILL.md", "skills/remember-hermes-openclaw/SKILL.md"]


class RememberConsistency(unittest.TestCase):
    def test_codex_upgrade_delivers_missing_invocation_policy(self):
        from sync_delivery import run
        contract = json.loads((ROOT / "skills-contract.json").read_text(encoding="utf-8"))
        policy = next(item for item in contract["skills"] if item["name"] == "remember-codex-openai-yaml")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "rules"
            home = Path(temp) / "home"
            target = home / policy["targets"][0]
            target.parent.parent.mkdir(parents=True)
            (target.parent.parent / "SKILL.md").write_text("Existing Remember skill\n", encoding="utf-8")
            source = root / policy["source"]
            source.parent.mkdir(parents=True)
            source.write_bytes((ROOT / policy["source"]).read_bytes())
            (root / "skills-contract.json").write_text(json.dumps({"version": 1, "skills": [policy]}), encoding="utf-8")
            self.assertEqual(run(root, home, "skills"), 0)
            self.assertIn(b"allow_implicit_invocation: false", target.read_bytes())
            # A customised existing policy must never be overwritten on upgrade.
            custom = b"policy:\n    allow_implicit_invocation: true\n# custom\n"
            target.write_bytes(custom)
            self.assertEqual(run(root, home, "skills"), 1)
            self.assertEqual(target.read_bytes(), custom)

    def test_exactly_one_remember_source(self):
        text = (ROOT / SOURCE).read_text(encoding="utf-8")
        self.assertIn("[hosts.md](references/hosts.md)", text)
        for gone in REMOVED:
            self.assertFalse((ROOT / gone).exists(), gone)
        found = sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "skills").glob("remember*/SKILL.md"))
        self.assertEqual(found, [SOURCE])
        entries = json.loads((ROOT / "skills-contract.json").read_text(encoding="utf-8"))["skills"]
        mains = [e for e in entries if e["name"] in ("remember", "remember-codex", "remember-openclaw")]
        self.assertEqual([e["name"] for e in mains], ["remember"])
        self.assertEqual(mains[0]["source"], SOURCE)
        for target in (".codex/skills/remember/SKILL.md", ".openclaw-windows-browser/skills/remember/SKILL.md"):
            self.assertIn(target, mains[0]["targets"])
        self.assertEqual(len(mains[0]["known_previous_sha256"]), len(set(mains[0]["known_previous_sha256"])))
        for e in entries:
            self.assertNotIn("remember-codex/", e["source"])
            self.assertNotIn("remember-hermes-openclaw", e["source"])
        self.assertTrue((ROOT / "skills/remember/agents/openai.yaml").is_file())

    def test_one_filter_exclusions_and_supersede_step(self):
        text = (ROOT / SOURCE).read_text(encoding="utf-8")
        self.assertIn("Josh's one filter, 19 Dec 2026", text)
        self.assertIn("bank and card numbers", text)
        self.assertIn("TFN, Medicare and passport numbers", text)
        self.assertIn("Non-patient clinical knowledge", text)
        self.assertIn("Supersede, don't duplicate", text)
        self.assertIn("`replaces: <short old wording>`", text)
        self.assertIn("list the replaced memory ID in the receipt", text)

    def test_receipt_requires_source_linked_extracted_evidence(self):
        text = (ROOT / VARIANTS[0]).read_text(encoding="utf-8")
        self.assertIn("`dreamingStatus: done` can yield zero extracted facts", text)
        self.assertIn("Match the new note's `documentId` and intended detail in `results[]`", text)
        self.assertIn("A hit only in `chunks[]` shows source text retrieval", text)
        self.assertIn("Without a link, attribution is unconfirmed", text)
        self.assertIn("leave attribution to the new note unconfirmed", text)
        self.assertIn("Credit the cited source only when its content confirms the fact", text)
        self.assertIn("Flag conflicting links without repeating the save", text)

    def test_document_read_distinguishes_extraction_from_search(self):
        for entry in VARIANTS:
            text = (ROOT / entry).read_text(encoding="utf-8")
            self.assertIn("GET /ns/{namespace}/document/{id}?include=memories", text)
            self.assertIn("instead for one read", text)
            self.assertIn("only with `isLatest=true` and `isForgotten=false`", text)
            self.assertIn("`memories=[]` means no linked facts returned", text)
            self.assertIn("A missing field leaves that check unconfirmed", text)
            self.assertIn("If the commissioned route already supports v5", text)
            self.assertIn("This check does not prove searchability", text)

    def test_read_limit_survives_handover(self):
        text = (ROOT / VARIANTS[0]).read_text(encoding="utf-8")
        self.assertIn("three same-source reads per save across tools, agents and later checks combined", text)
        self.assertIn("Carry the count through handovers", text)
        self.assertIn("report the unresolved stage without polling", text)
        self.assertNotIn("These are per-turn limits", text)
        self.assertNotIn("ten writes per turn", text.lower())
        self.assertIn("batches of up to ten writes", text)
        self.assertIn("Continue with the next batch in the same turn", text)
        self.assertIn("Explicit `/remember` has no count cap", text)

    def test_current_host_routes_and_verification(self):
        for entry in [*VARIANTS, "skills/archive/SKILL.md"]:
            text = (ROOT / entry).read_text(encoding="utf-8")
            self.assertIn("same Paperclip issue", text)
            self.assertNotIn("Crosswalk is Josh", text)
            if entry in VARIANTS:
                self.assertIn("replace the usual leading date header", text)
                self.assertIn("A pre-save duplicate check cannot verify a new note", text)
        hosts = (ROOT / "skills/remember/references/hosts.md").read_text(encoding="utf-8")
        for tool in ("supermemory-search", "supermemory-save", "supermemory-read-document"):
            self.assertIn(f"`{tool}`", hosts)

    def test_explicit_lookup_is_scoped_and_distinct_from_blind_recall(self):
        for entry in VARIANTS:
            text = (ROOT / entry).read_text(encoding="utf-8")
            self.assertIn("**Host notes** in [hosts.md](references/hosts.md)", text)
        hosts = (ROOT / "skills/remember/references/hosts.md").read_text(encoding="utf-8")
        self.assertIn("Skip `codex_continuity` in routine project recall", hosts)
        self.assertIn("same commissioned route for an authorised explicit lookup", hosts)
        self.assertIn("separately from blind recall", hosts)
        self.assertIn("Never broaden the search to another project", hosts)

    def test_host_contract_includes_both_references_for_all_variants(self):
        entries = json.loads((ROOT / "skills-contract.json").read_text(encoding="utf-8"))["skills"]
        for name, filename in (("remember-hosts", "hosts.md"),
                               ("remember-batch-export-runner", "batch-export-runner.md")):
            item = next(s for s in entries if s["name"] == name)
            self.assertTrue(item.get("install_if_missing"))
            entry = next(s for s in entries if s["source"] == SOURCE)
            self.assertTrue(entry["targets"])
            for target in entry["targets"]:
                expected = Path(target).parent / "references" / filename
                self.assertIn(expected.as_posix(), item["targets"])

    def test_delegated_candidates_and_uncertain_writes_do_not_trigger_saves(self):
        text = (ROOT / VARIANTS[0]).read_text(encoding="utf-8")
        batch = (ROOT / "skills/remember/references/batch-export-runner.md").read_text(encoding="utf-8")
        self.assertIn("delegated analysis do not trigger filing", text)
        self.assertIn("They never invoke Remember or write to filing destinations", batch)
        self.assertIn("If unresolved, report `Not confirmed` and do not resubmit", text)


class LayoutTest(unittest.TestCase):
    def setUp(self):
        from scripts import report_remember_layout as layout
        self.layout = layout
        self.entries = {e["name"]: e for e in json.loads(
            (ROOT / "skills-contract.json").read_text(encoding="utf-8"))["skills"]}

    def test_contract_has_backing_files(self):
        rows = self.layout.check(ROOT, self.entries)
        self.assertTrue(all(r["declared"] and r["installed"] == "unchecked" for r in rows))
        for r in rows:
            path = ROOT / self.entries[r["variant"]]["source"]
            self.assertEqual(r["source"], (path.parent / r["reference"]).is_file())
        for name in ("remember-hosts", "remember-batch-export-runner"):
            original = self.entries[name]
            for replacement in (dict(original, targets=[]), dict(original, source="absent.md")):
                changed = {**self.entries, name: replacement}
                self.assertTrue(any(not r["declared"] for r in self.layout.check(ROOT, changed)))

    def test_no_partial_contract_or_typo_can_pass(self):
        item = {"name": "example"}
        for data in ({"version": 2, "skills": [item]}, {"version": 1, "skills": [item, item]}):
            with self.assertRaises(ValueError):
                self.layout.contract_entries(data)
        text = "[host](reference/hosts.md) [batch](references/batch-export-runner.md)"
        with self.assertRaises(ValueError):
            self.layout.support_links(text)
        root = self.layout.relative("references/hosts.md")
        self.assertIn(root, self.layout.support_links(text + " [host](references/hosts.md)"))

    def test_installed_home_does_not_use_sibling_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            script = ROOT / "scripts/report_remember_layout.py"
            missing = Path(".codex/skills/remember/SKILL.md").parent / "references/hosts.md"
            for name in self.layout.VARIANTS + self.layout.SUPPORT:
                for target in self.entries[name]["targets"]:
                    path = home / target
                    path.parent.mkdir(parents=True, exist_ok=True)
                    if Path(target) != missing:
                        path.write_text("fixture", encoding="utf-8")
            for code in (1, 0):
                result = subprocess.run([sys.executable, "-B", str(script), "--installed-home", tmp],
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, code)
                rows = json.loads(result.stdout)
                gaps = [r for r in rows if r["installed"] == "missing"]
                self.assertEqual(len(gaps), code)
                if code:
                    self.assertEqual(gaps[0]["variant"], "remember")
                    (home / missing).write_text("fixture", encoding="utf-8")


    def test_installed_main_copy_still_recognised(self):
        import sys
        sys.path.insert(0, str(ROOT))
        import sync_delivery as d
        old = subprocess.run(['git', '-C', str(ROOT), 'show', 'f2d1e2d:skills/remember/SKILL.md'],
                             capture_output=True)
        if old.returncode:
            self.skipTest('base commit not available')
        entry = next(s for s in json.loads((ROOT / 'skills-contract.json').read_text('utf8'))['skills'] if s['name'] == 'remember')
        self.assertIn(d.sha(old.stdout), entry['known_previous_sha256'])


if __name__ == "__main__":
    unittest.main()
