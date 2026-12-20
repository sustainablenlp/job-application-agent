"""Structural feedback must never persist raw evidence or grant capabilities."""
import copy
import json
from pathlib import Path
import stat
import tempfile
import unittest
from unittest.mock import Mock, patch

from job_application_agent.approved_executor import execute_offline, prepare_offline, prepare_pages
from job_application_agent.discovery import Field, FormSchema, LocatorCandidate, Option
from job_application_agent.discovered_planning import Mapping, parse_discovered_plan
from job_application_agent.feedback_capture import (
    FeedbackCapture, load_report, review_and_save, save_report, summarize_report, validate_report,
)
from job_application_agent.managed import ManagedError
from job_application_agent.human_evidence import resolve_required

URL = "https://jobs.example.com/private-job-123?token=private-token"
MARKER = "PRIVATE_PERSONAL_VALUE"
SELECTOR = 'input[id="PRIVATE_SELECTOR"]'
FIELD_ID = "PRIVATE_FIELD_ID"


def field(field_id=FIELD_ID, *, kind="text", label="PRIVATE_LABEL", required=True, disabled=False,
          locator=LocatorCandidate(SELECTOR, 0, 1), options=(), truncated=False):
    return Field(field_id, kind, label, "PRIVATE_NAME", "PRIVATE_GROUP", required, disabled,
                 locator, options, truncated)


def schema(*fields, blockers=(), ats="workday"):
    return FormSchema(URL, tuple(fields or (field(),)), blockers=blockers,
                      human_handoff=True, notices=("PRIVATE_NOTICE",), ats=ats)


def draft(client, form, model, *, permitted, show):
    return parse_discovered_plan(json.dumps({"actions": [
        {"field": f.id, "action": permitted[f.id].action if f.id in permitted else "skip",
         "profile_key": permitted[f.id].profile_key if f.id in permitted else None}
        for f in form.fields
    ]}), form, permitted=permitted)


