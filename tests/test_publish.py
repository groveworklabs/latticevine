"""The bundled preview tool writes at most one preview per approved operation,
by Briarhedge's dispatch rule, and lists what it committed."""

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import pytest

from latticevine import cli, parcel_desk, preview, workflow

ROOT = Path(__file__).resolve().parent.parent
PATCH = "sha256:" + "a" * 64
OTHER = "sha256:" + "b" * 64
EVIDENCE = "sha256:" + "e" * 64


class Verifier:
    """A stand-in for the verifier's answer, counting how often it is asked."""

    def __init__(self, patch: str = PATCH, verified: bool = True) -> None:
        self.answer = preview.Current(verified, patch, b"the patch's bytes\n")
        self.asked = 0

    def __call__(self) -> preview.Current:
        self.asked += 1
        return self.answer


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return tmp_path / "previews.sqlite"


def publish(
    store: Path, operation: str, verifier: Verifier, evidence: str = EVIDENCE
) -> preview.Published | preview.Expired | preview.Refused:
    return preview.publish(store, operation, PATCH, evidence, verifier)


def test_without_an_approval_of_this_patch_nothing_is_written(store: Path) -> None:
    operation = str(uuid.uuid4())
    verifier = Verifier()

    assert isinstance(publish(store, operation, verifier), preview.Refused)
    preview.record_decision(store, operation, OTHER, "approve", "Ada")
    refused = publish(store, operation, verifier)

    assert isinstance(refused, preview.Refused)
    assert "has no approval for patch" in refused.reason
    assert verifier.asked == 0
    assert preview.listing(store)["previews"] == []


def test_a_rejection_is_final_whatever_patch_it_named(store: Path) -> None:
    operation = str(uuid.uuid4())
    preview.record_decision(store, operation, PATCH, "approve", "Ada")
    preview.record_decision(store, operation, OTHER, "reject", "Bo")

    # Repeating the rejected operation writes nothing either.
    for _ in range(3):
        refused = publish(store, operation, Verifier())
        assert refused == preview.Refused(
            f"operation {operation} was rejected: a rejection is final"
        )
        assert preview.listing(store)["previews"] == []
    outcomes = [d["outcome"] for d in preview.deliveries(store, operation)]
    assert outcomes == ["refused"] * 3


@pytest.mark.parametrize(
    ("verifier", "reason"),
    [
        (Verifier(patch=OTHER), f"the patch is now {OTHER}, not the {PATCH} approved"),
        (Verifier(verified=False), "the verifier no longer finds every step verified"),
    ],
)
def test_it_asks_the_verifier_again_and_expires_a_changed_or_unverified_patch(
    store: Path, verifier: Verifier, reason: str
) -> None:
    operation = str(uuid.uuid4())
    preview.record_decision(store, operation, PATCH, "approve", "Ada")

    assert publish(store, operation, verifier) == preview.Expired(reason)
    assert verifier.asked == 1
    assert preview.listing(store)["previews"] == []


def test_one_preview_per_operation_and_a_retry_gets_the_same_one(store: Path) -> None:
    operation = str(uuid.uuid4())
    preview.record_decision(store, operation, PATCH, "approve", "Ada")
    verifier = Verifier()

    first = publish(store, operation, verifier)
    retry = publish(store, operation, verifier)
    other = publish(store, operation, verifier, evidence="sha256:" + "f" * 64)

    assert isinstance(first, preview.Published)
    assert retry == first  # the response was lost: the same preview comes back
    assert verifier.asked == 1  # and the retry wrote nothing, asking no one
    assert other == preview.Refused(
        f"operation {operation} already has a preview for another request"
    )
    with sqlite3.connect(store) as connection:
        [row] = connection.execute(
            "SELECT operation_id, preview_id, patch_digest, request_digest, patch"
            " FROM previews"
        ).fetchall()
    assert row == (
        operation,
        first.preview_id,
        PATCH,
        preview.request_digest(operation, PATCH, EVIDENCE),
        b"the patch's bytes\n",
    )


def test_a_failure_inside_the_transaction_writes_nothing(store: Path) -> None:
    operation = str(uuid.uuid4())
    preview.record_decision(store, operation, PATCH, "approve", "Ada")

    def unreachable() -> preview.Current:
        raise ConnectionError("the verifier did not answer")

    with pytest.raises(ConnectionError):
        preview.publish(store, operation, PATCH, EVIDENCE, unreachable)
    assert preview.listing(store)["previews"] == []


