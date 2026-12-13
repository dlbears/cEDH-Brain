"""Install the quality-gate tools (crapper, dryer, mutator) into .tools/ at pinned versions.

Each tool is cloned from its repository at a fixed commit and gets its own virtual environment in
.tools/<tool>/.venv, with the two tree-sitter packages pinned to versions the tools work with. Running it again is
safe: a tool that is already in place is moved to the pinned commit and its packages are brought back to the pins.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[1]
PROBE_FILE = "src/cedh_brain/cli.py"


@dataclass(frozen=True)
class Tool:
    name: str
    url: str
    commit: str
    probe: tuple[str, ...]  # arguments that make the tool parse PROBE_FILE without running any test


# The newest commits of the three repositories when the pins were set (all dated November 2026),
# which is the code the project's gates were run with.
TOOLS = (
    Tool("crapper", "https://github.com/unclebob/crapper", "fdd0c01387e4211c74b23c2cdd11c06d90883838", ("--no-coverage",)),
    Tool("dryer", "https://github.com/unclebob/dryer", "ad371d460854b937039410d2c3889a4da94a753a", ("--threshold", "0.8")),
    Tool("mutator", "https://github.com/unclebob/mutator", "264dc965fa79b60942018143e7e323b517635a69", ("--scan",)),
)

# crapper and dryer import `download` from tree-sitter-language-pack and hand bytes to the parser.
# 1.5.0 and 1.6.0 do both; 0.5.0 and 2.0.0 and later have no `download`; 1.8.0 and 1.9.0 do not parse bytes.
PINS = ("tree-sitter==0.27.0", "tree-sitter-language-pack==1.5.0")

Run = Callable[..., int]  # run(command, quiet=False) -> exit code


class SetupFailed(Exception):
    """A step did not succeed; the message names the tool and the command."""


def run_command(command: list[str], quiet: bool = False) -> int:
    """Run from the checkout root; ``quiet`` drops the command's standard output and keeps its errors."""
    return subprocess.run(command, cwd=ROOT, stdout=subprocess.DEVNULL if quiet else None).returncode


def _step(run: Run, tool: Tool, command: list[str]) -> None:
    code = run(command)
    if code != 0:
        raise SetupFailed(f"{tool.name}: `{' '.join(command)}` exited {code}")


def checkout_commands(tool: Tool, folder: Path) -> list[list[str]]:
    """Clone when the folder holds no checkout, then fetch and move to the pinned commit."""
    commands = []
    if not (folder / ".git").exists():
        commands.append(["git", "clone", "--quiet", tool.url, str(folder)])
    commands.append(["git", "-C", str(folder), "fetch", "--quiet", "origin"])
    commands.append(["git", "-C", str(folder), "checkout", "--quiet", "--detach", tool.commit])
    return commands


def environment_commands(folder: Path, uv: str | None, python: str = sys.executable) -> list[list[str]]:
    """Create the tool's own environment when it has none, then install the tool and the pins into it."""
    venv = folder / ".venv"
    interpreter = str(venv / "bin" / "python")
    commands = []
    if uv:
        if not Path(interpreter).exists():
            commands.append([uv, "venv", "--quiet", "--python", python, str(venv)])
        commands.append([uv, "pip", "install", "--quiet", "--python", interpreter, "-e", str(folder), *PINS])
    else:
        if not Path(interpreter).exists():
            commands.append([python, "-m", "venv", str(venv)])
        commands.append([interpreter, "-m", "pip", "install", "--quiet", "-e", str(folder), *PINS])
    return commands


def probe_command(tool: Tool, folder: Path) -> list[str]:
    return [str(folder / tool.name), *tool.probe, PROBE_FILE]


def install(tool: Tool, tools_dir: Path, run: Run, uv: str | None) -> None:
    folder = tools_dir / tool.name
    for command in [*checkout_commands(tool, folder), *environment_commands(folder, uv)]:
        _step(run, tool, command)


def problem_with(tool: Tool, tools_dir: Path, run: Run) -> str | None:
    """Why the installed tool does not work, found by running it once on PROBE_FILE; None when it works."""
    folder = tools_dir / tool.name
    if not (folder / tool.name).is_file():
        return f"{tool.name}: not installed in {folder}"
    command = probe_command(tool, folder)
    code = run(command, quiet=True)
    return None if code == 0 else f"{tool.name}: `{' '.join(command)}` exited {code}"


EPILOG = """The gates, once the tools are installed (run from the checkout root):
  .tools/crapper/crapper --no-coverage --threshold 10 src/cedh_brain scripts
  .tools/dryer/dryer --threshold 0.8 src/cedh_brain scripts
  python scripts/mutate_progress.py --no-coverage --mutate-all FILE [FILE ...]

Needs git and network access to github.com and pypi.org. On first use the tools also download the Python grammar
for tree-sitter.
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--check", action="store_true", help="install nothing; only run each tool once and say whether it works")
    parser.add_argument("--tools", type=Path, default=ROOT / ".tools", metavar="DIR", help="where the tools live (default: .tools in this checkout)")
    return parser.parse_args(argv)


def _set_up(tool: Tool, args: argparse.Namespace, run: Run, uv: str | None) -> str | None:
    """Install (unless only checking) and run one tool once; the reason it does not work, or None."""
    if not args.check:
        try:
            install(tool, args.tools, run, uv)
        except SetupFailed as error:
            return str(error)
    return problem_with(tool, args.tools, run)


def main(argv: list[str] | None = None, run: Run = run_command, uv: str | None = None, out: Callable[[str], None] = print) -> int:
    args = parse_args(argv)
    uv = uv or shutil.which("uv")
    failed = []
    for tool in TOOLS:
        problem = _set_up(tool, args, run, uv)
        if problem:
            failed.append(tool.name)
            out(f"FAILED  {problem}")
        else:
            out(f"ok      {tool.name} at {tool.commit[:12]} in {args.tools / tool.name}")
    out(f"pins: {', '.join(PINS)}")
    if failed:
        out(f"not working: {', '.join(failed)}" + (" (run without --check to install them)" if args.check else ""))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
