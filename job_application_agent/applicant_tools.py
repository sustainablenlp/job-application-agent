"""Local, read-only applicant evidence tools. Never infer sensitive answers."""
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from pypdf import PdfReader
from job_application_agent import prompts
from job_application_agent.resume_sections import section_candidates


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
    candidates = {key: list(dict.fromkeys(re.findall(pattern, text)))
                  for key, pattern in patterns.items()}
    linkedin = []
    for value in candidates["website_urls"]:
        try:
            url = urlsplit(value)
            if (url.scheme == "https" and url.hostname in {"linkedin.com", "www.linkedin.com"}
                    and not url.username and not url.password and url.port is None
                    and re.fullmatch(r"/in/[A-Za-z0-9_-]+/?", url.path)):
                linkedin.append(value)
        except ValueError:
            continue
    candidates["linkedin_url"] = linkedin
    candidates.update(section_candidates(text))
    return candidates


def load_answers(path: Path) -> dict:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate question in answer bank.")
            result[key] = value
        return result
    try:
        data = json.loads(path.read_text(), object_pairs_hook=unique)
    except json.JSONDecodeError:
        raise ValueError("Answers must be a JSON object of strings or null") from None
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

def _resume_digest(path: Path, cache: Path):
    if path.suffix.lower() != ".pdf" or path.stat().st_size > 10_000_000:
        raise ValueError("Expected a PDF no larger than 10 MB")
    if path.resolve() == cache.resolve():
        raise ValueError("Resume and cache must be different files")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _cached_record(cache, digest):
    if not cache.exists():
        return "new", None
    try:
        saved = json.loads(cache.read_text())
        if saved["sha256"] != digest:
            return "updated", None
        if saved["schema_version"] == 3:
            candidates = saved["candidates"]
            if isinstance(candidates, dict) and all(
                isinstance(v, list) and all(isinstance(x, str) for x in v)
                for v in candidates.values()
            ):
                return "unchanged", candidates
    except (ValueError, KeyError, TypeError, OSError, RecursionError):
        pass
    return "refresh_required", None


def resume_status(path: Path, cache: Path) -> str:
    """Report whether the local PDF differs from the previous extracted version."""
    return _cached_record(cache, _resume_digest(path, cache))[0]


def cached_resume_candidates(path: Path, cache: Path, ask=input) -> dict:
    """Reuse local evidence only after confirmation and a matching PDF hash."""
    import os
    import tempfile

    digest = _resume_digest(path, cache)
    status, candidates = _cached_record(cache, digest)
    from job_application_agent.telemetry import record_current
    record_current("resume_read", cache_status=status)
    if status == "unchanged":
        if ask(prompts.RESUME_REUSE_PROMPT).strip().lower() in {"y", "yes"}:
            if _resume_digest(path, cache) != digest:
                raise ValueError("Resume changed during confirmation")
            record_current("resume_read", cache_action="reuse")
            return candidates
    record_current("resume_read", cache_action="extract")
    candidates = resume_candidates(read_resume(path))
    if _resume_digest(path, cache) != digest:
        raise ValueError("Resume changed during extraction")
    cache.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=cache.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump({"schema_version": 3, "sha256": digest, "candidates": candidates}, handle)
        os.replace(temp, cache)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return candidates
