"""Narrow, local Playwright navigation; never approve or submit a form."""
import re
from time import monotonic
from job_application_agent import prompts
from job_application_agent.tools import isolate_network
from job_application_agent.discovery import allowed_request, inspect_page, _redacted_url, _manual_decision
from job_application_agent.managed import ManagedError

_NEXT = re.compile(r"^(?:next|next step)$", re.I)


def _next_button(page):
    # Only explicit native non-submit buttons with a fixed, visible label.
    selector = page.locator('button[type="button"]')
    if selector.count() > 200:
        raise ManagedError("Too many navigation controls; use manual navigation.")
    controls = selector.all()
    matches = []
    for control in controls:
        if not control.is_visible() or not control.is_enabled():
            continue
        if not _NEXT.fullmatch(" ".join(control.inner_text(timeout=3000).split())):
            continue
        if not control.evaluate("""el => el.tagName === 'BUTTON' && el.type === 'button'
            && !el.hasAttribute('formaction') && !el.hasAttribute('formmethod')
            && !el.hasAttribute('aria-haspopup') && !el.hasAttribute('aria-controls')
            && (!el.hasAttribute('role') || el.getAttribute('role') === 'button')"""):
            continue
        matches.append(control)
    if len(matches) != 1:
        raise ManagedError("No unique supported offline Next button. Use manual navigation.")
    return matches[0]


def click_next_offline(context, page, host, schema, *, ask=input, show=print):
    """One approved Next click from the reviewed snapshot; no network or retries."""
    if schema.blockers or page.is_closed() or not allowed_request("GET", page.url, host):
        raise ManagedError("Invalid reviewed application tab for offline navigation.")
    # Reinforce the existing deny-all handoff. The original context already
    # established WebSocket denial and blocked service workers at creation.
    isolate_network(context)

    def current():
        if (page.is_closed() or not allowed_request("GET", page.url, host)
                or any(other != page for other in context.pages)):
            raise ManagedError("Application tab changed; stopped.")
        return inspect_page(page, _redacted_url(page.url), human_handoff=True)

    def unchanged(snapshot):
        return snapshot.url == schema.url and snapshot.fields == schema.fields and not snapshot.blockers

    if not unchanged(current()):
        raise ManagedError("Reviewed application snapshot changed; stopped.")
    control = _next_button(page)
    label = " ".join(control.inner_text(timeout=3000).split())
    show("Offline Next button: " + repr(label))
    if not _manual_decision(prompts.CLICK_NEXT_PROMPT,
                            "CLICK NEXT", ask, show):
        return False
    if not unchanged(current()):
        raise ManagedError("Reviewed application snapshot changed before click; stopped.")
    # Re-resolve after approval. No model/user-supplied selector.
    control = _next_button(page)
    if " ".join(control.inner_text(timeout=3000).split()) != label:
        raise ManagedError("Approved Next button changed; stopped.")
    handle = control.element_handle(timeout=3000)
    if (handle is None or not handle.is_visible() or not handle.is_enabled()
            or not handle.evaluate(r"""(el, label) => el.isConnected && el.tagName === 'BUTTON'
                && el.type === 'button' && el.innerText.trim().replace(/\s+/g, ' ') === label
                && !el.hasAttribute('formaction') && !el.hasAttribute('formmethod')
                && !el.hasAttribute('aria-haspopup') && !el.hasAttribute('aria-controls')
                && (!el.hasAttribute('role') || el.getAttribute('role') === 'button')""", label)):
        raise ManagedError("Approved Next button no longer matches; stopped.")
    handle.click(timeout=3000)
    # Require a distinct, complete form within a small bounded wait. No reload,
    # submission, retries, alternate clicks, or online fallback.
    for _ in range(12):
        snapshot = current()
        if not snapshot.blockers and snapshot.fields and not unchanged(snapshot):
            return True
        page.wait_for_timeout(250)
    raise ManagedError("Offline Next did not expose a distinct complete form; restart or use manual navigation.")


# Inspect a fixed set of native button attributes; never execute a selector or
# script proposed by a model. A submit-type control is permitted only for the
# known Workday intermediate Save and Continue marker, never a generic Submit.
_DESCRIBE_NEXT = r"""el => {
    const describe = s => (s || '').trim().replace(/\s+/g, ' ');
    const label = describe(el.innerText);
    const normalized = label.toLowerCase();
    if (!el.isConnected || el.tagName !== 'BUTTON' ||
        !['next', 'next step', 'save and continue', 'save & continue'].includes(normalized) ||
        el.hasAttribute('formaction') || el.hasAttribute('formmethod') ||
        el.hasAttribute('formtarget') || el.hasAttribute('formenctype') ||
        el.hasAttribute('aria-haspopup') || el.hasAttribute('aria-controls') ||
        (el.hasAttribute('role') && el.getAttribute('role') !== 'button') ||
        el.closest('[hidden],[inert],[aria-hidden="true"]')) return null;
    const aria = describe(el.getAttribute('aria-label'));
    const labelled = describe((el.getAttribute('aria-labelledby') || '').split(/\s+/)
        .map(id => document.getElementById(id)?.textContent || '').join(' '));
    const title = describe(el.getAttribute('title'));
    if ([aria, labelled, title].some(s => s && s.toLowerCase() !== normalized)) return null;
    const automation_id = el.getAttribute('data-automation-id') || '';
    const id = el.id || '', name = el.name || '';
    if (/submit|finish|finaliz/i.test([automation_id, id, name].join(' '))) return null;
    return {label, type: el.type, automation_id, id, name};
}"""


