"""Read-only discovery of visible fields on an authorized public application page."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
import hashlib
import json
import os
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from job_application_agent import prompts
from job_application_agent.managed import ManagedError, validate_url
from job_application_agent.ats_adapters import GENERIC, select_adapter

MAX_FIELDS = 200

# A composite selector's internal search input is not its selected form value.
# Reuse the same fixed marker test when validating a native fill in execution.
COMPOSITE_TEXT_SELECTOR = (
    '[role="combobox"],[role="listbox"],[aria-haspopup="listbox"],'
    '[aria-autocomplete="list"],[aria-autocomplete="both"],'
    '[data-uxi-widget-type="selectinput"],[data-uxi-multiselect-id]'
)
NATIVE_FILL_CONTROL = """(el, compositeSelector) =>
    (el.tagName === 'TEXTAREA' ||
        (el.tagName === 'INPUT' && ['text', 'email', 'url', 'tel'].includes(el.type)))
    && !el.closest(compositeSelector)
    && !el.readOnly && el.getAttribute('aria-readonly') !== 'true'
"""

# Evaluate only fixed discovery code; never use a model-generated selector or
# inspect current input values, hidden inputs, cookies, storage, or page HTML.
DISCOVER_FIELDS = r"""(preferredAttributes) => {
    const clean = text => (text || '').replace(/\s+/g, ' ').trim().slice(0, 200);
    const visible = el => {
        const style = getComputedStyle(el);
        return el.getClientRects().length > 0 && style.visibility !== 'hidden'
            && style.visibility !== 'collapse' && !el.closest('[hidden],[aria-hidden="true"],[inert]');
    };
    const elements = [...document.querySelectorAll(
        'input,select,textarea,[role="combobox"],[role="checkbox"],[role="radio"],button[aria-haspopup="listbox"]'
    )].filter(visible);
    const authHeading = [...document.querySelectorAll('h1,h2,h3,[role="heading"]')]
        .filter(visible).some(el => /^(sign in|log in|create account|verify your identity)(?:\s|$)/i
            .test(clean(el.textContent)));
    const auth = authHeading || elements.some(el => el.type === 'password' ||
        el.autocomplete === 'one-time-code');
    const frames = [...document.querySelectorAll('iframe')].filter(visible);
    const captcha = frames.some(el => /captcha|challenge/i.test(el.title + ' ' + el.src));
    if (auth || captcha) return {fields: [], truncated: false, auth, captcha, frames: frames.length};
    const label = el => {
        const labelled = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
            .map(id => document.getElementById(id)?.textContent || '').join(' ');
        const labels = [...(el.labels || [])].map(item => item.textContent).join(' ');
        return clean(labelled || el.getAttribute('aria-label') || labels ||
            el.closest('label')?.textContent || el.placeholder);
    };
    const locator = el => {
        for (const attr of (preferredAttributes || ['id', 'data-automation-id', 'name'])) {
            const value = el.getAttribute(attr);
            if (!value || value.length > 200) continue;
            const selector = el.localName + '[' + attr + '="' + CSS.escape(value) + '"]';
            const matches = [...document.querySelectorAll(selector)];
            if (matches.length === 1) return {selector, index: 0, matches: 1};
            if (matches.length > 1 && attr === 'name')
                return {selector, index: matches.indexOf(el), matches: matches.length};
        }
        return null;
    };
    const fields = [];
    for (const el of elements) {
        const tag = el.localName;
        const role = el.getAttribute('role');
        const controlled = el.getAttribute('aria-controls');
        const list = controlled ? document.getElementById(controlled) : null;
        const compositeText = (tag === 'textarea' ||
            (tag === 'input' && ['text','email','url','tel','search'].includes(el.type))) &&
            !!el.closest(__COMPOSITE_SELECTOR__);
        const kind = compositeText ? 'combobox' :
            tag === 'button' && el.type === 'button' &&
            list && list.getAttribute('role') === 'listbox' &&
            list.getAttribute('aria-multiselectable') !== 'true' &&
            (role === 'combobox' || el.getAttribute('aria-haspopup') === 'listbox') ? 'aria_listbox' :
            tag === 'select' ? (el.multiple ? 'select_multiple' : 'select') :
            tag === 'textarea' ? 'textarea' : tag === 'input' ? el.type :
            role || 'combobox';
        if (['hidden','password','submit','button','reset','image','search'].includes(kind)
            || el.autocomplete === 'one-time-code') continue;
        const group = clean(el.closest('fieldset')?.querySelector('legend')?.textContent);
        const choices = kind === 'aria_listbox' && list && list.getAttribute('role') === 'listbox' &&
            list.getAttribute('aria-multiselectable') !== 'true' ?
            [...list.querySelectorAll('[role="option"]')] : [];
        const options = kind === 'aria_listbox' ? choices.slice(0,100).map(option => ({
            label: clean(option.getAttribute('aria-label') || option.textContent),
            disabled: option.getAttribute('aria-disabled') === 'true' || option.matches(':disabled')
        })) : tag === 'select' ? [...el.options].slice(0, 100)
            .map(option => ({label: clean(option.label), disabled: option.disabled ||
                !!option.closest('optgroup[disabled]')})) : [];
        const fieldLabel = label(el);
        const displayLabel = compositeText && /(?:^|--)countryPhoneCode$/i.test(el.id)
            && (!fieldLabel || /^search$/i.test(fieldLabel)) ? 'Phone country code' : fieldLabel;
        fields.push({kind, label: displayLabel, group,
            name: clean(el.getAttribute('name')),
            required: !!el.required || el.getAttribute('aria-required') === 'true',
            disabled: el.matches(':disabled') || el.getAttribute('aria-disabled') === 'true'
                || !!el.readOnly || el.getAttribute('aria-readonly') === 'true',
            locator: locator(el), options,
            options_truncated: choices.length > 100 || (tag === 'select' && el.options.length > 100)});
    }
    return {fields: fields.slice(0, 200), truncated: fields.length > 200,
            auth, captcha, frames: frames.length};
}""".replace("__COMPOSITE_SELECTOR__", json.dumps(COMPOSITE_TEXT_SELECTOR))


@dataclass(frozen=True)
class LocatorCandidate:
    selector: str
    index: int
    matches: int


@dataclass(frozen=True)
class Option:
    label: str
    disabled: bool


@dataclass(frozen=True)
class Field:
    id: str
    kind: str
    label: str
    name: str
    group: str
    required: bool
    disabled: bool
    locator: LocatorCandidate | None
    options: tuple[Option, ...]
    options_truncated: bool


@dataclass(frozen=True)
class FormSchema:
    url: str
    fields: tuple[Field, ...]
    blockers: tuple[str, ...] = ()
    http_status: int | None = None
    human_handoff: bool = False
    notices: tuple[str, ...] = ()
    ats: str = "generic"

    @property
    def snapshot_id(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()

    def as_json(self) -> str:
        return json.dumps({"snapshot_id": self.snapshot_id, **asdict(self)}, indent=2)


def inspect_page(
    page: Any, url: str, *, blockers: tuple[str, ...] = (), notices: tuple[str, ...] = (),
    http_status: int | None = None, human_handoff: bool = False,
) -> FormSchema:
    """Snapshot a page already loaded by the caller; no interactive operations."""
    adapter = select_adapter(url)
    raw = (page.evaluate(DISCOVER_FIELDS, list(adapter.locator_attributes))
           if adapter.locator_attributes != GENERIC.locator_attributes else page.evaluate(DISCOVER_FIELDS))
    issues = list(blockers)
    if raw["auth"] or raw["captcha"]:
        issues.append("Authentication or challenge detected; stopped without collecting fields.")
        return FormSchema(url, (), tuple(issues), http_status, human_handoff, notices, adapter.name)
    if raw["frames"]:
        issues.append("Visible iframe(s) not inspected; main document only.")
    if raw["truncated"]:
        issues.append("Field limit reached; discovery is incomplete.")
    fields = tuple(
        Field(
            id=f"f{index:03d}", kind=item["kind"], label=item["label"],
            name=item["name"], group=item["group"], required=item["required"],
            disabled=item["disabled"],
            locator=LocatorCandidate(**item["locator"]) if item["locator"] else None,
            options=tuple(Option(**option) for option in item["options"]),
            options_truncated=item["options_truncated"],
        )
        for index, item in enumerate(raw["fields"][:MAX_FIELDS], 1)
    )
    if not fields:
        issues.append(
            "No visible application fields found. Return to the intended application form before continuing."
            if human_handoff else
            "No visible application fields found. Supply the public application form URL, "
            "or use --human-login to navigate and sign in yourself."
        )
    return FormSchema(url, fields, tuple(issues), http_status, human_handoff, notices, adapter.name)


def allowed_request(method: str, request_url: str, host: str) -> bool:
    """Only explicit, same-host HTTPS GET/HEAD requests can be forwarded."""
    try:
        return method in {"GET", "HEAD"} and validate_url(request_url) == host
    except ValueError:
        return False


def http_error_message(status: int) -> str:
    """Return useful diagnostics without including response bodies or headers."""
    if status in (401, 403):
        detail = "Access denied or authentication required; stop and verify authorized access."
    elif status in (404, 410):
        detail = "Verify the public form URL and whether the posting is still available."
    elif status == 429:
        detail = "Rate limited; wait according to the site's instructions before another attempt."
    elif 500 <= status <= 599:
        detail = "The site or an intermediary reported a server error."
    else:
        detail = "Verify the URL and site access."
    return f"Public page returned HTTP {status}. {detail}"


def navigation_error_message(error: Exception) -> str:
    """Expose a bounded browser network error code, not the raw exception/URL."""
    match = re.search(r"net::(ERR_[A-Z0-9_]{1,60})\b", str(error))
    if match:
        return f"Public page could not be loaded ({match.group(1)})."
    if type(error).__name__ == "TimeoutError":
        return "Public page load timed out."
    return "Public page could not be loaded (no HTTP response available)."


def route_read_only(route: Any, host: str, blocked: set[str]) -> None:
    """Never follow an HTTP redirect or allow a state-changing request method."""
    request = route.request
    if not allowed_request(request.method, request.url, host):
        if request.method not in {"GET", "HEAD"}:
            blocked.add("Blocked non-GET/HEAD request; page may require a read-only data query or other unsupported action.")
        else:
            blocked.add("Blocked non-authorized-origin request; page may be incomplete.")
        route.abort()
        return
    response = None
    try:
        response = route.fetch(max_redirects=0, max_retries=0, timeout=15000)
        if 300 <= response.status < 400:
            blocked.add(f"HTTP {response.status} redirect blocked; supply the final authorized public form URL.")
            route.abort()
        else:
            if response.status >= 400:
                blocked.add(f"A page resource returned HTTP {response.status}; see main document status.")
            route.fulfill(response=response)
    except Exception as error:
        # A failed read is not automatically retried or redirected.
        blocked.add("Resource load failure: " + navigation_error_message(error))
        route.abort()
    finally:
        if response is not None:
            response.dispose()


def _redacted_url(url: str) -> str:
    """Do not include potentially sensitive query/fragment tokens in handoff snapshots."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _manual_decision(prompt: str, positive: str, ask: Callable[[str], str],
                     show: Callable[[str], Any]) -> bool:
    while True:
        decision = ask(prompt).strip().upper()
        if decision == positive:
            return True
        if decision == "CANCEL":
            return False
        show(f"Enter {positive} or CANCEL. Never enter credentials in the terminal.")


