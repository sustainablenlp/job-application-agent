"""Verify Make's browser prerequisite graph without downloading a browser."""

import os
import subprocess
import unittest


class MakefileTests(unittest.TestCase):
    def dry_run(self, *args):
        environment = os.environ.copy()
        for variable in ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "ARGS", "BROWSER_INSTALL_ARGS"):
            environment.pop(variable, None)
        return subprocess.run(
            ["make", "-n", *args], check=True, capture_output=True, text=True, env=environment,
        ).stdout

    def test_browser_installation_precedes_browser_operations(self):
        for args, command in [
            (["tests-browser"], "-m unittest discover -s tests -p browser_integration.py"),
            (["evaluate-browser"], "-m job_application_agent evaluate --check --execute"),
            (["run", "ARGS=evaluate --execute"], "-m job_application_agent evaluate --execute"),
            (["demo-local"], "-m job_application_agent demo-local"),
            (["inspect-local"], "-m job_application_agent inspect-local"),
            (["draft-local"], "-m job_application_agent draft-local"),
            (["inspect-authenticated"], "-m job_application_agent inspect-local --human-login"),
            (["draft-authenticated"], "-m job_application_agent draft-local --human-login"),
            (["run", "ARGS=inspect-local"], "-m job_application_agent inspect-local"),
            (["run", "ARGS=draft-local"], "-m job_application_agent draft-local"),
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
        for args in [["all"], ["tests"], ["agents-check"], ["evaluate"], ["run", "ARGS=evaluate"], ["inspect"], ["draft"], ["demo"], ["run", "ARGS=--help"]]:
            with self.subTest(args=args):
                self.assertNotIn("-m playwright install", self.dry_run(*args))

    def test_full_ci_shares_setup_once(self):
        output = self.dry_run("ci", "BROWSER_INSTALL_ARGS=--with-deps")
        self.assertEqual(output.count("-m venv"), 1)
        self.assertEqual(output.count("-m pip install"), 1)
        self.assertEqual(output.count("-m playwright install --with-deps chromium"), 1)
        self.assertIn("-m unittest discover -s tests\n", output)
        self.assertIn("-m unittest discover -s tests -p browser_integration.py", output)
        self.assertIn("-m job_application_agent evaluate --check", output)
        self.assertIn("-m job_application_agent evaluate --check --execute", output)
        self.assertLess(output.index("-m venv"), output.index("-m pip install"))
        self.assertLess(output.index("-m pip install"), output.index("-m unittest discover"))
        self.assertLess(
            output.index("-m playwright install"), output.index("-p browser_integration.py"),
        )

    def test_standard_library_targets_need_only_venv(self):
        for args in [
            ["venv"], ["serve-fixture"],
        ]:
            with self.subTest(args=args):
                output = self.dry_run(*args)
                self.assertEqual(output.count("-m venv"), 1)
                self.assertNotIn("-m pip install", output)
                self.assertNotIn("-m playwright install", output)

    def test_package_targets_resolve_requirements_before_launch(self):
        for args, command in [
            (["tests"], "-m unittest discover -s tests"),
            (["agents-check"], "-m job_application_agent agents-check"),
            (["inspect"], "-m job_application_agent inspect"),
            (["draft"], "-m job_application_agent draft"),
            (["demo"], "-m job_application_agent demo"),
            (["run", "ARGS=--help"], "-m job_application_agent --help"),
            (["install-browser"], "-m playwright install"),
            (["tools"], "-m job_application_agent tools"),
            (["run", "ARGS=tools"], "-m job_application_agent tools"),
            (["session-status"], "-m job_application_agent session-status"),
            (["session-turns"], "-m job_application_agent session-turns"),
            (["cleanup"], "-m job_application_agent cleanup"),
            (["run", "ARGS=review-feedback feedback.json"], "-m job_application_agent review-feedback"),
        ]:
            with self.subTest(args=args):
                output = self.dry_run(*args)
                self.assertEqual(output.count("-m venv"), 1)
                self.assertEqual(output.count("-m pip install"), 1)
                self.assertLess(output.index("-m venv"), output.index("-m pip install"))
                self.assertLess(output.index("-m pip install"), output.index(command))


    def test_optional_gepa_setup_stays_separate_and_browser_free(self):
        for args in (["tests-gepa"], ["run", "ARGS=optimize-prompts --managed --reflection-model teacher"]):
            with self.subTest(args=args):
                output = self.dry_run(*args)
                self.assertIn("'.[optimization]'", output)
                self.assertNotIn("-m playwright install", output)
                self.assertLess(output.index("'.[optimization]'"), output.rindex("-m "))
        self.assertNotIn("'.[optimization]'", self.dry_run("ci"))
