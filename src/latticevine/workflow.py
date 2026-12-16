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
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, NotRequired, TypedDict, cast
from uuid import UUID, uuid4

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict

from latticevine import parcel_desk, preview
from latticevine.checkpoints import connect
from latticevine.planner import EditError, ScriptedPlanner
from latticevine.verifier import VerifierError, call

# Bump with any change a paused thread could not continue under, and keep
# the state and node names compatible as LangGraph's guide asks.
GRAPH_VERSION = 3
# The versions whose threads this graph can continue: resume refuses any other.
# tests/paused keeps a database of threads each listed version paused. Version
# 2 added the proposal and the review interrupt, and version 3 the publish
# node; earlier versions' threads continue.
RESUMABLE = frozenset({1, 2, 3})
NICKNAME_PLAN = Path(__file__).parent / "plans" / "nickname.json"
CHECKS = ("store-nickname", "return-nickname", "show-nickname")
# The longest a check may run, and the verifier's call around it.
CHECK_TIMEOUT = 600
# How many times in a row a failed check goes back to execution for a repair.
MAX_REPAIRS = 2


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
    # Added after graph version 1's first threads, so optional when read.
    # The edit select chose for propose.
    planned: NotRequired[str | None]
    # The retry counters: each step's check, as `<step>/<check>`, with the IDs
    # of its consecutive failed attempts. A pass clears them.
    failures: NotRequired[dict[str, list[str]]]
    # Added in graph version 2. The operation ID, minted in its own node.
    operation_id: NotRequired[str | None]
    # The proposal awaiting review.
    proposal: NotRequired["Proposal | None"]
    # Added in graph version 3. The preview written for the operation.
    preview_id: NotRequired[str | None]
    # The operation IDs of proposals that expired before a preview was written.
    expired: NotRequired[list[str]]


class Proposal(TypedDict):
    """One operation: its ID, and the patch and evidence it was made for."""

    operation_id: str
    patch_digest: str
    evidence_digest: str


class ReviewNotice(BaseModel):
    """The resume value at the review interrupt: notice that a decision exists
    for the operation, never the decision. Anything else is refused."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: UUID


@dataclass(frozen=True)
class Context:
    """What a run needs besides its state: where things are, and the planner."""

    checkout: Path
    config: Path
    ledger: Path | None
    planner: ScriptedPlanner
    # The bundled preview tool's store, where the review stub records decisions.
    store: Path

    def ledger_args(self) -> list[str | Path]:
        return ["--ledger", self.ledger] if self.ledger else []


def select(
    state: State, runtime: Runtime[Context]
) -> Command[Literal["propose", "prepare", "review", "mint_operation"]]:
    """Ask the verifier for the next eligible step, keep the retry counters
    from its answer, and route."""
    context = runtime.context
    args: list[str | Path] = ["--config", context.config, "--base", state["base"]]
    args += [*context.ledger_args(), context.checkout]
    status = call("status/v1", "status", *args, timeout=CHECK_TIMEOUT)
    failures = counted(state.get("failures") or {}, status)
    following = status.get("next")
    if following is None:
        # Every step is verified: propose the patch for review.
        done = {"step": None, "check": None, "failures": failures}
        return Command(goto="mint_operation", update=done)
    step, check = following["step"], following["check"]
    [found] = [
        each
        for planned in status["steps"]
        if planned["step"] == step
        for each in planned["checks"]
        if each["check"] == check
    ]
    goto, update = route(state, context.planner, step, check, found, failures)
    return Command(goto=goto, update={"step": step, "check": check} | update)


def counted(
    failures: dict[str, list[str]], status: dict[str, Any]
) -> dict[str, list[str]]:
    """The retry counters after a status: a failed check's latest attempt is
    counted once, however often it is seen, and a verified check's count is
    cleared. Other states leave a count as it was."""
    failures = {key: list(attempts) for key, attempts in failures.items()}
    for step in status["steps"]:
        for check in step["checks"]:
            key = f"{step['step']}/{check['check']}"
            if check["state"] == "verified":
                failures.pop(key, None)
            elif check["state"] == "failed":
                attempts = failures.setdefault(key, [])
                if check["attempt_id"] not in attempts:
                    attempts.append(check["attempt_id"])
    return failures


def route(
    state: State,
    planner: ScriptedPlanner,
    step: str,
    check: str,
    found: dict[str, Any],
    failures: dict[str, list[str]],
) -> tuple[Literal["propose", "prepare", "review"], dict[str, object]]:
    """Where a step goes from its check's state.

    Only a pass moves the plan on, and the verifier alone says so; every other
    answer stays within the graph's own limits. A step's first edit is made
    before its check runs. A missing, stale or interrupted check runs again. A
    failed one goes back to execution with a repair, at most `MAX_REPAIRS`
    times in a row; then, or with no repair to make, it goes to review, as do
    changed inputs, ambiguous outcomes and a check still running.
    """
    update: dict[str, object] = {"failures": failures}
    named = f"check {check} for step {step}"

    def review(reason: str) -> tuple[Literal["review"], dict[str, object]]:
        return "review", update | {"review": reason}

    first = planner.edit(step)
    if first is not None and first not in state["applied"]:
        return "propose", update | {"planned": first}
    match found["state"]:
        case "missing" | "stale" | "interrupted":
            return "prepare", update
        case "failed":
            failed = len(failures.get(f"{step}/{check}", []))
            if failed > MAX_REPAIRS:
                return review(
                    f"{named} failed {failed} times in a row: its {MAX_REPAIRS} "
                    "repairs are exhausted"
                )
            repair = planner.repair(step, state["applied"])
            if repair is None:
                return review(f"{named} failed, and the planner has no repair for it")
            return "propose", update | {"planned": repair}
        case "inconclusive" if "inputs_changed" in found["reasons"]:
            return review(f"{named} is inconclusive: its inputs changed while it ran")
        case "inconclusive":
            reasons = ", ".join(found["reasons"])
            return review(f"{named} is inconclusive ({reasons}), an ambiguous outcome")
        case other:
            return review(f"{named} is {other}")


def propose(state: State, runtime: Runtime[Context]) -> dict[str, Edit]:
    """Record the edit select chose, with the workspace digest it starts from."""
    step, name = state["step"], state.get("planned")
    assert step is not None and name is not None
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


def mint_operation(state: State) -> dict[str, str]:
    """Mint the operation ID, a random UUID, in a node of its own, so it is
    checkpointed before any side effect. It depends on no thread, run or step,
    and the agent's request never carries it. A thread keeps it once minted."""
    if state.get("operation_id"):
        return {}
    return {"operation_id": str(uuid4())}


