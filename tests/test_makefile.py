"""Verify Make's browser prerequisite graph without downloading a browser."""

import subprocess
import unittest


class MakefileTests(unittest.TestCase):
    def dry_run(self, *args):
        return subprocess.run(
            ["make", "-n", *args], check=True, capture_output=True, text=True,
        ).stdout

    def test_browser_installation_precedes_browser_operations(self):
        for args, command in [
            (["tests-browser"], "-m unittest discover -s tests -p browser_integration.py"),
            (["demo-local"], "-m job_application_agent demo-local"),
            (["run", "ARGS=demo-local"], "-m job_application_agent demo-local"),
        ]:
            with self.subTest(args=args):
                output = self.dry_run(*args, "BROWSER_INSTALL_ARGS=--with-deps")
                self.assertLess(
                    output.index("-m pip install"), output.index("-m playwright install --with-deps chromium"),
                )
                self.assertLess(
                    output.index("-m playwright install --with-deps chromium"), output.index(command),
                )
                self.assertEqual(output.count("-m playwright install"), 1)

    def test_non_browser_targets_do_not_install_chromium(self):
        for args in [["tests"], ["draft"], ["run", "ARGS=--help"]]:
            with self.subTest(args=args):
                self.assertNotIn("-m playwright install", self.dry_run(*args))
