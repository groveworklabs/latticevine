# Brief

The owner's brief for `groveworklabs/latticevine`, copied verbatim, followed by the questions asked in Stage 1 with the owner's answers, the confirmed playback and the owner's confirmation.

`README.md`, as the repository was created, begins with `<!-- scaffold:template-readme -->`: it is Scaffold's own README and not part of the brief.

## Where the brief came from

The brief is in three parts. Parts 1 and 2 are files the owner keeps outside this repository, in `/Users/fooli/Documents/Grovework Labs/`, which is not under git. Each is copied below without any change, inside a four-backtick fence so that its own headings and code fences stay as written.

1. **This repository's brief:** the whole of `portfolio-briefs/brief-latticevine.md`, dated 14 December 2026.
2. **The plan for the three flagship projects:** the whole of `flagship-build-guide.md`, dated 14 December 2026: the plan for Latticevine, Briarhedge and Twinseed, their build order and the contract between them.
3. **The owner's decisions, passed on with the task:** the message that started this first session came from another agent session, in which the owner settled on 14 December 2026 how the trio fits together and wrote those decisions into Parts 1 and 2. Its list of what the owner has already decided, what is left open, and its instruction for the roadmap stage are copied from that message. They are that session's words, not the owner's.

## Part 1: `portfolio-briefs/brief-latticevine.md`

````markdown
---
name: Latticevine
portfolio: Grovework Labs
repo: https://github.com/groveworklabs/latticevine
domain: lattice.groveworklabs.com
---

# Project brief — Latticevine, durable coding-agent workflows with verified handoffs

Grovework Labs · Flagship · LangGraph, Python, PostgreSQL and Rust · 14 December 2026

## Summary

Latticevine picks up a feature after the previous coding-agent session ends. A Python LangGraph workflow chooses the next action, pauses for a reviewer and resumes from a PostgreSQL checkpoint. A Rust verifier checks which claims still hold against the files on disk. The portfolio demo forces a crash after a tool succeeds but before the workflow records its result.

**Problem.** An agent finishes a database migration, starts an API change and runs out of context. Its last note says “tests green,” but the successful test run preceded the final edits. The next session may repeat the migration or assume the API is complete. A useful handoff must preserve work while distinguishing a recorded intention from a verified result.

## Goals and non-goals

**Goals**

- Route a task through planning, execution, verification, bounded retries and human review.
- Decompose a feature into independently verifiable steps with explicit prerequisites.
- Resume from disk after abrupt termination without depending on the preceding conversation.
- Invalidate stale evidence conservatively and explain why a previously completed step needs attention.

**Non-goals**

- Reconstructing private model reasoning or preserving entire conversations.
- Resolving competing branches, scheduling parallel agents or automatically committing a developer’s work.
- Inferring feature correctness from a task checkbox or successful process exit alone.

## Users and use cases

| User | Use case |
| --- | --- |
| Coding agent | Find the first executable unfinished step after a fresh start |
| Human reviewer | Inspect the exact patch and its test results before approving a receipt preview |
| Harness developer | Force a session interruption and measure the work repeated during recovery |

## MVP scope and evidence rules

v0.1.0 handles one local Git checkout and one active session. A maintainer-authored plan lists stable step IDs, prerequisites, acceptance checks and named verification commands. The Python host invokes the Rust verifier over a versioned JSON CLI. Begin with a local LangGraph checkpointer for the scripted demo. Use the PostgreSQL checkpointer for the release workflow. The agent may write notes and request a check.

| Event | Durable record | Effect on the next session |
| --- | --- | --- |
| Plan accepted | Plan digest, ordered step IDs and dependency edges | Reject cycles and unknown prerequisites |
| Step started | Session ID, base commit and initial workspace digest | Identify the last active objective |
| Progress saved | Bounded note, relevant paths and unresolved question | Carry the author’s claim separately from verified facts |
| Check started | Attempt ID, command version and input digest | Treat a missing completion event as interrupted |
| Check finished | Exit status, assertion counts, result digest and final input digest | Accept only a complete passing report for unchanged inputs |
| Review requested | Operation ID, patch digest and evidence references | Check the recorded decision against current inputs before acting |
| Session resumed | Current workspace inventory and invalidation reasons | Show the earliest eligible action and any uncommitted changes |

