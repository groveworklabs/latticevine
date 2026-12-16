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
from verifier_replies import answer, verifier

from latticevine import parcel_desk
from latticevine.parcel_desk import COMMIT, TAG, git
from latticevine.verifier import find_verifier

ROOT = Path(__file__).resolve().parent.parent
PLAN = ROOT / "src" / "latticevine" / "plans" / "nickname.json"
FAKE = Path(__file__).with_name("fake_check.py")
CASE = "fake::test_case"


@pytest.fixture
def checkout(pinned_clone: Path, tmp_path: Path) -> Path:
    destination = tmp_path / "app"
    parcel_desk.checkout(pinned_clone, destination)
    return destination


def accept(ledger: Path, plan: Path = PLAN) -> None:
    ids = ["--request-id", str(uuid4()), "--thread-id", str(uuid4())]
    status, _ = verifier(
        "plan_accepted/v1", "accept-plan", *ids, "--ledger", ledger, plan
    )
    assert status == 0


@pytest.fixture
def ledger(tmp_path: Path) -> Path:
    ledger = tmp_path / "ledger"
    accept(ledger)
    return ledger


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
    inventory: list[str | Path] = ["inventory", "--config", config, "--base", "HEAD"]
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
    config = configure(
        tmp_path, {"store-nickname": fake("touch", f"{{checkout}}/{path}")}
    )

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

    assert finished(run_check(config, ledger, checkout)[1])["verdict"] == "pass"

    environment = json.loads(seen.read_text())
    assert environment.pop("LATTICEVINE_DECLARED") == "yes"
    assert environment.pop("PYTHONDONTWRITEBYTECODE") == "1"
    assert environment.pop("PYTEST_ADDOPTS") == "-p no:cacheprovider -q"
    # Python itself may add LC_CTYPE, and macOS __CF_USER_TEXT_ENCODING.
    assert set(environment) <= {"LC_CTYPE", "__CF_USER_TEXT_ENCODING"}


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
