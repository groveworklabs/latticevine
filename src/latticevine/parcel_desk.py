"""The pinned parcel-desk release, and the agent's checkout made from it."""

import io
import os
import shutil
import subprocess
import tarfile
from pathlib import Path

REPOSITORY = "https://github.com/groveworklabs/parcel-desk.git"
# The pin. Move both together, after reading parcel-desk's CHANGELOG.md.
TAG = "v0.1.0"
COMMIT = "135e4a7249c28c22dc069b33a24c7c17b25306c6"

# No system or global configuration, so no user setting changes what Git does,
# and a fixed identity for the base commit.
GIT_SETTINGS = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_AUTHOR_NAME": "Latticevine",
    "GIT_AUTHOR_EMAIL": "latticevine@example.invalid",
    "GIT_COMMITTER_NAME": "Latticevine",
    "GIT_COMMITTER_EMAIL": "latticevine@example.invalid",
}


class ParcelDeskError(Exception):
    """The clone is not the pinned release, or a checkout cannot be made."""


def git(*args: str, cwd: Path, settings: dict[str, str] | None = None) -> bytes:
    # Inherited GIT_* variables (GIT_DIR, GIT_INDEX_FILE, ...) would redirect Git.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=env | GIT_SETTINGS | (settings or {}),
            capture_output=True,
            timeout=300,
            start_new_session=True,
            check=True,
        )
    except subprocess.CalledProcessError as error:
        stderr = error.stderr.decode(errors="replace").strip()
        raise ParcelDeskError(f"git {args[0]} in {cwd} failed: {stderr}") from error
    except (OSError, subprocess.SubprocessError) as error:
        raise ParcelDeskError(f"git {args[0]} in {cwd} failed: {error}") from error
    return done.stdout


def clone(directory: Path) -> None:
    """Clone the pinned release into directory unless it exists, then verify it."""
    if not directory.exists():
        source = ["--depth", "1", "--branch", TAG, REPOSITORY]
        git("clone", "--quiet", *source, str(directory), cwd=Path.cwd())
    verify(directory)


def verify(clone: Path) -> None:
    """Refuse a clone the verifier cannot read, whose pinned tag does not name
    the pinned commit, whose HEAD is another commit, or whose files differ from
    the pinned commit's."""
    # The verifier reads only a clone with a .git directory of its own, not a
    # worktree's or a submodule's .git file.
    if not (clone / ".git").is_dir():
        raise ParcelDeskError(
            f"{clone} has no .git directory of its own, so the verifier cannot read it"
        )
    try:
        tag = f"refs/tags/{TAG}^{{commit}}"
        found = git("rev-parse", "--verify", tag, cwd=clone).decode().strip()
    except ParcelDeskError as error:
        raise ParcelDeskError(
            f"{clone} has no parcel-desk tag {TAG}: {error}"
        ) from None
    if found != COMMIT:
        raise ParcelDeskError(
            f"{clone}: tag {TAG} names {found}, but Latticevine pins {COMMIT}"
        )
    head = git("rev-parse", "--verify", "HEAD^{commit}", cwd=clone).decode().strip()
    if head != COMMIT:
        raise ParcelDeskError(f"{clone}: HEAD is {head}, but Latticevine pins {COMMIT}")
    # No optional locks: status writes no index, and clones are shared.
    changed = (
        git(
            "status",
            "--porcelain",
            "--untracked-files=all",
            cwd=clone,
            settings={"GIT_OPTIONAL_LOCKS": "0"},
        )
        .decode(errors="replace")
        .splitlines()
    )
    if changed:
        raise ParcelDeskError(
            f"{clone} differs from the pinned commit {COMMIT}: {', '.join(changed[:5])}"
        )


def checkout(clone: Path, destination: Path) -> str:
    """Export app/ at the pinned commit into destination, which must not exist.

    Destination becomes a new Git repository whose one commit, the base commit,
    holds the export. Returns the base commit's ID, which is the same for every
    checkout of the pin: the commit takes the pinned commit's time.
    """
    verify(clone)
    archive = git("archive", "--format=tar", f"{COMMIT}:app", cwd=clone)
    pinned = git("log", "-1", "--format=%cI", COMMIT, cwd=clone).decode().strip()
    dates = {"GIT_AUTHOR_DATE": pinned, "GIT_COMMITTER_DATE": pinned}
    try:
        destination.mkdir(parents=True)
    except OSError as error:
        raise ParcelDeskError(f"cannot make the checkout: {error}") from error
    try:
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(destination, filter="data")
        git("init", "--quiet", "--initial-branch=main", cwd=destination)
        git("add", "--all", cwd=destination)
        message = f"parcel-desk {TAG} app/ ({COMMIT})"
        git("commit", "--quiet", "--message", message, cwd=destination, settings=dates)
        return git("rev-parse", "HEAD", cwd=destination).decode().strip()
    except BaseException:
        # Leave nothing half-made, so a retry can use the same destination.
        shutil.rmtree(destination)
        raise