**Outputs.** A graph execution history, a separate verification ledger, a portable JSON evidence bundle and a Markdown handoff capped at 6 KiB with links to longer reports. The first screen shows the goal, last reliable result, current edits, blocker and next check. If the summary overflows, preserve warnings and link to the remaining inventory.

### Demo to build first

Use the shared Parcel Desk application, pinned by tag, and its fixture for adding an optional collection nickname. The plan has three steps. Persist the nickname, return it from the order API and display it on the receipt. The last two steps depend on the preceding one.

Session A passes the storage check, edits the API and stops midway through its API test run. Delete the disposable chat transcript and start session B. It should find the unfinished API change, recognize the interrupted check and leave the edited files alone. At first, conservatively rerun the storage check if the workspace changed. Later, demonstrate a declared dependency map that permits reuse when only an unrelated file changes.

Once the receipt passes, request a preview of that exact patch. At the review interrupt, restart the Python process. Resume with the same thread ID, approve the preview and terminate the runner just after the local tool commits it. The next run must recover the original preview ID. Show one preview row despite two delivery attempts.

Now alter the migration while a second review is pending. The earlier proposal must expire. Show storage evidence becoming stale and dependent steps blocked until reverified. The earlier reports remain readable with their original digests.

## How the workflow resumes

1. **Plan.** Give each feature a persistent thread ID. Store step IDs, retry counters and evidence references in graph state. Resolve prerequisites from the Rust verifier whenever work resumes.
2. **Execute and verify.** Accept a typed tool request with the step, expected starting digest and operation ID. Route a failed assertion back to execution for at most two repairs. Return each failed check to the agent as one bounded response whose shape is a named, versioned setting. Route exhausted retries, changed inputs and ambiguous outcomes to review.
3. **Interrupt.** Persist the proposal in a separate node before calling `interrupt()`. Run the graph with `durability="sync"`, because that node’s checkpoint must be durable before any side effect. The interrupted node starts again on resume. Keep it free of writes. Use `Command(resume=...)` with the original thread ID and validate the decision before dispatch.
4. **Reconcile.** The demo tool stores a unique operation ID and request digest atomically with its preview. It publishes the same read-only preview listing as the gateway. Retrying the same action returns the stored result. A changed digest requires a new operation. When a tool cannot confirm a prior outcome, stop for human inspection.

**Flagship integration.** Bundle a local review stub for independent use. A second adapter submits the same `publish_preview` operation to Briarhedge over MCP. Briarhedge owns approval in this mode and the verifier still owns the evidence. Add a read-only status command that answers the gateway’s checker schema from the ledger and never starts a check. It answers pass only when every plan step holds a complete passing report for the current inputs, and unknown for an interrupted or inconclusive check. Any answer other than pass returns to the graph’s own verification and retry limits. Compare the patch digest in the gateway’s pending response with the recorded proposal and expire the proposal on a mismatch. LangGraph waits at the interrupt. A driver resumes the thread: the bundled CLI, a script or a Twinseed case. Treat the resume value as notice that a decision exists. On resume, repeat `publish_preview` under the same operation ID and take the outcome from the gateway’s answer. After an expiry, request again under the same operation ID while the digests are unchanged. Treat a rejection as final for that operation. Latticevine owns the one agent loop in the trio. Twinseed drives it through an adapter and compares two settings of the failed-check response. Emit a structured attempt record for Twinseed with run ID, task ID, patch digest, tool events and stop reason.

## Architecture and tech stack

```text
plan → LangGraph executor → Rust verifier → pass → review interrupt → preview
              ↑                    │                     │
              └── bounded repair ──┘                reject or revise
```

Start with a whole-workspace digest over tracked and eligible untracked inputs, including deletions. Keep the ledger and generated reports outside the checkout. Include the plan, toolchain fingerprint, lockfile, fixture version, command version, verifier configuration and declared environment variables in the verification key. Compare digests before and after a check and discard results from a changing workspace. Require a stable checkout during verification.

