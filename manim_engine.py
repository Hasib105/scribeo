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


ASSETS_MANIM_DIR = os.path.join("assets", "manim")
PIXEL_W, PIXEL_H = 1280, 720
FRAME_W, FRAME_H = 14.222, 8.0  # 16:9

# Neon icon palette (system-design tutorial frames)
BG = "#000000"
PALETTE = {
    "white": "#E5E7EB",
    "yellow": "#FBBF24",
    "salmon": "#F472B6",
    "pink": "#F472B6",
    "red": "#F87171",
    "blue": "#67E8F9",
    "cyan": "#5EEAD4",
    "teal": "#5EEAD4",
    "green": "#5EEAD4",
    "orange": "#FBBF24",
    "gray": "#9CA3AF",
    "muted": "#9CA3AF",
    "ink": "#E5E7EB",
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
    """Marker-style text (handwritten font when available)."""
    from manim_icons import sketch_text
    weight = kwargs.pop("weight", "BOLD")
    try:
        return sketch_text(content, font_size=font_size, color=color, weight=weight)
    except Exception:
        from manim import Text
        content = (content or "").replace("\\n", "\n")
        return Text(content, font_size=font_size, color=color)


def _cache_key(diagram: dict, duration: float, title: str, fps: int) -> str:
    payload = json.dumps(
        {"d": diagram, "t": round(duration, 2), "title": title, "fps": fps},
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
    gap = 48
    if direction.upper() in ("TD", "TB"):
        y = 110
        for node in laid:
            w = node.get("w", 160)
            h = node.get("h", 80)
            node["x"] = 640 - w // 2
            node["y"] = y
            node["w"] = w
            node["h"] = h
            y += h + gap
    else:
        total_w = sum(n.get("w", 160) for n in laid) + gap * max(0, n - 1)
        x = max(40, (1280 - total_w) // 2)
        for node in laid:
            w = node.get("w", 160)
            h = node.get("h", 80)
            node["x"] = x
            node["y"] = 280 - h // 2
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
            aw, ah = a.get("w", 140), a.get("h", 70)
            bw, bh = b.get("w", 140), b.get("h", 70)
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
        Scene, VGroup, RoundedRectangle, Rectangle, Circle, Polygon,
        Arrow, Dot, Line, Cross, Create, Write, FadeIn, GrowArrow,
    )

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
                        icon.move_to(center)
                        # Fit roughly into node box
                        if icon.width > mw * 1.15:
                            icon.scale_to_fit_width(mw * 1.05)
                        if icon.height > mh * 1.15 and shape not in ("table", "schema", "card"):
                            icon.scale_to_fit_height(mh * 1.05)
                        steps.append(("create", icon, 22.0))
                        group = VGroup(icon)
                        if label and shape not in ("table", "schema", "card"):
                            lab = _text(label.upper(), font_size=22, color=label_color)
                            lab.next_to(icon, direction=np.array([0, -1, 0]), buff=0.18)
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
                    rng = np.random.default_rng(abs(hash(nid)) % (2**32))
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
                    # Approximate cloud as overlapping ellipses via circles
                    mob = VGroup(
                        Circle(radius=mw * 0.22, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        .shift([-mw * 0.15, -mh * 0.05, 0]),
                        Circle(radius=mw * 0.28, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        .shift([mw * 0.1, 0, 0]),
                        Circle(radius=mw * 0.2, stroke_color=stroke, stroke_width=3, fill_opacity=0)
                        .shift([0, mh * 0.12, 0]),
                    )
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
                        lab = _text(label, font_size=22, color=label_color)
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
                    if content.width > mw * 0.9:
                        content.scale_to_fit_width(mw * 0.88)
                    if content.height > mh * 0.85:
                        content.scale_to_fit_height(mh * 0.82)
                    steps.append(("write", content, 22.0 + 2.0 * len((code or "").splitlines())))
                    node_mobs[nid] = VGroup(mob, content)
                elif label:
                    lab = _text(label, font_size=26, color=label_color)
                    if lab.width > mw * 0.9:
                        lab.scale_to_fit_width(mw * 0.88)
                    lab.move_to(center)
                    steps.append(("write", lab, 12.0))
                    node_mobs[nid] = VGroup(mob, lab)
                else:
                    node_mobs[nid] = mob

                by_id[nid] = n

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
                    mid = (start + end) / 2 + np.array([0, 0.25, 0])
                    lab = _text(
                        str(e["label"]),
                        font_size=22,
                        color=_color(e.get("label_color") or e.get("color"), "red"),
                    )
                    lab.move_to(mid)
                    steps.append(("write", lab, 10.0))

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

            for ann in annotations:
                text = ann.get("text") or ann.get("label") or ""
                if not text:
                    continue
                lab = _text(
                    text,
                    font_size=int(ann.get("size") or 22),
                    color=_color(ann.get("color"), "red"),
                )
                lab.move_to(_to_manim(float(ann.get("x", 100)), float(ann.get("y", 100))))
                lab.shift([lab.width / 2, 0, 0])
                steps.append(("write", lab, 12.0))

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
    _ensure_dir(ASSETS_MANIM_DIR)
    _ensure_dir(os.path.dirname(out_mp4) or ".")

    key = _cache_key(diagram, duration, title, fps)
    cache_mp4 = os.path.join(ASSETS_MANIM_DIR, f"diagram_{key}.mp4")
    if os.path.exists(cache_mp4) and os.path.getsize(cache_mp4) > 0:
        if os.path.abspath(cache_mp4) != os.path.abspath(out_mp4):
            shutil.copy2(cache_mp4, out_mp4)
        return True

    from manim import tempconfig

    scene_cls = _build_scene_class(diagram, title, duration)
    media_dir = os.path.join(ASSETS_MANIM_DIR, f"run_{key}")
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
            "output_file": f"diagram_{key}",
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
        print(f"[manim] render failed: {exc}")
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
        named = [p for p in candidates if f"diagram_{key}" in p.name or p.name.startswith("diagram_")]
        pool = named or candidates
        found = str(max(pool, key=lambda p: p.stat().st_size))

    if not found:
        print("[manim] no mp4 produced")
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
