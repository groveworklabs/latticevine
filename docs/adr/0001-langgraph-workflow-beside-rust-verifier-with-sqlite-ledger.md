# ADR-0001: A LangGraph workflow on PostgreSQL beside a Rust verifier with a SQLite evidence ledger

- **Status:** Proposed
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
- **The verifier owns the evidence.** Its key is whole-workspace by default and includes the plan, toolchain fingerprint, lockfile, fixture version, command version, verifier configuration and declared environment variables. Digests are compared before and after each check. Each attempt gets a new directory. Zero required cases executed means inconclusive. A missing completion event means interrupted. The ledger and reports live outside the checkout.
- **A read-only status command** answers Briarhedge's checker schema from the ledger and never starts a check.
- **Latticevine owns the trio's one agent loop.** Twinseed drives it through an adapter and compares two settings of the failed-check response. Latticevine provides the local model adapter.
- **After approval, the workflow's driver resumes the thread** and the graph repeats `publish_preview` under the same operation ID. The gateway never resumes the workflow.
- **Latticevine pins a tag of `parcel-desk`.** It uses the pinned application and nickname fixture, and decides none of the five shared messages. An agent's checkout is an export of `app/` at the tag. The fixture's checks run from outside that checkout. Reports are JUnit XML in pytest's `xunit2` family, one test case per named check.
- **The restart matrix runs on the bundled tool and review stub;** Twinseed's six cases cover the gateway path.
- **Zero cost:** PostgreSQL in local Compose, the ledger on local disk, no paid service.
- **Everything else in the brief and the build guide's contract table.**
- **The license is MIT.** The playback assumed Linux and macOS only, and the owner confirmed it.

**Open, settled here:**

- the verifier's crates and tools;
- the evidence store;
- how the Python side is packaged and distributed.

Week estimates are settled in the roadmap.

### Peers reviewed

Each peer solves one half of the core requirement in production. The last two are coding-agent harnesses that face both. Every source was opened on 15 December 2026.