class FeedbackTests(unittest.TestCase):
    def basic(self):
        capture = FeedbackCapture()
        page = capture.start_page()
        page.discovered(schema(), "complete")
        capture.phase("mapping")
        page.mapped({})
        capture.phase("resolution")
        return capture, page

    def assert_private_free(self, report):
        raw = json.dumps(report)
        for text in (MARKER, "PRIVATE_LABEL", FIELD_ID, "PRIVATE_SELECTOR", "PRIVATE_NAME",
                     "PRIVATE_GROUP", "PRIVATE_NOTICE", "private-job-123", "private-token",
                     "jobs.example.com", "configured_answer", "PRIVATE_EXCEPTION"):
            self.assertNotIn(text, raw)

    def test_capture_human_resolution_and_safe_summary(self):
        capture, page = self.basic()
        result = resolve_required(schema(), {}, ask=Mock(return_value=MARKER), show=Mock(),
                                  observe=page.resolved)
        self.assertEqual(result[FIELD_ID].value, MARKER)
        capture.phase("planning")
        page.planned(draft(Mock(), schema(), "model", permitted=result, show=Mock()))
        capture.phase("approval")
        report = capture.finish("cancelled")
        self.assert_private_free(report)
        validate_report(report)
        f = report["pages"][0]["fields"][0]
        self.assertEqual((f["initial_action"], f["resolution"], f["resolved_action"]),
                         ("none", "supplied", "fill"))
        self.assertEqual(f["execution"], "not_attempted")
        self.assertEqual(summarize_report(report)["human_supplied"], 1)
        self.assertEqual(summarize_report(report)["required_still_unmapped"], 0)
        self.assertEqual(report["pages"][0]["stage"], "approval")

    def test_resolution_records_unavailable_invalid_and_blank_without_values(self):
        form = schema(field("one", label="PRIVATE_A", kind="file"),
                      field("two", label="PRIVATE_B", kind="select", options=(Option("PRIVATE_OPTION", False),)),
                      field("three", label="PRIVATE_C"))
        capture = FeedbackCapture()
        page = capture.start_page()
        page.discovered(form, "complete")
        capture.phase("mapping")
        page.mapped({})
        capture.phase("resolution")
        self.assertEqual(resolve_required(form, {}, ask=Mock(side_effect=[MARKER, ""]), show=Mock(),
                                          observe=page.resolved), {})
        report = capture.finish("cancelled")
        self.assertEqual([f["resolution"] for f in report["pages"][0]["fields"]],
                         ["ineligible", "invalid", "skipped"])
        self.assertNotIn("PRIVATE_OPTION", json.dumps(report))
        self.assert_private_free(report)

    def test_unknown_browser_kinds_and_ats_are_not_copied(self):
        capture = FeedbackCapture()
        page = capture.start_page()
        page.discovered(schema(field(kind="PRIVATE_UNKNOWN_KIND"), ats="PRIVATE_UNKNOWN_SITE"), "complete")
        report = capture.finish("failed")
        self.assertEqual(report["pages"][0]["ats"], "other")
        self.assertEqual(report["pages"][0]["fields"][0]["kind"], "other")
        self.assertNotIn("PRIVATE_UNKNOWN", json.dumps(report))

    def test_incomplete_discovery_has_no_fields(self):
        capture = FeedbackCapture()
        page = capture.start_page()
        page.discovered(schema(blockers=("PRIVATE_EXCEPTION",)), "incomplete")
        report = capture.finish("failed")
        validate_report(report)
        self.assertEqual(report["pages"][0]["fields"], [])
        self.assert_private_free(report)

    def test_execution_failure_records_progress_not_error_or_verified(self):
        capture, feedback = self.basic()
        form = schema()
        permitted = {FIELD_ID: Mapping("fill", "configured_answer", MARKER)}
        feedback.resolved(FIELD_ID, "supplied", "fill")
        plan = draft(Mock(), form, "model", permitted=permitted, show=Mock())
        feedback.planned(plan)
        capture.phase("execution")
        page = Mock(url=URL)
        locator = page.locator.return_value
        locator.count.return_value = 1
        locator.is_visible.return_value = True
        locator.is_enabled.return_value = True
        locator.input_value.return_value = "PRIVATE_WRONG_VALUE"
        with patch("job_application_agent.approved_executor.inspect_page", return_value=form):
            with self.assertRaises(ManagedError):
                execute_offline(page, form, plan, permitted, b"PRIVATE_PDF", observe=feedback.execution)
        report = capture.finish("failed")
        validate_report(report)
        self.assertEqual(report["pages"][0]["fields"][0]["execution"], "verification_started")
        self.assertEqual(summarize_report(report)["attempted_not_verified"], 1)
        self.assertEqual(summarize_report(report)["locally_verified"], 0)
        self.assert_private_free(report)
        self.assertNotIn("PRIVATE_WRONG_VALUE", json.dumps(report))

    def test_strict_file_roundtrip_and_no_overwrite(self):
        capture, _ = self.basic()
        report = capture.finish("cancelled")
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / "feedback"
            path = save_report(report, directory=directory)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(load_report(path), report)
            self.assertEqual(len(list(directory.iterdir())), 1)
            with patch("job_application_agent.feedback_capture.uuid4",
                       return_value=Mock(hex=path.stem.removeprefix("feedback-"))):
                with self.assertRaises(FileExistsError):
                    save_report(report, directory=directory)
            self.assertEqual(load_report(path), report)
            self.assertEqual(len(list(directory.iterdir())), 1)

    def test_symlink_output_rejected(self):
        capture, _ = self.basic()
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            real.mkdir()
            link = Path(tmp) / "feedback"
            link.symlink_to(real, target_is_directory=True)
            with self.assertRaises(ValueError):
                save_report(capture.finish("cancelled"), directory=link)
            self.assertEqual(list(real.iterdir()), [])

    def test_tampered_feedback_cannot_echo_free_text_or_be_loaded(self):
        capture, _ = self.basic()
        report = capture.finish("cancelled")
        for key, value in (("kind", MARKER), ("required", 1), ("ordinal", 999),
                           ("label", MARKER), ("execution", "verified")):
            bad = copy.deepcopy(report)
            bad["pages"][0]["fields"][0][key] = value
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Invalid structural"):
                validate_report(bad)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.json"
            for raw in (json.dumps({**report, "operator_issue": MARKER}),
                        '{"version":1,"version":1}', 'x' * 2_000_001):
                path.write_text(raw)
                with self.assertRaisesRegex(ValueError, "Unable to read a valid") as exc:
                    load_report(path)
                self.assertNotIn(MARKER, str(exc.exception))

    def test_explicit_preview_and_consent_only(self):
        capture, _ = self.basic()
        shown = Mock()
        with patch("job_application_agent.feedback_capture.save_report") as save:
            self.assertIsNone(review_and_save(capture, "cancelled",
                                              ask=Mock(side_effect=[MARKER, ""]), show=shown))
            save.assert_not_called()
            review_and_save(capture, "cancelled",
                            ask=Mock(side_effect=["wrong_mapping", "SAVE FEEDBACK"]), show=shown)
            report = save.call_args.args[0]
            self.assertEqual(report["operator_issue"], "wrong_mapping")
            self.assert_private_free(report)
            self.assertNotIn(MARKER, str(shown.call_args_list))


