"""Opt-in local structural feedback, never raw applicant or site data.

A capture is an observation, not an annotated gold example or a telemetry event.
Only fixed enums, booleans and bounded ordinals cross the persistence boundary.
"""
from collections import Counter
import json
import os
from pathlib import Path
import tempfile
from uuid import uuid4

from job_application_agent.discovery import MAX_FIELDS

VERSION = 1
MAX_CAPTURE_PAGES = 10
MAX_REPORT_BYTES = 2_000_000
OUTPUT_DIRECTORY = Path("outputs/feedback")
ATS = ("generic", "workday", "greenhouse", "lever", "ashby", "other")
KINDS = ("text", "email", "url", "tel", "textarea", "file", "select", "aria_listbox",
         "checkbox", "radio", "select_multiple", "combobox", "other")
ACTIONS = ("fill", "select", "aria_select", "check", "upload", "other")
MAPPED = ("not_observed", "none", *ACTIONS)
PROPOSED = ("not_planned", "skip", *ACTIONS)
RESOLUTION = ("not_observed", "not_needed", "not_attempted", "ineligible", "skipped", "invalid", "supplied")
EXECUTION = ("not_attempted", "attempted", "applied", "verification_started", "verified")
PAGE_STAGES = ("discovery", "mapping", "resolution", "planning", "approval", "execution", "review")
STAGES = ("startup", *PAGE_STAGES, "page_navigation", "answer_memory", "manual_handoff")
OUTCOMES = ("completed", "cancelled", "failed")
PAGE_OUTCOMES = ("reviewed", "cancelled", "failed")
DISCOVERY = ("pending", "complete", "incomplete", "repeated")
LOCATORS = ("missing", "ambiguous", "unique")
ISSUES = ("none", "missing_evidence", "wrong_mapping", "unsupported_control", "planner_output",
          "verification", "navigation", "other")


def _enum(value, choices, fallback="other"):
    return value if type(value) is str and value in choices else fallback


def _action(mapping):
    return "none" if mapping is None else _enum(mapping.action, ACTIONS)


class PageFeedback:
    def __init__(self, number):
        self.data = {
            "number": number, "ats": "other", "discovery": "pending",
            "stage": "discovery", "outcome": "in_progress", "fields": [],
        }
        # Field IDs are transient lookup keys only. Never serialize this index.
        self._by_id = {}

    def discovered(self, schema, status):
        self.data["ats"] = _enum(schema.ats, ATS)
        self.data["discovery"] = status
        if status != "complete":
            return
        for ordinal, field in enumerate(schema.fields[:MAX_FIELDS], 1):
            record = {
                "ordinal": ordinal, "kind": _enum(field.kind, KINDS),
                "required": bool(field.required), "disabled": bool(field.disabled),
                "locator": ("missing" if field.locator is None else
                            "unique" if field.locator.matches == 1 else "ambiguous"),
                "options_truncated": bool(field.options_truncated),
                "initial_action": "not_observed", "resolution": "not_observed",
                "resolved_action": "not_observed", "proposed_action": "not_planned",
                "execution": "not_attempted",
            }
            self.data["fields"].append(record)
            self._by_id[field.id] = record

    def mapped(self, permitted):
        for field_id, record in self._by_id.items():
            action = _action(permitted.get(field_id))
            record["initial_action"] = record["resolved_action"] = action
            record["resolution"] = "not_attempted" if record["required"] and action == "none" else "not_needed"

    def resolved(self, field_id, status, action=None):
        record = self._by_id.get(field_id)
        if record is not None:
            record["resolution"] = _enum(status, RESOLUTION, "not_observed")
            if status == "supplied":
                record["resolved_action"] = _enum(action, ACTIONS)

    def planned(self, plan):
        for action in plan.actions:
            record = self._by_id.get(action.field)
            if record is not None:
                record["proposed_action"] = _enum(action.action, PROPOSED)

    def execution(self, field_id, status):
        record = self._by_id.get(field_id)
        if record is not None:
            record["execution"] = _enum(status, EXECUTION, "not_attempted")


class FeedbackCapture:
    def __init__(self):
        self.stage = "startup"
        self.pages = []
        self.browser_closed = False  # Internal-only; require confirmed close before preview.

    def start_page(self):
        self.stage = "discovery"
        page = PageFeedback(len(self.pages) + 1)
        self.pages.append(page)
        return page

    def phase(self, stage):
        self.stage = stage
        if self.pages and stage in PAGE_STAGES and self.pages[-1].data["outcome"] == "in_progress":
            self.pages[-1].data["stage"] = stage

    def reviewed(self):
        self.pages[-1].data["outcome"] = "reviewed"

    def finish(self, outcome):
        if self.pages and self.pages[-1].data["outcome"] == "in_progress":
            self.pages[-1].data["outcome"] = "failed" if outcome == "failed" else "cancelled"
        return {
            "version": VERSION, "session_outcome": outcome, "last_stage": self.stage,
            "operator_issue": "none", "pages": [page.data for page in self.pages],
        }


def _invalid():
    raise ValueError("Invalid structural feedback report.")


def _keys(value, names):
    if type(value) is not dict or set(value) != set(names):
        _invalid()


def _one(value, allowed):
    if type(value) is not str or value not in allowed:
        _invalid()


def _integer(value, expected):
    if type(value) is not int or value != expected:
        _invalid()


