# Flightdeck developer gates. See CONTRIBUTING.md.
#
#   make check-fast   under 60 seconds: lint, types, fast tests (Python and UI)
#   make check        everything a pull request must pass
#   make full         check plus e2e, a sample of the mutant suite, statistics
#                     validation, perf smoke, screenshots, audits and a regeneration
#                     diff check
#
# The whole mutant suite is `make mutants` (reuses results measured on this tree) or
# `make mutants-full` (reuses nothing). See docs/ADR/0018-mutant-result-reuse.md.
#
# Every gate records its result in docs/STATUS.md (scripts/status_gate.py).

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := check-fast
MAKEFLAGS += --no-print-directory

UV ?= $(firstword $(wildcard $(HOME)/.local/bin/uv) uv)
RUN := $(UV) run --frozen --quiet
PY := $(RUN) python
NPM := npm --prefix ui
LOCAL := .flightdeck-local
# Playwright system libraries installed without root (scripts/preflight.sh).
PW_LIBS := $(firstword $(wildcard $(HOME)/.local/share/playwright-deps/usr/lib/x86_64-linux-gnu) \
	$(wildcard $(HOME)/.cache/ms-playwright/syslibs/root/usr/lib/x86_64-linux-gnu))
PW_ENV := $(if $(PW_LIBS),LD_LIBRARY_PATH=$(PW_LIBS),)
STATUS := $(PY) scripts/status_gate.py
# Mutant runs at once: all but two processors, at least one.
CPUS := $(shell getconf _NPROCESSORS_ONLN)
JOBS ?= $(shell echo $$(( $(CPUS) > 3 ? $(CPUS) - 2 : 1 )))
SAMPLE_SEED ?= 20261219
MUTANTS := $(RUN) flightdeck gate --mutants --tier 1 --jobs $(JOBS)

.PHONY: check-fast check full setup hooks lint format typecheck test-fast test-cov imports dup \
	text funclen scan schemas schemas-check conformance ui-typecheck ui-lint ui-test-fast \
	ui-test-cov ui-build bundle-check e2e corpus mutants mutants-full mutants-sample \
	scenario-corpus stats-validate perf perf-smoke screenshots ui-fps audit regen-check report mutants-local exp-local exp-groq clean

# ------------------------------------------------------------------ gates

check-fast:
	@start=$$(date +%s); \
	if $(MAKE) lint typecheck test-fast ui-typecheck ui-lint ui-test-fast; then r=pass; else r=fail; fi; \
	$(STATUS) check-fast $$r $$(( $$(date +%s) - start )); [ $$r = pass ]

check:
	@start=$$(date +%s); \
	if $(MAKE) lint typecheck ui-typecheck ui-lint test-cov imports dup scan schemas-check conformance \
		ui-test-cov ui-build bundle-check; then r=pass; else r=fail; fi; \
	$(STATUS) check $$r $$(( $$(date +%s) - start )); [ $$r = pass ]

full:
	@start=$$(date +%s); \
	if $(MAKE) check e2e mutants-sample stats-validate perf-smoke screenshots audit regen-check; then r=pass; else r=fail; fi; \
	$(STATUS) full $$r $$(( $$(date +%s) - start )); [ $$r = pass ]

# ------------------------------------------------------------------ setup

setup: hooks
	$(UV) sync --frozen
	$(NPM) ci --no-fund --no-audit

hooks:
	git config core.hooksPath .githooks

# ------------------------------------------------------------------ python

lint: text funclen
	$(RUN) ruff check .
	$(RUN) ruff format --check .

format:
	$(RUN) ruff format .
	$(RUN) ruff check --fix .

text:
	$(PY) scripts/check_text.py

funclen:
	$(PY) scripts/check_function_length.py

typecheck:
	$(RUN) mypy

test-fast:
	$(RUN) pytest -q -m "not slow and not e2e" -n auto --timeout 60

test-cov:
	@mkdir -p $(LOCAL)/coverage
	$(RUN) pytest -q -m "not e2e" -n auto --timeout 300 --cov --cov-branch \
		--cov-report=json:$(LOCAL)/coverage/coverage.json --cov-report=
	$(PY) scripts/coverage_gate.py $(LOCAL)/coverage/coverage.json 80

imports:
	$(RUN) lint-imports

dup:
	ui/node_modules/.bin/jscpd --config .jscpd.json

scan:
	$(PY) scripts/scan_cassettes.py

schemas:
	$(PY) scripts/export_schemas.py
	$(NPM) run --silent gen:types

schemas-check:
	$(PY) scripts/export_schemas.py --check
	$(NPM) run --silent gen:types:check

conformance:
	$(RUN) pytest -q packages/core/tests -k conformance --timeout 120

# ------------------------------------------------------------------ ui

ui-typecheck:
	$(NPM) run --silent typecheck

ui-lint:
	$(NPM) run --silent lint

ui-test-fast:
	$(NPM) run --silent test

ui-test-cov:
	$(NPM) run --silent test:coverage

ui-build:
	$(PY) scripts/sync_site_data.py
	$(NPM) run --silent build

bundle-check:
	$(NPM) run --silent bundle:check

# Every browser test. Long tasks and frame rates are measured alone: parallel workers on
# the same cores would be measured with them.
PW_REST = $(filter-out tests/e2e/interaction.spec.ts tests/e2e/fps.spec.ts,$(patsubst ui/%,%,$(wildcard ui/tests/e2e/*.spec.ts)))

screenshots: ui-build
	cd ui && $(PW_ENV) npx --no-install playwright test tests/e2e/interaction.spec.ts --workers 1
	cd ui && $(PW_ENV) npx --no-install playwright test tests/e2e/fps.spec.ts --workers 1
	cd ui && $(PW_ENV) npx --no-install playwright test $(PW_REST)

# Frame rates for the record: run it on an idle machine.
ui-fps: ui-build
	cd ui && $(PW_ENV) UPDATE_FPS=1 npx --no-install playwright test tests/e2e/fps.spec.ts --workers 1

# ------------------------------------------------------------------ evidence

e2e:
	$(RUN) pytest -q -m e2e tests/e2e --timeout 600

corpus:
	$(RUN) flightdeck record --corpus sim --all

mutants:
	@mkdir -p $(LOCAL)
	$(MUTANTS) --json > $(LOCAL)/mutants-tier1.json

mutants-full:
	@mkdir -p $(LOCAL)
	$(MUTANTS) --fresh --json > $(LOCAL)/mutants-tier1.json

mutants-sample:
	$(MUTANTS) --sample $(SAMPLE_SEED)

scenario-corpus:
	$(MUTANTS) --record-scenarios

stats-validate:
	$(RUN) python -m flightdeck.stats.validate --out results/stats-validation.json

perf:
	$(RUN) python -m flightdeck.report.perf --runs 5 --out results/perf.json

perf-smoke:
	$(RUN) python -m flightdeck.report.perf --runs 1 --smoke

report:
	$(RUN) flightdeck report --readme

regen-check: report
	git diff --exit-code -- site/data README.md

audit:
	-$(RUN) python scripts/audit.py

# ------------------------------------------------------------------ owner-run experiments (resumable)

mutants-local:
	$(RUN) flightdeck gate --mutants --tier 2 --provider local --resume

exp-local:
	$(RUN) flightdeck run --experiment E4a --provider local --resume

exp-groq:
	@test -n "$(MODEL)" || (echo "usage: make exp-groq MODEL=<groq model id>"; exit 64)
	$(RUN) flightdeck run --experiment E4b --provider groq --model "$(MODEL)" --resume

clean:
	rm -rf ui/dist ui/coverage $(LOCAL)/coverage
