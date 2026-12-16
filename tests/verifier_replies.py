"""Running the real verifier, and checking each reply against its schema."""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import jsonschema

from latticevine.parcel_desk import COMMIT, TAG
from latticevine.verifier import find_verifier

ROOT = Path(__file__).resolve().parent.parent


def schema(marker: str) -> dict[str, Any]:
    path = ROOT / "verifier" / "schemas" / f"{marker.replace('/', '.')}.json"
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def answer(*args: str | Path) -> tuple[int, dict[str, Any]]:
    """Run the verifier, and check its reply is valid by its message's schema."""
    done = subprocess.run(
        [find_verifier(), *args],
        capture_output=True,
        text=True,
        timeout=30,
        start_new_session=True,
        check=False,
    )
    reply: dict[str, Any] = json.loads(done.stdout)
    jsonschema.validate(reply, schema(reply["message"]))
    return done.returncode, reply


def verifier(marker: str, *args: str | Path) -> tuple[int, dict[str, Any]]:
    """Run the verifier, and check that it answers `marker`, valid by its schema."""
    status, reply = answer(*args)
    assert reply["message"] == marker, reply
    return status, reply


PLAN = ROOT / "src" / "latticevine" / "plans" / "nickname.json"
FAKE = Path(__file__).with_name("fake_check.py")
CASE = "fake::test_case"


def accept(ledger: Path, plan: Path = PLAN, thread_id: str | None = None) -> None:
    ids = ["--request-id", str(uuid4()), "--thread-id", thread_id or str(uuid4())]
    status, _ = verifier(
        "plan_accepted/v1", "accept-plan", *ids, "--ledger", ledger, plan
    )
    assert status == 0


def fake(mode: str, *extra: str | Path, timeout: int = 30) -> dict[str, Any]:
    """A registry entry that runs fake_check.py in `mode`."""
    argv = [sys.executable, str(FAKE), mode, "{report}", *map(str, extra)]
    return {"version": "1", "argv": argv, "cases": [CASE], "timeout_seconds": timeout}


def configure(tmp_path: Path, commands: dict[str, Any], **settings: Any) -> Path:
    config = {
        "message": "verifier_config/v1",
        "exclude": [".venv/", "__pycache__/"],
        "lockfile": "uv.lock",
        "parcel_desk": {"tag": TAG, "commit": COMMIT},
        "environment": [],
        "toolchain": [[sys.executable, "--version"]],
        "commands": commands,
    } | settings
    path = tmp_path / f"config-{uuid4()}.json"
    path.write_text(json.dumps(config))
    return path


def run_check(
    config: Path,
    ledger: Path,
    checkout: Path,
    request: str | None = None,
    step: str = "store-nickname",
    check: str = "store-nickname",
) -> tuple[int, dict[str, Any]]:
    args: list[str | Path] = [
        "--request-id",
        request or str(uuid4()),
        "--config",
        config,
    ]
    args += ["--step", step, "--check", check, "--ledger", ledger, checkout]
    return answer("run-check", *args)
