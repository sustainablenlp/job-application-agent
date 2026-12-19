"""Command-line entry point for the job application agent."""

import argparse
import os
from pathlib import Path
import sys

from job_application_agent.managed import (
    AgentsClient, DEFAULT_MODEL, ManagedError, run_browser, validate_url,
)


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="job-application-agent",
        description="Managed browser proof of concept for job application preparation.",
    )
    commands = parser.add_subparsers(dest="command")
    for name, description in [
        ("inspect", "Inspect a public form without entering applicant information."),
        ("demo", "Fill an inert test fixture with synthetic information ONLY."),
    ]:
        command = commands.add_parser(name, help=description)
        command.add_argument("url", nargs="?", default=os.getenv("JOB_URL"))
        command.add_argument("--model", default=os.getenv("OPENAI_AGENT_MODEL") or DEFAULT_MODEL)
        command.add_argument("--screenshot", type=Path, default=None)
    cleanup = commands.add_parser("cleanup", help="Delete a finished or cancelled session.")
    cleanup.add_argument("session_id", nargs="?", default=os.getenv("SESSION_ID"))
    args = parser.parse_args()
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "cleanup":
            if not args.session_id:
                cleanup.error("Set SESSION_ID or provide a session ID.")
            client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
            client.delete(args.session_id)
            print("Session deletion confirmed.")
            return 0
        if not args.url:
            parser.error("Set JOB_URL or provide an application URL.")
        validate_url(args.url)
        if args.command == "demo":
            if input("Confirm this is your own inert test fixture (type TEST): ") != "TEST":
                print("Demo cancelled.")
                return 1
        client = AgentsClient(os.getenv("OPENAI_API_KEY", ""))
        run_browser(
            client, args.url, args.model, fixture=args.command == "demo",
            screenshot_path=args.screenshot,
        )
        return 0
    except (ManagedError, ValueError, OSError, KeyError, EOFError) as exc:
        # API response bodies and exception internals can contain sensitive data.
        print(f"Error: {exc if isinstance(exc, (ManagedError, ValueError)) else type(exc).__name__}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled by user.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