def persist_proposal(state: State, runtime: Runtime[Context]) -> dict[str, Proposal]:
    """Persist the proposal in its own node, before the review interrupt: the
    operation, and the patch and evidence digests the verifier gives now."""
    context = runtime.context
    operation_id = state.get("operation_id")
    assert operation_id is not None
    args: list[str | Path] = ["--config", context.config, "--base", state["base"]]
    patch = call("inventory/v1", "inventory", *args, context.checkout)
    args += [*context.ledger_args(), context.checkout]
    status = call("status/v1", "status", *args, timeout=CHECK_TIMEOUT)
    proposal: Proposal = {
        "operation_id": operation_id,
        "patch_digest": patch["patch_digest"],
        "evidence_digest": status["evidence_digest"],
    }
    return {"proposal": proposal}


def await_decision(state: State) -> Command[Literal["read_decision", "await_decision"]]:
    """Pause for a reviewer. This node writes nothing: on resume LangGraph runs
    it again from the start. The resume value, refused unless it is a
    ReviewNotice, is only notice; a notice for another operation waits again."""
    proposal = state.get("proposal")
    assert proposal is not None
    notice: ReviewNotice = interrupt(dict(proposal), response_schema=ReviewNotice)
    if str(notice.operation_id) != proposal["operation_id"]:
        return Command(goto="await_decision")
    return Command(goto="read_decision")


def read_decision(
    state: State, runtime: Runtime[Context]
) -> Command[Literal["await_decision", "review", "publish"]]:
    """Take the outcome from the preview tool's store, never from the notice.
    A rejection of the operation is final; an approval counts only for the
    proposal's exact patch; with neither, the thread waits again."""
    proposal = state.get("proposal")
    assert proposal is not None
    found = preview.decision(
        runtime.context.store, proposal["operation_id"], proposal["patch_digest"]
    )
    if found is None:
        return Command(goto="await_decision")
    if found["outcome"] == "reject":
        reason = (
            f"operation {proposal['operation_id']} was rejected by "
            f"{found['reviewer']} at {found['decided_at']}: a rejection is final"
        )
        return Command(goto="review", update={"review": reason})
    return Command(goto="publish")


