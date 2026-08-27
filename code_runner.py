"""Real Python execution for `run` steps.

The core fix for "terminal shows answers for code that isn't implemented yet":
instead of trusting the LLM-authored `output` string, actually run the
accumulated files and use the real stdout/stderr. A nonzero exit is shown as a
real (path-scrubbed, condensed) traceback — that's a legitimate teaching
moment, not a build failure.

Security model (mode="local"): no shell, no shell metacharacters, a hard
command allowlist (only `python <file-that-was-typed>`), a static AST gate
that refuses network/subprocess/filesystem-write/eval before anything runs, a
scrubbed environment, a throwaway temp cwd, and a wall-clock timeout. This is
NOT a sandbox — sufficiently indirect code can defeat a static filter. Treat it
as "I would have run this snippet by hand anyway", which for a tutorial you
are personally authoring is normally true. Untrusted topics should use a real
container (not implemented here).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import textwrap
import time
from dataclasses import dataclass
from pathlib import Path

from paths import RUNS_CACHE_DIR

RUNNER_VERSION = 1
# Shared, content-hashed run cache — see paths.py for the repo layout.
CACHE_DIR = str(RUNS_CACHE_DIR)

_DENIED_IMPORTS = {
    "subprocess", "socket", "ctypes", "shutil", "multiprocessing", "urllib",
    "http", "requests", "webbrowser", "importlib", "winreg", "pty", "signal",
    "pickle",
}
_DENIED_CALLS = {
    ("os", "system"), ("os", "popen"), ("os", "remove"), ("os", "unlink"),
    ("os", "rmdir"), ("os", "kill"), ("os", "execv"), ("os", "execve"),
}
_DENIED_BARE_CALLS = {"eval", "exec", "compile", "__import__", "input"}


@dataclass(frozen=True)
class RunResult:
    stdout: str = ""
    stderr: str = ""
    exit_code: int = 0
    timed_out: bool = False
    executed: bool = False
    source: str = "scripted"  # "executed" | "cached" | "scripted" | "refused"
    reason: str = ""
    duration_s: float = 0.0


@dataclass(frozen=True)
class RunnerConfig:
    mode: str = "local"  # "off" | "local"
    timeout_s: float = 10.0
    cache_dir: str = CACHE_DIR
    use_cache: bool = True
    allow_unsafe: bool = False


def parse_python_cmd(cmd: str) -> str | None:
    """Return the target .py filename if `cmd` is exactly `python(3)/py <file>`,
    else None. Rejected before shlex if it contains shell metacharacters."""
    if not cmd or re.search(r"[|&;<>$`]", cmd):
        return None
    try:
        parts = shlex.split(cmd, posix=(os.name != "nt"))
    except ValueError:
        return None
    if len(parts) != 2:
        return None
    interpreter, target = parts
    if interpreter not in ("python", "python3", "py"):
        return None
    if not target.endswith(".py") or target.startswith("-") or ".." in target or os.path.isabs(target):
        return None
    return target


def gate_command(cmd: str, files) -> tuple[bool, str]:
    target = parse_python_cmd(cmd)
    if target is None:
        return False, f"command {cmd!r} is not a recognized `python <file>` invocation"
    if target not in files:
        return False, f"{target!r} is not one of the script's files"
    return True, ""


def _check_source(source: str) -> str | None:
    """Returns a refusal reason, or None if the source passes the static gate."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return f"could not parse source to safety-check it: {exc}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top in _DENIED_IMPORTS:
                    return f"import of {top!r} is not allowed in executed code"
        elif isinstance(node, ast.ImportFrom):
            top = (node.module or "").split(".")[0]
            if top in _DENIED_IMPORTS:
                return f"import of {top!r} is not allowed in executed code"
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name) and func.id in _DENIED_BARE_CALLS:
                return f"call to {func.id}() is not allowed in executed code"
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
                if (func.value.id, func.attr) in _DENIED_CALLS:
                    return f"call to {func.value.id}.{func.attr}() is not allowed in executed code"
            if isinstance(func, ast.Name) and func.id == "open":
                for kw in node.keywords:
                    if kw.arg == "mode" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        if any(c in kw.value.value for c in "wax+"):
                            return "open() in a write mode is not allowed in executed code"
                if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
                    if any(c in node.args[1].value for c in "wax+"):
                        return "open() in a write mode is not allowed in executed code"
    return None


