# ADR-0001: A LangGraph workflow on PostgreSQL beside a Rust verifier with a SQLite evidence ledger

- **Status:** Accepted
- **Date:** 2026-12-15
- **Decision makers:** `edward-sf` (owner)

## Context

Latticevine resumes a coding agent's feature after its session ends, without the session's chat history. It has two jobs that it cannot get wrong (see `docs/PRODUCT.md`):

- surviving the death of its process without repeating a side effect;
- reusing a check's result only while every input of that check is unchanged.

This decision records the stack for both.

### What the brief proposed

The brief's stack table:

| Layer | Proposal |
| :--- | :--- |
| Workflow | "Python, LangGraph StateGraph and typed tool inputs" |
| Checkpoints | "LangGraph PostgresSaver with a persistent thread ID and sync durability" |
| CLI | "Rust, clap and serde" |
| Evidence | "SQLite via rusqlite with an append-only event table" |
| Source inventory | "Git porcelain v2 and content digests" |
| Planning | "petgraph and a deterministic topological order" |
| Verification | "A named command registry and a JUnit XML reader" |
| Testing | "proptest and a subprocess interruption harness" |

It also says:

- "The Python host invokes the Rust verifier over a versioned JSON CLI."
- "Begin with a local LangGraph checkpointer for the scripted demo. Use the PostgreSQL checkpointer for the release workflow."
- "Accept a typed tool request with the step, expected starting digest and operation ID."
- The graph runs "with `durability="sync"`, because that node's checkpoint must be durable before any side effect".

### Constraints

**Fixed by the owner:**

- **The showcased stack:** Python with LangGraph for the workflow, PostgreSQL for the checkpointer, Rust for the verifier, and a versioned JSON command-line interface between them. A local LangGraph checkpointer is allowed for the first scripted demo.
- **How the graph pauses:** it runs with `durability="sync"`. The proposal is persisted in its own node before `interrupt()`, and the interrupted node writes nothing. It resumes with `Command(resume=...)` on the original thread ID.
- **The verifier owns the evidence.**
  - Its key is whole-workspace by default and includes the plan, toolchain fingerprint, lockfile, fixture version, command version, verifier configuration and declared environment variables.
  - Digests are compared before and after each check, and each attempt gets a new directory.
  - Zero required cases executed means inconclusive, and a missing completion event means interrupted.
  - The ledger and reports live outside the checkout.
- **A read-only status command** answers Briarhedge's checker schema from the ledger and never starts a check.
- **Latticevine owns the trio's one agent loop.** Twinseed drives it through an adapter and compares two settings of the failed-check response. Latticevine provides the local model adapter.
- **After approval, the workflow's driver resumes the thread** and the graph repeats `publish_preview` under the same operation ID. The gateway never resumes the workflow.
- **Latticevine pins a tag of `parcel-desk`.** It uses the pinned application and nickname fixture, and decides none of the five shared messages. An agent's checkout is an export of `app/` at the tag. The fixture's checks run from outside that checkout. Reports are JUnit XML in pytest's `xunit2` family.
- **The restart matrix runs on the bundled tool and review stub;** Twinseed's six cases cover the gateway path.
- **Zero cost:** PostgreSQL in local Compose, the ledger on local disk, no paid service.
- **Everything else in the brief and the build guide's contract table.**
- **The license is MIT.** The playback assumed Linux and macOS only, and the owner confirmed it.

**Settled by `parcel-desk`, which Latticevine pins:**

