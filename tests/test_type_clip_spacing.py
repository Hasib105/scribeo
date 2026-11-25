"""A blank-line separator typed after a `run` must show while the code is
typed, not pop in when the next step starts (user report, 2026-11-25:
"the new code starts on line 6, then after a while the spacing changes")."""

import os
import sys
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sync_video_gen as svg


def _file_texts(monkeypatch, *, base, add, active_cell_code):
    """File text the editor draws at the first and last frame of a type step."""
    seen = []

    def fake_frame(title, files, active_file, *args, **kwargs):
        seen.append(files[active_file])
        return np.zeros((2, 2, 3), dtype=np.uint8)

    monkeypatch.setattr(svg, "frame_from_state", fake_frame)
    cell_add = svg._notebook_cell_add(add, active_cell_code)
    clip = svg.make_type_clip(
        "t",
        {"main.py": base},
        "main.py",
        [],
        cell_add,
        SimpleNamespace(duration=3.0),
        active_code=active_cell_code,
        ide="vscode",
        file_add=add,
    )
    clip.get_frame(0)
    clip.get_frame((clip.duration or 0) - 0.01)
    return seen[0], seen[-1]


def test_separator_after_run_is_there_from_the_first_frame(monkeypatch):
    base = "def f():\n    return 1\nprint(f())\n"
    add = "\ndef g():\n    return 2\n"
    # After a run the notebook cell is empty, so the cell text drops the "\n".
    first, last = _file_texts(monkeypatch, base=base, add=add, active_cell_code="")
    assert first == base + "\n"  # blank line 4 already there before typing
    assert last == base + add  # the same text the next step starts from


def test_no_separator_means_no_change(monkeypatch):
    base = "x = 1\n"
    add = "print(x)\n"
    first, last = _file_texts(monkeypatch, base=base, add=add, active_cell_code="x = 1\n")
    assert first == base
    assert last == base + add
