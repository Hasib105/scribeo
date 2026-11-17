"""Stacks as data, and what a stack workspace changes.

1. **Loading is data-only.** Every shipped stack loads; `extends` appends
   lists and overrides scalars; a bad name or a loop is a clear error.
2. **A stack's CLIs are tools, nothing else is.** An executable from the
   stack env resolves as a passthrough tool; a registered launcher still wins.
3. **Generated files are tracked honestly.** `collect` reports what a command
   made (minus ignored/binary files); the chain key skips them only while they
   are unchanged; empty placeholders are never written.
4. **gen_script spends few tokens.** Only the chosen stack goes in the prompt,
   and a repair asks for the failing steps alone.

The env build itself needs the network, so that one test is marked.
Run directly: `python tests/test_stacks.py`.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import code_runner as cr
import gen_script
import languages
import stacks
import validate_script as vs
from workspace import Workspace


def test_every_shipped_stack_loads():
    names = stacks.available()
    assert {
        "python",
        "django",
        "fastapi",
        "flask",
        "node",
        "express",
        "react-vite",
        "go",
        "rust",
    } <= set(names)
    for name in names:
        stack = stacks.load(name)
        assert languages.by_name(stack.language) is not None, name


def test_extends_appends_lists_and_overrides_scalars():
    django = stacks.load("django")
    assert django.language == "python"  # inherited
    assert django.resolved_packages() == ("pytest", "django~=5.1.0")
    assert django.resolved_packages("4.2") == ("pytest", "django~=4.2.0")
    assert "__pycache__" in django.ignore and "db.sqlite3" in django.ignore
    assert django.ready  # its own


def test_bad_stack_names_and_loops_are_errors():
    with pytest.raises(stacks.StackError, match="unknown stack"):
        stacks.load("cobol-on-rails")
    tmp = Path(tempfile.mkdtemp())
    (tmp / "a.toml").write_text('extends = "b"\nlanguage = "python"\n')
    (tmp / "b.toml").write_text('extends = "a"\nlanguage = "python"\n')
    with pytest.raises(stacks.StackError, match="extends itself"):
        stacks.load("a", tmp)


def test_stack_cli_resolves_as_a_tool_and_launchers_still_win():
    bins = frozenset({"uvicorn", "python"})
    plan, reason = languages.resolve_command(
        "uvicorn main:app --port 8000", {"main.py": ""}, extra_bins=bins, bins_language="python"
    )
    assert plan is not None, reason
    assert plan.toolchain.passthrough and plan.args == ("main:app", "--port", "8000")
    plan, _ = languages.resolve_command(
        "python main.py", {"main.py": ""}, extra_bins=bins, bins_language="python"
    )
    assert plan is not None and not plan.toolchain.passthrough
    plan, reason = languages.resolve_command("uvicorn main:app", {"main.py": ""})
    assert plan is None  # outside a stack workspace it is not a command at all


def test_gate_exemptions_are_per_stack():
    src = "import subprocess\n"
    assert cr._check_python_source(src) is not None
    assert cr._check_python_source(src, frozenset({"subprocess"})) is None
    js = "const http = require('http');\n"
    assert languages.check_source("a.js", js) is not None
    assert languages.check_source("a.js", js, frozenset({"requiring a system module"})) is None


def test_collect_reports_generated_files_and_hides_noise():
    ws = Workspace(snapshot_dir=tempfile.mkdtemp())
    try:
        (ws.root / "pkg").mkdir()
        (ws.root / "pkg" / "made.py").write_text("x = 1\n")
        (ws.root / "data.bin").write_bytes(b"\x00\x01\x02")
        (ws.root / "__pycache__").mkdir()
        (ws.root / "__pycache__" / "m.pyc").write_text("junk")
        (ws.root / "mine.py").write_text("authored\n")
        got = ws.collect({"mine.py": "authored\n"})
        assert got == {"pkg/made.py": "x = 1\n"}
        assert ws.generated == {"pkg/made.py": "x = 1\n"}
    finally:
        ws.close()


def test_chain_key_skips_unchanged_generated_and_placeholders():
    ws = Workspace(snapshot_dir=tempfile.mkdtemp())
    try:
        ws.generated = {"settings.py": "A = 1\n"}
        base = ws.step_key({"app.py": "x"}, "pytest", "t")
        assert ws.step_key({"app.py": "x", "settings.py": "A = 1\n"}, "pytest", "t") == base
        assert ws.step_key({"app.py": "x", "todo.py": ""}, "pytest", "t") == base
        edited = ws.step_key({"app.py": "x", "settings.py": "A = 1\nB = 2\n"}, "pytest", "t")
        assert edited != base
    finally:
        ws.close()


def test_empty_placeholder_is_not_written():
    ws = Workspace(snapshot_dir=tempfile.mkdtemp())
    try:
        ws.sync({"shop/models.py": "", "real.py": "x = 1\n"})
        assert not (ws.root / "shop").exists()
        assert (ws.root / "real.py").read_text() == "x = 1\n"
    finally:
        ws.close()


def test_generated_merge_appends_like_the_renderer():
    gen = vs._Generated()
    gen.note_run({"mysite/settings.py": "BASE = 1\n"})
    merged = gen.merge({"mysite/settings.py": "EXTRA = 2\n", "app.py": "x"})
    assert merged["mysite/settings.py"] == "BASE = 1\nEXTRA = 2\n"
    assert merged["app.py"] == "x"


def test_prompt_carries_only_the_chosen_stack():
    django = stacks.load("django")
    block = gen_script.stack_prompt_block(django)
    assert "STACK = django" in block and "django-admin" in block
    assert "fastapi" not in block.lower()
    assert gen_script.stack_prompt_block(None) == ""


class _FakeClient:
    """Stands in for Groq: records the prompt, returns a canned JSON reply."""

    def __init__(self, reply: dict):
        self.reply, self.prompts = reply, []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        self.prompts.append(kw["messages"][-1]["content"])
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(self.reply)))],
            usage=SimpleNamespace(prompt_tokens=120, completion_tokens=40),
        )


def test_patch_repair_sends_and_takes_only_failing_steps():
    data = {
        "title": "t",
        "files": {"a.py": ""},
        "steps": [
            {"action": "create", "file": "a.py", "add": "x = 1\n", "say": "one"},
            {"action": "type", "file": "a.py", "add": "y = 2\n", "say": "two"},
            {"action": "type", "file": "a.py", "add": "z = 3\n", "say": "three"},
        ],
    }
    report = vs.Report([vs.Issue("error", "E-X", 2, "say", "bad narration")])
    fixed = {"action": "type", "file": "a.py", "add": "z = 3\n", "say": "z is three"}
    client = _FakeClient({"steps": {"2": fixed, "0": {"action": "bogus"}}})
    usage: dict = {}
    out = gen_script.call_groq_patch(client, data, report, usage)
    assert out == {2: fixed}  # only the failing index is taken
    prompt = client.prompts[0]
    assert '"z = 3\\n"' in prompt and "x = 1" not in prompt  # step 0 never sent
    assert usage == {"calls": 1, "prompt": 120, "completion": 40}


def test_stack_env_can_unset_virtual_env():
    """uv warns when VIRTUAL_ENV is not the project's .venv, so the uv stack
    blanks it; a stack's own `env` wins over the runner's, and "" removes it."""
    uv = stacks.load("uv")
    assert dict(uv.env)["VIRTUAL_ENV"] == ""
    ws = Workspace()
    try:
        ws.stack_env = stacks.StackEnv(uv, "", Path("."), env=(("VIRTUAL_ENV", "/x/venv"), *uv.env))
        python = languages.by_name("python")
        assert python is not None
        env = cr._build_env(ws.root, python.tools[0], ws)
        assert "VIRTUAL_ENV" not in env
        assert env["UV_LINK_MODE"] == "copy"
    finally:
        ws.close()


@pytest.mark.network
def test_python_stack_env_runs_pytest_from_its_own_venv():
    ws = stacks.open_workspace({"workspace": {"stack": "python"}}, log=lambda *_: None)
    assert ws is not None
    try:
        files = {"test_a.py": "def test_a():\n    assert 1 + 1 == 2\n"}
        result = cr.execute(files, "pytest -q", cr.RunnerConfig(use_cache=False), workspace=ws)
        assert result.exit_code == 0 and "1 passed" in result.stdout, result.stdout
        assert ws.python and ".cache" in ws.python
    finally:
        ws.close()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))


# ---------------------------------------------------------------------------
# Any framework without a stack file
# ---------------------------------------------------------------------------


def _pick(data: dict) -> tuple[stacks.Stack, str]:
    chosen = stacks.from_script(data)
    assert chosen is not None
    return chosen


def test_a_preset_alone_is_unchanged():
    """Existing scripts keep their exact stack, so their cached env is reused."""
    stack, version = _pick({"workspace": {"stack": "django"}, "steps": []})
    assert stack == stacks.load("django") and version == "5.1"


def test_any_language_works_without_a_preset():
    stack, _ = _pick(
        {"workspace": {"stack": "ruby", "packages": ["sinatra"]}, "steps": []}
    )
    assert stack.language == "ruby" and stack.packages == ("sinatra",)
    with pytest.raises(stacks.StackError, match="language name"):
        stacks.from_script({"workspace": {"stack": "cobol-on-rails"}, "steps": []})
    with pytest.raises(stacks.StackError, match="language name"):
        stacks.from_script({"workspace": {"stack": "json"}, "steps": []})


def test_script_packages_extend_a_preset_and_win_on_the_same_name():
    stack, _ = _pick(
        {
            "workspace": {
                "stack": "django",
                "version": "4.2",
                "packages": ["Django==4.2.16", "celery"],
                "normalize": ["Celery v[\\d.]+"],
            },
            "steps": [],
        }
    )
    assert stack.resolved_packages() == ("pytest", "Django==4.2.16", "celery")
    assert "Celery v[\\d.]+" in stack.normalize
    assert stack.ready == stacks.load("django").ready


def test_lesson_manifests_add_packages_and_pick_the_language():
    data = {
        "workspace": True,
        "files": {"app.py": "print(1)\n"},
        "steps": [
            {
                "action": "create",
                "file": "requirements.txt",
                "add": "# web\nflask>=3\nSQLAlchemy==2.0.36  # orm\n-e .\npytest\n",
            },
        ],
    }
    data["workspace"] = {}
    stack, _ = _pick(data)
    assert stack.language == "python"
    # pytest comes from the python preset; the manifest only adds what's new.
    assert stack.resolved_packages() == ("pytest", "flask>=3", "SQLAlchemy==2.0.36")
    data["workspace"] = {"detect": False}
    assert stacks.from_script(data) is None


def test_manifest_parsing_for_pyproject_and_package_json():
    files = {
        "pyproject.toml": '[project]\nname = "x"\ndependencies = ["fastapi>=0.115", "httpx"]\n'
        '[dependency-groups]\ndev = ["pytest"]\n',
        "web/package.json": json.dumps(
            {"dependencies": {"express": "^4.21.0"}, "devDependencies": {"vitest": "*"}}
        ),
        "requirements-dev.txt": "ruff\n",
        "notes/package.json": "{ half typed",
    }
    assert stacks.manifest_packages(files, "python") == (
        "fastapi>=0.115",
        "httpx",
        "pytest",
        "ruff",
    )
    assert stacks.manifest_packages(files, "typescript") == ("express@^4.21.0", "vitest")


def test_a_manifest_never_overrides_a_preset_pin():
    data = {
        "workspace": {"stack": "react-vite"},
        "files": {"package.json": json.dumps({"dependencies": {"react": "^19.0.0", "zod": "^3"}})},
        "steps": [],
    }
    stack, _ = _pick(data)
    pkgs = stack.resolved_packages()
    assert "react@18" in pkgs and "react@^19.0.0" not in pkgs and pkgs[-1] == "zod@^3"


def test_package_names():
    for spec, name in [
        ("Django~=5.1.0", "django"),
        ("typing_extensions>=4", "typing-extensions"),
        ("uvicorn[standard]", "uvicorn"),
        ("pkg @ git+https://x/y.git", "pkg"),
        ("react@18", "react"),
        ("@vitejs/plugin-react@4", "@vitejs/plugin-react"),
        ("@types/node", "@types/node"),
    ]:
        assert stacks.package_name(spec) == name, spec


def test_packages_without_a_language_is_an_error():
    with pytest.raises(stacks.StackError, match='no "stack"'):
        stacks.from_script({"workspace": {"packages": ["flask"]}, "steps": []})


def test_packages_for_a_language_without_an_installer_fail_loudly():
    stack, version = _pick(
        {"workspace": {"stack": "ruby", "packages": ["sinatra"]}, "steps": []}
    )
    with pytest.raises(stacks.StackError, match="not supported"):
        stacks.ensure_env(stack, version, log=lambda *_: None)
    bare, v = _pick({"workspace": {"stack": "ruby"}, "steps": []})
    assert stacks.ensure_env(bare, v, log=lambda *_: None).bin_dirs == ()


def test_existing_drf_scripts_keep_their_cached_env():
    """drf.toml inherits django's pin and repeats it; an unchanged preset must
    come back byte-for-byte, or every existing course rebuilds its env."""
    drf = stacks.load("drf")
    stack, version = _pick(
        {"workspace": {"stack": "drf", "continues": "05_x"}, "files": {}, "steps": []}
    )
    assert stack is drf or stack == drf
    assert stacks.env_key(stack, version) == stacks.env_key(drf, "5.1")
