# Repository guide

- Use Python 3.12 or newer and four-space indentation. The scaffold uses the standard library.
- Keep the CLI in `job_application_agent/__main__.py`. Add modules under `job_application_agent/` as application responsibilities emerge, and keep orchestration in the entry point.
- Declare project metadata and Python compatibility in `pyproject.toml`. Declare dependencies for local development and CI in `requirements.txt`.
- Run `make tests` for fast unit checks, `make ci` for the full CI suite, and `make run` to launch the CLI. Targets use `.venv/` by default. CI runs `make ci BROWSER_INSTALL_ARGS=--with-deps`. Express setup requirements as Make prerequisites; keep browser-independent checks and session diagnostics free of browser downloads.
- Keep usage and setup instructions in `README.md` synchronized with Make, the entry point, and CI. Track session continuity in `status.md` and `claude_cur_progress.md`.
- Use Conventional Commits for atomic changes.
