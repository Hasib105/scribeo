"""Canvas drawing engine for theory, math, and split scenes.

Provides PIL-based rendering primitives: paths, shapes, text, arrows,
pointers, equations, and animated cursors. No external deps beyond
Pillow, NumPy, and (optionally) matplotlib for math rendering.
"""

import math
import os
import re
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, ImageFont


WIDTH, HEIGHT = 1280, 720


# ---------------------------------------------------------------------------
# Theme colours (Catppuccin-inspired dark palette)
# ---------------------------------------------------------------------------
BG = (17, 17, 26)
PANEL = (30, 30, 46)
SIDEBAR = (24, 24, 38)
TEXT = (217, 224, 238)
MUTED = (108, 112, 134)
ACCENT = (137, 180, 250)
GREEN = (166, 218, 149)
YELLOW = (245, 194, 121)
ORANGE = (250, 179, 135)
RED = (243, 139, 168)
TERM_BG = (12, 12, 20)
ACTIVE_ROW = (40, 48, 72)


def load_font(size, bold=False):
    """Load a sans font for UI / theory / math fallback (not monospace)."""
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


def load_mono_font(size):
    """Monospace font for the IDE code editor / terminal."""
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


def _lerp_color(c1, c2, t):
    """Linearly interpolate between two RGB tuples."""
    t = max(0.0, min(1.0, t))
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def _parse_color(color_str):
    """Parse a hex color string like '#89b4fa' to RGB tuple."""
    if isinstance(color_str, (list, tuple)):
        return tuple(color_str)
    if isinstance(color_str, str) and color_str.startswith("#"):
        hex_str = color_str[1:]
        if len(hex_str) == 3:
            hex_str = "".join(c * 2 for c in hex_str)
        try:
            return (int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16))
        except ValueError:
            pass
    return ACCENT


