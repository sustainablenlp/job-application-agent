"""Sandbox drafting and explicit preparation/final review gate coverage."""

import json
from pathlib import Path
import unittest
from unittest.mock import Mock

from job_application_agent.managed import (
    ManagedError, SYNTHETIC_PROFILE, create_draft_payload, draft_plan,
    expected_actions, parse_plan, run_browser, run_demo,
)
from test_managed import event, stream

URL = "https://jobs.example.com/application.html"


def draft_json():
    return json.dumps({"actions": [action.as_dict() for action in expected_actions().values()]})


def finished_draft(text=None):
    return stream(
        event("agent.session.turn.output_text.done", text=text if text is not None else draft_json()),
        event("agent.session.turn.completed", turn={"subagent_id": None}),
    )


class SandboxPlanningTests(unittest.TestCase):
    def test_planner_network_and_browser_are_disabled(self):
        payload = create_draft_payload("model")
        self.assertEqual(payload["agent"]["tools"], [])
        self.assertEqual(payload["environment"]["network"]["access"], "disabled")
        self.assertFalse(payload["environment"]["desktop"]["enabled"])
        self.assertNotIn("files", payload["environment"])

    def test_multiple_websites_preserved_in_exact_order(self):
        plan = parse_plan(draft_json(), URL)
        websites = next(a for a in plan.actions if a.field == "website_urls")
        self.assertEqual(websites.action, "fill_list")
        self.assertEqual(websites.value, tuple(SYNTHETIC_PROFILE["website_urls"]))
        fixture = (Path(__file__).resolve().parents[1] / "fixtures/application.html").read_text()
        self.assertIn('name="website_urls[]"', fixture)
        self.assertIn("Add another website", fixture)
        self.assertIn('input.name = "website_urls[]"', fixture)

    def test_unknown_duplicate_incomplete_changed_and_submit_actions_rejected(self):
        canonical = json.loads(draft_json())["actions"]
        variants = [
            canonical + [{"field": "submit", "action": "click", "value": None}],
            canonical + [canonical[0]],
            canonical[:-1],
            [{**canonical[0], "value": "Wrong"}, *canonical[1:]],
            [{**canonical[0], "action": "click"}, *canonical[1:]],
            [{**a, "value": ["https://unexpected.example.invalid"]} if
             a["field"] == "website_urls" else a for a in canonical],
        ]
        for actions in variants:
            with self.subTest(actions=actions), self.assertRaises(ManagedError):
                parse_plan(json.dumps({"actions": actions}), URL)
        with self.assertRaises(ManagedError):
            parse_plan("Not JSON", URL)

    def test_draft_mode_never_requests_browser(self):
        client = Mock()
        client.create.return_value = "sess_planner"
        client.stream.return_value = finished_draft()
        plan = draft_plan(client, URL, "model", show=Mock())
        self.assertEqual(plan.url, URL)
        configured = client.create.call_args.args[0]
        self.assertEqual(configured["environment"]["network"]["access"], "disabled")
        self.assertEqual(client.send.call_count, 1)
        client.delete.assert_called_once_with("sess_planner")

    def test_unexpected_sandbox_approval_fails_closed(self):
        client = Mock()
        client.create.return_value = "sess_planner"
        client.stream.return_value = stream(event("agent.session.requires_action"))
        with self.assertRaises(ManagedError):
            draft_plan(client, URL, "model", show=Mock())
        client.send.assert_called_with("sess_planner", {"type": "agent.session.input.cancel"})
        client.retrieve.assert_not_called()

    def test_rejected_plan_does_not_start_browser(self):
        client = Mock()
        client.create.return_value = "sess_planner"
        client.stream.return_value = finished_draft()
        show = Mock()
        self.assertFalse(run_demo(client, URL, "model", ask=Mock(return_value="no"), show=show))
        client.create.assert_called_once()
        self.assertEqual(client.create.call_args.args[0]["agent"]["tools"], [])
        self.assertIn("website_urls", show.call_args_list[2].args[0])

    def test_invalid_plan_never_asks_for_execution(self):
        client = Mock()
        client.create.return_value = "sess_planner"
        client.stream.return_value = finished_draft("invalid")
        ask = Mock()
        with self.assertRaises(ManagedError):
            run_demo(client, URL, "model", ask=ask, show=Mock())
        client.create.assert_called_once()
        ask.assert_not_called()

    def test_approval_precedes_browser_and_final_review_is_separate(self):
        client = Mock()
        client.create.side_effect = ["sess_planner", "sess_browser"]
        client.stream.side_effect = [
            finished_draft(),
            stream(
                event("agent.session.turn.output_text.done", text="Fixture result"),
                event("agent.session.turn.completed", turn={"subagent_id": None}),
            ),
        ]
        phases = []

        def ask(prompt):
            if "APPROVE" in prompt:
                self.assertEqual(client.create.call_count, 1)
                phases.append("prepare")
                return "APPROVE"
            self.assertIn("REVIEWED", prompt)
            self.assertEqual(client.create.call_count, 2)
            phases.append("final")
            return "REVIEWED"

        self.assertTrue(run_demo(client, URL, "model", ask=ask, show=Mock()))
        self.assertEqual(phases, ["prepare", "final"])
        self.assertEqual(client.create.call_args_list[1].args[0]["agent"]["tools"][0]["type"], "computer_use")
        # Only one task per session, no final action submitted as a continuation.
        self.assertEqual(client.send.call_count, 2)
        self.assertIn("previously reviewed actions", client.send.call_args.args[1]["input"][0]["content"][0]["text"])

    def test_final_review_rejection_does_not_send_additional_action(self):
        client = Mock()
        client.create.side_effect = ["sess_planner", "sess_browser"]
        client.stream.side_effect = [
            finished_draft(),
            stream(event("agent.session.turn.output_text.done", text="Fixture result"),
                   event("agent.session.turn.completed", turn={"subagent_id": None})),
        ]
        self.assertFalse(run_demo(client, URL, "model", ask=Mock(side_effect=["APPROVE", "no"]), show=Mock()))
        self.assertEqual(client.send.call_count, 2)

    def test_browser_rejects_unapproved_draft(self):
        client = Mock()
        with self.assertRaises(ManagedError):
            run_browser(client, URL, "model", fixture=True, approved_plan=parse_plan(draft_json(), URL))
        client.create.assert_not_called()

    def test_missing_execution_report_blocks_final_review(self):
        client = Mock()
        client.create.side_effect = ["sess_planner", "sess_browser"]
        client.stream.side_effect = [
            finished_draft(),
            stream(event("agent.session.turn.completed", turn={"subagent_id": None})),
        ]
        ask = Mock(return_value="APPROVE")
        with self.assertRaisesRegex(ManagedError, "No browser result"):
            run_demo(client, URL, "model", ask=ask, show=Mock())
        ask.assert_called_once()
