"""Offline tests for the managed browser client and workflow."""

import base64
import io
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

from job_application_agent.managed import (
    AgentsClient, ManagedError, browser_approval, create_payload,
    run_browser, sse_events, validate_url,
)

URL = "https://jobs.example.com/apply"


def stream(*events):
    return io.BytesIO(b"".join(
        b"data: " + json.dumps(event).encode() + b"\n\n" for event in events
    ))


def event(kind, **kwargs):
    return {"type": kind, **kwargs}


def approval(origin="https://jobs.example.com"):
    return {
        "type": "computer_use_approval_request",
        "request_id": "req_1",
        "request": {"type": "browser_origin_access", "origin": origin},
    }


class ManagedTests(unittest.TestCase):
    def test_url_validation(self):
        self.assertEqual(validate_url(URL), "jobs.example.com")
        for url in ["http://jobs.example.com", "https://user@jobs.example.com",
                    "https://127.0.0.1", "https://jobs.example.com:8080",
                    "https://host.local", "https://jobs.example.com\n"]:
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_url(url)

    def test_inspect_payload_has_no_files(self):
        payload = create_payload(URL, "model")
        environment = payload["environment"]
        self.assertEqual(environment["type"], "openai_hosted")
        self.assertTrue(environment["desktop"]["enabled"])
        self.assertEqual(environment["network"]["allowed_domains"], ["jobs.example.com"])
        self.assertNotIn("files", environment)
        self.assertIn("Read-only", payload["agent"]["instructions"])

    def test_demo_payload_contains_only_synthetic_resume(self):
        payload = create_payload(URL, "model", fixture=True)
        fixture = payload["environment"]["files"][0]
        self.assertEqual(fixture["path"], "/workspace/fixture-resume.txt")
        self.assertIn(b"Synthetic resume", base64.b64decode(fixture["data"]))
        self.assertIn("JOB AGENT TEST FIXTURE", payload["agent"]["instructions"])

    def test_approval_requires_same_origin_and_human(self):
        ask = Mock(return_value="y")
        self.assertEqual(browser_approval(approval(), "jobs.example.com", ask)["response"]["decision"], "approve")
        ask.assert_called_once()
        ask.reset_mock()
        self.assertEqual(browser_approval(approval("https://other.example.com"), "jobs.example.com", ask)["response"]["decision"], "deny")
        ask.assert_not_called()
        self.assertEqual(browser_approval(approval(), "jobs.example.com", lambda _: "")["response"]["decision"], "deny")

    def test_authentication_is_cancelled(self):
        action = approval()
        action["request"] = {"type": "browser_authentication"}
        ask = Mock()
        result = browser_approval(action, "jobs.example.com", ask)
        self.assertEqual(result["response"]["action"], "cancel")
        ask.assert_not_called()

    def test_sse_multiline_and_comments(self):
        lines = [b": heartbeat\n", b"data: {\n", b'data: "type": "example"}\n', b"\n"]
        self.assertEqual(list(sse_events(lines)), [{"type": "example"}])

    def test_workflow_waits_for_root_and_deduplicates_approvals(self):
        client = Mock()
        client.create.return_value = "sess_1"
        client.retrieve.return_value = {"required_actions": [approval()]}
        client.stream.return_value = stream(
            event("agent.session.requires_action"),
            event("agent.session.requires_action"),
            event("agent.session.turn.completed", turn={"subagent_id": "child"}),
            event("agent.session.turn.item.done", item={
                "type": "computer_use_call", "status": "completed",
                "output": {"type": "computer_screenshot",
                           "image_url": "data:image/jpeg;base64," + base64.b64encode(b"image").decode()},
            }),
            event("agent.session.turn.output_text.done", text="Observed fields"),
            event("agent.session.turn.completed", turn={"subagent_id": None}),
        )
        ask = Mock(return_value="y")
        show = Mock()
        with TemporaryDirectory() as temp:
            image = Path(temp) / "outputs" / "review.jpg"
            run_browser(client, URL, "model", fixture=False, ask=ask, show=show,
                        screenshot_path=image)
            self.assertEqual(image.read_bytes(), b"image")
            self.assertEqual(image.stat().st_mode & 0o777, 0o600)
        ask.assert_called_once()
        self.assertEqual(client.send.call_count, 2)  # task plus a single approval
        client.delete.assert_called_once_with("sess_1")
        show.assert_any_call("Observed fields")

    def test_incomplete_stream_cancels_without_replaying(self):
        client = Mock()
        client.create.return_value = "sess_2"
        client.stream.return_value = stream(event("agent.session.idle"))
        with self.assertRaisesRegex(ManagedError, "before the root turn completed"):
            run_browser(client, URL, "model", fixture=False, show=Mock())
        client.send.assert_called_with("sess_2", {"type": "agent.session.input.cancel"})
        client.delete.assert_not_called()

    def test_failed_root_turn_is_not_success(self):
        client = Mock()
        client.create.return_value = "sess_3"
        client.stream.return_value = stream(
            event("agent.session.turn.failed", turn={"subagent_id": None}),
        )
        with self.assertRaises(ManagedError):
            run_browser(client, URL, "model", fixture=False, show=Mock())
        client.delete.assert_not_called()  # Failed session retained for diagnostics.

    def test_debug_requests_are_read_only(self):
        client = AgentsClient("test-key")
        client._opener = Mock()
        for operation, suffix in [(client.retrieve, ""), (client.turns, "/turns")]:
            client._opener.open.return_value = io.BytesIO(b'{"error":null}')
            self.assertEqual(operation("sess_test"), {"error": None})
            request = client._opener.open.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.full_url, "https://api.openai.com/v1/agents/sessions/sess_test" + suffix)
        with self.assertRaises(ManagedError):
            client.turns("../other")

    def test_billing_error_is_actionable_and_session_retained(self):
        client = Mock()
        client.create.return_value = "sess_billing"
        client.stream.return_value = stream(
            event("error", error={"message": "Your organization has reached a usage or billing limit."}),
        )
        with self.assertRaisesRegex(ManagedError, "usage or billing limit"):
            run_browser(client, URL, "model", fixture=False, show=Mock())
        client.delete.assert_not_called()
        client.send.assert_called_with("sess_billing", {"type": "agent.session.input.cancel"})

    def test_transport_uses_agents_beta_header(self):
        client = AgentsClient("test-key")
        client._opener = Mock()
        client._opener.open.return_value = io.BytesIO(b'{"id":"sess_test"}')
        self.assertEqual(client.create({"agent": {}}), "sess_test")
        request = client._opener.open.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.openai.com/v1/agents/sessions")
        self.assertEqual(request.get_header("Openai-beta"), "agents=v1")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
