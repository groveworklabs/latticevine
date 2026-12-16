"""The bundled review stub and preview tool's store: the authority for what a
reviewer decided and whether a preview was written. Only this
module writes it, with the standard library's SQLite.

Each schema change is the next numbered migration; a merged one is never
edited. Decisions are append-only.
"""

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from latticevine import crash

Outcome = Literal["approve", "reject"]

MIGRATIONS = [
    """
    -- 1: each review decision, never updated or deleted.
    CREATE TABLE decisions (
        decision_id INTEGER PRIMARY KEY,
        operation_id TEXT NOT NULL,
        patch_digest TEXT NOT NULL CHECK (patch_digest GLOB 'sha256:*'),
        outcome TEXT NOT NULL CHECK (outcome IN ('approve', 'reject')),
        reviewer TEXT NOT NULL CHECK (trim(reviewer) <> ''),
        decided_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    ) STRICT;
    CREATE INDEX decisions_by_operation ON decisions (operation_id);
    CREATE TRIGGER decisions_are_never_updated BEFORE UPDATE ON decisions
    BEGIN SELECT RAISE(ABORT, 'a review decision is never updated'); END;
    CREATE TRIGGER decisions_are_never_deleted BEFORE DELETE ON decisions
    BEGIN SELECT RAISE(ABORT, 'a review decision is never deleted'); END;
    """,
    """
    -- 2: at most one preview per operation, with the patch copy it renders
    -- and the request digest a retry must match; never updated or deleted.
    CREATE TABLE previews (
        operation_id TEXT PRIMARY KEY,
        preview_id TEXT NOT NULL UNIQUE,
        patch_digest TEXT NOT NULL CHECK (patch_digest GLOB 'sha256:*'),
        request_digest TEXT NOT NULL CHECK (request_digest GLOB 'sha256:*'),
        patch BLOB NOT NULL,
        written_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    ) STRICT;
    CREATE TRIGGER previews_are_never_updated BEFORE UPDATE ON previews
    BEGIN SELECT RAISE(ABORT, 'a preview is never updated'); END;
    CREATE TRIGGER previews_are_never_deleted BEFORE DELETE ON previews
    BEGIN SELECT RAISE(ABORT, 'a preview is never deleted'); END;
    """,
    """
    -- 3: each delivery of publish_preview and what it came to, committed with
    -- any preview it wrote; never updated or deleted.
    CREATE TABLE deliveries (
        delivery_id INTEGER PRIMARY KEY,
        operation_id TEXT NOT NULL,
        request_digest TEXT NOT NULL CHECK (request_digest GLOB 'sha256:*'),
        outcome TEXT NOT NULL
            CHECK (outcome IN ('published', 'returned', 'expired', 'refused')),
        preview_id TEXT,
        delivered_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
    ) STRICT;
    CREATE INDEX deliveries_by_operation ON deliveries (operation_id);
    CREATE TRIGGER deliveries_are_never_updated BEFORE UPDATE ON deliveries
    BEGIN SELECT RAISE(ABORT, 'a delivery is never updated'); END;
    CREATE TRIGGER deliveries_are_never_deleted BEFORE DELETE ON deliveries
    BEGIN SELECT RAISE(ABORT, 'a delivery is never deleted'); END;
    """,
]


class PreviewError(Exception):
    """The preview store cannot be used."""


@contextmanager
def store(path: Path) -> Iterator[sqlite3.Connection]:
    """The store at `path`, created and migrated as needed."""
    with closing(sqlite3.connect(path, isolation_level=None)) as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = FULL")
        connection.execute("PRAGMA recursive_triggers = ON")
        applied: int = connection.execute("PRAGMA user_version").fetchone()[0]
        if applied > len(MIGRATIONS):
            raise PreviewError(f"{path} was written by a newer Latticevine")
        for number, migration in enumerate(MIGRATIONS[applied:], start=applied + 1):
            # One transaction for the migration and its number, inside the
            # script: executescript would commit one opened outside it.
            connection.executescript(
                f"BEGIN IMMEDIATE; {migration} PRAGMA user_version = {number}; COMMIT;"
            )
        yield connection


def record_decision(
    path: Path, operation_id: str, patch_digest: str, outcome: Outcome, reviewer: str
) -> None:
    """The review stub: record a reviewer's decision on one exact patch."""
    with store(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "INSERT INTO decisions (operation_id, patch_digest, outcome, reviewer)"
            " VALUES (?, ?, ?, ?)",
            (operation_id, patch_digest, outcome, reviewer),
        )
        _commit(connection, "decision")


def decisions(path: Path, operation_id: str) -> list[dict[str, str]]:
    """Every decision recorded for an operation, oldest first."""
    with store(path) as connection:
        rows = connection.execute(
            "SELECT operation_id, patch_digest, outcome, reviewer, decided_at"
            " FROM decisions WHERE operation_id = ? ORDER BY decision_id",
            (operation_id,),
        ).fetchall()
    keys = ("operation_id", "patch_digest", "outcome", "reviewer", "decided_at")
    return [dict(zip(keys, row, strict=True)) for row in rows]


def decision(path: Path, operation_id: str, patch_digest: str) -> dict[str, str] | None:
    """The decision that stands for an operation's patch: a rejection of the
    operation, which is final whatever patch it named, else an approval of
    this exact patch, else none."""
    recorded = decisions(path, operation_id)
    rejected = [d for d in recorded if d["outcome"] == "reject"]
    approved = [
        d
        for d in recorded
        if d["outcome"] == "approve" and d["patch_digest"] == patch_digest
    ]
    standing = rejected or approved
    return standing[0] if standing else None


