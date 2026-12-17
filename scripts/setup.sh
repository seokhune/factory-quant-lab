#!/usr/bin/env bash
# One-time setup: a project virtualenv in .venv with this lab installed (numpy, pandas, PyYAML, pytest).
# Use it as the repository setup script of a Factory Environment, or run it locally:
#   bash scripts/setup.sh
# Safe to run again. No keys, no network beyond PyPI.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  for c in python3 python; do command -v "$c" >/dev/null 2>&1 && { PY="$c"; break; }; done
fi
[ -n "$PY" ] || { echo "setup: no python3/python on PATH (Python 3.10+ needed)" >&2; exit 2; }
if [ ! -x .venv/bin/python ] && ! "$PY" -m venv .venv; then
  # Some images ship Python without the venv module: fall back to installing for this user.
  echo "setup: venv unavailable, installing into the user site instead" >&2
  rm -rf .venv
  "$PY" -m pip install --user -q -e ".[dev]"
  "$PY" -m qlab verify --brief
  exit 0
fi
.venv/bin/python -m pip install -q --upgrade pip
.venv/bin/python -m pip install -q -e ".[dev]"
.venv/bin/python -m qlab verify --brief
echo "setup: OK. Run the lab with: sh scripts/qlab <command>   (or .venv/bin/python -m qlab <command>)"
