"""Mock the API transport, not the managed event dispatcher."""
import json
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from job_application_agent.managed import _run_turn, ManagedError

CREATED = {"type": "agent.session.created", "session": {"id": "sess_test"}}
REQUEST = {"type": "agent.session.requires_action"}
DONE = {"type": "agent.session.turn.completed", "turn": {}}


def action(index=0):
    return {"type": "function_call", "turn_id": "turn1", "call_id": str(index),
            "name": "inspect_mapping", "arguments": {"field": "f1"}}


class NativeStreamTests(unittest.TestCase):
    def run_stream(self, events, actions, handler):
        client = Mock()
        client.create_stream.return_value = nullcontext(None)
        client.retrieve.return_value = {"required_actions": actions}
        self.client = client
        with patch("job_application_agent.managed.sse_events", return_value=iter([CREATED, *events])):
            return _run_turn(client, {"environment": {"type": "none"}}, "opaque input", host=None,
                             show=lambda _: None, show_output=False,
                             function_handler=handler)

    def test_same_session_and_deduplication(self):
        handler = Mock(return_value={"allowed": None})
        result = self.run_stream([REQUEST, REQUEST,
                                  {"type": "agent.session.turn.output_text.done", "text": '{"actions":[]}'},
                                  DONE], [action()], handler)
        self.assertEqual(json.loads(result), {"actions": []})
        handler.assert_called_once_with("inspect_mapping", {"field": "f1"})
        self.client.create_stream.assert_called_once_with({"environment": {"type": "none"}}, "opaque input")
        self.client.create.assert_not_called()
        self.client.stream.assert_not_called()
        self.client.delete.assert_called_once_with("sess_test")
        self.assertEqual(self.client.send.call_count, 1)
        session, event = self.client.send.call_args.args
        self.assertEqual(session, "sess_test")
        self.assertEqual(event, {"type": "agent.session.input.tool_result",
                                "turn_id": "turn1", "call_id": "0", "success": True,
                                "output": '{"allowed": null}'})

    def test_budget_exhaustion_cancels(self):
        handler = Mock(return_value={})
        with self.assertRaises(ManagedError):
            self.run_stream([REQUEST, DONE], [action(i) for i in range(17)], handler)
        self.assertEqual(handler.call_count, 16)
        self.client.send.assert_called_with("sess_test", {"type": "agent.session.input.cancel"})
        self.client.delete.assert_not_called()

    def test_unknown_action_cancels(self):
        handler = Mock()
        with self.assertRaises(ManagedError):
            self.run_stream([REQUEST, DONE], [{"type": "computer_use_approval_request"}], handler)
        handler.assert_not_called()
        self.client.send.assert_called_with("sess_test", {"type": "agent.session.input.cancel"})

    def test_incomplete_stream_cancels(self):
        with self.assertRaises(ManagedError):
            self.run_stream([], [], Mock())
        self.client.send.assert_called_with("sess_test", {"type": "agent.session.input.cancel"})

    def test_creation_stream_without_identity_never_sends_or_deletes(self):
        client = Mock()
        client.create_stream.return_value = nullcontext(None)
        with patch("job_application_agent.managed.sse_events", return_value=iter([REQUEST])):
            with self.assertRaisesRegex(ManagedError, "did not identify its session"):
                _run_turn(client, {"environment": {"type": "none"}}, "opaque input", host=None,
                          show=Mock(), function_handler=Mock())
        client.send.assert_not_called()
        client.retrieve.assert_not_called()
        client.delete.assert_not_called()
        client.create_stream.assert_called_once()
