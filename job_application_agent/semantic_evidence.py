"""Bounded, explicitly authorized LLM search; only local source references return.

No configured answer value is included in the search request. The operator sees
the exact outgoing query and source texts before authorizing the managed turn.
"""
import json

from job_application_agent.evidence_matching import resolve_answer
from job_application_agent.managed import ManagedError, _run_turn, create_draft_payload
from job_application_agent.prompts import SEMANTIC_EVIDENCE_INSTRUCTIONS, SEMANTIC_SEARCH_CONFIRM

TOP_K = 5
MAX_CANDIDATES = 300
MAX_INPUT_BYTES = 64_000
MAX_OUTPUT_CHARS = 4000


def _sources(candidates, answers):
    rows, by_id = [], {}
    for section, lines in sorted(candidates.items()):
        if not section.startswith("section_"):
            continue
        for index, line in enumerate(lines):
            if not line.strip() or len(line) > 1000:
                continue
            ref = f"r{len(rows) + 1:03d}"
            rows.append({"id": ref, "kind": "resume", "section": section, "text": line})
            by_id[ref] = {"section": section, "line_index": index, "text": line}
    for index, question in enumerate(sorted(answers), 1):
        if not question.strip() or len(question) > 500:
            continue
        evidence = resolve_answer(answers, question)
        if evidence is None:
            continue
        ref = f"q{index:03d}"
        rows.append({"id": ref, "kind": "answer_question", "text": question})
        by_id[ref] = {"source_question": question, "value": evidence.value}
    return rows, by_id


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def parse_semantic_result(output, by_id):
    """Validate every returned ID and resolve verbatim content locally."""
    try:
        if not isinstance(output, str) or len(output) > MAX_OUTPUT_CHARS:
            raise ValueError
        parsed = json.loads(output, object_pairs_hook=_unique_object)
        if type(parsed) is not dict or set(parsed) != {"resume", "answers"}:
            raise ValueError
        result = {}
        seen = set()
        for kind, prefix in (("resume", "r"), ("answers", "q")):
            refs = parsed[kind]
            if type(refs) is not list or len(refs) > TOP_K:
                raise ValueError
            matches = []
            for ref in refs:
                if (type(ref) is not str or not ref.startswith(prefix)
                        or ref in seen or ref not in by_id):
                    raise ValueError
                seen.add(ref)
                matches.append({"id": ref, **by_id[ref], "match": "semantic_candidate"})
            result[kind] = matches
        return result
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ManagedError("Semantic search did not return valid source references.") from None


class SemanticEvidenceSearch:
    """One managed Agents API session per authorized search, no tools or browser."""

    def __init__(self, candidates, answers, *, client, model, ask=input, show=print):
        if client is None or not isinstance(model, str) or not model.strip():
            raise ValueError("Managed semantic search requires a client and model.")
        self._rows, self._by_id = _sources(candidates, answers)
        self._client, self._model = client, model
        self._ask, self._show = ask, show

    def search(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError("Semantic search requires a query of 1–500 characters.")
        empty = {"resume": [], "answers": []}
        if not self._rows:
            return empty
        # ensure_ascii also escapes terminal controls in the exact outbound preview.
        message = json.dumps({"query": query, "candidates": self._rows}, ensure_ascii=True)
        if len(self._rows) > MAX_CANDIDATES or len(message.encode("utf-8")) > MAX_INPUT_BYTES:
            self._show("Semantic search input exceeds its bounded budget; answer locally instead.")
            return empty
        self._show("Optional managed semantic search. The exact JSON below would be sent to OpenAI; "
                   "it may contain private resume or question text. Stored answer values are not included "
                   "as fields. Review before authorizing. Search output is only a suggestion.")
        self._show(message)
        if self._ask(SEMANTIC_SEARCH_CONFIRM).strip() != "SEARCH":
            return empty
        payload = create_draft_payload(self._model)
        payload["agent"]["instructions"] = SEMANTIC_EVIDENCE_INSTRUCTIONS
        payload["agent"]["tools"] = []
        payload["environment"] = {"type": "none"}
        # Never display model-generated text; only validated, local source values.
        output = _run_turn(self._client, payload, message, host=None,
                           show=self._show, show_output=False)
        return parse_semantic_result(output, self._by_id)
