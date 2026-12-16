"""The workflow: a LangGraph graph that selects the next step from the
verifier's status, applies the planner's edit for it only on the workspace it
was proposed for, and verifies it by running the step's check.

The graph's state is plain JSON values holding references: the thread and
plan, the current step, a pending edit or request ID, and the attempts run.
Whether a step is verified is never in the state: every selection asks the
verifier again. Every run is checkpointed with `durability="sync"`, so each
node's checkpoint is durable before the next node's side effect.
"""

import json
import sqlite3
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypedDict, cast
from uuid import uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from latticevine import crash, parcel_desk
from latticevine.planner import EditError, ScriptedPlanner
from latticevine.verifier import call

# Bump with any change a paused thread could not continue under, and keep
# the state and node names compatible as LangGraph's guide asks.
GRAPH_VERSION = 1
NICKNAME_PLAN = Path(__file__).parent / "plans" / "nickname.json"
CHECKS = ("store-nickname", "return-nickname", "show-nickname")
# The longest a check may run, and the verifier's call around it.
CHECK_TIMEOUT = 600


class Edit(TypedDict):
    """An edit requested for a step, and the workspace it must start from."""

    step: str
    name: str
    expected_digest: str


class State(TypedDict):
    graph_version: int
    thread_id: str
    plan_digest: str
    base: str
    step: str | None
    check: str | None
    edit: Edit | None
    applied: list[str]
    request_id: str | None
    attempts: list[str]
    review: str | None


@dataclass(frozen=True)
class Context:
    """What a run needs besides its state: where things are, and the planner."""

    checkout: Path
    config: Path
    ledger: Path | None
    planner: ScriptedPlanner

    def ledger_args(self) -> list[str | Path]:
        return ["--ledger", self.ledger] if self.ledger else []


def select(
    state: State, runtime: Runtime[Context]
) -> Command[Literal["propose", "prepare", "review", "__end__"]]:
    """Ask the verifier for the next eligible step and route to it."""
    context = runtime.context
    args: list[str | Path] = ["--config", context.config, "--base", state["base"]]
    args += [*context.ledger_args(), context.checkout]
    status = call("status/v1", "status", *args, timeout=CHECK_TIMEOUT)
    following = status.get("next")
    if following is None:
        # Every step is verified.
        return Command(goto="__end__", update={"step": None, "check": None})
    step, check = following["step"], following["check"]
    [check_state] = [
        each["state"]
        for planned in status["steps"]
        if planned["step"] == step
        for each in planned["checks"]
        if each["check"] == check
    ]
    update = {"step": step, "check": check}
    edit = context.planner.edit(step)
    if edit is not None and edit not in state["applied"]:
        return Command(goto="propose", update=update)
    if check_state in ("missing", "stale", "interrupted"):
        return Command(goto="prepare", update=update)
    reason = (
        f"check {check} for step {step} is {check_state}, and the planner has no "
        "further edit for it"
    )
    return Command(goto="review", update=update | {"review": reason})


def propose(state: State, runtime: Runtime[Context]) -> dict[str, Edit]:
    """Record the planner's edit with the workspace digest it starts from."""
    step = state["step"]
    assert step is not None
    name = runtime.context.planner.edit(step)
    assert name is not None
    digest = workspace_digest(state, runtime.context)
    return {"edit": {"step": step, "name": name, "expected_digest": digest}}


def execute(
    state: State, runtime: Runtime[Context]
) -> Command[Literal["select", "review"]]:
    """Apply the edit only on the workspace it was proposed for. A rerun after
    a crash finds another workspace, and routes to review instead of applying
    the edit twice. Then select again: an edit makes earlier evidence stale,
    and those checks run before the edited step's own."""
    edit = state["edit"]
    assert edit is not None
    found = workspace_digest(state, runtime.context)
    if found != edit["expected_digest"]:
        reason = (
            f"the workspace changed since edit {edit['name']} was proposed for step "
            f"{edit['step']}: expected {edit['expected_digest']}, found {found}"
        )
        return Command(goto="review", update={"review": reason})
    try:
        runtime.context.planner.apply(edit["name"], runtime.context.checkout)
    except EditError as error:
        return Command(goto="review", update={"review": str(error)})
    applied = [*state["applied"], edit["name"]]
    return Command(goto="select", update={"edit": None, "applied": applied})


