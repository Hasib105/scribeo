import asyncio
import json
import math
import os
import textwrap
from functools import lru_cache

import edge_tts
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from moviepy import (
    VideoClip,
    AudioFileClip,
    concatenate_videoclips,
    concatenate_audioclips,
)

from canvas import Canvas, WIDTH, HEIGHT, load_font, _lerp_color, BG, PANEL, SIDEBAR, TEXT, MUTED, ACCENT, GREEN, YELLOW, ORANGE, TERM_BG, ACTIVE_ROW


FPS = 15
DEFAULT_VOICE = "en-US-AndrewNeural"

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


def normalize_script(data):
    """Accept legacy, new multi-file, and multi-scene scripts."""
    if "files" not in data or not data["files"]:
        file_name = data.get("file") or data.get("active_file") or "main.py"
        data["files"] = {file_name: data.get("initial_code", "")}
        data["active_file"] = file_name
    if data.get("active_file") not in data["files"]:
        data["active_file"] = next(iter(data["files"]))
    for step in data.get("steps", []):
        step.setdefault("action", "type")
        step.setdefault("file", "")
        step.setdefault("add", "")
        step.setdefault("cmd", "")
        step.setdefault("output", "")
        if step["action"] in ("type", "create") and step["add"] and not step["add"].endswith("\n"):
            step["add"] += "\n"
        if step["action"] in ("type", "open", "create") and not step["file"]:
            step["file"] = data["active_file"]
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
    code_font = load_font(20)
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
        # Try matplotlib for proper math rendering
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from io import BytesIO

            fig, ax = plt.subplots(figsize=(12, 3), dpi=100)
            fig.patch.set_facecolor("#11111a")
            ax.set_facecolor("#11111a")
            ax.axis("off")

            hex_color = "#{:02x}{:02x}{:02x}".format(*TEXT)
            ax.text(0.5, 0.5, f"${equation_text}$", fontsize=36, color=hex_color,
                    ha="center", va="center", transform=ax.transAxes)

            buf = BytesIO()
            fig.savefig(buf, format="png", dpi=100, bbox_inches="tight",
                        facecolor=fig.get_facecolor(), edgecolor="none")
            plt.close(fig)
            buf.seek(0)

            eq_img = Image.open(buf).convert("RGBA")
            target_w = min(WIDTH - 120, eq_img.width)
            scale = target_w / eq_img.width
            eq_img = eq_img.resize((int(eq_img.width * scale), int(eq_img.height * scale)), Image.LANCZOS)
            ex = (WIDTH - eq_img.width) // 2
            ey = (HEIGHT - eq_img.height) // 2
            img.paste(eq_img, (ex, ey), eq_img)

        except ImportError:
            font = load_font(36)
            draw.text((WIDTH // 2 - 200, HEIGHT // 2 - 20), equation_text, fill=TEXT, font=font)

    # Draw pointer
    if show_pointer and pointer_pos:
        px, py = pointer_pos
        # Animated arrow pointer
        draw.polygon([(px, py), (px - 12, py - 22), (px + 12, py - 22)], fill=YELLOW)
        draw.rectangle([(px - 5, py - 22), (px + 5, py - 42)], fill=YELLOW)

    return img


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
        draw.text((ox + 8, y), f"{start_no + i:02d}", fill=muted_col, font=load_font(14))
        draw.text((ox + 40, y), line if line else " ", fill=text_color, font=load_font(14))
        y += 20

    # Terminal
    term_top = oy + h - 100
    draw.rectangle([(ox, term_top), (ox + w, oy + h)], fill=term_bg)
    draw.rectangle([(ox, term_top), (ox + w, term_top + 20)], fill=panel)
    draw.text((ox + 8, term_top + 3), "TERMINAL", fill=muted_col, font=load_font(12))

    ty = term_top + 24
    for line in terminal_lines[-3:]:
        color = green_col if line.startswith("$") else text_color
        draw.text((ox + 8, ty), line, fill=color, font=load_font(14))
        ty += 18


# ============================================================================
# TTS
# ============================================================================

async def generate_voice(text, voice, out_path):
    communicate = edge_tts.Communicate(text, voice)
    await communicate.save(out_path)


# ============================================================================
# IDE Action Clip Factories (existing)
# ============================================================================

def make_type_clip(title, files, active_file, terminal_lines, add_code, audio_clip):
    duration = audio_clip.duration or 0.5
    base = files[active_file]
    new_len = len(add_code)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        if new_len == 0:
            chars = 0
        elif progress < 0.92:
            chars = int((progress / 0.92) * new_len)
        else:
            chars = new_len

        partial = add_code[:chars]
        cursor = "_" if int(t * 2) % 2 == 0 and chars < new_len else ""
        snap = dict(files)
        snap[active_file] = base + partial
        return frame_from_state(title, snap, active_file, terminal_lines, cursor)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_hold_clip(title, files, active_file, terminal_lines, audio_clip):
    duration = audio_clip.duration or 0.5
    frame = frame_from_state(title, files, active_file, terminal_lines)

    def make_frame(_t):
        return frame

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_run_clip(title, files, active_file, terminal_before, cmd, output, audio_clip):
    duration = audio_clip.duration or 0.5
    cmd_text = f"$ {cmd}" if cmd else "$"
    out_lines = [ln for ln in (output or "").splitlines() if ln is not None]
    if output == "" and cmd:
        out_lines = []

    type_end = 0.45
    reveal_end = 0.85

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
    duration = audio_clip.duration or 0.5
    layers_json = json.dumps(canvas_layers, ensure_ascii=False)
    bg_json = json.dumps(list(bg_color))

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        return render_theory_cached(bg_json, layers_json, progress, title or "")

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_math_clip(bg_color, equation_text, highlight_terms, audio_clip, title=None):
    """Create a clip for a math equation scene."""
    duration = audio_clip.duration or 0.5

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        # Pointer appears in last 30% of duration
        show_pointer = progress > 0.7
        return np.array(render_math_image(
            tuple(bg_color), equation_text, highlight_terms,
            show_pointer=show_pointer, title=title,
        ))

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_split_clip(title, files, active_file, terminal_lines,
                    canvas_layers, audio_clip, split_ratio=0.5, cursor=""):
    """Create a clip for a split theory+code scene."""
    duration = audio_clip.duration or 0.5
    layers_json = json.dumps(canvas_layers, ensure_ascii=False)
    files_json = json.dumps(files, sort_keys=True, ensure_ascii=False)
    term_json = json.dumps(terminal_lines, ensure_ascii=False)

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        return np.array(render_split_image(
            title, dict(json.loads(files_json)), active_file,
            json.loads(term_json), json.loads(layers_json),
            canvas_progress=progress, split_ratio=split_ratio, cursor=cursor,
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

    video_clips = []
    audio_clips = []

    for i, step in enumerate(steps):
        action = step.get("action", "type")
        scene = step.get("scene", current_scene)
        scene_def = scenes.get(scene, {"type": SCENE_CODE})
        scene_type = scene_def.get("type", SCENE_CODE)

        print(f"Processing step {i + 1}/{len(steps)} [{action}] scene={scene} type={scene_type}")

        audio_path = f"assets/step_{i:03d}.mp3"
        say = step.get("say", "").strip() or " "

        asyncio.run(generate_voice(say, voice, audio_path))
        audio = AudioFileClip(audio_path)
        audio_clips.append(audio)

        # Handle scene switching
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
            video_clips.append(clip)

        elif scene_type == SCENE_MATH:
            canvas_layers = build_canvas_layers_from_step(step, canvas_layers)
            latex = step.get("latex", "")
            highlight_terms = step.get("highlight_terms", [])
            clip = make_math_clip(bg_color, latex, highlight_terms, audio, title)
            if step.get("fade_in"):
                clip = make_fade_clip(clip, step.get("fade_duration", 0.3))
            video_clips.append(clip)

        elif scene_type == SCENE_SPLIT:
            canvas_layers = build_canvas_layers_from_step(step, canvas_layers)
            split_ratio = scene_def.get("split_ratio", 0.5)
            target = step.get("file") or active_file
            clip = make_split_clip(
                title, files, active_file, terminal_lines,
                canvas_layers, audio, split_ratio,
            )
            video_clips.append(clip)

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
                video_clips.append(make_hold_clip(title, files, active_file, terminal_lines, audio))

            elif action == "create":
                if target not in files:
                    files[target] = ""
                active_file = target
                if add_code:
                    video_clips.append(
                        make_type_clip(title, files, active_file, terminal_lines, add_code, audio)
                    )
                    files[active_file] += add_code
                else:
                    video_clips.append(make_hold_clip(title, files, active_file, terminal_lines, audio))

            elif action == "run":
                video_clips.append(
                    make_run_clip(title, files, active_file, terminal_lines, cmd, output, audio)
                )
                if cmd:
                    terminal_lines.append(f"$ {cmd}")
                for line in (output or "").splitlines():
                    terminal_lines.append(line)
                terminal_lines[:] = terminal_lines[-8:]

            else:  # type (default)
                if target not in files:
                    files[target] = ""
                active_file = target
                video_clips.append(
                    make_type_clip(title, files, active_file, terminal_lines, add_code, audio)
                )
                files[active_file] += add_code

    if not video_clips:
        raise SystemExit("No video clips were generated.")

    final_video = concatenate_videoclips(video_clips, method="compose")
    final_video = final_video.with_audio(concatenate_audioclips(audio_clips))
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
