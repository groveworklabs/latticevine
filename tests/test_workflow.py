"""The first graph drives the nickname plan through the verifier: the plan is
accepted before the graph runs, edits apply only to the workspace they were
proposed for, and every check runs under a request ID checkpointed first."""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from langgraph.graph.state import CompiledStateGraph
from verifier_replies import verifier

from latticevine import checkpoints, cli, parcel_desk, workflow
from latticevine.planner import ScriptedPlanner
from latticevine.verifier import call


@dataclass
class Run:
    """One run of the nickname plan, with what the spies saw."""

    checkout: Path
    base: str
    workdir: Path
    ledger: Path
    exit_status: int = -1
    calls: list[str] = field(default_factory=list)
    durability: list[object] = field(default_factory=list)
    # For each run-check: its request ID, and the request ID in the thread's
    # latest checkpoint when the verifier was called.
    requests: list[tuple[str, object]] = field(default_factory=list)
    thread_id: str = ""


def saved(run: Run) -> list[Any]:
    with checkpoints.connect(run.workdir) as saver:
        return list(saver.list({"configurable": {"thread_id": run.thread_id}}))


def events(run: Run) -> list[dict[str, Any]]:
    reply = verifier("ledger_events/v1", "events", "--ledger", run.ledger)[1]
    found: list[dict[str, Any]] = reply["events"]
    return found


