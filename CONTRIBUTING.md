# Contributing & DevOps Conventions

Welcome to `Latticevine`! This document establishes the repository workflow, branch naming, commit conventions, and branch protection standards used to take `Latticevine` cleanly to `v1.0.0` and beyond.

---

## 1. Branch Protection (`main`)

Where GitHub offers rulesets to this repository, the `main` branch is protected by an active GitHub Repository Ruleset (**Protect main**) and these settings; `SECURITY.md` lists any protection GitHub does not offer it:

- **Pull Requests required:** Direct pushes to `main` are blocked; every change lands via a PR.
- **Linear history enforced:** Merge commits are disabled; **Squash & Merge** is the default (using the PR title as the commit subject), with Rebase & Merge available when multi-commit history is intentional.
- **Force pushes & deletions blocked:** `main` cannot be force-pushed or deleted.
- **Required status checks:** `PR Conventions` and `Secret scan`, and CI's `Check (<os>, Python <version>)` for `ubuntu-latest` and `macos-latest` on Python 3.12 and 3.15, `Build` and `Audit`. A renamed CI job blocks every merge until the ruleset is changed with it. CodeQL analyses Actions, Python and Rust on every pull request and reports to the Security tab; it is not a required check, so an outage of the analysis cannot block a merge.
- **Conversation resolution:** All PR review threads must be resolved prior to merge.
- **Auto-delete head branches:** Merged PR branches are deleted automatically on GitHub.

---

## 2. Development Setup

