import asyncio
import json
import math
import os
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
from canvas import (
    WIDTH, HEIGHT, load_font, load_mono_font,
    BG, PANEL, SIDEBAR, TEXT, MUTED, ACCENT, GREEN, YELLOW, ORANGE, TERM_BG, ACTIVE_ROW,
    parts_rebuild_formula,
)


FPS = 15
DEFAULT_VOICE = "en-US-AndrewNeural"
MAX_DURATION = 1800  # 30 minutes in seconds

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

# IDE layout constants
SIDEBAR_W = 220
HEADER_H = 48
TAB_H = 36
TERMINAL_H = 180
EDITOR_TOP = HEADER_H + TAB_H
EDITOR_BOTTOM = HEIGHT - TERMINAL_H

# View-mode actions — all render through Manim (manim_engine for diagram,
# manim_views for the rest) so every explanation shot shares one visual
# language. "slide" restores the action deleted in commit 1971102.
VIEW_ACTIONS = {"diagram", "math", "whiteboard", "listing", "slide"}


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


# Token colors mapped onto the existing theme palette (canvas.py) so
# highlighted code reads as one system with the rest of the UI.
PURPLE = (198, 160, 246)

_TOKEN_COLORS = {
    Token.Keyword: ACCENT,
    Token.Keyword.Constant: ORANGE,
    Token.Keyword.Namespace: ACCENT,
    Token.Name.Function: PURPLE,
    Token.Name.Class: PURPLE,
    Token.Name.Builtin: GREEN,
    Token.Name.Builtin.Pseudo: ORANGE,
    Token.Name.Decorator: PURPLE,
    Token.Name.Exception: ORANGE,
    Token.Literal.String: YELLOW,
    Token.Literal.Number: ORANGE,
    Token.Comment: MUTED,
    Token.Operator: TEXT,
    Token.Punctuation: MUTED,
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


def coerce_view_fields(step):
    """Fix common LLM schema drift for diagram/math/whiteboard/slide/listing.

    Thin wrapper over script_model.coerce_view_fields — the single canonical
    implementation shared with validate_script.py and gen_script.py, so the
    renderer and the validator can never silently diverge on what counts as
    valid step data (they used to: this function and gen_script.py's copy had
    already drifted apart before this refactor).
    """
    import script_model as _sm
    _sm.coerce_view_fields(step)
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
# IDE Renderer (existing, unchanged logic)
# ============================================================================

def _line_count(text):
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _dim(color, t=0.45):
    """Blend a color toward BG — used to dim code outside the focus range."""
    return tuple(int(c + (bgc - c) * t) for c, bgc in zip(color, BG))


TERM_COLS = 93           # Consolas@20 fit for the terminal panel width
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


def render_ide_image(title, files, active_file, terminal_lines, cursor="", focus=None):
    """focus: optional (start_line, end_line) 1-based inclusive SOURCE line
    numbers. When given, the editor window centers on those lines and dims
    everything else instead of always showing the file's tail — this is what
    keeps a `run` step pointed at the code it's actually narrating instead of
    "showing all the code on the page"."""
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
    source = files.get(active_file, "")
    rows = wrap_code_rows(source + cursor) or [(1, "", False)]
    max_lines = max(1, (EDITOR_BOTTOM - EDITOR_TOP - 20) // 28)

    if focus:
        f_start, f_end = focus
        idxs = [i for i, (lineno, _t, _c) in enumerate(rows) if f_start <= lineno <= f_end]
        if idxs:
            center = (idxs[0] + idxs[-1]) // 2
            first = max(0, min(center - max_lines // 2, len(rows) - max_lines))
        else:
            first = max(0, len(rows) - max_lines)
    else:
        first = max(0, len(rows) - max_lines)
    last = min(len(rows), first + max_lines)
    visible = rows[first:last]
    has_above = first > 0
    has_below = last < len(rows)

    # Highlight the committed source only — skip while mid-type (cursor
    # present) so a half-typed identifier doesn't flicker between token
    # colors frame to frame.
    spans_by_line = {} if cursor else highlight_source(source, active_file)
    col_advance = code_font.getlength("0") if hasattr(code_font, "getlength") else 11.0

    y = EDITOR_TOP + 12
    for lineno, text, is_cont in visible:
        in_focus = focus is None or (focus[0] <= lineno <= focus[1])
        gutter_color = accent if (focus and in_focus) else muted
        draw.text((SIDEBAR_W + 16, y), f"{lineno:02d}" if not is_cont else "..", fill=gutter_color, font=code_font)

        # Only the row carrying the actual (non-continuation) text of a
        # highlighted line gets spans; wrapped continuations render flat.
        if not is_cont and lineno in spans_by_line and not cursor:
            x = SIDEBAR_W + 60
            for frag, color in spans_by_line[lineno]:
                draw_color = color if in_focus else _dim(color)
                draw.text((x, y), frag, fill=draw_color, font=code_font)
                x += code_font.getlength(frag) if hasattr(code_font, "getlength") else len(frag) * col_advance
        else:
            color = text_color if in_focus else _dim(text_color)
            draw.text((SIDEBAR_W + 60, y), text if text else " ", fill=color, font=code_font)
        y += 28

    if has_above:
        draw.text((SIDEBAR_W + 16, EDITOR_TOP - 6), f"^ {first} more line(s) above", fill=muted, font=small_font)
    if has_below:
        draw.text((SIDEBAR_W + 16, y + 2), f"v {len(rows) - last} more line(s) below", fill=muted, font=small_font)

    # Terminal
    draw.rectangle([(SIDEBAR_W, EDITOR_BOTTOM), (WIDTH, HEIGHT)], fill=term_bg)
    draw.rectangle([(SIDEBAR_W, EDITOR_BOTTOM), (WIDTH, EDITOR_BOTTOM + 28)], fill=panel)
    draw.text((SIDEBAR_W + 16, EDITOR_BOTTOM + 5), "TERMINAL", fill=muted, font=small_font)

    term_y = EDITOR_BOTTOM + 36
    for text, is_cmd in wrap_terminal_lines(terminal_lines):
        color = green if is_cmd else text_color
        draw.text((SIDEBAR_W + 16, term_y), text, fill=color, font=code_font)
        term_y += 26

    return img


def frame_from_state(title, files, active_file, terminal_lines, cursor="", focus=None):
    """Single JSON cache key covering every parameter — a partial key (the
    old version keyed on 5 positional args) silently returns the WRONG
    cached frame the moment a new parameter is added without extending it."""
    key = json.dumps(
        {"title": title, "files": files, "active_file": active_file,
         "terminal_lines": terminal_lines, "cursor": cursor, "focus": focus},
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

def make_type_clip(title, files, active_file, terminal_lines, add_code, audio_clip):
    duration = snap_duration(audio_clip.duration or 0.5)
    # Snapshot file + terminal state at clip creation — make_frame runs later
    # during concat, after later type/run steps mutate the live dicts/lists.
    files_snapshot = dict(files)
    base = files_snapshot[active_file]
    new_len = len(add_code)
    term_snapshot = list(terminal_lines)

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
        snap = dict(files_snapshot)
        snap[active_file] = base + partial
        return frame_from_state(title, snap, active_file, term_snapshot, cursor)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_hold_clip(title, files, active_file, terminal_lines, audio_clip):
    duration = snap_duration(audio_clip.duration or 0.5)
    # Render once now so later mutations to files/terminal cannot leak in.
    frame = frame_from_state(title, dict(files), active_file, list(terminal_lines))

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

    type_end = 0.40
    # Leave the last 15% holding full output so a one-line print is readable.
    reveal_end = 0.85

    def make_frame(t):
        progress = max(0.0, min(1.0, t / duration))
        lines = list(term_snapshot)

        if progress < type_end:
            frac = progress / type_end
            chars = int(frac * len(cmd_text))
            partial = cmd_text[:chars]
            if int(t * 2) % 2 == 0 and chars < len(cmd_text):
                partial += "_"
            lines = lines + [partial]
        else:
            lines = lines + [cmd_text]
            if out_lines:
                if progress >= reveal_end:
                    n = len(out_lines)
                else:
                    reveal_frac = (progress - type_end) / (reveal_end - type_end)
                    # ceil so a single output line appears as soon as typing
                    # ends (int(frac*1) stayed 0 until the final frame).
                    n = min(len(out_lines), math.ceil(reveal_frac * len(out_lines)))
                lines = lines + out_lines[:n]

        return frame_from_state(title, files_snapshot, active_file, lines, focus=focus)

    return VideoClip(make_frame, duration=duration).with_fps(FPS)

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
    # Lines added to each file since its last `run` — the default focus
    # window for that run, so it points at what was just narrated instead of
    # whatever happens to be at the tail of the file. See resolve_focus().
    pending_focus_by_file = {}
    voice = data.get("voice", DEFAULT_VOICE)
    steps = data.get("steps", [])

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

        audio_path = f"assets/step_{i:03d}.mp3"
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
                before = _line_count(files[active_file])
                files[active_file] += add_code
                after = _line_count(files[active_file])
                prev = pending_focus_by_file.get(target)
                pending_focus_by_file[target] = (
                    (min(prev[0], before + 1), max(prev[1], after)) if prev else (before + 1, after)
                )
            else:
                _add(make_hold_clip(title, files, active_file, terminal_lines, audio))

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
            explicit_focus = step.get("focus")
            if isinstance(explicit_focus, (list, tuple)) and len(explicit_focus) == 2:
                focus = (int(explicit_focus[0]), int(explicit_focus[1]))
            else:
                focus = pending_focus_by_file.pop(target, None)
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
            _add(make_type_clip(title, files, active_file, terminal_lines, add_code, audio))
            before = _line_count(files[active_file])
            files[active_file] += add_code
            after = _line_count(files[active_file])
            if add_code:
                prev = pending_focus_by_file.get(target)
                pending_focus_by_file[target] = (
                    (min(prev[0], before + 1), max(prev[1], after)) if prev else (before + 1, after)
                )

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
