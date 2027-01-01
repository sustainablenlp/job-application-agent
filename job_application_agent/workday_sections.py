"""Local, operator-approved expansion of Workday repeat sections and PDF drop zones."""
from time import monotonic
import re

from playwright.sync_api import Error

from job_application_agent import prompts
from job_application_agent.discovery import allowed_request, inspect_page, _redacted_url
from job_application_agent.human_evidence import SECTION_LABELS, question_answer
from job_application_agent.managed import ManagedError
from job_application_agent.telemetry import span

MAX_ENTRIES = 20
MAX_ADDITIONS = 40
_ENTRY_EVIDENCE = {
    "experience": ("section_experience", "employer, job title and dates if stated; exclude personal projects"),
    "education": ("section_education", "school and degree, with dates if stated"),
    "languages": ("section_languages", "spoken or written human languages, with proficiency only if stated"),
    "skills": ("section_skills", "one distinct technical or professional skill per line"),
}
_NATIVE_ADD = r"""el => el.isConnected && el.tagName === 'BUTTON' && el.type === 'button'
    && !['formaction','formmethod','formtarget','formenctype','aria-haspopup'].some(a => el.hasAttribute(a))
    && (!el.hasAttribute('role') || el.getAttribute('role') === 'button')
    && !el.closest('[hidden],[inert],[aria-hidden="true"]')"""


def _current(context, page, host, schema):
    if (page.is_closed() or not allowed_request("GET", page.url, host)
            or _redacted_url(page.url) != _redacted_url(schema.url)
            or any(other != page for other in context.pages)):
        raise ManagedError("Application page or tab changed during Workday section setup; reconcile before resuming.")
    current = inspect_page(page, schema.url, human_handoff=schema.human_handoff,
                           notices=schema.notices, http_status=schema.http_status)
    if current.blockers:
        raise ManagedError("Workday page discovery is incomplete; reconcile before resuming.")
    return current


def _section(schema, key):
    matches = [section for section in schema.repeat_sections if section.key == key]
    return matches[0] if len(matches) == 1 else None


def _entries(value):
    # Identifiers are data used to scope questions, never browser selectors.
    lines = [re.sub(r"^(?:[-*] |\d+[.)]\s+)", "", line.strip()).strip()
             for line in re.split(r"\r?\n|\s+\|\s+", value) if line.strip()]
    if (not lines or len(lines) > MAX_ENTRIES or any(not line or len(line) > 200
            or not all(ch.isprintable() for ch in line) for line in lines)
            or len({line.casefold() for line in lines}) != len(lines)):
        return None
    return lines


def _suggest_entries(section, candidates, evidence_tools, show):
    label = SECTION_LABELS[section.key]
    source_key, description = _ENTRY_EVIDENCE[section.key]
    if evidence_tools is not None:
        query = prompts.section_entries_query(label, description, MAX_ENTRIES)
        result = evidence_tools.call("search_semantic_evidence", {"query": query})
        for source in result["resume"]:
            show(f"Resume evidence {source['id']} ({source['section']}): {source['text']!r}")
        for source in result["answers"]:
            show(f"Saved evidence {source['id']}: " + question_answer(source["source_question"], source["value"]))
        draft = result.get("suggestion")
        confidence = result.get("confidence", "unrated")
        if draft and confidence != "low" and not result.get("conflict") and (entries := _entries(draft["value"])):
            show(f"Suggested {label} entries — confidence: {confidence}. Check every identity and their order.\n"
                 + "\n".join(entries))
            return "\n".join(entries)
        show(f"No reliable structured list proposed for {label}. Enter verified entries or skip.")
    if excerpts := candidates.get(source_key):
        show(f"Cached resume {label} excerpts (local):\n" + "\n".join(repr(line) for line in excerpts))
    return ""


