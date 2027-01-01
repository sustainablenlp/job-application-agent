"""Smoke coverage for the module entry point."""

import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from job_application_agent.__main__ import main


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        # Live CLI dispatch tests use a fake synchronous LangSmith transport.
        # Required-credential/failure behavior is tested separately.
        self.telemetry_client = Mock()
        patcher = patch("job_application_agent.telemetry._new_client",
                        return_value=(self.telemetry_client, "synthetic-test"))
        self.telemetry_factory = patcher.start()
        self.addCleanup(patcher.stop)

    def test_module_launches_and_prints_help(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "job_application_agent"],
            check=True,
            capture_output=True,
            text=True,
        )

        self.assertIn("usage: job-application-agent", result.stdout)

    def test_demo_requires_confirmation_before_api(self) -> None:
        with (
            patch("sys.argv", ["agent", "demo", "https://test.example.com/application.html"]),
            patch("builtins.input", return_value="no"),
            patch("builtins.print") as show,
            patch("job_application_agent.__main__.AgentsClient") as client,
        ):
            self.assertEqual(main(), 1)
            client.assert_not_called()
            show.assert_any_call("Demo cancelled.")
            self.telemetry_client.create_run.assert_called_once()

    def test_model_default_and_override_precedence(self) -> None:
        url = "https://test.example.com/application.html"
        cases = [
            (["draft", url], "draft_plan"),
            (["inspect", url], "run_browser"),
            (["demo", url], "run_demo"),
            (["demo-local"], "run_demo"),
        ]
        for args, function in cases:
            for environment, flags, expected in [
                ({}, [], "gpt-6-luna"),
                ({"OPENAI_AGENT_MODEL": "gpt-6.2-sol"}, [], "gpt-6.2-sol"),
                ({"OPENAI_AGENT_MODEL": "gpt-6.2-sol"}, ["--model", "gpt-6-astra"], "gpt-6-astra"),
            ]:
                with (
                    self.subTest(args=args, environment=environment, flags=flags),
                    patch.dict(os.environ, environment, clear=True),
                    patch("sys.argv", ["agent", *args, *flags]),
                    patch("builtins.input", return_value="TEST"),
                    patch("builtins.print"),
                    patch("job_application_agent.__main__.AgentsClient"),
                    patch(f"job_application_agent.__main__.{function}") as operation,
                ):
                    self.assertEqual(main(), 0)
                    operation.assert_called_once()
                    self.assertEqual(operation.call_args.args[2], expected)

    def test_agents_check_uses_synthetic_evidence_and_required_trace(self):
        with (
            patch("sys.argv", ["agent", "agents-check", "--model", "model"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("job_application_agent.tools.search_semantic_evidence",
                  return_value={"resume": [{"id": "r001"}], "answers": []}) as search,
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 0)
        self.telemetry_client.create_run.assert_called_once()
        client.assert_called_once()
        self.assertEqual(search.call_args.args[0], {"section_skills": ["Python"]})
        self.assertEqual(search.call_args.kwargs["model"], "model")
        self.assertEqual(search.call_args.kwargs["ask"]("synthetic"), "SEARCH")
        show.assert_any_call("Agents API semantic search verified.")

    def test_semantic_evidence_cli_is_explicitly_managed(self):
        with (
            patch("sys.argv", ["agent", "applicant-evidence", "--resume", "resume.pdf", "--answers", "answers.json",
                               "--query", "backend", "--semantic-search"]),
            patch("job_application_agent.applicant_tools.cached_resume_candidates", return_value={"section_skills": ["Python"]}),
            patch("job_application_agent.applicant_tools.load_answers", return_value={}),
            patch("job_application_agent.semantic_evidence._run_turn", return_value='{"resume":["r001"],"answers":[]}') as turn,
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("builtins.input", return_value="SEARCH"),
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 0)
            client.assert_called_once()
            turn.assert_called_once()
            self.assertIn("semantic_candidate", show.call_args.args[0])
            self.assertIn("Python", show.call_args.args[0])

    def test_semantic_evidence_cli_requires_opt_in(self):
        with (
            patch("sys.argv", ["agent", "applicant-evidence", "--resume", "resume.pdf",
                               "--answers", "answers.json", "--query", "backend"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
        ):
            with self.assertRaises(SystemExit) as ctx:
                main()
            self.assertEqual(ctx.exception.code, 2)
            client.assert_not_called()

    def test_plain_evidence_cli_never_creates_client(self):
        with (
            patch("sys.argv", ["agent", "applicant-evidence", "--resume", "resume.pdf", "--answers", "answers.json"]),
            patch("job_application_agent.applicant_tools.cached_resume_candidates", return_value={"section_skills": ["Python"]}),
            patch("job_application_agent.applicant_tools.load_answers", return_value={}),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("builtins.print"),
        ):
            self.assertEqual(main(), 0)
            client.assert_not_called()

    def test_prepare_offline_page_limit_forwarded(self):
        args = ["agent", "prepare-offline", "https://example.com/application",
                "--resume", "resume.pdf", "--answers", "answers.json", "--max-pages", "3", "--browser", "chrome"]
        with (
            patch("sys.argv", args),
            patch("job_application_agent.__main__.AgentsClient"),
            patch("job_application_agent.approved_executor.prepare_offline", return_value=True) as prepare,
        ):
            self.assertEqual(main(), 0)
            self.assertEqual(prepare.call_args.kwargs["max_pages"], 3)
            self.assertEqual(prepare.call_args.kwargs["browser"], "chrome")

    def test_invalid_page_limit_stops_before_client_creation(self):
        with (
            patch("sys.argv", ["agent", "prepare-offline", "https://example.com/application",
                               "--resume", "resume.pdf", "--answers", "answers.json", "--max-pages", "11"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("builtins.print"),
        ):
            self.assertEqual(main(), 1)
            client.assert_not_called()

    def test_upload_receipt_config_forwarded(self):
        from pathlib import Path
        args = ["agent", "prepare-offline", "https://example.com/application",
                "--resume", "resume.pdf", "--answers", "answers.json",
                "--allow-post-path", "/api/upload", "--upload-receipt", "receipt.json"]
        with (
            patch("sys.argv", args),
            patch("job_application_agent.__main__.AgentsClient"),
            patch("job_application_agent.approved_executor.prepare_offline", return_value=True) as prepare,
        ):
            self.assertEqual(main(), 0)
            self.assertEqual(prepare.call_args.kwargs["upload_receipt"], Path("receipt.json"))

    def test_evaluate_does_not_create_managed_client_by_default(self):
        with (
            patch("sys.argv", ["agent", "evaluate", "--split", "holdout", "--check"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 0)
            client.assert_not_called()
            self.assertIn('"gate_passed": true', show.call_args.args[0])
            self.telemetry_factory.assert_not_called()

    def test_evaluation_gate_failure_has_nonzero_exit(self):
        with (
            patch("sys.argv", ["agent", "evaluate", "--check"]),
            patch("job_application_agent.evaluation.private_mappings", return_value={}),
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 1)
            self.assertIn('"gate_passed": false', show.call_args.args[0])

    def test_prompt_experiment_requires_explicit_managed_flag(self):
        with (
            patch("sys.argv", ["agent", "experiment-prompts"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("sys.stderr"),
        ):
            with self.assertRaises(SystemExit) as exc:
                main()
            self.assertEqual(exc.exception.code, 2)
            client.assert_not_called()

    def test_prompt_experiment_cli(self):
        with (
            patch("sys.argv", ["agent", "experiment-prompts", "--managed", "--model", "model",
                               "--candidate", "reference-first-v1", "--repeats", "1"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("job_application_agent.prompt_experiment.run_prompt_experiment",
                  return_value={"decision": "candidate_for_review"}) as experiment,
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 0)
            experiment.assert_called_once_with(client=client.return_value, model="model",
                                               candidates=["reference-first-v1"], repeats=1)
            self.assertIn("candidate_for_review", show.call_args.args[0])

    def test_gepa_search_requires_explicit_api_usage_and_reflection_model(self):
        for args in (["agent", "optimize-prompts", "--reflection-model", "teacher"],
                     ["agent", "optimize-prompts", "--managed"]):
            with (
                self.subTest(args=args), patch("sys.argv", args), patch("sys.stderr"),
                patch("job_application_agent.__main__.AgentsClient") as client,
            ):
                with self.assertRaises(SystemExit):
                    main()
                client.assert_not_called()

    def test_gepa_cli_dispatch(self):
        with (
            patch("sys.argv", ["agent", "optimize-prompts", "--managed", "--model", "student",
                               "--reflection-model", "teacher", "--max-metric-calls", "12",
                               "--max-reflection-calls", "2", "--repeats", "1"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("job_application_agent.gepa_optimizer.run_gepa_experiment",
                  return_value={"decision": "candidate_for_review"}) as optimize,
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 0)
            optimize.assert_called_once_with(client=client.return_value, model="student", reflection_model="teacher",
                                             max_metric_calls=12, max_reflection_calls=2, repeats=1)
            self.assertIn("candidate_for_review", show.call_args.args[0])

    def test_capture_feedback_is_explicit_opt_in(self):
        for flag in ([], ["--capture-feedback"]):
            with (
                self.subTest(flag=flag),
                patch("sys.argv", ["agent", "prepare-offline", "https://example.org", "--resume", "resume.pdf",
                                   "--answers", "answers.json", *flag]),
                patch("job_application_agent.__main__.AgentsClient"),
                patch("job_application_agent.approved_executor.prepare_offline", return_value=True) as prepare,
            ):
                self.assertEqual(main(), 0)
                self.assertEqual(prepare.call_args.kwargs["capture_feedback"], bool(flag))

    def test_review_feedback_is_local_and_rejects_invalid_report(self):
        with (
            patch("sys.argv", ["agent", "review-feedback", "feedback.json"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("job_application_agent.feedback_capture.load_report", side_effect=ValueError("Invalid structural feedback.")),
            patch("sys.stderr"),
        ):
            self.assertEqual(main(), 1)
            client.assert_not_called()

    def test_catalog_and_auto_next_dispatch(self):
        with (
            patch("sys.argv", ["agent", "tools"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("builtins.print") as show,
        ):
            self.assertEqual(main(), 0)
            client.assert_not_called()
            self.assertIn("click_next_offline", show.call_args.args[0])
        args = ["agent", "prepare-offline", "https://example.com/application", "--resume", "resume.pdf",
                "--answers", "answers.json", "--max-pages", "2", "--auto-next"]
        with (
            patch("sys.argv", args),
            patch("job_application_agent.__main__.AgentsClient"),
            patch("job_application_agent.approved_executor.prepare_offline", return_value=True) as prepare,
        ):
            self.assertEqual(main(), 0)
            self.assertTrue(prepare.call_args.kwargs["auto_next"])
        with (
            patch("sys.argv", args + ["--allow-post-path", "/api/save"]),
            patch("job_application_agent.__main__.AgentsClient") as client,
            patch("builtins.print"),
        ):
            self.assertEqual(main(), 1)
            client.assert_not_called()

    def test_application_cli_semantic_search_default_and_opt_out(self):
        for flags, expected in [([], True), (["--no-semantic-search"], False), (["--semantic-search"], True)]:
            with (
                self.subTest(flags=flags),
                patch("sys.argv", ["agent", "prepare-offline", "https://jobs.example.com/app",
                    "--resume", "resume.pdf", "--answers", "answers.json", *flags]),
                patch("job_application_agent.__main__.AgentsClient"),
                patch("job_application_agent.tools.prepare_application", return_value=True) as prepare,
            ):
                self.assertEqual(main(), 0)
                self.assertEqual(prepare.call_args.kwargs["semantic_search"], expected)
