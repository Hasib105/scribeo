"""Board styles: the look of the explanation shots (slides, diagrams,
whiteboard/listing reveals, math), separate from the IDE colour theme.

A script picks one with a top-level ``"board": "chalkboard"``; ``scribeo render
--board`` or ``SCRIBEO_BOARD`` override it for a run. The default board,
``theme``, follows the IDE theme (themes.py) exactly, so a script without a
board renders its Manim clips as it always did.

A board (``boards/<name>.json``) sets the background colour and an optional
procedural texture (chalk dust, blueprint grid, ruled paper, ...), the ink and
accent colours, the fill of diagram icons, and the font. Fonts ship in
``fonts/`` (all SIL Open Font License) and are registered with Pango before a
clip renders, so a board looks the same on any machine.

Manim modules read colours from :data:`SCENE`, a dict with the same keys as
``canvas.THEME`` plus the board-only ones (``font``, ``surface``, ...).
"""

from __future__ import annotations

import json
import os
from functools import cache
from pathlib import Path

import numpy as np

from scribeo import canvas, themes

ROOT = Path(__file__).resolve().parent
BOARDS_DIR = ROOT / "boards"
FONTS_DIR = ROOT / "fonts"
DEFAULT = "theme"
ENV_VAR = "SCRIBEO_BOARD"
TEXTURE_VERSION = 1  # bump when a texture generator changes, to re-render backgrounds
#: Part of every non-default board's clip cache key: bump when board drawing
#: changes (fonts, textures), so cached clips are re-rendered.
RENDER_VERSION = 2

TEXTURES = ("none", "chalk", "whiteboard", "grid", "ruled", "neon", "scanlines", "gradient")

# Icon fills the default board always used (device screens, DB bodies, ...).
_DEFAULT_SURFACES = {
    "surface": "#1a1a2e",
    "surface_deep": "#111122",
    "surface_mid": "#222244",
    "surface_line": "#333355",
}

REQUIRED = ("bg", "text", "muted", "accent", "green", "yellow", "orange", "red", "purple")


def available() -> list[str]:
    names = sorted(p.stem for p in BOARDS_DIR.glob("*.json"))
    return [DEFAULT, *names]


