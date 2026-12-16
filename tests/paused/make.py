"""Write the database of threads this graph version pauses, for CI to resume
under every later version that declares it resumable.

    uv run python tests/paused/make.py

Each thread runs the nickname plan in a fresh checkout of the pinned
parcel-desk tag and pauses before the first run of one node, so every node
the graph can stop at has a thread paused there. The thread waiting for
review fails its check with no repair to make. Run it once per graph version,
from the release that introduces it: a version's database is never rewritten.
"""

import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from latticevine import parcel_desk, workflow
from latticevine.planner import ScriptedPlanner

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
NODES = ("select", "propose", "execute", "prepare", "verify", "review")


def main() -> None:
    target = HERE / f"graph-{workflow.GRAPH_VERSION}.sqlite"
    if target.exists():
        raise SystemExit(f"{target.name} exists: a version's paused threads are kept")
    os.environ["UV_OFFLINE"] = "1"
    os.environ.pop("LATTICEVINE_CHECKPOINT_URL", None)
    with tempfile.TemporaryDirectory() as scratch:
        root = Path(scratch)
        for node in NODES:
            checkout = root / node / "app"
            base = parcel_desk.checkout(ROOT / ".parcel-desk", checkout)
            planner = (
                ScriptedPlanner({}) if node == "review" else ScriptedPlanner.load()
            )
            paused = workflow.run(
                checkout,
                base,
                root / "work",
                ROOT / ".parcel-desk",
                root / node / "ledger",
                planner,
                pause_before=[node],
            )
            print(f"{paused['thread_id']} paused before {node}")
        with sqlite3.connect(root / "work" / "checkpoints.sqlite") as database:
            database.execute("VACUUM INTO ?", (str(target),))
    print(f"wrote {target.relative_to(ROOT)}", file=sys.stderr)


if __name__ == "__main__":
    main()
