import unittest
from job_application_agent.evidence_matching import resolve_answer


class EvidenceMatchingTests(unittest.TestCase):
    def test_alias_provenance(self):
        evidence = resolve_answer({"Are you willing to relocate?": "No"}, "Willing to relocate")
        self.assertEqual(evidence.value, "No")
        self.assertEqual(evidence.source_question, "Are you willing to relocate?")
        self.assertEqual(evidence.match, "curated_alias")

    def test_exact(self):
        self.assertEqual(resolve_answer({"Preferred work arrangement": "Hybrid"},
                                       "Preferred work arrangement?").match, "exact")

    def test_conflict_and_null(self):
        for value in (None, "Yes"):
            self.assertIsNone(resolve_answer({"Willing to relocate": "No",
                "Are you willing to relocate?": value}, "Willing to relocate"))

    def test_sensitive_questions_not_equated(self):
        self.assertIsNone(resolve_answer({"Do you require sponsorship now?": "No"},
                                         "Will you require sponsorship in the future?"))

    def test_unknown_not_guessed(self):
        self.assertIsNone(resolve_answer({"Willing to relocate": "Yes"}, "Willing to travel?"))
