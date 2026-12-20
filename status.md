# Project status

## Current state

Python 3.12 CLI with Make-based environment setup, offline unit tests, and GitHub Actions CI. The managed-first browser spike uses the OpenAI Agents API hosted desktop for public-form inspection and synthetic fixture-only preparation. The fixture supports multiple websites and now uses a network-disabled draft sandbox with explicit approval before a second browser session. Both draft and final review now support explicit feedback and revision loops. A rejected result returns its report and feedback to the isolated sandbox, then requires fresh plan approval before another inert fixture execution. A distinct final-review acknowledgment rehearses manual handoff. It does not implement production form submission, authentication, real applicant profile handling, or action-level policy enforcement for the hosted browser.

## Active work

Validate one managed run against an inert HTTPS fixture. Offline tests cover sandbox and browser configuration, exact plan validation (including repeatable websites), both iterative review gates and cancellation, event streaming, origin approvals, failure handling, cleanup, and screenshot capture. Live API validation requires an authorized API key and human origin approval.

## Next steps

- Measure browser field coverage, resume selection, latency, and cost on the test fixture.
- Validate production-safe action-level controls and human handoff before entering real applicant data.
- Evaluate managed deployment against the prior custom Pydantic AI + Playwright proposal.
- Add optional application-side OpenTelemetry / LangSmith tracing after the workflow is validated.

## Key decisions

Use Python 3.12 as the development and CI baseline. Run the Make test target locally and in CI, and use Make targets for all key operations. This spike uses standard-library HTTP against the documented beta REST API to avoid coupling to a particular SDK revision. The custom harness remains a fallback.
