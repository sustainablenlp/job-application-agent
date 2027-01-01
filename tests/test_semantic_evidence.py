"""Collective semantic evidence is consent-gated, bounded and human-reviewed."""
import io
import json
import unittest
from unittest.mock import Mock, patch

from job_application_agent.managed import AgentsClient, ManagedError
from job_application_agent.prompts import SEMANTIC_EVIDENCE_INSTRUCTIONS
from job_application_agent.semantic_evidence import SemanticEvidenceSearch, MAX_CANDIDATES
from job_application_agent.tools import search_semantic_evidence
from job_application_agent.evidence_tools import EvidenceTools


class SemanticEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.candidates = {"section_skills": ["Python, SQL", "Java"],
                           "email": ["excluded-contact@example.invalid"]}
        self.answers = {"Are you willing to relocate?": "PRIVATE_ANSWER",
                        "Will you require sponsorship in the future?": "No",
                        "Unanswered": None}
        self.client, self.show = Mock(), Mock()
        self.query = "Would you move for this role?"

    @patch("job_application_agent.semantic_evidence._run_turn",
           return_value='{"resume":["r002","r001"],"answers":["q001"]}')
    def test_authorized_managed_search_only_source_references(self, turn):
        result = search_semantic_evidence(self.candidates, self.answers, self.query,
                    client=self.client, model="model", ask=lambda _: "SEARCH", show=self.show)
        self.assertEqual([r["text"] for r in result["resume"]], ["Java", "Python, SQL"])
        self.assertEqual(result["answers"], [{"id": "q001", "value": "PRIVATE_ANSWER",
            "source_question": "Are you willing to relocate?", "match": "semantic_candidate"}])
        client, payload, message = turn.call_args.args
        self.assertIs(client, self.client)
        self.assertEqual(payload["environment"], {"type": "none"})
        self.assertEqual(payload["agent"]["tools"], [])
        self.assertEqual(payload["agent"]["instructions"], SEMANTIC_EVIDENCE_INSTRUCTIONS)
        self.assertFalse(turn.call_args.kwargs["show_output"])
        self.assertIsNone(turn.call_args.kwargs["host"])
        data = json.loads(message)
        self.assertEqual(data["query"], self.query)
        self.assertEqual(len(data["candidates"]), 5)
        self.assertIn("PRIVATE_ANSWER", message)
        self.assertIn("Will you require sponsorship in the future?", message)
        self.assertIn("excluded-contact@example.invalid", message)
        for secret in ("Unanswered",):
            self.assertNotIn(secret, message)
        self.assertIn(message, [c.args[0] for c in self.show.call_args_list])

    def test_consented_search_runs_via_create_stream_and_exact_preview(self):
        client = AgentsClient("synthetic-key")
        client._opener = Mock()
        created = {"type": "agent.session.created", "session": {"id": "sess_search"}}
        output = {"type": "agent.session.turn.output_text.done", "text": '{"resume":["r001"],"answers":["q001"]}'}
        done = {"type": "agent.session.turn.completed", "turn": {"subagent_id": None}}
        client._opener.open.side_effect = [
            io.BytesIO(b"".join(b"data: " + json.dumps(event).encode() + b"\n\n"
                               for event in (created, output, done))),
            io.BytesIO(b'{"deleted":true}'),
        ]
        search = SemanticEvidenceSearch(self.candidates, self.answers, client=client, model="model",
                                        ask=lambda _: "SEARCH", show=self.show)
        result = search.search(self.query)
        self.assertEqual(result["answers"][0]["value"], "PRIVATE_ANSWER")
        requests = [call.args[0] for call in client._opener.open.call_args_list]
        self.assertEqual([req.get_method() for req in requests], ["POST", "DELETE"])
        body = json.loads(requests[0].data)
        self.assertEqual(body["environment"], {"type": "none"})
        self.assertTrue(body["stream"])
        preview = body["input"][0]["content"][0]["text"]
        self.assertIn(preview, [call.args[0] for call in self.show.call_args_list])

    @patch("job_application_agent.semantic_evidence._run_turn")
    def test_collective_answer_synthesis_and_conflict(self, turn):
        answers = {"Project one": "Built an MCP server", "Project two": "Built application automation"}
        search = SemanticEvidenceSearch({}, answers, client=self.client, model="m",
                                        ask=lambda _: "SEARCH", show=self.show)
        turn.return_value = json.dumps({"resume": [], "answers": ["q001", "q002"],
            "suggestion": {"value": "Built an MCP server and application automation", "sources": ["q001", "q002"]},
            "conflict": False})
        result = search.search("Describe side projects")
        self.assertEqual(result["suggestion"]["sources"], ["q001", "q002"])
        message = turn.call_args.args[2]
        self.assertIn("Built an MCP server", message)
        self.assertIn("Built application automation", message)
        self.assertIn(message, [call.args[0] for call in self.show.call_args_list])
        conflict = json.loads(turn.return_value)
        conflict["conflict"] = True
        turn.return_value = json.dumps(conflict)
        self.assertTrue(search.search("Describe side projects")["conflict"])
        self.assertNotIn("suggestion", search.search("Describe side projects"))
        conflict["conflict"] = False
        conflict["suggestion"]["sources"] = ["q999"]
        turn.return_value = json.dumps(conflict)
        with self.assertRaises(ManagedError):
            search.search("Describe side projects")

    @patch("job_application_agent.semantic_evidence._run_turn")
    def test_no_consent_no_api_and_empty_search(self, turn):
        ask = Mock(return_value="")
        search = SemanticEvidenceSearch(self.candidates, self.answers, client=self.client,
                                         model="m", ask=ask, show=self.show)
        self.assertEqual(search.search(self.query), {"resume": [], "answers": [], "confidence": "unrated", "search_status": "declined"})
        ask.assert_called_once()
        ask.return_value = "ANSWER"
        self.assertEqual(search.search(self.query), {"resume": [], "answers": [], "confidence": "unrated", "search_status": "declined"})
        self.assertEqual(ask.call_count, 2)
        empty = SemanticEvidenceSearch({}, {"Unknown": None}, client=self.client,
                                       model="m", ask=ask, show=self.show)
        self.assertEqual(empty.search(self.query), {"resume": [], "answers": [], "confidence": "unrated", "search_status": "no_sources"})
        self.assertEqual(ask.call_count, 2)
        turn.assert_not_called()
        self.client.assert_not_called()

    @patch("job_application_agent.semantic_evidence._run_turn")
    def test_conflicting_answer_sources_excluded_and_budget_fails_closed(self, turn):
        ask = Mock(return_value="SEARCH")
        search = SemanticEvidenceSearch({}, {"Are you willing to relocate?": "Yes",
            "Willing to relocate": "No"}, client=self.client, model="m", ask=ask, show=self.show)
        self.assertEqual(search.search(self.query), {"resume": [], "answers": [], "confidence": "unrated", "search_status": "no_sources"})
        big = SemanticEvidenceSearch({"section_skills": ["line"] * (MAX_CANDIDATES + 1)}, {},
                                     client=self.client, model="m", ask=ask, show=self.show)
        self.assertEqual(big.search(self.query), {"resume": [], "answers": [], "confidence": "unrated", "search_status": "over_budget"})
        ask.assert_not_called()
        turn.assert_not_called()

    @patch("job_application_agent.semantic_evidence._run_turn")
    def test_malformed_unknown_cross_kind_duplicate_and_literal_output_rejected(self, turn):
        search = SemanticEvidenceSearch(self.candidates, self.answers, client=self.client,
                              model="m", ask=lambda _: "SEARCH", show=self.show)
        for response in [
            'not json', '{"resume":[],"answers":[],"extra":true}',
            '{"resume":["r999"],"answers":[]}', '{"resume":["q001"],"answers":[]}',
            '{"resume":["r001","r001"],"answers":[]}',
            '{"resume":[],"answers":["PRIVATE_ANSWER"]}',
            '{"resume":[],"resume":[],"answers":[]}',
            '{"resume":[],"answers":[{"id":"q001","value":"invented"}]}',
            '{"resume":["r001"],"answers":["r001"]}',
        ]:
            with self.subTest(response=response):
                turn.return_value = response
                with self.assertRaisesRegex(ManagedError, "valid source references") as ctx:
                    search.search(self.query)
                self.assertNotIn("PRIVATE_ANSWER", str(ctx.exception))

    def test_local_dispatch_requires_configured_search_and_valid_query(self):
        tools = EvidenceTools(self.candidates, self.answers)
        with self.assertRaisesRegex(ValueError, "explicitly authorized"):
            tools.call("search_semantic_evidence", {"query": self.query})
        search = Mock()
        tools = EvidenceTools(self.candidates, self.answers, semantic_search=search)
        for query in [" ", "x" * 501, None]:
            with self.assertRaises(ValueError):
                tools.call("search_semantic_evidence", {"query": query})
        search.assert_not_called()

    @patch("job_application_agent.semantic_evidence._run_turn")
    def test_linkedin_contact_and_confidence_in_collective_search(self, turn):
        url = "https://linkedin.com/in/example"
        search = SemanticEvidenceSearch({"linkedin_url": [url]}, {"Name": "Example"},
            client=self.client, model="m", ask=lambda _: "SEARCH", show=self.show)
        turn.return_value = json.dumps({"resume": ["r001"], "answers": [],
            "suggestion": {"value": url, "sources": ["r001"]}, "conflict": False, "confidence": "high"})
        result = search.search("LinkedIn URI")
        self.assertEqual((result["search_status"], result["confidence"]), ("found", "high"))
        self.assertEqual(result["suggestion"]["value"], url)
        self.assertIn(url, turn.call_args.args[2])
        self.assertIn("Example", turn.call_args.args[2])
        turn.return_value = json.dumps({"resume": ["r001"], "answers": [], "suggestion": None,
            "conflict": False, "confidence": "low"})
        result = search.search("Unrelated question")
        self.assertEqual((result["search_status"], result["confidence"]), ("no_match", "low"))
        self.assertNotIn("suggestion", result)

    def test_equivalent_linkedin_contact_sources_do_not_duplicate_or_hide_other_profiles(self):
        from job_application_agent.semantic_evidence import _sources
        rows, _ = _sources({"linkedin_url": ["https://www.linkedin.com/in/example/"],
                            "website_urls": ["https://linkedin.com/in/example", "https://linkedin.com/in/another"]}, {})
        self.assertEqual([row["text"] for row in rows], ["https://www.linkedin.com/in/example/",
                                                         "https://linkedin.com/in/another"])
