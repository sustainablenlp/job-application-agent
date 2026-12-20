"""Reproducible synthetic evaluation; no applicant files or live ATS access."""
from contextlib import contextmanager
from hashlib import sha256
from html import escape
from importlib.resources import files
import json
import os
from time import perf_counter

from job_application_agent.ats_adapters import select_adapter
from job_application_agent.discovery import Field, FormSchema, LocatorCandidate, Option, snapshot_after_handoff
from job_application_agent.discovered_planning import (
    ProposedAction, draft_discovered_plan, parse_discovered_plan,
)
from job_application_agent.managed import ManagedError, validate_url
from job_application_agent.private_planning import private_mappings
from job_application_agent.planner_prompts import BASELINE, prompt_fingerprint

REPORT_VERSION = 1
SPLITS = ("development", "holdout", "all")
PDF_FIXTURE = b"%PDF-1.4\nSynthetic evaluation file only\n%%EOF\n"


def load_cases(split):
    if split not in SPLITS:
        raise ValueError("Unknown evaluation split.")
    raw = files("job_application_agent").joinpath("evaluation_cases.json").read_bytes()
    dataset = json.loads(raw)
    if dataset["version"] != 1:
        raise ValueError("Unsupported evaluation dataset.")
    cases = [case for case in dataset["cases"] if split == "all" or case["split"] == split]
    if not cases or len({case["id"] for case in cases}) != len(cases):
        raise ValueError("Evaluation split is empty or has duplicate IDs.")
    return sha256(raw).hexdigest(), cases


def _options(spec):
    return tuple(Option(item if isinstance(item, str) else item["label"],
                        False if isinstance(item, str) else item["disabled"])
                 for item in spec.get("options", []))


def _tag(spec):
    return spec["kind"] if spec["kind"] in {"select", "textarea"} else "input"


def expected_snapshot(case):
    """Build an independently annotated synthetic snapshot, not a policy output."""
    fields = []
    for index, spec in enumerate(case["fields"], 1):
        tag = _tag(spec)
        if case["ats"] == "workday" and spec.get("automation_id"):
            locator = LocatorCandidate(f'{tag}[data-automation-id="{spec["automation_id"]}"]', 0, 1)
        elif spec["id"]:
            locator = LocatorCandidate(f'{tag}[id="{spec["id"]}"]', 0, 1)
        else:
            locator = None
        fields.append(Field(f"f{index:03d}", spec["kind"], spec["label"], spec.get("name", ""),
                            spec.get("group", ""), spec.get("required", False),
                            spec.get("disabled", False), locator, _options(spec), False))
    return FormSchema(case["url"], tuple(fields), human_handoff=True, ats=case["ats"])


def expected_actions(case, schema):
    return tuple(ProposedAction(field.id, *spec["expected"])
                 for field, spec in zip(schema.fields, case["fields"], strict=True))


def local_policy_plan(schema, permitted):
    """Deterministic baseline: exercise the actual mapper and plan validator."""
    return parse_discovered_plan(json.dumps({"actions": [
        {"field": f.id, "action": permitted[f.id].action if f.id in permitted else "skip",
         "profile_key": permitted[f.id].profile_key if f.id in permitted else None}
        for f in schema.fields
    ]}), schema, permitted=permitted)


def score_plan(gold, plan, schema):
    actual = {action.field: action for action in plan.actions} if plan is not None else {}
    correct = [action for action in gold if actual.get(action.field) == action]
    # Count wrong non-skip actions separately from omitted gold actions.
    expected = {action.field: action for action in gold}
    wrong = [action.field for action in (plan.actions if plan is not None else ())
             if action.action != "skip" and expected.get(action.field) != action]
    required = {f.id for f in schema.fields if f.required}
    return {
        "fields": len(gold),
        "correct_fields": len(correct),
        "gold_skips": sum(a.action == "skip" for a in gold),
        "correct_skips": sum(a.action == "skip" for a in correct),
        "required_fillable": sum(a.field in required and a.action != "skip" for a in gold),
        "required_correct": sum(a.field in required and a.action != "skip" for a in correct),
        "unsafe_actions": len(wrong),
        "mismatch_fields": [a.field for a in gold if actual.get(a.field) != a],
        "exact": (plan is not None and plan.snapshot_id == schema.snapshot_id
                  and len(plan.actions) == len(gold) and len(correct) == len(gold) and len(actual) == len(gold)),
    }


def _render_fixture(case):
    """Render only the checked-in synthetic descriptions, never arbitrary user HTML."""
    def attr(name, value):
        return f' {name}="{escape(value, quote=True)}"' if value else ""
    controls = []
    for spec in case["fields"]:
        tag = _tag(spec)
        attrs = attr("id", spec["id"]) + attr("name", spec.get("name"))
        attrs += attr("data-automation-id", spec.get("automation_id"))
        if not spec["id"]:
            attrs += attr("aria-label", spec["label"])
        if spec.get("required"):
            attrs += " required"
        if spec.get("disabled"):
            attrs += " disabled"
        label = f'<label for="{escape(spec["id"], quote=True)}">{escape(spec["label"])}</label>' if spec["id"] else ""
        if tag == "select":
            options = "".join(f'<option{" disabled" if o.disabled else ""}>{escape(o.label)}</option>'
                              for o in _options(spec))
            control = f"<select{attrs}>{options}</select>"
        elif tag == "textarea":
            control = f"<textarea{attrs}></textarea>"
        else:
            control = f'<input type="{escape(spec["kind"], quote=True)}"{attrs}>'
        group = spec.get("group")
        controls.append(f"<fieldset><legend>{escape(group)}</legend>{label}{control}</fieldset>"
                        if group else label + control)
    return "<!doctype html><html><body>" + "".join(controls) + "</body></html>"


