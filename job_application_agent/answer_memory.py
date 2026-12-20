"""Persist only explicitly confirmed reusable answers in the existing answer bank."""
import json
import os
import tempfile
from job_application_agent.applicant_tools import load_answers
from job_application_agent.evidence_matching import normalize, ALIASES

# Narrow allowlist: never offer persistence for arbitrary site questions.
REUSABLE = frozenset(ALIASES[0] + ALIASES[1])


def remember_answers(path, baseline, confirmed, *, ask=input, show=print):
    updated = dict(baseline)
    for question, value in confirmed.items():
        target = normalize(question)
        if target not in REUSABLE:
            continue
        group = next(group for group in ALIASES if target in group)
        matches = [key for key in updated if normalize(key) in group]
        if any(updated[key] == value for key in matches) and all(updated[key] == value for key in matches):
            continue
        show("Reusable human-confirmed answer: " + repr(question) + " = " + repr(value))
        if matches:
            show("Existing equivalent answers will be replaced: " + repr({key: updated[key] for key in matches}))
        if ask("Type SAVE to remember this answer locally, or press Enter to skip: ").strip() != "SAVE":
            continue
        for key in matches:
            del updated[key]
        updated[question] = value
    if updated == baseline:
        return False
    if path.is_symlink() or load_answers(path) != baseline:
        raise ValueError("Answer bank changed; no answers saved.")
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(updated, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        if path.is_symlink() or load_answers(path) != baseline:
            raise ValueError("Answer bank changed; no answers saved.")
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return True
