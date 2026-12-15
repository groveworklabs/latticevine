# Latticevine is one uv workspace: the Python package latticevine at the root
# and the Rust verifier in verifier/, built into a wheel with maturin.

# bash for pipefail in `audit`; set there, not in .SHELLFLAGS, which the
# GNU make 3.81 that macOS ships ignores.
SHELL := bash

.PHONY: setup lint format test build audit schemas

# Also builds the verifier, and rebuilds it whenever its Rust sources change.
setup:
	uv sync --locked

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
test:
	uv run --locked pytest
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
