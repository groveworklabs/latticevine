# Latticevine — Product Specification

Latticevine is a durable workflow for coding agents that picks up a feature where the last session stopped, without that session's chat history: a Python LangGraph workflow that survives a killed worker and pauses for human review, beside a Rust verifier whose evidence ledger tells an agent's claim from a check that still holds for the files on disk.

It is for harness developers who need to see and measure recovery, for the agents that resume the work, and for the reviewers who approve one exact patch. It is also the one agent loop of the Grovework Labs flagship trio: Twinseed drives it, and Briarhedge gates its one consequential call.

## Problem

A coding agent's work outlives its session, and today the handoff is a progress note or a ticked box. Both record what the agent believed, not what holds now.

From the owner's brief:

- An agent finishes a database migration, starts an API change and runs out of context. Its last note says "tests green", but the passing run came before the final edits. The next session either repeats the migration or assumes the API is complete.
- A reviewer approves one exact change, the preview is written, and the worker dies before it receives the result. The next session cannot tell whether to write the preview again, and writing it twice is a duplicate the reviewer never approved.
- A change made while a review is pending leaves the reviewer's approval attached to a patch that no longer exists.

The same failures appear in the projects reviewed for this decision. These are drawn from the research, for the owner to confirm at Gate 1:

- **OpenHands:** "243 of 294 claims about tests or CI could not be settled from any record". The reporter concludes: "The gap is checkability, not honesty." [OpenHands#18745](https://github.com/OpenHands/OpenHands/issues/18745)
- **OpenAI Codex CLI:** after resuming an interrupted task, "The resumed turn issued a new shutdown command without asking"; the reporter asks that an interrupted call be recorded "as **unknown**, not **failed**". [codex#65430](https://github.com/openai/codex/issues/65430)
- **OpenHands:** a second crash during recovery means "the next run **executes A again**", a command that had already finished. [software-agent-sdk#7221](https://github.com/OpenHands/software-agent-sdk/issues/7221)
- **OpenHands:** a message that says "Wait, do NOT run that" still lets the pending action run, because the next run is taken as approval. [software-agent-sdk#5092](https://github.com/OpenHands/software-agent-sdk/issues/5092)
- **Bazel and Turborepo:** a cached result is reused when an input nobody declared has changed, a compiler in one case and an environment variable in the other. [bazel#4558](https://github.com/bazelbuild/bazel/issues/4558), [turborepo#14059](https://github.com/vercel/turborepo/issues/14059)
- **Temporal:** a redeploy changed one call in workflow code, and "All the running workflows failed with `[TMPRL1100] Nondeterminism` error after they woke up". [sdk-python#1109](https://github.com/temporalio/sdk-python/issues/1109)

## Users

Each user needs one or two things from Latticevine.

- **Coding agents** resume a feature in a fresh process. They need the first unfinished step they can run, the reason any finished step needs attention again, and their predecessor's notes marked as claims rather than facts.
- **Human reviewers** approve a receipt preview. They need the exact patch and its test results, and the certainty that their approval applies to that patch and nothing else.
- **Harness developers** study recovery. They need to force an interruption at any boundary and measure the work repeated afterwards, and to run the whole demo locally at no cost.
- **The trio's other projects** integrate through narrow seams. Briarhedge's gateway asks a read-only status command for the evidence on the current patch; Twinseed drives the loop through an adapter, varies the failed-check response and reads an attempt record.

## Product model and scope

Latticevine is open source under the MIT license: a Python package for the workflow and a Rust binary for the verifier, released together from one tag of this repository. Both run on one machine with a local PostgreSQL in Docker Compose; no paid service or model API is needed. There is no hosted edition.

`v1.0.0` includes:

- **The workflow:** planning, execution, verification, at most two repairs per failed check, and human review, as a LangGraph graph checkpointed to PostgreSQL with one thread per feature. A plan lists stable step IDs, prerequisites, acceptance checks and named verification commands.
- **The verifier:** the evidence ledger, the workspace inventory, the named command registry and JUnit XML reader, a read-only status command, the 6 KiB Markdown handoff, a portable JSON evidence bundle, and a retention command that marks pruned evidence unavailable.
- **Two approval paths:** a bundled review stub and preview tool for standalone use, and an adapter that submits the same `publish_preview` operation to Briarhedge's gateway over MCP.
- **The agent loop's seams:** a scripted planner for demonstrations and fault injection, a local model adapter that runs a model through a command the user supplies, a named and versioned setting for how a failed check is returned to the agent, and an attempt record for Twinseed.
- **The proof:** the restart matrix (every event boundary interrupted across at least 200 seeded scripted sessions), the comparison of scoped reuse with full verification over 100 seeded mutations, and the demo on the pinned Parcel Desk application with its nickname fixture.

The road to `v1.0.0` follows the flagship build guide. The first version stands alone on a pinned tag of `parcel-desk`. The agent loop, the local model adapter, the failed-check setting, the status command and the gateway adapter come next, before the first real path through Briarhedge. No message or schema is frozen until Twinseed's six cases pass against the real adapters, and Latticevine is released after Briarhedge and before Twinseed.

After `v1.0.0`, each extension attaches through one optional hook, added in a minor release: Glass Canopy's trace context on each tool call, and Rootloom's starting context packet through a configured command. Latticevine never depends on an extension.

## Guarantees

These six hold in every release. Each has a test in the restart matrix or the verifier's own suite, and a reviewer can check each on a pull request.

1. **Only the ledger marks a step verified.** A step is verified only while it holds a complete passing report for its current inputs. A checkpoint, a note, an exit code or an agent's claim never marks it verified. A check that executed none of its required cases, wrote no report, or ran while the workspace changed is not a pass.
2. **An interrupted outcome stays unknown.** A check with a start event and no completion event is inconclusive: never passed, never failed. A side effect whose outcome Latticevine cannot confirm stops the workflow for a human instead of being retried blindly.
3. **Evidence goes stale conservatively and says why.** Any change to an input in a check's verification key makes that evidence stale, names the input that changed, and blocks the steps that depend on it until they are verified again. Whole-workspace verification is the default; scoped reuse applies only through a declared dependency map, and is disabled if it ever misses a failing change. Earlier reports stay readable with their original digests.
4. **An approval applies to one exact patch, and one approved operation writes at most one preview.** An operation ID is durable before any side effect and is reused for every retry and for the call after approval. The preview's store keeps it atomically with the preview. A changed patch digest expires the proposal; a rejection is final for that operation; no preview is written after a denial. A resume value tells the workflow that a decision exists; it is never the decision.
5. **Resuming and inspecting never change the source tree.** Resume leaves every file in the checkout byte for byte as it was, including uncommitted edits, and never touches the checkout's Git index. Inspecting a handoff writes nothing, not even to the ledger, and repeated inspections of the same ledger and workspace give the same result.
6. **A paused thread resumes only under a graph that can read it.** Every checkpoint records the graph version that wrote it. Latticevine refuses to resume a thread under a graph version that cannot continue it, and says which version wrote it.

## Architecture and data model

Latticevine has three parts with three stores, and each store is the only authority for one kind of fact: the checkpoint for where the workflow is, the ledger for what was checked against which inputs, and the preview's own store for whether the effect happened. No operation writes two of them in one transaction; every step across them is an idempotent call keyed by an ID or a digest.

```mermaid
flowchart LR
    Driver["Driver: CLI, script<br>or Twinseed adapter"] --> Graph
    subgraph Py["Python: latticevine"]
        Graph["LangGraph workflow"]
        Model["Scripted planner or<br>local model adapter"]
        Tool["Bundled preview tool<br>and review stub"]
        Gw["Briarhedge adapter (MCP)"]
    end
    Graph --> Model
    Graph -- "versioned JSON CLI" --> Ver["Rust verifier"]
    Graph -- "publish_preview" --> Tool
    Graph -- "publish_preview" --> Gw
    Gw --> BH["Briarhedge gateway"]
    BH -- "status command" --> Ver
    Graph --> PG[("PostgreSQL<br>checkpoints")]
    Ver --> Ledger[("SQLite ledger and<br>attempt directories")]
    Ver -- "reads, runs named checks" --> WS["Agent's checkout<br>(export of parcel-desk app/)"]
    Tool --> TDB[("Preview store")]
```

- **The workflow** (`latticevine`, Python) owns the graph: plan, execute, verify, repair, propose, review and dispatch. It runs with `durability="sync"`. It mints each operation ID in its own node, so the ID is checkpointed before any side effect, and it persists each proposal in its own node before `interrupt()`. After any restart it asks the verifier for the current state of the checkout before it lets the graph act.
- **The verifier** (`latticevine-verifier`, Rust) owns the evidence. It is the only writer of the ledger. It inventories the checkout, runs named checks against an export of `parcel-desk`'s `app/` at the pinned tag (the fixture's checks run from outside that export), reads their JUnit XML reports, and answers read-only questions: status, the handoff, the evidence bundle, and Briarhedge's checker question.
- **The bundled preview tool and review stub** (Python) stand in for Briarhedge when Latticevine runs alone. The tool keeps its own store and publishes the same read-only listing as the gateway. With Briarhedge, the gateway owns approval and the preview, and the verifier still owns the evidence.
- **PostgreSQL** holds LangGraph's checkpoints and nothing else. The verifier and the preview tool never use it.

### The ledger

The ledger is an append-only table of events, each with a sequence number, a time, a kind and its digests. Updates and deletions are refused. Each kind matches a row of the brief's evidence rules:

| Event | Records | Effect on the next session |
| :--- | :--- | :--- |
| Plan accepted | Plan digest, ordered step IDs and dependency edges | Rejects cycles and unknown prerequisites |
| Step started | Session ID, base commit and starting workspace digest | Identifies the last active objective |
| Progress saved | A bounded note, relevant paths and an unresolved question | Carried as the author's claim, apart from verified facts |
| Check started | Attempt ID, verification key and starting workspace digest | With no completion event, the check was interrupted |
| Check finished | Exit status, case counts, report digest and final workspace digest | Accepted only as a complete passing report for unchanged inputs |
| Review requested | Operation ID, patch digest and evidence references | The recorded decision is checked against current inputs before acting |
| Session resumed | Workspace inventory and the reasons any evidence is stale | Shows the earliest eligible step and any uncommitted changes |

- **The verification key** is a SHA-256 digest over the plan digest, the step, the command's name and version, the toolchain fingerprint, the lockfile digest, the pinned `parcel-desk` tag and commit, the verifier's configuration and the declared environment variables, plus the workspace digest.
- **The workspace digest** covers every tracked file and every untracked file Git does not ignore, each as its path, mode and SHA-256 of its bytes. A tracked file that is missing counts as a deletion.
- **Each attempt writes into its own new directory** outside the checkout: the JUnit report, the log and their digests. A report that is missing, changed, or names other cases than the check requires is refused.
- **The status command** answers Briarhedge's `checker_response/v1`, as recorded in `parcel-desk` (verdicts `pass`, `fail`, `stale`, `missing` and `inconclusive`). It answers `pass` only when every plan step holds a complete passing report for the current inputs, and `inconclusive` for an interrupted or inconclusive check.
- **The handoff** is Markdown of at most 6 KiB, rendered from the ledger and the workspace alone: the goal, the last reliable result, the current edits, the blocker and the next check. When it would overflow, it keeps the warnings and links to the full inventory.

### The workflow's state and the preview's store

- **A thread** is one feature. Its checkpoints hold the plan digest, the step IDs, retry counters, the current proposal (operation ID and patch digest), evidence references into the ledger, and the graph version. They hold references, never verdicts.
- **A proposal** is one operation: an operation ID, the patch digest and evidence digest it was made for, and the decision when there is one. A changed patch digest expires it; a new request for the same unchanged digests reuses the operation ID after an expiry.
- **The bundled preview store** holds one row per operation ID, unique, with the request digest and the preview ID, written in the same transaction as the preview. A retry with the same ID and digest returns the stored result; the same ID with another digest is refused.
- **Identifiers:** the thread ID and the operation ID are Latticevine's. A trace ID, when present, is for inspection only and never controls a retry. Run and task IDs come from Twinseed or from the standalone driver.

## Non-goals for v1.0.0

- Reconstructing a model's private reasoning, or keeping whole conversations. The handoff replaces the transcript; it does not preserve it.
- Resolving competing branches, scheduling parallel agents, or committing a developer's work automatically. Latticevine works in one checkout with one active session.
- Judging a feature correct from a ticked box or a successful exit code alone.
- Deciding any of the five shared messages. Briarhedge and Twinseed decide them, and `parcel-desk` records them; Latticevine reads and writes them as pinned.
- Approving or writing previews when running through Briarhedge. The gateway owns both.
- Exactly-once execution of arbitrary tools. Latticevine guarantees one preview per approved operation for the tools it ships or calls with an operation ID, and stops for a human when an outcome is unknown.
- Sandboxing the agent. Latticevine verifies what the agent changed; it does not contain what the agent can do.
- A hosted service, several machines or a shared remote ledger. The ledger is local to one host.
- Windows. Latticevine runs on Linux and macOS.
- Any extension (Sproutmill, Glass Canopy, Rootloom) before `v1.0.0`.
