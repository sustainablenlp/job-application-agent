"""Command-line entry point for the job application agent."""

import argparse
import json
import os
from pathlib import Path
import sys

from job_application_agent import prompts
from job_application_agent.local_browser import LOCAL_FIXTURE_URL
from job_application_agent.tools import BROWSER_LABELS, DEFAULT_BROWSER, inspect_form as inspect_local
from job_application_agent.discovered_planning import review_discovered_plan
from job_application_agent.managed import (
    AgentsClient, DEFAULT_MODEL, ManagedError, draft_plan, run_browser, run_demo, validate_url,
)


from job_application_agent.telemetry import span, required_trace, check_connection
from job_application_agent.telemetry_schema import MODELS, enum_value, discovery_counts, candidate_count
from job_application_agent.prompts import BASELINE, CANDIDATE_VARIANTS, PROMPT_VARIANTS
from job_application_agent.prompt_experiment import DEFAULT_REPEATS, MAX_REPEATS
from job_application_agent.gepa_optimizer import (
    DEFAULT_METRIC_CALLS, MIN_METRIC_CALLS, MAX_METRIC_CALLS, DEFAULT_REFLECTION_CALLS, MAX_REFLECTION_CALLS,
)


def main() -> int:
    with span("cli"):
        return _main()


def _main() -> int:
    parser = argparse.ArgumentParser(
        prog="job-application-agent",
        description="Sandbox planning and browser preparation proof of concept.",
    )
    commands = parser.add_subparsers(dest="command")
    for name, description in [
        ("inspect", "Inspect a public form without entering applicant information."),
        ("draft", "Draft the fixture action plan in a network-disabled sandbox."),
        ("demo", "Iteratively draft, review, and revise an inert synthetic-data fixture."),
    ]:
        command = commands.add_parser(name, help=description)
        command.add_argument("url", nargs="?", default=os.getenv("JOB_URL"))
        command.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
        if name != "draft":
            command.add_argument("--screenshot", type=Path, default=None)
    local = commands.add_parser("demo-local", help="Run the review workflow on the bundled local fixture.")
    local.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    local.add_argument("--screenshot", type=Path, default=None)
    local.add_argument("--headless", action="store_true")
    for name, description in [
        ("inspect-local", "Inspect visible fields on an authorized public form locally."),
        ("draft-local", "Inspect a public form and review a synthetic plan; never execute it."),
    ]:
        command = commands.add_parser(name, help=description)
        command.add_argument("url", nargs="?", default=os.getenv("JOB_URL"))
        command.add_argument("--headed", action="store_true")
        command.add_argument("--human-login", action="store_true",
                             help="Pause in a temporary headed browser for manual sign-in/navigation.")
        command.add_argument("--settle-ms", type=int, default=1500)
        if name == "draft-local":
            command.add_argument("--resume", type=Path)
            command.add_argument("--answers", type=Path)
            command.add_argument("--resume-cache", type=Path, default=Path("data/resume-cache.json"))
            command.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    for name, description in [
        ("cleanup", "Delete a finished or cancelled session."),
        ("session-status", "Print managed session metadata (may contain sensitive data)."),
        ("session-turns", "Print managed turn records (may contain sensitive data)."),
    ]:
        command = commands.add_parser(name, help=description)
        command.add_argument("session_id", nargs="?", default=os.getenv("SESSION_ID"))
    evidence = commands.add_parser("applicant-evidence", help="Inspect evidence locally or explicitly authorize managed semantic search.")
    evidence.add_argument("--resume", type=Path, required=True)
    evidence.add_argument("--answers", type=Path, required=True)
    evidence.add_argument("--resume-cache", type=Path, default=Path("data/resume-cache.json"))
    evidence.add_argument("--query", help="Semantic search query; requires --semantic-search.")
    evidence.add_argument("--semantic-search", action="store_true", help="Offer an explicitly authorized managed search.")
    evidence.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    prep = commands.add_parser("prepare-offline", help="Approve and fill an isolated browser; never submit.")
    prep.add_argument("url", nargs="?", default=os.getenv("JOB_URL"))
    prep.add_argument("--resume", type=Path, required=True)
    prep.add_argument("--answers", type=Path, required=True)
    prep.add_argument("--resume-cache", type=Path, default=Path("data/resume-cache.json"))
    prep.add_argument("--semantic-search", action=argparse.BooleanOptionalAction, default=True,
                      help="Offer managed LLM evidence search by default, with exact preview and per-query consent.")
    prep.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    prep.add_argument("--browser", choices=BROWSER_LABELS, default=DEFAULT_BROWSER,
                      help="Use Playwright Chrome for Testing (default) or locally installed Google Chrome.")
    prep.add_argument("--max-pages", type=int, default=1, metavar="N",
                      help="Opt into up to N separately reviewed application pages (1-10).")
    prep.add_argument("--auto-next", action="store_true",
                      help="Opt into a separately approved offline Next click (requires --max-pages >=2; no online paths).")
    prep.add_argument("--allow-post-path", action="append", default=[],
                      help="Opt into manual online transitions or final takeover; exact same-host POST path.")
    prep.add_argument("--upload-receipt", type=Path,
                      help="Opt into validation of a local JSON receipt contract for an explicitly allowed POST path.")
    prep.add_argument("--capture-feedback", action="store_true",
                      help="Opt into a local structural feedback preview and optional save after browser closure.")
    ui = commands.add_parser("ui", help="Start the private loopback web workspace.")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--data-dir", type=Path, default=Path("data/local-ui"),
                    help="Dedicated private profile directory (default data/local-ui).")
    commands.add_parser("telemetry-check", help="Verify required LangSmith trace ingestion with no applicant data.")
    agents_check = commands.add_parser("agents-check", help="Verify managed semantic search using synthetic data (API usage; no browser).")
    agents_check.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    commands.add_parser("tools", help="List the public application tools and their execution boundaries.")
    feedback = commands.add_parser("review-feedback", help="Validate and review a saved structural feedback report locally.")
    feedback.add_argument("path", type=Path)
    evaluation = commands.add_parser("evaluate", help="Evaluate only bundled synthetic cases; no live ATS access.")
    evaluation.add_argument("--split", choices=("development", "holdout", "all"), default="all")
    evaluation.add_argument("--managed", action="store_true", help="Explicitly run managed planning (API usage).")
    evaluation.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    evaluation.add_argument("--prompt-variant", choices=PROMPT_VARIANTS, default=BASELINE,
                            help="Reviewed prompt variant (managed evaluation only).")
    evaluation.add_argument("--execute", action="store_true", help="Use an isolated Chromium fixture and verify execution.")
    evaluation.add_argument("--check", action="store_true", help="Fail unless every case meets the exact regression gate.")
    evaluation.add_argument("--baseline", type=Path, help="Compare with a compatible previously saved JSON report.")
    experiment = commands.add_parser("experiment-prompts", help="Compare reviewed prompts on synthetic development and holdout cases.")
    experiment.add_argument("--managed", action="store_true", required=True, help="Explicitly authorize managed API usage.")
    experiment.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    experiment.add_argument("--candidate", choices=CANDIDATE_VARIANTS, action="append",
                            help="Candidate variant; repeat for multiple (default: all reviewed candidates).")
    experiment.add_argument("--repeats", type=int, choices=range(1, MAX_REPEATS + 1), default=DEFAULT_REPEATS)
    optimize = commands.add_parser("optimize-prompts", help="Run optional GEPA prompt search on synthetic cases.")
    optimize.add_argument("--managed", action="store_true", required=True, help="Explicitly authorize managed API usage.")
    optimize.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
    optimize.add_argument("--reflection-model", required=True, help="Managed model for separate reflection turns.")
    optimize.add_argument("--max-metric-calls", type=int, choices=range(MIN_METRIC_CALLS, MAX_METRIC_CALLS + 1),
                          default=DEFAULT_METRIC_CALLS, metavar="N")
    optimize.add_argument("--max-reflection-calls", type=int, choices=range(1, MAX_REFLECTION_CALLS + 1),
                          default=DEFAULT_REFLECTION_CALLS, metavar="N")
    optimize.add_argument("--repeats", type=int, choices=range(1, MAX_REPEATS + 1), default=DEFAULT_REPEATS)
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return 0
    # Live commands share a required trace. prepare-offline has its own root
    # at the public orchestration boundary, and ui checks before binding.
    live = (args.command in {"inspect", "draft", "demo", "demo-local", "inspect-local", "draft-local",
                             "experiment-prompts", "optimize-prompts", "agents-check"}
            or (args.command == "evaluate" and args.managed)
            or (args.command == "applicant-evidence" and args.semantic_search))
    try:
        if live:
            with required_trace("cli_agent", command=args.command, model=enum_value(getattr(args, "model", None), MODELS)) as trace:
                print(f"LangSmith trace ID: {trace.trace_id}", file=sys.stderr)
                result = _dispatch(args, parser)
                trace.record(exit_code=result)
                if result != 0:
                    trace.finish("not_completed")
                return result
        return _dispatch(args, parser)
    except (ManagedError, ValueError, OSError, KeyError, EOFError) as exc:
        # API response bodies and exception internals can contain sensitive data.
        print(f"Error: {exc if isinstance(exc, (ManagedError, ValueError)) else type(exc).__name__}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled by user.", file=sys.stderr)
        return 130



