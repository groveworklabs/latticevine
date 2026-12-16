"""The `latticevine` command line."""

import argparse
import os
import sys
from importlib.metadata import version
from pathlib import Path

from latticevine import parcel_desk, workflow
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
    run.add_argument("--base", required=True, help="the checkout's base commit")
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
    resume.add_argument("--base", required=True, help="the checkout's base commit")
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
            return outcome(final)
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
            return outcome(final)
        else:
            parser.print_help()
    except (
        VerifierError,
        parcel_desk.ParcelDeskError,
        workflow.ResumeError,
        CheckpointError,
    ) as error:
        print(f"latticevine: {error}", file=sys.stderr)
        return 1
    return 0


def outcome(final: workflow.State) -> int:
    """Print how a run ended: 0 when every step is verified, 3 for review."""
    print(f"thread {final['thread_id']}")
    if final["review"] is not None:
        print(f"review: {final['review']}")
        return 3
    print("every step is verified")
    return 0
