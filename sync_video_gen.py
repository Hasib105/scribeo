import asyncio
import json
import math
import os
import textwrap
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import lru_cache

import edge_tts
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy import (
    VideoClip,
    AudioFileClip,
    concatenate_videoclips,
)

from canvas import (
    Canvas, WIDTH, HEIGHT, load_font, load_mono_font, _lerp_color,
    BG, PANEL, SIDEBAR, TEXT, MUTED, ACCENT, GREEN, YELLOW, ORANGE, TERM_BG, ACTIVE_ROW,
    render_latex_to_image, _latex_to_plain, _sanitize_mathtext,
    resolve_math_reveal, looks_like_math, parts_rebuild_formula, tokenize_formula,
)


FPS = 15
DEFAULT_VOICE = "en-US-AndrewNeural"
MAX_DURATION = 1800  # 30 minutes in seconds

# IDE layout constants
SIDEBAR_W = 220
HEADER_H = 48
TAB_H = 36
TERMINAL_H = 180
EDITOR_TOP = HEADER_H + TAB_H
EDITOR_BOTTOM = HEIGHT - TERMINAL_H

# Scene types
SCENE_CODE = "code"
SCENE_THEORY = "theory"
SCENE_MATH = "math"
SCENE_SPLIT = "split"

# View-mode actions (new)
VIEW_ACTIONS = {"slide", "diagram", "math", "whiteboard"}
WHITEBRD = (22, 24, 36)
WHITEBRD_BOTTOM = (14, 16, 26)
CARD_BG = (32, 36, 54)
CARD_BORDER = (70, 90, 140)
PURPLE = (198, 160, 246)
RED = (237, 135, 150)
NODE_COLORS = {
    "blue": (69, 132, 196),
    "green": (90, 165, 110),
    "orange": (210, 140, 70),
    "red": (200, 90, 90),
    "purple": (150, 110, 200),
}
MARGIN = 80
HEADER_BAR_H = 88


def _paste_centered_rgba(base_img, overlay, max_w=None, max_h=None, cy=None):
    """Scale and paste an RGBA overlay centered on base_img. Returns height used."""
    max_w = max_w or (WIDTH - 2 * MARGIN)
    max_h = max_h or (HEIGHT - HEADER_BAR_H - 80)
    img = overlay.convert("RGBA")
    scale = min(max_w / max(1, img.width), max_h / max(1, img.height), 1.0)
    if scale < 0.999:
        img = img.resize(
            (max(1, int(img.width * scale)), max(1, int(img.height * scale))),
            Image.LANCZOS,
        )
    if cy is None:
        cy = HEADER_BAR_H + (HEIGHT - HEADER_BAR_H) // 2
    x = (WIDTH - img.width) // 2
    y = int(cy - img.height / 2)
    y = max(HEADER_BAR_H + 16, y)
    base_img.paste(img, (x, y), img)
    return img.height