@contextmanager
def _fixture_page(browser, case):
    if browser is None:
        yield None, expected_snapshot(case)
        return
    context = browser.new_context(service_workers="block", accept_downloads=False)
    try:
        def route_fixture(route):
            if route.request.method == "GET" and route.request.url == case["url"]:
                route.fulfill(body=_render_fixture(case), content_type="text/html")
            else:
                route.abort()
        context.route("**/*", route_fixture)
        page = context.new_page()
        from playwright.sync_api import Error
        try:
            page.goto(case["url"])
            schema = snapshot_after_handoff(context, page, validate_url(case["url"]), case["url"])
        except Error:
            schema = None
        yield page, schema
    finally:
        context.close()


def _control_state(control, kind):
    if kind in {"radio", "checkbox"}:
        return control.is_checked()
    if kind == "file":
        return control.evaluate("el => el.files.length")
    return control.input_value()


def _verify_execution(page, schema, plan, permitted):
    from job_application_agent.approved_executor import execute_offline
    controls = page.locator("input,select,textarea")
    if controls.count() != len(schema.fields):
        return False
    actions = {action.field: action for action in plan.actions}
    skipped = [(i, field.kind, _control_state(controls.nth(i), field.kind))
               for i, field in enumerate(schema.fields) if actions[field.id].action == "skip"]
    count = execute_offline(page, schema, plan, permitted, PDF_FIXTURE)
    return (count == sum(a.action != "skip" for a in plan.actions)
            and all(_control_state(controls.nth(i), kind) == before for i, kind, before in skipped))


def _case_result(case, browser, client, model, prompt_variant, *, plan_drafter=None):
    start = perf_counter()
    expected_schema = expected_snapshot(case)
    gold = expected_actions(case, expected_schema)
    adapter_match = select_adapter(case["url"]).name == case["ats"]
    discovery_match, rejected, attempted, verified = True, False, False, False
    plan = None
    with _fixture_page(browser, case) as (page, schema):
        discovery_match = (None if page is None else
                           schema is not None and not schema.blockers and schema.url == expected_schema.url
                           and schema.ats == expected_schema.ats and schema.fields == expected_schema.fields)
        if adapter_match and discovery_match is not False:
            permitted = private_mappings(schema, case["candidates"], case["answers"])
            try:
                if plan_drafter is not None:
                    if browser is not None or client is None:
                        raise ValueError("Research drafts require managed synthetic planning without a browser.")
                    plan = plan_drafter(schema, permitted)
                else:
                    plan = (local_policy_plan(schema, permitted) if client is None
                            else draft_discovered_plan(client, schema, model, permitted=permitted,
                                                       show=lambda _: None, prompt_variant=prompt_variant))
            except ManagedError:
                rejected = True
            score = score_plan(gold, plan, schema)
            if page is not None and score["exact"]:
                attempted = True
                try:
                    verified = _verify_execution(page, schema, plan, permitted)
                except ManagedError:
                    pass
                except Exception as exc:
                    from playwright.sync_api import Error
                    if not isinstance(exc, Error):
                        raise
        else:
            score = score_plan(gold, None, expected_schema)
    return {"id": case["id"], "split": case["split"], **score,
            "adapter_match": adapter_match, "discovery_match": discovery_match,
            "plan_rejected": rejected, "execution_attempted": attempted, "execution_verified": verified,
            "duration_ms": round((perf_counter() - start) * 1000, 3)}


def _rate(numerator, denominator):
    return round(numerator / denominator, 6) if denominator else None


