# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0
#
# Test suite of the UAV Vision Analytics + UAV Ground Station applications.
# Every run writes a report to reports/<tiers>-<time>/ (report.html, report.md, report.json, junit.xml);
# reports/latest points at the newest one. Pass pytest options with ARGS="-k camera -x".

SHELL := /bin/bash
HERE := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
VENV ?= $(HERE).venv
PY := $(VENV)/bin/python
PYTEST := $(PY) -m pytest

.DEFAULT_GOAL := help

.PHONY: help deps lint fmt test test-static test-docs test-skills test-unit test-package test-live test-e2e test-all test-coverage report clean

help: ## Show the targets
	@awk 'BEGIN{FS=":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-16s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

$(VENV)/.installed: requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --upgrade pip
	$(VENV)/bin/pip install --quiet -r requirements.txt
	touch $@

deps: $(VENV)/.installed ## Create the virtual environment and install the test dependencies

PY_PATHS := $(HERE)../scripts $(HERE)../gvapython $(HERE). $(HERE)../../uav-ground-station/backend
RUFF := $(VENV)/bin/ruff --config $(HERE)ruff.toml

lint: deps ## Style checks CI runs: ruff (lint + format) on the Python, shellcheck on the scripts, actionlint on the workflows
	$(RUFF) check $(PY_PATHS)
	$(RUFF) format --check $(PY_PATHS)
	$(VENV)/bin/shellcheck -S warning $$(find $(HERE).. $(HERE)../../uav-ground-station/scripts -name '*.sh' -not -path '*/venv/*' -not -path '*/.venv/*' -not -path '*/resources/*')
	$(VENV)/bin/actionlint $(HERE)../../.github/workflows/uav-*.yaml

fmt: deps ## Fix what lint reports automatically: ruff import order, safe fixes and formatting
	$(RUFF) check --fix $(PY_PATHS)
	$(RUFF) format $(PY_PATHS)

# Line coverage of the applications' Python code: make test COVERAGE=1, or make test-coverage (unit tier only).
COV_FLAGS := --cov=$(HERE)../scripts --cov=$(HERE)../gvapython --cov=$(HERE)../../uav-ground-station/backend --cov-config=$(HERE).coveragerc \
	--cov-report=term-missing:skip-covered --cov-report=html:$(HERE)reports/coverage --cov-report=xml:$(HERE)reports/coverage.xml

test: deps ## Offline, under a minute, what a pull request runs: static + docs + skills + unit + package (needs make, zip, unzip). COVERAGE=1 adds line coverage
	cd $(HERE) && $(PYTEST) static docs skills unit package $(if $(COVERAGE),$(COV_FLAGS)) $(ARGS)

test-static: deps ## Repository files only: layout, compose, ports, tags, pipeline contract, Makefiles
	cd $(HERE) && $(PYTEST) static $(ARGS)

test-docs: deps ## Guides against the code: links, make targets, snippets, REST examples, ports, tags
	cd $(HERE) && $(PYTEST) docs $(ARGS)

test-skills: deps ## Agent skills and the e2e script against the code: paths, rules, examples
	cd $(HERE) && $(PYTEST) skills $(ARGS)

test-unit: deps ## Code with fakes: camera parser, pipeline manager, overlay, ground-station backend
	cd $(HERE) && $(PYTEST) unit $(ARGS)

test-package: deps ## The ZIP of the guides: URL, download, contents, unzip, make init (builds the ZIP)
	cd $(HERE) && $(PYTEST) package $(ARGS)

test-live: deps ## Against the RUNNING stacks (make pymav-up; ground station make up-vss): REST, RTSP, MQTT, search, guide scenarios. Starts and stops cameras
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) live customize $(ARGS)

test-e2e: deps ## A fresh install as the guides say (builds models, replaces both stacks): init, model, deploy, pipeline, dashboard in a browser
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) e2e $(ARGS)

test-all: test test-live ## Everything except the fresh-install journey: make test, then make test-live

test-coverage: deps ## Line coverage of the Python code by the unit tests; HTML in reports/coverage
	cd $(HERE) && $(PYTEST) unit $(COV_FLAGS) $(ARGS)

report: ## Print where the newest report is
	@ls -d $(HERE)reports/latest/ 2>/dev/null && echo "  report.html  report.md  report.json  junit.xml" || echo "no report yet: run make test"

clean: ## Remove reports and caches (keeps the virtual environment)
	rm -rf $(HERE)reports $(HERE).pytest_cache
	find $(HERE) -name __pycache__ -type d -prune -exec rm -rf {} +
