import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock
from job_application_agent.human_evidence import resolve_required


def field(id, label, kind="text", **kwargs):
    return NS(**dict({"id": id, "label": label, "kind": kind, "required": True,
                      "disabled": False, "locator": NS(matches=1),
                      "options": [], "options_truncated": False}, **kwargs))


class HumanEvidenceTests(unittest.TestCase):
    def test_session_local_answer(self):
        permitted = {}
        result = resolve_required(NS(fields=[field("f1", "Name")]), permitted,
                                  ask=lambda _: "Example", show=lambda _: None)
        self.assertEqual(result["f1"].value, "Example")
        self.assertEqual(permitted, {})

    def test_invalid_select(self):
        schema = NS(fields=[field("f1", "Country", "select",
                           options=[NS(label="USA", disabled=False)])])
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "Other",
                                          show=lambda _: None), {})

    def test_direct_answer_restores_question_and_allowed_values_after_consent(self):
        schema = NS(fields=[field("f1", "Country", "select",
                                  options=[NS(label="USA", disabled=False)])])
        context = []

        def decline_search(*args):
            context.clear()  # Model the dashboard consuming context at consent.
            return {"resume": [], "answers": []}

        def answer(prompt):
            self.assertIn("Required unresolved question: 'Country'", context)
            self.assertIn("Allowed answers: ['USA']", context)
            return "USA"

        tools = Mock()
        tools.call.side_effect = decline_search
        resolved = resolve_required(schema, {}, ask=answer, show=context.append, evidence_tools=tools)
        self.assertEqual((resolved["f1"].action, resolved["f1"].value), ("select", "USA"))

    def test_unsupported_and_duplicate(self):
        schema = NS(fields=[field("f1", "Name"), field("f2", "Name"),
                           field("f3", "Resume", "file")])
        def unexpected(_):
            self.fail("Should not prompt")
        self.assertEqual(resolve_required(schema, {}, ask=unexpected), {})

    def test_semantic_candidates_are_never_accepted_without_typed_answer(self):
        tools = Mock()
        tools.call.return_value = {"resume": [], "answers": [{"id":"q001", "source_question": "Different question", "value": "No"}]}
        schema = NS(fields=[field("f1", "Current question")])
        confirmed = {}
        shown = []
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "", show=shown.append,
                                          confirmed=confirmed, evidence_tools=tools), {})
        self.assertEqual(confirmed, {})
        self.assertIn("not verified equivalent answers", " ".join(shown))
        tools.call.assert_called_once_with("search_semantic_evidence", {"query": "Current question"})
        result = resolve_required(schema, {}, ask=lambda _: "Yes", show=lambda _: None,
                                  confirmed=confirmed, evidence_tools=tools)
        self.assertEqual(result["f1"].value, "Yes")
        self.assertEqual(confirmed, {"Current question": "Yes"})

    def test_collective_draft_requires_explicit_review_and_conflicts_block_use(self):
        tools = Mock()
        tools.call.return_value = {"resume": [], "answers": [{"id": "q001", "source_question": "What language?", "value": "Python"}],
            "suggestion": {"id": "draft", "value": "Python and SQL", "sources": ["q001"]}}
        schema = NS(fields=[field("f1", "Describe your skills")])
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "", show=Mock(), evidence_tools=tools), {})
        result = resolve_required(schema, {}, ask=lambda _: "USE draft", show=Mock(), evidence_tools=tools)
        self.assertEqual(result["f1"].value, "Python and SQL")
        tools.call.return_value["conflict"] = True
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "USE draft", show=Mock(), evidence_tools=tools), {})

    def test_optional_and_radio_group_resolution(self):
        from job_application_agent.human_evidence import needs_human_input
        schema = NS(fields=[
            field("f1", "Additional skills", required=False),
            field("f2", "Yes", "radio", name="travel", group="Can you travel?"),
            field("f3", "No", "radio", name="travel", group="Can you travel?"),
        ])
        self.assertTrue(needs_human_input(schema, {}))
        confirmed, confirmed_fields = {}, {}
        answers = iter(["Python", "No"])
        resolved = resolve_required(schema, {}, ask=lambda _: next(answers), show=Mock(),
                                    include_optional=True, confirmed=confirmed,
                                    confirmed_fields=confirmed_fields)
        self.assertEqual(resolved["f1"].value, "Python")
        self.assertEqual((resolved["f3"].action, resolved["f3"].value), ("check", "true"))
        self.assertNotIn("f2", resolved)
        self.assertEqual(confirmed, {"Additional skills": "Python", "Can you travel?": "No"})
        self.assertEqual(confirmed_fields, {"f1": "Additional skills", "f3": "Can you travel?"})
        self.assertFalse(needs_human_input(schema, resolved))

    def test_explicit_use_resolves_source_value_but_never_bypasses_control_options(self):
        tools = Mock()
        tools.call.return_value = {"resume": [{"id": "r001", "section": "section_skills", "text": "Python"}],
                                   "answers": [{"id": "q001", "source_question": "Other", "value": "No"}]}
        schema = NS(fields=[field("f1", "Current question")])
        confirmed = {}
        result = resolve_required(schema, {}, ask=lambda _: "USE q001", show=Mock(),
                                  confirmed=confirmed, evidence_tools=tools)
        self.assertEqual(result["f1"].value, "No")
        self.assertEqual(confirmed, {"Current question": "No"})
        result = resolve_required(schema, {}, ask=lambda _: "USE r001", show=Mock(),
                                  evidence_tools=tools)
        self.assertEqual(result["f1"].value, "Python")
        schema = NS(fields=[field("f1", "Current question", "select",
                                 options=[NS(label="Yes", disabled=False)])])
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "USE q001", show=Mock(),
                                          evidence_tools=tools), {})
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "USE q999", show=Mock(),
                                          evidence_tools=tools), {})

    def test_low_confidence_requires_direct_human_adjudication(self):
        tools = Mock()
        tools.call.return_value = {"resume": [], "answers": [{"id": "q001", "source_question": "Other", "value": "No"}],
                                   "confidence": "low", "search_status": "no_match"}
        schema = NS(fields=[field("f1", "Current question")])
        persist = Mock()
        shown = []
        self.assertEqual(resolve_required(schema, {}, ask=lambda _: "USE q001", show=shown.append,
                           evidence_tools=tools, on_answer=persist), {})
        persist.assert_not_called()
        self.assertIn("low", " ".join(shown))
        def answer(_):
            persist.assert_not_called()
            return "Yes"
        result = resolve_required(schema, {}, ask=answer, show=shown.append, evidence_tools=tools, on_answer=persist)
        self.assertEqual(result["f1"].value, "Yes")
        persist.assert_called_once_with("Current question", "Yes")

    def test_semantic_first_routes_contact_and_alias_to_review(self):
        from job_application_agent.private_planning import private_mappings
        schema = NS(fields=[field("f1", "LinkedIn URI", "url"),
                            field("f2", "Willing to relocate"),
                            field("f3", "First name")])
        mapped = private_mappings(schema, {"linkedin_url": ["https://linkedin.com/in/example"]},
                  {"Are you willing to relocate?": "Yes", "First name": "Example"}, semantic_first=True)
        self.assertEqual(set(mapped), {"f3"})


    def test_repeat_record_questions_cannot_reuse_generic_saved_answer(self):
        from job_application_agent.private_planning import private_mappings
        schema = NS(fields=[field("f1", "Job Title", repeat_section="experience", repeat_row="1"),
                            field("f2", "Job Title", repeat_section="experience", repeat_row="2")])
        self.assertEqual(private_mappings(schema, {}, {"Job Title": "Wrong"}), {})
        context = {("experience", "1"): "Employer A", ("experience", "2"): "Employer B"}
        saved = {}
        result = resolve_required(schema, {}, ask=Mock(side_effect=["Engineer", "Analyst"]),
                                  show=Mock(), confirmed=saved, record_context=context)
        self.assertEqual((result["f1"].value, result["f2"].value), ("Engineer", "Analyst"))
        self.assertEqual(saved, {"Work Experience — Employer A: Job Title": "Engineer",
                                 "Work Experience — Employer B: Job Title": "Analyst"})

    def test_native_date_and_number_fields_in_reviewed_records(self):
        schema = NS(fields=[field("f1", "Start Date", "month", repeat_section="experience", repeat_row="1"),
                           field("f2", "Graduation Year", "number", repeat_section="education", repeat_row="1")])
        context = {("experience", "1"): "Employer A", ("education", "1"): "University B"}
        result = resolve_required(schema, {}, ask=Mock(side_effect=["2021-05", "2020"]), show=Mock(),
                                  record_context=context)
        self.assertEqual((result["f1"].value, result["f2"].value), ("2021-05", "2020"))
        result = resolve_required(schema, {}, ask=Mock(side_effect=["not-a-date", "not-a-number"]), show=Mock(),
                                  record_context=context)
        self.assertEqual(result, {})