You need [uv](https://docs.astral.sh/uv/), [rustup](https://rustup.rs/) and Git 2.40 or later, whose `--attr-source` the verifier uses; `rust-toolchain.toml` pins the Rust toolchain, and uv provides Python. The repository is one uv workspace: the Python package `latticevine` at the root, and the Rust verifier `latticevine-verifier` in `verifier/`, built into a wheel with maturin.

| Command | What it does |
| :--- | :--- |
| `make setup` | `uv sync`: creates `.venv` and builds the verifier into it, rebuilding it whenever its Rust sources change. Clones the pinned `parcel-desk` tag into `.parcel-desk/` and refuses it unless the tag names the pinned commit. Caches what the nickname checks install, so the tests run offline. |
| `make lint` | `uv lock --check`, `ruff format --check`, `ruff check`, `mypy --strict`, `cargo fmt --check` and `cargo clippy --locked --all-targets -- -D warnings`. |
| `make test` | pytest in strict mode with a per-test timeout, in parallel with one worker per core (pytest-xdist), `parcel-desk`'s own schema test (`python -m pytest .parcel-desk/contract/tests`), and `cargo test --locked`, which also fails when a committed schema differs from its regenerated one. |
| `make build` | `uv build` of both packages into `dist/`. |
| `make audit` | `pip-audit` on the locked Python dependencies and `cargo deny check` on the Rust ones; needs `cargo-deny` installed. |
| `make schemas` | Regenerates the verifier's JSON Schemas in `verifier/schemas` from its Rust types. Commit them with the change; never edit them by hand. |
| `make format` | Applies ruff's and rustfmt's formatting. |

`uv run latticevine --version` prints both packages' versions, and refuses to run with a verifier of another version. Copy `.env.example` to `.env` for the settings; never commit `.env`.

`uv run latticevine checkout <destination> --parcel-desk .parcel-desk` makes an agent's checkout: `parcel-desk`'s `app/` at the pinned commit, as a new Git repository whose one commit is the base. It prints the base commit's ID, which is the same for every checkout of the pin. `latticevine clone-parcel-desk <directory>` makes or checks a clone for `LATTICEVINE_PARCEL_DESK_DIR`.

`uv run latticevine run <checkout> --base <base> --workdir <directory> --parcel-desk .parcel-desk` drives the nickname plan through the workflow, with the scripted planner, until every step is verified or one needs review. `latticevine resume` with the same checkout, base and directory prints the handoff and resumes the thread from a fresh process. Once every step is verified, the run proposes the patch and waits for review: it prints the operation ID and patch digest, `latticevine review <operation ID> --patch-digest <digest> --approve|--reject --reviewer <name> --workdir <directory>` records a decision with the bundled review stub, and `latticevine resume` reads it. On an approval it publishes the preview once, by Briarhedge's dispatch rule; `latticevine previews --workdir <directory>` prints the listing, and `--operation <ID>` the stored patch copy a preview renders. `--edits FILE` gives the scripted planner other edits in the same TOML form, such as the repairs, named `"<step>#<n>"`, that a failed check goes back to at most twice. [docs/interruption-points.md](docs/interruption-points.md) shows how to stop a run at a chosen commit with `LATTICEVINE_CRASH`, and [docs/demos.md](docs/demos.md) how to run the brief's demonstrations, such as `latticevine demo lost-response`.

**Paused threads:** `tests/paused/graph-<version>.sqlite` holds threads that a graph version paused before each of its nodes, and `make test` resumes every one under the current graph through `workflow.resume`. A version outside `workflow.RESUMABLE` must be refused instead, naming the version. When a change bumps `GRAPH_VERSION`, run `uv run python tests/paused/make.py` from the release that introduces it, and keep every earlier database: a version's paused threads are never rewritten.

The checkpoint tests against PostgreSQL skip unless `LATTICEVINE_TEST_CHECKPOINT_URL` names a PostgreSQL 18 database, such as the one `docker compose --profile postgres up` starts (the README says how). CI sets it on its Linux jobs, where GitHub runs PostgreSQL as a service container.

**Moving the `parcel-desk` pin:** the tag and its commit are `TAG` and `COMMIT` in `src/latticevine/parcel_desk.py`, and nowhere else. Read `parcel-desk`'s `CHANGELOG.md`, change both together, and delete `.parcel-desk/` before `make setup` clones the new tag. Never pin a branch or an untagged commit.

---

## 3. Branch Naming Convention

All feature and maintenance branches must follow:

```text
<type>/<issue-number>-<short-kebab-summary>
```

For small maintenance or documentation changes that have no sub-issue, and only for those, `<issue-number>-` is omitted:

```text
<type>/<short-kebab-summary>
```

A pull request from such a branch closes no issue.

### Allowed Prefixes (`<type>`)

| Prefix | Purpose |
| :--- | :--- |
| `feat/` | New user-facing feature or capability |
| `fix/` | Bug fix |
| `docs/` | Documentation-only changes |
| `chore/` | Tooling, dependencies, repo hygiene |
| `refactor/` | Code restructuring without behavior change |
| `test/` | Adding or improving tests / fixtures |
| `ci/` | GitHub Actions and automation workflows |
| `perf/` | Performance and throughput improvements |
| `security/` | Security fixes and hardening |
| `release/` | Release preparation branches |

> Automated dependency bots (`dependabot/*`, `renovate/*`) are automatically exempted by CI.

**Examples:**

- `chore/2-scaffold-repository-and-ci`: the scaffold sub-issue "Scaffold the repository, dev environment and CI"
- `feat/6-append-only-evidence-ledger`: the sub-issue "Record evidence in an append-only ledger"
- `feat/16-write-bundled-preview-once`: the sub-issue "Write the bundled preview once per approved operation"
- `fix/42-refuse-report-with-extra-cases`: a bug fix with its own issue, opened after the roadmap
- `docs/clarify-checkout-preparation`: a documentation change with no sub-issue; its pull request closes no issue
- `release/40-release-v1.0.0`: the release sub-issue "Release v1.0.0"

---

## 4. Commit Messages & PR Titles (Conventional Commits)

PR titles and squash commit messages must follow [Conventional Commits](https://www.conventionalcommits.org/):

```text
<type>(<optional-scope>): <concise imperative summary>
```

Allowed types: `feat`, `fix`, `docs`, `chore`, `refactor`, `test`, `ci`, `perf`, `security`, `build`, `revert`.
Use `!` before `:` (e.g., `feat(api)!: ...`) for breaking changes.

> **Enforced automatically:** The `PR Conventions` GitHub Actions workflow validates both the branch name and PR title on every pull request.

**Examples:**

- `feat(verifier): record evidence in an append-only ledger`
- `fix(approval): refuse a preview once the operation is rejected`
- `docs: add the product specification and the roadmap to v1.0.0`
- `ci: run the restart matrix's full cross-product nightly`
- `feat(workflow)!: stop resuming threads paused by graph version 1`

---

## 5. Issue & Milestone Workflow

All pre-GA work is tracked under the single **`v1.0.0`** GitHub Milestone:

- **`[v0.N.0]` Parent Issues (`epic`):** Track each vertical release phase and its exit criteria.
- **Sub-Issues:** Linked natively under their parent phase issue.
- **Linking PRs:** The pull request that completes a sub-issue uses `Closes #<number>` in its description, so merging it closes the sub-issue and updates its parent's progress; when a sub-issue needs a second pull request, the earlier one uses `Refs #<number>`.

Each sub-issue is sized for one or two focused pull requests. Each sub-issue owns one branch, named `<type>/<issue-number>-<short-kebab-summary>`. No branch carries work for two issues. Each pull request addresses exactly one sub-issue. The pull request that completes it uses `Closes #<number>`; when a sub-issue needs a second pull request, the earlier one uses `Refs #<number>`.

---

## 6. Pull Request Checklist

Before requesting review or merging a PR, verify:

1. Branch name and PR title pass the `PR Conventions` check.
2. PR links its one sub-issue with `Closes #N`, or `Refs #N` if a later PR will complete it.
3. Tests cover both happy paths and failure/edge cases, and `make lint test` passes.

4. **Latticevine invariants** (when the change touches the workflow, the verifier, the preview tool or an adapter):
   - Nothing but the verifier marks a step verified, and checkpoints hold references, never verdicts (`AGENTS.md` invariant 1).
   - The whole verification key is recomputed after a check; a missing, changed or mismatched report, or zero executed cases, is never a pass (invariant 2).
   - A check's start is committed before it runs, a start without a finish reads as inconclusive, and no second check starts while the lock is held (invariant 3).
   - A dispatch with no answer for its operation ID routes to review and is never retried under a new operation ID (invariant 4).
   - Any new input a check depends on is added to the verification key with its own digest, and checks see only declared environment variables (invariant 5).
   - Eligible inputs come only from tracked files and in-tree `.gitignore` files, less the configured exclusions; scoped reuse stays opt-in (invariant 6).
   - No ledger event is updated or deleted, and no finalised attempt directory is edited (invariant 7).
   - Operation IDs are random UUIDs minted in a node of their own before any side effect, and never come from the model (invariant 8).
   - A preview is written only under a recorded approval for the same patch digest, after a fresh pass from the verifier, in one transaction with its operation ID (invariant 9).
   - Every Git call uses the private index and pinned configuration, and read-only commands write no ledger event (invariant 10).
   - Edits are applied only on their expected starting digest, and every cross-store write carries an ID checkpointed before the call (invariant 11).
   - Graph state stays plain JSON, changes by add-then-remove, and any incompatible change bumps the graph version and its resumable set (invariant 12).

---

## 7. Versioning & Releases

`Latticevine` follows [Semantic Versioning 2.0.0](https://semver.org/):

- `v0.1.0` – `v0.N.0`: Vertical pre-GA phases leading to feature completion, as planned in `docs/ROADMAP.md`.
- `v1.0.0-rc.1`: Feature-complete release candidate for final testing and sign-off.
- `v1.0.0`: General Availability release with the backwards-compatibility guarantees below.

From `v1.0.0`, within each major version:

- **The verifier's messages:** every message keeps its version marker's shape. No field is removed, renamed or retyped, and no field becomes required; an incompatible message takes a new marker.
- **The command lines:** the commands, flags and exit codes of `latticevine` and `latticevine-verifier` keep their meaning, including the status command Briarhedge's gateway calls and the driver Twinseed's adapter calls.
- **Plans and configuration:** the plan format, the named command registry and the settings in the installation guide keep their names and meaning.
- **The ledger:** every release reads ledgers written by any earlier release of the same major version, and never rewrites their history.
- **Paused threads:** every release resumes threads paused by any earlier release of the same major version.
- **Shared messages:** Latticevine reads and writes the `parcel-desk` messages under the major versions it pins; moving to a new message major version is a breaking change.

A change that breaks any of these waits for the next major version and is marked with `!` in its pull request title.
