"""The VS Code terminal plays a command out like a shell: idle prompt, typed
command, Enter, streamed output, fresh prompt — and `uv run` runs a file."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import languages
import sync_video_gen as svg


def test_command_is_typed_then_output_streams_then_prompt_returns():
    frame_at, done = svg._terminal_timeline(["$ "], svg._Cmd("uv run main.py"), "a\nb\nc\n", 6.0)
    lines, cursor = frame_at(0.0)
    assert lines == ["$ "] and cursor  # cursor waits at the empty prompt
    typing = frame_at(svg.TERM_PROMPT_WAIT + 0.2)[0][-1]
    assert typing.startswith("$ uv") and typing != "$ uv run main.py"
    mid = frame_at(done - 0.01)[0]
    assert mid[0] == "$ uv run main.py" and mid[-1] in ("a", "b")
    end, _ = frame_at(done + 0.5)
    assert end == ["$ uv run main.py", "a", "b", "c", "$ "]


def test_server_keeps_the_terminal_and_ctrl_c_is_not_typed():
    frame_at, done = svg._terminal_timeline(["$ "], svg._Cmd("python manage.py runserver"),
                                            "Quit the server with CONTROL-C.\n", 5.0,
                                            prompt_after=False)
    assert frame_at(done + 1.0)[0][-1] == "Quit the server with CONTROL-C."
    frame_at, done = svg._terminal_timeline(["Quit the server with CONTROL-C."],
                                            svg._Cmd("^C"), "", 4.0)
    assert frame_at(0.2)[0][-1] == "^C"  # lands at once, no prompt in front
    assert frame_at(done + 0.5)[0][-2:] == ["^C", "$ "]


def test_history_types_the_next_command_on_the_idle_prompt():
    lines: list[str] = []
    svg._append_command(lines, svg._Cmd("uv init"), "Initialized project `demo`\n")
    assert lines == ["$ uv init", "Initialized project `demo`", "$ "]
    svg._append_command(lines, svg._Cmd("python manage.py runserver"), "up\n", prompt_after=False)
    assert lines[-2:] == ["$ python manage.py runserver", "up"]
    svg._append_command(lines, svg._Cmd("^C"), "")
    assert lines[-2:] == ["^C", "$ "]


def test_uv_run_runs_a_lone_file_but_a_uv_stack_runs_real_uv():
    files = {"main.py": "print(1)"}
    plan, _ = languages.resolve_command("uv run main.py", files)
    assert plan is not None and plan.language.name == "python" and plan.target == "main.py"
    plan, _ = languages.resolve_command("uv run main.py", files, extra_bins=frozenset({"uv"}),
                                        bins_language="python")
    assert plan is not None and plan.args == ("run", "main.py")


def test_a_file_a_command_made_is_in_the_explorer_not_a_tab():
    files = {"main.py": "print(1)\n", "README.md": "# demo\n"}
    with_tabs = svg.frame_from_state("t", files, "main.py", ["$ "], ide="vscode", tabs=["main.py"])
    all_tabs = svg.frame_from_state("t", files, "main.py", ["$ "], ide="vscode")
    assert (with_tabs != all_tabs).any()  # README.md has no tab of its own
    nothing_open = svg.frame_from_state("t", files, "main.py", ["$ "], ide="vscode", tabs=[])
    assert (nothing_open != with_tabs).any()


def test_rerunning_a_command_clears_the_previous_run():
    import sync_video_gen as s

    term = ["$ python a.py", "old output", "$ "]
    s._append_command(term, "python a.py", "new output")
    assert term == ["$ python a.py", "new output", "$ "]


def test_a_different_command_keeps_the_scrollback():
    import sync_video_gen as s

    term = ["$ pip install x", "ok", "$ "]
    s._append_command(term, "python a.py", "new output")
    assert term[:2] == ["$ pip install x", "ok"]
