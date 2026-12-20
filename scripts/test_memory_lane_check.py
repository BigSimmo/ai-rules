"""Offline tests for scripts/memory_lane_check.py and the optional lane field in recall questions."""
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import memory_lane_check as c
import memory_recall_test as m

BODY = '[2026-12-20 | rules | example-topic] Synthetic fact.\n'


class LaneCheck(unittest.TestCase):
    def test_ok_each_lane(self):
        for lane in c.LANES:
            self.assertEqual(c.check_save(f'{BODY}lane:{lane}\nsource: PR #1'), [])

    def test_case_insensitive_key_and_spacing(self):
        self.assertEqual(c.check_save(f'{BODY}Lane : work\nSource: chat'), [])

    def test_missing_lane(self):
        self.assertTrue(any('missing lane' in p for p in c.check_save(f'{BODY}source: chat')))

    def test_two_lanes(self):
        self.assertTrue(any('exactly one lane' in p for p in c.check_save(f'{BODY}lane:work\nlane:system\nsource: chat')))

    def test_invalid_lane(self):
        self.assertTrue(any('invalid lane' in p for p in c.check_save(f'{BODY}lane:clinical\nsource: chat')))

    def test_uppercase_lane_value_rejected(self):
        self.assertTrue(any('lower case' in p for p in c.check_save(f'{BODY}lane:Work\nsource: chat')))

    def test_missing_and_empty_source(self):
        self.assertTrue(any('missing source' in p for p in c.check_save(f'{BODY}lane:work')))
        self.assertTrue(any('empty' in p for p in c.check_save(f'{BODY}lane:work\nsource:')))

    def test_two_sources(self):
        self.assertTrue(any('exactly one source' in p for p in c.check_save(f'{BODY}lane:work\nsource: a\nsource: b')))

    def test_lane_inside_sentence_not_a_lane(self):
        text = '[2026-12-20 | rules | t] Fact says lane:work in a sentence.\nsource: chat'
        self.assertTrue(any('missing lane' in p for p in c.check_save(text)))

    def test_crlf_input_validates(self):
        self.assertEqual(c.check_save(f'{BODY}lane:work\nsource: PR #1'.replace('\n', '\r\n')), [])

    def test_empty_and_oversize(self):
        self.assertEqual(c.check_save('  '), ['empty save text'])
        big = 'x' * 4100 + '\nlane:work\nsource: chat'
        self.assertTrue(any('4096' in p for p in c.check_save(big)))


class RecallQuestionLanes(unittest.TestCase):
    def test_shipped_questions_still_load_and_lanes_valid(self):
        qs = m.load_questions(m.DEFAULT_QUESTIONS)
        for q in qs:
            if 'lane' in q:
                self.assertIn(q['lane'], c.LANES)

    def test_invalid_lane_field_rejected(self):
        import tempfile
        q = {'id': 'a', 'question': 'Q?', 'current_markers': ['x'], 'stale_markers': [], 'source': 's', 'lane': 'bogus'}
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / 'q.json'
            f.write_text(json.dumps({'questions': [q]}))
            with self.assertRaises(ValueError):
                m.load_questions(f)
            q['lane'] = 'system'
            f.write_text(json.dumps({'questions': [q]}))
            self.assertEqual(len(m.load_questions(f)), 1)


if __name__ == '__main__':
    unittest.main()
