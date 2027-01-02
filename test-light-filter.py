"""The lighter patient filter, made-up details only. Same cases as test-light-filter.mjs."""
import json
import unittest
from pathlib import Path

import light_filter as light

CASES = json.loads((Path(__file__).parent / "fixtures" / "light-cases.json").read_text(encoding="utf-8"))


class LightFilter(unittest.TestCase):
    def test_hides_the_three_kinds_and_keeps_the_rest(self):
        for text, gone, kept in CASES["hide"]:
            out = light.light_text(text)
            self.assertFalse([g for g in gone if g in out], (text, out))
            self.assertFalse([k for k in kept if k not in out], (text, out))
            self.assertEqual(light.light_text(out), out)

    def test_ordinary_text_passes_unchanged(self):
        for text in CASES["pass"]:
            self.assertEqual(light.light_text(text), text)

    def test_every_dose_stays_whole_after_a_patient_number(self):
        for place in CASES["doses"]["places"]:
            before, after = place.split("{d}")
            for amount in CASES["doses"]["amounts"]:
                for unit in CASES["doses"]["units"]:
                    dose = f"{amount} {unit} IV{after}"
                    self.assertTrue(light.light_text(before + dose).endswith(dose), before + dose)

    def test_fields_and_tables(self):
        for value, want in CASES["objects"]:
            self.assertEqual(light.light_filter(value)[0], want)


if __name__ == "__main__":
    unittest.main()
