"""Real execution for `run` steps, in any language `languages.py` knows how to
launch.

The core fix for "terminal shows answers for code that isn't implemented yet":
instead of trusting the LLM-authored `output` string, actually run the
accumulated files and use the real stdout/stderr. A nonzero exit is shown as a
real (path-scrubbed, condensed) traceback — that's a legitimate teaching
moment, not a build failure.

Which languages can run, which toolchain each one uses, and what their source
is not allowed to do all live in `languages.py`. This module is the executor:
it gates, materializes, compiles, runs, scrubs and caches. Adding a language
never touches this file.

Security model (mode="local"): no shell, no shell metacharacters, a hard
launcher allowlist, a source gate that runs *before* anything executes, a
scrubbed environment (including a work-dir HOME so nothing touches the real
one), offline-pinned toolchain env, a throwaway temp cwd, and a wall-clock
timeout. Python's gate is a static AST walk; every other language's is a
pattern match, which is weaker — see the note in `languages.py`. This is NOT a
sandbox: sufficiently indirect code defeats a static filter in any language.
Treat it as "I would have run this snippet by hand anyway", which for a
tutorial you are personally authoring is normally true.

Container runs: a language whose toolchain is not installed runs inside the
official Docker image its `Toolchain.image` names, when Docker is available —
so teaching Java or Go never means installing a JDK or a Go toolchain on the
host. The container gets no network, a memory and process cap, the host
user's uid and only the work dir (plus the shared toolchain cache) mounted.
Docker is used when its daemon answers, else podman. With neither, a missing
toolchain falls back to the script's written output, as it always has.
`SCRIBEO_CONTAINERS` picks the policy: `auto` (default: only when the host
lacks the toolchain), `always` (prefer the image even when installed — the same
output on every machine) or `off`.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path

from scribeo import browser as browser_mod
from scribeo import languages, normalize
from scribeo import script_model as sm
from scribeo.paths import BROWSER_CACHE_DIR, RUNS_CACHE_DIR, TOOLCHAIN_CACHE_DIR
from scribeo.server import Server
from scribeo.workspace import Workspace, activation_request

# Bumped when the execution contract changes in a way that could alter output.
# v2: multi-language execution — the cache key now carries the language and the
# resolved toolchain version instead of just this interpreter's.
# v3: tool stderr merged into stdout; relative paths no longer scrubbed.
# v4: URLs are no longer scrubbed as paths.
RUNNER_VERSION = 4
# Shared, content-hashed run cache — see paths.py for the repo layout.
CACHE_DIR = str(RUNS_CACHE_DIR)

_DENIED_IMPORTS = {
    "subprocess",
    "socket",
    "ctypes",
    "shutil",
    "multiprocessing",
    "urllib",
    "http",
    "requests",
    "webbrowser",
    "importlib",
    "winreg",
    "pty",
    "signal",
    "pickle",
}
_DENIED_CALLS = {
    ("os", "system"),
    ("os", "popen"),
    ("os", "remove"),
    ("os", "unlink"),
    ("os", "rmdir"),
    ("os", "kill"),
    ("os", "execv"),
    ("os", "execve"),
}
_DENIED_BARE_CALLS = {"eval", "exec", "compile", "__import__", "input"}


@dataclass(frozen=True)
class RunResult:
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    timed_out: bool = False
    executed: bool = False
    # "executed" | "cached" | "scripted" | "refused" | "unavailable"
    source: str = "scripted"
    reason: str = ""
    duration_s: float = 0.0
    language: str = ""
    #: text files the command created or changed (workspace runs only)
    files: dict = field(default_factory=dict)
    #: a `browser` step's screenshots: ({"path", "action", "cursor"}, ...)
    shots: tuple = ()


@dataclass(frozen=True)
class RunnerConfig:
    mode: str = "local"  # "off" | "local"
    timeout_s: float = 10.0
    compile_timeout_s: float = 60.0
    cache_dir: str = CACHE_DIR
    use_cache: bool = True
    allow_unsafe: bool = False
    #: how long a `serve` step waits for the server's ready line
    serve_timeout_s: float = 30.0


#: Shared default. Frozen, so one instance is safe to hand to every caller —
#: and a singleton keeps it out of a mutable-argument-default position.
DEFAULT_CONFIG = RunnerConfig()


# ---------------------------------------------------------------------------
# Toolchain discovery. Probed once per process: the version string goes into
# the cache key, so upgrading a compiler re-runs the snippets instead of
# replaying output the new toolchain might not produce.
# ---------------------------------------------------------------------------


def _resolve_program(
    toolchain: languages.Toolchain, python: str | None = None, path: str | None = None
) -> str | None:
    """Absolute path to the program this toolchain launches, or None if it isn't
    installed. `prefer` wins over PATH — see `Toolchain.prefer` for why PATH is
    sometimes the wrong answer. `python` and `path` come from a stack's
    workspace: its venv interpreter, and PATH with its bin dirs first."""
    if toolchain.program == "{python}":
        return python or sys.executable
    for candidate in toolchain.prefer:
        if os.path.isfile(candidate):
            return candidate
    return shutil.which(toolchain.program, path=path)


@lru_cache(maxsize=128)
def _probe(
    toolchain: languages.Toolchain, python: str | None = None, path: str | None = None
) -> tuple[bool, str]:
    """(available, version_string). An installed toolchain that refuses to
    report a version is still considered available — its identity just falls
    back to the resolved path."""
    resolved = _resolve_program(toolchain, python, path)
    if not resolved:
        return False, ""
    if not toolchain.probe:
        return True, resolved  # a stack CLI: being in the env is the proof
    argv = [resolved if a in ("{python}", toolchain.program) else a for a in toolchain.probe]
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            stdin=subprocess.DEVNULL,
        )
        # `java -version` and friends report on stderr.
        version = (proc.stdout or "") + (proc.stderr or "")
    except (OSError, subprocess.SubprocessError):
        return (False, "") if toolchain.passthrough else (True, resolved)
    if toolchain.passthrough and proc.returncode != 0:
        # The interpreter is there but the tool is not (`No module named pytest`).
        return False, ""
    return True, " ".join(version.split())[:200] or resolved


def _container_mode() -> str:
    mode = os.environ.get("SCRIBEO_CONTAINERS", "auto").strip().lower()
    return mode if mode in ("auto", "always", "off") else "auto"


@lru_cache(maxsize=1)
def _docker() -> str | None:
    """Path to a container CLI that works: docker whose daemon answers, else
    podman (daemonless, CLI-compatible). None when neither is usable."""
    for name in ("docker", "podman"):
        cli = shutil.which(name)
        if not cli:
            continue
        try:
            proc = subprocess.run(
                [cli, "version", "--format", "{{.Server.Version}}"]
                if name == "docker"
                else [cli, "version"],
                capture_output=True,
                text=True,
                timeout=15,
                stdin=subprocess.DEVNULL,
                env=_docker_client_env(),
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if proc.returncode == 0:
            return cli
    return None


@lru_cache(maxsize=1)
def _rootless_docker() -> bool:
    """Rootless docker already maps the container's root to the host user;
    asking for the host uid there maps it to a subuid that can't read the
    work dir."""
    docker = _docker()
    if not docker or os.path.basename(docker).startswith("podman"):
        return False
    try:
        proc = subprocess.run(
            [docker, "info", "--format", "{{.SecurityOptions}}"],
            capture_output=True,
            text=True,
            timeout=15,
            stdin=subprocess.DEVNULL,
            env=_docker_client_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return "rootless" in proc.stdout


def _docker_client_env() -> dict:
    """What the docker CLI itself needs (its config and daemon address) — the
    program inside the container gets its own environment, see `_container_argv`."""
    keep = ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CONTEXT", "XDG_RUNTIME_DIR")
    return {k: os.environ[k] for k in keep if k in os.environ}


@lru_cache(maxsize=64)
def _container_probe(toolchain: languages.Toolchain) -> tuple[bool, str]:
    """(available, version) of `toolchain` inside its image. The first call
    pulls the image, which can take minutes, so it gets a long budget."""
    docker = _docker()
    if not docker or not toolchain.image:
        return False, ""
    print(f"[runner] {toolchain.program} runs in container {toolchain.image}", file=sys.stderr)
    try:
        proc = subprocess.run(
            [docker, "run", "--rm", "--network", "none", toolchain.image, *toolchain.probe],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=900,
            stdin=subprocess.DEVNULL,
            env=_docker_client_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return False, ""
    if proc.returncode != 0:
        return False, ""
    version = " ".join(((proc.stdout or "") + (proc.stderr or "")).split())[:160]
    return True, f"container {toolchain.image}: {version}"


def _in_container(tool: languages.Toolchain) -> tuple[languages.Toolchain | None, str]:
    if tool.passthrough or not tool.image:
        return None, ""
    available, version = _container_probe(tool)
    return (replace(tool, container=True), version) if available else (None, "")


def toolchain_for(
    plan: languages.CommandPlan,
    python: str | None = None,
    path: str | None = None,
    *,
    containers: bool = False,
) -> tuple[languages.Toolchain | None, str]:
    """The first toolchain of `plan`'s language that is actually installed.

    A plan names the toolchain its authored command implies (`tsx a.ts` means
    tsx), but a language with several interchangeable launchers should not fail
    just because the author wrote the one they don't have — so a missing named
    toolchain falls back to any sibling that is present.

    With `containers`, a language with nothing installed runs from a
    toolchain's Docker image instead (see the module docstring for the
    `SCRIBEO_CONTAINERS` policy).
    """
    candidates = [plan.toolchain]
    if not plan.toolchain.passthrough:  # a missing pytest is no reason to run `python`
        candidates += [t for t in plan.language.toolchains if t is not plan.toolchain]
    mode = _container_mode() if containers else "off"
    if mode == "always":
        for tool in candidates:
            found, version = _in_container(tool)
            if found:
                return found, version
    for tool in candidates:
        available, version = _probe(tool, python, path)
        if available:
            return tool, version
    if mode == "auto":
        for tool in candidates:
            found, version = _in_container(tool)
            if found:
                return found, version
    return None, ""


# ---------------------------------------------------------------------------
# Gates
# ---------------------------------------------------------------------------


def plan_for(cmd: str, files) -> tuple[languages.CommandPlan | None, str]:
    """Public wrapper over `languages.resolve_command`, so callers that only
    want to know "is this a runnable command, and in what language" don't need
    to import the registry."""
    return languages.resolve_command(cmd, files)


def gate_command(cmd: str, files) -> tuple[bool, str]:
    plan, reason = languages.resolve_command(cmd, files)
    if plan is None:
        return False, reason
    return True, ""


def _check_python_source(source: str, allow: frozenset[str] = frozenset()) -> str | None:
    """Returns a refusal reason, or None if the source passes the static gate.
    Names in `allow` (a stack's exemptions: a module, a bare call, or
    `module.attr`) are let through."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return f"could not parse source to safety-check it: {exc}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in _DENIED_IMPORTS and top not in allow:
                    return f"import of {top!r} is not allowed in executed code"
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if top in _DENIED_IMPORTS and top not in allow:
                return f"import of {top!r} is not allowed in executed code"
        elif isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Name)
                and func.id in _DENIED_BARE_CALLS
                and func.id not in allow
            ):
                return f"call to {func.id}() is not allowed in executed code"
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                if (
                    func.value.id,
                    func.attr,
                ) in _DENIED_CALLS and f"{func.value.id}.{func.attr}" not in allow:
                    return f"call to {func.value.id}.{func.attr}() is not allowed in executed code"
            if isinstance(func, ast.Name) and func.id == "open":
                for kw in node.keywords:
                    if (
                        kw.arg == "mode"
                        and isinstance(kw.value, ast.Constant)
                        and isinstance(kw.value.value, str)
                    ):
                        if any(c in kw.value.value for c in "wax+"):
                            return "open() in a write mode is not allowed in executed code"
                if (
                    len(node.args) >= 2
                    and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)
                ):
                    if any(c in node.args[1].value for c in "wax+"):
                        return "open() in a write mode is not allowed in executed code"
    return None


