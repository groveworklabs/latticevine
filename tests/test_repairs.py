"""A failed check goes back to execution for a repair at most twice; then, or
with changed inputs, an ambiguous outcome or no repair to make, it goes to
review. The retry counters are in the graph's state and survive a restart."""

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest

from latticevine import checkpoints, parcel_desk, workflow
from latticevine.planner import Replacement, ScriptedPlanner

TO_ORDER = (
    "def to_order(row: tuple[str, str, str, str, str, str, str | None, str | None])"
    " -> Order:\n"
)
# The storage step made badly, then repaired badly, then repaired again: the
# store check fails on the base, after the first edit and after `#1`.
FAILING = f"""
[[store-nickname]]
path = "src/parcel_desk/migrations/0004_collection_nickname.sql"
old = ""
new = '''
ALTER TABLE orders ADD COLUMN nickname TEXT;
'''

[["store-nickname#1"]]
path = "src/parcel_desk/orders.py"
old = '''
{TO_ORDER}'''
new = '''
def set_nickname(connection: sqlite3.Connection, order_id: str, nickname: str) -> None:
    \"\"\"Accept a nickname, and lose it.\"\"\"


def get_nickname(connection: sqlite3.Connection, order_id: str) -> str | None:
    return None


{TO_ORDER}'''
"""
STILL_BROKEN = """
[["store-nickname#2"]]
path = "src/parcel_desk/orders.py"
old = '''
    return None
'''
new = '''
    return None  # still lost
'''
"""
FIXED = """
[["store-nickname#2"]]
path = "src/parcel_desk/orders.py"
old = '''
    \"\"\"Accept a nickname, and lose it.\"\"\"


def get_nickname(connection: sqlite3.Connection, order_id: str) -> str | None:
    return None
'''
new = '''
    \"\"\"Store an order's collection nickname, replacing any earlier one.\"\"\"
    get_order(connection, order_id)
    connection.execute(
        "UPDATE orders SET nickname = ? WHERE order_id = ?", (nickname, order_id)
    )


def get_nickname(connection: sqlite3.Connection, order_id: str) -> str | None:
    get_order(connection, order_id)
    row = connection.execute(
        "SELECT nickname FROM orders WHERE order_id = ?", (order_id,)
    ).fetchone()
    nickname: str | None = row[0]
    return nickname
'''
"""
KEY = "store-nickname/store-nickname"


def planner(tmp_path: Path, *edits: str) -> tuple[Path, ScriptedPlanner]:
    path = tmp_path / "edits.toml"
    path.write_text("".join(edits))
    return path, ScriptedPlanner.load(path)


def base(checkout: Path) -> str:
    return parcel_desk.git("rev-parse", "HEAD", cwd=checkout).decode().strip()


# The routing, from each state the verifier can give the next check.
EDITS: dict[str, list[Replacement]] = {"s": [], "s#1": []}


@pytest.mark.parametrize(
    ("applied", "check", "failures", "goto", "outcome"),
    [
        ([], "missing", 0, "propose", "s"),
        (["s"], "missing", 0, "prepare", None),
        (["s"], "stale", 0, "prepare", None),
        (["s"], "interrupted", 0, "prepare", None),
        (["s"], "failed", 1, "propose", "s#1"),
        (["s", "s#1"], "failed", 2, "review", "has no repair"),
        (["s"], "failed", 3, "review", "failed 3 times in a row"),
        (["s"], ("inconclusive", ["inputs_changed"]), 0, "review", "inputs changed"),
        (["s"], ("inconclusive", ["no_report"]), 0, "review", "ambiguous"),
        (["s"], "running", 0, "review", "is running"),
    ],
)
def test_every_answer_but_a_pass_stays_within_the_graphs_limits(
    applied: list[str],
    check: str | tuple[str, list[str]],
    failures: int,
    goto: str,
    outcome: str | None,
) -> None:
    state, reasons = (check, []) if isinstance(check, str) else check
    found = {"state": state, "attempt_id": "a", "reasons": reasons}
    counts = {"s/c": [f"a{n}" for n in range(failures)]}
    graph: Any = {"applied": applied}

    went, update = workflow.route(
        graph, ScriptedPlanner(dict(EDITS)), "s", "c", found, counts
    )

    assert went == goto
    if goto == "propose":
        assert update["planned"] == outcome
    if goto == "review":
        assert outcome is not None and outcome in str(update["review"])


