"""Private evidence mapping; values never enter the managed planner."""
from job_application_agent.discovered_planning import Mapping, KNOWN_LABELS, _normalized
from job_application_agent.applicant_tools import lookup_answer
from job_application_agent.evidence_tools import EvidenceTools
from job_application_agent.ats_adapters import select_adapter


def _resolved(tools, question):
    if not question.strip() or len(question) > 500:
        return None
    evidence = tools.call("lookup_common_answer", {"question": question})
    return evidence["value"] if evidence else None


def private_mappings(schema, candidates, answers, *, semantic_first=False):
    tools = EvidenceTools(candidates, answers)
    adapter = select_adapter(getattr(schema, "url", ""))
    # Only already-adjudicated exact Q&A may bypass semantic search. The
    # curated alias resolver still guards against conflicting/null aliases.
    def answer_for(question):
        if semantic_first and lookup_answer(answers, question) is None:
            return None
        return _resolved(tools, question)

    result = {}
    resume_labels = KNOWN_LABELS["resume"] | adapter.resume_labels
    resume_fields = [field for field in schema.fields if not field.disabled and field.kind == "file"
                     and _normalized(field.label) in resume_labels and not getattr(field, "upload_mode", "")]
    for field in schema.fields:
        if (field.disabled or not field.locator or getattr(field, "repeat_section", "")
                or getattr(field, "upload_mode", "")):
            continue
        label = _normalized(field.label)
        if (len(resume_fields) == 1 and field == resume_fields[0]
                and getattr(field.locator, "matches", 0) == 1):
            result[field.id] = Mapping("upload", "resume", "local PDF (review only)")
            continue
        if field.kind == "checkbox":
            answer = lookup_answer(answers, field.label)
            if field.label and answer in {"true", "false"} and field.locator.matches == 1:
                result[field.id] = Mapping("check", "configured_answer", answer)
            continue
        if field.kind == "radio":
            if field.group and field.name and field.label and field.locator.matches == 1:
                answer = answer_for(field.group)
                group = [f for f in schema.fields if f.kind == "radio" and f.name == field.name]
                if (answer == field.label and all(f.group == field.group for f in group)
                        and sum(f.label == answer for f in group) == 1):
                    result[field.id] = Mapping("check", "configured_answer", "true")
            continue
        if field.kind in {"select", "aria_listbox"}:
            answer = answer_for(field.label)
            if answer and not field.options_truncated:
                matches = [o for o in field.options if o.label == answer]
                if len(matches) == 1 and not matches[0].disabled:
                    result[field.id] = Mapping("select" if field.kind == "select" else "aria_select", "configured_answer", answer)
            continue
        if field.kind not in {"text", "textarea", "email", "url", "tel"}:
            continue
        answer = answer_for(field.label)
        if answer is not None and answer.strip():
            result[field.id] = Mapping("fill", "configured_answer", answer)
            continue
        if semantic_first:
            continue
        key = None
        if label in KNOWN_LABELS["email"] and field.kind in {"text", "email"}:
            key = "email"
        elif (label in {"phone", "phone number", "mobile phone", "telephone"} | adapter.phone_labels
              and field.kind in {"text", "tel"}):
            key = "phone"
        elif label in KNOWN_LABELS["linkedin_url"] and field.kind in {"text", "url"}:
            key = "linkedin_url"
        elif label in {"website", "website url", "portfolio", "portfolio url"} and field.kind in {"text", "url"}:
            key = "website_urls"
        values = candidates.get(key, [])
        if key and len(values) == 1:
            result[field.id] = Mapping("fill", key, values[0])
    return result
