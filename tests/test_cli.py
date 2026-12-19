"""Smoke coverage for the module entry point."""

import subprocess
import sys
import unittest


class CommandLineTests(unittest.TestCase):
    def test_module_launches_and_prints_help(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "job_application_agent"],
            check=True,
            capture_output=True,
            text=True,
        )

        self.assertIn("usage: job-application-agent", result.stdout)
