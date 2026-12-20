"""Conservative local question matching; never infer an applicant answer."""
from dataclasses import dataclass
import re


def normalize(question):
    return " ".join(re.sub(r"[^\w]+", " ", question.casefold()).split())


def exact_normalize(question):
    """Whitespace/case normalization only; punctuation can change meaning (C++ vs C#)."""
    return " ".join(question.casefold().split())


# Keep legally distinct questions separate. No fuzzy matching of sponsorship,
# work authorization, consent, compensation, or demographic questions.
ALIASES = (
    ("are you willing to relocate", "willing to relocate", "relocation willingness"),
    ("what is your preferred work arrangement", "preferred work arrangement", "work arrangement preference"),
    ("how did you hear about us", "how did you hear about this opportunity", "how did you learn about this position"),
)


@dataclass(frozen=True)
class AnswerEvidence:
    value: str
    source_question: str
    match: str


def resolve_answer(answers, question):
    target = normalize(question)
    if not target:
        return None
    group = next((group for group in ALIASES if target in group), ())
    exact = [(key, value) for key, value in answers.items()
             if (normalize(key) == target if group else exact_normalize(key) == exact_normalize(question))]
    matches = [(key, value) for key, value in answers.items() if normalize(key) in group] if group else exact
    # Null or conflicting entries must never be overridden by an alias.
    if not matches or any(value is None or not value.strip() for _, value in matches):
        return None
    if len({value for _, value in matches}) != 1 or len(exact) > 1:
        return None
    key, value = exact[0] if exact else matches[0]
    return AnswerEvidence(value, key, "exact" if exact else "curated_alias")
