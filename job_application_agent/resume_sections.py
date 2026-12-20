"""Conservative section extraction; no inferred employers, degrees or dates."""
import re

HEADINGS = {
    "experience": "experience", "work experience": "experience",
    "professional experience": "experience", "employment history": "experience",
    "education": "education", "academic background": "education",
    "skills": "skills", "technical skills": "skills", "core competencies": "skills",
    "projects": "projects", "selected projects": "projects",
    "certifications": "certifications", "publications": "publications",
    "summary": "summary", "professional summary": "summary",
    "awards": "awards", "interests": "interests", "languages": "languages",
}


def section_candidates(text):
    """Return verbatim lines under recognized headings, preserving source order."""
    result = {}
    current = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        heading = re.sub(r"\s+", " ", line.rstrip(":").casefold())
        if heading in HEADINGS:
            current = HEADINGS[heading]
            continue
        if len(line) <= 80 and line.isupper() and line.endswith(":"):
            current = None
            continue
        if current:
            lines = result.setdefault("section_" + current, [])
            if len(lines) < 100 and len(line) <= 1000:
                lines.append(line)
    return result
