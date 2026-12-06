"""Icons for Manim theory diagrams — colors/fonts match the IDE theme."""

from __future__ import annotations

import numpy as np

from scribeo.boards import SCENE as THEME  # the board (boards.py); default = IDE theme
from scribeo.canvas import mono_font_family

# IDE warm palette (same as canvas.py / manim_engine.PALETTE)
TEAL = THEME["green"]
PINK = THEME["orange"]
ORANGE = THEME["orange"]
CYAN = THEME["accent"]
RED = THEME["red"]
WHITE = THEME["text"]
MUTED = THEME["muted"]
GOLD = THEME["yellow"]


_BOARD_TEXT_MIN = 72


def _default_font() -> str | None:
    """The board's font; the default board uses the code editor's monospace."""
    return THEME["font"] or mono_font_family()


def sketch_text(
    content: str,
    font_size: int = 28,
    color: str = TEAL,
    weight: str = "NORMAL",
    font: str | None = None,
    **kwargs,
):
    """Render text in the IDE mono font by default (Consolas when available)."""
    from manim import Text

    content = (content or "").replace("\\n", "\n")
    chosen_font = font if font is not None else _default_font()
    kw = {"font_size": font_size, "color": color, "weight": weight, **kwargs}
    if chosen_font:
        # Manim squeezes the spacing of proportional fonts at small sizes
        # ("API SERVER" -> "APISERVER"); board fonts are drawn large and scaled
        # down instead. The default board's monospace is left exactly as it was.
        upscale = THEME["font"] and chosen_font == THEME["font"] and font_size < _BOARD_TEXT_MIN
        try:
            if upscale:
                big = Text(content, font=chosen_font, **{**kw, "font_size": _BOARD_TEXT_MIN})
                return big.scale(font_size / _BOARD_TEXT_MIN)
            return Text(content, font=chosen_font, **kw)
        except Exception:
            pass
    try:
        return Text(content, **kw)
    except Exception:
        return Text(content, font_size=font_size, color=color)


def icon_phone(color: str = PINK, height: float = 2.4, with_feed: bool = True):
    """Smartphone outline with optional mini social feed."""
    from manim import Circle, Line, Polygon, RoundedRectangle, Text, VGroup

    w = height * 0.52
    body = RoundedRectangle(
        width=w,
        height=height,
        corner_radius=0.12,
        stroke_color=color,
        stroke_width=5,
        fill_opacity=0,
    )
    # notch / speaker
    notch = Line(
        [-w * 0.12, height * 0.42, 0],
        [w * 0.12, height * 0.42, 0],
        stroke_color=color,
        stroke_width=3,
    )
    group = VGroup(body, notch)

    if with_feed:
        # simplified feed cards inside phone
        y0 = height * 0.22
        for i, (uname, mcol) in enumerate((("DEVOPS_DAN", GOLD), ("AISHA_K", TEAL))):
            y = y0 - i * height * 0.38
            card_h = height * 0.28
            card_w = w * 0.72
            # landscape rectangle
            img = RoundedRectangle(
                width=card_w,
                height=card_h * 0.55,
                corner_radius=0.04,
                stroke_color=mcol,
                stroke_width=2,
                fill_opacity=0,
            )
            # tiny mountain + sun
            mountains = Polygon(
                [-card_w * 0.35, -card_h * 0.05, 0],
                [-card_w * 0.1, card_h * 0.12, 0],
                [card_w * 0.05, -card_h * 0.05, 0],
                [card_w * 0.25, card_h * 0.08, 0],
                [card_w * 0.4, -card_h * 0.05, 0],
                stroke_color=mcol,
                stroke_width=1.5,
                fill_opacity=0,
            )
            sun = Circle(radius=0.06, stroke_color=ORANGE, stroke_width=2, fill_opacity=0)
            sun.shift([card_w * 0.22, card_h * 0.12, 0])
            img_group = VGroup(img, mountains, sun)
            img_group.move_to([0, y, 0])

            name = Text(uname, font_size=10, color=WHITE)
            try:
                name = sketch_text(uname, font_size=10, color=WHITE, weight="NORMAL")
            except Exception:
                pass
            name.next_to(img_group, direction=np.array([0, 1, 0]), buff=0.04)
            # heart + comment dots
            heart = Text("♡", font_size=12, color=color)
            heart.next_to(img_group, direction=np.array([0, -1, 0]), buff=0.03).shift(
                [-card_w * 0.25, 0, 0]
            )
            group.add(name, img_group, heart)

    return group


