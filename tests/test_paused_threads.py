"""Threads paused by earlier graph versions resume under this one, through the
one public resume function; a thread from a version outside the resumable set
is refused, naming that version. tests/paused/make.py wrote each database."""

import ast
import json
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from verifier_replies import accept, fake

from latticevine import parcel_desk, preview, workflow
from latticevine.checkpoints import SqliteCheckpoints, serializer
from latticevine.planner import ScriptedPlanner

ROOT = Path(__file__).resolve().parent.parent
PAUSED = ROOT / "tests" / "paused"


def threads(database: Path) -> dict[str, dict[str, Any]]:
    """Each thread's latest checkpoint: its state, the node it waits for, and
    whether it waits inside that node's review interrupt."""
    found: dict[str, dict[str, Any]] = {}
    # A copy: the saver sets itself up on first use, which must never touch a
    # kept database.
    with tempfile.TemporaryDirectory() as scratch:
        copy = Path(scratch) / database.name
        shutil.copy(database, copy)
        return _threads(copy, found)


def _threads(
    database: Path, found: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    with closing(sqlite3.connect(database)) as connection:
        saver = SqliteCheckpoints(connection, serde=serializer())
        # list() holds the saver's lock while it yields: read it whole first.
        listed = [
            saved.config["configurable"]["thread_id"] for saved in saver.list(None)
        ]
        for thread in dict.fromkeys(listed):
            saved = saver.get_tuple({"configurable": {"thread_id": thread}})
            assert saved is not None
            values = saved.checkpoint["channel_values"]
            # A finished thread waits for no node.
            waits = next(
                (
                    k.removeprefix("branch:to:")
                    for k in values
                    if k.startswith("branch:to:")
                ),
                None,
            )
            writes = saved.pending_writes or []
            found[thread] = {
                "version": saved.metadata.get("graph_version"),
                "waits": waits,
                "interrupted": any(
                    channel == "__interrupt__" for _, channel, _ in writes
                ),
                "state": {
                    k: v
                    for k, v in values.items()
                    if k in workflow.State.__annotations__
                },
            }
    return found


def label(paused: dict[str, Any]) -> str:
    return f"{'at' if paused['interrupted'] else 'before'}-{paused['waits']}"


CASES = [
    pytest.param(database, thread, id=f"{database.stem}-{label(paused)}")
    for database in sorted(PAUSED.glob("graph-*.sqlite"))
    for thread, paused in threads(database).items()
]


def test_this_version_paused_a_thread_at_every_node_and_its_interrupt(
    tmp_path: Path,
) -> None:
    database = PAUSED / f"graph-{workflow.GRAPH_VERSION}.sqlite"
    paused = threads(database).values()
    with closing(sqlite3.connect(tmp_path / "graph.sqlite")) as connection:
        graph = workflow._build(SqliteCheckpoints(connection, serde=serializer()))
        nodes = set(graph.nodes) - {"__start__"}
    assert {label(thread) for thread in paused} == {
        f"before-{node}" for node in nodes
    } | {"at-await_decision"}
    assert {thread["version"] for thread in paused} == {workflow.GRAPH_VERSION}
    assert workflow.GRAPH_VERSION in workflow.RESUMABLE


def rebuild(
    database: Path, thread: str, clone: Path, root: Path
) -> tuple[Path, str, Path, Path]:
    """The paused thread's checkout, working directory and ledger, as they
    stood: the pinned base with the thread's applied edits, its checkpoints,
    its approval if it waits to publish, and its plan accepted under its own
    thread ID. Its checks are stand-ins that pass at once: what these tests
    prove is that this graph continues the thread, and tests elsewhere run the
    real checks."""
    paused = threads(database)[thread]
    state = paused["state"]
    checkout, workdir, ledger = root / "app", root / "work", root / "ledger"
    base = parcel_desk.checkout(clone, checkout)
    assert base == state["base"], "the pin's base commit must not change"
    planner = ScriptedPlanner.load()
    for name in state["applied"]:
        planner.apply(name, checkout)
    workdir.mkdir()
    shutil.copy(database, workdir / "checkpoints.sqlite")
    stand_ins = {check: fake("pass") for check in workflow.CHECKS}
    config = workflow.nickname_config(clone) | {"commands": stand_ins}
    (workdir / "verifier.json").write_text(json.dumps(config))
    if paused["waits"] == "publish":
        proposal = state["proposal"]
        preview.record_decision(
            workdir / "previews.sqlite",
            proposal["operation_id"],
            proposal["patch_digest"],
            "approve",
            "the test",
        )
    accept(ledger, workflow.NICKNAME_PLAN, thread_id=thread)
    return checkout, base, workdir, ledger


@pytest.mark.parametrize(("database", "thread"), CASES)
def test_a_paused_thread_resumes_under_this_graph(
    database: Path,
    thread: str,
    pinned_clone: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    version = threads(database)[thread]["version"]
    checkout, base, workdir, ledger = rebuild(database, thread, pinned_clone, tmp_path)

    if version not in workflow.RESUMABLE:
        with pytest.raises(workflow.ResumeError, match=f"graph version {version},"):
            workflow.resume(checkout, base, workdir, ledger)
        return
    _, final = workflow.resume(checkout, base, workdir, ledger)

    assert final["thread_id"] == thread
    if threads(database)[thread]["waits"] == "review":
        assert str(final["review"]).startswith("check store-nickname")
    else:
        # Every step verified, and the proposal waits for a reviewer.
        assert final["review"] is None, final["review"]
        assert final["step"] is None
        assert workflow.waiting(final)


def test_resume_stamps_its_own_version_and_keeps_the_threads_first(
    pinned_clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = PAUSED / "graph-1.sqlite"
    [thread] = [t for t, p in threads(database).items() if p["waits"] == "review"]
    checkout, base, workdir, ledger = rebuild(database, thread, pinned_clone, tmp_path)
    later = workflow.GRAPH_VERSION + 1
    monkeypatch.setattr(workflow, "GRAPH_VERSION", later)
    monkeypatch.setattr(workflow, "RESUMABLE", workflow.RESUMABLE | {later})

    _, final = workflow.resume(checkout, base, workdir, ledger)

    resumed = threads(workdir / "checkpoints.sqlite")[thread]
    assert resumed["version"] == later  # the version that wrote the latest checkpoint
    assert final["graph_version"] == 1  # the version that started the thread


def test_resume_refuses_a_version_outside_the_resumable_set(
    pinned_clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = PAUSED / "graph-1.sqlite"
    [thread] = [t for t, p in threads(database).items() if p["waits"] == "review"]
    checkout, base, workdir, ledger = rebuild(database, thread, pinned_clone, tmp_path)
    monkeypatch.setattr(workflow, "GRAPH_VERSION", 3)
    monkeypatch.setattr(workflow, "RESUMABLE", frozenset({2, 3}))
    before = (workdir / "checkpoints.sqlite").read_bytes()

    with pytest.raises(
        workflow.ResumeError,
        match=f"thread {thread} was written by graph version 1, and this graph, "
        "version 3, can continue only versions 2, 3",
    ):
        workflow.resume(checkout, base, workdir, ledger)
    assert (workdir / "checkpoints.sqlite").read_bytes() == before


def test_only_run_and_resume_invoke_the_graph() -> None:
    callers = set()
    for path in (ROOT / "src" / "latticevine").glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for node in ast.walk(function):
                if isinstance(node, ast.Attribute) and node.attr in (
                    "invoke",
                    "stream",
                ):
                    callers.add(f"{path.stem}.{function.name}")
    # run starts a thread; resume is the one way to continue one.
    assert callers == {"workflow.run", "workflow.resume"}
