import asyncio
import json
import mimetypes
import os
import re
import struct
import textwrap
from functools import lru_cache

import edge_tts
import numpy as np
from PIL import Image, ImageDraw
from moviepy import (
    VideoClip,
    AudioFileClip,
    concatenate_videoclips,
)
from pygments.lexers import get_lexer_by_name, guess_lexer_for_filename
from pygments.token import Token
from pygments.util import ClassNotFound

import code_runner
import script_model as sm
from canvas import (
    WIDTH, HEIGHT, load_font, load_mono_font,
    BG, PANEL, SIDEBAR, TEXT, MUTED, ACCENT, GREEN, YELLOW, ORANGE, TERM_BG, ACTIVE_ROW,
    parts_rebuild_formula,
)


FPS = 15
DEFAULT_VOICE = "en-US-AndrewNeural"
# Edge TTS rate relative to the voice default. Negative = slower narration
# (tutorial pace). e.g. "-20%" is clearly slower; "-10%" is mild.
TTS_RATE = "-10%"
MAX_DURATION = 1800  # 30 minutes in seconds
# IDE monospace sizes (large → small as more lines fill the file).
CODE_FONT_LARGE = 30
CODE_FONT_MID = 26
CODE_FONT_SMALL = 22
TERM_FONT_SIZE = 24
UI_FONT_TITLE = 26
UI_FONT_SMALL = 20
UI_FONT_TINY = 16

# Real execution of `run` steps (see code_runner.py). On by default: fabricated
# terminal output was the #1 reported quality bug. The static AST gate in
# code_runner refuses anything unsafe and falls back to the scripted `output`.
# Set SYNC_VIDEO_EXECUTE=0 to disable, or pass --no-execute on the CLI.
EXECUTE_RUN_STEPS = os.environ.get("SYNC_VIDEO_EXECUTE", "1") != "0"
_EXECUTE_BANNER_SHOWN = False


def _show_execute_banner():
    global _EXECUTE_BANNER_SHOWN
    if _EXECUTE_BANNER_SHOWN or not EXECUTE_RUN_STEPS:
        return
    _EXECUTE_BANNER_SHOWN = True
    print(
        "[run] executing typed Python for real to ground terminal output "
        "(code_runner.py: no shell, command allowlist, AST safety gate, "
        "scrubbed env, 10s timeout). Set SYNC_VIDEO_EXECUTE=0 to use scripted "
        "output instead."
    )

# IDE layout constants. Sized to spend the 1080p canvas's extra height on
# CODE LINES, not proportionally-scaled chrome — chrome (header/tabs/
# breadcrumb) stays close to its old absolute pixel size while the editor's
# share of the frame grows from ~15 visible rows to ~24-35 (font-tier
# dependent; see _code_font_size), plus more when the terminal collapses.
SIDEBAR_W = 300      # room for tree indentation + longer nested paths
HEADER_H = 52
TAB_H = 40           # multi-tab strip
BREADCRUMB_H = 30
TERMINAL_HEADER_H = 30   # collapsed-terminal height (no output yet)
TERMINAL_H = 260         # expanded-terminal height (once there's output)
MINIMAP_W = 18
EDITOR_TOP = HEADER_H + TAB_H + BREADCRUMB_H
EDITOR_BOTTOM = HEIGHT - TERMINAL_H  # expanded case; collapsed case computed per-frame

# View-mode actions — all render through Manim (manim_engine for diagram,
# manim_views for the rest) so every explanation shot shares one visual
# language. "slide" restores the action deleted in commit 1971102.
VIEW_ACTIONS = {"diagram", "math", "whiteboard", "listing", "slide"}


def wrap_code_rows(code, width=72):
    """Like wrap_code, but each display row remembers its TRUE 1-based source
    line number and whether it's a wrapped continuation.

    The old wrap_code flattened everything, so the gutter showed display-row
    numbers, not source lines — and a `focus` range (source line numbers)
    had no way to map onto the visible rows. Returns a list of
    (source_lineno, text, is_continuation) tuples.
    """
    code = code.expandtabs(4)
    rows = []
    for lineno, raw_line in enumerate(code.splitlines() or [""], start=1):
        if raw_line.strip() == "":
            rows.append((lineno, "", False))
            continue
        wrapped = textwrap.wrap(
            raw_line, width=width, subsequent_indent="  ", drop_whitespace=False,
        ) or [""]
        for j, frag in enumerate(wrapped):
            rows.append((lineno, frag, j > 0))
    return rows


# Token colors — warm charcoal IDE (matches canvas.py theme).
# Keywords peach, numbers mauve, operators gold, identifiers cream.
PURPLE = (184, 144, 160)

_TOKEN_COLORS = {
    Token.Keyword: ORANGE,
    Token.Keyword.Constant: ORANGE,
    Token.Keyword.Namespace: ORANGE,
    Token.Name.Function: TEXT,
    Token.Name.Class: YELLOW,
    Token.Name.Builtin: GREEN,
    Token.Name.Builtin.Pseudo: ORANGE,
    Token.Name.Decorator: YELLOW,
    Token.Name.Exception: ORANGE,
    Token.Literal.String: GREEN,
    Token.Literal.Number: PURPLE,
    Token.Comment: MUTED,
    Token.Operator: YELLOW,
    Token.Punctuation: TEXT,
}


def _color_for_token(tok_type):
    while tok_type is not None:
        if tok_type in _TOKEN_COLORS:
            return _TOKEN_COLORS[tok_type]
        tok_type = tok_type.parent
    return TEXT


@lru_cache(maxsize=64)
def _get_lexer(filename, lang):
    if lang:
        try:
            return get_lexer_by_name(lang)
        except ClassNotFound:
            pass
    try:
        return guess_lexer_for_filename(filename or "file.py", "")
    except ClassNotFound:
        return get_lexer_by_name("python")


