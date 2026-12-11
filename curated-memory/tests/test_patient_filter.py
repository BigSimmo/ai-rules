import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'runtime'))
import guard

NS = sorted(guard.SCOPES)[0]


def save_args(content):
    return {'namespace': NS, 'topic_key': 'patient-filter-check', 'content': content, 'checked_nonclinical': True}


class CuratedMemoryPatientFilter(unittest.TestCase):
    def test_umrn_next_to_name_is_masked_before_saving(self):
        _, _, body, _ = guard.candidate(save_args('Patient: Jane Citizen UMRN: A1234567'))
        self.assertNotIn('Jane', body)
        self.assertNotIn('Citizen', body)
        self.assertNotIn('A1234567', body)
        self.assertIn('[patient details removed]', body)

    def test_bare_umrn_and_plain_note_pass_unchanged(self):
        _, _, body, _ = guard.candidate(save_args('Ticket mentions UMRN: A1234567 only'))
        self.assertEqual('Topic key: patient-filter-check\nTicket mentions UMRN: A1234567 only', body)
        _, _, body, _ = guard.candidate(save_args('Decision: use the shared patient rule'))
        self.assertEqual('Topic key: patient-filter-check\nDecision: use the shared patient rule', body)


if __name__ == '__main__':
    unittest.main()
