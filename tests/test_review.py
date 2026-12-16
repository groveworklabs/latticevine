"""A verified plan becomes a proposal under an operation ID minted in its own
node, and pauses at the review interrupt. The resume value is only notice:
the outcome comes from the review stub's decisions in the preview store."""

import shutil
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pydantic
import pytest
from langgraph.types import Command

from latticevine import checkpoints, cli, parcel_desk, preview, workflow
from latticevine.planner import ScriptedPlanner


@dataclass(frozen=True)
class Paused:
    checkout: Path
    base: str
    workdir: Path
    ledger: Path
    operation_id: str
    patch_digest: str


@pytest.fixture(scope="module")
def paused(
    pinned_clone: Path, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[Paused]:
    """The nickname plan run until its proposal waits for review."""
    root = tmp_path_factory.mktemp("review")
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("UV_OFFLINE", "1")
        patch.delenv("LATTICEVINE_CHECKPOINT_URL", raising=False)
        checkout = root / "app"
        base = parcel_desk.checkout(pinned_clone, checkout)
        final = workflow.run(
            checkout, base, root / "work", pinned_clone, root / "ledger"
        )
    assert workflow.waiting(final)
    proposal = final.get("proposal")
    assert proposal is not None
    yield Paused(
        checkout,
        base,
        root / "work",
        root / "ledger",
        proposal["operation_id"],
        proposal["patch_digest"],
    )


@pytest.fixture
def copy(paused: Paused, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Paused:
    """A copy of the paused run's working directory to resume: the checkout and
    the ledger are only read from here on."""
    monkeypatch.setenv("UV_OFFLINE", "1")
    shutil.copytree(paused.workdir, tmp_path / "work")
    return Paused(
        paused.checkout,
        paused.base,
        tmp_path / "work",
        paused.ledger,
        paused.operation_id,
        paused.patch_digest,
    )


def history(run: Paused) -> list[dict[str, Any]]:
    """The thread's checkpoints' state, oldest first."""
    with checkpoints.connect(run.workdir) as saver:
        saved = list(saver.list(None))
    keys = workflow.State.__annotations__
    return [
        {k: v for k, v in s.checkpoint["channel_values"].items() if k in keys}
        for s in reversed(saved)
    ]


def resume(run: Paused) -> workflow.State:
    _, final = workflow.resume(run.checkout, run.base, run.workdir, run.ledger)
    return final


def decide(
    run: Paused, outcome: str, patch: str | None = None, reviewer: str = "Ada"
) -> None:
    status = cli.main(
        ["review", run.operation_id, "--patch-digest", patch or run.patch_digest]
        + [f"--{outcome}", "--reviewer", reviewer, "--workdir", str(run.workdir)]
    )
    assert status == 0


def test_the_operation_id_is_minted_alone_before_any_side_effect(
    paused: Paused,
) -> None:
    states = history(paused)
    [minted] = [i for i, s in enumerate(states) if s.get("operation_id")][:1]
    # The mint's checkpoint holds the new ID and nothing else new: the
    # proposal, and every side effect made under the ID, come after it.
    assert states[minted]["proposal"] is None
    assert {k: v for k, v in states[minted].items() if k != "operation_id"} == {
        k: v for k, v in states[minted - 1].items() if k != "operation_id"
    }
    assert states[minted + 1]["proposal"]["operation_id"] == paused.operation_id
    assert uuid.UUID(paused.operation_id).version == 4  # random, from no thread or step
    # The agent's typed request names its step and starting digest, never the ID.
    assert set(workflow.Edit.__annotations__) == {"step", "name", "expected_digest"}


def test_the_proposal_holds_the_verifiers_patch_and_evidence(paused: Paused) -> None:
    proposal = history(paused)[-1]["proposal"]
    assert set(proposal) == {"operation_id", "patch_digest", "evidence_digest"}
    assert proposal["patch_digest"].startswith("sha256:")
    assert proposal["evidence_digest"].startswith("sha256:")


def test_without_a_decision_the_notice_only_waits_again(copy: Paused) -> None:
    before = history(copy)[-1]

    final = resume(copy)

    assert workflow.waiting(final)
    # The interrupted node and the decision reader wrote nothing.
    assert history(copy)[-1] == before


def test_an_approval_counts_only_for_the_exact_patch(copy: Paused) -> None:
    decide(copy, "approve", patch="sha256:" + "0" * 64)
    assert workflow.waiting(resume(copy))

    decide(copy, "approve")
    final = resume(copy)

    assert not workflow.waiting(final)
    assert final["review"] is None


def test_a_rejection_is_final(copy: Paused) -> None:
    decide(copy, "reject", reviewer="Bo")
    decide(copy, "approve")  # too late

    # Resuming again after the rejection writes no preview either.
    for _ in range(2):
        final = resume(copy)

        assert str(final["review"]).startswith(
            f"operation {copy.operation_id} was rejected by Bo at "
        )
        assert str(final["review"]).endswith(": a rejection is final")
        assert preview.listing(copy.workdir / "previews.sqlite")["previews"] == []


@pytest.mark.parametrize(
    "value",
    [
        {"approved": True},
        {"operation_id": "not-a-uuid"},
        "approve",
        "with the paused operation ID and more",
    ],
)
def test_a_malformed_resume_value_is_refused(copy: Paused, value: object) -> None:
    if value == "with the paused operation ID and more":
        value = {"operation_id": copy.operation_id, "outcome": "approve"}
    decide(copy, "approve")
    before = history(copy)
    thread = workflow.thread(before[-1]["thread_id"])
    context = workflow.Context(
        copy.checkout,
        copy.workdir / "verifier.json",
        copy.ledger,
        ScriptedPlanner.load(),
        copy.workdir / "previews.sqlite",
    )

    with checkpoints.connect(copy.workdir) as saver:
        graph = workflow._build(saver)
        with pytest.raises(pydantic.ValidationError):
            graph.invoke(
                Command(resume=value), thread, context=context, durability="sync"
            )
        # The interrupt still waits, and the thread's state is as it was.
        assert graph.get_state(thread).interrupts
    assert history(copy) == before

    # The refused value does not stick: a proper notice then goes on.
    final = resume(copy)
    assert not workflow.waiting(final)
    assert final["review"] is None


def test_a_notice_for_another_operation_waits_again(copy: Paused) -> None:
    decide(copy, "approve")
    thread = workflow.thread(history(copy)[-1]["thread_id"])
    context = workflow.Context(
        copy.checkout,
        copy.workdir / "verifier.json",
        copy.ledger,
        ScriptedPlanner.load(),
        copy.workdir / "previews.sqlite",
    )
    other = {"operation_id": str(uuid.uuid4())}

    with checkpoints.connect(copy.workdir) as saver:
        final = workflow._build(saver).invoke(
            Command(resume=other), thread, context=context, durability="sync"
        )

    assert workflow.waiting(cast(workflow.State, final))


def test_the_review_stub_records_who_decided_what_and_when(copy: Paused) -> None:
    decide(copy, "approve", reviewer="Ada")
    decide(copy, "reject", reviewer="Bo")

    recorded = preview.decisions(copy.workdir / "previews.sqlite", copy.operation_id)

    assert [(d["outcome"], d["reviewer"], d["patch_digest"]) for d in recorded] == [
        ("approve", "Ada", copy.patch_digest),
        ("reject", "Bo", copy.patch_digest),
    ]
    assert all(d["operation_id"] == copy.operation_id for d in recorded)
    assert all(d["decided_at"].endswith("Z") for d in recorded)  # UTC


@pytest.mark.parametrize(
    ("args", "error"),
    [
        (["not-a-uuid", "--patch-digest", "sha256:" + "0" * 64], "is not a UUID"),
        ([str(uuid.uuid4()), "--patch-digest", "sha256:short"], "is not a sha256"),
    ],
)
def test_the_review_stub_refuses_a_malformed_decision(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], args: list[str], error: str
) -> None:
    with pytest.raises(SystemExit):
        cli.main(
            [
                "review",
                *args,
                "--approve",
                "--reviewer",
                "Ada",
                "--workdir",
                str(tmp_path),
            ]
        )
    assert error in capsys.readouterr().err
    assert not (tmp_path / "previews.sqlite").exists()
