"""The read-only status and handoff: each step's state from the ledger and the
checkout as they are now, why evidence is stale, the next check, the current
edits and the latest note, as a claim. Neither writes anything."""

import hashlib
import io
import os
import subprocess
import tarfile
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from verifier_replies import answer, configure, fake, run_check, verifier

from latticevine.parcel_desk import git
from latticevine.verifier import find_verifier

FAKES = {
    "store-nickname": fake("pass"),
    "return-nickname": fake("pass"),
    "show-nickname": fake("pass"),
}


def base(checkout: Path) -> str:
    return git("rev-parse", "HEAD", cwd=checkout).decode().strip()


def inspect(config: Path, ledger: Path, checkout: Path) -> list[str | Path]:
    return ["--config", config, "--base", base(checkout), "--ledger", ledger, checkout]


def status(config: Path, ledger: Path, checkout: Path) -> dict[str, Any]:
    code, reply = verifier("status/v1", "status", *inspect(config, ledger, checkout))
    assert code == 0
    return reply


def handoff(config: Path, ledger: Path, checkout: Path) -> str:
    code, reply = verifier("handoff/v1", "handoff", *inspect(config, ledger, checkout))
    assert code == 0
    markdown: str = reply["markdown"]
    assert len(markdown.encode()) <= 6 * 1024
    return markdown


def step(reply: dict[str, Any], name: str) -> dict[str, Any]:
    found: list[dict[str, Any]] = [s for s in reply["steps"] if s["step"] == name]
    assert len(found) == 1
    return found[0]


def save_progress(ledger: Path, note: str, *args: str) -> None:
    request: list[str | Path] = ["--request-id", str(uuid4()), "--ledger", ledger]
    code, _ = verifier(
        "progress_saved/v1", "save-progress", *request, "--note", note, *args
    )
    assert code == 0


def interrupt(config: Path, ledger: Path, checkout: Path, name: str) -> None:
    """Start a check whose process kills the verifier, and wait for the lock."""
    args: list[str | Path] = [
        find_verifier(),
        "run-check",
        "--request-id",
        str(uuid4()),
    ]
    args += ["--config", config, "--step", name, "--check", name, "--ledger", ledger]
    subprocess.run(
        [*args, checkout],
        capture_output=True,
        timeout=30,
        check=False,
    )
    deadline = time.monotonic() + 10
    while step(status(config, ledger, checkout), name)["state"] == "running":
        assert time.monotonic() < deadline, "the check never let go of the lock"
        time.sleep(0.05)


def test_a_fresh_plan_is_missing_everything_and_starts_at_the_first_step(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES)

    reply = status(config, ledger, checkout)

    assert [
        (s["step"], s["state"], s["blocked_by"], s["eligible"]) for s in reply["steps"]
    ] == [
        ("store-nickname", "missing", [], True),
        ("return-nickname", "missing", ["store-nickname"], False),
        ("show-nickname", "missing", ["return-nickname"], False),
    ]
    assert reply["next"] == {"step": "store-nickname", "check": "store-nickname"}
    assert reply["edits"] == []
    assert reply["warnings"] == []


