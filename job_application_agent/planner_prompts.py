"""Compatibility imports; all prompt definitions live in prompts.py."""
from job_application_agent.prompts import (
    BASELINE, BASE_INSTRUCTIONS, PRIVATE_TOOL_INSTRUCTIONS, PROMPT_VARIANTS,
    CANDIDATE_VARIANTS, planner_instructions, prompt_fingerprint,
)

__all__ = [
    "BASELINE", "BASE_INSTRUCTIONS", "PRIVATE_TOOL_INSTRUCTIONS", "PROMPT_VARIANTS",
    "CANDIDATE_VARIANTS", "planner_instructions", "prompt_fingerprint",
]
