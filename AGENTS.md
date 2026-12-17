# Latticevine — Agent Guide

This file is the canonical guide for every coding agent working on Latticevine. `CLAUDE.md` and `.github/copilot-instructions.md` only point here. Read these before a structural change:

- Product specification, guarantees and data model: `docs/PRODUCT.md`
- Roadmap and issue map: `docs/ROADMAP.md`
- Stack decision: `docs/adr/0001-langgraph-workflow-beside-rust-verifier-with-sqlite-ledger.md` (and any later ADR under `docs/adr/`)
- Branch, commit and pull request conventions: `CONTRIBUTING.md`
- Security invariants and reporting: `SECURITY.md`

## 1. Architecture and Hard Boundaries

Latticevine has three parts, and each owns one store:

- **The workflow** (`latticevine`, Python, LangGraph) owns the graph, the driver and resume. Its store is the checkpoints in PostgreSQL, or SQLite for the first scripted demo.
- **The verifier** (`latticevine-verifier`, Rust) owns the evidence. Its store is the SQLite ledger and the attempt directories, all outside the checkout.
- **The bundled review stub and preview tool** (Python) own decisions and previews when Latticevine runs alone. Their store is the preview store. With Briarhedge, the gateway owns approval and previews instead.

Boundaries:

- **Only the verifier writes the ledger and the attempt directories.** Python code never opens the ledger's SQLite file. Every reader of the ledger runs on the same machine and operating system as the verifier; never bind-mount the ledger into a container.
- **Only LangGraph's checkpointer writes the checkpoint database.** The verifier and the preview tool never touch PostgreSQL.
- **Only the preview tool writes the preview store.**
- **The workflow talks to the verifier only through its versioned JSON command-line interface,** with the generated schemas. No Python bindings to Rust (PyO3), no shared files, no shared database.
- **Nothing writes to the agent's checkout, its Git index or its `.git` directory except the agent's own guarded edits.** This includes the verifier, the handoff, status and resume.
- **The five shared messages are `parcel-desk`'s.** Read and write them as pinned. Never change their shape in this repository; a needed change goes to the project that decides the message.
- **Ruled out by ADR-0001; each needs a new ADR:**
  - another workflow engine, or wrapping LangGraph's nodes in one;
  - any `durability` mode other than `"sync"`;
  - an async runtime in the verifier;
  - `sqlx`, `gix`, `git2` or `libgit2`;
  - a model deciding whether a step is verified;
  - a paid service, model API, licence or account needed for CI, the demo or the restart matrix;
  - any dependency on Sproutmill, Glass Canopy or Rootloom.

## 2. Non-Negotiable Invariants

Each invariant keeps a guarantee in `docs/PRODUCT.md` true; the guarantee's number is in brackets.

1. **Only the verifier says "verified".** [G1] Never mark a step verified from a checkpoint, a note, an exit code or an agent's message; ask the verifier. Checkpoints hold references (request IDs, attempt IDs, digests), never verdicts. Prevents a stale "tests green" from passing.
2. **A pass needs a complete report for unchanged inputs.** [G1] Recompute the whole verification key after every check and discard the result if anything changed. Refuse a missing or changed report, or one naming other cases than the check requires. Record zero executed cases as inconclusive. Prevents a pass on a changed workspace or an empty suite.
3. **Start and finish are separate durable events.** [G2]
   - Commit a check's start before it runs.
   - A start without a finish is inconclusive, never passed or failed. The per-checkout lock tells an interrupted check from a running one.
   - Never start a second check while the lock is held.

   Prevents guessing about an interrupted check, and two checks racing in one checkout.
4. **An unconfirmed dispatch stops for a human.** [G2] A `publish_preview` with no answer for its operation ID routes to review. Never retry it under a new operation ID while the original outcome is unknown. Prevents a second preview after a lost response.
5. **Every input a check depends on is in its key.** [G3]
   - The key covers the command and its version, the toolchain with the Git version, the lockfile, the pinned `parcel-desk` tag and commit with the files of the clone the checks run from, the verifier's configuration, the declared environment variables and the eligible workspace files.
   - Each ingredient keeps its own recorded digest, and a new input is added to the key in the same change.
   - Checks see only their declared environment variables.

   Prevents a result reused after an undeclared input changed.
