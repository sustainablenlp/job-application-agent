# Project status

## Current state

Python 3.12 CLI with Make-based setup, unit tests, and GitHub Actions CI. The local-first hybrid workflow uses OpenAI GPT planning in a network-disabled managed sandbox and deterministic Playwright execution against the bundled synthetic fixture. The original hosted inspection and fixture demo are still available. Both human approval gates support feedback/revision and cancellation, with fresh plan approval and a new browser attempt after rejection. Local execution verifies ordered website inputs, synthetic resume selection and all field values; no real applicant data or submission is supported. Public local inspection and schema-bound synthetic planning are now available with review #1 only; the real-site executor remains disabled. Human-assisted sign-in is available in a temporary headed browser, with explicit START/CONTINUE/CANCEL and an offline snapshot after the human returns control.

## Active work

Authenticated Workday form discovery has been confirmed by the operator on the laptop. Validate a live GPT planning + local fixture demo. The local executor blocks page network requests, uses fixed selectors, and retains a visible browser for final review. Unit and browser integration testing use mock API responses. Browser-dependent Make targets automatically install Chromium. The aggregate `make ci` target runs both suites with shared setup; GitHub CI runs on pull requests and main pushes, superseding stale PR runs but giving each main run a unique concurrency group; diagnostics and cleanup only require the virtual environment. Managed diagnostic targets expose session and turn records, and unsuccessful sessions are retained for investigation. A live GPT run still requires available OpenAI Platform usage/billing quota.

## Next steps

- Validate the browser integration tests in GitHub CI and on the laptop.
- Verify end-to-end GPT planning and both review gates with local Chromium.
- Implement persistent applicant profile data and an explicitly approved real-site action executor before any submission capability; continue validating authenticated discovery on other ATS forms.
- Add optional application-side OpenTelemetry / LangSmith tracing after workflow validation.

## Key decisions

Use Python 3.12 and Make for all key operations. Keep GPT managed planning (default: `gpt-6-luna`, with model override supported) and run Playwright on the laptop, without a deployed application server. Local execution is deliberately limited to the bundled fixture; public-site discovery and planning never execute the plan; hosted computer-use remains a separate experimental option.
