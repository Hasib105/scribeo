"""Fonts, theme colors, and mathtext rendering shared across the pipeline.

The IDE editor/terminal (sync_video_gen.py) uses the fonts and colors; the
Manim theory views (manim_views.py) use the mathtext helpers — matplotlib
mathtext is the math backend everywhere since there is no LaTeX install.
"""

import os
import re
import sys
from functools import lru_cache

from PIL import Image, ImageFont

from scribeo import themes

_ratio = os.environ.get("SYNC_VIDEO_RATIO", os.environ.get("CANVAS_RATIO", "")).strip().lower()
if not _ratio:
    for arg in sys.argv:
        if "shorts" in arg.lower() or "9:16" in arg.lower() or "vertical" in arg.lower():
            _ratio = "9:16"
            break

if _ratio in ("9:16", "vertical", "shorts", "portrait"):
    WIDTH, HEIGHT = 1080, 1920
elif _ratio in ("16:9", "horizontal", "landscape", "long", "widescreen"):
    WIDTH, HEIGHT = 1920, 1080
elif os.environ.get("CANVAS_WIDTH") and os.environ.get("CANVAS_HEIGHT"):
    WIDTH, HEIGHT = int(os.environ["CANVAS_WIDTH"]), int(os.environ["CANVAS_HEIGHT"])
else:
    WIDTH, HEIGHT = 1920, 1080


# ---------------------------------------------------------------------------
# Theme colours: from themes/<name>.json (themes.py). The default theme,
# "scribeo", is the original warm charcoal (Everforest / Gruvbox Material
# feel): deep grey-green bg, cream fg, peach keywords, mauve numbers, gold
# operators, tan UI chrome. A script picks another with "theme": "<name>".
# ---------------------------------------------------------------------------
ACTIVE_THEME = themes.active()
_UI = ACTIVE_THEME.ui
_COL = ACTIVE_THEME.colors

BG = _UI["bg"]
PANEL = _UI["panel"]
SIDEBAR = _UI["sidebar"]
TEXT = _UI["text"]
MUTED = _UI["muted"]
ACCENT = _UI["accent"]
GREEN = _COL["green"]
YELLOW = _COL["yellow"]
ORANGE = _COL["orange"]
RED = _COL["red"]
PURPLE = _COL["purple"]
TERM_BG = _UI["term_bg"]
ACTIVE_ROW = _UI["active_row"]


def rgb_hex(rgb) -> str:
    """#rrggbb for Manim / CSS from an (r, g, b) tuple."""
    r, g, b = rgb
    return f"#{int(r):02x}{int(g):02x}{int(b):02x}"


# Same palette as IDE, for Manim slides/diagrams (must stay in sync).
THEME = {
    "bg": rgb_hex(BG),
    "panel": rgb_hex(PANEL),
    "sidebar": rgb_hex(SIDEBAR),
    "text": rgb_hex(TEXT),
    "muted": rgb_hex(MUTED),
    "accent": rgb_hex(ACCENT),
    "green": rgb_hex(GREEN),
    "yellow": rgb_hex(YELLOW),
    "orange": rgb_hex(ORANGE),
    "red": rgb_hex(RED),
    "purple": rgb_hex(PURPLE),
    "term_bg": rgb_hex(TERM_BG),
    "active_row": rgb_hex(ACTIVE_ROW),
}

# Prefer the same monospace stack as load_mono_font (Manim wants a family name).
_MONO_FONT_CANDIDATES = (
    ("Consolas", "C:/Windows/Fonts/consola.ttf"),
    ("Cascadia Mono", "C:/Windows/Fonts/CascadiaMono.ttf"),
    ("DejaVu Sans Mono", "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"),
    ("Liberation Mono", "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf"),
)


@lru_cache(maxsize=1)
def mono_font_family() -> str | None:
    """Font family name for Manim Text / listings (matches IDE code)."""
    for name, path in _MONO_FONT_CANDIDATES:
        if path and os.path.exists(path):
            return name
    return None


@lru_cache(maxsize=32)
def load_font(size, bold=False):
    """Load a sans font for UI / theory / math fallback (not monospace).

    Cached: every draw.text() call used to open a fresh font file handle
    (ImageFont.truetype() is not free — it opens and parses the font file).
    Syntax-highlighted code draws many small text spans per frame instead of
    one, which multiplied uncached font loads enough to exhaust a Windows
    resource limit partway through a long render and silently kill the
    ffmpeg pipe with no diagnostic — caching this is the actual fix.
    """
    candidates = [
        "C:/Windows/Fonts/arialbd.ttf" if bold else "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/segoeuib.ttf" if bold else "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/consola.ttf",
    ]
    for path in candidates:
        if path and os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


