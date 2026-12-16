"""Where the workflow's checkpoints are kept: PostgreSQL 18 for the release
workflow, or a SQLite file for the first scripted demo.

Both savers load plain values and LangGraph's own safe types only, whatever
`LANGGRAPH_STRICT_MSGPACK` says, and both carry the restart harness's crash
points around the save of each node's writes.
"""

import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

import psycopg
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from psycopg.rows import dict_row

from latticevine import crash

# Latticevine's own types a checkpoint may hold besides plain values: none, as
# the graph's state is plain JSON. Any other type loads as plain data, never as
# an instance of its class.
OWN_TYPES: list[tuple[str, ...]] = []
POSTGRES_MAJOR = 18


class CheckpointError(Exception):
    """The checkpoint database cannot be used."""


def serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=OWN_TYPES)


class CrashPoints(BaseCheckpointSaver[str]):
    """The restart harness's crash points around each node's writes."""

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


class SqliteCheckpoints(CrashPoints, SqliteSaver):
    """The first scripted demo's saver: a SQLite file, no container."""


class PostgresCheckpoints(CrashPoints, PostgresSaver):
    """The release workflow's saver, on PostgreSQL 18."""


@contextmanager
def connect(
    workdir: Path, url: str | None = None
) -> Iterator[BaseCheckpointSaver[str]]:
    """The checkpoints in the PostgreSQL 18 database at `url`, or, with no
    URL, in `checkpoints.sqlite` in `workdir`."""
    if not url:
        path = workdir / "checkpoints.sqlite"
        with closing(sqlite3.connect(path, check_same_thread=False)) as file:
            yield SqliteCheckpoints(file, serde=serializer())
        return
    try:
        # As PostgresSaver requires: autocommit, rows as dictionaries, and no
        # server-side prepared statements.
        connection = psycopg.connect(
            url, autocommit=True, prepare_threshold=0, row_factory=dict_row
        )
    except psycopg.Error as error:
        raise CheckpointError(
            f"cannot connect to the checkpoint database: {error}"
        ) from error
    with connection:
        major = connection.info.server_version // 10000
        if major != POSTGRES_MAJOR:
            raise CheckpointError(
                f"the checkpoint database is PostgreSQL {major}, and Latticevine "
                f"keeps its checkpoints in PostgreSQL {POSTGRES_MAJOR}"
            )
        saver = PostgresCheckpoints(connection, serde=serializer())
        # Creates LangGraph's tables, once: on later runs it finds them done.
        saver.setup()
        yield saver
