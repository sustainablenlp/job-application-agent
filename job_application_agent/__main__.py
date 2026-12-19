"""Command-line entry point for the job application agent."""

import argparse


def main() -> None:
    """Parse command-line arguments and show the available options."""
    parser = argparse.ArgumentParser(
        prog="job-application-agent",
        description="An agent for simplifying repetitive job application tasks.",
    )
    parser.parse_args()
    parser.print_help()


if __name__ == "__main__":
    main()