def publish(
    state: State, runtime: Runtime[Context]
) -> Command[Literal["select", "review", "__end__"]]:
    """Deliver publish_preview under the checkpointed operation ID; the
    preview tool decides by its dispatch rule. A written preview's ID comes
    back, also to a retry after a lost response. An expired proposal goes back
    to verification, and a new proposal gets a new operation. A refusal, or no
    answer at all, goes to review: never a retry under a new operation ID."""
    context = runtime.context
    proposal = state.get("proposal")
    assert proposal is not None
    operation = proposal["operation_id"]

    def current() -> preview.Current:
        args: list[str | Path] = ["--config", context.config, "--base", state["base"]]
        with tempfile.TemporaryDirectory() as scratch:
            copy = Path(scratch) / "patch"
            patch = call(
                "inventory/v1", "inventory", *args, "--patch-to", copy, context.checkout
            )
            args += [*context.ledger_args(), context.checkout]
            status = call("status/v1", "status", *args, timeout=CHECK_TIMEOUT)
            verified = all(step["state"] == "verified" for step in status["steps"])
            return preview.Current(verified, patch["patch_digest"], copy.read_bytes())

    try:
        outcome = preview.publish(
            context.store,
            operation,
            proposal["patch_digest"],
            proposal["evidence_digest"],
            current,
        )
    except (VerifierError, preview.PreviewError, sqlite3.Error) as error:
        reason = f"publish_preview for operation {operation} gave no answer: {error}"
        return Command(goto="review", update={"review": reason})
    match outcome:
        case preview.Published(preview_id):
            return Command(goto="__end__", update={"preview_id": preview_id})
        case preview.Expired():
            expired = [*(state.get("expired") or []), operation]
            update = {"proposal": None, "operation_id": None, "expired": expired}
            return Command(goto="select", update=update)
        case preview.Refused(reason):
            return Command(goto="review", update={"review": reason})


def waiting(final: State) -> bool:
    """Whether a run ended paused at the review interrupt."""
    return "__interrupt__" in cast(dict[str, Any], final)


def review(state: State) -> dict[str, object]:
    """Stop for a person: `review` says why."""
    return {}


def workspace_digest(state: State, context: Context) -> str:
    args: list[str | Path] = ["--config", context.config, "--base", state["base"]]
    inventory = call("inventory/v1", "inventory", *args, context.checkout)
    digest: str = inventory["workspace_digest"]
    return digest


def _build(
    checkpointer: BaseCheckpointSaver[str],
) -> CompiledStateGraph[State, Context]:
    graph = StateGraph(State, context_schema=Context)
    graph.add_node("select", select)
    graph.add_node("propose", propose)
    graph.add_node("execute", execute)
    graph.add_node("prepare", prepare)
    graph.add_node("verify", verify)
    graph.add_node("review", review)
    graph.add_node("mint_operation", mint_operation)
    graph.add_node("persist_proposal", persist_proposal)
    graph.add_node("await_decision", await_decision)
    graph.add_node("read_decision", read_decision)
    graph.add_node("publish", publish)
    graph.add_edge(START, "select")
    graph.add_edge("mint_operation", "persist_proposal")
    graph.add_edge("persist_proposal", "await_decision")
    graph.add_edge("propose", "execute")
    graph.add_edge("prepare", "verify")
    graph.add_edge("verify", "select")
    graph.add_edge("review", END)
    return graph.compile(checkpointer=checkpointer)