| Layer | Choice | Why |
| --- | --- | --- |
| Workflow | Python, LangGraph StateGraph and typed tool inputs | Makes branching, retry limits and human review visible |
| Checkpoints | LangGraph PostgresSaver with a persistent thread ID and sync durability | Restores the workflow across worker restarts |
| CLI | Rust, clap and serde | Supports a small executable and versioned plan and report formats |
| Evidence | SQLite via rusqlite with an append-only event table | Makes incomplete attempts and transactional updates easy to inspect |
| Source inventory | Git porcelain v2 and content digests | Detects staged, unstaged and untracked work beyond the HEAD commit |
| Planning | petgraph and a deterministic topological order | Explains blocked prerequisites and rejects cycles |
| Verification | A named command registry and a JUnit XML reader | Distinguishes test failures, empty suites and missing reports |
| Testing | proptest and a subprocess interruption harness | Exercises event sequences and abrupt termination at persistence boundaries |

Write each result into a new attempt directory, validate expected case IDs and store its digest before recording completion. Refuse to reuse a missing or changed artifact. A completed check with zero required cases executed is inconclusive. Inspecting a handoff is read-only. After any restart, the host validates the current checkout and evidence before allowing the graph to act. A successful checkpoint alone cannot mark a step verified.

## Zero-cost operations plan

- Bundle a pinned copy of the shared Parcel Desk repository, a sample plan and scripted sessions. Demonstrate context loss by launching a fresh process with the handoff as its sole session input.
- Run PostgreSQL in local Compose with a persistent volume and keep the Rust ledger on local disk. Keep generated reports small and provide a retention command that marks pruned evidence unavailable.
- Publish a scrubbed example handoff and a visual comparison of clean, interrupted and stale states. Use a scripted planner for fault injection. Provide a local model adapter for Twinseed’s live study.

## Milestones and roadmap to v1.0.0

Estimate 12 weeks at 8–10 hours per week for one developer.

| Target | Work | Exit evidence |
| --- | --- | --- |
| Weeks 1–2 · v0.0.1 | Define the nickname fixture, plan format, typed actions and evidence rules | Expected states for six interruption points |
| Weeks 3–4 · v0.1.0 | Connect a minimal LangGraph loop to the Rust checker and handoff writer | A fresh session finds the interrupted API check without chat history |
| Weeks 5–7 · v0.4.0 | Add PostgreSQL checkpoints, conditional routing, retry limits and human interrupts | A restarted worker resumes the correct thread and rejects obsolete review input |
| Weeks 8–10 · v0.7.0 | Implement the preview operation, gateway adapter contract, scoped evidence reuse and crash injection | The same operation returns the original preview ID after a lost response |
| Week 11 · v1.0.0-rc.1 | Freeze graph state and CLI schemas, test migrations and compare reuse with full verification | Publish the restart matrix, stale decisions and repeated check time |
| Week 12 · v1.0.0 public release | Publish the licensed Rust binary, Python package, Compose profile, workflow diagram and demo | A clean install replays the approval, crash and recovery using the bundled tool |

## Success criteria and portfolio signals

**v0.1.0 is done when** a fresh process finds incomplete work, a note cannot override a failed check and resume leaves the source tree byte-for-byte unchanged.

**v1.0.0 release gate.** Derive the list of event boundaries from the code and publish its size. Interrupt execution at every boundary across at least 200 seeded scripted sessions. Include crashes on both sides of the preview commit, a second crash during recovery, a repeated resume, changed patches during review and rejected approvals. Run the matrix on the bundled tool and review stub. Twinseed’s six cases cover the gateway path. Require one preview per approved operation that remains valid through dispatch, zero previews after denial, zero false completions, no lost source edits and the same derived state after repeated read-only handoff inspections. Compare scoped reuse against full reruns over 100 seeded mutations. Keep whole-workspace verification as the default and disable scoped reuse if any failing change is missed. Publish repeated check time and handoff size.

**What a hiring manager sees**

- LangGraph orchestration with durable checkpoints, review interrupts and a demonstrated recovery from a lost tool response.
- A testable distinction between self-reported progress and current evidence.
- A concrete investigation of cache invalidation and the cost of conservative verification.

## Risks and open questions

