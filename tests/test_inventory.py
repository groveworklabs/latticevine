"""The verifier inventories a checkout without writing to it."""

import json
import os
import zlib
from pathlib import Path
from typing import Any

import pytest
from verifier_replies import verifier

from latticevine import parcel_desk
from latticevine.parcel_desk import git

EMPTY_PATCH = "sha256:e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


@pytest.fixture
def config(tmp_path: Path) -> Path:
    path = tmp_path / "verifier.json"
    # uv.lock is tracked, so this pattern must not hide it.
    exclude = [".venv/", "__pycache__/", "uv.lock"]
    path.write_text(json.dumps({"message": "verifier_config/v1", "exclude": exclude}))
    return path


@pytest.fixture
def checkout(pinned_clone: Path, tmp_path: Path) -> tuple[Path, str]:
    destination = tmp_path / "app"
    return destination, parcel_desk.checkout(pinned_clone, destination)


def inventory(checkout: Path, base: str, config: Path) -> dict[str, Any]:
    args: list[str | Path] = ["inventory", "--config", config, "--base", base]
    status, reply = verifier("inventory/v1", *args, checkout)
    assert status == 0
    return reply


def snapshot(directory: Path) -> dict[str, bytes]:
    """Every file under directory, .git included."""
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in sorted(directory.rglob("*"))
        if path.is_file()
    }


def tracked(checkout: Path) -> set[str]:
    return set(git("ls-files", "-z", cwd=checkout).decode().split("\0")) - {""}


def test_a_fresh_checkout_has_an_empty_patch_and_a_repeatable_inventory(
    checkout: tuple[Path, str], config: Path
) -> None:
    app, base = checkout

    reply = inventory(app, base, config)

    assert reply["base"] == base
    assert reply["patch_digest"] == EMPTY_PATCH
    assert {entry["path"] for entry in reply["files"]} == tracked(app)
    assert inventory(app, base, config) == reply
    assert inventory(app, base[:12], config) == reply


