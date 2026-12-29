import json
import tempfile
import unittest
from pathlib import Path
from job_application_agent.answer_memory import remember_answers, merge_reviewed_answers


class AnswerMemoryTests(unittest.TestCase):
    def test_save_and_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "answers.json"
            baseline = {"willing to relocate": "No", "other": None}
            path.write_text(json.dumps(baseline))
            self.assertTrue(remember_answers(path, baseline,
                {"Are you willing to relocate?": "Yes", "Salary": "100"},
                ask=lambda _: "SAVE", show=lambda _: None))
            self.assertEqual(json.loads(path.read_text()),
                {"Are you willing to relocate?": "Yes", "other": None})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_automatic_memory_saves_new_and_null_questions_without_overwriting_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "answers.json"
            baseline = {"willing to relocate": "No", "Languages": None}
            path.write_text(json.dumps(baseline))
            self.assertTrue(remember_answers(path, baseline, {
                "Are you willing to relocate?": "Yes", "Languages": "English",
                "Technical experience": "Python\nSQL", "Salary": "100",
            }, automatic=True, ask=lambda _: self.fail("Unexpected SAVE prompt"), show=lambda _: None))
            self.assertEqual(json.loads(path.read_text()), {
                "willing to relocate": "No", "Languages": "English", "Technical experience": "Python\nSQL"
            })
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_default_skip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "answers.json"
            path.write_text("{}")
            self.assertFalse(remember_answers(path, {}, {"willing to relocate": "Yes"},
                ask=lambda _: "", show=lambda _: None))
            self.assertEqual(path.read_text(), "{}")

    def test_changed_bank_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "answers.json"
            path.write_text('{"other":"new"}')
            with self.assertRaises(ValueError):
                remember_answers(path, {}, {"willing to relocate": "Yes"},
                    ask=lambda _: "SAVE", show=lambda _: None)
            self.assertEqual(json.loads(path.read_text()), {"other": "new"})


    def test_repeated_page_confirmations_must_agree(self):
        self.assertEqual(merge_reviewed_answers([
            {"willing to relocate": "Yes", "Preferred work arrangement": "Remote", "Salary": "100"},
            {"Are you willing to relocate?": "No", "Work arrangement preference": "Remote"},
        ]), {"Preferred work arrangement": "Remote"})

    def test_new_exact_question_and_nonportable_filter(self):
        eligible = merge_reviewed_answers([
            {"What languages do you speak?": "English", "C++ experience?": "Yes",
             "Current salary?": "100", "Will you require sponsorship?": "No",
             "Why this company?": "Great", "Password": "private"},
            {" what languages do you speak? ": "English", "C# experience?": "No"},
        ])
        self.assertEqual(eligible, {"What languages do you speak?": "English",
                                    "C++ experience?": "Yes", "C# experience?": "No"})
        self.assertEqual(merge_reviewed_answers([
            {"What languages do you speak?": "English"}, {"WHAT LANGUAGES DO YOU SPEAK?": "French"},
        ]), {})
