"""Session A runs the nickname plan and is stopped at one of six interruption
points; session B, a fresh process, resumes from the handoff. Each point's
expected ledger state and handoff are in docs/interruption-points.md."""

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from verifier_replies import verifier

from latticevine import parcel_desk, workflow
from latticevine.planner import ScriptedPlanner

ROOT = Path(__file__).resolve().parent.parent
MIGRATION = "src/parcel_desk/migrations/0004_collection_nickname.sql"
STORAGE_EDIT = [("added", MIGRATION), ("modified", "src/parcel_desk/orders.py")]
API_EDIT = [*STORAGE_EDIT, ("modified", "tests/test_orders.py")]


@dataclass(frozen=True)
class Point:
    crash: str
    # The ledger after session A: each event's kind, step and verdict.
    ledger: list[tuple[str, ...]]
    next: str
    blocker: str
    edits: list[tuple[str, str]]
    last: str
    # The step of the first check session B starts.
    rerun: str


STARTED = ("check_started", "store-nickname")
PASSED = ("check_finished", "pass")
NOT_RUN = "none: the check has not run yet."
NONE = "None: no check has a complete report"
STORE_PASSED = "Check `store-nickname` for step `store-nickname` passed"

POINTS = {
    "1-plan-accepted": Point(
        "after:ledger:plan_accepted",
        [("plan_accepted",)],
        "store-nickname",
        NOT_RUN,
        [],
        NONE,
        "store-nickname",
    ),
    "2-storage-edit-saved": Point(
        "after:checkpoint:execute",
        [("plan_accepted",)],
        "store-nickname",
        NOT_RUN,
        STORAGE_EDIT,
        NONE,
        "store-nickname",
    ),
    "3-storage-check-unfinished": Point(
        "before:ledger:check_finished:store-nickname",
        [("plan_accepted",), STARTED],
        "store-nickname",
        "the check was interrupted",
        STORAGE_EDIT,
        NONE,
        "store-nickname",
    ),
    "4-storage-check-passed": Point(
        "after:ledger:check_finished:store-nickname",
        [("plan_accepted",), STARTED, PASSED],
        "return-nickname",
        NOT_RUN,
        STORAGE_EDIT,
        STORE_PASSED,
        "store-nickname",
    ),
    "5-api-edit-saved": Point(
        "after:checkpoint:execute:2",
        [("plan_accepted",), STARTED, PASSED],
        "store-nickname",
        "its evidence is stale: workspace changed",
        API_EDIT,
        NONE,
        "store-nickname",
    ),
    "6-api-check-started": Point(
        "after:ledger:check_started:return-nickname",
        [
            ("plan_accepted",),
            STARTED,
            PASSED,
            STARTED,
            PASSED,
            ("check_started", "return-nickname"),
        ],
        "return-nickname",
        "the check was interrupted",
        API_EDIT,
        STORE_PASSED,
        "return-nickname",
    ),
}


def summary(event: dict[str, Any]) -> tuple[str, ...]:
    return tuple(event[key] for key in ("kind", "step", "verdict") if key in event)


def files(directory: Path, *, git: bool) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file() and (path.relative_to(directory).parts[0] == ".git") == git
    }


def everything(directory: Path) -> dict[str, tuple[int, int, bytes | None]]:
    """Every path under directory, .git included, with its mode, its
    modification time and, for a file, its bytes: a file rewritten with the
    same bytes, or one made and removed, changes it too."""
    return {
        str(path.relative_to(directory)): (
            path.lstat().st_mode,
            path.lstat().st_mtime_ns,
            path.read_bytes() if path.is_file() and not path.is_symlink() else None,
        )
        for path in [directory, *sorted(directory.rglob("*"))]
    }


