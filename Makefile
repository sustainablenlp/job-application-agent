PYTHON ?= python3.12
VENV ?= .venv
VENV_PYTHON ?= $(VENV)/bin/python

.PHONY: all venv resolve-requirements tests run

all: tests

venv:
	@test -x "$(VENV_PYTHON)" || "$(PYTHON)" -m venv "$(VENV)"

resolve-requirements: venv
	"$(VENV_PYTHON)" -m pip install --disable-pip-version-check -r requirements.txt

tests: venv resolve-requirements
	"$(VENV_PYTHON)" -m unittest discover -s tests

run: venv resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent $(ARGS)

# Pass URL/ID through the environment, not through shell evaluation.
ARGS ?=
export JOB_URL SESSION_ID OPENAI_AGENT_MODEL
.PHONY: inspect draft demo cleanup serve-fixture

inspect: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent inspect $(ARGS)

draft: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent draft $(ARGS)

demo: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent demo $(ARGS)

cleanup: resolve-requirements
	"$(VENV_PYTHON)" -m job_application_agent cleanup

serve-fixture: venv
	"$(VENV_PYTHON)" -m http.server 8000 --bind 127.0.0.1 --directory fixtures
