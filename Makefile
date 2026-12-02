# Needs make and Python >= 3.12. PYTHON=/path/to/python overrides scripts/find_python.sh.

PYTHON ?=
VENV   := .venv
PY     := $(VENV)/bin/python
STAMP  := $(VENV)/.installed
NO_PYTHON := error: need Python >= 3.12 (tried python3.14, python3.13, python3.12, python3, uv); install Python 3.12+ or pass PYTHON=/path/to/python3.12

.PHONY: setup demo test bench coverage print-python

setup: $(STAMP)

$(STAMP): requirements-dev.txt
	@test -x $(PY) || { \
	  python="$(PYTHON)"; [ -n "$$python" ] || python=$$(sh scripts/find_python.sh) || { echo "$(NO_PYTHON)"; exit 1; }; \
	  command -v "$$python" >/dev/null 2>&1 || { echo "error: '$$python' not found; install Python 3.12+ or pass PYTHON=/path/to/python3.12"; exit 1; }; \
	  "$$python" -c 'import sys; sys.exit(sys.version_info[:2] < (3, 12))' || { echo "error: $$python is older than 3.12; pass PYTHON=/path/to/python3.12"; exit 1; }; \
	  echo "creating $(VENV) with $$python"; "$$python" -m venv $(VENV); }
	@$(PY) -c 'import sys; sys.exit(sys.version_info[:2] < (3, 12))' || { echo "error: existing $(VENV) is older than Python 3.12; delete it and rerun"; exit 1; }
	@# venvs made by uv have no pip.
	@$(PY) -m pip --version >/dev/null 2>&1 || $(PY) -m ensurepip --upgrade >/dev/null
	$(PY) -m pip install --quiet --disable-pip-version-check -r requirements-dev.txt
	@touch $(STAMP)

test: $(STAMP)
	$(PY) -m pytest -q

demo: $(STAMP)
	$(PY) -m scripts.demo

# `make bench WRITE=1` also rewrites docs/BENCHMARK.md.
bench: $(STAMP)
	WRITE=$(WRITE) $(PY) -m scripts.bench

coverage: $(STAMP)
	$(PY) -m pytest -q --cov=contract_compiler --cov-branch --cov-report=term-missing

# The interpreter `make setup` would use.
print-python:
	@if [ -n "$(PYTHON)" ]; then echo "$(PYTHON)"; else sh scripts/find_python.sh || { echo "$(NO_PYTHON)"; exit 1; }; fi
