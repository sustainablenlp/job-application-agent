import unittest
from job_application_agent.evidence_tools import EvidenceTools


class EvidenceToolTests(unittest.TestCase):
    def setUp(self):
        self.tools = EvidenceTools({"section_skills": ["Python, SQL", "Java"],
                                    "section_experience": ["Python engineer"],
                                    "email": ["private@example.com"]},
                                   {"Are you willing to relocate?": "No"})

    def test_answer(self):
        self.assertEqual(self.tools.call("lookup_common_answer",
                         {"question": "Willing to relocate"})["match"], "curated_alias")

    def test_search(self):
        result = self.tools.call("search_resume", {"query": "Python SQL"})
        self.assertEqual(result[0]["text"], "Python, SQL")
        self.assertEqual(len(result), 2)
        self.assertEqual(self.tools.call("search_resume", {"query": "private"}), [])

    def test_invalid_calls(self):
        for name, args in [("unknown", {}), ("search_resume", {}),
                           ("search_resume", {"query": "x", "extra": True}),
                           ("lookup_common_answer", {"question": 1})]:
            with self.assertRaises(ValueError):
                self.tools.call(name, args)

    def test_bad_semantic_result_rejected_without_answer_value(self):
        from unittest.mock import Mock
        tools = EvidenceTools({}, {}, semantic_search=Mock(search=Mock(return_value={
            "resume": [], "answers": [], "unexpected": "PRIVATE_TOKEN"
        })))
        with self.assertRaisesRegex(ValueError, "Invalid tool result") as error:
            tools.call("search_semantic_evidence", {"query": "question"})
        self.assertNotIn("PRIVATE_TOKEN", str(error.exception))
