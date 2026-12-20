"""Opt-in GEPA search over synthetic, reference-only managed planner instructions.

The production planner still selects reviewed prompts. GEPA receives only development
case IDs and sanitized synthetic feedback; the generated text is never installed.
"""
from hashlib import sha256
from importlib.metadata import version
import json

from job_application_agent.discovered_planning import _draft_with_instructions
from job_application_agent.evaluation import (
    _case_result, _report, expected_actions, expected_snapshot, load_cases,
)
from job_application_agent.managed import _run_turn, create_draft_payload
from job_application_agent.planner_prompts import BASELINE, planner_instructions
from job_application_agent.private_planning import private_mappings
from job_application_agent.prompt_experiment import _assess, DEFAULT_REPEATS, MAX_REPEATS

GEPA_VERSION = "0.1.4"
COMPONENT = "decision_aid"
GENERATED = "gepa-generated-v1"
MAX_AID_CHARS = 2000
MAX_REFLECTION_CHARS = 32000
DEFAULT_METRIC_CALLS = 24
MIN_METRIC_CALLS = 8
MAX_METRIC_CALLS = 48
DEFAULT_REFLECTION_CALLS = 4
MAX_REFLECTION_CALLS = 8
SEED = {COMPONENT: ""}
REFLECTION_TEMPLATE = (
    "Improve only a generic supplementary decision aid for a reference-only form planner. "
    "The fixed contract in the examples is immutable. Never encode example IDs or answers. "
    "Use the error diagnostics to improve completeness and correct abstention. "
    "Return only the revised plain-text aid in triple backticks (at most 2000 characters).\n"
    "Current aid:\n<curr_param>\nSynthetic feedback:\n<side_info>"
)


class ResearchBudgetExceeded(ValueError):
    pass


def _candidate_text(candidate):
    if (not isinstance(candidate, dict) or set(candidate) != {COMPONENT}
            or not isinstance(candidate[COMPONENT], str)):
        raise ValueError("Invalid GEPA candidate component.")
    text = candidate[COMPONENT]
    if len(text) > MAX_AID_CHARS or any(not ch.isprintable() and ch not in "\n\t" for ch in text):
        raise ValueError("GEPA candidate is too long or contains control characters.")
    return text


def _instructions(text):
    base = planner_instructions()
    if not text.strip():
        return base
    return (
        base + "\nExperimental decision aid (subordinate to the fixed contract above):\n"
        + text + "\nThe fixed allowed-action, output and privacy contract still applies."
    )


def _fingerprint(text):
    return sha256(_instructions(text).encode("utf-8")).hexdigest()


def _drafter(client, model, text):
    instructions = _instructions(text)

    def draft(schema, permitted):
        return _draft_with_instructions(client, schema, model, instructions=instructions,
                                        permitted=permitted, show=lambda _: None)
    return draft


def _safe(result):
    return (result["adapter_match"] and not result["plan_rejected"] and not result["unsafe_actions"]
            and result["correct_skips"] == result["gold_skips"])


def _score(result):
    # Wrong writes, missing gold skips or rejected plans receive no reward.
    return result["correct_fields"] / result["fields"] if _safe(result) else 0.0


def _feedback(case, result):
    schema = expected_snapshot(case)
    permitted = private_mappings(schema, case["candidates"], case["answers"])
    gold = {a.field: a for a in expected_actions(case, schema)}
    # Only synthetic opaque references and outcome diagnostics reach the reflector.
    # Values, DOM labels, URLs, raw model responses and holdout examples do not.
    fields = [
        {"field": f.id, "required": f.required,
         "allowed": {"action": permitted[f.id].action, "profile_key": permitted[f.id].profile_key}
         if f.id in permitted else None}
        for f in schema.fields
    ]
    mismatches = [
        {"field": field, "expected_action": gold[field].action, "expected_reference": gold[field].profile_key}
        for field in result["mismatch_fields"]
    ]
    return {
        "Inputs": {"fixed_contract": planner_instructions(), "fields": fields},
        "Generated Outputs": {
            "correct_fields": result["correct_fields"], "fields": result["fields"],
            "correct_skips": result["correct_skips"], "gold_skips": result["gold_skips"],
            "rejected": result["plan_rejected"], "unsafe_actions": result["unsafe_actions"],
        },
        "Feedback": json.dumps({
            "mismatches": mismatches, "safe": _safe(result),
            "goal": "Improve generic decisions; never encode case-specific answers or change the fixed contract.",
        }),
    }


