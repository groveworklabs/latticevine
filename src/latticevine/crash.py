"""Crash points for the restart harness, named in `LATTICEVINE_CRASH`.

- `<before|after>:checkpoint:<node>[:<n>]` ends this process group abruptly
  just before or after the checkpointer saves the writes of `node`'s n-th run
  in this process (the first, by default).
- `<before|after>:preview:<commit>[:<n>]` does so around the preview store's
  n-th commit of that name in this process: `publish` for a delivery of
  publish_preview, `decision` for the review stub's.
- `<before|after>:ledger:<commit>` ends the verifier's process group at that
  commit of the ledger. The workflow then ends its own group when it sees the
  verifier killed, as a crashed worker would be.

Unset, nothing happens.
"""

import os
import signal
from collections import Counter
from typing import NoReturn

VARIABLE = "LATTICEVINE_CRASH"
_runs: Counter[str] = Counter()


def end() -> NoReturn:
    """End this process group at once, as a crash would."""
    os.killpg(os.getpgrp(), signal.SIGKILL)
    raise SystemExit("unreachable: SIGKILL ends the process first")


def checkpoint(when: str, node: str) -> None:
    """A crash point around the checkpointer's save of a node's writes."""
    _point(when, "checkpoint", node)


def preview(when: str, commit: str) -> None:
    """A crash point around a commit of the preview store."""
    _point(when, "preview", commit)


def _point(when: str, store: str, name: str) -> None:
    spec = os.environ.get(VARIABLE)
    if not spec:
        return
    if when == "before":
        _runs[f"{store}:{name}"] += 1
    match spec.split(":"):
        case [named_when, named_store, named]:
            run = 1
        case [named_when, named_store, named, nth]:
            run = int(nth)
        case _:
            return
    if (named_when, named_store, named, run) == (
        when,
        store,
        name,
        _runs[f"{store}:{name}"],
    ):
        end()


def verifier_killed(returncode: int) -> None:
    """Follow a verifier that a crash point killed, when one is set."""
    if os.environ.get(VARIABLE) and returncode == -signal.SIGKILL:
        end()
