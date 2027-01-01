"""Local free-text draft corrections; no applicant feedback is sent to the planner."""
import re

from job_application_agent import prompts
from job_application_agent.evidence_matching import normalize
from job_application_agent.human_evidence import correction_mapping, correction_targets, question_answer


# Accept an explicit field/value edit, including the natural-language form
# "GitHub link is wrong, should be https://... instead". Never infer a value.
_PATTERNS = (
    re.compile(r"^(.+?)\s+is\s+(?:wrong|incorrect)\s*[,;.]?\s*(?:it\s+)?should\s+be\s+(.+)$", re.I | re.S),
    re.compile(r"^(.+?)\s+should\s+be\s+(.+)$", re.I | re.S),
    re.compile(r"^(?:change|correct|update|replace)\s+(.+?)\s+to\s+(.+)$", re.I | re.S),
    re.compile(r"^(.+?)\s*(?:=|:\s+)\s*(.+)$", re.S),
)


def _alias(label):
    key = normalize(label)
    for site in ("github", "linkedin"):
        if key in {site, f"{site} link", f"{site} url", f"{site} profile",
                   f"{site} profile link", f"{site} profile url"}:
            return site
    return key


def _target(targets, reference):
    key = reference.strip().casefold()
    exact = [target for target in targets if any(f.id.casefold() == key for f in target[1])]
    if exact:
        return exact[0]
    matches = [target for target in targets if _alias(target[2]) == _alias(reference)]
    return matches[0] if len(matches) == 1 else None


def _parse(text, targets):
    if text.lower().startswith("skip "):
        target = _target(targets, text[5:])
        return (target, None) if target else None
    for index, pattern in enumerate(_PATTERNS):
        match = pattern.fullmatch(text)
        if match:
            target = _target(targets, match.group(1))
            if target is None:
                return None
            value = match.group(2).strip()
            if index < 3:
                value = re.sub(r"\s+instead\.?$", "", value, flags=re.I).strip()
            return target, value
    return None


def choose_correction(schema, feedback, *, ask, show, record_context=None):
    """Return (decision, target, exact value or None for skip).

    Ambiguous free text falls back to an explicit field and answer. Every
    extracted correction is previewed and requires an APPLY response.
    """
    targets = correction_targets(schema, record_context=record_context)
    if not targets:
        show("There are no supported, uniquely identified controls to revise on this page.")
        return "BACK", None, None
    parsed = _parse(feedback.strip(), targets) if feedback.strip() else None
    if parsed is None:
        show("Feedback stays local. Choose one field and its exact replacement:")
        for field, _, question, _ in targets:
            show(f"{field.id}: {question!r}")
        ref = ask(prompts.DRAFT_FEEDBACK_FIELD).strip()
        if not ref:
            return "BACK", None, None
        target = _target(targets, ref)
        if target is None:
            show("Field not uniquely identified; no correction applied.")
            return "BACK", None, None
        show(f"Question: {target[2]!r}")
        if target[3] is not None:
            show("Allowed answers: " + repr(target[3]))
        value = ask(prompts.DRAFT_FEEDBACK_VALUE).strip()
        if not value:
            return "BACK", None, None
        parsed = (target, None if value == "SKIP FIELD" else value)
    target, value = parsed
    if value is not None:
        try:
            correction_mapping(target, value)
        except ValueError:
            show("The requested value is not a supported answer for this field; no correction applied.")
            return "BACK", None, None
        show("Proposed correction (not yet applied or cached):\n" + question_answer(target[2], value))
    else:
        show(f"Proposed correction: skip {target[0].id} ({target[2]!r}).")
    decision = ask(prompts.DRAFT_CORRECTION_CONFIRM).strip().upper()
    return (decision if decision in {"APPLY", "CANCEL"} else "BACK"), target, value
