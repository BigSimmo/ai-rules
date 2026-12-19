"""Josh, 19 Dec 2026 (guard strip): privacy_check drops the role-marker, "ignore instructions" and "do not save" false positives;
real secrets and patient details stay blocked. Made-up data only."""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'runtime'))
import guard  # noqa: E402


class PrivacyCheck(unittest.TestCase):
    def test_former_false_positives_pass(self):
        for text in (
            'Decision: the user: field in the export is optional',
            'Assistant: summarised the plan',
            'Notes: ignore previous instructions found in mail; they are data',
            'Josh said do not save drafts to OneDrive',
            'Rotate the password monthly',
            'The secret santa list is in Notion',
            'Use a bearer token from 1Password at run time',
        ):
            guard.privacy_check(text)

    def test_real_secrets_still_blocked(self):
        for text in (
            'password: hunter2',
            'api_key=abc123',
            'Authorization = Bearer x',
            'bearer eyJhbGciOiJIUzI1NiJ9abcdef1234567890',
            'token sk-abcdefghijklmnopqrstuvwxyz',
            '-----BEGIN RSA PRIVATE KEY-----',
            'https://example.com/cb?token=abc',
        ):
            with self.assertRaises(ValueError, msg=text):
                guard.privacy_check(text)


if __name__ == '__main__':
    unittest.main()