@lru_cache(maxsize=256)
def highlight_source(code, filename="file.py", lang=""):
    """Tokenize `code` and return {source_lineno: [(text, rgb), ...]}.

    Only the first (unwrapped) display row of a source line uses this — a
    wrapped continuation fragment renders in the plain text color, which
    keeps the wrap-boundary case simple without splitting color spans.
    """
    lexer = _get_lexer(filename, lang)
    lines: dict[int, list] = {}
    lineno = 1
    current: list = []
    try:
        tokens = list(lexer.get_tokens(code))
    except Exception:
        return {}
    for tok_type, value in tokens:
        parts = value.split("\n")
        for i, part in enumerate(parts):
            if part:
                current.append((part, _color_for_token(tok_type)))
            if i < len(parts) - 1:
                lines[lineno] = current
                lineno += 1
                current = []
    if current:
        lines[lineno] = current
    return lines


# ---------------------------------------------------------------------------
# Adaptive font tiering + dynamic wrap width — a framework file opened (not
# typed) can be hundreds of lines with long real-world import/type-hint
# lines; the old fixed 20px font / 72-char wrap was sized for hand-typed
# snippets only. Both are pure functions of state already in the cache key
# (file line count, geometry constants), so frame_from_state's JSON cache key
# needs no new fields.
# ---------------------------------------------------------------------------

def _code_font_size(line_count):
    if line_count <= 40:
        return CODE_FONT_LARGE
    if line_count <= 90:
        return CODE_FONT_MID
    return CODE_FONT_SMALL


def _editor_text_x0(code_font):
    gutter_w = code_font.getlength("0000") + 12
    return SIDEBAR_W + 16 + int(gutter_w) + 8


def _editor_wrap_chars(code_font):
    text_x0 = _editor_text_x0(code_font)
    text_x1 = WIDTH - MINIMAP_W - 16
    col = code_font.getlength("0") if hasattr(code_font, "getlength") else 11.0
    return max(20, int((text_x1 - text_x0) / col))


def _terminal_wrap_cols(term_font):
    avail = WIDTH - SIDEBAR_W - 32
    col = term_font.getlength("0") if hasattr(term_font, "getlength") else 11.0
    return max(20, int(avail / col))


# ---------------------------------------------------------------------------
# Folder tree sidebar — `files` is a plain dict, and dict insertion order is
# preserved, so it already encodes "the order these files were introduced in
# the tutorial." The tree keeps that order rather than alphabetizing, so a
# nested path renders as a real tree (folder rows + indentation) instead of
# a literal "app/models.py" string in a flat list.
# ---------------------------------------------------------------------------

_EXT_COLORS = {
    ".py": ACCENT,
    ".js": YELLOW, ".jsx": YELLOW, ".ts": YELLOW, ".tsx": YELLOW,
    ".json": ORANGE,
    ".md": MUTED,
    ".html": ORANGE,
    ".css": PURPLE,
    ".txt": MUTED,
    ".yml": ORANGE, ".yaml": ORANGE,
}


def _ext_color(path):
    _, ext = os.path.splitext(path)
    return _EXT_COLORS.get(ext.lower(), GREEN)


def _build_file_tree(files):
    """Flatten `files` into (depth, kind, label, path) rows: one 'dir' row
    the first time a directory is seen, one 'file' row per leaf."""
    rows = []
    seen_dirs = set()
    for path in files:
        parts = path.split("/")
        for depth, part in enumerate(parts[:-1]):
            dir_path = "/".join(parts[:depth + 1])
            if dir_path not in seen_dirs:
                seen_dirs.add(dir_path)
                rows.append((depth, "dir", part, dir_path))
        rows.append((len(parts) - 1, "file", parts[-1], path))
    return rows


def _draw_folder_glyph(draw, x, y, color):
    draw.rectangle([(x, y + 3), (x + 12, y + 11)], outline=color, width=1)
    draw.rectangle([(x, y), (x + 6, y + 4)], outline=color, width=1)


def _draw_file_dot(draw, x, y, color):
    draw.ellipse([(x, y + 4), (x + 6, y + 10)], fill=color)


