"""Local tool boundary. Results contain private data and must stay local."""
from dataclasses import asdict
import re
from job_application_agent.evidence_matching import resolve_answer
from job_application_agent.semantic_evidence import SemanticEvidenceIndex

TOOL_SCHEMAS = (
    {"name": "lookup_common_answer", "description": "Resolve a configured answer with provenance.",
     "parameters": {"type": "object", "properties": {"question": {"type": "string"}},
                    "required": ["question"], "additionalProperties": False}},
    {"name": "search_resume", "description": "Find verbatim resume evidence by keyword.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                    "required": ["query"], "additionalProperties": False}},
    {"name": "search_semantic_evidence", "description": "Find local resume and answer candidates for human review only.",
     "parameters": {"type": "object", "properties": {"query": {"type": "string"}},
                    "required": ["query"], "additionalProperties": False}},
)


class EvidenceTools:
    def __init__(self, candidates, answers, *, encode=None):
        self._candidates = candidates
        self._answers = answers
        self._semantic = SemanticEvidenceIndex(candidates, answers, encode) if encode is not None else None

    def call(self, name, arguments):
        if name not in {tool["name"] for tool in TOOL_SCHEMAS}:
            raise ValueError("Unknown evidence tool.")
        key = "question" if name == "lookup_common_answer" else "query"
        if (not isinstance(arguments, dict) or set(arguments) != {key}
                or not isinstance(arguments[key], str) or not arguments[key].strip()
                or len(arguments[key]) > 500):
            raise ValueError("Invalid evidence tool arguments.")
        if name == "lookup_common_answer":
            evidence = resolve_answer(self._answers, arguments[key])
            return asdict(evidence) if evidence else None
        if name == "search_semantic_evidence":
            if self._semantic is None:
                raise ValueError("Semantic search requires an explicitly configured local embedding model.")
            return self._semantic.search(arguments[key])
        terms = set(re.findall(r"\w+", arguments[key].casefold()))
        if not terms:
            return []
        results = []
        for section, lines in self._candidates.items():
            if not section.startswith("section_"):
                continue
            for index, line in enumerate(lines):
                words = set(re.findall(r"\w+", line.casefold()))
                score = len(terms & words)
                if score:
                    results.append((score, section, index, line))
        results.sort(key=lambda item: (-item[0], item[1], item[2]))
        return [{"section": section, "line_index": index, "text": line}
                for _, section, index, line in results[:10]]
