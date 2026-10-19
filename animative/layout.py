"""Where an animative project's files live. Every path comes from `paths.py`.

An animative project sits under `projects/<slug>/` like a tutorial, but its
authored input is an `episode/` folder rather than `scripts/`. That is also what
keeps it out of `render.py --list`, which only lists folders holding `scripts/`.

    projects/<slug>/
        episode/            authored: episode.json, beats/*.md, edit.json,
                            facts.json, generated.json, approvals/, credits.md
        assets/             gathered: sources/, voice/takes/, sound/, generated/,
                            data/, inbox/ (files a person or a browser dropped in)
        build/draft/        composed pages, per-shot renders, timing, the mix
        build/final/        the same for the 1080p final
        videos/<slug>-draft.mp4, videos/<slug>.mp4
"""

from __future__ import annotations

import json
from pathlib import Path

import paths


class Episode:
    """One animative project, by slug."""

    def __init__(self, slug: str, final: bool = False):
        self.slug = paths.slugify(slug)
        self.final = final
        self.root = paths.PROJECTS_DIR / self.slug
        self.dir = self.root / "episode"
        self.assets = self.root / "assets"
        self.out = self.root / "build" / ("final" if final else "draft")
        self.hf = self.out / "hf"
        self.videos = self.root / "videos"

    # -- authored ---------------------------------------------------------
    @property
    def episode_json(self) -> Path:
        return self.dir / "episode.json"

    def load(self, name: str) -> dict:
        """An authored JSON file from episode/, or {} when it does not exist yet."""
        p = self.dir / name
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}

    @property
    def character(self) -> str:
        """The character this episode's presenter shots use."""
        ep = self.load("episode.json")
        return ep.get("character") or (ep.get("entities") or ["hasib"])[0]

    # -- gathered ---------------------------------------------------------
    @property
    def takes(self) -> Path:
        return self.assets / "voice" / "takes"

    @property
    def inbox(self) -> Path:
        return self.assets / "inbox"

    # -- derived ----------------------------------------------------------
    def video(self) -> Path:
        return self.videos / (f"{self.slug}.mp4" if self.final else f"{self.slug}-draft.mp4")

    def exists(self) -> bool:
        return self.episode_json.exists()


def character_dir(name: str) -> Path:
    """A character's authored sheets and rig.json."""
    return paths.ANIMATIVE_CHARACTERS_DIR / name


def character_cut_dir(name: str) -> Path:
    """A character's cut parts and rig.lock.json (derived, rebuilt by `animate.py cut`)."""
    return paths.ANIMATIVE_CACHE_DIR / "characters" / name


def kit_dir() -> Path:
    """The HyperFrames graphics kit: kit.js, kit.css, fonts, package.json."""
    return paths.ANIMATIVE_DIR / "kit"


def list_episodes() -> list[Episode]:
    if not paths.PROJECTS_DIR.is_dir():
        return []
    return [Episode(d.name) for d in sorted(paths.PROJECTS_DIR.iterdir()) if (d / "episode" / "episode.json").exists()]
