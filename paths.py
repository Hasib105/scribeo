"""Single source of truth for where anything generated lives.

Layout (everything the pipeline produces stays inside `projects/` and `.cache/`,
so the repo root only ever holds engine modules):

    projects/<slug>/
        scripts/<stem>.json     the tutorial script — what you author
        videos/<stem>.mp4       rendered video
        assets/<stem>/          per-step TTS audio + temp files for that script
        build/                  one-off generators, notebooks, scratch notes

    projects/shared/            cross-project inputs (brand images, voice samples).
                                No scripts/, so it never lists as a project.

    .cache/manim/               content-hashed Manim clips, shared across projects
    .cache/runs/                code-execution results, shared across projects

    An animative project (animate.py) has episode/ instead of scripts/:

    projects/<slug>/
        episode/                episode.json, beats/, edit.json, facts.json — authored
        assets/                 sources, voice takes, sound, stills — gathered
        build/<draft|final>/    composed pages, per-shot renders, the mix
        videos/<slug>.mp4       the cut (<slug>-draft.mp4 for a draft)

Nothing here writes to the repo root. A script path is enough to derive its
video and assets paths, which is what keeps renders from colliding.

Env overrides (all optional):
    SYNC_VIDEO_PROJECTS   root for projects/     (default <repo>/projects)
    SYNC_VIDEO_CACHE      root for .cache/       (default <repo>/.cache)
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent

PROJECTS_DIR = Path(os.environ.get("SYNC_VIDEO_PROJECTS") or (ROOT / "projects"))
CACHE_DIR = Path(os.environ.get("SYNC_VIDEO_CACHE") or (ROOT / ".cache"))

MANIM_CACHE_DIR = CACHE_DIR / "manim"
RUNS_CACHE_DIR = CACHE_DIR / "runs"
#: build caches for the compilers `run` steps invoke (Go, Rust, …). Shared and
#: persistent on purpose: a per-run cache means recompiling the standard
#: library on every single step, which is slower than the step's timeout.
TOOLCHAIN_CACHE_DIR = CACHE_DIR / "toolchains"
#: snapshots of persistent `run` workspaces, one per step, content-addressed
#: by every file and command that led to it (see workspace.py).
WORKSPACE_CACHE_DIR = CACHE_DIR / "workspaces"
#: per-stack package environments (a uv venv, a node_modules), built once per
#: stack + version + package list and shared by every script on that stack.
ENVS_CACHE_DIR = CACHE_DIR / "envs"
#: `browser` step screenshots, keyed by everything that could change them.
BROWSER_CACHE_DIR = CACHE_DIR / "browser"
#: stack definitions — one TOML file per language or framework (stacks.py).
STACKS_DIR = ROOT / "stacks"

#: vendored Material Icon Theme PNGs for the IDE explorer (see icons/README.md)
ICONS_DIR = ROOT / "icons"
#: icons fetched on demand for types the vendored baseline doesn't cover
ICONS_CACHE_DIR = CACHE_DIR / "icons"

#: Diagram visuals resolved by a provider rather than looked up in a table —
#: fetched icon glyphs and generated plots. See `visuals.py`; the vendored
#: offline baseline for these lives in `icons/diagram/`.
VISUALS_CACHE_DIR = CACHE_DIR / "visuals"
DIAGRAM_ICONS_DIR = ROOT / "icons" / "diagram"

#: the animative content type (animate.py): its engine, the bundled character
#: library and worked examples, all versioned. A character's cut parts and the
#: rendered pages are derived, so they live under .cache/animative/.
ANIMATIVE_DIR = ROOT / "animative"
ANIMATIVE_CHARACTERS_DIR = ANIMATIVE_DIR / "characters"
ANIMATIVE_EXAMPLES_DIR = ANIMATIVE_DIR / "examples"
ANIMATIVE_CACHE_DIR = CACHE_DIR / "animative"
#: one person's provider choices for animative (image, video, voice, music).
#: Machine-local and gitignored, like .env: Hasib and Hojayfa choose differently.
ANIMATIVE_CHOICES = ROOT / ".animative.json"

#: project used when the caller names no project — keeps ad-hoc renders out of root
DEFAULT_PROJECT = "scratch"
#: script name used when the caller names no script
DEFAULT_SCRIPT = "script_sync"

_SLUG_RE = re.compile(r"[^a-z0-9_-]+")


def slugify(name: str) -> str:
    """`My Python Course` -> `my-python-course`."""
    s = _SLUG_RE.sub("-", str(name).strip().lower().replace("_", "-"))
    return s.strip("-") or DEFAULT_PROJECT


class Project:
    """One video project: its scripts, its videos, its assets, its scratch."""

    def __init__(self, slug: str):
        self.slug = slugify(slug)
        self.dir = PROJECTS_DIR / self.slug

    # -- sub-directories -------------------------------------------------
    @property
    def scripts_dir(self) -> Path:
        return self.dir / "scripts"

    @property
    def videos_dir(self) -> Path:
        return self.dir / "videos"

    @property
    def assets_dir(self) -> Path:
        return self.dir / "assets"

    @property
    def build_dir(self) -> Path:
        return self.dir / "build"

    # -- creation --------------------------------------------------------
    def ensure(self) -> Project:
        for d in (self.scripts_dir, self.videos_dir, self.assets_dir, self.build_dir):
            d.mkdir(parents=True, exist_ok=True)
        return self

    def exists(self) -> bool:
        return self.dir.is_dir()

    # -- lookups ---------------------------------------------------------
    def scripts(self) -> list[Path]:
        if not self.scripts_dir.is_dir():
            return []
        return sorted(self.scripts_dir.glob("*.json"))

    def script(self, stem: str) -> Path:
        """Path for a script by stem (`.json` optional). Need not exist yet."""
        stem = str(stem)
        if stem.endswith(".json"):
            stem = stem[:-5]
        return self.scripts_dir / f"{stem}.json"

    def __repr__(self) -> str:  # pragma: no cover
        return f"Project({self.slug!r})"


def project(slug: str) -> Project:
    return Project(slug)


def list_projects() -> list[Project]:
    """Every video project — a directory under projects/ holding a scripts/.

    That test is what keeps shared-input folders like `projects/shared/`
    (brand images, TTS voice samples) out of render listings.
    """
    if not PROJECTS_DIR.is_dir():
        return []
    return [
        Project(d.name)
        for d in sorted(PROJECTS_DIR.iterdir())
        if d.is_dir() and (d / "scripts").is_dir()
    ]


# ---------------------------------------------------------------------------
# Deriving outputs from a script path
# ---------------------------------------------------------------------------


def _project_of(script_path: Path) -> Project | None:
    """The Project owning `script_path`, if it sits under projects/<slug>/scripts."""
    try:
        rel = script_path.resolve().relative_to(PROJECTS_DIR.resolve())
    except (ValueError, OSError):
        return None
    return Project(rel.parts[0]) if rel.parts else None


def video_for(script_path) -> Path:
    """Where the render of `script_path` belongs."""
    script_path = Path(script_path)
    proj = _project_of(script_path)
    if proj is not None:
        return proj.videos_dir / f"{script_path.stem}.mp4"
    # Off-layout script (a stray path someone passed): keep its video beside it.
    return script_path.with_suffix(".mp4")


def assets_for(script_path) -> Path:
    """Per-script TTS/temp directory — one per script so renders never collide."""
    script_path = Path(script_path)
    proj = _project_of(script_path)
    if proj is not None:
        return proj.assets_dir / script_path.stem
    return script_path.parent / f"assets_{script_path.stem}"


def resolve(script=None, out=None, assets=None):
    """Resolve (script, out, assets) from whatever the caller supplied.

    `script` accepts, in order of preference:
      * a path to a `.json` file (used as-is)
      * `"<slug>/<stem>"` or `"<slug>:<stem>"` — a script inside a project
      * `"<slug>"` — that project's only/first script
      * `"<stem>"` — searched across every project
      * None — projects/scratch/scripts/script_sync.json

    `out` and `assets` are derived from the script path when not given, so a
    caller only ever has to name the script.
    """
    script_path = _absolute(_resolve_script(script))
    out_path = Path(out) if out else video_for(script_path)
    assets_dir = Path(assets) if assets else assets_for(script_path)
    return script_path, out_path, assets_dir


def _absolute(p: Path) -> Path:
    """Absolute form of `p`, so callers are independent of the current dir.

    A relative path is tried against the cwd first, then the repo root — the
    latter is what makes `render.py projects/x/scripts/y.json` work from
    anywhere.
    """
    if p.is_absolute():
        return p
    if p.exists():
        return p.resolve()
    if (ROOT / p).exists():
        return (ROOT / p).resolve()
    return p.resolve()


def _resolve_script(script) -> Path:
    if not script:
        return Project(DEFAULT_PROJECT).script(DEFAULT_SCRIPT)

    raw = str(script)

    # An actual path to a .json — trust it.
    if raw.endswith(".json"):
        p = Path(raw)
        if p.exists() or p.is_absolute() or os.sep in raw or "/" in raw:
            return p

    # <slug>/<stem> or <slug>:<stem>
    for sep in (":", "/", os.sep):
        if sep in raw:
            slug, _, stem = raw.partition(sep)
            cand = Project(slug).script(stem)
            if cand.exists():
                return cand

    # A whole project named where a single script was expected: take its first.
    found = Project(raw).scripts()
    if found:
        return found[0]

    # A bare stem: search every project.
    for p in list_projects():
        cand = p.script(raw)
        if cand.exists():
            return cand

    # Nothing matched — point at where it *would* live so the error reads well.
    parts = re.split(r"[:/\\]", raw, maxsplit=1)
    if len(parts) == 2:
        return Project(parts[0]).script(parts[1])
    return Project(DEFAULT_PROJECT).script(raw)


def ensure_caches() -> None:
    MANIM_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    TOOLCHAIN_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    VISUALS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
