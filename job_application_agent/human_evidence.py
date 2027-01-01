"""Explicit local question resolution, scoped to the current form snapshot."""
from collections import Counter
from datetime import date
import re
from job_application_agent.discovered_planning import Mapping
from job_application_agent.prompts import ANSWER_ENTRY, ANSWER_ENTRY_WITH_SUGGESTIONS, AnswerReviewPrompt

_SUPPORTED = {"text", "textarea", "email", "url", "tel", "select", "aria_listbox", "checkbox", "radio",
              "number", "date", "month"}
SECTION_LABELS = {"experience": "Work Experience", "education": "Education",
                  "languages": "Languages", "skills": "Skills"}
_FORMATS = {"date": "YYYY-MM-DD", "month": "YYYY-MM", "number": "a number (digits, optional decimal)"}


def _record_key(field):
    return getattr(field, "repeat_section", ""), getattr(field, "repeat_row", "")


def _value_supported(field, value):
    if field.kind == "number":
        return bool(re.fullmatch(r"-?\d+(?:\.\d+)?", value))
    if field.kind in {"date", "month"}:
        pattern = r"\d{4}-\d{2}-\d{2}" if field.kind == "date" else r"\d{4}-\d{2}"
        if not re.fullmatch(pattern, value):
            return False
        try:
            date.fromisoformat(value if field.kind == "date" else value + "-01")
        except ValueError:
            return False
    return True


def _radio_group(field, fields):
    name = getattr(field, "name", "")
    return [f for f in fields if f.kind == "radio" and getattr(f, "name", "") == name
            and _record_key(f) == _record_key(field)] if name else [field]


def _question(field, group, record_context=None):
    label = getattr(field, "group", "") if field.kind == "radio" else field.label
    section, row = _record_key(field)
    if not section:
        return label
    identity = (record_context or {}).get((section, row))
    # A skipped/unidentified row is never filled from a generic answer.
    return f"{SECTION_LABELS.get(section, section)} — {identity}: {label}" if identity and label.strip() else ""


def _groups(schema):
    seen = set()
    for field in schema.fields:
        if field.id in seen:
            continue
        group = _radio_group(field, schema.fields) if field.kind == "radio" else [field]
        seen.update(f.id for f in group)
        yield field, group


def _unique_control(field):
    return not field.disabled and field.locator is not None and field.locator.matches == 1


def _options(field, group):
    if field.kind in {"select", "aria_listbox"}:
        if field.options_truncated:
            return []
        counts = Counter(o.label for o in field.options)
        return [o.label for o in field.options if not o.disabled and counts[o.label] == 1 and o.label.strip()]
    if field.kind == "checkbox":
        return ["true", "false"]
    if field.kind == "radio":
        counts = Counter(f.label for f in group)
        return [f.label for f in group if _unique_control(f) and counts[f.label] == 1 and f.label.strip()]
    return None


def _eligible(field, group, question, counts):
    if field.kind not in _SUPPORTED or not question.strip() or counts[question.casefold().strip()] != 1:
        return False
    if field.kind == "radio":
        if not getattr(field, "name", "") or any(getattr(f, "group", "") != getattr(field, "group", "") for f in group):
            return False
    elif not _unique_control(field):
        return False
    options = _options(field, group)
    return options is None or bool(options)


def needs_human_input(schema, permitted, *, include_optional=True, record_context=None):
    """Required unknowns surface even when unsupported; optional only if askable."""
    groups = list(_groups(schema))
    counts = Counter(_question(f, g, record_context).casefold().strip() for f, g in groups)
    for field, group in groups:
        if any(f.id in permitted for f in group):
            continue
        if any(f.required for f in group):
            return True
        if include_optional and _eligible(field, group, _question(field, group, record_context), counts):
            return True
    return False


def question_answer(question, value):
    """Display a local Q&A pair; repr also escapes untrusted terminal controls."""
    return f"Question: {question!r}\nAnswer: {value!r}"


