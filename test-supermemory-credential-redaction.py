#!/usr/bin/env python3
"""Offline regression tests for credential-shaped assignment values."""
from pathlib import Path
import sys
from unittest import TestCase, main

sys.path.insert(0, str(Path(__file__).resolve().parent / "hooks-src"))
from supermemory_hook import handle_pre_tool, redact_secrets


class CredentialRedactionTests(TestCase):
    def test_password_shape_does_not_exempt_it(self):
        self.assertEqual(
            redact_secrets("password=synthetic_regression_fixture_value"),
            "password=[REDACTED:credential]",
        )

    def test_explicit_placeholder_still_works(self):
        self.assertEqual(
            redact_secrets("password=your_password_here"),
            "password=your_password_here",
        )

    def test_synthetic_credential_denied_before_memory_write(self):
        result = handle_pre_tool({
            "tool_name": "mcp__supermemory__add_memory",
            "tool_input": {"content": "password=synthetic_regression_fixture_value"},
        })
        self.assertEqual(result["decision"], "deny")


if __name__ == "__main__":
    main()
