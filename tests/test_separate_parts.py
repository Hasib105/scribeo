"""A new top-level part of a file starts one blank line below the last."""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import script_model as sm


def _adds(*chunks, files=None):
    data = {
        "files": files or {},
        "active_file": "a.py",
        "steps": [{"action": "type", "file": "a.py", "add": c} for c in chunks],
    }
    return [s["add"] for s in sm.separate_parts(data)["steps"]]


def test_a_top_level_part_after_a_block_gets_a_gap():
    adds = _adds("try:\n    f()\nexcept E:\n    print(1)\n", 'print("x")\n')
    assert adds[1] == '\nprint("x")\n'


def test_the_first_part_of_a_file_has_no_leading_gap():
    assert _adds("x = 1\n") == ["x = 1\n"]


def test_a_continued_block_or_import_run_stays_tight():
    assert _adds("def f():\n    a = 1\n", "    b = 2\n")[1] == "    b = 2\n"
    assert _adds("import os\n", "import sys\n")[1] == "import sys\n"


def test_an_authored_gap_is_not_doubled_and_the_pass_is_idempotent():
    adds = _adds("x = 1\n", "\ny = 2\n")
    assert adds[1] == "\ny = 2\n"
    data = {
        "files": {},
        "active_file": "a.py",
        "steps": [{"action": "type", "file": "a.py", "add": a} for a in ("x = 1\n", "y = 2\n")],
    }
    once = [s["add"] for s in sm.separate_parts(data)["steps"]]
    twice = [s["add"] for s in sm.separate_parts(data)["steps"]]
    assert once == twice == ["x = 1\n", "\ny = 2\n"]