def resolve_required(schema, permitted, *, ask=input, show=print, confirmed=None, evidence_tools=None,
                     observe=None, include_optional=False, confirmed_fields=None, on_answer=None, record_context=None):
    """Ask for exact human answers; blank skips. Never infer or transmit values."""
    from job_application_agent.telemetry import increment_current
    result = dict(permitted)
    groups = list(_groups(schema))
    counts = Counter(_question(f, g, record_context).casefold().strip() for f, g in groups)
    for field, group in groups:
        if ((not include_optional and not any(f.required for f in group))
                or any(f.id in result for f in group)):
            continue
        question = _question(field, group, record_context)
        if not _eligible(field, group, question, counts):
            if observe is not None:
                for member in group:
                    observe(member.id, "ineligible")
            continue
        options = _options(field, group)
        question_context = [
            ("Required" if any(f.required for f in group) else "Optional") + " unresolved question: " + repr(question)
        ]
        if options is not None:
            question_context.append("Allowed answers: " + repr(options))
        if field.kind in _FORMATS:
            question_context.append("Required format: " + _FORMATS[field.kind])
        for line in question_context:
            show(line)
        choices = {}
        if evidence_tools is not None and len(question) <= 500:
            query = question + (f" (answer format: {_FORMATS[field.kind]})" if field.kind in _FORMATS else "")
            suggestions = (evidence_tools.call("search_semantic_evidence", {"query": query})
                           if len(query) <= 500 else {"resume": [], "answers": []})
            # The consent prompt consumes the dashboard's context. Restore the
            # question and allowed values for the subsequent local answer prompt.
            for line in question_context:
                show(line)
            status = suggestions.get("search_status")
            confidence = suggestions.get("confidence", "unrated")
            if status == "found":
                show(f"Answer found — evidence confidence: {confidence}. Review, edit, or skip before saving.")
            elif status == "no_match":
                show("No sufficiently supported answer found — evidence confidence: low. Enter your verified answer or skip.")
            elif status in {"declined", "no_sources", "over_budget"}:
                show("Semantic search not performed. Enter your verified answer or skip.")
            if suggestions["resume"] or suggestions["answers"] or suggestions.get("conflict"):
                show("LLM-retrieved local evidence suggestions (not verified equivalent answers; check relevance and currency):")
                for candidate in suggestions["answers"]:
                    show(f"Saved Q&A source {candidate['id']}:\n"
                         + question_answer(candidate["source_question"], candidate["value"]))
                for candidate in suggestions["resume"]:
                    show(f"Cached resume source {candidate['id']} ({candidate['section']}):\n"
                         + repr(candidate["text"]))
                if suggestions.get("conflict"):
                    show("Potential conflicting evidence; type your own verified answer.")
                elif status != "no_match" and confidence != "low":
                    for candidate in suggestions["answers"]:
                        choices[candidate["id"]] = candidate["value"]
                    for candidate in suggestions["resume"]:
                        choices[candidate["id"]] = candidate["text"]
                    if draft := suggestions.get("suggestion"):
                        choices[draft["id"]] = draft["value"]
                        show("Proposed combined answer (verify cited evidence; USE draft to confirm):\n"
                             + question_answer(question, draft["value"])
                             + "\nSources: " + ", ".join(draft["sources"]))
        prompt = ANSWER_ENTRY_WITH_SUGGESTIONS if choices else ANSWER_ENTRY
        if choices.get("draft") and (options is None or choices["draft"] in options) and _value_supported(field, choices["draft"]):
            prompt = AnswerReviewPrompt(suggested_value=choices["draft"], confidence=confidence)
        value = ask(prompt).strip()
        source = "Entered by user"
        if value.startswith("USE "):
            ref = value.removeprefix("USE ").strip()
            value = choices.get(ref, "")
            source = f"Semantic search ({ref})"
            if not value:
                increment_current("human_resolution", "invalid_answer_count")
                show("Unknown evidence reference; skipped.")
                if observe is not None:
                    for member in group:
                        observe(member.id, "invalid")
                continue
        if not value or len(value) > 4000 or not _value_supported(field, value) or (options is not None and value not in options):
            increment_current("human_resolution", "invalid_answer_count" if value else "skipped_question_count")
            if observe is not None:
                for member in group:
                    observe(member.id, "invalid" if value else "skipped")
            continue
        selected = (next(f for f in group if f.label == value) if field.kind == "radio" else field)
        action = {"select": "select", "aria_listbox": "aria_select", "checkbox": "check", "radio": "check"}.get(field.kind, "fill")
        result[selected.id] = Mapping(action, "configured_answer", "true" if field.kind == "radio" else value)
        if observe is not None:
            observe(selected.id, "supplied", action)
            for member in group:
                if member.id != selected.id:
                    observe(member.id, "not_needed")
        if confirmed is not None:
            confirmed[question] = value
        if confirmed_fields is not None:
            confirmed_fields[selected.id] = question
        increment_current("human_resolution", "direct_answer_count" if source == "Entered by user" else "semantic_answer_count")
        show("Selected answer (pending page approval):\n" + question_answer(question, value)
             + "\nSource: " + source)
        if on_answer is not None:
            on_answer(question, value)
    return result


def correction_targets(schema, *, record_context=None):
    """Eligible field/group targets for local, explicit corrections."""
    groups = list(_groups(schema))
    counts = Counter(_question(f, g, record_context).casefold().strip() for f, g in groups)
    return [(field, group, _question(field, group, record_context), _options(field, group))
            for field, group in groups if _eligible(field, group, _question(field, group, record_context), counts)]


def correction_mapping(target, value):
    field, group, question, options = target
    if (not isinstance(value, str) or not value.strip() or len(value) > 4000
            or not _value_supported(field, value) or (options is not None and value not in options)):
        raise ValueError("Enter a nonblank answer or an exact supported choice.")
    selected = next(f for f in group if f.label == value) if field.kind == "radio" else field
    action = {"select": "select", "aria_listbox": "aria_select", "checkbox": "check", "radio": "check"}.get(field.kind, "fill")
    return selected.id, Mapping(action, "configured_answer", "true" if field.kind == "radio" else value)
