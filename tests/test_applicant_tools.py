import contextlib
import io
import json
import os
import unittest
from unittest.mock import patch

from job_application_agent.applicant_tools import resume_candidates, lookup_answer
from job_application_agent.telemetry import span


class ApplicantToolsTests(unittest.TestCase):
    def test_candidates(self):
        result = resume_candidates("Jane Doe jane@example.com https://example.com")
        self.assertEqual(result["email"], ["jane@example.com"])
        self.assertEqual(result["website_urls"], ["https://example.com"])

    def test_answers(self):
        answers = {"Need sponsorship?": None, "Source?": "Website"}
        self.assertEqual(lookup_answer(answers, " source? "), "Website")
        self.assertIsNone(lookup_answer(answers, "Need sponsorship?"))
        self.assertIsNone(lookup_answer(answers, "Unknown"))

    def test_telemetry_does_not_log_exception(self):
        output = io.StringIO()
        with patch.dict(os.environ, {"JOB_AGENT_TELEMETRY": "1"}):
            with contextlib.redirect_stderr(output):
                with self.assertRaises(ValueError):
                    with span("resume_read"):
                        raise ValueError("private@example.com")
        event = json.loads(output.getvalue())
        self.assertEqual(event["outcome"], "error")
        self.assertNotIn("private@example.com", output.getvalue())
