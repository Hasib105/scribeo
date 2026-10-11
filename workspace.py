"""A persistent work directory for the `run` steps of one script.

The default runner (`code_runner.execute` without a workspace) is stateless:
every step gets a fresh temp dir holding the script's files and nothing else.
That is right for `python x.py`, and wrong the moment a lesson builds on what
an earlier command left behind — `manage.py migrate` then `manage.py test`,
`npm install` then `npm test`, a compile then a run of its output.

A `Workspace` keeps one directory alive for the whole script, so state carries
from step to step exactly as it would in the viewer's own terminal. It costs
nothing beyond the disk the commands themselves use: no container, no daemon,
nothing to install.

## Caching without replaying

A step's result depends on everything that ran before it, so its cache key is
a chain: the previous step's key, the files on disk now, and the command.
Alongside the cached output, the work dir is saved as a snapshot under that
key. When a step is a cache hit nothing runs — the workspace only remembers the
snapshot, and restores it if (and only if) a later step misses and needs the
real state. Editing step 12 of a 30-step lesson therefore re-runs from step 12,
never from step 1.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import weakref
from pathlib import Path

from paths import WORKSPACE_CACHE_DIR

# Bumped when the snapshot layout or the chain-key recipe changes.
WORKSPACE_VERSION = 1

#: Directory names never snapshotted: interpreter caches that are rebuilt for
#: free and would only bloat every archive.
SKIP_DIRS = frozenset({"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"})


class Workspace:
    """One script's live work directory. Use as a context manager, or call
    `close()`; the directory is removed, the snapshots are kept."""

    def __init__(self, snapshot_dir: Path | str | None = None):
        self.root = Path(tempfile.mkdtemp(prefix="ctvg_ws_")).resolve()
        self.snapshot_dir = Path(snapshot_dir or WORKSPACE_CACHE_DIR)
        self.chain = ""
        self._pending: Path | None = None
        # Removes the directory even if the caller never reaches close().
        self._cleanup = weakref.finalize(self, shutil.rmtree, self.root, True)

    # -- context manager ------------------------------------------------------

    def __enter__(self) -> Workspace:
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        self._cleanup()

    # -- chain ------------------------------------------------------------------

    def step_key(self, files: dict, cmd: str, toolchain: str) -> str:
        """The cache key of running `cmd` now: what ran before, plus this."""
        payload = json.dumps(
            {"prev": self.chain, "files": sorted(files.items()), "cmd": cmd,
             "toolchain": toolchain, "v": WORKSPACE_VERSION},
            sort_keys=True, ensure_ascii=False,
        )
        return "ws-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()[:20]

    def snapshot_path(self, key: str) -> Path:
        return self.snapshot_dir / f"{key}.tar.gz"

    def skip_to(self, key: str) -> None:
        """A cache hit: adopt `key`'s state without running anything. The
        snapshot is restored lazily, only if a later step actually runs."""
        self.chain = key
        self._pending = self.snapshot_path(key)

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
        if self._pending is not None:
            self._restore(self._pending)
            self._pending = None
        self.sync(files)

    def sync(self, files: dict) -> None:
        """Write the script's files. A file whose content already matches is
        left alone, so tools that watch mtimes see only real edits."""
        for name, content in files.items():
            dest = (self.root / name).resolve()
            if self.root not in dest.parents:
                continue  # refuse to write outside the workspace
            try:
                if dest.read_text(encoding="utf-8") == content:
                    continue
            except (OSError, UnicodeDecodeError):
                pass
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(content, encoding="utf-8")

    # -- snapshots --------------------------------------------------------------

    def _snapshot(self, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=dest.parent, suffix=".part")
        os.close(fd)
        try:
            with tarfile.open(tmp, "w:gz") as tar:
                for path in sorted(self.root.rglob("*")):
                    rel = path.relative_to(self.root)
                    if any(part in SKIP_DIRS for part in rel.parts):
                        continue
                    tar.add(path, arcname=rel.as_posix(), recursive=False)
            os.replace(tmp, dest)  # atomic: a reader never sees half an archive
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    def _restore(self, src: Path) -> None:
        for child in self.root.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
        with tarfile.open(src, "r:gz") as tar:
            # "data" refuses absolute paths, `..`, and links that escape.
            tar.extractall(self.root, filter="data")
