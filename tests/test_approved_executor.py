import json
import unittest
from unittest.mock import Mock, patch
from playwright.sync_api import TimeoutError
from job_application_agent.discovery import Field, FormSchema, LocatorCandidate
from job_application_agent.discovered_planning import Mapping, parse_discovered_plan
from types import SimpleNamespace as NS
from job_application_agent.approved_executor import execute_offline
from job_application_agent.managed import ManagedError


class ExecutorTests(unittest.TestCase):
    def test_stale_snapshot(self):
        with self.assertRaises(ManagedError):
            execute_offline(None, NS(snapshot_id="a", blockers=()), NS(snapshot_id="b"), {}, b"")

    def test_incomplete_snapshot(self):
        with self.assertRaises(ManagedError):
            execute_offline(None, NS(snapshot_id="a", blockers=("incomplete",)), NS(snapshot_id="a"), {}, b"")


    def _native_plan(self):
        schema = FormSchema("https://jobs.example.com/application", tuple(
            Field(f"f{i:03d}", "text", label, "", "", True, False,
                  LocatorCandidate(f"input[id=field{i}]", 0, 1), (), False)
            for i, label in enumerate(("First question", "Second question"), 1)))
        permitted = {f.id: Mapping("fill", "configured_answer", "PRIVATE_ANSWER_" + f.id)
                     for f in schema.fields}
        plan = parse_discovered_plan(json.dumps({"actions": [
            {"field": f.id, "action": "fill", "profile_key": "configured_answer"} for f in schema.fields
        ]}), schema, permitted=permitted)
        page = Mock(url=schema.url)
        locators = {f.locator.selector: Mock() for f in schema.fields}
        page.locator.side_effect = locators.__getitem__
        for locator in locators.values():
            locator.count.return_value = 1
            locator.is_visible.return_value = True
            locator.is_enabled.return_value = True
            locator.is_editable.return_value = True
            locator.evaluate.return_value = True
        return schema, permitted, plan, page, *locators.values()

    def test_preflight_rejects_uneditable_field_before_any_mutation(self):
        schema, permitted, plan, page, first, second = self._native_plan()
        second.is_editable.return_value = False
        with patch("job_application_agent.approved_executor.inspect_page", return_value=schema):
            with self.assertRaisesRegex(ManagedError, "f002.*Second question.*not editable") as failure:
                execute_offline(page, schema, plan, permitted, b"")
        first.fill.assert_not_called()
        second.fill.assert_not_called()
        self.assertNotIn("PRIVATE_ANSWER", str(failure.exception))

    def test_trace_preflight_stops_with_safe_reason_and_progress(self):
        from job_application_agent.telemetry import required_trace, span
        trace_client = Mock()
        schema, permitted, plan, page, first, second = self._native_plan()
        second.is_editable.return_value = False
        with (
            patch("job_application_agent.telemetry._new_client", return_value=(trace_client, "test")),
            patch("job_application_agent.approved_executor.inspect_page", return_value=schema),
            self.assertRaises(ManagedError),
        ):
            with required_trace("application"):
                with span("execution", approved=True, network_isolated=True, fill_count=2):
                    execute_offline(page, schema, plan, permitted, b"PRIVATE_PDF")
        result = trace_client.update_run.call_args_list[0].kwargs["outputs"]
        self.assertEqual(result["phase"], "preflight")
        self.assertEqual(result["preflight_passed_count"], 1)
        self.assertEqual(result["applied_action_count"], 0)
        self.assertEqual(result["failure_reason"], "control_not_editable")
        self.assertEqual(result["failed_action_type"], "fill")
        self.assertNotIn("PRIVATE_", repr(trace_client.mock_calls))
        self.assertNotIn("Second question", repr(trace_client.mock_calls))
        first.fill.assert_not_called()
        second.fill.assert_not_called()

    def test_preflight_rejects_native_looking_composite_selector(self):
        schema, permitted, plan, page, first, second = self._native_plan()
        second.evaluate.return_value = False
        with patch("job_application_agent.approved_executor.inspect_page", return_value=schema):
            with self.assertRaisesRegex(ManagedError, "f002.*not a supported native editable text field"):
                execute_offline(page, schema, plan, permitted, b"")
        first.fill.assert_not_called()
        second.fill.assert_not_called()

    def test_timeout_error_has_local_field_context_but_no_raw_values(self):
        schema, permitted, plan, page, first, second = self._native_plan()
        second.fill.side_effect = TimeoutError("PRIVATE_BROWSER_LOG including PRIVATE_ANSWER")
        with patch("job_application_agent.approved_executor.inspect_page", return_value=schema):
            with self.assertRaisesRegex(ManagedError, "f002.*Second question.*timed out") as failure:
                execute_offline(page, schema, plan, permitted, b"")
        first.fill.assert_called_once()
        second.fill.assert_called_once()
        self.assertNotIn("PRIVATE_BROWSER_LOG", str(failure.exception))
        self.assertNotIn("PRIVATE_ANSWER", str(failure.exception))
