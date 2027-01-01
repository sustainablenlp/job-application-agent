"""Offline form discovery, network policy and schema-bound planning tests."""

from dataclasses import replace
import json
import unittest
from unittest.mock import Mock, patch

from job_application_agent.discovery import (
    Field, FormSchema, LocatorCandidate, allowed_request, inspect_local, inspect_page, route_read_only,
)
from job_application_agent.discovered_planning import (
    allowed_mappings, parse_discovered_plan, review_discovered_plan,
)
from job_application_agent.managed import ManagedError
from test_managed import event, stream

URL = "https://jobs.example.com/application"


def field(identifier, label, kind="text", required=False, disabled=False):
    return Field(identifier, kind, label, identifier, "", required, disabled,
                 LocatorCandidate(f'input[name="{identifier}"]', 0, 1), (), False)


def schema():
    return FormSchema(URL, (
        field("f001", "First name", required=True),
        field("f002", "Website 1", "url"),
        field("f003", "Website 2", "url"),
        field("f004", "Sponsorship", "select", required=True),
        field("f005", "Resume", "file"),
        field("f006", "Email", "email", disabled=True),
        field("f007", "Email", "email", required=True),
    ))


def proposals(form):
    mappings = allowed_mappings(form)
    return {"actions": [
        {"field": f.id, "action": mappings[f.id].action, "profile_key": mappings[f.id].profile_key}
        if f.id in mappings else {"field": f.id, "action": "skip", "profile_key": None}
        for f in form.fields
    ]}


def finished(data):
    return stream(
        event("agent.session.turn.output_text.done", text=json.dumps(data)),
        event("agent.session.turn.completed", turn={"subagent_id": None}),
    )