| Peer | Link | Stack | What it tells us |
| :--- | :--- | :--- | :--- |
| Temporal | [Activity definition](https://docs.temporal.io/activity-definition.md) | Go server on Cassandra, MySQL or PostgreSQL; workers you host; Python SDK on a Rust core | Side effects are at-least-once, and the lost-response crash is retried. Idempotency is "enforced by the service you are calling", keyed by run and activity ID. Approval is a durable, deduplicated Signal or Update with a timeout. Code changes against paused workflows need patch markers, and its worst published incidents are redeploy nondeterminism ([sdk-python#1109](https://github.com/temporalio/sdk-python/issues/1109)). |
| DBOS Transact (Python) | [Architecture](https://docs.dbos.dev/architecture.md) | Python library on PostgreSQL (or SQLite), Psycopg 3, no server | The same shape as a LangGraph graph on PostgreSQL. Steps are "tried _at least once_". Exactly-once only when the record commits in the effect's own transaction. Human input is persisted and its consumption tied to a step. Recovery refuses workflows from another application version. |
| Bazel | [Remote caching](https://raw.githubusercontent.com/bazelbuild/bazel/master/docs/remote/caching.mdx) | Java; action cache plus content-addressed store, on disk or remote | Results are keyed by the command and input digests, and only declared environment variables count. `external` opts out of reuse. Staleness is reported "without running anything". Its long-running bugs are inputs changed mid-run ([bazel#3360](https://github.com/bazelbuild/bazel/issues/3360)) and undeclared toolchains ([bazel#4558](https://github.com/bazelbuild/bazel/issues/4558)). |
| Turborepo | [Caching](https://raw.githubusercontent.com/vercel/turborepo/main/apps/docs/content/docs/crafting-your-repository/caching.mdx) | Rust; file cache keyed by xxHash64; git command line plus `gix-index`; serde, schemars, petgraph, proptest | The workspace is inventoried through the git command line, and files are hashed in process. Scoped inputs are opt-in. Environment is hashed once at the start, with no check after. Undeclared environment variables give silent wrong hits ([turborepo#14059](https://github.com/vercel/turborepo/issues/14059)). |
| OpenHands Agent SDK | [Persistence](https://docs.openhands.dev/sdk/guides/convo-persistence.md) | Python; one JSON file per event plus a base state file; Docker workspaces opt-in | An interrupted tool call becomes an error and is never rerun, but there is no operation ID. Approval bugs come from implicit approval ([#5092](https://github.com/OpenHands/software-agent-sdk/issues/5092)) and fail-open settings ([#6370](https://github.com/OpenHands/software-agent-sdk/issues/6370)). Users ask for a durable record tying test runs to the workspace ([OpenHands#18745](https://github.com/OpenHands/OpenHands/issues/18745)). |
| OpenAI Codex CLI | [Rollout recorder](https://raw.githubusercontent.com/openai/codex/main/codex-rs/rollout/src/recorder.rs) | Rust (clap, serde, schemars, sqlx with bundled SQLite); JSONL rollouts mirrored to SQLite; shipped also as a PyPI binary wheel | An unanswered call after recovery is "aborted", with no operation ID. A resumed agent reissued a one-time action, and its reporter asks for "unknown, not failed" ([codex#65430](https://github.com/openai/codex/issues/65430)). It precedes us in putting a Rust binary in a Python wheel. |

The fixed technology was checked against its own documentation:

- LangGraph's ["Fault tolerance"](https://docs.langchain.com/oss/python/langgraph/fault-tolerance.md) says node retries are "**at-least-once**", that an idempotency key "must already be durable **before** the side effect runs", and that missing local state is "unknown, not ... proof the effect did not happen".
- Its ["Checkpointers"](https://docs.langchain.com/oss/python/langgraph/checkpointers.md) says `"async"` durability, the default, may lose a checkpoint in a crash. A thread that crashes before its first durable checkpoint is "indistinguishable from a thread that was never invoked".
- Its ["Backward compatibility"](https://docs.langchain.com/oss/python/langgraph/backward-compatibility.md) lists renaming a node where threads are paused, and reordering interrupts, as unsafe.

### Problems found in the brief's proposal

1. **"Accept a typed tool request with the step, expected starting digest and operation ID" lets the model supply the retry key.** LangGraph's fault-tolerance page: "Do not generate it inside the same node and rely on the return value ... persist a generated key in its own node before the side effect." Temporal's key comes from the run and activity IDs, and DBOS's from the workflow ID, never from the code doing the effect. The host must mint the operation ID in its own node.
2. **The evidence store names no durability setting.** In WAL mode with `synchronous=NORMAL`, SQLite "transactions are no longer durable and might rollback following a power failure" ([SQLite WAL](https://www.sqlite.org/wal.html)). A lost "check finished" event would turn a finished check into an interrupted one. `synchronous=FULL` "is ... durable (ACID) in WAL mode" ([PRAGMA synchronous](https://www.sqlite.org/pragma.html#pragma_synchronous)).
3. **Reading the workspace through Git can write to it.** "By default, `git status` will automatically refresh the index, updating the cached stat information from the working tree and writing out the result"; `--no-optional-locks` turns that off ([git-status](https://raw.githubusercontent.com/git/git/master/Documentation/git-status.adoc), [git](https://raw.githubusercontent.com/git/git/master/Documentation/git.adoc)). Turborepo left `.git/index.lock` behind from a background `git diff` ([turborepo#14463](https://github.com/vercel/turborepo/issues/14463)). The brief requires that resume leave the tree byte-for-byte unchanged, so every Git call must be lock-free and read-only.
4. **Nothing stops a paused thread from resuming under incompatible code.** Temporal and DBOS both detect it (patch markers, application versions). LangGraph only documents what is unsafe. The brief freezes graph state at `v1.0.0-rc.1`, but paused threads exist long before that. The graph's version must be recorded and checked on resume.
5. **The checker's fifth verdict is named differently.** The brief and the confirmed playback say `unknown`. Briarhedge has since recorded the checker response in `parcel-desk` as `checker_response/v1`, with the verdicts `pass`, `fail`, `stale`, `missing` and `inconclusive` ([groveworklabs/parcel-desk#37](https://github.com/groveworklabs/parcel-desk/pull/37), open). Latticevine uses the recorded name and points to that schema instead of restating it.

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

- **Python 3.12 or later for the workflow, tested on 3.12 and 3.15.** LangGraph 1.3 needs 3.11 or later, and `parcel-desk` needs 3.12. Python 3.12 has security support until 2028-10 ([Python versions](https://devguide.python.org/versions/)). Every compiled dependency (`psycopg-binary`, `ormsgpack`, `pydantic-core`) publishes wheels for both.
- **Rust stable, pinned in `rust-toolchain.toml`, edition 2024, for the verifier,** as Codex pins its toolchain. The verifier is synchronous: one process per command, with no async runtime.
- **One concurrency model per language.** The workflow runs synchronously; the MCP client is the only async code, confined to the gateway adapter behind a synchronous call.

**The workflow** (fixed: LangGraph)

- **A LangGraph `StateGraph`** (`langgraph` 1.3) with typed state and Pydantic models for tool inputs. Pydantic is already a LangGraph dependency through `langchain-core`.
- **Every run uses `durability="sync"`** (owner's decision).
- **The host mints each operation ID in a node of its own,** so it is checkpointed before any side effect, and reuses it for retries and for the call after approval [4]. The agent's typed request names the step and the expected starting digest, never the operation ID.
- **The proposal is persisted in its own node before `interrupt()`;** the interrupted node writes nothing. Its `response_schema` is a Pydantic model, so a malformed resume value is refused. The value is treated as notice that a decision exists: the graph then repeats `publish_preview`, and the outcome comes from the preview tool or the gateway [4].
- **The graph's version is part of its state** [6]. On resume the driver compares it with the running graph and refuses an incompatible thread, naming the version that wrote it. Graph changes follow LangGraph's add-then-remove rule.
- **Checkpoint deserialisation is restricted** with `LANGGRAPH_STRICT_MSGPACK=true`, as the checkpointer's documentation advises, so a tampered database cannot run code on load.

**Checkpoints** (fixed: PostgreSQL)

- **LangGraph's `PostgresSaver`** (`langgraph-checkpoint-postgres` 3.3, Psycopg 3 with its binary wheel) on PostgreSQL 18 in Docker Compose, with a persistent volume. It is set up once with `.setup()`, and connections use `autocommit=True` and `row_factory=dict_row`, as its documentation requires.
- **The first scripted demo uses `SqliteSaver`** (`langgraph-checkpoint-sqlite`), so the first version needs no Docker. The release workflow and the restart matrix use PostgreSQL.
- **Checkpoints hold references, never verdicts** [1]. Admission is recorded outside the checkpointer, as LangGraph's documentation suggests: the ledger's "plan accepted" and "step started" events.

**The verifier** (fixed: Rust; crates and store settled here)

- **One binary, `latticevine-verifier`, with a versioned JSON interface.** Each message carries a marker of the form `<message>/v<major>`, `parcel-desk`'s proposed convention. Its subcommands:
  - **write commands:** accept a plan, start a step, save progress, run a check, record a review request, record a resume, and prune;
  - **read-only commands:** status, the handoff, the evidence bundle, and the checker answer for Briarhedge.
- **Crates:**
  - `clap` 4 for the command line (Codex) and `serde`/`serde_json` for messages (Codex, Turborepo).
  - `schemars` 1 to generate each message's JSON Schema from its Rust type, so the Python side and the tests validate against generated, committed schemas (both Rust peers use schemars).
  - `petgraph` for the plan's topological order, whose `toposort` rejects cycles (Turborepo).
  - `quick-xml` with its `serialize` feature for the one JUnit shape `parcel-desk` pins.
  - `sha2` for every digest, written `sha256:<hex>` by the contract.
- **The ledger is SQLite through `rusqlite` with the `bundled` feature** (SQLite 3.55.0 in `rusqlite` 0.44), so every platform runs the same SQLite, a drift `parcel-desk` already met.
  - It uses WAL mode with `synchronous=FULL` [1, 2]: the status command reads while the verifier writes, and a committed event survives a crash.
  - Events go into one append-only table, and triggers refuse `UPDATE` and `DELETE`. Retention appends an event marking an artefact unavailable; it never deletes history [3].
  - The verifier is the ledger's only writer, and read-only commands open it read-only [5].
- **Artefacts live in a new directory per attempt,** outside the checkout: the JUnit report, the log and a manifest of their digests. This is Bazel's split between an action cache (the ledger) and a content store (the attempt directories). A missing or changed artefact is refused [1].
- **The workspace inventory uses the git command line,** as Turborepo does, with every call run as `git --no-optional-locks` and none that writes:
  - `ls-files` lists tracked and untracked, not-ignored files, and porcelain v2 `status` lists changes and deletions;
  - each file's bytes are hashed with SHA-256 by the verifier itself;
  - the patch includes untracked files without adding them to the checkout's index [5].
  - No `gix` or `git2`.
- **Checks run from the named registry in the verifier's configuration,** each as a subprocess with only the declared environment variables [3]. Bazel's `--action_env` and Turborepo's strict mode both learned that undeclared variables poison results.
  - The workspace digest is taken before and after; a change discards the result [1].
  - The report must hold exactly the cases the check requires; zero executed is inconclusive [1, 2].
- **The status command answers `checker_response/v1` as recorded in `parcel-desk`.** It answers `pass` only when every plan step holds a complete passing report for the current inputs, and `inconclusive` for an interrupted or inconclusive check. It never starts a check.
- **The handoff is rendered by the verifier from the ledger and the workspace alone,** at most 6 KiB, so repeated inspections give the same result [5].

**Approval and the preview**

- **The bundled review stub and preview tool** are Python, with their own SQLite store through the standard library:
  - one row per unique operation ID, with its request digest and preview ID, written in the same transaction as the preview, which is DBOS's rule for exactly-once [4];
  - a retry returns the stored result, and another digest under the same ID is refused;
  - a read-only listing of operation ID, preview ID and patch digest, in Twinseed's preview listing shape as pinned.
- **The Briarhedge adapter** submits the same `publish_preview` operation through the official MCP Python SDK (`mcp` 2.x), installed as the optional `briarhedge` extra. It compares the patch digest in the gateway's pending answer with the recorded proposal and expires the proposal on a mismatch. After an expiry it requests again under the same operation ID while the digests are unchanged, and it treats a rejection as final [4].

**The agent loop**

- **A scripted planner** drives demonstrations, CI and fault injection.
- **The local model adapter runs a command the user supplies,** exchanging JSON on standard input and output, as Twinseed's brief describes for its local model. No model SDK, API key or network is needed.
- **The failed-check response is a named, versioned setting,** with at least the two variants Twinseed compares: the beginning of the log, and the failing assertion with its nearby frames, under one byte limit with a handle to the full log.
- **Twinseed drives the loop through the command line** and receives an attempt record in the shape Twinseed decides in `parcel-desk`.

**The restart harness**

- **Named crash points in both languages,** armed by an environment variable, end the process abruptly at a chosen boundary.
- **The boundary list is derived by scanning the code for crash points** and published with its size, as the brief requires. Each seeded session replays from its seed.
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
- **`latticevine` pins the exact verifier version.** One install gets both, and one tag releases both.
- **A GitHub release carries the wheels and source distributions,** the bare verifier binaries for Linux (x86_64 and arm64) and macOS (arm64) with SHA-256 checksums, and the Compose profile. Briarhedge can point its checker command at the bare binary.
- **Publishing the two wheels to PyPI through Trusted Publishing,** as DBOS and Codex do, is proposed. The playback left it to this decision, and it needs the owner's PyPI account, so it is a **decision for the owner at Gate 1**. The verifier is not published to crates.io, because it offers no library.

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
- an operation ID minted by the model or by the node that performs the effect;
- any write to the checkout or its Git index by the verifier, the handoff or resume;
- any writer of the ledger other than the verifier, and the ledger on a network filesystem or shared host;
- Python bindings to the verifier (PyO3); the boundary is the JSON interface;
- an async runtime in the verifier; `gix`, `git2` or `libgit2`;
- a model judging whether a step is verified;
- a paid service, model API or account needed for CI, the demo or the restart matrix;
- deciding the shape of any shared message.

## Alternatives considered

- **The brief's proposal as written:** adopted, with the open parts settled and four changes from the problems above.
  - The operation ID is minted by the host, not taken from the typed request.
  - The ledger's SQLite is bundled and runs in WAL mode with `synchronous=FULL`.
  - Every Git call is lock-free and read-only.
  - The graph's version is checked on resume.

  The rest held against the peers: LangGraph on PostgreSQL has DBOS's shape, the event table matches Temporal's history and Codex's state, and the Git inventory matches Turborepo's. clap and serde match Codex; petgraph and proptest match Turborepo.
- **A local checkpointer kept to the end:** not chosen. The owner fixed PostgreSQL for the release workflow; `SqliteSaver` serves only the first scripted demo.
- **Temporal or DBOS as the workflow engine:** ruled out by the owner's choice of LangGraph. Temporal's issue [sdk-python#1894](https://github.com/temporalio/sdk-python/issues/1894) shows the cost of wrapping LangGraph in another engine: it lost LangGraph's checkpoints and hit a payload limit.
- **The ledger as JSON Lines files,** as OpenHands and Codex keep their session events: not chosen.
  - A crash can tear the last line, and "check started" and "check finished" need a store that commits each one atomically.
  - The status command must read while the verifier writes.
  - Codex mirrors its JSONL into SQLite, and its session files grew to hundreds of megabytes ([codex#22991](https://github.com/openai/codex/issues/22991)).
- **The ledger in PostgreSQL:** not chosen. The verifier must run without Docker, standalone and when Briarhedge calls its status command, and the evidence must not share an authority with the checkpoints it is meant to check.
- **`sqlx`,** Codex's SQLite layer: not chosen; it brings an async runtime the verifier does not need.
- **`gix` or `git2` for the inventory:** not chosen. `gix` is "major-zero" and may break in minor releases ([gitoxide README](https://raw.githubusercontent.com/GitoxideLabs/gitoxide/main/README.md)); `git2` binds a C library. Turborepo inventories through the git command line.
- **`junit-parser`:** not chosen. It is a small dependency (239 thousand downloads) for JUnit variants Latticevine will never read; `parcel-desk` pins one shape, which a few `quick-xml` structures read strictly.
- **xxHash for keys,** as Turborepo uses: not chosen. The contract writes every digest as `sha256:<hex>`.
- **A PyO3 extension module instead of a command:** not chosen. The owner fixed a versioned JSON command-line interface, and Briarhedge needs a command to run.
- **The verifier only as a release binary:** not chosen. It makes installation two steps; the maturin wheel gives one `pip install` and the binary is still attached to the release.
- **Publishing to crates.io:** not chosen; there is no library API. Revisit if users ask for `cargo install`.
- **Python 3.11 as the minimum:** not chosen. `parcel-desk` needs 3.12, and 3.11's support ends in 2027-10.
- **pyright instead of mypy:** not chosen. OpenHands uses pyright, and DBOS and the Temporal SDK use mypy; `parcel-desk` uses strict mypy, and one checker across the portfolio is simpler for one maintainer.
- **A model as judge of completion,** as OpenHands' goal mode does: not chosen; guarantee 1 makes the ledger the only judge.

## Consequences

The decision gives three stores, each the authority for one fact, joined only by idempotent calls keyed by an ID or a digest. In return, one maintainer runs two toolchains and a crash harness across both.

### Positive

- **Each guarantee has a component that enforces it:**
  - 1: the ledger's complete-report rule and the before-and-after digests;
  - 2: start and finish as separate durable events, and the stop for a human;
  - 3: the verification key, declared environment and append-only history;
  - 4: the host-minted operation ID and the preview store's unique key;
  - 5: lock-free Git and the read-only handoff;
  - 6: the graph version check.
- **The verifier stands alone.** Briarhedge calls its status command and Twinseed calls its driver without either touching a Latticevine database.
- **One `pip install` gives the workflow and the verifier,** and the first demo needs neither Docker nor a model.
- **Every crate the verifier uses is used by a production Rust peer,** except `rusqlite`, which the brief proposed, and `quick-xml`.

### Trade-offs

- **No transaction spans the three stores.** A crash between them leaves them out of step.
  - Mitigation: each is the only authority for its fact, and every step between them is an idempotent call keyed by an operation ID or a digest. The restart matrix crashes at every boundary between them.
  - An outcome that cannot be reconciled stops for a human (guarantee 2), as LangGraph's fault-tolerance page advises.
- **Two languages and toolchains for one part-time maintainer.**
  - Mitigation: the boundary is one command with generated schemas, and each side has a standard tool chain. The workflow never needs Rust to be understood; the verifier never needs Python.
  - Revisit if the boundary changes faster than either side.
- **Process crashes are not power loss.** Killing a process tests what Latticevine records, not what the disk flushes.
  - Mitigation: SQLite runs with `synchronous=FULL` and PostgreSQL with its default synchronous commit.
  - The restart matrix claims recovery from process crashes only, and says so.
- **LangGraph moves fast** (1.3.0 to 1.3.3 in four days). The research found no statement on whether checkpoints written by one version of `langgraph-checkpoint` are readable by the next.
  - Mitigation: exact versions in the lock file, the graph version check, and a test that resumes a thread written by the previous Latticevine release before each upgrade lands.
- **Latticevine waits on `parcel-desk`.**
  - The checker response is recorded but its pull request is still open.
  - The preview listing and the attempt record are not recorded yet.
  - The `v0.1.0` tag, with the nickname fixture, is not cut.
  - Mitigation: the first version needs only the application and the fixture. The status command, the listing and the attempt record are built against the pinned schemas once tagged, as the build guide orders.
- **The confirmed playback says `unknown` where the recorded schema says `inconclusive`.** Latticevine follows the recorded schema; the owner confirms this at Gate 1.
- **PostgreSQL in Docker is required for the release workflow.** Mitigation: the first demo uses `SqliteSaver` and needs no Docker. Compose is the only infrastructure, and DBOS's CI runs PostgreSQL the same way, as a service container.
- **Release wheels need cross-builds** for Linux x86_64 and arm64 and macOS arm64. Mitigation: `maturin-action` builds them on GitHub's free runners.
- **No Windows support.**
- **Research coverage:**
  - The peers' claims come from their documentation, source and issues, not from running them.
  - Where Turborepo runs its `cargo fmt`, clippy and `cargo deny` tasks in CI could not be confirmed.
  - Codex's resume flags were unreadable in its rendered documentation.
  - The trio's needs (Briarhedge's checker command, Twinseed's adapter) rest on the owner's briefs, not on opened sources.

## Review notes

The challenge pass has not run yet. It runs before Gate 1, and this section will record what it changed.
