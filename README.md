# Latticevine

Durable coding-agent workflows with verified handoffs: a LangGraph workflow that survives a killed worker, beside a Rust verifier that tells a claim from current evidence.

> **Status:** pre-release. The product specification, stack decision and roadmap are written; `v0.1.0` is under way: the verifier's ledger, checks, status and handoff work, and the first scripted demo interrupts a session and resumes it from the handoff (see [the interruption points](docs/interruption-points.md)). The rest of what follows is not available yet.

## Why Latticevine?

A coding agent's work outlives its session. An agent finishes a database migration, starts an API change and runs out of context; its last note says "tests green", but the passing run came before its final edits. The next session either repeats the migration or trusts an API that was never finished. And when a reviewer approves a change and the worker dies just after the preview is written, the next session cannot tell whether to write it again.

Latticevine picks the feature up without the previous chat history. It records what a check proved, for which inputs, and expires that evidence when the inputs change. It keeps every side effect under a stable operation ID, so a lost response never means a second preview. It is for harness developers who want to see and measure recovery, for the agents that resume the work, and for the reviewers who approve one exact patch. It is also the one agent loop of the Grovework Labs flagship trio, beside Briarhedge's approval gateway and Twinseed's paired evaluation.

## Architecture

```mermaid
flowchart LR
    Driver["Driver: CLI, script<br>or Twinseed adapter"] --> Graph["LangGraph workflow<br>(Python)"]
    Graph -- "versioned JSON CLI" --> Ver["Verifier<br>(Rust)"]
    Graph -- "publish_preview" --> Tool["Bundled review stub<br>and preview tool"]
    Graph -- "publish_preview over MCP" --> BH["Briarhedge gateway"]
    BH -- "status" --> Ver
    Graph --> PG[("PostgreSQL<br>checkpoints")]
    Ver --> Ledger[("SQLite evidence ledger")]
    Ver -- "reads, runs named checks" --> WS["Agent's checkout of<br>Parcel Desk"]
```

The workflow decides what happens next and checkpoints its position to PostgreSQL. The verifier is the only judge of what is verified: it inventories the agent's checkout without writing to it, runs named checks, and keeps an append-only ledger of what was checked against which inputs. Previews go through the bundled tool when Latticevine runs alone, or through Briarhedge's gateway, which asks the verifier's status command for the evidence. The data model and the guarantees are in [docs/PRODUCT.md](docs/PRODUCT.md).

## Core capabilities (`v1.0.0` scope)

These are what `v1.0.0` will do; none exists yet.

- **Resume without chat history:** a fresh process will find the first unfinished step, any interrupted check, and the reason any finished step needs attention again, from a handoff of at most 6 KiB.
- **Evidence that expires:** a step will count as verified only while it holds a complete passing report for its current inputs, and any change to an input will make that evidence stale and say why.
- **Durable human review:** the workflow will pause for a reviewer, survive a restart, and apply an approval only to the exact patch approved.
- **One preview per approved operation:** a response lost after the preview is written will be recovered under the same operation ID, never written twice.
- **The trio's seams:** a read-only status command answering Briarhedge's checker response, an MCP adapter for Briarhedge's gateway, a local model adapter, a versioned failed-check setting, and an attempt record for Twinseed.
- **Published proof:** a restart matrix that interrupts every durable commit across at least 200 seeded scripted sessions, and a comparison of scoped evidence reuse with full verification.

## Tech stack

Python 3.12+ with LangGraph for the workflow, checkpointed to PostgreSQL 18; a Rust verifier with a SQLite evidence ledger (rusqlite), clap, serde and schemars; Git for the workspace inventory; and the MCP Python SDK for the Briarhedge adapter. The workflow ships as a Python package that pins the verifier's wheel, built with maturin. The reasons are in [ADR-0001](docs/adr/0001-langgraph-workflow-beside-rust-verifier-with-sqlite-ledger.md).

## Checkpoints on PostgreSQL

The release workflow keeps its checkpoints in PostgreSQL 18. The first scripted demo needs no database: without a URL, `latticevine run` and `latticevine resume` keep them in a SQLite file in their working directory.

`compose.yaml`'s `postgres` profile runs PostgreSQL 18 with its data in a named volume, so the data survives recreating the container. Any container engine runs it. Docker Desktop needs a paid subscription for professional use in larger organisations, so on macOS use a free one:

- **Colima:** `brew install colima docker docker-compose`, follow Homebrew's note on where Docker finds the Compose plugin, then `colima start`.
- **Podman:** `brew install podman docker-compose`, then `podman machine init` and `podman machine start`, and use `podman compose` wherever these steps say `docker compose`.

Then choose a password and start the database:

```bash
export PGPASSWORD="$(openssl rand -hex 16)"
docker compose --profile postgres up --detach --wait
export LATTICEVINE_CHECKPOINT_URL=postgresql://latticevine@127.0.0.1:5432/latticevine
```

`latticevine run` and `latticevine resume` then checkpoint there; `--checkpoints URL` names any other PostgreSQL 18 database.

## Documentation

- [Product specification](docs/PRODUCT.md)
- [Roadmap to `v1.0.0`](docs/ROADMAP.md)
- [Stack decision (ADR-0001)](docs/adr/0001-langgraph-workflow-beside-rust-verifier-with-sqlite-ledger.md)
- [Agent guide](AGENTS.md)
- [Contributing](CONTRIBUTING.md) and [security policy](SECURITY.md)

## License

MIT. See [LICENSE](LICENSE).
