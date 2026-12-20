"""Offline automated preparation; optional explicitly authorized manual takeover."""
import hashlib
from pathlib import Path

from job_application_agent.discovery import inspect_page, snapshot_after_handoff, _manual_decision
from job_application_agent.managed import ManagedError, validate_url
from job_application_agent.discovered_planning import draft_discovered_plan
from job_application_agent.private_planning import private_mappings
from job_application_agent.applicant_tools import cached_resume_candidates, load_answers
from job_application_agent.telemetry import span


def execute_offline(page, schema, plan, permitted, pdf, *, observe=None):
    """Caller must isolate networking and obtain approval before calling."""
    if plan.snapshot_id != schema.snapshot_id or schema.blockers:
        raise ManagedError("Invalid or incomplete approved snapshot.")
    fields = {f.id: f for f in schema.fields}
    if len(plan.actions) != len(fields) or {a.field for a in plan.actions} != set(fields):
        raise ManagedError("Plan does not cover the snapshot.")
    expected = []
    for action in plan.actions:
        if action.action == "skip":
            if action.value is not None or action.profile_key is not None:
                raise ManagedError("Invalid skip.")
            continue
        mapping = permitted.get(action.field)
        field = fields[action.field]
        if not mapping or (action.action, action.profile_key, action.value) != (
            mapping.action, mapping.profile_key, mapping.value
        ) or field.disabled or not field.locator or field.locator.matches != 1:
            raise ManagedError("Unsupported or ambiguous approved action.")
        if action.action == "fill" and field.kind not in {"text", "email", "url", "tel", "textarea"}:
            raise ManagedError("Unsupported fill control.")
        if action.action == "upload" and field.kind != "file":
            raise ManagedError("Unsupported upload control.")
        if action.action in {"select", "aria_select"}:
            matches = [o for o in field.options if o.label == action.value]
            if field.kind != ("select" if action.action == "select" else "aria_listbox") or field.options_truncated or len(matches) != 1 or matches[0].disabled:
                raise ManagedError("Unsupported or ambiguous select option.")
        if action.action == "check":
            if field.kind not in {"radio", "checkbox"} or action.value not in {"true", "false"}:
                raise ManagedError("Unsupported choice action.")
            if field.kind == "radio" and action.value != "true":
                raise ManagedError("Cannot clear a radio option.")
        if action.action not in {"fill", "upload", "select", "check", "aria_select"}:
            raise ManagedError("Unsupported action.")
        expected.append((field, action))

    def check_snapshot():
        from job_application_agent.discovery import _redacted_url
        if _redacted_url(page.url) != _redacted_url(schema.url):
            raise ManagedError("Page navigated; stopped.")
        current = inspect_page(page, schema.url, human_handoff=schema.human_handoff,
                               notices=schema.notices, http_status=schema.http_status)
        if current.snapshot_id != schema.snapshot_id:
            raise ManagedError("Form changed; stopped. Restart discovery.")

    def locate(field):
        loc = page.locator(field.locator.selector)
        if loc.count() != 1 or not loc.is_visible() or not loc.is_enabled():
            raise ManagedError("Approved control changed; stopped.")
        return loc

    for field, action in expected:
        if observe is not None:
            observe(field.id, "attempted")
        check_snapshot()
        loc = locate(field)
        if action.action == "fill":
            loc.fill(action.value, timeout=3000)
        elif action.action == "select":
            loc.select_option(label=action.value, timeout=3000)
        elif action.action == "aria_select":
            from job_application_agent.aria_controls import select_listbox
            select_listbox(page, loc, action.value)
        elif action.action == "check":
            if not loc.evaluate("(el) => el.tagName === 'INPUT' && ['radio', 'checkbox'].includes(el.type)"):
                raise ManagedError("Custom choice widgets are unsupported.")
            loc.set_checked(action.value == "true", timeout=3000)
        else:
            loc.set_input_files({"name": "resume.pdf", "mimeType": "application/pdf",
                                 "buffer": pdf}, timeout=3000)
        if observe is not None:
            observe(field.id, "applied")
    check_snapshot()
    for field, action in expected:
        if observe is not None:
            observe(field.id, "verification_started")
        loc = locate(field)
        if action.action == "fill":
            if loc.input_value(timeout=3000) != action.value:
                raise ManagedError("Field verification failed.")
        elif action.action == "select":
            if loc.evaluate("(el) => el.selectedOptions.length === 1 ? el.selectedOptions[0].label.replace(/\\s+/g, ' ').trim().slice(0, 200) : null") != action.value:
                raise ManagedError("Select verification failed.")
        elif action.action == "aria_select":
            from job_application_agent.aria_controls import verify_listbox
            verify_listbox(page, loc, action.value)
        elif action.action == "check":
            if loc.is_checked(timeout=3000) != (action.value == "true"):
                raise ManagedError("Choice verification failed.")
        elif not loc.evaluate("(el) => el.files.length === 1 && el.files[0].name === 'resume.pdf' && el.files[0].size === " + str(len(pdf))):
            raise ManagedError("Resume selection verification failed.")
        if observe is not None:
            observe(field.id, "verified")
    return len(expected)


