PYTHON ?= python3.12
VENV ?= .venv
VENV_PYTHON ?= $(VENV)/bin/python

.PHONY: all ci venv resolve-requirements tests run

all: tests

# Full local/CI validation, with shared prerequisites resolved once.
ci: tests evaluate tests-browser evaluate-browser

venv:
	@test -x "$(VENV_PYTHON)" || "$(PYTHON)" -m venv "$(VENV)"

resolve-requirements: venv
	"$(VENV_PYTHON)" -m pip install --disable-pip-version-check -r requirements.txt

tests: resolve-requirements
	"$(VENV_PYTHON)" -m unittest discover -s tests

# Pass URL/ID through the environment, not through shell evaluation.
ARGS ?=
export JOB_URL SESSION_ID OPENAI_AGENT_MODEL

# Match the dedicated target's prerequisites for generic CLI dispatch.
RUN_DEPENDENCY := resolve-requirements
ifneq ($(filter demo-local inspect-local draft-local prepare-offline ui,$(firstword $(ARGS))),)
RUN_DEPENDENCY := install-browser
endif
ifeq ($(firstword $(ARGS)),evaluate)
ifneq ($(filter --execute,$(ARGS)),)
RUN_DEPENDENCY := install-browser
endif
endif
ifeq ($(firstword $(ARGS)),optimize-prompts)
RUN_DEPENDENCY := install-optimizer
endif

run: $(RUN_DEPENDENCY)
	"$(VENV_PYTHON)" -m job_application_agent $(ARGS)

.PHONY: inspect draft demo demo-local cleanup session-status session-turns serve-fixture install-browser tests-browser inspect-local draft-local inspect-authenticated draft-authenticated

inspect: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent inspect $(ARGS)

draft: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent draft $(ARGS)

demo: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent demo $(ARGS)

demo-local: install-browser
	"$(VENV_PYTHON)" -m job_application_agent demo-local $(ARGS)

inspect-local: install-browser
	"$(VENV_PYTHON)" -m job_application_agent inspect-local $(ARGS)

draft-local: install-browser
	"$(VENV_PYTHON)" -m job_application_agent draft-local $(ARGS)

inspect-authenticated: install-browser
	"$(VENV_PYTHON)" -m job_application_agent inspect-local --human-login $(ARGS)

draft-authenticated: install-browser
	"$(VENV_PYTHON)" -m job_application_agent draft-local --human-login $(ARGS)

session-status: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent session-status

session-turns: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent session-turns

cleanup: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent cleanup

serve-fixture: venv
	"$(VENV_PYTHON)" -m http.server 8000 --bind 127.0.0.1 --directory fixtures


# Browser-dependent targets provision Chromium automatically. Playwright reuses
# installed browser binaries; Linux CI also installs system dependencies.
BROWSER_INSTALL_ARGS ?=
install-browser: resolve-requirements
	"$(VENV_PYTHON)" -m playwright install $(BROWSER_INSTALL_ARGS) chromium

tests-browser: install-browser
	"$(VENV_PYTHON)" -m unittest discover -s tests -p browser_integration.py

.PHONY: release
release: venv
	$(VENV_PYTHON) scripts/prepare_release.py

.PHONY: prepare-offline
prepare-offline: install-browser
	$(VENV_PYTHON) -m job_application_agent prepare-offline $(ARGS)

.PHONY: evaluate evaluate-browser
evaluate: resolve-requirements
	$(VENV_PYTHON) -m job_application_agent evaluate --check $(ARGS)

evaluate-browser: install-browser
	$(VENV_PYTHON) -m job_application_agent evaluate --check --execute $(ARGS)

# GEPA is an optional research dependency; the default runtime and CI suite stay lean.
.PHONY: install-optimizer tests-gepa
install-optimizer: resolve-requirements
	"$(VENV_PYTHON)" -m pip install --disable-pip-version-check '.[optimization]'

tests-gepa: install-optimizer
	"$(VENV_PYTHON)" -c 'import gepa'
	"$(VENV_PYTHON)" -m unittest discover -s tests -p test_gepa_optimizer.py

# Local single-user dashboard and optional PostgreSQL storage.
.PHONY: ui install-ui-postgres tests-postgres
ui: install-browser
	"$(VENV_PYTHON)" -m job_application_agent ui $(ARGS)

install-ui-postgres: resolve-requirements
	"$(VENV_PYTHON)" -m pip install --disable-pip-version-check '.[postgres]'

tests-postgres: install-ui-postgres
	@test -n "$$JOB_AGENT_TEST_DATABASE_URL" || { echo "Set JOB_AGENT_TEST_DATABASE_URL to an isolated local test database"; exit 1; }
	"$(VENV_PYTHON)" -m unittest discover -s tests -p test_ui_store.py

# Required external telemetry smoke check, no OpenAI or browser required.
.PHONY: telemetry-check
telemetry-check: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent telemetry-check

# Explicit synthetic managed API smoke check; requires both API keys, no browser.
.PHONY: agents-check
agents-check: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent agents-check $(ARGS)

# Inspect Pydantic input/output contracts without credentials or a browser.
.PHONY: tools
tools: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent tools
