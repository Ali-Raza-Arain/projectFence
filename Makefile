# Development commands (CONTRIBUTING.md). Every target uses the project's own venv.
PY ?= .venv/bin/python
SRC := src tests scripts

.PHONY: install fmt lint type test check trace escape clean

install:
	python3 -m venv .venv
	$(PY) -m pip install -U pip
	$(PY) -m pip install -c constraints-dev.txt -e '.[dev]'

fmt:
	$(PY) -m ruff format $(SRC)
	$(PY) -m ruff check --fix $(SRC)

lint:
	$(PY) -m ruff format --check $(SRC)
	$(PY) -m ruff check $(SRC)

type:
	$(PY) -m mypy

test:
	$(PY) -m pytest

check: lint type test

# Requirements and threats that no test names (NFR-MNT-001). Fails on a gap (T6.4).
trace:
	$(PY) scripts/trace.py --strict

# The escape suite: PASS, FAIL or NOT RUN for each threat. Needs Podman and 'projectfence update'.
escape:
	$(PY) scripts/escape.py

clean:
	rm -rf build dist src/*.egg-info .mypy_cache .ruff_cache .pytest_cache .coverage htmlcov