def prepare(state: State) -> dict[str, str]:
    """Mint the check's request ID, checkpointed before the verifier sees it."""
    return {"request_id": str(uuid4())}


def verify(state: State, runtime: Runtime[Context]) -> dict[str, object]:
    """Run the step's check under the checkpointed request ID. Repeating the
    request after a crash answers the attempt it started."""
    context = runtime.context
    request_id, step, check = state["request_id"], state["step"], state["check"]
    assert request_id is not None and step is not None and check is not None
    args: list[str | Path] = ["--request-id", request_id, "--config", context.config]
    args += ["--step", step, "--check", check, *context.ledger_args(), context.checkout]
    attempt = call("check_attempt/v1", "run-check", *args, timeout=CHECK_TIMEOUT + 120)
    attempts = [*state["attempts"], attempt["started"]["attempt_id"]]
    return {"request_id": None, "attempts": attempts}


def review(state: State) -> dict[str, object]:
    """Stop for a person: `review` says why."""
    return {}


def workspace_digest(state: State, context: Context) -> str:
    args: list[str | Path] = ["--config", context.config, "--base", state["base"]]
    inventory = call("inventory/v1", "inventory", *args, context.checkout)
    digest: str = inventory["workspace_digest"]
    return digest


def build(checkpointer: SqliteSaver) -> CompiledStateGraph[State, Context]:
    graph = StateGraph(State, context_schema=Context)
    graph.add_node("select", select)
    graph.add_node("propose", propose)
    graph.add_node("execute", execute)
    graph.add_node("prepare", prepare)
    graph.add_node("verify", verify)
    graph.add_node("review", review)
    graph.add_edge(START, "select")
    graph.add_edge("propose", "execute")
    graph.add_edge("prepare", "verify")
    graph.add_edge("verify", "select")
    graph.add_edge("review", END)
    return graph.compile(checkpointer=checkpointer)


class Saver(SqliteSaver):
    """The SqliteSaver, with the restart harness's crash points around the
    save of each node's writes."""

    def put_writes(
        self,
        config: RunnableConfig,
        writes: Sequence[tuple[str, Any]],
        task_id: str,
        task_path: str = "",
    ) -> None:
        # A node's task path reads "~__pregel_pull, <node>".
        node = task_path.rpartition(", ")[2]
        crash.checkpoint("before", node)
        super().put_writes(config, writes, task_id, task_path)
        crash.checkpoint("after", node)


@contextmanager
def checkpointer(path: Path) -> Iterator[Saver]:
    """A Saver whose serializer loads nothing but plain values: the state
    holds no other type."""
    with closing(sqlite3.connect(path, check_same_thread=False)) as connection:
        serde = JsonPlusSerializer(allowed_msgpack_modules=None)
        yield Saver(connection, serde=serde)


def nickname_config(clone: Path) -> dict[str, object]:
    """The verifier's configuration for the nickname plan's checks, run from
    the pinned parcel-desk clone."""
    # Absolute: each check runs from its own attempt directory.
    runner = clone.resolve() / "fixtures" / "nickname" / "run_check.py"
    commands = {
        check: {
            "version": "1",
            "argv": [sys.executable, str(runner), check, "{checkout}", "{report}"],
            "cases": [
                f"test_{check.replace('-', '_')}::test_{check.replace('-', '_')}"
            ],
            "timeout_seconds": CHECK_TIMEOUT,
        }
        for check in CHECKS
    }
    return {
        "message": "verifier_config/v1",
        "exclude": [".venv/", "__pycache__/"],
        "lockfile": "uv.lock",
        "parcel_desk": {"tag": parcel_desk.TAG, "commit": parcel_desk.COMMIT},
        "environment": ["PATH", "HOME", "UV_CACHE_DIR", "UV_OFFLINE"],
        "toolchain": [[sys.executable, "--version"], ["uv", "--version"]],
        "commands": commands,
    }


