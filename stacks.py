"""Stacks: what a language or framework needs, as data.

A script opts in with

    "workspace": {"stack": "django", "version": "5.1"}

and `stacks/django.toml` says the rest: which language it is, which packages
to install, which files to keep out of the explorer, which output noise to
ignore, and how a dev server announces it is ready. Adding Flask, Rails or
Spring is a new TOML file; the engine never learns a framework's name.

## Environments, built once

Packages go into an environment under `.cache/envs/`, keyed by the stack, the
version and the package list, and shared by every script on that stack:

* **Python** — a venv made with `uv` (falls back to `python -m venv` + pip when
  uv is absent). uv links packages from its global cache, so a second stack
  that shares packages costs almost no disk or time.
* **JavaScript** — one `node_modules`, linked into each workspace.
* **Go / Rust** — nothing to build; their module caches already live in the
  shared toolchain cache.

Building needs the network once. After that, renders run offline.

## Every CLI a stack installs is a tool

`uvicorn`, `django-admin`, `flask`, `vitest`, `tsc` … whatever lands in the
environment's `bin` directory may be used as a `run` command in that stack's
workspace (`languages.resolve_command(extra_bins=...)`). Nothing outside that
directory gains that right.

TOML fields (all optional except `language`)::

    extends     = "python"           # inherit, then override / extend
    language    = "python"           # registry language name
    description = "..."
    version     = "5.1"              # default for {version}
    packages    = ["django=={version}"]
    env         = { KEY = "value" }   # "" unsets (e.g. VIRTUAL_ENV, for uv)
    ignore      = ["*.sqlite3"]      # globs hidden from the explorer
    normalize   = ['regex', ...]     # extra compare-noise rules
    allow       = ["importlib"]      # safety-gate exemptions (imports/calls,
                                     # or a pattern gate's reason text)
    ready       = 'regex'            # dev server's "I'm up" line (serve steps)
    notes       = "..."              # authoring notes for gen_script's prompt
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from paths import ENVS_CACHE_DIR, STACKS_DIR, TOOLCHAIN_CACHE_DIR

# Bumped when the environment layout or build recipe changes.
ENV_VERSION = 1

_LIST_FIELDS = ("packages", "ignore", "normalize", "allow")
_SCALAR_FIELDS = ("language", "description", "version", "ready", "notes")


@dataclass(frozen=True)
class Stack:
    name: str
    language: str
    description: str = ""
    version: str = ""
    packages: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    ignore: tuple[str, ...] = ()
    normalize: tuple[str, ...] = ()
    allow: tuple[str, ...] = ()
    ready: str = ""
    notes: str = ""

    def resolved_packages(self, version: str = "") -> tuple[str, ...]:
        v = version or self.version
        return tuple(p.replace("{version}", v) for p in self.packages)


@dataclass(frozen=True)
class StackEnv:
    """A built environment, ready to run commands in."""

    stack: Stack
    version: str
    root: Path
    python: str | None = None
    bin_dirs: tuple[Path, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    #: workspace entry name -> directory it links to (`node_modules`)
    links: tuple[tuple[str, Path], ...] = ()
    bins: frozenset[str] = field(default_factory=frozenset)


class StackError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def available(stacks_dir: Path = STACKS_DIR) -> list[str]:
    return sorted(p.stem for p in Path(stacks_dir).glob("*.toml"))


def load(name: str, stacks_dir: Path = STACKS_DIR, _seen: tuple[str, ...] = ()) -> Stack:
    """Read `stacks/<name>.toml`, resolving `extends`: list fields append to
    the parent's, scalars and env keys override it."""
    if name in _seen:
        raise StackError(f"stack {name!r} extends itself ({' -> '.join((*_seen, name))})")
    path = Path(stacks_dir) / f"{name}.toml"
    if not path.is_file():
        known = ", ".join(available(stacks_dir)) or "none"
        raise StackError(f"unknown stack {name!r} (known: {known})")
    raw = tomllib.loads(path.read_text(encoding="utf-8"))

    parent_name = raw.get("extends")
    base = load(parent_name, stacks_dir, (*_seen, name)) if parent_name else None

    values: dict = {}
    for key in _SCALAR_FIELDS:
        values[key] = str(raw.get(key, getattr(base, key) if base else ""))
    for key in _LIST_FIELDS:
        inherited = getattr(base, key) if base else ()
        values[key] = (*inherited, *(str(x) for x in raw.get(key, [])))
    env = dict(base.env) if base else {}
    env.update({str(k): str(v) for k, v in (raw.get("env") or {}).items()})
    values["env"] = tuple(sorted(env.items()))

    if not values["language"]:
        raise StackError(f"stack {name!r} names no language")
    return Stack(name=name, **values)


def from_script(data: dict) -> tuple[Stack, str] | None:
    """The (stack, version) a script asks for, or None for a plain workspace."""
    ws = data.get("workspace")
    if not isinstance(ws, dict) or not ws.get("stack"):
        return None
    stack = load(str(ws["stack"]))
    return stack, str(ws.get("version") or stack.version)


# ---------------------------------------------------------------------------
# Environments
# ---------------------------------------------------------------------------


