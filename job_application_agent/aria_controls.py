"""Limited offline adapter for pre-rendered single-select ARIA listboxes."""
import re
from job_application_agent.managed import ManagedError


def _listbox(page, control):
    ident = control.get_attribute("aria-controls")
    if not ident or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", ident):
        raise ManagedError("Unsupported listbox reference.")
    box = page.locator(f'[id="{ident}"]')
    if (box.count() != 1 or box.get_attribute("role") != "listbox"
            or box.get_attribute("aria-multiselectable") == "true"):
        raise ManagedError("Unsupported listbox.")
    return box


def _option(box, answer):
    options = box.locator('[role="option"]')
    if options.count() > 100:
        raise ManagedError("Listbox option limit exceeded.")
    matches = []
    for option in options.all():
        label = option.get_attribute("aria-label") or option.text_content() or ""
        if " ".join(label.split()) == answer:
            matches.append(option)
    if len(matches) != 1 or matches[0].get_attribute("aria-disabled") == "true":
        raise ManagedError("Ambiguous or disabled listbox option.")
    return matches[0]


def select_listbox(page, control, answer):
    if not control.evaluate("(el) => el.tagName === 'BUTTON' && el.type === 'button'"):
        raise ManagedError("Unsupported listbox trigger.")
    box = _listbox(page, control)
    _option(box, answer)
    if control.get_attribute("aria-expanded") != "true":
        control.click(timeout=3000)
    box = _listbox(page, control)
    option = _option(box, answer)
    if not option.is_visible() or not option.is_enabled():
        raise ManagedError("Listbox option unavailable.")
    if not option.evaluate("(el) => !el.closest('a,button,input,form') || (el.tagName === 'BUTTON' && el.type === 'button')"):
        raise ManagedError("Unsupported interactive option.")
    option.click(timeout=3000)
    verify_listbox(page, control, answer)


def verify_listbox(page, control, answer):
    box = _listbox(page, control)
    option = _option(box, answer)
    if option.get_attribute("aria-selected") != "true" or box.locator('[role="option"][aria-selected="true"]').count() != 1:
        raise ManagedError("Listbox selection verification failed.")
