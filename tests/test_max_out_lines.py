"""Tests for dynamic max_out_lines support across script models and rendering."""

import script_model as sm
import sync_video_gen as s


def test_step_and_script_model_accept_max_out_lines():
    step = sm.Step(action="run", cmd="python main.py", max_out_lines=25)
    assert step.max_out_lines == 25

    script = sm.Script(title="Test", max_out_lines=20, steps=[step])
    assert script.max_out_lines == 20
    assert script.steps[0].max_out_lines == 25


def test_wrap_terminal_lines_default_fifteen():
    lines = [f"line {i}" for i in range(14)]
    wrapped = s.wrap_terminal_lines(lines, max_rows=15)
    assert len(wrapped) == 14
    assert not any("more line(s)" in text for text, _ in wrapped)

    lines_16 = [f"line {i}" for i in range(16)]
    wrapped_16 = s.wrap_terminal_lines(lines_16, max_rows=15)
    assert len(wrapped_16) == 15
    assert "more line(s)" in wrapped_16[0][0]


def test_wrap_terminal_lines_zero_disables_truncation():
    lines = [f"line {i}" for i in range(50)]
    wrapped = s.wrap_terminal_lines(lines, max_rows=0)
    assert len(wrapped) == 50
    assert not any("more line(s)" in text for text, _ in wrapped)


def test_notebook_view_attaches_max_out_lines():
    cells = s._notebook_view([], "print('hello')", output="hello", max_out_lines=25)
    assert len(cells) == 1
    assert cells[0].get("max_out_lines") == 25