@lru_cache(maxsize=32)
def load_mono_font(size):
    """Monospace font for the IDE code editor / terminal. Cached — see
    load_font()'s docstring for why."""
    for path in [
        "C:/Windows/Fonts/consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Math rendering helper
# ---------------------------------------------------------------------------


def _normalize_latex_key(s: str) -> str:
    """Normalize LaTeX for equality checks (parts vs formula)."""
    s = _sanitize_mathtext(s or "")
    s = s.replace(" ", "").replace("{", "").replace("}", "")
    return s


def _sanitize_mathtext(latex_str: str) -> str:
    """Normalize common LLM LaTeX so matplotlib mathtext can parse it."""
    s = (latex_str or "").strip()
    if not s:
        return "y"
    s = s.strip("`")
    if s.startswith("$$") and s.endswith("$$"):
        s = s[2:-2]
    if s.startswith("$") and s.endswith("$"):
        s = s[1:-1]
    while r"\\" in s:
        s = s.replace(r"\\", "\\")
    s = s.replace("...", r"\cdots")
    s = s.replace("·", r"\cdot")
    s = s.replace("−", "-")
    s = s.replace("*", " ")
    while "  " in s:
        s = s.replace("  ", " ")
    return s.strip()


def parts_rebuild_formula(parts, formula) -> bool:
    """True if joining parts (with or without spaces) matches formula."""
    if not parts or not formula:
        return False
    joined_space = _normalize_latex_key(" ".join(str(p) for p in parts))
    joined_nospace = _normalize_latex_key("".join(str(p) for p in parts))
    target = _normalize_latex_key(formula)
    return joined_space == target or joined_nospace == target


def tokenize_formula(formula: str) -> list[str]:
    """Split a formula into progressive reveal chunks that always rebuild it.

    Prefer splitting on top-level operators (=, +) while keeping LaTeX
    commands, braces, and parentheses intact. Falls back to the whole formula.
    """
    s = _sanitize_mathtext(formula)
    if not s:
        return ["y"]

    tokens: list[str] = []
    buf: list[str] = []
    brace_depth = 0
    paren_depth = 0
    i = 0
    n = len(s)

    def flush():
        nonlocal buf
        piece = "".join(buf).strip()
        if piece:
            tokens.append(piece)
        buf = []

    while i < n:
        ch = s[i]
        if ch == "{":
            brace_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "}":
            brace_depth = max(0, brace_depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "(":
            paren_depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == ")":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
            i += 1
            continue
        if ch == "\\" and brace_depth == 0:
            buf.append(ch)
            i += 1
            while i < n and s[i].isalpha():
                buf.append(s[i])
                i += 1
            continue
        # Split only at top-level = and +
        if brace_depth == 0 and paren_depth == 0 and ch in "=+" and buf:
            if ch == "=":
                buf.append(ch)
                flush()
                i += 1
                continue
            flush()
            buf.append(ch)
            i += 1
            continue
        buf.append(ch)
        i += 1
    flush()

    if not tokens:
        return [s]
    return tokens


def resolve_math_reveal(math_spec: dict, visible_parts: int) -> tuple[str, int]:
    """Pick the LaTeX string to show for progressive reveal.

    Returns (latex, total_chunks). Ignores LLM parts that don't rebuild formula.
    """
    formula = (math_spec or {}).get("formula") or ""
    parts = (math_spec or {}).get("parts") or []

    if parts and parts_rebuild_formula(parts, formula):
        chunks = [str(p) for p in parts]
        n = max(1, len(chunks))
        vp = max(1, min(n, visible_parts))
        # Prefer no-space join when that matches; else spaced
        joined = " ".join(chunks[:vp])
        return joined, n

    chunks = tokenize_formula(formula) if formula else ["y"]
    n = max(1, len(chunks))
    vp = max(1, min(n, visible_parts))
    # Progressive: show prefix of tokens joined by space
    revealed = " ".join(chunks[:vp])
    # On final frame always use canonical formula
    if vp >= n and formula:
        revealed = _sanitize_mathtext(formula)
    return revealed, n


def looks_like_math(text: str) -> bool:
    """Detect formulas that should go through mathtext (not plain text)."""
    if not text:
        return False
    if "\\" in text:
        return True
    return bool(re.search(r"[=_^]|[σθαβ∇∂·×∞Σ]|\\frac|\\sum|\\sigma", text))


def render_latex_to_image(latex_str, fontsize=56, color=(217, 224, 238), dpi=160):
    """Render a LaTeX string to a PIL Image using matplotlib mathtext.

    Returns (Image, bbox_width, bbox_height) or None on failure.
    """
    sanitized = _sanitize_mathtext(latex_str)
    sanitized = sanitized.rstrip("+-=*/ ")

    try:
        import matplotlib

        matplotlib.use("Agg")
        from io import BytesIO

        import matplotlib.pyplot as plt
    except ImportError:
        return None

    candidates = [sanitized]
    if r"\times" in sanitized:
        candidates.append(sanitized.replace(r"\times", " "))

    for formula in candidates:
        try:
            fig = plt.figure(figsize=(14, 2.8), dpi=dpi)
            fig.patch.set_alpha(0.0)
            hex_color = "#{:02x}{:02x}{:02x}".format(*color)
            fig.text(
                0.5,
                0.5,
                f"${formula}$",
                fontsize=fontsize,
                color=hex_color,
                ha="center",
                va="center",
            )
            buf = BytesIO()
            fig.savefig(
                buf,
                format="png",
                dpi=dpi,
                transparent=True,
                bbox_inches="tight",
                pad_inches=0.35,
            )
            plt.close(fig)
            buf.seek(0)
            img = Image.open(buf).convert("RGBA")
            return img, img.width, img.height
        except Exception:
            try:
                plt.close("all")
            except Exception:
                pass
            continue
    return None
