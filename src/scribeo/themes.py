"""Colour themes: one JSON file per theme in `themes/`, picked per render.

A script chooses its look with a top-level ``"theme": "dracula"``;
``scribeo render --theme`` or the ``SCRIBEO_THEME`` environment variable override it
for a run. With nothing set the render uses ``scribeo``, the original warm
charcoal palette, so an existing script renders exactly as it did before.

Every module that draws reads its colours from :func:`active`, which is
resolved once per process: ``scribeo render`` starts one generator process per
script and passes the chosen theme in the environment, so a theme can never
leak from one script into the next.

The file format (all colours ``#rrggbb``) is documented in ``themes/README.md``.
Only the ``ui`` core, the ``colors`` palette and ``syntax`` are required; the
extra UI shades (notebook cells, the explorer's indent guides, ...) are mixed
from those when a theme leaves them out.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

THEMES_DIR = Path(__file__).resolve().parent / "themes"
DEFAULT = "scribeo"
ENV_VAR = "SCRIBEO_THEME"

RGB = tuple[int, int, int]

#: Required in every theme's ``ui`` block.
UI_KEYS = ("bg", "panel", "sidebar", "text", "muted", "accent", "term_bg", "active_row")
#: Required in ``colors``: the palette status pills, the Run button, diagrams
#: and slides draw with.
COLOR_KEYS = ("green", "yellow", "orange", "red", "purple")
#: Required in ``syntax``: one colour per token family the IDE highlights.
SYNTAX_KEYS = (
    "keyword",
    "constant",
    "self",
    "function",
    "class",
    "builtin",
    "decorator",
    "exception",
    "string",
    "number",
    "comment",
    "operator",
    "punctuation",
)


def hex_to_rgb(value: str) -> RGB:
    v = value.strip().lstrip("#")
    if len(v) != 6:
        raise ValueError(f"colour must be #rrggbb, got {value!r}")
    return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))


def rgb_to_hex(rgb: RGB) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def mix(a: RGB, b: RGB, t: float) -> RGB:
    """``a`` moved ``t`` of the way towards ``b`` (0 = a, 1 = b)."""
    return (
        round(a[0] + (b[0] - a[0]) * t),
        round(a[1] + (b[1] - a[1]) * t),
        round(a[2] + (b[2] - a[2]) * t),
    )


@dataclass(frozen=True)
class Theme:
    name: str
    label: str
    kind: str  # "dark" | "light"
    source: str
    ui: dict[str, RGB] = field(default_factory=dict)
    colors: dict[str, RGB] = field(default_factory=dict)
    syntax: dict[str, RGB] = field(default_factory=dict)

    @property
    def is_light(self) -> bool:
        return self.kind == "light"


def _derived_ui(ui: dict[str, RGB], colors: dict[str, RGB], light: bool) -> dict[str, RGB]:
    """Shades a theme may leave out, mixed from its required colours.

    Each rule mirrors how the default theme's hand-picked value relates to its
    core colours, so a new theme looks as balanced without listing 20 shades.
    """
    bg, text, accent = ui["bg"], ui["text"], ui["accent"]
    lift = (0, 0, 0) if light else (255, 255, 255)
    return {
        "tree_fg": mix(text, ui["muted"], 0.35),
        "indent_guide": mix(bg, text, 0.12),
        "cell_border": mix(bg, text, 0.16),
        "cell_fill": mix(bg, lift, 0.03),
        "cell_selected": accent,
        "select_fill": mix(bg, colors["red"], 0.25),
        "out_fill": mix(bg, lift, 0.01),
        "out_border": mix(bg, text, 0.10),
        "badge_fill": mix(bg, colors["green"], 0.12),
        "on_accent": bg,
        "browser_shadow": mix(bg, (0, 0, 0), 0.45),
        "browser_pill": ui["sidebar"],
        "browser_accent": accent,
    }


def _parse(name: str, raw: dict) -> Theme:
    def block(key: str, required: tuple[str, ...]) -> dict[str, RGB]:
        data = raw.get(key) or {}
        missing = [k for k in required if k not in data]
        if missing:
            raise ValueError(f"theme {name!r}: {key} is missing {', '.join(missing)}")
        return {k: hex_to_rgb(v) for k, v in data.items()}

    ui = block("ui", UI_KEYS)
    colors = block("colors", COLOR_KEYS)
    syntax = block("syntax", SYNTAX_KEYS)
    kind = raw.get("kind", "dark")
    if kind not in ("dark", "light"):
        raise ValueError(f"theme {name!r}: kind must be 'dark' or 'light', got {kind!r}")
    ui = {**_derived_ui(ui, colors, kind == "light"), **ui}
    return Theme(
        name=name,
        label=raw.get("label", name),
        kind=kind,
        source=raw.get("source", ""),
        ui=ui,
        colors=colors,
        syntax=syntax,
    )


def available() -> list[str]:
    """Theme names, default first, then alphabetical."""
    names = sorted(p.stem for p in THEMES_DIR.glob("*.json"))
    if DEFAULT in names:
        names.remove(DEFAULT)
        names.insert(0, DEFAULT)
    return names


@cache
def load(name: str) -> Theme:
    """The theme called ``name``; ValueError lists the real ones when unknown."""
    key = (name or DEFAULT).strip().lower()
    path = THEMES_DIR / f"{key}.json"
    if not path.is_file():
        raise ValueError(f"unknown theme {name!r}; available: {', '.join(available())}")
    return _parse(key, json.loads(path.read_text(encoding="utf-8")))


def _script_theme() -> str:
    """The ``"theme"`` field of the script this process renders, if any."""
    script = os.environ.get("SYNC_VIDEO_SCRIPT", "")
    if not script:
        return ""
    try:
        data = json.loads(Path(script).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get("theme") if isinstance(data, dict) else None
    return value if isinstance(value, str) else ""


def active_name() -> str:
    """``SCRIBEO_THEME`` (an override for one run), else the script's own
    ``"theme"``, else the default."""
    name = os.environ.get(ENV_VAR) or _script_theme() or DEFAULT
    return name.strip().lower() or DEFAULT


def active() -> Theme:
    """The theme this process renders with (``SCRIBEO_THEME``, else default)."""
    return load(active_name())


def cache_tag() -> dict[str, str]:
    """Extra cache-key field for rendered clips: empty for the default theme so
    every clip cached before themes existed stays valid."""
    name = active_name()
    return {} if name == DEFAULT else {"theme": name}
