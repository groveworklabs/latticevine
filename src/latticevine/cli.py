"""The `latticevine` command line."""

import argparse
import json
import os
import re
import sqlite3
import sys
import uuid
from importlib.metadata import version
from pathlib import Path

from latticevine import demos, parcel_desk, preview, workflow
from latticevine.checkpoints import CheckpointError
from latticevine.planner import NICKNAME_EDITS, ScriptedPlanner
from latticevine.verifier import VerifierError, find_verifier


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="latticevine",
        description="Durable coding-agent workflows with verified handoffs.",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="print the versions of latticevine and its verifier, and exit",
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    clone = commands.add_parser(
        "clone-parcel-desk",
        help=f"clone parcel-desk {parcel_desk.TAG} into DIRECTORY, or check the "
        "clone already there",
    )
    clone.add_argument("directory", type=Path)
    checkout = commands.add_parser(
        "checkout",
        help=f"export parcel-desk's app/ at {parcel_desk.TAG} into DESTINATION, a "
        "new Git repository, and print its base commit",
    )
    checkout.add_argument("destination", type=Path)
    checkout.add_argument(
        "--parcel-desk",
        type=Path,
        default=os.environ.get("LATTICEVINE_PARCEL_DESK_DIR") or None,
        help="the parcel-desk clone (default: $LATTICEVINE_PARCEL_DESK_DIR)",
    )
    run = commands.add_parser(
        "run",
        help="drive the nickname plan in CHECKOUT until every step is verified or "
        "one needs review; exits 3 for review",
    )
    run.add_argument("checkout", type=Path)
    run.add_argument(
        "--base", required=True, help="the ID of the checkout's base commit"
    )
    run.add_argument(
        "--workdir",
        type=Path,
        required=True,
        help="where the verifier's configuration and the checkpoints are kept",
    )
    run.add_argument(
        "--ledger",
        type=Path,
        help="the ledger's directory (default: the checkout's, under "
        "$LATTICEVINE_LEDGER_DIR)",
    )
    run.add_argument(
        "--parcel-desk",
        type=Path,
        default=os.environ.get("LATTICEVINE_PARCEL_DESK_DIR") or None,
        help="the parcel-desk clone (default: $LATTICEVINE_PARCEL_DESK_DIR)",
    )
    resume = commands.add_parser(
        "resume",
        help="print the handoff for CHECKOUT, then resume its thread from a fresh "
        "process until every step is verified or one needs review; exits 3 for "
        "review",
    )
    resume.add_argument("checkout", type=Path)
    resume.add_argument(
        "--base", required=True, help="the ID of the checkout's base commit"
    )
    resume.add_argument(
        "--workdir",
        type=Path,
        required=True,
        help="the run's directory, with the verifier's configuration and the "
        "checkpoints",
    )
    resume.add_argument(
        "--ledger",
        type=Path,
        help="the ledger's directory (default: the checkout's, under "
        "$LATTICEVINE_LEDGER_DIR)",
    )
    for command in (run, resume):
        command.add_argument(
            "--edits",
            type=Path,
            default=NICKNAME_EDITS,
            metavar="FILE",
            help="the scripted planner's edits, a TOML file (default: the nickname "
            "plan's)",
        )
        command.add_argument(
            "--checkpoints",
            default=os.environ.get("LATTICEVINE_CHECKPOINT_URL") or None,
            metavar="URL",
            help="the PostgreSQL 18 database for the checkpoints (default: "
            "$LATTICEVINE_CHECKPOINT_URL; unset, a SQLite file in the workdir)",
        )
    review = commands.add_parser(
        "review",
        help="the review stub: record a decision on OPERATION_ID's exact patch in "
        "the preview tool's store",
    )
    review.add_argument("operation_id", metavar="OPERATION_ID", type=operation)
    review.add_argument("--patch-digest", required=True, type=patch_digest)
    decided = review.add_mutually_exclusive_group(required=True)
    decided.add_argument(
        "--approve", action="store_const", const="approve", dest="outcome"
    )
    decided.add_argument(
        "--reject", action="store_const", const="reject", dest="outcome"
    )
    review.add_argument("--reviewer", required=True, help="who decided")
    review.add_argument(
        "--workdir",
        type=Path,
        required=True,
        help="the run's directory, which holds the preview tool's store",
    )
    previews = commands.add_parser(
        "previews",
        help="print the preview tool's listing, in preview_listing/v1, or with "
        "--operation the patch copy a preview renders",
    )
    previews.add_argument("--workdir", type=Path, required=True)
    previews.add_argument("--operation", type=operation, metavar="OPERATION_ID")
    demo = commands.add_parser(
        "demo",
        help="run one of the brief's demonstrations in a fresh checkout under --dir",
    )
    demo.add_argument("name", choices=["lost-response", "stale-review"])
    demo.add_argument("--dir", type=Path, required=True, help="a new directory")
    demo.add_argument(
        "--parcel-desk",
        type=Path,
        default=os.environ.get("LATTICEVINE_PARCEL_DESK_DIR") or None,
        help="the parcel-desk clone (default: $LATTICEVINE_PARCEL_DESK_DIR)",
    )
    demo.add_argument(
        "--checkpoints",
        default=os.environ.get("LATTICEVINE_CHECKPOINT_URL") or None,
        metavar="URL",
        help="the PostgreSQL 18 database for the checkpoints (default: "
        "$LATTICEVINE_CHECKPOINT_URL; unset, a SQLite file)",
    )
    args = parser.parse_args(argv)

    try:
        if args.version:
            find_verifier()
            # find_verifier refuses a verifier that reports any other version.
            print(f"latticevine {version('latticevine')}")
            print(f"latticevine-verifier {version('latticevine')}")
        elif args.command == "clone-parcel-desk":
            parcel_desk.clone(args.directory)
        elif args.command == "checkout":
            if args.parcel_desk is None:
                parser.error(
                    "checkout needs --parcel-desk or LATTICEVINE_PARCEL_DESK_DIR"
                )
            print(parcel_desk.checkout(args.parcel_desk, args.destination))
        elif args.command == "run":
            if args.parcel_desk is None:
                parser.error("run needs --parcel-desk or LATTICEVINE_PARCEL_DESK_DIR")
            final = workflow.run(
                args.checkout,
                args.base,
                args.workdir,
                args.parcel_desk,
                args.ledger,
                ScriptedPlanner.load(args.edits),
                checkpoints=args.checkpoints,
            )
            return outcome(final, args.workdir)
        elif args.command == "resume":
            # The report is out before the thread acts, even if it then dies.
            _, final = workflow.resume(
                args.checkout,
                args.base,
                args.workdir,
                args.ledger,
                ScriptedPlanner.load(args.edits),
                report=lambda handoff: print(handoff, flush=True),
                checkpoints=args.checkpoints,
            )
            return outcome(final, args.workdir)
        elif args.command == "review":
            if not args.reviewer.strip():
                parser.error("--reviewer must name someone")
            preview.record_decision(
                args.workdir / "previews.sqlite",
                args.operation_id,
                args.patch_digest,
                args.outcome,
                args.reviewer,
            )
            print(
                f"recorded: {args.reviewer} decided {args.outcome} on operation "
                f"{args.operation_id} for patch {args.patch_digest}"
            )
        elif args.command == "demo":
            if args.parcel_desk is None:
                parser.error("demo needs --parcel-desk or LATTICEVINE_PARCEL_DESK_DIR")
            if args.dir.exists():
                parser.error(f"{args.dir} exists: a demo needs a new directory")
            args.dir.mkdir(parents=True)
            show = (
                demos.lost_response
                if args.name == "lost-response"
                else demos.stale_review
            )
            show(args.dir, args.parcel_desk, args.checkpoints)
        elif args.command == "previews":
            store = args.workdir / "previews.sqlite"
            if args.operation is None:
                print(json.dumps(preview.listing(store), indent=2))
            elif (copy := preview.patch(store, args.operation)) is None:
                print(f"latticevine: no preview for {args.operation}", file=sys.stderr)
                return 1
            else:
                sys.stdout.buffer.write(copy)
        else:
            parser.print_help()
    except (
        VerifierError,
        parcel_desk.ParcelDeskError,
        workflow.ResumeError,
        CheckpointError,
        preview.PreviewError,
        sqlite3.Error,
        demos.DemoError,
    ) as error:
        print(f"latticevine: {error}", file=sys.stderr)
        return 1
    return 0


def outcome(final: workflow.State, workdir: Path) -> int:
    """Print how a run ended: 0 when every step is verified, waiting for review
    or approved; 3 when it stopped for a person to look at a problem or a
    rejection."""
    print(f"thread {final['thread_id']}")
    if final["review"] is not None:
        print(f"review: {final['review']}")
        return 3
    print("every step is verified")
    proposal = final.get("proposal")
    if proposal is None:
        return 0
    operation, patch = proposal["operation_id"], proposal["patch_digest"]
    if workflow.waiting(final):
        print(f"waiting for review: operation {operation}, patch {patch}")
        print(
            f"decide with: latticevine review {operation} --patch-digest {patch} "
            f"--approve|--reject --reviewer NAME --workdir {workdir}"
        )
    elif (preview_id := final.get("preview_id")) is not None:
        print(
            f"published: preview {preview_id} for operation {operation}, patch {patch}"
        )
    return 0


def operation(text: str) -> str:
    """An operation ID: a UUID, as Latticevine mints them."""
    try:
        return str(uuid.UUID(text))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a UUID") from None


def patch_digest(text: str) -> str:
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", text):
        raise argparse.ArgumentTypeError(f"{text!r} is not a sha256: digest")
    return text
