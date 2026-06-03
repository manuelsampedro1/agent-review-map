.PHONY: test lint build smoke

test:
	PYTHONPATH=src python3 -m unittest discover -s tests

lint:
	python3 -m py_compile src/agent_review_map/*.py tests/*.py

build:
	python3 -m compileall -q src tests

smoke:
	PYTHONPATH=src python3 -m agent_review_map examples/mixed.diff --proof-packet examples/proof-packet.json --format json >/tmp/agent-review-map-mixed.json
	PYTHONPATH=src python3 -m agent_review_map examples/mixed.diff --proof-packet examples/proof-packet.json >/tmp/agent-review-map-mixed.md
