"""Tests for the mutation-run progress wrapper. Never runs the real mutator."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import mutate_progress as mp  # noqa: E402


def test_bar_at_zero_mid_and_full():
    assert mp.render(0, 40, 0, 0, 0) == "[----------]   0% of 40 selected sites  0/40  killed 0, survived 0  elapsed 0s"
    assert mp.render(17, 40, 16, 1, 92) == "[####------]  42% of 40 selected sites  17/40  killed 16, survived 1  elapsed 1m32s"
    assert mp.render(40, 40, 40, 0, 125) == "[##########] 100% of 40 selected sites  40/40  killed 40, survived 0  elapsed 2m5s"


def test_bar_without_a_total():
    line = mp.render(17, None, 3, 1, 5, reason="scan produced no site count")
    assert "17/?" in line and "scan produced no site count" in line and "%" not in line


def test_exit_code_passes_through():
    def spawn(cmd, on_stdout, on_stderr):
        on_stdout("KILLED     src/a.py:7 == -> !=")
        on_stdout("SURVIVED   src/a.py:9 == -> !=")
        return 3

    out: list[str] = []
    code = mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (2, None)},
    )
    assert code == 3


def test_survivors_are_listed_with_lines_and_repeated_at_the_end():
    def spawn(cmd, on_stdout, on_stderr):
        on_stdout("KILLED     src/a.py:7 == -> !=")
        on_stdout("SURVIVED   src/a.py:9 == -> !=")
        on_stdout("SURVIVED   src/a.py:12 + -> -")
        return 3

    out: list[str] = []
    mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (3, None)},
    )
    text = "\n".join(out)
    assert "SURVIVED src/a.py:9 == -> !=" in text
    assert "SURVIVED src/a.py:12 + -> -" in text
    # the final summary repeats the survivors
    assert text.count("SURVIVED src/a.py:9") == 2


def test_non_terminal_output_is_throttled_to_one_line_per_ten_seconds():
    lines = [f"KILLED     src/a.py:{n} x -> y" for n in range(1, 11)]

    def spawn(cmd, on_stdout, on_stderr):
        for line in lines:
            on_stdout(line)

    now = [0.0]

    def clock():
        now[0] += 0.1  # lines arrive well inside any 10s window
        return now[0]

    out: list[str] = []
    mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (10, None)},
        clock=clock,
    )
    progress = [line for line in out if line.startswith("[")]
    assert len(progress) == 1  # only the final line, no periodic refreshes


def test_terminal_output_refreshes_often():
    def spawn(cmd, on_stdout, on_stderr):
        for n in range(1, 6):
            on_stderr(f"src/a.py:{n} x -> y")
        return 0

    out: list[str] = []
    mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=True,
        spawn=spawn,
        scan_results={"src/a.py": (5, None)},
    )
    assert out[-1].startswith("[#####") and "5/5" in out[-1]


def test_counts_started_mutants_from_stderr_and_statuses_from_stdout():
    def spawn(cmd, on_stdout, on_stderr):
        on_stderr("+ (src) pytest -q")  # baseline, not a mutant
        on_stderr("src/a.py:1 x -> y")
        on_stderr("src/a.py:2 x -> y")
        on_stdout("KILLED     src/a.py:1 x -> y")
        return 0

    out: list[str] = []
    mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (4, None)},
    )
    final = [line for line in out if line.startswith("[")][-1]
    assert "2/4" in final and "killed 1" in final


def test_missing_total_is_reported_and_still_counts():
    def spawn(cmd, on_stdout, on_stderr):
        on_stdout("KILLED     src/a.py:7 x -> y")
        return 0

    out: list[str] = []
    code = mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (None, "scan produced no site count")},
    )
    final = [line for line in out if line.startswith("[")][-1]
    assert "1/?" in final and "scan produced no site count" in final
    assert code == 0


def test_skipped_source_bytes_moved_counts_as_survived():
    def spawn(cmd, on_stdout, on_stderr):
        on_stderr("src/a.py:1 x -> y")
        on_stderr("Skipped src/a.py:1 x -> y; source bytes moved")
        return 0

    out: list[str] = []
    mp.run_files(
        ["src/a.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (1, None)},
    )
    final = [line for line in out if line.startswith("[")][-1]
    assert "survived 1" in final


def test_several_files_show_per_file_and_overall_bars():
    def spawn(cmd, on_stdout, on_stderr):
        on_stdout(f"KILLED     {cmd[-1]}:1 x -> y")
        return 0

    out: list[str] = []
    code = mp.run_files(
        ["src/a.py", "src/b.py"],
        [],
        "mutator",
        out=out.append,
        terminal=False,
        spawn=spawn,
        scan_results={"src/a.py": (1, None), "src/b.py": (3, None)},
    )
    text = "\n".join(out)
    assert "src/a.py" in text and "src/b.py" in text
    assert "overall" in text and "2/4" in text
    assert code == 0


def test_scan_output_is_parsed_from_the_real_format():
    assert mp.scan_total_from_text("Scan: 40 mutation sites in src/a.py\n") == 40
    assert mp.scan_total_from_text("No source files to mutate.\n") is None


def test_exit_code_one_passes_through():
    def spawn(cmd, on_stdout, on_stderr):
        return 1

    code = mp.run_files(
        ["src/a.py"], [], "mutator", out=lambda line: None,
        terminal=False, spawn=spawn, scan_results={"src/a.py": (0, None)},
    )
    assert code == 1


def test_exit_code_first_unexpected_wins_when_no_two_or_three():
    def spawn(cmd, on_stdout, on_stderr):
        return 1 if cmd[-1] == "src/c.py" else 0

    code = mp.run_files(
        ["src/a.py", "src/b.py", "src/c.py"], [], "mutator", out=lambda line: None,
        terminal=False, spawn=spawn,
        scan_results={"src/a.py": (0, None), "src/b.py": (0, None), "src/c.py": (0, None)},
    )
    assert code == 1


def test_exit_code_three_wins_over_unexpected():
    def spawn(cmd, on_stdout, on_stderr):
        return 3 if cmd[-1] == "src/a.py" else 0

    code = mp.run_files(
        ["src/a.py", "src/b.py"], [], "mutator", out=lambda line: None,
        terminal=False, spawn=spawn,
        scan_results={"src/a.py": (0, None), "src/b.py": (0, None)},
    )
    assert code == 3


def test_exit_code_two_wins_over_three():
    def spawn(cmd, on_stdout, on_stderr):
        return 2 if cmd[-1] == "src/a.py" else 3

    code = mp.run_files(
        ["src/a.py", "src/b.py"], [], "mutator", out=lambda line: None,
        terminal=False, spawn=spawn,
        scan_results={"src/a.py": (0, None), "src/b.py": (0, None)},
    )
    assert code == 2


def test_exit_code_all_zero_is_zero():
    def spawn(cmd, on_stdout, on_stderr):
        return 0

    code = mp.run_files(
        ["src/a.py", "src/b.py"], [], "mutator", out=lambda line: None,
        terminal=False, spawn=spawn,
        scan_results={"src/a.py": (0, None), "src/b.py": (0, None)},
    )
    assert code == 0


def test_exit_code_no_files_is_two():
    code = mp.run_files(
        [], [], "mutator", out=lambda line: None, terminal=False, spawn=None,
        scan_results={},
    )
    assert code == 2


def test_bar_labels_the_percentage_as_selected_sites():
    assert "42% of 40 selected sites" in mp.render(17, 40, 16, 1, 0)
    assert "selected sites" not in mp.render(0, None, 0, 0, 0)


def test_flags_with_values_stay_one_passthrough_item():
    """--test-command's value must reach the mutator as one item, with the file still the file."""
    argv = [
        "--mutator", "MUT", "--no-coverage", "--mutate-all",
        "--test-command", "pytest -x tests/test_a.py", "src/x.py",
    ]
    mutator, files, passthrough = mp.split_argv(argv)
    assert mutator == "MUT"
    assert files == ["src/x.py"]
    assert passthrough == ["--no-coverage", "--mutate-all", "--test-command", "pytest -x tests/test_a.py"]


