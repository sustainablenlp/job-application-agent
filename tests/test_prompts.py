"""Existing reviewed prompt contracts remain unchanged when centralized."""
import unittest
from hashlib import sha256
from job_application_agent import prompts, planner_prompts
from job_application_agent.managed import create_payload, create_draft_payload, task_message
from job_application_agent.tools import INSPECT_MAPPING


class PromptRegistryTests(unittest.TestCase):
    def test_existing_reviewed_planner_fingerprints(self):
        # Hashes from the merged pre-consolidation prompts; moving code must not
        # change evaluation comparability or the fixed private planner contract.
        self.assertEqual({variant: prompts.prompt_fingerprint(variant)
                          for variant in prompts.PROMPT_VARIANTS}, {
            "baseline-v1": "6d119320c26702c6d65017a1281581b673c9af7e42039c784768bd609ba528d4",
            "reference-first-v1": "6566064d020d40a63a3c6e67e6fa1c10dd5a4ef1d2a38d4bc2d3d2385c6d7ad9",
            "coverage-check-v1": "1e514f7aee8ea2b6c51e0070bc42ea28c0ca98ec58bbd4d7a327a80b2b1dc5bf",
        })
        self.assertIs(planner_prompts.planner_instructions, prompts.planner_instructions)

    def test_runtime_uses_central_browser_and_fixture_prompts(self):
        url = "https://jobs.example.com/application"
        actual = [
            create_payload(url, "model")["agent"]["instructions"],
            create_payload(url, "model", fixture=True)["agent"]["instructions"],
            create_draft_payload("model")["agent"]["instructions"],
            create_draft_payload("model", revised=True)["agent"]["instructions"],
        ]
        self.assertEqual([sha256(text.encode()).hexdigest() for text in actual], [
            "06da04559f466b9c62ef7346515dbfddc798c70ab870da2a1f80e268e2a90a81",
            "c12a0c4c4bc5d129956712a97013152251eb6d3ffef701137f0e563de8316c4e",
            "c53104d156a0507694070dc73102cff2ee0a041e76cce60a75577cae48dfbb5b",
            "bba2325b5a041ba9e276796b7fd0e58a98189ff1ea74143483c984d501c6b0c9",
        ])
        self.assertEqual(task_message(url), prompts.inspection_task_message(url))
        self.assertEqual(INSPECT_MAPPING["description"], prompts.INSPECT_MAPPING_DESCRIPTION)
