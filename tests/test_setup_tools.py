"""The quality-tool installer: pinned commits and packages, the commands it runs, and what it reports. Runs nothing real."""
import re
from pathlib import Path

import pytest

from scripts import setup_tools as st

ROOT = Path(__file__).resolve().parents[1]
SETUP_NOTE = ROOT / "docs" / "recon" / "2026-12-11-mutator-tool-setup.md"


class Recorder:
    """Stands in for the command runner: records every command and fails the ones whose text matches."""

    def __init__(self, failing: str | None = None):
        self.commands: list[list[str]] = []
        self.quiet: list[bool] = []
        self.failing = failing

    def __call__(self, command, quiet=False):
        self.commands.append(command)
        self.quiet.append(quiet)
        return 7 if self.failing and self.failing in " ".join(command) else 0


def installed(tools_dir: Path, name: str) -> Path:
    folder = tools_dir / name
    (folder / ".git").mkdir(parents=True)
    (folder / name).write_text("#!/bin/sh\n")
    return folder


def test_the_three_tools_are_pinned_to_whole_commits_of_their_repositories():
    assert [tool.name for tool in st.TOOLS] == ["crapper", "dryer", "mutator"]
    for tool in st.TOOLS:
        assert tool.url == f"https://github.com/unclebob/{tool.name}"
        assert re.fullmatch(r"[0-9a-f]{40}", tool.commit)


def test_the_tree_sitter_packages_are_pinned_exactly():
    assert st.PINS == ("tree-sitter==0.27.0", "tree-sitter-language-pack==1.5.0")


def test_the_setup_note_names_the_same_pins_and_the_script():
    text = SETUP_NOTE.read_text(encoding="utf-8")
    for pin in st.PINS:
        assert pin in text
    assert "scripts/setup_tools.py" in text
    assert "tree-sitter-language-pack==0.5.0'" not in text


def test_a_missing_checkout_is_cloned_then_moved_to_the_pinned_commit(tmp_path):
    tool = st.TOOLS[0]
    folder = tmp_path / tool.name
    assert st.checkout_commands(tool, folder) == [
        ["git", "clone", "--quiet", tool.url, str(folder)],
        ["git", "-C", str(folder), "fetch", "--quiet", "origin"],
        ["git", "-C", str(folder), "checkout", "--quiet", "--detach", tool.commit],
    ]


def test_an_existing_checkout_is_not_cloned_again(tmp_path):
    tool = st.TOOLS[0]
    folder = installed(tmp_path, tool.name)
    commands = st.checkout_commands(tool, folder)
    assert [command[:4] for command in commands] == [["git", "-C", str(folder), "fetch"], ["git", "-C", str(folder), "checkout"]]
    assert commands[-1][-1] == tool.commit


def test_uv_creates_the_environment_and_installs_the_tool_with_the_pins(tmp_path):
    folder = tmp_path / "crapper"
    interpreter = str(folder / ".venv" / "bin" / "python")
    assert st.environment_commands(folder, "/bin/uv", python="/usr/bin/python3") == [
        ["/bin/uv", "venv", "--quiet", "--python", "/usr/bin/python3", str(folder / ".venv")],
        ["/bin/uv", "pip", "install", "--quiet", "--python", interpreter, "-e", str(folder), *st.PINS],
    ]


def test_without_uv_the_standard_venv_and_pip_are_used(tmp_path):
    folder = tmp_path / "crapper"
    interpreter = str(folder / ".venv" / "bin" / "python")
    assert st.environment_commands(folder, None, python="/usr/bin/python3") == [
        ["/usr/bin/python3", "-m", "venv", str(folder / ".venv")],
        [interpreter, "-m", "pip", "install", "--quiet", "-e", str(folder), *st.PINS],
    ]


@pytest.mark.parametrize("uv", ["/bin/uv", None])
def test_an_existing_environment_is_kept_and_only_brought_back_to_the_pins(tmp_path, uv):
    folder = tmp_path / "crapper"
    (folder / ".venv" / "bin").mkdir(parents=True)
    (folder / ".venv" / "bin" / "python").write_text("")
    commands = st.environment_commands(folder, uv)
    assert len(commands) == 1 and "install" in commands[0] and commands[0][-2:] == list(st.PINS)


def test_each_tool_is_run_once_on_a_source_file_without_running_any_test(tmp_path):
    by_name = {tool.name: st.probe_command(tool, tmp_path / tool.name) for tool in st.TOOLS}
    assert by_name["crapper"] == [str(tmp_path / "crapper" / "crapper"), "--no-coverage", st.PROBE_FILE]
    assert by_name["dryer"] == [str(tmp_path / "dryer" / "dryer"), "--threshold", "0.8", st.PROBE_FILE]
    assert by_name["mutator"] == [str(tmp_path / "mutator" / "mutator"), "--scan", st.PROBE_FILE]
    assert (ROOT / st.PROBE_FILE).is_file()


