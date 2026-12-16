# The brief's demonstrations

Each runs the nickname plan in a fresh checkout of the pinned parcel-desk tag, with each session a separate worker process. `make test` runs all three; CI's Linux jobs run them with their checkpoints in PostgreSQL.

| Demonstration | Run it with | What it shows |
| :--- | :--- | :--- |
| A fresh session finds the interrupted check | [docs/interruption-points.md](interruption-points.md) | Six points where session A stops, and session B resuming from the handoff alone. |
| A lost response | `uv run latticevine demo lost-response --dir <new directory> --parcel-desk .parcel-desk` | A preview written once, though the response to its first delivery is lost. |
| A stale review | `uv run latticevine demo stale-review --dir <new directory> --parcel-desk .parcel-desk` | Evidence that goes stale while a review waits, and the proposal that expires with it. |

Add `--checkpoints <URL>` to checkpoint to a PostgreSQL 18 database. Each demo prints what happens as it goes; `tests/test_demos.py` checks what it saw.

## A lost response

1. Session A runs the plan until its proposal waits for review, and stops.
2. A reviewer approves an obsolete patch: the checkout before its edits.
3. The worker restarts at the review interrupt, resumes the same thread from its checkpoints, and refuses that decision: the thread waits again.
4. The reviewer approves the exact patch.
5. The worker restarts and delivers `publish_preview`. It is killed just after the preview tool commits (`LATTICEVINE_CRASH=after:preview:publish`), so the response is lost.
6. The worker restarts and delivers `publish_preview` again, under the same operation ID. It gets back the original preview ID.

The preview store then shows two deliveries for one operation, `published` and then `returned`, and the listing holds one preview.

## A stale review

1. Session A runs the plan until its proposal waits for review.
2. Someone alters the storage step's migration while the review waits. The status marks the storage evidence stale, naming the migration, and the steps after it are blocked until they are verified again.
3. The reviewer approves the patch they were shown, which is now obsolete.
4. The worker resumes. `publish_preview` asks the verifier again: the patch has changed, so the proposal expires and nothing is written. The checks run again on the altered files, and a new operation waits for review with the new patch.

The earlier check reports stay on disk with the digests the ledger recorded.
