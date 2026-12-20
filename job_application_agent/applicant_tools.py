"""Local, read-only applicant evidence tools. Never infer sensitive answers."""
import json
from pathlib import Path
import re

from pypdf import PdfReader


def read_resume(path: Path) -> str:
    if path.suffix.lower() != ".pdf" or path.stat().st_size > 10_000_000:
        raise ValueError("Expected a PDF no larger than 10 MB")
    reader = PdfReader(path)
    if reader.is_encrypted or len(reader.pages) > 30:
        raise ValueError("Encrypted or oversized resume")
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    if not text.strip():
        raise ValueError("No extractable text; scanned PDFs are unsupported")
    return text


def resume_candidates(text: str) -> dict:
    """Return evidence candidates, not verified applicant facts."""
    patterns = {
        "email": r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}",
        "phone": r"(?<!\w)(?:\+1[ .-]?)?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}(?!\w)",
        "website_urls": r"https?://[^\s<>]+",
    }
    return {key: list(dict.fromkeys(re.findall(pattern, text)))
            for key, pattern in patterns.items()}


def load_answers(path: Path) -> dict:
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or any(
        not isinstance(k, str) or not k.strip() or
        (v is not None and not isinstance(v, str))
        for k, v in data.items()
    ):
        raise ValueError("Answers must be a JSON object of strings or null")
    return data


def lookup_answer(answers: dict, question: str):
    """Exact normalized match only; unknown questions remain unresolved."""
    normalize = lambda s: " ".join(s.casefold().split())
    matches = [v for k, v in answers.items() if normalize(k) == normalize(question)]
    return matches[0] if len(matches) == 1 else None
