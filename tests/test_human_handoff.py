"""Human-only authentication, offline snapshot boundary and privacy checks."""

from dataclasses import asdict, replace
import json
import unittest
from unittest.mock import Mock, patch

from job_application_agent.discovery import (
    DISCOVER_FIELDS, inspect_local, snapshot_after_handoff,
)
from job_application_agent.discovered_planning import review_discovered_plan
from test_discovery import URL, finished, proposals, schema


def raw_fields(form):
    fields = []
    for field in form.fields:
        raw = asdict(field)
        del raw["id"]
        fields.append(raw)
    return {"fields": fields, "auth": False, "captcha": False, "frames": 0, "truncated": False}


class HandoffTests(unittest.TestCase):
    @patch("playwright.sync_api.sync_playwright")
    def test_cancel_before_browser_launch(self, start):
        result = inspect_local(URL, human_login=True, ask=Mock(return_value="CANCEL"), show=Mock())
        self.assertTrue(result.human_handoff)
        self.assertFalse(result.fields)
        start.assert_not_called()

    @patch("playwright.sync_api.sync_playwright")
    def test_manual_phase_then_offline_snapshot_without_reload_or_state_export(self, start):
        playwright = start.return_value.__enter__.return_value
        browser = playwright.chromium.launch.return_value
        context = browser.new_context.return_value
        page = context.new_page.return_value
        other = Mock()
        context.pages = [page, other]
        page.is_closed.return_value = False

        def evaluate(script):
            if script == "() => location.href":
                return URL + "?secret=session-token#callback"
            context.set_offline.assert_called_once_with(True)
            context.route.assert_called_once()
            other.close.assert_called_once()
            self.assertEqual(script, DISCOVER_FIELDS)
            return raw_fields(schema())

        page.evaluate.side_effect = evaluate

        def ask(prompt):
            if "START" in prompt:
                context.new_page.assert_not_called()
                return "START"
            self.assertIn("CONTINUE", prompt)
            context.route.assert_not_called()
            context.set_offline.assert_not_called()
            page.evaluate.assert_not_called()
            return "CONTINUE"

        result = inspect_local(URL, human_login=True, ask=ask, show=Mock())
        self.assertTrue(result.human_handoff)
        self.assertEqual(result.url, URL)
        self.assertIsNone(result.http_status)
        self.assertTrue(result.fields)
        self.assertEqual(result.blockers, ())
        self.assertTrue(any("Human handoff complete" in notice for notice in result.notices))
        playwright.chromium.launch.assert_called_once_with(headless=False)
        page.goto.assert_called_once_with(URL, wait_until="domcontentloaded", timeout=30000)
        self.assertEqual(page.evaluate.call_count, 3)
        context.storage_state.assert_not_called()
        context.cookies.assert_not_called()
        browser.close.assert_called_once()
        self.assertNotIn("session-token", result.as_json())

    @patch("playwright.sync_api.sync_playwright")
    def test_cancel_during_manual_phase_closes_browser_without_inspection(self, start):
        browser = start.return_value.__enter__.return_value.chromium.launch.return_value
        context = browser.new_context.return_value
        page = context.new_page.return_value
        result = inspect_local(
            URL, human_login=True, ask=Mock(side_effect=["START", "CANCEL"]), show=Mock(),
        )
        self.assertFalse(result.fields)
        page.evaluate.assert_not_called()
        browser.close.assert_called_once()

    def test_cross_origin_handoff_never_evaluates_form(self):
        context, page = Mock(), Mock()
        context.pages = [page]
        page.is_closed.return_value = False
        page.evaluate.return_value = "https://identity.example.com/login?secret=token"
        result = snapshot_after_handoff(context, page, "jobs.example.com", URL)
        self.assertFalse(result.fields)
        self.assertIn("outside the authorized origin", result.blockers[0])
        self.assertEqual(page.evaluate.call_count, 2)
        self.assertIn("https://identity.example.com", result.as_json())
        self.assertNotIn("secret=token", result.as_json())
        self.assertNotIn("/login", result.as_json())

    def test_offline_navigation_error_is_identified_separately(self):
        context, page = Mock(), Mock()
        context.pages = [page]
        page.is_closed.return_value = False
        page.evaluate.side_effect = [URL + "?private=token", "chrome-error://chromewebdata/"]
        result = snapshot_after_handoff(context, page, "jobs.example.com", URL)
        self.assertFalse(result.fields)
        self.assertIn("changed after networking was disabled", " ".join(result.blockers))
        self.assertIn("https://jobs.example.com", result.as_json())
        self.assertIn("chrome-error:", result.as_json())
        self.assertNotIn("private=token", result.as_json())
        self.assertEqual(page.evaluate.call_count, 2)

    def test_closed_application_tab_stops_without_inspection(self):
        context, page = Mock(), Mock()
        context.pages = []
        page.is_closed.return_value = True
        self.assertFalse(snapshot_after_handoff(context, page, "jobs.example.com", URL).fields)
        page.evaluate.assert_not_called()

    def test_authenticated_planning_does_not_send_raw_labels_or_site_metadata(self):
        form = schema()
        form = replace(form, human_handoff=True, fields=(
            replace(form.fields[0], label="Private applicant name", name="PRIVATE-NAME"), *form.fields[1:],
        ))
        client = Mock()
        client.create.return_value = "sess_plan"
        client.stream.return_value = finished(proposals(form))
        self.assertTrue(review_discovered_plan(client, form, "gpt-6-luna", ask=Mock(return_value="APPROVE"), show=Mock()))
        message = client.send.call_args.args[1]["input"][0]["content"][0]["text"]
        data = json.loads(message)
        self.assertNotIn("Private applicant name", message)
        self.assertNotIn("PRIVATE-NAME", message)
        self.assertNotIn(URL, message)
        for field in data["fields"]:
            self.assertEqual(set(field), {"field", "required", "allowed"})
        self.assertEqual(client.create.call_args.args[0]["environment"]["network"]["access"], "disabled")


    def test_later_handoff_reuses_existing_isolation_routes(self):
        context, page = Mock(), Mock()
        context.pages = [page]
        page.is_closed.return_value = False
        page.evaluate.side_effect = [URL, URL, raw_fields(schema())]
        result = snapshot_after_handoff(context, page, "jobs.example.com", URL, already_isolated=True)
        self.assertTrue(result.fields)
        context.set_offline.assert_called_once_with(True)
        context.route.assert_not_called()
        context.route_web_socket.assert_not_called()