def nickname_config(clone: Path) -> dict[str, Any]:
    """The verifier's configuration for the nickname plan's checks, run from
    the pinned parcel-desk clone, whose files every key covers."""
    # Absolute: each check runs from its own attempt directory.
    clone = clone.resolve()
    runner = clone / "fixtures" / "nickname" / "run_check.py"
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
        "parcel_desk": {
            "tag": parcel_desk.TAG,
            "commit": parcel_desk.COMMIT,
            "clone": str(clone),
        },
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
        "planned": None,
        "failures": {},
        "operation_id": None,
        "proposal": None,
        "preview_id": None,
        "expired": [],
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
    checkpoints: str | None = None,
    pause_before: Sequence[str] = (),
) -> State:
    """Start a thread for the nickname plan in `checkout` and run it until
    every step is verified or a step needs review. With `pause_before`, it
    pauses before the first of those nodes instead, as tests/paused does.

    The plan is accepted in the ledger, keyed by the new thread's ID, before
    the graph first runs. `workdir` keeps the verifier's configuration; the
    checkpoints are in the PostgreSQL database at `checkpoints`, or else in a
    SQLite file in `workdir`. The ledger is `ledger`, or found from the
    checkout.
    """
    parcel_desk.verify(clone)
    workdir.mkdir(parents=True, exist_ok=True)
    config = workdir / "verifier.json"
    config.write_text(json.dumps(nickname_config(clone), indent=2) + "\n")

    thread_id = str(uuid4())
    # With --ledger too, the verifier refuses a ledger inside the checkout.
    where: list[str | Path] = ["--checkout", checkout]
    where += ["--ledger", ledger] if ledger else []
    accepted = call(
        "plan_accepted/v1",
        *["accept-plan", "--request-id", str(uuid4()), "--thread-id", thread_id],
        *where,
        NICKNAME_PLAN,
    )
    context = Context(
        checkout,
        config,
        ledger,
        planner or ScriptedPlanner.load(),
        workdir / "previews.sqlite",
    )
    with connect(workdir, checkpoints) as saver:
        final = _build(saver).invoke(
            initial(thread_id, accepted["plan_digest"], base),
            thread(thread_id),
            context=context,
            durability="sync",
            interrupt_before=list(pause_before) or None,
        )
    return cast(State, final)


def _clone(config: Path) -> Path:
    """The parcel-desk clone the run's configuration names."""
    try:
        clone = json.loads(config.read_text(encoding="utf-8"))["parcel_desk"]["clone"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise parcel_desk.ParcelDeskError(
            f"{config} names no parcel-desk clone to verify ({error!r}); "
            "start a new run"
        ) from None
    return Path(clone)


def resume(
    checkout: Path,
    base: str,
    workdir: Path,
    ledger: Path | None = None,
    planner: ScriptedPlanner | None = None,
    report: Callable[[str], None] = lambda handoff: None,
    checkpoints: str | None = None,
    pause_before: Sequence[str] = (),
) -> tuple[str, State]:
    """The one way to resume a thread: from a fresh process, with the handoff
    as the session's only input.

    It renders the handoff first, read-only, and passes it to `report` before
    the thread acts, so nothing in the checkout changes before the graph's next
    action. It then continues the checkout's thread from its last checkpoint,
    or starts it if it died before its first. A thread paused at the review
    interrupt gets notice that a decision may exist; the graph then reads the
    decision itself. It refuses a thread whose last checkpoint a graph version
    outside `RESUMABLE` wrote, naming that version. Returns the handoff and the
    state the run ended in.
    """
    config = workdir / "verifier.json"
    parcel_desk.verify(_clone(config))
    where: list[str | Path] = ["--ledger", ledger] if ledger else []
    args: list[str | Path] = ["--config", config, "--base", base, *where, checkout]
    handoff: str = call("handoff/v1", "handoff", *args)["markdown"]
    report(handoff)
    status = call("status/v1", "status", *args)
    thread_id = status["thread_id"]
    context = Context(
        checkout,
        config,
        ledger,
        planner or ScriptedPlanner.load(),
        workdir / "previews.sqlite",
    )
    with connect(workdir, checkpoints) as saver:
        graph = _build(saver)
        saved = saver.get_tuple(thread(thread_id))
        start: State | Command[Any] | None = None
        if saved is None:
            start = initial(thread_id, status["plan_digest"], base)
        elif (written := saved.metadata.get("graph_version")) not in RESUMABLE:
            raise ResumeError(
                f"thread {thread_id} was written by graph version {written}, and "
                f"this graph, version {GRAPH_VERSION}, can continue only versions "
                f"{', '.join(map(str, sorted(RESUMABLE)))}"
            )
        elif interrupts := graph.get_state(thread(thread_id)).interrupts:
            notice = ReviewNotice(operation_id=interrupts[0].value["operation_id"])
            start = Command(resume=notice.model_dump(mode="json"))
        final = graph.invoke(
            start,
            thread(thread_id),
            context=context,
            durability="sync",
            interrupt_before=list(pause_before) or None,
        )
    return handoff, cast(State, final)