def icon_load_balancer(color: str = TEAL, scale: float = 1.0):
    """Diamond → three branch squares (classic LB glyph)."""
    from manim import Line, Polygon, Square, VGroup

    diamond = Polygon(
        [-0.55, 0, 0],
        [0, 0.45, 0],
        [0.35, 0, 0],
        [0, -0.45, 0],
        stroke_color=color,
        stroke_width=5,
        fill_opacity=0,
    )
    # trunk from diamond to branches
    trunk = Line([0.35, 0, 0], [0.7, 0, 0], stroke_color=color, stroke_width=4)
    spine = Line([0.7, 0.45, 0], [0.7, -0.45, 0], stroke_color=color, stroke_width=4)
    boxes = VGroup()
    for dy in (0.45, 0.0, -0.45):
        arm = Line([0.7, dy, 0], [1.05, dy, 0], stroke_color=color, stroke_width=4)
        sq = Square(side_length=0.28, stroke_color=color, stroke_width=4, fill_opacity=0)
        sq.move_to([1.25, dy, 0])
        boxes.add(arm, sq)
    g = VGroup(diamond, trunk, spine, boxes)
    g.scale(scale)
    return g


def icon_server(color: str = TEAL, scale: float = 1.0, units: int = 2):
    """Stacked server rack units with LED dots + slot lines."""
    from manim import Circle, Line, RoundedRectangle, VGroup

    units = max(1, min(4, units))
    group = VGroup()
    h = 0.42
    gap = 0.08
    total_h = units * h + (units - 1) * gap
    y0 = total_h / 2 - h / 2
    for i in range(units):
        y = y0 - i * (h + gap)
        rack = RoundedRectangle(
            width=1.35,
            height=h,
            corner_radius=0.06,
            stroke_color=color,
            stroke_width=4,
            fill_opacity=0,
        )
        rack.move_to([0, y, 0])
        led1 = Circle(
            radius=0.05, stroke_color=color, stroke_width=2, fill_color=color, fill_opacity=0.8
        )
        led2 = Circle(
            radius=0.05, stroke_color=color, stroke_width=2, fill_color=color, fill_opacity=0.8
        )
        led1.move_to([-0.45, y, 0])
        led2.move_to([-0.28, y, 0])
        slot1 = Line([0.0, y + 0.08, 0], [0.5, y + 0.08, 0], stroke_color=color, stroke_width=2)
        slot2 = Line([0.0, y - 0.08, 0], [0.5, y - 0.08, 0], stroke_color=color, stroke_width=2)
        group.add(rack, led1, led2, slot1, slot2)
    group.scale(scale)
    return group


def icon_server_farm(color: str = TEAL, scale: float = 1.0, count: int = 2):
    """Two server stacks side by side."""
    from manim import VGroup

    g = VGroup()
    for i in range(count):
        s = icon_server(color=color, scale=scale * 0.85, units=2)
        s.shift([i * 1.55 * scale, 0, 0])
        g.add(s)
    g.move_to([0.0, 0.0, 0.0])
    return g