def test_a_value_flag_at_the_end_and_files_after_flags():
    mutator, files, passthrough = mp.split_argv(["src/a.py", "--timeout-factor", "12", "--verbose"])
    assert mutator == mp.DEFAULT_MUTATOR
    assert files == ["src/a.py"]
    assert passthrough == ["--timeout-factor", "12", "--verbose"]

def test_default_mutator_chooses_the_nearest_tool_that_probes_ok(tmp_path):
    main = tmp_path / "main"
    tool = main / ".tools" / "mutator" / "mutator"
    tool.parent.mkdir(parents=True)
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    worktree = main / ".worktrees" / "w"
    worktree.mkdir(parents=True)
    assert mp.default_mutator(worktree, probe=lambda path: True, root_resolver=lambda p: main) == str(tool)


def test_default_mutator_skips_a_tool_whose_probe_fails(tmp_path):
    main = tmp_path / "main"
    broken = main / ".worktrees" / "w" / ".tools" / "mutator" / "mutator"
    broken.parent.mkdir(parents=True)
    broken.write_text("#!/bin/sh\n")
    broken.chmod(0o755)
    fixed = main / ".tools" / "mutator" / "mutator"
    fixed.parent.mkdir(parents=True)
    fixed.write_text("#!/bin/sh\n")
    fixed.chmod(0o755)
    picked = []

    def probe(path):
        picked.append(path)
        return path == str(fixed)

    assert mp.default_mutator(main / ".worktrees" / "w", probe=probe, root_resolver=lambda p: main) == str(fixed)
    assert picked[0] == str(broken)


