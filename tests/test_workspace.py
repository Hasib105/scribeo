"""Persistent workspaces and passthrough tools, run for real.

1. **State carries between steps.** What one `run` step leaves on disk, the
   next one sees — and the stateless default still sees nothing.
2. **The cache never replays the wrong state.** A hit skips the run; if a
   later step then misses, it must start from the hit's snapshot, not from an
   empty directory.
3. **Tools run.** `pytest` gives pytest's own report, and a missing tool is
   "unavailable", never a silent fallback to plain `python`.
4. **`fill_outputs` writes real transcripts** into empty `output` fields and
   leaves the rest of the script untouched.

Uses only this interpreter (pytest is a dev dependency), so it runs offline.
Run directly: `python tests/test_workspace.py`.
"""

from __future__ import annotations

import copy
import importlib.util
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import code_runner as cr
import validate_script as vs
from workspace import Workspace

MAKE_DB = {
    "init_db.py": (
        "import sqlite3\n"
        "c = sqlite3.connect('app.db')\n"
        "c.execute('create table t(x)')\n"
        "c.execute('insert into t values (42)')\n"
        "c.commit()\n"
        "print('created')\n"
    )
}
READ_DB = dict(
    MAKE_DB,
    **{
        "read_db.py": (
            "import sqlite3\n"
            "print(sqlite3.connect('app.db').execute('select x from t').fetchone()[0])\n"
        )
    },
)

CART = {
    "cart.py": "def total(items):\n    return sum(items)\n",
    "test_cart.py": (
        "from cart import total\n\n\n"
        "def test_total():\n    assert total([1, 2]) == 3\n\n\n"
        "def test_empty():\n    assert total([]) == 0\n"
    ),
}


def _cfg(cache_dir, *, use_cache=True):
    return cr.RunnerConfig(cache_dir=cache_dir, use_cache=use_cache)


def test_state_carries_between_steps():
    tmp = tempfile.mkdtemp()
    with Workspace(snapshot_dir=tmp) as ws:
        first = cr.execute(MAKE_DB, "python init_db.py", _cfg(tmp, use_cache=False), workspace=ws)
        second = cr.execute(READ_DB, "python read_db.py", _cfg(tmp, use_cache=False), workspace=ws)
    assert first.stdout == "created\n"
    assert second.stdout == "42\n", second.stderr


def test_stateless_default_is_unchanged():
    result = cr.execute(READ_DB, "python read_db.py", _cfg(tempfile.mkdtemp(), use_cache=False))
    assert result.exit_code != 0 and "no such table" in result.stderr


def test_cache_hit_then_miss_restores_the_snapshot():
    tmp = tempfile.mkdtemp()
    with Workspace(snapshot_dir=tmp) as ws:  # warm the cache
        cr.execute(MAKE_DB, "python init_db.py", _cfg(tmp), workspace=ws)
    edited = copy.deepcopy(READ_DB)
    edited["read_db.py"] += "print('edited')\n"
    with Workspace(snapshot_dir=tmp) as ws:
        hit = cr.execute(MAKE_DB, "python init_db.py", _cfg(tmp), workspace=ws)
        miss = cr.execute(edited, "python read_db.py", _cfg(tmp), workspace=ws)
    assert hit.source == "cached"
    assert miss.source == "executed"
    assert miss.stdout == "42\nedited\n", miss.stderr


def test_close_removes_the_directory():
    ws = Workspace(snapshot_dir=tempfile.mkdtemp())
    root = ws.root
    assert root.is_dir()
    ws.close()
    assert not root.exists()


def test_pytest_runs_for_real():
    result = cr.execute(CART, "pytest -q test_cart.py", _cfg(tempfile.mkdtemp(), use_cache=False))
    assert result.source == "executed", result.reason
    assert result.exit_code == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout


def test_a_failing_test_shows_pytest_report():
    broken = dict(CART, **{"cart.py": "def total(items):\n    return 0\n"})
    result = cr.execute(broken, "pytest -q test_cart.py", _cfg(tempfile.mkdtemp(), use_cache=False))
    assert result.exit_code == 1
    assert "1 failed, 1 passed" in result.stdout


def test_missing_tool_is_unavailable_not_a_fallback():
    if importlib.util.find_spec("django") is not None:
        return  # only meaningful where Django is absent
    files = {"manage.py": "print('should never run')\n"}
    result = cr.execute(files, "python manage.py check", _cfg(tempfile.mkdtemp(), use_cache=False))
    assert result.source == "unavailable", result
    assert "should never run" not in result.stdout


def test_fill_outputs_writes_real_transcripts_only():
    data = {
        "title": "t",
        "files": {"cart.py": "", "test_cart.py": ""},
        "steps": [
            {"action": "create", "file": "cart.py", "add": CART["cart.py"], "say": "total"},
            {
                "action": "create",
                "file": "test_cart.py",
                "add": CART["test_cart.py"],
                "say": "tests",
            },
            {
                "action": "run",
                "file": "test_cart.py",
                "cmd": "pytest -q test_cart.py",
                "say": "run",
            },
            {
                "action": "run",
                "file": "cart.py",
                "cmd": "python cart.py",
                "output": "kept",
                "say": "run",
            },
        ],
    }
    before = copy.deepcopy(data)
    filled, notes = vs.fill_outputs(data, _cfg(tempfile.mkdtemp()))
    assert (filled, notes) == (1, [])
    assert "2 passed" in data["steps"][2]["output"]
    assert data["steps"][3]["output"] == "kept"
    # Nothing but the one output changed: no defaulted fields leaked in.
    data["steps"][2].pop("output")
    assert data == before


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