def icon_database(color: str = ORANGE, scale: float = 1.0):
    """Cylinder database glyph."""
    from manim import Ellipse, Line, VGroup

    top = Ellipse(width=1.2, height=0.35, stroke_color=color, stroke_width=5, fill_opacity=0)
    top.shift([0, 0.55, 0])
    mid = Ellipse(width=1.2, height=0.35, stroke_color=color, stroke_width=3, fill_opacity=0)
    bot = Ellipse(width=1.2, height=0.35, stroke_color=color, stroke_width=5, fill_opacity=0)
    bot.shift([0, -0.55, 0])
    left = Line([-0.6, 0.55, 0], [-0.6, -0.55, 0], stroke_color=color, stroke_width=5)
    right = Line([0.6, 0.55, 0], [0.6, -0.55, 0], stroke_color=color, stroke_width=5)
    # fill level line
    level = Ellipse(width=1.05, height=0.28, stroke_color=color, stroke_width=3, fill_opacity=0)
    level.shift([0, -0.25, 0])
    g = VGroup(top, mid, bot, left, right, level)
    g.scale(scale)
    return g


def icon_redis(color: str = RED, scale: float = 1.0):
    """Isometric-ish Redis cube with shapes on top."""
    from manim import Circle, Polygon, RegularPolygon, Triangle, VGroup

    # front face
    front = Polygon(
        [-0.7, -0.5, 0],
        [0.5, -0.5, 0],
        [0.5, 0.5, 0],
        [-0.7, 0.5, 0],
        stroke_color=color,
        stroke_width=5,
        fill_opacity=0,
    )
    # top face
    top = Polygon(
        [-0.7, 0.5, 0],
        [-0.35, 0.85, 0],
        [0.85, 0.85, 0],
        [0.5, 0.5, 0],
        stroke_color=color,
        stroke_width=5,
        fill_opacity=0,
    )
    # side face
    side = Polygon(
        [0.5, -0.5, 0],
        [0.85, -0.15, 0],
        [0.85, 0.85, 0],
        [0.5, 0.5, 0],
        stroke_color=color,
        stroke_width=5,
        fill_opacity=0,
    )
    # shapes on top
    circ = Circle(radius=0.1, stroke_color=WHITE, stroke_width=2, fill_opacity=0).move_to(
        [-0.2, 0.7, 0]
    )
    tri = (
        Triangle(stroke_color=WHITE, stroke_width=2, fill_opacity=0)
        .scale(0.12)
        .move_to([0.15, 0.7, 0])
    )
    star = (
        RegularPolygon(5, stroke_color=WHITE, stroke_width=2, fill_opacity=0)
        .scale(0.1)
        .move_to([0.45, 0.72, 0])
    )
    g = VGroup(front, top, side, circ, tri, star)
    g.scale(scale)
    return g


def icon_dns(color: str = ORANGE, scale: float = 1.0):
    """Open-book DNS glyph."""
    from manim import Line, Polygon, VGroup

    left = Polygon(
        [0, 0.5, 0],
        [-0.7, 0.35, 0],
        [-0.7, -0.45, 0],
        [0, -0.3, 0],
        stroke_color=color,
        stroke_width=4,
        fill_opacity=0,
    )
    right = Polygon(
        [0, 0.5, 0],
        [0.7, 0.35, 0],
        [0.7, -0.45, 0],
        [0, -0.3, 0],
        stroke_color=color,
        stroke_width=4,
        fill_opacity=0,
    )
    spine = Line([0, 0.5, 0], [0, -0.3, 0], stroke_color=color, stroke_width=3)
    # page lines
    lines = VGroup(
        Line([-0.5, 0.15, 0], [-0.15, 0.2, 0], stroke_color=color, stroke_width=1.5),
        Line([-0.5, 0.0, 0], [-0.15, 0.05, 0], stroke_color=color, stroke_width=1.5),
        Line([0.15, 0.2, 0], [0.5, 0.15, 0], stroke_color=color, stroke_width=1.5),
        Line([0.15, 0.05, 0], [0.5, 0.0, 0], stroke_color=color, stroke_width=1.5),
    )
    g = VGroup(left, right, spine, lines)
    g.scale(scale)
    return g