def gate_source(
    files: dict, *, allow_unsafe: bool = False, allow: frozenset[str] = frozenset()
) -> tuple[bool, str]:
    """Gate every file that has a gate: Python on its AST, everything else on
    the patterns in `languages.py`. Files in a language with no runner (`.sql`,
    `.md`) are data as far as execution is concerned and pass untouched."""
    if allow_unsafe:
        return True, ""
    for name, content in files.items():
        lang = languages.for_filename(name)
        if lang is None or not lang.executable:
            continue
        if lang.gate == "ast":
            reason = _check_python_source(content, allow)
        else:
            reason = languages.check_source(name, content, allow)
        if reason:
            return False, f"{name}: {reason}"
    return True, ""


# ---------------------------------------------------------------------------
# Cache
# ---------------------------------------------------------------------------


def _hash_key(files: dict, cmd: str, lang: str, phase: str, version: str) -> str:
    payload = json.dumps(
        {
            "files": sorted(files.items()),
            "cmd": cmd,
            "lang": lang,
            "phase": phase,
            "toolchain": version,
            "v": RUNNER_VERSION,
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]


def _load_cache(cfg: RunnerConfig, key: str) -> RunResult | None:
    path = os.path.join(cfg.cache_dir, f"{key}.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        return RunResult(**{**raw, "source": "cached"})
    except Exception:
        return None


def _save_cache(cfg: RunnerConfig, key: str, result: RunResult) -> None:
    os.makedirs(cfg.cache_dir, exist_ok=True)
    path = os.path.join(cfg.cache_dir, f"{key}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "exit_code": result.exit_code,
                "timed_out": result.timed_out,
                "executed": result.executed,
                "reason": result.reason,
                "duration_s": result.duration_s,
                "language": result.language,
                "files": result.files,
            },
            f,
        )


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def _exe_name(artifact: str) -> str:
    stem = artifact or "program"
    if os.name == "nt" and not stem.lower().endswith(".exe"):
        return stem + ".exe"
    return stem


def _substitute(
    argv, mapping: dict, program: str, resolved: str, args: tuple[str, ...] = ()
) -> list[str]:
    """Fill the templates, and pin argv[0] to the program we actually resolved —
    otherwise a `prefer`red path is found during probing and then thrown away in
    favour of whatever PATH hands the subprocess. A lone `{args}` token expands
    to a passthrough tool's forwarded arguments, one argv entry each."""
    out = []
    for i, token in enumerate(argv):
        if i == 0 and token in ("{python}", program):
            out.append(resolved)
            continue
        if token == "{args}":
            out.extend(args)
            continue
        for placeholder, value in mapping.items():
            token = token.replace(placeholder, value)
        out.append(token)
    return out


def _build_env(work: Path, toolchain: languages.Toolchain, ws: Workspace | None = None) -> dict:
    """A deliberately small environment. Everything a toolchain wants to cache
    or write is pointed inside `work`, so a render can't leave anything behind
    in the real home directory. A stack workspace adds its PATH and env."""
    env = {
        "PATH": ws.path if ws is not None else os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "PATHEXT": os.environ.get("PATHEXT", ""),
        "TEMP": str(work),
        "TMP": str(work),
        "TMPDIR": str(work),
        "HOME": str(work),
        "USERPROFILE": str(work),
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    # Windows toolchains (MinGW gcc, the JDK launcher) need a few more of these
    # to find their own runtime at all.
    for passthrough in ("WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE"):
        value = os.environ.get(passthrough)
        if value:
            env[passthrough] = value
    extra = ws.env.items() if ws is not None else ()
    for key, value in (*toolchain.env, *extra):
        if not value:  # a stack's way of unsetting a variable it inherits
            env.pop(key, None)
            continue
        env[key] = value.replace("{work}", str(work)).replace(
            "{toolcache}", str(TOOLCHAIN_CACHE_DIR)
        )
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill `proc` and everything it started. A tool like `npm test` runs the
    real work in a grandchild; killing only npm would leave it running."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True, check=False
            )
        else:
            os.killpg(proc.pid, 9)
    except (OSError, ProcessLookupError):
        proc.kill()


def _spawn(argv: list[str], work: Path, env: dict, timeout: float, *, merge: bool = False):
    """Run `argv` to completion. Returns (stdout, stderr, exit_code, timed_out).
    `merge` sends stderr into stdout as it is written, so the transcript keeps
    the real interleaving a terminal would show (Django's test runner reports
    on stderr, its system checks on stdout)."""
    try:
        proc = subprocess.Popen(
            argv,
            cwd=work,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge else subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            start_new_session=os.name != "nt",
        )
    except OSError as exc:
        return "", f"[could not start {argv[0]!r}: {exc}]", -1, False
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        return stdout or "", stderr or "", proc.returncode, False
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        stdout, stderr = proc.communicate()
        return stdout or "", (stderr or "") + f"\n[timed out after {timeout}s]", -1, True


def execute(
    files: dict, cmd: str, cfg: RunnerConfig = DEFAULT_CONFIG, *, workspace: Workspace | None = None
) -> RunResult:
    """Run `cmd` against `files`.

    Without a `workspace` the files are materialized into a throwaway temp
    directory, so every step starts clean. With one, the step runs in that
    persistent directory and sees whatever earlier steps left behind (see
    workspace.py); the cache key then covers every earlier step too.

    `cmd` must resolve through `languages.resolve_command` — a launcher on the
    allowlist plus one file that is actually in `files`, or a passthrough tool
    such as `pytest`. Returns RunResult(executed=False) with `source`
    explaining why whenever the command is refused, the toolchain isn't
    installed, or execution is off; every caller then falls back to the
    script's written `output`.
    """
    if cfg.mode == "off":
        return RunResult(source="scripted", reason="execution disabled (mode=off)")
    activation = activation_request(cmd) if workspace is not None else None
    if workspace is not None and activation is not None:
        return _activation_step(activation, workspace)
    prepared = _prepare_plan(files, cmd, cfg, workspace)
    if isinstance(prepared, RunResult):
        return prepared
    plan, toolchain, version = prepared

    if workspace is not None:
        return _execute_in_workspace(files, cmd, cfg, workspace, plan, toolchain, version)

    key = _hash_key(files, cmd, plan.language.name, plan.phase, version)
    if cfg.use_cache:
        cached = _load_cache(cfg, key)
        if cached is not None:
            return cached

    work = Path(tempfile.mkdtemp(prefix="ctvg_run_"))
    try:
        work_resolved = work.resolve()
        for name, content in files.items():
            dest = (work / name).resolve()
            if work_resolved not in dest.parents and dest != work_resolved:
                continue  # refuse to write outside the sandbox dir
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        result = _run_plan(plan, toolchain, work, cfg)
        if cfg.use_cache and not result.timed_out:
            _save_cache(cfg, key, result)
        return result
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _activation_step(activation: tuple[str, str], ws: Workspace) -> RunResult:
    """`source .venv/bin/activate` / `deactivate`: a state change, never cached
    (it is cheap, and a cached replay of the steps around it must still set the
    same state, so it runs every time)."""
    kind, name = activation
    error = ws.deactivate() if kind == "deactivate" else ws.activate(name)
    if error:
        return RunResult(stderr=error + "\n", exit_code=1, executed=True, source="executed")
    return RunResult(executed=True, source="executed")


def _prepare_plan(files: dict, cmd: str, cfg: RunnerConfig, workspace: Workspace | None):
    """Resolve, gate and find a toolchain for `cmd`: (plan, toolchain,
    version), or the RunResult explaining why it can't run."""
    if workspace is not None:
        plan, reason = languages.resolve_command(
            cmd,
            files,
            extra_bins=workspace.bins,
            bins_language=workspace.language,
        )
    else:
        plan, reason = languages.resolve_command(cmd, files)
    if plan is None:
        return RunResult(source="refused", reason=reason)

    allow = workspace.allow if workspace is not None else frozenset()
    ok, reason = gate_source(files, allow_unsafe=cfg.allow_unsafe, allow=allow)
    if not ok:
        return RunResult(source="refused", reason=reason, language=plan.language.name)

    if workspace is not None:
        toolchain, version = toolchain_for(plan, workspace.python, workspace.path)
    else:
        # Container runs are for plain file launches; a stack workspace's venv
        # and bins live on the host.
        toolchain, version = toolchain_for(plan, containers=True)
    if toolchain is None:
        wanted = (
            " ".join(plan.toolchain.launchers[0])
            if plan.toolchain.passthrough
            else plan.toolchain.program
        )
        hint = ""
        if workspace is None and any(t.image for t in plan.language.toolchains):
            hint = " and no usable Docker image (is Docker running?)"
        return RunResult(
            source="unavailable",
            language=plan.language.name,
            reason=f"no {plan.language.name} toolchain on PATH (looked for {wanted!r}){hint}",
        )
    return plan, toolchain, version


def _execute_in_workspace(
    files: dict,
    cmd: str,
    cfg: RunnerConfig,
    ws: Workspace,
    plan: languages.CommandPlan,
    toolchain: languages.Toolchain,
    version: str,
) -> RunResult:
    """One step of a stateful run. A hit needs both the cached output and the
    snapshot of the state it produced; anything less re-runs the step."""
    key = ws.step_key(files, cmd, f"{plan.language.name}|{version}|r{RUNNER_VERSION}")
    # While a server runs, the work dir belongs to it: never restore a snapshot
    # under it, and never cache a result that may depend on it.
    use_cache = cfg.use_cache and not ws.serving
    if use_cache and ws.snapshot_path(key).exists():
        cached = _load_cache(cfg, key)
        if cached is not None:
            ws.skip_to(key, cached.files, files)
            return cached

    ws.prepare(files)
    result = _run_plan(plan, toolchain, ws.root, cfg, ws)
    result = replace(result, files=ws.collect(files))
    cacheable = use_cache and not result.timed_out
    ws.commit(key, snapshot=cacheable)
    if cacheable:
        _save_cache(cfg, key, result)
    return result


def _launch_spec(
    plan: languages.CommandPlan, toolchain: languages.Toolchain, work: Path, ws: Workspace | None
):
    """(template mapping, env, resolved program) for launching `plan`."""
    if toolchain.container:
        return _container_spec(plan, toolchain)
    exe = work / _exe_name(plan.artifact)
    python = (ws.python if ws is not None else None) or sys.executable
    mapping = {
        "{python}": python,
        "{file}": plan.target,
        "{stem}": os.path.splitext(os.path.basename(plan.target))[0],
        "{exe}": str(exe),
        "{work}": str(work),
        "{toolcache}": str(TOOLCHAIN_CACHE_DIR),
    }
    env = _build_env(work, toolchain, ws)
    resolved = (
        _resolve_program(
            toolchain,
            python,
            ws.path if ws is not None else None,
        )
        or toolchain.program
    )
    TOOLCHAIN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return mapping, env, resolved


#: Where a container sees the work dir and the shared toolchain cache.
_CONTAINER_WORK = "/work"
_CONTAINER_TOOLCACHE = "/toolcache"


def _container_spec(plan: languages.CommandPlan, toolchain: languages.Toolchain):
    """`_launch_spec` for a container run: paths as the container sees them,
    the environment the program inside gets, and the program by bare name
    (the image's own PATH finds it)."""
    mapping = {
        "{file}": plan.target,
        "{stem}": os.path.splitext(os.path.basename(plan.target))[0],
        "{exe}": f"{_CONTAINER_WORK}/{plan.artifact or 'program'}",
        "{work}": _CONTAINER_WORK,
        "{toolcache}": _CONTAINER_TOOLCACHE,
    }
    env = {
        "HOME": _CONTAINER_WORK,
        "TMPDIR": _CONTAINER_WORK,
        "LC_ALL": "C.UTF-8",
        "LANG": "C.UTF-8",
    }
    for key, value in toolchain.env:
        if value:
            env[key] = value.replace("{work}", _CONTAINER_WORK).replace(
                "{toolcache}", _CONTAINER_TOOLCACHE
            )
    TOOLCHAIN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return mapping, env, toolchain.program


def _container_argv(
    toolchain: languages.Toolchain, argv: list[str], work: Path, env: dict, name: str
) -> list[str]:
    """`docker run` around `argv`: no network, capped memory and processes,
    the host user's uid (so the work dir stays deletable), only the work dir
    and the toolchain cache mounted."""
    cmd = [
        _docker() or "docker",
        "run",
        "--rm",
        "--init",
        "--name",
        name,
        "--network",
        "none",
        "--memory",
        "1g",
        "--pids-limit",
        "256",
        "-v",
        f"{work}:{_CONTAINER_WORK}",
        "-v",
        f"{TOOLCHAIN_CACHE_DIR}:{_CONTAINER_TOOLCACHE}",
        "-w",
        _CONTAINER_WORK,
    ]
    if os.path.basename(cmd[0]).startswith("podman"):
        # Rootless podman maps --user through subuids; keep-id makes the
        # container user the host user, so the work dir stays writable.
        cmd += ["--userns=keep-id"]
    elif sys.platform != "win32" and not _rootless_docker():
        # Docker Desktop on Windows needs no --user; it has no host uid to map.
        cmd += ["--user", f"{os.getuid()}:{os.getgid()}"]
    for key, value in env.items():
        cmd += ["-e", f"{key}={value}"]
    return [*cmd, toolchain.image, *argv]


def _spawn_tool(
    toolchain: languages.Toolchain,
    argv: list[str],
    work: Path,
    env: dict,
    timeout: float,
    *,
    merge: bool = False,
):
    """`_spawn`, through `docker run` when the toolchain lives in a container.
    Killing the docker CLI on a timeout does not stop its container, so a
    timed-out container is removed by name."""
    if not toolchain.container:
        return _spawn(argv, work, env, timeout, merge=merge)
    name = f"scribeo-run-{os.getpid()}-{time.monotonic_ns()}"
    wrapped = _container_argv(toolchain, argv, work, env, name)
    result = _spawn(wrapped, work, _docker_client_env(), timeout, merge=merge)
    if result[3]:
        subprocess.run(
            [_docker() or "docker", "rm", "-f", name],
            capture_output=True,
            check=False,
            env=_docker_client_env(),
        )
    return result


def _run_plan(
    plan: languages.CommandPlan,
    toolchain: languages.Toolchain,
    work: Path,
    cfg: RunnerConfig,
    ws: Workspace | None = None,
) -> RunResult:
    """Compile (when the language has a compile pass) and run, in `work`."""
    mapping, env, resolved = _launch_spec(plan, toolchain, work, ws)

    t0 = time.monotonic()

    # ---- compile pass, when the language has one ----
    if toolchain.compile:
        argv = _substitute(toolchain.compile, mapping, toolchain.program, resolved)
        c_out, c_err, c_code, c_timed = _spawn_tool(
            toolchain, argv, work, env, cfg.compile_timeout_s
        )
        if plan.phase == languages.PHASE_COMPILE or c_code != 0 or c_timed:
            # A compile step shows the compiler's own diagnostics; a failed
            # compile in any phase shows them too — that's the real output.
            return _finish(
                c_out,
                c_err,
                c_code,
                c_timed,
                work,
                plan.language.name,
                time.monotonic() - t0,
            )

    # ---- run pass ----
    # A launcher that compiles on the way in (`go run`, `java` in source
    # mode) needs a build budget, not the budget for interpreted code.
    budget = toolchain.build_timeout_s or cfg.timeout_s
    argv = _substitute(toolchain.run, mapping, toolchain.program, resolved, plan.args)
    stdout, stderr, exit_code, timed_out = _spawn_tool(
        toolchain, argv, work, env, budget, merge=toolchain.passthrough
    )
    if toolchain.passthrough:
        # NO_COLOR is set, but not every tool honours it; colour codes would
        # print as garbage in the terminal panel.
        stdout, stderr = normalize.strip_ansi(stdout), normalize.strip_ansi(stderr)
    return _finish(
        stdout,
        stderr,
        exit_code,
        timed_out,
        work,
        plan.language.name,
        time.monotonic() - t0,
    )


# ---------------------------------------------------------------------------
# Server steps: serve / request / stop
# ---------------------------------------------------------------------------


def run_step(
    step: dict,
    files: dict,
    cfg: RunnerConfig = DEFAULT_CONFIG,
    *,
    workspace: Workspace | None = None,
) -> RunResult:
    """Execute any terminal step (`run`, `serve`, `request`, `stop`)."""
    if cfg.mode == "off":
        return RunResult(source="scripted", reason="execution disabled (mode=off)")
    action = step.get("action", "run")
    if step.get("prompt") or step.get("interactive"):
        # A debugger/REPL session needs a person at the keyboard; its
        # transcript is recorded by the author (see Step.prompt).
        return RunResult(source="scripted", reason="interactive session: recorded transcript")
    if action == "serve":
        return serve(
            files, (step.get("cmd") or "").strip(), cfg, workspace, ready=step.get("ready") or ""
        )
    if action == "request":
        return request(files, step, cfg, workspace)
    if action == "stop":
        return stop(files, workspace)
    if action == "browser":
        return browse(files, step, cfg, workspace)
    return execute(files, (step.get("cmd") or "").strip(), cfg, workspace=workspace)


def serve(
    files: dict, cmd: str, cfg: RunnerConfig, ws: Workspace | None, *, ready: str = ""
) -> RunResult:
    """Start a dev server in the workspace and wait until it says it's up.
    The output is what it printed on the way up."""
    if ws is None:
        return RunResult(source="refused", reason='a serve step needs "workspace" (or a stack)')
    if ws.serving:
        return RunResult(
            source="refused", reason="a server is already running — add a stop step first"
        )
    prepared = _prepare_plan(files, cmd, cfg, ws)
    if isinstance(prepared, RunResult):
        return prepared
    plan, toolchain, _version = prepared
    if toolchain.compile:
        return RunResult(
            source="refused", reason=f"{plan.language.name} must be built before serve"
        )

    ws.prepare(files)
    mapping, env, resolved = _launch_spec(plan, toolchain, ws.root, ws)
    env["PYTHONUNBUFFERED"] = "1"  # a server's log reaches us as it happens
    argv = _substitute(toolchain.run, mapping, toolchain.program, resolved, plan.args)
    t0 = time.monotonic()
    srv = Server(argv, ws.root, env, ready or ws.ready)
    srv.start()
    up = srv.wait_ready(cfg.serve_timeout_s)
    out = srv.take_output()
    exit_code = 0
    if up:
        ws.server = srv
    else:
        lingering = srv.alive
        out += srv.stop(grace=1.0)
        if lingering:
            out += f"[server did not report ready within {cfg.serve_timeout_s:g}s]\n"
        exit_code = srv.proc.returncode if srv.proc and srv.proc.returncode else 1
    ws.advance({"serve": cmd})
    result = _finish(
        normalize.strip_ansi(out),
        "",
        exit_code,
        False,
        ws.root,
        plan.language.name,
        time.monotonic() - t0,
    )
    return replace(result, files=ws.collect(files))


def request(files: dict, step: dict, cfg: RunnerConfig, ws: Workspace | None) -> RunResult:
    """Send the step's HTTP request to the running server; the output is the
    response body (status line first when the step asks for it)."""
    if ws is None or ws.server is None:
        return RunResult(source="refused", reason="no server is running — add a serve step first")
    srv = ws.server
    failed = _refresh_server(files, cfg, ws)
    if failed is not None:
        return failed

    path = urllib.parse.urlsplit(sm.request_url(step))
    target = (
        srv.base_url.rstrip("/") + (path.path or "/") + (f"?{path.query}" if path.query else "")
    )
    method = (step.get("method") or "GET").upper()
    headers = dict(step.get("headers") or {})
    body = step.get("body")
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body).encode()
        headers.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        data = body.encode()
    req = urllib.request.Request(target, data=data, method=method, headers=headers)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({})
    )  # localhost only, no proxy
    t0 = time.monotonic()
    try:
        with opener.open(req, timeout=cfg.timeout_s) as resp:
            code, reason, raw = resp.status, resp.reason, resp.read()
    except urllib.error.HTTPError as exc:
        code, reason, raw = exc.code, exc.reason, exc.read()
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return RunResult(
            stdout="",
            stderr=f"curl: (7) Failed to connect: {reason}\n",
            exit_code=7,
            executed=True,
            source="executed",
        )
    text = raw.decode("utf-8", "replace")
    if text and not text.endswith("\n"):
        text += "\n"  # curl leaves none; the next prompt would share the line
    out = (f"HTTP/1.1 {code} {reason}\n" if step.get("status") else "") + text
    srv.take_output(settle=0.15)  # its access-log line belongs to the server
    ws.advance({"request": [method, target, data.decode() if data else None]})
    return RunResult(
        stdout=out,
        exit_code=0,
        executed=True,
        source="executed",
        duration_s=time.monotonic() - t0,
        files=ws.collect(files),
    )