def _origin_label(url: str | None) -> str:
    """Diagnostic scheme/hostname/port only; never expose paths or session tokens."""
    if not url:
        return "unavailable"
    try:
        parts = urlsplit(url)
        scheme = parts.scheme
        if scheme in {"http", "https"} and parts.hostname:
            hostname = parts.hostname
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", hostname):
                return f"{scheme}: (hostname omitted)"
            return f"{scheme}://{hostname}" + (f":{parts.port}" if parts.port else "")
        if scheme in {"about", "chrome-error", "chrome", "data", "file", "blob"}:
            return f"{scheme}:"
    except ValueError:
        pass
    return "unavailable"


def snapshot_after_handoff(context: Any, page: Any, host: str, url: str, *,
                           already_isolated: bool = False) -> FormSchema:
    """Stop network activity before observing the human-navigated main document.

    No reload, session export, cookie/storage access, click or form operation.
    Offline mode and routing restrict page traffic; not an OS-level firewall.
    Subsequent handoffs may reuse the established deny-all and WebSocket routes.
    """
    # The human has released control; read only the tab URL before and after
    # switching offline so an unfinished sign-in is distinguishable from
    # a navigation error caused by the offline transition.
    before_url = None
    if not page.is_closed():
        try:
            before_url = page.evaluate("() => location.href")
        except Exception:
            pass
    from job_application_agent.tools import isolate_network
    isolate_network(context, install_routes=not already_isolated)
    for other in context.pages:
        if other != page:
            other.close()
    if page.is_closed():
        return FormSchema(_redacted_url(url), (), ("Original application tab was closed; stopped.",),
                          human_handoff=True)
    actual_url = None
    try:
        actual_url = page.evaluate("() => location.href")
    except Exception:
        pass
    origins = (
        f"Expected origin: https://{host}; "
        f"observed before offline: {_origin_label(before_url)}; "
        f"after offline: {_origin_label(actual_url)}."
    )
    if before_url is None or actual_url is None:
        return FormSchema(_redacted_url(url), (), (
            "Application tab was still navigating or its URL was unavailable; stopped.",
        ), human_handoff=True, notices=(origins,))
    if not allowed_request("GET", before_url, host):
        return FormSchema(_redacted_url(url), (), (
            "Application tab is outside the authorized origin; stopped. "
            "Complete sign-in on the site and return to the visible application form before CONTINUE.",
        ), human_handoff=True, notices=(origins,))
    if not allowed_request("GET", actual_url, host):
        return FormSchema(_redacted_url(url), (), (
            "Application tab origin changed after networking was disabled; stopped.",
        ), human_handoff=True, notices=(origins,))
    return inspect_page(
        page, _redacted_url(actual_url), human_handoff=True,
        notices=("Human handoff complete; snapshot taken offline without reloading. "
                 "HTTP status is unavailable for the manually navigated document.", origins),
    )