def _centered_window(n_items, active_idx, max_visible):
    """Slice bounds covering up to `max_visible` items centered on
    `active_idx`, clamped to [0, n_items] — shared by the sidebar tree and
    the editor's line-window scrolling so the two don't reimplement the
    same centering math twice."""
    if n_items <= max_visible:
        return 0, n_items
    active_idx = max(0, min(active_idx, n_items - 1))
    first = max(0, min(active_idx - max_visible // 2, n_items - max_visible))
    return first, first + max_visible


# ---------------------------------------------------------------------------
# Scope chain (enclosing class/def) — a lightweight indentation scan, not a
# real parser (typed-so-far code may not even parse). Feeds both the
# breadcrumb bar and the fold markers so there's one implementation of
# "what scope is this line inside" instead of two.
# ---------------------------------------------------------------------------

_SCOPE_RE = re.compile(r"^(\s*)(class|def)\s+([A-Za-z_]\w*)")


@lru_cache(maxsize=256)
def _scope_chain(source, lineno):
    """Enclosing class/def headers above `lineno` (1-based), innermost last."""
    lines = source.splitlines()
    stack = []  # (indent, label)
    for i in range(min(lineno, len(lines))):
        m = _SCOPE_RE.match(lines[i])
        if not m:
            continue
        indent = len(m.group(1))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        stack.append((indent, f"{m.group(2)} {m.group(3)}"))
    return tuple(label for _, label in stack)


def coerce_view_fields(step):
    """Fix common LLM schema drift for diagram/math/whiteboard/slide/listing.

    Thin wrapper over script_model.coerce_view_fields — the single canonical
    implementation shared with validate_script.py and gen_script.py, so the
    renderer and the validator can never silently diverge on what counts as
    valid step data (they used to: this function and gen_script.py's copy had
    already drifted apart before this refactor).
    """
    sm.coerce_view_fields(step)
    if isinstance(step.get("math"), dict):
        m = step["math"]
        if m.get("parts") and m.get("formula") and not parts_rebuild_formula(m["parts"], m["formula"]):
            m["parts"] = []
    return step


HANDLED_ACTIONS = {"type", "open", "create", "run", "switch_scene"} | VIEW_ACTIONS


def normalize_script(data):
    """Accept legacy, new multi-file, view-mode, and multi-scene scripts."""
    steps = data.get("steps", [])
    view_only = bool(steps) and all(
        s.get("action") in VIEW_ACTIONS for s in steps
    )

    for i, step in enumerate(steps):
        action = step.get("action", "type")
        if action not in HANDLED_ACTIONS:
            raise ValueError(
                f"step {i}: unknown action {action!r} has no renderer and would "
                f"silently fall back to a blank 'type' clip. Known actions: "
                f"{sorted(HANDLED_ACTIONS)}. Fix or remove this step."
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
# IDE Renderer
# ============================================================================

def _line_count(text):
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _dim(color, t=0.45):
    """Blend a color toward BG — used to dim code outside the focus range."""
    return tuple(int(c + (bgc - c) * t) for c, bgc in zip(color, BG))


def _truncate_left(text, font, max_px, ellipsis="..."):
    """Truncate from the left (keep the tail) so a long breadcrumb reads as
    '...class Order > save' instead of losing the innermost, most relevant
    scope to a right-side cutoff."""
    if font.getlength(text) <= max_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi) // 2
        if font.getlength(ellipsis + text[len(text) - mid:]) <= max_px:
            hi = mid
        else:
            lo = mid + 1
    return ellipsis + text[len(text) - lo:] if lo > 0 else ellipsis


def _draw_tab_strip(draw, open_files, active_file, font, x0, y0, h, width_avail, panel, muted, accent, active_row):
    """Render every open file (`files` dict insertion order) as a tab pill,
    windowing around the active tab (by summed pixel width, not a fixed
    count — tab labels vary a lot in length) when they don't all fit."""
    if not open_files:
        return
    pad = 18
    widths = [int(font.getlength(f)) + pad * 2 for f in open_files]
    active_i = open_files.index(active_file) if active_file in open_files else 0

    first, last = 0, len(open_files)
    if sum(widths) > width_avail and len(open_files) > 1:
        first = last = active_i
        used = widths[active_i]
        last += 1
        grew = True
        while grew:
            grew = False
            if last < len(open_files) and used + widths[last] <= width_avail - 70:
                used += widths[last]
                last += 1
                grew = True
            if first > 0 and used + widths[first - 1] <= width_avail - 70:
                first -= 1
                used += widths[first]
                grew = True

    x = x0
    if first > 0:
        label = f"+{first}"
        draw.text((x + pad, y0 + h // 2 - 9), label, fill=muted, font=font)
        x += int(font.getlength(label)) + pad * 2

    for i in range(first, last):
        name = open_files[i]
        w = widths[i]
        is_active = i == active_i
        if is_active:
            draw.rectangle([(x, y0), (x + w, y0 + h)], fill=active_row)
            draw.rectangle([(x, y0), (x + w, y0 + 3)], fill=accent)
        draw.text((x + pad, y0 + h // 2 - 9), name, fill=(accent if is_active else muted), font=font)
        draw.line([(x + w, y0 + 6), (x + w, y0 + h - 6)], fill=panel, width=1)
        x += w

    if last < len(open_files):
        label = f"+{len(open_files) - last}"
        draw.text((x + pad, y0 + h // 2 - 9), label, fill=muted, font=font)


def _run_button_width(font):
    """Shared by the tab strip (to reserve space) and the button itself
    (to draw in that reserved space) so the two can never drift apart."""
    pad_x = 16
    tri_w = 11
    return pad_x * 2 + tri_w + 8 + int(font.getlength("Run"))


def _draw_run_button(draw, x1, y0, h, font, green, pressed):
    """Persistent VS-Code-style |> Run button, top-right of the tab strip.
    Always visible so there's something to "click"; `pressed` is the brief
    filled-in flash while a run step's click animation fires — see
    make_run_clip, which triggers execution from this instead of the
    terminal simulating the command being typed in by hand."""
    pad_x = 16
    tri_w, tri_h = 11, 14
    btn_w = _run_button_width(font)
    x0 = x1 - btn_w
    cy = y0 + h // 2
    fg = green
    if pressed:
        draw.rectangle([(x0 + 4, y0 + 6), (x1 - 4, y0 + h - 6)], fill=green)
        fg = (10, 10, 18)
    cx = x0 + pad_x
    draw.polygon([(cx, cy - tri_h // 2), (cx, cy + tri_h // 2), (cx + tri_w, cy)], fill=fg)
    draw.text((cx + tri_w + 8, cy - 9), "Run", fill=fg, font=font)


TERM_COLS = 93           # fallback default; render_ide_image computes the
                         # real width from the terminal panel's actual pixel
                         # span and font via _terminal_wrap_cols
TERM_ROWS_DEFAULT = 5


def wrap_terminal_lines(lines, width=TERM_COLS, max_rows=TERM_ROWS_DEFAULT):
    """Hard-wrap terminal lines (continuation indented) and truncate with an
    explicit marker instead of silently clipping off the right edge / top.

    Returns a list of (text, is_cmd) tuples, already limited to max_rows.
    """
    out = []
    for line in lines:
        is_cmd = line.startswith("$")
        wrapped = textwrap.wrap(
            line, width=width, subsequent_indent="  ",
            drop_whitespace=False, break_long_words=True, break_on_hyphens=False,
        ) or [""]
        out.extend((w, is_cmd) for w in wrapped)
    if len(out) > max_rows:
        keep_head = out[:1]
        keep_tail = out[-(max_rows - 2):]
        omitted = len(out) - len(keep_head) - len(keep_tail)
        marker = (f"… {omitted} more line(s) …", False)
        out = keep_head + [marker] + keep_tail
    return out


def render_ide_image(title, files, active_file, terminal_lines, cursor="", focus=None, run_pressed=False):
    """focus: optional (start_line, end_line) 1-based inclusive SOURCE line
    numbers. When given, the editor window centers on those lines and dims
    everything else instead of always showing the file's tail — this is what
    lets any IDE step (open/type/create/run) point at the code it's actually
    narrating instead of "showing all the code on the page".

    run_pressed: True for the brief flash while a run step's Run button
    click animation fires (see make_run_clip)."""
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

    title_font = load_font(UI_FONT_TITLE)
    small_font = load_font(UI_FONT_SMALL)
    tiny_font = load_font(UI_FONT_TINY)

    source = files.get(active_file, "")
    code_font_size = _code_font_size(_line_count(source))
    code_font = load_mono_font(code_font_size)
    line_h = int(code_font_size * 1.4)

    # A clip's terminal snapshot is frozen at clip-creation time (see
    # make_type_clip/make_hold_clip/make_run_clip), so "empty" is constant
    # for every frame of a given clip — collapsing here never resizes the
    # panel mid-clip, it's a per-clip decision like everything else here.
    terminal_collapsed = not terminal_lines
    term_h = TERMINAL_HEADER_H if terminal_collapsed else TERMINAL_H
    editor_bottom = HEIGHT - term_h

    # Header
    draw.rectangle([(0, 0), (WIDTH, HEADER_H)], fill=panel)
    draw.text((16, 14), "● ● ●", fill=accent, font=title_font)
    draw.text((110, 14), title, fill=muted, font=title_font)

    # Sidebar / file tree — nested `files` keys ("app/models.py") render as a
    # real indented tree with folder rows, not a flat list of literal paths.
    draw.rectangle([(0, HEADER_H), (SIDEBAR_W, HEIGHT)], fill=sidebar)
    draw.text((18, HEADER_H + 14), "EXPLORER", fill=muted, font=small_font)
    tree_rows = _build_file_tree(files)
    active_tree_idx = next(
        (i for i, r in enumerate(tree_rows) if r[1] == "file" and r[3] == active_file), 0,
    )
    tree_top = HEADER_H + 46
    tree_row_h = 28
    tree_budget = max(1, (HEIGHT - tree_top - 14) // tree_row_h)
    t_first, t_last = _centered_window(len(tree_rows), active_tree_idx, tree_budget)
    y = tree_top
    if t_first > 0:
        draw.text((18, y), f"... {t_first} more", fill=muted, font=tiny_font)
        y += tree_row_h
    for depth, kind, label, path in tree_rows[t_first:t_last]:
        x0 = 16 + depth * 16
        if kind == "dir":
            _draw_folder_glyph(draw, x0, y + 4, muted)
            draw.text((x0 + 18, y), label, fill=muted, font=small_font)
        else:
            is_active = path == active_file
            if is_active:
                draw.rectangle([(6, y - 4), (SIDEBAR_W - 6, y + tree_row_h - 6)], fill=active_row)
            _draw_file_dot(draw, x0, y + 4, _ext_color(path))
            draw.text((x0 + 16, y), label, fill=(accent if is_active else text_color), font=small_font)
        y += tree_row_h
    if t_last < len(tree_rows):
        draw.text((18, y), f"... {len(tree_rows) - t_last} more", fill=muted, font=tiny_font)

    # Tab strip — `files` is insertion-ordered, so its keys already ARE
    # "files in the order they were opened," no separate tracking needed.
    tab_y0 = HEADER_H
    draw.rectangle([(SIDEBAR_W, tab_y0), (WIDTH, tab_y0 + TAB_H)], fill=panel)
    run_btn_w = _run_button_width(small_font)
    _draw_tab_strip(
        draw, list(files.keys()), active_file, small_font,
        x0=SIDEBAR_W, y0=tab_y0, h=TAB_H, width_avail=WIDTH - SIDEBAR_W - run_btn_w,
        panel=panel, muted=muted, accent=accent, active_row=active_row,
    )
    _draw_run_button(draw, WIDTH, tab_y0, TAB_H, small_font, green, pressed=run_pressed)

    # Editor body
    rows = wrap_code_rows(source + cursor, width=_editor_wrap_chars(code_font)) or [(1, "", False)]
    max_lines = max(1, (editor_bottom - EDITOR_TOP - 16) // line_h)

    if focus:
        f_start, f_end = focus
        idxs = [i for i, (lineno, _t, _c) in enumerate(rows) if f_start <= lineno <= f_end]
        center = (idxs[0] + idxs[-1]) // 2 if idxs else len(rows) - 1
    else:
        center = len(rows) - 1  # tail-follow default (typing)

    first, last = _centered_window(len(rows), center, max_lines)
    has_above, has_below = first > 0, last < len(rows)
    reserved = (1 if has_above else 0) + (1 if has_below else 0)
    if reserved and max_lines > reserved:
        first, last = _centered_window(len(rows), center, max_lines - reserved)
        has_above, has_below = first > 0, last < len(rows)
    visible = rows[first:last]

    # Breadcrumb — anchored on the vertical middle of what's actually
    # visible, so it always describes the code on screen right now.
    crumb_y0 = tab_y0 + TAB_H
    draw.rectangle([(SIDEBAR_W, crumb_y0), (WIDTH, crumb_y0 + BREADCRUMB_H)], fill=bg)
    anchor_lineno = rows[min((first + last) // 2, len(rows) - 1)][0] if rows else 1
    chain = _scope_chain(source, anchor_lineno)
    crumb = " › ".join(([active_file] if active_file else []) + list(chain))
    crumb = _truncate_left(crumb, small_font, WIDTH - SIDEBAR_W - 32)
    draw.text((SIDEBAR_W + 16, crumb_y0 + 6), crumb, fill=muted, font=small_font)

    # Highlight the committed source only — the still-in-progress line (the
    # tail after the last completed newline) stays plain so it doesn't
    # flicker between token colors keystroke to keystroke. Earlier
    # committed lines — including ones already typed THIS step — keep their
    # syntax color instead of the whole file going flat gray while typing.
    if cursor:
        split_idx = source.rfind("\n") + 1
        spans_by_line = highlight_source(source[:split_idx], active_file)
    else:
        spans_by_line = highlight_source(source, active_file)
    col_advance = code_font.getlength("0") if hasattr(code_font, "getlength") else 11.0
    text_x0 = _editor_text_x0(code_font)

    y = EDITOR_TOP + 10
    if has_above:
        above_chain = _scope_chain(source, rows[first][0]) if visible else ()
        inside = f" (inside {above_chain[-1]})" if above_chain else ""
        draw.text((text_x0, y), f"... {first} line(s){inside} ...", fill=muted, font=code_font)
        y += line_h
    for lineno, text, is_cont in visible:
        in_focus = focus is None or (focus[0] <= lineno <= focus[1])
        gutter_color = accent if (focus and in_focus) else muted
        gutter_text = f"{lineno:>4}" if not is_cont else " ...."
        draw.text((SIDEBAR_W + 16, y), gutter_text, fill=gutter_color, font=code_font)

        # Only the row carrying the actual (non-continuation) text of a
        # highlighted line gets spans; wrapped continuations render flat.
        if not is_cont and lineno in spans_by_line:
            x = text_x0
            for frag, color in spans_by_line[lineno]:
                draw_color = color if in_focus else _dim(color)
                draw.text((x, y), frag, fill=draw_color, font=code_font)
                x += code_font.getlength(frag) if hasattr(code_font, "getlength") else len(frag) * col_advance
        else:
            color = text_color if in_focus else _dim(text_color)
            draw.text((text_x0, y), text if text else " ", fill=color, font=code_font)
        y += line_h
    if has_below:
        below_chain = _scope_chain(source, rows[last - 1][0]) if visible else ()
        inside = f" (inside {below_chain[-1]})" if below_chain else ""
        draw.text((text_x0, y), f"... {len(rows) - last} line(s){inside} ...", fill=muted, font=code_font)

    # Minimap — schematic viewport/focus indicator (no text) so a big file
    # still reads as "partway through a long document," not just a window
    # with no sense of scale.
    mm_x0 = WIDTH - MINIMAP_W
    draw.rectangle([(mm_x0, EDITOR_TOP), (WIDTH, editor_bottom)], fill=sidebar)
    total_rows = max(1, len(rows))
    mm_h = editor_bottom - EDITOR_TOP
    vp_y0 = EDITOR_TOP + int(first / total_rows * mm_h)
    vp_y1 = EDITOR_TOP + int(last / total_rows * mm_h)
    # active_row (not panel) — panel is nearly indistinguishable from sidebar
    # at this theme's dark-on-dark palette and the viewport rect would be
    # invisible against its own background.
    draw.rectangle([(mm_x0 + 2, vp_y0), (WIDTH - 2, max(vp_y0 + 3, vp_y1))], fill=active_row)
    if focus:
        f_y0 = EDITOR_TOP + int((focus[0] - 1) / total_rows * mm_h)
        f_y1 = EDITOR_TOP + int(focus[1] / total_rows * mm_h)
        draw.rectangle([(mm_x0 + 2, f_y0), (WIDTH - 2, max(f_y0 + 2, f_y1))], fill=accent)

    # Terminal
    draw.rectangle([(SIDEBAR_W, editor_bottom), (WIDTH, HEIGHT)], fill=term_bg)
    draw.rectangle([(SIDEBAR_W, editor_bottom), (WIDTH, editor_bottom + 28)], fill=panel)
    draw.text((SIDEBAR_W + 16, editor_bottom + 5), "TERMINAL", fill=muted, font=small_font)

    if not terminal_collapsed:
        term_font = load_mono_font(TERM_FONT_SIZE)
        term_y = editor_bottom + 36
        for text, is_cmd in wrap_terminal_lines(terminal_lines, width=_terminal_wrap_cols(term_font)):
            color = green if is_cmd else text_color
            draw.text((SIDEBAR_W + 16, term_y), text, fill=color, font=term_font)
            term_y += int(TERM_FONT_SIZE * 1.3)

    return img


def frame_from_state(title, files, active_file, terminal_lines, cursor="", focus=None, run_pressed=False):
    """Single JSON cache key covering every parameter — a partial key (the
    old version keyed on 5 positional args) silently returns the WRONG
    cached frame the moment a new parameter is added without extending it."""
    key = json.dumps(
        {"title": title, "files": files, "active_file": active_file,
         "terminal_lines": terminal_lines, "cursor": cursor, "focus": focus,
         "run_pressed": run_pressed},
        sort_keys=True, ensure_ascii=False,
    )
    return _render_ide_cached(key)


@lru_cache(maxsize=512)
def _render_ide_cached(state_key):
    state = json.loads(state_key)
    focus = state["focus"]
    return np.array(render_ide_image(
        state["title"], state["files"], state["active_file"],
        state["terminal_lines"], state["cursor"],
        focus=tuple(focus) if focus else None,
        run_pressed=state.get("run_pressed", False),
    ))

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


def _load_manim_clip_exact(out_mp4, dur):
    """Load a rendered Manim mp4 and trim/pad it to exactly `dur` seconds so
    concatenation stays frame-accurate regardless of Manim's own rounding."""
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
    return _load_manim_clip_exact(out_mp4, dur)


def make_manim_view_clip(kind, payload, audio_clip, title=""):
    """listing / whiteboard / math / slide — all rendered through Manim
    (manim_views.py) so they share the diagram views' visual language."""
    dur = snap_duration(audio_clip.duration or 0.5)
    from manim_views import render_manim_view, require_math_backend
    from manim_engine import manim_available

    if not manim_available():
        raise SystemExit("Manim is required for theory views. Run: pip install manim")
    if kind == "math":
        require_math_backend("math view")

    canonical_kind = "listing" if kind == "whiteboard" else kind
    key = json.dumps(
        {"kind": canonical_kind, "p": payload, "t": round(dur, 2), "title": title, "fps": FPS},
        sort_keys=True, ensure_ascii=False,
    )
    import hashlib
    key_hash = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    out_mp4 = os.path.join("assets", "manim", f"view_{canonical_kind}_{key_hash}.mp4")
    os.makedirs(os.path.dirname(out_mp4), exist_ok=True)
    ok = render_manim_view(kind, payload or {}, dur, out_mp4, title=title, fps=FPS)
    if not ok or not os.path.exists(out_mp4):
        raise SystemExit(f"Manim {kind} render failed (title={title!r}).")
    return _load_manim_clip_exact(out_mp4, dur)


# ============================================================================
# TTS
# ============================================================================

def generate_voice_deepgram(text, out_path, model="aura-2-arcas-en"):
    """Generate TTS using Deepgram API. Returns file path."""
    from deepgram import DeepgramClient

    api_key = os.environ.get("DEEPGRAM_API_KEY")
    if not api_key:
        raise RuntimeError("DEEPGRAM_API_KEY not set in environment")

    deepgram = DeepgramClient(api_key=api_key)
    with open(out_path, "wb") as f:
        for chunk in deepgram.speak.v1.audio.generate(text=text, model=model):
            f.write(chunk)
    return out_path


async def generate_voice(text, voice, out_path):
    """Gemini for Bangla, edge_tts for everything else."""
    if voice == "bangla":
        try:
            return generate_voice_gemini(text, out_path, voice="Charon")
        except Exception as e:
            print(f"Gemini TTS failed ({e}), falling back to edge_tts")
            communicate = edge_tts.Communicate(text, "bn-IN-BashkarNeural", rate=TTS_RATE)
            await communicate.save(out_path)
            return out_path
    communicate = edge_tts.Communicate(text, voice, rate=TTS_RATE)
    await communicate.save(out_path)
    return out_path


def generate_voice_gemini(text, out_path, voice="Charon"):
    """Generate TTS using Gemini API. Returns wav file path."""
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set in environment")

    client = genai.Client(api_key=api_key)
    model = "gemini-3.1-flash-tts-preview"

    contents = [
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=text)],
        ),
    ]
    config = types.GenerateContentConfig(
        temperature=1,
        response_modalities=["audio"],
        speech_config=types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice)
            )
        ),
    )

    all_audio = b''
    for chunk in client.models.generate_content_stream(model=model, contents=contents, config=config):
        if chunk.parts and chunk.parts[0].inline_data and chunk.parts[0].inline_data.data:
            all_audio += chunk.parts[0].inline_data.data

    if not all_audio:
        raise RuntimeError("Gemini TTS returned no audio data")

    sample_rate = 24000
    bits_per_sample = 16
    num_channels = 1
    data_size = len(all_audio)
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + data_size, b"WAVE", b"fmt ", 16, 1,
        num_channels, sample_rate, byte_rate, block_align, bits_per_sample,
        b"data", data_size,
    )

    with open(out_path, "wb") as f:
        f.write(header + all_audio)
    return out_path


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


DEFAULT_DIAGRAM_TITLE = "Architecture"


def prefetch_all_views(steps, durations=None):
    """Warm Manim caches for every view-mode step (diagram/math/whiteboard/
    listing/slide) using the EXACT audio durations main() already computed —
    the old code estimated `len(say)/14.0` here but the real render keys on
    the exact audio duration (rounded to 2 decimals), so the prefetched file
    almost never matched its own cache key and every view re-rendered anyway.

    Deliberately SERIAL, not a thread pool. Manim's `tempconfig` mutates
    process-global config; verified experimentally that rendering two
    different scenes concurrently in threads corrupts one of them (one job
    silently produced no output while the other succeeded). A previous
    version of this function used `ThreadPoolExecutor` with `workers` pinned
    to 1 by what looked like a typo (`min(1, ...)`) — it wasn't a typo, it was
    the only thing preventing that corruption. The real speed win here is the
    cache-key fix below: a rebuild with unchanged steps is a fast file copy
    for every view regardless of concurrency.
    """
    from manim_engine import manim_available, render_manim_diagram, resolve_diagram
    from manim_views import render_manim_view

    if not manim_available():
        print("[view prefetch] Manim not installed — skip (pip install manim)")
        return

    jobs = []  # (kind, payload_for_render, title, duration, step_index)
    for i, step in enumerate(steps):
        action = step.get("action")
        if action not in VIEW_ACTIONS:
            continue
        if durations and i < len(durations) and durations[i]:
            dur = float(durations[i])
        else:
            say = (step.get("say") or "").strip() or " "
            dur = max(3.0, min(40.0, len(say) / 14.0))

        if action == "diagram":
            diagram = step.get("diagram") or {}
            if isinstance(diagram, list):
                diagram = {"nodes": diagram, "edges": []}
            if not isinstance(diagram, dict):
                continue
            resolved = resolve_diagram(diagram)
            if not resolved:
                continue
            title = resolved.get("title") or DEFAULT_DIAGRAM_TITLE
            jobs.append(("diagram", resolved, title, dur, i))
        elif action == "math":
            math_spec = step.get("math") or {}
            title = (math_spec.get("caption") if isinstance(math_spec, dict) else None) or "Equation"
            jobs.append(("math", math_spec, title, dur, i))
        elif action == "whiteboard":
            jobs.append(("whiteboard", step.get("whiteboard") or {}, "Derivation", dur, i))
        elif action == "listing":
            jobs.append(("listing", step.get("listing") or {}, "Code", dur, i))
        else:  # slide
            slide = step.get("slide") or {}
            jobs.append(("slide", slide, slide.get("title") or "", dur, i))

    if not jobs:
        return

    ok = 0
    for kind, payload, title, dur, i in jobs:
        tmp_out = os.path.join("assets", "manim", f"_prefetch_tmp_{i}.mp4")
        try:
            if kind == "diagram":
                success = render_manim_diagram(payload, dur, tmp_out, title=title, fps=FPS)
            else:
                success = render_manim_view(kind, payload, dur, tmp_out, title=title, fps=FPS)
            if success:
                ok += 1
        except Exception as exc:
            print(f"[view prefetch] step {i} ({kind}): {exc}")
        finally:
            try:
                os.remove(tmp_out)
            except OSError:
                pass
    print(f"Prefetched {ok}/{len(jobs)} Manim views (serial — see prefetch_all_views docstring).")


# ============================================================================
# IDE Action Clip Factories (existing)
# ============================================================================

def make_type_clip(title, files, active_file, terminal_lines, add_code, audio_clip, focus=None):
    """Type `add_code` into the editor, locked to this step's voice length.

    Sync rules (fixes "voice talks about finished code while chars still
    crawl in"):
    - Clip duration = TTS of `say` (attached later by sync_clip_to_audio).
    - Typing uses a natural char-rate (~28 cps), not a fixed 85% of audio.
      Short snippets finish early → hold full code while the rest of the
      sentence lands. Long snippets still fill most of the clip.
    - Multi-line `add` reveals whole finished lines first, then the current
      line char-by-char, so line N is not half-visible while you name it.
    """
    duration = snap_duration(audio_clip.duration or 0.5)
    # Snapshot file + terminal state at clip creation — make_frame runs later
    # during concat, after later type/run steps mutate the live dicts/lists.
    files_snapshot = dict(files)
    base = files_snapshot[active_file]
    new_len = len(add_code)
    term_snapshot = list(terminal_lines)

    # Natural typing speed. Cap the typing window so a 20-char `add` with a
    # 12s voiceover doesn't crawl for 10s while the speaker already named
    # every token. Floor so tiny snippets aren't blink-instant.
    CHARS_PER_SEC = 28.0
    if new_len <= 0:
        type_window = 0.0
    else:
        natural = new_len / CHARS_PER_SEC
        type_window = max(0.40, min(duration * 0.88, natural * 1.15, duration - 0.12))

    # Precompute line boundaries for line-first reveal.
    line_ends = []  # exclusive end index of each complete line chunk
    acc = 0
    for part in (add_code.splitlines(keepends=True) or [add_code]):
        acc += len(part)
        line_ends.append(acc)
    if not line_ends and new_len:
        line_ends = [new_len]
    n_lines = max(1, len(line_ends))

    def chars_at(t: float) -> int:
        if new_len == 0 or type_window <= 0:
            return new_len
        if t >= type_window:
            return new_len
        p = max(0.0, min(1.0, t / type_window))
        if n_lines <= 1:
            return min(new_len, int(p * new_len + 1e-6))
        # Progressive full lines + partial current line
        exact = p * n_lines
        li = min(n_lines - 1, int(exact))
        frac = exact - li
        start = 0 if li == 0 else line_ends[li - 1]
        end = line_ends[li]
        return min(new_len, start + int(frac * (end - start) + 1e-6))

    def make_frame(t):
        chars = chars_at(t)
        partial = add_code[:chars]
        # Blink by swapping "_" for a same-width " " (monospace: equal
        # advance width), never by adding/removing a character. Toggling
        # presence would change source+cursor's length every blink, which
        # reflows wrap_code_rows (visible shake) and flips the `if cursor`
        # highlighting branch below (color flash) twice a second.
        if chars < new_len:
            cursor = "_" if int(t * 2) % 2 == 0 else " "
        else:
            cursor = ""
        snap = dict(files_snapshot)
        snap[active_file] = base + partial
        return frame_from_state(title, snap, active_file, term_snapshot, cursor, focus=focus)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_hold_clip(title, files, active_file, terminal_lines, audio_clip, focus=None):
    duration = snap_duration(audio_clip.duration or 0.5)
    # Render once now so later mutations to files/terminal cannot leak in.
    frame = frame_from_state(title, dict(files), active_file, list(terminal_lines), focus=focus)

    def make_frame(_t):
        return frame

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_run_clip(title, files, active_file, terminal_before, cmd, output, audio_clip, focus=None):
    duration = snap_duration(audio_clip.duration or 0.5)
    cmd_text = f"$ {cmd}" if cmd else "$"
    out_lines = [ln for ln in (output or "").splitlines() if ln is not None]
    if output == "" and cmd:
        out_lines = []
    # Snapshot file + terminal — without this, later type steps append to the
    # live files dict and the run clip shows future code dimmed in the editor.
    files_snapshot = dict(files)
    term_snapshot = list(terminal_before)

    # Execution is triggered by clicking the editor's Run button, not by
    # typing the command into the terminal by hand: the button flashes
    # "pressed" for a beat, then the command and its full output (a real
    # interpreter flushes it all at once) appear together immediately.
    click_start = 0.10
    click_end = 0.25

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        pressed = bool(click_start <= progress < click_end)
        if progress < click_end:
            lines = list(term_snapshot)
        else:
            lines = term_snapshot + [cmd_text] + out_lines

        return frame_from_state(
            title, files_snapshot, active_file, lines, focus=focus, run_pressed=pressed,
        )

    return VideoClip(make_frame, duration=duration).with_fps(FPS)

# ============================================================================
# Main pipeline
# ============================================================================

def main():
    # Paths: defaults for a single render; override via env for batch
    # (see generate_python_tutorial_videos.ps1).
    script_path = os.environ.get("SYNC_VIDEO_SCRIPT", "script_sync.json")
    out_path = os.environ.get("SYNC_VIDEO_OUT", "output_sync.mp4")
    assets_dir = os.environ.get("SYNC_VIDEO_ASSETS", "assets")

    os.makedirs(assets_dir, exist_ok=True)

    with open(script_path, "r", encoding="utf-8") as f:
        data = normalize_script(json.load(f))

    title = data.get("title", "AI Tutorial")
    files = dict(data["files"])
    active_file = data["active_file"]
    terminal_lines = []
    voice = data.get("voice", DEFAULT_VOICE)
    steps = data.get("steps", [])

    if not steps:
        raise SystemExit(f"{script_path} has no steps.")

    print(f"Script:  {script_path}")
    print(f"Output:  {out_path}")
    print(f"Assets:  {assets_dir}")

    # Per-step focus resolution (explicit `step["focus"]` > lines added since
    # the last `run` on that file > this step's own additions > None, i.e.
    # show the tail) — computed once via the SAME simulation validate_script.py
    # checks against, instead of hand-rolling a second `pending_focus_by_file`
    # tracker here that could silently drift from it. Applies to every IDE
    # action (open/type/create/run), not just `run`, so an `open` step with
    # an explicit focus can jump straight into a large pre-existing file.
    states = sm.simulate(data)

    # Parallel warm-up: all TTS first (exact durations), then diagrams with those durations
    print(f"Prefetching {len(steps)} voices + diagrams concurrently...")
    asyncio.run(prefetch_all_voices(steps, voice, assets_dir=assets_dir))
    durations = []
    for i in range(len(steps)):
        p = os.path.join(assets_dir, f"step_{i:03d}.mp3")
        try:
            durations.append(snap_duration(AudioFileClip(p).duration or 0.5))
        except Exception:
            durations.append(None)
    prefetch_all_views(steps, durations=durations)

    video_clips = []

    for i, step in enumerate(steps):
        action = step.get("action", "type")

        print(f"Processing step {i + 1}/{len(steps)} [{action}]")

        # Check max duration before processing next step
        if video_clips:
            total_so_far = sum(c.duration or 0 for c in video_clips)
            if total_so_far >= MAX_DURATION:
                print(f"Reached max duration limit ({MAX_DURATION}s). Stopping at step {i}.")
                break

        audio_path = os.path.join(assets_dir, f"step_{i:03d}.mp3")
        audio = AudioFileClip(audio_path)

        def _add(clip):
            """Attach this step's voice and lock duration so concat stays synced."""
            video_clips.append(sync_clip_to_audio(clip, audio))

        # ---- View-mode actions: diagram / math / whiteboard / listing / slide ----
        # All render through Manim now (manim_engine for diagram, manim_views
        # for the rest) so every explanation shot shares one visual language.
        if action in VIEW_ACTIONS:
            reveal = step.get("reveal", "progressive")

            if action == "diagram":
                diagram = step.get("diagram") or {}
                dtitle = (diagram.get("title") if isinstance(diagram, dict) else None) or DEFAULT_DIAGRAM_TITLE
                _add(make_diagram_clip(diagram, audio, reveal, title=dtitle))
            elif action == "math":
                math_spec = step.get("math") or {}
                mtitle = (math_spec.get("caption") if isinstance(math_spec, dict) else None) or "Equation"
                _add(make_manim_view_clip("math", math_spec, audio, title=mtitle))
            elif action == "whiteboard":
                _add(make_manim_view_clip("whiteboard", step.get("whiteboard") or {}, audio, title="Derivation"))
            elif action == "listing":
                listing = step.get("listing") or {}
                _add(make_manim_view_clip("listing", listing, audio, title="Code"))
            else:  # slide
                slide = step.get("slide") or {}
                stitle = slide.get("title") or ""
                _add(make_manim_view_clip("slide", slide, audio, title=stitle))
            continue

        # ---- IDE actions: open / create / run / type ----
        target = step.get("file") or active_file
        add_code = step.get("add", "")
        cmd = step.get("cmd", "").strip()
        output = step.get("output", "")

        focus = sm.resolve_focus(states[i]) if i < len(states) else None

        if action == "open":
            if target not in files:
                files[target] = ""
            active_file = target
            _add(make_hold_clip(title, files, active_file, terminal_lines, audio, focus=focus))

        elif action == "create":
            if target not in files:
                files[target] = ""
            active_file = target
            if add_code:
                _add(make_type_clip(title, files, active_file, terminal_lines, add_code, audio, focus=focus))
                files[active_file] += add_code
            else:
                _add(make_hold_clip(title, files, active_file, terminal_lines, audio, focus=focus))

        elif action == "run":
            real_output = output
            if EXECUTE_RUN_STEPS and cmd:
                _show_execute_banner()
                result = code_runner.execute(files, cmd, code_runner.RunnerConfig())
                if result.source in ("executed", "cached"):
                    real_output = result.stdout if result.exit_code == 0 else (result.stdout + result.stderr)
                    if result.exit_code != 0:
                        real_output = code_runner.condense_traceback(real_output)
                    if result.timed_out:
                        real_output = result.stderr
                elif result.source == "refused":
                    print(f"[run] step {i}: execution refused ({result.reason}); using scripted output")
            _add(make_run_clip(title, files, active_file, terminal_lines, cmd, real_output, audio, focus=focus))
            if cmd:
                terminal_lines.append(f"$ {cmd}")
            for line in (real_output or "").splitlines():
                terminal_lines.append(line)
            terminal_lines[:] = terminal_lines[-8:]

        else:  # type (default)
            if target not in files:
                files[target] = ""
            active_file = target
            _add(make_type_clip(title, files, active_file, terminal_lines, add_code, audio, focus=focus))
            files[active_file] += add_code

    if not video_clips:
        raise SystemExit("No video clips were generated.")

    # Audio is already attached per-clip — do NOT concat audio separately
    # (that was the main source of canvas/voice drift).
    total_v = sum(c.duration or 0 for c in video_clips)
    print(f"Concatenating {len(video_clips)} synced clips ({total_v:.2f}s)...")
    final_video = concatenate_videoclips(video_clips, method="compose")
    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    final_video.write_videofile(
        out_path,
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        temp_audiofile="temp-audio.m4a",
        remove_temp=True,
    )
    print(f"Done! {out_path} created.")


if __name__ == "__main__":
    main()