def test_the_listing_follows_the_pinned_preview_listing(store: Path) -> None:
    schema = json.loads(
        (
            ROOT / ".parcel-desk/contract/messages/preview_listing/v1/schema.json"
        ).read_text()
    )
    jsonschema.validate(preview.listing(store), schema)  # empty
    written = []
    for _ in range(2):
        operation = str(uuid.uuid4())
        preview.record_decision(store, operation, PATCH, "approve", "Ada")
        published = publish(store, operation, Verifier())
        assert isinstance(published, preview.Published)
        written.append((operation, published.preview_id))

    listing = preview.listing(store)

    jsonschema.validate(listing, schema)
    assert listing["previews"] == [
        {"operation_id": operation, "preview_id": preview_id, "patch_digest": PATCH}
        for operation, preview_id in sorted(written)
    ]


@dataclass(frozen=True)
class Run:
    checkout: Path
    base: str
    workdir: Path
    ledger: Path
    proposal: workflow.Proposal


@pytest.fixture
def waiting(
    pinned_clone: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Run]:
    """The nickname plan run until its proposal waits for review."""
    monkeypatch.setenv("UV_OFFLINE", "1")
    monkeypatch.delenv("LATTICEVINE_CHECKPOINT_URL", raising=False)
    checkout = tmp_path / "app"
    base = parcel_desk.checkout(pinned_clone, checkout)
    final = workflow.run(
        checkout, base, tmp_path / "work", pinned_clone, tmp_path / "ledger"
    )
    proposal = final.get("proposal")
    assert workflow.waiting(final) and proposal is not None
    yield Run(checkout, base, tmp_path / "work", tmp_path / "ledger", proposal)


def approve(run: Run) -> None:
    preview.record_decision(
        run.workdir / "previews.sqlite",
        run.proposal["operation_id"],
        run.proposal["patch_digest"],
        "approve",
        "Ada",
    )


def resume(run: Run) -> workflow.State:
    _, final = workflow.resume(run.checkout, run.base, run.workdir, run.ledger)
    return final


def test_an_approved_proposal_is_published_once(waiting: Run) -> None:
    approve(waiting)

    final = resume(waiting)
    again = resume(waiting)

    preview_id = final.get("preview_id")
    assert preview_id is not None and again.get("preview_id") == preview_id
    listing = preview.listing(waiting.workdir / "previews.sqlite")
    assert listing["previews"] == [
        {
            "operation_id": waiting.proposal["operation_id"],
            "preview_id": preview_id,
            "patch_digest": waiting.proposal["patch_digest"],
        }
    ]
    # The stored copy is the very patch approved, which the preview renders.
    copy = preview.patch(
        waiting.workdir / "previews.sqlite", waiting.proposal["operation_id"]
    )
    assert copy is not None
    assert (
        "sha256:" + hashlib.sha256(copy).hexdigest() == waiting.proposal["patch_digest"]
    )


def test_a_patch_changed_after_approval_expires_the_proposal(waiting: Run) -> None:
    approve(waiting)
    orders = waiting.checkout / "src" / "parcel_desk" / "orders.py"
    orders.write_text(orders.read_text() + "# changed after the approval\n")

    final = resume(waiting)

    # No preview for the approved operation: the proposal expired, the checks
    # ran again on the changed files, and a new operation waits for review.
    assert final.get("expired") == [waiting.proposal["operation_id"]]
    proposal = final.get("proposal")
    assert workflow.waiting(final) and proposal is not None
    assert proposal["operation_id"] != waiting.proposal["operation_id"]
    assert proposal["patch_digest"] != waiting.proposal["patch_digest"]
    assert preview.listing(waiting.workdir / "previews.sqlite")["previews"] == []


def test_a_dispatch_with_no_answer_goes_to_review(
    waiting: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    approve(waiting)

    def lost(*args: object) -> preview.Published:
        raise sqlite3.OperationalError("disk I/O error")

    monkeypatch.setattr(preview, "publish", lost)
    final = resume(waiting)

    operation = waiting.proposal["operation_id"]
    assert final["review"] == (
        f"publish_preview for operation {operation} gave no answer: disk I/O error"
    )
    # Nothing tried another operation ID.
    assert final.get("proposal") == waiting.proposal


def test_the_previews_command_lists_and_renders_from_the_store(
    waiting: Run, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    approve(waiting)
    resume(waiting)
    capsysbinary.readouterr()

    assert cli.main(["previews", "--workdir", str(waiting.workdir)]) == 0
    listing = json.loads(capsysbinary.readouterr().out)
    assert [p["operation_id"] for p in listing["previews"]] == [
        waiting.proposal["operation_id"]
    ]
    operation = waiting.proposal["operation_id"]
    assert (
        cli.main(
            ["previews", "--workdir", str(waiting.workdir), "--operation", operation]
        )
        == 0
    )
    assert capsysbinary.readouterr().out.startswith(b"diff --git ")
