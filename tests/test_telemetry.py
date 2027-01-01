"""Metadata-only required LangSmith trace contract. Never calls hosted services."""
import contextlib
import io
import json
import os
from pathlib import Path
import unittest
import tempfile
import time
from unittest.mock import MagicMock, Mock, patch

from job_application_agent import telemetry, tools
from job_application_agent.__main__ import main
from job_application_agent.local_ui import serve_ui


class RequiredTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.client = Mock()
        self.secret = "private@example.invalid"

    def fake_client(self):
        return patch("job_application_agent.telemetry._new_client",
                     return_value=(self.client, "synthetic-test"))

    def test_required_trace_without_key_blocks_application(self):
        with (
            patch.dict(os.environ, {"JOB_AGENT_LANGSMITH": "0", "LANGSMITH_API_KEY": ""}, clear=True),
            patch("job_application_agent.approved_executor.prepare_offline") as run,
        ):
            with self.assertRaisesRegex(telemetry.TelemetryError, "LANGSMITH_API_KEY"):
                tools.prepare_application(Mock(), "https://example.invalid", "model",
                                          Path("private.pdf"), Path("answers"), Path("cache"))
            run.assert_not_called()

    def test_missing_key_blocks_ui_before_binding(self):
        with (
            patch.dict(os.environ, {}, clear=True),
            patch("job_application_agent.local_ui.LocalUI") as service,
            patch("job_application_agent.local_ui.UIHTTPServer") as server,
        ):
            with self.assertRaisesRegex(telemetry.TelemetryError, "LANGSMITH_API_KEY"):
                serve_ui(Path("unused"))
            service.assert_not_called()
            server.assert_not_called()

    def test_trace_check_reports_acknowledged_write_and_close(self):
        with self.fake_client():
            trace = telemetry.check_connection()
        create = self.client.create_run.call_args_list[0].kwargs
        self.assertEqual(create["name"], "telemetry_check")
        self.assertEqual(str(create["id"]), trace)
        self.assertEqual(self.client.update_run.call_args.args[0], create["id"])
        self.assertEqual(self.client.update_run.call_args.kwargs["outputs"]["outcome"], "ok")
        self.client.close.assert_called_once()

    def test_root_and_children_have_unique_ids_and_only_fixed_payloads(self):
        with self.fake_client():
            with telemetry.required_trace("application") as root:
                with telemetry.span("page") as page:
                    with telemetry.span("planning"):
                        with telemetry.span("managed_turn"):
                            pass
                    with telemetry.span("approval") as gate:
                        gate.finish("cancelled")
                    root.finish("cancelled")
            self.assertNotEqual(root.id, page.id)
        runs = [c.kwargs for c in self.client.create_run.call_args_list]
        self.assertEqual([r["name"] for r in runs], ["application", "page", "planning", "managed_turn", "approval"])
        self.assertEqual([r["parent_run_id"] for r in runs],
                         [None, runs[0]["id"], runs[1]["id"], runs[2]["id"], runs[1]["id"]])
        self.assertTrue(all(r["trace_id"] == root.id and r["inputs"]["schema_version"] == 2
                            and r["inputs"]["purpose"] for r in runs))
        self.assertEqual(runs[3]["run_type"], "llm")
        self.assertEqual(runs[3]["dotted_order"].count("."), 3)
        updates = {c.args[0]: c.kwargs for c in self.client.update_run.call_args_list}
        self.assertEqual(updates[root.id]["outputs"]["outcome"], "cancelled")
        self.assertEqual(updates[page.id]["parent_run_id"], root.id)
        self.assertEqual(updates[root.id]["status"], "cancelled")
        self.assertEqual(updates[runs[4]["id"]]["outputs"]["outcome"], "cancelled")
        self.assertTrue(all(set(u["outputs"]) == {"outcome", "duration_ms", "result_description"} for u in updates.values()))
        self.client.close.assert_called_once()

    def test_remote_start_failure_does_not_execute_operation(self):
        self.client.create_run.side_effect = RuntimeError(self.secret)
        with self.fake_client():
            with self.assertRaises(telemetry.TelemetryError) as ctx:
                with telemetry.required_trace("application"):
                    self.fail("untraced operation executed")
        self.assertNotIn(self.secret, str(ctx.exception))
        self.client.close.assert_called_once()

    def test_sdk_http_failure_reports_status_without_response_text(self):
        # Exercise the SDK's actual exception wrapping and workspace selection.
        from requests import Response
        workspace = "e0a3d4eb-557b-43c7-93f0-9f8b268068ac"
        for status, hint in ((401, "LANGSMITH_API_KEY"), (403, "LANGSMITH_WORKSPACE_ID"),
                             (400, "workspace/project"), (404, "LANGSMITH_ENDPOINT")):
            with self.subTest(status=status):
                response = Response()
                response.status_code = status
                response._content = b'{"error":"org_scoped_key_requires_workspace","secret":"private-value"}'
                response.url = "https://api.smith.langchain.com/runs?private-value"
                with (
                    patch.dict(os.environ, {"LANGSMITH_API_KEY": "synthetic-key",
                                            "LANGSMITH_PROJECT": "synthetic-test",
                                            "LANGSMITH_WORKSPACE_ID": workspace}, clear=True),
                    patch("requests.Session.request", return_value=response) as request,
                ):
                    with self.assertRaises(telemetry.TelemetryError) as ctx:
                        telemetry.check_connection()
                message = str(ctx.exception)
                self.assertIn(f"HTTP {status}", message)
                self.assertIn(hint, message)
                self.assertNotIn("private-value", message)
                self.assertNotIn("synthetic-key", message)
                self.assertEqual(request.call_args.kwargs["headers"].get("X-Tenant-Id"), workspace)

    def test_network_failure_categories_are_sanitized_and_fail_closed(self):
        from requests.exceptions import ConnectionError, ReadTimeout, SSLError
        for exception, hint in ((ConnectionError, "Connection failed"),
                                (ReadTimeout, "timed out"), (SSLError, "TLS verification")):
            with self.subTest(exception=exception):
                self.client.create_run.side_effect = exception(self.secret)
                with self.fake_client(), self.assertRaises(telemetry.TelemetryError) as ctx:
                    telemetry.check_connection()
                self.assertIn(hint, str(ctx.exception))
                self.assertNotIn(self.secret, str(ctx.exception))

    def test_child_finish_error_identifies_stage_before_browser_launch(self):
        self.client.update_run.side_effect = [RuntimeError(self.secret), None]
        with self.fake_client(), patch("job_application_agent.approved_executor.launch_chromium") as launch:
            with self.assertRaisesRegex(telemetry.TelemetryError, "Operation: start_confirmation") as ctx:
                tools.prepare_application(Mock(), "https://example.invalid", "model",
                    Path("resume.pdf"), Path("answers"), Path("cache"), ask=lambda _: "START", show=Mock())
            launch.assert_not_called()
        self.assertNotIn(self.secret, str(ctx.exception))

    def test_remote_finish_failure_fails_closed_without_masking_primary_error(self):
        self.client.update_run.side_effect = RuntimeError(self.secret)
        with self.fake_client():
            with self.assertRaisesRegex(telemetry.TelemetryError, "could not finish"):
                with telemetry.required_trace("application"):
                    pass
        output = io.StringIO()
        with self.fake_client(), contextlib.redirect_stderr(output):
            with self.assertRaisesRegex(RuntimeError, "primary"):
                with telemetry.required_trace("application"):
                    raise RuntimeError("primary " + self.secret)
        self.assertNotIn(self.secret, output.getvalue())
        self.assertEqual(self.client.update_run.call_args.kwargs["error"], "operation failed")

    def test_failed_approval_trace_finish_does_not_enter_execution(self):
        self.client.update_run.side_effect = [RuntimeError("network failure"), None]
        action = Mock()
        with self.fake_client():
            with self.assertRaises(telemetry.TelemetryError):
                with telemetry.required_trace("application"):
                    with telemetry.span("approval"):
                        pass
                    with telemetry.span("execution"):
                        action()
        action.assert_not_called()
        self.assertEqual([call.kwargs["name"] for call in self.client.create_run.call_args_list],
                         ["application", "approval"])
        self.assertEqual(self.client.update_run.call_args.kwargs["outputs"]["outcome"], "error")

    def test_live_application_wraps_existing_runner_and_reports_cancellation(self):
        def fake_runner(*args, **kwargs):
            with telemetry.span("discovery"):
                pass
            return False
        show = Mock()
        with self.fake_client(), patch("job_application_agent.approved_executor.prepare_offline", side_effect=fake_runner):
            self.assertFalse(tools.prepare_application(Mock(), "https://example.invalid/" + self.secret,
                                                       "model", Path("private.pdf"), Path("answers"),
                                                       Path("cache"), show=show))
        payload = repr(self.client.create_run.call_args_list) + repr(self.client.update_run.call_args_list)
        self.assertNotIn(self.secret, payload)
        self.assertNotIn("private.pdf", payload)
        self.assertIn("LangSmith trace ID:", show.call_args.args[0])
        self.assertEqual(self.client.update_run.call_args.kwargs["outputs"]["outcome"], "cancelled")

    def test_user_profile_indexing_groups_inputs_before_browser_open(self):
        with tempfile.TemporaryDirectory() as directory:
            resume = Path(directory) / "resume.pdf"
            resume.write_bytes(b"%PDF synthetic fixture")
            answers = Path(directory) / "answers.json"
            cache = Path(directory) / "cache.json"
            with (
                self.fake_client(),
                patch("playwright.sync_api.sync_playwright", return_value=MagicMock()),
                patch("job_application_agent.approved_executor.load_answers", return_value={}) as load_answers,
                patch("job_application_agent.approved_executor.cached_resume_candidates", return_value={}) as load_resume,
                patch("job_application_agent.approved_executor.launch_chromium") as browser,
                patch("job_application_agent.approved_executor.open_application", return_value=(Mock(), Mock())),
            ):
                self.assertFalse(tools.prepare_application(
                    Mock(), "https://example.invalid", "model", resume, answers, cache,
                    ask=Mock(side_effect=["START", "CANCEL"]), show=Mock(),
                ))
            load_answers.assert_called_once_with(answers)
            load_resume.assert_called_once()
            browser.return_value.close.assert_called_once()

        calls = [call.kwargs for call in self.client.create_run.call_args_list]
        stages = {call["name"]: call for call in calls}
        index = stages["user_profile_indexing"]
        self.assertEqual(index["parent_run_id"], stages["application"]["id"])
        self.assertEqual(stages["answer_load"]["parent_run_id"], index["id"])
        self.assertEqual(stages["resume_read"]["parent_run_id"], index["id"])
        self.assertEqual(stages["browser_open"]["parent_run_id"], stages["application"]["id"])
        self.assertLess(calls.index(index), calls.index(stages["browser_open"]))

    def test_dashboard_worker_produces_required_application_trace(self):
        from job_application_agent.ui_runtime import LocalUI
        from test_local_ui import synthetic_pdf

        def fake_runner(*args, **kwargs):
            with telemetry.span("discovery"):
                pass
            return True

        with tempfile.TemporaryDirectory() as folder:
            service = LocalUI(Path(folder), client_factory=lambda: Mock())
            try:
                service.upload_resume(synthetic_pdf())
                service.confirm_answer({"question": "First name", "answer": "Private applicant",
                    "previous_question": None, "previous_answer": None, "resume_sha256": service.profile.digest()})
                with self.fake_client(), patch("job_application_agent.approved_executor.prepare_offline",
                                               side_effect=fake_runner):
                    service.start({"url": "https://example.invalid/private", "company": "Private company"})
                    deadline = time.monotonic() + 5
                    while service.state()["busy"] and time.monotonic() < deadline:
                        time.sleep(0.01)
                    state = service.state()
                self.assertFalse(state["busy"])
                self.assertEqual(state["applications"][0]["status"], "prepared")
                self.assertEqual([c.kwargs["name"] for c in self.client.create_run.call_args_list],
                                 ["application", "discovery"])
                self.assertIn("LangSmith trace ID:", str(state["run"]["events"]))
                self.assertEqual(state["applications"][0]["runs"][0]["trace_id"],
                                 str(self.client.create_run.call_args_list[0].kwargs["id"]))
                payload = repr(self.client.create_run.call_args_list) + repr(self.client.update_run.call_args_list)
                self.assertNotIn("Private applicant", payload)
                self.assertNotIn("Private company", payload)
                self.assertNotIn("example.invalid", payload)
            finally:
                service.close()

    def test_dashboard_worker_fails_closed_when_trace_cannot_start(self):
        from job_application_agent.ui_runtime import LocalUI
        from test_local_ui import synthetic_pdf
        self.client.create_run.side_effect = RuntimeError(self.secret)
        with tempfile.TemporaryDirectory() as folder:
            service = LocalUI(Path(folder), client_factory=lambda: Mock())
            try:
                service.upload_resume(synthetic_pdf())
                service.confirm_answer({"question": "First name", "answer": "Private applicant",
                    "previous_question": None, "previous_answer": None, "resume_sha256": service.profile.digest()})
                with self.fake_client(), patch("job_application_agent.approved_executor.prepare_offline") as run:
                    service.start({"url": "https://example.invalid/private"})
                    deadline = time.monotonic() + 5
                    while service.state()["busy"] and time.monotonic() < deadline:
                        time.sleep(0.01)
                    state = service.state()
                    run.assert_not_called()
                self.assertFalse(state["busy"])
                self.assertEqual(state["applications"][0]["status"], "failed")
                self.assertIn("Required LangSmith trace could not start", str(state["run"]["events"]))
                self.assertNotIn(self.secret, str(state["run"]["events"]))
            finally:
                service.close()

    def test_fixture_span_and_catalog_do_not_initialize_remote_tracing(self):
        with patch("job_application_agent.telemetry._new_client") as create,              patch("sys.argv", ["agent", "tools"]), contextlib.redirect_stdout(io.StringIO()):
            with telemetry.span("discovery"):
                pass
            self.assertEqual(main(), 0)
            create.assert_not_called()

    def test_sdk_is_configured_for_synchronous_unsampled_private_single_endpoint(self):
        key = "synthetic-key"
        with (
            patch.dict(os.environ, {"LANGSMITH_API_KEY": key, "LANGSMITH_PROJECT": "fake",
                                    "LANGSMITH_TRACING": "false", "LANGSMITH_TRACING_SAMPLING_RATE": "0",
                                    "LANGSMITH_RUNS_ENDPOINTS": '{"https://untrusted.invalid":"secret"}'}, clear=True),
            patch("langsmith.Client") as sdk,
        ):
            client, project = telemetry._new_client()
        self.assertEqual(project, "fake")
        sent = sdk.call_args.kwargs
        self.assertEqual(sent["api_urls"], {telemetry.DEFAULT_ENDPOINT: key})
        self.assertFalse(sent["auto_batch_tracing"])
        self.assertEqual(sent["tracing_sampling_rate"], 1.0)
        self.assertTrue(sent["omit_traced_runtime_info"])
        self.assertFalse(sent["hide_inputs"])
        self.assertFalse(sent["hide_outputs"])
        self.assertTrue(sent["hide_metadata"])

    def test_contract_covers_every_operation_and_rejects_private_payloads(self):
        from job_application_agent.telemetry_schema import CONTRACTS, validate_fields
        self.assertEqual(set(CONTRACTS), set(telemetry.OPERATIONS))
        from pydantic import BaseModel
        for contract in CONTRACTS.values():
            self.assertTrue(issubclass(contract.input_model, BaseModel))
            self.assertTrue(issubclass(contract.output_model, BaseModel))
            json.dumps(contract.input_model.model_json_schema())
            json.dumps(contract.output_model.model_json_schema())
        with self.assertRaises(ValueError):
            validate_fields("application", {"max_pages": None})
        for key, value in (("url", self.secret), ("model", self.secret),
                           ("max_pages", self.secret), ("max_pages", True), ("auto_next", 1)):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_fields("application", {key: value})
        for key, value in (("answer", self.secret), ("failure_reason", self.secret),
                           ("reviewed_page_count", {"value": self.secret})):
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_fields("application", {key: value}, output=True)
        with self.fake_client(), self.assertRaises(ValueError):
            with telemetry.required_trace("application", model=self.secret):
                self.fail("unvalidated input was accepted")
        self.client.create_run.assert_not_called()

    def test_managed_http_400_trace_has_status_not_response_or_session(self):
        from urllib.error import HTTPError
        from job_application_agent.managed import AgentsClient, ManagedError, _run_turn
        client = AgentsClient("private-api-key")
        client._opener = Mock()
        client._opener.open.side_effect = HTTPError("https://private.invalid", 400, self.secret,
                                                    {}, io.BytesIO(b'{"error":{"message":"private-raw-response","param":"input","code":"missing_required_parameter"}}'))
        with self.fake_client(), self.assertRaises(ManagedError):
            with telemetry.required_trace("application"):
                _run_turn(client, {"agent": {"model": "gpt-6-luna", "instructions": self.secret},
                                   "environment": {"type": "none"}}, self.secret, host=None, show=Mock())
        start = self.client.create_run.call_args_list[1].kwargs
        finish = self.client.update_run.call_args_list[0].kwargs
        self.assertEqual(start["inputs"]["model"], "gpt-6-luna")
        self.assertTrue(start["inputs"]["initial_input_stream"])
        self.assertFalse(finish["outputs"]["session_acknowledged"])
        self.assertEqual(finish["outputs"]["http_status"], 400)
        self.assertEqual(finish["outputs"]["api_operation"], "create session")
        self.assertEqual(finish["outputs"]["failure_reason"], "api_http_error")
        self.assertEqual(finish["outputs"]["api_error_parameter"], "input")
        self.assertEqual(finish["outputs"]["api_error_code"], "missing_required_parameter")
        self.assertEqual(finish["error"], "operation failed: api_http_error")
        payload = repr(self.client.mock_calls)
        for private in (self.secret, "private-api-key", "private-raw-response", "private.invalid"):
            self.assertNotIn(private, payload)

    def test_invalid_endpoint_fails_without_client(self):
        with (
            patch.dict(os.environ, {"LANGSMITH_API_KEY": "fake",
                                    "LANGSMITH_ENDPOINT": "https://untrusted.invalid"}, clear=True),
            patch("langsmith.Client") as sdk,
        ):
            with self.assertRaisesRegex(telemetry.TelemetryError, "LANGSMITH_ENDPOINT"):
                telemetry.check_connection()
            sdk.assert_not_called()

    def test_sdk_application_serialization_excludes_business_inputs(self):
        from langsmith import Client
        with (
            patch.dict(os.environ, {"LANGSMITH_API_KEY": "synthetic-key"}, clear=True),
            patch.object(Client, "request_with_retries", return_value=Mock()) as request,
            patch("job_application_agent.approved_executor.prepare_offline", return_value=True),
        ):
            tools.prepare_application(Mock(), "https://private.invalid/" + self.secret,
                                      "private-model-id", Path("private-resume.pdf"),
                                      Path("private-answers.json"), Path("private-cache.json"),
                                      max_pages=7, browser="chrome", show=Mock())
        calls = [c for c in request.call_args_list if "/runs" in c.args[1]]
        start, finish = [json.loads(c.kwargs["request_kwargs"]["data"]) for c in calls]
        self.assertEqual(start["inputs"]["max_pages"], 7)
        self.assertEqual(start["inputs"]["browser"], "chrome")
        self.assertEqual(start["inputs"]["model"], "other")
        self.assertTrue(finish["outputs"]["preparation_completed"])
        self.assertFalse(finish["outputs"]["submission_verified"])
        for private in (self.secret, "private.invalid", "private-model-id", "private-resume.pdf",
                        "private-answers.json", "private-cache.json", "synthetic-key"):
            self.assertNotIn(private, json.dumps([start, finish]))

    def test_sdk_actual_serialization_has_no_runtime_or_input_values(self):
        # Exercise the installed SDK's POST/PATCH preparation, not just a mocked
        # Client facade. Intercept its transport before any network activity.
        from langsmith import Client
        with (
            patch.dict(os.environ, {"LANGSMITH_API_KEY": "synthetic-key",
                                    "LANGSMITH_PROJECT": "synthetic-test", "LANGSMITH_TRACING": "false",
                                    "LANGSMITH_TRACING_SAMPLING_RATE": "0"}, clear=True),
            patch.object(Client, "request_with_retries", return_value=Mock()) as request,
        ):
            telemetry.check_connection()
        trace_calls = [c for c in request.call_args_list if "/runs" in c.args[1]]
        self.assertEqual([c.args[0] for c in trace_calls], ["POST", "POST", "PATCH", "POST", "PATCH", "PATCH"])
        payloads = [json.loads(c.kwargs["request_kwargs"]["data"]) for c in trace_calls]
        start, child, child_finish, cancelled, cancelled_finish, finish = payloads
        for posted, patched in ((start, finish), (child, child_finish), (cancelled, cancelled_finish)):
            self.assertEqual(posted["id"], patched["id"])
            self.assertEqual(posted["trace_id"], patched["trace_id"])
            self.assertEqual(posted["parent_run_id"], patched["parent_run_id"])
            self.assertEqual(posted["dotted_order"], patched["dotted_order"])
        self.assertEqual(child_finish["parent_run_id"], start["id"])
        self.assertEqual(cancelled_finish["outputs"]["outcome"], "cancelled")
        self.assertEqual(start["inputs"]["schema_version"], 2)
        self.assertTrue(start["inputs"]["synthetic"])
        self.assertTrue(child["inputs"]["confirmation_required"])
        self.assertTrue(child_finish["outputs"]["approved"])
        self.assertEqual(cancelled_finish["outputs"]["decision"], "cancel")
        self.assertTrue(finish["outputs"]["nested_writes_verified"])
        self.assertNotIn("runtime", start.get("extra", {}))
        self.assertEqual(finish["outputs"]["outcome"], "ok")
        self.assertNotIn("synthetic-key", json.dumps([start, finish]))