6. **Eligible inputs are defined inside the checkout.** [G3]
   - Count tracked files and untracked files that no in-tree `.gitignore` excludes, less the configured exclusion list. Never use `--exclude-standard`, `.git/info/exclude` or a user's global excludes.
   - A check runs only on these files: the verifier exports them into the attempt directory as it digests them, and `{checkout}` names that copy. A file an in-tree `.gitignore` hides is not an input, and no check sees it.
   - A link counts by its target's text, so it is refused unless its target is relative and stays inside the checkout, both read as text from the link's directory and once resolved.
   - Scoped reuse works only through a declared dependency map and is off by default.

   Prevents a file hidden from the inventory, a check using a file outside its key, and two users getting different digests for the same files.
7. **The ledger is append-only.** [G3] Never `UPDATE` or `DELETE` an event, and never edit an attempt directory after it is finalised. Retention appends an event that marks an artefact unavailable. Prevents rewriting the history that explains why evidence went stale.
8. **Operation IDs are random UUIDs minted in their own node.** [G4] The host mints each operation ID in a node of its own and checkpoints it before any side effect. It is reused for retries and for the call after approval. It never comes from the model, is never derived from a thread, run or step, and is never minted in the node that performs the effect. Prevents duplicate previews, and collisions in Twinseed's joins.
9. **A preview needs a recorded approval for that exact patch.** [G4]
   - The writer refuses without an approval for the operation ID and patch digest, and once a rejection exists.
   - It asks the verifier again and requires the same patch digest and a current pass.
   - It stores the preview with its operation ID, patch copy and request digest in one transaction.
   - A resume value is notice that a decision exists, never the decision.

   Prevents an approval being applied to a patch that changed.
10. **Never touch the checkout's Git state.** [G5]
    - Every Git command runs on a private Git directory outside the checkout (`GIT_DIR`), with the checkout as its work tree (`GIT_WORK_TREE`).
    - In it, `GIT_INDEX_FILE` points at a private index rebuilt from the checkout's index entries alone, with no file metadata or flags that would let Git skip reading a file, and `GIT_OBJECT_DIRECTORY` at a private object directory that reads the checkout's objects as alternates. A private index alone is not enough: `git add --intent-to-add` writes the empty blob into `.git/objects`.
    - Nothing else in the checkout's `.git` reaches Git: no configuration, attributes, excludes, hooks or refs. No attributes apply at all: system and global attribute files are off, and in-tree ones are replaced by the empty tree's (`--attr-source`, Git 2.40 or later). System and global configuration and `core.fsmonitor` are off too. The verifier sets `core.ignorecase` itself, from whether the checkout's file system ignores case, as `git init` finds it. A base is therefore given as a commit ID.
    - Diffs use `--binary --full-index --no-renames --no-ext-diff --no-textconv`. Before any diff, every object the base commit reaches is checked against its ID, since Git does not re-hash the checkout's store when it reads it.
    - Status, the handoff and the evidence bundle write no ledger event.

    Prevents resume or inspection from changing the checkout, and the checkout's `.git` from changing the patch or naming a command for inspection to run. `git diff` rewrites the index even with `--no-optional-locks`.
11. **Repeated calls are harmless.** [G2, G5]
    - Apply an agent's edit only while the workspace digest equals the edit's expected starting digest, and route to review otherwise.
    - Every write from the workflow to the verifier or the preview store carries an ID checkpointed before the call, and a repeat returns the recorded result.

    Prevents a node re-executed after a crash from applying an edit twice or duplicating events.
12. **Graph changes keep paused threads resumable.** [G6]
    - Keep graph state as plain JSON values, and change it only by add-then-remove.
    - Never rename or remove a node, or reorder interrupts, where a thread could be paused.
    - Bump the graph version and its resumable set (`GRAPH_VERSION` and `RESUMABLE` in `workflow.py`) for any change older threads cannot continue, and add the new version's paused threads with `tests/paused/make.py`. CI resumes every kept thread; a renamed node fails that test, though LangGraph itself raises no error.
    - Resume only through the one public resume function.

    Prevents a thread resumed under code that cannot read it.