MAX_PAGES = 10


def validate_page_limit(max_pages):
    if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES:
        raise ValueError(f"Page limit must be between 1 and {MAX_PAGES}.")
    return max_pages


def _prepare_page(client, page, schema, model, candidates, configured, pdf, *, embedding_model, ask, show,
                  capture=None):
    """One schema, one fresh plan, one approval and one review."""
    confirmed = {}
    feedback = capture.pages[-1] if capture is not None else None
    if capture is not None:
        capture.phase("mapping")
    permitted = private_mappings(schema, candidates, configured)
    if feedback is not None:
        feedback.mapped(permitted)
    if any(f.required and f.id not in permitted for f in schema.fields):
        if capture is not None:
            capture.phase("resolution")
        if not _manual_decision("Resolve missing required answers locally? RESOLVE or CANCEL: ", "RESOLVE", ask, show):
            return None
        from job_application_agent.human_evidence import resolve_required
        evidence_tools = None
        if embedding_model is not None:
            from job_application_agent.evidence_tools import EvidenceTools
            from job_application_agent.semantic_evidence import LocalSentenceEncoder
            evidence_tools = EvidenceTools(candidates, configured, encode=LocalSentenceEncoder(embedding_model))
        permitted = resolve_required(schema, permitted, ask=ask, show=show,
                                     confirmed=confirmed, evidence_tools=evidence_tools,
                                     **({"observe": feedback.resolved} if feedback is not None else {}))
    if capture is not None:
        capture.phase("planning")
    with span("planning"):
        plan = draft_discovered_plan(client, schema, model, permitted=permitted, show=show)
    if feedback is not None:
        feedback.planned(plan)
        capture.phase("approval")
    show(plan.as_json())
    show("Resume SHA-256: " + hashlib.sha256(pdf).hexdigest())
    if not _manual_decision("APPROVE exact offline actions, or CANCEL: ", "APPROVE", ask, show):
        return None
    if capture is not None:
        capture.phase("execution")
    with span("execution"):
        count = execute_offline(page, schema, plan, permitted, pdf,
                                **({"observe": feedback.execution} if feedback is not None else {}))
    if capture is not None:
        capture.phase("review")
    show(f"Verified {count} approved controls locally. No server upload or submission verified.")
    if not _manual_decision("Review offline browser: REVIEWED or CANCEL: ", "REVIEWED", ask, show):
        return None
    if capture is not None:
        capture.reviewed()
    return confirmed


def _next_page_decision(ask, show):
    while True:
        decision = ask("NEXT to navigate manually, FINISH preparation, or CANCEL: ").strip().upper()
        if decision in {"NEXT", "FINISH", "CANCEL"}:
            return decision
        show("Enter NEXT, FINISH or CANCEL.")


def prepare_pages(client, context, page, host, url, model, candidates, configured, pdf, *,
                  max_pages, online_paths, embedding_model, ask, show, upload_expectation=None, capture=None):
    """Prepare reviewed page snapshots in one isolated, temporary browser context.

    Returns page-local confirmed answers only on successful preparation; None
    on cancellation. Field IDs, approved actions and new answers never carry
    over automatically between snapshots.
    """
    from job_application_agent.online_handoff import manual_transition
    validate_page_limit(max_pages)
    seen = set()
    reviewed = []
    for number in range(1, max_pages + 1):
        feedback = capture.start_page() if capture is not None else None
        with span("discovery"):
            schema = snapshot_after_handoff(context, page, host, url, already_isolated=number > 1)
        if schema.blockers or not schema.fields:
            if feedback is not None:
                feedback.discovered(schema, "incomplete")
            raise ManagedError("Incomplete discovery; no actions performed on this page.")
        # Ignore handoff notices and query/fragment tokens. Repeated structural
        # snapshots (including revisiting an earlier step) are not new pages.
        signature = (schema.url, schema.fields)
        if signature in seen:
            if feedback is not None:
                feedback.discovered(schema, "repeated")
            raise ManagedError("Repeated application page; stopped without executing another plan.")
        seen.add(signature)
        if feedback is not None:
            feedback.discovered(schema, "complete")
        show(f"Preparing application page {number} (limit {max_pages}, ATS profile: {schema.ats}).")
        confirmed = _prepare_page(client, page, schema, model, candidates, configured, pdf,
                                  embedding_model=embedding_model, ask=ask, show=show, capture=capture)
        if confirmed is None:
            return None
        reviewed.append(confirmed)
        if number == max_pages:
            if max_pages > 1:
                show("Page limit reached; automated preparation is finished.")
            break
        if capture is not None:
            capture.phase("page_navigation")
        decision = _next_page_decision(ask, show)
        if decision == "CANCEL":
            return None
        if decision == "FINISH":
            break
        if not manual_transition(context, page, host, online_paths, ask=ask, show=show,
                                 upload_expectation=upload_expectation):
            return None
    return reviewed


