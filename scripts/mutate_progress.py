#!/usr/bin/env python3
"""Progress-bar wrapper around the mutator.

Runs `.tools/mutator/mutator` on the given files, shows one in-place
progress line (or throttled lines when output is not a terminal), lists
survivors with their line numbers, and exits with the tool's own exit code.
"""

from __future__ import annotations

import re
import subprocess
import sys
import functools
import os
import threading
import time
from pathlib import Path
from typing import Callable

SCAN_LINE = re.compile(r"^Scan: (\d+) mutation sites in ")
SITE_LINE = re.compile(r"^(KILLED|SURVIVED|UNCOVERED|TIMEOUT)\s+(\S+):(\d+)\s+(.*)$")
MUTANT_START = re.compile(r"^(\S+):(\d+)\s+(.+)$")
SKIPPED_LINE = re.compile(r"^Skipped (\S+):(\d+) .*source bytes moved")

HELP = """usage: mutate_progress.py [--mutator PATH] [--mutator flags...] FILE [FILE ...]

Run the mutation-testing tool on the given files with a progress bar.
The total number of mutation sites comes from `mutator --scan FILE`.
Every other flag is passed through to the mutator unchanged.

  --mutator PATH   mutator launcher to run (default: .tools/mutator/mutator)
  -h, --help       show this help and exit

The percentage counts the sites selected for THIS run (`--mutate-all`
and `--no-coverage` select every site; a differential run selects only
survivors and sites in changed functions), not the mutator's kill rate.

Exit codes are the mutator's own: 0 all killed, 2 baseline failed,
3 a mutant survived. Any other exit code is returned as it is.
"""

NO_TOOL_NOTE = "docs/recon/2026-12-11-mutator-tool-setup.md"
PROBE_FILE = "src/cedh_brain/commanders.py"


def main_root(start: Path) -> Path:
    """First ancestor of start whose `.git` is a directory: the main checkout.

    A linked worktree's `.git` is a file, so the walk continues past it to
    the main checkout, where the working `.tools` copy lives. Without such
    an ancestor the starting directory is the whole scope.
    """

    for candidate in [start, *start.parents]:
        if (candidate / ".git").is_dir():
            return candidate
    return start


@functools.lru_cache(maxsize=None)
def _cached_main_root(start: str) -> str:
    return str(main_root(Path(start)))


def default_mutator(
    start: Path | None = None,
    probe: Callable[[str], bool] | None = None,
    root_resolver: Callable[[Path], Path] | None = None,
) -> str | None:
    """Nearest .tools/mutator/mutator whose quick --scan probe succeeds.

    A worktree copy can exist and be runnable while its environment is
    broken, so a candidate is only chosen when the probe passes. The walk
    stops after the first ancestor whose `.git` is a directory (the main
    checkout; a linked worktree's `.git` is a file), so a stray
    `.tools/mutator` above the repository is never picked.
    """

    start = Path(start) if start is not None else Path(__file__).resolve().parents[1]
    probe = probe or _probe_tool
    root = (root_resolver or (lambda p: Path(_cached_main_root(str(p)))))(start)
    chain = [start, *start.parents]
    chain = chain[: chain.index(root) + 1] if root in chain else chain[:1]
    for candidate in chain:
        path = candidate / ".tools" / "mutator" / "mutator"
        if path.is_file() and os.access(path, os.X_OK) and probe(str(path)):
            return str(path)
    return None


