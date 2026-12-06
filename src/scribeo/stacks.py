"""Stacks: what a language or framework needs, as data.

A script opts in with a workspace. Any framework works without a stack file:

    "workspace": {"stack": "python", "packages": ["flask", "sqlalchemy"]}

`stack` may name a preset from `stacks/` or just a language the registry knows
(`python`, `ruby`, `java`, …). Packages come from three places, merged:

1. the preset's own `packages` (if `stack` names a preset),
2. the script's `"packages"` — these win over a preset's pin of the same name,
3. the lesson's own manifest — a `requirements*.txt`, `pyproject.toml` or
   `package.json` the script types or declares. These only *add* packages the
   two above don't already name; turn it off with `"detect": false`.

A script may also add `"ignore"`, `"normalize"` and `"allow"` lists and its own
`"ready"` regex. With no `stack` at all, a lesson whose files include one of
those manifests gets that manifest's language.

A preset such as `stacks/django.toml` is only a shortcut: a default version,
the packages, the output noise it prints and authoring notes. The engine never
learns a framework's name.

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
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path

from scribeo.paths import ENVS_CACHE_DIR, STACKS_DIR, TOOLCHAIN_CACHE_DIR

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


def base(name: str, stacks_dir: Path = STACKS_DIR) -> Stack:
    """A preset from `stacks/`, or — for a name with no preset — a bare stack
    for that registered language (`ruby`, `java`, …): no packages, no rules."""
    from scribeo import languages

    if (Path(stacks_dir) / f"{name}.toml").is_file():
        return load(name, stacks_dir)
    lang = languages.by_name(name)
    if lang is None or lang.name in _NOT_RUNNABLE:
        known = ", ".join(available(stacks_dir)) or "none"
        raise StackError(
            f"unknown stack {name!r} — use a preset ({known}) or a language name"
            ' such as "python", "javascript", "ruby", plus "packages": [...]'
        )
    return Stack(name=lang.name, language=lang.name)


#: Registry entries that are file types, not something a workspace runs.
_NOT_RUNNABLE = frozenset(
    {"json", "yaml", "toml", "markdown", "text", "html", "css", "scss", "sql"}
)

#: Manifest file name -> language whose packages it lists.
_PY_REQ = re.compile(r"(^|/)requirements[\w.-]*\.txt$")


def _manifest_language(name: str) -> str:
    if _PY_REQ.search(name) or name.rsplit("/", 1)[-1] == "pyproject.toml":
        return "python"
    if name.rsplit("/", 1)[-1] == "package.json":
        return "javascript"
    return ""


def _family(language: str) -> str:
    return "javascript" if language in ("javascript", "typescript", "tsx") else language


def package_name(spec: str) -> str:
    """The distribution a requirement names: `Django~=5.1` -> `django`,
    `@vitejs/plugin-react@4` -> `@vitejs/plugin-react`."""
    spec = spec.strip()
    if spec.startswith("@"):  # npm scope
        scope, _, rest = spec.partition("/")
        return f"{scope}/{rest.split('@', 1)[0]}".lower()
    if "@" in spec and not re.match(r"^[A-Za-z0-9_.\-\[\]]+\s*@\s*\w+://", spec):
        head = spec.split("@", 1)[0]
        if not re.search(r"[<>=!~;\s]", head):
            return head.lower()  # npm `name@version`
    m = re.match(r"[A-Za-z0-9_.\-]+", spec)
    return re.sub(r"[-_.]+", "-", m.group(0)).lower() if m else spec.lower()


def manifest_packages(files: dict[str, str], language: str) -> tuple[str, ...]:
    """Packages the lesson's own manifests list, for `language`'s family."""
    fam = _family(language)
    found: list[str] = []
    for name in sorted(files):
        text = files[name] or ""
        if _manifest_language(name) != fam or not text.strip():
            continue
        try:
            if _PY_REQ.search(name):
                for line in text.splitlines():
                    line = line.split(" #", 1)[0].strip()
                    if line and not line.startswith(("#", "-")):
                        found.append(line)
            elif name.endswith("pyproject.toml"):
                doc = tomllib.loads(text)
                found += [str(x) for x in (doc.get("project") or {}).get("dependencies") or []]
                for group in (doc.get("dependency-groups") or {}).values():
                    found += [str(x) for x in group if isinstance(x, str)]
            else:  # package.json
                doc = json.loads(text)
                for key in ("dependencies", "devDependencies"):
                    for pkg, ver in (doc.get(key) or {}).items():
                        ver = str(ver)
                        plain = ver and not ver.startswith(("file:", "link:", "workspace:"))
                        found.append(f"{pkg}@{ver}" if plain and ver != "*" else pkg)
        except (ValueError, tomllib.TOMLDecodeError, AttributeError, TypeError):
            continue  # a half-typed manifest lists nothing yet
    return tuple(dict.fromkeys(found))


def _lesson_files(data: dict) -> dict[str, str]:
    """Every file as it stands after the script's last step."""
    files = {k: v for k, v in (data.get("files") or {}).items() if isinstance(v, str)}
    try:
        from scribeo import script_model as sm

        states = sm.simulate(data)
        if states:
            files.update(states[-1].files_after)
    except Exception:
        pass  # an unnormalized script: its declared files are enough
    return files


