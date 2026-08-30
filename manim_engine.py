"""Manim diagram renderer for theory tutorials.

Neon icon diagrams (phone, LB, servers, DB, …) animated with Create/Write/GrowArrow.
Timed to narration. No Excalidraw / Mermaid / PIL sketch path.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

import numpy as np

from canvas import HEIGHT as CANVAS_H
from canvas import THEME, mono_font_family
from canvas import WIDTH as CANVAS_W
from paths import MANIM_CACHE_DIR


def _stable_seed(*parts) -> int:
    """Deterministic replacement for abs(hash(x)) — Python's str hash is

    salted per-process, so identical diagram JSON rendered the same way
    would still shuffle its random shapes (network/blob/binary_tree/…)
    on every run while the on-disk cache key stayed unchanged.
    """
    payload = "|".join(str(p) for p in parts).encode("utf-8")
    digest = hashlib.sha1(payload).digest()
    return int.from_bytes(digest[:4], "big")


# Shared, content-hashed Manim clip cache — see paths.py for the repo layout.
ASSETS_MANIM_DIR = str(MANIM_CACHE_DIR)
# Frame size follows canvas.WIDTH/HEIGHT, which SYNC_VIDEO_RATIO drives — so a
# 9:16 render produces 1080x1920 Manim clips instead of letterboxed 16:9 ones.
# The short side is always 8.0 Manim units (Manim's own default frame height),
# so a diagram authored in pixel coordinates keeps the same on-screen scale in
# either orientation.
PIXEL_W, PIXEL_H = CANVAS_W, CANVAS_H
_UNITS_PER_PX = 8.0 / min(PIXEL_W, PIXEL_H)
FRAME_W, FRAME_H = PIXEL_W * _UNITS_PER_PX, PIXEL_H * _UNITS_PER_PX

# IDE warm-charcoal palette (shared with canvas.py / the editor frames).
BG = THEME["bg"]
PALETTE = {
    "white": THEME["text"],
    "ink": THEME["text"],
    "gray": THEME["muted"],
    "muted": THEME["muted"],
    "yellow": THEME["yellow"],
    "orange": THEME["orange"],
    "salmon": THEME["orange"],
    "pink": THEME["orange"],
    "red": THEME["red"],
    "blue": THEME["accent"],
    "cyan": THEME["accent"],
    "teal": THEME["green"],
    "green": THEME["green"],
}

ICON_SHAPES = {
    "phone", "mobile", "client_phone",
    "load_balancer", "lb", "balancer",
    "server", "app", "app_server", "servers", "server_farm", "server_group",
    "database", "db", "postgres", "sql",
    "redis", "cache", "cube",
    "dns", "book",
    "table", "schema", "card",
}

# Shapes that are plain, empty containers (a rectangle, circle, diamond, …) —
# a label reads naturally CENTERED inside these, flowchart-node style. Every
# other custom pictogram built further below (thread, cpu, gear, lock,
# robot, docker, …) draws its own internal detail (pins, dots, lifelines,
# a keyhole, …) that a centered label would land directly on top of, so
# those fall through to the "icon on top, caption below" treatment instead —
# the same pattern ICON_SHAPES already uses via build_icon's label_room.
# Default to this "caption below" behavior for anything NOT in this set,
# rather than the reverse, so a shape added later doesn't silently regress
# into the overlap this set exists to prevent.
CONTAINER_SHAPES = {
    "box", "circle", "diamond", "hexagon", "triangle", "star", "pentagon",
    "octagon", "cylinder", "capsule", "stadium", "parallelogram", "trapezoid",
    "process", "decision", "data", "terminator", "use_case", "shield",
    "function", "blob", "wave", "cloud",
}

# NOTE: there used to be a BUILTIN_SHAPES constant here documenting the
# geometry/glyph shapes below. It was dead — referenced nowhere, dispatch
# never consulted it — and it was wrong (heptagon/decagon/heart/donut were
# listed but never implemented, silently falling back to a plain box).
# catalog.py is now the single source of truth for shape names; it is
# checked against this file's actual dispatch by tests/test_catalog_sync.py.


def manim_available() -> bool:
    try:
        import manim  # noqa: F401
        return True
    except ImportError:
        return False


def _ensure_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)


def _color(name, default="white") -> str:
    if name is None:
        return PALETTE[default]
    if isinstance(name, str) and name.startswith("#"):
        return name
    return PALETTE.get(str(name).lower(), PALETTE[default])


def _to_manim(x: float, y: float) -> np.ndarray:
    """Pixel (y-down) → Manim coords (centered, y-up)."""
    return np.array([
        (x / PIXEL_W - 0.5) * FRAME_W,
        (0.5 - y / PIXEL_H) * FRAME_H,
        0.0,
    ])


def _size(w: float, h: float) -> tuple[float, float]:
    return w / PIXEL_W * FRAME_W, h / PIXEL_H * FRAME_H


def _text(content: str, font_size: int = 24, color: str = "#FFFFFF", font: str | None = None, **kwargs):
    """IDE-matching monospace text (same font/colors as the code editor)."""
    from manim_icons import sketch_text
    weight = kwargs.pop("weight", "NORMAL")
    chosen = font if font is not None else mono_font_family()
    try:
        return sketch_text(content, font_size=font_size, color=color, weight=weight, font=chosen, **kwargs)
    except Exception:
        from manim import Text
        content = (content or "").replace("\\n", "\n")
        return Text(content, font_size=font_size, color=color)


def _label_lines(text) -> list[str]:
    """Split a node/edge label into non-empty visual lines."""
    raw = str(text or "").replace("\\n", "\n")
    return [ln.strip() for ln in raw.split("\n") if ln.strip()]


def _fit_mobject(mob, max_w: float, max_h: float, pad: float = 0.88):
    """Scale a mobject down to fit inside max_w x max_h (no upscale)."""
    if mob is None:
        return mob
    try:
        if max_w > 1e-6 and mob.width > max_w * pad:
            mob.scale_to_fit_width(max_w * pad)
        if max_h > 1e-6 and mob.height > max_h * pad:
            mob.scale_to_fit_height(max_h * pad)
    except Exception:
        pass
    return mob


def _stacked_text(lines: list[str], font_size: int, color: str, *, weight: str = "BOLD",
                  font: str | None = None, buff: float = 0.08):
    """Multi-line label as a vertical VGroup (single line returns plain Text)."""
    from manim import VGroup
    cleaned = [ln for ln in lines if ln]
    if not cleaned:
        return _text(" ", font_size=font_size, color=color, weight=weight, font=font)
    if len(cleaned) == 1:
        return _text(cleaned[0], font_size=font_size, color=color, weight=weight, font=font)
    parts = [
        _text(ln, font_size=font_size, color=color, weight=weight, font=font)
        for ln in cleaned
    ]
    g = VGroup(*parts)
    g.arrange(direction=np.array([0, -1, 0]), buff=buff, center=True)
    return g


def _pill_badge(lab, color: str, pad_x: float = 0.14, pad_y: float = 0.08):
    """Wrap a text mobject in a solid rounded pill (dark fill) so it stays
    legible over any diagram background — shared by edge labels and
    annotations, which used to render as bare colored text with nothing
    behind it."""
    from manim import RoundedRectangle, VGroup

    bg = RoundedRectangle(
        width=float(lab.width) + pad_x * 2,
        height=float(lab.height) + pad_y * 2,
        corner_radius=0.08,
        stroke_width=1.5,
        stroke_color=color,
        fill_color=BG,
        fill_opacity=0.94,
    )
    bg.move_to(lab.get_center())
    return VGroup(bg, lab)


def _clamp_to_frame(mob, margin: float = 0.15):
    """Keep a mobject fully on-frame (used after any manual repositioning)."""
    pos = mob.get_center()
    max_x = FRAME_W / 2 - mob.width / 2 - margin
    max_y = FRAME_H / 2 - mob.height / 2 - margin
    pos[0] = float(np.clip(pos[0], -max_x, max_x))
    pos[1] = float(np.clip(pos[1], -max_y, max_y))
    mob.move_to(pos)
    return mob


def _boxes_overlap(a: tuple, b: tuple) -> bool:
    """AABB overlap test for (x0, y0, x1, y1) boxes in Manim coordinates."""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 < bx1 and ax1 > bx0 and ay0 < by1 and ay1 > by0


def _edge_label_badge(text: str, color: str, start: np.ndarray, end: np.ndarray,
                       obstacle_boxes: list | None = None):
    """Readable edge label: sit off the arrow (prefer above), on a solid pill.

    Midpoint-on-arrow placement collides with short edges and fat table cards
    (classic SELF JOIN failure). Perpendicular offset + dark fill keeps the
    join condition legible like a real tutorial callout.

    `obstacle_boxes` (node boxes + every earlier edge label already placed)
    lets a fan-in/fan-out of edges into one node — e.g. three threads all
    pointing at one lock — avoid stacking their labels on top of each other.
    Every candidate used to prefer "above the arrow" unconditionally, so
    for a fan of edges converging from different angles, several labels'
    "above" landed in the same patch of screen (e.g. two different threads'
    labels both crowding the gap between them, reading as if the wrong
    thread was still waiting). Now it falls back to the other side of the
    arrow, then a bigger lift, before accepting an overlap.
    """
    lab = _stacked_text(_label_lines(text), font_size=20, color=color, weight="BOLD")
    vec = end - start
    length = float(np.linalg.norm(vec[:2]))
    if length < 1e-6:
        unit = np.array([1.0, 0.0, 0.0])
        mid = start.copy()
    else:
        unit = vec / length
        mid = (start + end) / 2.0
    # Rotate 90°; the "upward" perpendicular is the preferred (not only) side.
    perp = np.array([-unit[1], unit[0], 0.0])
    if perp[1] < 0:
        perp = -perp
    # Short edges need more lift so text clears both node borders.
    lift = max(0.55, min(1.1, 0.45 + 0.65 * (1.5 / max(length, 0.35))))
    # Also cap label width to the free gap so it never spans into both boxes.
    free_w = max(0.9, length * 0.7)
    _fit_mobject(lab, free_w, 0.7, pad=0.95)
    badge = _pill_badge(lab, color)

    def box_at(p):
        hw, hh = badge.width / 2, badge.height / 2
        return (p[0] - hw, p[1] - hh, p[0] + hw, p[1] + hh)

    def clear(p):
        if not obstacle_boxes:
            return True
        b = box_at(p)
        return not any(_boxes_overlap(b, ob) for ob in obstacle_boxes)

    candidates = [
        mid + perp * lift,
        mid - perp * lift,
        mid + perp * lift * 1.7,
        mid - perp * lift * 1.7,
    ]
    pos = next((c for c in candidates if clear(c)), candidates[0])
    badge.move_to(pos)
    return _clamp_to_frame(badge)


# Bump whenever a change affects rendered pixels for unchanged input (e.g. the
# _stable_seed determinism fix) so stale assets/manim/*.mp4 caches don't get
# reused with the wrong content. v3: PIXEL_W/PIXEL_H 1280x720 -> 1920x1080 —
# same FRAME_W/FRAME_H (16:9), higher pixel density, so old 720p cache files
# would otherwise be served unchanged.
# v4: label fitting, edge badge labels, class/uml section text, table sizing.
# v5: IDE warm palette + monospace (Consolas) for all Manim chrome/labels.
# v6: annotations get a legibility pill + get nudged clear of node boxes
# instead of rendering wherever their x/y says, even on top of a shape.
# v7: detailed pictogram nodes (thread, cpu, gear, lock, docker, …) caption
# below the icon instead of centering the label on top of its own detail.
# v8: edge labels avoid overlapping each other (a fan of edges into one
# node no longer crowds every label into the same "above the arrow" spot).
RENDERER_VERSION = 8


# Only stamped into a cache key when it isn't the historic 16:9 default, so
# adding orientation support doesn't invalidate every clip already cached.
_PX_KEY = None if (PIXEL_W, PIXEL_H) == (1920, 1080) else [PIXEL_W, PIXEL_H]


def _cache_key(diagram: dict, duration: float, title: str, fps: int) -> str:
    payload = json.dumps(
        {"v": RENDERER_VERSION, "d": diagram, "t": round(duration, 2), "title": title,
         "fps": fps, **({"px": _PX_KEY} if _PX_KEY else {})},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]


def _layout_nodes(diagram: dict) -> dict:
    """Ensure nodes have x/y; normalize diagram dict for Manim."""
    resolved = resolve_diagram(diagram) or dict(diagram or {})
    nodes = list(resolved.get("nodes") or [])
    if _needs_layout(nodes):
        nodes = _autolayout(nodes, direction=resolved.get("direction") or "LR")
        resolved = dict(resolved)
        resolved["nodes"] = nodes
    return resolved


def _autolayout(nodes: list, direction: str = "LR") -> list:
    laid = [dict(n) for n in nodes]
    n = len(laid)
    if n == 0:
        return laid
    gap = 80
    if direction.upper() in ("TD", "TB"):
        y = 120
        for node in laid:
            w = node.get("w", 180)
            h = node.get("h", 100)
            node["x"] = PIXEL_W // 2 - w // 2
            node["y"] = y
            node["w"] = w
            node["h"] = h
            y += h + gap
    else:
        total_w = sum(n.get("w", 180) for n in laid) + gap * max(0, n - 1)
        x = max(60, (PIXEL_W - total_w) // 2)
        for node in laid:
            w = node.get("w", 180)
            h = node.get("h", 100)
            node["x"] = x
            node["y"] = PIXEL_H // 2 - h // 2
            node["w"] = w
            node["h"] = h
            x += w + gap
    return laid


def _needs_layout(nodes: list) -> bool:
    if not nodes:
        return False
    if any("x" not in n or "y" not in n for n in nodes):
        return True
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            aw, ah = a.get("w", 180), a.get("h", 100)
            bw, bh = b.get("w", 180), b.get("h", 100)
            if a["x"] < b["x"] + bw and a["x"] + aw > b["x"] and a["y"] < b["y"] + bh and a["y"] + ah > b["y"]:
                return True
    return False


def resolve_diagram(diagram: dict | None) -> dict | None:
    """Normalize diagram JSON for Manim (nodes/edges required)."""
    if not diagram:
        return None
    if isinstance(diagram, str):
        return None  # no Mermaid — use icon nodes
    if diagram.get("nodes"):
        out = dict(diagram)
        out["style"] = "manim"
        return out
    return None


def _build_scene_class(diagram: dict, title: str, duration: float):
    """Create a Manim Scene class closed over this diagram."""
    from manim import (
        Arc,
        Arrow,
        Circle,
        Create,
        Cross,
        Dot,
        Ellipse,
        FadeIn,
        GrowArrow,
        Line,
        Polygon,
        Rectangle,
        RoundedRectangle,
        Scene,
        Square,
        VGroup,
        Write,
    )
    # Cylinder is a 3D Surface mobject imported lazily inside the "cylinder"
    # shape branch only — a Manim build without it must not break every diagram.

    data = _layout_nodes(diagram)
    nodes = list(data.get("nodes") or [])
    edges = list(data.get("edges") or [])
    annotations = list(data.get("annotations") or [])
    show_title = title or data.get("title") or ""

    class SketchDiagramScene(Scene):
        def construct(self):
            draw_budget = max(0.5, duration * 0.82)
            hold = max(0.15, duration - draw_budget)

            # Deferred anims: (kind, mobject, weight) — create Animation at play time
            steps: list[tuple[str, object, float]] = []

            if show_title:
                t = _text(show_title.upper(), font_size=42, color=_color("cyan"))
                t.move_to(_to_manim(PIXEL_W / 2, 46))
                steps.append(("write", t, 18.0))

            by_id = {}
            node_mobs = {}

            for n in nodes:
                nid = str(n.get("id"))
                x, y = float(n["x"]), float(n["y"])
                w, h = float(n.get("w", 140)), float(n.get("h", 70))
                cx, cy = x + w / 2, y + h / 2
                mw, mh = _size(w, h)
                shape = (n.get("shape") or "box").lower().replace("-", "_")
                stroke = _color(n.get("color") or n.get("stroke"), "cyan")
                label = n.get("label") or ""
                label_color = _color(
                    n.get("label_color") or n.get("color"),
                    "cyan",
                )
                code = n.get("code") or ""
                center = _to_manim(cx, cy)

                # --- Neon icon nodes (phone / LB / server / db / redis / …) ---
                if shape in ICON_SHAPES:
                    from manim_icons import build_icon
                    scale = float(n.get("scale") or max(0.7, min(1.4, mh / 1.8)))
                    icon = build_icon(
                        shape,
                        color=stroke,
                        scale=scale,
                        units=n.get("units", 2),
                        count=n.get("count", 2),
                        fields=n.get("fields") or [],
                        title=label or n.get("title") or "",
                        label=label,
                        with_feed=n.get("with_feed", True),
                        card_width=n.get("card_width", 2.4),
                    )
                    if icon is not None:
                        is_table = shape in ("table", "schema", "card")
                        if is_table:
                            # Fit schema card into the node box without crushing
                            # field text into invisibility (tutorial-readable floor).
                            if icon.width > 1e-6 and icon.height > 1e-6:
                                sx = mw / icon.width if mw > 0 else 1.0
                                sy = mh / icon.height if mh > 0 else 1.0
                                s = min(sx, sy, 1.2)
                                if s < 0.6:
                                    s = 0.6
                                icon.scale(s)
                            icon.move_to(center)
                            steps.append(("create", icon, 22.0))
                            node_mobs[nid] = icon
                            by_id[nid] = n
                            continue
                        # Scale icon to leave room for label at bottom
                        label_room = 0.25 if label else 0.0
                        icon_area_h = mh * (1.0 - label_room)
                        icon.move_to([center[0], center[1] + mh * label_room / 2, 0])
                        if icon.width > mw * 1.1:
                            icon.scale_to_fit_width(mw * 1.0)
                        if icon.height > icon_area_h * 1.1:
                            icon.scale_to_fit_height(icon_area_h * 0.95)
                        steps.append(("create", icon, 22.0))
                        group = VGroup(icon)
                        if label:
                            lab = _stacked_text(
                                _label_lines(label.upper()),
                                font_size=18, color=label_color,
                            )
                            _fit_mobject(lab, mw * 0.95, mh * max(label_room, 0.2) * 0.9)
                            lab.move_to([center[0], center[1] - mh / 2 + mh * label_room / 2, 0])
                            steps.append(("write", lab, 12.0))
                            group.add(lab)
                        node_mobs[nid] = group
                        by_id[nid] = n
                        continue

                if shape == "xbar":
                    bar_w = max(0.15, mw * 0.35)
                    bar = Rectangle(
                        width=bar_w, height=mh,
                        stroke_color=_color("gray"), stroke_width=3,
                        fill_color="#32343A", fill_opacity=0.9,
                    )
                    bar.move_to(center)
                    cross = Cross(bar, stroke_color=_color("red"), stroke_width=6)
                    steps.append(("create", bar, 14.0))
                    steps.append(("create", cross, 12.0))
                    node_mobs[nid] = VGroup(bar, cross)
                    by_id[nid] = n
                    continue

                if shape == "network":
                    group = VGroup()
                    cols, rows = 3, 4
                    pad_x, pad_y = mw * 0.18, mh * 0.12
                    xs = [center[0] - mw / 2 + pad_x + i * ((mw - 2 * pad_x) / max(1, cols - 1))
                          for i in range(cols)]
                    ys = [center[1] + mh / 2 - pad_y - j * ((mh - 2 * pad_y) / max(1, rows - 1))
                          for j in range(rows)]
                    lines = VGroup()
                    dots = VGroup()
                    rng = np.random.default_rng(_stable_seed(nid) % (2**32))
                    for i in range(cols - 1):
                        for a in range(rows):
                            for b in range(rows):
                                if rng.random() < 0.35:
                                    lines.add(Line(
                                        [xs[i], ys[a], 0], [xs[i + 1], ys[b], 0],
                                        stroke_width=1.5, color=stroke,
                                    ))
                    for i in range(cols):
                        for j in range(rows):
                            dots.add(Dot(point=[xs[i], ys[j], 0], radius=0.06, color=stroke))
                    group.add(lines, dots)
                    steps.append(("create", lines, 16.0))
                    steps.append(("fade", dots, 10.0))
                    if label:
                        lab = _text(label, font_size=26, color=label_color)
                        lab.next_to(group, direction=np.array([0, -1, 0]), buff=0.15)
                        steps.append(("write", lab, 10.0))
                        group.add(lab)
                    node_mobs[nid] = group
                    by_id[nid] = n
                    continue

                if shape == "circle":
                    mob = Circle(
                        radius=min(mw, mh) / 2,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "diamond":
                    mob = Polygon(
                        [0, mh / 2, 0], [mw / 2, 0, 0], [0, -mh / 2, 0], [-mw / 2, 0, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "cloud":
                    mob = VGroup(
                        Circle(radius=mw * 0.22, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        .shift([-mw * 0.15, -mh * 0.05, 0]),
                        Circle(radius=mw * 0.28, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        .shift([mw * 0.1, 0, 0]),
                        Circle(radius=mw * 0.2, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        .shift([0, mh * 0.12, 0]),
                    )
                elif shape == "hexagon":
                    from manim import RegularPolygon
                    mob = RegularPolygon(6, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob.scale_to_fit_width(mw * 0.9)
                    mob.scale_to_fit_height(mh * 0.9)
                elif shape == "triangle":
                    from manim import Triangle
                    mob = Triangle(stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob.scale_to_fit_width(mw * 0.85)
                    mob.scale_to_fit_height(mh * 0.85)
                elif shape == "star":
                    from manim import Star
                    mob = Star(5, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob.scale_to_fit_width(mw * 0.9)
                    mob.scale_to_fit_height(mh * 0.9)
                elif shape == "pentagon":
                    from manim import RegularPolygon
                    mob = RegularPolygon(5, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob.scale_to_fit_width(mw * 0.9)
                    mob.scale_to_fit_height(mh * 0.9)
                elif shape == "octagon":
                    from manim import RegularPolygon
                    mob = RegularPolygon(8, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob.scale_to_fit_width(mw * 0.9)
                    mob.scale_to_fit_height(mh * 0.9)
                elif shape == "cylinder":
                    from manim import Cylinder
                    mob = Cylinder(radius=mw * 0.4, height=mh * 0.8, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                elif shape in ("arrow", "arrow_right"):
                    from manim import Arrow as MArrow
                    mob = MArrow(
                        [-mw * 0.4, 0, 0], [mw * 0.4, 0, 0],
                        stroke_color=stroke, stroke_width=6, buff=0,
                    )
                elif shape == "arrow_up":
                    from manim import Arrow as MArrow
                    mob = MArrow(
                        [0, -mh * 0.35, 0], [0, mh * 0.35, 0],
                        stroke_color=stroke, stroke_width=6, buff=0,
                    )
                elif shape == "arrow_down":
                    from manim import Arrow as MArrow
                    mob = MArrow(
                        [0, mh * 0.35, 0], [0, -mh * 0.35, 0],
                        stroke_color=stroke, stroke_width=6, buff=0,
                    )
                elif shape in ("capsule", "stadium"):
                    mob = RoundedRectangle(
                        width=mw, height=mh, corner_radius=min(mw, mh) * 0.4,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "parallelogram":
                    offset = mw * 0.15
                    mob = Polygon(
                        [-mw / 2 + offset, -mh / 2, 0],
                        [mw / 2 + offset, -mh / 2, 0],
                        [mw / 2 - offset, mh / 2, 0],
                        [-mw / 2 - offset, mh / 2, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "trapezoid":
                    top_w = mw * 0.6
                    mob = Polygon(
                        [-mw / 2, -mh / 2, 0],
                        [mw / 2, -mh / 2, 0],
                        [top_w / 2, mh / 2, 0],
                        [-top_w / 2, mh / 2, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "cross":
                    arm_w = mw * 0.25
                    arm_h = mh * 0.8
                    bar_w = mw * 0.8
                    bar_h = mh * 0.25
                    v = Rectangle(width=arm_w, height=arm_h, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    h = Rectangle(width=bar_w, height=bar_h, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob = VGroup(v, h)
                elif shape == "ring":
                    outer = Circle(radius=min(mw, mh) / 2, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    inner = Circle(radius=min(mw, mh) / 3.5, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob = VGroup(outer, inner)
                elif shape == "process":
                    mob = RoundedRectangle(
                        width=mw, height=mh * 0.7, corner_radius=0.04,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "decision":
                    mob = Polygon(
                        [0, mh / 2, 0], [mw / 2, 0, 0], [0, -mh / 2, 0], [-mw / 2, 0, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "data":
                    offset = mw * 0.12
                    mob = Polygon(
                        [-mw / 2 + offset, -mh / 2, 0],
                        [mw / 2, -mh / 2, 0],
                        [mw / 2 - offset, mh / 2, 0],
                        [-mw / 2, mh / 2, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "terminator":
                    mob = RoundedRectangle(
                        width=mw, height=mh * 0.6, corner_radius=min(mw, mh) * 0.3,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "blob":
                    import random
                    rng = random.Random(_stable_seed(nid) % 10000)
                    pts = []
                    n_pts = 8
                    for i in range(n_pts):
                        angle = 2 * 3.14159 * i / n_pts
                        r = 0.35 + rng.random() * 0.15
                        pts.append([r * mw * 0.5 * 1.7 * np.cos(angle), r * mh * 0.5 * 1.7 * np.sin(angle), 0])
                    mob = Polygon(*pts, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                elif shape == "wave":
                    from manim import VMobject
                    mob = VMobject(stroke_color=stroke, stroke_width=4)
                    pts = []
                    for i in range(20):
                        x = -mw * 0.45 + i * mw * 0.05
                        y = mh * 0.15 * np.sin(i * 0.8)
                        pts.append([x, y, 0])
                    mob.set_points_smoothly([np.array(p) for p in pts])
                # ── Programming shapes ──
                elif shape == "terminal":
                    group = VGroup()
                    body = RoundedRectangle(
                        width=mw, height=mh, corner_radius=0.08,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    body.move_to(center)
                    bar = Rectangle(width=mw, height=mh * 0.15, stroke_width=0,
                                    fill_color="#333355", fill_opacity=1)
                    bar.move_to([center[0], center[1] + mh * 0.42, 0])
                    group.add(body, bar)
                    mob = group
                elif shape == "code_brackets":
                    lb = _text("{", font_size=int(min(mw, mh) * 1.2), color=stroke)
                    rb = _text("}", font_size=int(min(mw, mh) * 1.2), color=stroke)
                    lb.move_to([center[0] - mw * 0.3, center[1], 0])
                    rb.move_to([center[0] + mw * 0.3, center[1], 0])
                    mob = VGroup(lb, rb)
                    steps.append(("write", mob, 12.0))
                    if label:
                        lab = _text(label, font_size=18, color=label_color)
                        lab.move_to(center)
                        steps.append(("write", lab, 10.0))
                        mob = VGroup(mob, lab)
                    node_mobs[nid] = mob
                    by_id[nid] = n
                    continue
                elif shape == "function":
                    mob = RoundedRectangle(
                        width=mw, height=mh * 0.7, corner_radius=0.12,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                elif shape == "class_box":
                    # Two-pane class: name in header, optional fields/methods below.
                    header_h = mh * 0.32
                    body_h = mh - header_h
                    outer = RoundedRectangle(
                        width=mw, height=mh, corner_radius=0.06,
                        stroke_color=stroke, stroke_width=4,
                        fill_color="#1a1a2e", fill_opacity=0.92,
                    )
                    outer.move_to(center)
                    divider = Line(
                        [center[0] - mw / 2 + 0.04, center[1] + mh / 2 - header_h, 0],
                        [center[0] + mw / 2 - 0.04, center[1] + mh / 2 - header_h, 0],
                        stroke_color=stroke, stroke_width=3,
                    )
                    name_txt = (label or n.get("title") or "Class")
                    name_mob = _stacked_text(
                        _label_lines(name_txt)[:1] or ["Class"],
                        font_size=22, color=label_color,
                    )
                    _fit_mobject(name_mob, mw * 0.9, header_h * 0.8)
                    name_mob.move_to([center[0], center[1] + mh / 2 - header_h / 2, 0])
                    body_lines = list(n.get("fields") or []) + list(n.get("methods") or [])
                    if not body_lines:
                        # Multiline label: line 0 = name, rest = body
                        extra = _label_lines(name_txt)[1:]
                        body_lines = extra
                    body_mob = None
                    if body_lines:
                        body_mob = _stacked_text(
                            [str(x) for x in body_lines[:6]],
                            font_size=16, color=_color("ink"),
                            weight="NORMAL", font="Consolas", buff=0.06,
                        )
                        _fit_mobject(body_mob, mw * 0.9, body_h * 0.85)
                        body_mob.move_to([center[0], center[1] - header_h / 2 + 0.02, 0])
                    steps.append(("create", outer, 14.0))
                    steps.append(("create", divider, 6.0))
                    steps.append(("write", name_mob, 10.0))
                    group = VGroup(outer, divider, name_mob)
                    if body_mob is not None:
                        steps.append(("write", body_mob, 12.0))
                        group.add(body_mob)
                    node_mobs[nid] = group
                    by_id[nid] = n
                    continue
                elif shape == "package":
                    box = RoundedRectangle(
                        width=mw, height=mh * 0.7, corner_radius=0.06,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    tab = Rectangle(width=mw * 0.35, height=mh * 0.2, stroke_width=3, stroke_color=stroke,
                                    fill_color="#1a1a2e", fill_opacity=0.9)
                    tab.move_to([center[0], center[1] + mh * 0.45, 0])
                    mob = VGroup(box, tab)
                elif shape == "gear":
                    from manim import RegularPolygon
                    outer = RegularPolygon(12, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    outer.scale_to_fit_width(mw * 0.9)
                    inner = Circle(radius=mw * 0.18, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    mob = VGroup(outer, inner)
                # ── Data structure shapes ──
                elif shape == "binary_tree":
                    rng = np.random.default_rng(_stable_seed(nid) % (2**32))
                    group = VGroup()
                    level_y = mh * 0.35
                    nodes_at_level = [(center[0], center[1] + level_y)]
                    drawn_dots = []
                    for level in range(3):
                        new_nodes = []
                        for nx, ny in nodes_at_level:
                            d = Dot([nx, ny, 0], radius=0.08, color=stroke)
                            group.add(d)
                            drawn_dots.append(d)
                            if level < 2:
                                child_x_off = mw * 0.2 / (level + 1)
                                child_y = ny - mh * 0.3
                                left = (nx - child_x_off, child_y)
                                right = (nx + child_x_off, child_y)
                                group.add(Line([nx, ny, 0], [left[0], left[1], 0], stroke_width=2, color=stroke))
                                group.add(Line([nx, ny, 0], [right[0], right[1], 0], stroke_width=2, color=stroke))
                                new_nodes.extend([left, right])
                        nodes_at_level = new_nodes
                    mob = group
                elif shape == "linked_list":
                    group = VGroup()
                    n_nodes = 4
                    node_w = mw / (n_nodes * 1.8)
                    gap = (mw - n_nodes * node_w) / (n_nodes + 1)
                    for i in range(n_nodes):
                        x = center[0] - mw / 2 + gap + i * (node_w + gap) + node_w / 2
                        box = RoundedRectangle(width=node_w, height=mh * 0.5, corner_radius=0.06,
                                                stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        box.move_to([x, center[1], 0])
                        group.add(box)
                        if i < n_nodes - 1:
                            arr = Arrow(
                                [x + node_w / 2, center[1], 0],
                                [x + node_w + gap * 0.6, center[1], 0],
                                stroke_width=3, color=stroke, buff=0,
                            )
                            group.add(arr)
                    mob = group
                elif shape == "stack":
                    group = VGroup()
                    n_items = 4
                    item_h = mh / (n_items * 1.4)
                    for i in range(n_items):
                        y = center[1] - mh / 2 + item_h * 0.5 + i * (item_h + item_h * 0.4)
                        box = Rectangle(width=mw * 0.6, height=item_h, stroke_color=stroke,
                                        stroke_width=3, fill_opacity=0)
                        box.move_to([center[0], y, 0])
                        group.add(box)
                    mob = group
                elif shape == "queue":
                    group = VGroup()
                    n_items = 4
                    item_w = mw / (n_items * 1.6)
                    for i in range(n_items):
                        x = center[0] - mw / 2 + item_w * 0.5 + i * (item_w + item_w * 0.5)
                        box = Rectangle(width=item_w, height=mh * 0.5, stroke_color=stroke,
                                        stroke_width=3, fill_opacity=0)
                        box.move_to([x, center[1], 0])
                        group.add(box)
                        if i < n_items - 1:
                            arr = Arrow(
                                [x + item_w / 2, center[1], 0],
                                [x + item_w + item_w * 0.25, center[1], 0],
                                stroke_width=3, color=stroke, buff=0,
                            )
                            group.add(arr)
                    mob = group
                elif shape == "hash_table":
                    group = VGroup()
                    n_rows = 4
                    row_h = mh / (n_rows * 1.4)
                    for i in range(n_rows):
                        y = center[1] - mh / 2 + row_h * 0.5 + i * (row_h + row_h * 0.4)
                        key_box = Rectangle(width=mw * 0.3, height=row_h, stroke_color=stroke,
                                            stroke_width=3, fill_opacity=0)
                        val_box = Rectangle(width=mw * 0.5, height=row_h, stroke_color=stroke,
                                            stroke_width=3, fill_opacity=0)
                        key_box.move_to([center[0] - mw * 0.15, y, 0])
                        val_box.move_to([center[0] + mw * 0.2, y, 0])
                        arr = Arrow(
                            [center[0] - mw * 0.0, y, 0],
                            [center[0] + mw * 0.05, y, 0],
                            stroke_width=2, color=stroke, buff=0,
                        )
                        group.add(key_box, val_box, arr)
                    mob = group
                elif shape == "graph_network":
                    rng = np.random.default_rng(_stable_seed(nid) % (2**32))
                    group = VGroup()
                    n = 6
                    angles = np.linspace(0, 2 * np.pi, n, endpoint=False)
                    pts = []
                    for a in angles:
                        r = min(mw, mh) * 0.38
                        px = center[0] + r * np.cos(a)
                        py = center[1] + r * np.sin(a)
                        pts.append((px, py))
                        group.add(Dot([px, py, 0], radius=0.08, color=stroke))
                    for i in range(n):
                        for j in range(i + 1, n):
                            if rng.random() < 0.4:
                                group.add(Line(
                                    [pts[i][0], pts[i][1], 0],
                                    [pts[j][0], pts[j][1], 0],
                                    stroke_width=2, color=stroke,
                                ))
                    mob = group
                # ── UML shapes ──
                elif shape == "uml_class":
                    # 3-section UML box: name / attributes / methods — text
                    # placed inside each pane (never a single centered blob).
                    sections_h = [mh * 0.28, mh * 0.36, mh * 0.36]
                    name_src = label or n.get("title") or "Class"
                    name_lines = _label_lines(name_src)
                    attrs = [str(x) for x in (n.get("fields") or n.get("attributes") or [])]
                    methods = [str(x) for x in (n.get("methods") or [])]
                    if not attrs and not methods and len(name_lines) > 1:
                        # label: "Name\nattr\nmethod()" convention
                        name_lines, rest = name_lines[:1], name_lines[1:]
                        # Heuristic: lines ending with () go to methods
                        for ln in rest:
                            if ln.endswith("()") or (ln.startswith("+") and "(" in ln):
                                methods.append(ln)
                            else:
                                attrs.append(ln)
                    name = name_lines[0] if name_lines else "Class"
                    group = VGroup()
                    y_top = center[1] + mh / 2
                    panes = []
                    for sec_h in sections_h:
                        y = y_top - sec_h / 2
                        box = Rectangle(
                            width=mw, height=sec_h, stroke_color=stroke,
                            stroke_width=3, fill_color="#1a1a2e", fill_opacity=0.92,
                        )
                        box.move_to([center[0], y, 0])
                        group.add(box)
                        panes.append((y, sec_h))
                        y_top -= sec_h
                    # Section text
                    name_mob = _stacked_text([name], font_size=20, color=label_color)
                    _fit_mobject(name_mob, mw * 0.9, panes[0][1] * 0.75)
                    name_mob.move_to([center[0], panes[0][0], 0])
                    group.add(name_mob)
                    steps.append(("create", group[0], 8.0))  # first pane frame
                    for i in range(1, 3):
                        steps.append(("create", group[i], 6.0))
                    steps.append(("write", name_mob, 10.0))
                    if attrs:
                        attr_mob = _stacked_text(
                            attrs[:5], font_size=15, color=_color("ink"),
                            weight="NORMAL", font="Consolas", buff=0.05,
                        )
                        _fit_mobject(attr_mob, mw * 0.9, panes[1][1] * 0.8)
                        attr_mob.move_to([center[0], panes[1][0], 0])
                        steps.append(("write", attr_mob, 10.0))
                        group.add(attr_mob)
                    if methods:
                        meth_mob = _stacked_text(
                            methods[:5], font_size=15, color=_color("ink"),
                            weight="NORMAL", font="Consolas", buff=0.05,
                        )
                        _fit_mobject(meth_mob, mw * 0.9, panes[2][1] * 0.8)
                        meth_mob.move_to([center[0], panes[2][0], 0])
                        steps.append(("write", meth_mob, 10.0))
                        group.add(meth_mob)
                    node_mobs[nid] = group
                    by_id[nid] = n
                    continue
                elif shape == "use_case":
                    mob = Ellipse(
                        width=mw * 0.9, height=mh * 0.55,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "component":
                    group = VGroup()
                    main = Rectangle(width=mw * 0.75, height=mh * 0.8, stroke_color=stroke,
                                     stroke_width=4, fill_opacity=0)
                    main.move_to([center[0] + mw * 0.08, center[1], 0])
                    tab1 = Rectangle(width=mw * 0.2, height=mh * 0.15, stroke_width=3, stroke_color=stroke,
                                     fill_opacity=0)
                    tab1.move_to([center[0] - mw * 0.15, center[1] + mh * 0.25, 0])
                    tab2 = Rectangle(width=mw * 0.2, height=mh * 0.15, stroke_width=3, stroke_color=stroke,
                                     fill_opacity=0)
                    tab2.move_to([center[0] - mw * 0.15, center[1] - mh * 0.25, 0])
                    group.add(main, tab1, tab2)
                    mob = group
                elif shape == "sequence":
                    group = VGroup()
                    n_actors = 3
                    actor_w = mw * 0.2
                    gap_x = (mw - n_actors * actor_w) / (n_actors + 1)
                    for i in range(n_actors):
                        x = center[0] - mw / 2 + gap_x + i * (actor_w + gap_x) + actor_w / 2
                        box = Rectangle(width=actor_w, height=mh * 0.2, stroke_color=stroke,
                                        stroke_width=3, fill_opacity=0)
                        box.move_to([x, center[1] + mh * 0.35, 0])
                        group.add(box)
                        group.add(Line([x, center[1] + mh * 0.25, 0], [x, center[1] - mh * 0.4, 0],
                                       stroke_width=2, color=stroke, stroke_opacity=0.5))
                    mob = group
                # ── Networking shapes ──
                elif shape == "globe":
                    g = Circle(radius=min(mw, mh) * 0.4, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    eq = Ellipse(width=mw * 0.8, height=mh * 0.25, stroke_color=stroke, stroke_width=2, fill_opacity=0)
                    meridian = Ellipse(width=mw * 0.35, height=mh * 0.8, stroke_color=stroke, stroke_width=2, fill_opacity=0)
                    mob = VGroup(g, eq, meridian)
                elif shape == "router":
                    group = VGroup()
                    box = RoundedRectangle(width=mw * 0.6, height=mh * 0.35, corner_radius=0.06,
                                           stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    box.move_to(center)
                    group.add(box)
                    for i in range(3):
                        x = center[0] - mw * 0.2 + i * mw * 0.2
                        arr = Arrow([x, center[1] - mh * 0.17, 0], [x, center[1] - mh * 0.4, 0],
                                    stroke_width=3, color=stroke, buff=0)
                        group.add(arr)
                    dot = Dot([center[0], center[1] + mh * 0.17, 0], radius=0.06, color=stroke)
                    group.add(dot)
                    mob = group
                elif shape == "api":
                    mob = RoundedRectangle(
                        width=mw, height=mh * 0.65, corner_radius=0.1,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    endpoints = VGroup(
                        _text("GET", font_size=14, color="#4CAF50"),
                        _text("POST", font_size=14, color="#2196F3"),
                        _text("PUT", font_size=14, color="#FF9800"),
                        _text("DEL", font_size=14, color="#F44336"),
                    )
                    endpoints.arrange(buff=0.15)
                    endpoints.move_to([center[0], center[1] - mh * 0.15, 0])
                    steps.append(("write", endpoints, 10.0))
                    node_mobs[nid] = VGroup(mob, endpoints)
                    by_id[nid] = n
                    continue
                elif shape == "network_nodes":
                    rng = np.random.default_rng(_stable_seed(nid) % (2**32))
                    group = VGroup()
                    pts = []
                    for i in range(5):
                        angle = 2 * np.pi * i / 5 - np.pi / 2
                        r = min(mw, mh) * 0.35
                        px = center[0] + r * np.cos(angle)
                        py = center[1] + r * np.sin(angle)
                        pts.append((px, py))
                        group.add(Dot([px, py, 0], radius=0.1, color=stroke))
                    for i in range(len(pts)):
                        for j in range(i + 1, len(pts)):
                            if rng.random() < 0.5:
                                group.add(Line(
                                    [pts[i][0], pts[i][1], 0],
                                    [pts[j][0], pts[j][1], 0],
                                    stroke_width=2, color=stroke,
                                ))
                    mob = group
                elif shape == "cloud_server":
                    cloud = VGroup(
                        Circle(radius=mw * 0.18, stroke_color=stroke, stroke_width=3, fill_opacity=0).shift([-mw * 0.12, 0, 0]),
                        Circle(radius=mw * 0.22, stroke_color=stroke, stroke_width=3, fill_opacity=0).shift([mw * 0.08, 0, 0]),
                        Circle(radius=mw * 0.16, stroke_color=stroke, stroke_width=3, fill_opacity=0).shift([0, mh * 0.1, 0]),
                    )
                    mob = cloud
                elif shape == "cdn":
                    group = VGroup()
                    for i in range(3):
                        angle = 2 * np.pi * i / 3
                        r = min(mw, mh) * 0.3
                        px = center[0] + r * np.cos(angle)
                        py = center[1] + r * np.sin(angle)
                        c = Circle(radius=0.15, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        c.move_to([px, py, 0])
                        group.add(c)
                    for i in range(3):
                        j = (i + 1) % 3
                        a = 2 * np.pi * i / 3
                        b = 2 * np.pi * j / 3
                        r = min(mw, mh) * 0.3
                        group.add(Line(
                            [center[0] + r * np.cos(a), center[1] + r * np.sin(a), 0],
                            [center[0] + r * np.cos(b), center[1] + r * np.sin(b), 0],
                            stroke_width=2, color=stroke,
                        ))
                    mob = group
                # ── Security shapes ──
                elif shape == "shield":
                    pts = [
                        [0, mh * 0.45, 0],
                        [mw * 0.4, mh * 0.2, 0],
                        [mw * 0.35, -mh * 0.15, 0],
                        [0, -mh * 0.45, 0],
                        [-mw * 0.35, -mh * 0.15, 0],
                        [-mw * 0.4, mh * 0.2, 0],
                    ]
                    mob = Polygon(*pts, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                elif shape == "lock":
                    group = VGroup()
                    shackle = Arc(
                        radius=mw * 0.15, start_angle=np.pi, angle=-np.pi,
                        stroke_color=stroke, stroke_width=5,
                    )
                    shackle.move_to([center[0], center[1] + mh * 0.12, 0])
                    body = RoundedRectangle(
                        width=mw * 0.5, height=mh * 0.45, corner_radius=0.06,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    body.move_to([center[0], center[1] - mh * 0.1, 0])
                    keyhole = Circle(radius=mw * 0.04, stroke_color=stroke, stroke_width=2, fill_opacity=0)
                    keyhole.move_to([center[0], center[1] - mh * 0.05, 0])
                    group.add(shackle, body, keyhole)
                    mob = group
                elif shape == "key":
                    group = VGroup()
                    head = Circle(radius=mw * 0.15, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    head.move_to([center[0] - mw * 0.2, center[1], 0])
                    shaft = Line(
                        [center[0] - mw * 0.05, center[1], 0],
                        [center[0] + mw * 0.35, center[1], 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    tooth1 = Line(
                        [center[0] + mw * 0.2, center[1], 0],
                        [center[0] + mw * 0.2, center[1] - mh * 0.15, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    tooth2 = Line(
                        [center[0] + mw * 0.3, center[1], 0],
                        [center[0] + mw * 0.3, center[1] - mh * 0.12, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    group.add(head, shaft, tooth1, tooth2)
                    mob = group
                elif shape == "firewall":
                    group = VGroup()
                    n_bricks = 4
                    brick_w = mw / (n_bricks * 1.3)
                    brick_h = mh * 0.15
                    for row in range(3):
                        for col in range(n_bricks):
                            offset = brick_w * 0.4 if row % 2 == 1 else 0
                            x = center[0] - mw / 2 + brick_w * 0.5 + col * (brick_w + brick_w * 0.3) + offset
                            y = center[1] - mh * 0.25 + row * (brick_h + brick_h * 0.3)
                            brick = Rectangle(width=brick_w, height=brick_h, stroke_color=stroke,
                                              stroke_width=3, fill_opacity=0)
                            brick.move_to([x, y, 0])
                            group.add(brick)
                    mob = group
                elif shape == "fingerprint":
                    group = VGroup()
                    for i in range(5):
                        r = min(mw, mh) * (0.1 + i * 0.07)
                        arc = Arc(radius=r, start_angle=np.pi * 0.3, angle=np.pi * 1.4,
                                 stroke_color=stroke, stroke_width=2)
                        arc.move_to(center)
                        group.add(arc)
                    mob = group
                elif shape == "eye":
                    group = VGroup()
                    outer = Ellipse(width=mw * 0.85, height=mh * 0.5, stroke_color=stroke,
                                    stroke_width=4, fill_opacity=0)
                    iris = Circle(radius=mw * 0.15, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                    pupil = Circle(radius=mw * 0.06, stroke_color=stroke, stroke_width=0,
                                   fill_color=stroke, fill_opacity=1)
                    iris.move_to(center)
                    pupil.move_to(center)
                    group.add(outer, iris, pupil)
                    mob = group
                # ── DevOps / Cloud shapes ──
                elif shape == "docker":
                    group = VGroup()
                    body = RoundedRectangle(
                        width=mw * 0.7, height=mh * 0.45, corner_radius=0.08,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    body.move_to([center[0], center[1] - mh * 0.05, 0])
                    for i in range(3):
                        c = Rectangle(width=mw * 0.15, height=mh * 0.12, stroke_color=stroke,
                                      stroke_width=2, fill_opacity=0)
                        c.move_to([center[0] - mw * 0.15 + i * mw * 0.15, center[1] + mh * 0.25, 0])
                        group.add(c)
                    group.add(body)
                    mob = group
                elif shape == "kubernetes":
                    group = VGroup()
                    hub = Circle(radius=min(mw, mh) * 0.2, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    hub.move_to(center)
                    group.add(hub)
                    for i in range(7):
                        angle = 2 * np.pi * i / 7 - np.pi / 2
                        r = min(mw, mh) * 0.38
                        px = center[0] + r * np.cos(angle)
                        py = center[1] + r * np.sin(angle)
                        spoke = Line(
                            [center[0] + min(mw, mh) * 0.2 * np.cos(angle),
                             center[1] + min(mw, mh) * 0.2 * np.sin(angle), 0],
                            [px, py, 0],
                            stroke_color=stroke, stroke_width=3,
                        )
                        dot = Dot([px, py, 0], radius=0.07, color=stroke)
                        group.add(spoke, dot)
                    mob = group
                elif shape == "pipeline":
                    group = VGroup()
                    n_stages = 4
                    stage_w = mw / (n_stages * 1.6)
                    for i in range(n_stages):
                        x = center[0] - mw / 2 + stage_w * 0.5 + i * (stage_w + stage_w * 0.6)
                        box = RoundedRectangle(width=stage_w, height=mh * 0.4, corner_radius=0.06,
                                               stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        box.move_to([x, center[1], 0])
                        group.add(box)
                        if i < n_stages - 1:
                            arr = Arrow(
                                [x + stage_w / 2, center[1], 0],
                                [x + stage_w + stage_w * 0.3, center[1], 0],
                                stroke_width=3, color=stroke, buff=0,
                            )
                            group.add(arr)
                    mob = group
                elif shape == "git_branch":
                    group = VGroup()
                    main_y = center[1] + mh * 0.1
                    feat_y = center[1] - mh * 0.2
                    main_line = Line(
                        [center[0] - mw * 0.4, main_y, 0],
                        [center[0] + mw * 0.4, main_y, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    feat_line = Line(
                        [center[0] - mw * 0.1, main_y, 0],
                        [center[0] + mw * 0.25, feat_y, 0],
                        stroke_color=stroke, stroke_width=3, stroke_opacity=0.7,
                    )
                    feat_cont = Line(
                        [center[0] + mw * 0.25, feat_y, 0],
                        [center[0] + mw * 0.3, main_y, 0],
                        stroke_color=stroke, stroke_width=3, stroke_opacity=0.7,
                    )
                    for x in [center[0] - mw * 0.3, center[0], center[0] + mw * 0.15, center[0] + mw * 0.35]:
                        group.add(Dot([x, main_y, 0], radius=0.07, color=stroke))
                    for x in [center[0] - mw * 0.05, center[0] + mw * 0.1, center[0] + mw * 0.22]:
                        group.add(Dot([x, feat_y, 0], radius=0.06, color=stroke, stroke_opacity=0.7))
                    group.add(main_line, feat_line, feat_cont)
                    mob = group
                elif shape == "rocket":
                    group = VGroup()
                    body = Polygon(
                        [0, mh * 0.45, 0],
                        [mw * 0.12, mh * 0.1, 0],
                        [mw * 0.12, -mh * 0.25, 0],
                        [-mw * 0.12, -mh * 0.25, 0],
                        [-mw * 0.12, mh * 0.1, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                    fin_l = Polygon(
                        [-mw * 0.12, -mh * 0.05, 0],
                        [-mw * 0.25, -mh * 0.2, 0],
                        [-mw * 0.12, -mh * 0.25, 0],
                        stroke_color=stroke, stroke_width=3, fill_opacity=0,
                    )
                    fin_r = Polygon(
                        [mw * 0.12, -mh * 0.05, 0],
                        [mw * 0.25, -mh * 0.2, 0],
                        [mw * 0.12, -mh * 0.25, 0],
                        stroke_color=stroke, stroke_width=3, fill_opacity=0,
                    )
                    flame = Polygon(
                        [-mw * 0.06, -mh * 0.25, 0],
                        [mw * 0.06, -mh * 0.25, 0],
                        [0, -mh * 0.42, 0],
                        stroke_color="#FBBF24", stroke_width=3, fill_opacity=0,
                    )
                    group.add(body, fin_l, fin_r, flame)
                    mob = group
                elif shape == "monitor":
                    group = VGroup()
                    screen = Rectangle(width=mw * 0.7, height=mh * 0.55, stroke_color=stroke,
                                       stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9)
                    screen.move_to([center[0], center[1] + mh * 0.08, 0])
                    stand = Line(
                        [center[0], center[1] - mh * 0.2, 0],
                        [center[0], center[1] - mh * 0.35, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    base = Line(
                        [center[0] - mw * 0.15, center[1] - mh * 0.35, 0],
                        [center[0] + mw * 0.15, center[1] - mh * 0.35, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    group.add(screen, stand, base)
                    mob = group
                # ── AI / ML shapes ──
                elif shape == "brain":
                    group = VGroup()
                    left = Arc(radius=min(mw, mh) * 0.35, start_angle=np.pi * 0.2, angle=np.pi * 0.8,
                               stroke_color=stroke, stroke_width=4)
                    right = Arc(radius=min(mw, mh) * 0.35, start_angle=-np.pi * 0.2, angle=-np.pi * 0.8,
                                stroke_color=stroke, stroke_width=4)
                    left.move_to([center[0] - mw * 0.05, center[1], 0])
                    right.move_to([center[0] + mw * 0.05, center[1], 0])
                    for i in range(3):
                        y = center[1] - mh * 0.15 + i * mh * 0.15
                        wrinkle = Arc(radius=mw * 0.12, start_angle=0.5, angle=1.2,
                                      stroke_color=stroke, stroke_width=2)
                        wrinkle.move_to([center[0], y, 0])
                        group.add(wrinkle)
                    group.add(left, right)
                    mob = group
                elif shape == "neural_network":
                    group = VGroup()
                    layers = [3, 4, 4, 2]
                    layer_x = []
                    for li, count in enumerate(layers):
                        x = center[0] - mw * 0.35 + li * (mw * 0.7 / max(1, len(layers) - 1))
                        layer_x.append(x)
                        for ni in range(count):
                            y = center[1] + mh * 0.3 - ni * (mh * 0.6 / max(1, count - 1))
                            group.add(Dot([x, y, 0], radius=0.06, color=stroke))
                    for li in range(len(layers) - 1):
                        for ni in range(layers[li]):
                            for nj in range(layers[li + 1]):
                                y1 = center[1] + mh * 0.3 - ni * (mh * 0.6 / max(1, layers[li] - 1))
                                y2 = center[1] + mh * 0.3 - nj * (mh * 0.6 / max(1, layers[li + 1] - 1))
                                group.add(Line(
                                    [layer_x[li], y1, 0], [layer_x[li + 1], y2, 0],
                                    stroke_width=1, color=stroke, stroke_opacity=0.3,
                                ))
                    mob = group
                elif shape == "robot":
                    group = VGroup()
                    head = RoundedRectangle(width=mw * 0.5, height=mh * 0.4, corner_radius=0.08,
                                            stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    head.move_to([center[0], center[1] + mh * 0.1, 0])
                    eye_l = Circle(radius=mw * 0.05, stroke_color=stroke, stroke_width=2,
                                   fill_color=stroke, fill_opacity=0.8)
                    eye_r = Circle(radius=mw * 0.05, stroke_color=stroke, stroke_width=2,
                                   fill_color=stroke, fill_opacity=0.8)
                    eye_l.move_to([center[0] - mw * 0.1, center[1] + mh * 0.15, 0])
                    eye_r.move_to([center[0] + mw * 0.1, center[1] + mh * 0.15, 0])
                    antenna = Line(
                        [center[0], center[1] + mh * 0.3, 0],
                        [center[0], center[1] + mh * 0.42, 0],
                        stroke_color=stroke, stroke_width=3,
                    )
                    ant_dot = Dot([center[0], center[1] + mh * 0.42, 0], radius=0.05, color=stroke)
                    group.add(head, eye_l, eye_r, antenna, ant_dot)
                    mob = group
                elif shape == "gpu":
                    group = VGroup()
                    body = RoundedRectangle(
                        width=mw * 0.75, height=mh * 0.55, corner_radius=0.06,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    body.move_to(center)
                    group.add(body)
                    for i in range(3):
                        x = center[0] - mw * 0.2 + i * mw * 0.2
                        pin = Rectangle(width=mw * 0.06, height=mh * 0.12, stroke_width=2,
                                        stroke_color=stroke, fill_opacity=0)
                        pin.move_to([x, center[1] - mh * 0.35, 0])
                        group.add(pin)
                    mob = group
                elif shape == "chip":
                    group = VGroup()
                    body = Square(side_length=min(mw, mh) * 0.6, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    body.move_to(center)
                    inner = Square(side_length=min(mw, mh) * 0.3, stroke_color=stroke, stroke_width=2, fill_opacity=0)
                    inner.move_to(center)
                    group.add(body, inner)
                    for i in range(4):
                        for j in range(4):
                            x = center[0] - mw * 0.3 + i * mw * 0.2
                            y = center[1] + mh * 0.3 - j * mh * 0.2
                            pin_h = Line(
                                [x, y, 0],
                                [x + (0 if abs(x - center[0]) < mw * 0.15 else (mw * 0.08 if x < center[0] else -mw * 0.08)), y, 0],
                                stroke_color=stroke, stroke_width=2,
                            )
                            group.add(pin_h)
                    mob = group
                elif shape == "atom":
                    group = VGroup()
                    nucleus = Dot(center, radius=0.08, color=stroke)
                    group.add(nucleus)
                    for i in range(3):
                        angle = i * np.pi / 3
                        rx = mw * 0.35
                        ry = mh * 0.15
                        orbit = Ellipse(width=rx * 2, height=ry * 2, stroke_color=stroke,
                                        stroke_width=2, fill_opacity=0)
                        orbit.rotate(angle)
                        orbit.move_to(center)
                        group.add(orbit)
                    mob = group
                # ── OS / Hardware shapes ──
                elif shape == "cpu":
                    group = VGroup()
                    body = Square(side_length=min(mw, mh) * 0.55, stroke_color=stroke,
                                  stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9)
                    body.move_to(center)
                    group.add(body)
                    for i in range(4):
                        for j in range(4):
                            x = center[0] - mw * 0.22 + i * mw * 0.15
                            y = center[1] + mh * 0.22 - j * mh * 0.15
                            pin = Line(
                                [x, y, 0],
                                [x + (mw * 0.06 if x < center[0] else -mw * 0.06), y, 0],
                                stroke_color=stroke, stroke_width=2,
                            )
                            group.add(pin)
                    mob = group
                elif shape == "memory":
                    group = VGroup()
                    body = RoundedRectangle(
                        width=mw * 0.65, height=mh * 0.35, corner_radius=0.04,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    body.move_to(center)
                    group.add(body)
                    for i in range(6):
                        x = center[0] - mw * 0.2 + i * mw * 0.08
                        chip = Rectangle(width=mw * 0.05, height=mh * 0.15, stroke_width=2,
                                         stroke_color=stroke, fill_opacity=0)
                        chip.move_to([x, center[1], 0])
                        group.add(chip)
                    mob = group
                elif shape == "disk":
                    group = VGroup()
                    outer = Circle(radius=min(mw, mh) * 0.38, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    inner = Circle(radius=min(mw, mh) * 0.12, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                    outer.move_to(center)
                    inner.move_to(center)
                    group.add(outer, inner)
                    for i in range(3):
                        r = min(mw, mh) * (0.18 + i * 0.06)
                        arc = Arc(radius=r, start_angle=np.pi * 0.3, angle=np.pi * 1.2,
                                 stroke_color=stroke, stroke_width=1, stroke_opacity=0.4)
                        arc.move_to(center)
                        group.add(arc)
                    mob = group
                elif shape == "process":
                    mob = RoundedRectangle(
                        width=mw, height=mh * 0.7, corner_radius=0.04,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                elif shape == "thread":
                    group = VGroup()
                    for i in range(3):
                        y = center[1] - mh * 0.25 + i * mh * 0.25
                        line = Line(
                            [center[0] - mw * 0.35, y, 0],
                            [center[0] + mw * 0.35, y, 0],
                            stroke_color=stroke, stroke_width=3,
                        )
                        group.add(line)
                        for x in [center[0] - mw * 0.2, center[0], center[0] + mw * 0.2]:
                            dot = Dot([x, y, 0], radius=0.04, color=stroke)
                            group.add(dot)
                    mob = group
                elif shape == "file":
                    pts = [
                        [-mw * 0.25, mh * 0.35, 0],
                        [mw * 0.1, mh * 0.35, 0],
                        [mw * 0.25, mh * 0.2, 0],
                        [mw * 0.25, -mh * 0.35, 0],
                        [-mw * 0.25, -mh * 0.35, 0],
                    ]
                    fold = [
                        [mw * 0.1, mh * 0.35, 0],
                        [mw * 0.1, mh * 0.2, 0],
                        [mw * 0.25, mh * 0.2, 0],
                    ]
                    mob = VGroup(
                        Polygon(*pts, stroke_color=stroke, stroke_width=4, fill_opacity=0),
                        Polygon(*fold, stroke_color=stroke, stroke_width=3, fill_opacity=0),
                    )
                elif shape == "folder":
                    group = VGroup()
                    tab = Polygon(
                        [-mw * 0.3, mh * 0.1, 0],
                        [-mw * 0.15, mh * 0.35, 0],
                        [-mw * 0.05, mh * 0.35, 0],
                        [-mw * 0.05, mh * 0.1, 0],
                        stroke_color=stroke, stroke_width=3, fill_opacity=0,
                    )
                    body = RoundedRectangle(width=mw * 0.65, height=mh * 0.5, corner_radius=0.04,
                                            stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    body.move_to([center[0] + mw * 0.02, center[1] - mh * 0.05, 0])
                    group.add(tab, body)
                    mob = group
                # ── Web / Mobile shapes ──
                elif shape == "browser":
                    group = VGroup()
                    frame = Rectangle(width=mw * 0.8, height=mh * 0.7, stroke_color=stroke,
                                      stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9)
                    frame.move_to(center)
                    bar = Rectangle(width=mw * 0.8, height=mh * 0.1, stroke_width=0,
                                    fill_color="#333355", fill_opacity=1)
                    bar.move_to([center[0], center[1] + mh * 0.3, 0])
                    url = Rectangle(width=mw * 0.5, height=mh * 0.05, stroke_width=0,
                                    fill_color="#222244", fill_opacity=1)
                    url.move_to([center[0] + mw * 0.05, center[1] + mh * 0.3, 0])
                    for i in range(3):
                        c = Circle(radius=mh * 0.02, stroke_width=0,
                                   fill_color="#F44336" if i == 0 else "#FF9800" if i == 1 else "#4CAF50",
                                   fill_opacity=1)
                        c.move_to([center[0] - mw * 0.33 + i * mh * 0.06, center[1] + mh * 0.3, 0])
                        group.add(c)
                    group.add(frame, bar, url)
                    mob = group
                elif shape == "smartphone":
                    group = VGroup()
                    body = RoundedRectangle(width=mw * 0.35, height=mh * 0.7, corner_radius=0.1,
                                            stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9)
                    body.move_to(center)
                    screen = Rectangle(width=mw * 0.28, height=mh * 0.55, stroke_width=0,
                                       fill_color="#111122", fill_opacity=1)
                    screen.move_to([center[0], center[1] + mh * 0.02, 0])
                    home = Circle(radius=mh * 0.025, stroke_color=stroke, stroke_width=2, fill_opacity=0)
                    home.move_to([center[0], center[1] - mh * 0.28, 0])
                    group.add(body, screen, home)
                    mob = group
                elif shape == "tablet":
                    group = VGroup()
                    body = RoundedRectangle(width=mw * 0.55, height=mh * 0.65, corner_radius=0.08,
                                            stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9)
                    body.move_to(center)
                    screen = Rectangle(width=mw * 0.48, height=mh * 0.55, stroke_width=0,
                                       fill_color="#111122", fill_opacity=1)
                    screen.move_to(center)
                    group.add(body, screen)
                    mob = group
                elif shape == "wifi":
                    group = VGroup()
                    for i in range(3):
                        r = min(mw, mh) * (0.12 + i * 0.1)
                        arc = Arc(radius=r, start_angle=np.pi * 0.2, angle=np.pi * 0.6,
                                 stroke_color=stroke, stroke_width=3)
                        arc.move_to([center[0], center[1] - mh * 0.1, 0])
                        group.add(arc)
                    dot = Dot([center[0], center[1] - mh * 0.1, 0], radius=0.06, color=stroke)
                    group.add(dot)
                    mob = group
                elif shape == "bluetooth":
                    group = VGroup()
                    rune = VGroup(
                        Line([0, mh * 0.35, 0], [0, -mh * 0.35, 0], stroke_color=stroke, stroke_width=4),
                        Line([0, mh * 0.35, 0], [mw * 0.2, mh * 0.05, 0], stroke_color=stroke, stroke_width=4),
                        Line([0, -mh * 0.35, 0], [mw * 0.2, -mh * 0.05, 0], stroke_color=stroke, stroke_width=4),
                    )
                    rune.move_to(center)
                    group.add(rune)
                    mob = group
                # ── Documentation shapes ──
                elif shape == "book":
                    group = VGroup()
                    left = Polygon(
                        [-mw * 0.35, mh * 0.35, 0],
                        [0, mh * 0.3, 0],
                        [0, -mh * 0.35, 0],
                        [-mw * 0.35, -mh * 0.35, 0],
                        stroke_color=stroke, stroke_width=3, fill_opacity=0,
                    )
                    right = Polygon(
                        [0, mh * 0.3, 0],
                        [mw * 0.35, mh * 0.35, 0],
                        [mw * 0.35, -mh * 0.35, 0],
                        [0, -mh * 0.35, 0],
                        stroke_color=stroke, stroke_width=3, fill_opacity=0,
                    )
                    group.add(left, right)
                    mob = group
                elif shape == "clipboard":
                    group = VGroup()
                    clip = Rectangle(width=mw * 0.15, height=mh * 0.1, stroke_color=stroke,
                                     stroke_width=3, fill_opacity=0)
                    clip.move_to([center[0], center[1] + mh * 0.35, 0])
                    body = Rectangle(width=mw * 0.55, height=mh * 0.65, stroke_color=stroke,
                                     stroke_width=4, fill_opacity=0)
                    body.move_to([center[0], center[1] - mh * 0.02, 0])
                    group.add(clip, body)
                    for i in range(3):
                        y = center[1] + mh * 0.1 - i * mh * 0.15
                        line = Line(
                            [center[0] - mw * 0.15, y, 0],
                            [center[0] + mw * 0.15, y, 0],
                            stroke_color=stroke, stroke_width=2, stroke_opacity=0.5,
                        )
                        group.add(line)
                    mob = group
                elif shape == "puzzle":
                    group = VGroup()
                    piece = Polygon(
                        [-mw * 0.2, -mh * 0.2, 0],
                        [mw * 0.1, -mh * 0.2, 0],
                        [mw * 0.1, mh * 0.05, 0],
                        [mw * 0.2, mh * 0.05, 0],
                        [mw * 0.2, mh * 0.2, 0],
                        [-mw * 0.05, mh * 0.2, 0],
                        [-mw * 0.05, mh * 0.05, 0],
                        [-mw * 0.2, mh * 0.05, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                    piece.move_to(center)
                    group.add(piece)
                    mob = group
                elif shape == "wrench":
                    group = VGroup()
                    handle = Line(
                        [center[0] - mw * 0.3, center[1] - mh * 0.2, 0],
                        [center[0] + mw * 0.1, center[1] + mh * 0.15, 0],
                        stroke_color=stroke, stroke_width=5,
                    )
                    head = Arc(radius=mw * 0.12, start_angle=np.pi * 0.3, angle=np.pi * 1.2,
                               stroke_color=stroke, stroke_width=5)
                    head.move_to([center[0] + mw * 0.15, center[1] + mh * 0.2, 0])
                    group.add(handle, head)
                    mob = group
                elif shape == "lightbulb":
                    group = VGroup()
                    bulb = Circle(radius=min(mw, mh) * 0.25, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    bulb.move_to([center[0], center[1] + mh * 0.05, 0])
                    base = Polygon(
                        [-mw * 0.08, -mh * 0.15, 0],
                        [mw * 0.08, -mh * 0.15, 0],
                        [mw * 0.06, -mh * 0.3, 0],
                        [-mw * 0.06, -mh * 0.3, 0],
                        stroke_color=stroke, stroke_width=3, fill_opacity=0,
                    )
                    base.move_to([center[0], center[1] - mh * 0.18, 0])
                    group.add(bulb, base)
                    mob = group
                elif shape == "flag":
                    group = VGroup()
                    pole = Line(
                        [center[0] - mw * 0.3, center[1] - mh * 0.35, 0],
                        [center[0] - mw * 0.3, center[1] + mh * 0.4, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    cloth = Polygon(
                        [center[0] - mw * 0.3, center[1] + mh * 0.4, 0],
                        [center[0] + mw * 0.2, center[1] + mh * 0.25, 0],
                        [center[0] - mw * 0.3, center[1] + mh * 0.1, 0],
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )
                    group.add(pole, cloth)
                    mob = group
                # ── Math / Science shapes ──
                elif shape == "sigma":
                    mob = _text("Σ", font_size=int(min(mw, mh) * 1.5), color=stroke)
                elif shape == "pi":
                    mob = _text("π", font_size=int(min(mw, mh) * 1.5), color=stroke)
                elif shape == "infinity":
                    mob = _text("∞", font_size=int(min(mw, mh) * 1.5), color=stroke)
                elif shape == "delta":
                    mob = _text("Δ", font_size=int(min(mw, mh) * 1.5), color=stroke)
                elif shape == "theta":
                    mob = _text("Θ", font_size=int(min(mw, mh) * 1.5), color=stroke)
                # ── Misc shapes ──
                elif shape == "flag_checkered":
                    group = VGroup()
                    pole = Line(
                        [center[0] - mw * 0.3, center[1] - mh * 0.35, 0],
                        [center[0] - mw * 0.3, center[1] + mh * 0.4, 0],
                        stroke_color=stroke, stroke_width=4,
                    )
                    group.add(pole)
                    for row in range(3):
                        for col in range(3):
                            if (row + col) % 2 == 0:
                                x = center[0] - mw * 0.25 + col * mw * 0.17
                                y = center[1] + mh * 0.25 - row * mh * 0.17
                                sq = Rectangle(width=mw * 0.17, height=mh * 0.17, stroke_width=0,
                                               fill_color=stroke, fill_opacity=0.6)
                                sq.move_to([x, y, 0])
                                group.add(sq)
                    mob = group
                elif shape == "target":
                    group = VGroup()
                    for r in [0.38, 0.25, 0.12]:
                        c = Circle(radius=min(mw, mh) * r, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        c.move_to(center)
                        group.add(c)
                    dot = Dot(center, radius=0.06, color=stroke)
                    group.add(dot)
                    mob = group
                elif shape == "compass":
                    group = VGroup()
                    outer = Circle(radius=min(mw, mh) * 0.4, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    outer.move_to(center)
                    group.add(outer)
                    needle = Line(
                        [center[0], center[1] - mh * 0.25, 0],
                        [center[0], center[1] + mh * 0.25, 0],
                        stroke_color=stroke, stroke_width=3,
                    )
                    group.add(needle)
                    dot = Dot(center, radius=0.05, color=stroke)
                    group.add(dot)
                    mob = group
                elif shape == "map":
                    group = VGroup()
                    body = RoundedRectangle(
                        width=mw * 0.8, height=mh * 0.65, corner_radius=0.06,
                        stroke_color=stroke, stroke_width=4, fill_color="#1a1a2e", fill_opacity=0.9,
                    )
                    body.move_to(center)
                    fold1 = Line(
                        [center[0] - mw * 0.1, center[1] - mh * 0.32, 0],
                        [center[0] - mw * 0.1, center[1] + mh * 0.32, 0],
                        stroke_color=stroke, stroke_width=2, stroke_opacity=0.4,
                    )
                    group.add(body, fold1)
                    mob = group
                elif shape == "clock":
                    group = VGroup()
                    outer = Circle(radius=min(mw, mh) * 0.4, stroke_color=stroke, stroke_width=4, fill_opacity=0)
                    outer.move_to(center)
                    group.add(outer)
                    hour = Line(center, [center[0] + mw * 0.15, center[1] + mh * 0.15, 0],
                               stroke_color=stroke, stroke_width=3)
                    minute = Line(center, [center[0], center[1] + mh * 0.28, 0],
                                  stroke_color=stroke, stroke_width=2)
                    group.add(hour, minute)
                    dot = Dot(center, radius=0.04, color=stroke)
                    group.add(dot)
                    mob = group
                else:
                    mob = RoundedRectangle(
                        width=mw, height=mh, corner_radius=0.08,
                        stroke_color=stroke, stroke_width=4, fill_opacity=0,
                    )

                mob.move_to(center)
                steps.append(("create", mob, max(14.0, (mw + mh) * 8)))

                content = VGroup()
                if shape == "code" or code:
                    if label:
                        lab = _stacked_text(
                            _label_lines(label), font_size=20, color=label_color,
                        )
                        content.add(lab)
                    code_txt = _text(
                        code or "",
                        font_size=16,
                        color=_color("ink"),
                        font="Consolas",
                        line_spacing=0.85,
                    )
                    content.add(code_txt)
                    content.arrange(direction=np.array([0, -1, 0]), buff=0.12, aligned_edge=np.array([-1, 0, 0]))
                    content.move_to(center)
                    _fit_mobject(content, mw, mh, pad=0.88)
                    steps.append(("write", content, 22.0 + 2.0 * len((code or "").splitlines())))
                    node_mobs[nid] = VGroup(mob, content)
                elif label and shape not in CONTAINER_SHAPES:
                    # Detailed pictogram — caption below, not centered on
                    # top of the icon's own internal detail.
                    label_room = 0.28
                    icon_h = mh * (1.0 - label_room)
                    mob.move_to([center[0], center[1] + mh * label_room / 2, 0])
                    if mob.width > mw * 1.05:
                        mob.scale_to_fit_width(mw)
                    if mob.height > icon_h * 1.05:
                        mob.scale_to_fit_height(icon_h * 0.95)
                    lab = _stacked_text(
                        _label_lines(label), font_size=18, color=label_color,
                    )
                    _fit_mobject(lab, mw * 0.95, mh * label_room * 0.9)
                    lab.move_to([center[0], center[1] - mh / 2 + mh * label_room / 2, 0])
                    steps.append(("write", lab, 12.0))
                    node_mobs[nid] = VGroup(mob, lab)
                elif label:
                    lab = _stacked_text(
                        _label_lines(label), font_size=22, color=label_color,
                    )
                    _fit_mobject(lab, mw, mh, pad=0.85)
                    lab.move_to(center)
                    steps.append(("write", lab, 12.0))
                    node_mobs[nid] = VGroup(mob, lab)
                else:
                    node_mobs[nid] = mob

                by_id[nid] = n

            # Obstacles annotations must stay clear of: every node box up
            # front, plus every edge-label badge as it's created below (both
            # used to be invisible to the annotation placer, which only knew
            # about the x/y it was told to render at).
            def _box_of(mob):
                c = mob.get_center()
                return (c[0] - mob.width / 2, c[1] - mob.height / 2,
                        c[0] + mob.width / 2, c[1] + mob.height / 2)

            obstacle_boxes = []
            for n in nodes:
                ncx = n["x"] + n.get("w", 140) / 2
                ncy = n["y"] + n.get("h", 70) / 2
                nc = _to_manim(ncx, ncy)
                nmw, nmh = _size(n.get("w", 140), n.get("h", 70))
                obstacle_boxes.append((nc[0] - nmw / 2, nc[1] - nmh / 2, nc[0] + nmw / 2, nc[1] + nmh / 2))

            def border_point(node, toward):
                cx = node["x"] + node.get("w", 140) / 2
                cy = node["y"] + node.get("h", 70) / 2
                w = node.get("w", 140)
                h = node.get("h", 70)
                tx, ty = toward[0], toward[1]
                # toward is manim coords — convert node center to manim and work in manim space
                c = _to_manim(cx, cy)
                mw, mh = _size(w, h)
                dx, dy = tx - c[0], ty - c[1]
                if abs(dx) < 1e-6 and abs(dy) < 1e-6:
                    return c
                sx = (mw / 2) / abs(dx) if abs(dx) > 1e-6 else 1e9
                sy = (mh / 2) / abs(dy) if abs(dy) > 1e-6 else 1e9
                s = min(sx, sy)
                return np.array([c[0] + dx * s, c[1] + dy * s, 0.0])

            for e in edges:
                src = by_id.get(str(e.get("from") or e.get("from_") or ""))
                dst = by_id.get(str(e.get("to") or ""))
                if not src or not dst:
                    continue
                sc = _to_manim(
                    src["x"] + src.get("w", 140) / 2,
                    src["y"] + src.get("h", 70) / 2,
                )
                dc = _to_manim(
                    dst["x"] + dst.get("w", 140) / 2,
                    dst["y"] + dst.get("h", 70) / 2,
                )
                start = border_point(src, dc)
                end = border_point(dst, sc)
                col = _color(e.get("color"), "blue")
                arrow = Arrow(
                    start, end,
                    buff=0.05,
                    stroke_width=float(e.get("width") or 4),
                    color=col,
                    max_tip_length_to_length_ratio=0.12,
                )
                steps.append(("grow", arrow, 16.0))

                if e.get("label"):
                    badge = _edge_label_badge(
                        str(e["label"]),
                        _color(e.get("label_color") or e.get("color"), "orange"),
                        start,
                        end,
                        obstacle_boxes=obstacle_boxes,
                    )
                    steps.append(("fade", badge, 12.0))
                    obstacle_boxes.append(_box_of(badge))

                if e.get("icon") == "cloud":
                    mid = (start + end) / 2 + np.array([0, 0.55, 0])
                    cloud = VGroup(
                        Circle(radius=0.22, stroke_color=_color("white"), stroke_width=2, fill_opacity=0),
                        Circle(radius=0.28, stroke_color=_color("white"), stroke_width=2, fill_opacity=0).shift([0.2, 0, 0]),
                        Circle(radius=0.2, stroke_color=_color("white"), stroke_width=2, fill_opacity=0).shift([0.05, 0.15, 0]),
                    )
                    cloud.move_to(mid)
                    steps.append(("create", cloud, 10.0))
                    if e.get("icon_label"):
                        il = _text(str(e["icon_label"]), font_size=18, color=_color("white"))
                        il.next_to(cloud, direction=np.array([0, -1, 0]), buff=0.08)
                        steps.append(("write", il, 8.0))

            ann_margin = 0.12

            for ann in annotations:
                text = ann.get("text") or ann.get("label") or ""
                if not text:
                    continue
                color = _color(ann.get("color"), "red")
                lab = _stacked_text(
                    _label_lines(text),
                    font_size=int(ann.get("size") or 22),
                    color=color,
                )
                # Cap width so long callouts don't run off-frame.
                max_ann_w = FRAME_W * 0.4
                _fit_mobject(lab, max_ann_w, FRAME_H * 0.25, pad=0.98)
                badge = _pill_badge(lab, color)

                def box_at(p, badge=badge):
                    hw, hh = badge.width / 2 + ann_margin, badge.height / 2 + ann_margin
                    return (p[0] - hw, p[1] - hh, p[0] + hw, p[1] + hh)

                def clear_of_obstacles(p, box_at=box_at):
                    b = box_at(p)
                    return not any(_boxes_overlap(b, ob) for ob in obstacle_boxes)

                # Annotations use left-edge anchoring historically — the given
                # x/y is the anchor's left edge, not the badge's center.
                anchor = _to_manim(float(ann.get("x", 100)), float(ann.get("y", 100)))
                pos = anchor + np.array([badge.width / 2, 0.0, 0.0])

                if not clear_of_obstacles(pos):
                    half_h = badge.height / 2 + ann_margin
                    ax0, _ay0, ax1, _ay1 = box_at(pos)
                    candidates = []
                    for ox0, oy0, ox1, oy1 in obstacle_boxes:
                        if ax0 < ox1 and ax1 > ox0:  # this obstacle is in the way vertically
                            candidates.append(np.array([pos[0], oy1 + half_h, 0.0]))  # above it
                            candidates.append(np.array([pos[0], oy0 - half_h, 0.0]))  # below it
                    candidates.append(pos + np.array([0.0, 1.2, 0.0]))
                    candidates.append(pos - np.array([0.0, 1.2, 0.0]))
                    pos = next((c for c in candidates if clear_of_obstacles(c)), candidates[0])

                badge.move_to(pos)
                _clamp_to_frame(badge)
                steps.append(("write", badge, 12.0))
                obstacle_boxes.append(_box_of(badge))

            total_w = sum(w for _, _, w in steps) or 1.0
            for kind, mob, w in steps:
                rt = max(0.08, draw_budget * (w / total_w))
                if kind == "create":
                    self.play(Create(mob), run_time=rt)
                elif kind == "write":
                    self.play(Write(mob), run_time=rt)
                elif kind == "grow":
                    self.play(GrowArrow(mob), run_time=rt)
                elif kind == "fade":
                    self.play(FadeIn(mob), run_time=rt)

            self.wait(hold)

    return SketchDiagramScene


def render_scene_to_mp4(scene_cls, kind: str, key: str, out_mp4: str, fps: int = 15) -> bool:
    """Shared Manim render harness: renders `scene_cls` to a cached mp4 keyed by
    (kind, key), then copies it to `out_mp4`. Returns True on success.

    Factored out of the old render_manim_diagram so listing/math/slide views
    (manim_views.py) reuse the exact same tempconfig/cache/cleanup logic
    instead of a second copy that could drift.
    """
    if not manim_available():
        return False
    _ensure_dir(ASSETS_MANIM_DIR)
    _ensure_dir(os.path.dirname(out_mp4) or ".")

    stem = f"{kind}_{key}"
    cache_mp4 = os.path.join(ASSETS_MANIM_DIR, f"{stem}.mp4")
    if os.path.exists(cache_mp4) and os.path.getsize(cache_mp4) > 0:
        if os.path.abspath(cache_mp4) != os.path.abspath(out_mp4):
            shutil.copy2(cache_mp4, out_mp4)
        return True

    from manim import tempconfig

    media_dir = os.path.join(ASSETS_MANIM_DIR, f"run_{stem}")
    _ensure_dir(media_dir)

    try:
        with tempconfig({
            "pixel_width": PIXEL_W,
            "pixel_height": PIXEL_H,
            "frame_rate": fps,
            "frame_width": FRAME_W,
            "frame_height": FRAME_H,
            "background_color": BG,
            "media_dir": media_dir,
            "video_dir": os.path.join(media_dir, "videos"),
            "images_dir": os.path.join(media_dir, "images"),
            "text_dir": os.path.join(media_dir, "texts"),
            "partial_movie_dir": os.path.join(media_dir, "partial"),
            "output_file": stem,
            "format": "mp4",
            "write_to_movie": True,
            "disable_caching": True,
            "preview": False,
            "verbosity": "ERROR",
            "progress_bar": "none",
        }):
            scene = scene_cls()
            scene.render()
    except Exception as exc:
        print(f"[manim] render failed ({kind}): {exc}")
        try:
            shutil.rmtree(media_dir, ignore_errors=True)
        except OSError:
            pass
        return False

    # Find final mp4 (not partial movie segments)
    found = None
    candidates = []
    for p in Path(media_dir).rglob("*.mp4"):
        # Skip Manim partial_movie_dir chunks
        if "partial" in p.parts:
            continue
        if p.stat().st_size > 0:
            candidates.append(p)
    if candidates:
        # Prefer the named output file; else largest
        named = [p for p in candidates if stem in p.name or p.name.startswith(stem)]
        pool = named or candidates
        found = str(max(pool, key=lambda p: p.stat().st_size))

    if not found:
        print(f"[manim] no mp4 produced ({kind})")
        try:
            shutil.rmtree(media_dir, ignore_errors=True)
        except OSError:
            pass
        return False

    shutil.copy2(found, cache_mp4)
    if os.path.abspath(cache_mp4) != os.path.abspath(out_mp4):
        shutil.copy2(cache_mp4, out_mp4)

    # Cleanup bulky intermediate tree (keep final cache)
    try:
        shutil.rmtree(media_dir, ignore_errors=True)
    except OSError:
        pass
    return os.path.exists(out_mp4)


def render_manim_diagram(
    diagram: dict | None,
    duration: float,
    out_mp4: str,
    title: str = "",
    fps: int = 15,
) -> bool:
    """Render diagram to MP4 with Manim. Returns True on success."""
    if not manim_available():
        return False
    diagram = diagram or {}
    duration = max(0.8, float(duration))
    key = _cache_key(diagram, duration, title, fps)
    scene_cls = _build_scene_class(diagram, title, duration)
    return render_scene_to_mp4(scene_cls, "diagram", key, out_mp4, fps=fps)


def prefetch_manim(diagram: dict | None, duration: float = 8.0, title: str = "") -> None:
    """Warm Manim cache for a diagram."""
    if not manim_available():
        return
    resolved = resolve_diagram(diagram) or diagram
    if not resolved or not (resolved.get("nodes") if isinstance(resolved, dict) else None):
        return
    key = _cache_key(resolved, duration, title or resolved.get("title") or "", 15)
    out = os.path.join(ASSETS_MANIM_DIR, f"diagram_{key}.mp4")
    if os.path.exists(out) and os.path.getsize(out) > 0:
        return
    render_manim_diagram(resolved, duration, out, title=title or resolved.get("title") or "")
