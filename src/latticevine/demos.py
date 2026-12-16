"""The brief's second and third demonstrations, scripted.

    latticevine demo lost-response --dir DIR --parcel-desk CLONE [--checkpoints URL]
    latticevine demo stale-review  --dir DIR --parcel-desk CLONE [--checkpoints URL]

Each runs the nickname plan in a fresh checkout under DIR, with every session
a separate worker process in a process group of its own, as a restarted worker
would be. Each says what happens as it goes and returns what it saw.
"""

import hashlib
import os
import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from latticevine import parcel_desk, preview
from latticevine.verifier import call

# The patch of the checkout before any edit: an obsolete patch to approve.
EMPTY_PATCH = "sha256:" + hashlib.sha256(b"").hexdigest()
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"


class DemoError(Exception):
    """A step of a demonstration did not go as the demonstration needs."""


@dataclass
class Session:
    """One worker's run: its exit status and what it printed."""

    status: int
    output: str

    def find(self, pattern: str) -> str:
        found = re.search(pattern, self.output, re.MULTILINE)
        if found is None:
            raise DemoError(f"expected {pattern!r} in:\n{self.output}")
        return found[1]

    @property
    def thread(self) -> str:
        return self.find(rf"^thread ({UUID})$")

    @property
    def waiting(self) -> tuple[str, str]:
        """The operation and patch a waiting session proposed."""
        operation = self.find(rf"waiting for review: operation ({UUID}),")
        patch = self.find(
            r"waiting for review: operation \S+ patch (sha256:[0-9a-f]{64})"
        )
        return operation, patch


@dataclass
class Demo:
    root: Path
    clone: Path
    checkpoints: str | None
    say: Callable[[str], None]
    checkout: Path = field(init=False)
    base: str = field(init=False)

    def __post_init__(self) -> None:
        self.checkout = self.root / "app"
        self.base = parcel_desk.checkout(self.clone, self.checkout)
        self.say(
            f"A fresh checkout of parcel-desk {parcel_desk.TAG} at {self.checkout}."
        )
        store = "PostgreSQL" if self.checkpoints else "a SQLite file"
        self.say(f"Checkpoints go to {store}.")

    @property
    def workdir(self) -> Path:
        return self.root / "work"

    @property
    def ledger(self) -> Path:
        return self.root / "ledger"

    @property
    def store(self) -> Path:
        return self.workdir / "previews.sqlite"

    def latticevine(self, *args: str | Path, crash: str | None = None) -> Session:
        # Only this demo's settings: no inherited crash point, and no other
        # checkpoint database than the one it names.
        dropped = ("LATTICEVINE_CRASH", "LATTICEVINE_CHECKPOINT_URL")
        environment = {k: v for k, v in os.environ.items() if k not in dropped}
        if crash:
            environment["LATTICEVINE_CRASH"] = crash
        done = subprocess.run(
            ["latticevine", *map(str, args)],
            env=environment,
            capture_output=True,
            text=True,
            timeout=600,
            start_new_session=True,
            check=False,
        )
        return Session(done.returncode, done.stdout + done.stderr)

    def where(self) -> list[str | Path]:
        found: list[str | Path] = ["--base", self.base, "--workdir", self.workdir]
        found += ["--ledger", self.ledger]
        if self.checkpoints:
            found += ["--checkpoints", self.checkpoints]
        return found

    def run(self) -> Session:
        return self.latticevine(
            "run", self.checkout, *self.where(), "--parcel-desk", self.clone
        )

    def resume(self, crash: str | None = None) -> Session:
        return self.latticevine("resume", self.checkout, *self.where(), crash=crash)

    def review(self, operation: str, patch: str, outcome: str, reviewer: str) -> None:
        session = self.latticevine(
            "review",
            operation,
            "--patch-digest",
            patch,
            f"--{outcome}",
            "--reviewer",
            reviewer,
            "--workdir",
            self.workdir,
        )
        if session.status != 0:
            raise DemoError(session.output)

    def status(self) -> dict[str, Any]:
        args: list[str | Path] = ["--config", self.workdir / "verifier.json"]
        args += ["--base", self.base, "--ledger", self.ledger, self.checkout]
        return call("status/v1", "status", *args)


def expect(session: Session, status: int, what: str) -> Session:
    if session.status != status:
        raise DemoError(
            f"{what}: exit status {session.status}, not {status}:\n{session.output}"
        )
    return session


@dataclass(frozen=True)
class LostResponse:
    thread: str
    operation_id: str
    preview_id: str
    # Every delivery of publish_preview for the operation, oldest first.
    deliveries: list[dict[str, str | None]]
    listing: dict[str, Any]
    # The threads each session ran, which must all be one.
    threads: list[str]