def icon_table_card(
    title: str,
    fields: list[str],
    color: str = ORANGE,
    width: float = 2.4,
    icon: str | None = None,
):
    """DB schema card: header + fields (USERS / PHOTOS style).

    Built for tutorial readability: header title is explicit, field rows use
    monospace when available, and long cell text is scaled to stay inside the
    card instead of overflowing or vanishing.
    """
    from manim import Line, RoundedRectangle, VGroup

    lines = [str(f) for f in (fields or [])][:8]
    n_rows = max(1, len(lines))
    row_h = 0.30
    header_h = 0.44
    h = header_h + 0.12 + row_h * n_rows + 0.16
    # Widen card a bit when the longest field is a wide pipe table.
    if lines:
        longest = max(len(s) for s in lines)
        width = max(width, min(3.6, 1.4 + longest * 0.11))

    box = RoundedRectangle(
        width=width,
        height=h,
        corner_radius=0.1,
        stroke_color=color,
        stroke_width=4,
        fill_opacity=0,
    )
    divider = Line(
        [-width / 2 + 0.1, h / 2 - header_h, 0],
        [width / 2 - 0.1, h / 2 - header_h, 0],
        stroke_color=color,
        stroke_width=3,
    )
    header = (title or "TABLE").strip() or "TABLE"
    title_m = sketch_text(header.upper()[:28], font_size=20, color=color)
    if title_m.width > width - 0.28:
        title_m.scale_to_fit_width(width - 0.28)
    title_m.move_to([0, h / 2 - header_h / 2, 0])

    field_mobs = VGroup()
    y = h / 2 - header_h - 0.22
    for i, f in enumerate(lines):
        # Header row (first) slightly brighter / bolder for column names
        is_header_row = i == 0 and ("|" in f or f.lower() in ("id", "name", "key"))
        tm = sketch_text(
            f,
            font_size=15,
            color=color if is_header_row else WHITE,
            weight="BOLD" if is_header_row else "NORMAL",
            font="Consolas",
        )
        if tm.width > width - 0.32:
            tm.scale_to_fit_width(width - 0.32)
        # Left-pad field text inside the card
        tm.move_to([-width / 2 + 0.16 + tm.width / 2, y, 0])
        field_mobs.add(tm)
        y -= row_h

    if not lines:
        # Empty fields still show a placeholder so the card isn't a blank frame
        ph = sketch_text("…", font_size=18, color=MUTED, weight="NORMAL")
        ph.move_to([0, y, 0])
        field_mobs.add(ph)

    g = VGroup(box, divider, title_m, field_mobs)
    return g


def build_icon(shape: str, color: str | None = None, scale: float = 1.0, **kwargs):
    """Dispatch by shape name used in diagram JSON."""
    shape = (shape or "box").lower().replace("-", "_")
    if shape in ("phone", "mobile", "client_phone"):
        return icon_phone(
            color=color or PINK, height=2.2 * scale, with_feed=kwargs.get("with_feed", True)
        )
    if shape in ("load_balancer", "lb", "balancer"):
        return icon_load_balancer(color=color or TEAL, scale=scale)
    if shape in ("server", "app", "app_server"):
        return icon_server(color=color or TEAL, scale=scale, units=int(kwargs.get("units", 2)))
    if shape in ("servers", "server_farm", "server_group"):
        return icon_server_farm(color=color or TEAL, scale=scale, count=int(kwargs.get("count", 2)))
    if shape in ("database", "db", "postgres", "sql"):
        return icon_database(color=color or ORANGE, scale=scale)
    if shape in ("redis", "cache", "cube"):
        return icon_redis(color=color or RED, scale=scale)
    if shape in ("dns", "book"):
        return icon_dns(color=color or ORANGE, scale=scale)
    if shape in ("table", "schema", "card"):
        return icon_table_card(
            title=kwargs.get("title") or kwargs.get("label") or "TABLE",
            fields=kwargs.get("fields") or [],
            color=color or ORANGE,
            width=float(kwargs.get("card_width", 2.4)),
        )
    return None