## 3. Stack Discipline

- **Generated files:**
  - The JSON Schemas of the verifier's messages, in `verifier/schemas`, are generated from its Rust types with schemars. Regenerate them with `make schemas` and commit them with the change; never edit them by hand.
  - `uv.lock` and `Cargo.lock` change only through `uv` and `cargo`.
- **Migrations:**
  - A schema change to the ledger or the preview store is a new numbered migration, committed with the code that needs it. A merged migration is never edited.
  - LangGraph's checkpoint tables are created by `.setup()` and never altered by hand.
- **Runtime hygiene:**
  - Every subprocess (Git, a check, the model command) has a timeout and runs in its own process group.
  - The ledger runs in WAL mode with `synchronous=FULL`, and `fullfsync` on macOS. The verifier is its only writer.
  - PostgreSQL connections use `autocommit=True` and `row_factory=dict_row`. The checkpointer's serializer allows only Latticevine's own types.
  - The workflow is synchronous; async code lives only inside the Briarhedge adapter.
  - Never swallow an error. An outcome that cannot be confirmed stops for a human.
  - Tests need no network or model. PostgreSQL runs as a local service, and MCP and model commands are doubles.
- **Verification before pushing:** run `make lint test` and fix everything it reports. CI runs the same targets on Linux and macOS, on Python 3.12 and 3.15.
  - `make setup` prepares the environment with `uv sync`, which also builds the verifier and rebuilds it whenever its Rust sources change. It clones the pinned `parcel-desk` tag into `.parcel-desk/`, refusing it unless the tag names the pinned commit, and caches what the nickname checks install so the tests run offline. It needs uv, rustup, Git 2.40 or later and network access; `rust-toolchain.toml` pins the toolchain.
  - `make lint`: `uv lock --check`, `ruff format --check`, `ruff check`, `mypy --strict`, `cargo fmt --check` and `cargo clippy --locked --all-targets -- -D warnings`.
  - `make test`: pytest in strict mode with a per-test timeout, in parallel (`pytest-xdist`, one worker per core), `parcel-desk`'s own schema test against the pinned copy, and `cargo test --locked`, which also fails when a committed schema differs from its regenerated one.
  - **The `parcel-desk` pin** is `TAG` and `COMMIT` in `src/latticevine/parcel_desk.py`, and nowhere else. Move both together, after reading `parcel-desk`'s `CHANGELOG.md`, and never to a branch or an untagged commit.
  - `make build`: `uv build` of both packages into `dist/`.
  - `make audit`: `pip-audit` on the locked Python dependencies, and `cargo deny check` on the Rust dependencies' advisories, licences and sources. It needs `cargo-deny` installed.
  - `make schemas` regenerates the verifier's JSON Schemas; `make format` applies ruff's and rustfmt's formatting.

## 4. Git, Branch and Pull Request Workflow

- Never push to `main`; every change lands through a pull request, as the `Protect main` ruleset enforces.
- All work toward `v1.0.0` sits in one milestone, with one epic per phase and the sub-issues under their epics.
- Each sub-issue owns one branch, named `<type>/<issue-number>-<short-kebab-summary>`. No branch carries work for two issues.
- Each pull request addresses exactly one sub-issue. The pull request that completes it uses `Closes #<number>`; when a sub-issue needs a second pull request, the earlier one uses `Refs #<number>`.
- A branch without an issue number is only for a small maintenance or documentation change that has no sub-issue, and its pull request closes no issue.
- Branch names are lowercase and use a prefix from `CONTRIBUTING.md`. Pull request titles follow Conventional Commits, with a type from `CONTRIBUTING.md` and an area name as the scope. The `PR Conventions` check enforces both.
- Never commit secrets or a real environment file. The secret scan and push protection catch mistakes; they do not replace care.