def render_mermaid_diagram_frame(mermaid_source, title="Diagram", progress=1.0):
    """Render a Mermaid diagram into a theory chrome frame with fade-in."""
    from diagram_engine import cached_mermaid_image, resolve_diagram_mermaid

    img = _gradient_bg()
    d = _draw_theory_chrome(img, "Diagram", title or "Architecture")
    source = mermaid_source if isinstance(mermaid_source, str) else resolve_diagram_mermaid(mermaid_source)
    overlay = cached_mermaid_image(source, True) if source else None
    if overlay is None:
        # Fallback message
        font = load_font(28)
        msg = "Diagram render unavailable — install Node.js (npx mermaid-cli)"
        bbox = d.textbbox((0, 0), msg, font=font)
        tw = bbox[2] - bbox[0]
        d.text(((WIDTH - tw) // 2, HEIGHT // 2), msg, fill=MUTED, font=font)
        return img

    # Fade-in synced to voice progress
    p = max(0.0, min(1.0, progress))
    if p < 0.15:
        # Only chrome while voice starts
        return img
    fade = min(1.0, (p - 0.15) / 0.35) if p < 0.5 else 1.0
    if fade < 0.999:
        overlay = overlay.copy()
        alpha = overlay.split()[-1].point(lambda a: int(a * fade))
        overlay.putalpha(alpha)
    _paste_centered_rgba(img, overlay)
    return img


def wrap_code(code, width=72):
    code = code.expandtabs(4)
    lines = []
    for raw_line in code.splitlines():
        if raw_line.strip() == "":
            lines.append("")
            continue
        wrapped = textwrap.wrap(raw_line, width=width, drop_whitespace=False)
        lines.extend(wrapped if wrapped else [""])
    return lines


def coerce_view_fields(step):
    """Fix common LLM schema drift for slide/diagram/math/whiteboard."""
    wb = step.get("whiteboard")
    if isinstance(wb, list):
        step["whiteboard"] = {"lines": [str(x) for x in wb]}
    elif isinstance(wb, str):
        step["whiteboard"] = {"lines": [wb]}
    elif wb is None and step.get("action") == "whiteboard":
        step["whiteboard"] = {"lines": []}

    math = step.get("math")
    if isinstance(math, str):
        step["math"] = {"formula": math, "parts": [], "caption": ""}
    elif isinstance(math, list):
        step["math"] = {
            "formula": " ".join(str(x) for x in math),
            "parts": [str(x) for x in math],
            "caption": "",
        }
    if isinstance(step.get("math"), dict):
        from canvas import parts_rebuild_formula
        m = step["math"]
        if m.get("parts") and m.get("formula") and not parts_rebuild_formula(m["parts"], m["formula"]):
            m["parts"] = []

    slide = step.get("slide")
    if isinstance(slide, str):
        step["slide"] = {"title": slide, "bullets": [], "highlight": ""}
    elif isinstance(slide, list):
        step["slide"] = {
            "title": "Concept",
            "bullets": [str(x) for x in slide],
            "highlight": "",
        }

    diagram = step.get("diagram")
    if isinstance(diagram, str):
        step["diagram"] = {"title": "Architecture", "nodes": [], "edges": []}
    elif isinstance(diagram, list):
        step["diagram"] = {"nodes": diagram, "edges": []}
    elif isinstance(diagram, dict):
        diagram.pop("mermaid", None)
        diagram.pop("source", None)
    return step


def normalize_script(data):
    """Accept legacy, new multi-file, view-mode, and multi-scene scripts."""
    steps = data.get("steps", [])
    view_only = bool(steps) and all(
        s.get("action") in VIEW_ACTIONS for s in steps
    )

    if "files" not in data or data["files"] is None:
        data["files"] = {}

    if not data["files"] and not view_only:
        file_name = data.get("file") or data.get("active_file") or "main.py"
        data["files"] = {file_name: data.get("initial_code", "")}
        data["active_file"] = file_name

    if data.get("files") and data.get("active_file") not in data["files"]:
        data["active_file"] = next(iter(data["files"]))
    elif not data.get("active_file"):
        data["active_file"] = next(iter(data["files"]), "")

    for step in data.get("steps", []):
        step.setdefault("action", "type")
        step.setdefault("file", "")
        step.setdefault("add", "")
        step.setdefault("cmd", "")
        step.setdefault("output", "")
        step.setdefault("reveal", "progressive")
        coerce_view_fields(step)
        if step["action"] in ("type", "create") and step["add"] and not step["add"].endswith("\n"):
            step["add"] += "\n"
        if step["action"] in ("type", "open", "create") and not step["file"]:
            step["file"] = data.get("active_file") or ""
    return data


# ============================================================================
# IDE Renderer (existing, unchanged logic)
# ============================================================================

def render_ide_image(title, files, active_file, terminal_lines, cursor=""):
    bg = BG
    panel = PANEL
    sidebar = SIDEBAR
    text_color = TEXT
    muted = MUTED
    accent = ACCENT
    green = GREEN
    term_bg = TERM_BG
    active_row = ACTIVE_ROW

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    title_font = load_font(22)
    code_font = load_mono_font(20)
    small_font = load_font(16)

    # Header
    draw.rectangle([(0, 0), (WIDTH, HEADER_H)], fill=panel)
    draw.text((16, 12), "● ● ●", fill=accent, font=title_font)
    draw.text((90, 12), title, fill=muted, font=title_font)

    # Sidebar / file tree
    draw.rectangle([(0, HEADER_H), (SIDEBAR_W, HEIGHT)], fill=sidebar)
    draw.text((16, HEADER_H + 14), "EXPLORER", fill=muted, font=small_font)
    y = HEADER_H + 44
    for name in files:
        if name == active_file:
            draw.rectangle([(8, y - 4), (SIDEBAR_W - 8, y + 24)], fill=active_row)
            color = accent
        else:
            color = text_color
        draw.text((20, y), name, fill=color, font=small_font)
        y += 30

    # Tab bar
    draw.rectangle([(SIDEBAR_W, HEADER_H), (WIDTH, EDITOR_TOP)], fill=panel)
    draw.rectangle(
        [(SIDEBAR_W + 8, HEADER_H + 4), (SIDEBAR_W + 8 + max(120, len(active_file) * 11), EDITOR_TOP - 2)],
        fill=active_row,
    )
    draw.text((SIDEBAR_W + 20, HEADER_H + 8), active_file, fill=text_color, font=small_font)

    # Editor body
    code = files.get(active_file, "") + cursor
    wrapped = wrap_code(code) or [""]
    max_lines = max(1, (EDITOR_BOTTOM - EDITOR_TOP - 20) // 28)
    visible = wrapped[-max_lines:]
    start_no = max(1, len(wrapped) - len(visible) + 1)

    y = EDITOR_TOP + 12
    for i, line in enumerate(visible):
        draw.text((SIDEBAR_W + 16, y), f"{start_no + i:02d}", fill=muted, font=code_font)
        draw.text((SIDEBAR_W + 60, y), line if line else " ", fill=text_color, font=code_font)
        y += 28

    # Terminal
    draw.rectangle([(SIDEBAR_W, EDITOR_BOTTOM), (WIDTH, HEIGHT)], fill=term_bg)
    draw.rectangle([(SIDEBAR_W, EDITOR_BOTTOM), (WIDTH, EDITOR_BOTTOM + 28)], fill=panel)
    draw.text((SIDEBAR_W + 16, EDITOR_BOTTOM + 5), "TERMINAL", fill=muted, font=small_font)

    term_y = EDITOR_BOTTOM + 36
    for line in terminal_lines[-5:]:
        color = green if line.startswith("$") else text_color
        draw.text((SIDEBAR_W + 16, term_y), line, fill=color, font=code_font)
        term_y += 26

    return img


@lru_cache(maxsize=512)
def render_ide_cached(title, files_key, active_file, terminal_key, cursor):
    files = dict(json.loads(files_key))
    terminal_lines = json.loads(terminal_key)
    return np.array(render_ide_image(title, files, active_file, terminal_lines, cursor))


def frame_from_state(title, files, active_file, terminal_lines, cursor=""):
    files_key = json.dumps(files, sort_keys=True, ensure_ascii=False)
    terminal_key = json.dumps(terminal_lines, ensure_ascii=False)
    return render_ide_cached(title, files_key, active_file, terminal_key, cursor)


# ============================================================================
# Theory / Canvas Scene Renderer
# ============================================================================

def render_theory_image(bg_color=BG, canvas_layers=None, progress=1.0, title=None):
    """Render a whiteboard-style theory scene."""
    c = Canvas(WIDTH, HEIGHT, bg_color)
    if canvas_layers:
        c.layers = canvas_layers

    img = c.render(progress=progress)

    if title:
        draw = ImageDraw.Draw(img)
        font = load_font(18)
        draw.text((20, 12), title, fill=MUTED, font=font)

    return img


def render_theory_cached(bg_key, layers_key, progress, title):
    bg = json.loads(bg_key)
    layers = json.loads(layers_key)
    img = render_theory_image(tuple(bg), layers, progress, title or None)
    return np.array(img)


# ============================================================================
# Math Scene Renderer
# ============================================================================

def render_math_image(bg_color=BG, equation_text="", highlight_terms=None,
                      show_pointer=False, pointer_pos=None, title=None):
    """Render a math equation scene with optional pointer and highlights."""
    img = Image.new("RGB", (WIDTH, HEIGHT), bg_color)
    draw = ImageDraw.Draw(img)

    if title:
        font = load_font(18)
        draw.text((20, 12), title, fill=MUTED, font=font)

    if equation_text:
        result = render_latex_to_image(equation_text, fontsize=42, color=TEXT)
        if result is not None:
            eq_img, _, _ = result
            max_w = WIDTH - 120
            if eq_img.width > max_w:
                scale = max_w / eq_img.width
                eq_img = eq_img.resize(
                    (int(eq_img.width * scale), int(eq_img.height * scale)),
                    Image.LANCZOS,
                )
            ex = (WIDTH - eq_img.width) // 2
            ey = (HEIGHT - eq_img.height) // 2
            img.paste(eq_img, (ex, ey), eq_img)
        else:
            font = load_font(36)
            plain = _latex_to_plain(equation_text)
            draw.text((WIDTH // 2 - 200, HEIGHT // 2 - 20), plain, fill=TEXT, font=font)

    if show_pointer and pointer_pos:
        px, py = pointer_pos
        draw.polygon([(px, py), (px - 12, py - 22), (px + 12, py - 22)], fill=YELLOW)
        draw.rectangle([(px - 5, py - 22), (px + 5, py - 42)], fill=YELLOW)

    return img


# ============================================================================
# New view modes: slide / diagram / math / whiteboard
# ============================================================================

def _gradient_bg(top=WHITEBRD, bottom=WHITEBRD_BOTTOM):
    """Vertical gradient background for theory views (fast NumPy path)."""
    arr = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    for c in range(3):
        col = np.linspace(top[c], bottom[c], HEIGHT, dtype=np.float64).reshape(HEIGHT, 1)
        arr[:, :, c] = col
    return Image.fromarray(arr, mode="RGB")


def _draw_theory_chrome(img, mode_label, title, caption=None):
    """Shared header + optional caption for theory views."""
    d = ImageDraw.Draw(img)
    # Header bar
    d.rectangle([(0, 0), (WIDTH, HEADER_BAR_H)], fill=PANEL)
    d.rectangle([(0, HEADER_BAR_H - 3), (WIDTH, HEADER_BAR_H)], fill=ACCENT)

    mode_f = load_font(16)
    title_f = load_font(34)
    d.text((MARGIN, 14), mode_label.upper(), fill=MUTED, font=mode_f)
    if title:
        d.text((MARGIN, 40), title[:64], fill=ACCENT, font=title_f)

    if caption:
        cap_f = load_font(22)
        bbox = d.textbbox((0, 0), caption, font=cap_f)
        tw = bbox[2] - bbox[0]
        d.text(((WIDTH - tw) // 2, HEIGHT - 56), caption, fill=MUTED, font=cap_f)
    return d


def _paste_math(img, latex, fontsize=56, color=TEXT, max_w=None, cy=None):
    """Render LaTeX centered horizontally; returns (pasted, height) or (False, 0)."""
    max_w = max_w or (WIDTH - 2 * MARGIN)
    result = render_latex_to_image(latex, fontsize=fontsize, color=color)
    if result is None:
        return False, 0
    eq_img, _, _ = result
    if eq_img.width > max_w:
        scale = max_w / eq_img.width
        eq_img = eq_img.resize(
            (int(eq_img.width * scale), int(eq_img.height * scale)),
            Image.LANCZOS,
        )
    if cy is None:
        cy = HEIGHT // 2
    x = (WIDTH - eq_img.width) // 2
    y = int(cy - eq_img.height / 2)
    img.paste(eq_img, (x, y), eq_img)
    return True, eq_img.height


def _draw_equation_card(img, d, latex, fontsize=58, cy=None, card_pad=28):
    """Draw a soft rounded card and paste a math equation centered inside."""
    cy = cy if cy is not None else HEIGHT // 2 - 10
    result = render_latex_to_image(latex, fontsize=fontsize, color=TEXT)
    if result is None:
        plain = _latex_to_plain(latex)
        font = load_font(36)
        bbox = d.textbbox((0, 0), plain, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        card_w = min(WIDTH - 2 * MARGIN, tw + 2 * card_pad + 40)
        card_h = th + 2 * card_pad + 20
        cx0 = (WIDTH - card_w) // 2
        cy0 = int(cy - card_h / 2)
        d.rounded_rectangle(
            [(cx0, cy0), (cx0 + card_w, cy0 + card_h)],
            radius=18, fill=CARD_BG, outline=CARD_BORDER, width=2,
        )
        d.text(((WIDTH - tw) // 2, int(cy - th / 2)), plain, fill=TEXT, font=font)
        return card_h

    eq_img, _, _ = result
    max_w = WIDTH - 2 * MARGIN - 2 * card_pad
    if eq_img.width > max_w:
        scale = max_w / eq_img.width
        eq_img = eq_img.resize(
            (int(eq_img.width * scale), int(eq_img.height * scale)),
            Image.LANCZOS,
        )
    card_w = min(WIDTH - 2 * MARGIN, eq_img.width + 2 * card_pad + 48)
    card_h = eq_img.height + 2 * card_pad + 24
    cx0 = (WIDTH - card_w) // 2
    cy0 = int(cy - card_h / 2)
    d.rounded_rectangle(
        [(cx0, cy0), (cx0 + card_w, cy0 + card_h)],
        radius=18, fill=CARD_BG, outline=CARD_BORDER, width=2,
    )
    img.paste(
        eq_img,
        ((WIDTH - eq_img.width) // 2, int(cy - eq_img.height / 2)),
        eq_img,
    )
    return card_h


def render_slide_image(slide, visible_bullets, show_highlight):
    img = _gradient_bg()
    title = (slide or {}).get("title", "Concept")
    d = _draw_theory_chrome(img, "Concept", title)

    bullet_f = load_font(30)
    y = HEADER_BAR_H + 48
    for i, b in enumerate((slide or {}).get("bullets", [])):
        if i >= visible_bullets:
            break
        # Accent bar instead of tiny dot
        d.rounded_rectangle([(MARGIN, y + 6), (MARGIN + 8, y + 34)], radius=3, fill=ACCENT)
        wrapped = textwrap.wrap(b, width=62) or [""]
        for j, line in enumerate(wrapped):
            d.text((MARGIN + 28, y + j * 40), line, fill=TEXT, font=bullet_f)
        y += 40 * len(wrapped) + 22

    if show_highlight and (slide or {}).get("highlight"):
        hl = slide["highlight"]
        latex = hl if looks_like_math(hl) else hl
        # Convert plain unicode highlights to mathtext-friendly form
        if looks_like_math(hl) or any(c in hl for c in "=+·σ"):
            latex = _sanitize_mathtext(hl.replace("·", r" \cdot ").replace("σ", r"\sigma"))
            _draw_equation_card(img, d, latex, fontsize=44, cy=HEIGHT - 130)
        else:
            d.rounded_rectangle(
                [(MARGIN, HEIGHT - 150), (WIDTH - MARGIN, HEIGHT - 50)],
                radius=14, fill=CARD_BG, outline=CARD_BORDER, width=2,
            )
            font = load_font(32)
            bbox = d.textbbox((0, 0), hl, font=font)
            tw = bbox[2] - bbox[0]
            d.text(((WIDTH - tw) // 2, HEIGHT - 120), hl, fill=GREEN, font=font)
    return img


def _arrowhead(d, x1, y1, x2, y2, color, size=14):
    angle = math.atan2(y2 - y1, x2 - x1)
    ax1 = x2 - size * math.cos(angle - math.pi / 7)
    ay1 = y2 - size * math.sin(angle - math.pi / 7)
    ax2 = x2 - size * math.cos(angle + math.pi / 7)
    ay2 = y2 - size * math.sin(angle + math.pi / 7)
    d.polygon([(x2, y2), (ax1, ay1), (ax2, ay2)], fill=color)


def _box_border_point(node, toward_x, toward_y):
    """Point on node border toward an external point (clips edges to box)."""
    cx = node["x"] + node.get("w", 140) / 2
    cy = node["y"] + node.get("h", 70) / 2
    w = node.get("w", 140)
    h = node.get("h", 70)
    dx = toward_x - cx
    dy = toward_y - cy
    if abs(dx) < 1e-6 and abs(dy) < 1e-6:
        return cx, cy
    shape = node.get("shape", "box")
    if shape == "circle":
        rx, ry = w / 2, h / 2
        # ellipse border
        scale = 1.0 / math.sqrt((dx / rx) ** 2 + (dy / ry) ** 2)
        return cx + dx * scale, cy + dy * scale
    # axis-aligned box / diamond approx as box
    hw, hh = w / 2, h / 2
    scale_x = hw / abs(dx) if abs(dx) > 1e-6 else 1e9
    scale_y = hh / abs(dy) if abs(dy) > 1e-6 else 1e9
    scale = min(scale_x, scale_y)
    return cx + dx * scale, cy + dy * scale


def _edge_endpoints(src, dst):
    scx = src["x"] + src.get("w", 140) / 2
    scy = src["y"] + src.get("h", 70) / 2
    dcx = dst["x"] + dst.get("w", 140) / 2
    dcy = dst["y"] + dst.get("h", 70) / 2
    x1, y1 = _box_border_point(src, dcx, dcy)
    x2, y2 = _box_border_point(dst, scx, scy)
    return x1, y1, x2, y2


def _nodes_need_autolayout(nodes):
    if len(nodes) < 2:
        return False
    # Overlap check or all nearly same y with bad spacing
    for i, a in enumerate(nodes):
        for b in nodes[i + 1:]:
            ax2 = a["x"] + a.get("w", 140)
            ay2 = a["y"] + a.get("h", 70)
            bx2 = b["x"] + b.get("w", 140)
            by2 = b["y"] + b.get("h", 70)
            if a["x"] < bx2 and ax2 > b["x"] and a["y"] < by2 and ay2 > b["y"]:
                return True
    ys = [n["y"] for n in nodes]
    if max(ys) - min(ys) < 20 and len(nodes) >= 3:
        # stacked horizontally? check x gaps
        xs = sorted(n["x"] for n in nodes)
        for i in range(1, len(xs)):
            if xs[i] - xs[i - 1] < 40:
                return True
    return False


def _autolayout_nodes(nodes):
    """Simple left-to-right layout in the content safe area."""
    n = len(nodes)
    if n == 0:
        return nodes
    area_top = HEADER_BAR_H + 40
    area_h = HEIGHT - area_top - 80
    area_w = WIDTH - 2 * MARGIN
    gap = 48
    total_w = sum(nd.get("w", 140) for nd in nodes) + gap * (n - 1)
    start_x = MARGIN + max(0, (area_w - total_w) // 2)
    x = start_x
    laid = []
    for nd in nodes:
        nd = dict(nd)
        w, h = nd.get("w", 140), nd.get("h", 70)
        nd["x"] = int(x)
        nd["y"] = int(area_top + (area_h - h) / 2)
        nd["w"] = w
        nd["h"] = h
        laid.append(nd)
        x += w + gap
    return laid


def render_diagram_image(diagram, visible_nodes, visible_edges, title="Diagram"):
    img = _gradient_bg()
    d = _draw_theory_chrome(img, "Diagram", title or "Architecture")

    label_f = load_font(22)
    edge_f = load_font(16)

    nodes = list((diagram or {}).get("nodes", []))
    edges = (diagram or {}).get("edges", [])
    if _nodes_need_autolayout(nodes):
        nodes = _autolayout_nodes(nodes)
    by_id = {n["id"]: n for n in nodes}

    for i, e in enumerate(edges):
        if i >= visible_edges:
            break
        src = by_id.get(e.get("from") or e.get("from_"))
        dst = by_id.get(e.get("to"))
        if not src or not dst:
            continue
        x1, y1, x2, y2 = _edge_endpoints(src, dst)
        col = (140, 150, 170)
        width = 4
        if e.get("style") == "dashed":
            steps = 24
            for k in range(steps):
                if k % 2 == 0:
                    a = k / steps
                    b = (k + 1) / steps
                    d.line(
                        [(x1 + (x2 - x1) * a, y1 + (y2 - y1) * a),
                         (x1 + (x2 - x1) * b, y1 + (y2 - y1) * b)],
                        fill=col, width=width,
                    )
        else:
            d.line([(x1, y1), (x2, y2)], fill=col, width=width)
        _arrowhead(d, x1, y1, x2, y2, col)
        if e.get("label"):
            mx, my = (x1 + x2) / 2, (y1 + y2) / 2 - 18
            label = e["label"]
            if looks_like_math(label) or "_" in label:
                result = render_latex_to_image(label, fontsize=16, color=ORANGE, dpi=140)
                if result is not None:
                    eq_img, _, _ = result
                    pad = 6
                    d.rounded_rectangle(
                        [(mx - eq_img.width / 2 - pad, my - pad),
                         (mx + eq_img.width / 2 + pad, my + eq_img.height + pad)],
                        radius=8, fill=CARD_BG, outline=CARD_BORDER, width=1,
                    )
                    img.paste(eq_img, (int(mx - eq_img.width / 2), int(my)), eq_img)
                    continue
            bbox = d.textbbox((0, 0), label, font=edge_f)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
            pad = 8
            d.rounded_rectangle(
                [(mx - tw / 2 - pad, my - pad), (mx + tw / 2 + pad, my + th + pad)],
                radius=8, fill=CARD_BG, outline=CARD_BORDER, width=1,
            )
            d.text((mx - tw / 2, my), label, fill=ORANGE, font=edge_f)

    for i, n in enumerate(nodes):
        if i >= visible_nodes:
            break
        x, y, w, h = n["x"], n["y"], n.get("w", 140), n.get("h", 70)
        col = NODE_COLORS.get(n.get("color", "blue"), PANEL)
        shape = n.get("shape", "box")
        if shape == "circle":
            d.ellipse([(x, y), (x + w, y + h)], fill=col, outline=ACCENT, width=3)
        elif shape == "diamond":
            d.polygon(
                [(x + w // 2, y), (x + w, y + h // 2), (x + w // 2, y + h), (x, y + h // 2)],
                fill=col, outline=ACCENT,
            )
        else:
            d.rounded_rectangle(
                [(x, y), (x + w, y + h)], radius=14, fill=col, outline=ACCENT, width=3,
            )
        lines = n.get("label", "").split("\n")
        # Prefer mathtext for short math-ish labels (subscripts, sigma, etc.)
        label_joined = "\n".join(lines)
        if looks_like_math(label_joined) or any(
            c in label_joined for c in ("₁", "₂", "ₙ", "Σ", "σ", "·", "_")
        ):
            # Map unicode subscripts to latex
            latex_label = (
                label_joined.replace("₁", "_1").replace("₂", "_2").replace("₃", "_3")
                .replace("ₙ", "_n").replace("Σ", r"\Sigma").replace("σ", r"\sigma")
                .replace("·", r"\cdot").replace("\n", r"\\")
            )
            result = render_latex_to_image(latex_label, fontsize=22, color=(255, 255, 255), dpi=140)
            if result is not None:
                eq_img, _, _ = result
                max_w, max_h = w - 16, h - 16
                if eq_img.width > max_w or eq_img.height > max_h:
                    scale = min(max_w / eq_img.width, max_h / eq_img.height, 1.0)
                    eq_img = eq_img.resize(
                        (max(1, int(eq_img.width * scale)), max(1, int(eq_img.height * scale))),
                        Image.LANCZOS,
                    )
                img.paste(
                    eq_img,
                    (int(x + (w - eq_img.width) / 2), int(y + (h - eq_img.height) / 2)),
                    eq_img,
                )
                continue
        total_h = len(lines) * 26
        ty = y + (h - total_h) // 2
        for line in lines:
            # ASCII-safe fallback for missing glyphs
            safe = line.replace("₁", "1").replace("₂", "2").replace("₃", "3").replace("ₙ", "n")
            tw = d.textlength(safe, font=label_f)
            d.text((x + (w - tw) // 2, ty), safe, fill=(255, 255, 255), font=label_f)
            ty += 26
    return img


def render_math_view(math_spec, visible_parts, title="Equation"):
    math_spec = math_spec or {}
    img = _gradient_bg()
    caption = math_spec.get("caption") or ""
    chrome_title = title if title and title not in ("Equation", caption) else (caption or "Key equation")
    # Avoid duplicating the same string as title and caption
    bottom_cap = caption if caption and caption != chrome_title else None
    d = _draw_theory_chrome(img, "Equation", chrome_title, caption=bottom_cap)

    revealed, n_chunks = resolve_math_reveal(math_spec, visible_parts)
    formula = math_spec.get("formula") or revealed
    parts = math_spec.get("parts") or []
    use_full = visible_parts >= n_chunks
    if use_full and formula:
        latex = _sanitize_mathtext(formula)
    else:
        latex = _sanitize_mathtext(revealed)
    _draw_equation_card(img, d, latex or "y", fontsize=60, cy=HEIGHT // 2 - 10)
    return img


def render_whiteboard_view(wb, visible_lines, title="Derivation"):
    img = _gradient_bg()
    d = _draw_theory_chrome(img, "Derivation", title or "Derivation")

    lines = (wb or {}).get("lines", [])
    y = HEADER_BAR_H + 36
    num_f = load_font(22)
    for i, line in enumerate(lines):
        if i >= visible_lines:
            break
        is_current = i == visible_lines - 1
        # Step number badge
        badge_col = ORANGE if is_current else MUTED
        d.ellipse([(MARGIN, y + 4), (MARGIN + 36, y + 40)], fill=badge_col)
        num = str(i + 1)
        nb = d.textbbox((0, 0), num, font=num_f)
        nw = nb[2] - nb[0]
        d.text((MARGIN + 18 - nw / 2, y + 10), num, fill=(20, 22, 32), font=num_f)

        # Accent bar for current line
        if is_current:
            d.rectangle([(MARGIN + 48, y), (MARGIN + 54, y + 70)], fill=ACCENT)

        color = TEXT if is_current else (150, 158, 175)
        latex_line = line
        use_math = looks_like_math(line) or "\\" in line or any(c in line for c in "=+_^")
        if use_math:
            result = render_latex_to_image(latex_line, fontsize=32 if is_current else 28, color=color)
            if result is not None:
                eq_img, _, _ = result
                max_w = WIDTH - MARGIN - 100
                if eq_img.width > max_w:
                    scale = max_w / eq_img.width
                    eq_img = eq_img.resize(
                        (int(eq_img.width * scale), int(eq_img.height * scale)),
                        Image.LANCZOS,
                    )
                # Dim previous lines slightly via alpha overlay trick: just use muted color already
                img.paste(eq_img, (MARGIN + 70, y), eq_img)
                y += max(78, eq_img.height + 28)
                continue
            line = _latex_to_plain(line)
        d.text((MARGIN + 70, y + 8), line, fill=color, font=load_font(28))
        y += 72
    return img


def snap_duration(seconds, fps=FPS):
    """Snap a duration to a whole number of frames (reduces concat drift)."""
    seconds = float(seconds or 0.5)
    n_frames = max(1, int(round(seconds * fps)))
    return n_frames / float(fps)


def sync_clip_to_audio(video_clip, audio_clip):
    """Attach voice to the video clip and lock both to the same duration.

    Per-step audio attachment is required: concatenating video and audio
    separately drifts over multiple steps.
    """
    adur = float(audio_clip.duration or 0.5)
    vdur = snap_duration(adur)
    # Match audio length to video (trim tiny overshoot from mp3 padding)
    audio = audio_clip
    try:
        if (audio.duration or 0) > vdur + 1e-3:
            audio = audio.subclipped(0, vdur)
    except Exception:
        try:
            if (audio.duration or 0) > vdur + 1e-3:
                audio = audio.subclip(0, vdur)
        except Exception:
            pass
    return video_clip.with_duration(vdur).with_fps(FPS).with_audio(audio)


def _reveal_count(progress, n, hold=0.18):
    """Progressive reveal that finishes early and holds the final state.

    `hold` = fraction of the clip reserved for showing the completed frame
    while the voice finishes speaking.
    """
    n = max(1, int(n))
    p = max(0.0, min(1.0, progress))
    if p >= 1.0 - hold:
        return n
    span = max(1e-6, 1.0 - hold)
    return min(n, int((p / span) * n) + 1)


def make_slide_clip(slide, audio_clip, reveal="progressive"):
    dur = snap_duration(audio_clip.duration or 0.5)
    if isinstance(slide, list):
        slide = {"title": "Concept", "bullets": [str(x) for x in slide], "highlight": ""}
    elif isinstance(slide, str):
        slide = {"title": slide, "bullets": [], "highlight": ""}
    elif not isinstance(slide, dict):
        slide = {}
    bullets = slide.get("bullets", [])
    n = max(1, len(bullets))

    def make_frame(t):
        p = max(0.0, min(1.0, t / dur))
        if reveal == "all":
            vb, show_hl = n, True
        else:
            # Bullets in first ~65%, highlight near end, hold final ~18%
            if p < 0.65:
                vb = _reveal_count(p / 0.65, n, hold=0.0)
                show_hl = False
            else:
                vb = n
                show_hl = p >= 0.72
        return np.array(render_slide_image(slide, vb, show_hl))

    return VideoClip(make_frame, duration=dur).with_fps(FPS)


def make_diagram_clip(diagram, audio_clip, reveal="progressive", title="Diagram"):
    """Render theory diagrams with Manim only (neon icon style)."""
    dur = snap_duration(audio_clip.duration or 0.5)
    if isinstance(diagram, list):
        diagram = {"nodes": diagram, "edges": []}
    elif isinstance(diagram, str):
        raise SystemExit(
            "Diagram must use Manim icon nodes (phone, load_balancer, server, …), "
            "not Mermaid/Excalidraw strings."
        )
    elif not isinstance(diagram, dict):
        diagram = {}

    from manim_engine import (
        manim_available, render_manim_diagram, resolve_diagram, _cache_key,
    )

    if not manim_available():
        raise SystemExit("Manim is required for diagrams. Run: pip install manim")

    resolved = resolve_diagram(diagram)
    if not resolved:
        raise SystemExit(
            "Diagram needs nodes[] with Manim shapes "
            "(phone, load_balancer, server, servers, database, redis, dns, table, …)."
        )

    dtitle = resolved.get("title") or title
    key = _cache_key(resolved, dur, dtitle, FPS)
    out_mp4 = os.path.join("assets", "manim", f"diagram_{key}.mp4")
    os.makedirs(os.path.dirname(out_mp4), exist_ok=True)
    ok = render_manim_diagram(
        resolved, duration=dur, out_mp4=out_mp4, title=dtitle, fps=FPS,
    )
    if not ok or not os.path.exists(out_mp4):
        raise SystemExit(f"Manim diagram render failed for: {dtitle}")

    from moviepy import VideoFileClip, concatenate_videoclips
    v = VideoFileClip(out_mp4)
    if abs((v.duration or 0) - dur) > 0.08:
        if (v.duration or 0) > dur:
            v = v.subclipped(0, dur)
        else:
            last = v.get_frame(max(0, (v.duration or 0.1) - 0.04))
            pad = VideoClip(lambda t, _f=last: _f, duration=dur - (v.duration or 0)).with_fps(FPS)
            v = concatenate_videoclips([v, pad])
    return v.with_fps(FPS)


def make_math_view_clip(math_spec, audio_clip, title="Equation"):
    dur = snap_duration(audio_clip.duration or 0.5)
    if isinstance(math_spec, str):
        math_spec = {"formula": math_spec, "parts": [], "caption": ""}
    elif isinstance(math_spec, list):
        math_spec = {
            "formula": " ".join(str(x) for x in math_spec),
            "parts": [str(x) for x in math_spec],
            "caption": "",
        }
    elif not isinstance(math_spec, dict):
        math_spec = {}

    _, n_chunks = resolve_math_reveal(math_spec, 1)
    n = max(1, n_chunks)

    def make_frame(t):
        p = max(0.0, min(1.0, t / dur))
        vp = _reveal_count(p, n, hold=0.22)
        return np.array(render_math_view(math_spec, vp, title))

    return VideoClip(make_frame, duration=dur).with_fps(FPS)


def make_whiteboard_clip(wb, audio_clip, title="Derivation"):
    dur = snap_duration(audio_clip.duration or 0.5)
    if isinstance(wb, list):
        wb = {"lines": [str(x) for x in wb]}
    elif isinstance(wb, str):
        wb = {"lines": [wb]}
    elif not isinstance(wb, dict):
        wb = {"lines": []}
    lines = wb.get("lines", [])
    n = max(1, len(lines))

    def make_frame(t):
        p = max(0.0, min(1.0, t / dur))
        vl = _reveal_count(p, n, hold=0.20)
        return np.array(render_whiteboard_view(wb, vl, title))

    return VideoClip(make_frame, duration=dur).with_fps(FPS)


# ============================================================================
# Split Scene Renderer (Theory + Code side-by-side)
# ============================================================================
def render_split_image(title, files, active_file, terminal_lines,
                       canvas_layers=None, canvas_progress=1.0,
                       split_ratio=0.5, cursor=""):
    """Render a split scene: left = canvas/theory, right = IDE code."""
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    draw = ImageDraw.Draw(img)

    split_x = int(WIDTH * split_ratio)

    # Left side: canvas/theory
    c = Canvas(split_x, HEIGHT, BG)
    if canvas_layers:
        c.layers = canvas_layers
    left_img = c.render(progress=canvas_progress)
    img.paste(left_img, (0, 0))

    # Divider line
    draw.line([(split_x, 0), (split_x, HEIGHT)], fill=MUTED, width=2)

    # Right side: mini IDE
    right_w = WIDTH - split_x
    _draw_mini_ide(draw, split_x, 0, right_w, HEIGHT, title, files, active_file, terminal_lines, cursor)

    return img


def _draw_mini_ide(draw, ox, oy, w, h, title, files, active_file, terminal_lines, cursor=""):
    """Draw a condensed IDE view within a region."""
    panel = PANEL
    sidebar_col = SIDEBAR
    text_color = TEXT
    muted_col = MUTED
    accent_col = ACCENT
    green_col = GREEN
    term_bg = TERM_BG
    active_row = ACTIVE_ROW

    # Header
    draw.rectangle([(ox, oy), (ox + w, oy + 32)], fill=panel)
    draw.text((ox + 10, oy + 6), title[:40], fill=muted_col, font=load_font(14))

    # File tabs
    tab_y = oy + 32
    draw.rectangle([(ox, tab_y), (ox + w, tab_y + 24)], fill=panel)
    tx = ox + 8
    for name in files:
        color = accent_col if name == active_file else muted_col
        draw.text((tx, tab_y + 4), name, fill=color, font=load_font(12))
        tx += len(name) * 8 + 16

    # Code area
    code_top = tab_y + 24
    code = files.get(active_file, "") + cursor
    wrapped = wrap_code(code, width=max(20, w // 10)) or [""]
    max_lines = max(1, (h - 120) // 20)
    visible = wrapped[-max_lines:]
    start_no = max(1, len(wrapped) - len(visible) + 1)

    y = code_top + 8
    for i, line in enumerate(visible):
        draw.text((ox + 8, y), f"{start_no + i:02d}", fill=muted_col, font=load_mono_font(14))
        draw.text((ox + 40, y), line if line else " ", fill=text_color, font=load_mono_font(14))
        y += 20

    # Terminal
    term_top = oy + h - 100
    draw.rectangle([(ox, term_top), (ox + w, oy + h)], fill=term_bg)
    draw.rectangle([(ox, term_top), (ox + w, term_top + 20)], fill=panel)
    draw.text((ox + 8, term_top + 3), "TERMINAL", fill=muted_col, font=load_font(12))

    ty = term_top + 24
    for line in terminal_lines[-3:]:
        color = green_col if line.startswith("$") else text_color
        draw.text((ox + 8, ty), line, fill=color, font=load_mono_font(14))
        ty += 18


# ============================================================================
# TTS
# ============================================================================

async def generate_voice(text, voice, out_path):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


async def prefetch_all_voices(steps, voice, assets_dir="assets"):
    """Generate every step's TTS in parallel (same files/quality as sequential)."""
    os.makedirs(assets_dir, exist_ok=True)
    sem = asyncio.Semaphore(8)  # cap concurrent Edge TTS connections

    async def one(i, step):
        path = os.path.join(assets_dir, f"step_{i:03d}.mp3")
        say = (step.get("say") or "").strip() or " "
        async with sem:
            await generate_voice(say, voice, path)
        return path

    paths = await asyncio.gather(*[one(i, s) for i, s in enumerate(steps)])
    print(f"Prefetched {len(paths)} voice clips in parallel.")
    return list(paths)


def prefetch_all_diagrams(steps, durations=None, workers=None):
    """Warm Manim diagram caches concurrently (Manim only)."""
    from manim_engine import manim_available, render_manim_diagram, resolve_diagram

    if not manim_available():
        print("[diagram prefetch] Manim not installed — skip (pip install manim)")
        return

    jobs = []
    for i, step in enumerate(steps):
        if step.get("action") != "diagram":
            continue
        diagram = step.get("diagram") or {}
        if isinstance(diagram, list):
            diagram = {"nodes": diagram, "edges": []}
        if not isinstance(diagram, dict):
            continue
        if durations and i < len(durations) and durations[i]:
            est_dur = float(durations[i])
        else:
            say = (step.get("say") or "").strip() or " "
            est_dur = max(3.0, min(40.0, len(say) / 14.0))
        jobs.append((diagram, est_dur, i))

    if not jobs:
        return

    workers = workers or min(2, max(1, len(jobs)))

    def warm(item):
        diagram, est_dur, _i = item
        resolved = resolve_diagram(diagram)
        if not resolved:
            return "skip"
        title = resolved.get("title") or "Diagram"
        out = os.path.join("assets", "manim", f"prefetch_{_i}.mp4")
        if render_manim_diagram(resolved, est_dur, out, title=title, fps=FPS):
            return "manim"
        return "skip"

    ok = 0
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(warm, d) for d in jobs]
        for fut in as_completed(futs):
            try:
                if fut.result() != "skip":
                    ok += 1
            except Exception as exc:
                print(f"[diagram prefetch] {exc}")
    print(f"Prefetched {ok}/{len(jobs)} Manim diagrams (workers={workers}).")


# ============================================================================
# IDE Action Clip Factories (existing)
# ============================================================================

def make_type_clip(title, files, active_file, terminal_lines, add_code, audio_clip):
    duration = snap_duration(audio_clip.duration or 0.5)
    base = files[active_file]
    new_len = len(add_code)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        if new_len == 0:
            chars = 0
        elif progress < 0.85:
            chars = int((progress / 0.85) * new_len)
        else:
            chars = new_len

        partial = add_code[:chars]
        cursor = "_" if int(t * 2) % 2 == 0 and chars < new_len else ""
        snap = dict(files)
        snap[active_file] = base + partial
        return frame_from_state(title, snap, active_file, terminal_lines, cursor)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_hold_clip(title, files, active_file, terminal_lines, audio_clip):
    duration = snap_duration(audio_clip.duration or 0.5)
    frame = frame_from_state(title, files, active_file, terminal_lines)

    def make_frame(_t):
        return frame

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_run_clip(title, files, active_file, terminal_before, cmd, output, audio_clip):
    duration = snap_duration(audio_clip.duration or 0.5)
    cmd_text = f"$ {cmd}" if cmd else "$"
    out_lines = [ln for ln in (output or "").splitlines() if ln is not None]
    if output == "" and cmd:
        out_lines = []

    type_end = 0.40
    reveal_end = 0.80

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        lines = list(terminal_before)

        if progress < type_end:
            frac = progress / type_end
            chars = int(frac * len(cmd_text))
            partial = cmd_text[:chars]
            if int(t * 2) % 2 == 0 and chars < len(cmd_text):
                partial += "_"
            lines = lines + [partial]
        else:
            lines = lines + [cmd_text]
            if out_lines and progress < reveal_end:
                frac = (progress - type_end) / (reveal_end - type_end)
                n = max(1, int(frac * len(out_lines)))
                lines = lines + out_lines[:n]
            elif out_lines:
                lines = lines + out_lines

        return frame_from_state(title, files, active_file, lines)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


# ============================================================================
# Scene-based Clip Factories (new)
# ============================================================================

def make_theory_clip(bg_color, canvas_layers, audio_clip, title=None):
    """Create a clip for a theory/whiteboard scene with animated drawing."""
    duration = snap_duration(audio_clip.duration or 0.5)
    layers_json = json.dumps(canvas_layers, ensure_ascii=False)
    bg_json = json.dumps(list(bg_color))

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        # Finish drawing early so the completed canvas holds with the voice
        draw_p = min(1.0, progress / 0.82) if progress < 0.82 else 1.0
        return render_theory_cached(bg_json, layers_json, draw_p, title or "")

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_math_clip(bg_color, equation_text, highlight_terms, audio_clip, title=None):
    """Create a clip for a math equation scene."""
    duration = snap_duration(audio_clip.duration or 0.5)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        show_pointer = progress > 0.7
        return np.array(render_math_image(
            tuple(bg_color), equation_text, highlight_terms,
            show_pointer=show_pointer, title=title,
        ))

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_split_clip(title, files, active_file, terminal_lines,
                    canvas_layers, audio_clip, split_ratio=0.5, cursor=""):
    """Create a clip for a split theory+code scene."""
    duration = snap_duration(audio_clip.duration or 0.5)
    layers_json = json.dumps(canvas_layers, ensure_ascii=False)
    files_json = json.dumps(files, sort_keys=True, ensure_ascii=False)
    term_json = json.dumps(terminal_lines, ensure_ascii=False)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        draw_p = min(1.0, progress / 0.82) if progress < 0.82 else 1.0
        return np.array(render_split_image(
            title, dict(json.loads(files_json)), active_file,
            json.loads(term_json), json.loads(layers_json),
            canvas_progress=draw_p, split_ratio=split_ratio, cursor=cursor,
        ))

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_fade_clip(scene_clip, fade_duration=0.3):
    """Wrap a clip with a fade-in at the start."""
    duration = scene_clip.duration
    if fade_duration <= 0 or fade_duration >= duration:
        return scene_clip

    def make_frame(t):
        frame = scene_clip.get_frame(t)
        if t < fade_duration:
            alpha = t / fade_duration
            frame = (frame * alpha).astype(np.uint8)
        return frame

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


# ============================================================================
# Canvas layer builder from step data
# ============================================================================

def build_canvas_layers_from_step(step, prev_layers=None):
    """Convert a step's draw/annotate/highlight data into Canvas layers."""
    layers = list(prev_layers) if prev_layers else []
    action = step.get("action", "type")

    if action == "draw":
        draw_data = step.get("draw", {})
        for shape in draw_data.get("shapes", []):
            shape_type = shape.get("type", "path")
            color = _parse_color(shape.get("color", "#89b4fa"))
            w = shape.get("width", 3)

            if shape_type == "path":
                points = [tuple(p) for p in shape.get("points", [])]
                layers.append({
                    "type": "path",
                    "points": points,
                    "color": _parse_color(shape.get("color", "#89b4fa")),
                    "width": w,
                    "layer": "default",
                })
            elif shape_type == "rect":
                x, y = shape.get("x", 0), shape.get("y", 0)
                rw, rh = shape.get("w", 100), shape.get("h", 60)
                layers.append({
                    "type": "rect",
                    "xy": (x, y, x + rw, y + rh),
                    "fill": _parse_color(shape.get("fill", "#1e1e2e")),
                    "outline": color,
                    "width": w,
                    "layer": "default",
                })
            elif shape_type == "circle":
                cx, cy = shape.get("cx", 100), shape.get("cy", 100)
                r = shape.get("r", 40)
                layers.append({
                    "type": "ellipse",
                    "xy": (cx - r, cy - r, cx + r, cy + r),
                    "fill": _parse_color(shape.get("fill", "#1e1e2e")),
                    "outline": color,
                    "width": w,
                    "layer": "default",
                })
            elif shape_type == "arrow":
                start = tuple(shape.get("start", [0, 0]))
                end = tuple(shape.get("end", [100, 100]))
                layers.append({
                    "type": "arrow",
                    "start": start,
                    "end": end,
                    "color": color,
                    "width": w,
                    "head_size": shape.get("head_size", 12),
                    "layer": "default",
                })
            elif shape_type == "node":
                x, y = shape.get("x", 200), shape.get("y", 200)
                text = shape.get("text", "")
                layers.append({
                    "type": "node",
                    "pos": (x, y),
                    "text": text,
                    "shape": shape.get("shape", "rect"),
                    "fill": _parse_color(shape.get("fill", "#1e1e2e")),
                    "outline": color,
                    "text_color": TEXT,
                    "font_size": shape.get("font_size", 20),
                    "padding": shape.get("padding", 12),
                    "layer": "default",
                })

    elif action == "annotate":
        annotations = step.get("annotations", [])
        for ann in annotations:
            if ann.get("type") == "text":
                layers.append({
                    "type": "text",
                    "pos": (ann.get("x", 0), ann.get("y", 0)),
                    "text": ann.get("text", ""),
                    "color": _parse_color(ann.get("color", "#f5c211")),
                    "font_size": ann.get("font_size", 24),
                    "layer": "default",
                })
            elif ann.get("type") == "glow":
                layers.append({
                    "type": "glow",
                    "center": (ann.get("cx", 200), ann.get("cy", 200)),
                    "radius": ann.get("radius", 60),
                    "color": _parse_color(ann.get("color", "#89b4fa")),
                    "alpha": ann.get("alpha", 40),
                    "layer": "default",
                })

    elif action == "point":
        target = step.get("target", {})
        x, y = target.get("x", WIDTH // 2), target.get("y", HEIGHT // 2)
        style = step.get("cursor", "arrow")
        layers.append({
            "type": "pointer",
            "pos": (x, y),
            "style": style,
            "color": YELLOW,
            "layer": "default",
        })

    elif action == "highlight":
        hl = step.get("highlight", {})
        x, y = hl.get("x", 0), hl.get("y", 0)
        w, h = hl.get("w", 100), hl.get("h", 40)
        layers.append({
            "type": "glow",
            "center": (x + w // 2, y + h // 2),
            "radius": max(w, h) // 2,
            "color": _parse_color(hl.get("color", "#f5c211")),
            "alpha": hl.get("alpha", 50),
            "layer": "default",
        })

    elif action == "write_math":
        latex = step.get("latex", "")
        x = step.get("x", WIDTH // 2 - 300)
        y = step.get("y", HEIGHT // 2 - 40)
        layers.append({
            "type": "equation",
            "pos": (x, y),
            "latex": latex,
            "color": TEXT,
            "font_size": step.get("font_size", 36),
            "highlight_terms": step.get("highlight_terms", []),
            "highlight_color": YELLOW,
            "layer": "default",
        })

    return layers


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


# ============================================================================
# Main pipeline
# ============================================================================

def main():
    os.makedirs("assets", exist_ok=True)

    with open("script_sync.json", "r", encoding="utf-8") as f:
        data = normalize_script(json.load(f))

    title = data.get("title", "AI Tutorial")
    files = dict(data["files"])
    active_file = data["active_file"]
    terminal_lines = []
    voice = data.get("voice", DEFAULT_VOICE)
    steps = data.get("steps", [])

    # Scene definitions from the script (new format) or default single code scene
    scenes = data.get("scenes", {})
    if not scenes:
        scenes = {SCENE_CODE: {"type": SCENE_CODE}}

    # Current scene tracking
    current_scene = data.get("initial_scene", SCENE_CODE)
    canvas_layers = []  # Accumulated canvas layers for theory/math/split
    bg_color = BG

    if not steps:
        raise SystemExit("script_sync.json has no steps.")

    # Parallel warm-up: all TTS first (exact durations), then diagrams with those durations
    print(f"Prefetching {len(steps)} voices + diagrams concurrently...")
    asyncio.run(prefetch_all_voices(steps, voice))
    durations = []
    for i in range(len(steps)):
        p = f"assets/step_{i:03d}.mp3"
        try:
            durations.append(snap_duration(AudioFileClip(p).duration or 0.5))
        except Exception:
            durations.append(None)
    prefetch_all_diagrams(steps, durations=durations)

    video_clips = []

    for i, step in enumerate(steps):
        action = step.get("action", "type")
        scene = step.get("scene", current_scene)
        scene_def = scenes.get(scene, {"type": SCENE_CODE})
        scene_type = scene_def.get("type", SCENE_CODE)

        print(f"Processing step {i + 1}/{len(steps)} [{action}] scene={scene} type={scene_type}")

        # Check max duration before processing next step
        if video_clips:
            total_so_far = sum(c.duration or 0 for c in video_clips)
            if total_so_far >= MAX_DURATION:
                print(f"Reached max duration limit ({MAX_DURATION}s). Stopping at step {i}.")
                break

        audio_path = f"assets/step_{i:03d}.mp3"
        audio = AudioFileClip(audio_path)

        def _add(clip):
            """Attach this step's voice and lock duration so concat stays synced."""
            video_clips.append(sync_clip_to_audio(clip, audio))

        # ---- New view-mode actions (slide / diagram / math / whiteboard) ----
        if action in VIEW_ACTIONS:
            reveal = step.get("reveal", "progressive")
            view_title = None
            if isinstance(step.get("slide"), dict):
                view_title = step["slide"].get("title") or None

            if action == "slide":
                _add(make_slide_clip(step.get("slide") or {}, audio, reveal))
            elif action == "diagram":
                diagram = step.get("diagram") or {}
                dtitle = (
                    (diagram.get("title") if isinstance(diagram, dict) else None)
                    or view_title
                    or "Architecture"
                )
                _add(make_diagram_clip(diagram, audio, reveal, title=dtitle))
            elif action == "math":
                math_spec = step.get("math") or {}
                mtitle = (
                    (math_spec.get("caption") if isinstance(math_spec, dict) else None)
                    or view_title
                    or "Equation"
                )
                _add(make_math_view_clip(math_spec, audio, title=mtitle))
            else:  # whiteboard
                _add(make_whiteboard_clip(
                    step.get("whiteboard") or {}, audio,
                    title=view_title or "Derivation",
                ))
            continue

        # Handle scene switching (legacy multi-scene scripts)
        if action == "switch_scene" or scene != current_scene:
            current_scene = scene
            scene_def = scenes.get(scene, {"type": SCENE_CODE})
            scene_type = scene_def.get("type", SCENE_CODE)
            bg_color = _parse_color(scene_def.get("bg", "#11111a"))

        # ---- Scene-based rendering ----

        if scene_type == SCENE_THEORY:
            canvas_layers = build_canvas_layers_from_step(step, canvas_layers)
            clip = make_theory_clip(bg_color, canvas_layers, audio, title)
            if step.get("fade_in"):
                clip = make_fade_clip(clip, step.get("fade_duration", 0.3))
            _add(clip)

        elif scene_type == SCENE_MATH:
            canvas_layers = build_canvas_layers_from_step(step, canvas_layers)
            latex = step.get("latex", "")
            highlight_terms = step.get("highlight_terms", [])
            clip = make_math_clip(bg_color, latex, highlight_terms, audio, title)
            if step.get("fade_in"):
                clip = make_fade_clip(clip, step.get("fade_duration", 0.3))
            _add(clip)

        elif scene_type == SCENE_SPLIT:
            canvas_layers = build_canvas_layers_from_step(step, canvas_layers)
            split_ratio = scene_def.get("split_ratio", 0.5)
            target = step.get("file") or active_file
            clip = make_split_clip(
                title, files, active_file, terminal_lines,
                canvas_layers, audio, split_ratio,
            )
            _add(clip)

            # Also handle code accumulation for split scenes
            if action in ("type", "create"):
                add_code = step.get("add", "")
                if target not in files:
                    files[target] = ""
                if action == "create":
                    active_file = target
                files[active_file] += add_code
            elif action == "open":
                if target not in files:
                    files[target] = ""
                active_file = target
            elif action == "run":
                cmd = step.get("cmd", "").strip()
                output = step.get("output", "")
                if cmd:
                    terminal_lines.append(f"$ {cmd}")
                for line in (output or "").splitlines():
                    terminal_lines.append(line)
                terminal_lines[:] = terminal_lines[-8:]

        else:  # SCENE_CODE — original IDE behaviour
            target = step.get("file") or active_file
            add_code = step.get("add", "")
            cmd = step.get("cmd", "").strip()
            output = step.get("output", "")

            if action == "open":
                if target not in files:
                    files[target] = ""
                active_file = target
                _add(make_hold_clip(title, files, active_file, terminal_lines, audio))

            elif action == "create":
                if target not in files:
                    files[target] = ""
                active_file = target
                if add_code:
                    _add(make_type_clip(title, files, active_file, terminal_lines, add_code, audio))
                    files[active_file] += add_code
                else:
                    _add(make_hold_clip(title, files, active_file, terminal_lines, audio))

            elif action == "run":
                _add(make_run_clip(title, files, active_file, terminal_lines, cmd, output, audio))
                if cmd:
                    terminal_lines.append(f"$ {cmd}")
                for line in (output or "").splitlines():
                    terminal_lines.append(line)
                terminal_lines[:] = terminal_lines[-8:]

            else:  # type (default)
                if target not in files:
                    files[target] = ""
                active_file = target
                _add(make_type_clip(title, files, active_file, terminal_lines, add_code, audio))
                files[active_file] += add_code

    if not video_clips:
        raise SystemExit("No video clips were generated.")

    # Audio is already attached per-clip — do NOT concat audio separately
    # (that was the main source of canvas/voice drift).
    total_v = sum(c.duration or 0 for c in video_clips)
    print(f"Concatenating {len(video_clips)} synced clips ({total_v:.2f}s)...")
    final_video = concatenate_videoclips(video_clips, method="compose")
    final_video.write_videofile(
        "output_sync.mp4",
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile="temp-audio.m4a",
        remove_temp=True,
    )
    print("Done! output_sync.mp4 created.")


if __name__ == "__main__":
    main()
