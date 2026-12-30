"""Run existing pytest with fresh storage and machine-readable evidence.

Usage: python scripts/harness_pytest.py --output-dir ABSOLUTE_NEW_DIR -- [pytest args]

The output directory must be outside the repository and must not exist. This
wrapper does not install packages, alter permissions, invoke Git, or grant review
approval. The caller owns process timeouts and the execution environment.
"""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import platform
import subprocess
import sys
import time
from uuid import uuid4
from typing import TextIO


class _Tee(io.TextIOBase):
    def __init__(self, console: TextIO, log: TextIO) -> None:
        self.console = console
        self.log = log

    @property
    def encoding(self) -> str:
        return getattr(self.console, "encoding", None) or "utf-8"

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def write(self, text: str) -> int:
        self.log.write(text)
        self.log.flush()
        try:
            self.console.write(text)
        except UnicodeEncodeError:
            self.console.write(text.encode(self.encoding, errors="replace").decode(self.encoding))
        return len(text)

    def flush(self) -> None:
        self.log.flush()
        self.console.flush()


class _Evidence:
    """Count actual hook events, retaining errors outside the test call phase.

    Strict XPASS is a failed report in pytest and is counted as failed here too.
    One test may fail its call and error during teardown, so outcome/error totals
    need not add up to collected. Warnings count observed warning hook events.
    """

    def __init__(self) -> None:
        self.counts = Counter({
            "collected": 0, "passed": 0, "failed": 0, "skipped": 0,
            "xfailed": 0, "xpassed": 0, "errors": 0, "warnings": 0,
        })
        self.details = Counter({
            "collection_errors": 0, "setup_errors": 0, "teardown_errors": 0,
        })
        self.session_finished = False
        self.internal_error = False

    def pytest_configure(self, config) -> None:
        if config.option.collectonly:
            import pytest

            raise pytest.UsageError("Harness verification requires execution, not collect-only mode.")

    def pytest_collection_finish(self, session) -> None:
        self.counts["collected"] = len(session.items)

    def pytest_collectreport(self, report) -> None:
        if report.failed:
            self.counts["errors"] += 1
            self.details["collection_errors"] += 1

    def pytest_runtest_logreport(self, report) -> None:
        if report.failed and report.when != "call":
            self.counts["errors"] += 1
            self.details[f"{report.when}_errors"] += 1
        elif report.skipped:
            self.counts["xfailed" if hasattr(report, "wasxfail") else "skipped"] += 1
        elif report.when == "call":
            if report.passed:
                self.counts["xpassed" if hasattr(report, "wasxfail") else "passed"] += 1
            elif report.failed:
                self.counts["failed"] += 1

    def pytest_warning_recorded(self, warning_message, when, nodeid, location) -> None:
        self.counts["warnings"] += 1

    def pytest_internalerror(self, excrepr, excinfo) -> None:
        self.internal_error = True

    def pytest_sessionfinish(self, session, exitstatus) -> None:
        self.session_finished = True


def _parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    # All pytest arguments follow an explicit separator to avoid wrapper ambiguity.
    if "--" in argv:
        separator = argv.index("--")
        namespace = parser.parse_args(argv[:separator])
        pytest_args = argv[separator + 1:]
    else:
        namespace = parser.parse_args(argv)
        pytest_args = []
    reserved = ("--basetemp", "--junitxml", "--junit-xml")
    if any(arg == key or arg.startswith(key + "=") for arg in pytest_args for key in reserved):
        parser.error("basetemp and JUnit paths are managed by this wrapper")
    if not namespace.output_dir.is_absolute():
        parser.error("output-dir must be an absolute path")
    return namespace, pytest_args


def main(argv: list[str] | None = None) -> int:
    namespace, pytest_args = _parse_args(sys.argv[1:] if argv is None else argv)
    repository = Path(__file__).resolve().parents[1]
    output = namespace.output_dir.resolve()
    if output.is_relative_to(repository):
        raise SystemExit("Output directory must be outside the repository.")
    if output.exists():
        raise SystemExit("Output directory already exists; refusing to overwrite it.")
    output.mkdir(parents=True, exist_ok=False)
    # Keep Windows upload test paths below MAX_PATH without weakening isolation.
    # Only this new ignored scratch child is used; never reuse a caller directory.
    temp_parent = repository / "scratch"
    ignored = subprocess.run(["git", "check-ignore", "--quiet", "--", str(temp_parent / "harness-temp")],
                             cwd=repository, capture_output=True).returncode == 0
    if not ignored:
        raise SystemExit("Repository scratch must be ignored before using isolated test storage.")
    temp_parent.mkdir(exist_ok=True)
    basetemp = temp_parent / ("ht-" + uuid4().hex[:12])
    if basetemp.exists():
        raise SystemExit("Fresh test directory unexpectedly exists.")
    junit = output / "junit.xml"
    # Both controlled paths are new. No existing --basetemp is recursively removed.
    arguments = [
        *pytest_args, f"--basetemp={basetemp}", f"--junitxml={junit}",
        "-o", f"cache_dir={output / 'pytest-cache'}",
    ]
    evidence = _Evidence()
    started = datetime.now(timezone.utc)
    start = time.perf_counter()
    exit_code = 3
    error = None
    pytest_version = None
    with (output / "pytest.log").open("w", encoding="utf-8") as log:
        with redirect_stdout(_Tee(sys.stdout, log)), redirect_stderr(_Tee(sys.stderr, log)):
            try:
                import pytest

                pytest_version = pytest.__version__
                exit_code = int(pytest.main(arguments, plugins=[evidence]))
            except KeyboardInterrupt:
                exit_code = 130
                error = "Interrupted before pytest completed."
                print(error, file=sys.stderr)
            except Exception:
                error = "Unable to complete the pytest invocation."
                print(error, file=sys.stderr)
    interrupted = exit_code in (2, 130)
    completed = evidence.session_finished and not interrupted and not evidence.internal_error and error is None
    result = "PASSED" if completed and exit_code == 0 else "FAILED" if completed else "INCOMPLETE"
    summary = {
        "schema_version": 1,
        "repository_root": str(repository),
        "working_directory": str(Path.cwd()),
        "command": [sys.executable, "-m", "pytest", *arguments],
        "environment": {"python": platform.python_version(), "platform": platform.platform(), "pytest": pytest_version},
        "started_at_utc": started.isoformat(),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(),
        "duration_seconds": round(time.perf_counter() - start, 3),
        "pytest_exit_code": exit_code,
        "completed": completed,
        "interrupted": interrupted,
        "result": result,
        "review_status": "PENDING",
        "counts": dict(evidence.counts),
        "details": dict(evidence.details),
        "artifacts": {"log": "pytest.log", "summary": "summary.json", "junit": "junit.xml" if junit.is_file() else None},
        "error": error,
    }
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"HARNESS_RESULT={result}; SUMMARY={output / 'summary.json'}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