def prepare_repeated_sections(context, page, host, schema, candidates, *, evidence_tools, ask, show,
                              cancelled=None):
    """Confirm a roster separately per section, create only missing rows offline."""
    if schema.ats != "workday" or not schema.repeat_sections:
        return schema, {}
    record_context = {}
    additions = 0
    for original in schema.repeat_sections:
        section = _section(schema, original.key)
        if section is None or section.key not in SECTION_LABELS:
            continue
        with span("section_setup", section=section.key, existing_row_count=len(section.rows)) as trace:
            trace.record(approved=False, added_row_count=0)
            if section.ambiguous:
                show(f"{section.label}: row structure or Add control is ambiguous. No automated additions or row fills.")
                trace.record(status="ambiguous")
                continue
            if cancelled is not None and cancelled():
                raise ManagedError("Cancelled before Workday section setup.")
            suggested = _suggest_entries(section, candidates, evidence_tools, show)
            # Do not reassign existing rows silently on resume. The user sees
            # current row count and confirms identities in the browser's order.
            while True:
                show(f"{section.label}: {len(section.rows)} existing row(s). "
                     "Enter one distinct resume entry per line, in visible row order (CLI: separate entries with space | space, or type CONFIRM for the displayed suggestion). "
                     "Existing rows are reused; only missing rows will be added. "
                     "Confirming permits the corresponding offline Add clicks, not form filling.")
                response = ask(prompts.SectionEntriesPrompt(section=section.key, existing_count=len(section.rows),
                                                            suggested_entries=suggested)).strip()
                if response == "CONFIRM" and suggested:
                    response = suggested
                if response == "CANCEL":
                    raise ManagedError("Application preparation cancelled during section setup.")
                if not response:
                    trace.record(status="skipped")
                    break
                entries = _entries(response)
                if entries is None:
                    show(f"Enter 1–{MAX_ENTRIES} distinct, nonblank entry identities, one per line (200 characters each).")
                    continue
                missing = max(0, len(entries) - len(section.rows))
                if missing and (not section.selector or additions + missing > MAX_ADDITIONS):
                    show("No unique supported Add button or addition limit reached. Enter only existing rows or skip.")
                    continue
                trace.record(approved=True, requested_row_count=len(entries))
                for _ in range(missing):
                    if cancelled is not None and cancelled():
                        raise ManagedError("Cancelled before the next Add click.")
                    if _current(context, page, host, schema).snapshot_id != schema.snapshot_id:
                        raise ManagedError("Workday form changed before Add; no further clicks.")
                    old_rows = section.rows
                    control = page.locator(section.selector)
                    if control.count() != 1 or not control.is_visible() or not control.is_enabled():
                        raise ManagedError("Approved Workday Add button is no longer uniquely actionable.")
                    handle = control.element_handle(timeout=3000)
                    if handle is None or not handle.evaluate(_NATIVE_ADD):
                        raise ManagedError("Approved Workday Add button changed; no click performed.")
                    try:
                        handle.click(timeout=3000)
                    except Error:
                        raise ManagedError("Workday Add may have been attempted; reconcile before resuming. No retry.") from None
                    # Require one new identifiable row appended to this section.
                    # A failed or ambiguous change is never retried automatically.
                    deadline = monotonic() + 5
                    expanded = None
                    last_snapshot = None
                    stable = 0
                    other_sections = tuple((s.key, s.rows) for s in schema.repeat_sections if s.key != section.key)
                    while monotonic() < deadline:
                        if cancelled is not None and cancelled():
                            raise ManagedError("Cancelled after Add; reconcile the site before resuming.")
                        fresh = _current(context, page, host, schema)
                        after = _section(fresh, section.key)
                        if tuple((s.key, s.rows) for s in fresh.repeat_sections if s.key != section.key) != other_sections:
                            break
                        if (after and not after.ambiguous and len(after.rows) == len(old_rows) + 1
                                and after.rows[:-1] == old_rows):
                            stable = stable + 1 if fresh.snapshot_id == last_snapshot else 1
                            last_snapshot = fresh.snapshot_id
                            if stable >= 2:
                                expanded = fresh, after
                                break
                        else:
                            stable = 0
                            last_snapshot = None
                        if after and (after.ambiguous or len(after.rows) > len(old_rows) + 1):
                            break
                        page.wait_for_timeout(250)
                    if expanded is None:
                        trace.record(status="unverified")
                        raise ManagedError("Workday Add did not reveal exactly one identifiable new row. "
                                           "No further clicks; reconcile in the browser before resuming.")
                    schema, section = expanded
                    additions += 1
                    trace.record(added_row_count=len(section.rows) - len(original.rows))
                for row, entry in zip(section.rows, entries):
                    record_context[(section.key, row)] = entry
                trace.record(status="ready", resolved_row_count=min(len(section.rows), len(entries)))
                show(f"{section.label}: {min(len(section.rows), len(entries))} row(s) associated with confirmed entries.")
                break
    return schema, record_context


