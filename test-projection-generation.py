"""Offline regression for projection diagnostics in check-rules-freshness.py."""
import ast
from pathlib import Path
import tempfile
import unittest


from sync_delivery import DERIVED_COPIES, DERIVED_RULES, compose_core_section, compose_cursor_user_rules


SOURCE = Path(__file__).with_name("check-rules-freshness.py")
HELPERS = {"normal", "between", "generation_checks"}
tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in HELPERS]
namespace = {
    "DERIVED_RULES": DERIVED_RULES,
    "DERIVED_COPIES": DERIVED_COPIES,
    "compose_core_section": compose_core_section,
    "compose_cursor_user_rules": compose_cursor_user_rules,
}
exec(compile(ast.Module(body=functions, type_ignores=[]), str(SOURCE), "exec"), namespace)
generation_checks = namespace["generation_checks"]

SECTIONS = {
    **DERIVED_RULES,
    "public": "public/shared-working-rules.md",
    "cloud": "public/shared-context-and-memory.md",
}
OUTPUT_PUBLIC = SECTIONS["public"]
OUTPUT_CLOUD = SECTIONS["cloud"]
GENERATOR = "generate-public-rules.py"


class ProjectionChecks(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(dir=SOURCE.parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        master = []
        for section, filename in SECTIONS.items():
            body = f"synthetic {section}\n"
            master.extend((
                f"<!-- BEGIN:global-rules-{section} -->\n",
                body,
                f"<!-- END:global-rules-{section} -->\n",
            ))
            self.write(filename, body)
        master.extend((
            "<!-- BEGIN:global-rules-cursor -->\n",
            "Never use Cursor cloud agents.\n",
            "<!-- END:global-rules-cursor -->\n",
        ))
        self.write("global-rules.md", "".join(master))
        for dest, src in DERIVED_COPIES.items():
            core = (self.root / src).read_bytes()
            text = compose_cursor_user_rules(core, (self.root / "global-rules.md").read_bytes()).decode("utf-8") if dest == "cursor-user-rules.txt" else core.decode("utf-8")
            self.write(dest, text)
        self.write(GENERATOR, "def run(root, check=False):\n    assert check\n    return 0\n")

    def write(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))

    def failed(self):
        return {
            Path(row["path"]).relative_to(self.root).as_posix()
            for row in generation_checks(
                self.root, (self.root / "global-rules.md").read_bytes(), Path.read_bytes
            )
            if not row["matches_source_section"]
        }

    def test_clean_projection(self):
        self.assertEqual(self.failed(), set())

    def test_public_mismatch_does_not_flag_matching_cloud(self):
        self.write(OUTPUT_PUBLIC, "outdated synthetic public content\n")
        self.write(
            GENERATOR,
            "def run(root, check=False):\n    raise ValueError('public projection differs')\n",
        )
        self.assertEqual(self.failed(), {OUTPUT_PUBLIC, GENERATOR})

    def test_actual_cloud_mismatch_remains_critical(self):
        self.write(OUTPUT_CLOUD, "outdated synthetic cloud content\n")
        self.assertEqual(self.failed(), {OUTPUT_CLOUD})

    def test_generator_load_failure_remains_critical(self):
        self.write(GENERATOR, "raise OSError('synthetic generator load failure')\n")
        with self.assertRaisesRegex(OSError, "synthetic generator load failure"):
            self.failed()

    def test_generator_nonzero_return_remains_critical(self):
        self.write(GENERATOR, "def run(root, check=False):\n    return 1\n")
        self.assertEqual(self.failed(), {GENERATOR})

    def test_derived_copy_mismatch_is_flagged(self):
        self.write("cursor-user-rules.txt", "stale cursor copy\n")
        self.write("core-facts.md", "hand-edited facts\n")
        self.assertEqual(self.failed(), {"cursor-user-rules.txt", "core-facts.md"})

    def test_live_public_projection_is_short_pointer_to_core(self):
        from repository_rule_targets import validate_pointer

        repo_root = SOURCE.parent
        master = (repo_root / "global-rules.md").read_bytes()
        public_bytes = (repo_root / OUTPUT_PUBLIC).read_bytes()
        wanted, _ = namespace["between"](
            master, b"<!-- BEGIN:global-rules-public -->", b"<!-- END:global-rules-public -->"
        )
        self.assertEqual(namespace["normal"](public_bytes), namespace["normal"](wanted))
        validate_pointer(public_bytes)


if __name__ == "__main__":
    unittest.main()
