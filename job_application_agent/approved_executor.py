"""Offline automated preparation; optional explicitly authorized manual takeover."""
import hashlib
from pathlib import Path

from job_application_agent import prompts
from job_application_agent.discovery import COMPOSITE_TEXT_SELECTOR, NATIVE_FILL_CONTROL, inspect_page
from job_application_agent.human_evidence import question_answer, correction_mapping, _question
from job_application_agent.draft_feedback import choose_correction
from job_application_agent.managed import ManagedError
from job_application_agent.tools import (
    snapshot_form as snapshot_after_handoff, confirm as _manual_decision,
    draft_form_plan as draft_discovered_plan, map_fields as private_mappings,
    load_resume_evidence as cached_resume_candidates, load_common_answers as load_answers,
    launch_chromium, open_application, validate_application_url as validate_url,
    DEFAULT_BROWSER, BROWSER_LABELS, validate_browser,
    validate_post_paths, load_upload_receipt_contract, upload_expectation as make_upload_expectation,
    publish_confirmed_snapshot, execute_approved_plan, click_next_offline, click_next_online,
    ask_questions, evidence_session, needs_human_input,
)
from job_application_agent.telemetry import span, record_current, record_ancestor
from job_application_agent.telemetry_schema import (
    MODELS, ACTIONS, enum_value, plan_counts, discovery_counts, candidate_count,
)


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
        if action.action == "fill" and field.kind not in {"text", "email", "url", "tel", "textarea", "number", "date", "month"}:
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

    phase = "preflight"
    def operation():
        return "verification" if phase == "verify" else "execution"

    def check_snapshot():
        from job_application_agent.discovery import _redacted_url
        if _redacted_url(page.url) != _redacted_url(schema.url):
            record_current(operation(), failure_reason="page_changed")
            raise ManagedError("Page navigated; stopped.")
        current = inspect_page(page, schema.url, human_handoff=schema.human_handoff,
                               notices=schema.notices, http_status=schema.http_status)
        if current.snapshot_id != schema.snapshot_id:
            record_current(operation(), failure_reason="form_changed")
            raise ManagedError("Form changed; stopped. Restart discovery.")

    from playwright.sync_api import Error, TimeoutError

    def field_error(field, action, reason):
        # Local operator context only. Never include attempted values, raw
        # Playwright error text, selectors, or page URLs in the error.
        codes = {
            "approved control is missing or ambiguous": "control_missing_or_ambiguous",
            "approved control is not visible": "control_hidden",
            "approved control is not enabled": "control_disabled",
            "control is not a supported native editable text field": "unsupported_control",
            "control is not editable": "control_not_editable",
            "custom choice widgets are unsupported": "unsupported_control",
            "Playwright timed out waiting for the selected control": "playwright_timeout",
            "Playwright could not complete the control operation": "playwright_error",
        }
        record_current(operation(), failure_reason=codes.get(reason, "verification_mismatch"),
                       failed_action_type=enum_value(action.action, ACTIONS))
        return ManagedError(
            f"Offline {action.action} failed for {field.id} ({field.label or 'Unlabeled control'!r}): "
            f"{reason}. Review this control manually before restarting or resuming; "
            "no force-fill or automatic retry was performed."
        )

    def locate(field, action, *, for_action=False):
        loc = page.locator(field.locator.selector)
        if loc.count() != 1:
            raise field_error(field, action, "approved control is missing or ambiguous")
        if not loc.is_visible():
            raise field_error(field, action, "approved control is not visible")
        if not loc.is_enabled(timeout=3000):
            raise field_error(field, action, "approved control is not enabled")
        if for_action and action.action == "fill":
            if not loc.evaluate(NATIVE_FILL_CONTROL, COMPOSITE_TEXT_SELECTOR, timeout=3000):
                raise field_error(field, action, "control is not a supported native editable text field")
            if not loc.is_editable(timeout=3000):
                raise field_error(field, action, "control is not editable")
        return loc

    def browser_failure(field, action, exc):
        reason = ("Playwright timed out waiting for the selected control" if isinstance(exc, TimeoutError)
                  else "Playwright could not complete the control operation")
        return field_error(field, action, reason)

    # Read-only preflight checks every approved control before the first
    # mutation, so a known uneditable field does not leave a partial page.
    record_current("execution", phase="preflight", preflight_passed_count=0, attempted_action_count=0,
                   applied_action_count=0, verified_action_count=0)
    check_snapshot()
    for index, (field, action) in enumerate(expected, 1):
        try:
            locate(field, action, for_action=True)
            record_current("execution", preflight_passed_count=index)
        except Error as exc:
            raise browser_failure(field, action, exc) from None

    phase = "apply"
    record_current("execution", phase=phase)
    for index, (field, action) in enumerate(expected, 1):
        record_current("execution", attempted_action_count=index)
        if observe is not None:
            observe(field.id, "attempted")
        check_snapshot()
        try:
            loc = locate(field, action, for_action=True)
            if action.action == "fill":
                loc.fill(action.value, timeout=3000)
            elif action.action == "select":
                loc.select_option(label=action.value, timeout=3000)
            elif action.action == "aria_select":
                from job_application_agent.aria_controls import select_listbox
                select_listbox(page, loc, action.value)
            elif action.action == "check":
                if not loc.evaluate("(el) => el.tagName === 'INPUT' && ['radio', 'checkbox'].includes(el.type)"):
                    raise field_error(field, action, "custom choice widgets are unsupported")
                loc.set_checked(action.value == "true", timeout=3000)
            else:
                loc.set_input_files({"name": "resume.pdf", "mimeType": "application/pdf",
                                     "buffer": pdf}, timeout=3000)
        except Error as exc:
            raise browser_failure(field, action, exc) from None
        record_current("execution", applied_action_count=index)
        if observe is not None:
            observe(field.id, "applied")
    phase = "verify"
    record_current("execution", phase=phase)
    with span("verification", expected_control_count=len(expected)) as verification:
        verification.record(verified_control_count=0)
        check_snapshot()
        for index, (field, action) in enumerate(expected, 1):
            if observe is not None:
                observe(field.id, "verification_started")
            try:
                loc = locate(field, action)
                if action.action == "fill":
                    if loc.input_value(timeout=3000) != action.value:
                        raise field_error(field, action, "the observed value did not match the approved answer")
                elif action.action == "select":
                    if loc.evaluate(r"(el) => el.selectedOptions.length === 1 ? el.selectedOptions[0].label.replace(/\s+/g, ' ').trim().slice(0, 200) : null") != action.value:
                        raise field_error(field, action, "the selected option did not match the approved answer")
                elif action.action == "aria_select":
                    from job_application_agent.aria_controls import verify_listbox
                    verify_listbox(page, loc, action.value)
                elif action.action == "check":
                    if loc.is_checked(timeout=3000) != (action.value == "true"):
                        raise field_error(field, action, "the checked state did not match the approved answer")
                elif not loc.evaluate("(el) => el.files.length === 1 && el.files[0].name === 'resume.pdf' && el.files[0].size === " + str(len(pdf))):
                    raise field_error(field, action, "the selected PDF did not match the approved attachment")
            except Error as exc:
                raise browser_failure(field, action, exc) from None
            verification.record(verified_control_count=index)
            record_ancestor("execution", verified_action_count=index)
            if observe is not None:
                observe(field.id, "verified")
    record_current("execution", verified_action_count=len(expected))
    return len(expected)


