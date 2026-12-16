"""A stand-in check for the verifier's tests.

    python fake_check.py <mode> <report> [<path>]

It writes a JUnit report like pytest's, for the one case `fake::test_case`,
then exits as the mode says. `<path>` is a file for the modes that need one.
"""

import json
import os
import signal
import sys
import time
from pathlib import Path

REPORT = """<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">\
<testsuite name="fake" tests="1"><testcase classname="fake" name="{name}">{child}\
</testcase></testsuite></testsuites>"""


def report(path: Path, child: str = "", name: str = "test_case") -> None:
    path.write_text(REPORT.format(name=name, child=child), encoding="utf-8")


def main(mode: str, path: Path, extra: Path | None) -> int:
    match mode:
        case "pass":
            report(path)
        case "fail":
            report(path, '<failure message="no">no</failure>')
            return 1
        case "skip":
            report(path, '<skipped message="later" />')
        case "other":
            report(path, name="test_other")
        case "garbage":
            path.write_text("not a report <", encoding="utf-8")
        case "disagree":
            report(path)
            return 1
        case "none":
            pass
        case "sleep":
            assert extra is not None
            extra.write_text(str(os.getpid()), encoding="utf-8")
            time.sleep(60)
        case "touch":
            assert extra is not None
            with extra.open("a", encoding="utf-8") as file:
                file.write("changed while the check ran\n")
            report(path)
        case "orphan":
            # Kill the verifier that started this check, leaving its attempt
            # with a start and no finish.
            os.kill(os.getppid(), signal.SIGKILL)
        case "env":
            assert extra is not None
            extra.write_text(json.dumps(dict(os.environ)), encoding="utf-8")
            report(path)
        case _:
            raise SystemExit(f"fake_check: no mode {mode!r}")
    return 0


if __name__ == "__main__":
    extra = Path(sys.argv[3]) if len(sys.argv) > 3 else None
    raise SystemExit(main(sys.argv[1], Path(sys.argv[2]), extra))