# ---------------------------------------------------------------------------
# Canvas class
# ---------------------------------------------------------------------------
class Canvas:
    """A drawing surface for non-IDE scene types.

    Maintains layers of draw operations that can be partially revealed
    via a `progress` parameter (0.0 → 1.0) for animation.
    """

    def __init__(self, width=WIDTH, height=HEIGHT, bg=BG):
        self.width = width
        self.height = height
        self.bg = bg
        self.layers: list[dict] = []

    # -- layer accumulation ---------------------------------------------------

    def draw_path(self, points, color=ACCENT, width=3, layer="default"):
        """Append a polyline path (list of (x,y) tuples)."""
        self.layers.append({
            "type": "path",
            "points": list(points),
            "color": color,
            "width": width,
            "layer": layer,
        })

    def draw_rect(self, x, y, w, h, fill=None, outline=None, width=2, layer="default"):
        self.layers.append({
            "type": "rect",
            "xy": (x, y, x + w, y + h),
            "fill": fill,
            "outline": outline,
            "width": width,
            "layer": layer,
        })

    def draw_circle(self, cx, cy, r, fill=None, outline=None, width=2, layer="default"):
        self.layers.append({
            "type": "ellipse",
            "xy": (cx - r, cy - r, cx + r, cy + r),
            "fill": fill,
            "outline": outline,
            "width": width,
            "layer": layer,
        })

    def draw_arrow(self, start, end, color=MUTED, width=2, head_size=12, layer="default"):
        self.layers.append({
            "type": "arrow",
            "start": start,
            "end": end,
            "color": color,
            "width": width,
            "head_size": head_size,
            "layer": layer,
        })

    def draw_text(self, x, y, text, color=TEXT, font_size=24, layer="default"):
        self.layers.append({
            "type": "text",
            "pos": (x, y),
            "text": text,
            "color": color,
            "font_size": font_size,
            "layer": layer,
        })

    def draw_node(self, x, y, text, shape="rect", fill=PANEL, outline=ACCENT,
                  text_color=TEXT, font_size=20, padding=12, layer="default"):
        self.layers.append({
            "type": "node",
            "pos": (x, y),
            "text": text,
            "shape": shape,
            "fill": fill,
            "outline": outline,
            "text_color": text_color,
            "font_size": font_size,
            "padding": padding,
            "layer": layer,
        })

    def draw_pointer(self, x, y, style="arrow", color=YELLOW, layer="default"):
        self.layers.append({
            "type": "pointer",
            "pos": (x, y),
            "style": style,
            "color": color,
            "layer": layer,
        })

    def draw_equation(self, x, y, latex_str, color=TEXT, font_size=32,
                      highlight_terms=None, highlight_color=YELLOW, layer="default"):
        self.layers.append({
            "type": "equation",
            "pos": (x, y),
            "latex": latex_str,
            "color": color,
            "font_size": font_size,
            "highlight_terms": highlight_terms or [],
            "highlight_color": highlight_color,
            "layer": layer,
        })

    def draw_glow(self, cx, cy, radius=60, color=ACCENT, alpha=40, layer="default"):
        self.layers.append({
            "type": "glow",
            "center": (cx, cy),
            "radius": radius,
            "color": color,
            "alpha": alpha,
            "layer": layer,
        })

    def draw_rounded_rect(self, x, y, w, h, radius=8, fill=None, outline=None, width=2, layer="default"):
        self.layers.append({
            "type": "rounded_rect",
            "xy": (x, y, x + w, y + h),
            "radius": radius,
            "fill": fill,
            "outline": outline,
            "width": width,
            "layer": layer,
        })

    # -- rendering ------------------------------------------------------------

    def render(self, progress=1.0, reveal_from=None, active_layers=None):
        """Render all layers up to `progress` (0-1).

        If reveal_from is set, layers are revealed based on their
        insertion order: progress 0 = none visible, 1 = all visible.
        """
        img = Image.new("RGB", (self.width, self.height), self.bg)
        draw = ImageDraw.Draw(img)

        visible = self.layers
        if active_layers is not None:
            visible = [l for l in visible if l.get("layer", "default") in active_layers]

        if reveal_from is not None and progress < 1.0:
            n = max(1, int(progress * len(visible)))
            visible = visible[:n]

        for op in visible:
            self._render_op(draw, img, op, progress)

        return img

    @staticmethod
    def _ensure_color(c):
        """Ensure a color value is a tuple, not a string or list."""
        if c is None:
            return TEXT
        if isinstance(c, str):
            return _parse_color(c)
        if isinstance(c, (list, tuple)):
            return tuple(c)
        return TEXT

    def _render_op(self, draw, img, op, progress):
        t = op["type"]
        ec = self._ensure_color

        if t == "path":
            pts = op["points"]
            if len(pts) < 2:
                return
            # Partial reveal
            n = max(2, int(progress * len(pts)))
            vis = pts[:n]
            color = ec(op["color"])
            for i in range(len(vis) - 1):
                p1 = tuple(vis[i]) if not isinstance(vis[i], tuple) else vis[i]
                p2 = tuple(vis[i + 1]) if not isinstance(vis[i + 1], tuple) else vis[i + 1]
                draw.line([p1, p2], fill=color, width=op["width"])

        elif t == "rect":
            draw.rectangle(op["xy"], fill=ec(op.get("fill")), outline=ec(op.get("outline")), width=op["width"])

        elif t == "ellipse":
            draw.ellipse(op["xy"], fill=ec(op.get("fill")), outline=ec(op.get("outline")), width=op["width"])

        elif t == "rounded_rect":
            self._draw_rounded_rect(draw, op)

        elif t == "arrow":
            self._draw_arrow(draw, op)

        elif t == "text":
            font = load_font(op["font_size"])
            draw.text(op["pos"], op["text"], fill=ec(op["color"]), font=font)

        elif t == "node":
            self._draw_node(draw, op)

        elif t == "pointer":
            self._draw_pointer(draw, op)

        elif t == "equation":
            self._draw_equation(draw, img, op)

        elif t == "glow":
            self._draw_glow(img, op)

    # -- shape helpers --------------------------------------------------------

    def _draw_arrow(self, draw, op):
        sx, sy = op["start"]
        ex, ey = op["end"]
        color = self._ensure_color(op["color"])
        w = op["width"]
        hs = op["head_size"]

        draw.line([(sx, sy), (ex, ey)], fill=color, width=w)

        angle = math.atan2(ey - sy, ex - sx)
        a1 = angle + math.radians(150)
        a2 = angle - math.radians(150)
        draw.line([(ex, ey), (ex + hs * math.cos(a1), ey + hs * math.sin(a1))],
                   fill=color, width=w)
        draw.line([(ex, ey), (ex + hs * math.cos(a2), ey + hs * math.sin(a2))],
                   fill=color, width=w)

    def _draw_rounded_rect(self, draw, op):
        x1, y1, x2, y2 = op["xy"]
        r = op["radius"]
        fill = self._ensure_color(op.get("fill"))
        outline = self._ensure_color(op.get("outline"))
        w = op["width"]

        # Four corners
        draw.pieslice([x1, y1, x1 + 2 * r, y1 + 2 * r], 180, 270, fill=fill, outline=outline, width=w)
        draw.pieslice([x2 - 2 * r, y1, x2, y1 + 2 * r], 270, 360, fill=fill, outline=outline, width=w)
        draw.pieslice([x1, y2 - 2 * r, x1 + 2 * r, y2], 90, 180, fill=fill, outline=outline, width=w)
        draw.pieslice([x2 - 2 * r, y2 - 2 * r, x2, y2], 0, 90, fill=fill, outline=outline, width=w)

        # Fill interior rectangles
        draw.rectangle([x1 + r, y1, x2 - r, y2], fill=fill)
        draw.rectangle([x1, y1 + r, x1 + r, y2 - r], fill=fill)
        draw.rectangle([x2 - r, y1 + r, x2, y2 - r], fill=fill)

        if outline:
            draw.line([(x1 + r, y1), (x2 - r, y1)], fill=outline, width=w)
            draw.line([(x1 + r, y2), (x2 - r, y2)], fill=outline, width=w)
            draw.line([(x1, y1 + r), (x1, y2 - r)], fill=outline, width=w)
            draw.line([(x2, y1 + r), (x2, y2 - r)], fill=outline, width=w)

    def _draw_node(self, draw, op):
        x, y = op["pos"]
        text = op["text"]
        pad = op["padding"]
        fs = op["font_size"]
        font = load_font(fs)
        bbox = font.getbbox(text)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        fill = self._ensure_color(op.get("fill"))
        outline = self._ensure_color(op.get("outline"))
        text_color = self._ensure_color(op.get("text_color", TEXT))

        if op["shape"] == "rect":
            rx, ry = x - tw // 2 - pad, y - th // 2 - pad
            rw, rh = tw + 2 * pad, th + 2 * pad
            self._draw_rounded_rect(draw, {
                "xy": (rx, ry, rx + rw, ry + rh),
                "radius": 8,
                "fill": fill,
                "outline": outline,
                "width": 2,
            })
            draw.text((x - tw // 2, y - th // 2), text, fill=text_color, font=font)

        elif op["shape"] == "circle":
            r = max(tw, th) // 2 + pad
            draw.ellipse([x - r, y - r, x + r, y + r], fill=fill, outline=outline, width=2)
            draw.text((x - tw // 2, y - th // 2), text, fill=text_color, font=font)

        elif op["shape"] == "diamond":
            r = max(tw, th) // 2 + pad
            pts = [(x, y - r), (x + r, y), (x, y + r), (x - r, y)]
            draw.polygon(pts, fill=fill, outline=outline)
            draw.text((x - tw // 2, y - th // 2), text, fill=text_color, font=font)

    def _draw_pointer(self, draw, op):
        x, y = op["pos"]
        color = self._ensure_color(op["color"])
        style = op["style"]

        if style == "arrow":
            # Downward arrow pointer
            draw.polygon([(x, y), (x - 10, y - 18), (x + 10, y - 18)], fill=color)
            draw.rectangle([(x - 4, y - 18), (x + 4, y - 36)], fill=color)
        elif style == "dot":
            draw.ellipse([(x - 8, y - 8), (x + 8, y + 8)], fill=color)
        elif style == "ring":
            draw.ellipse([(x - 10, y - 10), (x + 10, y + 10)], outline=color, width=3)
        else:
            # Default arrow cursor
            draw.polygon([(x, y), (x, y + 22), (x + 7, y + 17)], fill=color)
            draw.polygon([(x, y + 22), (x + 7, y + 17), (x + 14, y + 24)], fill=color)

    def _draw_equation(self, draw, img, op):
        """Render a LaTeX-style equation via matplotlib mathtext."""
        x, y = op["pos"]
        latex = op["latex"]
        color = self._ensure_color(op["color"])
        fs = op["font_size"]

        result = render_latex_to_image(latex, fontsize=fs, color=color)
        if result is not None:
            eq_img, _ew, _eh = result
            target_w = min(self.width - 100, eq_img.width)
            if eq_img.width > target_w:
                scale = target_w / eq_img.width
                eq_img = eq_img.resize(
                    (int(eq_img.width * scale), int(eq_img.height * scale)),
                    Image.LANCZOS,
                )
            img.paste(eq_img, (int(x), int(y)), eq_img)
            return

        # Readable fallback — strip LaTeX commands, never dump raw backslashes
        font = load_font(fs)
        draw.text((x, y), _latex_to_plain(latex), fill=color, font=font)

    def _draw_glow(self, img, op):
        """Draw a soft radial glow effect."""
        cx, cy = op["center"]
        r = op["radius"]
        color = self._ensure_color(op["color"])
        alpha = op["alpha"]

        glow = Image.new("RGBA", img.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)

        for i in range(r, 0, -2):
            a = int(alpha * (i / r))
            c = color + (a,)
            gd.ellipse([cx - i, cy - i, cx + i, cy + i], fill=c)

        img_rgba = img.convert("RGBA")
        img_rgba = Image.alpha_composite(img_rgba, glow)
        img.paste(img_rgba.convert("RGB"))


# ---------------------------------------------------------------------------
# Convenience: cached render for static frames
# ---------------------------------------------------------------------------
@lru_cache(maxsize=256)
def cached_render(layers_key, progress, width, height, bg_r, bg_g, bg_b):
    """Cache rendered frames. layers_key is a JSON-serialised layer list."""
    import json
    layers = json.loads(layers_key)
    c = Canvas(width, height, (bg_r, bg_g, bg_b))
    c.layers = layers
    return c.render(progress=progress)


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


def _latex_to_plain(latex_str: str) -> str:
    """Best-effort human-readable fallback when mathtext fails."""
    s = _sanitize_mathtext(latex_str)
    while r"\\" in s:
        s = s.replace(r"\\", "\\")
    replacements = [
        (r"\cdots", "…"), (r"\ldots", "…"),
        (r"\sigma", "σ"), (r"\theta", "θ"), (r"\alpha", "α"),
        (r"\beta", "β"), (r"\nabla", "∇"), (r"\partial", "∂"),
        (r"\infty", "∞"), (r"\times", "×"), (r"\cdot", "·"),
        (r"\sum", "Σ"), (r"\frac", ""), (r"\hat", ""),
        ("{", ""), ("}", ""), ("\\", ""),
    ]
    for a, b in replacements:
        s = s.replace(a, b)
    return s.strip() or "equation"


def render_latex_to_image(latex_str, fontsize=56, color=(217, 224, 238), dpi=160):
    """Render a LaTeX string to a PIL Image using matplotlib mathtext.

    Returns (Image, bbox_width, bbox_height) or None on failure.
    """
    sanitized = _sanitize_mathtext(latex_str)
    sanitized = sanitized.rstrip("+-=*/ ")

    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from io import BytesIO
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
                0.5, 0.5, f"${formula}$",
                fontsize=fontsize, color=hex_color,
                ha="center", va="center",
            )
            buf = BytesIO()
            fig.savefig(
                buf, format="png", dpi=dpi, transparent=True,
                bbox_inches="tight", pad_inches=0.35,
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