def _online_next_target(page, schema):
    """Resolve exactly one eligible button and its concrete DOM handle."""
    controls = page.locator("button")
    if controls.count() > 200:
        return None
    matches = []
    for control in controls.all():
        if not control.is_visible() or not control.is_enabled():
            continue
        handle = control.element_handle(timeout=3000)
        if handle is None:
            continue
        descriptor = handle.evaluate(_DESCRIBE_NEXT)
        if not descriptor:
            continue
        native = descriptor["type"] == "button"
        workday = (schema.ats == "workday" and descriptor["type"] == "submit"
                   and descriptor["automation_id"] == "bottom-navigation-next-button"
                   and descriptor["label"].lower() in {"save and continue", "save & continue"})
        if native or workday:
            matches.append((handle, descriptor))
    return matches[0] if len(matches) == 1 else None


def _form_identity(schema):
    # Ignore validation flags/options so server validation alone does not look
    # like a new page. Labels and locator identities are local structural data.
    return schema.url, tuple(sorted((f.kind, f.locator.selector, f.locator.index) if f.locator
                                    else (f.kind, f.label + "|" + f.name + "|" + f.group, -1)
                                    for f in schema.fields))


def click_next_online(context, page, host, schema, *, ask=input, show=print, cancelled=None):
    """One explicitly consented local Next click, then re-isolation and verification."""
    from playwright.sync_api import Error
    from job_application_agent.online_handoff import native_http_window
    from job_application_agent.telemetry import record_current
    from job_application_agent.tool_contracts import NextNavigationResult

    authorized = attempted = False

    def result(status):
        record_current("navigation", auto_click_status=status, auto_click_attempted=attempted)
        return NextNavigationResult(status=status, click_attempted=attempted, network_authorized=authorized)

    def current():
        if (page.is_closed() or not allowed_request("GET", page.url, host)
                or any(other != page for other in context.pages)):
            raise ManagedError("Application tab or origin changed; no further actions.")
        return inspect_page(page, _redacted_url(page.url), human_handoff=True)

    def unchanged(snapshot):
        return (not snapshot.blockers and snapshot.url == schema.url
                and snapshot.fields == schema.fields)

    def check_approved(handle, descriptor):
        if not unchanged(current()):
            raise ManagedError("Reviewed application snapshot changed; no click performed.")
        selected = _online_next_target(page, schema)
        if (selected is None or selected[1] != descriptor
                or not selected[0].evaluate("(el, approved) => el === approved", handle)):
            raise ManagedError("Approved Next button changed; no click performed.")
        if not handle.is_visible() or not handle.is_enabled() or handle.evaluate(_DESCRIBE_NEXT) != descriptor:
            raise ManagedError("Approved Next button is no longer actionable; no click performed.")

    try:
        # The public tool itself establishes isolation; no caller can open
        # native networking or inspect a reviewed form before consent.
        isolate_network(context)
        if schema.blockers or not schema.fields or not unchanged(current()):
            raise ManagedError("Reviewed application snapshot changed; no click performed.")
        target = _online_next_target(page, schema)
        if target is None:
            show("No unique supported Next or Save and Continue button was found. "
                 "No click or network access occurred. Choose manual navigation or finish.")
            return result("unavailable")
        handle, descriptor = target
        show("Agent navigation target: " + repr(descriptor["label"]) + " on https://" + host)
        show("Approval allows one click using native HTTP(S) networking, including other origins, methods, "
             "queries and redirects. Applicant data and attachments may be transmitted or autosaved "
             "immediately. WebSockets and service workers remain blocked. No final Submit, upload "
             "verification, automatic retry, or other browser action is authorized.")
        authorized = _manual_decision(prompts.CLICK_ONLINE_NEXT_PROMPT, "CLICK ONLINE NEXT", ask, show)
        record_current("navigation", online_authorized=authorized, normal_network_authorized=authorized)
        if not authorized or (cancelled is not None and cancelled()):
            return result("cancelled")
        check_approved(handle, descriptor)
        stable = None
        stable_count = 0
        with native_http_window(context):
            check_approved(handle, descriptor)
            if cancelled is not None and cancelled():
                return result("cancelled")
            attempted = True
            record_current("navigation", auto_click_attempted=True)
            # No force, no JS click, no Enter, no fallback or retry after an error.
            try:
                handle.click(timeout=3000)
            except Error:
                raise ManagedError("Next click may have been attempted. Reconcile the application before retrying.") from None
            # Poll only local field structure while online; never plan or fill.
            deadline = monotonic() + 20
            for _ in range(40):
                if cancelled is not None and cancelled():
                    return result("cancelled")
                if monotonic() >= deadline:
                    break
                try:
                    snapshot = current()
                except Error:  # transient document navigation
                    snapshot = None
                if (snapshot is not None and not snapshot.blockers and snapshot.fields
                        and _form_identity(snapshot) != _form_identity(schema)):
                    if stable is not None and snapshot.url == stable.url and snapshot.fields == stable.fields:
                        stable_count += 1
                    else:
                        stable, stable_count = snapshot, 1
                    if stable_count >= 3:
                        break
                else:
                    stable, stable_count = None, 0
                page.wait_for_timeout(500)
        after = current()
        if (stable_count >= 3 and not after.blockers and after.url == stable.url
                and after.fields == stable.fields):
            show("Next application form verified; networking is disabled again.")
            return result("advanced")
        if unchanged(after):
            show("The reviewed page did not advance. Networking is disabled again; "
                 "check required fields or choose manual navigation. No click will be retried automatically.")
            return result("unchanged")
        raise ManagedError("Could not verify a stable distinct next form. Networking was disabled; "
                           "reconcile the current page before resuming. No additional click was performed.")
    except Error:
        raise ManagedError("Browser navigation could not be verified. Reconcile the application before resuming.") from None