- Each named check writes one JUnit report holding exactly one test case.
- `checker_response/v1` is recorded and merged ([groveworklabs/parcel-desk#37](https://github.com/groveworklabs/parcel-desk/pull/37)), with no tag yet.
- Twinseed's three messages, including `attempt_record/v1`, are approved and being recorded under `parcel-desk` issue #10.

**Open, settled here:**

- the verifier's crates and tools;
- the evidence store;
- how the Python side is packaged and distributed.

Week estimates are settled in the roadmap.

### Peers reviewed

Each peer solves one half of the core requirement in production. The last two are coding-agent harnesses that face both. Every source was opened on 15 December 2026.

| Peer | Link | Stack | What it tells us |
| :--- | :--- | :--- | :--- |
| Temporal | [Activity definition](https://docs.temporal.io/activity-definition.md) | Go server on Cassandra, MySQL or PostgreSQL; workers you host; Python SDK on a Rust core | Side effects are at-least-once, and the lost-response crash is retried. Idempotency is "enforced by the service you are calling", keyed by run and activity ID. Approval waits for a Signal, which the workflow deduplicates with its own key, or an Update, which the server deduplicates by ID ([Handling messages](https://docs.temporal.io/handling-messages.md)). Code changes against paused workflows need patch markers; its worst published incidents are redeploy nondeterminism ([sdk-python#1109](https://github.com/temporalio/sdk-python/issues/1109)). |
| DBOS Transact (Python) | [Architecture](https://docs.dbos.dev/architecture.md) | Python library on PostgreSQL, no orchestration server | The same shape as a LangGraph graph on PostgreSQL. Steps are "tried _at least once_" ([workflow tutorial](https://docs.dbos.dev/python/tutorials/workflow-tutorial.md)). A transaction is exactly-once because its record commits "atomically in the same database transaction" ([transaction tutorial](https://docs.dbos.dev/python/tutorials/transaction-tutorial.md)). Human input is persisted and its consumption tied to a step. Recovery refuses workflows from another application version. |
| Bazel | [Remote caching](https://raw.githubusercontent.com/bazelbuild/bazel/master/docs/remote/caching.mdx) | Java; action cache plus content-addressed store, on disk or remote | Results are keyed by the command and input digests, and only declared environment variables count. `external` opts out of reuse. Staleness is reported "without running anything". Its long-running bugs are inputs changed mid-run ([bazel#3360](https://github.com/bazelbuild/bazel/issues/3360)) and undeclared toolchains ([bazel#4558](https://github.com/bazelbuild/bazel/issues/4558)). |
| Turborepo | [Caching](https://raw.githubusercontent.com/vercel/turborepo/main/apps/docs/content/docs/crafting-your-repository/caching.mdx) | Rust; file cache keyed by xxHash64; git command line plus `gix-index`; serde, schemars, petgraph, proptest | The workspace is inventoried through the git command line, and files are hashed in process. Scoped inputs are opt-in. Environment is hashed once at the start, with no check after. Undeclared environment variables give silent wrong hits ([turborepo#14059](https://github.com/vercel/turborepo/issues/14059)), and a background `git diff` left the index locked ([turborepo#14463](https://github.com/vercel/turborepo/issues/14463)). |
| OpenHands Agent SDK | [Persistence](https://docs.openhands.dev/sdk/guides/convo-persistence.md) | Python; one JSON file per event plus a base state file; Docker workspaces opt-in | After a restart, an interrupted tool call becomes an error rather than being rerun, but there is no operation ID, and a second crash during recovery can rerun a finished command ([#7221](https://github.com/OpenHands/software-agent-sdk/issues/7221)). Approval bugs come from implicit approval ([#5092](https://github.com/OpenHands/software-agent-sdk/issues/5092)) and fail-open settings ([#6370](https://github.com/OpenHands/software-agent-sdk/issues/6370)). Users ask for a durable record tying test runs to the workspace ([OpenHands#18745](https://github.com/OpenHands/OpenHands/issues/18745)). |
| OpenAI Codex CLI | [Rollout recorder](https://raw.githubusercontent.com/openai/codex/main/codex-rs/rollout/src/recorder.rs) | Rust (clap, serde, schemars, sqlx with bundled SQLite); JSONL rollouts mirrored to SQLite; shipped also as a PyPI binary wheel | An unanswered call after recovery is "aborted", with no operation ID. A resumed agent reissued a one-time action, and its reporter asks for "unknown, not failed" ([codex#65430](https://github.com/openai/codex/issues/65430)). It precedes us in putting a Rust binary in a Python wheel. |

The fixed technology was checked against its own documentation:

- LangGraph's ["Fault tolerance"](https://docs.langchain.com/oss/python/langgraph/fault-tolerance.md) says node retries are "**at-least-once**", that an idempotency key "must already be durable **before** the side effect runs", and that missing local state is "unknown, not ... proof the effect did not happen".
- Its ["Checkpointers"](https://docs.langchain.com/oss/python/langgraph/checkpointers.md) says `"async"` durability, the default, may lose a checkpoint in a crash. A thread that crashes before its first durable checkpoint is "indistinguishable from a thread that was never invoked".
- Its ["Interrupts"](https://docs.langchain.com/oss/python/langgraph/interrupts.md) says that on resume "the runtime restarts the entire node from the beginning".
- Its ["Backward compatibility"](https://docs.langchain.com/oss/python/langgraph/backward-compatibility.md) lists renaming a node where threads are paused, reordering interrupts and "Tightening a State field" as unsafe.

### Problems found in the brief's proposal

1. **"Accept a typed tool request with the step, expected starting digest and operation ID" lets the model supply the retry key.** LangGraph's fault-tolerance page: "Do not generate it inside the same node and rely on the return value ... persist a generated key in its own node before the side effect." Temporal's key comes from the run and activity IDs, and DBOS's from the workflow ID, never from the code doing the effect. Twinseed also needs operation IDs that are unique across all runs, because it joins records on them. The host must mint the operation ID in its own node.
2. **Reading the workspace through Git writes to it.**
   - "By default, `git status` will automatically refresh the index ... and writing out the result" ([git-status](https://raw.githubusercontent.com/git/git/master/Documentation/git-status.adoc)).
   - `git diff` does the same through `refresh_index_quietly()`, and `--no-optional-locks` does not stop it, because only `git status` consults that setting ([builtin/diff.c](https://raw.githubusercontent.com/git/git/master/builtin/diff.c), [builtin/commit.c](https://raw.githubusercontent.com/git/git/master/builtin/commit.c)).
   - Turborepo met this in [turborepo#14463](https://github.com/vercel/turborepo/issues/14463).
   - Both the patch and resume must leave the checkout unchanged, so Git must work on a private copy of the index.
3. **"Not ignored by Git" depends on files outside the checkout.** `git ls-files --exclude-standard` also reads `.git/info/exclude` and the user's global excludes file. An agent could hide a file from the inventory there, and two users could get different digests for the same files. The research flagged exactly this class of bug (turborepo#12554, #1308; bazel#4558). The eligible inputs need a definition that depends only on the checkout and the verifier's configuration.
4. **A digest over report bytes is not stable.** Briarhedge asks the checker again before dispatch and requires the same digests. The recorded schema says the evidence digest "Covers the checked inputs, the command version and each case's outcome". JUnit reports carry times, and attempt IDs differ per run, so the evidence digest must be built from the key and the case outcomes only.
5. **Nothing stops a paused thread from resuming under incompatible code.** Temporal and DBOS both detect it (patch markers, application versions). LangGraph documents what is unsafe and recommends recording a "*behavioral version* on the state at thread start". The brief freezes graph state at `v1.0.0-rc.1`, but paused threads exist long before that.
6. **The evidence store names no durability setting, for the right reason.** SQLite says "Transactions are durable across application crashes regardless of the synchronous setting", while WAL with `synchronous=NORMAL` "might roll back following a power loss or system crash" ([PRAGMA](https://www.sqlite.org/pragma.html)). The setting matters for operating-system crashes and power loss, not for the restart matrix's process crashes.
7. **The checker's fifth verdict is named differently.** The brief and the confirmed playback say `unknown`. The recorded `checker_response/v1` uses `inconclusive`. Latticevine uses the recorded name and points to that schema instead of restating it.

No problem was found with the rest of the stack:

- **LangGraph with PostgreSQL** has DBOS's shape.
- **rusqlite and an append-only event table:** Temporal and Codex also keep an event log in a database.
- **Git porcelain and content digests:** Turborepo uses the git command line and hashes files itself.
- **clap and serde:** Codex.
- **petgraph and proptest:** Turborepo.
- **A named command registry with a JUnit reader** follows Bazel's model of declared tests reporting in JUnit XML.

## Decision

The stack by component. A number in brackets is a guarantee in `docs/PRODUCT.md`.

**Runtimes**

- **Python 3.12 or later for the workflow, tested on 3.12 and 3.15.** LangGraph 1.3 needs 3.11 or later, and `parcel-desk` needs 3.12. Python 3.12 has security support until 2028-10 ([Python versions](https://devguide.python.org/versions/)). The compiled dependencies checked (`psycopg-binary`, `ormsgpack`, `pydantic-core`) publish wheels for both.
- **Rust stable, pinned in `rust-toolchain.toml`, edition 2024, for the verifier,** as Codex pins its toolchain. The verifier is synchronous, with one process per command and no async runtime.
- **One concurrency model per language.** The workflow runs synchronously. The MCP client is the only async code, confined to the gateway adapter behind a synchronous call. Twinseed, whose own code is async, drives Latticevine through its command line, so no event loops nest.

**The workflow** (fixed: LangGraph)

- **A LangGraph `StateGraph`** (`langgraph` 1.3).
  - Its state is a `TypedDict` of plain JSON values, which keeps checkpoints readable across versions.
  - Pydantic models, already a LangGraph dependency through `langchain-core`, type the tool inputs and the resume value, at node boundaries only.
  - Every run uses `durability="sync"` (owner's decision).
- **Operation IDs:**
  - The host mints each one as a random UUID, in a node of its own, so it is checkpointed before any side effect [4].
  - A random UUID depends on no thread, run or step, so it is unique across every run, as Twinseed requires.
  - The ID is reused for retries and for the call after approval.
  - The agent's typed request names the step and the expected starting digest, never the operation ID.
- **Edits are guarded.** The execute node applies an agent's edit only when the workspace digest still equals the request's expected starting digest. If a crash re-runs the node, a half-applied edit is caught and routed to review, never applied twice [2, 5].
- **Proposals and resume:**
  - The proposal is persisted in its own node before `interrupt()`, and the interrupted node writes nothing.
  - Its `response_schema` is a Pydantic model, so a malformed resume value is refused.
  - The resume value is treated as notice that a decision exists. The graph then repeats `publish_preview`, and the outcome comes from the preview tool or the gateway [4].
  - A dispatch that gets no answer for its operation ID routes to review [2].
- **Graph versions** [6]:
  - Every run stamps the graph version into the checkpoint's metadata, and the thread's starting version is kept in its state, as LangGraph recommends.
  - The graph module declares the versions it can resume from.
  - One public resume function, used by the command line, scripts and the Twinseed adapter, refuses any other version and names the version that wrote the thread.
  - CI keeps a database of threads paused at every interrupt under the previous release, and resumes each one.
  - Graph changes follow LangGraph's add-then-remove rule.
- **Checkpoint deserialisation is restricted in code.** The checkpointer is given a serializer that allows only Latticevine's own types, rather than relying on `LANGGRAPH_STRICT_MSGPACK` in the user's environment.

**Checkpoints** (fixed: PostgreSQL)

- **LangGraph's `PostgresSaver`** (`langgraph-checkpoint-postgres` 3.3, Psycopg 3 with its binary wheel) on PostgreSQL 18.
  - It is set up once with `.setup()`, and connections use `autocommit=True` and `row_factory=dict_row`, as its documentation requires.
  - The Compose profile mounts its named volume at `/var/lib/postgresql`, where the PostgreSQL 18 image now keeps its data. The old `/var/lib/postgresql/data` mount would not persist ([postgres image](https://raw.githubusercontent.com/docker-library/docs/master/postgres/content.md)).
  - Any container engine runs it: Colima or Podman cost nothing, whereas Docker Desktop "requires a paid subscription for: Professional use in larger organizations" ([Docker Desktop license](https://docs.docker.com/subscription-billing/desktop-license/)). Any PostgreSQL 18 connection URL is accepted.
- **The first scripted demo uses `SqliteSaver`** (`langgraph-checkpoint-sqlite`), so the first version needs no container. The release workflow and the restart matrix use PostgreSQL.
- **Checkpoints hold references, never verdicts** [1].
- **The driver accepts the plan in the ledger before the first `invoke`,** keyed by thread ID. This is the record of admission outside the checkpointer that LangGraph suggests.

**The verifier** (fixed: Rust; crates and store settled here)

- **One binary, `latticevine-verifier`, with a versioned JSON interface.** Each message carries a marker of the form `<message>/v<major>`, `parcel-desk`'s proposed convention. Its commands fall into two groups:
  - **Write commands:** accept a plan, start a step, save progress, run a check, record a review request, record a resume, and prune. Each takes a request ID that the workflow checkpointed before the call. A repeated request returns the recorded result and writes nothing, and a repeated run of a finished check returns that attempt.
  - **Read-only commands:**
    - status, which answers in Latticevine's own message or in `checker_response/v1`;
    - the handoff;
    - the evidence bundle.
- **Crates:**
  - `clap` 4 for the command line (Codex) and `serde`/`serde_json` for messages (Codex, Turborepo).
  - `schemars` 1 to generate each message's JSON Schema from its Rust type, so the Python side and the tests validate against generated, committed schemas (both Rust peers use schemars).
  - `petgraph` for the plan's topological order, whose `toposort` rejects cycles (Turborepo).
  - `quick-xml` with its `serialize` feature for the one JUnit shape `parcel-desk` pins.
  - `sha2` for every digest, written `sha256:<hex>` by the contract.
  - The standard library's file locks for the per-checkout lock.
- **The ledger is SQLite through `rusqlite` with the `bundled` feature** (SQLite 3.55.0 in `rusqlite` 0.44), so every platform runs the same SQLite, a drift `parcel-desk` already met.
  - It uses WAL mode with `synchronous=FULL`, and `fullfsync` on macOS, so a committed event also survives an operating-system crash or power loss. A process crash alone is survived at any setting.
  - Events go into one append-only table, and triggers refuse `UPDATE` and `DELETE`. Retention appends an event marking an artefact unavailable; it never deletes history [3].
  - The verifier is the only writer. Read-only commands write no event [5].
  - Readers and writers run on the same machine and operating system, which WAL requires. A gateway in a container reaches the status command on the host; it never opens a bind-mounted ledger.
- **Artefacts live in a new directory per attempt,** outside the checkout: the JUnit report, the log, the per-file manifest, the export of the eligible files the check ran on, and their digests. This is Bazel's split between an action cache (the ledger) and a content store (the attempt directories). A missing or changed artefact is refused [1].
- **One check runs at a time per checkout.**
  - Each write command holds an exclusive lock on a file beside the ledger. A check's process group inherits it, so the lock is held until the last process of the check exits.
  - A check that started, never finished and holds no lock was interrupted. One that still holds the lock is running.
  - Status answers `inconclusive` for both. The workflow does not start a second check while the lock is held [2].
- **The workspace inventory uses the git command line,** as Turborepo does, never touching the checkout's index or configuration [5]:
  - Every call runs with `GIT_INDEX_FILE` pointing at a private copy of the index outside the checkout.
  - System and global configuration are switched off with `GIT_CONFIG_NOSYSTEM=1` and an empty global file, and `core.fsmonitor` is turned off.
  - Diffs pass `--no-ext-diff --no-textconv`. User settings therefore cannot change the patch's bytes when Briarhedge runs the command as another user.
  - Eligible inputs are:
    - every tracked file;
    - every untracked file that no `.gitignore` inside the checkout excludes (`--exclude-per-directory=.gitignore`, never `--exclude-standard`);
    - less a fixed exclusion list in the verifier's configuration, which is part of the key [3].
  - Each file's bytes are hashed with SHA-256 by the verifier itself.
  - The patch adds untracked files to the private index as intent-to-add, then runs `git diff --binary --full-index --no-renames` against the base commit, so binary changes have distinct digests.
  - `git --version` is part of the toolchain fingerprint.
  - A test asserts that `.git/` is byte-identical after every read-only command and after resume.
  - No `gix` or `git2`.
- **Checks run from the named registry in the verifier's configuration** [1, 3].
  - Each check runs on a copy of exactly the eligible files, which the verifier writes into the attempt directory as it digests them; `{checkout}` names that copy. A file that the checkout's own `.gitignore` or the exclusion list leaves out therefore never reaches a check (amended, see below).
  - Each check is a subprocess with only the declared environment variables, plus `PYTHONDONTWRITEBYTECODE=1` and pytest's `-p no:cacheprovider`, so a check leaves no byproducts in the checkout. Bazel's `--action_env` and Turborepo's strict mode both learned that undeclared variables poison results.
  - The whole verification key is recomputed after the run; any change discards the result.
  - The report must hold exactly the cases the check requires; zero executed is inconclusive.
  - A test asserts that a passing check leaves the workspace digest unchanged.
- **Staleness is explained, not just detected** [3]. Each ingredient of the key has its own recorded digest, and each attempt keeps its per-file manifest, so status names the ingredient and the files that changed. Bazel's execution log and Turborepo's run summaries do the same.
- **The status command answers `checker_response/v1` as recorded in `parcel-desk`.**
  - `pass` only when every plan step holds a complete passing report for the current inputs.
  - Otherwise the most serious verdict across the steps: `fail`, then `inconclusive`, then `stale`, then `missing`.
  - The evidence digest is the SHA-256 of the steps' verification keys and their sorted case IDs and outcomes, never times, attempt IDs, logs or report bytes, so a rerun on unchanged files gives the same value.
  - The test summary stays within the schema's 4,096 characters.
  - It never starts a check.
- **The handoff is rendered by the verifier from the ledger and the workspace alone,** at most 6 KiB, so repeated inspections give the same result [5].

**Approval and the preview**

- **The bundled review stub and preview tool** are Python, with their own SQLite store through the standard library. They follow the dispatch rule in Briarhedge's brief [4].
  - The stub records each decision: operation ID, patch digest, approve or reject, reviewer and time.
  - `publish_preview` does the rest in one transaction:
    - it refuses without an approval for this operation ID and patch digest, or once a rejection exists;
    - it asks the verifier's status again and refuses, expiring the proposal, unless the patch digest is unchanged and the answer is a current `pass`;
    - it stores the patch copy, the patch digest and the request digest with the new preview ID, under a unique operation ID. This is DBOS's rule for exactly-once: the record commits with the effect.
  - The preview is rendered from the stored copy.
  - The request digest covers only the operation ID, the approved patch digest and the evidence digest, all checkpointed. A retry after a lost response therefore matches and gets the original preview ID; another digest under the same ID is refused.
  - The listing reads each preview's operation ID, preview ID and patch digest from the stored rows, in Twinseed's preview listing shape as pinned.
- **The Briarhedge adapter** submits the same `publish_preview` operation through the official MCP Python SDK (`mcp` 2.x), installed as the optional `briarhedge` extra [4].
  - It compares the patch digest in the gateway's pending answer with the recorded proposal, and expires the proposal on a mismatch.
  - After an expiry it requests again under the same operation ID while the digests are unchanged.
  - It treats a rejection as final.

**The agent loop**

- **A scripted planner** drives demonstrations, CI and fault injection.
- **The local model adapter runs a command the user supplies,** once per session, exchanging JSON Lines on standard input and output:
  - First, a `describe` reply gives the model identifier and the settings Twinseed's brief requires a live result to publish: quantization, runtime, context window, hardware and decoding settings.
  - Then each turn is one validated request and response, with a timeout.
  - A response may report input and output token counts; a missing count is unavailable, never zero.
  - A timeout or malformed reply ends the run as an infrastructure failure, not a task failure.
  - No model SDK, API key or network is needed.
- **The failed-check response is a named, versioned setting,** with at least the two variants Twinseed compares: the beginning of the log, and the failing assertion with its nearby frames, under one byte limit with a handle to the full log.
- **Twinseed drives the loop through the command line** and receives `attempt_record/v1` as Twinseed decides it in `parcel-desk`, with the Latticevine revision, the failed-check setting and the model identifier.

**The checkout**

- **Standalone, the driver prepares the checkout.** It exports `app/` from its own clone of `parcel-desk` at the pinned tag, initialises a Git repository, and commits the export as the base commit. In a Twinseed run, Twinseed builds the checkout and its starting commit.
- **A thread is one feature in one checkout.** Each Twinseed run uses a fresh checkout and so its own thread. Latticevine mints the thread ID and records the run and task IDs with it.

**The restart harness**

- **A boundary is a durable commit:**
  - each `put` and `put_writes` of the checkpointer, through a thin subclass;
  - the ledger's single commit function;
  - the preview store's commit;
  - the finalising of an attempt directory.
- **The list of boundaries is derived from the code.** A dry run of each scripted session records its sequence of commits, and the list and its size are published, as the brief requires. The harness then crashes before and after each commit.
- **Crashes kill whole process groups.** The orphaned-check case is tested on purpose, with the worker killed and the check left running.
- **Each seeded session replays from its seed.** Every CI run covers every boundary at least once, and the full cross-product runs nightly.
- **After every recovery the harness checks the guarantees' invariants:**
  - previews per approved operation;
  - no preview after denial;
  - no false completion;
  - an unchanged source tree;
  - identical repeated handoffs.

**Packaging and distribution**

- **One repository.** Its uv workspace holds two packages:
  - `latticevine`, the pure-Python workflow, built with `uv_build`;
  - `latticevine-verifier`, the Rust binary in a wheel built with maturin's `bin` bindings, as Ruff, uv and Codex's runtime wheel are.
- **`latticevine` pins the exact verifier version.** It finds the binary in its own environment's scripts directory, not on `PATH`, and refuses a verifier whose version differs. The workspace's cache keys include the Rust sources, so tests never run a stale binary.
- **A GitHub release carries:**
  - the wheels and source distributions;
  - the bare verifier binaries for Linux (x86_64 and arm64) and macOS (arm64 and x86_64), with SHA-256 checksums;
  - the Compose profile.

  Briarhedge can point its checker command at the bare binary.
- **The two wheels are published to PyPI through Trusted Publishing,** as DBOS and Codex do, so one `pip install latticevine` gets both. The owner approved this at Gate 1; it needs the owner's PyPI account.
- **The verifier is not published to crates.io,** because it offers no library.

**Contract and quality gates**

- **The pinned `parcel-desk` tag and commit are recorded in the repository.** CI runs its schema test (`python -m pytest <pinned>/contract/tests`) and feeds its cases file to Latticevine's readers. Every message Latticevine writes (the checker answer, the preview listing, the attempt record) is validated against the pinned schema in tests.
- **Quality gates,** arriving with the scaffold sub-issue:
  - for Python: `ruff format --check`, `ruff check`, `mypy --strict`, `pytest` in strict mode with a per-test timeout, `uv lock --check` and `pip-audit`;
  - for Rust: `cargo fmt --check`, `cargo clippy --all-targets -- -D warnings`, `cargo test --locked` and `cargo deny check`;
  - a check that the generated JSON Schemas match the committed ones;
  - PostgreSQL as a CI service container.

**This decision rules out:**

- another workflow engine, or wrapping LangGraph's nodes in one;
- any `durability` mode other than `"sync"`;
- verdicts or evidence copied into the checkpoint;
- an operation ID minted by the model, derived from a thread or run, or minted by the node that performs the effect;
- any write to the checkout, its Git index or its `.git` directory by the verifier, the handoff or resume;
- any writer of the ledger other than the verifier;
- a reader of the ledger in another container or on another host;
- Python bindings to the verifier (PyO3); the boundary is the JSON interface;
- an async runtime in the verifier; `gix`, `git2` or `libgit2`;
- a model judging whether a step is verified;
- a paid service, licence, model API or account needed for CI, the demo or the restart matrix;
- deciding the shape of any shared message.

## Alternatives considered

- **The brief's proposal as written:** adopted, with the open parts settled and five changes from the problems above.
  - The operation ID is a random UUID minted by the host, not taken from the typed request.
  - Git runs on a private index with pinned configuration, and eligible inputs are defined inside the checkout.
  - The evidence digest is built from keys and case outcomes.
  - The graph's version is checked on resume.
  - The ledger's SQLite is bundled and runs with `synchronous=FULL`, for operating-system crashes and power loss.

  The rest held against the peers: LangGraph on PostgreSQL has DBOS's shape, the event table matches Temporal's history and Codex's state, and the Git inventory matches Turborepo's. clap and serde match Codex; petgraph and proptest match Turborepo.
- **A local checkpointer kept to the end:** not chosen. The owner fixed PostgreSQL for the release workflow; `SqliteSaver` serves only the first scripted demo.
- **Temporal or DBOS as the workflow engine:** ruled out by the owner's choice of LangGraph. Temporal's issue [sdk-python#1894](https://github.com/temporalio/sdk-python/issues/1894) shows the cost of wrapping LangGraph in another engine: it lost LangGraph's checkpoints and hit a payload limit.
- **The ledger as JSON Lines files,** as OpenHands and Codex keep their session events: not chosen.
  - A crash can tear the last line, and "check started" and "check finished" need a store that commits each one atomically.
  - The status command must read while the verifier writes.
  - Codex mirrors its JSONL into SQLite, and its session files grew to hundreds of megabytes ([codex#22991](https://github.com/openai/codex/issues/22991)).
- **The ledger in PostgreSQL:** not chosen. The verifier must run without a container, standalone and when Briarhedge calls its status command, and the evidence must not share an authority with the checkpoints it is meant to check.
- **`sqlx`,** Codex's SQLite layer: not chosen; it brings an async runtime the verifier does not need.
- **`--no-optional-locks` alone for read-only Git:** not chosen. It stops `git status` from writing the index but not `git diff`, which the status command needs for the patch.
- **`gix` or `git2` for the inventory:** not chosen. `gix` is "major-zero" and may break in minor releases ([gitoxide README](https://raw.githubusercontent.com/GitoxideLabs/gitoxide/main/README.md)); `git2` binds a C library. Turborepo inventories through the git command line.
- **`junit-parser`:** not chosen. It is a small dependency (239 thousand downloads) for JUnit variants Latticevine will never read; `parcel-desk` pins one shape, which a few `quick-xml` structures read strictly.
- **xxHash for keys,** as Turborepo uses: not chosen. The contract writes every digest as `sha256:<hex>`.
- **A PyO3 extension module instead of a command:** not chosen. The owner fixed a versioned JSON command-line interface, and Briarhedge needs a command to run.
- **Annotating crash points by hand in both languages:** not chosen. Crashing at the four kinds of durable commit covers every boundary with four wrappers, and the dry run derives the list.
- **A short-lived model command per turn:** not chosen. It would reload the model on every turn of a study budgeted at up to 40 hours of inference.
- **The verifier only as a release binary:** not chosen. It makes installation two steps; the maturin wheel gives one install, and the binary is still attached to the release.
- **Publishing to crates.io:** not chosen; there is no library API. Revisit if users ask for `cargo install`.
- **Python 3.11 as the minimum:** not chosen. `parcel-desk` needs 3.12, and 3.11's support ends in 2027-10.
- **pyright instead of mypy:** not chosen. OpenHands uses pyright, and DBOS and the Temporal SDK use mypy; `parcel-desk` uses strict mypy, and one checker across the portfolio is simpler for one maintainer.
- **A model as judge of completion,** as OpenHands' goal mode does: not chosen; guarantee 1 makes the ledger the only judge.

## Consequences

The decision gives three stores, each the authority for one fact, joined only by calls keyed by IDs that were checkpointed first. In return, one maintainer runs two toolchains and a crash harness across both.

### Positive

- **Each guarantee has a component that enforces it:**
  - 1: the complete-report rule and the key recomputed after each check;
  - 2: start and finish as separate events, the per-checkout lock, and review for unconfirmed dispatches and edits;
  - 3: the key's recorded ingredients, the in-tree input definition and the append-only history;
  - 4: the host-minted operation ID, the recorded decisions and the writer's transaction;
  - 5: the private Git index, read-only commands and the guarded edit;
  - 6: the graph version stamp and the single resume function.
- **The verifier stands alone.** Briarhedge calls its status command and Twinseed calls its driver without either touching a Latticevine database.
- **The first demo needs neither a container nor a model.**
- **Every crate the verifier uses is used by a production Rust peer,** except `rusqlite`, which the brief proposed, and `quick-xml`.

### Trade-offs

- **No transaction spans the three stores.** A crash between them leaves them out of step.
  - Mitigation: each is the only authority for its fact, and every cross-store call carries a checkpointed ID and is idempotent.
  - The restart matrix crashes before and after every commit. An outcome that cannot be reconciled stops for a human (guarantee 2), as LangGraph's fault-tolerance page advises.
- **Two languages and toolchains for one part-time maintainer.**
  - Mitigation: the boundary is one command with generated schemas, and each side has a standard tool chain. The workflow never needs Rust to be understood; the verifier never needs Python.
  - Revisit if the boundary changes faster than either side.
- **Process crashes are not power loss.** Killing a process tests what Latticevine records, not what the disk flushes.
  - Mitigation: `synchronous=FULL` and `fullfsync` for the ledger, and PostgreSQL's default synchronous commit.
  - The restart matrix claims recovery from process crashes only, and says so.
- **LangGraph moves fast** (1.3.0 to 1.3.3 in four days). The research found no statement on whether checkpoints written by one version of `langgraph-checkpoint` are readable by the next.
  - Mitigation: exact versions in the lock file, JSON-only state, the graph version check, and the database of paused threads resumed in CI before each upgrade lands.
- **Latticevine waits on `parcel-desk`.**
  - `checker_response/v1` is merged but not tagged.
  - Twinseed's preview listing and attempt record are approved but not yet recorded.
  - The `v0.1.0` tag, with the nickname fixture, is not cut.
  - Mitigation: the first version needs only the application and the fixture. The status command, the listing and the attempt record are built against the pinned schemas once tagged, as the build guide orders.
- **The status command must run on the ledger's own machine and operating system.** WAL does not work across hosts, and a container on macOS is another operating system. If Briarhedge's gateway runs in a container, it calls the command on the host instead of opening the ledger. This is raised with the owner at Gate 1, for Briarhedge's design.
- **Decisions the owner approved at Gate 1** ("Approve", 15 December 2026), together with this ADR:
  - **The verdict's name.** The confirmed playback says `unknown` where the recorded schema says `inconclusive`. Latticevine follows the schema.
  - **The typed request no longer carries the operation ID,** a change to a sentence of the brief.
  - **"One thread ID per feature" read as one feature in one checkout,** so that each Twinseed run, in its own checkout, is its own thread.
  - **A stop reason for a run that stops for a human.** Twinseed's agreed stop reasons are `finished`, `tool_budget_exhausted`, `timed_out` and `infrastructure_failure`, and none fits a run that guarantee 2 or a pending review stops. Latticevine needs one to emit an honest attempt record.
  - **Publishing to PyPI.**

  The stop reason is Twinseed's to add to `attempt_record/v1`, and running the gateway's checker command on the host is Briarhedge's to adopt.
- **PostgreSQL in a container is required for the release workflow.** Mitigation: the first demo uses `SqliteSaver` and needs no container. Compose runs on free engines, and DBOS's CI runs PostgreSQL the same way, as a service container.
- **Release wheels need cross-builds** for four targets. Mitigation: `maturin-action` builds them on GitHub's free runners.
- **No Windows support.**
- **Research coverage:**
  - The peers' claims come from their documentation, source and issues, not from running them.
  - Where Turborepo runs its `cargo fmt`, clippy and `cargo deny` tasks in CI could not be confirmed.
  - Codex's resume flags were unreadable in its rendered documentation.
  - The trio's needs (Briarhedge's checker command, Twinseed's adapter and messages) rest on the owner's briefs and on `parcel-desk`, not on peers.

## Review notes

A fresh agent ran the challenge pass against this ADR, `docs/PRODUCT.md`, the research notes and the confirmed playback. It opened 25 cited sources to check their quotes. I re-checked its central claims before folding them in:

- `git diff` writes the index whatever the lock setting;
- `parcel-desk` #37 is merged;
- SQLite's crash-durability and read-only WAL rules;
- the PostgreSQL 18 volume;
- Docker Desktop's licence.

The decision held on:

- the fixed stack;
- one runtime model per language, with the async MCP client confined to the gateway adapter;
- infrastructure no heavier than the peers';
- no vendor tie, once Compose runs on free engines;
- the crates chosen;
- the Python 3.12 floor;
- the maturin packaging.

The pass changed:

1. **Guarantee 4 in standalone mode.** The draft stored no decision, so nothing refused a preview after a rejection, and only the gateway path expired a changed patch. The bundled store now records decisions and follows Briarhedge's dispatch rule: it asks the verifier again and writes the preview with its patch copy in one transaction. The request digest uses only checkpointed values, so a lost-response retry gets the original preview ID.
2. **Read-only Git.** The draft relied on `--no-optional-locks`, which does not stop `git diff` writing the index. Git now runs on a private index with pinned configuration, binary-safe diffs include untracked files, and a test checks `.git/` byte for byte.
3. **Eligible inputs.** These are now defined by `.gitignore` files inside the checkout plus a configured exclusion list, not by per-user excludes. Checks run without bytecode or pytest caches, so they leave no byproducts.
4. **Running versus interrupted checks.** A per-checkout lock inherited by the check's processes tells them apart. The harness kills process groups and tests the orphaned check.
5. **`checker_response/v1`'s rules:** a rerun-stable evidence digest, an aggregate verdict order across steps, the 4,096-character summary, and the pull request now merged.
6. **Guarantee 6's mechanism:**
   - the version is stamped into checkpoint metadata;
   - a declared set of resumable versions is enforced by one resume function;
   - a CI database of paused threads is resumed;
   - state holds JSON values only;
   - the serializer is restricted in code.
7. **Re-executed nodes.** Edits are guarded by their expected starting digest. Guarantee 5 now covers recovery up to the graph's next agent action, and guarantee 2 covers dispatched side effects.
8. **Explaining staleness:** per-ingredient digests and a per-file manifest. Guarantee 3 now admits retention.
9. **Idempotent ledger writes:** request IDs checkpointed before each call, and the plan accepted before the first `invoke`.
10. **SQLite:** `synchronous=FULL` is justified by operating-system crashes and power loss, not process crashes; `fullfsync` is added on macOS. Readers stay on the ledger's own operating system, and read-only commands write no events.
11. **Threads and Twinseed runs:** one feature in one checkout, with the ledger found from the checkout's path.
12. **The local model adapter:** one long-lived command with a `describe` reply, timeouts, and infrastructure failures kept apart from task failures.
13. **The restart matrix:** boundaries are the four kinds of durable commit, derived by a dry run, with coverage on every CI run and the cross-product nightly.
14. **Packaging:** macOS x86_64 binaries, the binary located in its own environment and version-checked, and cache keys covering Rust sources.
15. **Zero cost:** free container engines, and the PostgreSQL 18 volume path.
16. **Citations:**
    - The Temporal, DBOS and OpenHands rows now match their sources.
    - "One test case per check" is attributed to `parcel-desk`.
    - The wheel and LangGraph claims are added to the research notes.
17. **Agreement with the brief:** `docs/PRODUCT.md` gained:
    - the brief's routing rules and published outputs;
    - the trace ID's owner;
    - the full key recomputed after a check;
    - the checkout's preparation.

    It now points to the recorded schema. The changes to the brief are listed for the owner at Gate 1.

Separately from the pass, Twinseed's approved message shapes require operation IDs that are unique across all runs, so the decision now mints each one as a random UUID.

## Amendments

- **2026-12-16: checks run on an export of the eligible files (#58).** The v0.1.0 audit found that a check could read files from the checkout that were in neither its verification key nor the patch. Two fixes were weighed:
  - the verifier exports the eligible files into the attempt directory, and the check runs on that copy;
  - a check is inconclusive, naming the file, whenever an in-tree `.gitignore` hides an untracked file outside the exclusion list.

  The owner chose the export. Invariant 6's definition of eligible inputs stays as written, nothing outside the key reaches a check, and a check never needs the checkout's own path.
