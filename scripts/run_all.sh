#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
export PYTHONPATH=src
echo "== unit + integration tests =="
python3 -m unittest discover -s tests -p 'test_*.py'
echo
echo "== extraction quality (fidelity) =="
python3 scripts/eval_quality.py