def test_default_mutator_returns_none_when_no_tool_probes_ok(tmp_path):
    assert mp.default_mutator(tmp_path, probe=lambda path: False) is None


def _checkout_with_a_tool(root):
    """A checkout (its `.git` is a directory) that holds a runnable `.tools/mutator/mutator`; returns the tool."""
    (root / ".git").mkdir(parents=True)
    tool = root / ".tools" / "mutator" / "mutator"
    tool.parent.mkdir(parents=True)
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    return tool


def test_main_exits_two_with_a_message_when_no_tool_probes_ok(tmp_path):
    _checkout_with_a_tool(tmp_path)
    out: list[str] = []
    spawned: list[list[str]] = []
    code = mp.main(
        ["src/a.py"],
        probe=lambda path: False,
        spawn=lambda cmd, on_stdout, on_stderr: spawned.append(cmd) or 0,
        out=out.append,
        start=tmp_path,
    )
    assert code == 2
    assert spawned == []
    assert any("docs/recon/2026-12-11-mutator-tool-setup.md" in line for line in out)


def test_main_exits_two_with_a_message_in_a_checkout_without_the_tool(tmp_path):
    (tmp_path / ".git").mkdir()
    probes: list[str] = []
    out: list[str] = []
    code = mp.main(["src/a.py"], probe=lambda path: probes.append(path) or True, out=out.append, start=tmp_path)
    assert code == 2
    assert probes == []
    assert any("docs/recon/2026-12-11-mutator-tool-setup.md" in line for line in out)


def test_main_runs_after_a_probe_passes(tmp_path):
    tool = _checkout_with_a_tool(tmp_path)
    probes: list[str] = []
    spawned: list[list[str]] = []

    def probe(path):
        probes.append(path)
        return True

    def spawn(cmd, on_stdout, on_stderr):
        spawned.append(cmd)
        return 0

    code = mp.main(["src/a.py"], probe=probe, spawn=spawn, out=lambda line: None, start=tmp_path)
    assert code == 0
    assert probes == [str(tool)]
    assert spawned and all(cmd[0] == str(tool) for cmd in spawned)
    assert any("src/a.py" in cmd for cmd in spawned)


def test_main_searches_this_checkout_when_no_start_is_given(monkeypatch):
    starts: list[Path] = []

    def default_mutator(start, probe=None):
        starts.append(start)
        return None

    monkeypatch.setattr(mp, "default_mutator", default_mutator)
    assert mp.main(["src/a.py"], out=lambda line: None) == 2
    assert starts == [Path(mp.__file__).resolve().parents[1]]


def test_default_mutator_reaches_the_main_root_through_a_worktree(tmp_path):
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    worktree = main / ".worktrees" / "w"
    (worktree / ".git").parent.mkdir(parents=True)
    (worktree / ".git").write_text("gitdir: elsewhere\n")
    broken = worktree / ".tools" / "mutator" / "mutator"
    broken.parent.mkdir(parents=True)
    broken.write_text("#!/bin/sh\n")
    broken.chmod(0o755)
    fixed = main / ".tools" / "mutator" / "mutator"
    fixed.parent.mkdir(parents=True)
    fixed.write_text("#!/bin/sh\n")
    fixed.chmod(0o755)
    picked = []

    def probe(path):
        picked.append(path)
        return path == str(fixed)

    assert mp.default_mutator(worktree, probe=probe) == str(fixed)
    assert picked[0] == str(broken)


def test_default_mutator_picks_the_main_roots_working_copy(tmp_path):
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    tool = main / ".tools" / "mutator" / "mutator"
    tool.parent.mkdir(parents=True)
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    assert mp.default_mutator(main, probe=lambda path: True) == str(tool)


def test_default_mutator_returns_none_when_no_copy_passes(tmp_path):
    start = tmp_path / "somewhere"
    start.mkdir(parents=True)
    assert mp.default_mutator(start, probe=lambda path: False) is None


def test_default_mutator_never_picks_a_stray_tool_above_the_main_root(tmp_path):
    stray = tmp_path / ".tools" / "mutator" / "mutator"
    stray.parent.mkdir(parents=True)
    stray.write_text("#!/bin/sh\n")
    stray.chmod(0o755)
    main = tmp_path / "main"
    (main / ".git").mkdir(parents=True)
    assert mp.default_mutator(main, probe=lambda path: True) is None


def test_main_root_falls_back_to_the_start_directory(tmp_path):
    start = tmp_path / "somewhere"
    start.mkdir(parents=True)
    assert mp.main_root(start) == start