def validate_report(report):
    """Reject extra fields/strings, including tampered or mistakenly raw reports."""
    _keys(report, ("version", "session_outcome", "last_stage", "operator_issue", "pages"))
    _integer(report["version"], VERSION)
    _one(report["session_outcome"], OUTCOMES)
    _one(report["last_stage"], STAGES)
    _one(report["operator_issue"], ISSUES)
    pages = report["pages"]
    if type(pages) is not list or not 1 <= len(pages) <= MAX_CAPTURE_PAGES:
        _invalid()
    for number, page in enumerate(pages, 1):
        _keys(page, ("number", "ats", "discovery", "stage", "outcome", "fields"))
        _integer(page["number"], number)
        for name, choices in (("ats", ATS), ("discovery", DISCOVERY),
                              ("stage", PAGE_STAGES), ("outcome", PAGE_OUTCOMES)):
            _one(page[name], choices)
        fields = page["fields"]
        if (type(fields) is not list or len(fields) > MAX_FIELDS
                or bool(fields) != (page["discovery"] == "complete")):
            _invalid()
        if (number < len(pages) or report["session_outcome"] == "completed") and page["outcome"] != "reviewed":
            _invalid()
        if page["outcome"] == "reviewed" and (page["stage"] != "review" or page["discovery"] != "complete"):
            _invalid()
        for ordinal, field in enumerate(fields, 1):
            _keys(field, ("ordinal", "kind", "required", "disabled", "locator", "options_truncated",
                          "initial_action", "resolution", "resolved_action", "proposed_action", "execution"))
            _integer(field["ordinal"], ordinal)
            if any(type(field[name]) is not bool for name in ("required", "disabled", "options_truncated")):
                _invalid()
            for name, choices in (("kind", KINDS), ("locator", LOCATORS),
                                  ("initial_action", MAPPED), ("resolution", RESOLUTION),
                                  ("resolved_action", MAPPED), ("proposed_action", PROPOSED),
                                  ("execution", EXECUTION)):
                _one(field[name], choices)
            if field["resolution"] == "supplied":
                if (not field["required"] or field["initial_action"] != "none"
                        or field["resolved_action"] not in ACTIONS):
                    _invalid()
            elif field["resolved_action"] != field["initial_action"]:
                _invalid()
            if field["execution"] != "not_attempted" and (
                    field["proposed_action"] not in ACTIONS or page["stage"] not in {"execution", "review"}):
                _invalid()
            if page["outcome"] == "reviewed" and field["proposed_action"] not in {"skip", "not_planned"}:
                if field["execution"] != "verified":
                    _invalid()
    return report


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _invalid()
        result[key] = value
    return result


def load_report(path):
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(MAX_REPORT_BYTES + 1)
        if len(raw) > MAX_REPORT_BYTES:
            _invalid()
        report = json.loads(raw, object_pairs_hook=_unique_keys)
        return validate_report(report)
    except (OSError, ValueError, UnicodeError, RecursionError):
        raise ValueError("Unable to read a valid structural feedback report.") from None


def summarize_report(report):
    """Safe diagnostic counts for a human curator, not inferred gold labels."""
    validate_report(report)
    fields = [f for p in report["pages"] for f in p["fields"]]
    return {
        "pages": len(report["pages"]), "fields": len(fields),
        "reviewed_pages": sum(p["outcome"] == "reviewed" for p in report["pages"]),
        "incomplete_or_repeated_pages": sum(p["discovery"] in {"incomplete", "repeated"} for p in report["pages"]),
        "required_initially_unmapped": sum(f["required"] and f["initial_action"] == "none" for f in fields),
        "human_supplied": sum(f["resolution"] == "supplied" for f in fields),
        "required_still_unmapped": sum(f["required"] and f["resolved_action"] == "none" for f in fields),
        "mapped_but_proposed_skip": sum(f["resolved_action"] in ACTIONS and f["proposed_action"] == "skip" for f in fields),
        "attempted_not_verified": sum(f["execution"] in EXECUTION[1:-1] for f in fields),
        "locally_verified": sum(f["execution"] == "verified" for f in fields),
        "resolution_outcomes": dict(Counter(f["resolution"] for f in fields)),
        "terminal_page_stages": dict(Counter(p["stage"] for p in report["pages"])),
    }


def save_report(report, *, directory=OUTPUT_DIRECTORY):
    """Publish a new mode-0600 JSON file atomically; never overwrite an existing file."""
    validate_report(report)
    raw = (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()
    if len(raw) > MAX_REPORT_BYTES:
        _invalid()
    directory = Path(directory)
    for folder in (directory.parent, directory):
        if folder.is_symlink():
            raise ValueError("Feedback output directory must not be a symlink.")
        folder.mkdir(mode=0o700, exist_ok=True)
        if not folder.is_dir() or folder.is_symlink():
            raise ValueError("Invalid feedback output directory.")
    fd, temporary = tempfile.mkstemp(prefix=".feedback-", dir=directory)
    target = directory / f"feedback-{uuid4().hex}.json"
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, target)
    finally:
        os.unlink(temporary)
    return target


def review_and_save(capture, outcome, *, ask, show):
    """After browser closure only. No free-text annotation or automatic write."""
    if not capture.pages:
        return None
    try:
        report = capture.finish(outcome)
        issue = ask("Optional issue category (" + ", ".join(ISSUES) + "); Enter for none: ").strip().lower()
        report["operator_issue"] = _enum(issue, ISSUES, "none")
        validate_report(report)
        show("Local structural feedback preview (no raw labels, values or URLs):")
        show(json.dumps(report, indent=2, sort_keys=True))
        if ask("Type SAVE FEEDBACK to write a new local report, or Enter to discard: ").strip() != "SAVE FEEDBACK":
            show("Feedback discarded.")
            return None
        path = save_report(report)
    except (OSError, ValueError, EOFError, KeyboardInterrupt):
        show("Feedback not saved; application result is unchanged.")
        return None
    show("Structural feedback saved locally: " + str(path))
    return path
