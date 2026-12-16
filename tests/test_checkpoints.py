"""The workflow's checkpoints: PostgreSQL 18 for the release workflow, a SQLite
file for the first scripted demo, and a serializer that loads no type beyond
plain values and LangGraph's own safe types.

The PostgreSQL tests need `LATTICEVINE_TEST_CHECKPOINT_URL`, a PostgreSQL 18
database such as the Compose profile's; without it they skip. CI sets it on
Linux, where GitHub runs the service container."""

import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
import pytest
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from psycopg.rows import dict_row

from latticevine import checkpoints, parcel_desk, workflow
from latticevine.checkpoints import CheckpointError, PostgresCheckpoints
from latticevine.planner import Replacement

ROOT = Path(__file__).resolve().parent.parent
IMAGE = r"postgres:18\.\d+@sha256:[0-9a-f]{64}"


@pytest.fixture
def url() -> str:
    found = os.environ.get("LATTICEVINE_TEST_CHECKPOINT_URL")
    if not found:
        pytest.skip(
            "set LATTICEVINE_TEST_CHECKPOINT_URL to a PostgreSQL 18 database, "
            "such as `docker compose --profile postgres up`"
        )
    return found


def test_a_checkpoint_loads_no_type_beyond_plain_values() -> None:
    # Written by a permissive serializer, as a tampered checkpoint might be.
    written = JsonPlusSerializer(allowed_msgpack_modules=True).dumps_typed(
        Replacement("a.py", "old", "new")
    )

    loaded = checkpoints.serializer().loads_typed(written)

    assert loaded == {"path": "a.py", "old": "old", "new": "new"}
    assert not isinstance(loaded, Replacement)


def test_the_compose_profile_keeps_postgresql_18_data_in_a_named_volume() -> None:
    compose = (ROOT / "compose.yaml").read_text(encoding="utf-8")
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    [image] = re.findall(rf"^    image: ({IMAGE})$", compose, re.M)
    assert "    profiles: [postgres]\n" in compose
    # PostgreSQL 18's image keeps its data in /var/lib/postgresql itself.
    assert "      - checkpoints:/var/lib/postgresql\n" in compose
    assert re.search(r"^volumes:\n  checkpoints:$", compose, re.M)
    assert "      - 127.0.0.1:5432:5432\n" in compose
    # CI tests against the very image Compose runs.
    assert re.findall(IMAGE, ci) == [image]


def test_the_sqlite_demo_keeps_its_checkpoints_in_the_workdir(tmp_path: Path) -> None:
    with checkpoints.connect(tmp_path) as saver:
        assert isinstance(saver, checkpoints.SqliteCheckpoints)
    assert (tmp_path / "checkpoints.sqlite").is_file()


def test_postgresql_is_set_up_once_with_autocommit_and_dict_rows(
    url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for _ in range(2):  # the second run finds the tables already made
        with checkpoints.connect(tmp_path, url) as saver:
            assert isinstance(saver, PostgresCheckpoints)
            assert isinstance(saver.conn, psycopg.Connection)
            assert saver.conn.autocommit
            assert saver.conn.row_factory is dict_row
    assert not (tmp_path / "checkpoints.sqlite").exists()

    monkeypatch.setattr(checkpoints, "POSTGRES_MAJOR", 17)
    with pytest.raises(CheckpointError, match="is PostgreSQL 18, and .* PostgreSQL 17"):
        with checkpoints.connect(tmp_path, url):
            pass


def test_workers_setting_up_a_new_database_together_all_succeed(
    url: str, tmp_path: Path
) -> None:
    # A new schema stands for a new database: its tables do not exist yet.
    schema = f"race_{uuid.uuid4().hex}"
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(f"CREATE SCHEMA {schema}")
    separator = "&" if "?" in url else "?"
    fresh = f"{url}{separator}options=-csearch_path%3D{schema}"
    opener = tmp_path / "open.py"
    opener.write_text(
        "import sys, tempfile\n"
        "from pathlib import Path\n"
        "from latticevine import checkpoints\n"
        "with checkpoints.connect(Path(tempfile.mkdtemp()), sys.argv[1]):\n"
        "    print('ok')\n"
    )
    try:
        workers = [
            subprocess.Popen(
                [sys.executable, opener, fresh],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            for _ in range(6)
        ]
        outputs = [worker.communicate(timeout=50)[0] for worker in workers]
    finally:
        with psycopg.connect(url, autocommit=True) as connection:
            connection.execute(f"DROP SCHEMA {schema} CASCADE")

    assert outputs == ["ok\n"] * 6, outputs


def test_a_thread_crashed_on_postgresql_resumes_from_it(
    url: str, pinned_clone: Path, checkout: Path, tmp_path: Path
) -> None:
    base = parcel_desk.git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    where = ["--base", base, "--workdir", str(tmp_path / "work")]
    where += ["--ledger", str(tmp_path / "ledger"), "--checkpoints", url]
    environment = os.environ | {"UV_OFFLINE": "1"}
    environment.pop("LATTICEVINE_CRASH", None)

    def latticevine(*args: str, crash: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["latticevine", *args],
            env=environment | ({"LATTICEVINE_CRASH": crash} if crash else {}),
            capture_output=True,
            text=True,
            timeout=50,
            start_new_session=True,
            check=False,
        )

    crash = "after:ledger:check_started:return-nickname"
    a = latticevine(
        "run", str(checkout), *where, "--parcel-desk", str(pinned_clone), crash=crash
    )
    assert a.returncode == -9, a.stdout + a.stderr
    assert not (tmp_path / "work" / "checkpoints.sqlite").exists()

    b = latticevine("resume", str(checkout), *where)

    assert b.returncode == 0, b.stdout + b.stderr
    assert "**Blocker:** the check was interrupted" in b.stdout
    assert "\nevery step is verified\nwaiting for review: operation " in b.stdout
    [thread] = [
        line.removeprefix("thread ")
        for line in b.stdout.splitlines()
        if line.startswith("thread ")
    ]
    with checkpoints.connect(tmp_path, url) as saver:
        saved = list(saver.list(workflow.thread(thread)))
    assert saved
    assert {c.metadata.get("graph_version") for c in saved} == {workflow.GRAPH_VERSION}
    assert re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", thread)
