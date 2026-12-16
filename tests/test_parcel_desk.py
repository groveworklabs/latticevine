"""The pinned parcel-desk clone, and the agent's checkout exported from it."""

import io
import os
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ElementTree
from pathlib import Path

import pytest

from latticevine import parcel_desk
from latticevine.cli import main
from latticevine.parcel_desk import COMMIT, TAG, ParcelDeskError, git

CHECKS = ["store-nickname", "return-nickname", "show-nickname"]


@pytest.fixture(scope="module")
def checkout(pinned_clone: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    destination = tmp_path_factory.mktemp("checkout") / "app"
    parcel_desk.checkout(pinned_clone, destination)
    return destination


def files(directory: Path) -> dict[str, bytes]:
    """Every file under directory, .git included, by relative path."""
    return {
        path.relative_to(directory).as_posix(): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def make_clone(directory: Path, tag: str | None) -> Path:
    """A repository with one commit, tagged `tag` when one is given."""
    directory.mkdir()
    (directory / "README.md").write_text("Not parcel-desk.\n")
    git("init", "--quiet", cwd=directory)
    git("add", "--all", cwd=directory)
    git("commit", "--quiet", "--message", "other", cwd=directory)
    if tag:
        git("tag", "--annotate", "--message", tag, tag, cwd=directory)
    return directory


def test_the_checkout_is_the_application_at_the_pinned_commit(
    pinned_clone: Path, checkout: Path
) -> None:
    tree = git("rev-parse", f"{COMMIT}:app", cwd=pinned_clone).decode().strip()

    assert git("rev-parse", "HEAD^{tree}", cwd=checkout).decode().strip() == tree
    assert git("rev-list", "--count", "HEAD", cwd=checkout).decode().strip() == "1"
    # Nothing beside the base commit: every file on disk is a committed file.
    tracked = git("ls-files", "-z", cwd=checkout).decode().split("\0")
    on_disk = {name for name in files(checkout) if not name.startswith(".git/")}
    assert on_disk == set(tracked) - {""}


def test_the_checkout_holds_no_contract_or_fixture_file(
    pinned_clone: Path, checkout: Path, tmp_path: Path
) -> None:
    paths = [COMMIT, "contract", "fixtures"]
    archive = git("archive", "--format=tar", *paths, cwd=pinned_clone)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(tmp_path, filter="data")
    assert (tmp_path / "contract" / "cases.json").is_file(), "nothing was read"
    assert (tmp_path / "fixtures" / "nickname" / "reference.patch").is_file()
    held = set(files(tmp_path).values())

    for name, data in files(checkout).items():
        assert not name.startswith(("contract/", "fixtures/")), name
        assert data not in held, f"{name} is a contract or fixture file"


@pytest.mark.parametrize("check", CHECKS)
def test_each_nickname_check_runs_outside_the_checkout_with_one_case(
    pinned_clone: Path, checkout: Path, tmp_path: Path, check: str
) -> None:
    before = files(checkout)
    report = tmp_path / f"{check}.xml"
    runner = pinned_clone / "fixtures" / "nickname" / "run_check.py"

    # Offline: `make setup` cached what the runner installs.
    done = subprocess.run(
        [sys.executable, runner, check, checkout, report],
        cwd=tmp_path,
        env=os.environ | {"UV_OFFLINE": "1"},
        capture_output=True,
        text=True,
        timeout=50,
        check=False,
    )

    # The base application has no nickname, so each check fails as a test.
    assert done.returncode == 1, done.stdout + done.stderr
    [suite] = ElementTree.parse(report).getroot().iter("testsuite")
    assert suite.get("name") == check
    [case] = suite.iter("testcase")
    assert [child.tag for child in case] == ["failure"]
    assert files(checkout) == before, "the check changed the checkout"


def test_a_clone_whose_tag_names_another_commit_is_refused(tmp_path: Path) -> None:
    clone = make_clone(tmp_path / "clone", TAG)

    with pytest.raises(ParcelDeskError, match=f"tag {TAG} names .* pins {COMMIT}"):
        parcel_desk.verify(clone)
    with pytest.raises(ParcelDeskError):
        parcel_desk.checkout(clone, tmp_path / "app")
    assert not (tmp_path / "app").exists()


def test_a_clone_not_at_the_pinned_commit_or_with_other_files_is_refused(
    own_clone: Path,
) -> None:
    parcel_desk.verify(own_clone)
    runner = own_clone / "fixtures" / "nickname" / "run_check.py"
    pinned = runner.read_bytes()

    runner.write_bytes(pinned + b"# changed\n")
    with pytest.raises(ParcelDeskError, match="differs from the pinned commit"):
        parcel_desk.verify(own_clone)
    runner.write_bytes(pinned)
    (own_clone / "fixtures" / "nickname" / "extra.py").write_text("")
    with pytest.raises(ParcelDeskError, match="differs from the pinned commit"):
        parcel_desk.verify(own_clone)
    (own_clone / "fixtures" / "nickname" / "extra.py").unlink()
    parcel_desk.verify(own_clone)

    # The pinned tag still names the pinned commit, but HEAD has moved on.
    git("commit", "--quiet", "--allow-empty", "-m", "later", cwd=own_clone)
    with pytest.raises(
        ParcelDeskError, match=f"HEAD is .*, but Latticevine pins {COMMIT}"
    ):
        parcel_desk.verify(own_clone)


def test_a_clone_the_verifier_cannot_read_is_refused(
    own_clone: Path, tmp_path: Path
) -> None:
    # A worktree's .git is a file: Git reads it, but the verifier cannot.
    worktree = tmp_path / "worktree"
    git("worktree", "add", "--quiet", "--detach", str(worktree), "HEAD", cwd=own_clone)

    with pytest.raises(ParcelDeskError, match="the verifier cannot read"):
        parcel_desk.verify(worktree)
    with pytest.raises(ParcelDeskError, match="the verifier cannot read"):
        parcel_desk.checkout(worktree, tmp_path / "app")
    assert not (tmp_path / "app").exists()


def test_a_clone_without_the_tag_is_refused(tmp_path: Path) -> None:
    clone = make_clone(tmp_path / "clone", None)

    with pytest.raises(ParcelDeskError, match=f"has no parcel-desk tag {TAG}"):
        parcel_desk.verify(clone)


def test_checkout_refuses_an_existing_destination(
    pinned_clone: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "keep.txt").write_text("mine\n")

    assert (
        main(["checkout", str(tmp_path / "app"), "--parcel-desk", str(pinned_clone)])
        == 1
    )
    assert "File exists" in capsys.readouterr().err
    assert files(tmp_path / "app") == {"keep.txt": b"mine\n"}


def test_checkout_prints_its_base_commit(
    pinned_clone: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "app"

    assert main(["checkout", str(destination), "--parcel-desk", str(pinned_clone)]) == 0
    head = git("rev-parse", "HEAD", cwd=destination).decode()
    assert capsys.readouterr().out == head


def test_every_checkout_of_the_pin_has_the_same_base_commit(
    pinned_clone: Path, tmp_path: Path
) -> None:
    first = parcel_desk.checkout(pinned_clone, tmp_path / "one")
    second = parcel_desk.checkout(pinned_clone, tmp_path / "two")

    assert first == second
