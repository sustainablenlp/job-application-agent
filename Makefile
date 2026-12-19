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
	"$(VENV_PYTHON)" -m job_application_agent