class WorkflowFeedbackTests(unittest.TestCase):
    def test_multi_page_capture_preserves_reviewed_first_and_rejected_second(self):
        capture = FeedbackCapture()
        first = schema(field(label="PRIVATE_FIRST"))
        second = schema(field(label="PRIVATE_SECOND"))

        def execute(page, form, plan, permitted, pdf, *, observe):
            for action in plan.actions:
                if action.action != "skip":
                    for status in ("attempted", "applied", "verification_started", "verified"):
                        observe(action.field, status)
            return 1

        with (
            patch("job_application_agent.approved_executor.snapshot_after_handoff", side_effect=[first, second]),
            patch("job_application_agent.approved_executor.draft_discovered_plan", side_effect=draft),
            patch("job_application_agent.approved_executor.execute_offline", side_effect=execute) as executed,
            patch("job_application_agent.online_handoff.manual_transition", return_value=True),
        ):
            result = prepare_pages(Mock(), Mock(), Mock(), "jobs.example.com", URL, "model", {}, {}, b"pdf",
                                   max_pages=2, online_paths=(), semantic_search=False,
                                   ask=Mock(side_effect=["RESOLVE", MARKER, "APPROVE", "REVIEWED", "NEXT",
                                                         "RESOLVE", MARKER, "CANCEL"]),
                                   show=Mock(), capture=capture)
        self.assertIsNone(result)
        executed.assert_called_once()
        report = capture.finish("cancelled")
        self.assertEqual([p["outcome"] for p in report["pages"]], ["reviewed", "cancelled"])
        self.assertEqual([p["fields"][0]["execution"] for p in report["pages"]], ["verified", "not_attempted"])
        self.assertEqual(summarize_report(report)["human_supplied"], 2)
        self.assertNotIn(MARKER, json.dumps(report))

    def test_capture_works_after_inner_failure_or_success_and_default_is_off(self):
        args = (Mock(), URL, "model", Path("resume.pdf"), Path("answers.json"), Path("cache.json"))
        capture_seen = None

        def inner(*args, capture=None, **kwargs):
            nonlocal capture_seen
            capture_seen = capture
            if capture is not None:
                capture.start_page()
                capture.browser_closed = True
                raise ManagedError("PRIVATE_EXCEPTION")
            return True

        with (
            patch("job_application_agent.approved_executor._prepare_offline", side_effect=inner),
            patch("job_application_agent.feedback_capture.review_and_save") as review,
        ):
            self.assertTrue(prepare_offline(*args))
            self.assertIsNone(capture_seen)
            review.assert_not_called()
            with self.assertRaisesRegex(ManagedError, "PRIVATE_EXCEPTION"):
                prepare_offline(*args, capture_feedback=True, ask=Mock(), show=Mock())
            self.assertEqual(review.call_args.args, (capture_seen, "failed"))

    def test_interruption_does_not_offer_capture(self):
        def inner(*args, capture, **kwargs):
            capture.start_page()
            raise KeyboardInterrupt
        with (
            patch("job_application_agent.approved_executor._prepare_offline", side_effect=inner),
            patch("job_application_agent.feedback_capture.review_and_save") as review,
        ):
            with self.assertRaises(KeyboardInterrupt):
                prepare_offline(Mock(), URL, "model", Path("resume.pdf"), Path("answers.json"), Path("cache"),
                                capture_feedback=True)
            review.assert_not_called()

    def test_feedback_preview_runs_after_real_wrapper_closes_browser(self):
        from unittest.mock import MagicMock

        with tempfile.TemporaryDirectory() as tmp:
            resume = Path(tmp) / "resume.pdf"
            resume.write_bytes(b"%PDF synthetic fixture")
            browser = Mock()
            playwright = MagicMock()
            playwright.__enter__.return_value.chromium.launch.return_value = browser

            def prepare(*args, capture, **kwargs):
                p = capture.start_page()
                p.discovered(schema(), "incomplete")
                raise ManagedError("PRIVATE_EXCEPTION")

            def review(capture, outcome, **kwargs):
                browser.close.assert_called_once()
                self.assertEqual(outcome, "failed")
                validate_report(capture.finish(outcome))

            with (
                patch("playwright.sync_api.sync_playwright", return_value=playwright),
                patch("job_application_agent.approved_executor.cached_resume_candidates", return_value={}),
                patch("job_application_agent.approved_executor.load_answers", return_value={}),
                patch("job_application_agent.approved_executor.prepare_pages", side_effect=prepare),
                patch("job_application_agent.feedback_capture.review_and_save", side_effect=review) as preview,
            ):
                with self.assertRaises(ManagedError):
                    prepare_offline(Mock(), URL, "model", resume, Path(tmp) / "answers.json",
                                    Path(tmp) / "cache.json", capture_feedback=True,
                                    ask=Mock(side_effect=["START", "CONTINUE"]), show=Mock())
                preview.assert_called_once()

    def test_save_failure_does_not_change_workflow_result(self):
        capture = FeedbackCapture()
        capture.start_page()
        shown = Mock()
        with patch("job_application_agent.feedback_capture.save_report", side_effect=OSError(MARKER)):
            self.assertIsNone(review_and_save(capture, "failed",
                                              ask=Mock(side_effect=["", "SAVE FEEDBACK"]), show=shown))
        self.assertNotIn(MARKER, str(shown.call_args_list))
        self.assertIn("application result is unchanged", shown.call_args.args[0])


    def test_unconfirmed_browser_close_discards_capture(self):
        def inner(*args, capture, **kwargs):
            capture.start_page()
            raise ManagedError("Browser did not close")
        with (
            patch("job_application_agent.approved_executor._prepare_offline", side_effect=inner),
            patch("job_application_agent.feedback_capture.review_and_save") as review,
        ):
            with self.assertRaises(ManagedError):
                prepare_offline(Mock(), URL, "model", Path("resume.pdf"), Path("answers.json"), Path("cache"),
                                capture_feedback=True)
            review.assert_not_called()
