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

.PHONY: help deps test test-live-disruptive test-static test-docs test-skills test-unit test-live test-customize test-customize-heavy \
        test-e2e test-package test-pr test-coverage test-release report clean

help: ## Show the targets
	@awk 'BEGIN{FS=":.*##"} /^[a-zA-Z0-9_-]+:.*##/ {printf "  %-22s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

$(VENV)/.installed: requirements.txt
	python3 -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --upgrade pip
	$(VENV)/bin/pip install --quiet -r requirements.txt
	touch $@

deps: $(VENV)/.installed ## Create the virtual environment and install the test dependencies

test: deps ## Every change: static + docs + skills + unit + package (no Docker, no hardware)
	cd $(HERE) && $(PYTEST) static docs skills unit package $(ARGS)

test-static: deps ## Repository files only: layout, compose, ports, tags, pipeline contract, Makefiles
	cd $(HERE) && $(PYTEST) static $(ARGS)

test-docs: deps ## Guides against the code: links, make targets, snippets, REST examples, ports, tags
	cd $(HERE) && $(PYTEST) docs $(ARGS)

test-skills: deps ## Agent skills and the skills-validation script against the code
	cd $(HERE) && $(PYTEST) skills $(ARGS)

test-unit: deps ## Code with fakes: camera parser, pipeline manager, overlay, ground-station backend
	cd $(HERE) && $(PYTEST) unit $(ARGS)

test-live: deps ## Needs the stacks running (make pymav-up; make up in the ground station): REST, RTSP, MQTT, search
	cd $(HERE) && $(PYTEST) live $(ARGS)

test-live-disruptive: deps ## Also the tests that start and stop the real cameras (UAV_TESTS_DISRUPTIVE=1)
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 $(PYTEST) live $(ARGS)

test-customize: deps ## Customization guides (extra, not on every change); needs the stack for the live part
	cd $(HERE) && $(PYTEST) customize $(ARGS)

test-customize-heavy: deps ## The same including captions (VLM models) and the cameras of the shipped file
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) customize $(ARGS)

test-e2e: deps ## Runs e2e/validate_e2e_uav_app.sh (builds models, starts and stops both stacks) and reports each check
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) e2e $(ARGS)

test-package: deps ## The ZIP package of the guides: URL, contents, unzip, make init (builds the ZIP; needs make, zip, unzip)
	cd $(HERE) && $(PYTEST) package $(ARGS)

test-pr: deps ## What a pull request must pass (CI): static + docs + skills + unit + package. The e2e journey is the CI job `e2e`
	cd $(HERE) && $(PYTEST) static docs skills unit package -m "not heavy and not disruptive" $(ARGS)

test-coverage: deps ## Line coverage of the Python code (camera parser, pipeline manager, overlay, ground-station backend) by the unit tests; HTML in reports/coverage
	cd $(HERE) && $(PYTEST) unit --cov=$(HERE)../scripts --cov=$(HERE)../gvapython --cov=$(HERE)../../uav-ground-station/backend \
	  --cov-config=$(HERE).coveragerc --cov-report=term-missing:skip-covered --cov-report=html:$(HERE)reports/coverage $(ARGS)

test-release: deps ## Release candidate: every tier, heavy and disruptive ones included
	cd $(HERE) && UAV_TESTS_DISRUPTIVE=1 UAV_TESTS_HEAVY=1 $(PYTEST) static docs skills unit live customize $(ARGS)

report: ## Print where the newest report is
	@ls -d $(HERE)reports/latest/ 2>/dev/null && echo "  report.html  report.md  report.json  junit.xml" || echo "no report yet: run make test"

clean: ## Remove reports and caches (keeps the virtual environment)
	rm -rf $(HERE)reports $(HERE).pytest_cache
	find $(HERE) -name __pycache__ -type d -prune -exec rm -rf {} +
