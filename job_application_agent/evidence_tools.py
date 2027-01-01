"""Local tool boundary. Results contain private data and must stay local."""
from dataclasses import asdict
import re
from job_application_agent.evidence_matching import resolve_answer

from job_application_agent.tools import LOCAL_EVIDENCE_SCHEMAS as TOOL_SCHEMAS, TOOL_REGISTRY


class EvidenceTools:
    def __init__(self, candidates, answers, *, semantic_search=None):
        self._candidates = candidates
        self._answers = answers
        self._semantic = semantic_search

    def refresh_answers(self, answers):
        self._answers = answers
        if self._semantic is not None:
            self._semantic.refresh_answers(answers)

    def call(self, name, arguments):
        if name not in {tool["name"] for tool in TOOL_SCHEMAS}:
            raise ValueError("Unknown evidence tool.")
        spec = TOOL_REGISTRY[name]
        query = spec.validate_input(arguments)
        if name == "lookup_common_answer":
            evidence = resolve_answer(self._answers, query.question)
            result = asdict(evidence) if evidence else None
        elif name == "search_semantic_evidence":
            if self._semantic is None:
                raise ValueError("Semantic search requires an explicitly authorized managed search.")
            result = self._semantic.search(query.query)
        else:
            result = self._search_resume(query.query)
        spec.validate_output(result)
        return result

    def _search_resume(self, query):
        terms = set(re.findall(r"\w+", query.casefold()))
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
