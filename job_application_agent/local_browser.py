"""Deterministic, network-blocked Playwright execution of the bundled fixture."""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
import json
import os
from pathlib import Path
from typing import Any

from job_application_agent.managed import (
    ApprovedPlan, DraftAction, ManagedError, SYNTHETIC_RESUME, validate_approved_plan,
)

# Logical plan identity only. Never navigated to or sent to the planner.
LOCAL_FIXTURE_URL = "https://fixture.example.invalid/application.html"
FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "application.html"
RESUME_NAME = "fixture-resume.txt"
WEBSITES = '#websites input[name="website_urls[]"]'
FILL_FIELDS = {
    "first_name": 'input[name="first_name"]',
    "last_name": 'input[name="last_name"]',
    "email": 'input[name="email"]',
    "linkedin_url": 'input[name="linkedin_url"]',
    "experience": 'textarea[name="experience"]',
}
RESUME = 'input[type="file"][name="resume"]'


def _apply(page: Any, action: DraftAction) -> None:
    if action.action == "skip":
        return
    if action.field in FILL_FIELDS and action.action == "fill":
        page.locator(FILL_FIELDS[action.field]).fill(action.value)
    elif action.field == "website_urls" and action.action == "fill_list":
        slots = page.locator(WEBSITES)
        for index, value in enumerate(action.value):
            if index >= slots.count():
                page.locator("#add-website").click()
            slots.nth(index).fill(value)
    elif action.field == "resume" and action.action == "upload":
        # Never resolve a model-generated filesystem path. Select only the
        # predefined in-memory synthetic file, not any real applicant resume.
        page.locator(RESUME).set_input_files({
            "name": RESUME_NAME, "mimeType": "text/plain", "buffer": SYNTHETIC_RESUME,
        })
    else:
        raise ManagedError("Unsupported local fixture action.")


def _observed(page: Any, action: DraftAction) -> Any:
    if action.field in FILL_FIELDS:
        return page.locator(FILL_FIELDS[action.field]).input_value()
    if action.field == "website_urls":
        return page.locator(WEBSITES).evaluate_all("(slots) => slots.map(slot => slot.value)")
    if action.field == "resume":
        return page.locator(RESUME).evaluate(
            "async (input) => Promise.all(Array.from(input.files, async file => "
            "({name: file.name, text: await file.text()})))"
        )
    if action.field == "sponsorship":
        return page.locator('select[name="sponsorship"]').input_value()
    raise ManagedError("Unsupported verification field.")


def _expected(action: DraftAction) -> Any:
    if action.field == "website_urls":
        return [""] if action.action == "skip" else list(action.value)
    if action.field == "resume":
        return [] if action.action == "skip" else [
            {"name": RESUME_NAME, "text": SYNTHETIC_RESUME.decode("utf-8")},
        ]
    return "" if action.action == "skip" else action.value


def _save_screenshot(page: Any, path: Path) -> None:
    if path.suffix.lower() not in {".png", ".jpg", ".jpeg"}:
        raise ManagedError("Local screenshot must use .png, .jpg or .jpeg.")
    image = page.screenshot(type="png" if path.suffix.lower() == ".png" else "jpeg")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(image)


@contextmanager
def local_execution(
    url: str, approved_plan: ApprovedPlan, *, screenshot_path: Path | None = None,
    headless: bool = False, show: Callable[[str], Any] = print,
) -> Iterator[str]:
    """Yield the verified result while Chromium remains open for review #2."""
    if url != LOCAL_FIXTURE_URL:
        raise ManagedError("Local execution is limited to the bundled inert fixture.")
    plan = validate_approved_plan(url, approved_plan)
    if screenshot_path is not None and screenshot_path.exists():
        raise ManagedError("Screenshot already exists; choose a new path.")
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise ManagedError("Playwright not installed. Launch through make demo-local or make tests-browser.") from None

    with sync_playwright() as playwright:
        launch = {"headless": headless}
        if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            launch["executable_path"] = executable
        try:
            browser = playwright.chromium.launch(**launch)
        except Error:
            raise ManagedError(
                "Couldn't launch Chromium. Make browser targets install Chromium automatically; "
                "check the installation output and browser/system dependencies. "
                "For a demo without a graphical desktop, use make demo-local ARGS=--headless."
            ) from None
        try:
            context = browser.new_context(service_workers="block", accept_downloads=False)
            context.route("**/*", lambda route: route.abort())
            page = context.new_page()
            page.set_default_timeout(5000)
            page.set_content(FIXTURE.read_text(encoding="utf-8"))
            if not page.get_by_role("heading", name="JOB AGENT TEST FIXTURE", exact=True).is_visible():
                raise ManagedError("Bundled fixture marker missing; no actions performed.")
            if page.locator("form").count() or not page.get_by_role(
                "button", name="Submit (disabled)", exact=True,
            ).is_disabled():
                raise ManagedError("Fixture is not inert; no actions performed.")
            for action in plan.actions:
                _apply(page, action)
            results = {}
            for action in plan.actions:
                actual = _observed(page, action)
                if actual != _expected(action):
                    raise ManagedError(f"Local fixture verification failed for {action.field}.")
                # File bytes have been checked; only report the file name.
                if action.field == "resume":
                    actual = [file["name"] for file in actual]
                results[action.field] = {"action": action.action, "observed": actual}
            report = json.dumps({"verified_fields": results, "submission": "disabled"}, indent=2)
            if screenshot_path is not None:
                _save_screenshot(page, screenshot_path)
                show(f"Review screenshot: {screenshot_path}")
            show(report)
            show("Local fixture verified. Review the report" + (
                " and open browser." if not headless else "."
            ))
            yield report
        except Error:
            raise ManagedError("Local browser operation failed; no submission was attempted.") from None
        finally:
            browser.close()
