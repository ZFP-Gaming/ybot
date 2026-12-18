PYTHON_VERSION ?= 3.11
RUN = uv run --no-project --python "$(PYTHON_VERSION)" --with-requirements requirements.txt

.PHONY: run test check-uv

run: check-uv
	$(RUN) python server.py

test: check-uv
	$(RUN) --with pytest --with mongomock python -m pytest -q test_admin.py

check-uv:
	@command -v uv >/dev/null 2>&1 || { echo "Falta uv. En macOS con Homebrew, ejecuta brew install uv"; exit 1; }
