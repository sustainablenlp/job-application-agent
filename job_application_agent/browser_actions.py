"""Narrow, local Playwright navigation; never approve or submit a form."""
import re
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
