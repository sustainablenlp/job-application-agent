import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from job_application_agent.evidence_tools import EvidenceTools
from job_application_agent.semantic_evidence import LocalSentenceEncoder, TOP_K


class SemanticEvidenceTests(unittest.TestCase):
    def test_nonlexical_retrieval_and_provenance(self):
        vectors = {
            "Built distributed pipelines": [3, 0],
            "Graphic design": [0, 1],
            "Describe your scalable infrastructure work": [2, 1],
            "Backend architecture": [1, 0],
        }
        encoder = Mock(side_effect=lambda texts: [vectors[text] for text in texts])
        tools = EvidenceTools(
            {"section_experience": ["Graphic design", "Built distributed pipelines"],
             "email": ["private@example.com"]},
            {"Describe your scalable infrastructure work": "Worked on confidential project"},
            encode=encoder,
        )
        query = {"query": "Backend architecture"}
        self.assertEqual(tools.call("search_resume", query), [])
        result = tools.call("search_semantic_evidence", query)
        self.assertEqual(result["resume"], [{"section": "section_experience", "line_index": 1,
                                             "text": "Built distributed pipelines", "similarity": 1.0,
                                             "match": "semantic_candidate"}])
        self.assertEqual(result["answers"][0]["source_question"], "Describe your scalable infrastructure work")
        self.assertEqual(result["answers"][0]["value"], "Worked on confidential project")
        self.assertEqual(result["answers"][0]["similarity"], 0.8944)
        # Only the question, not the answer value or extracted contact candidates,
        # is sent to the local encoder; the managed resolver still abstains.
        self.assertEqual(encoder.call_args_list[0].args[0], ["Graphic design", "Built distributed pipelines",
                                                            "Describe your scalable infrastructure work"])
        self.assertIsNone(tools.call("lookup_common_answer", {"question": query["query"]}))
        self.assertEqual(tools.call("search_semantic_evidence", query), result)
        self.assertEqual(encoder.call_count, 3)  # corpus indexed once, query twice

    def test_unresolved_answers_excluded(self):
        encoder = Mock(side_effect=lambda texts: [[1, 0] for _ in texts])
        tools = EvidenceTools({}, {"Are you willing to relocate?": "Yes",
                                   "Willing to relocate": "No", "Salary": None,
                                   "Consent": "  ", "Experience": "Five years"}, encode=encoder)
        result = tools.call("search_semantic_evidence", {"query": "career"})
        self.assertEqual([entry["source_question"] for entry in result["answers"]], ["Experience"])
        self.assertEqual(encoder.call_args_list[0].args[0], ["Experience"])

    def test_bounded_deterministic_ties_and_no_matches(self):
        encoder = Mock(side_effect=lambda texts: [[0, 1] if text == "unrelated" else [1, 0]
                                                  for text in texts])
        tools = EvidenceTools({"section_skills": [f"skill {i}" for i in range(10)]},
                              {f"question {i}": str(i) for i in range(10)}, encode=encoder)
        result = tools.call("search_semantic_evidence", {"query": "related"})
        self.assertEqual([item["line_index"] for item in result["resume"]], list(range(TOP_K)))
        self.assertEqual([item["source_question"] for item in result["answers"]],
                         [f"question {i}" for i in range(TOP_K)])
        self.assertEqual(tools.call("search_semantic_evidence", {"query": "unrelated"}),
                         {"resume": [], "answers": []})

    def test_empty_index_and_unconfigured_search(self):
        encoder = Mock()
        tools = EvidenceTools({"phone": ["private"]}, {"missing": None}, encode=encoder)
        self.assertEqual(tools.call("search_semantic_evidence", {"query": "test"}),
                         {"resume": [], "answers": []})
        encoder.assert_not_called()
        with self.assertRaisesRegex(ValueError, "explicitly configured"):
            EvidenceTools({}, {}).call("search_semantic_evidence", {"query": "test"})
        for query in [" ", "x" * 501, None]:
            with self.assertRaises(ValueError):
                tools.call("search_semantic_evidence", {"query": query})

    def test_invalid_vectors_fail_closed(self):
        for bad in [[], [[0]], [[float("nan")]], [[float("inf")]], [[1], [1]], [[1], [1, 2]]]:
            with self.subTest(bad=bad):
                tools = EvidenceTools({"section_skills": ["one"]}, {}, encode=lambda _: bad)
                with self.assertRaisesRegex(ValueError, "valid local embeddings"):
                    tools.call("search_semantic_evidence", {"query": "test"})
        encoder = Mock(side_effect=[[[1, 0]], [[1]]])
        tools = EvidenceTools({"section_skills": ["one"]}, {}, encode=encoder)
        with self.assertRaisesRegex(ValueError, "dimensions changed"):
            tools.call("search_semantic_evidence", {"query": "test"})

    def test_encoder_is_local_only_and_lazy(self):
        model = Mock()
        model.encode.return_value.tolist.return_value = [[1, 0]]
        factory = Mock(return_value=model)
        with tempfile.TemporaryDirectory() as folder, patch.dict(
                sys.modules, {"sentence_transformers": SimpleNamespace(SentenceTransformer=factory)}):
            encoder = LocalSentenceEncoder(folder)
            factory.assert_not_called()
            self.assertEqual(encoder(["query"]), [[1, 0]])
            self.assertEqual(encoder(["another"]), [[1, 0]])
            factory.assert_called_once_with(str(Path(folder).resolve()), device="cpu", local_files_only=True,
                                            trust_remote_code=False, model_kwargs={"use_safetensors": True})
            model.encode.assert_called_with(["another"], show_progress_bar=False, convert_to_numpy=True)
            model.encode.side_effect = RuntimeError("private error body")
            with self.assertRaisesRegex(ValueError, "Local embedding model failed") as ctx:
                encoder(["query"])
            self.assertNotIn("private error body", str(ctx.exception))
            with self.assertRaisesRegex(ValueError, "existing local directory"):
                LocalSentenceEncoder(Path(folder) / "missing")
