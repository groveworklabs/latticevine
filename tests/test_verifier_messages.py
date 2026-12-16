"""The verifier answers over its JSON interface in messages that match the
schemas generated from its types, and accepts the nickname plan."""

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import jsonschema
import pytest
from verifier_replies import schema, verifier

ROOT = Path(__file__).resolve().parent.parent
NICKNAME_PLAN = ROOT / "src" / "latticevine" / "plans" / "nickname.json"
# Pinned: a change here means every recorded plan digest changes too.
NICKNAME_DIGEST = (
    "sha256:7d9aa045f55e7a748755f867581276c8caf689b3cbfcd4d5402fb224ec4f2a66"
)


def accept(plan: Path, tmp_path: Path) -> list[str | Path]:
    """The arguments to accept `plan` into a ledger of its own under `tmp_path`."""
    ids = ["--request-id", str(uuid4()), "--thread-id", str(uuid4())]
    return ["accept-plan", *ids, "--ledger", tmp_path / "ledger", plan]


def test_version_answers_its_message() -> None:
    assert verifier("verifier_version/v1", "version")[0] == 0


def test_the_nickname_plan_is_accepted_in_order(tmp_path: Path) -> None:
    plan = json.loads(NICKNAME_PLAN.read_text(encoding="utf-8"))
    jsonschema.validate(plan, schema("plan/v1"))

    status, reply = verifier("plan_accepted/v1", *accept(NICKNAME_PLAN, tmp_path))

    assert status == 0
    assert reply["order"] == ["store-nickname", "return-nickname", "show-nickname"]
    assert reply["plan_digest"] == NICKNAME_DIGEST


def test_the_same_plan_laid_out_otherwise_has_the_same_order_and_digest(
    tmp_path: Path,
) -> None:
    plan = json.loads(NICKNAME_PLAN.read_text(encoding="utf-8"))
    plan["steps"].reverse()
    shuffled = tmp_path / "plan.json"
    shuffled.write_text(json.dumps(plan, indent=None, sort_keys=True))

    _, reply = verifier("plan_accepted/v1", *accept(shuffled, tmp_path))

    assert reply["order"] == ["store-nickname", "return-nickname", "show-nickname"]
    assert reply["plan_digest"] == NICKNAME_DIGEST


@pytest.mark.parametrize(
    ("steps", "kind", "named"),
    [
        (
            [
                {"id": "a", "prerequisites": ["b"], "checks": ["a"]},
                {"id": "b", "prerequisites": ["a"], "checks": ["b"]},
            ],
            "cycle",
            ["a", "b"],
        ),
        (
            [{"id": "a", "prerequisites": ["missing"], "checks": ["a"]}],
            "unknown_prerequisite",
            ["a"],
        ),
    ],
)
def test_a_broken_plan_is_refused_naming_its_steps(
    tmp_path: Path, steps: list[dict[str, Any]], kind: str, named: list[str]
) -> None:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"message": "plan/v1", "steps": steps}))

    status, reply = verifier("refusal/v1", *accept(path, tmp_path))

    assert status == 1
    assert [(p["kind"], p["steps"]) for p in reply["problems"]] == [(kind, named)]
    assert not (tmp_path / "ledger").exists()  # a refused plan records nothing


def test_a_plan_with_an_unknown_field_is_refused(tmp_path: Path) -> None:
    plan = json.loads(NICKNAME_PLAN.read_text(encoding="utf-8"))
    plan["steps"][0]["prerequisite"] = []  # a misspelt field is never ignored
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan))

    status, reply = verifier("refusal/v1", *accept(path, tmp_path))

    assert status == 1
    assert [p["kind"] for p in reply["problems"]] == ["unreadable"]
    assert "prerequisite" in reply["problems"][0]["detail"]