def _script_board() -> str:
    script = os.environ.get("SYNC_VIDEO_SCRIPT", "")
    if not script:
        return ""
    try:
        data = json.loads(Path(script).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get("board") if isinstance(data, dict) else None
    return value if isinstance(value, str) else ""


def active_name() -> str:
    """``SCRIBEO_BOARD``, else the script's ``"board"``, else ``theme``."""
    name = os.environ.get(ENV_VAR) or _script_board() or DEFAULT
    return name.strip().lower() or DEFAULT


@cache
def load(name: str) -> dict:
    """The board's settings; ValueError lists the real boards when unknown."""
    key = (name or DEFAULT).strip().lower()
    if key == DEFAULT:
        return {
            **canvas.THEME,
            **_DEFAULT_SURFACES,
            "name": DEFAULT,
            "label": f"Follow the IDE theme ({themes.active().label})",
            "texture": "none",
            "font": "",
        }
    path = BOARDS_DIR / f"{key}.json"
    if not path.is_file():
        raise ValueError(f"unknown board {name!r}; available: {', '.join(available())}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    colours = raw.get("colors") or {}
    missing = [k for k in REQUIRED if k not in colours]
    if missing:
        raise ValueError(f"board {key!r}: colors is missing {', '.join(missing)}")
    texture = raw.get("texture", "none")
    if texture not in TEXTURES:
        raise ValueError(f"board {key!r}: texture must be one of {', '.join(TEXTURES)}")
    bg = themes.hex_to_rgb(colours["bg"])
    text = themes.hex_to_rgb(colours["text"])
    light = raw.get("kind", "dark") == "light"
    lift = (0, 0, 0) if light else (255, 255, 255)
    hx = themes.rgb_to_hex
    derived = {
        "panel": hx(themes.mix(bg, lift, 0.06)),
        "sidebar": hx(themes.mix(bg, (0, 0, 0), 0.15)),
        "term_bg": hx(themes.mix(bg, (0, 0, 0), 0.2)),
        "active_row": hx(themes.mix(bg, text, 0.1)),
        "surface": hx(themes.mix(bg, lift, 0.08)),
        "surface_deep": hx(themes.mix(bg, (0, 0, 0), 0.12)),
        "surface_mid": hx(themes.mix(bg, text, 0.12)),
        "surface_line": hx(themes.mix(bg, text, 0.22)),
    }
    return {
        **derived,
        **{k: v.lower() for k, v in colours.items()},
        "name": key,
        "label": raw.get("label", key),
        "kind": "light" if light else "dark",
        "texture": texture,
        "font": raw.get("font", ""),
    }


def active() -> dict:
    return load(active_name())


#: What Manim modules draw with. Same keys as ``canvas.THEME``, plus ``font``,
#: ``title_font``, ``texture`` and the icon ``surface*`` fills.
SCENE = active()


def cache_tag() -> dict[str, str]:
    """Extra Manim cache-key field: empty for the default board."""
    name = active_name()
    return {} if name == DEFAULT else {"board": name, "bv": str(RENDER_VERSION)}


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------


@cache
def register_fonts() -> int:
    """Register every bundled font with Pango (Manim's text engine). Safe to
    call more than once; returns how many files were registered."""
    try:
        import manimpango
    except ImportError:
        return 0
    n = 0
    for path in sorted(FONTS_DIR.glob("*/*.ttf")):
        try:
            if manimpango.register_font(str(path)):
                n += 1
        except Exception:
            pass
    return n


# ---------------------------------------------------------------------------
# Background textures: drawn with numpy, cached as PNG, shown full-frame
# behind every Manim clip of the board.
# ---------------------------------------------------------------------------


def _rgb(hexs: str) -> np.ndarray:
    return np.array(themes.hex_to_rgb(hexs), dtype=np.float32)


def _blur(a: np.ndarray, radius: int) -> np.ndarray:
    """Cheap separable box blur (applied 3x ~ gaussian)."""
    if radius < 1:
        return a
    k = 2 * radius + 1
    out = a
    for _ in range(3):
        for axis in (0, 1):
            pad = [(0, 0)] * out.ndim
            pad[axis] = (radius, radius)
            p = np.pad(out, pad, mode="reflect")
            c = np.cumsum(p, axis=axis, dtype=np.float32)
            c = np.insert(c, 0, 0, axis=axis)
            hi = np.take(c, range(k, c.shape[axis]), axis=axis)
            lo = np.take(c, range(0, c.shape[axis] - k), axis=axis)
            out = (hi - lo) / k
    return out


def _noise(h: int, w: int, scale: int, rng) -> np.ndarray:
    """Smooth value noise in [-1, 1] with features about `scale` px wide."""
    small = rng.standard_normal((h // scale + 3, w // scale + 3)).astype(np.float32)
    from PIL import Image

    img = Image.fromarray(small).resize((w + 3 * scale, h + 3 * scale), Image.Resampling.BICUBIC)
    a = np.asarray(img, dtype=np.float32)[scale : scale + h, scale : scale + w]
    return a / (np.abs(a).max() + 1e-6)


def _vignette(h: int, w: int, strength: float) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    d = np.sqrt(((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2) / np.sqrt(2)
    return 1.0 - strength * np.clip(d, 0, 1) ** 2


def _grid(h: int, w: int, step: int, width: int = 1) -> np.ndarray:
    y, x = np.mgrid[0:h, 0:w]
    return (((x % step) < width) | ((y % step) < width)).astype(np.float32)


def _texture(board: dict, w: int, h: int) -> np.ndarray:
    rng = np.random.default_rng(7)
    bg = _rgb(board["bg"])
    tex = board["texture"]
    img = np.ones((h, w, 3), np.float32) * bg
    if tex == "chalk":
        # slate: soft cloudy smudges where chalk was wiped, fine dust, a few
        # horizontal eraser strokes, darker edges
        smudge = _noise(h, w, 260, rng) * 0.5 + _noise(h, w, 90, rng) * 0.3
        img += smudge[..., None] * 9
        strokes = np.zeros((h, w), np.float32)
        for _ in range(9):
            y0 = int(rng.uniform(0.08, 0.92) * h)
            x0 = int(rng.uniform(0, 0.6) * w)
            x1 = min(w, x0 + int(rng.uniform(0.25, 0.6) * w))
            strokes[y0 : y0 + int(rng.uniform(30, 70)), x0:x1] += rng.uniform(0.4, 1.0)
        img += _blur(strokes, 28)[..., None] * 10
        dust = rng.standard_normal((h, w)).astype(np.float32)
        img += dust[..., None] * 4.5
        img *= _vignette(h, w, 0.38)[..., None]
    elif tex == "whiteboard":
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        sheen = np.exp(-(((x - y * 0.9 - w * 0.25) / (w * 0.18)) ** 2))
        img += sheen[..., None] * 6
        ghost = np.clip(_noise(h, w, 180, rng), 0, 1) ** 2
        img -= ghost[..., None] * 9
        img += rng.standard_normal((h, w)).astype(np.float32)[..., None] * 1.2
        img *= _vignette(h, w, 0.10)[..., None]
    elif tex == "grid":
        line = _rgb(board.get("grid", "#ffffff"))
        g = _grid(h, w, 24) * 0.05 + _grid(h, w, 120, 2) * 0.12
        img = img * (1 - g[..., None]) + line * g[..., None]
        img += _noise(h, w, 300, rng)[..., None] * 6
        img *= _vignette(h, w, 0.35)[..., None]
    elif tex == "ruled":
        line = _rgb(board.get("grid", "#9db8de"))
        margin = _rgb(board.get("margin", "#e07a7a"))
        y = np.arange(h)
        rows = (((y - 120) % 54) < 2) & (y > 100)
        img[rows] = img[rows] * 0.45 + line * 0.55
        mx = int(w * 0.085)
        img[:, mx : mx + 2] = img[:, mx : mx + 2] * 0.4 + margin * 0.6
        img += rng.standard_normal((h, w)).astype(np.float32)[..., None] * 2.2
        img += _noise(h, w, 220, rng)[..., None] * 3
    elif tex == "neon":
        line = _rgb(board.get("grid", "#22d3ee"))
        g = _grid(h, w, 60) * 0.06
        img = img * (1 - g[..., None]) + line * g[..., None]
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        for cx, cy, col, s in (
            (0.08, 0.1, board["accent"], 0.45),
            (0.95, 0.95, board.get("glow", board["purple"]), 0.5),
        ):
            d = ((x - cx * w) ** 2 + (y - cy * h) ** 2) / (s * w) ** 2
            img += np.exp(-d)[..., None] * _rgb(col) * 0.22
        img *= _vignette(h, w, 0.45)[..., None]
    elif tex == "scanlines":
        glow = _rgb(board["accent"])
        img += np.exp(-(((np.mgrid[0:h, 0:w][1] - w / 2) / w) ** 2 * 3))[..., None] * glow * 0.06
        y = np.arange(h)
        img[(y % 4) < 2] *= 0.72
        img *= _vignette(h, w, 0.55)[..., None]
    elif tex == "gradient":
        a, b = _rgb(board["bg"]), _rgb(board.get("bg2", board["purple"]))
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        t = np.clip((x / w) * 0.6 + (y / h) * 0.4, 0, 1)[..., None]
        img = a * (1 - t) + b * t
        img += _noise(h, w, 400, rng)[..., None] * 10
        img *= _vignette(h, w, 0.3)[..., None]
    return np.clip(img, 0, 255).astype(np.uint8)


def background_png() -> str | None:
    """Path of the active board's full-frame background, or None for a flat
    colour (the default board and ``texture: none``)."""
    board = SCENE
    if board["texture"] == "none":
        return None
    from PIL import Image

    from scribeo.paths import MANIM_CACHE_DIR

    w, h = canvas.WIDTH, canvas.HEIGHT
    out = Path(MANIM_CACHE_DIR) / "boards" / f"{board['name']}-{w}x{h}-v{TEXTURE_VERSION}.png"
    if not out.exists():
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp.png")
        Image.fromarray(_texture(board, w, h)).save(tmp)
        os.replace(tmp, out)
    return str(out)