def _upload_field(schema):
    fields = [field for field in schema.fields if field.kind == "file" and field.upload_mode == "online"]
    return fields[0] if len(fields) == 1 else None


def prepare_resume_upload(context, page, host, schema, pdf, *, ask, show, cancelled=None):
    """One separately authorized native PDF attachment operation in a Workday drop zone."""
    field = _upload_field(schema)
    if schema.ats != "workday" or field is None:
        return schema
    with span("resume_upload", existing_attachment=field.attachment_listed or field.attachment_selected) as trace:
        trace.record(authorized=False, attempted=False, attachment_listed=False)
        if field.attachment_listed or field.attachment_selected:
            trace.record(status="existing")
            show("Resume drop zone already shows an attachment or file selection; no duplicate upload. "
                 "Its server receipt and bytes are not verified.")
            return schema
        if field.disabled or not field.locator or field.locator.matches != 1:
            trace.record(status="unavailable")
            show("Resume drop zone cannot be uniquely targeted; no upload.")
            return schema
        show("Workday Resume/CV drop zone: attach your cached PDF (resume.pdf). "
             "Approving this single operation temporarily enables native HTTP(S) networking; "
             "the site may send the PDF or autosave applicant data immediately. No Submit click.")
        decision = ask(prompts.RESUME_UPLOAD_PROMPT).strip()
        if decision == "CANCEL":
            raise ManagedError("Cancelled before resume upload.")
        if decision != "UPLOAD":
            trace.record(status="skipped")
            return schema
        trace.record(authorized=True)
        if cancelled is not None and cancelled():
            raise ManagedError("Cancelled before resume upload.")
        if _current(context, page, host, schema).snapshot_id != schema.snapshot_id:
            raise ManagedError("Resume drop zone changed before approval; no upload attempted.")
        from job_application_agent.online_handoff import native_http_window
        fresh = schema
        listed = False
        with native_http_window(context):
            if _current(context, page, host, schema).snapshot_id != schema.snapshot_id:
                raise ManagedError("Resume drop zone changed before upload; no upload attempted.")
            control = page.locator(field.locator.selector)
            if (control.count() != 1 or not control.is_enabled(timeout=3000)
                    or not control.evaluate(r"""el => el.isConnected && el.tagName === 'INPUT' && el.type === 'file'
                        && (!el.accept || /(?:pdf|application\/\*|\*\/\*|\.(?:pdf))(?:,|\s|$)/i.test(el.accept))""")):
                raise ManagedError("Approved resume target is not a unique enabled PDF file input.")
            if cancelled is not None and cancelled():
                raise ManagedError("Cancelled before resume upload.")
            trace.record(attempted=True)
            try:
                # Playwright can attach to a hidden native file input without
                # clicking an OS file chooser or arbitrary drop target.
                control.set_input_files({"name": "resume.pdf", "mimeType": "application/pdf", "buffer": pdf}, timeout=5000)
            except Error:
                raise ManagedError("Resume attachment may have been attempted; reconcile before resuming. No retry.") from None
            deadline = monotonic() + 15
            stable = 0
            while monotonic() < deadline:
                if cancelled is not None and cancelled():
                    raise ManagedError("Cancelled after resume attachment; check the actual site before resuming.")
                fresh = _current(context, page, host, schema)
                target = _upload_field(fresh)
                if target and target.upload_error:
                    break
                if target and target.expected_attachment_listed:
                    stable += 1
                    if stable >= 3:
                        listed = True
                        break
                else:
                    stable = 0
                page.wait_for_timeout(500)
        # Native networking is closed before showing the result or proceeding.
        fresh = _current(context, page, host, schema)
        target = _upload_field(fresh)
        if listed and target and target.expected_attachment_listed and not target.upload_error:
            trace.record(status="listed", attachment_listed=True)
            show("resume.pdf is listed by the application UI. A server receipt/content hash has not been verified.")
        else:
            trace.record(status="unverified")
            show("Resume upload was attempted but no stable attachment listing was verified. "
                 "Check the browser for an upload error. No automatic retry; prior changes may persist.")
            if ask(prompts.RESUME_UPLOAD_UNVERIFIED_PROMPT).strip() != "CONTINUE":
                raise ManagedError("Stopped after unverified resume attachment; reconcile before resuming.")
        return fresh
