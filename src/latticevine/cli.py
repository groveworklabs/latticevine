"""The `latticevine` command line."""

import argparse
import sys
from importlib.metadata import version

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
    args = parser.parse_args(argv)
    if not args.version:
        parser.print_help()
        return 0
    try:
        find_verifier()
    except VerifierError as error:
        print(f"latticevine: {error}", file=sys.stderr)
        return 1
    # find_verifier refuses a verifier that reports any other version.
    print(f"latticevine {version('latticevine')}")
    print(f"latticevine-verifier {version('latticevine')}")
    return 0