MAX_PAGES = 10
MAX_NAVIGATION_RETRIES = 3


def validate_page_limit(max_pages):
    if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES:
        raise ValueError(f"Page limit must be between 1 and {MAX_PAGES}.")
    return max_pages


def _prepare_page(client, page, schema, model, candidates, configured, pdf, *, semantic_search, ask, show,
                  capture=None, cancelled=None, evidence_answers=None, on_answer=None, record_context=None):
    """One schema, revisable draft, final plan approval and browser review."""
    confirmed, confirmed_fields = {}, {}
    manual_selectors = [field for field in schema.fields if field.kind == "combobox"]

    def display_label(field):
        return (_question(field, [field], record_context) or field.label
                or "Unlabeled control")

    def show_manual_selectors():
        if manual_selectors:
            show("Searchable selectors left for manual selection (the agent cannot verify their selected values):")
            for field in manual_selectors:
                show(f"{field.id}: {display_label(field)!r}"
                     + (" (required)" if field.required else " (optional)"))
            show("Select the actual option in Chromium, not just search text. If choices need a server connection, "
                 "set them during manual sign-in/navigation before CONTINUE on a fresh or resumed attempt. Do not submit.")

    feedback = capture.pages[-1] if capture is not None else None
    evidence_tools = None

    def answer_confirmed(question, value):
        if on_answer is not None:
            latest = on_answer(question, value)
            if evidence_tools is not None and latest is not None:
                evidence_tools.refresh_answers(latest)

    if capture is not None:
        capture.phase("mapping")
    with span("mapping", field_count=len(schema.fields), resume_candidate_count=candidate_count(candidates),
              saved_answer_count=len(configured)) as mapping:
        permitted = private_mappings(schema, candidates, configured, semantic_first=semantic_search)
        mapping.record(mapped_field_count=len(permitted))
    if feedback is not None:
        feedback.mapped(permitted)
    with span("human_resolution", mode="questions", semantic_search_offered=semantic_search,
              field_count=len(schema.fields), mapped_field_count=len(permitted)) as resolution:
        resolution.record(direct_answer_count=0, semantic_answer_count=0, skipped_question_count=0,
                          invalid_answer_count=0, confirmed_answer_count=0)
        show_manual_selectors()
        if needs_human_input(schema, permitted, record_context=record_context):
            if capture is not None:
                capture.phase("resolution")
            if not _manual_decision(prompts.RESOLVE_QUESTIONS_PROMPT, "RESOLVE", ask, show):
                resolution.record(approved=False)
                resolution.finish("cancelled")
                return None
            resolution.record(approved=True)
            if on_answer is not None:
                show("Valid answers you enter or explicitly select are saved to your local profile immediately when reusable; "
                     "conflicts and sensitive or application-specific answers are excluded. Browser actions still require approval.")
            if semantic_search:
                evidence_tools = evidence_session(candidates, configured if evidence_answers is None else evidence_answers,
                                                  client=client, model=model, ask=ask, show=show)
            permitted = ask_questions(schema, permitted, ask=ask, show=show,
                                      confirmed=confirmed, confirmed_fields=confirmed_fields,
                                      evidence_tools=evidence_tools, include_optional=True, on_answer=answer_confirmed,
                                      record_context=record_context,
                                      **({"observe": feedback.resolved} if feedback is not None else {}))
        resolution.record(confirmed_answer_count=len(confirmed), mapped_field_count=len(permitted))
    def make_plan(revision_number):
        if capture is not None:
            capture.phase("planning")
        with span("planning", model=enum_value(model, MODELS), field_count=len(schema.fields),
                  mapped_field_count=len(permitted), revision_number=revision_number) as planning:
            draft = draft_discovered_plan(client, schema, model, permitted=permitted, show=show)
            planning.record(plan_validated=True, **plan_counts(draft))
        if feedback is not None:
            feedback.planned(draft)
            capture.phase("approval")
        return draft

    revisions = 0
    plan = make_plan(revisions)
    while True:
        planned = {a.field for a in plan.actions if a.action != "skip"}
        if confirmed_fields:
            show("Review resolved questions for this page:")
            for field, question in confirmed_fields.items():
                disposition = "Planned for filling" if field in planned else "Skipped by the plan (not applied)"
                show(disposition + "\n" + question_answer(question, confirmed[question]))
        show_manual_selectors()
        show("Draft field labels (use a field ID or exact question in feedback):")
        for field in schema.fields:
            show(f"{field.id}: {display_label(field)!r}")
        show(plan.as_json())
        show("Resume SHA-256: " + hashlib.sha256(pdf).hexdigest())
        with span("approval", revision_number=revisions, **plan_counts(plan)) as approval:
            decision = ask(prompts.OFFLINE_APPROVAL_PROMPT).strip()
            if decision.upper() == "APPROVE":
                approval.record(decision="approve", approved=True)
                break
            approval.record(approved=False, decision="cancel" if decision.upper() == "CANCEL"
                            else "revise" if decision.upper() == "REVISE" or decision.upper().startswith("REVISE ")
                            else "decline")
            approval.finish("cancelled" if decision.upper() == "CANCEL" else "not_completed")
        if not (decision.upper() == "REVISE" or decision.upper().startswith("REVISE ")):
            return None
        if revisions >= 10:
            show("Draft revision limit reached; approve this draft or cancel.")
            continue
        text = decision[7:].strip() if len(decision) > 6 else ask(prompts.DRAFT_FEEDBACK_PROMPT).strip()
        if not text:
            continue
        show("Written feedback is interpreted locally. Corrected values are not sent to the managed planner.")
        with span("human_resolution", mode="draft_revision", revision_number=revisions + 1) as revision:
            outcome, target, value = choose_correction(schema, text, ask=ask, show=show, record_context=record_context)
            revision.record(decision={"CANCEL": "cancel", "APPLY": "apply", "BACK": "back"}.get(outcome, "other"),
                            correction_applied=outcome == "APPLY", correction_skipped=outcome == "APPLY" and value is None)
            if outcome == "CANCEL":
                revision.finish("cancelled")
                return None
            if outcome != "APPLY":
                revision.finish("not_completed")
                continue
            _, group, question, _ = target
            for member in group:
                permitted.pop(member.id, None)
            if value is not None:
                field_id, mapping = correction_mapping(target, value)
                for member in group:
                    confirmed_fields.pop(member.id, None)
                permitted[field_id] = mapping
                confirmed[question] = value
                confirmed_fields[field_id] = question
                if feedback is not None:
                    feedback.resolved(field_id, "supplied", mapping.action)
                answer_confirmed(question, value)
                show("Confirmed correction:\n" + question_answer(question, value))
            else:
                show(f"Confirmed correction: skip {question!r}; previously confirmed profile answers are retained.")
        revisions += 1
        plan = make_plan(revisions)
        show("Revised draft ready. Review and approve the new exact actions before execution.")
    if capture is not None:
        capture.phase("execution")
    def observe_execution(field_id, phase):
        if cancelled is not None and cancelled():
            raise ManagedError("Application preparation cancelled; stopped at execution checkpoint.")
        if feedback is not None:
            feedback.execution(field_id, phase)

    show("Executing approved offline actions; checking control actionability before filling.")
    with span("execution", approved=True, network_isolated=True, **plan_counts(plan)) as execution:
        count = execute_approved_plan(page, schema, plan, permitted, pdf, approved=True,
                                      **({"observe": observe_execution}
                                         if feedback is not None or cancelled is not None else {}))
        execution.record(verified_action_count=count)
    if capture is not None:
        capture.phase("review")
    show(f"Verified {count} approved controls locally. No server upload or submission verified.")
    show_manual_selectors()
    with span("review", verified_control_count=count) as review:
        reviewed = _manual_decision(prompts.OFFLINE_REVIEW_PROMPT, "REVIEWED", ask, show)
        review.record(reviewed=reviewed)
        if not reviewed:
            review.finish("cancelled")
            return None
    if capture is not None:
        capture.reviewed()
    # Return executed/reviewed pairs for callers; explicitly confirmed memory was published earlier.
    return {question: confirmed[question] for field, question in confirmed_fields.items() if field in planned}


