"""Bounded, evaluation-only comparison of reviewed planner prompts."""

from job_application_agent.evaluation import compare_reports, load_cases, run_evaluation
from job_application_agent.planner_prompts import BASELINE, CANDIDATE_VARIANTS, prompt_fingerprint

EXPERIMENT_VERSION = 1
DEFAULT_REPEATS = 2
MAX_REPEATS = 3


def _assess(candidate, baseline, *, require_gain):
    comparison = compare_reports(candidate, baseline)
    metrics = candidate["metrics"]
    # Absolute safety/abstention gate, even if the baseline itself performs poorly.
    safe = (not any(metrics[key] for key in (
        "unsafe_actions", "plan_rejected", "adapter_mismatches", "discovery_mismatches",
    )) and metrics["correct_skips"] == metrics["gold_skips"])
    gain = comparison["deltas"]["correct_fields"] > 0
    return {
        **comparison, "safe": safe, "strict_field_gain": gain,
        "eligible": safe and comparison["passed"] and (gain or not require_gain),
    }


def run_prompt_experiment(*, client, model, candidates=CANDIDATE_VARIANTS, repeats=DEFAULT_REPEATS):
    """Pair runs on development; lock the unique winner before checking holdout.

    No browser, real applicant inputs, generated instructions or production changes.
    An API/plan rejection is a failed case, not a reason to retry or extend the budget.
    """
    if client is None or not isinstance(model, str) or not model.strip():
        raise ValueError("Prompt experiments require a managed client and model.")
    if type(repeats) is not int or not 1 <= repeats <= MAX_REPEATS:
        raise ValueError(f"Experiment repeats must be between 1 and {MAX_REPEATS}.")
    candidates = tuple(candidates)
    if (not candidates or any(v not in CANDIDATE_VARIANTS for v in candidates)
            or len(set(candidates)) != len(candidates)):
        raise ValueError("Select distinct reviewed candidate prompt variants.")
    variants = (BASELINE, *candidates)
    digest, development = load_cases("development")
    holdout_digest, holdout = load_cases("holdout")
    if digest != holdout_digest or {c["id"] for c in development} & {c["id"] for c in holdout}:
        raise ValueError("Experiment splits must be disjoint and use the same dataset.")
    max_plans = repeats * (len(variants) * len(development) + 2 * len(holdout))
    plans_scheduled = 0

    def evaluate(split, variant):
        nonlocal plans_scheduled
        plans_scheduled += len(development if split == "development" else holdout)
        report = run_evaluation(split=split, client=client, model=model, prompt_variant=variant)
        if (report["dataset_sha256"] != digest or report["split"] != split
                or report["mode"] != "managed_planner" or report["model"] != model
                or report["browser_execution"] or report["prompt_variant"] != variant
                or report["prompt_sha256"] != prompt_fingerprint(variant)):
            raise ValueError("Evaluation report provenance changed during the experiment.")
        return report

    development_runs = {v: [] for v in variants}
    # Interleave rounds so candidates are compared with a contemporaneous baseline.
    for _ in range(repeats):
        for variant in variants:
            development_runs[variant].append(evaluate("development", variant))

    assessments = {}
    for variant in candidates:
        comparisons = [_assess(candidate, baseline, require_gain=True)
                       for candidate, baseline in zip(development_runs[variant],
                                                      development_runs[BASELINE], strict=True)]
        assessments[variant] = {
            "eligible": all(c["eligible"] for c in comparisons),
            "field_gain": sum(c["deltas"]["correct_fields"] for c in comparisons),
            "rounds": comparisons,
        }
    eligible = [v for v in candidates if assessments[v]["eligible"]]
    leaders = ([v for v in eligible
                if assessments[v]["field_gain"] == max(assessments[w]["field_gain"] for w in eligible)]
               if eligible else [])
    selected = leaders[0] if len(leaders) == 1 else None
    holdout_runs, holdout_assessments = {}, []
    recommendation = None
    if selected is not None:
        holdout_runs = {BASELINE: [], selected: []}
        for _ in range(repeats):
            baseline = evaluate("holdout", BASELINE)
            candidate = evaluate("holdout", selected)
            holdout_runs[BASELINE].append(baseline)
            holdout_runs[selected].append(candidate)
            holdout_assessments.append(_assess(candidate, baseline, require_gain=False))
        if all(c["eligible"] for c in holdout_assessments):
            recommendation = selected
    decision = ("candidate_for_review" if recommendation else
                "holdout_regression" if selected else
                "development_tie" if leaders else "no_development_improvement")
    return {
        "experiment_version": EXPERIMENT_VERSION, "dataset_sha256": digest,
        "model": model, "baseline": BASELINE, "repeats": repeats,
        "prompt_sha256": {v: prompt_fingerprint(v) for v in variants},
        "max_planning_attempts": max_plans, "scheduled_planning_attempts": plans_scheduled,
        "development": {"runs": development_runs, "assessments": assessments, "selected": selected},
        "holdout": {"runs": holdout_runs, "assessments": holdout_assessments},
        "decision": decision, "recommended_variant": recommendation,
        "production_variant": BASELINE, "production_changed": False,
    }