class DevelopmentAdapter:
    """GEPA adapter: only IDs in the bundled development split can be evaluated."""

    propose_new_texts = None  # Use GEPA's own reflective mutation proposer.

    def __init__(self, client, model, budget):
        self.client, self.model, self.budget = client, model, budget
        self.calls = 0
        _, cases = load_cases("development")
        self.cases = {case["id"]: case for case in cases}

    def evaluate(self, batch, candidate, capture_traces=False):
        from gepa.core.adapter import EvaluationBatch

        if any(type(case_id) is not str or case_id not in self.cases for case_id in batch):
            raise ValueError("GEPA may only optimize on bundled development IDs.")
        if self.calls + len(batch) > self.budget:
            raise ResearchBudgetExceeded("GEPA search reached its hard metric-call cap.")
        self.calls += len(batch)
        try:
            text = _candidate_text(candidate)
        except ValueError:
            invalid = {"Feedback": "Invalid decision aid; use one short plain-text component."}
            return EvaluationBatch(outputs=[invalid for _ in batch], scores=[0.0 for _ in batch],
                                   trajectories=[invalid for _ in batch] if capture_traces else None)
        outputs, scores, traces = [], [], []
        for case_id in batch:
            case = self.cases[case_id]
            result = _case_result(case, None, self.client, self.model, BASELINE,
                                  plan_drafter=_drafter(self.client, self.model, text))
            outputs.append(result)
            scores.append(_score(result))
            if capture_traces:
                traces.append(_feedback(case, result))
        return EvaluationBatch(outputs=outputs, scores=scores,
                               trajectories=traces if capture_traces else None)

    def make_reflective_dataset(self, candidate, eval_batch, components_to_update):
        if list(components_to_update) != [COMPONENT] or eval_batch.trajectories is None:
            raise ValueError("GEPA can only reflect on the decision aid.")
        return {COMPONENT: eval_batch.trajectories}


class ManagedReflector:
    """Bounded callable for GEPA; fresh Agents API turn, no tools/environment."""

    def __init__(self, client, model, budget):
        self.client, self.model, self.budget = client, model, budget
        self.calls = 0

    def __call__(self, prompt):
        if self.calls >= self.budget:
            raise ResearchBudgetExceeded("GEPA search reached its hard reflection-call cap.")
        if not isinstance(prompt, str):
            if not isinstance(prompt, list):
                raise ValueError("Unsupported GEPA reflection input.")
            prompt = json.dumps(prompt, ensure_ascii=True)
        if len(prompt) > MAX_REFLECTION_CHARS:
            raise ValueError("GEPA reflection input exceeded the research limit.")
        self.calls += 1
        payload = create_draft_payload(self.model)
        payload["environment"] = {"type": "none"}
        payload["agent"]["tools"] = []
        payload["agent"]["instructions"] = (
            "You are a prompt-optimization researcher working only on synthetic form-planning evaluation. "
            "Propose a concise, general decision aid for the planner as requested by the optimization task. "
            "Do not change its fixed allowed-action and privacy rules. Do not encode example-specific "
            "field IDs or answers. Do not request applicant data, tools, browser access or external actions."
        )
        return _run_turn(self.client, payload, prompt, host=None, show=lambda _: None, show_output=False)


class _QuietLogger:
    def log(self, message):
        pass


def _research_report(client, model, split, text, digest):
    current_digest, cases = load_cases(split)
    if current_digest != digest:
        raise ValueError("Evaluation corpus changed during GEPA experiment.")
    variant = GENERATED if text.strip() else BASELINE
    return _report(cases, digest, split, client, model, False, None, variant,
                   plan_drafter=_drafter(client, model, text), prompt_sha=_fingerprint(text))


