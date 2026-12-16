"""Running the real verifier, and checking each reply against its schema."""

import json
import subprocess
from pathlib import Path
from typing import Any

import jsonschema

from latticevine.verifier import find_verifier

ROOT = Path(__file__).resolve().parent.parent


def schema(marker: str) -> dict[str, Any]:
    path = ROOT / "verifier" / "schemas" / f"{marker.replace('/', '.')}.json"
    loaded: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return loaded


def verifier(marker: str, *args: str | Path) -> tuple[int, dict[str, Any]]:
    """Run the verifier, and check that it answers `marker`, valid by its schema."""
    done = subprocess.run(
        [find_verifier(), *args],
        capture_output=True,
        text=True,
        timeout=30,
        start_new_session=True,
        check=False,
    )
    reply: dict[str, Any] = json.loads(done.stdout)
    assert reply["message"] == marker, reply
    jsonschema.validate(reply, schema(marker))
    return done.returncode, reply