def prepare_offline(client, url, model, resume: Path, answers: Path, cache: Path, *, online_paths=(),
                    embedding_model=None, max_pages=1, upload_receipt=None, capture_feedback=False,
                    ask=input, show=print):
    if not capture_feedback:
        return _prepare_offline(client, url, model, resume, answers, cache, online_paths=online_paths,
                                embedding_model=embedding_model, max_pages=max_pages,
                                upload_receipt=upload_receipt, ask=ask, show=show)
    from job_application_agent.feedback_capture import FeedbackCapture, review_and_save
    capture = FeedbackCapture()
    outcome = "failed"
    try:
        result = _prepare_offline(client, url, model, resume, answers, cache, online_paths=online_paths,
                                  embedding_model=embedding_model, max_pages=max_pages, upload_receipt=upload_receipt,
                                  ask=ask, show=show, capture=capture)
        outcome = "completed" if result else "cancelled"
        return result
    except (KeyboardInterrupt, EOFError):
        # Do not ask for more input after an interrupt or closed terminal.
        outcome = None
        raise
    finally:
        # The inner workflow closes the browser before the capture preview.
        if outcome is not None and capture.pages and capture.browser_closed:
            review_and_save(capture, outcome, ask=ask, show=show)


def _prepare_offline(client, url, model, resume, answers, cache, *, online_paths, embedding_model,
                     max_pages, upload_receipt, ask, show, capture=None):
    from playwright.sync_api import sync_playwright, Error
    from job_application_agent.online_handoff import validate_paths, manual_online
    online_paths = validate_paths(online_paths)
    validate_page_limit(max_pages)
    host = validate_url(url)
    from job_application_agent.upload_receipt import UploadExpectation, load_receipt_contract
    contract = load_receipt_contract(upload_receipt, online_paths) if upload_receipt is not None else None
    if not _manual_decision("Open authorized site for manual sign-in? START or CANCEL: ", "START", ask, show):
        return False
    with span("resume_read"):
        if resume.suffix.lower() != ".pdf" or resume.stat().st_size > 10_000_000:
            raise ManagedError("Expected PDF no larger than 10 MB.")
        pdf = resume.read_bytes()
        candidates = cached_resume_candidates(resume, cache, ask=ask)
        if resume.read_bytes() != pdf:
            raise ManagedError("Resume changed during extraction.")
    upload_expectation = UploadExpectation(contract, hashlib.sha256(pdf).hexdigest()) if contract is not None else None
    with span("answer_load"):
        configured = load_answers(answers)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False)
            page = context.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            show("Sign in manually and navigate to the application. Do not fill or submit.")
            if not _manual_decision("CONTINUE to isolate browser offline, or CANCEL: ", "CONTINUE", ask, show):
                return False
            reviewed = prepare_pages(client, context, page, host, url, model, candidates, configured, pdf,
                                     max_pages=max_pages, online_paths=online_paths,
                                     embedding_model=embedding_model, ask=ask, show=show,
                                     upload_expectation=upload_expectation, capture=capture)
            if reviewed is None:
                return False
            if capture is not None:
                capture.phase("answer_memory")
            from job_application_agent.answer_memory import merge_reviewed_answers, remember_answers
            confirmed = merge_reviewed_answers(reviewed)
            if confirmed:
                if answers.resolve() in {resume.resolve(), cache.resolve()}:
                    raise ManagedError("Answer bank must be separate from resume and cache.")
                remember_answers(answers, configured, confirmed, ask=ask, show=show)
            if online_paths:
                if capture is not None:
                    capture.phase("manual_handoff")
                return manual_online(context, page, host, online_paths, ask=ask, show=show,
                                     upload_expectation=upload_expectation)
            return True
        except Error:
            raise ManagedError("Browser preparation stopped; any authorized online changes may persist.") from None
        finally:
            browser.close()
            if capture is not None:
                capture.browser_closed = True