def test_a_stale_step_names_the_changed_ingredients_and_files(
    tmp_path: Path, checkout: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LATTICEVINE_TEST_SETTING", "one")
    config = configure(tmp_path, FAKES, environment=["LATTICEVINE_TEST_SETTING"])
    run_check(config, ledger, checkout)
    assert (
        step(status(config, ledger, checkout), "store-nickname")["state"] == "verified"
    )

    monkeypatch.setenv("LATTICEVINE_TEST_SETTING", "two")
    [check] = step(status(config, ledger, checkout), "store-nickname")["checks"]
    assert check["state"] == "stale"
    assert check["stale"] == {"ingredients": ["environment"], "files": []}
    monkeypatch.setenv("LATTICEVINE_TEST_SETTING", "one")

    (checkout / "uv.lock").write_text("changed\n")
    (checkout / "pyproject.toml").unlink()
    (checkout / "notes.md").write_text("new\n")
    reply = status(config, ledger, checkout)

    stored = step(reply, "store-nickname")
    assert stored["state"] == "stale"
    assert stored["checks"][0]["stale"] == {
        "ingredients": ["lockfile", "workspace"],
        "files": [
            {"path": "notes.md", "change": "added"},
            {"path": "pyproject.toml", "change": "deleted"},
            {"path": "uv.lock", "change": "modified"},
        ],
    }
    assert step(reply, "return-nickname")["blocked_by"] == ["store-nickname"]
    assert reply["next"] == {"step": "store-nickname", "check": "store-nickname"}
    assert [(e["path"], e["change"]) for e in reply["edits"]] == [
        ("notes.md", "added"),
        ("pyproject.toml", "deleted"),
        ("uv.lock", "modified"),
    ]
    [warning] = reply["warnings"]
    assert (
        "lockfile, workspace changed" in warning
        and "deleted `pyproject.toml`" in warning
    )


def test_a_changed_manifest_names_no_files(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES)
    attempt = run_check(config, ledger, checkout)[1]["started"]["attempt_id"]
    manifest = ledger / "attempts" / attempt / "manifest.json"
    manifest.write_text(manifest.read_text().replace("uv.lock", "uv.lack"))
    (checkout / "notes.md").write_text("new\n")

    reply = status(config, ledger, checkout)

    [check] = step(reply, "store-nickname")["checks"]
    assert check["stale"] == {"ingredients": ["workspace"]}
    assert "its manifest is missing or changed" in reply["warnings"][0]


def test_a_note_is_a_claim_and_never_changes_a_steps_state(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES | {"store-nickname": fake("fail")})
    run_check(config, ledger, checkout)
    before = status(config, ledger, checkout)

    save_progress(
        ledger,
        "Storage done, tests green.",
        *["--step", "store-nickname", "--path", "src/parcel_desk/orders.py"],
    )
    reply = status(config, ledger, checkout)

    assert reply["steps"] == before["steps"]
    assert step(reply, "store-nickname")["state"] == "failed"
    assert reply["claim"] == {
        "step": "store-nickname",
        "note": "Storage done, tests green.",
        "paths": ["src/parcel_desk/orders.py"],
    }
    markdown = handoff(config, ledger, checkout)
    claims = markdown[markdown.index("## Claims, not verified") :]
    assert "> Storage done, tests green." in claims
    assert "tests green" not in markdown[: markdown.index("## Claims, not verified")]
    assert "Check `store-nickname` for step `store-nickname` failed" in markdown


def test_the_handoff_shows_the_goal_result_edits_blocker_and_next_check(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES | {"return-nickname": fake("orphan")})
    run_check(config, ledger, checkout)
    (checkout / "src" / "parcel_desk" / "orders.py").write_text("# edited\n")
    run_check(config, ledger, checkout)  # the edit made store-nickname stale
    interrupt(config, ledger, checkout, "return-nickname")

    reply = status(config, ledger, checkout)
    markdown = handoff(config, ledger, checkout)

    assert step(reply, "return-nickname")["state"] == "interrupted"
    assert reply["next"] == {"step": "return-nickname", "check": "return-nickname"}
    assert markdown.startswith("# Handoff: Add an optional collection nickname")
    assert (
        "Full status and inventory: `latticevine-verifier status --config" in markdown
    )
    assert (
        "**Next:** run check `return-nickname` for step `return-nickname`." in markdown
    )
    assert "**Blocker:** the check was interrupted" in markdown
    assert "Check `store-nickname` for step `store-nickname` passed" in markdown
    assert "- modified `src/parcel_desk/orders.py`" in markdown
    assert "| `show-nickname` | missing, blocked by `return-nickname` |" in markdown


def test_status_and_handoff_write_nothing_and_repeat_identically(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES | {"return-nickname": fake("orphan")})
    run_check(config, ledger, checkout)
    (checkout / "notes.md").write_text("an uncommitted edit\n")
    interrupt(config, ledger, checkout, "return-nickname")
    save_progress(ledger, "API half done.")

    def files(directory: Path) -> dict[str, bytes]:
        return {
            str(path.relative_to(directory)): path.read_bytes()
            for path in sorted(directory.rglob("*"))
            if path.is_file()
        }

    events = verifier("ledger_events/v1", "events", "--ledger", ledger)[1]
    database = (ledger / "ledger.sqlite3").read_bytes()
    before = files(checkout)

    first = (status(config, ledger, checkout), handoff(config, ledger, checkout))
    second = (status(config, ledger, checkout), handoff(config, ledger, checkout))

    assert first == second
    assert verifier("ledger_events/v1", "events", "--ledger", ledger)[1] == events
    assert (ledger / "ledger.sqlite3").read_bytes() == database
    assert files(checkout) == before  # .git included


def test_an_overflowing_handoff_keeps_its_warnings_and_link_within_6_kib(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES)
    run_check(config, ledger, checkout)
    save_progress(ledger, "x" * 1024, "--question", "y" * 512)
    notes = checkout / "notes"
    notes.mkdir()
    for number in range(200):
        (
            notes / f"a-rather-long-file-name-for-an-untracked-note-{number:03}.md"
        ).write_text("n\n")

    markdown = handoff(config, ledger, checkout)

    assert "Full status and inventory: `latticevine-verifier status" in markdown
    assert "## Warnings" in markdown
    assert "check `store-nickname` is stale: workspace changed" in markdown
    assert "and 190 more" in markdown
    assert "200 files differ from base" in markdown
    assert "notes/a-rather-long-file-name-for-an-untracked-note-199.md" not in markdown


@pytest.mark.parametrize(
    ("args", "kind"),
    [
        (["--note", "n" * 1025], "too_long"),
        (["--note", "n", "--question", "q" * 513], "too_long"),
        (["--note", "n", *["--path", "p"] * 17], "too_long"),
        (["--note", "n", "--step", "missing"], "unknown_step"),
    ],
)
def test_an_oversized_or_misplaced_note_is_refused(
    ledger: Path, args: list[str], kind: str
) -> None:
    code, reply = answer(
        "save-progress", "--request-id", str(uuid4()), "--ledger", ledger, *args
    )

    assert (code, [p["kind"] for p in reply["problems"]]) == (1, [kind])
    assert [
        e["kind"]
        for e in verifier("ledger_events/v1", "events", "--ledger", ledger)[1]["events"]
    ] == ["plan_accepted"]


def test_status_without_a_ledger_or_a_plan_is_refused(
    tmp_path: Path, checkout: Path
) -> None:
    config = configure(tmp_path, FAKES)
    ledger = tmp_path / "ledger"

    code, reply = answer("status", *inspect(config, ledger, checkout))
    assert (code, [p["kind"] for p in reply["problems"]]) == (1, ["no_ledger"])

    save_progress(ledger, "A note before any plan.")
    code, reply = answer("status", *inspect(config, ledger, checkout))
    assert (code, [p["kind"] for p in reply["problems"]]) == (1, ["no_plan"])


def test_the_evidence_digest_follows_the_inputs_and_not_the_attempts(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, FAKES)
    run_check(config, ledger, checkout)
    first = status(config, ledger, checkout)["evidence_digest"]

    run_check(config, ledger, checkout)  # a new attempt, on the same files
    assert status(config, ledger, checkout)["evidence_digest"] == first

    (checkout / "notes.md").write_text("an edit\n")
    assert status(config, ledger, checkout)["evidence_digest"] != first


def patch(config: Path, checkout: Path, to: Path) -> tuple[str, bytes]:
    """The patch's digest, and its bytes as the verifier writes them to `to`."""
    inventory: list[str | Path] = ["--config", config, "--base", base(checkout)]
    code, reply = verifier(
        "inventory/v1", "inventory", *inventory, "--patch-to", to, checkout
    )
    assert code == 0
    return reply["patch_digest"], to.read_bytes()


def test_the_checkouts_git_directory_changes_nothing_the_verifier_does(
    checkout: Path, ledger: Path, tmp_path: Path
) -> None:
    config = configure(tmp_path, FAKES)
    orders = "src/parcel_desk/orders.py"
    with (checkout / orders).open("a") as file:
        file.write("# an edit to show\n")
    (checkout / "notes.txt").write_bytes(b"one\r\ntwo\r\n")
    digest, plain = patch(config, checkout, tmp_path / "plain.patch")
    assert b"+# an edit to show" in plain

    # Settings in .git, which is neither an eligible input nor in the patch:
    # a clean filter that hides the edit and leaves a marker, a split index,
    # line-ending conversion and another order of files in the diff.
    marker = tmp_path / "marker"
    original = tmp_path / "original.py"
    original.write_bytes(git("show", f"HEAD:{orders}", cwd=checkout))
    (checkout / ".git" / "info").mkdir(exist_ok=True)
    (checkout / ".git" / "info" / "attributes").write_text(f"{orders} filter=hide\n")
    order = tmp_path / "order"
    order.write_text(f"{orders}\nnotes.txt\n")
    settings = {
        "filter.hide.clean": f"sh -c 'echo ran >> {marker}; cat {original}'",
        "core.splitIndex": "true",
        "core.autocrlf": "true",
        "diff.orderFile": str(order),
    }
    for name, value in settings.items():
        git("config", name, value, cwd=checkout)

    def snapshot() -> dict[str, bytes]:
        found = sorted((checkout / ".git").rglob("*"))
        return {str(path): path.read_bytes() for path in found if path.is_file()}

    before = snapshot()

    assert patch(config, checkout, tmp_path / "planted.patch") == (digest, plain)
    edits = status(config, ledger, checkout)["edits"]
    assert {"path": orders, "change": "modified"} in edits
    assert "orders.py" in handoff(config, ledger, checkout)

    assert not marker.exists()
    assert snapshot() == before


@pytest.mark.parametrize(
    "setting", ["assume-unchanged", "skip-worktree", "both flags", "user attributes"]
)
def test_the_patch_depends_only_on_the_eligible_files_and_the_base(
    checkout: Path,
    ledger: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
) -> None:
    config = configure(tmp_path, FAKES)
    orders = "src/parcel_desk/orders.py"
    with (checkout / orders).open("a") as file:
        file.write("# an edit to show\n")
    digest, plain = patch(config, checkout, tmp_path / "plain.patch")
    assert b"+# an edit to show" in plain

    # Index flags in the checkout, or an attribute file outside it: neither is
    # an eligible file, so neither may change the patch or the edits.
    if setting == "user attributes":
        (tmp_path / "xdg" / "git").mkdir(parents=True)
        (tmp_path / "xdg" / "git" / "attributes").write_text("*.py -diff\n")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    for flag in ("assume-unchanged", "skip-worktree"):
        if setting in (flag, "both flags"):
            git("update-index", f"--{flag}", orders, cwd=checkout)

    assert patch(config, checkout, tmp_path / "flagged.patch") == (digest, plain)
    edits = status(config, ledger, checkout)["edits"]
    assert {"path": orders, "change": "modified"} in edits


def applied(checkout: Path, patch: Path, to: Path) -> Path:
    """The base's files, as `git archive` gives them, with `patch` applied."""
    to.mkdir()
    archive = git("archive", base(checkout), cwd=checkout)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        tar.extractall(to, filter="data")
    git("apply", str(patch), cwd=to)
    return to


@pytest.mark.parametrize("setting", ["index metadata", "ident", "line endings"])
def test_the_patch_reproduces_the_files_the_checks_ran_on(
    checkout: Path, ledger: Path, tmp_path: Path, setting: str
) -> None:
    config = configure(tmp_path, FAKES)
    orders = "src/parcel_desk/orders.py"
    edited = checkout / orders
    if setting == "index metadata":
        # The index names the base's blob with the edited file's metadata, so
        # a Git that trusts the metadata never reads the edit.
        pinned = git("rev-parse", f"HEAD:{orders}", cwd=checkout).decode().strip()
        edited.write_bytes(edited.read_bytes() + b"# an edit to show\n")
        past = time.time() - 3600
        os.utime(edited, (past, past))
        git("add", orders, cwd=checkout)
        index_path = checkout / ".git" / "index"
        index = bytearray(index_path.read_bytes())
        added = git("rev-parse", f":{orders}", cwd=checkout).decode().strip()
        at = index.find(bytes.fromhex(added))
        index[at : at + 20] = bytes.fromhex(pinned)
        index[-20:] = hashlib.sha1(bytes(index[:-20])).digest()
        index_path.write_bytes(bytes(index))
        assert git("diff", "HEAD", cwd=checkout) == b""  # the checkout's own Git
    elif setting == "ident":
        (checkout / ".gitattributes").write_text("*.py ident\n")
        with edited.open("ab") as file:
            file.write(b'VERSION = "$Id: what the checks ran on $"\n')
    else:
        (checkout / ".gitattributes").write_text("*.py text\n")
        edited.write_bytes(edited.read_bytes().replace(b"\n", b"\r\n"))

    patch(config, checkout, tmp_path / "change.patch")
    copy = applied(checkout, tmp_path / "change.patch", tmp_path / "applied")

    for path in (orders, ".gitattributes"):
        if (checkout / path).exists():
            assert (copy / path).read_bytes() == (checkout / path).read_bytes(), path
    edits = status(config, ledger, checkout)["edits"]
    assert {"path": orders, "change": "modified"} in edits
