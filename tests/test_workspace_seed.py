"""A declared-but-empty file must not be on screen before its step.

Multi-file courses declare every file up front (`"files": {"01_x.py": "",
"02_y.py": "", ...}`) so the schema knows them. The renderer used to seed the
IDE from that map verbatim, so frame one of a nine-file course showed nine
explorer rows and nine tabs — the whole syllabus, before a single line was
typed. `workspace_seed` keeps only the declarations that have a body; the rest
appear at the step that creates or opens them.

Run directly: `python tests/test_workspace_seed.py`.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import script_model as sm

COURSE = {
    "title": "Course",
    "files": {"01_first.py": "", "02_second.py": "", "notes.md": ""},
    "active_file": "01_first.py",
    "steps": [
        {"action": "create", "file": "01_first.py", "add": "x = 1\n"},
        {"action": "run", "file": "01_first.py", "cmd": "python 01_first.py", "output": ""},
        {"action": "create", "file": "02_second.py", "add": "y = 2\n"},
        {"action": "open", "file": "notes.md"},
    ],
}


def _states(data):
    return sm.simulate(sm.normalize({**data, "files": dict(data["files"])}))


def test_empty_declarations_are_not_seeded():
    assert sm.workspace_seed(COURSE) == {}


def test_declarations_with_a_body_are_on_screen_from_the_start():
    data = {**COURSE, "files": {**COURSE["files"], "helper.py": "VALUE = 7\n"}}
    assert sm.workspace_seed(data) == {"helper.py": "VALUE = 7\n"}


def test_files_appear_at_the_step_that_opens_them():
    seen = [sorted(st.files_after) for st in _states(COURSE)]
    assert seen == [
        ["01_first.py"],
        ["01_first.py"],
        ["01_first.py", "02_second.py"],
        ["01_first.py", "02_second.py", "notes.md"],
    ], seen


def test_a_view_step_does_not_open_a_file():
    """A `slide` before the first `create` must leave the explorer empty."""
    data = {**COURSE, "steps": [{"action": "slide", "slide": {"title": "Intro"}}, *COURSE["steps"]]}
    assert _states(data)[0].files_after == {}


def test_a_missing_declaration_still_materializes():
    """Nothing here declares `extra.py`; typing into it must still show it."""
    data = {**COURSE, "steps": [{"action": "type", "file": "extra.py", "add": "z = 3\n"}]}
    assert sorted(_states(data)[0].files_after) == ["extra.py"]


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  ok   {name}")
            except AssertionError as exc:
                failures += 1
                print(f"  FAIL {name}: {exc}")
    print(f"\n{failures} failure(s).")
    raise SystemExit(1 if failures else 0)