def latticevine(
    *args: str | Path, crash: str | None = None
) -> subprocess.CompletedProcess[str]:
    """The command line in a process group of its own, as a worker runs."""
    environment = os.environ | {"UV_OFFLINE": "1"}
    environment.pop("LATTICEVINE_CRASH", None)
    # The first scripted demo keeps its checkpoints in SQLite.
    environment.pop("LATTICEVINE_CHECKPOINT_URL", None)
    if crash:
        environment["LATTICEVINE_CRASH"] = crash
    return subprocess.run(
        ["latticevine", *map(str, args)],
        env=environment,
        capture_output=True,
        text=True,
        timeout=50,
        start_new_session=True,
        check=False,
    )


@pytest.mark.parametrize("name", POINTS)
def test_session_b_resumes_from_each_interruption_point(
    name: str,
    pinned_clone: Path,
    checkout: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    point = POINTS[name]
    base = parcel_desk.git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    ledger, workdir = tmp_path / "ledger", tmp_path / "work"
    where: list[str | Path] = ["--base", base, "--workdir", workdir, "--ledger", ledger]

    a = latticevine(
        "run", checkout, *where, "--parcel-desk", pinned_clone, crash=point.crash
    )

    assert a.returncode == -9, a.stdout + a.stderr  # ended abruptly by SIGKILL
    events = verifier("ledger_events/v1", "events", "--ledger", ledger)[1]["events"]
    assert [summary(event) for event in events] == point.ledger

    monkeypatch.setenv("UV_OFFLINE", "1")  # the checks' declared input, as A ran them
    inspect: list[str | Path] = ["--config", workdir / "verifier.json", "--base", base]
    handoff = verifier("handoff/v1", "handoff", *inspect, "--ledger", ledger, checkout)[
        1
    ]["markdown"]
    assert f"**Next:** run check `{point.next}` for step `{point.next}`." in handoff
    assert f"**Blocker:** {point.blocker}" in handoff
    for change, path in point.edits:
        assert f"- {change} `{path}`" in handoff
    if not point.edits:
        assert "None: the checkout matches base" in handoff
    assert point.last in handoff
    edited = files(checkout, git=False)
    git_before = files(checkout, git=True)
    stopped = everything(checkout)

    # Stop B as soon as its first edit is proposed, before it is applied.
    probe = latticevine("resume", checkout, *where, crash="after:checkpoint:propose")

    assert probe.returncode == -9, probe.stdout + probe.stderr
    # B's only session input is the handoff, which it reports before acting.
    assert probe.stdout.startswith(handoff)
    # Until its first edit, B changed nothing in the checkout, .git included.
    assert everything(checkout) == stopped

    b = latticevine("resume", checkout, *where)

    assert b.returncode == 0, b.stdout + b.stderr
    assert b.stdout.endswith("every step is verified\n")
    resumed = verifier("ledger_events/v1", "events", "--ledger", ledger)[1]["events"]
    first = next(e for e in resumed[len(events) :] if e["kind"] == "check_started")
    assert first["step"] == point.rerun
    assert files(checkout, git=True) == git_before
    # Each edit was applied once: the files are those of the three edits.
    reference = tmp_path / "reference"
    parcel_desk.checkout(pinned_clone, reference)
    planner = ScriptedPlanner.load()
    for step in workflow.CHECKS:
        planner.apply(step, reference)
    assert files(checkout, git=False) == files(reference, git=False)
    # B leaves what A edited alone when it has no edit of its own for it.
    if name in ("5-api-edit-saved", "6-api-check-started"):
        for _, path in API_EDIT:
            assert (checkout / path).read_bytes() == edited[path]


def test_resume_refuses_a_thread_another_graph_version_wrote(
    pinned_clone: Path, checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    base = parcel_desk.git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    ledger, workdir = tmp_path / "ledger", tmp_path / "work"
    a = latticevine(
        "run",
        checkout,
        "--base",
        base,
        "--workdir",
        workdir,
        "--ledger",
        ledger,
        "--parcel-desk",
        pinned_clone,
        crash="after:checkpoint:execute",
    )
    assert a.returncode == -9
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.setattr(workflow, "GRAPH_VERSION", workflow.GRAPH_VERSION + 1)

    with pytest.raises(workflow.ResumeError, match="written by graph version 1"):
        workflow.resume(checkout, base, workdir, ledger)
