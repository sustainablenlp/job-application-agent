"""Explicit local persistence of human-approved, reusable answers."""
import json
import os
import re
import tempfile
from job_application_agent import prompts
from job_application_agent.applicant_tools import load_answers
from job_application_agent.evidence_matching import exact_normalize, normalize, ALIASES

REUSABLE = frozenset(ALIASES[0] + ALIASES[1])
REFERRAL = frozenset(ALIASES[2])
# Conservative exclusion of obvious sensitive or application-specific questions.
# This is not a classifier: only explicitly reviewed portable values may be remembered.
_EXCLUDED = re.compile(
    r"\b(?:password|passcode|pin|otp|one time code|security question|ssn|social security|"
    r"passport|tax id|date of birth|birth date|driver license|driver s license|"
    r"age|years old|over 18|race|ethnicity|gender|sexual orientation|disability|veteran|citizenship|national origin|"
    r"visa|sponsor(?:ship|ed)?|work authori[sz]ation|employment authorization|authorized to work|right to work|eligible to work|work permit|"
    r"criminal|background check|salary|compensation|pay expectation|"
    r"consent|certify|certification of truth|agree|acknowledge|attest|signature|"
    r"this company|this employer|this position|this role|this job|this opportunity|"
    r"our company|our organization|our team|referr(?:al|ed)|hear about us)\b"
)


def _group(question):
    if not isinstance(question, str) or not 0 < len(question.strip()) <= 500:
        return None
    if any(not ch.isprintable() for ch in question):
        return None
    target = normalize(question)
    if target in REUSABLE:
        return ("alias", next(group for group in ALIASES[:2] if target in group))
    if target in REFERRAL or not target or _EXCLUDED.search(target):
        return None
    return ("exact", exact_normalize(question))


def _eligible_value(value):
    return (isinstance(value, str) and 0 < len(value.strip()) <= 4000
            and all(ch.isprintable() or ch in "\n\r\t" for ch in value))


def merge_reviewed_answers(pages):
    """Keep portable candidates only when all known confirmations agree."""
    groups = {}
    for page in pages:
        for question, value in page.items():
            group = _group(question)
            if group is not None:
                groups.setdefault(group, []).append((question, value))
    return {matches[0][0]: matches[0][1] for matches in groups.values()
            if all(_eligible_value(value) for _, value in matches)
            and len({value for _, value in matches}) == 1}


def _updated_answers(baseline, confirmed, *, ask=input, show=print, automatic=False):
    updated = dict(baseline)
    for question, value in merge_reviewed_answers([confirmed]).items():
        group = _group(question)
        matches = [key for key in updated if _group(key) == group]
        if any(updated[key] == value for key in matches) and all(updated[key] == value for key in matches):
            continue
        if automatic:
            if any(updated[key] is not None and updated[key].strip() and updated[key] != value for key in matches):
                show("Not cached (conflicts with a saved answer): " + repr(question))
                continue
        else:
            show("Candidate reusable question: " + repr(question) + " = " + repr(value))
            if matches:
                show("Existing equivalent answers will be replaced: " + repr({key: updated[key] for key in matches}))
            show("Save only if this answer is reusable across employers and still correct; otherwise skip.")
            if ask(prompts.SAVE_ANSWER_PROMPT).strip() != "SAVE":
                continue
        for key in matches:
            del updated[key]
        updated[question] = value
    return updated


def _replace_answers(path, expected, updated):
    if path.is_symlink() or load_answers(path) != expected:
        raise ValueError("Answer bank changed; no answers saved.")
    if updated == expected:
        return False
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(updated, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink() or load_answers(path) != expected:
            raise ValueError("Answer bank changed; no answers saved.")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return True


def remember_answers(path, baseline, confirmed, *, ask=input, show=print, automatic=False):
    """Persist portable, reviewed answers; automatic mode never overwrites a conflicting value."""
    updated = _updated_answers(baseline, confirmed, ask=ask, show=show, automatic=automatic)
    if updated == baseline:
        return False
    return _replace_answers(path, baseline, updated)


def publish_confirmed_snapshot(path, baseline, previous, pages, *, show=print):
    """Reconcile explicit confirmations (including the active page) against the pre-run bank.

    A later contradictory page withdraws only what this run learned, restoring
    any pre-existing entry. The previous published snapshot protects concurrent
    bank edits; never blindly replace data.
    """
    learned = merge_reviewed_answers(pages)
    updated = _updated_answers(baseline, learned, automatic=True, show=show)
    _replace_answers(path, previous, updated)
    return updated


# Compatibility for callers that only publish after page review.
publish_reviewed_snapshot = publish_confirmed_snapshot