def _dispatch(args, parser):
    if args.command == "telemetry-check":
        print(f"LangSmith trace ingestion verified. Trace ID: {check_connection()}")
        return 0
    if args.command == "agents-check":
        from job_application_agent.tools import search_semantic_evidence
        print("Checking Agents API with synthetic evidence only; no applicant files or browser.")
        result = search_semantic_evidence(
            {"section_skills": ["Python"]}, {"Example project": "Built an example service."},
            "Describe your example technical experience.",
            client=AgentsClient(os.getenv("OPENAI_API_KEY", "")), model=args.model,
            ask=lambda _: "SEARCH", show=print,
        )
        if not result["resume"] and not result["answers"]:
            raise ManagedError("Agents API returned no relevant synthetic evidence; review the model output contract.")
        print("Agents API semantic search verified.")
        return 0
    if args.command == "ui":
        from job_application_agent.local_ui import serve_ui
        serve_ui(args.data_dir, args.port, os.getenv("JOB_AGENT_DATABASE_URL") or None)
        return 0
    if args.command == "optimize-prompts":
        from job_application_agent.gepa_optimizer import run_gepa_experiment
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        report = run_gepa_experiment(client=client, model=args.model, reflection_model=args.reflection_model,
                                     max_metric_calls=args.max_metric_calls,
                                     max_reflection_calls=args.max_reflection_calls, repeats=args.repeats)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    if args.command == "experiment-prompts":
        from job_application_agent.prompt_experiment import run_prompt_experiment
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        report = run_prompt_experiment(client=client, model=args.model,
                                       candidates=args.candidate or CANDIDATE_VARIANTS, repeats=args.repeats)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    if args.command == "evaluate":
        from job_application_agent.evaluation import compare_reports, run_evaluation
        if args.prompt_variant != BASELINE and not args.managed:
            parser.error("--prompt-variant requires --managed.")
        client = AgentsClient(os.getenv("OPENAI_API_KEY", "")) if args.managed else None
        report = run_evaluation(split=args.split, client=client, model=args.model, execute=args.execute,
                                prompt_variant=args.prompt_variant)
        if args.baseline is not None:
            try:
                baseline = json.loads(args.baseline.read_text())
            except (OSError, ValueError):
                raise ValueError("Unable to read evaluation baseline report.") from None
            report["comparison"] = compare_reports(report, baseline)
        print(json.dumps(report, indent=2, sort_keys=True))
        passed = (not args.check or report["gate_passed"]) and report.get("comparison", {}).get("passed", True)
        return 0 if passed else 1
    if args.command == "tools":
        from job_application_agent.tools import TOOL_CATALOG
        print(json.dumps([spec.describe() for spec in TOOL_CATALOG], indent=2))
        return 0
    if args.command == "review-feedback":
        from job_application_agent.feedback_capture import load_report, summarize_report
        report = load_report(args.path)
        print(json.dumps({"summary": summarize_report(report), "report": report}, indent=2, sort_keys=True))
        return 0
    if args.command == "prepare-offline":
        if not args.url:
            parser.error("Set JOB_URL or provide an application URL.")
        from job_application_agent.approved_executor import validate_navigation_options
        from job_application_agent.tools import prepare_application
        validate_navigation_options(args.max_pages, args.auto_next, args.allow_post_path)
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        return 0 if prepare_application(client, args.url, args.model, args.resume,
                                    args.answers, args.resume_cache, online_paths=args.allow_post_path,
                                    semantic_search=args.semantic_search, max_pages=args.max_pages,
                                    upload_receipt=args.upload_receipt,
                                    capture_feedback=args.capture_feedback, auto_next=args.auto_next, browser=args.browser) else 1
    if args.command == "applicant-evidence":
        if (args.query is not None) != args.semantic_search:
            parser.error("Semantic search requires both --query and --semantic-search.")
        from job_application_agent.tools import load_resume_evidence as cached_resume_candidates, load_common_answers as load_answers
        if len({args.resume.resolve(), args.answers.resolve(), args.resume_cache.resolve()}) != 3:
            raise ValueError("Resume, common answers and resume cache must be separate files.")
        with span("user_profile_indexing") as indexing:
            with span("answer_load") as bank:
                answers = load_answers(args.answers)
                bank.record(saved_answer_count=len(answers), nonblank_answer_count=sum(bool(v) for v in answers.values()))
            with span("resume_read", source="pdf") as read:
                candidates = cached_resume_candidates(args.resume, args.resume_cache)
                read.record(candidate_count=candidate_count(candidates), section_count=len(candidates))
            indexing.record(resume_candidate_count=candidate_count(candidates), saved_answer_count=len(answers))
        if args.query is not None:
            from job_application_agent.tools import search_semantic_evidence
            output = search_semantic_evidence(candidates, answers, args.query,
                                              client=AgentsClient(os.getenv("OPENAI_API_KEY", "")),
                                              model=args.model, ask=input, show=print)
        else:
            output = {"resume_candidates": candidates, "configured_answers": answers}
        print(json.dumps(output, indent=2))
        return 0
    if args.command in {"cleanup", "session-status", "session-turns"}:
        if not args.session_id:
            parser.error("Set SESSION_ID or provide a session ID.")
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        if args.command == "cleanup":
            client.delete(args.session_id)
            print("Session deletion confirmed.")
        else:
            record = (
                client.retrieve(args.session_id) if args.command == "session-status"
                else client.turns(args.session_id)
            )
            # Explicit diagnostic request; JSON escaping protects the terminal.
            print(json.dumps(record, indent=2))
        return 0
    if args.command in {"inspect-local", "draft-local"}:
        if not args.url:
            parser.error("Set JOB_URL or provide a public application form URL.")
        with span("discovery") as discovery:
            schema = inspect_local(args.url, headed=args.headed, settle_ms=args.settle_ms,
                                   human_login=args.human_login, ask=input, show=print)
            discovery.record(**discovery_counts(schema), discovery_status="incomplete" if schema.blockers or not schema.fields else "complete")
        print(schema.as_json())
        if args.command == "inspect-local":
            return 0 if schema.fields else 1
        if not schema.fields:
            print("No visible fields to plan; see discovery blockers.", file=sys.stderr)
            return 1
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        permitted = None
        if args.resume or args.answers:
            if not args.resume or not args.answers:
                parser.error("Private planning requires both --resume and --answers.")
            if input(prompts.PRIVATE_REVIEW_PROMPT).strip().lower() != "y":
                return 1
            from job_application_agent.tools import load_resume_evidence as cached_resume_candidates, load_common_answers as load_answers
            from job_application_agent.tools import map_fields as private_mappings
            with span("user_profile_indexing") as indexing:
                with span("resume_read", source="pdf") as read:
                    candidates = cached_resume_candidates(args.resume, args.resume_cache)
                    read.record(candidate_count=candidate_count(candidates), section_count=len(candidates))
                with span("answer_load") as bank:
                    answers = load_answers(args.answers)
                    bank.record(saved_answer_count=len(answers), nonblank_answer_count=sum(bool(v) for v in answers.values()))
                indexing.record(resume_candidate_count=candidate_count(candidates), saved_answer_count=len(answers))
            permitted = private_mappings(schema, candidates, answers)
        with span("planning", model=enum_value(args.model, MODELS), field_count=len(schema.fields),
                  **({"mapped_field_count": len(permitted)} if permitted is not None else {})) as planning:
            result = (review_discovered_plan(client, schema, args.model) if permitted is None else
                      review_discovered_plan(client, schema, args.model, permitted=permitted))
            planning.record(plan_validated=bool(result))
            if not result:
                planning.finish("not_completed")
            return 0 if result else 1
    if args.command == "demo-local":
        if input(prompts.LOCAL_FIXTURE_PROMPT) != "TEST":
            print("Demo cancelled.")
            return 1
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        return 0 if run_demo(
            client, LOCAL_FIXTURE_URL, args.model, local=True,
            headless=args.headless, screenshot_path=args.screenshot,
        ) else 1
    if not args.url:
        parser.error("Set JOB_URL or provide an application URL.")
    validate_url(args.url)
    if args.command == "demo":
        if input(prompts.HOSTED_FIXTURE_PROMPT) != "TEST":
            print("Demo cancelled.")
            return 1
    client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
    if args.command == "draft":
        print(draft_plan(client, args.url, args.model).as_json())
        return 0
    if args.command == "demo":
        return 0 if run_demo(
            client, args.url, args.model, screenshot_path=args.screenshot
        ) else 1
    run_browser(client, args.url, args.model, fixture=False, screenshot_path=args.screenshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