def lost_response(
    root: Path,
    clone: Path,
    checkpoints: str | None = None,
    say: Callable[[str], None] = print,
) -> LostResponse:
    """A reviewer approves the exact receipt patch while the worker restarts,
    and the resumed thread writes one preview though the response to the first
    write is lost."""
    demo = Demo(root, clone, checkpoints, say)

    say("1. Session A runs the plan until its proposal waits for review, and stops.")
    first = expect(demo.run(), 0, "session A")
    operation, patch = first.waiting
    say(f"   Operation {operation} proposes patch {patch}.")

    say("2. A reviewer approves an obsolete patch: the checkout before its edits.")
    demo.review(operation, EMPTY_PATCH, "approve", "Ada")
    say("3. The worker restarts at the review interrupt and resumes the same thread.")
    second = expect(demo.resume(), 0, "the restart at the review interrupt")
    if second.waiting != (operation, patch):
        raise DemoError(f"the obsolete approval moved the thread on:\n{second.output}")
    say("   The decision for the obsolete patch is refused: the thread waits again.")

    say("4. The reviewer approves the exact patch.")
    demo.review(operation, patch, "approve", "Ada")
    say("5. The worker restarts and delivers publish_preview, and is killed just")
    say("   after the preview tool commits: the response is lost.")
    expect(demo.resume(crash="after:preview:publish"), -9, "the first delivery")
    say("6. The worker restarts and delivers publish_preview again, under the same")
    say("   operation ID.")
    fourth = expect(demo.resume(), 0, "the second delivery")
    preview_id = fourth.find(rf"published: preview ({UUID}) for operation {operation}")
    say(f"   It recovers the original preview, {preview_id}.")

    deliveries = preview.deliveries(demo.store, operation)
    listing = preview.listing(demo.store)
    outcomes = ", ".join(str(d["outcome"]) for d in deliveries)
    say(f"Deliveries for operation {operation}: {outcomes}.")
    say(f"The listing holds {len(listing['previews'])} preview.")
    # The killed session printed no thread: it died first.
    threads = [first.thread, second.thread, fourth.thread]
    return LostResponse(
        first.thread, operation, preview_id, deliveries, listing, threads
    )


@dataclass(frozen=True)
class StaleReview:
    expired_operation: str
    new_operation: str
    new_patch: str
    # The storage step's check while the review waits on the altered migration.
    stale: dict[str, Any]
    # Each step's prerequisites that block it, at the same moment.
    blocked: dict[str, list[str]]
    deliveries: list[dict[str, str | None]]
    listing: dict[str, Any]
    # Each report recorded before the alteration: its recorded digest, and the
    # digest of the report still on disk.
    reports: list[tuple[str | None, str | None]]


def stale_review(
    root: Path,
    clone: Path,
    checkpoints: str | None = None,
    say: Callable[[str], None] = print,
) -> StaleReview:
    """Altering the migration while a review waits expires the proposal, marks
    the storage evidence stale and blocks the dependent steps until they are
    verified again; the earlier reports stay readable with their digests."""
    demo = Demo(root, clone, checkpoints, say)

    say("1. Session A runs the plan until its proposal waits for review.")
    first = expect(demo.run(), 0, "session A")
    operation, patch = first.waiting
    say(f"   Operation {operation} proposes patch {patch}.")
    events = call("ledger_events/v1", "events", "--ledger", demo.ledger)["events"]

    say("2. Someone alters the storage step's migration while the review waits.")
    migration = (
        demo.checkout / "src/parcel_desk/migrations/0004_collection_nickname.sql"
    )
    with migration.open("a", encoding="utf-8") as file:
        file.write("-- altered while its review was pending\n")
    status = demo.status()
    steps = {step["step"]: step for step in status["steps"]}
    [stale] = steps["store-nickname"]["checks"]
    blocked = {name: step["blocked_by"] for name, step in steps.items()}
    changed = stale.get("stale") or {}
    files = ", ".join(f"{f['change']} {f['path']}" for f in changed.get("files") or [])
    ingredients = ", ".join(changed.get("ingredients", []))
    say(
        f"   The storage evidence is {stale['state']}: {ingredients} changed ({files})."
    )
    for name, prerequisites in blocked.items():
        if prerequisites:
            say(f"   Step {name} is blocked by {', '.join(prerequisites)}.")

    say("3. The reviewer approves the patch they were shown, now obsolete.")
    demo.review(operation, patch, "approve", "Ada")
    say("4. The worker resumes: publish_preview asks the verifier again, the patch")
    say("   has changed, and the proposal expires. The checks run again on the")
    say("   altered files, and a new operation waits for review.")
    second = expect(demo.resume(), 0, "the resume after the approval")
    new_operation, new_patch = second.waiting
    say(f"   Operation {new_operation} now proposes patch {new_patch}.")

    deliveries = preview.deliveries(demo.store, operation)
    listing = preview.listing(demo.store)
    reports: list[tuple[str | None, str | None]] = []
    for event in events:
        if event["kind"] == "check_finished":
            report = demo.ledger / "attempts" / event["attempt_id"] / "report.xml"
            on_disk = "sha256:" + hashlib.sha256(report.read_bytes()).hexdigest()
            reports.append((event.get("report_digest"), on_disk))
    say(f"{len(reports)} earlier reports stay readable with their original digests.")
    return StaleReview(
        operation,
        new_operation,
        new_patch,
        stale,
        blocked,
        deliveries,
        listing,
        reports,
    )
