Follow `AGENTS.md` at the repository root. It is the canonical guide for every coding agent in this repository.

## Quick reference

- Product specification: `docs/PRODUCT.md`; roadmap: `docs/ROADMAP.md`; stack decision: `docs/adr/0001-langgraph-workflow-beside-rust-verifier-with-sqlite-ledger.md`.
- Python LangGraph workflow (checkpoints in PostgreSQL) and a Rust verifier (SQLite ledger), joined only by the verifier's versioned JSON command line. Only the verifier writes the ledger; nothing but the agent's guarded edits writes the checkout or its `.git`; shared messages are pinned from `parcel-desk`.
- Invariants, in full in `AGENTS.md`:
  1. only the verifier says "verified";
  2. a pass needs a complete report for unchanged inputs;
  3. start and finish are separate events;
  4. an unconfirmed dispatch stops for a human;
  5. every input is in the key;
  6. eligible inputs are defined inside the checkout;
  7. the ledger is append-only;
  8. operation IDs are random UUIDs minted in their own node;
  9. a preview needs a recorded approval for that exact patch;
  10. never touch the checkout's Git state;
  11. repeated calls are harmless;
  12. graph changes keep paused threads resumable.
- Branches: `<type>/<issue-number>-<short-kebab-summary>`. Pull request titles: Conventional Commits, with an area as the scope.
- Each pull request addresses one sub-issue: `Closes #<number>` from the one that completes it, `Refs #<number>` from an earlier one.
- Verification commands: none yet; the sub-issue "Scaffold the repository, dev environment and CI" in `v0.1.0` establishes them.
