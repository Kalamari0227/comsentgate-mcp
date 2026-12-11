.PHONY: install run mcp test lint clean

install:
	pip install -r requirements.txt

run:
	python -m consentgate

mcp:
	python -m consentgate.mcp_server

test:
	python -m pytest -q

clean:
	rm -rf .pytest_cache __pycache__ consentgate/__pycache__ tests/__pycache__ *.egg-info