def _next_page_decision(ask, show, *, auto_next=False):
    prompt = (prompts.NEXT_PAGE_PROMPT.format(navigation="offer an offline Next click")
              if auto_next else prompts.NEXT_PAGE_MANUAL_PROMPT)
    allowed = {"NEXT", "FINISH", "CANCEL"} if auto_next else {"AGENT NEXT", "MANUAL ONLINE", "ONLINE", "NEXT", "FINISH", "CANCEL"}
    while True:
        decision = ask(prompt).strip().upper()
        if decision in allowed:
            return decision
        show("Choose one of the displayed page navigation decisions.")


_DISCOVER_PATHS = object()


def _configure_transition_paths(current, observed, upload_expectation, *, ask, show):
    """Review proposed paths while still offline; never authorize requests here."""
    show("Only exact verified same-host POST paths are permitted; no queries, redirects "
         "or unrestricted networking. Authorized requests may autosave applicant data. "
         "This selection is for manual page transitions in this attempt only, not final handoff.")
    if observed:
        show("Select only endpoints you trust. Observed candidates are unverified; previous paths are proposals, "
             "not automatic authorization. Nothing will be transmitted until a separate consent.")
        prompt = prompts.NavigationEndpointPrompt.from_paths(current, observed)
        while True:
            decision = ask(prompt).strip()
            if decision.upper() == "BACK":
                return None
            if decision.upper() == "DISCOVER":
                return _DISCOVER_PATHS
            if decision.upper() == "EDIT PATHS":
                raw = ask(prompts.NAVIGATION_PATHS_PROMPT).strip()
                break
            try:
                raw = "\n".join(prompt.selected_paths(decision))
                break
            except ValueError:
                show("Select one to twenty distinct displayed endpoints, edit paths, discover, or return.")
    elif current:
        show("Current proposed transition allowlist (review before reuse):")
        for path in sorted(current):
            show(path)
        while True:
            decision = ask(prompts.NAVIGATION_PATHS_REUSE_PROMPT).strip().upper()
            if decision == "BACK":
                return None
            if decision == "USE PATHS":
                raw = "\n".join(sorted(current))
                break
            if decision == "EDIT PATHS":
                raw = ask(prompts.NAVIGATION_PATHS_PROMPT).strip()
                break
            show("Choose USE PATHS, EDIT PATHS or BACK.")
    else:
        show("No eligible POST paths have been observed for this page. Choose Discover endpoints (offline) "
             "and click Save and Continue yourself while isolated; the agent will observe any attempted "
             "eligible requests without forwarding them. Alternatively enter known verified paths. Do not guess.")
        raw = ask(prompts.NAVIGATION_PATHS_PROMPT).strip()
    if raw.upper() == "DISCOVER":
        return _DISCOVER_PATHS
    if not raw:
        return None
    paths = [path.strip() for path in raw.splitlines() if path.strip()]
    try:
        if not paths or len(raw) > 4000 or len(paths) > 20 or any(len(p) > 500 for p in paths):
            raise ValueError
        checked = validate_post_paths(paths)
        if upload_expectation is not None and upload_expectation.contract.path not in checked:
            raise ValueError
    except ValueError:
        show("Invalid or incomplete endpoint allowlist. Use exact absolute paths only; "
             "include any configured receipt endpoint. Networking remains disabled.")
        return None
    return checked


