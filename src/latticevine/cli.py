"""The `latticevine` command line."""

import argparse
import os
import sys
from importlib.metadata import version
from pathlib import Path

from latticevine import parcel_desk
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
        else:
            parser.print_help()
    except (VerifierError, parcel_desk.ParcelDeskError) as error:
        print(f"latticevine: {error}", file=sys.stderr)
        return 1
    return 0