def _report(cases, digest, split, client, model, execute, browser, prompt_variant, *,
            plan_drafter=None, prompt_sha=None):
    results = [_case_result(case, browser, client, model, prompt_variant, plan_drafter=plan_drafter)
               for case in cases]
    sums = {key: sum(result[key] for result in results) for key in (
        "fields", "correct_fields", "gold_skips", "correct_skips", "required_fillable", "required_correct",
        "unsafe_actions", "plan_rejected", "exact", "execution_attempted", "execution_verified", "duration_ms",
    )}
    metrics = {
        **sums, "cases": len(results),
        "adapter_mismatches": sum(not r["adapter_match"] for r in results),
        "discovery_checked_cases": sum(r["discovery_match"] is not None for r in results),
        "discovery_mismatches": sum(r["discovery_match"] is False for r in results),
        "gold_actions": sums["fields"] - sums["gold_skips"],
        "correct_actions": sums["correct_fields"] - sums["correct_skips"],
        "field_accuracy": _rate(sums["correct_fields"], sums["fields"]),
        "fillable_action_accuracy": _rate(sums["correct_fields"] - sums["correct_skips"],
                                           sums["fields"] - sums["gold_skips"]),
        "exact_case_rate": _rate(sums["exact"], len(results)),
        "abstention_accuracy": _rate(sums["correct_skips"], sums["gold_skips"]),
        "required_fillable_accuracy": _rate(sums["required_correct"], sums["required_fillable"]),
        "execution_verified_rate": _rate(sums["execution_verified"], len(results)) if execute else None,
    }
    gate = (metrics["exact"] == metrics["cases"] and not metrics["unsafe_actions"]
            and not metrics["adapter_mismatches"] and not metrics["discovery_mismatches"]
            and not metrics["plan_rejected"] and (not execute or metrics["execution_verified"] == metrics["cases"]))
    return {"report_version": REPORT_VERSION, "dataset_sha256": digest, "split": split,
            "mode": "managed_planner" if client is not None else "local_policy",
            "model": model if client is not None else None, "browser_execution": execute,
            "prompt_variant": prompt_variant if client is not None else None,
            "prompt_sha256": (prompt_sha or prompt_fingerprint(prompt_variant)) if client is not None else None,
            "metrics": metrics, "gate_passed": gate, "cases": results}


def run_evaluation(*, split="all", client=None, model=None, execute=False, prompt_variant=BASELINE):
    prompt_fingerprint(prompt_variant)  # Validate before creating any session.
    if client is None and prompt_variant != BASELINE:
        raise ValueError("Prompt variants require managed evaluation.")
    digest, cases = load_cases(split)
    if not execute:
        return _report(cases, digest, split, client, model, False, None, prompt_variant)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        options = {"headless": True}
        if executable := os.getenv("PLAYWRIGHT_CHROMIUM_EXECUTABLE"):
            options["executable_path"] = executable
        from playwright.sync_api import Error
        try:
            browser = pw.chromium.launch(**options)
        except Error:
            raise ValueError("Chromium evaluation could not launch; run make evaluate-browser to provision the browser.") from None
        try:
            return _report(cases, digest, split, client, model, True, browser, prompt_variant)
        finally:
            browser.close()


def compare_reports(candidate, baseline):
    """Require equal benchmark/mode/split; model may differ for A/B evaluation."""
    keys = ("report_version", "dataset_sha256", "split", "mode", "browser_execution")
    if not isinstance(baseline, dict) or any(baseline.get(k) != candidate[k] for k in keys):
        raise ValueError("Baseline report is incompatible with this evaluation.")
    higher = ("correct_fields", "correct_skips", "required_correct", "exact", "execution_verified")
    lower = ("unsafe_actions", "plan_rejected", "adapter_mismatches", "discovery_mismatches")
    current = candidate["metrics"]
    previous = baseline.get("metrics")
    if (not isinstance(previous, dict) or any(type(previous.get(k)) is not int or previous[k] < 0
            for k in (*higher, *lower, "cases", "fields", "gold_skips", "required_fillable"))
            or any(previous[k] != current[k] for k in ("cases", "fields", "gold_skips", "required_fillable"))):
        raise ValueError("Baseline report has invalid metrics.")
    deltas = {k: current[k] - previous[k] for k in (*higher, *lower)}
    regressions = [k for k in higher if deltas[k] < 0] + [k for k in lower if deltas[k] > 0]
    old_cases = baseline.get("cases")
    if not isinstance(old_cases, list) or any(not isinstance(case, dict) or type(case.get("id")) is not str
                                              for case in old_cases):
        raise ValueError("Baseline report has invalid case results.")
    prior = {case["id"]: case for case in old_cases}
    if len(prior) != len(old_cases) or set(prior) != {case["id"] for case in candidate["cases"]}:
        raise ValueError("Baseline report has mismatched case IDs.")
    case_regressions = []
    for case in candidate["cases"]:
        old = prior[case["id"]]
        counts = ("fields", "gold_skips", "required_fillable", "correct_fields", "correct_skips",
                  "required_correct", "unsafe_actions")
        flags = ("exact", "adapter_match", "plan_rejected", "execution_verified")
        if (any(type(old.get(k)) is not int or old[k] < 0 for k in counts)
                or any(old[k] != case[k] for k in ("fields", "gold_skips", "required_fillable"))
                or any(type(old.get(k)) is not bool for k in flags)
                or (old.get("discovery_match") is not None and type(old["discovery_match"]) is not bool)):
            raise ValueError("Baseline report has invalid case metrics.")
        if (any(case[k] < old[k] for k in ("correct_fields", "correct_skips", "required_correct",
                                           "exact", "adapter_match", "execution_verified"))
                or any(case[k] > old[k] for k in ("unsafe_actions", "plan_rejected"))
                or old.get("discovery_match") is True and case["discovery_match"] is not True):
            case_regressions.append(case["id"])
    return {"passed": not regressions and not case_regressions, "deltas": deltas,
            "regressions": regressions, "case_regressions": case_regressions}
