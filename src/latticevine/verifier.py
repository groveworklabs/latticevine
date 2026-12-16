"""Find the verifier installed beside this package and refuse any other version."""

import functools
import json
import subprocess
import sysconfig
from importlib.metadata import version
from pathlib import Path
from typing import Any

from latticevine import crash

VERSION_MARKER = "verifier_version/v1"


class VerifierError(Exception):
    """The verifier is missing, does not answer as expected, or is another version."""


def find_verifier() -> Path:
    """Return the verifier in this environment's scripts directory.

    Raises VerifierError unless it reports exactly latticevine's own version:
    both packages are released together from one tag.
    """
    # shortcut: only the environment's default scheme, not a `pip install --user`
    # layout; add the user scheme if anyone installs that way.
    path = Path(sysconfig.get_path("scripts")) / "latticevine-verifier"
    found = verifier_version(path)
    # shortcut: compares version strings literally, which holds for X.Y.Z;
    # reconcile Cargo's and PEP 440's pre-release spellings before 1.0.0-rc.1.
    expected = version("latticevine")
    if found != expected:
        raise VerifierError(
            f"{path} is version {found}, but latticevine {expected} needs the same"
        )
    return path


def verifier_version(path: Path) -> str:
    """Ask the verifier at path for its version over its JSON interface."""
    try:
        done = subprocess.run(
            [path, "version"],
            capture_output=True,
            text=True,
            timeout=30,
            start_new_session=True,
            check=True,
        )
    except FileNotFoundError:
        raise VerifierError(f"no verifier at {path}; reinstall latticevine") from None
    except subprocess.CalledProcessError as error:
        raise VerifierError(
            f"{path} version exited with {error.returncode}: {error.stderr.strip()}"
        ) from error
    except (OSError, subprocess.SubprocessError) as error:
        raise VerifierError(f"{path} version failed: {error}") from error
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        reply = None
    found = None
    if isinstance(reply, dict) and reply.get("message") == VERSION_MARKER:
        found = reply.get("version")
    if not isinstance(found, str):
        raise VerifierError(f"{path} did not answer {VERSION_MARKER}: {done.stdout!r}")
    return found


@functools.cache
def checked_verifier() -> Path:
    """find_verifier, checked once per process."""
    return find_verifier()


def call(marker: str, *args: str | Path, timeout: float = 120) -> dict[str, Any]:
    """Run a verifier command and return its reply, which must be `marker`.

    Raises VerifierError on a refusal, naming each problem, and on any other
    answer, so no caller mistakes a missing reply for a result.
    """
    command = [str(checked_verifier()), *map(str, args)]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout,
            start_new_session=True,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise VerifierError(f"{' '.join(command[:2])} failed: {error}") from error
    crash.verifier_killed(done.returncode)
    try:
        reply = json.loads(done.stdout)
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise VerifierError(
            f"{args[0]} exited with {done.returncode} and no reply: "
            f"{done.stderr.strip()!r}"
        )
    if reply.get("message") == "refusal/v1":
        problems = "; ".join(
            f"{problem['kind']}: {problem['detail']}" for problem in reply["problems"]
        )
        raise VerifierError(f"the verifier refused {args[0]}: {problems}")
    if reply.get("message") != marker:
        raise VerifierError(
            f"{args[0]} answered {reply.get('message')!r}, not {marker}"
        )
    return reply