def _guide_endpoint_discovery(show):
    show("Endpoint discovery only: networking remains blocked. In the application browser, click "
         "Save and Continue once (not Submit). If a network error appears, choose Navigation failed / check page. "
         "If a new client-side page appears, choose Next page is visible. Eligible attempted POST paths "
         "will be offered for selection; no requests are authorized by discovery.")

def prepare_pages(client, context, page, host, url, model, candidates, configured, pdf, *,
                  max_pages, online_paths, semantic_search, ask, show, upload_expectation=None, capture=None,
                  auto_next=False, cancelled=None, on_confirmed=None):
    """Prepare pages and publish explicit answer confirmations before page execution.

    Field IDs and approvals never carry across pages. The original profile
    remains the deterministic mapping baseline; confirmed additions become
    available to later, separately authorized searches, including this page.
    """
    from job_application_agent.tools import manual_transition
    validate_navigation_options(max_pages, auto_next, online_paths)
    seen = set()
    reviewed = []
    learned_pages = []
    latest_evidence = configured
    navigation_paths = online_paths
    observed_posts = set()
    review_discovered = False
    expect_repeat_after_click = False

    def learn(question, value):
        nonlocal latest_evidence
        learned_pages[-1][question] = value
        if on_confirmed is not None:
            latest_evidence = on_confirmed(learned_pages)
        return latest_evidence

    for number in range(1, max_pages + 1):
        with span("page", page_number=number, page_limit=max_pages) as page_trace:
            page_trace.record(reviewed=False, navigation_retry_count=0)
            retries = 0
            while True:
                with span("discovery", page_number=number, already_isolated=number > 1,
                          navigation_retry_count=retries) as discovery:
                    schema = snapshot_after_handoff(context, page, host, url, already_isolated=number > 1)
                    discovery.record(**discovery_counts(schema))
                    if schema.blockers or (not schema.fields and not schema.repeat_sections):
                        discovery.record(discovery_status="incomplete", failure_reason="incomplete_discovery")
                        if capture is not None:
                            capture.start_page().discovered(schema, "incomplete")
                        raise ManagedError("Incomplete discovery; no actions performed on this page.")
                    # Ignore handoff notices and query/fragment tokens. Never
                    # execute another plan for an already reviewed structure.
                    signature = (schema.url, schema.fields, schema.repeat_sections)
                    if signature not in seen:
                        if expect_repeat_after_click:
                            raise ManagedError("Page changed after an unverified agent click; reconcile before resuming.")
                        discovery.record(discovery_status="complete")
                        break
                    expect_repeat_after_click = False
                    discovery.record(discovery_status="repeated", failure_reason="repeat_snapshot")
                    discovery.finish("not_completed")
                if capture is not None:
                    capture.phase("page_navigation")
                show("The browser still shows an already reviewed application page (no distinct form detected). "
                     "No new plan or browser actions were performed. Your confirmed answers are saved. "
                     "Check validation messages before continuing. For Workday and other server-backed forms, "
                     "choose Agent: Save and Continue to approve one click, or Manual online navigation.")
                with span("navigation", mode="recovery", page_number=number, retry_count=retries,
                          available_post_path_count=len(navigation_paths)) as navigation:
                    while True:
                        limited = retries >= MAX_NAVIGATION_RETRIES
                        prompt = (prompts.NAVIGATION_RECOVERY_LIMIT_PROMPT if limited else
                                  prompts.NAVIGATION_RECOVERY_OFFLINE_PROMPT if auto_next else
                                  prompts.NAVIGATION_RECOVERY_PROMPT)
                        # A user-requested diagnostic can show the picker immediately
                        # after isolated discovery proves the same page is still visible.
                        if review_discovered and observed_posts and not limited and not auto_next:
                            decision = "ONLINE"
                        else:
                            if review_discovered and not observed_posts:
                                show("No eligible POST paths observed. The site may not issue a request while offline, "
                                     "or may use unsupported methods, queries or origins. Do not guess.")
                            decision = ask(prompt).strip().upper()
                        review_discovered = False
                        if decision == "FINISH":
                            navigation.record(decision="finish", transition_confirmed=False)
                            navigation.finish("not_completed")
                            page_trace.finish("not_completed")
                            return reviewed
                        if decision == "CANCEL":
                            navigation.record(decision="cancel", transition_confirmed=False)
                            navigation.finish("cancelled")
                            page_trace.finish("cancelled")
                            return None
                        if not limited and (decision == "RETRY" or (decision in {"MANUAL ONLINE", "AGENT NEXT"} and not auto_next)):
                            transition_paths = ()
                            break
                        if not limited and not auto_next and decision == "ONLINE":
                            checked = _configure_transition_paths(
                                navigation_paths, observed_posts, upload_expectation, ask=ask, show=show)
                            if checked is None:
                                continue
                            if checked is _DISCOVER_PATHS:
                                decision, transition_paths, review_discovered = "DISCOVER", (), True
                                _guide_endpoint_discovery(show)
                            else:
                                navigation_paths = transition_paths = checked
                            break
                        show("Choose one of the displayed navigation recovery decisions.")
                    retries += 1
                    page_trace.record(navigation_retry_count=retries)
                    normal_network = decision == "MANUAL ONLINE"
                    agent_next = decision == "AGENT NEXT"
                    navigation.record(decision=decision.lower().replace(" ", "_"), retry_count=retries,
                                      selected_post_path_count=len(transition_paths), online_authorized=False, authorized_post_path_count=0,
                                      network_mode="agent_online" if agent_next else "manual_online" if normal_network else
                                      "restricted_online" if transition_paths else "offline")
                    # Recovery never automatically replays a click. Either
                    # explicit agent-click consent or manual navigation is required.
                    if agent_next:
                        observed_posts.clear()
                        result = click_next_online(context, page, host, schema, ask=ask, show=show, cancelled=cancelled)
                        moved = result.status != "cancelled"
                        expect_repeat_after_click = result.status in {"unchanged", "unavailable"}
                        navigation.record(auto_click_status=result.status, auto_click_attempted=result.click_attempted,
                                          transition_confirmed=result.status == "advanced")
                    else:
                        moved = manual_transition(context, page, host, transition_paths, ask=ask, show=show,
                                                  upload_expectation=upload_expectation, observed_posts=observed_posts,
                                                  normal_network=normal_network)
                    navigation.record(discovery_requested=moved, observed_post_path_count=len(observed_posts))
                    if not moved:
                        navigation.finish("cancelled")
                        page_trace.finish("cancelled")
                        return None
            # Observations belong to the previous page, not the newly discovered form.
            observed_posts.clear()
            review_discovered = False
            seen.add(signature)
            show(f"Preparing application page {number} (limit {max_pages}, ATS profile: {schema.ats}).")
            record_context = {}
            if schema.ats == "workday":
                from job_application_agent.workday_sections import prepare_repeated_sections, prepare_resume_upload
                schema = prepare_resume_upload(context, page, host, schema, pdf, ask=ask, show=show, cancelled=cancelled)
                if schema.repeat_sections:
                    section_evidence = (evidence_session(candidates, latest_evidence, client=client, model=model,
                                                        ask=ask, show=show) if semantic_search else None)
                    schema, record_context = prepare_repeated_sections(
                        context, page, host, schema, candidates, evidence_tools=section_evidence, ask=ask,
                        show=show, cancelled=cancelled)
                seen.add((schema.url, schema.fields, schema.repeat_sections))
            if not schema.fields or schema.blockers:
                raise ManagedError("No supported fields remain after section setup. Reconcile the page before resuming.")
            feedback = capture.start_page() if capture is not None else None
            if feedback is not None:
                feedback.discovered(schema, "complete")
            learned_pages.append({})
            confirmed = _prepare_page(client, page, schema, model, candidates, configured, pdf,
                                      semantic_search=semantic_search, ask=ask, show=show, capture=capture,
                                      cancelled=cancelled, evidence_answers=latest_evidence,
                                      on_answer=learn if on_confirmed is not None else None, record_context=record_context)
            if confirmed is None:
                page_trace.finish("cancelled")
                return None
            reviewed.append(confirmed)
            page_trace.record(reviewed=True)
            record_ancestor("application", reviewed_page_count=len(reviewed))
            if number == max_pages:
                if max_pages > 1:
                    show("Page limit reached; automated preparation is finished.")
                break
            if capture is not None:
                capture.phase("page_navigation")
            with span("navigation", mode="offline_next" if auto_next else "manual", page_number=number,
                      retry_count=retries, available_post_path_count=len(navigation_paths)) as navigation:
                while True:
                    decision = _next_page_decision(ask, show, auto_next=auto_next)
                    if decision == "ONLINE":
                        checked = _configure_transition_paths(
                            navigation_paths, observed_posts, upload_expectation, ask=ask, show=show)
                        if checked is None:
                            continue
                        if checked is _DISCOVER_PATHS:
                            decision, transition_paths, review_discovered = "DISCOVER", (), True
                            _guide_endpoint_discovery(show)
                        else:
                            navigation_paths = transition_paths = checked
                    else:
                        transition_paths = ()
                    break
                normal_network = decision == "MANUAL ONLINE"
                agent_next = decision == "AGENT NEXT"
                navigation.record(decision=decision.lower().replace(" ", "_"), transition_confirmed=False)
                if decision == "CANCEL":
                    navigation.finish("cancelled")
                    page_trace.finish("cancelled")
                    return None
                if decision == "FINISH":
                    break
                navigation.record(selected_post_path_count=len(transition_paths), online_authorized=False, authorized_post_path_count=0,
                                  network_mode="offline_next" if auto_next else "agent_online" if agent_next else "manual_online" if normal_network else
                                  "restricted_online" if transition_paths else "offline")
                if auto_next:
                    moved = click_next_offline(context, page, host, schema, ask=ask, show=show)
                    navigation.record(transition_confirmed=moved)
                elif agent_next:
                    observed_posts.clear()
                    result = click_next_online(context, page, host, schema, ask=ask, show=show, cancelled=cancelled)
                    moved = result.status != "cancelled"
                    expect_repeat_after_click = result.status in {"unchanged", "unavailable"}
                    navigation.record(auto_click_status=result.status, auto_click_attempted=result.click_attempted,
                                      transition_confirmed=result.status == "advanced")
                else:
                    moved = manual_transition(context, page, host, transition_paths, ask=ask, show=show,
                                              upload_expectation=upload_expectation, observed_posts=observed_posts,
                                              normal_network=normal_network)
                navigation.record(discovery_requested=moved, observed_post_path_count=len(observed_posts))
                if not moved:
                    navigation.finish("cancelled")
                    page_trace.finish("cancelled")
                    return None
    return reviewed