@pytest.fixture(scope="module")
def nickname(
    pinned_clone: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Run]:
    """The nickname plan, run once through `latticevine run` with spies on."""
    root = tmp_path_factory.mktemp("nickname")
    checkout = root / "app"
    run = Run(
        checkout,
        parcel_desk.checkout(pinned_clone, checkout),
        root / "work",
        root / "ledger",
    )

    def spy_call(
        marker: str, *args: str | Path, timeout: float = 120
    ) -> dict[str, Any]:
        run.calls.append(str(args[0]))
        if args[0] == "accept-plan":
            run.thread_id = str(args[args.index("--thread-id") + 1])
        if args[0] == "run-check":
            [latest, *_] = saved(run)
            request = str(args[args.index("--request-id") + 1])
            run.requests.append(
                (request, latest.checkpoint["channel_values"]["request_id"])
            )
        return call(marker, *args, timeout=timeout)

    original = CompiledStateGraph.invoke

    def spy_invoke(self: Any, *args: Any, **kwargs: Any) -> Any:
        run.durability.append(kwargs.get("durability"))
        return original(self, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("UV_OFFLINE", "1")
        patch.delenv("LATTICEVINE_CHECKPOINT_URL", raising=False)  # SQLite here
        patch.setattr(workflow, "call", spy_call)
        patch.setattr(CompiledStateGraph, "invoke", spy_invoke)
        run.exit_status = cli.main(
            ["run", str(checkout), "--base", run.base, "--workdir", str(run.workdir)]
            + ["--ledger", str(run.ledger), "--parcel-desk", str(pinned_clone)]
        )
    yield run


def test_the_scripted_planner_drives_every_step_to_verified(
    nickname: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    # UV_OFFLINE is a declared input of the checks: without it, they are stale.
    monkeypatch.setenv("UV_OFFLINE", "1")
    assert nickname.exit_status == 0
    config = nickname.workdir / "verifier.json"
    args: list[str | Path] = ["--config", config, "--base", nickname.base]
    status = verifier(
        "status/v1", "status", *args, "--ledger", nickname.ledger, nickname.checkout
    )[1]
    assert [(s["step"], s["state"]) for s in status["steps"]] == [
        ("store-nickname", "verified"),
        ("return-nickname", "verified"),
        ("show-nickname", "verified"),
    ]
    assert "next" not in status


def test_every_run_is_sync_on_a_sqlite_saver_with_plain_json_state(
    nickname: Run,
) -> None:
    assert nickname.durability == ["sync"]
    found = saved(nickname)
    assert found
    for checkpoint in found:
        values = checkpoint.checkpoint["channel_values"]
        assert json.loads(json.dumps(values)) == values
        # Besides the state, LangGraph keeps its own channels, such as
        # `__start__` and `branch:to:select`.
        state = {k for k in values if not k.startswith("__") and ":" not in k}
        assert state <= set(workflow.State.__annotations__)
        assert checkpoint.metadata["graph_version"] == workflow.GRAPH_VERSION
    [final, *_] = found
    state = final.checkpoint["channel_values"]
    # References, never verdicts: the attempts are IDs, and no value says pass.
    assert len(state["attempts"]) == 6
    assert not {"pass", "fail", "verified"} & set(map(str, state.values()))


def test_the_plan_is_accepted_before_the_graph_runs_keyed_by_the_thread(
    nickname: Run,
) -> None:
    assert nickname.calls[0] == "accept-plan"
    first = events(nickname)[0]
    assert (first["kind"], first["thread_id"]) == ("plan_accepted", nickname.thread_id)
    [*_, oldest] = saved(nickname)
    assert oldest.config["configurable"]["thread_id"] == nickname.thread_id
    assert oldest.checkpoint["channel_values"]["__start__"]["thread_id"] == (
        nickname.thread_id
    )


def test_every_check_runs_under_a_request_id_checkpointed_first(nickname: Run) -> None:
    assert len(nickname.requests) == 6
    for request, checkpointed in nickname.requests:
        assert request == checkpointed
    assert len({request for request, _ in nickname.requests}) == 6


def test_a_crash_after_an_edit_routes_to_review_instead_of_applying_it_again(
    pinned_clone: Path, checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    base = parcel_desk.git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    ledger, workdir = tmp_path / "ledger", tmp_path / "work"
    apply = ScriptedPlanner.apply

    def crash(self: ScriptedPlanner, name: str, checkout: Path) -> None:
        apply(self, name, checkout)
        raise SystemExit("the worker died after the edit, before its checkpoint")

    monkeypatch.setattr(ScriptedPlanner, "apply", crash)
    with pytest.raises(SystemExit):
        workflow.run(checkout, base, workdir, pinned_clone, ledger)
    monkeypatch.setattr(ScriptedPlanner, "apply", apply)

    # Run the thread on from its last checkpoint, as a restarted worker would.
    _, final = workflow.resume(checkout, base, workdir, ledger)

    assert str(final["review"]).startswith(
        "the workspace changed since edit store-nickname"
    )
    orders = (checkout / "src" / "parcel_desk" / "orders.py").read_text()
    assert orders.count("def set_nickname") == 1
    assert final["applied"] == []
    # No check ran: the ledger holds the plan alone.
    assert [
        e["kind"]
        for e in verifier("ledger_events/v1", "events", "--ledger", ledger)[1]["events"]
    ] == ["plan_accepted"]


def test_a_failing_check_with_no_repair_routes_to_review(
    pinned_clone: Path, checkout: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    base = parcel_desk.git("rev-parse", "HEAD", cwd=checkout).decode().strip()

    final = workflow.run(
        checkout,
        base,
        tmp_path / "work",
        pinned_clone,
        tmp_path / "ledger",
        ScriptedPlanner({}),
    )

    assert final["review"] == (
        "check store-nickname for step store-nickname failed, and the planner "
        "has no repair for it"
    )
    assert len(final["attempts"]) == 1


def test_resume_verifies_the_clone_its_run_named_before_the_thread_acts(
    own_clone: Path, tmp_path: Path
) -> None:
    workdir = tmp_path / "work"
    workdir.mkdir()
    config = workflow.nickname_config(own_clone)
    (workdir / "verifier.json").write_text(json.dumps(config))
    runner = own_clone / "fixtures" / "nickname" / "run_check.py"
    runner.write_bytes(runner.read_bytes() + b"# changed\n")
    reported: list[str] = []

    def resume() -> None:
        workflow.resume(tmp_path / "app", "0" * 40, workdir, report=reported.append)

    with pytest.raises(
        parcel_desk.ParcelDeskError, match="differs from the pinned commit"
    ):
        resume()
    # A configuration that names no clone cannot be checked, so it is refused.
    del config["parcel_desk"]["clone"]
    (workdir / "verifier.json").write_text(json.dumps(config))
    with pytest.raises(parcel_desk.ParcelDeskError, match="names no parcel-desk clone"):
        resume()
    assert reported == []
