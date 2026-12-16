import unittest

from managed_sections import plan


def section(name, body):
    return f"<!-- BEGIN:{name} (managed source) -->\n{body}<!-- END:{name} -->\n"


class ManagedSectionsTest(unittest.TestCase):
    def test_updates_released_body_preserving_markers_crlf_and_unmanaged_text(self):
        original = (
            "\ufeff<!-- BEGIN:rules (generated from C:/example/master.md) -->\r\n"
            "older\r\n"
            "<!-- END:rules -->\r\n"
            "Unmanaged λ\nwithout final newline"
        )
        expected = original.replace("older\r\n", "new\r\nbody\r\n")
        blocks = {"rules": ("new\nbody\n", ["old\n", "older"])}
        self.assertEqual(plan(original, blocks), (expected, {"rules": "updated"}))
        self.assertEqual(plan(expected, blocks), (expected, {"rules": "current"}))

    def test_preserves_local_edits_and_updates_other_sections(self):
        original = section("edit", "old\n\n") + section("clean", "old\n") + "suffix"
        blocks = {name: ("new", ["old"]) for name in ("edit", "clean", "absent")}
        expected = section("edit", "old\n\n") + section("clean", "new\n") + "suffix"
        self.assertEqual(
            plan(original, blocks), (expected, {"edit": "conflict", "clean": "updated", "absent": "missing"})
        )

    def test_ambiguous_markers_do_not_block_unrelated_section(self):
        ambiguous = (
            section("outer", section("inner", "old\n"))
            + section("duplicate", "old\n") * 2
            + "<!-- END:reversed -->\n<!-- BEGIN:reversed -->\n"
            + "<!-- BEGIN:unfinished -->\n"
        )
        original = ambiguous + section("clean", "old\n")
        blocks = {
            name: ("new", ["old"])
            for name in ("outer", "inner", "duplicate", "reversed", "unfinished", "clean")
        }
        expected = {name: "conflict" for name in blocks}
        expected["clean"] = "updated"
        self.assertEqual(plan(original, blocks), (ambiguous + section("clean", "new\n"), expected))

    def test_crossed_sections_and_nested_replacement_are_conflicts(self):
        crossed = "<!-- BEGIN:a -->\n<!-- BEGIN:b -->\n<!-- END:a -->\n<!-- END:b -->\n"
        text = crossed + section("clean", "old\n")
        blocks = {"a": ("new", [""]), "b": ("new", [""]), "clean": (section("a", "old\n"), ["old"])}
        self.assertEqual(plan(text, blocks), (text, {"a": "conflict", "b": "conflict", "clean": "conflict"}))

    def test_exact_published_inner_section_can_be_updated(self):
        old = "begin\n" + section("phone-login-links", "old link\n") + "end\n"
        new = "begin\n" + section("phone-login-links", "new link\n") + "end\n"
        name = "josh-rules-reference"
        blocks = {name: (new, [old])}
        original = section(name, old).replace("\n", "\r\n")
        expected = section(name, new).replace("\n", "\r\n")
        edited = original.replace("old link", "local link")
        self.assertEqual(plan(original, blocks), (expected, {name: "updated"}))
        self.assertEqual(plan(expected, blocks), (expected, {name: "current"}))
        self.assertEqual(plan(edited, blocks), (edited, {name: "conflict"}))

    def test_invalid_nested_markers_conflict_even_in_trusted_sources(self):
        malformed = (
            "<!-- BEGIN:a -->\n<!-- BEGIN:b -->\n<!-- END:a -->\n<!-- END:b -->\n",
            section("a", "first\n") + section("a", "second\n"),
            "<!-- BEGIN:a -->\n",
        )
        for body in malformed:
            with self.subTest(body=body):
                text = section("rules", body)
                self.assertEqual(plan(text, {"rules": ("safe", [body])}), (text, {"rules": "conflict"}))
                safe = section("rules", "safe\n")
                self.assertEqual(plan(safe, {"rules": (body, ["safe"])}), (safe, {"rules": "conflict"}))


if __name__ == "__main__":
    unittest.main()