def validate_navigation_options(max_pages, auto_next, online_paths):
    validate_page_limit(max_pages)
    if auto_next and (max_pages < 2 or online_paths):
        raise ValueError("--auto-next requires --max-pages of at least 2 and no online POST paths.")


def prepare_offline(client, url, model, resume: Path, answers: Path, cache: Path, *, online_paths=(),
                    semantic_search=True, max_pages=1, upload_receipt=None, capture_feedback=False,
                    auto_next=False, ask=input, show=print, cancelled=None, profile_updated=None, browser=DEFAULT_BROWSER):
    if not capture_feedback:
        return _prepare_offline(client, url, model, resume, answers, cache, online_paths=online_paths,
                                semantic_search=semantic_search, max_pages=max_pages,
                                upload_receipt=upload_receipt, auto_next=auto_next, ask=ask, show=show,
                                cancelled=cancelled, profile_updated=profile_updated, browser_choice=browser)
    from job_application_agent.feedback_capture import FeedbackCapture, review_and_save
    capture = FeedbackCapture()
    outcome = "failed"
    try:
        result = _prepare_offline(client, url, model, resume, answers, cache, online_paths=online_paths,
                                  semantic_search=semantic_search, max_pages=max_pages, upload_receipt=upload_receipt,
                                  ask=ask, show=show, capture=capture, auto_next=auto_next, cancelled=cancelled,
                                  profile_updated=profile_updated, browser_choice=browser)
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


