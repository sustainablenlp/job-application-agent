"""Offline contract tests for approved local Workday setup."""
from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from job_application_agent.discovery import FormSchema, RepeatSection, Field, LocatorCandidate
from job_application_agent.managed import ManagedError
from job_application_agent.workday_sections import prepare_repeated_sections, prepare_resume_upload


class WorkdaySectionTests(unittest.TestCase):
    def setUp(self):
        self.page, self.context = Mock(), Mock()
        self.host = "example.wd1.myworkdayjobs.com"
        self.schema = FormSchema(f"https://{self.host}/apply", (), ats="workday",
                                 repeat_sections=(RepeatSection("experience", "Work Experience", "#add", ("1",)),))
        self.page.locator.return_value.count.return_value = 1
        self.page.locator.return_value.element_handle.return_value.evaluate.return_value = True
        self.show = Mock()

    def test_only_add_missing_row_and_preserve_identity_order(self):
        expanded = replace(self.schema, repeat_sections=(replace(self.schema.repeat_sections[0], rows=("1", "2")),))
        with patch("job_application_agent.workday_sections._current", side_effect=[self.schema, expanded, expanded]):
            result, identities = prepare_repeated_sections(
                self.context, self.page, self.host, self.schema, {}, evidence_tools=None,
                ask=Mock(return_value="Company A\nCompany B"), show=self.show)
        self.assertEqual(result, expanded)
        self.assertEqual(identities, {("experience", "1"): "Company A", ("experience", "2"): "Company B"})
        self.page.locator.return_value.element_handle.return_value.click.assert_called_once()

    def test_skip_or_cancel_has_no_add_click(self):
        for response in ("", "CANCEL"):
            with self.subTest(response=response):
                if response == "CANCEL":
                    with self.assertRaises(ManagedError):
                        prepare_repeated_sections(self.context, self.page, self.host, self.schema, {},
                                                  evidence_tools=None, ask=lambda _: response, show=self.show)
                else:
                    _, identities = prepare_repeated_sections(self.context, self.page, self.host, self.schema, {},
                                                              evidence_tools=None, ask=lambda _: response, show=self.show)
                    self.assertEqual(identities, {})
        self.page.locator.assert_not_called()

    def test_different_section_changes_stop_without_retry(self):
        original = replace(self.schema, repeat_sections=self.schema.repeat_sections +
                           (RepeatSection("education", "Education", "#edu", ("1",)),))
        changed = replace(original, repeat_sections=(replace(original.repeat_sections[0], rows=("1", "2")),
                                                    replace(original.repeat_sections[1], rows=("1", "2"))))
        with patch("job_application_agent.workday_sections._current", side_effect=[original, changed]):
            with self.assertRaisesRegex(ManagedError, "exactly one identifiable"):
                prepare_repeated_sections(self.context, self.page, self.host, original, {},
                                          evidence_tools=None, ask=lambda _: "A\nB", show=self.show)
        self.page.locator.return_value.element_handle.return_value.click.assert_called_once()

    def test_existing_or_declined_resume_never_opens_network(self):
        field = Field("f001", "file", "Resume/CV", "", "", False, False,
                      LocatorCandidate("#resume", 0, 1), (), False, upload_mode="online")
        for existing in (False, True):
            schema = replace(self.schema, fields=(replace(field, attachment_listed=existing),))
            with patch("job_application_agent.online_handoff.native_http_window") as window:
                ask = Mock(return_value="SKIP")
                self.assertEqual(prepare_resume_upload(self.context, self.page, self.host, schema, b"%PDF",
                                                       ask=ask, show=self.show), schema)
                window.assert_not_called()
                if existing:
                    ask.assert_not_called()
        self.page.locator.assert_not_called()