def _merge(*groups: tuple[str, ...], add_only_last: bool = True) -> tuple[str, ...]:
    """Merge package lists by distribution name. A later group replaces an
    earlier pin of the same package, except the last group (manifests), which
    only adds names nobody named yet."""
    merged: dict[str, str] = {}
    for i, group in enumerate(groups):
        last = add_only_last and i == len(groups) - 1
        for spec in group:
            key = package_name(spec)
            if last and key in merged:
                continue
            merged.pop(key, None)
            merged[key] = spec
    return tuple(merged.values())


def from_script(data: dict) -> tuple[Stack, str] | None:
    """The (stack, version) a script asks for, or None for a plain workspace.

    A preset alone comes back unchanged (same environment as always); script
    `packages`/`ignore`/`normalize`/`allow`/`ready` and the lesson's manifests
    are layered on top of it."""
    ws = data.get("workspace")
    if not isinstance(ws, dict):
        return None
    detect = ws.get("detect", True) is not False
    files = _lesson_files(data) if detect else {}
    name = str(ws.get("stack") or ws.get("language") or "")
    if not name:
        langs = sorted({_manifest_language(n) for n in files if (files[n] or "").strip()} - {""})
        if len(langs) == 1:
            name = langs[0]
        elif any(ws.get(k) for k in _LIST_FIELDS):
            raise StackError(
                'the workspace lists packages but no "stack" — add "stack": "<language or preset>"'
            )
        else:
            return None
    stack = base(name)
    version = str(ws.get("version") or stack.version)

    extra = {k: tuple(str(x) for x in ws.get(k) or []) for k in _LIST_FIELDS}
    # Preset pins resolve against the chosen version before they merge.
    own = tuple(p.replace("{version}", version) for p in stack.packages)
    inline = tuple(p.replace("{version}", version) for p in extra["packages"])
    detected = manifest_packages(files, stack.language) if detect else ()
    packages = _merge(own, inline, detected)
    ready = str(ws.get("ready") or stack.ready)

    named = {package_name(x) for x in own}
    adds_nothing = not inline and all(package_name(x) in named for x in detected)
    if (
        adds_nothing
        and not any(extra[k] for k in ("ignore", "normalize", "allow"))
        and (ready == stack.ready)
    ):
        # Exactly the preset: same packages tuple, so the same cached env.
        return stack, version
    return (
        replace(
            stack,
            packages=packages,
            ignore=(*stack.ignore, *extra["ignore"]),
            normalize=(*stack.normalize, *extra["normalize"]),
            allow=(*stack.allow, *extra["allow"]),
            ready=ready,
        ),
        version,
    )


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

    # Go, Rust, …: dependencies come from the lesson's go.mod / Cargo.toml and
    # land in the shared toolchain cache on first build. A package list for a
    # language the engine can't install for must fail loudly, not be dropped.
    if packages:
        raise StackError(
            f"stack {stack.name!r}: installing packages for {stack.language} is not supported"
            " — list them in the lesson's own manifest (go.mod, Cargo.toml) instead,"
            " or add an installer for it in stacks.ensure_env"
        )
    return StackEnv(stack, version, root, env=stack.env)


def open_workspace(data: dict, *, log=print):
    """The workspace a script's `run` steps share, or None for a stateless
    script. A stack whose environment can't be built raises StackError."""
    from scribeo import script_model as sm
    from scribeo.workspace import Workspace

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