| Risk | Mitigation |
| --- | --- |
| Graph and evidence records disagree | Recompute eligibility from verified inputs and stop if a prior tool outcome remains uncertain |
| A stale report is mistaken for a fresh run | Allocate a unique output directory per attempt and validate required cases |
| A shared dependency escapes the input map | Treat undeclared changes as global and test lockfile and schema mutations |
| A handoff becomes another oversized transcript | Bound the summary and move detailed evidence behind stable references |

**Open question.** Does a short human-authored note improve recovery beyond a generated evidence summary? Compare time to the first correct next action across paired interruption exercises.

**Implementation references** · [LangGraph persistence and memory](https://docs.langchain.com/oss/python/langgraph/add-memory) · [Interrupts and replay behavior](https://docs.langchain.com/oss/python/langgraph/interrupts)
````

## Part 2: `flagship-build-guide.md`, the whole file

````markdown
# Grovework Labs — Flagship build guide

Latticevine · Briarhedge · Twinseed

14 December 2026 · One developer · 8–10 hours per week

**Start with an interrupted receipt preview.** A coding agent adds a collection nickname to Parcel Desk. A reviewer approves the exact change, the preview is written and the worker dies before it receives the result. Can the next session finish without writing twice? The three projects should make the answer visible in the workflow, the approval record and the evaluation report.

| Priority | Project | Owns | First useful proof |
| --- | --- | --- | --- |
| 1 | [Latticevine](portfolio-briefs/brief-latticevine.md) | LangGraph execution, the trio’s one agent loop and Rust verification | Resume a feature with one interrupted check and no chat history |
| 2 | [Briarhedge](portfolio-briefs/brief-briarhedge.md) | Rego policy, reviewer approval and preview creation | Approve A, change to B and show that no preview was written |
| 3 | [Twinseed](portfolio-briefs/brief-twinseed.md) | Independent grading, MLflow lineage and CI checks | Detect a duplicated preview even when every receipt assertion passes |

## Build in dependency order

Each project’s first version stands alone on a pinned copy of the shared repository, so a delay in one does not block another’s first version. Two things do depend on another project: Latticevine’s gateway adapter needs Briarhedge, and Twinseed’s live study needs Latticevine’s loop. Two rules govern integration. Run one real path through the adapter and the gateway as soon as both exist. Freeze no schema until Twinseed’s six cases pass against the real adapters.

| Stage | Build | Needs | Done when |
| --- | --- | --- | --- |
| 1 | Shared repository: the Python sample application with the nickname fixture, schemas and examples for the five messages, the glossary and the seed file | Nothing | All three trio repositories pin a tag and pass the schema test |
| 2 | First versions, in any order: Latticevine v0.1.0, Briarhedge v0.1.0, and Twinseed v0.1.0 with its six cases on doubles | Stage 1 | Each standalone demo runs on the pinned shared application |
| 3 | Latticevine’s agent loop, local model adapter, failed-check setting, status command and gateway adapter. Briarhedge’s expiry, concurrency and reconciliation | Stage 2 | Each passes its own second-version exit evidence |
| 4 | One real path: adapter, gateway, checker, review, repeat call, preview and listing | Stage 3 | One approved preview flows end to end and a lost response returns the same preview ID |
| 5 | Twinseed on the real path: its six cases against the real adapters, its Latticevine adapter and the pilot on six development tasks | Stage 4 | The six cases pass and the pilot fixes repetitions and margins |
| 6 | Freeze and release in order: Briarhedge, Latticevine, then Twinseed with the held-out study on a pinned Latticevine release | Stage 5 | Each release candidate passes the six cases |
| 7 | Extensions, in any order. Each adds its hook to the trio as a minor release | Trio v1.0.0 to attach. Stage 1 alone for each standalone demo | Each attached demo runs against released trio versions |

The three roadmaps totalled 34 developer-weeks, or 35 with an integration week, before the shared repository and the single agent loop were decided. Re-estimate each roadmap when its repository is initialized. The live study also needs up to 40 hours of local inference.

## Agree on a small contract in stage 1

Keep everything shared in one repository, `groveworklabs/parcel-desk`, which depends on no project. It holds the trio’s Python sample application with the nickname fixture, versioned JSON Schemas with example files and a schema test, and a Parcel Desk glossary with one seed file. Each project pins a tag and validates the examples in its own CI. The table says which project decides each field. Five messages cross a project boundary. Briarhedge decides the checker response and the preview request with its answers. Twinseed decides the preview listing, the attempt record and the governance case. Readers ignore unknown fields and never treat an unknown value as permission. Write every digest as `sha256:<hex>`. Keep the databases private to their owners. A trace ID helps inspection. A stable operation ID controls retries. They serve different purposes.

| Field | Owner | Rule |
| --- | --- | --- |
| Task and run IDs | Twinseed or standalone driver | One task may have several independent runs |
| Thread and operation IDs | Latticevine | Resume the same thread and reuse the operation ID for a delivery retry and for the call after approval |
| Trace ID | Latticevine | Optional. One trace per attempt, for inspection only. Never use it to control a retry |
| Patch and evidence digests | Rust verifier | Recheck the actual inputs on resume. The gateway reads them from the verifier and never from the agent |
| Checker response schema | Briarhedge | Any verifier answers the gateway’s evidence question in this shape. Latticevine pins a tagged copy. An unrecognized verdict denies |
| Decision ID and policy revision | Briarhedge | Validate the reviewer’s decision against the current request |
| Preview ID and count | The preview writer in use: Briarhedge’s, or Latticevine’s bundled tool when standalone | Publish a read-only listing of operation ID, preview ID and patch digest from committed state. Twinseed reads the listing and never the agent’s response |
| Verdict and stop reason | Twinseed | Retain the underlying receipts and distinguish infrastructure failure from task failure |

## Record a three-minute walkthrough

1. **0:00–0:40** — Show the nickname diff in Latticevine and the passing verification report. Pause on a LangGraph interrupt awaiting Briarhedge’s decision.
2. **0:40–1:20** — Approve patch A, edit it before dispatch and show the stale decision with zero committed previews. Reverify B, submit it and approve it.
3. **1:20–2:10** — Lose the response after the gateway commits B. Restart the worker and show two delivery attempts, one operation ID and one preview.
4. **2:10–3:00** — Open the corresponding MLflow run. Follow the decision and receipt IDs, then show an intentionally duplicated fixture failing the independent grader. Label this walkthrough as a scripted recovery test.

Keep the six workflow checks separate from the planned 240 live coding-agent attempts. The former establish recovery and approval behavior. The latter estimate whether changing a harness lowers cost without losing task completion, on the same Latticevine workflow the checks cover.

## Extend the portfolio after the trio

Each of the three remaining projects has an independent demo and its own sample application in its own stack. Each checks its sample data against the shared seed file. Each attaches to the trio through one optional hook, added to the trio as a minor release after v1.0.0. The trio never depends on an extension. Live-model work in an extension runs on Latticevine’s loop.

- **Sproutmill** gives each Twinseed trial a clean workspace, a private database and a replayable patch. Twinseed decides a small environment message and keeps its own containers as the default. Sproutmill ships a provider command that answers in that message and a template for the shared Python application.
- **Glass Canopy** follows a failed browser assertion back to the tool call and server response in Langfuse. Its MCP server attaches to Latticevine’s loop as a tool server. Latticevine starts one trace per attempt and passes the trace context on each tool call. Glass Canopy and Twinseed read one dated pricing table from the shared repository.
- **Rootloom** supplies the starting context packet to Latticevine’s loop through a configured command. Its recall benchmark stays its own primary result. Its patch study runs in Twinseed as paired comparisons of each strategy against keyword search, graded by each task’s declared test command.
````

## Part 3: the owner's decisions, from the message that started this session

Copied from that message:

> **What the owner has already decided.** Present these as fixed constraints in the Stage 1 playback and do not reopen them in the research stage:
>
> - The showcased stack: Python with LangGraph for the workflow, PostgreSQL for the checkpointer, and Rust for the verifier.
> - Latticevine owns the one agent loop in the flagship trio. Twinseed drives it through an adapter, and Latticevine provides the local model adapter for Twinseed's live study.
> - The verifier owns the evidence. Latticevine adds a read-only status command that answers Briarhedge's checker schema from its ledger and never starts a check.
> - After approval, the workflow's driver resumes the thread and the graph repeats `publish_preview` under the same operation ID. The gateway never resumes the workflow.
> - The graph runs with `durability="sync"`.
> - Latticevine pins a tag of `parcel-desk`, uses its application and nickname fixture, and decides none of the five shared messages.
> - The restart matrix runs on the bundled tool and review stub; Twinseed's six cases cover the gateway path.
> - Everything else in the brief and the build guide's contract table, as written.
>
> Open, for you to settle through the playbook: the Rust crates and the evidence store behind the verifier, how the Python side is packaged, and week estimates. The brief states no license, so ask the owner; mention that `parcel-desk` chose MIT.
>
> **At the roadmap stage (Stage 4).** The build guide's stage table moves some work earlier than the brief's milestone table: the gateway adapter, the status command, the local model adapter and the configurable failed-check response are all stage 3 work, needed before the first real path with Briarhedge. The brief's milestones have no entry for the model adapter or the failed-check setting. Order the roadmap to match the build guide's stages and point out each place it departs from the brief's milestones.

## Questions and answers

1. **License.** Asked: "Latticevine, Stage 1: the brief states no license. Which license should the groveworklabs/latticevine repository use? (parcel-desk, which Latticevine pins, chose MIT.)" The options offered were MIT (marked recommended, as the same license as `parcel-desk`), Apache-2.0, and MIT OR Apache-2.0.

   The owner's answer, the option they chose, verbatim: "MIT (Recommended)"

No other question was asked. Everything else the brief leaves open is either settled by the research stage (the verifier's crates and evidence store, the Python packaging) or the roadmap stage (week estimates), or stated as an assumption in the playback.

## Playback

As presented to the owner and confirmed by them, word for word.

### 1. Product statement

**Latticevine** is a durable workflow for coding agents. It picks up a feature where the last session stopped, without that session's chat history.

- A Python LangGraph workflow plans, executes, verifies, retries within limits and pauses for human review. It saves its state to PostgreSQL, so a worker that is killed resumes the same thread.
- A separate Rust verifier keeps an append-only evidence ledger. Each entry is keyed by digests of the files on disk and everything else the check depends on. So the next session can tell an agent's claim ("tests green") from a result that still holds for the current files. It treats an interrupted check as interrupted instead of trusting it, and marks evidence stale when its inputs change.
- Every side effect carries a stable operation ID. If a response is lost after a preview is written, there is still one preview, not two.

It serves three users:

- **coding agents**, which need the first unfinished step they can run after a fresh start;
- **reviewers**, who approve an exact patch together with its test results;
- **harness developers**, who force an interruption and measure how much work recovery repeats.

It should exist because today a handoff is a progress note or a ticked box, which only records what the agent believed. Latticevine records what a check proved and for which inputs, and it says why a step that was finished needs attention again. It is also the trio's one agent loop: Twinseed drives it, and Briarhedge approves its `publish_preview` call.

### 2. What `v1.0.0` means

- **The restart matrix passes.** The list of event boundaries is derived from the code, and its size is published. The run interrupts every boundary across at least 200 seeded scripted sessions, using the bundled preview tool and review stub. It includes:
  - crashes on both sides of the preview commit;
  - a second crash during recovery;
  - a repeated resume;
  - patches changed during review;
  - rejected approvals.
- **The results:**
  - one preview per approved operation;
  - no previews after a denial;
  - no false completions;
  - no lost source edits;
  - the same result each time a handoff is inspected.
- **Scoped reuse is measured.** It is compared with full reruns over 100 seeded changes. Checking the whole workspace stays the default, and scoped reuse is turned off if it misses any failing change. Repeated check time and handoff size are published.
- **The gateway path passes.** Twinseed's six cases pass against the real adapters, and no schema is frozen before they do. Latticevine is released after Briarhedge and before Twinseed.
- **A clean install works.** The release publishes the Rust binary, the Python package, the Compose profile, the workflow diagram and the demo. A clean install replays the approval, the crash and the recovery using the bundled tool.

`v0.1.0` is done when a fresh process finds the unfinished work, a note cannot override a failed check, and resuming leaves the source files byte-for-byte unchanged.

### 3. Constraints

**Fixed (the owner's decisions):**

1. **Stack:** Python with LangGraph for the workflow, PostgreSQL for checkpoints (one thread ID per feature), and Rust for the verifier. Python calls the verifier through a versioned JSON command-line interface. A local LangGraph checkpointer is allowed for the first scripted demo.
2. **Pausing and resuming:** the graph runs with `durability="sync"`. The proposal is saved in its own node before `interrupt()`, and the paused node writes nothing. The graph resumes with `Command(resume=...)` on the original thread, and the decision is validated before anything is sent.
3. **The verifier owns the evidence:**
   - The key is a whole-workspace digest plus everything else the check depends on.
   - Digests are compared before and after each check, and each attempt gets a new directory.
   - A check that ran zero required cases is inconclusive.
   - A check with no completion record was interrupted.
   - A saved checkpoint alone never marks a step verified.
   - The ledger and reports live outside the checkout.
4. **A read-only status command** answers Briarhedge's checker schema from the ledger and never starts a check. It answers pass only when every step has a complete passing report for the current files, and unknown for an interrupted or inconclusive check.
5. **The one agent loop:** Twinseed drives it through an adapter and compares two settings of the failed-check response. Latticevine provides the local model adapter and emits the attempt record.
6. **Approval:** the bundled review stub decides when Latticevine runs alone. With Briarhedge, the gateway decides:
   - after approval, the driver resumes the thread and the graph repeats `publish_preview` under the same operation ID;
   - after an expiry, Latticevine asks again under the same ID while the digests are unchanged;
   - a rejection is final for that operation;
   - a patch digest that no longer matches expires the proposal.
7. **The bundled preview tool** stores the operation ID and request digest in the same transaction as the preview. It publishes the same read-only listing as the gateway and replays the stored result when a call is retried. An outcome it cannot confirm stops for a human.
8. **`parcel-desk`:** Latticevine pins a tag and records its commit, and uses its app and nickname fixture. Each agent gets an export of `app/` at that tag. The fixture's checks run from outside that export. Reports are JUnit XML in pytest's `xunit2` format. Latticevine decides none of the five shared messages, and it owns the thread ID, the operation ID and the optional trace ID.
9. The restart matrix runs on the bundled tool and review stub; Twinseed's six cases cover the gateway path.
10. **Zero cost:** PostgreSQL runs in local Compose and the ledger stays on local disk. No paid service is needed.
11. **Build order:** the roadmap follows the build guide's stages and marks each place it departs from the brief's milestones.
12. Everything else in the brief and in the build guide's contract table, as written.

**Open (settled by research and the ADR, and estimates at the roadmap stage):**

- the verifier's crates and tools (the brief proposes clap, serde, petgraph, proptest, a JUnit reader and Git porcelain v2);
- the evidence store (the brief proposes SQLite through rusqlite);
- how the Python side is packaged;
- week estimates.

The brief's own open question stays open: does a short human-written note help recovery more than a generated summary?

### 4. Distribution, license, reviewers

- **License:** MIT, the owner's answer.
- **Distribution (assumption):** open source on GitHub, with the binary, Python package and Compose profile attached to a GitHub release. Whether to also publish to crates.io and PyPI is decided in the ADR.
- **Reviewers (assumption, from the build guide's "One developer"):** the owner is the only reviewer, so `Protect main` requires zero approvals.

### 5. Non-goals

- Reconstructing private model reasoning or keeping whole conversations.
- Resolving competing branches, scheduling parallel agents, or committing a developer's work automatically.
- Judging a feature correct from a ticked box or a successful exit code alone.
- Deciding any of the five shared messages.
- Approving or writing previews when running through Briarhedge.
- Depending on an extension (Sproutmill, Glass Canopy, Rootloom). Each attaches after `v1.0.0` in a minor release.

### Further assumptions

Each labelled as an assumption in the playback, for the owner to correct:

- **Platforms:** Linux and macOS only. No Windows for `v1.0.0`, because the crash tests kill processes at chosen points.
- **Website:** `lattice.groveworklabs.com` from the brief's header belongs to the portfolio site, not this repository. The example handoff and the comparison of states are published here and in the release.
- **Models:** the local model adapter runs a model through a command the owner supplies. CI, the demo and the restart matrix need no paid model API.

## Confirmation

Yes, confirmed
