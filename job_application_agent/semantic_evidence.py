"""Bounded, consent-gated collective evidence search and reviewed answer synthesis.

The operator sees the exact outgoing query and all eligible source texts, including
saved answers, before authorizing the managed turn.
"""
import json
from urllib.parse import urlsplit

from job_application_agent.applicant_tools import linkedin_profile_url
from job_application_agent.evidence_matching import resolve_answer
from job_application_agent.managed import ManagedError, _run_turn, create_draft_payload
from job_application_agent.prompts import SEMANTIC_EVIDENCE_INSTRUCTIONS, SEMANTIC_SEARCH_CONFIRM
from job_application_agent.telemetry import span
from job_application_agent.telemetry_schema import MODELS, enum_value
from job_application_agent.tool_contracts import SemanticModelOutput

TOP_K = 5
MAX_CANDIDATES = 300
MAX_INPUT_BYTES = 64_000
MAX_OUTPUT_CHARS = 24_000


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
    # Structured contact candidates include link targets that may not occur in
    # visible text. Keep their values individually selectable, not whole lines.
    linkedin_paths = {urlsplit(url).path.rstrip("/") for value in candidates.get("linkedin_url", [])
                      if (url := linkedin_profile_url(value))}
    for key in ("email", "phone", "linkedin_url", "website_urls"):
        for index, value in enumerate(candidates.get(key, [])):
            if not value.strip() or len(value) > 1000:
                continue
            # Avoid duplicating the same URL in the generic website list.
            if key == "website_urls" and (url := linkedin_profile_url(value)):
                if urlsplit(url).path.rstrip("/") in linkedin_paths:
                    continue
            ref = f"r{len(rows) + 1:03d}"
            rows.append({"id": ref, "kind": "resume", "section": key, "text": value})
            by_id[ref] = {"section": key, "line_index": index, "text": value}
    for index, question in enumerate(sorted(answers), 1):
        if not question.strip() or len(question) > 500:
            continue
        evidence = resolve_answer(answers, question)
        if evidence is None:
            continue
        ref = f"q{index:03d}"
        rows.append({"id": ref, "kind": "answer", "question": question, "answer": evidence.value})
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
        parsed = SemanticModelOutput.model_validate(json.loads(output, object_pairs_hook=_unique_object)).root.model_dump()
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
        if "suggestion" in parsed:
            conflict, draft = parsed["conflict"], parsed["suggestion"]
            if type(conflict) is not bool:
                raise ValueError
            if draft is not None:
                if (type(draft) is not dict or set(draft) != {"value", "sources"}
                        or not isinstance(draft["value"], str) or not draft["value"].strip()
                        or len(draft["value"]) > 4000 or type(draft["sources"]) is not list
                        or not draft["sources"] or any(type(ref) is not str or ref not in seen for ref in draft["sources"])
                        or len(set(draft["sources"])) != len(draft["sources"])):
                    raise ValueError
                if not conflict:
                    result["suggestion"] = {"id": "draft", **draft}
            if conflict:
                result["conflict"] = True
        confidence = parsed.get("confidence")
        if result.get("conflict") or confidence == "low":
            result.pop("suggestion", None)
            confidence = "low"
        elif confidence is not None and "suggestion" not in result:
            confidence = "low"
        elif confidence is None:
            # Older reference-only/draft responses are reviewable, never rated high.
            confidence = "unrated" if any(result.values()) else "low"
        found = not result.get("conflict") and confidence != "low" and (
            "suggestion" in result or bool(result["resume"] or result["answers"]))
        result.update(confidence=confidence, search_status="found" if found else "no_match")
        return result
    except (ValueError, TypeError, KeyError, RecursionError):
        raise ManagedError("Semantic search did not return valid source references or a bounded draft.") from None


class SemanticEvidenceSearch:
    """One managed Agents API session per authorized search, no tools or browser."""

    def __init__(self, candidates, answers, *, client, model, ask=input, show=print):
        if client is None or not isinstance(model, str) or not model.strip():
            raise ValueError("Managed semantic search requires a client and model.")
        self._candidates = candidates
        self.refresh_answers(answers)
        self._client, self._model = client, model
        self._ask, self._show = ask, show

    def refresh_answers(self, answers):
        self._rows, self._by_id = _sources(self._candidates, answers)

    def search(self, query):
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise ValueError("Semantic search requires a query of 1–500 characters.")
        resume_count = sum(row["kind"] == "resume" for row in self._rows)
        with span("semantic_search", model=enum_value(self._model, MODELS), resume_source_count=resume_count,
                  saved_answer_source_count=len(self._rows) - resume_count) as trace:
            trace.record(authorized=False)
            return self._search(query, trace, resume_count)

    def _search(self, query, trace, resume_count):
        def empty(status):
            return {"resume": [], "answers": [], "confidence": "unrated", "search_status": status}
        if not self._rows:
            trace.record(search_status="no_sources")
            trace.finish("not_completed")
            return empty("no_sources")
        # ensure_ascii also escapes terminal controls in the exact outbound preview.
        message = json.dumps({"query": query, "candidates": self._rows}, ensure_ascii=True)
        if len(self._rows) > MAX_CANDIDATES or len(message.encode("utf-8")) > MAX_INPUT_BYTES:
            trace.record(search_status="over_budget")
            trace.finish("not_completed")
            self._show("Semantic search input exceeds its bounded budget; answer locally instead.")
            return empty("over_budget")
        self._show("Recommended managed semantic search. The exact JSON below would be sent to OpenAI; "
                   "it contains eligible resume excerpts and saved question/answer values together. "
                   "Review before authorizing, or answer directly without sending this input. Search output is only a suggestion.")
        self._show(f"Combined source corpus: {resume_count} cached resume excerpts and "
                   f"{len(self._rows) - resume_count} saved Q&A entries.")
        self._show(message)
        if self._ask(SEMANTIC_SEARCH_CONFIRM).strip() != "SEARCH":
            trace.record(search_status="declined")
            trace.finish("not_completed")
            return empty("declined")
        trace.record(search_status="authorized", authorized=True)
        payload = create_draft_payload(self._model)
        payload["agent"]["instructions"] = SEMANTIC_EVIDENCE_INSTRUCTIONS
        payload["agent"]["tools"] = []
        payload["environment"] = {"type": "none"}
        # Validate source references and bound any draft; the operator must review it.
        output = _run_turn(self._client, payload, message, host=None,
                           show=self._show, show_output=False)
        try:
            result = parse_semantic_result(output, self._by_id)
        except ManagedError:
            trace.record(failure_reason="invalid_semantic_result")
            raise
        trace.record(search_status="validated", resume_match_count=len(result["resume"]),
                     answer_match_count=len(result["answers"]), draft_available="suggestion" in result,
                     conflicting_evidence=bool(result.get("conflict")), confidence=result["confidence"],
                     answer_status=result["search_status"])
        return result
