"""The same bounded, fail-closed backend gate for local runs, PRs and images."""

import os
from pathlib import Path
import signal
import subprocess
import sys


BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
from app.utils.python_subprocess import python_subprocess_launch  # noqa: E402

# The application lane grew past 7,100 tests and took 439 to 554 s on
# GitHub-hosted runners across recent green runs, with a slower runner timing
# out at 600 s at 88% done and nothing hung. Fifteen minutes keeps headroom for
# slower hosted runners while still stopping a real teardown hang well inside
# each job's 25-minute limit.
TEST_TIMEOUT_SECONDS = 900
# Pure tests need no database or app, so they run first in their own process:
# that proves they still do not, and fails fast on a broken decision rule.
PURE_TEST_TIMEOUT_SECONDS = 120


def run(command: list[str], timeout: int) -> int:
    executable, environment = python_subprocess_launch()
    if command[0] == sys.executable:
        command = [executable, *command[1:]]
    process = subprocess.Popen(command, cwd=BACKEND, env=environment, start_new_session=os.name == "posix")
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        # A printed pytest summary is not successful process exit: leaked workers
        # and teardown hangs must stop an image from being published.
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            process.kill()
        process.wait()
        print(f"Regression gate timed out after {timeout}s: {command}", file=sys.stderr)
        return 124


def main() -> int:
    coverage = [sys.executable, "-m", "coverage"]
    commands = [
        ([*coverage, "erase"], 30),
        ([*coverage, "run", "-m", "pytest", "tests/pure", "-v", "--tb=short"], PURE_TEST_TIMEOUT_SECONDS),
        (
            [*coverage, "run", "--append", "-m", "pytest", "tests/", "--ignore=tests/pure"]
            + ["-v", "--tb=short", "--durations=20"],
            TEST_TIMEOUT_SECONDS,
        ),
        ([*coverage, "report"], 30),
    ]
    for command, timeout in commands:
        result = run(command, timeout)
        if result:
            return result
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
