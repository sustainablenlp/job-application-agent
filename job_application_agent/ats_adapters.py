"""Conservative local ATS profiles; no provider profile authorizes networking."""
from dataclasses import dataclass

from job_application_agent.managed import validate_url


@dataclass(frozen=True)
class ATSAdapter:
    name: str
    locator_attributes: tuple[str, ...] = ("id", "data-automation-id", "name")
    resume_labels: frozenset[str] = frozenset()
    phone_labels: frozenset[str] = frozenset()


GENERIC = ATSAdapter("generic")
WORKDAY = ATSAdapter(
    "workday", ("data-automation-id", "id", "name"),
    resume_labels=frozenset({"upload resume cv", "resume cv attachment"}),
    phone_labels=frozenset({"primary phone number", "mobile number"}),
)
GREENHOUSE = ATSAdapter(
    "greenhouse", resume_labels=frozenset({"attach resume", "attach resume cv"}),
)
LEVER = ATSAdapter(
    "lever", resume_labels=frozenset({"attach resume", "resume attachment"}),
)
ASHBY = ATSAdapter(
    "ashby", resume_labels=frozenset({"upload resume cv", "resume attachment"}),
)

_HOSTS = {
    "boards.greenhouse.io": GREENHOUSE,
    "job-boards.greenhouse.io": GREENHOUSE,
    "boards.eu.greenhouse.io": GREENHOUSE,
    "job-boards.eu.greenhouse.io": GREENHOUSE,
    "jobs.lever.co": LEVER,
    "jobs.eu.lever.co": LEVER,
    "jobs.ashbyhq.com": ASHBY,
}


def select_adapter(url: str) -> ATSAdapter:
    """Use only a validated origin, not page content, URL path or model guesses."""
    if not isinstance(url, str):
        return GENERIC
    try:
        host = validate_url(url)
    except ValueError:
        return GENERIC
    if host.endswith((".myworkdayjobs.com", ".myworkdaysite.com")):
        return WORKDAY
    return _HOSTS.get(host, GENERIC)