def _prepare_offline(client, url, model, resume, answers, cache, *, online_paths, semantic_search,
                     max_pages, upload_receipt, ask, show, capture=None, auto_next=False, cancelled=None,
                     profile_updated=None, browser_choice=DEFAULT_BROWSER):
    from playwright.sync_api import sync_playwright, Error
    from job_application_agent.tools import manual_online
    browser_choice = validate_browser(browser_choice)
    online_paths = validate_post_paths(online_paths)
    validate_navigation_options(max_pages, auto_next, online_paths)
    host = validate_url(url)
    if len({resume.resolve(), answers.resolve(), cache.resolve()}) != 3:
        raise ValueError("Resume, common answers and resume cache must be separate files.")
    contract = load_upload_receipt_contract(upload_receipt, online_paths) if upload_receipt is not None else None
    with span("start_confirmation", confirmation_required=True) as start:
        approved = _manual_decision(prompts.PREPARE_START_PROMPT, "START", ask, show)
        start.record(approved=approved)
        if not approved:
            start.finish("cancelled")
            return False
    # User Profile Indexing: load confirmed answers and reuse/refresh the
    # digest-bound resume cache once per application, not once per page.
    show(f"Preparing Seed User Profile; {BROWSER_LABELS[browser_choice]} opens after any cache confirmation.")
    with span("user_profile_indexing") as indexing:
        with span("answer_load") as bank:
            configured = load_answers(answers)
            bank.record(saved_answer_count=len(configured), nonblank_answer_count=sum(bool(v) for v in configured.values()))
        with span("resume_read", source="pdf") as read:
            if resume.suffix.lower() != ".pdf" or resume.stat().st_size > 10_000_000:
                raise ManagedError("Expected PDF no larger than 10 MB.")
            pdf = resume.read_bytes()
            candidates = cached_resume_candidates(resume, cache, ask=ask)
            if resume.read_bytes() != pdf:
                raise ManagedError("Resume changed during extraction.")
            read.record(candidate_count=candidate_count(candidates), section_count=len(candidates))
        indexing.record(resume_candidate_count=candidate_count(candidates), saved_answer_count=len(configured))
    upload_expectation = make_upload_expectation(contract, hashlib.sha256(pdf).hexdigest()) if contract is not None else None
    show(f"Launching application browser: {BROWSER_LABELS[browser_choice]} for manual sign-in...")
    with sync_playwright() as p:
        browser = None
        try:
            with span("browser_open", browser=browser_choice, headless=False, fresh_context=True) as opening:
                opening.record(browser_launched=False, page_opened=False)
                try:
                    browser = launch_chromium(p, headless=False, browser=browser_choice)
                    opening.record(browser_launched=True)
                    context, page = open_application(browser, url)
                    opening.record(page_opened=True)
                except Error:
                    opening.record(failure_reason="browser_launch_failed" if browser is None else "browser_navigation_failed")
                    raise
            show("Sign in manually and navigate to the application. Select any searchable dropdowns that need "
                 "server-backed choices (for example, phone country code) before CONTINUE; do not submit.")
            with span("sign_in_confirmation") as sign_in:
                confirmed = _manual_decision(prompts.PREPARE_CONTINUE_PROMPT, "CONTINUE", ask, show)
                sign_in.record(confirmed=confirmed)
                if not confirmed:
                    sign_in.finish("cancelled")
                    return False
            latest_bank = dict(configured)

            def publish_page_answers(pages):
                nonlocal latest_bank
                if capture is not None:
                    capture.phase("answer_memory")
                with span("answer_memory", previous_answer_count=len(latest_bank), confirmed_page_count=len(pages)) as memory:
                    if answers.resolve() in {resume.resolve(), cache.resolve()} or resume.read_bytes() != pdf:
                        raise ManagedError("Profile changed during preparation; confirmed answers were not cached.")
                    messages = []
                    previous = latest_bank
                    try:
                        latest_bank = publish_confirmed_snapshot(answers, configured, previous, pages, show=messages.append)
                        memory.record(profile_changed=latest_bank != previous, saved_answer_count=len(latest_bank),
                                      changed_entry_count=sum(previous.get(q) != latest_bank.get(q) or
                                                              (q in previous) != (q in latest_bank)
                                                              for q in previous.keys() | latest_bank.keys()))
                        if latest_bank != previous and profile_updated is not None:
                            profile_updated(dict(latest_bank))
                    except (ValueError, OSError):
                        raise ManagedError("Confirmed answer snapshot could not be updated; check the local profile.") from None
                    if not (cancelled and cancelled()):
                        for message in messages:
                            show(message)
                        if latest_bank != previous:
                            withdrawn = any(previous.get(q) != configured.get(q)
                                            and latest_bank.get(q) == configured.get(q) for q in previous)
                            show("Seed User Profile updated immediately with the latest confirmed question and answer pairs.")
                            if withdrawn:
                                show("A conflicting newly learned answer was withdrawn; existing saved answers were preserved.")
                        else:
                            show("No new reusable answers cached (already saved, conflicting or nonportable).")
                return latest_bank

            reviewed = prepare_pages(client, context, page, host, url, model, candidates, configured, pdf,
                                     max_pages=max_pages, online_paths=online_paths,
                                     semantic_search=semantic_search, ask=ask, show=show,
                                     upload_expectation=upload_expectation, capture=capture, auto_next=auto_next,
                                     cancelled=cancelled, on_confirmed=publish_page_answers)
            if reviewed is None:
                return False
            record_current("application", reviewed_page_count=len(reviewed))
            if online_paths:
                if capture is not None:
                    capture.phase("manual_handoff")
                with span("manual_handoff", authorized_post_path_count=len(online_paths)) as handoff:
                    handoff.record(handoff_completed=False, submission_verified=False)
                    result = manual_online(context, page, host, online_paths, ask=ask, show=show,
                                           upload_expectation=upload_expectation, cancelled=cancelled)
                    handoff.record(handoff_completed=result)
                    if not result:
                        handoff.finish("cancelled")
                    return result
            return True
        except Error:
            if browser is None:
                if browser_choice == "chrome":
                    raise ManagedError("Google Chrome could not launch; install Google Chrome locally or select Chrome for Testing.") from None
                raise ManagedError("Chrome for Testing could not launch; check Playwright installation and executable configuration.") from None
            raise ManagedError("Browser preparation stopped; any authorized online changes may persist.") from None
        finally:
            if browser is not None:
                browser.close()
            if capture is not None:
                capture.browser_closed = True
