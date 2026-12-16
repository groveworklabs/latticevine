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

Latticevine is open source under the MIT license: a Python package for the workflow and a Rust binary for the verifier, released together from one tag of this repository. Both run on one Linux or macOS machine with a local PostgreSQL in a container; no paid service, licence or model API is needed. There is no hosted edition.

`v1.0.0` includes:

- **The workflow:** planning, execution, verification, at most two repairs per failed check, and human review, as a LangGraph graph checkpointed to PostgreSQL. A plan lists stable step IDs, prerequisites, acceptance checks and named verification commands.
  - A failed assertion goes back to execution, at most twice.
  - Exhausted repairs, changed inputs and ambiguous outcomes go to review.
  - Any answer other than a pass returns to the graph's own verification and retry limits.
- **The verifier:** the evidence ledger, the workspace inventory, the named command registry and JUnit XML reader, and a retention command that marks pruned evidence unavailable. Its read-only outputs are a status command, the Markdown handoff of at most 6 KiB, and a portable JSON evidence bundle.
- **Two approval paths:** a bundled review stub and preview tool for standalone use, and an adapter that submits the same `publish_preview` operation to Briarhedge's gateway over MCP.
- **The agent loop's seams:**
  - a scripted planner for demonstrations and fault injection;
  - a local model adapter that runs a model through a command the user supplies;
  - a named and versioned setting for how a failed check is returned to the agent;
  - an attempt record for Twinseed.
- **The proof:**
  - the restart matrix, which interrupts every durable commit across at least 200 seeded scripted sessions;
  - the comparison of scoped reuse with full verification over 100 seeded mutations;
  - the demo on the pinned Parcel Desk application with its nickname fixture.
- **What is published:** the graph's execution history, a scrubbed example handoff, a visual comparison of clean, interrupted and stale states, the workflow diagram, the restart matrix's results, and a Compose profile.

The road to `v1.0.0` follows the flagship build guide. The first version stands alone on a pinned tag of `parcel-desk`. The agent loop, the local model adapter, the failed-check setting, the status command and the gateway adapter come next, before the first real path through Briarhedge. No message or schema is frozen until Twinseed's six cases pass against the real adapters, and Latticevine is released after Briarhedge and before Twinseed.

After `v1.0.0`, each extension attaches through one optional hook, added in a minor release: Glass Canopy's trace context on each tool call, and Rootloom's starting context packet through a configured command. Latticevine never depends on an extension.

## Guarantees

These six hold in every release. Each has a test in the restart matrix or the verifier's own suite, and a reviewer can check each on a pull request.

1. **Only the ledger marks a step verified.** A step is verified only while it holds a complete passing report for its current inputs. A checkpoint, a note, an exit code or an agent's claim never marks it verified. A check that executed none of its required cases, wrote no report, or ran while any of its inputs changed is not a pass.
2. **An interrupted outcome stays unknown.** A check that started and never finished is inconclusive: never passed, never failed. A side effect that Latticevine dispatched under an operation ID, and whose outcome it cannot confirm, stops the workflow for a human instead of being retried blindly.
3. **Evidence goes stale conservatively and says why.**
   - Any change to an input of a check makes its evidence stale and blocks the steps that depend on it until they are verified again.
   - The ledger names the input that changed and, for the workspace, the files.
   - Whole-workspace verification is the default. Scoped reuse applies only through a declared dependency map, and is turned off if it ever misses a failing change.
   - Earlier reports stay readable with their original digests until retention prunes them. A pruned report stays listed, with its digest, as unavailable.
4. **An approval applies to one exact patch, and one approved operation writes at most one preview.**
   - An operation ID is durable before any side effect and is reused for every retry and for the call after approval.
   - Before writing, the preview's writer asks the verifier again and requires the approved patch digest and a current pass.
   - The writer keeps the operation ID atomically with the preview. A changed patch digest expires the proposal, a rejection is final for that operation, and no preview is ever written after a denial.
   - A resume value tells the workflow that a decision exists; it is never the decision.
5. **Recovery and inspection never change the source tree.**
   - From a restart until the graph's next agent action, every file in the checkout stays byte for byte as it was, including uncommitted edits and the `.git` directory.
   - Asking for the status or the handoff changes nothing in the checkout and writes no event to the ledger.
   - Repeated inspections of the same ledger and workspace give the same result.
6. **A paused thread resumes only under a graph that can read it.** Every checkpoint records the graph version that wrote it. Latticevine refuses to resume a thread under a graph version that cannot continue it, and says which version wrote it.

