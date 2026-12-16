"""The verifier runs a named check in an attempt of its own, holding the
per-checkout lock, and records its start and finish with the verification key
before and after. Only a complete passing report for unchanged inputs passes."""

import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from verifier_replies import PLAN, accept, configure, fake, run_check, verifier

from latticevine.parcel_desk import COMMIT, TAG, git
from latticevine.verifier import find_verifier
from latticevine.workflow import nickname_config


def finished(reply: dict[str, Any]) -> dict[str, Any]:
    assert reply["message"] == "check_attempt/v1", reply
    assert reply["state"] == "finished"
    record: dict[str, Any] = reply["finished"]
    return record


def kinds(ledger: Path) -> list[str]:
    status, reply = verifier("ledger_events/v1", "events", "--ledger", ledger)
    assert status == 0
    return [event["kind"] for event in reply["events"]]


def changed(reply: dict[str, Any]) -> set[str]:
    before = reply["started"]["key"]["ingredients"]
    after = reply["finished"]["key"]["ingredients"]
    return {name for name in before if before[name] != after[name]}


def sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def test_the_nickname_check_fails_on_the_base_and_passes_with_the_patch(
    tmp_path: Path,
    checkout: Path,
    ledger: Path,
    pinned_clone: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    runner = pinned_clone / "fixtures" / "nickname" / "run_check.py"
    command = {
        "version": "1",
        "argv": [
            sys.executable,
            str(runner),
            "store-nickname",
            "{checkout}",
            "{report}",
        ],
        "cases": ["test_store_nickname::test_store_nickname"],
        "timeout_seconds": 120,
    }
    config = configure(
        tmp_path,
        {"store-nickname": command},
        environment=["PATH", "HOME", "UV_OFFLINE", "UV_CACHE_DIR"],
    )

    base = finished(run_check(config, ledger, checkout)[1])
    assert (base["verdict"], base["reasons"], base["exit_status"]) == ("fail", [], 1)

    git(
        "apply",
        str(pinned_clone / "fixtures" / "nickname" / "reference.patch"),
        cwd=checkout,
    )
    head = git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    inventory: list[str | Path] = ["inventory", "--config", config, "--base", head]
    inventory.append(checkout)
    before = verifier("inventory/v1", *inventory)[1]["workspace_digest"]
    status, reply = run_check(config, ledger, checkout)
    after = verifier("inventory/v1", *inventory)[1]["workspace_digest"]

    assert status == 0
    passed = finished(reply)
    assert passed["verdict"] == "pass"
    assert passed["cases"] == [
        {"id": "test_store_nickname::test_store_nickname", "outcome": "passed"}
    ]
    # A passing check leaves the workspace as it found it, and the key unchanged.
    assert before == after == passed["key"]["ingredients"]["workspace"]
    assert reply["started"]["key"] == passed["key"]
    attempt = ledger / "attempts" / passed["attempt_id"]
    assert sha256(attempt / "report.xml") == passed["report_digest"]
    assert sha256(attempt / "log") == passed["log_digest"]
    manifest = json.loads((attempt / "manifest.json").read_text())
    assert {entry["path"] for entry in manifest} >= {"pyproject.toml", "uv.lock"}
    assert kinds(ledger) == ["plan_accepted"] + ["check_started", "check_finished"] * 2


@pytest.mark.parametrize(
    ("mode", "verdict", "reasons"),
    [
        ("pass", "pass", []),
        ("fail", "fail", []),
        ("none", "inconclusive", ["no_report"]),
        ("garbage", "inconclusive", ["unreadable_report"]),
        ("other", "inconclusive", ["other_cases"]),
        ("skip", "inconclusive", ["no_cases_executed"]),
        ("disagree", "inconclusive", ["exit_status_disagrees"]),
    ],
)
def test_only_a_complete_passing_report_passes(
    tmp_path: Path,
    checkout: Path,
    ledger: Path,
    mode: str,
    verdict: str,
    reasons: list[str],
) -> None:
    config = configure(tmp_path, {"store-nickname": fake(mode)})

    result = finished(run_check(config, ledger, checkout)[1])

    assert (result["verdict"], result["reasons"]) == (verdict, reasons)


def test_a_check_past_its_timeout_is_killed_and_inconclusive(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    pid_file = tmp_path / "pid"
    config = configure(tmp_path, {"store-nickname": fake("sleep", pid_file, timeout=1)})

    result = finished(run_check(config, ledger, checkout)[1])

    assert (result["verdict"], result["reasons"]) == (
        "inconclusive",
        ["timed_out", "no_report"],
    )
    assert result["exit_status"] is None
    with pytest.raises(ProcessLookupError):
        os.kill(int(pid_file.read_text()), 0)


@pytest.mark.parametrize(
    ("path", "ingredients"),
    [("notes.md", {"workspace"}), ("uv.lock", {"workspace", "lockfile"})],
)
def test_a_change_to_an_input_while_the_check_runs_discards_the_result(
    tmp_path: Path, checkout: Path, ledger: Path, path: str, ingredients: set[str]
) -> None:
    # The real checkout: `{checkout}` names the check's own copy of it.
    config = configure(tmp_path, {"store-nickname": fake("touch", checkout / path)})

    status, reply = run_check(config, ledger, checkout)

    assert status == 0
    result = finished(reply)
    assert (result["verdict"], result["reasons"]) == (
        "inconclusive",
        ["inputs_changed"],
    )
    assert changed(reply) == ingredients


def test_the_key_covers_every_ingredient(
    tmp_path: Path, checkout: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LATTICEVINE_TEST_SETTING", "one")
    commands = {"store-nickname": fake("pass"), "return-nickname": fake("pass")}
    settings: dict[str, Any] = {"environment": ["LATTICEVINE_TEST_SETTING"]}

    def key(step: str = "store-nickname", **overrides: Any) -> dict[str, str]:
        config = configure(
            tmp_path, overrides.pop("commands", commands), **settings | overrides
        )
        reply = run_check(config, ledger, checkout, step=step, check=step)[1]
        ingredients: dict[str, str] = finished(reply)["key"]["ingredients"]
        return ingredients

    baseline = key()

    def differs(make: Callable[[], dict[str, str]]) -> set[str]:
        other = make()
        return {name for name in baseline if baseline[name] != other[name]}

    renamed = commands | {"store-nickname": fake("pass") | {"version": "2"}}
    assert differs(lambda: key(commands=renamed)) == {"command"}
    assert differs(lambda: key("return-nickname")) == {"step", "command"}
    toolchain = [[sys.executable, "--version"], ["git", "--version"]]
    assert differs(lambda: key(toolchain=toolchain)) == {"toolchain", "configuration"}
    assert differs(lambda: key(lockfile="pyproject.toml")) == {
        "lockfile",
        "configuration",
    }
    pin = {"tag": "v0.0.9", "commit": COMMIT}
    assert differs(lambda: key(parcel_desk=pin)) == {"parcel_desk", "configuration"}
    assert differs(lambda: key(exclude=["*.tmp"])) == {"configuration"}

    monkeypatch.setenv("LATTICEVINE_TEST_SETTING", "two")
    assert differs(key) == {"environment"}
    monkeypatch.setenv("LATTICEVINE_TEST_SETTING", "one")

    edited = checkout / "pyproject.toml"
    original = edited.read_bytes()
    edited.write_bytes(original + b"\n# Edited.\n")
    assert differs(key) == {"workspace"}
    edited.write_bytes(original)

    smaller = tmp_path / "plan.json"
    smaller.write_text(
        '{"message": "plan/v1", "steps": [{"id": "store-nickname",'
        ' "prerequisites": [], "checks": ["store-nickname"]}]}'
    )
    accept(ledger, smaller)
    assert differs(key) == {"plan"}


def test_a_repeated_request_answers_its_attempt_and_appends_nothing(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    config = configure(tmp_path, {"store-nickname": fake("pass")})
    request = str(uuid4())

    first = run_check(config, ledger, checkout, request)
    events = kinds(ledger)

    assert run_check(config, ledger, checkout, request) == first
    assert kinds(ledger) == events
    status, reply = run_check(
        config,
        ledger,
        checkout,
        request,
        step="return-nickname",
        check="return-nickname",
    )
    assert (status, [p["kind"] for p in reply["problems"]]) == (1, ["request_conflict"])


def test_an_orphaned_check_reads_as_running_then_interrupted(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    pid_file = tmp_path / "pid"
    config = configure(tmp_path, {"store-nickname": fake("sleep", pid_file)})
    request = str(uuid4())
    args: list[str | Path] = [find_verifier(), "run-check", "--request-id", request]
    args += [
        "--config",
        config,
        "--step",
        "store-nickname",
        "--check",
        "store-nickname",
    ]
    worker = subprocess.Popen(
        [*args, "--ledger", ledger, checkout],
        stdout=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.monotonic() + 20
    while not pid_file.exists() or not pid_file.read_text():
        assert time.monotonic() < deadline, "the check never started"
        time.sleep(0.05)
    check = int(pid_file.read_text())

    # Kill the verifier alone: its check runs on, holding the lock.
    worker.kill()
    worker.wait(timeout=10)
    status, reply = run_check(config, ledger, checkout, request)
    assert (status, reply["state"]) == (0, "running")
    assert "finished" not in reply
    status, reply = run_check(config, ledger, checkout)
    assert (status, [p["kind"] for p in reply["problems"]]) == (1, ["ledger_locked"])

    os.killpg(check, signal.SIGKILL)
    while (reply := run_check(config, ledger, checkout, request)[1])[
        "state"
    ] == "running":
        assert time.monotonic() < deadline + 10, "the lock was never released"
        time.sleep(0.05)
    assert reply["state"] == "interrupted"
    assert kinds(ledger) == ["plan_accepted", "check_started"]


def test_a_check_sees_only_its_declared_environment(
    tmp_path: Path, checkout: Path, ledger: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LATTICEVINE_DECLARED", "yes")
    monkeypatch.setenv("LATTICEVINE_UNDECLARED", "no")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-q")
    seen = tmp_path / "environment.json"
    config = configure(
        tmp_path,
        {"store-nickname": fake("env", seen)},
        environment=["LATTICEVINE_DECLARED", "PYTEST_ADDOPTS", "LATTICEVINE_UNSET"],
    )

    first = finished(run_check(config, ledger, checkout)[1])
    assert first["verdict"] == "pass"

    environment = json.loads(seen.read_text())
    assert environment.pop("LATTICEVINE_DECLARED") == "yes"
    assert environment.pop("PYTHONDONTWRITEBYTECODE") == "1"
    assert environment.pop("PYTEST_ADDOPTS") == "-p no:cacheprovider -q"
    # A temporary directory of the attempt's own, so checks running at once
    # never share one, as pytest's basetemp would otherwise be shared.
    temporary = Path(environment.pop("TMPDIR"))
    assert temporary == ledger.resolve() / "attempts" / first["attempt_id"] / "tmp"
    # Python itself may add LC_CTYPE, and macOS __CF_USER_TEXT_ENCODING.
    assert set(environment) <= {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}
    # Each attempt has its own, yet the key is unchanged by it.
    second = finished(run_check(config, ledger, checkout)[1])
    assert second["key"] == first["key"]


@pytest.mark.parametrize(
    ("plan", "step", "check", "registry", "kind"),
    [
        (False, "store-nickname", "store-nickname", True, "no_plan"),
        (True, "missing", "store-nickname", True, "unknown_step"),
        (True, "store-nickname", "return-nickname", True, "unknown_check"),
        (True, "store-nickname", "store-nickname", False, "unknown_check"),
    ],
)
def test_a_check_the_plan_or_registry_lacks_is_refused(
    tmp_path: Path,
    checkout: Path,
    plan: bool,
    step: str,
    check: str,
    registry: bool,
    kind: str,
) -> None:
    ledger = tmp_path / "ledger"
    if plan:
        accept(ledger)
    commands = {"store-nickname": fake("pass")} if registry else {}
    config = configure(tmp_path, commands)

    status, reply = run_check(config, ledger, checkout, step=step, check=check)

    assert (status, [p["kind"] for p in reply["problems"]]) == (1, [kind])
    assert not (ledger / "attempts").exists()
    assert kinds(ledger) == (["plan_accepted"] if plan else [])


def test_a_check_sees_only_the_eligible_files(
    tmp_path: Path,
    checkout: Path,
    ledger: Path,
    pinned_clone: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    commands: dict[str, Any] = nickname_config(pinned_clone)["commands"]
    environment = ["PATH", "HOME", "UV_OFFLINE", "UV_CACHE_DIR"]
    config = configure(tmp_path, commands, environment=environment)
    base = git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    inspect: list[str | Path] = ["--config", config, "--base", base]
    inspect += ["--ledger", ledger, checkout]
    reference = pinned_clone / "fixtures" / "nickname" / "reference.patch"
    git("apply", str(reference), cwd=checkout)
    # The store edit's code, moved into a module that the checkout's own
    # .gitignore hides, so neither the key nor the patch covers it.
    package = checkout / "src" / "parcel_desk"
    (package / ".gitignore").write_text("_extra.py\n")
    (package / "_extra.py").write_text("")
    with (package / "orders.py").open("a") as file:
        file.write("from parcel_desk._extra import *  # noqa: F403\n")

    # The check runs on a copy of the eligible files only: without the hidden
    # module, it cannot pass.
    hidden = finished(run_check(config, ledger, checkout)[1])
    assert (hidden["verdict"], hidden["reasons"]) == ("inconclusive", ["other_cases"])
    export = ledger / "attempts" / hidden["attempt_id"] / "checkout"
    orders = "src/parcel_desk/orders.py"
    assert (export / orders).read_bytes() == (checkout / orders).read_bytes()
    assert not (export / "src" / "parcel_desk" / "_extra.py").exists()

    # Once eligible, the module is in the key, so a change to it after a pass
    # leaves the step no longer verified.
    (package / ".gitignore").unlink()
    passed = finished(run_check(config, ledger, checkout)[1])
    assert passed["verdict"] == "pass"
    attempt = ledger / "attempts" / passed["attempt_id"]
    manifest = json.loads((attempt / "manifest.json").read_text())
    copied = {
        str(path.relative_to(attempt / "checkout"))
        for path in (attempt / "checkout").rglob("*")
        if not path.is_dir()
    }
    assert copied == {entry["path"] for entry in manifest}
    (package / "_extra.py").write_text(
        "def get_nickname(connection, order_id):\n    return 'not what was stored'\n"
    )
    code, reply = verifier("status/v1", "status", *inspect)
    assert code == 0
    [step] = [s for s in reply["steps"] if s["step"] == "store-nickname"]
    assert step["state"] != "verified"
    [check] = step["checks"]
    assert check["state"] == "stale"
    assert check["stale"]["files"] == [
        {"path": "src/parcel_desk/_extra.py", "change": "modified"}
    ]


def test_a_change_to_the_clone_after_a_pass_makes_the_evidence_stale(
    tmp_path: Path,
    checkout: Path,
    ledger: Path,
    own_clone: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("UV_OFFLINE", "1")
    pinned = nickname_config(own_clone)
    commands: dict[str, Any] = pinned["commands"]
    environment = ["PATH", "HOME", "UV_OFFLINE", "UV_CACHE_DIR"]
    config = configure(
        tmp_path, commands, environment=environment, parcel_desk=pinned["parcel_desk"]
    )
    base = git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    inspect: list[str | Path] = ["--config", config, "--base", base]
    inspect += ["--ledger", ledger, checkout]
    reference = own_clone / "fixtures" / "nickname" / "reference.patch"
    git("apply", str(reference), cwd=checkout)

    def store_nickname() -> dict[str, Any]:
        code, reply = verifier("status/v1", "status", *inspect)
        assert code == 0
        found: list[dict[str, Any]] = reply["steps"]
        [step] = [s for s in found if s["step"] == "store-nickname"]
        return step

    assert finished(run_check(config, ledger, checkout)[1])["verdict"] == "pass"
    assert store_nickname()["state"] == "verified"

    # The check's own test, in the clone the checks run from, changes.
    test = own_clone / "fixtures" / "nickname" / "checks" / "test_store_nickname.py"
    with test.open("a") as file:
        file.write("\n\ndef test_store_nickname_again() -> None:\n    assert False\n")

    step = store_nickname()
    assert step["state"] != "verified"
    [check] = step["checks"]
    assert check["state"] == "stale"
    assert check["stale"]["ingredients"] == ["parcel_desk"]
    assert finished(run_check(config, ledger, checkout)[1])["verdict"] != "pass"


def test_a_relative_ledger_gives_what_its_absolute_form_gives(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    relative, absolute = Path("ledger"), tmp_path / "ledger"
    accept(relative)
    config = configure(tmp_path, {"store-nickname": fake("pass")})
    base = git("rev-parse", "HEAD", cwd=checkout).decode().strip()

    # The check runs from its attempt directory, and still finds its report.
    passed = finished(run_check(config, relative, checkout)[1])
    assert (passed["verdict"], passed["reasons"]) == ("pass", [])
    request: list[str | Path] = ["save-progress", "--request-id", str(uuid4())]
    assert (
        verifier("progress_saved/v1", *request, "--ledger", relative, "--note", "n")[0]
        == 0
    )

    for marker, command in [("status/v1", "status"), ("handoff/v1", "handoff")]:

        def ask(ledger: Path, marker: str = marker, command: str = command) -> Any:
            args: list[str | Path] = ["--config", config, "--base", base]
            code, reply = verifier(marker, command, *args, "--ledger", ledger, checkout)
            assert code == 0
            return reply

        assert ask(relative) == ask(absolute)
    # Nothing can resolve a `..` after a directory that does not exist.
    ids = ["--request-id", str(uuid4()), "--thread-id", str(uuid4())]
    unresolved = Path("missing") / ".." / "other"
    code, reply = verifier(
        "refusal/v1", "accept-plan", *ids, "--ledger", unresolved, PLAN
    )
    assert (code, [p["kind"] for p in reply["problems"]]) == (1, ["no_ledger"])
    assert not (tmp_path / "missing").exists()
    assert not (tmp_path / "other").exists()
    events = [
        verifier("ledger_events/v1", "events", "--ledger", ledger)[1]
        for ledger in (relative, absolute)
    ]
    assert events[0] == events[1]
    assert [e["kind"] for e in events[0]["events"]] == [
        "plan_accepted",
        "check_started",
        "check_finished",
        "progress_saved",
    ]


def test_an_explicit_ledger_inside_the_checkout_is_refused(
    tmp_path: Path, checkout: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = configure(tmp_path, {"store-nickname": fake("pass")})
    base = git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    link = tmp_path / "link"
    link.symlink_to(checkout)
    before = sorted(path.name for path in checkout.iterdir())

    def refused(ledger: Path) -> None:
        ids = ["--request-id", str(uuid4()), "--thread-id", str(uuid4())]
        where: list[str | Path] = ["--ledger", ledger, "--checkout", checkout]
        code, reply = verifier("refusal/v1", "accept-plan", *ids, *where, PLAN)
        assert (code, [p["kind"] for p in reply["problems"]]) == (1, ["no_ledger"])
        assert (
            run_check(config, ledger, checkout)[1]["problems"][0]["kind"] == "no_ledger"
        )
        inspect: list[str | Path] = ["--config", config, "--base", base]
        for command in ("status", "handoff"):
            code, reply = verifier(
                "refusal/v1", command, *inspect, "--ledger", ledger, checkout
            )
            assert (code, [p["kind"] for p in reply["problems"]]) == (1, ["no_ledger"])

    refused(checkout / "ledger")
    refused(link / "deeper" / "ledger")
    monkeypatch.chdir(checkout / "src")
    refused(Path("ledger"))
    refused(Path("../ledger"))
    assert sorted(path.name for path in checkout.iterdir()) == before
    assert not (checkout / "src" / "ledger").exists()


def test_a_clone_the_verifier_cannot_read_is_refused_not_ignored(
    tmp_path: Path, checkout: Path, ledger: Path, own_clone: Path
) -> None:
    worktree = tmp_path / "worktree"
    git("worktree", "add", "--quiet", "--detach", str(worktree), "HEAD", cwd=own_clone)
    pin = {"tag": TAG, "commit": COMMIT, "clone": str(worktree)}
    config = configure(tmp_path, {"store-nickname": fake("pass")}, parcel_desk=pin)
    base = git("rev-parse", "HEAD", cwd=checkout).decode().strip()

    def refused(reply: dict[str, Any]) -> None:
        assert reply["message"] == "refusal/v1", reply
        [problem] = reply["problems"]
        assert problem["kind"] == "not_a_checkout"
        assert problem["detail"].startswith(f"the parcel-desk clone {worktree}")

    refused(run_check(config, ledger, checkout)[1])
    inspect: list[str | Path] = ["--config", config, "--base", base, "--ledger", ledger]
    refused(verifier("refusal/v1", "status", *inspect, checkout)[1])
    # The refused check recorded nothing, and left no attempt behind.
    assert kinds(ledger) == ["plan_accepted"]
    assert list((ledger / "attempts").iterdir()) == []


def case_insensitive(directory: Path) -> bool:
    probe = directory / "case-probe"
    probe.touch()
    try:
        return (directory / "CASE-PROBE").exists()
    finally:
        probe.unlink()


def test_a_case_only_rename_lists_the_file_once_and_its_checks_run(
    tmp_path: Path, checkout: Path, ledger: Path
) -> None:
    if not case_insensitive(checkout):
        pytest.skip("this file system tells names apart by case")
    config = configure(tmp_path, {"store-nickname": fake("pass")})
    base = git("rev-parse", "HEAD", cwd=checkout).decode().strip()
    zones = checkout / "src" / "parcel_desk" / "zones.py"
    zones.rename(zones.with_name("Zones.py"))  # a plain rename, as a file tool makes
    # The checkout's own Git, which knows its file system, sees no change.
    assert git("status", "--porcelain", cwd=checkout) == b""

    args: list[str | Path] = ["--config", config, "--base", base, checkout]
    code, reply = verifier("inventory/v1", "inventory", *args)
    assert code == 0
    zones_path = "src/parcel_desk/zones.py"
    named = [f["path"] for f in reply["files"] if f["path"].lower() == zones_path]
    assert named == [zones_path]
    assert finished(run_check(config, ledger, checkout)[1])["verdict"] == "pass"
