"""The bundled review stub and preview tool's store: the authority for what a
reviewer decided and, from #16, whether a preview was written. Only this
module writes it, with the standard library's SQLite.

Each schema change is the next numbered migration; a merged one is never
edited. Decisions are append-only.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Literal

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
        connection.execute(
            "INSERT INTO decisions (operation_id, patch_digest, outcome, reviewer)"
            " VALUES (?, ?, ?, ?)",
            (operation_id, patch_digest, outcome, reviewer),
        )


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