@functools.lru_cache(maxsize=None)
def _probe_tool(path: str) -> bool:
    """Run `<tool> --scan` on a small known file; a Scan line means it works."""

    known = Path(__file__).resolve().parents[1] / PROBE_FILE
    if not known.is_file():
        return False
    try:
        result = subprocess.run(
            [path, "--scan", str(known)],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0 and "Scan:" in result.stdout


def fmt_elapsed(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    return f"{seconds // 60}m{seconds % 60}s"


def render(
    done: int,
    total: int | None,
    killed: int,
    survived: int,
    elapsed: float,
    reason: str | None = None,
    width: int = 10,
) -> str:
    counts = f"killed {killed}, survived {survived}"
    tail = f"elapsed {fmt_elapsed(elapsed)}"
    if total is None:
        bar = "-" * width
        return f"[{bar}]  --  {done}/?  {counts}  {tail}" + (f"  ({reason})" if reason else "")
    percent = min(100, round(done * 100 / total)) if total else 100
    filled = round(percent * width / 100)
    bar = "#" * filled + "-" * (width - filled)
    return f"[{bar}] {percent:3d}% of {total} selected sites  {done}/{total}  {counts}  {tail}"


def scan_total_from_text(text: str) -> int | None:
    match = SCAN_LINE.search(text)
    return int(match.group(1)) if match else None


class Counter:
    """Mutable tallies for one file's run."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.started = 0
        self.finished = 0
        self.killed = 0
        self.survived = 0
        self.survivor_lines: list[str] = []
        self.last_note = ""

    def snapshot(self) -> tuple[int, int, int, int]:
        with self.lock:
            return self.started, self.finished, self.killed, self.survived


def _real_spawn(
    cmd: list[str], on_stdout: Callable[[str], None], on_stderr: Callable[[str], None]
) -> int:
    """Run cmd, pump its lines to the callbacks, return its exit code."""

    process = subprocess.Popen(
        cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1
    )

    def pump(stream, callback: Callable[[str], None]) -> None:
        assert stream is not None
        for line in stream:
            callback(line.rstrip("\n"))
        stream.close()

    threads = [
        threading.Thread(target=pump, args=(process.stdout, on_stdout)),
        threading.Thread(target=pump, args=(process.stderr, on_stderr)),
    ]
    for thread in threads:
        thread.start()
    code = process.wait()
    for thread in threads:
        thread.join()
    return code


def run_files(
    files: list[str],
    passthrough: list[str],
    mutator: str,
    out: Callable[[str], None],
    terminal: bool,
    spawn: Callable | None = None,
    scan_results: dict | None = None,
    clock: Callable[[], float] = time.monotonic,
    min_terminal_interval: float = 0.25,
    min_nonterminal_interval: float = 10.0,
) -> int:
    """Run the mutator on each file and report progress. Returns its exit code."""

    spawn = spawn or _real_spawn
    scan_results = scan_results or {}
    min_interval = min_terminal_interval if terminal else min_nonterminal_interval
    newline = "\r" if terminal else "\n"
    overall_killed = overall_survived = overall_done = 0
    overall_total = 0
    overall_known = True
    exit_codes: list[int] = []
    final_survivors: list[str] = []

    for path in files:
        if path in scan_results:
            total, reason = scan_results[path]
        else:
            total, reason = _scan_total(mutator, path, spawn)
        counter = Counter()
        start = clock()
        last_emit = [start]
        done_at_end = [0, 0]  # killed, survived

        def emit(final: bool) -> None:
            now = clock()
            if not final and now - last_emit[0] < min_interval:
                return
            last_emit[0] = now
            started, finished, killed, survived = counter.snapshot()
            shown = max(started, finished)
            line = render(shown, total, killed, survived, now - start, reason=reason)
            out(line + newline)
            flush = getattr(out, "flush", None)
            if flush:
                flush()

        def on_stdout(line: str) -> None:
            match = SITE_LINE.match(line)
            if not match:
                return
            label, _file, _line_number, description = match.groups()
            with counter.lock:
                counter.finished += 1
                if label == "KILLED":
                    counter.killed += 1
                elif label == "SURVIVED":
                    counter.survived += 1
                counter.last_note = f"{label.lower()} {description}"
            if label == "SURVIVED":
                survivor = f"SURVIVED {_file}:{_line_number} {description}"
                with counter.lock:
                    counter.survivor_lines.append(survivor)
                out(survivor + "\n")
                flush = getattr(out, "flush", None)
                if flush:
                    flush()
            emit(final=False)

        def on_stderr(line: str) -> None:
            if SKIPPED_LINE.match(line):
                with counter.lock:
                    counter.started += 1
                    counter.finished += 1
                    counter.survived += 1
                return
            if MUTANT_START.match(line):
                with counter.lock:
                    counter.started += 1
                    counter.last_note = line
                emit(final=False)

        code = spawn([mutator, *passthrough, "--verbose", path], on_stdout, on_stderr)
        exit_codes.append(code)
        started, finished, killed, survived = counter.snapshot()
        finished = max(started, finished)
        done_at_end[0], done_at_end[1] = killed, survived
        overall_killed += killed
        overall_survived += survived
        overall_done += finished
        if total is None:
            overall_known = False
            out(
                render(
                    finished, None, killed, survived, clock() - start, reason=reason
                )
                + f"  {path}  exit {code}\n"
            )
        else:
            overall_total += total
            out(
                render(finished, total, killed, survived, clock() - start, reason=reason)
                + f"  {path}  exit {code}\n"
            )
        final_survivors.extend(counter.survivor_lines)

    if final_survivors:
        out("Survivors:\n")
        for survivor in final_survivors:
            out(survivor + "\n")
    if len(files) > 1:
        reason = None if overall_known else "a scan produced no site count"
        out(
            render(
                overall_done,
                overall_total if overall_known else None,
                overall_killed,
                overall_survived,
                0,
                reason=reason,
            )
            + "  overall\n"
        )
    if any(code == 2 for code in exit_codes):
        return 2
    if any(code == 3 for code in exit_codes):
        return 3
    for code in exit_codes:
        if code != 0:
            return code
    return 2 if not exit_codes else 0


def _scan_total(mutator: str, path: str, spawn: Callable) -> tuple[int | None, str | None]:
    collected: list[str] = []
    try:
        code = spawn([mutator, "--scan", path], collected.append, lambda line: None)
    except OSError as exc:
        return None, f"scan could not run: {exc}"
    if code != 0:
        return None, f"scan exited {code}"
    total = scan_total_from_text("\n".join(collected))
    if total is None:
        return None, "scan produced no site count"
    return total, None


DEFAULT_MUTATOR = str(main_root(Path(__file__).resolve().parents[1]) / ".tools" / "mutator" / "mutator")


# Flags the mutator takes without a value; every other flag consumes the next token as its value, so a
# value with spaces in it stays one passthrough item and never becomes a file name.
BOOLEAN_FLAGS = frozenset(
    {"--scan", "--mutate-all", "--no-coverage", "--changed", "--since-last-run", "--use-existing-coverage",
     "--reuse-coverage", "--verbose", "-h", "--help"}
)


def split_argv(argv: list[str], default: str | None = DEFAULT_MUTATOR) -> tuple[str | None, list[str], list[str]]:
    """(mutator, files, passthrough flags) from the command line, with every flag's value kept attached."""
    mutator = default
    files: list[str] = []
    passthrough: list[str] = []
    pending: list[str] = []
    tokens = iter(argv)
    for token in tokens:
        if pending:
            pending.append(token)
            passthrough.extend(pending)
            pending = []
        elif token == "--mutator":
            mutator = next(tokens, default)
        elif token == "--":
            files.extend(tokens)
        elif token in BOOLEAN_FLAGS or not token.startswith("-"):
            (passthrough if token.startswith("-") else files).append(token)
        else:
            pending = [token]  # an unknown flag: its value (the next token, if any) belongs to it
    passthrough.extend(pending)  # a trailing flag with no value is passed through as it is
    return mutator, files, passthrough


def main(
    argv: list[str] | None = None,
    probe: Callable[[str], bool] | None = None,
    spawn: Callable | None = None,
    out: Callable[[str], None] | None = None,
    start: Path | None = None,
) -> int:
    """Run the files through the mutator; ``start`` is where the search for the tool begins (default: this checkout)."""
    if argv and ("-h" in argv or "--help" in argv):
        print(HELP, end="")
        return 0
    mutator, files, passthrough = split_argv(list(argv or ()), default=None)
    if mutator is None:
        mutator = default_mutator(start or Path(__file__).resolve().parents[1], probe=probe)
        if mutator is None:
            printer = out or print
            printer(
                "No working mutator found in this tree or the main repository; "
                f"see {NO_TOOL_NOTE} for how to set it up.\n"
            )
            return 2
    if not files:
        print(HELP, end="")
        return 2
    return run_files(
        files,
        passthrough,
        mutator,
        out=out or print,
        terminal=sys.stdout.isatty(),
        spawn=spawn,
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
