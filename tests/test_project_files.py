"""The onboarding files: the README, the CI workflow and the dev dependencies say things that are true of this checkout."""
import re
import tomllib
from pathlib import Path

import pytest

from cedh_brain import config
from cedh_brain.fetch import USER_AGENT

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
WORKFLOW = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
LINK = re.compile(r"\]\(([^)#]+)\)")
SCRIPT = re.compile(r"scripts/([a-z_]+)\.py")
RECORDS = sorted([*(ROOT / "docs" / "superpowers" / "plans").glob("*.md"), *(ROOT / "docs" / "recon").glob("*.md")])
OUTDATED = re.compile(r"\bmaster\b|topdeck_check|/Users/xem|no remote")


def test_every_script_the_readme_names_exists():
    named = set(SCRIPT.findall(README))
    assert {"deck_report", "serve", "topdeck_fetch", "setup_tools"} <= named
    assert sorted(name for name in named if not (ROOT / "scripts" / f"{name}.py").is_file()) == []


def test_every_file_the_readme_links_to_exists():
    local = [target for target in LINK.findall(README) if not target.startswith("http")]
    assert local, "the README links to no file"
    assert [target for target in local if not (ROOT / target).exists()] == []


def test_the_readme_names_the_key_the_data_folder_and_the_sample_as_the_code_does():
    assert config.TOPDECK_KEY in README and config.TOPDECK_KEY_SOURCE in README
    assert "~/.config/cedh-brain/secrets.env" in README and "CEDH_BRAIN_DATA" in README
    assert config.SAMPLE_SNAPSHOT in README and (ROOT / config.SAMPLE_SNAPSHOT).is_file()
    assert "topdeck/snapshot.jsonl.gz" in README and "rules/comprehensive-rules.txt" in README


def test_the_missing_snapshot_message_points_at_readme_sections_that_exist():
    sections = re.findall(r'README\.md, "([^"]+)"', config.NO_SNAPSHOT)
    assert sections == ["Trying the tool without a key"]
    usage = (ROOT / "docs" / "usage.md").read_text(encoding="utf-8")
    for section in sections + re.findall(r'`README\.md`, "([^"]+)"', usage):
        assert f"### {section}\n" in README or f"## {section}\n" in README, section


def test_the_readme_states_the_discretion_policy():
    section = README.split("## Discretion policy")[1].split("\n## ")[0]
    assert "Never call cedh.io" in section
    assert " ".join(section.split()).count(USER_AGENT) == 1
    for source in ("TopDeck.gg", "Scryfall", "Commander Spellbook", "127.0.0.1"):
        assert source in section


def test_the_dev_extra_installs_what_the_suite_and_the_lint_need():
    dev = PROJECT["project"]["optional-dependencies"]["dev"]
    names = {re.split(r"[<>=!~ ]", requirement)[0] for requirement in dev}
    assert {"pytest", "playwright", "ruff"} <= names
    names = {re.split(r"[<>=!~ ]", requirement)[0] for requirement in PROJECT["project"]["dependencies"]}
    assert names == {"duckdb"}


def test_the_lock_file_is_tracked_not_ignored():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
    assert "uv.lock" not in ignored
    assert (ROOT / "uv.lock").is_file()
    for kept_out in ("data/", ".tools/", ".venv/"):
        assert kept_out in ignored


def test_the_workflow_installs_from_the_lock_file_and_runs_lint_and_the_whole_suite():
    assert "uv sync --extra dev --locked" in WORKFLOW
    assert "playwright install --with-deps chromium" in WORKFLOW
    assert "ruff check ." in WORKFLOW
    assert re.search(r"run: uv run --no-sync pytest\s*$", WORKFLOW, re.MULTILINE), "the suite must run whole, with no deselection"
    assert "pull_request" in WORKFLOW


def test_the_readme_gives_the_same_install_commands_as_the_browser_hint():
    from tests.browser_fixtures import INSTALL_HINT

    for command in ("uv sync --extra dev", "uv run python -m playwright install chromium"):
        assert command in README and command in INSTALL_HINT


@pytest.mark.parametrize("path", RECORDS, ids=lambda path: path.name)
def test_a_build_record_with_an_outdated_statement_carries_the_status_note(path):
    text = path.read_text(encoding="utf-8")
    if OUTDATED.search(text.replace("called `master` here", "").replace("`/Users/xem/` are", "").replace("`scripts/topdeck_check.py` was replaced", "")):
        assert "Status note (2026-12-13)" in text.split("\n\n", 2)[1]


def test_the_living_documents_no_longer_make_the_outdated_statements():
    for name in ("README.md", "docs/usage.md", "docs/design-system.md"):
        assert not OUTDATED.search((ROOT / name).read_text(encoding="utf-8")), name
    spec = (ROOT / "docs" / "superpowers" / "specs" / "2026-12-09-cedh-brain-design.md").read_text(encoding="utf-8")
    assert "/Users/xem" not in spec and "topdeck_check" not in spec
    for line in spec.splitlines():
        if "no remote" in line:
            assert "Updated 2026-12-13" in line or "updated 2026-12-13" in line
