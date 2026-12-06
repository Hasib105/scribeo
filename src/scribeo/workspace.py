"""A persistent work directory for the `run` steps of one script.

The default runner (`code_runner.execute` without a workspace) is stateless:
every step gets a fresh temp dir holding the script's files and nothing else.
That is right for `python x.py`, and wrong the moment a lesson builds on what
an earlier command left behind — `manage.py migrate` then `manage.py test`,
`npm install` then `npm test`, a compile then a run of its output.

A `Workspace` keeps one directory alive for the whole script, so state carries
from step to step exactly as it would in the viewer's own terminal. It costs
nothing beyond the disk the commands themselves use: no container, no daemon,
nothing to install. With a stack (see stacks.py) it also carries that stack's
environment: its interpreter, its CLIs on PATH, its `node_modules` linked in.

## Caching without replaying

A step's result depends on everything that ran before it, so its cache key is
a chain: the previous step's key, the files on disk now, and the command.
Alongside the cached output, the work dir is saved as a snapshot under that
key. When a step is a cache hit nothing runs — the workspace only remembers the
snapshot, and restores it if (and only if) a later step misses and needs the
real state. Editing step 12 of a 30-step lesson therefore re-runs from step 12,
never from step 1.

## Files a command creates

`django-admin startproject` writes six files the author never typed. After
each step `collect` reports new or changed text files, so the renderer can put
them in the explorer the moment the command creates them — and the chain key
leaves them out, so the renderer (which feeds them back) and the validator
(which does not) agree on every key.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import weakref
from pathlib import Path
from typing import TYPE_CHECKING

from scribeo.paths import WORKSPACE_CACHE_DIR

if TYPE_CHECKING:
    from scribeo.browser import Browser
    from scribeo.server import Server
    from scribeo.stacks import StackEnv

# Bumped when the snapshot layout or the chain-key recipe changes.
WORKSPACE_VERSION = 3

_ACTIVATE = re.compile(
    r"^(?:source\s+|\.\s+)?(?:\./)?(?P<dir>\.?[A-Za-z0-9_][A-Za-z0-9_.\-]*)[/\\]"
    r"(?:bin|Scripts)[/\\][Aa]ctivate(?:\.ps1|\.bat)?$"
)


def activation_request(cmd: str) -> tuple[str, str] | None:
    """("activate", "<venv dir>") for `source .venv/bin/activate` (or the
    Windows spellings), ("deactivate", "") for `deactivate`, else None. These
    are shell built-ins: no program runs, the workspace changes state."""
    text = (cmd or "").strip()
    if text == "deactivate":
        return ("deactivate", "")
    match = _ACTIVATE.match(text)
    return ("activate", match.group("dir")) if match else None


#: Directory names never snapshotted or shown: interpreter caches that are
#: rebuilt for free and would only bloat every archive.
SKIP_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})

#: A generated file larger than this is not put on screen (a lockfile, a
#: minified bundle). It stays on disk for later commands.
MAX_SHOWN_BYTES = 64 * 1024


class Workspace:
    """One script's live work directory. Use as a context manager, or call
    `close()`; the directory is removed, the snapshots are kept."""

    def __init__(
        self,
        snapshot_dir: Path | str | None = None,
        *,
        stack_env: StackEnv | None = None,
        allow: frozenset[str] = frozenset(),
        root_name: str = "",
    ):
        if root_name:
            # A stable path per script: a virtual environment embeds absolute
            # paths (script launchers, shebangs), so a snapshot restored into a
            # different directory would leave every launcher in it broken.
            root = Path(tempfile.gettempdir()) / f"ctvg_ws_{root_name}"
            shutil.rmtree(root, ignore_errors=True)
            root.mkdir(parents=True)
            self.root = root.resolve()
        else:
            self.root = Path(tempfile.mkdtemp(prefix="ctvg_ws_")).resolve()
        #: the virtual environment `source <dir>/bin/activate` switched on
        self._venv = ""
        self.snapshot_dir = Path(snapshot_dir or WORKSPACE_CACHE_DIR)
        self.stack_env = stack_env
        #: the script's own safety-gate exemptions, on top of the stack's
        self.extra_allow = frozenset(allow)
        self.chain = ""
        #: files a command created (not the script's own): name -> the content
        #: the command left. Unchanged ones are results, not inputs.
        self.generated: dict[str, str] = {}
        self._pending: Path | None = None
        #: the dev server a `serve` step started, until `stop` or close()
        self.server: Server | None = None
        #: the headless browser, started by the first `browser` step
        self.browser: Browser | None = None
        # Removes the directory even if the caller never reaches close().
        self._cleanup = weakref.finalize(self, shutil.rmtree, self.root, True)
        self._ensure_links()

    # -- context manager ------------------------------------------------------

    def __enter__(self) -> Workspace:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        if self.browser is not None:
            self.browser.close()
            self.browser = None
        if self.server is not None:
            self.server.stop(grace=1.0)
            self.server = None
        self._cleanup()

    @property
    def serving(self) -> bool:
        return self.server is not None

    # -- what the stack contributes ---------------------------------------------

    @property
    def python(self) -> str | None:
        """The interpreter `{python}` means here: an activated virtual
        environment's, else the stack's own."""
        if self._venv:
            exe = "python.exe" if os.name == "nt" else "python"
            return str(self._venv_bin / exe)
        return self.stack_env.python if self.stack_env else None

    @property
    def path(self) -> str:
        """PATH for commands: an activated venv's bin dir, then the stack's."""
        dirs = [str(d) for d in self.stack_env.bin_dirs] if self.stack_env else []
        if self._venv:
            dirs.insert(0, str(self._venv_bin))
        return os.pathsep.join([*dirs, os.environ.get("PATH", "")])

    @property
    def env(self) -> dict[str, str]:
        env = dict(self.stack_env.env) if self.stack_env else {}
        if self._venv:
            env["VIRTUAL_ENV"] = str(self.root / self._venv)
        return env

    @property
    def bins(self) -> frozenset[str]:
        base = self.stack_env.bins if self.stack_env else frozenset()
        if not self._venv:
            return base
        self._restore_pending()  # the venv's launchers live in the snapshot
        names = set(base)
        if self._venv_bin.is_dir():
            for entry in self._venv_bin.iterdir():
                stem = entry.stem if os.name == "nt" else entry.name
                if entry.is_file() and not stem.lower().startswith(
                    ("activate", "deactivate", "python", "pip")
                ):
                    names.add(stem)
        return frozenset(names)

    # -- an activated virtual environment ---------------------------------------

    @property
    def _venv_bin(self) -> Path:
        return self.root / self._venv / ("Scripts" if os.name == "nt" else "bin")

    @property
    def venv_active(self) -> bool:
        return bool(self._venv)

    @property
    def venv_label(self) -> str:
        """What the shell prompt shows in front of `$` while a venv is active:
        its `prompt =` from pyvenv.cfg (uv sets the project name), else the
        folder name."""
        if not self._venv:
            return ""
        self._restore_pending()
        try:
            for line in (
                (self.root / self._venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
            ):
                key, _, value = line.partition("=")
                if key.strip() == "prompt" and value.strip():
                    return value.strip().strip("'\"")
        except OSError:
            pass
        return self._venv

    def activate(self, name: str) -> str:
        """`source <name>/bin/activate`: "" on success, else the shell's error."""
        self._restore_pending()
        if not (self.root / name / "pyvenv.cfg").is_file():
            return f"bash: {name}/bin/activate: No such file or directory"
        self._venv = name
        self.advance({"activate": name})
        return ""

    def deactivate(self) -> str:
        if not self._venv:
            return "bash: deactivate: command not found"
        self._venv = ""
        self.advance({"deactivate": True})
        return ""

    @property
    def language(self) -> str:
        return self.stack_env.stack.language if self.stack_env else ""

    @property
    def allow(self) -> frozenset[str]:
        stack = frozenset(self.stack_env.stack.allow) if self.stack_env else frozenset()
        return stack | self.extra_allow

    @property
    def normalize_rules(self) -> tuple[str, ...]:
        return self.stack_env.stack.normalize if self.stack_env else ()

    @property
    def ready(self) -> str:
        return self.stack_env.stack.ready if self.stack_env else ""

    @property
    def ignore(self) -> tuple[str, ...]:
        return self.stack_env.stack.ignore if self.stack_env else ()

    def _link_names(self) -> set[str]:
        return {name for name, _ in self.stack_env.links} if self.stack_env else set()

    # -- chain ------------------------------------------------------------------

    def step_key(self, files: dict, cmd: str, toolchain: str) -> str:
        """The cache key of running `cmd` now: what ran before, plus this.
        A generated file is left out while it still holds what the command
        wrote — it is a result then, not an input. Once edited, it counts."""
        # Empty placeholders are skipped by `sync`, so they are no input either.
        authored = {k: v for k, v in files.items() if v and self.generated.get(k) != v}
        stack = ""
        if self.stack_env:
            stack = f"{self.stack_env.stack.name}|{self.stack_env.root.name}"
        payload = json.dumps(
            {
                "prev": self.chain,
                "files": sorted(authored.items()),
                "cmd": cmd,
                "toolchain": toolchain,
                "stack": stack,
                "v": WORKSPACE_VERSION,
            },
            sort_keys=True,
            ensure_ascii=False,
        )
        return "ws-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]

    def snapshot_path(self, key: str) -> Path:
        return self.snapshot_dir / f"{key}.tar.gz"

    def skip_to(self, key: str, produced: dict, files: dict) -> None:
        """A cache hit: adopt `key`'s state without running anything. The
        snapshot is restored lazily, only if a later step actually runs."""
        self.chain = key
        self._pending = self.snapshot_path(key)
        self.absorb(produced, files)

    def advance(self, event: dict) -> None:
        """Move the chain past a live step (serve/request/stop) that is never
        cached, so the keys of the steps after it still reflect it."""
        payload = json.dumps({"prev": self.chain, "event": event}, sort_keys=True, default=str)
        self.chain = "ws-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]

    def commit(self, key: str, *, snapshot: bool) -> None:
        """A step really ran: it is now the head of the chain."""
        self.chain = key
        self._pending = None
        if snapshot:
            self._snapshot(self.snapshot_path(key))

    # -- files ------------------------------------------------------------------

    def prepare(self, files: dict) -> None:
        """Make the directory hold the state a step expects to run in: the
        last skipped-over snapshot (if any), then the script's files now."""
        self._restore_pending()
        self.sync(files)

    def _restore_pending(self) -> None:
        """Put a skipped-over snapshot on disk now, if one is waiting."""
        if self._pending is not None:
            self._restore(self._pending)
            self._pending = None

    def sync(self, files: dict) -> list[str]:
        """Write the script's files. A file whose content already matches is
        left alone, so tools that watch mtimes see only real edits.

        An empty file that isn't on disk yet is a placeholder — the renderer
        opens a tab for the active file before anything is typed into it — so
        it is not written: an empty `shop/models.py` would make `shop/` exist
        and `manage.py startapp shop` refuse to run. Returns what changed."""
        changed = []
        for name, content in files.items():
            dest = (self.root / name).resolve()
            if self.root not in dest.parents:
                continue  # refuse to write outside the workspace
            if not content and not dest.exists():
                continue
            try:
                if dest.read_text(encoding="utf-8") == content:
                    continue
            except (OSError, UnicodeDecodeError):
                pass
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")
            changed.append(name)
        return changed

    def _hidden(self, rel: Path) -> bool:
        # A virtual environment is hidden whole, except its `pyvenv.cfg`: that
        # one small file makes the folder appear (closed) in the explorer the
        # moment a command creates it, without a single library file on screen.
        if len(rel.parts) >= 2 and (self.root / rel.parts[0] / "pyvenv.cfg").is_file():
            return not (rel.name == "pyvenv.cfg" and len(rel.parts) == 2)
        if any(part in SKIP_DIRS or part == ".git" for part in rel.parts):
            return True  # .git stays on disk for commands, off screen
        if rel.parts and rel.parts[0] in self._link_names():
            return True
        posix = rel.as_posix()
        return any(
            fnmatch.fnmatch(posix, pat) or any(fnmatch.fnmatch(part, pat) for part in rel.parts)
            for pat in self.ignore
        )

    def collect(self, files: dict) -> dict[str, str]:
        """Text files a command created or changed, relative name -> content.
        Binary, oversized and ignored files stay on disk but off screen."""
        out: dict[str, str] = {}
        for path in sorted(self.root.rglob("*")):
            rel = path.relative_to(self.root)
            if not path.is_file() or path.is_symlink() or self._hidden(rel):
                continue
            name = rel.as_posix()
            try:
                if path.stat().st_size > MAX_SHOWN_BYTES:
                    continue
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if "\x00" in text or files.get(name) == text:
                continue
            out[name] = text
        self.absorb(out, files)
        return out

    def absorb(self, produced: dict, files: dict) -> None:
        """Remember which of `produced` the script did not author."""
        for name, content in produced.items():
            if name not in files or name in self.generated:
                self.generated[name] = content

    # -- links (a stack's node_modules) -----------------------------------------

    def _ensure_links(self) -> None:
        if not self.stack_env:
            return
        for name, target in self.stack_env.links:
            link = self.root / name
            if link.exists() or link.is_symlink():
                continue
            if os.name == "nt":
                # A junction needs no admin rights, unlike a directory symlink.
                import _winapi

                _winapi.CreateJunction(str(target), str(link))
            else:
                link.symlink_to(target, target_is_directory=True)

    # -- snapshots --------------------------------------------------------------

    def _snapshot(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
        os.close(fd)
        links = self._link_names()
        try:
            with tarfile.open(tmp, "w:gz") as tar:
                for path in sorted(self.root.rglob("*")):
                    rel = path.relative_to(self.root)
                    if any(part in SKIP_DIRS for part in rel.parts):
                        continue
                    if rel.parts and rel.parts[0] in links:
                        continue  # recreated from the stack env, never archived
                    tar.add(path, arcname=rel.as_posix(), recursive=False)
            os.replace(tmp, dest)  # atomic: a reader never sees half an archive
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def _restore(self, src: Path) -> None:
        for child in self.root.iterdir():
            if child.is_junction():
                os.rmdir(child)  # removes the junction, never its target
            elif child.is_symlink() or not child.is_dir():
                child.unlink()
            else:
                shutil.rmtree(child)
        with tarfile.open(src, "r:gz") as tar:
            # "data" refuses absolute paths, `..`, and links that escape.
            tar.extractall(self.root, filter="data")
        self._ensure_links()
