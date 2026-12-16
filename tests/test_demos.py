"""The brief's second and third demonstrations run in CI, checkpointing to
PostgreSQL where `LATTICEVINE_TEST_CHECKPOINT_URL` names one, as on CI's Linux
jobs, and to SQLite otherwise."""

import os
from pathlib import Path

import pytest

from latticevine import demos


@pytest.fixture
def checkpoints(monkeypatch: pytest.MonkeyPatch) -> str | None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    return os.environ.get("LATTICEVINE_TEST_CHECKPOINT_URL") or None


def test_a_lost_response_gives_two_deliveries_one_operation_one_preview(
    pinned_clone: Path, tmp_path: Path, checkpoints: str | None
) -> None:
    seen = demos.lost_response(tmp_path, pinned_clone, checkpoints, say=lambda _: None)

    # Every worker, restarted three times, continued the one thread.
    assert seen.threads == [seen.thread] * 3
    assert [(d["outcome"], d["preview_id"]) for d in seen.deliveries] == [
        ("published", seen.preview_id),  # the response to this one was lost
        ("returned", seen.preview_id),  # the retry gets the original preview
    ]
    assert {d["operation_id"] for d in seen.deliveries} == {seen.operation_id}
    assert [(p["operation_id"], p["preview_id"]) for p in seen.listing["previews"]] == [
        (seen.operation_id, seen.preview_id)
    ]


def test_altering_the_migration_during_review_expires_the_proposal(
    pinned_clone: Path, tmp_path: Path, checkpoints: str | None
) -> None:
    seen = demos.stale_review(tmp_path, pinned_clone, checkpoints, say=lambda _: None)

    # The storage evidence went stale, naming the migration, and blocked the
    # steps after it until they were verified again.
    assert seen.stale["state"] == "stale"
    migration = "src/parcel_desk/migrations/0004_collection_nickname.sql"
    assert seen.stale["stale"] == {
        "ingredients": ["workspace"],
        "files": [{"path": migration, "change": "modified"}],
    }
    assert seen.blocked == {
        "store-nickname": [],
        "return-nickname": ["store-nickname"],
        "show-nickname": ["return-nickname"],
    }
    # The approval of the obsolete patch expired the proposal, wrote nothing,
    # and the re-verified plan proposed anew under a new operation.
    assert [d["outcome"] for d in seen.deliveries] == ["expired"]
    assert seen.listing["previews"] == []
    assert seen.new_operation != seen.expired_operation
    # Each earlier report is still on disk with the digest the ledger recorded.
    assert len(seen.reports) == 6
    assert all(recorded == on_disk for recorded, on_disk in seen.reports)