def _human_inspection(
    browser: Any, url: str, host: str, *, ask: Callable[[str], str],
    show: Callable[[str], Any], browser_error: type[Exception],
) -> FormSchema:
    context = browser.new_context(service_workers="block", accept_downloads=False)
    page = context.new_page()
    # This is the user-controlled phase. Normal website requests are allowed
    # for sign-in/MFA and navigation. Do not examine page contents or route
    # requests before the user explicitly returns control.
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except browser_error:
        show("Initial navigation failed. You may navigate to the authorized application manually in this tab.")
    show(
        "Complete sign-in/MFA and navigate to the intended application form in the original tab. "
        "Do not enter applicant data, upload a resume, or submit. Return to the terminal when the "
        "form is fully visible. If sign-in or verification is still ongoing, do not CONTINUE; "
        "use CANCEL if you cannot complete sign-in. No credentials should be entered in the terminal."
    )
    if not _manual_decision(
        prompts.DISCOVERY_CONTINUE_PROMPT, "CONTINUE", ask, show,
    ):
        return FormSchema(_redacted_url(url), (), ("Human handoff cancelled; no form inspection.",),
                          human_handoff=True)
    return snapshot_after_handoff(context, page, host, url)


def inspect_local(
    url: str, *, headed: bool = False, settle_ms: int = 1500, human_login: bool = False,
    ask: Callable[[str], str] = input, show: Callable[[str], Any] = print,
) -> FormSchema:
    """Load a public HTTPS page in a fresh context and extract a read-only snapshot."""
    host = validate_url(url)
    if not 0 <= settle_ms <= 10000:
        raise ValueError("Set --settle-ms between 0 and 10000.")
    if human_login and not _manual_decision(
        prompts.DISCOVERY_START_PROMPT, "START", ask, show,
    ):
        return FormSchema(_redacted_url(url), (), ("Human handoff cancelled before browser launch.",),
                          human_handoff=True)
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise ManagedError("Run make inspect-local to provision Playwright.") from None
    blocked: set[str] = set()
    with sync_playwright() as playwright:
        launch = {"headless": not (headed or human_login)}
        if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            launch["executable_path"] = executable
        try:
            browser = playwright.chromium.launch(**launch)
        except Error:
            raise ManagedError("Couldn't launch Chromium; check Make setup output.") from None
        try:
            if human_login:
                return _human_inspection(browser, url, host, ask=ask, show=show, browser_error=Error)
            context = browser.new_context(service_workers="block", accept_downloads=False)
            context.route("**/*", lambda route: route_read_only(route, host, blocked))
            context.route_web_socket("**/*", lambda socket: socket.close())
            page = context.new_page()
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Error as error:
                return FormSchema(url, (), tuple(sorted(blocked)) + (navigation_error_message(error),))
            if response is None:
                return FormSchema(url, (), tuple(sorted(blocked)) + ("No HTTP response for the public page.",))
            if response.status >= 400:
                return FormSchema(url, (), tuple(sorted(blocked)) + (http_error_message(response.status),),
                                  response.status)
            page.wait_for_timeout(settle_ms)
            if not allowed_request("GET", page.url, host):
                return FormSchema(url, (), ("Navigation left the authorized origin; stopped.",))
            return inspect_page(page, page.url, blockers=tuple(sorted(blocked)), http_status=response.status)
        except Error:
            raise ManagedError("Local read-only discovery failed; no form actions performed.") from None
        finally:
            browser.close()
