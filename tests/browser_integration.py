"""Real Chromium integration; run via make tests-browser (no OpenAI calls)."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from job_application_agent.local_browser import LOCAL_FIXTURE_URL, local_execution
from job_application_agent.managed import ApprovedPlan, ManagedError, parse_plan, run_demo
from test_planning import draft_json, finished_draft


class LocalBrowserIntegrationTests(unittest.TestCase):
    def test_verified_fields_and_file_selection(self):
        approved = ApprovedPlan(parse_plan(draft_json(), LOCAL_FIXTURE_URL))
        with TemporaryDirectory() as directory:
            screenshot = Path(directory) / "outputs" / "review.png"
            with local_execution(
                LOCAL_FIXTURE_URL, approved, headless=True,
                screenshot_path=screenshot, show=Mock(),
            ) as report:
                fields = json.loads(report)["verified_fields"]
                self.assertEqual(fields["website_urls"]["observed"], [
                    "https://example.invalid", "https://portfolio.example.invalid",
                ])
                self.assertEqual(fields["resume"]["observed"], ["fixture-resume.txt"])
                self.assertEqual(fields["sponsorship"]["observed"], "")
                self.assertEqual(fields["first_name"]["observed"], "Alex")
            self.assertTrue(screenshot.read_bytes().startswith(b"\x89PNG"))
            self.assertEqual(screenshot.stat().st_mode & 0o777, 0o600)

    def test_revised_plan_with_optional_skips_and_reordered_urls(self):
        actions = json.loads(draft_json())["actions"]
        for item in actions:
            if item["field"] in {"resume", "linkedin_url", "experience"}:
                item.update(action="skip", value=None)
            if item["field"] == "website_urls":
                item["value"].reverse()
        plan = parse_plan(json.dumps({"actions": actions}), LOCAL_FIXTURE_URL, revised=True)
        with local_execution(LOCAL_FIXTURE_URL, ApprovedPlan(plan), headless=True, show=Mock()) as report:
            fields = json.loads(report)["verified_fields"]
            self.assertEqual(fields["resume"]["observed"], [])
            self.assertEqual(fields["linkedin_url"]["observed"], "")
            self.assertEqual(fields["website_urls"]["observed"], [
                "https://portfolio.example.invalid", "https://example.invalid",
            ])

    def test_real_browser_with_both_feedback_loops(self):
        client = Mock()
        client.create.side_effect = ["sess_1", "sess_2", "sess_3"]
        client.stream.side_effect = [finished_draft(), finished_draft(), finished_draft()]
        phases = iter([
            ("Review #1", "REVISE", 1), ("What should", "Check the resume", 1),
            ("Review #1", "APPROVE", 2), ("Review #2", "REVISE", 2),
            ("What should", "Verify all fields again", 2),
            ("Review #1", "APPROVE", 3), ("Review #2", "REVIEWED", 3),
        ])

        def ask(prompt):
            phase, answer, sessions = next(phases)
            self.assertIn(phase, prompt)
            self.assertEqual(client.create.call_count, sessions)
            return answer

        with TemporaryDirectory() as directory:
            screenshot = Path(directory) / "outputs" / "review.png"
            self.assertTrue(run_demo(
                client, LOCAL_FIXTURE_URL, "model", local=True, headless=True,
                ask=ask, show=Mock(), screenshot_path=screenshot,
            ))
            self.assertTrue(screenshot.exists())
            self.assertTrue((screenshot.parent / "review-attempt-2.png").exists())
        self.assertEqual(client.send.call_count, 3)
        self.assertTrue(all(
            call.args[0]["environment"]["network"]["access"] == "disabled"
            for call in client.create.call_args_list
        ))
        revision_message = client.send.call_args_list[-1].args[1]["input"][0]["content"][0]["text"]
        self.assertIn("verified_fields", revision_message)
        self.assertIn("Verify all fields again", revision_message)