@dataclass(frozen=True)
class Current:
    """What the verifier says now: whether every step is verified, and the
    patch's digest and bytes."""

    verified: bool
    patch_digest: str
    patch: bytes


@dataclass(frozen=True)
class Published:
    """A preview written, now or by an earlier delivery of the same request."""

    preview_id: str


@dataclass(frozen=True)
class Expired:
    """The approved patch is no longer the patch, or no longer a current pass:
    the proposal expires, and nothing is written."""

    reason: str


@dataclass(frozen=True)
class Refused:
    """No approval for this exact patch, a rejection, or another request
    under the operation ID: nothing is written."""

    reason: str


def request_digest(operation_id: str, patch_digest: str, evidence_digest: str) -> str:
    """The digest a retry must match: the operation ID and the approved patch
    and evidence digests, all checkpointed before the first delivery."""
    request = {
        "operation_id": operation_id,
        "patch_digest": patch_digest,
        "evidence_digest": evidence_digest,
    }
    text = json.dumps(request, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


def publish(
    path: Path,
    operation_id: str,
    patch_digest: str,
    evidence_digest: str,
    current: Callable[[], Current],
) -> Published | Expired | Refused:
    """publish_preview, by Briarhedge's dispatch rule, in one transaction.

    A preview already written for the operation is returned to a retry with
    the same request digest, and another request is refused. Otherwise it
    needs an approval of this exact patch and no rejection; then it asks the
    verifier again, through `current`, and expires the proposal unless the
    patch is unchanged and every step is verified. Only then does it store the
    preview, its patch copy and the request digest, under the operation ID.
    """
    request = request_digest(operation_id, patch_digest, evidence_digest)
    with store(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        try:
            outcome, delivered = _publish(
                connection, operation_id, patch_digest, request, current
            )
            preview_id = outcome.preview_id if isinstance(outcome, Published) else None
            connection.execute(
                "INSERT INTO deliveries"
                " (operation_id, request_digest, outcome, preview_id)"
                " VALUES (?, ?, ?, ?)",
                (operation_id, request, delivered, preview_id),
            )
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        _commit(connection, "publish")
    return outcome


def _commit(connection: sqlite3.Connection, name: str) -> None:
    """Commit, with the restart harness's crash points either side."""
    crash.preview("before", name)
    connection.execute("COMMIT")
    crash.preview("after", name)


def _publish(
    connection: sqlite3.Connection,
    operation_id: str,
    patch_digest: str,
    request: str,
    current: Callable[[], Current],
) -> tuple[Published | Expired | Refused, str]:
    written = connection.execute(
        "SELECT preview_id, request_digest FROM previews WHERE operation_id = ?",
        (operation_id,),
    ).fetchone()
    if written is not None:
        if written[1] == request:
            return Published(written[0]), "returned"
        reason = f"operation {operation_id} already has a preview for another request"
        return Refused(reason), "refused"
    outcomes = connection.execute(
        "SELECT outcome FROM decisions WHERE operation_id = ? AND"
        " (outcome = 'reject' OR patch_digest = ?)",
        (operation_id, patch_digest),
    ).fetchall()
    if ("reject",) in outcomes:
        reason = f"operation {operation_id} was rejected: a rejection is final"
        return Refused(reason), "refused"
    if ("approve",) not in outcomes:
        reason = f"operation {operation_id} has no approval for patch {patch_digest}"
        return Refused(reason), "refused"
    now = current()
    if now.patch_digest != patch_digest:
        reason = f"the patch is now {now.patch_digest}, not the {patch_digest} approved"
        return Expired(reason), "expired"
    if not now.verified:
        return Expired("the verifier no longer finds every step verified"), "expired"
    preview_id = str(uuid.uuid4())
    connection.execute(
        "INSERT INTO previews"
        " (operation_id, preview_id, patch_digest, request_digest, patch)"
        " VALUES (?, ?, ?, ?, ?)",
        (operation_id, preview_id, patch_digest, request, now.patch),
    )
    return Published(preview_id), "published"


def listing(path: Path) -> dict[str, Any]:
    """The read-only listing, in `preview_listing/v1` as pinned: each committed
    preview's operation ID, preview ID and patch digest, from the stored rows."""
    with store(path) as connection:
        rows = connection.execute(
            "SELECT operation_id, preview_id, patch_digest FROM previews"
            " ORDER BY operation_id, preview_id"
        ).fetchall()
    keys = ("operation_id", "preview_id", "patch_digest")
    previews = [dict(zip(keys, row, strict=True)) for row in rows]
    return {"message": "preview_listing/v1", "previews": previews}


def patch(path: Path, operation_id: str) -> bytes | None:
    """The stored copy of an operation's previewed patch, which the preview is
    rendered from."""
    with store(path) as connection:
        row = connection.execute(
            "SELECT patch FROM previews WHERE operation_id = ?", (operation_id,)
        ).fetchone()
    return None if row is None else bytes(row[0])


def deliveries(path: Path, operation_id: str) -> list[dict[str, str | None]]:
    """Every delivery of publish_preview for an operation, oldest first."""
    with store(path) as connection:
        rows = connection.execute(
            "SELECT operation_id, request_digest, outcome, preview_id, delivered_at"
            " FROM deliveries WHERE operation_id = ? ORDER BY delivery_id",
            (operation_id,),
        ).fetchall()
    keys = ("operation_id", "request_digest", "outcome", "preview_id", "delivered_at")
    return [dict(zip(keys, row, strict=True)) for row in rows]