def test_a_failure_counts_once_and_a_pass_clears_it() -> None:
    def status(state: str, attempt: str) -> dict[str, Any]:
        check = {"check": "c", "state": state, "attempt_id": attempt}
        return {"steps": [{"step": "s", "checks": [check]}]}

    counts = workflow.counted({}, status("failed", "a1"))
    counts = workflow.counted(counts, status("failed", "a1"))  # seen again
    counts = workflow.counted(counts, status("stale", "a1"))
    counts = workflow.counted(counts, status("failed", "a2"))
    assert counts == {"s/c": ["a1", "a2"]}
    assert workflow.counted(counts, status("verified", "a3")) == {}


def test_a_third_failure_in_a_row_goes_to_review(
    pinned_clone: Path, checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    _, broken = planner(tmp_path, FAILING, STILL_BROKEN)

    final = workflow.run(
        checkout,
        base(checkout),
        tmp_path / "work",
        pinned_clone,
        tmp_path / "ledger",
        broken,
    )

    assert final["review"] == (
        "check store-nickname for step store-nickname failed 3 times in a row: "
        "its 2 repairs are exhausted"
    )
    assert final["applied"] == [
        "store-nickname",
        "store-nickname#1",
        "store-nickname#2",
    ]
    assert final["failures"][KEY] == final["attempts"]
    assert len(final["attempts"]) == 3


def test_a_second_repair_that_passes_lets_the_plan_go_on(
    pinned_clone: Path, checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    _, repaired = planner(tmp_path, FAILING, FIXED)
    nickname = ScriptedPlanner.load()
    edits = repaired.edits | {
        step: nickname.edits[step] for step in ("return-nickname", "show-nickname")
    }

    final = workflow.run(
        checkout,
        base(checkout),
        tmp_path / "work",
        pinned_clone,
        tmp_path / "ledger",
        ScriptedPlanner(edits),
    )

    assert final["review"] is None
    assert final["failures"] == {}  # the pass cleared the two failures
    assert final["applied"][:3] == [
        "store-nickname",
        "store-nickname#1",
        "store-nickname#2",
    ]


def test_the_retry_counters_survive_a_restart(
    pinned_clone: Path, checkout: Path, tmp_path: Path
) -> None:
    edits, _ = planner(tmp_path, FAILING, STILL_BROKEN)
    workdir = tmp_path / "work"
    where = ["--base", base(checkout), "--workdir", str(workdir)]
    where += ["--ledger", str(tmp_path / "ledger"), "--edits", str(edits)]
    environment = os.environ | {"UV_OFFLINE": "1"}
    for name in ("LATTICEVINE_CRASH", "LATTICEVINE_CHECKPOINT_URL"):
        environment.pop(name, None)

    def latticevine(*args: str, crash: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["latticevine", *args],
            env=environment | ({"LATTICEVINE_CRASH": crash} if crash else {}),
            capture_output=True,
            text=True,
            timeout=50,
            start_new_session=True,
            check=False,
        )

    def counters() -> list[str]:
        with checkpoints.connect(workdir) as saver:
            [latest, *_] = saver.list(None)
        found: list[str] = latest.checkpoint["channel_values"]["failures"][KEY]
        return found

    # Stopped once the second repair is saved: two failures counted so far.
    a = latticevine(
        "run",
        str(checkout),
        *where,
        "--parcel-desk",
        str(pinned_clone),
        crash="after:checkpoint:execute:3",
    )
    assert a.returncode == -9, a.stdout + a.stderr
    assert len(counters()) == 2

    b = latticevine("resume", str(checkout), *where)

    assert b.returncode == 3, b.stdout + b.stderr
    assert b.stdout.endswith(
        "review: check store-nickname for step store-nickname failed 3 times in a "
        "row: its 2 repairs are exhausted\n"
    )
    assert len(counters()) == 3
