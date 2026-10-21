"""`source .venv/bin/activate` is a workspace state change: later commands run in
that environment, the prompt shows its name, `deactivate` undoes it.
Run directly: `python tests/test_activation.py`."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("SYNC_VIDEO_GPU", "0")

import code_runner as cr
import sync_video_gen as s
from workspace import Workspace, activation_request

SHOW = {"show.py": "import sys\nprint(sys.prefix)\n"}


def _venv(ws: Workspace, prompt: str = "demo") -> None:
    subprocess.run(
        [
            sys.executable,
            "-m",
            "venv",
            "--without-pip",
            "--prompt",
            prompt,
            str(ws.root / "proj_env"),
        ],
        check=True,
        capture_output=True,
    )


def test_activation_requests_are_recognised():
    assert activation_request("source .venv/bin/activate") == ("activate", ".venv")
    assert activation_request(". .venv/bin/activate") == ("activate", ".venv")
    assert activation_request(".venv\\Scripts\\activate") == ("activate", ".venv")
    assert activation_request("source venv/bin/activate") == ("activate", "venv")
    assert activation_request("deactivate") == ("deactivate", "")
    for not_one in ("pytest -q", "source ../x/bin/activate", "source .venv/bin/activate && ls", ""):
        assert activation_request(not_one) is None


def test_activate_runs_later_commands_in_the_venv_until_deactivate():
    cfg = cr.RunnerConfig(use_cache=False)
    with Workspace(root_name="test_activation") as ws:
        _venv(ws)
        outside = cr.execute(SHOW, "python show.py", cfg, workspace=ws)
        assert outside.exit_code == 0 and "proj_env" not in outside.stdout

        assert ws.venv_label == ""
        act = cr.execute(SHOW, "source proj_env/bin/activate", cfg, workspace=ws)
        assert act.exit_code == 0 and act.stdout == "" and ws.venv_active
        assert ws.venv_label == "demo"  # pyvenv.cfg's `prompt =`
        # a venv never floods the explorer: only its pyvenv.cfg is collected
        assert set(ws.collect(SHOW)) == {"proj_env/pyvenv.cfg"}

        inside = cr.execute(SHOW, "python show.py", cfg, workspace=ws)
        assert "proj_env" in inside.stdout, inside.stdout

        assert cr.execute(SHOW, "deactivate", cfg, workspace=ws).exit_code == 0
        assert not ws.venv_active and ws.venv_label == ""
        after = cr.execute(SHOW, "python show.py", cfg, workspace=ws)
        assert "proj_env" not in after.stdout


def test_activating_a_venv_that_does_not_exist_is_a_shell_error():
    with Workspace(root_name="test_activation_missing") as ws:
        res = cr.execute(
            {}, "source .venv/bin/activate", cr.RunnerConfig(use_cache=False), workspace=ws
        )
        assert res.exit_code == 1 and "No such file or directory" in res.stderr
        assert not ws.venv_active
        res = cr.execute({}, "deactivate", cr.RunnerConfig(use_cache=False), workspace=ws)
        assert res.exit_code == 1 and not ws.venv_active


def test_the_prompt_names_the_active_venv():
    assert s._prompt_line("pytest -q", "") == "$ pytest -q"
    assert s._prompt_line("pytest -q", "todo-api") == "(todo-api) $ pytest -q"
    assert s._prompt_line(s._Cmd("pytest -q", "todo-api")) == "(todo-api) $ pytest -q"
    for line in ("$ ls", "(todo-api) $ ls"):
        assert s._is_prompt_line(line)
    for line in ("Hello", "(todo-api)", "  $ not a prompt"):
        assert not s._is_prompt_line(line)


def test_a_script_gets_the_same_workspace_directory_every_time():
    import stacks

    data = {"title": "stable", "workspace": True, "steps": []}
    first = stacks.open_workspace(data)
    assert first is not None
    root = first.root
    first.close()
    second = stacks.open_workspace(data)
    assert second is not None
    try:
        assert second.root == root
    finally:
        second.close()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