def gate_source(files: dict, *, allow_unsafe: bool = False) -> tuple[bool, str]:
    if allow_unsafe:
        return True, ""
    for name, content in files.items():
        if not name.endswith(".py"):
            continue
        reason = _check_source(content)
        if reason:
            return False, f"{name}: {reason}"
    return True, ""


def _hash_key(files: dict, cmd: str) -> str:
    payload = json.dumps(
        {"files": sorted(files.items()), "cmd": cmd, "py": sys.version, "v": RUNNER_VERSION},
        sort_keys=True, ensure_ascii=False,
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
        json.dump({
            "stdout": result.stdout, "stderr": result.stderr, "exit_code": result.exit_code,
            "timed_out": result.timed_out, "executed": result.executed,
            "reason": result.reason, "duration_s": result.duration_s,
        }, f)


def execute(files: dict, cmd: str, cfg: RunnerConfig = RunnerConfig()) -> RunResult:
    """Run `cmd` (must be `python <file-in-files>`) against a snapshot of
    `files` materialized into a throwaway temp directory. Falls back to a
    RunResult(executed=False, source="refused"/"off", ...) whenever the
    command or source doesn't pass the safety gates."""
    if cfg.mode == "off":
        return RunResult(source="scripted", reason="execution disabled (mode=off)")

    ok, reason = gate_command(cmd, files)
    if not ok:
        return RunResult(source="refused", reason=reason)

    ok, reason = gate_source(files, allow_unsafe=cfg.allow_unsafe)
    if not ok:
        return RunResult(source="refused", reason=reason)

    key = _hash_key(files, cmd)
    if cfg.use_cache:
        cached = _load_cache(cfg, key)
        if cached is not None:
            return cached

    target = parse_python_cmd(cmd)
    assert target is not None  # already validated by gate_command above
    work = Path(tempfile.mkdtemp(prefix="ctvg_run_"))
    try:
        for name, content in files.items():
            dest = (work / name).resolve()
            if work.resolve() not in dest.parents and dest != work.resolve():
                continue  # refuse to write outside the sandbox dir
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

        env = {
            "PATH": os.environ.get("PATH", ""),
            "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
            "PATHEXT": os.environ.get("PATHEXT", ""),
            "TEMP": str(work), "TMP": str(work),
            "PYTHONIOENCODING": "utf-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONUTF8": "1",
        }

        t0 = time.monotonic()
        timed_out = False
        try:
            proc = subprocess.run(
                [sys.executable, "-E", "-s", "-B", str(work / target)],
                cwd=work, env=env, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=cfg.timeout_s,
                stdin=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
            )
            stdout, stderr, exit_code = proc.stdout, proc.stderr, proc.returncode
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout = str(exc.stdout or "")
            stderr = str(exc.stderr or "") + f"\n[timed out after {cfg.timeout_s}s]"
            exit_code = -1
        duration = time.monotonic() - t0

        stdout = _scrub_paths(str(stdout), work)
        stderr = _scrub_paths(str(stderr), work)

        result = RunResult(
            stdout=stdout, stderr=stderr, exit_code=exit_code, timed_out=timed_out,
            executed=True, source="executed", duration_s=duration,
        )
        if cfg.use_cache:
            _save_cache(cfg, key, result)
        return result
    finally:
        import shutil as _shutil
        _shutil.rmtree(work, ignore_errors=True)


def _scrub_paths(text: str, work: Path) -> str:
    if not text:
        return text
    work_str = str(work)
    text = text.replace(work_str + os.sep, "").replace(work_str, "")
    # Also strip any other temp-dir prefix that might leak (e.g. resolved symlinks)
    text = re.sub(r'File "[^"]*[\\/]([^\\/"]+\.py)"', r'File "\1"', text)
    return text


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
            raw, width=width, subsequent_indent="  ",
            drop_whitespace=False, break_long_words=True, break_on_hyphens=False,
        ) or [""]
        out.extend(wrapped)
    if max_lines is not None and len(out) > max_lines:
        head = out[: max(1, max_lines - 2)]
        omitted = len(out) - len(head) - 1
        out = [*head, f"… {omitted} more line(s) …", out[-1]]
    return out


import re  # placed after use sites above for readability; safe at module load