def test_main_installs_and_runs_every_tool_and_exits_zero(tmp_path):
    for tool in st.TOOLS:
        installed(tmp_path, tool.name)
    run = Recorder()
    out: list[str] = []
    assert st.main(["--tools", str(tmp_path)], run=run, uv="/bin/uv", out=out.append) == 0
    for tool in st.TOOLS:
        assert f"ok      {tool.name} at {tool.commit[:12]} in {tmp_path / tool.name}" in out
        assert ["git", "-C", str(tmp_path / tool.name), "checkout", "--quiet", "--detach", tool.commit] in run.commands
    assert out[-1] == "pins: tree-sitter==0.27.0, tree-sitter-language-pack==1.5.0"
    probes = [command for command, quiet in zip(run.commands, run.quiet) if quiet]
    assert probes == [st.probe_command(tool, tmp_path / tool.name) for tool in st.TOOLS]


def test_a_failed_step_is_reported_and_the_other_tools_are_still_set_up(tmp_path):
    for tool in st.TOOLS:
        installed(tmp_path, tool.name)
    run = Recorder(failing=f"{tmp_path / 'dryer'} checkout")
    out: list[str] = []
    assert st.main(["--tools", str(tmp_path)], run=run, uv="/bin/uv", out=out.append) == 1
    assert any(line.startswith("FAILED  dryer: `git -C") and line.endswith("exited 7") for line in out)
    assert any(line.startswith("ok      crapper") for line in out) and any(line.startswith("ok      mutator") for line in out)
    assert out[-1] == "not working: dryer"
    assert not any("pip" in command and str(tmp_path / "dryer") in command for command in run.commands)


def test_a_tool_that_does_not_run_after_installing_is_a_failure(tmp_path):
    for tool in st.TOOLS:
        installed(tmp_path, tool.name)
    run = Recorder(failing="--scan")
    out: list[str] = []
    assert st.main(["--tools", str(tmp_path)], run=run, uv="/bin/uv", out=out.append) == 1
    assert any(line.startswith("FAILED  mutator: `") and "--scan" in line and line.endswith("exited 7") for line in out)
    assert out[-1] == "not working: mutator"


def test_check_installs_nothing_and_says_which_tools_are_missing(tmp_path):
    installed(tmp_path, "crapper")
    run = Recorder()
    out: list[str] = []
    assert st.main(["--check", "--tools", str(tmp_path)], run=run, uv="/bin/uv", out=out.append) == 1
    assert run.commands == [st.probe_command(st.TOOLS[0], tmp_path / "crapper")]
    assert f"FAILED  dryer: not installed in {tmp_path / 'dryer'}" in out
    assert f"FAILED  mutator: not installed in {tmp_path / 'mutator'}" in out
    assert out[-1] == "not working: dryer, mutator (run without --check to install them)"


def test_the_default_tools_folder_is_in_this_checkout():
    assert st.parse_args([]).tools == Path(st.__file__).resolve().parents[1] / ".tools"
    assert not st.parse_args([]).check


def test_a_command_shows_its_output_unless_asked_to_be_quiet(capfd):
    assert st.run_command(["sh", "-c", "echo shown; exit 3"]) == 3
    assert capfd.readouterr().out == "shown\n"
    assert st.run_command(["sh", "-c", "echo hidden; echo problem >&2"], quiet=True) == 0
    shown = capfd.readouterr()
    assert shown.out == "" and shown.err == "problem\n"


def test_a_command_runs_in_the_checkout_root(capfd):
    assert st.run_command(["pwd"]) == 0
    assert Path(capfd.readouterr().out.strip()) == Path(st.__file__).resolve().parents[1]


def test_uv_is_looked_up_on_the_path_when_none_is_given(tmp_path, monkeypatch):
    monkeypatch.setattr(st.shutil, "which", lambda name: f"/found/{name}")
    run = Recorder()
    st.main(["--tools", str(tmp_path)], run=run, out=lambda line: None)
    assert ["/found/uv", "venv"] in [command[:2] for command in run.commands]
    given = Recorder()
    st.main(["--tools", str(tmp_path / "other")], run=given, uv="/given/uv", out=lambda line: None)
    assert ["/given/uv", "venv"] in [command[:2] for command in given.commands]
    assert all(command[0] != "/found/uv" for command in given.commands)