def _refresh_server(files: dict, cfg: RunnerConfig, ws: Workspace) -> RunResult | None:
    """Sync the lesson's files; if any changed (or the server died), restart
    it the way a dev server's reloader would. A RunResult means it failed."""
    srv = ws.server
    assert srv is not None
    if ws.sync(files) or not srv.alive:
        srv.stop(grace=1.0)
        srv.start()
        if not srv.wait_ready(cfg.serve_timeout_s):
            return RunResult(
                stdout="",
                stderr=srv.take_output(),
                exit_code=7,
                executed=True,
                source="executed",
                reason="server failed to restart",
            )
    srv.take_output(settle=0.0)  # the restart's own log is not this step's output
    return None


def browse(files: dict, step: dict, cfg: RunnerConfig, ws: Workspace | None) -> RunResult:
    """Open the step's page on the running server, do its actions, screenshot
    after each. The output is the page's visible text at the end — what the
    validator compares — and the shots are what the video shows."""
    if ws is None or ws.server is None:
        return RunResult(source="refused", reason="no server is running — add a serve step first")
    ok, why = browser_mod.available()
    if not ok:
        return RunResult(source="unavailable", reason=why)
    bad = browser_mod.validate_actions(step.get("do"))
    if bad:
        return RunResult(source="refused", reason=bad)
    failed = _refresh_server(files, cfg, ws)
    if failed is not None:
        return failed

    actions = step.get("do") or []
    path = urllib.parse.urlsplit(sm.request_url(step))
    page = (path.path or "/") + (f"?{path.query}" if path.query else "")
    # Everything that could change the picture: the run so far (ws.chain),
    # the code, the page, the actions, the capture settings.
    authored = {k: v for k, v in files.items() if v and ws.generated.get(k) != v}
    key = (
        "br-"
        + hashlib.sha1(
            json.dumps(
                {
                    "chain": ws.chain,
                    "files": sorted(authored.items()),
                    "page": page,
                    "do": actions,
                    "animate": bool(step.get("animate")),
                    "viewport": browser_mod.VIEWPORT,
                    "scale": browser_mod.SCALE,
                    "v": RUNNER_VERSION,
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        ).hexdigest()[:20]
    )
    out_dir = BROWSER_CACHE_DIR / key
    meta = out_dir / "meta.json"
    ws.advance({"browser": key})
    if cfg.use_cache and meta.exists():
        raw = json.loads(meta.read_text(encoding="utf-8"))
        return RunResult(
            stdout=raw["text"], executed=False, source="cached", shots=tuple(raw["shots"])
        )

    if ws.browser is None:
        ws.browser = browser_mod.Browser()
    t0 = time.monotonic()
    try:
        shots, text = ws.browser.shoot(
            ws.server.base_url.rstrip("/") + page,
            actions,
            out_dir,
            animate=bool(step.get("animate")),
        )
    except browser_mod.BrowserError as exc:
        return RunResult(
            stdout="",
            stderr=f"browser: {exc}\n",
            exit_code=1,
            executed=True,
            source="executed",
            reason=str(exc),
        )
    text = "\n".join(line.rstrip() for line in text.splitlines()).strip() + "\n"
    shot_dicts = tuple(
        {"path": sh.path, "action": sh.action, "cursor": list(sh.cursor) if sh.cursor else None}
        for sh in shots
    )
    if cfg.use_cache:
        meta.write_text(json.dumps({"text": text, "shots": shot_dicts}), encoding="utf-8")
    return RunResult(
        stdout=text,
        exit_code=0,
        executed=True,
        source="executed",
        duration_s=time.monotonic() - t0,
        shots=shot_dicts,
    )


def stop(files: dict, ws: Workspace | None) -> RunResult:
    """Ctrl+C the running server; the output is its own shutdown log."""
    if ws is None or ws.server is None:
        return RunResult(source="refused", reason="no server is running to stop")
    out = ws.server.stop()
    ws.server = None
    ws.advance({"stop": True})
    return RunResult(
        stdout=normalize.strip_ansi(_scrub_paths(out, ws.root)),
        exit_code=0,
        executed=True,
        source="executed",
        files=ws.collect(files),
    )


def display_output(result: RunResult) -> str:
    """What the terminal panel shows for a real run: stdout on success; stdout
    plus a condensed traceback on failure; the timeout notice on a timeout."""
    if result.timed_out:
        return result.stderr
    if result.exit_code == 0:
        return result.stdout
    return condense_traceback(result.stdout + result.stderr)


def _finish(stdout, stderr, exit_code, timed_out, work, language, duration) -> RunResult:
    return RunResult(
        stdout=_scrub_paths(str(stdout), work),
        stderr=_scrub_paths(str(stderr), work),
        exit_code=exit_code,
        timed_out=timed_out,
        executed=True,
        source="executed",
        duration_s=duration,
        language=language,
    )


# Any source extension we might launch, for scrubbing absolute paths out of
# compiler and runtime diagnostics.
_SOURCE_EXTS = "|".join(
    sorted(
        {ext.lstrip(".") for lang in languages.LANGUAGES for ext in lang.exts},
        key=len,
        reverse=True,
    )
)
_PY_FRAME = re.compile(r'File "[^"]*[\\/]([^\\/"]+\.py)"')
# Anchored so it only takes a path that *starts* there: inside a relative
# `shop/migrations/0001_initial.py` the `/migrations/...` tail is not absolute,
# and in `https://vite.dev/x.html` the `//vite.dev/...` part is a URL.
_ANY_PATH = re.compile(
    rf'(?<![\w.~:/-])(?:[A-Za-z]:)?(?:[\\/][^\s:"\'()]+)+[\\/]([^\s:"\'()\\/]+\.(?:{_SOURCE_EXTS}))'
)


def _scrub_paths(text: str, work: Path) -> str:
    """Strip the throwaway directory out of diagnostics so the terminal shows
    `main.go:7` the way a viewer's own would, not a temp path nobody can read."""
    if not text:
        return text
    work_str = str(work)
    text = text.replace(work_str + os.sep, "").replace(work_str, "")
    if os.sep != "/":
        text = text.replace(work_str.replace(os.sep, "/") + "/", "")
    # Python tracebacks first (their quoting is specific), then any other
    # absolute path that still leaks a source file — resolved symlinks on macOS,
    # gcc's own `/tmp/...` echo.
    text = _PY_FRAME.sub(r'File "\1"', text)
    return _ANY_PATH.sub(r"\1", text)


def condense_traceback(stderr: str, *, max_frames: int = 1) -> str:
    """Keep the header, the last `max_frames` frame(s), and the final
    ExceptionType: message line. Replace the dropped middle with a marker."""
    lines = stderr.splitlines()
    if not lines or not lines[0].startswith("Traceback"):
        return stderr
    frame_starts = [i for i, ln in enumerate(lines) if ln.strip().startswith("File ")]
    if len(frame_starts) <= max_frames:
        return stderr
    keep_from = frame_starts[-max_frames]
    dropped = len(frame_starts) - max_frames
    out = [lines[0], f"  ... {dropped} more frame(s) ...", *lines[keep_from:]]
    return "\n".join(out)


def wrap_lines(text: str, width: int, *, max_lines: int | None = None) -> list[str]:
    """Hard-wrap terminal text with a continuation indent; truncate the
    middle with an explicit marker rather than silently clipping."""
    out: list[str] = []
    for raw in (text or "").splitlines() or [""]:
        wrapped = textwrap.wrap(
            raw,
            width=width,
            subsequent_indent="  ",
            drop_whitespace=False,
            break_long_words=True,
            break_on_hyphens=False,
        ) or [""]
        out.extend(wrapped)
    if max_lines is not None and len(out) > max_lines:
        head = out[: max(1, max_lines - 2)]
        omitted = len(out) - len(head) - 1
        out = [*head, f"… {omitted} more line(s) …", out[-1]]
    return out