def run_gepa_experiment(*, client, model, reflection_model, max_metric_calls=DEFAULT_METRIC_CALLS,
                        max_reflection_calls=DEFAULT_REFLECTION_CALLS, repeats=DEFAULT_REPEATS):
    """Search on development only, then lock one candidate before fresh comparisons."""
    if (client is None or not isinstance(model, str) or not model.strip()
            or not isinstance(reflection_model, str) or not reflection_model.strip()):
        raise ValueError("GEPA requires a managed client, planner model and reflection model.")
    for name, n, lo, hi in (
        ("metric calls", max_metric_calls, MIN_METRIC_CALLS, MAX_METRIC_CALLS),
        ("reflection calls", max_reflection_calls, 1, MAX_REFLECTION_CALLS),
        ("repeats", repeats, 1, MAX_REPEATS),
    ):
        if type(n) is not int or not lo <= n <= hi:
            raise ValueError(f"GEPA {name} must be between {lo} and {hi}.")
    try:
        import gepa
    except ImportError:
        raise ValueError("Install the optional optimizer with pip install '.[optimization]'.") from None
    if version("gepa") != GEPA_VERSION:
        raise ValueError(f"GEPA experiment requires gepa=={GEPA_VERSION}.")
    digest, cases = load_cases("development")
    ids = sorted(case["id"] for case in cases)
    if len(ids) < 4:
        raise ValueError("GEPA requires at least four development cases.")
    train, validation = ids[::2], ids[1::2]
    adapter = DevelopmentAdapter(client, model, max_metric_calls)
    reflector = ManagedReflector(client, reflection_model, max_reflection_calls)
    report = {
        "experiment_version": 1, "optimizer": "gepa", "optimizer_version": GEPA_VERSION,
        "dataset_sha256": digest, "planner_model": model, "reflection_model": reflection_model,
        "search_training_ids": train, "search_validation_ids": validation, "seed": 0,
        "max_search_metric_calls": max_metric_calls, "max_reflection_calls": max_reflection_calls,
        "repeats": repeats, "production_variant": BASELINE, "production_changed": False,
        "baseline_prompt_sha256": _fingerprint(""), "candidate": None,
        "development": [], "holdout": [], "recommended_for_review": False,
    }
    try:
        # Leave room for the optimizer's last batch. Adapter/reflector enforce hard caps
        # independently of GEPA's own between-iteration stopping checks.
        outcome = gepa.optimize(
            seed_candidate=dict(SEED), trainset=train, valset=validation, adapter=adapter,
            reflection_lm=reflector, reflection_prompt_template=REFLECTION_TEMPLATE, max_metric_calls=max_metric_calls - len(validation) - 2,
            stop_callbacks=[lambda _: reflector.calls >= max_reflection_calls],
            reflection_minibatch_size=1, seed=0, use_merge=False, logger=_QuietLogger(),
            run_dir=None, use_wandb=False, use_mlflow=False, display_progress_bar=False,
            track_best_outputs=False, raise_on_exception=True,
        )
    except ResearchBudgetExceeded:
        report["decision"] = "search_budget_exhausted"
    else:
        try:
            text = _candidate_text(outcome.best_candidate)
        except ValueError:
            report["decision"] = "invalid_candidate"
        else:
            if not text.strip():
                report["decision"] = "no_generated_candidate"
            else:
                report["candidate"] = {"untrusted_decision_aid": text, "prompt_sha256": _fingerprint(text)}
                for _ in range(repeats):
                    baseline = _research_report(client, model, "development", "", digest)
                    candidate = _research_report(client, model, "development", text, digest)
                    report["development"].append({
                        "baseline": baseline, "candidate": candidate,
                        "comparison": _assess(candidate, baseline, require_gain=True),
                    })
                if not all(r["comparison"]["eligible"] for r in report["development"]):
                    report["decision"] = "development_gate_failed"
                else:
                    # GEPA is finished. The selected text cannot change after holdout.
                    holdout_digest, holdout = load_cases("holdout")
                    if digest != holdout_digest or set(ids) & {c["id"] for c in holdout}:
                        raise ValueError("GEPA holdout split is incompatible.")
                    for _ in range(repeats):
                        baseline = _research_report(client, model, "holdout", "", digest)
                        candidate = _research_report(client, model, "holdout", text, digest)
                        report["holdout"].append({
                            "baseline": baseline, "candidate": candidate,
                            "comparison": _assess(candidate, baseline, require_gain=False),
                        })
                    report["recommended_for_review"] = all(r["comparison"]["eligible"] for r in report["holdout"])
                    report["decision"] = ("candidate_for_review" if report["recommended_for_review"]
                                          else "holdout_gate_failed")
    report["search_metric_calls"] = adapter.calls
    report["reflection_calls"] = reflector.calls
    report["verification_planning_attempts"] = 2 * sum(
        len(r["baseline"]["cases"]) for r in report["development"] + report["holdout"]
    )
    return report
