import unittest
from job_application_agent.resume_sections import section_candidates
from job_application_agent.applicant_tools import resume_candidates


class ResumeSectionsTests(unittest.TestCase):
    def test_sections(self):
        text = "Jane Example\nProfessional Experience\nEngineer, Example Corp\n2020–2024\nEducation:\nExample University\nTechnical Skills\nPython, SQL"
        result = resume_candidates(text)
        self.assertEqual(result["section_experience"], ["Engineer, Example Corp", "2020–2024"])
        self.assertEqual(result["section_education"], ["Example University"])
        self.assertEqual(result["section_skills"], ["Python, SQL"])
        self.assertEqual(result["section_unsectioned"], ["Jane Example"])

    def test_unknown_heading_and_bounds(self):
        result = section_candidates("Skills\n" + "\n".join(["Python"] * 105) + "\nOTHER:\nIgnore")
        self.assertEqual(len(result["section_skills"]), 100)
        self.assertEqual(result["section_unsectioned"], ["OTHER:", "Ignore"])

    def test_no_heading_no_inference(self):
        self.assertEqual(section_candidates("Engineer at Example Corp"), {"section_unsectioned": ["Engineer at Example Corp"]})
