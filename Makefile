# Latticevine is one uv workspace: the Python package latticevine at the root
# and the Rust verifier in verifier/, built into a wheel with maturin.

# bash for pipefail in `audit`; set there, not in .SHELLFLAGS, which the
# GNU make 3.81 that macOS ships ignores.
SHELL := bash

# The pinned parcel-desk release, for the tests and the agent's checkout.
PARCEL_DESK := .parcel-desk

.PHONY: setup lint format test build audit schemas

# uv sync also builds the verifier, and rebuilds it whenever its Rust sources
# change. The nickname checks install the application and pytest (the version
# run_check.py pins) into fresh environments; cache both, so tests run offline.
setup:
	uv sync --locked
	uv run --locked latticevine clone-parcel-desk $(PARCEL_DESK)
	uv run --no-project --with ./$(PARCEL_DESK)/app --with pytest==9.2.0 python -c ""

lint:
	uv lock --check
	uv run --locked ruff format --check
	uv run --locked ruff check
	uv run --locked mypy
	cargo fmt --check
	cargo clippy --locked --all-targets -- -D warnings

format:
	uv run --locked ruff format
	uv run --locked ruff check --fix
	cargo fmt

# cargo test also fails if a committed schema differs from its regenerated one.
# parcel-desk's own schema test runs against the pinned copy.
# The tests run in parallel, one worker per core: most of their time is spent
# waiting on the verifier, Git and the nickname checks.
test:
	uv run --locked pytest -n auto
	uv run --locked python -m pytest $(PARCEL_DESK)/contract/tests
	cargo test --locked

build:
	uv build --all-packages

# pipefail, so a stale lock that stops `uv export` cannot pass as a clean audit.
audit:
	set -o pipefail; uv export --locked --all-groups --no-emit-workspace | uv run --locked pip-audit --require-hashes --disable-pip --progress-spinner off -r /dev/stdin
	cargo deny --locked check

# Regenerates the JSON Schemas in verifier/schemas from the verifier's types.
schemas:
	LATTICEVINE_WRITE_SCHEMAS=1 cargo test --locked committed_schemas
