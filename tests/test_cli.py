"""`latticevine --version` finds its own verifier and refuses any other."""

import subprocess
import sysconfig
from importlib.metadata import requires, version
from pathlib import Path

import pytest

from latticevine.cli import main

VERSION = version("latticevine")


def test_version_prints_both_packages() -> None:
    command = Path(sysconfig.get_path("scripts")) / "latticevine"
    done = subprocess.run(
        [command, "--version"], capture_output=True, text=True, timeout=30, check=True
    )
    assert done.stdout == f"latticevine {VERSION}\nlatticevine-verifier {VERSION}\n"


def test_latticevine_pins_its_own_verifier_version() -> None:
    assert f"latticevine-verifier=={VERSION}" in (requires("latticevine") or [])


@pytest.mark.parametrize(
    ("reply", "complaint"),
    [
        ('{"message":"verifier_version/v1","version":"9.9.9"}', "is version 9.9.9"),
        ('{"message":"other/v1","version":"' + VERSION + '"}', "did not answer"),
        ("latticevine-verifier " + VERSION, "did not answer"),
    ],
)
def test_refuses_a_verifier_that_answers_otherwise(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    reply: str,
    complaint: str,
) -> None:
    fake = tmp_path / "latticevine-verifier"
    fake.write_text(f"#!/bin/sh\necho '{reply}'\n")
    fake.chmod(0o755)
    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(tmp_path))

    assert main(["--version"]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert complaint in err


def test_refuses_to_run_without_its_verifier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(sysconfig, "get_path", lambda name: str(tmp_path))

    assert main(["--version"]) == 1
    assert "no verifier at" in capsys.readouterr().err
