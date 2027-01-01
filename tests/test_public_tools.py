"""Public surface, private evidence and approval boundary regression tests."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import tools
from job_application_agent import tools as api
from job_application_agent.managed import ManagedError


class PublicToolsTests(unittest.TestCase):
    def test_browser_choices_and_executable_override(self):
        playwright = Mock()
        with patch.dict("os.environ", {}, clear=True):
            api.launch_chromium(playwright)
            playwright.chromium.launch.assert_called_once_with(headless=False)
        with patch.dict("os.environ", {"PLAYWRIGHT_CHROMIUM_EXECUTABLE": "/test/chromium"}):
            api.launch_chromium(playwright, browser="chrome-for-testing")
            playwright.chromium.launch.assert_called_with(headless=False, executable_path="/test/chromium")
            api.launch_chromium(playwright, browser="chrome")
            playwright.chromium.launch.assert_called_with(headless=False, channel="chrome")
        playwright.reset_mock()
        for invalid in ("safari", "", None, []):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                api.launch_chromium(playwright, browser=invalid)
        playwright.chromium.launch.assert_not_called()

    def test_catalog_and_native_tool_boundary(self):
        names = [tool.name for tool in api.TOOL_CATALOG]
        self.assertEqual(len(names), len(set(names)))
        for name in names:
            self.assertIs(getattr(tools, name), getattr(api, name))
            self.assertTrue(callable(getattr(api, name)))
        schemas, _ = api.bind_managed_tools(Mock(fields=[]), {})
        self.assertEqual([schema["name"] for schema in schemas], ["inspect_mapping"])
        self.assertEqual([s.name for s in api.TOOL_CATALOG if s.owner == "managed"], ["inspect_mapping"])
        schemas[0]["name"] = "changed"
        self.assertEqual(api.INSPECT_MAPPING["name"], "inspect_mapping")

    def test_all_catalog_entries_have_pydantic_contracts_and_safe_registration(self):
        from pydantic import BaseModel
        from inspect import signature
        self.assertEqual(len(api.TOOL_CATALOG), 41)
        for spec in api.TOOL_CATALOG:
            with self.subTest(tool=spec.name):
                self.assertTrue(issubclass(spec.input_model, BaseModel))
                self.assertTrue(issubclass(spec.output_model, BaseModel))
                self.assertEqual(set(spec.input_model.model_fields),
                                 set(signature(getattr(api, spec.name)).parameters) - set(spec.context_parameters))
                entry = spec.describe()
                self.assertIn("input_schema", entry)
                self.assertIn("output_schema", entry)
                json.dumps(entry)
                if spec.owner != "managed":
                    with self.assertRaises(ValueError):
                        spec.function_definition()
                    with self.assertRaises(ValueError):
                        spec.definition(native=True)
        spec = api.TOOL_REGISTRY["inspect_mapping"]
        self.assertEqual(api.INSPECT_MAPPING["parameters"], spec.input_model.model_json_schema())
        self.assertEqual(set(api.INSPECT_MAPPING["parameters"]["properties"]), {"field"})
        self.assertFalse(api.INSPECT_MAPPING["parameters"]["additionalProperties"])

    def test_decorator_validates_input_before_action_and_result_without_leaking_values(self):
        page = Mock()
        with self.assertRaisesRegex(ValueError, "Invalid tool arguments") as error:
            api.isolate_network(page, install_routes="PRIVATE_TOKEN")
        self.assertNotIn("PRIVATE_TOKEN", str(error.exception))
        self.assertEqual(page.mock_calls, [])
        with patch("job_application_agent.applicant_tools.read_resume", return_value={"private": "PRIVATE_TOKEN"}):
            with self.assertRaisesRegex(ValueError, "Invalid tool result") as error:
                api.read_resume(Path("private.pdf"))
        self.assertNotIn("PRIVATE_TOKEN", str(error.exception))

    def test_execute_requires_approval_before_browser_access(self):
        page = Mock()
        with self.assertRaisesRegex(ManagedError, "approval"):
            api.execute_approved_plan(page, Mock(), Mock(), {}, b"pdf", approved=False)
        self.assertEqual(page.mock_calls, [])

    def test_resume_freshness_and_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            pdf, cache = [Path(directory) / name for name in ("resume.pdf", "cache.json")]
            pdf.write_bytes(b"synthetic pdf")
            self.assertEqual(api.resume_status(pdf, cache), "new")
            with patch("job_application_agent.applicant_tools.read_resume", return_value="a@example.com") as read:
                ask = Mock(return_value="yes")
                original = api.load_resume_evidence(pdf, cache, ask=ask)
                ask.assert_not_called()
                self.assertEqual(api.resume_status(pdf, cache), "unchanged")
                self.assertEqual(api.load_resume_evidence(pdf, cache, ask=ask), original)
                read.assert_called_once()
                ask.assert_called_once()
                api.load_resume_evidence(pdf, cache, ask=lambda _: "no")
                self.assertEqual(read.call_count, 2)
                pdf.write_bytes(b"updated pdf")
                self.assertEqual(api.resume_status(pdf, cache), "updated")
                api.load_resume_evidence(pdf, cache, ask=ask)
                self.assertEqual(read.call_count, 3)
                ask.assert_called_once()
                record = json.loads(cache.read_text())
                record["schema_version"] = 3
                cache.write_text(json.dumps(record))
                self.assertEqual(api.resume_status(pdf, cache), "refresh_required")
                api.load_resume_evidence(pdf, cache, ask=ask)
                self.assertEqual(read.call_count, 4)

                def changes_pdf(_):
                    pdf.write_bytes(b"newer pdf")
                    return "yes"

                with self.assertRaisesRegex(ValueError, "changed during confirmation"):
                    api.load_resume_evidence(pdf, cache, ask=changes_pdf)

    def test_common_answer_duplicate_keys_and_linkedin_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "answers.json"
            path.write_text('{"Question": "a", "Question": "b"}')
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                api.load_common_answers(path)
        result = api.extract_resume("https://www.linkedin.com/in/alex-example https://linkedin.com/company/example https://example.com/in/example")
        self.assertEqual(result["linkedin_url"], ["https://www.linkedin.com/in/alex-example"])

    def test_linkedin_pdf_hyperlink_annotation_and_bare_url(self):
        from pypdf import PdfReader, PdfWriter
        from pypdf.annotations import Link
        from io import BytesIO
        from test_local_ui import synthetic_pdf

        writer = PdfWriter(clone_from=PdfReader(BytesIO(synthetic_pdf("LinkedIn"))))
        url = "https://www.linkedin.com/in/example-profile"
        writer.add_annotation(0, Link(rect=(10, 600, 100, 620), url=url))
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / "resume.pdf"
            writer.write(pdf)
            candidates = api.extract_resume(api.read_resume(pdf))
            self.assertEqual(candidates["linkedin_url"], [url])
        self.assertEqual(api.extract_resume("LinkedIn: linkedin.com/in/example-profile.")["linkedin_url"],
                         ["https://linkedin.com/in/example-profile"])

    def test_equivalent_linkedin_host_and_trailing_slash_variants_are_deduplicated(self):
        result = api.extract_resume("https://www.linkedin.com/in/example/ https://linkedin.com/in/example")
        self.assertEqual(result["linkedin_url"], ["https://www.linkedin.com/in/example/"])
        result = api.extract_resume("https://www.linkedin.com/in/example https://linkedin.com/in/another")
        self.assertEqual(len(result["linkedin_url"]), 2)
