PY ?= python3
export PYTHONPATH := src

.PHONY: test quality digest demo check

test:
	$(PY) -m unittest discover -s tests -p 'test_*.py' -v

quality:
	$(PY) scripts/eval_quality.py

digest:
	$(PY) scripts/collect_handoff.py --cwd "$$(pwd)"

demo:
	$(PY) scripts/handoff.py --cwd "$$(pwd)"

check: test quality
