"""The explorer opens only the folders on the way to the file on screen, and
never shows `.git`. Run directly: `python tests/test_explorer.py`."""

from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SYNC_VIDEO_GPU", "0")

import sync_video_gen as s
from workspace import Workspace

FILES = {
    "main.py": "",
    "src/app/core.py": "",
    "src/app/util.py": "",
    "src/app/data/rows.csv": "",
    "docs/guide.md": "",
    "tests/test_core.py": "",
}


def _shape(rows):
    return [(depth, kind, label, expanded) for depth, kind, label, _, expanded in rows]


def test_only_the_active_files_folders_are_open():
    rows = _shape(s._build_file_tree(FILES, "src/app/core.py"))
    assert rows == [
        (0, "dir", "docs", False),
        (0, "dir", "src", True),
        (1, "dir", "app", True),
        (2, "dir", "data", False),  # a sibling folder of the file: closed
        (2, "file", "core.py", False),
        (2, "file", "util.py", False),
        (0, "dir", "tests", False),
        (0, "file", "main.py", False),
    ]


def test_a_root_file_leaves_every_folder_closed():
    rows = _shape(s._build_file_tree(FILES, "main.py"))
    assert [(label, exp) for _, kind, label, exp in rows if kind == "dir"] == [
        ("docs", False),
        ("src", False),
        ("tests", False),
    ]
    assert len(rows) == 4  # three folder rows and main.py, nothing inside them


def test_no_active_file_collapses_everything():
    rows = s._build_file_tree(FILES)
    assert all(not exp for *_, exp in rows)


def test_git_never_appears():
    files = dict(
        FILES, **{".git/config": "x", ".git/hooks/pre-commit.sample": "x", "src/.git/HEAD": "x"}
    )
    paths = [row[3] for row in s._build_file_tree(files, "src/app/core.py")]
    assert not any(".git" in p.split("/") for p in paths)
    assert ".git" not in [label for _, _, label, *_ in s._build_file_tree(files, "main.py")]


def test_workspace_does_not_collect_git():
    ws = Workspace()
    try:
        (ws.root / ".git" / "hooks").mkdir(parents=True)
        (ws.root / ".git" / "hooks" / "update.sample").write_text("#!/bin/sh\n")
        (ws.root / "app.py").write_text("print(1)\n")
        assert set(ws.collect({})) == {"app.py"}
    finally:
        ws.close()


def test_venv_shows_as_one_closed_folder():
    import stacks

    ws = Workspace()
    try:
        ws.stack_env = stacks.StackEnv(stacks.load("uv"), "", ws.root)
        site = ws.root / ".venv" / "Lib" / "site-packages" / "pkg"
        site.mkdir(parents=True)
        (site / "mod.py").write_text("x = 1\n")
        (ws.root / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n")
        (ws.root / "app.py").write_text("print(1)\n")
        collected = ws.collect({})
        assert set(collected) == {"app.py", ".venv/pyvenv.cfg"}
        rows = _shape(s._build_file_tree(collected, "app.py"))
        assert rows == [(0, "dir", ".venv", False), (0, "file", "app.py", False)]
    finally:
        ws.close()


def test_a_venvs_config_file_never_gets_a_tab():
    files = {"app.py": "", ".venv/pyvenv.cfg": "home = /usr/bin", ".git/HEAD": "x", "README.md": ""}
    assert s._tab_files(files) == ["app.py", "README.md"]


def test_explorer_renders_with_closed_folders():
    img = s.render_ide_image_vscode(
        "proj",
        dict(FILES, **{"src/app/core.py": "x = 1\n"}),
        "src/app/core.py",
        show_terminal=False,
    )
    assert img.size == (s.WIDTH, s.HEIGHT)


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
