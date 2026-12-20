# Session progress

## Progress

- Bootstrapped project metadata, the Python module entry point, and Make targets for environment setup, dependency resolution, testing, and launching.
- Added a CLI smoke test, GitHub Actions CI, and contributor documentation.
- Verified `make -j4 all run` locally and reviewed the CI triggers, permissions, and test command.

## Design decisions

- The CLI entry point is `python -m job_application_agent`. The initial behavior is to display help.
- The default Make target runs tests. The CI workflow invokes `make tests` on Python 3.12.

## TODOs

- Define the first job application workflow and its inputs.
- Choose a deployment target when there is an artifact to deploy.

## Thoughts and insights

- The workstation's `python3` resolves to Python 3.7. Make defaults to `python3.12`, and contributors can override `PYTHON`.

## Managed-first spike

- Added a standard-library Agents API client, streamed turn handling, origin approval, cancellation and cleanup, and synthetic browser-test fixture.
- Added Make targets for inspection, demo, cleanup and serving the local fixture; retained the same CI test target.
- Next: run the live fixture experiment and validate actual browser upload support and action-level approval. LangSmith application telemetry is deferred.

## Sandbox-first approval workflow

- Changed the fixture website field and synthetic profile to an ordered `website_urls` list with repeatable controls.
- Added `make draft` for a network-disabled managed sandbox, validated exact action plans, and required APPROVE before the demo creates a separate hosted browser.
- Added separate REVIEWED acknowledgment after the browser report; the fixture stays inert and there is no real submission path.
- Offline tests verify rejection, invalid plans, list fidelity, and approval ordering. Next: validate the managed sandbox and hosted browser live; implement deterministic action enforcement for real application entry and separate final submission approval.
