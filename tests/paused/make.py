"""Write the database of threads this graph version pauses, for CI to resume
under every later version that declares it resumable.

    uv run python tests/paused/make.py

Each thread runs the nickname plan in a fresh checkout of the pinned
parcel-desk tag and pauses before the first run of one node, so every node
the graph can stop at has a thread paused there; one more waits inside the
review interrupt. The thread paused before `review` fails its check with no
repair to make, the one before `read_decision` has been given notice, and the
one before `publish` has an approval and notice. Run
it once per graph version, from the release that introduces it: a version's
database is never rewritten.
"""

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from latticevine import parcel_desk, preview, workflow
from latticevine.planner import ScriptedPlanner

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
NODES = (
    "select",
    "propose",
    "execute",
    "prepare",
    "verify",
    "review",
    "mint_operation",
    "persist_proposal",
    "await_decision",
    "read_decision",
    "publish",
)
# Not a node: the thread waits inside await_decision's review interrupt.
INTERRUPT = "interrupt"


def main() -> None:
    target = HERE / f"graph-{workflow.GRAPH_VERSION}.sqlite"
    if target.exists():
        raise SystemExit(f"{target.name} exists: a version's paused threads are kept")
    os.environ["UV_OFFLINE"] = "1"
    os.environ.pop("LATTICEVINE_CHECKPOINT_URL", None)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        for node in (*NODES, INTERRUPT):
            checkout = root / node / "app"
            base = parcel_desk.checkout(ROOT / ".parcel-desk", checkout)
            planner = (
                ScriptedPlanner({}) if node == "review" else ScriptedPlanner.load()
            )
            # A run pauses at the interrupt by itself; read_decision follows a
            # notice, and publish an approval, so their threads are resumed.
            first = [] if node in (INTERRUPT, "read_decision", "publish") else [node]
            where = (checkout, base, root / "work")
            ledger = root / node / "ledger"
            paused = workflow.run(
                *where, ROOT / ".parcel-desk", ledger, planner, pause_before=first
            )
            if node == "publish":
                proposal = paused.get("proposal")
                assert proposal is not None
                preview.record_decision(
                    root / "work" / "previews.sqlite",
                    proposal["operation_id"],
                    proposal["patch_digest"],
                    "approve",
                    "make.py",
                )
            if node in ("read_decision", "publish"):
                _, paused = workflow.resume(*where, ledger, pause_before=[node])
            print(f"{paused['thread_id']} paused at {node}")
        with sqlite3.connect(root / "work" / "checkpoints.sqlite") as database:
            # Resuming needs each thread's latest checkpoint and its writes
            # alone; checkpoint IDs sort by time.
            latest = (
                "(thread_id, checkpoint_ns, checkpoint_id) NOT IN (SELECT thread_id,"
                " checkpoint_ns, max(checkpoint_id) FROM checkpoints"
                " GROUP BY thread_id, checkpoint_ns)"
            )
            database.execute(f"DELETE FROM writes WHERE {latest}")
            database.execute(f"DELETE FROM checkpoints WHERE {latest}")
            database.commit()
            database.execute("VACUUM INTO ?", (str(target),))
    print(f"wrote {target.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