class ResumeError(Exception):
    """A thread that this graph cannot continue."""


def initial(thread_id: str, plan_digest: str, base: str) -> State:
    return {
        "graph_version": GRAPH_VERSION,
        "thread_id": thread_id,
        "plan_digest": plan_digest,
        "base": base,
        "step": None,
        "check": None,
        "edit": None,
        "applied": [],
        "request_id": None,
        "attempts": [],
        "review": None,
    }


def thread(thread_id: str) -> RunnableConfig:
    """The run configuration of a thread, stamped with the graph's version."""
    return {
        "configurable": {"thread_id": thread_id},
        "metadata": {"graph_version": GRAPH_VERSION},
    }


def run(
    checkout: Path,
    base: str,
    workdir: Path,
    clone: Path,
    ledger: Path | None = None,
    planner: ScriptedPlanner | None = None,
) -> State:
    """Start a thread for the nickname plan in `checkout` and run it until
    every step is verified or a step needs review.

    The plan is accepted in the ledger, keyed by the new thread's ID, before
    the graph first runs. `workdir` keeps the verifier's configuration and the
    checkpoints; the ledger is `ledger`, or found from the checkout.
    """
    parcel_desk.verify(clone)
    workdir.mkdir(parents=True, exist_ok=True)
    config = workdir / "verifier.json"
    config.write_text(json.dumps(nickname_config(clone), indent=2) + "\n")

    thread_id = str(uuid4())
    where: list[str | Path] = (
        ["--ledger", ledger] if ledger else ["--checkout", checkout]
    )
    accepted = call(
        "plan_accepted/v1",
        *["accept-plan", "--request-id", str(uuid4()), "--thread-id", thread_id],
        *where,
        NICKNAME_PLAN,
    )
    context = Context(checkout, config, ledger, planner or ScriptedPlanner.load())
    with checkpointer(workdir / "checkpoints.sqlite") as saver:
        final = build(saver).invoke(
            initial(thread_id, accepted["plan_digest"], base),
            thread(thread_id),
            context=context,
            durability="sync",
        )
    return cast(State, final)


def resume(
    checkout: Path,
    base: str,
    workdir: Path,
    ledger: Path | None = None,
    planner: ScriptedPlanner | None = None,
    report: Callable[[str], None] = lambda handoff: None,
) -> tuple[str, State]:
    """The one way to resume a thread: from a fresh process, with the handoff
    as the session's only input.

    It renders the handoff first, read-only, and passes it to `report` before
    the thread acts, so nothing in the checkout changes before the graph's next
    action. It then continues the checkout's thread
    from its last checkpoint, or starts it if it died before its first, and
    refuses a thread that another graph version wrote. Returns the handoff and
    the state the run ended in.
    """
    config = workdir / "verifier.json"
    where: list[str | Path] = ["--ledger", ledger] if ledger else []
    args: list[str | Path] = ["--config", config, "--base", base, *where, checkout]
    handoff: str = call("handoff/v1", "handoff", *args)["markdown"]
    report(handoff)
    status = call("status/v1", "status", *args)
    thread_id = status["thread_id"]
    context = Context(checkout, config, ledger, planner or ScriptedPlanner.load())
    with checkpointer(workdir / "checkpoints.sqlite") as saver:
        saved = saver.get_tuple(thread(thread_id))
        start: State | None = None
        if saved is None:
            start = initial(thread_id, status["plan_digest"], base)
        elif saved.metadata.get("graph_version") != GRAPH_VERSION:
            raise ResumeError(
                f"thread {thread_id} was written by graph version "
                f"{saved.metadata.get('graph_version')}, and this is version "
                f"{GRAPH_VERSION}, which cannot continue it"
            )
        final = build(saver).invoke(
            start, thread(thread_id), context=context, durability="sync"
        )
    return handoff, cast(State, final)
