"""Container runs: a language whose toolchain isn't installed runs from its
Docker image instead of falling back to the script's written output.

Docker itself is never invoked here — `_docker` and the probes are stubbed — so
this runs offline in milliseconds. Run directly: `python tests/test_containers.py`.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import code_runner as cr
import languages

JAVA = {"Main.java": "public class Main { public static void main(String[] a) {} }"}


def _plan(cmd: str, files: dict) -> languages.CommandPlan:
    plan, reason = languages.resolve_command(cmd, files)
    assert plan is not None, reason
    return plan


def _java_image_tool() -> languages.Toolchain:
    java = languages.by_name("java")
    assert java is not None
    return next(t for t in java.toolchains if t.image)


def _stub(monkeypatch, *, local: bool, docker: bool, mode: str = "auto"):
    monkeypatch.setenv("SCRIBEO_CONTAINERS", mode)
    monkeypatch.setattr(cr, "_probe", lambda tool, python=None, path=None: (local, "local"))
    monkeypatch.setattr(cr, "_docker", lambda: "/usr/bin/docker" if docker else None)
    monkeypatch.setattr(
        cr,
        "_container_probe",
        lambda tool: (True, f"container {tool.image}") if docker and tool.image else (False, ""),
    )


def test_missing_toolchain_runs_from_its_image(monkeypatch):
    _stub(monkeypatch, local=False, docker=True)
    tool, version = cr.toolchain_for(_plan("java Main.java", JAVA), containers=True)
    assert tool is not None and tool.container
    assert tool.image.startswith("eclipse-temurin:")
    assert version.startswith("container ")


def test_installed_toolchain_wins_in_auto_mode(monkeypatch):
    _stub(monkeypatch, local=True, docker=True)
    tool, _ = cr.toolchain_for(_plan("java Main.java", JAVA), containers=True)
    assert tool is not None and not tool.container


def test_always_mode_prefers_the_image(monkeypatch):
    _stub(monkeypatch, local=True, docker=True, mode="always")
    tool, _ = cr.toolchain_for(_plan("java Main.java", JAVA), containers=True)
    assert tool is not None and tool.container


def test_off_mode_and_no_docker_mean_unavailable(monkeypatch):
    _stub(monkeypatch, local=False, docker=True, mode="off")
    assert cr.toolchain_for(_plan("java Main.java", JAVA), containers=True)[0] is None
    _stub(monkeypatch, local=False, docker=False)
    assert cr.toolchain_for(_plan("java Main.java", JAVA), containers=True)[0] is None


def test_workspace_runs_never_use_containers(monkeypatch):
    """A stack's venv and bins live on the host, so only plain launches may
    move into a container."""
    _stub(monkeypatch, local=False, docker=True)
    assert cr.toolchain_for(_plan("java Main.java", JAVA))[0] is None


def test_container_argv_is_contained(monkeypatch):
    monkeypatch.setattr(cr, "_docker", lambda: "/usr/bin/docker")
    monkeypatch.setattr(cr, "_rootless_docker", lambda: False)
    tool = _java_image_tool()
    work = Path("/tmp/w")
    argv = cr._container_argv(tool, ["java", "Main.java"], work, {"HOME": "/work"}, "n1")
    joined = " ".join(argv)
    assert argv[:2] == ["/usr/bin/docker", "run"]
    assert "--network none" in joined and "--memory" in argv and "--pids-limit" in argv
    assert f"{work}:/work" in argv
    assert argv[-3:] == [tool.image, "java", "Main.java"], "image, then the real argv"


def test_rootless_docker_runs_as_container_root(monkeypatch):
    """Rootless docker's container root already is the host user."""
    monkeypatch.setattr(cr, "_docker", lambda: "/usr/bin/docker")
    monkeypatch.setattr(cr, "_rootless_docker", lambda: True)
    argv = cr._container_argv(_java_image_tool(), ["java", "Main.java"], Path("/w"), {}, "n3")
    assert "--user" not in argv


def test_podman_keeps_the_host_user(monkeypatch):
    monkeypatch.setattr(cr, "_docker", lambda: "/usr/bin/podman")
    tool = _java_image_tool()
    argv = cr._container_argv(tool, ["java", "Main.java"], Path("/tmp/w"), {}, "n2")
    assert "--userns=keep-id" in argv and "--user" not in argv


def test_container_spec_uses_container_paths():
    plan = _plan("gcc main.c", {"main.c": "int main(void){return 0;}"})
    tool = next(t for t in plan.language.toolchains if t.image)
    mapping, env, program = cr._launch_spec(
        plan, cr.replace(tool, container=True), Path("/x"), None
    )
    assert mapping["{exe}"].startswith("/work/") and mapping["{work}"] == "/work"
    assert env["HOME"] == "/work" and "PATH" not in env, "the image keeps its own PATH"
    assert program == "gcc"


def test_passthrough_tools_stay_on_the_host():
    for lang in languages.LANGUAGES:
        for tool in (*lang.toolchains, *lang.tools):
            if tool.passthrough:
                assert not tool.image, f"{lang.name}: tools run against a host workspace"


if __name__ == "__main__":
    import pytest

    sys.exit(pytest.main([__file__, "-q"]))
