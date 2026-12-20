import unittest
from unittest.mock import Mock

from job_application_agent.ats_adapters import select_adapter
from job_application_agent.discovery import DISCOVER_FIELDS, Field, FormSchema, LocatorCandidate, inspect_page
from job_application_agent.private_planning import private_mappings


class ATSAdapterTests(unittest.TestCase):
    def test_known_hosts(self):
        cases = {
            "https://tenant.wd1.myworkdayjobs.com/job": "workday",
            "https://wd5.myworkdaysite.com/recruiting/company": "workday",
            "https://boards.greenhouse.io/company": "greenhouse",
            "https://job-boards.eu.greenhouse.io/company": "greenhouse",
            "https://jobs.lever.co/company": "lever",
            "https://jobs.eu.lever.co/company": "lever",
            "https://jobs.ashbyhq.com/company": "ashby",
        }
        for url, name in cases.items():
            with self.subTest(url=url):
                self.assertEqual(select_adapter(url).name, name)

    def test_unrecognized_and_deceptive_hosts_remain_generic(self):
        for url in [
            "https://jobs.lever.co.evil.example/lever", "https://evilmyworkdayjobs.com/job",
            "https://jobs.example.com/boards.greenhouse.io", "https://myworkdayjobs.com/",
            "https://jobs.lever.co:444/job", "http://jobs.lever.co/job",
            "https://jobs.ashbyhq.com@evil.example/job", "about:blank",
        ]:
            with self.subTest(url=url):
                self.assertEqual(select_adapter(url).name, "generic")

    def test_workday_discovery_uses_stable_attribute_preference(self):
        page = Mock()
        page.evaluate.return_value = {"fields": [], "auth": False, "captcha": False, "frames": 0, "truncated": False}
        schema = inspect_page(page, "https://tenant.wd1.myworkdayjobs.com/job")
        self.assertEqual(schema.ats, "workday")
        page.evaluate.assert_called_once_with(DISCOVER_FIELDS, ["data-automation-id", "id", "name"])

    def test_provider_resume_aliases_only_for_unique_native_file_controls(self):
        def field(id, label, kind="file", matches=1):
            return Field(id, kind, label, "", "", True, False,
                         LocatorCandidate("input", 0, matches), (), False)

        fields = (field("a", "Upload resume / CV"),
                  field("c", "Upload resume / CV", "text"),
                  field("e", "Cover letter"),
                  field("f", "Primary phone number", "tel"))
        candidates = {"phone": ["555-0100"]}
        cases = [
            ("https://tenant.wd1.myworkdayjobs.com/job", {"a", "f"}),
            ("https://jobs.ashbyhq.com/job", {"a"}),
            ("https://jobs.lever.co/job", set()),
            ("https://jobs.example.com/job", set()),
        ]
        for url, expected in cases:
            with self.subTest(url=url):
                mapping = private_mappings(FormSchema(url, fields), candidates, {})
                self.assertEqual(set(mapping), expected)
                for key in expected & {"a", "b"}:
                    self.assertEqual(mapping[key].action, "upload")

    def test_greenhouse_alias_never_maps_generic_attachment(self):
        fields = tuple(Field(id, "file", label, "", "", True, False,
                             LocatorCandidate("input", 0, 1), (), False)
                       for id, label in [("a", "Attach resume"), ("b", "Attach file")])
        mapping = private_mappings(FormSchema("https://boards.greenhouse.io/company", fields), {}, {})
        self.assertEqual(set(mapping), {"a"})


    def test_ambiguous_resume_controls_never_map(self):
        url = "https://jobs.lever.co/company"
        first = Field("a", "file", "Resume attachment", "", "", True, False,
                      LocatorCandidate("input[id=a]", 0, 1), (), False)
        second = Field("b", "file", "Resume", "", "", True, False,
                       LocatorCandidate("input[id=b]", 0, 1), (), False)
        self.assertEqual(set(private_mappings(FormSchema(url, (first,)), {}, {})), {"a"})
        self.assertEqual(private_mappings(FormSchema(url, (first, second)), {}, {}), {})
        ambiguous = Field("c", "file", "Resume attachment", "", "", True, False,
                          LocatorCandidate("input", 0, 2), (), False)
        self.assertEqual(private_mappings(FormSchema(url, (ambiguous,)), {}, {}), {})