class DiscoveryTests(unittest.TestCase):
    def test_workday_repeat_metadata_is_part_of_snapshot(self):
        page = Mock()
        page.evaluate.return_value = {"auth": False, "captcha": False, "frames": 0, "truncated": False,
            "fields": [{"kind": "file", "label": "Resume/CV", "group": "", "name": "", "required": False,
                        "disabled": False, "locator": {"selector": "input#resume", "index": 0, "matches": 1},
                        "options": [], "options_truncated": False, "upload_mode": "online",
                        "attachment_listed": False}],
            "repeat_sections": [{"key": "experience", "label": "Work Experience", "selector": "button#add",
                                 "rows": [], "ambiguous": False}]}
        schema = inspect_page(page, "https://tenant.wd1.myworkdayjobs.com/application")
        self.assertEqual(len(getattr(schema, "repeat_sections", ())), 1)
        self.assertEqual(schema.fields[0].upload_mode, "online")
        self.assertNotEqual(schema.snapshot_id, replace(schema, repeat_sections=()).snapshot_id)

    def test_network_policy(self):
        self.assertTrue(allowed_request("GET", URL, "jobs.example.com"))
        self.assertTrue(allowed_request("HEAD", URL, "jobs.example.com"))
        for method, url in [
            ("POST", URL), ("PUT", URL), ("GET", "http://jobs.example.com"),
            ("GET", "https://other.example.com"), ("GET", "https://jobs.example.com:444"),
            ("GET", "https://jobs.example.com@evil.example.com"),
        ]:
            self.assertFalse(allowed_request(method, url, "jobs.example.com"))

    def test_route_blocks_writes_and_redirects(self):
        route = Mock()
        route.request.method = "POST"
        route.request.url = URL
        blocked = set()
        route_read_only(route, "jobs.example.com", blocked)
        route.abort.assert_called_once()
        route.fetch.assert_not_called()
        route.reset_mock()
        route.request.method = "GET"
        route.fetch.return_value.status = 302
        route_read_only(route, "jobs.example.com", blocked)
        route.fetch.assert_called_once_with(max_redirects=0, max_retries=0, timeout=15000)
        route.abort.assert_called_once()
        route.fulfill.assert_not_called()
        self.assertTrue(any("HTTP 302 redirect" in message for message in blocked))
        route.reset_mock()
        route.fetch.return_value.status = 200
        route_read_only(route, "jobs.example.com", blocked)
        route.fulfill.assert_called_once_with(response=route.fetch.return_value)

    @patch("playwright.sync_api.sync_playwright")
    def test_http_status_and_access_error_reported_without_reading_body(self, start):
        playwright = start.return_value.__enter__.return_value
        browser = playwright.chromium.launch.return_value
        page = browser.new_context.return_value.new_page.return_value
        page.goto.return_value.status = 403
        result = inspect_local(URL)
        self.assertEqual(result.http_status, 403)
        self.assertFalse(result.fields)
        self.assertTrue(any("HTTP 403" in message for message in result.blockers))
        page.evaluate.assert_not_called()
        browser.close.assert_called_once()

    @patch("playwright.sync_api.sync_playwright")
    def test_no_response_distinct_from_http_error(self, start):
        playwright = start.return_value.__enter__.return_value
        page = playwright.chromium.launch.return_value.new_context.return_value.new_page.return_value
        page.goto.return_value = None
        result = inspect_local(URL)
        self.assertIsNone(result.http_status)
        self.assertIn("No HTTP response", " ".join(result.blockers))

    def test_authentication_prevents_field_collection(self):
        page = Mock()
        page.evaluate.return_value = {"auth": True, "captcha": False}
        result = inspect_page(page, URL, blockers=("Blocked resource.",), notices=("Test information.",))
        self.assertFalse(result.fields)
        self.assertIn("Authentication", result.blockers[1])
        self.assertEqual(result.notices, ("Test information.",))
        self.assertEqual(result.blockers[0], "Blocked resource.")

    def test_mapping_uses_ordered_websites_and_skips_sensitive_fields(self):
        form = schema()
        data = proposals(form)
        result = parse_discovered_plan(json.dumps(data), form)
        self.assertEqual(result.actions[1].value, "https://example.invalid")
        self.assertEqual(result.actions[2].value, "https://portfolio.example.invalid")
        self.assertEqual(result.actions[3].action, "skip")
        self.assertEqual(result.actions[5].action, "skip")
        self.assertEqual(result.unresolved_required, ("f004",))
        self.assertEqual(result.snapshot_id, form.snapshot_id)
        self.assertIn('"mode": "planning_only"', result.as_json())

    def test_invalid_proposals_fail_closed(self):
        form = schema()
        for index, changes in [
            (0, {"profile_key": "last_name"}),
            (0, {"value": "injected literal"}),
            (0, {"field": "unknown"}),
            (0, {"action": "click"}),
            (3, {"action": "fill", "profile_key": "first_name"}),
            (5, {"action": "fill", "profile_key": "email"}),
            (2, {"profile_key": "website_urls.0"}),
        ]:
            data = proposals(form)
            data["actions"][index].update(changes)
            with self.subTest(changes=changes), self.assertRaises(ManagedError):
                parse_discovered_plan(json.dumps(data), form)
        for actions in [proposals(form)["actions"][:-1], proposals(form)["actions"] * 2]:
            with self.assertRaises(ManagedError):
                parse_discovered_plan(json.dumps({"actions": actions}), form)

    def test_snapshot_binding_and_no_locator_no_mapping(self):
        form = schema()
        changed = replace(form, fields=(replace(form.fields[0], locator=None), *form.fields[1:]))
        self.assertNotIn("f001", allowed_mappings(changed))
        self.assertNotEqual(changed.snapshot_id, form.snapshot_id)

    def test_review_loop_uses_isolated_sandbox_no_execution(self):
        form = schema()
        client = Mock()
        client.create.side_effect = ["sess_1", "sess_2"]
        original = proposals(form)
        revision = proposals(form)
        revision["actions"][1] = {"field": "f002", "action": "skip", "profile_key": None}
        client.stream.side_effect = [finished(original), finished(revision)]
        ask = Mock(side_effect=["REJECT", "Skip first website", "APPROVE"])
        self.assertTrue(review_discovered_plan(client, form, "gpt-6-luna", ask=ask, show=Mock()))
        self.assertEqual(client.create.call_count, 2)
        for call in client.create.call_args_list:
            self.assertEqual(call.args[0]["agent"]["tools"], [])
            self.assertEqual(call.args[0]["environment"]["network"]["access"], "disabled")
        messages = [call.args[1]["input"][0]["content"][0]["text"] for call in client.send.call_args_list]
        self.assertNotIn(URL, messages[0])
        self.assertNotIn("selector", messages[0])
        self.assertIn("Skip first website", messages[1])

    @patch("job_application_agent.__main__.inspect_local")
    @patch("job_application_agent.__main__.AgentsClient")
    def test_inspect_local_without_openai_api_key(self, client, inspect):
        from job_application_agent.__main__ import main
        inspect.return_value = schema()
        with (
            patch("sys.argv", ["agent", "inspect-local", URL]),
            patch("builtins.print"),
            patch("job_application_agent.telemetry._new_client", return_value=(Mock(), "synthetic-test")),
        ):
            self.assertEqual(main(), 0)
        client.assert_not_called()