## Architecture and data model

Latticevine has three parts with three stores, and each store is the only authority for one kind of fact:

- the checkpoint for where the workflow is;
- the ledger for what was checked against which inputs;
- the preview's own store for what was decided and whether the preview was written.

No operation writes two of them in one transaction. Every write that crosses from the workflow to another store carries an ID that was checkpointed before the call. A repeated call returns the stored result and writes nothing.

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
    Tool -- "status" --> Ver
    Gw --> BH["Briarhedge gateway"]
    BH -- "status" --> Ver
    Graph --> PG[("PostgreSQL<br>checkpoints")]
    Ver --> Ledger[("SQLite ledger and<br>attempt directories")]
    Ver -- "reads, runs named checks" --> WS["Agent's checkout"]
    Tool --> TDB[("Preview store")]
```

- **The workflow** (`latticevine`, Python) owns the graph: plan, execute, verify, repair, propose, review and dispatch. It runs with `durability="sync"`.
  - It mints each operation ID in its own node, so the ID is checkpointed before any side effect, and it persists each proposal in its own node before `interrupt()`.
  - It applies an agent's edit only when the workspace still matches the edit's expected starting digest, and otherwise routes to review.
  - After any restart it asks the verifier for the current state of the checkout before it lets the graph act.
  - One resume function, used by the command line, scripts and the Twinseed adapter, is the only way to resume a thread.
- **The verifier** (`latticevine-verifier`, Rust) owns the evidence and is the only writer of the ledger.
  - It inventories the checkout and runs named checks. The fixture's checks run from outside the checkout.
  - It reads the checks' JUnit XML reports, one test case per named check, as `parcel-desk` settles.
  - It answers read-only questions: the status, the handoff and the evidence bundle.
  - It never writes to the checkout, its Git index or its `.git` directory.
- **The bundled preview tool and review stub** (Python) stand in for Briarhedge when Latticevine runs alone.
  - They keep their own store and follow the gateway's dispatch rule.
  - They publish the same read-only listing as the gateway.
  - With Briarhedge, the gateway owns approval and the preview, and the verifier still owns the evidence.
- **PostgreSQL** holds LangGraph's checkpoints and nothing else. The verifier and the preview tool never use it.

### The checkout

- **Standalone, the driver prepares the checkout.** It exports `parcel-desk`'s `app/` at the pinned tag into a new directory, initialises a Git repository there, and commits the export as the base commit. In a Twinseed run, Twinseed builds the checkout and its starting commit.
- **A thread is one feature in one checkout.** Each Twinseed run gets its own fresh checkout, and so its own thread. Latticevine mints the thread ID and records the run and task IDs with it.
- **The ledger for a checkout** is found from the checkout's real path, or named explicitly. It lives outside the checkout, on the same machine and operating system as every process that reads it.

### The ledger

The ledger is an append-only table of events, each with a sequence number, a time, a kind and its digests. Updates and deletions are refused. Each kind matches a row of the brief's evidence rules:

| Event | Records | Effect on the next session |
| :--- | :--- | :--- |
| Plan accepted | Thread ID, plan digest, ordered step IDs and dependency edges | Rejects cycles and unknown prerequisites |
| Step started | Session ID, base commit and starting workspace digest | Identifies the last active objective |
| Progress saved | A bounded note, relevant paths and an unresolved question | Carried as the author's claim, apart from verified facts |
| Check started | Attempt ID, the verification key and each of its ingredients' digests | With no completion event, the check was interrupted |
| Check finished | Exit status, case IDs and outcomes, report digest, and the verification key recomputed after the run | Accepted only as a complete passing report for unchanged inputs |
| Review requested | Operation ID, patch digest and evidence references | The recorded decision is checked against current inputs before acting |
| Session resumed | Workspace inventory and the reasons any evidence is stale | Shows the earliest eligible step and any uncommitted changes |

- **The plan is accepted before the workflow first runs,** so the ledger records that a thread exists even if the process dies before its first checkpoint.
- **Every write to the ledger carries a request ID** checkpointed by the workflow before the call. A repeated request returns the recorded result and writes nothing. Repeating a check that already finished returns that attempt.
- **The verification key** is a SHA-256 digest over:
  - the plan digest and the step;
  - the command's name and version;
  - the toolchain fingerprint, including the Git version;
  - the lockfile digest, and the pinned `parcel-desk` tag and commit with the files of the clone the checks run from;
  - the verifier's configuration and the declared environment variables;
  - the workspace digest.

  Each ingredient's digest is recorded too, so a stale result names what changed.
- **The workspace digest** covers every tracked file, and every untracked file that no `.gitignore` inside the checkout excludes, less a fixed exclusion list in the verifier's configuration. Each file counts by its path, mode and the SHA-256 of its bytes, and a missing tracked file counts as a deletion. The per-file manifest is kept with each attempt.
- **A check runs on exactly the files its key covers.** The verifier copies the eligible files into the attempt's directory as it digests them, and the check runs on that copy, never on the checkout. A file that the checkout's own `.gitignore` or the exclusion list leaves out is neither an input nor visible to a check, so changing it never affects evidence.
- **Each attempt writes into its own new directory** outside the checkout: the JUnit report, the log, the copy of the eligible files the check ran on, and the digests. A report that is missing, changed, or names other cases than the check requires is refused.
- **One check runs at a time per checkout.** A check holds a lock beside the ledger for as long as any of its processes runs. A check that started, never finished and holds no lock was interrupted; one that still holds the lock is running. The status answers `inconclusive` for both.
- **The status command** answers in Latticevine's own status message, or in Briarhedge's `checker_response/v1` as recorded in `parcel-desk`.
  - It answers `pass` only when every plan step holds a complete passing report for the current inputs.
  - Otherwise it answers the most serious verdict across the steps: a failure first, then an interrupted or inconclusive check, then stale evidence, then missing evidence.
  - The patch is the binary-safe diff of the checkout against the base commit, untracked files included.
  - The evidence digest covers the verification keys and each case's ID and outcome, never times, attempt IDs or report bytes, so a rerun on unchanged files gives the same value.
- **The handoff** is Markdown of at most 6 KiB, rendered from the ledger and the workspace alone: the goal, the last reliable result, the current edits, the blocker and the next check. When it would overflow, it keeps the warnings and links to the full inventory.

### The workflow's state and the preview's store

- **A thread's checkpoints** hold:
  - the plan digest, the step IDs and the retry counters;
  - the current proposal;
  - request IDs and evidence references into the ledger;
  - the graph version.

  They hold references, never verdicts.
- **A proposal** is one operation: an operation ID, and the patch digest and evidence digest it was made for. A changed patch digest expires it. After an expiry, a new request for the same unchanged digests reuses the operation ID.
- **The bundled preview store** holds, for each operation ID:
  - the review decisions (approve or reject, the patch digest decided on, the reviewer and the time);
  - at most one preview: its ID, the patch digest, a copy of the patch, and the request digest, written in the same transaction as the preview.

  The preview is rendered from the stored copy. A retry with the same operation ID and request digest returns the stored preview; the same operation ID with another digest is refused. The listing publishes each preview's operation ID, preview ID and patch digest from these rows.
- **Identifiers:**
  - The thread ID, the operation ID and the optional trace ID are Latticevine's.
  - An operation ID is a random UUID, unique across every run, because Twinseed joins records on it.
  - A trace ID is for inspection only and never controls a retry.
  - Run and task IDs come from Twinseed or from the standalone driver.
- **The attempt record** for Twinseed follows `attempt_record/v1` as Twinseed decides it in `parcel-desk`, including the Latticevine revision, the failed-check setting and the model that ran.

## Non-goals for v1.0.0

- Reconstructing a model's private reasoning, or keeping whole conversations. The handoff replaces the transcript; it does not preserve it.
- Resolving competing branches, scheduling parallel agents, or committing a developer's work automatically. Latticevine works in one checkout with one active session.
- Judging a feature correct from a ticked box or a successful exit code alone.
- Deciding any of the five shared messages. Briarhedge and Twinseed decide them, and `parcel-desk` records them; Latticevine reads and writes them as pinned.
- Approving or writing previews when running through Briarhedge. The gateway owns both.
- Exactly-once execution of arbitrary tools. Latticevine guarantees one preview per approved operation for the tools it ships or calls with an operation ID, and stops for a human when such an outcome is unknown.
- Sandboxing the agent. Latticevine verifies what the agent changed; it does not contain what the agent can do.
- A hosted service, several machines, a shared remote ledger, or reading the ledger from a container or another host.
- Windows. Latticevine runs on Linux and macOS.
- Any extension (Sproutmill, Glass Canopy, Rootloom) before `v1.0.0`.
