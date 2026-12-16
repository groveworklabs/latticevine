"""The ledger records each write request once, is found from a checkout's real
path or named explicitly, and is read without writing to it. Python never
opens the ledger's SQLite file: every test goes through the verifier."""

import fcntl
import hashlib
import subprocess
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from verifier_replies import answer, verifier

ROOT = Path(__file__).resolve().parent.parent
PLAN = ROOT / "src" / "latticevine" / "plans" / "nickname.json"


def accept(
    request_id: str, thread_id: str, *where: str | Path, plan: Path = PLAN
) -> tuple[int, dict[str, Any]]:
    ids = ["--request-id", request_id, "--thread-id", thread_id]
    return answer("accept-plan", *ids, *where, plan)


def events(*where: str | Path) -> list[dict[str, Any]]:
    status, reply = verifier("ledger_events/v1", "events", *where)
    assert status == 0
    recorded: list[dict[str, Any]] = reply["events"]
    return recorded


def kinds(reply: dict[str, Any]) -> list[str]:
    return [problem["kind"] for problem in reply["problems"]]


def test_a_repeated_request_answers_what_it_recorded_and_appends_nothing(
    tmp_path: Path,
) -> None:
    where = ("--ledger", tmp_path / "ledger")
    request, thread = str(uuid4()), str(uuid4())

    first = accept(request, thread, *where)
    repeated = accept(request, thread, *where)

    assert first[0] == 0
    assert repeated == first
    [event] = events(*where)
    assert event["sequence"] == 1
    assert event["request_id"] == request
    assert event["kind"] == "plan_accepted"
    assert event["thread_id"] == thread
    assert event["plan_digest"] == first[1]["plan_digest"]
    assert event["order"] == first[1]["order"]
    assert [step["id"] for step in event["steps"]] == sorted(event["order"])


def test_a_recorded_request_id_is_refused_for_another_request(tmp_path: Path) -> None:
    where = ("--ledger", tmp_path / "ledger")
    request, thread = str(uuid4()), str(uuid4())
    other_plan = tmp_path / "plan.json"
    other_plan.write_text(
        '{"message": "plan/v1", "steps": [{"id": "a", "prerequisites": [],'
        ' "checks": ["a"]}]}'
    )
    accept(request, thread, *where)

    for status, reply in [
        accept(request, str(uuid4()), *where),
        accept(request, thread, *where, plan=other_plan),
    ]:
        assert status == 1
        assert kinds(reply) == ["request_conflict"]
    assert len(events(*where)) == 1

    accept(str(uuid4()), thread, *where, plan=other_plan)
    assert [event["sequence"] for event in events(*where)] == [1, 2]


def test_listing_events_writes_nothing(tmp_path: Path) -> None:
    ledger = tmp_path / "ledger"
    status, reply = verifier("refusal/v1", "events", "--ledger", ledger)
    assert status == 1
    assert kinds(reply) == ["no_ledger"]
    assert not ledger.exists()

    accept(str(uuid4()), str(uuid4()), "--ledger", ledger)
    database = (ledger / "ledger.sqlite3").read_bytes()

    assert events("--ledger", ledger) == events("--ledger", ledger)
    assert (ledger / "ledger.sqlite3").read_bytes() == database


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(["git", "init", "-q", checkout], check=True, timeout=30)
    return checkout


def test_the_ledger_is_found_from_the_checkouts_real_path(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ledgers"
    root.mkdir()
    monkeypatch.setenv("LATTICEVINE_LEDGER_DIR", str(root))
    link = tmp_path / "link"
    link.symlink_to(checkout)
    before = sorted(path.name for path in checkout.iterdir())

    accept(str(uuid4()), str(uuid4()), "--checkout", link)

    real = hashlib.sha256(str(checkout.resolve()).encode()).hexdigest()
    assert [path.name for path in root.iterdir()] == [real]
    assert len(events("--checkout", checkout)) == 1
    assert events("--checkout", checkout) == events("--ledger", root / real)
    assert sorted(path.name for path in checkout.iterdir()) == before


def test_a_ledger_root_that_is_unset_or_inside_the_checkout_is_refused(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LATTICEVINE_LEDGER_DIR", raising=False)
    status, reply = accept(str(uuid4()), str(uuid4()), "--checkout", checkout)
    assert (status, kinds(reply)) == (1, ["no_ledger"])

    inside = checkout / "ledgers"
    inside.mkdir()
    monkeypatch.setenv("LATTICEVINE_LEDGER_DIR", str(inside))
    status, reply = accept(str(uuid4()), str(uuid4()), "--checkout", checkout)
    assert (status, kinds(reply)) == (1, ["no_ledger"])
    assert list(inside.iterdir()) == []

    status, reply = accept(str(uuid4()), str(uuid4()), "--checkout", tmp_path)
    assert (status, kinds(reply)) == (1, ["not_a_checkout"])


def test_a_ledger_directory_linked_into_the_checkout_is_refused(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "ledgers"
    root.mkdir()
    monkeypatch.setenv("LATTICEVINE_LEDGER_DIR", str(root))
    inside = checkout / "inside"
    inside.mkdir()
    # The root is outside the checkout, but the checkout's own directory in it
    # is a link back inside.
    name = hashlib.sha256(str(checkout.resolve()).encode()).hexdigest()
    (root / name).symlink_to(inside)

    status, reply = accept(str(uuid4()), str(uuid4()), "--checkout", checkout)

    assert (status, kinds(reply)) == (1, ["no_ledger"])
    assert "is inside the checkout" in reply["problems"][0]["detail"]
    assert list(inside.iterdir()) == []


def test_a_write_is_refused_while_another_process_holds_the_lock(
    tmp_path: Path,
) -> None:
    where = ("--ledger", tmp_path / "ledger")
    accept(str(uuid4()), str(uuid4()), *where)

    with (tmp_path / "ledger" / "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        status, reply = accept(str(uuid4()), str(uuid4()), *where)
        assert (status, kinds(reply)) == (1, ["ledger_locked"])
        assert len(events(*where)) == 1  # reading takes no lock
        fcntl.flock(lock, fcntl.LOCK_UN)

    assert accept(str(uuid4()), str(uuid4()), *where)[0] == 0
    assert len(events(*where)) == 2
