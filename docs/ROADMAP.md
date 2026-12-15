# `Latticevine` — Roadmap to `v1.0.0`

All work toward General Availability is tracked under the single [**`v1.0.0` GitHub Milestone**](https://github.com/groveworklabs/latticevine/milestone/1), organized into **6 vertical phases** (`v0.1.0` → `v1.0.0`) using GitHub Parent Issues (`epic`) and native Sub-Issues.

Each phase ships runnable, tested, documented software rather than disconnected horizontal layers.

```mermaid
flowchart LR
    M1["v0.1.0 (#1)\nA fresh session finds the interrupted check"] --> M2["v0.2.0 (#11)\nDurable review and one preview per approval"]
    M2 --> M3["v0.3.0 (#18)\nThe trio's seams"]
    M3 --> M4["v0.4.0 (#25)\nThe first real path through Briarhedge"]
    M4 --> M5["v0.5.0 (#29)\nThe restart matrix and scoped reuse"]
    M5 --> M6["v1.0.0 (#35)\nFreeze and release"]
```

---

## Phase 1 — `v0.1.0`: A fresh session finds the interrupted check ([#1](https://github.com/groveworklabs/latticevine/issues/1))

**Goal:** A harness developer stops session A midway through its API check on the pinned Parcel Desk nickname plan, and a fresh process with no chat history finds the unfinished API step, sees the check as interrupted and leaves the edited files alone (estimate: 6 to 7 weeks).

### Sub-Issues
- [#2](https://github.com/groveworklabs/latticevine/issues/2) — Scaffold the repository, dev environment and CI
- [#3](https://github.com/groveworklabs/latticevine/issues/3) — Pin parcel-desk and prepare the agent's checkout
- [#4](https://github.com/groveworklabs/latticevine/issues/4) — Accept a plan into the verifier
- [#5](https://github.com/groveworklabs/latticevine/issues/5) — Inventory the checkout without writing to it
- [#6](https://github.com/groveworklabs/latticevine/issues/6) — Record evidence in an append-only ledger
- [#7](https://github.com/groveworklabs/latticevine/issues/7) — Run a named check and record its attempt
- [#8](https://github.com/groveworklabs/latticevine/issues/8) — Report status and render the handoff
- [#9](https://github.com/groveworklabs/latticevine/issues/9) — Drive the nickname plan through a minimal LangGraph loop
- [#10](https://github.com/groveworklabs/latticevine/issues/10) — Interrupt session A and resume as session B

### Exit Criteria
- Session B, started as a fresh process with the handoff as its only session input, names the API step as the first eligible action and reports the API check as interrupted, not passed or failed.
- A progress note that says the tests pass does not mark a step verified while its latest complete report for the current inputs fails.
- Resuming leaves every file of the checkout, including uncommitted edits and the .git directory, byte for byte unchanged.
- Asking for status or the handoff writes no ledger event, and repeated requests on the same ledger and workspace give identical output.
- The expected ledger state and handoff for six interruption points in the nickname plan are written down and each is reproduced by a test.
- CI passes on the pinned parcel-desk tag on Python 3.12 and 3.15, Linux and macOS.

---

## Phase 2 — `v0.2.0`: Durable review and one preview per approval ([#11](https://github.com/groveworklabs/latticevine/issues/11))

**Goal:** A reviewer approves the exact receipt patch through the bundled review stub while the worker is restarted, and the resumed thread writes one preview even though the response to the first write is lost (estimate: 4 weeks).

### Sub-Issues
- [#12](https://github.com/groveworklabs/latticevine/issues/12) — Checkpoint threads to PostgreSQL
- [#13](https://github.com/groveworklabs/latticevine/issues/13) — Route failed checks through bounded repairs
- [#14](https://github.com/groveworklabs/latticevine/issues/14) — Refuse to resume a thread under an incompatible graph
- [#15](https://github.com/groveworklabs/latticevine/issues/15) — Pause for review on a persisted proposal
- [#16](https://github.com/groveworklabs/latticevine/issues/16) — Write the bundled preview once per approved operation
- [#17](https://github.com/groveworklabs/latticevine/issues/17) — Demonstrate the lost response and the stale review

### Exit Criteria
- A worker restarted at the review interrupt resumes the same thread from PostgreSQL and refuses a decision for an obsolete patch.
- After the runner is killed just after the preview tool commits, the next run recovers the original preview ID, and the listing shows one preview for two delivery attempts.
- Altering the migration while a second review is pending expires the earlier proposal, marks the storage evidence stale and blocks the dependent steps, while the earlier reports stay readable with their original digests.
- A rejected operation writes no preview, and repeating it after the rejection writes none.
- A thread paused under a graph version outside the declared resumable set is refused with the version that wrote it.

---

## Phase 3 — `v0.3.0`: The trio's seams ([#18](https://github.com/groveworklabs/latticevine/issues/18))

**Goal:** Briarhedge can ask Latticevine's status command about the current patch, and Twinseed can drive the agent loop with a local model and either failed-check setting and read its attempt record, each against doubles (estimate: 4 to 5 weeks).

### Sub-Issues
- [#19](https://github.com/groveworklabs/latticevine/issues/19) — Answer Briarhedge's checker response from the ledger
- [#20](https://github.com/groveworklabs/latticevine/issues/20) — Run the agent loop with typed actions
- [#21](https://github.com/groveworklabs/latticevine/issues/21) — Drive the loop with a local model command
- [#22](https://github.com/groveworklabs/latticevine/issues/22) — Return a failed check in a named, versioned shape
- [#23](https://github.com/groveworklabs/latticevine/issues/23) — Emit the attempt record for Twinseed
- [#24](https://github.com/groveworklabs/latticevine/issues/24) — Submit publish_preview to Briarhedge over MCP

### Exit Criteria
- For a ledger state matching each checker_response/v1 example in the pinned parcel-desk tag, the status command gives that verdict and validates against the schema, without starting a check.
- Two runs of the status command on unchanged files give the same evidence digest, even after the check is rerun.
- A scripted driver runs the nickname task through the agent loop with a local model command, once with each failed-check setting, and each run emits an attempt record that validates against the pinned attempt_record/v1.
- The Briarhedge adapter passes its tests against a gateway double for approval, rejection, expiry and a changed patch.

---

## Phase 4 — `v0.4.0`: The first real path through Briarhedge ([#25](https://github.com/groveworklabs/latticevine/issues/25))

**Goal:** One approved preview flows from Latticevine's adapter through Briarhedge's gateway and back, a lost response returns the same preview ID, and Twinseed's six cases pass against the real adapters (estimate: 2 weeks, once Briarhedge reaches build-guide stage 3).

### Sub-Issues
- [#26](https://github.com/groveworklabs/latticevine/issues/26) — Run the first real path through Briarhedge's gateway
- [#27](https://github.com/groveworklabs/latticevine/issues/27) — Move to the messages revised against the real path
- [#28](https://github.com/groveworklabs/latticevine/issues/28) — Pass Twinseed's six cases against the real adapters

### Exit Criteria
- On the real path (adapter, gateway, checker command, review, repeated call, preview and listing), one approved preview is written end to end.
- A response lost after the gateway commits the preview is recovered under the same operation ID with the same preview ID.
- Twinseed's six cases pass against Latticevine's real adapters and Briarhedge's gateway.

---

## Phase 5 — `v0.5.0`: The restart matrix and scoped reuse ([#29](https://github.com/groveworklabs/latticevine/issues/29))

**Goal:** A harness developer runs the restart matrix across every durable commit and the comparison of scoped reuse with full verification, and reads the published results (estimate: 3 to 4 weeks).

### Sub-Issues
- [#30](https://github.com/groveworklabs/latticevine/issues/30) — Crash before and after every durable commit
- [#31](https://github.com/groveworklabs/latticevine/issues/31) — Run and publish the restart matrix
- [#32](https://github.com/groveworklabs/latticevine/issues/32) — Reuse evidence through a declared dependency map
- [#33](https://github.com/groveworklabs/latticevine/issues/33) — Compare scoped reuse with full verification
- [#34](https://github.com/groveworklabs/latticevine/issues/34) — Export the evidence bundle and prune by retention

### Exit Criteria
- The list of durable commits is derived by a dry run and published with its size; every CI run crashes before and after each one, and a nightly job runs the full cross-product over at least 200 seeded sessions.
- After every recovery: one preview per approved operation, no preview after a denial, no false completion, no lost source edit and identical repeated handoffs.
- Scoped reuse is compared with full verification over 100 seeded mutations, and repeated check time and handoff size are published.
- Scoped reuse is disabled by default and stays off if the comparison found any missed failing change.

---

## Phase 6 — `v1.0.0`: Freeze and release ([#35](https://github.com/groveworklabs/latticevine/issues/35))

**Goal:** A harness developer installs the released wheels on a clean machine and replays the approval, the crash and the recovery with the bundled tool, after Briarhedge's release and before Twinseed's (estimate: 2 to 3 weeks).

### Sub-Issues
- [#36](https://github.com/groveworklabs/latticevine/issues/36) — Freeze graph state and the verifier's messages
- [#37](https://github.com/groveworklabs/latticevine/issues/37) — Build and publish the wheels and binaries
- [#38](https://github.com/groveworklabs/latticevine/issues/38) — Publish the guide, the demo and the workflow diagram
- [#39](https://github.com/groveworklabs/latticevine/issues/39) — Review the guarantees and security invariants before release
- [#40](https://github.com/groveworklabs/latticevine/issues/40) — Release v1.0.0

### Exit Criteria
- The release candidate passes Twinseed's six cases against the real adapters, and graph state and every verifier message are frozen.
- A clean install from the published wheels replays the approval, the crash and the recovery with the bundled tool by following the guide.
- The restart matrix, the reuse comparison, the workflow diagram, a scrubbed example handoff and the comparison of clean, interrupted and stale states are published.

### `v1.0.0` GA Release Checklist
- [ ] Briarhedge's v1.0.0 is released, and the pinned parcel-desk tag is the trio's v1.0.0.
- [ ] The release candidate passed Twinseed's six cases against the real adapters, and nothing frozen changed since.
- [ ] The restart matrix passed its full cross-product on the release commit, and its results are published with the boundary count.
- [ ] The reuse comparison is published, and scoped reuse is off by default.
- [ ] A clean `pip install latticevine` on Linux and on macOS replays the approval, crash and recovery with the bundled tool.
- [ ] Every wheel, binary and checksum is attached to the GitHub release, and both wheels are on PyPI.
- [ ] Every guarantee in docs/PRODUCT.md maps to a passing test, and no guarantee or security issue is open.
- [ ] The change log names every message and schema the release changes.

---

## Post-`v1.0.0` Horizons (Future)
- Glass Canopy's hook: one trace per attempt and the trace context passed on each tool call, as a minor release.
- Rootloom's hook: the starting context packet supplied through a configured command, as a minor release.
- The brief's open question: whether a short human-written note shortens recovery beyond the generated summary, measured as time to the first correct next action across paired interruption exercises.
- Power-loss testing of the ledger and checkpoints, beyond the process crashes the restart matrix covers.
- Several checkouts or concurrent sessions on one ledger.
- Windows support.
- Publishing the verifier to crates.io, if users ask for cargo install.