def env_key(stack: Stack, version: str) -> str:
    payload = json.dumps(
        {
            "language": stack.language,
            "packages": stack.resolved_packages(version),
            "python": sys.version.split()[0] if stack.language == "python" else "",
            "v": ENV_VERSION,
        },
        sort_keys=True,
    )
    return hashlib.sha1(payload.encode()).hexdigest()[:12]


def _run(argv: list[str], cwd: Path | None = None, env: dict | None = None) -> None:
    proc = subprocess.run(
        argv,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
    )
    if proc.returncode != 0:
        tail = (proc.stdout + proc.stderr).strip()[-1500:]
        raise StackError(f"`{' '.join(argv)}` failed ({proc.returncode}):\n{tail}")


def _executables(dirs: tuple[Path, ...]) -> frozenset[str]:
    names = set()
    for d in dirs:
        if not d.is_dir():
            continue
        for p in d.iterdir():
            name = p.name
            if os.name == "nt":
                stem, ext = os.path.splitext(name)
                if ext.lower() not in (".exe", ".cmd", ".bat"):
                    continue
                name = stem
            elif not (p.is_file() and os.access(p, os.X_OK)):
                continue
            if name.startswith(("activate", "deactivate")):
                continue
            names.add(name)
    return frozenset(names)


def ensure_env(stack: Stack, version: str = "", *, log=print) -> StackEnv:
    """Build the stack's environment if this machine doesn't have it yet."""
    version = version or stack.version
    root = ENVS_CACHE_DIR / f"{stack.name}-{env_key(stack, version)}"
    ready = root / ".ready"
    packages = stack.resolved_packages(version)

    if stack.language == "python":
        venv = root / "venv"
        bindir = venv / ("Scripts" if os.name == "nt" else "bin")
        python = bindir / ("python.exe" if os.name == "nt" else "python")
        if not ready.exists():
            log(
                f"[stack] building {stack.name} {version} env ({len(packages)} package(s)) — once per machine"
            )
            shutil.rmtree(root, ignore_errors=True)
            root.mkdir(parents=True)
            uv = shutil.which("uv")
            # The parent's VIRTUAL_ENV (set by `uv run`) must not steer uv.
            env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
            if uv:
                _run([uv, "venv", "--quiet", "--python", sys.executable, str(venv)], env=env)
                if packages:
                    _run(
                        [uv, "pip", "install", "--quiet", "--python", str(python), *packages],
                        env=env,
                    )
            else:
                _run([sys.executable, "-m", "venv", str(venv)])
                if packages:
                    _run([str(python), "-m", "pip", "install", "--quiet", *packages])
            ready.write_text(json.dumps(packages), encoding="utf-8")
        dirs = (bindir,)
        return StackEnv(
            stack,
            version,
            root,
            python=str(python),
            bin_dirs=dirs,
            env=(("VIRTUAL_ENV", str(venv)), *stack.env),
            bins=_executables(dirs),
        )

    if stack.language in ("javascript", "typescript", "tsx"):
        modules = root / "node_modules"
        if packages and not ready.exists():
            npm = shutil.which("npm")
            if not npm:
                raise StackError(f"stack {stack.name!r} needs npm, which is not on PATH")
            log(f"[stack] installing {stack.name} {version} packages — once per machine")
            shutil.rmtree(root, ignore_errors=True)
            root.mkdir(parents=True)
            (root / "package.json").write_text(
                '{"name": "ctvg-stack", "private": true}\n', encoding="utf-8"
            )
            env = dict(os.environ, npm_config_cache=str(TOOLCHAIN_CACHE_DIR / "npm"))
            _run(
                [npm, "install", "--no-audit", "--no-fund", "--loglevel=error", *packages],
                cwd=root,
                env=env,
            )
            ready.write_text(json.dumps(packages), encoding="utf-8")
        if not packages:
            return StackEnv(stack, version, root, env=stack.env)
        dirs = (modules / ".bin",)
        return StackEnv(
            stack,
            version,
            root,
            bin_dirs=dirs,
            env=stack.env,
            links=(("node_modules", modules),),
            bins=_executables(dirs),
        )

    # Go, Rust, …: toolchain caches already cover dependencies.
    return StackEnv(stack, version, root, env=stack.env)


def open_workspace(data: dict, *, log=print):
    """The workspace a script's `run` steps share, or None for a stateless
    script. A stack whose environment can't be built raises StackError."""
    import script_model as sm
    from workspace import Workspace

    if not sm.uses_workspace(data):
        return None
    ws_opts = data["workspace"] if isinstance(data["workspace"], dict) else {}
    # A script may exempt what its lesson is about — "allow": ["signal"] for a
    # lesson on the signal module — on top of what its stack allows.
    allow = frozenset(str(a) for a in ws_opts.get("allow") or [])
    # One stable directory per script (see Workspace): the same lesson always
    # runs in the same place, so a restored virtual environment still works.
    seed = json.dumps([data.get("title", ""), ws_opts.get("stack", "")], ensure_ascii=False)
    root_name = hashlib.sha1(seed.encode("utf-8")).hexdigest()[:12]
    chosen = from_script(data)
    if chosen is None:
        return Workspace(allow=allow, root_name=root_name)
    stack, version = chosen
    return Workspace(
        stack_env=ensure_env(stack, version, log=log), allow=allow, root_name=root_name
    )
