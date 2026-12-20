# Project status

## Current state

Python 3.12 CLI with Make-based setup, unit tests, and GitHub Actions CI. The local-first hybrid workflow uses OpenAI GPT planning in a network-disabled managed sandbox and deterministic Playwright execution against the bundled synthetic fixture. The original hosted inspection and fixture demo are still available. Both human approval gates support feedback/revision and cancellation, with fresh plan approval and a new browser attempt after rejection. Local execution verifies ordered website inputs, synthetic resume selection and all field values; no real applicant data or submission is supported.

## Active work

Validate the real-browser integration tests and a live GPT planning + local fixture demo. The local executor blocks page network requests, uses fixed selectors, and retains a visible browser for final review. Unit and browser integration testing use mock API responses. Browser-dependent Make targets automatically install Chromium. The aggregate `make ci` target runs both suites with shared setup; diagnostics and cleanup only require the virtual environment. Managed diagnostic targets expose session and turn records, and unsuccessful sessions are retained for investigation. A live GPT run still requires available OpenAI Platform usage/billing quota.

## Next steps

- Validate the browser integration tests in GitHub CI and on the laptop.
- Verify end-to-end GPT planning and both review gates with local Chromium.
- Implement production-safe field discovery, real profile data and explicitly approved action mappings for authorized ATS pages before any submission capability.
- Add optional application-side OpenTelemetry / LangSmith tracing after workflow validation.

## Key decisions

Use Python 3.12 and Make for all key operations. Keep GPT managed planning (default: `gpt-6-luna`, with model override supported) and run Playwright on the laptop, without a deployed application server. The local provider is deliberately limited to the bundled fixture; hosted computer-use remains a separate experimental option.
