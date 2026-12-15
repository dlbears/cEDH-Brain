"""The omp skill and the agent files: frontmatter, every script they name, every flag they name, full routing coverage."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".omp" / "skills" / "cedh-brain"
AGENTS = ROOT / ".omp" / "agents"
SCRIPTS = ROOT / "scripts"
ROUTING = SKILL / "references" / "routing.md"
SCRIPT_NAME = re.compile(r"scripts/([a-z_]+)\.py")
FLAG = re.compile(r"(?<![\w-])(--[a-z][a-z-]*)")


def frontmatter(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert match, f"{path} has no frontmatter"
    fields = {}
    key = None
    for line in match.group(1).splitlines():
        if re.match(r"^[a-z]+:", line):
            key, _, value = line.partition(":")
            fields[key] = value.strip()
        elif key:
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return fields


def script_names() -> list[str]:
    return sorted(path.stem for path in SCRIPTS.glob("*.py") if path.stem != "__init__")


def help_text(name: str) -> str:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / f"{name}.py"), "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, f"{name} --help failed: {result.stderr}"
    return result.stdout


def reference_files() -> list[Path]:
    return [SKILL / "SKILL.md", *sorted((SKILL / "references").glob("*.md"))]


def omp_files() -> list[Path]:
    return sorted((ROOT / ".omp").rglob("*.md"))


# A home folder on some machine (macOS, Linux or a Windows drive); "~/..." is not one.
MACHINE_PATH = re.compile(r"(?<![\w.~-])/(?:Users|home)/[^/\s`]+|\b[A-Za-z]:\\")
FOLDER_FINDER = "git rev-parse --show-toplevel"


@pytest.mark.parametrize(
    "text",
    ["in /Users/xem/Coding/REA-Project/cEDH.", "`/home/someone/cEDH-Brain`", "C:\\Users\\someone\\cEDH"],
)
def test_a_folder_on_one_machine_is_recognised(text):
    assert MACHINE_PATH.search(text)


@pytest.mark.parametrize("text", ["`~/.config/cedh-brain/secrets.env`", "scripts/serve.py", "the home page", "data/cards/"])
def test_a_portable_path_is_not_taken_for_a_machine_folder(text):
    assert not MACHINE_PATH.search(text)


def test_the_omp_folder_holds_the_skill_and_agent_files():
    names = {path.relative_to(ROOT / ".omp").as_posix() for path in omp_files()}
    assert {"skills/cedh-brain/SKILL.md", "skills/cedh-brain/references/routing.md", "agents/judge.md", "agents/builder.md"} <= names


@pytest.mark.parametrize("path", omp_files(), ids=lambda path: path.relative_to(ROOT).as_posix())
def test_no_omp_file_names_a_folder_on_one_machine(path):
    found = MACHINE_PATH.findall(path.read_text(encoding="utf-8"))
    assert found == [], f"{path} names a folder that exists on one machine only: {found}"


@pytest.mark.parametrize("path", [SKILL / "SKILL.md", ROUTING, AGENTS / "judge.md", AGENTS / "builder.md"], ids=lambda path: path.name)
def test_the_skill_and_the_agents_say_how_to_find_the_project_folder(path):
    assert FOLDER_FINDER in path.read_text(encoding="utf-8")


def test_the_skill_frontmatter_names_itself_and_says_when_to_use_it():
    fields = frontmatter(SKILL / "SKILL.md")
    assert fields["name"] == SKILL.name
    assert len(fields["description"].split()) >= 30
    for trigger in ("cEDH", "Commander", "rules", "comparing"):
        assert trigger in fields["description"]


@pytest.mark.parametrize("agent", ["judge", "builder"])
def test_each_agent_file_has_a_name_a_description_and_tools(agent):
    fields = frontmatter(AGENTS / f"{agent}.md")
    assert fields["name"] == agent
    assert len(fields["description"].split()) >= 20
    assert fields["tools"]


def test_the_judge_has_no_write_or_edit_tool():
    tools = {tool.strip() for tool in frontmatter(AGENTS / "judge.md")["tools"].split(",")}
    assert not tools & {"write", "edit", "ast_edit"}


def test_the_builder_has_no_write_or_edit_tool():
    tools = {tool.strip() for tool in frontmatter(AGENTS / "builder.md")["tools"].split(",")}
    assert not tools & {"write", "edit", "ast_edit"}


def test_every_script_a_reference_names_exists():
    named = {name for path in reference_files() for name in SCRIPT_NAME.findall(path.read_text(encoding="utf-8"))}
    assert named, "the skill names no script"
    missing = sorted(name for name in named if not (SCRIPTS / f"{name}.py").exists())
    assert missing == []


def test_routing_covers_every_script_in_the_scripts_folder():
    routed = set(SCRIPT_NAME.findall(ROUTING.read_text(encoding="utf-8")))
    assert set(script_names()) <= routed, f"unrouted: {sorted(set(script_names()) - routed)}"


@pytest.mark.parametrize("name", script_names())
def test_every_script_prints_help_and_exits_zero(name):
    assert "usage:" in help_text(name)


def _rows_naming_a_script():
    for path in reference_files():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith(("|", ".venv/bin/python scripts/")):
                names = SCRIPT_NAME.findall(line)
                if names:
                    yield path.name, line, names


SUBCOMMANDS = re.compile(r"\{([a-z_,]+)\}")


def _helps(names: list[str], line: str) -> dict[str, str]:
    """Each named script's --help, plus the help of every subcommand the row calls."""
    helps: dict[str, str] = {}
    for name in names:
        top = helps.setdefault(name, help_text(name))
        match = SUBCOMMANDS.search(top)
        known = set(match.group(1).split(",")) if match else set()
        for raw in line.split():
            word = raw.strip("`[];")
            if word in known and f"{name} {word}" not in helps:
                helps[f"{name} {word}"] = _sub_help(name, word)
    return helps


def _sub_help(name: str, subcommand: str) -> str:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / f"{name}.py"), subcommand, "--help"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    return result.stdout


def test_every_flag_in_a_routing_row_exists_in_a_script_it_names():
    failures = []
    for source, line, names in _rows_naming_a_script():
        helps = _helps(names, line)
        for flag in FLAG.findall(line):
            if not any(flag in text for text in helps.values()):
                failures.append((source, flag, names))
    assert failures == []


def test_the_routing_table_quotes_the_figures_it_promises():
    text = ROUTING.read_text(encoding="utf-8")
    assert "--since-days N" in text and "--all-time" in text and "--min-players" in text
    assert "--refresh-combos" in text