def test_eligible_inputs_are_defined_inside_the_checkout(
    checkout: tuple[Path, str],
    config: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app, base = checkout
    (app / "notes.md").write_text("an untracked file counts\n")
    (app / ".gitignore").write_text("ignored.txt\n")
    (app / "ignored.txt").write_text("an in-tree .gitignore excludes this\n")
    (app / ".git" / "info").mkdir(exist_ok=True)
    (app / ".git" / "info" / "exclude").write_text("hidden.txt\n")
    (app / "hidden.txt").write_text(".git/info/exclude never hides a file\n")
    (app / ".venv" / "lib").mkdir(parents=True)
    (app / ".venv" / "lib" / "site.py").write_text("the configuration excludes this\n")
    # A user's global excludes and inherited Git variables never apply.
    (tmp_path / "global-ignore").write_text("global.txt\n")
    (tmp_path / "gitconfig").write_text(
        f"[core]\n\texcludesFile = {tmp_path / 'global-ignore'}\n"
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(tmp_path / "stray-index"))
    (app / "global.txt").write_text("global excludes never hide a file\n")

    paths = {entry["path"] for entry in inventory(app, base, config)["files"]}

    added = {"notes.md", ".gitignore", "hidden.txt", "global.txt"}
    assert paths == tracked(app) | added
    assert "uv.lock" in paths
    assert not (tmp_path / "stray-index").exists()


@pytest.mark.parametrize("change", ["delete", "mode", "binary"])
def test_each_change_changes_both_digests(
    checkout: tuple[Path, str], config: Path, change: str
) -> None:
    app, base = checkout
    data = app / "data.bin"
    data.write_bytes(bytes(range(256)))
    before = inventory(app, base, config)

    if change == "delete":
        (app / "src" / "parcel_desk" / "zones.py").unlink()
        expected = {"path": "src/parcel_desk/zones.py", "mode": "deleted"}
    elif change == "mode":
        (app / "pyproject.toml").chmod(0o755)
        expected = {"path": "pyproject.toml", "mode": "executable"}
    else:
        # A text diff would print "Binary files differ" for any change.
        data.write_bytes(bytes(range(255)) + b"\x00")
        expected = {"path": "data.bin", "mode": "regular"}
    after = inventory(app, base, config)

    assert after["workspace_digest"] != before["workspace_digest"]
    assert after["patch_digest"] != before["patch_digest"]
    [entry] = [e for e in after["files"] if e["path"] == expected["path"]]
    assert {key: entry[key] for key in expected} == expected
    assert ("digest" in entry) == (change != "delete")


def test_inventory_leaves_the_checkout_and_git_byte_identical(
    checkout: tuple[Path, str], config: Path
) -> None:
    app, base = checkout
    (app / "notes.md").write_text("untracked\n")
    (app / "src" / "parcel_desk" / "zones.py").unlink()
    with (app / "pyproject.toml").open("a") as file:
        file.write("\n")
    # A tracked file whose times changed makes plain `git diff` rewrite the index.
    os.utime(app / "uv.lock", (0, 0))
    before = snapshot(app)

    inventory(app, base, config)
    inventory(app, base, config)

    assert snapshot(app) == before


def test_a_bad_base_checkout_or_configuration_is_refused(
    checkout: tuple[Path, str], config: Path, tmp_path: Path
) -> None:
    app, base = checkout
    bad_config = tmp_path / "bad.json"
    bad_config.write_text(json.dumps({"message": "verifier_config/v1", "excludes": []}))

    cases: list[tuple[list[str | Path], str]] = [
        (["--config", config, "--base", "no-such-commit", app], "unknown_base"),
        # The verifier reads no ref from the checkout: a base is a commit ID.
        (["--config", config, "--base", "HEAD", app], "unknown_base"),
        (["--config", config, "--base", base, tmp_path], "not_a_checkout"),
        (["--config", bad_config, "--base", base, app], "unreadable"),
    ]
    for args, kind in cases:
        status, reply = verifier("refusal/v1", "inventory", *args)
        assert status == 1
        assert [problem["kind"] for problem in reply["problems"]] == [kind]


def test_a_split_index_the_agents_git_wrote_is_read(
    checkout: tuple[Path, str], config: Path, tmp_path: Path
) -> None:
    app, base = checkout
    (app / "notes.md").write_text("untracked\n")
    (app / "src" / "parcel_desk" / "zones.py").unlink()
    expected = inventory(app, base, config)

    git("update-index", "--split-index", cwd=app)
    assert list((app / ".git").glob("sharedindex.*"))

    assert inventory(app, base, config) == expected


@pytest.mark.parametrize(
    ("target", "refused"),
    [
        ("{outside}", True),  # absolute, outside the checkout
        ("{app}/pyproject.toml", True),  # absolute: an export would still point here
        ("../../outside.txt", True),  # relative, climbing out
        ("up/../outside.txt", True),  # climbing out through a link inside
        ("{climb}{inside}/pyproject.toml", True),  # to the root, then back in
        ("../pyproject.toml", False),
        ("missing.txt", False),
    ],
)
def test_a_link_that_leaves_the_checkout_is_refused(
    checkout: tuple[Path, str], config: Path, tmp_path: Path, target: str, refused: bool
) -> None:
    app, base = checkout
    outside = tmp_path / "outside.txt"
    outside.write_text("in neither the key nor the patch\n")
    notes = app / "notes"
    notes.mkdir()
    (notes / "up").symlink_to("..")
    climb, inside = "../" * 64, str(app.resolve()).lstrip("/")
    (notes / "link").symlink_to(
        target.format(outside=outside, app=app, climb=climb, inside=inside)
    )
    args: list[str | Path] = ["inventory", "--config", config, "--base", base, app]

    if refused:
        status, reply = verifier("refusal/v1", *args)
        assert (status, [p["kind"] for p in reply["problems"]]) == (
            1,
            ["unsupported_file"],
        )
        assert "notes/link" in reply["problems"][0]["detail"]
    else:
        status, reply = verifier("inventory/v1", *args)
        assert status == 0
        [link] = [entry for entry in reply["files"] if entry["path"] == "notes/link"]
        assert link["mode"] == "symlink"


def test_a_rewritten_object_in_the_base_is_refused(
    checkout: tuple[Path, str], config: Path, ledger: Path
) -> None:
    app, base = checkout
    zones = "src/parcel_desk/zones.py"
    edited = (app / zones).read_bytes() + b"# an edit to show\n"
    (app / zones).write_bytes(edited)
    # The base's object for the file now holds the edited bytes, under the
    # base's ID: a Git that trusts its store sees no change to show.
    oid = git("rev-parse", f"{base}:{zones}", cwd=app).decode().strip()
    loose = app / ".git" / "objects" / oid[:2] / oid[2:]
    loose.chmod(0o644)
    loose.write_bytes(zlib.compress(b"blob %d\0" % len(edited) + edited))

    for command in ("inventory", "status"):
        args: list[str | Path] = ["--config", config, "--base", base]
        if command == "status":
            args += ["--ledger", ledger]
        status, reply = verifier("refusal/v1", command, *args, app)
        assert (status, [p["kind"] for p in reply["problems"]]) == (
            1,
            ["corrupt_object"],
        )
        assert oid in reply["problems"][0]["detail"]
        assert zones in reply["problems"][0]["detail"]
