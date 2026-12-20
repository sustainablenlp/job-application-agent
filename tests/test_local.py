"""Offline local provider gating and debug CLI tests."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from job_application_agent.__main__ import main
from job_application_agent.local_browser import LOCAL_FIXTURE_URL, _apply, _save_screenshot, local_execution
from job_application_agent.managed import ApprovedPlan, DraftAction, ManagedError, SYNTHETIC_RESUME, parse_plan, run_demo
from test_planning import draft_json, finished_draft


class LocalProviderTests(unittest.TestCase):
    def test_reject_unapproved_or_other_target_before_browser_launch(self):
        draft = parse_plan(draft_json(), LOCAL_FIXTURE_URL)
        for url, plan in [
            (LOCAL_FIXTURE_URL, draft),
            ("https://jobs.example.com/application.html", ApprovedPlan(draft)),
        ]:
            with self.subTest(url=url), self.assertRaises(ManagedError):
                with local_execution(url, plan):
                    self.fail("Unexpected browser execution")

    def test_local_operations_have_fixed_selectors_and_synthetic_file(self):
        page = Mock()
        slots = Mock()
        slots.count.side_effect = [1, 1]
        add = Mock()
        resume = Mock()
        page.locator.side_effect = [slots, add, resume]
        _apply(page, DraftAction("website_urls", "fill_list", ("one", "two")))
        self.assertEqual([call.args[0] for call in slots.nth.call_args_list], [0, 1])
        add.click.assert_called_once_with()
        _apply(page, DraftAction("resume", "upload", "/workspace/fixture-resume.txt"))
        resume.set_input_files.assert_called_once_with({
            "name": "fixture-resume.txt", "mimeType": "text/plain", "buffer": SYNTHETIC_RESUME,
        })
        page.reset_mock()
        _apply(page, DraftAction("sponsorship", "skip", None))
        page.locator.assert_not_called()

    def test_local_screenshot_creates_parent_and_never_overwrites(self):
        page = Mock()
        page.screenshot.return_value = b"synthetic image"
        with TemporaryDirectory() as directory:
            path = Path(directory) / "outputs" / "review.png"
            _save_screenshot(page, path)
            self.assertEqual(path.read_bytes(), b"synthetic image")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            page.screenshot.return_value = b"replacement"
            with self.assertRaises(FileExistsError):
                _save_screenshot(page, path)
            self.assertEqual(path.read_bytes(), b"synthetic image")

    def test_local_provider_rejects_forged_actions_before_browser(self):
        draft = parse_plan(draft_json(), LOCAL_FIXTURE_URL)
        from dataclasses import replace
        forged = replace(draft, actions=draft.actions + (DraftAction("submit", "click", None),))
        with self.assertRaises(ManagedError):
            with local_execution(LOCAL_FIXTURE_URL, ApprovedPlan(forged)):
                self.fail("Unexpected browser execution")

    @patch("job_application_agent.local_browser.local_execution")
    def test_cancelled_plan_never_invokes_local_executor(self, executor):
        client = Mock()
        client.create.return_value = "sess_planner"
        client.stream.return_value = finished_draft()
        self.assertFalse(run_demo(
            client, LOCAL_FIXTURE_URL, "model", ask=Mock(return_value="CANCEL"),
            show=Mock(), local=True,
        ))
        executor.assert_not_called()

    @patch("job_application_agent.__main__.AgentsClient")
    @patch("builtins.print")
    def test_debug_cli_dispatch(self, output, client):
        for command, method in [("session-status", "retrieve"), ("session-turns", "turns")]:
            with self.subTest(command=command), patch("sys.argv", ["agent", command, "sess_1"]):
                getattr(client.return_value, method).return_value = {"error": "billing"}
                self.assertEqual(main(), 0)
                getattr(client.return_value, method).assert_called_once_with("sess_1")
                self.assertEqual(json.loads(output.call_args.args[0]), {"error": "billing"})
        client.return_value.delete.assert_not_called()
        client.return_value.send.assert_not_called()
