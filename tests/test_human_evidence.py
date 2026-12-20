import unittest
from types import SimpleNamespace as NS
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

    def test_unsupported_and_duplicate(self):
        schema = NS(fields=[field("f1", "Name"), field("f2", "Name"),
                           field("f3", "Resume", "file")])
        def unexpected(_):
            self.fail("Should not prompt")
        self.assertEqual(resolve_required(schema, {}, ask=unexpected), {})
