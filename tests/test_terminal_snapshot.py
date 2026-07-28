"""File + terminal state must be snapshotted when clips are created.

make_frame callbacks run during concat, after the main loop has mutated the
live files dict / terminal_lines list. Without snapshots, run clips show
future code dimmed in the editor and type clips show future terminal output.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from moviepy import AudioClip

import sync_video_gen as svg


def _silent_audio(duration: float = 2.0):
    return AudioClip(lambda t: [0, 0], duration=duration, fps=44100)


def test_type_clip_ignores_later_terminal_mutations():
    files = {"demo.py": ""}
    terminal_lines: list[str] = []
    clip = svg.make_type_clip(
        "Test", files, "demo.py", terminal_lines, 'print("hi")\n', _silent_audio(),
    )
    terminal_lines.append("$ python demo.py")
    terminal_lines.append("hi")
    terminal_lines.append("future output")

    frame = clip.get_frame(0.5)
    empty = svg.frame_from_state("Test", {"demo.py": 'print("'[:5]}, "demo.py", [])
    with_future = svg.frame_from_state(
        "Test", {"demo.py": 'print("'[:5]}, "demo.py", ["$ python demo.py", "hi", "future output"],
    )
    assert (frame != empty).sum() < (frame != with_future).sum(), (
        "type clip frame should match empty terminal, not future output"
    )


def test_run_clip_ignores_later_file_mutations():
    """Run after print(person) must not show later typed lines dimmed."""
    early_src = 'person = {"name": "Ada", "age": 36}\nprint(person)\n'
    late_src = early_src + 'print(person["name"])\nprint(person.get("email", "N/A"))\n'
    files = {"dict_demo.py": early_src}
    clip = svg.make_run_clip(
        "Test", files, "dict_demo.py", [], "python dict_demo.py",
        "{'name': 'Ada', 'age': 36}", _silent_audio(3.0), focus=(1, 2),
    )
    # Later type steps append more code before concat renders frames.
    files["dict_demo.py"] = late_src

    frame = clip.get_frame(1.5)
    expected = svg.frame_from_state(
        "Test", {"dict_demo.py": early_src}, "dict_demo.py",
        ["$ python dict_demo.py", "{'name': 'Ada', 'age': 36}"], focus=(1, 2),
    )
    leaked = svg.frame_from_state(
        "Test", {"dict_demo.py": late_src}, "dict_demo.py",
        ["$ python dict_demo.py", "{'name': 'Ada', 'age': 36}"], focus=(1, 2),
    )
    assert (frame != expected).sum() < (frame != leaked).sum(), (
        "run clip must show only code present at run time, not later typed lines"
    )


def test_run_clip_shows_single_line_output_before_end():
    files = {"demo.py": 'print("hi")\n'}
    clip = svg.make_run_clip(
        "Test", files, "demo.py", [], "python demo.py", "hi", _silent_audio(2.0),
    )
    mid = clip.get_frame(1.2)  # past type_end (40%), before reveal_end (85%)
    with_out = svg.frame_from_state(
        "Test", files, "demo.py", ["$ python demo.py", "hi"],
    )
    without = svg.frame_from_state(
        "Test", files, "demo.py", ["$ python demo.py"],
    )
    assert (mid != without).sum() > (mid != with_out).sum(), (
        "single-line output must appear well before the clip ends"
    )


def test_run_clip_reveals_all_output_lines_together():
    """A real interpreter flushes all of a program's output at once, so every
    output line must appear together as soon as the command finishes typing —
    not trickle in one line at a time."""
    files = {"demo.py": 'print("a")\nprint("b")\n'}
    terminal_before = ["$ python demo.py"]
    output = "a\nb"
    clip = svg.make_run_clip(
        "Test", files, "demo.py", terminal_before, "python demo.py", output, _silent_audio(3.0),
    )
    terminal_before.append("a")
    terminal_before.append("b")
    terminal_before.append("leaked")

    early = clip.get_frame(0.5)          # mid command typing — no output yet
    just_after_typing = clip.get_frame(1.3)  # just past type_end (40% of 3s)
    late = clip.get_frame(2.9)           # hold phase — full output

    full_out = svg.frame_from_state(
        "Test", files, "demo.py", ["$ python demo.py", "$ python demo.py", "a", "b"],
    )
    assert (early != full_out).sum() > 0, "output should not appear while command is still typing"
    assert (just_after_typing == full_out).sum() > early.shape[0] * early.shape[1] * 0.9, (
        "all output lines should appear together right after typing ends, not progressively"
    )
    assert (late == full_out).sum() > early.shape[0] * early.shape[1] * 0.9


if __name__ == "__main__":
    test_type_clip_ignores_later_terminal_mutations()
    test_run_clip_ignores_later_file_mutations()
    test_run_clip_shows_single_line_output_before_end()
    test_run_clip_reveals_all_output_lines_together()
    print("ok")
