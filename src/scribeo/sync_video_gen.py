import asyncio
import bisect
import json
import math
import os
import re
import struct
import sys
import textwrap
import time
from functools import lru_cache

import edge_tts
import numpy as np
from moviepy import (
    AudioClip,
    AudioFileClip,
    VideoClip,
    concatenate_audioclips,
    concatenate_videoclips,
)
from PIL import Image, ImageDraw
from pygments.lexers import get_lexer_by_name, guess_lexer_for_filename
from pygments.token import Token
from pygments.util import ClassNotFound

from scribeo import browser_view, code_runner, languages, paths, speech, stacks, themes
from scribeo import script_model as sm
from scribeo.canvas import (
    ACCENT,
    ACTIVE_ROW,
    ACTIVE_THEME,
    BG,
    GREEN,
    HEIGHT,
    MUTED,
    PANEL,
    RED,
    SIDEBAR,
    TERM_BG,
    TEXT,
    WIDTH,
    load_font,
    load_mono_font,
    parts_rebuild_formula,
)
from scribeo.paths import MANIM_CACHE_DIR

# Parallelization settings
NUM_WORKERS = min(os.cpu_count() or 4, 8)  # Cap at 8 workers
USE_GPU = os.environ.get("SYNC_VIDEO_GPU", "1") != "0"  # Enable GPU by default


# Completed-cell sprite cache (see _cell_sprite). Escape hatch for A/B
# measurement and for bisecting if a frame ever looks wrong.
SPRITE_CACHE = os.environ.get("SYNC_VIDEO_SPRITE_CACHE", "1") != "0"

FPS = int(os.environ.get("SYNC_VIDEO_FPS", "15"))
DEFAULT_VOICE = "kokoro:am_puck"


@lru_cache(maxsize=1)
def _check_gpu_available():
    """Whether NVENC really works in the ffmpeg that writes the video.

    Asking `ffmpeg -encoders` on PATH is not enough: MoviePy writes with its
    own binary (imageio-ffmpeg's, usually built without NVENC), and an NVENC
    build still fails on a machine with no NVIDIA driver. So encode a few
    black frames with that same binary; any failure means libx264."""
    try:
        import subprocess

        from moviepy.config import FFMPEG_BINARY

        result = subprocess.run(
            [
                FFMPEG_BINARY,
                "-hide_banner",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=256x256:d=0.2",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        return result.returncode == 0
    except Exception:
        return False


def _get_ffmpeg_threads():
    """Get optimal thread count for ffmpeg encoding."""
    cpu_count = os.cpu_count() or 4
    return min(cpu_count, 16)


def _drop_temp_audio(path: str, *, tries: int = 12, delay: float = 0.5) -> None:
    """Delete the temp audio track the mux read from, tolerating a Windows
    handle ffmpeg has not let go of yet.

    MoviePy does this itself under `remove_temp=True`, but it removes the file
    the instant the writer returns, and on Windows ffmpeg can still hold it.
    The PermissionError then propagates out of `write_videofile` and kills the
    render *after* a complete encode — and because the child was still
    finalizing, the .mp4 is left without its moov atom, i.e. unplayable. Here a
    stubborn file is a leftover to mention, never a lost render.
    """
    for attempt in range(tries):
        try:
            os.remove(path)
            return
        except FileNotFoundError:
            return
        except PermissionError:
            if attempt == tries - 1:
                print(
                    f"[cleanup] {os.path.basename(path)} is still locked; leaving it behind.",
                    file=sys.stderr,
                )
                return
            time.sleep(delay)


def _get_ffmpeg_codec():
    """Get best available codec with visually lossless settings for razor-sharp code text."""
    if USE_GPU and _check_gpu_available():
        return "h264_nvenc", [
            "-preset",
            "p6",
            "-cq",
            "17",
            "-b:v",
            "25M",
            "-maxrate",
            "35M",
            "-bufsize",
            "50M",
            "-profile:v",
            "high",
            "-pix_fmt",
            "yuv420p",
        ]
    return "libx264", [
        "-preset",
        "medium",
        "-crf",
        "17",
        "-profile:v",
        "high",
        "-pix_fmt",
        "yuv420p",
    ]


# Edge TTS prosody — tune for a more natural, less robotic delivery.
# Negative rate = slower narration (tutorial pace). "-10%" is mild.
TTS_RATE = "-10%"
# Pitch shift: slight negative Hz gives a calmer, less flat tone.
# "+0Hz" is default; try "-5Hz" to "-10Hz" for warmth.
TTS_PITCH = "-5Hz"
# Volume boost/dip in dB: "+0%" is default. Keep subtle.
TTS_VOLUME = "+0%"
MAX_DURATION = 1800  # 30 minutes in seconds
# IDE monospace sizes (large → small as more lines fill the file).
# Sized for long-form 16:9 (1920×1080); vertical shorts use smaller wrap width.
CODE_FONT_LARGE = 34
CODE_FONT_MID = 30
CODE_FONT_SMALL = 26
TERM_FONT_SIZE = 28
UI_FONT_TITLE = 26
UI_FONT_SMALL = 20
UI_FONT_TINY = 16

# Real execution of `run` steps (see code_runner.py). On by default: fabricated
# terminal output was the #1 reported quality bug. The gates in code_runner
# refuse anything unsafe and fall back to the scripted `output`.
# Set SYNC_VIDEO_EXECUTE=0 to disable, or pass --no-execute on the CLI.
EXECUTE_RUN_STEPS = os.environ.get("SYNC_VIDEO_EXECUTE", "1") != "0"
# Typing speed for `type`/`create` steps: "normal" (24-38 chars/s) or "slow"
# (steady 18-24 chars/s, linear; the code stays 1-3 lines per step). Set per script with
# top-level `"pace": "slow"` — beginner tutorials use slow (user, 2026-11-05).
TYPE_PACE = "normal"
_EXECUTE_BANNER_SHOWN = False
_EXECUTE_NOTED = set()


def _show_execute_banner():
    global _EXECUTE_BANNER_SHOWN
    if _EXECUTE_BANNER_SHOWN or not EXECUTE_RUN_STEPS:
        return
    _EXECUTE_BANNER_SHOWN = True
    print(
        "[run] executing typed code for real to ground terminal output "
        "(code_runner.py: no shell, launcher allowlist, source safety gate, "
        "scrubbed env, wall-clock timeout). Languages: "
        f"{', '.join(languages.executable_names())}. "
        "Set SYNC_VIDEO_EXECUTE=0 to use scripted output instead."
    )


def _note_execute_fallback(result, cmd):
    """Say once, per distinct reason, why a `run` step kept its scripted output.

    Silence here is how fabricated output slipped through before: a refused or
    unavailable toolchain looks identical on screen to a real run.
    """
    if result.source not in ("refused", "unavailable"):
        return
    key = (result.source, result.reason)
    if key in _EXECUTE_NOTED:
        return
    _EXECUTE_NOTED.add(key)
    label = "refused" if result.source == "refused" else "not runnable here"
    print(f"[run] {label}: {cmd} — {result.reason}; using the script's written output.")


# IDE layout — classic VS Code style is the default. Scripts can opt into
# notebook cells via {"ide": "jupyter"}, which only applies to all-Python
# scripts; anything else is normalized back to vscode.
DEFAULT_IDE = "vscode"

# — see render_ide_image_vscode below. These geometry constants size the
# notebook page only; the vscode layout has its own VS_* constants.
# Full-width cell page: thin top bar, then In[]/Out[] stack.
SIDEBAR_W = 0
HEADER_H = 44
TOOLBAR_H = 0
# Notebook content margins / cell chrome
NB_PAD = 36
PROMPT_COL_W = 96  # "In [12]:" gutter next to the cell
CELL_PAD_X = 18
CELL_PAD_Y = 14
CELL_RADIUS = 10
CELL_BORDER = ACTIVE_THEME.ui["cell_border"]
CELL_FILL = ACTIVE_THEME.ui["cell_fill"]
CELL_SELECTED = ACTIVE_THEME.ui["cell_selected"]  # left accent bar (active input cell)
OUT_FILL = ACTIVE_THEME.ui["out_fill"]
OUT_BORDER = ACTIVE_THEME.ui["out_border"]
# Output cell height when present (notebook Out[] under the code cell)
OUTPUT_CELL_H = 240
MINIMAP_W = 0
# Legacy aliases used by older helpers / tests that still mention TAB_H etc.
TAB_H = 0
BREADCRUMB_H = 0
TERMINAL_HEADER_H = 0
TERMINAL_H = OUTPUT_CELL_H
EDITOR_TOP = HEADER_H
EDITOR_BOTTOM = HEIGHT - OUTPUT_CELL_H

# View-mode actions — all render through Manim (manim_engine for diagram,
# manim_views for the rest) so every explanation shot shares one visual
# language. "slide" restores the action deleted in commit 1971102.
VIEW_ACTIONS = {"diagram", "math", "whiteboard", "listing", "slide"}


#: Tab stop for displayed code. Both the row layout and the syntax highlighter
#: must expand tabs the same way — when they disagreed, a tab-indented language
#: (Go, by convention) drew the tail of every indented line twice, because the
#: span mapper found more characters in the row than the lexer had coloured.
CODE_TAB_WIDTH = 4


def _expand_code_tabs(code, cursor=""):
    """Expand tabs in `code` and `cursor` exactly as if they were one string.

    The cursor is the fragment being typed, so its tabs land at whatever column
    the code's last line ended on — expanding the two independently would put
    them on the wrong tab stop.
    """
    code_x = (code or "").expandtabs(CODE_TAB_WIDTH)
    if not cursor:
        return code_x, ""
    last = code_x.rsplit("\n", 1)[-1]
    return code_x, (last + cursor).expandtabs(CODE_TAB_WIDTH)[len(last) :]


def wrap_code_rows(code, width=72):
    """Like wrap_code, but each display row remembers its TRUE 1-based source
    line number and whether it's a wrapped continuation.

    The old wrap_code flattened everything, so the gutter showed display-row
    numbers, not source lines — and a `focus` range (source line numbers)
    had no way to map onto the visible rows. Returns a list of
    (source_lineno, text, is_continuation) tuples.

    Soft-wrap prefers breaks after commas / openers (display-only safety net
    when a source line still overflows — prefer format_pythonic_code first).
    """
    code = code.expandtabs(CODE_TAB_WIDTH)
    rows = []
    for lineno, raw_line in enumerate(code.splitlines() or [""], start=1):
        if raw_line.strip() == "":
            rows.append((lineno, "", False))
            continue
        hang = " " * (len(raw_line) - len(raw_line.lstrip(" \t")) + 4)
        wrapped = _soft_wrap_code_line(raw_line, width, hang) or [""]
        for j, frag in enumerate(wrapped):
            rows.append((lineno, frag, j > 0))
    return rows


def _soft_wrap_code_line(line: str, width: int, subsequent_indent: str) -> list[str]:
    """Soft-wrap one display line, preferring Pythonic break points."""
    if len(line) <= width:
        return [line]
    # Prefer breaks after commas, then spaces (not after '(' — that yields
    # orphaned `foo(` rows that look worse than a mid-argument wrap).
    preferred = (", ", ",", " ")
    rows = []
    rest = line
    first = True
    while rest:
        limit = width if first else max(8, width - len(subsequent_indent))
        if len(rest) <= limit:
            rows.append(rest if first else subsequent_indent + rest)
            break
        window = rest[: limit + 1]
        break_at = -1
        for sep in preferred:
            # Search from the right so we fill the line
            idx = window.rfind(sep)
            if idx > 0:
                break_at = idx + len(sep)
                break
        if break_at <= 0:
            break_at = limit
        chunk = rest[:break_at]
        rows.append(chunk if first else subsequent_indent + chunk)
        rest = rest[break_at:]
        first = False
    return rows


def _bracket_pairs(line: str):
    """Return (open_idx, close_idx, kind) for each matched (), [], {} outside strings."""
    import tokenize
    from io import BytesIO

    stack = []
    pairs = []
    try:
        tokens = tokenize.tokenize(BytesIO((line + "\n").encode("utf-8")).readline)
        for tok in tokens:
            if tok.type != tokenize.OP:
                continue
            if tok.string in "([{":
                stack.append((tok.start[1], tok.string))
            elif tok.string in ")]}":
                if not stack:
                    continue
                open_col, open_ch = stack.pop()
                want = {"(": ")", "[": "]", "{": "}"}[open_ch]
                if tok.string == want:
                    pairs.append((open_col, tok.start[1], open_ch))
    except tokenize.TokenError:
        pass
    return pairs


def _split_top_level_args(inner: str) -> list[str]:
    """Split call/collection insides on commas that are not inside nested brackets/strings."""
    import tokenize
    from io import BytesIO

    parts = []
    depth = 0
    start = 0
    try:
        tokens = list(tokenize.tokenize(BytesIO((inner + "\n").encode("utf-8")).readline))
    except tokenize.TokenError:
        return [inner] if inner.strip() else []

    for tok in tokens:
        if tok.type == tokenize.OP:
            if tok.string in "([{":
                depth += 1
            elif tok.string in ")]}":
                depth = max(0, depth - 1)
            elif tok.string == "," and depth == 0:
                parts.append(inner[start : tok.start[1]].strip())
                start = tok.end[1]
    tail = inner[start:].strip()
    if tail:
        parts.append(tail)
    return [p for p in parts if p]


def _break_long_line_pythonic(line: str, max_width: int) -> str:
    """Explode overflowing (), [], or {} groups into PEP-8 hanging-indent form."""
    if len(line) <= max_width:
        return line

    base_indent = len(line) - len(line.lstrip(" \t"))
    hang = " " * (base_indent + 4)
    closer_indent = " " * base_indent

    pairs = _bracket_pairs(line)
    if not pairs:
        return line

    # Outer groups first. Only explode a group that itself overflows the width
    # (closing bracket past max_width), so short `foo(a, b)` mid-expression is
    # left alone while a later overflowing call is expanded.
    for open_col, close_col, _kind in reversed(pairs):
        if close_col <= open_col or close_col < max_width:
            continue
        inner = line[open_col + 1 : close_col]
        args = _split_top_level_args(inner)
        if len(args) < 2:
            continue
        rebuilt = (
            line[: open_col + 1]
            + "\n"
            + ",\n".join(hang + a for a in args)
            + ",\n"
            + closer_indent
            + line[close_col:]
        )
        return "\n".join(
            _break_long_line_pythonic(ln, max_width) if len(ln) > max_width else ln
            for ln in rebuilt.splitlines()
        )

    # Whole line still long but no single group crosses max_width (e.g. several
    # medium calls). Explode the rightmost multi-arg group as a last resort.
    for open_col, close_col, _kind in reversed(pairs):
        inner = line[open_col + 1 : close_col]
        args = _split_top_level_args(inner)
        if len(args) < 2:
            continue
        rebuilt = (
            line[: open_col + 1]
            + "\n"
            + ",\n".join(hang + a for a in args)
            + ",\n"
            + closer_indent
            + line[close_col:]
        )
        if rebuilt == line:
            return line
        return "\n".join(
            _break_long_line_pythonic(ln, max_width) if len(ln) > max_width else ln
            for ln in rebuilt.splitlines()
        )
    return line


def _wrap_comments_in_code(code: str, max_width: int) -> str:
    out = []
    for line in code.splitlines():
        stripped = line.lstrip(" \t")
        if stripped.startswith("#") and len(line) > max_width:
            indent = line[: len(line) - len(stripped)]
            prefix = "# " if stripped.startswith("# ") else "#"
            text_part = stripped[len(prefix) :]
            wrapped = textwrap.wrap(text_part, width=max_width - len(indent))
            if not wrapped:
                out.append(line)
            else:
                out.append(f'{indent}"""')
                for w in wrapped:
                    out.append(f"{indent}{w}")
                out.append(f'{indent}"""')
        else:
            out.append(line)
    return "\n".join(out)


def format_pythonic_code(code: str, max_width: int = 42) -> str:
    """Break long Python lines in a PEP 8 way (black if available, else local expander).

    Used so the IDE shows real source newlines — not mid-line soft wrap — when a
    line exceeds max_width (e.g. ~42 for 9:16, ~72 for 16:9).
    """
    if not code or not code.strip():
        return code

    lines = code.splitlines()
    if not any(len(ln) > max_width for ln in lines):
        return code

    code_clean = code.rstrip("\n")
    keep_nl = code.endswith("\n")

    # 1. Prefer black when installed
    try:
        import black

        try:
            mode = black.Mode(line_length=max_width)
            formatted = black.format_str(code_clean, mode=mode).rstrip("\n")
            return _wrap_comments_in_code(formatted, max_width) + ("\n" if keep_nl else "")
        except Exception:
            pass

        try:
            wrapped = "def _tmp():\n" + "\n".join("    " + ln for ln in code_clean.splitlines())
            res = black.format_str(wrapped, mode=black.Mode(line_length=max_width))
            unindented = []
            for ln in res.splitlines()[1:]:
                if ln.startswith("    "):
                    unindented.append(ln[4:])
                elif ln == "":
                    unindented.append("")
                else:
                    unindented.append(ln)
            formatted = "\n".join(unindented).rstrip("\n")
            return _wrap_comments_in_code(formatted, max_width) + ("\n" if keep_nl else "")
        except Exception:
            pass
    except ImportError:
        pass

    # 2. Local fallback — explode calls/collections (no black required)
    out = []
    for ln in code_clean.splitlines():
        out.append(_break_long_line_pythonic(ln, max_width))
    formatted = "\n".join(out).rstrip("\n")
    return _wrap_comments_in_code(formatted, max_width) + ("\n" if keep_nl else "")


# Token colors come from the active theme's "syntax" block (themes/*.json).
# The default theme: keywords peach, numbers mauve, operators gold, identifiers cream.
_SYN = ACTIVE_THEME.syntax
_TOKEN_COLORS = {
    Token.Keyword: _SYN["keyword"],
    Token.Keyword.Constant: _SYN["constant"],
    Token.Keyword.Namespace: _SYN["keyword"],
    Token.Name.Function: _SYN["function"],
    Token.Name.Class: _SYN["class"],
    Token.Name.Builtin: _SYN["builtin"],
    Token.Name.Builtin.Pseudo: _SYN["self"],
    Token.Name.Decorator: _SYN["decorator"],
    Token.Name.Exception: _SYN["exception"],
    Token.Literal.String: _SYN["string"],
    Token.Literal.Number: _SYN["number"],
    Token.Comment: _SYN["comment"],
    Token.Operator: _SYN["operator"],
    Token.Punctuation: _SYN["punctuation"],
}


def _color_for_token(tok_type):
    while tok_type is not None:
        if tok_type in _TOKEN_COLORS:
            return _TOKEN_COLORS[tok_type]
        tok_type = tok_type.parent
    return TEXT


@lru_cache(maxsize=64)
def _get_lexer(filename, lang):
    """The lexer for a file, in decreasing order of confidence: an explicit
    `lang`, then the language registry's answer for the extension, then
    Pygments' own filename guess (which covers ~500 languages the registry
    deliberately doesn't enumerate), then plain text.

    Plain text last, not Python: colouring Ruby with the Python lexer is worse
    than not colouring it, because the wrong keywords light up.
    """
    for name in (languages.lexer_name(filename, lang), lang):
        if not name:
            continue
        try:
            return get_lexer_by_name(name)
        except ClassNotFound:
            pass
    try:
        return guess_lexer_for_filename(filename or "file.txt", "")
    except ClassNotFound:
        return get_lexer_by_name("text")


@lru_cache(maxsize=256)
def highlight_source(code, filename="file.py", lang=""):
    """Tokenize `code` and return {source_lineno: [(text, rgb), ...]}.

    Only the first (unwrapped) display row of a source line uses this — a
    wrapped continuation fragment renders in the plain text color, which
    keeps the wrap-boundary case simple without splitting color spans.

    Line numbers match ``str.splitlines()``. Lexers (Pygments) drop leading
    newlines from the token stream; without the offset below, gutter rows and
    highlight spans go out of sync and each source line is painted twice.
    """
    code = code or ""
    leading_nl = 0
    while leading_nl < len(code) and code[leading_nl] == "\n":
        leading_nl += 1
    body = code[leading_nl:]

    lexer = _get_lexer(filename, lang)
    lines: dict[int, list] = {}
    lineno = 1
    current: list = []
    try:
        tokens = list(lexer.get_tokens(body))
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
    if leading_nl:
        lines = {n + leading_nl: spans for n, spans in lines.items()}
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


def _nb_content_x0():
    """Left edge of the notebook body (right of sidebar)."""
    return SIDEBAR_W + NB_PAD


def _nb_content_x1():
    return WIDTH - NB_PAD


def _cell_inner_x0():
    """First column of code text inside the active input cell."""
    return _nb_content_x0() + PROMPT_COL_W + CELL_PAD_X


def _editor_text_x0(code_font):
    # Kept for callers; Jupyter cells use line numbers inside the cell.
    gutter_w = code_font.getlength("000") + 10
    return _cell_inner_x0() + int(gutter_w) + 8


def _editor_wrap_chars_for(code_font, text_x0, text_x1):
    """Chars-per-row for an arbitrary editor pane (shared by the notebook and
    the classic vscode layout, which each have their own text_x0/text_x1)."""
    col = code_font.getlength("0") if hasattr(code_font, "getlength") else 11.0
    return max(20, int((text_x1 - text_x0) / col))


def _editor_wrap_chars(code_font):
    text_x0 = _editor_text_x0(code_font)
    text_x1 = _nb_content_x1() - CELL_PAD_X - 8
    return _editor_wrap_chars_for(code_font, text_x0, text_x1)


def _terminal_wrap_cols(term_font):
    avail = _nb_content_x1() - _cell_inner_x0() - CELL_PAD_X
    col = term_font.getlength("0") if hasattr(term_font, "getlength") else 11.0
    return max(20, int(avail / col))


def _rounded_rect(draw, xy, *, fill=None, outline=None, width=1, radius=CELL_RADIUS):
    try:
        draw.rounded_rectangle(xy, radius=radius, fill=fill, outline=outline, width=width)
    except Exception:
        draw.rectangle(xy, fill=fill, outline=outline, width=width)


class _Cmd(str):
    """A shell command that remembers which virtual environment the prompt
    showed when it ran, so the second pass can draw `(name) $ cmd`."""

    label = ""
    #: an interactive prompt ("(Pdb)", ">>>") typed at instead of `$`
    prompt = ""

    def __new__(cls, text, label="", prompt=""):
        obj = super().__new__(cls, text)
        obj.label = label
        obj.prompt = prompt
        return obj


def _prompt_line(cmd, label=None) -> str:
    """One terminal line for a command: `$ cmd`, or `(venv) $ cmd` once a
    virtual environment is activated, or `(Pdb) cmd` inside a debugger."""
    prompt = getattr(cmd, "prompt", "")
    if prompt:
        return f"{prompt} {cmd}"
    label = getattr(cmd, "label", "") if label is None else label
    return f"({label}) $ {cmd}" if label else f"$ {cmd}"


_PROMPT_RE = re.compile(r"^(\([^)\n]+\) )?\$")
# An empty shell prompt, or an empty debugger/REPL prompt a session left behind.
_IDLE_PROMPT_RE = re.compile(r"^((\([^)\n]+\) )?\$|\(Pdb\)|>>>|ipdb>) ?$")


def _is_prompt_line(line) -> bool:
    return bool(_PROMPT_RE.match(str(line)))


def _is_session_input(line) -> bool:
    """`(Pdb) next` / `>>> x` — something typed at a debugger or REPL prompt,
    drawn like a typed shell command."""
    m = re.match(r"^(\(Pdb\)|>>>|ipdb>) (\S.*)$", str(line))
    return bool(m)


def _is_idle_prompt(line) -> bool:
    """A prompt with nothing typed on it yet — where the next command goes."""
    return bool(_IDLE_PROMPT_RE.match(str(line)))


def _is_rerun(history, cmd) -> bool:
    """True when `cmd` is already typed on a prompt line in `history`. A person
    re-running the same file clears the screen first, so the new output isn't
    read against the previous run's."""
    text = str(cmd).strip()
    if not text or text == "^C":
        return False
    return any(_is_prompt_line(ln) and str(ln).split("$ ", 1)[-1].strip() == text for ln in history)


def _append_command(
    terminal_lines, cmd, output, *, label="", label_after="", prompt_after=True, rows=8
):
    """Record a finished command the way a shell shows it: typed on the idle
    prompt, its output, then a fresh prompt — unless the process still holds
    the terminal (a dev server)."""
    if terminal_lines and _is_idle_prompt(terminal_lines[-1]):
        terminal_lines.pop()
    if _is_rerun(terminal_lines, cmd):
        terminal_lines.clear()
    if cmd:
        # Ctrl+C is echoed as `^C` on the line the server was writing, no prompt.
        terminal_lines.append(cmd if str(cmd) == "^C" else _prompt_line(cmd, label))
    terminal_lines.extend((output or "").splitlines())
    if prompt_after:
        terminal_lines.append(_prompt_line("", label_after))
    terminal_lines[:] = terminal_lines[-rows:]


def _is_session_step(step) -> bool:
    """A debugger/REPL step: its recorded output ends with the next prompt
    itself, so the shell's `$` must not be added after it."""
    return bool(step.get("prompt") or step.get("interactive"))


def _key_times(text: str, window: float) -> list[float]:
    """When each key of `text` lands, spread over `window` seconds: uneven like a
    person typing (a beat longer after a space or `-`), but deterministic so a
    re-render draws the same frames."""
    gaps = []
    for i, _ch in enumerate(text):
        jitter = (math.sin(i * 12.9898 + len(text) * 78.233) * 43758.5453) % 1.0
        gap = 0.7 + 0.6 * jitter
        if i and text[i - 1] in " -/.":
            gap += 0.6
        gaps.append(gap)
    total = sum(gaps) or 1.0
    out, acc = [], 0.0
    for g in gaps:
        acc += g
        out.append(acc / total * window)
    return out


def _exec_count(terminal_lines) -> int | None:
    """Jupyter-style execution count from `$ cmd` lines currently on screen."""
    n = sum(1 for ln in (terminal_lines or []) if _is_prompt_line(ln))
    return n if n > 0 else None


def _notebook_output_lines(terminal_lines):
    """Drop shell prompts — notebook Out[] shows interpreter text only."""
    out = []
    for ln in terminal_lines or []:
        s = str(ln)
        if _is_prompt_line(s):
            continue
        out.append(s)
    return out


# ---------------------------------------------------------------------------
# Folder tree sidebar — `files` is a plain dict, and dict insertion order is
# preserved, so it already encodes "the order these files were introduced in
# the tutorial." The tree keeps that order rather than alphabetizing, so a
# nested path renders as a real tree (folder rows + indentation) instead of
# a literal "app/models.py" string in a flat list.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# File-type icons: the real Material Icon Theme set VS Code shows.
#
# Three layers, tried in order, so a render is never blocked on the network and
# never limited to a hardcoded list of languages:
#
#   1. icons/*.png   — a vendored offline baseline (see icons/README.md)
#   2. .cache/icons/ — whatever was downloaded on an earlier render
#   3. the CDN       — the theme's own manifest says which icon a filename
#                      wants; the SVG is fetched, rasterized once, and cached
#
# So a Rust tutorial gets the Rust icon without anyone editing a table here,
# and a machine with no network still renders every common file type. Set
# SYNC_VIDEO_ICON_FETCH=0 to pin it to the vendored set.
# ---------------------------------------------------------------------------

ICON_W = 20
ICON_THEME_VERSION = "5.38.1"
ICON_CDN = f"https://cdn.jsdelivr.net/npm/material-icon-theme@{ICON_THEME_VERSION}"
ICON_FETCH = os.environ.get("SYNC_VIDEO_ICON_FETCH", "1") != "0"
ICON_TIMEOUT = 10
ICON_RASTER_PX = 128

FOLDER_ICON = "folder-open"  # the tree draws every folder expanded
FALLBACK_ICON = "file"  # the theme's own default for "no idea"
TREE_FG = ACTIVE_THEME.ui["tree_fg"]  # row labels: between TEXT and MUTED
INDENT_GUIDE = ACTIVE_THEME.ui["indent_guide"]

# Fast path: the vendored icons, so an ordinary Python/web render resolves
# every row from disk and never looks at the manifest or the network. Anything
# missing here falls through to the manifest, which knows ~1400 extensions.
_ICON_BY_EXT = {
    ".py": "python",
    ".pyi": "python",
    ".pyw": "python",
    ".ipynb": "jupyter",
    ".json": "json",
    ".jsonc": "json",
    ".md": "markdown",
    ".markdown": "markdown",
    ".html": "html",
    ".htm": "html",
    ".css": "css",
    ".scss": "sass",
    ".sass": "sass",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "react",
    ".tsx": "react",
    ".ts": "typescript",
    ".xml": "xml",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".toml": "toml",
    ".ini": "settings",
    ".cfg": "settings",
    ".conf": "settings",
    ".lock": "lock",
    ".csv": "table",
    ".tsv": "table",
    ".sql": "database",
    ".db": "database",
    ".sqlite": "database",
    ".sh": "console",
    ".bash": "console",
    ".zsh": "console",
    ".bat": "console",
    ".cmd": "console",
    ".ps1": "powershell",
    ".png": "image",
    ".jpg": "image",
    ".jpeg": "image",
    ".gif": "image",
    ".webp": "image",
    ".ico": "image",
    ".svg": "image",
    ".log": "log",
    ".txt": "document",
    ".rst": "document",
}

# Whole filenames outrank the extension, the way the theme does it.
_ICON_BY_NAME = {
    "readme.md": "readme",
    "license": "license",
    "license.md": "license",
    "license.txt": "license",
    "dockerfile": "docker",
    "docker-compose.yml": "docker",
}

_ICON_NET_DEAD = False  # one failed fetch disables the rest of the run
_ICON_LOGGED = set()


def _icon_log(message):
    if message not in _ICON_LOGGED:
        _ICON_LOGGED.add(message)
        print(f"[icons] {message}")


def _icon_fetch(url, timeout=ICON_TIMEOUT):
    """GET `url`, or None if fetching is off/failing. Never raises: a missing
    icon must degrade to a blank cell, not kill a 20-minute render."""
    global _ICON_NET_DEAD
    if not ICON_FETCH or _ICON_NET_DEAD:
        return None
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            return resp.read()
    except Exception as exc:
        _ICON_NET_DEAD = True
        _icon_log(f"offline — using the vendored set only ({exc})")
        return None


@lru_cache(maxsize=1)
def _icon_manifest():
    """The theme's icon-theme manifest (filename/extension -> icon), cached on
    disk. Downloaded at most once ever, and only when the fast path misses."""
    path = paths.ICONS_CACHE_DIR / f"material-icons-{ICON_THEME_VERSION}.json"
    raw = path.read_bytes() if path.exists() else None
    if raw is None:
        raw = _icon_fetch(f"{ICON_CDN}/dist/material-icons.json", timeout=30)
        if raw is None:
            return None
        _icon_write(path, raw)
        _icon_log(f"cached the icon manifest ({len(raw) // 1024} KB)")
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _icon_write(path, data):
    """Write into the icon cache atomically — several render workers can be
    fetching the same icon at once, and a half-written PNG poisons the cache."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _manifest_icon(key, table):
    """Resolve one manifest lookup to an icon name (its SVG's stem)."""
    manifest = _icon_manifest()
    if not manifest:
        return None
    definition = manifest.get(table, {}).get(key)
    icon_path = (manifest.get("iconDefinitions", {}).get(definition) or {}).get("iconPath")
    return os.path.splitext(os.path.basename(icon_path))[0] if icon_path else None


def _icon_name(path):
    """Material icon name for `path` — filename first, then extension."""
    name = os.path.basename(path).lower()
    if name in _ICON_BY_NAME:
        return _ICON_BY_NAME[name]
    if name.startswith(".git"):
        return "git"
    if name.startswith(".env"):
        return "tune"
    ext = os.path.splitext(name)[1]
    if ext in _ICON_BY_EXT:
        return _ICON_BY_EXT[ext]
    by_name = _manifest_icon(name, "fileNames")
    if by_name:
        return by_name
    # Longest extension wins, so index.d.ts is a TS definition, not just TS.
    parts = name.split(".")
    for i in range(1, len(parts)):
        by_ext = _manifest_icon(".".join(parts[i:]), "fileExtensions")
        if by_ext:
            return by_ext
    return FALLBACK_ICON


def _folder_icon_name(name):
    """Folders get their themed icon too — src, tests, api and ~4600 others."""
    return _manifest_icon(name.lower(), "folderNamesExpanded") or FOLDER_ICON


@lru_cache(maxsize=512)
def _icon_png(name):
    """Path to `name`'s PNG: vendored, else cached, else fetched. None if the
    icon can't be had at all (offline and not vendored)."""
    vendored = paths.ICONS_DIR / f"{name}.png"
    if vendored.exists():
        return vendored
    cached = paths.ICONS_CACHE_DIR / f"{name}.png"
    if cached.exists():
        return cached
    svg = _icon_fetch(f"{ICON_CDN}/icons/{name}.svg")
    if svg is None:
        return None
    try:
        import resvg_py

        png = bytes(
            resvg_py.svg_to_bytes(
                svg_string=svg.decode("utf-8"),
                width=ICON_RASTER_PX,
                height=ICON_RASTER_PX,
            )
        )
    except ImportError:
        _icon_log(
            "resvg-py isn't installed, so new icons can't be rasterized "
            "— run `uv sync` (vendored icons still work)"
        )
        return None
    except Exception as exc:
        _icon_log(f"could not rasterize {name}: {exc}")
        return None
    _icon_write(cached, png)
    _icon_log(f"downloaded {name}")
    return cached


@lru_cache(maxsize=256)
def _icon_image(name, size):
    """The icon at `size`, or None when it isn't available.

    Cached per (name, size): a frame pastes ~20 of these, and decoding plus
    resampling a PNG per row per frame would show up in the render budget.
    """
    path = _icon_png(name)
    if path is None:
        return _icon_image(FALLBACK_ICON, size) if name != FALLBACK_ICON else None
    with Image.open(path) as src:
        # Image.Resampling.LANCZOS, not the bare Image.LANCZOS alias Pillow has
        # deprecated since 9.1 — same filter, and it survives its removal.
        return src.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)


def _paste_icon(img, x, y, name, size=ICON_W):
    icon = _icon_image(name, size)
    if icon is not None:
        img.paste(icon, (int(x), int(y)), icon)


def _paste_file_icon(img, x, y, path, size=ICON_W):
    _paste_icon(img, x, y, _icon_name(path), size)


def _draw_chevron(draw, x, cy, color, expanded=True):
    """Twistie: filled triangle, down when expanded, right when collapsed."""
    if expanded:
        draw.polygon([(x, cy - 2), (x + 8, cy - 2), (x + 4, cy + 3)], fill=color)
    else:
        draw.polygon([(x + 1, cy - 4), (x + 6, cy), (x + 1, cy + 4)], fill=color)


def _draw_explorer_action(draw, x, y, glyph, color):
    """One title-bar action: new file / new folder / refresh / collapse-all."""
    if glyph == "newfile":
        draw.rectangle([(x + 1, y), (x + 8, y + 11)], outline=color, width=1)
        draw.line([(x + 11, y + 4), (x + 11, y + 10)], fill=color, width=1)
        draw.line([(x + 8, y + 7), (x + 14, y + 7)], fill=color, width=1)
    elif glyph == "newfolder":
        draw.polygon(
            [
                (x, y + 2),
                (x + 4, y + 2),
                (x + 5, y + 4),
                (x + 9, y + 4),
                (x + 9, y + 11),
                (x, y + 11),
            ],
            outline=color,
        )
        draw.line([(x + 12, y + 4), (x + 12, y + 10)], fill=color, width=1)
        draw.line([(x + 9, y + 7), (x + 15, y + 7)], fill=color, width=1)
    elif glyph == "refresh":
        draw.arc([(x + 1, y + 1), (x + 12, y + 12)], 30, 320, fill=color, width=1)
        draw.polygon([(x + 9, y - 1), (x + 14, y + 2), (x + 9, y + 4)], fill=color)
    else:  # collapse-all
        draw.rectangle([(x + 1, y + 1), (x + 12, y + 11)], outline=color, width=1)
        draw.line([(x + 4, y + 6), (x + 9, y + 6)], fill=color, width=1)


# Folders that are tooling state, never part of what a lesson shows.
_EXPLORER_HIDDEN = (".git",)


def _build_file_tree(files, active_file=None):
    """Flatten `files` into (depth, kind, label, path, expanded) rows: one 'dir'
    row per directory, one 'file' row per leaf.

    Only the directories on the way to `active_file` are expanded — a real
    explorer opens the folder you are working in and leaves the rest closed,
    so a collapsed folder is one row however much it holds. `.git` never
    appears at all: its hooks and refs are noise to a viewer.

    Ordering is an explorer's, not the dict's: folders before files, each
    group case-insensitively alphabetical, at every level. (Insertion order
    doesn't survive the render cache — `frame_from_state` round-trips `files`
    through a sorted JSON key — so ordering has to be decided here anyway.)
    """
    root = {}
    for path in files:
        parts = path.split("/")
        if any(part in _EXPLORER_HIDDEN for part in parts):
            continue
        node = root
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = path

    rows = []

    def walk(node, depth, prefix):
        entries = sorted(node.items(), key=lambda kv: (isinstance(kv[1], str), kv[0].lower()))
        for name, child in entries:
            if isinstance(child, str):
                rows.append((depth, "file", name, child, False))
            else:
                dir_path = f"{prefix}{name}"
                expanded = bool(active_file) and active_file.startswith(f"{dir_path}/")
                rows.append((depth, "dir", name, dir_path, expanded))
                if expanded:
                    walk(child, depth + 1, f"{dir_path}/")

    walk(root, 0, "")
    return rows


# Explorer chrome: section title bar, workspace root row, then the tree.
EXPLORER_HEADER_H = 30
EXPLORER_ROOT_H = 30
TREE_ROW_H = 30
TREE_INDENT = 15
EXPLORER_SECTIONS = ("OUTLINE", "TIMELINE")


def _draw_explorer(
    img,
    draw,
    files,
    active_file,
    workspace,
    x1,
    y0,
    y1,
    font,
    bold_font,
    tiny_font,
    fresh=frozenset(),
):
    """The left pane: EXPLORER title bar, workspace root, indented file tree
    (only the active file's folders open, no `.git`).

    Rows are windowed around the active file the same way the editor windows
    its lines, so a long tree scrolls to keep the open file on screen.
    """
    draw.rectangle([(0, y0), (x1, y1)], fill=SIDEBAR)

    # ---- section title bar: EXPLORER + the four view actions ----
    _draw_tracked_text(draw, (16, y0 + 8), "EXPLORER", tiny_font, MUTED, tracking=1.4)
    ax = x1 - 12
    for glyph in ("collapse", "refresh", "newfolder", "newfile"):
        ax -= 20
        _draw_explorer_action(draw, ax, y0 + 9, glyph, MUTED)

    # ---- workspace root (always expanded) ----
    ry = y0 + EXPLORER_HEADER_H
    _draw_chevron(draw, 9, ry + EXPLORER_ROOT_H // 2, TREE_FG, expanded=True)
    root = (workspace or "workspace").strip() or "workspace"
    draw.text((24, ry + 4), _truncate_right(root, bold_font, x1 - 36), fill=TEXT, font=bold_font)

    # ---- collapsed sections docked at the bottom, as in a real explorer ----
    sect_y0 = y1 - EXPLORER_HEADER_H * len(EXPLORER_SECTIONS)
    for i, name in enumerate(EXPLORER_SECTIONS):
        sy = sect_y0 + i * EXPLORER_HEADER_H
        draw.line([(0, sy), (x1, sy)], fill=CELL_BORDER, width=1)
        _draw_chevron(draw, 9, sy + EXPLORER_HEADER_H // 2, MUTED, expanded=False)
        _draw_tracked_text(draw, (24, sy + 7), name, tiny_font, MUTED, tracking=1.4)

    # ---- tree ----
    rows = _build_file_tree(files, active_file)
    tree_y0 = ry + EXPLORER_ROOT_H
    max_visible = max(1, (sect_y0 - tree_y0 - 6) // TREE_ROW_H)
    active_idx = next((i for i, r in enumerate(rows) if r[3] == active_file), 0)
    first, last = _centered_window(len(rows), active_idx, max_visible)

    ty = tree_y0
    for depth, kind, label, path, expanded in rows[first:last]:
        cy = ty + TREE_ROW_H // 2
        chev_x = 10 + depth * TREE_INDENT
        icon_x = chev_x + 12
        is_active = kind == "file" and path == active_file
        if is_active:
            draw.rectangle([(0, ty), (x1, ty + TREE_ROW_H - 1)], fill=ACTIVE_ROW)
            draw.rectangle([(0, ty), (2, ty + TREE_ROW_H - 1)], fill=ACCENT)
        for d in range(1, depth + 1):
            gx = 14 + (d - 1) * TREE_INDENT
            draw.line([(gx, ty), (gx, ty + TREE_ROW_H)], fill=INDENT_GUIDE, width=1)
        if kind == "dir":
            _draw_chevron(draw, chev_x, cy, TREE_FG, expanded=expanded)
            _paste_icon(img, icon_x, cy - ICON_W // 2, _folder_icon_name(label))
        else:
            _paste_file_icon(img, icon_x, cy - ICON_W // 2, path)
        label_x = icon_x + ICON_W + 7
        is_fresh = path in fresh if kind == "file" else any(f.startswith(path + "/") for f in fresh)
        if is_fresh:
            draw.text(
                (label_x, ty + 4),
                _truncate_right(label, font, x1 - label_x - 34),
                fill=GREEN,
                font=font,
            )
            if kind == "file":
                draw.text((x1 - 22, ty + 4), "U", fill=GREEN, font=font)
        else:
            draw.text(
                (label_x, ty + 4),
                _truncate_right(label, font, x1 - label_x - 10),
                fill=(TEXT if is_active else TREE_FG),
                font=font,
            )
        ty += TREE_ROW_H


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


def _scope_re_for(filename):
    """Python keeps its own regex (its indentation *is* its nesting); every
    other language asks the registry, which knows that Go opens a scope with
    `func` and Rust with `impl`."""
    lang = languages.for_filename(filename)
    if lang is None or lang.gate == "ast":
        return _SCOPE_RE
    return languages.declaration_re(lang.name)


@lru_cache(maxsize=256)
def _scope_chain(source, lineno, filename=""):
    """Enclosing declaration headers above `lineno` (1-based), innermost last.

    Nesting is inferred from indentation in every language, not just Python.
    That is exact for Python and reliable for normally-formatted brace
    languages, which is all a breadcrumb needs — it is a label, not a parser.
    """
    scope_re = _scope_re_for(filename)
    lines = source.splitlines()
    stack = []  # (indent, label)
    for i in range(min(lineno, len(lines))):
        m = scope_re.match(lines[i])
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
        if (
            m.get("parts")
            and m.get("formula")
            and not parts_rebuild_formula(m["parts"], m["formula"])
        ):
            m["parts"] = []
    return step


HANDLED_ACTIONS = (
    {"type", "open", "create", "switch_scene", "browser"} | sm.TERMINAL_ACTIONS | VIEW_ACTIONS
)


def _is_python_only(files) -> bool:
    """True when every authored file is Python — the only notebook-able case."""
    names = [n for n in (files or {})]
    return all(languages.language_id(n) == "python" for n in names)


def normalize_script(data):
    """Accept legacy, new multi-file, view-mode, and multi-scene scripts."""
    ide = (data.get("ide") or DEFAULT_IDE).strip().lower()
    if ide not in ("jupyter", "vscode"):
        raise ValueError(f"unknown ide {ide!r}; must be 'jupyter' or 'vscode'.")
    if ide == "jupyter" and not _is_python_only(data.get("files")):
        # Notebook cells only make sense for Python; anything else gets the
        # editor chrome rather than a Jupyter page running a C file.
        print("[ide] jupyter is Python-only — falling back to the vscode layout.")
        ide = "vscode"
    data["ide"] = ide

    steps = data.get("steps", [])
    view_only = bool(steps) and all(s.get("action") in VIEW_ACTIONS for s in steps)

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

    # Match black/local breaks to the IDE's real character budget (not a guess).
    _probe_font = load_mono_font(CODE_FONT_LARGE)
    target_code_width = max(32, _editor_wrap_chars(_probe_font) - 2)

    if data.get("files"):
        for f_name in data["files"]:
            if (f_name.endswith(".py") or "." not in f_name) and data["files"][f_name]:
                data["files"][f_name] = format_pythonic_code(
                    data["files"][f_name], max_width=target_code_width
                )

    for step in data.get("steps", []):
        step.setdefault("action", "type")
        step.setdefault("file", "")
        step.setdefault("add", "")
        step.setdefault("cmd", "")
        step.setdefault("output", "")
        step.setdefault("reveal", "progressive")
        coerce_view_fields(step)
        if step["action"] in ("type", "create") and step["add"]:
            target_f = step.get("file") or data.get("active_file") or "file.py"
            if target_f.endswith(".py") or "." not in target_f:
                step["add"] = format_pythonic_code(step["add"], max_width=target_code_width)
            if not step["add"].endswith("\n"):
                step["add"] += "\n"
        if step["action"] in ("type", "open", "create") and not step["file"]:
            step["file"] = data.get("active_file") or ""
    return sm.separate_parts(data)


# ============================================================================
# IDE Renderer
# ============================================================================


def _line_count(text):
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def _dim(color, t=0.45):
    """Blend a color toward BG — used to dim code outside the focus range."""
    return tuple(int(c + (bgc - c) * t) for c, bgc in zip(color, BG, strict=False))


def _truncate_left(text, font, max_px, ellipsis="..."):
    """Truncate from the left (keep the tail) so a long breadcrumb reads as
    '...class Order > save' instead of losing the innermost, most relevant
    scope to a right-side cutoff."""
    if font.getlength(text) <= max_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi) // 2
        if font.getlength(ellipsis + text[len(text) - mid :]) <= max_px:
            hi = mid
        else:
            lo = mid + 1
    return ellipsis + text[len(text) - lo :] if lo > 0 else ellipsis


def _truncate_right(text, font, max_px, ellipsis="…"):
    """Truncate from the right (keep the head) — how a file explorer clips a
    name too long for its pane."""
    if max_px <= 0:
        return ""
    if font.getlength(text) <= max_px:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.getlength(text[:mid] + ellipsis) <= max_px:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ellipsis if lo > 0 else ""


def _draw_tracked_text(draw, xy, text, font, fill, tracking=1.0):
    """Letter-spaced text — the small-caps section labels of an IDE's chrome
    ("EXPLORER") are tracked out, and drawing them solid looks wrong."""
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, fill=fill, font=font)
        x += font.getlength(ch) + tracking


def _tab_labels(open_files):
    """Basename per tab, falling back to the full path when two open files
    share one (exactly what VS Code does to keep tabs unambiguous)."""
    counts = {}
    for path in open_files:
        counts[os.path.basename(path)] = counts.get(os.path.basename(path), 0) + 1
    return {p: (os.path.basename(p) if counts[os.path.basename(p)] == 1 else p) for p in open_files}


def _tab_files(files):
    """The files that get a tab. A virtual environment's `pyvenv.cfg` is in
    `files` only so the explorer can show the folder; it is never a file the
    viewer opens."""
    return [
        f
        for f in files
        if f.rsplit("/", 1)[-1] != "pyvenv.cfg"
        and not any(part in _EXPLORER_HIDDEN for part in f.split("/"))
    ]


def _draw_tab_strip(
    img,
    draw,
    open_files,
    active_file,
    font,
    x0,
    y0,
    h,
    width_avail,
    panel,
    muted,
    accent,
    active_row,
):
    """Render every open file (`files` dict insertion order) as a tab pill —
    file-type icon, name, close affordance — windowing around the active tab
    (by summed pixel width, not a fixed count — tab labels vary a lot in
    length) when they don't all fit."""
    if not open_files:
        return
    pad = 16
    icon_gap = ICON_W + 8
    close_w = 22
    labels = _tab_labels(open_files)
    widths = [int(font.getlength(labels[f])) + pad * 2 + icon_gap + close_w for f in open_files]
    active_i = open_files.index(active_file) if active_file in open_files else 0

    def marker_w(n):
        return int(font.getlength(f"+{n}")) + pad * 2 if n > 0 else 0

    first, last = 0, len(open_files)
    if sum(widths) > width_avail and len(open_files) > 1:
        first = last = active_i
        used = widths[active_i]
        last += 1
        grew = True
        while grew:
            grew = False
            # Budget the "+N" overflow markers as tabs are added, not with a
            # flat reserve: underestimating them ran the strip into the Run
            # button.
            if last < len(open_files):
                fits = (
                    used + widths[last] + marker_w(first) + marker_w(len(open_files) - last - 1)
                    <= width_avail
                )
                if fits:
                    used += widths[last]
                    last += 1
                    grew = True
            if first > 0:
                fits = (
                    used
                    + widths[first - 1]
                    + marker_w(first - 1)
                    + marker_w(len(open_files) - last)
                    <= width_avail
                )
                if fits:
                    first -= 1
                    used += widths[first]
                    grew = True

    x = x0
    if first > 0:
        label = f"+{first}"
        draw.text((x + pad, y0 + h // 2 - 9), label, fill=muted, font=font)
        x += int(font.getlength(label)) + pad * 2

    for i in range(first, last):
        path = open_files[i]
        w = widths[i]
        is_active = i == active_i
        if is_active:
            draw.rectangle([(x, y0), (x + w, y0 + h)], fill=active_row)
            draw.rectangle([(x, y0), (x + w, y0 + 3)], fill=accent)
        _paste_file_icon(img, x + pad, y0 + h // 2 - ICON_W // 2, path)
        draw.text(
            (x + pad + icon_gap, y0 + h // 2 - 9),
            labels[path],
            fill=(TEXT if is_active else muted),
            font=font,
        )
        if is_active:
            # Close affordance — only the focused tab shows one when idle.
            cx, cy, r = x + w - pad - 5, y0 + h // 2, 4
            draw.line([(cx - r, cy - r), (cx + r, cy + r)], fill=muted, width=1)
            draw.line([(cx - r, cy + r), (cx + r, cy - r)], fill=muted, width=1)
        draw.line([(x + w, y0 + 6), (x + w, y0 + h - 6)], fill=panel, width=1)
        x += w

    if last < len(open_files):
        label = f"+{len(open_files) - last}"
        draw.text((x + pad, y0 + h // 2 - 9), label, fill=muted, font=font)


#: Editor-action toolbar at the right of the tab strip, VS Code style: a run
#: group (outline play icon + dropdown chevron), split editor, and "more".
_ACTIONS_W = 112
_ACTIONS_SS = 4  # icons are drawn 4x and scaled down, so their edges are smooth


def _run_button_width(font):
    """Shared by the tab strip (to reserve space) and the toolbar itself
    (to draw in that reserved space) so the two can never drift apart."""
    return _ACTIONS_W


def _draw_badge(draw, x1, y0, h, font, text, green):
    """A status pill ending at x1: a green dot and `text`."""
    tw = font.getlength(text) if hasattr(font, "getlength") else len(text) * 9
    x0 = x1 - tw - 46
    cy = y0 + h // 2
    _rounded_rect(
        draw,
        [(x0, y0 + 8), (x1, y0 + h - 8)],
        fill=ACTIVE_THEME.ui["badge_fill"],
        radius=(h - 16) // 2,
    )
    draw.ellipse([(x0 + 14, cy - 5), (x0 + 24, cy + 5)], fill=green)
    draw.text((x0 + 34, cy), text, fill=green, font=font, anchor="lm")


def _draw_run_button(img, x1, y0, h, green, pressed):
    """VS Code's editor actions, ending at x1: run (play + chevron), split
    editor, more. No label and no border, like the real toolbar. A `run` step
    "clicks" it: the run group gets the toolbar hover background and the play
    icon fills green, so the viewer sees what started the program."""
    ss = _ACTIONS_SS
    w = _ACTIONS_W
    ui = ACTIVE_THEME.ui
    fg = (*themes.mix(ui["text"], ui["muted"], 0.25), 255)
    layer = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cy = h * ss // 2

    def px(v):
        return round(v * ss)

    if pressed:
        hover = (*themes.mix(ui["panel"], ui["text"], 0.14), 255)
        d.rounded_rectangle([(px(2), cy - px(14)), (px(46), cy + px(14))], px(5), fill=hover)
    # run: an outline play triangle (filled green while pressed) + a chevron
    tri = [(px(11), cy - px(8)), (px(11), cy + px(8)), (px(25), cy)]
    if pressed:
        d.polygon(tri, fill=(*green, 255))
    else:
        d.polygon(tri, outline=fg, width=px(1.8))
    d.line(
        [(px(32), cy - px(2)), (px(36), cy + px(2.5)), (px(40), cy - px(2))],
        fill=fg,
        width=px(1.6),
        joint="curve",
    )
    # split editor: a window with a divider
    d.rounded_rectangle(
        [(px(58), cy - px(7.5)), (px(74), cy + px(7.5))], px(1.5), outline=fg, width=px(1.5)
    )
    d.line([(px(66), cy - px(7.5)), (px(66), cy + px(7.5))], fill=fg, width=px(1.5))
    # more actions: three dots
    for dx in (88, 95, 102):
        r = px(1.7)
        d.ellipse([(px(dx) - r, cy - r), (px(dx) + r, cy + r)], fill=fg)
    layer = layer.resize((w, h), Image.Resampling.LANCZOS)
    img.paste(layer, (x1 - w, y0), layer)


TERM_COLS = 93
TERM_ROWS_DEFAULT = 8
CELL_GAP = 18  # vertical space between stacked notebook cells
MAX_OUT_LINES = 10  # cap Out[] height so one noisy cell can't eat the frame
MAX_CODE_LINES = 22  # tall cells scroll internally rather than blowing the layout


#: Colour terminal result lines the way a real terminal does: a failure red, a
#: pass green. `main()` turns it on for scripts that run tools (`pytest`,
#: `npm test`) or use a workspace, and only for those, so every older video
#: renders pixel-identical.
STATUS_COLORS = False
_FAIL_LINE = re.compile(
    r"\b(?:FAILED|FAIL|ERROR|failed|errors?)\b|^E\s|✖|\bnot ok\b|^Traceback|\w+Error:"
)
_PASS_LINE = re.compile(r"\b(?:PASSED|passed|OK)\b|^ok\b|✔")


#: Tool output loves symbols the monospace font doesn't have (Vite's ➜, node
#: --test's ✔ and ℹ); each would draw as an empty box. These are the closest
#: characters the font does have, tried in order.
_GLYPH_FALLBACKS = {
    "➜": "→>",
    "❯": "›>",
    "✔": "√",
    "✓": "√",
    "✖": "×x",
    "✗": "×x",
    "ℹ": "i",
    "━": "─-",
    "↻": "↺",
    "⚠": "!",
}


@lru_cache(maxsize=4096)
def _has_glyph(font, ch: str) -> bool:
    def sig(c):
        mask = font.getmask(c)
        return mask.size, bytes(mask)

    return sig(ch) != sig("\U0010fffd")


def _drawable(text: str, font) -> str:
    """`text` with characters the font can't draw swapped for close ones."""
    if text.isascii():
        return text
    out = []
    for ch in text:
        if ch in _GLYPH_FALLBACKS and not _has_glyph(font, ch):
            ch = next((c for c in _GLYPH_FALLBACKS[ch] if _has_glyph(font, c)), ch)
        out.append(ch)
    return "".join(out)


def _status_color(text: str):
    """RED, GREEN, or None for an ordinary output line."""
    if _FAIL_LINE.search(text):
        return RED
    if _PASS_LINE.search(text):
        return GREEN
    return None


def wrap_terminal_lines(lines, width=TERM_COLS, max_rows=TERM_ROWS_DEFAULT):
    """Hard-wrap terminal lines (continuation indented) and truncate with an
    explicit marker instead of silently clipping off the right edge / top.

    Returns a list of (text, is_cmd) tuples, already limited to max_rows.
    """
    out = []
    for line in lines:
        is_cmd = _is_prompt_line(line) or _is_session_input(line)
        wrapped = textwrap.wrap(
            str(line),
            width=width,
            subsequent_indent="  ",
            drop_whitespace=False,
            break_long_words=True,
            break_on_hyphens=False,
        ) or [""]
        out.extend((w, is_cmd) for w in wrapped)
    if len(out) > max_rows:
        # Tail only, marker on top — the way a real scrollback reads. Keeping
        # the first line instead pinned the oldest `$ cmd` above the newest
        # output, so in a multi-file lesson one file's command captioned
        # another file's result.
        keep_tail = out[-(max_rows - 1) :]
        omitted = len(out) - len(keep_tail)
        marker = (f"… {omitted} more line(s) …", False)
        out = [marker, *keep_tail]
    return out


def _output_delta(prev_full: str, new_full: str) -> str:
    """Lines that appeared since the previous full program run.

    Tutorials re-run the whole file each time, so new prints typically append
    after the old stdout. That delta becomes this cell's Out[] so each problem
    stays visually separate.
    """
    prev_lines = (prev_full or "").splitlines()
    new_lines = (new_full or "").splitlines()
    if prev_lines and new_lines[: len(prev_lines)] == prev_lines:
        return "\n".join(new_lines[len(prev_lines) :])
    return "\n".join(new_lines)


def _resolve_run_output(prev_full: str, real_full: str, scripted_full: str) -> tuple[str, str]:
    """Pick this cell's Out[] delta and cumulative stdout for the next step.

    Notebook steps author cumulative ``output`` strings per run. Real execution
    re-runs the whole file and usually matches, but intentional errors (or
    condensed tracebacks) can make real stdout diverge or stop early — then the
    scripted delta is the UI source of truth.
    """
    scripted_full = scripted_full or ""
    real_full = real_full or ""
    scripted_delta = _output_delta(prev_full, scripted_full)
    real_delta = _output_delta(prev_full, real_full)
    if real_delta.strip() and real_delta == scripted_delta:
        return real_delta, scripted_full
    if scripted_delta.strip():
        return scripted_delta, scripted_full
    if real_delta.strip():
        return real_delta, scripted_full
    return "", scripted_full


def _legacy_cells(files, active_file, terminal_lines, cursor=""):
    """Single-cell fallback for callers that still pass terminal_lines only."""
    source = files.get(active_file, "")
    out_lines = _notebook_output_lines(terminal_lines)
    has_run = bool(out_lines) or any(_is_prompt_line(ln) for ln in (terminal_lines or []))
    return [
        {
            "code": source,
            "output": "\n".join(out_lines) if has_run else None,
            "n": _exec_count(terminal_lines),
            "active": not has_run,
            "cursor": cursor or "",
        }
    ]


def _cell_code_rows(code, cursor, wrap_w):
    text = (code or "") + (cursor or "")
    return wrap_code_rows(text, width=wrap_w) or [(1, "", False)]


def _cell_heights(cells, code_font, term_font, wrap_w, line_h, term_line_h):
    """Pixel height for each cell block (In box + optional Out box + gap)."""
    heights = []
    for cell in cells:
        rows = _cell_code_rows(cell.get("code", ""), cell.get("cursor", ""), wrap_w)
        n_code = min(MAX_CODE_LINES, max(1, len(rows)))
        h_in = CELL_PAD_Y * 2 + n_code * line_h

        h_out = 0
        if cell.get("output") is not None:
            raw = (cell.get("output") or "").splitlines() or [""]
            wrapped = wrap_terminal_lines(
                raw,
                width=_terminal_wrap_cols(term_font),
                max_rows=MAX_OUT_LINES,
            )
            n_out = max(1, len(wrapped))
            h_out = 10 + CELL_PAD_Y * 2 + n_out * term_line_h
        heights.append(h_in + h_out + CELL_GAP)
    return heights


def _map_spans_to_display_rows(rows, spans_by_line, text_color):
    """Accurately slice token color spans across wrapped display rows so no row
    ever draws beyond its own wrapped text or overflows the cell border."""
    display_rows_with_spans = []
    cur_row_idx = 0
    while cur_row_idx < len(rows):
        lineno = rows[cur_row_idx][0]
        line_display_rows = []
        while cur_row_idx < len(rows) and rows[cur_row_idx][0] == lineno:
            line_display_rows.append(rows[cur_row_idx])
            cur_row_idx += 1

        spans = spans_by_line.get(lineno, [])
        if not spans:
            for r_lineno, r_text, r_cont in line_display_rows:
                display_rows_with_spans.append((r_lineno, r_text, r_cont, [(r_text, text_color)]))
        else:
            char_colors = []
            for frag, color in spans:
                for c in frag:
                    char_colors.append((c, color))

            char_idx = 0
            for j, (r_lineno, r_text, r_cont) in enumerate(line_display_rows):
                is_subsequent = j > 0
                indent_len = len(r_text) - len(r_text.lstrip(" \t")) if is_subsequent else 0
                actual_content = r_text[indent_len:] if is_subsequent else r_text

                row_spans = []
                if is_subsequent and indent_len > 0 and r_text[:indent_len].strip() == "":
                    row_spans.append((r_text[:indent_len], text_color))

                cur_chars = char_colors[char_idx : char_idx + len(actual_content)]
                char_idx += len(actual_content)

                if cur_chars:
                    buf = [cur_chars[0][0]]
                    cur_col = cur_chars[0][1]
                    for c, col in cur_chars[1:]:
                        if col == cur_col:
                            buf.append(c)
                        else:
                            row_spans.append(("".join(buf), cur_col))
                            buf = [c]
                            cur_col = col
                    row_spans.append(("".join(buf), cur_col))

                # If cursor or extra trailing char not covered by Pygments tokens
                if len(actual_content) > len(cur_chars):
                    extra = actual_content[len(cur_chars) :]
                    row_spans.append((extra, text_color))

                if not row_spans and r_text:
                    row_spans.append((r_text, text_color))

                display_rows_with_spans.append((r_lineno, r_text, r_cont, row_spans))

    return display_rows_with_spans


def _draw_code_in_cell(
    draw,
    code,
    cursor,
    box,
    code_font,
    line_h,
    *,
    wrap_w=None,
    active=False,
    text_color=TEXT,
    muted=MUTED,
    accent=ACCENT,
    min_y=0,
    max_y=HEIGHT,
    filename="",
    lang="",
):
    """Draw syntax-highlighted code; box height is sized by the caller.

    `wrap_w` defaults to the notebook cell's char budget; the vscode layout
    passes its own (editor pane has a different text_x0/text_x1 than a cell).

    `filename` decides the lexer, so a `.go` file colours as Go. It used to be
    hardcoded to `cell.py`, which quietly painted every language's keywords
    with Python's.
    """
    x0, y0, _x1, y1 = box
    if wrap_w is None:
        wrap_w = _editor_wrap_chars(code_font)
    # Expand before both the row layout and the highlighter, so the two agree on
    # every column. wrap_code_rows would expand anyway; doing it here makes the
    # string the lexer sees the same one.
    code, cursor = _expand_code_tabs(code, cursor)
    rows = _cell_code_rows(code, cursor, wrap_w)
    max_lines = max(1, (y1 - y0 - CELL_PAD_Y * 2) // line_h)
    first = max(0, len(rows) - max_lines)

    source = code or ""
    lexer_file = filename or "cell.txt"
    if cursor:
        split_idx = source.rfind("\n") + 1
        spans_by_line = highlight_source(source[:split_idx], lexer_file, lang)
    else:
        spans_by_line = highlight_source(source, lexer_file, lang)

    display_rows_with_spans = _map_spans_to_display_rows(rows, spans_by_line, text_color)
    visible = display_rows_with_spans[first : first + max_lines]

    col_advance = code_font.getlength("0") if hasattr(code_font, "getlength") else 11.0
    gutter_w = int(code_font.getlength("000") + 10)
    text_x0 = x0 + CELL_PAD_X + gutter_w + 8
    y = y0 + CELL_PAD_Y

    if first > 0 and visible:
        if y >= min_y and y + line_h <= max_y:
            draw.text((text_x0, y), f"… {first} more …", fill=muted, font=code_font)
        y += line_h
        if len(visible) > 1:
            visible = visible[1:]

    for lineno, _text, is_cont, row_spans in visible:
        if y >= min_y and y + line_h <= max_y:
            gutter_color = accent if active else muted
            gutter_text = f"{lineno:>3}" if not is_cont else "  ·"
            draw.text((x0 + CELL_PAD_X, y), gutter_text, fill=gutter_color, font=code_font)

            x = text_x0
            for frag, color in row_spans:
                draw.text((x, y), frag, fill=color, font=code_font)
                x += (
                    code_font.getlength(frag)
                    if hasattr(code_font, "getlength")
                    else len(frag) * col_advance
                )
        y += line_h


def _paint_cell(
    draw,
    cell,
    cell_top,
    is_active,
    *,
    code_font,
    line_h,
    term_font,
    term_line_h,
    wrap_w,
    prompt_x,
    code_box_x0,
    cell_x1,
    small_font,
    clip_top,
    clip_bottom,
    text_color,
    muted,
    accent,
    green,
    filename="",
):
    """Draw one notebook cell (In box + optional Out box) at `cell_top`.

    Every coordinate is offset from `cell_top`, so the same call renders into
    the page at an absolute y or into a sprite at y=0. That position
    independence is what lets `_cell_sprite` be pixel-exact.
    """
    code = cell.get("code") or ""
    cursor_c = cell.get("cursor") or ""
    n = cell.get("n")

    rows = _cell_code_rows(code, cursor_c, wrap_w)
    n_code = min(MAX_CODE_LINES, max(1, len(rows)))
    h_in = CELL_PAD_Y * 2 + n_code * line_h

    in_label = f"In [{n}]:" if n else "In [ ]:"

    box_y0 = cell_top
    box_y1 = cell_top + h_in
    if box_y1 > clip_top and box_y0 < clip_bottom:
        if box_y0 >= clip_top - 8:
            draw.text(
                (prompt_x, box_y0 + 4),
                in_label,
                fill=accent if is_active else muted,
                font=small_font,
            )
        _rounded_rect(
            draw,
            [(code_box_x0, max(box_y0, clip_top)), (cell_x1, min(box_y1, clip_bottom))],
            fill=CELL_FILL,
            outline=CELL_BORDER,
            width=1,
            radius=CELL_RADIUS,
        )
        if is_active:
            draw.rectangle(
                [
                    (code_box_x0, max(box_y0, clip_top) + 4),
                    (code_box_x0 + 4, min(box_y1, clip_bottom) - 4),
                ],
                fill=CELL_SELECTED,
            )
        _draw_code_in_cell(
            draw,
            code,
            cursor_c,
            (code_box_x0, box_y0, cell_x1, box_y1),
            code_font,
            line_h,
            active=is_active,
            text_color=text_color,
            muted=muted,
            accent=accent,
            min_y=clip_top,
            max_y=clip_bottom,
            filename=filename,
        )

    out_text = cell.get("output")
    if out_text is not None:
        raw = (out_text or "").splitlines() or [""]
        wrapped = wrap_terminal_lines(
            raw,
            width=_terminal_wrap_cols(term_font),
            max_rows=MAX_OUT_LINES,
        )
        n_out = max(1, len(wrapped))
        h_out = CELL_PAD_Y * 2 + n_out * term_line_h
        out_y0 = box_y1 + 8
        out_y1 = out_y0 + h_out
        out_label = f"Out[{n}]:" if n else "Out[ ]:"
        if out_y1 > clip_top and out_y0 < clip_bottom:
            if out_y0 >= clip_top - 8:
                draw.text((prompt_x, out_y0 + 4), out_label, fill=green, font=small_font)
            _rounded_rect(
                draw,
                [(code_box_x0, max(out_y0, clip_top)), (cell_x1, min(out_y1, clip_bottom))],
                fill=OUT_FILL,
                outline=OUT_BORDER,
                width=1,
                radius=CELL_RADIUS,
            )
            ty = out_y0 + CELL_PAD_Y
            for text, _ in wrapped:
                if ty + term_line_h > clip_bottom:
                    break
                if ty >= clip_top:
                    draw.text((code_box_x0 + CELL_PAD_X, ty), text, fill=text_color, font=term_font)
                ty += term_line_h


# Sprites are full-canvas-width strips. The page is solid BG on either side of
# a cell, so pasting the whole strip reproduces the page exactly and saves
# tracking a sub-rectangle. Capped low: each strip is WIDTH x h_block x 3 bytes.
@lru_cache(maxsize=48)
def _cell_sprite(sprite_key):
    spec = json.loads(sprite_key)
    h_block = spec["h_block"]
    code_font = load_mono_font(spec["code_font_size"])

    strip = Image.new("RGB", (WIDTH, h_block), BG)
    _paint_cell(
        ImageDraw.Draw(strip),
        {"code": spec["code"], "cursor": spec["cursor"], "output": spec["output"], "n": spec["n"]},
        0,
        False,
        filename=spec.get("filename", ""),
        code_font=code_font,
        line_h=int(spec["code_font_size"] * 1.45),
        term_font=load_mono_font(TERM_FONT_SIZE),
        term_line_h=int(TERM_FONT_SIZE * 1.35),
        wrap_w=_editor_wrap_chars(code_font),
        prompt_x=_nb_content_x0(),
        code_box_x0=_nb_content_x0() + PROMPT_COL_W,
        cell_x1=_nb_content_x1(),
        small_font=load_font(UI_FONT_SMALL),
        clip_top=0,
        clip_bottom=h_block,
        text_color=TEXT,
        muted=MUTED,
        accent=ACCENT,
        green=GREEN,
    )
    return strip


def render_ide_image(
    title,
    files,
    active_file,
    terminal_lines=None,
    cursor="",
    focus=None,
    run_pressed=False,
    cells=None,
):
    """Jupyter cell page only: stacked In[]/Out[] shrink-wrapped to content.

    No file tree / left chrome — full width is the notebook. No (running…)
    stall: Out[] is shown as soon as the run result is known.
    """
    bg = BG
    panel = PANEL
    text_color = TEXT
    muted = MUTED
    accent = ACCENT
    green = GREEN

    if cells is None:
        cells = _legacy_cells(files, active_file, terminal_lines or [], cursor)
    else:
        cells = [dict(c) for c in cells]
        for c in cells:
            if c.get("active") and cursor and not c.get("cursor"):
                c["cursor"] = cursor

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    title_font = load_font(UI_FONT_TITLE)
    small_font = load_font(UI_FONT_SMALL)
    tiny_font = load_font(UI_FONT_TINY)

    biggest = max((_line_count(c.get("code", "")) for c in cells), default=1)
    code_font_size = _code_font_size(biggest)
    code_font = load_mono_font(code_font_size)
    line_h = int(code_font_size * 1.45)
    term_font = load_mono_font(TERM_FONT_SIZE)
    term_line_h = int(TERM_FONT_SIZE * 1.35)
    wrap_w = _editor_wrap_chars(code_font)

    body_top = HEADER_H
    body_bottom = HEIGHT - NB_PAD

    prompt_x = _nb_content_x0()
    code_box_x0 = prompt_x + PROMPT_COL_W
    cell_x1 = _nb_content_x1()
    avail_top = body_top + 36
    avail_bottom = body_bottom
    avail_h = avail_bottom - avail_top

    heights = _cell_heights(cells, code_font, term_font, wrap_w, line_h, term_line_h)
    total_h = sum(heights) if heights else 0
    scroll = max(0, total_h - avail_h)
    y = avail_top - scroll

    for idx, cell in enumerate(cells):
        h_block = heights[idx]
        cell_top = y
        if cell_top + h_block < avail_top:
            y += h_block
            continue
        if cell_top > avail_bottom:
            break

        is_active = bool(cell.get("active")) or idx == len(cells) - 1

        # A completed cell wholly inside the viewport draws identical pixels on
        # every frame while the active cell is typed - only its y position
        # moves as the notebook scrolls. Render it once, then paste.
        #
        # Partially scrolled-off cells are deliberately NOT cacheable: the clip
        # is applied *while drawing*, so the rounded corners land on the clip
        # edge. Cropping a full sprite would put square corners there instead,
        # which would not be pixel-identical.
        if (
            SPRITE_CACHE
            and not is_active
            and cell_top >= avail_top
            and cell_top + h_block <= avail_bottom
        ):
            img.paste(
                _cell_sprite(
                    json.dumps(
                        {
                            "code": cell.get("code") or "",
                            "cursor": cell.get("cursor") or "",
                            "output": cell.get("output"),
                            "n": cell.get("n"),
                            "h_block": h_block,
                            "code_font_size": code_font_size,
                            # In the key because it picks the lexer: the same source
                            # coloured as Go and as Python is not the same pixels.
                            "filename": active_file or "",
                        },
                        sort_keys=True,
                        ensure_ascii=False,
                    )
                ),
                (0, cell_top),
            )
            y += h_block
            continue

        _paint_cell(
            draw,
            cell,
            cell_top,
            is_active,
            code_font=code_font,
            line_h=line_h,
            term_font=term_font,
            term_line_h=term_line_h,
            wrap_w=wrap_w,
            prompt_x=prompt_x,
            code_box_x0=code_box_x0,
            cell_x1=cell_x1,
            small_font=small_font,
            clip_top=avail_top,
            clip_bottom=avail_bottom,
            text_color=text_color,
            muted=muted,
            accent=accent,
            green=green,
            filename=active_file or "",
        )
        y += h_block

    # Clean banner for earlier cells above when scrolled
    if scroll > 0:
        draw.rectangle([(0, body_top), (WIDTH, avail_top)], fill=bg)
        draw.text(
            (code_box_x0, body_top + 10), "… earlier cells above …", fill=muted, font=tiny_font
        )
        draw.line(
            [(code_box_x0, avail_top - 4), (cell_x1, avail_top - 4)], fill=CELL_BORDER, width=1
        )
    else:
        draw.rectangle([(0, body_top), (WIDTH, avail_top)], fill=bg)

    # Top Header Bar — drawn on top so nothing ever bleeds over window title
    draw.rectangle([(0, 0), (WIDTH, HEADER_H)], fill=panel)
    draw.line([(0, HEADER_H), (WIDTH, HEADER_H)], fill=CELL_BORDER, width=1)
    draw.text((NB_PAD, 10), "● ● ●", fill=accent, font=title_font)
    label = title or (active_file or "notebook").rsplit(".", 1)[0]
    draw.text((NB_PAD + 90, 10), label, fill=text_color, font=title_font)

    return img


# ---------------------------------------------------------------------------
# Classic "normal IDE" layout — sidebar file tree, tabs, breadcrumb, one
# scrolling editor pane, terminal panel docked at the bottom. This is the
# pre-notebook renderer's chrome, restored behind {"ide": "vscode"} (the
# helpers it uses — _build_file_tree, _draw_tab_strip, _scope_chain,
# _draw_run_button, etc. — were kept in the module for exactly this). Both
# axes adapt to the canvas: see _vs_sidebar_width and VS_EDITOR_FRACTION.
# ---------------------------------------------------------------------------

VS_HEADER_H = 40
VS_TAB_H = 40
VS_BREADCRUMB_H = 30
VS_TERMINAL_HEADER_H = 32
VS_PAD = 20

#: Editor's share of everything below the chrome; the terminal takes the rest,
#: so the two panes read 60/40. It was a fixed 230px terminal, which is a
#: different picture on every canvas — a quarter of a 16:9 frame, an eighth of
#: a 9:16 one, with the editor holding dead space above it either way.
VS_EDITOR_FRACTION = 0.60


def _vs_bottom_pad() -> int:
    """Empty strip kept under the last editor/terminal row. Without it the
    final line sits on the frame edge, where a player's progress bar covers it
    and nothing reads as having room to breathe."""
    return max(16, round(HEIGHT * 0.05))


def _vs_terminal_rows() -> int:
    """How many lines the VS Code terminal panel shows — the same arithmetic
    as render_ide_image_vscode, so scrolling uses the whole panel."""
    editor_y0 = VS_HEADER_H + VS_TAB_H + VS_BREADCRUMB_H
    editor_y1 = editor_y0 + int((HEIGHT - editor_y0) * VS_EDITOR_FRACTION)
    term_top = editor_y1 + VS_TERMINAL_HEADER_H
    return max(1, (HEIGHT - term_top - _vs_bottom_pad()) // int(TERM_FONT_SIZE * 1.35))


def _vs_sidebar_width():
    """Explorer width for this canvas — zero when the canvas is vertical.

    A 9:16 short is 1080px wide: even the capped 22% column spends a fifth of
    the frame on a file tree that is unreadable on a phone, and the tabs
    already name every file. Landscape has the room, so it keeps the tree.
    """
    if HEIGHT > WIDTH:
        return 0
    return min(310, int(WIDTH * 0.22))


def render_ide_image_vscode(
    title,
    files,
    active_file,
    terminal_lines=None,
    cursor="",
    focus=None,
    run_pressed=False,
    show_terminal=True,
    badge="",
    term_cursor=False,
    tabs=None,
    fresh=None,
):
    """Sidebar + tabs + breadcrumb + editor + terminal — the classic layout.

    `show_terminal=False` collapses the terminal and gives the editor the full
    height; `badge` is a small status pill by the Run button ("● running ·
    localhost:8000") — see script_model.terminal_plan."""
    bg, panel = BG, PANEL
    text_color, muted, accent, green = TEXT, MUTED, ACCENT, GREEN

    img = Image.new("RGB", (WIDTH, HEIGHT), bg)
    draw = ImageDraw.Draw(img)

    title_font = load_font(UI_FONT_TITLE)
    small_font = load_font(UI_FONT_SMALL)
    tiny_font = load_font(UI_FONT_TINY)

    # A file a command created is in the explorer but not open until a step
    # opens it; with nothing open the editor is empty, as in a fresh window.
    open_tabs = [f for f in tabs if f in files] if tabs is not None else _tab_files(files)
    if tabs is not None and active_file not in open_tabs:
        active_file = ""
    active_source = files.get(active_file, "")
    code_font_size = _code_font_size(_line_count(active_source))
    code_font = load_mono_font(code_font_size)
    line_h = int(code_font_size * 1.45)
    term_font = load_mono_font(TERM_FONT_SIZE)
    term_line_h = int(TERM_FONT_SIZE * 1.35)

    sidebar_w = _vs_sidebar_width()
    tabs_y0 = VS_HEADER_H
    bc_y0 = tabs_y0 + VS_TAB_H
    editor_y0 = bc_y0 + VS_BREADCRUMB_H
    # The pane area is what the title bar, tabs and breadcrumb leave; the
    # editor takes VS_EDITOR_FRACTION of it and the terminal the remainder.
    editor_y1 = editor_y0 + int((HEIGHT - editor_y0) * VS_EDITOR_FRACTION)
    if not show_terminal:
        editor_y1 = HEIGHT - _vs_bottom_pad()

    # ---- window title bar ----
    draw.rectangle([(0, 0), (WIDTH, VS_HEADER_H)], fill=panel)
    draw.line([(0, VS_HEADER_H), (WIDTH, VS_HEADER_H)], fill=CELL_BORDER, width=1)
    draw.text((VS_PAD, 9), "● ● ●", fill=accent, font=title_font)
    draw.text((VS_PAD + 90, 9), title or "VS Code", fill=text_color, font=title_font)

    # ---- explorer sidebar (landscape only) ----
    if sidebar_w:
        _draw_explorer(
            img,
            draw,
            files,
            active_file,
            title,
            sidebar_w,
            VS_HEADER_H,
            HEIGHT,
            small_font,
            load_font(UI_FONT_SMALL, bold=True),
            tiny_font,
            fresh=frozenset(fresh or ()),
        )

    # ---- tab strip + run button ----
    draw.rectangle([(sidebar_w, tabs_y0), (WIDTH, tabs_y0 + VS_TAB_H)], fill=panel)
    run_w = _run_button_width(small_font)
    _draw_tab_strip(
        img,
        draw,
        open_tabs,
        active_file,
        small_font,
        sidebar_w,
        tabs_y0,
        VS_TAB_H,
        WIDTH - sidebar_w - run_w - 24,
        panel,
        muted,
        accent,
        ACTIVE_ROW,
    )
    _draw_run_button(img, WIDTH - VS_PAD, tabs_y0, VS_TAB_H, green, run_pressed)
    if badge:
        _draw_badge(
            draw,
            WIDTH - VS_PAD - _run_button_width(small_font) - 14,
            tabs_y0,
            VS_TAB_H,
            small_font,
            badge,
            green,
        )
    draw.line(
        [(sidebar_w, tabs_y0 + VS_TAB_H), (WIDTH, tabs_y0 + VS_TAB_H)], fill=CELL_BORDER, width=1
    )

    # ---- breadcrumb (enclosing class/def) ----
    draw.rectangle([(sidebar_w, bc_y0), (WIDTH, bc_y0 + VS_BREADCRUMB_H)], fill=bg)
    if active_file:
        chain = _scope_chain(active_source, max(1, _line_count(active_source)), active_file)
        crumb_x = sidebar_w + 16
        _paste_file_icon(img, crumb_x, bc_y0 + (VS_BREADCRUMB_H - ICON_W) // 2, active_file)
        crumb_x += ICON_W + 8
        crumb = " › ".join(list(active_file.split("/")) + list(chain))
        crumb = _truncate_left(crumb, tiny_font, WIDTH - crumb_x - 16)
        draw.text((crumb_x, bc_y0 + 7), crumb, fill=muted, font=tiny_font)
    draw.line([(sidebar_w, editor_y0), (WIDTH, editor_y0)], fill=CELL_BORDER, width=1)

    # ---- editor pane ----
    box_x0, box_x1 = sidebar_w + VS_PAD, WIDTH - VS_PAD
    gutter_w = int(code_font.getlength("000") + 10)
    text_x0 = box_x0 + CELL_PAD_X + gutter_w + 8
    text_x1 = box_x1 - CELL_PAD_X - 8
    wrap_w = _editor_wrap_chars_for(code_font, text_x0, text_x1)
    if active_file or tabs is None:  # nothing open: an empty editor, no gutter
        _draw_code_in_cell(
            draw,
            active_source,
            cursor,
            (box_x0, editor_y0, box_x1, editor_y1),
            code_font,
            line_h,
            wrap_w=wrap_w,
            active=True,
            text_color=text_color,
            muted=muted,
            accent=accent,
            min_y=editor_y0,
            max_y=editor_y1,
            filename=active_file or "",
        )

    # ---- terminal panel ----
    if not show_terminal:
        return img
    draw.rectangle([(sidebar_w, editor_y1), (WIDTH, HEIGHT)], fill=TERM_BG)
    draw.line([(sidebar_w, editor_y1), (WIDTH, editor_y1)], fill=CELL_BORDER, width=1)
    draw.text((sidebar_w + VS_PAD, editor_y1 + 8), "TERMINAL", fill=muted, font=tiny_font)
    term_top = editor_y1 + VS_TERMINAL_HEADER_H
    term_col = term_font.getlength("0") if hasattr(term_font, "getlength") else 11.0
    wrapped = wrap_terminal_lines(
        list(terminal_lines or []),
        width=max(20, int((WIDTH - sidebar_w - VS_PAD * 2) / term_col)),
        max_rows=max(1, (HEIGHT - term_top - _vs_bottom_pad()) // term_line_h),
    )
    ty = term_top
    for text, is_cmd in wrapped:
        fill = green if is_cmd else ((STATUS_COLORS and _status_color(text)) or text_color)
        draw.text((sidebar_w + VS_PAD, ty), _drawable(text, term_font), fill=fill, font=term_font)
        ty += term_line_h
    if term_cursor:
        # A block cursor after the last line, where the next key lands.
        last = _drawable(wrapped[-1][0], term_font) if wrapped else ""
        cx = sidebar_w + VS_PAD + int(term_font.getlength(last))
        cy = (ty - term_line_h) if wrapped else term_top
        draw.rectangle(
            [(cx + 2, cy + 3), (cx + 2 + int(term_col), cy + term_line_h - 5)], fill=text_color
        )

    return img


def frame_from_state(
    title,
    files,
    active_file,
    terminal_lines=None,
    cursor="",
    focus=None,
    run_pressed=False,
    cells=None,
    ide=DEFAULT_IDE,
    chrome=None,
    term_cursor=False,
    tabs=None,
    fresh=None,
):
    """Single JSON cache key covering every parameter. `chrome` is
    (show_terminal, badge) from script_model.terminal_plan, or None for the
    classic always-on terminal."""
    # Normalize types MoviePy/numpy sometimes inject (bool_, int64, …)
    # so the JSON cache key always serializes cleanly.
    if focus is not None:
        focus = [int(focus[0]), int(focus[1])]
    state = {
        "title": title,
        "files": files,
        "active_file": active_file,
        "terminal_lines": terminal_lines or [],
        "cursor": cursor,
        "focus": focus,
        "run_pressed": bool(run_pressed),
        "cells": cells,
        "ide": ide,
    }
    if chrome is not None:
        state["chrome"] = [bool(chrome[0]), str(chrome[1])]
    # Only when set, so every older frame keeps its cache key.
    if term_cursor:
        state["term_cursor"] = True
    if tabs is not None:  # files open as tabs; None means every file
        state["tabs"] = list(tabs)
    if fresh:  # files a command just created, marked in the explorer
        state["fresh"] = sorted(fresh)
    key = json.dumps(state, sort_keys=True, ensure_ascii=False)
    return _render_ide_cached(key)


@lru_cache(maxsize=512)
def _render_ide_cached(state_key):
    state = json.loads(state_key)
    focus = state["focus"]
    if state.get("ide") == "vscode":
        show_terminal, badge = state.get("chrome") or (True, "")
        img = render_ide_image_vscode(
            state["title"],
            state["files"],
            state["active_file"],
            state.get("terminal_lines") or [],
            state.get("cursor") or "",
            focus=tuple(focus) if focus else None,
            run_pressed=state.get("run_pressed", False),
            show_terminal=show_terminal,
            badge=badge,
            term_cursor=bool(state.get("term_cursor")),
            tabs=state.get("tabs"),
            fresh=state.get("fresh"),
        )
    else:
        img = render_ide_image(
            state["title"],
            state["files"],
            state["active_file"],
            state.get("terminal_lines") or [],
            state.get("cursor") or "",
            focus=tuple(focus) if focus else None,
            run_pressed=state.get("run_pressed", False),
            cells=state.get("cells"),
        )
    # asarray, not array: np.array() adds a second full-frame copy on top of
    # PIL's own tobytes() pack — ~3ms per 1920x1080 frame, 16% of frame time,
    # for bytes that are already fresh. The result is read-only, which is what
    # we want: this function is lru_cached, so every caller shares one array
    # and a mutation would silently poison the cache for later frames.
    return np.asarray(img)


def snap_duration(seconds, fps=FPS):
    """Snap a duration to a whole number of frames (reduces concat drift)."""
    seconds = float(seconds or 0.5)
    n_frames = max(1, round(seconds * fps))
    return n_frames / float(fps)


def _silence_audio(duration, fps=44100):
    """Stereo silent audio (matches tests/test_terminal_snapshot.py)."""
    dur = max(1.0 / fps, float(duration or 0))
    return AudioClip(lambda t: [0, 0], duration=dur, fps=fps)


def _pad_video_to(video_clip, target):
    """Hold the last frame so video fills `target` seconds."""
    vdur = float(video_clip.duration or 0)
    if vdur >= target - 1e-3:
        return video_clip.with_duration(target).with_fps(FPS)
    if vdur <= 1e-6:
        # Empty / zero — solid last-ditch frame
        frame = frame_from_state("", {"": ""}, "", [])
        return VideoClip(lambda t, _f=frame: _f, duration=target).with_fps(FPS)
    last = video_clip.get_frame(max(0.0, vdur - 1.0 / FPS))
    pad = VideoClip(lambda t, _f=last: _f, duration=target - vdur).with_fps(FPS)
    return concatenate_videoclips([video_clip, pad]).with_duration(target).with_fps(FPS)


def sync_clip_to_audio(video_clip, audio_clip):
    """Attach voice to the video clip and lock both to the same duration.

    If the video wants to run longer than the TTS (slow typing), pad the
    audio with silence. If the TTS is longer, pad the video by holding the
    last frame. Per-step attachment avoids concat drift.
    """
    adur = float(audio_clip.duration or 0.5)
    vdur = float(video_clip.duration or adur)
    target = snap_duration(max(adur, vdur))

    video = _pad_video_to(video_clip, target)

    audio = audio_clip
    try:
        if adur > target + 1e-3:
            try:
                audio = audio_clip.subclipped(0, target)
            except Exception:
                audio = audio_clip.subclip(0, target)
        elif adur < target - 1e-3:
            audio = concatenate_audioclips([audio_clip, _silence_audio(target - adur)])
    except Exception:
        # If silence concat fails, fall back to audio-driven length
        target = snap_duration(adur)
        video = _pad_video_to(video_clip, target)
        audio = audio_clip

    return video.with_duration(target).with_fps(FPS).with_audio(audio)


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


def make_browser_clip(shots, url, audio_clip):
    """A `browser` step: its screenshots in a browser window, with the cursor
    and typing drawn over them (browser_view.py)."""
    duration = snap_duration(audio_clip.duration or 0.5)
    return VideoClip(browser_view.build(shots, url, duration), duration=duration).with_fps(FPS)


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

    from scribeo.manim_engine import (
        _cache_key,
        manim_available,
        render_manim_diagram,
        resolve_diagram,
    )

    if not manim_available():
        raise SystemExit("Manim is required for diagrams. Run: pip install manim")

    resolved = resolve_diagram(diagram)
    if not resolved:
        raise SystemExit(
            "Diagram needs nodes[] with Manim shapes "
            "(phone, load_balancer, server, servers, database, redis, dns, table, …)."
        )

    # Stash `reveal` in the resolved dict rather than threading a new argument
    # through the key, the scene builder and the prefetch: `_cache_key` hashes
    # this dict, so the prefetch and the real render key on it identically and
    # cannot warm one variant while the clip loop asks for the other. Only a
    # non-default value is stamped, so existing cached clips stay valid.
    resolved = dict(resolved)
    if str(reveal or "progressive") != "progressive":
        resolved["reveal"] = str(reveal)
    dtitle = resolved.get("title") or title
    key = _cache_key(resolved, dur, dtitle, FPS)
    out_mp4 = os.path.join(MANIM_CACHE_DIR, f"diagram_{key}.mp4")
    os.makedirs(os.path.dirname(out_mp4), exist_ok=True)
    ok = render_manim_diagram(
        resolved,
        duration=dur,
        out_mp4=out_mp4,
        title=dtitle,
        fps=FPS,
    )
    if not ok or not os.path.exists(out_mp4):
        raise SystemExit(f"Manim diagram render failed for: {dtitle}")
    return _load_manim_clip_exact(out_mp4, dur)


def make_manim_view_clip(kind, payload, audio_clip, title=""):
    """listing / whiteboard / math / slide — all rendered through Manim
    (manim_views.py) so they share the diagram views' visual language."""
    dur = snap_duration(audio_clip.duration or 0.5)
    from scribeo.manim_engine import manim_available
    from scribeo.manim_views import render_manim_view, require_math_backend

    if not manim_available():
        raise SystemExit("Manim is required for theory views. Run: pip install manim")
    if kind == "math":
        require_math_backend("math view")

    canonical_kind = "listing" if kind == "whiteboard" else kind
    key = json.dumps(
        {"kind": canonical_kind, "p": payload, "t": round(dur, 2), "title": title, "fps": FPS},
        sort_keys=True,
        ensure_ascii=False,
    )
    import hashlib

    key_hash = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    out_mp4 = os.path.join(MANIM_CACHE_DIR, f"view_{canonical_kind}_{key_hash}.mp4")
    os.makedirs(os.path.dirname(out_mp4), exist_ok=True)
    ok = render_manim_view(kind, payload or {}, dur, out_mp4, title=title, fps=FPS)
    if not ok or not os.path.exists(out_mp4):
        raise SystemExit(f"Manim {kind} render failed (title={title!r}).")
    return _load_manim_clip_exact(out_mp4, dur)


# ============================================================================
# TTS
# ============================================================================


def generate_voice_silent(out_path, duration=3.5, sample_rate=44100):
    """Generate a silent audio mp3 file for silent test videos."""
    import subprocess

    import soundfile as sf  # type: ignore[import-not-found]  # tts-local extra

    num_samples = max(1000, int(duration * sample_rate))
    silence = np.zeros((num_samples, 2), dtype=np.float32)
    temp_wav = out_path.rsplit(".", 1)[0] + ".tmp.wav"
    sf.write(temp_wav, silence, sample_rate)
    mp3_path = out_path.rsplit(".", 1)[0] + ".mp3"
    subprocess.run(
        ["ffmpeg", "-y", "-i", temp_wav, "-ar", "44100", "-b:a", "192k", mp3_path],
        capture_output=True,
        check=True,
    )
    if os.path.exists(temp_wav):
        os.remove(temp_wav)
    return mp3_path


def voice_ext(voice, language=None) -> str:
    """Audio container for a voice: .wav for Groq/Gemini, .mp3 for the rest.

    Routed through `speech.plan_voice` so the extension matches the provider
    that will actually speak. A script asking for `deepgram:` in a language
    Deepgram cannot serve is narrated by edge_tts, and its clip is an .mp3 —
    guessing from the authored spec alone would name it .wav and the muxer
    would look for a file nobody wrote.
    """
    plan = speech.plan_voice(str(voice), language)
    return ".wav" if plan.provider in ("groq", "gemini", "deepgram") else ".mp3"


def audio_path_for(assets_dir, index, voice, language=None) -> str:
    """The one place a step's narration filename is spelled.

    It used to be spelled in four: the prefetch and the duration probe passed
    `language` to `voice_ext`, the muxer and the clip worker did not. For a
    legacy script (`"voice": "bangla"`, `"language": "bn"`) those disagree —
    `plan_voice` reads a bare language name as a *provider* request only when
    no language field is present, so dropping the argument re-routed edge ->
    gemini and turned `.mp3` into `.wav`. The muxer then opened a `step_NNN.wav`
    this render never wrote and narrated the video with whatever an earlier
    render had left in the assets directory. Callers now derive the path here,
    once, and carry it — see `prefetch_all_voices`, whose return value is what
    the muxer actually reads.
    """
    return os.path.join(assets_dir, f"step_{index:03d}{voice_ext(voice, language)}")


def purge_stale_audio(assets_dir, keep) -> int:
    """Delete `step_*` clips in `assets_dir` that this render did not write.

    An assets directory is per script, but it is not per *render*: change a
    script's voice, language or step count and the previous render's clips stay
    behind under names the new one never touches. They are pure liability —
    nothing reuses a narration clip, every render regenerates every step — so
    the only thing they can do is get muxed in by mistake. Returns how many were
    removed.
    """
    keep = {os.path.normcase(os.path.abspath(p)) for p in keep}
    removed = 0
    for name in os.listdir(assets_dir):
        if not name.startswith("step_") or not name.endswith((".mp3", ".wav")):
            continue
        path = os.path.join(assets_dir, name)
        if os.path.normcase(os.path.abspath(path)) in keep:
            continue
        try:
            os.remove(path)
            removed += 1
        except OSError:
            pass  # locked by a player or another render; it stays unreferenced
    return removed


async def _edge_voice(text, edge_voice, out_path):
    communicate = edge_tts.Communicate(
        text, edge_voice, rate=TTS_RATE, pitch=TTS_PITCH, volume=TTS_VOLUME
    )
    await communicate.save(out_path)
    return out_path


async def generate_voice(text, voice, out_path, duration=3.5, language=None):
    """Narrate `text` with the provider `speech.plan_voice` selects.

    `language` defaults to English and falls back to English when unrecognised;
    a known language whose provider cannot speak it is narrated by edge_tts in
    that language rather than being read aloud in the wrong one. Any provider
    failure also falls back to edge_tts *in the script's language*, which is the
    bug this replaced: every fallback used to hardcode an English voice, so a
    Bangla course that hit a Gemini quota switched to an English narrator
    mid-render.
    """
    plan = speech.plan_voice(str(voice), language)
    if plan.note:
        print(f"  voice: {plan.note}")
    if plan.is_silent:
        return generate_voice_silent(out_path, duration=duration)

    # Every hosted provider degrades the same way: if the call fails for any
    # reason — quota exhausted on all keys, network, a bad voice name — the step
    # is narrated by edge_tts in the script's language rather than aborting a
    # render that is otherwise minutes from done.
    hosted = {
        "gemini": generate_voice_gemini,
        "deepgram": generate_voice_deepgram,
        "groq": generate_voice_groq,
        "kokoro": generate_voice_kokoro,
    }
    fn = hosted.get(plan.provider)
    if fn is not None:
        try:
            return fn(text, out_path, voice=plan.voice)
        except Exception as e:
            print(
                f"{plan.provider} TTS failed ({e}), falling back to edge_tts "
                f"({plan.fallback_voice})"
            )
            return await _edge_voice(text, plan.fallback_voice, out_path)

    return await _edge_voice(text, plan.voice or plan.fallback_voice, out_path)


def generate_voice_groq(text, out_path, voice="troy"):
    """Generate TTS using the Groq Orpheus API. Returns a wav file path.

    Key rotation works here exactly as it does for Gemini — see
    `speech.KeyRing` — so `GROQ_API_KEY` accepts a comma-separated list.
    """
    ring = speech.key_ring("groq")
    return ring.run(lambda api_key: _groq_tts_once(text, out_path, voice, api_key))


def _groq_tts_once(text, out_path, voice, api_key):
    """One Groq TTS attempt on one key. Raises so `KeyRing` can rotate."""
    from groq import Groq

    client = Groq(api_key=api_key)
    response = client.audio.speech.create(
        model="canopylabs/orpheus-v1-english",
        voice=voice,
        input=text,
        response_format="wav",
    )
    response.write_to_file(out_path)
    return out_path


def generate_voice_gemini(text, out_path, voice="Charon"):
    """Generate TTS using the Gemini API. Returns a wav file path.

    Rotates over however many keys the environment offers (see `speech.KeyRing`
    and `.env.example`). A course of ~50 scripts is thousands of calls, so a
    single key hitting its quota partway through is routine; a quota error moves
    to the next key, while any other error is raised at once rather than being
    replayed against every remaining key.
    """
    ring = speech.key_ring("gemini")
    return ring.run(lambda api_key: _gemini_tts_once(text, out_path, voice, api_key))


def _gemini_tts_once(text, out_path, voice, api_key):
    """One Gemini TTS attempt on one key. Raises so `KeyRing` can rotate."""
    from google import genai
    from google.genai import types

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

    all_audio = b""
    sample_rate = 24000
    bits_per_sample = 16

    for chunk in client.models.generate_content_stream(
        model=model,
        contents=contents,  # pyright: ignore[reportArgumentType]  # genai stub excludes list[Content]
        config=config,
    ):
        if chunk.parts is None:
            continue
        if chunk.parts[0].inline_data and chunk.parts[0].inline_data.data:
            inline_data = chunk.parts[0].inline_data
            data_buffer = inline_data.data
            mime_type = inline_data.mime_type
            if mime_type and "rate=" in mime_type:
                for param in mime_type.split(";"):
                    param = param.strip()
                    if param.lower().startswith("rate="):
                        try:
                            sample_rate = int(param.split("=", 1)[1])
                        except (ValueError, IndexError):
                            pass
            # A streamed part can carry no bytes at all; `+=` on None would
            # abort the whole voice mid-render. The empty-result case is caught
            # by the check below.
            if data_buffer:
                all_audio += data_buffer

    if not all_audio:
        raise RuntimeError("Gemini TTS returned no audio data")

    num_channels = 1
    data_size = len(all_audio)
    byte_rate = sample_rate * num_channels * bits_per_sample // 8
    block_align = num_channels * bits_per_sample // 8
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + data_size,
        b"WAVE",
        b"fmt ",
        16,
        1,
        num_channels,
        sample_rate,
        byte_rate,
        block_align,
        bits_per_sample,
        b"data",
        data_size,
    )

    with open(out_path, "wb") as f:
        f.write(header + all_audio)
    return out_path


def generate_voice_deepgram(text, out_path, voice="aura-2-odysseus-en"):
    """Generate TTS using Deepgram API. Returns mp3 file path.

    Key rotation works here as it does for Gemini — see `speech.KeyRing` — so
    `DEEPGRAM_API_KEY` accepts a comma-separated list. Deepgram reports a quota
    as an HTTP status rather than an exception, and `_deepgram_tts_once` puts
    that status into the error text, which is what `speech.is_rate_limited`
    reads to decide whether rotating is worth it.
    """
    ring = speech.key_ring("deepgram")
    return ring.run(lambda api_key: _deepgram_tts_once(text, out_path, voice, api_key))


def _deepgram_tts_once(text, out_path, voice, api_key):
    """One Deepgram TTS attempt on one key. Raises so `KeyRing` can rotate."""
    import subprocess

    import requests

    # WAV, not Deepgram's default 48 kbps MP3: the MP3 sounded crunchy, and on
    # ~1 clip in 10 the final word ran right up to the last sample, so the
    # muxer's frame snapping chopped its tail ("voice breaks / gets cut").
    url = (
        f"https://api.deepgram.com/v1/speak?model={voice}"
        "&encoding=linear16&container=wav&sample_rate=24000"
    )
    headers = {
        "Authorization": f"Token {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
    }

    resp = requests.post(url, headers=headers, json=payload, stream=True)
    if resp.status_code != 200:
        raise RuntimeError(f"Deepgram API error {resp.status_code}: {resp.text[:200]}")

    raw_path = out_path + ".raw.wav"
    with open(raw_path, "wb") as f:
        for chunk in resp.iter_content(chunk_size=4096):
            if chunk:
                f.write(chunk)
    # A short silent tail so the last word always decays fully before the
    # next step's clip (and frame snapping only ever trims silence).
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            raw_path,
            "-af",
            f"apad=pad_dur={DEEPGRAM_TAIL_PAD}",
            "-ar",
            "24000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            out_path,
        ],
        check=True,
    )
    os.remove(raw_path)
    return out_path


DEEPGRAM_TAIL_PAD = 0.3


_KOKORO_PIPELINE = None


def _get_kokoro_pipeline():
    global _KOKORO_PIPELINE
    if _KOKORO_PIPELINE is None:
        from kokoro import KPipeline  # type: ignore[import-not-found]  # tts-local extra

        _KOKORO_PIPELINE = KPipeline(lang_code="a")
    return _KOKORO_PIPELINE


def _normalize_tts_text(text: str) -> str:
    """Expand code terms and abbreviations that trip Kokoro/Misaki G2P."""
    replacements = {
        r"\bdataclass\b": "data class",
        r"\bdataclasses\b": "data classes",
        r"\bdefaultdict\b": "default dictionary",
        r"\bdict\b": "dictionary",
        r"\bdicts\b": "dictionaries",
        r"\bitertools\b": "eye ter tools",
        r"\bfunctools\b": "function tools",
        r"\basyncio\b": "async I O",
        r"\blru_cache\b": "L R U cache",
        r"\bkwargs\b": "kay-wargs",
        r"\blen\b": "length",
        r"\bstr\b": "string",
        r"\bint\b": "integer",
        r"\bbool\b": "boolean",
        r"\b__init__\b": "dunder init",
        r"\b__repr__\b": "dunder repper",
        r"\b__str__\b": "dunder string",
        r"\benum\b": "E-num",
        r"\benums\b": "E-nums",
    }
    for pat, rep in replacements.items():
        text = re.sub(pat, rep, text, flags=re.IGNORECASE)
    return text


def generate_voice_kokoro(text, out_path, voice="af_heart"):
    """Generate TTS using local Kokoro TTS. Returns mp3 file path."""
    import subprocess

    import numpy as np
    import soundfile as sf  # type: ignore[import-not-found]  # tts-local extra

    pipeline = _get_kokoro_pipeline()
    text = _normalize_tts_text(text)
    temp_wav = out_path + ".tmp.wav"

    audio_chunks = []
    try:
        for _gs, _ps, audio in pipeline(text, voice=voice):
            audio_chunks.append(audio)
    except Exception as e:
        print(f"Kokoro pipeline direct fallback ({e}), trying sentence splitting")
        sentences = [
            s.strip() for s in text.replace("!", ".").replace("?", ".").split(".") if s.strip()
        ]
        for s in sentences:
            try:
                for _gs, _ps, audio in pipeline(s, voice=voice):
                    audio_chunks.append(audio)
            except Exception:
                continue

    if not audio_chunks:
        # Ultimate fallback: use empty audio
        full_audio = np.zeros(24000, dtype=np.float32)
    else:
        full_audio = np.concatenate(audio_chunks)

    sf.write(temp_wav, full_audio, 24000)

    mp3_path = out_path.rsplit(".", 1)[0] + ".mp3"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-i",
            temp_wav,
            "-af",
            "atempo=0.92",
            "-ar",
            "44100",
            "-b:a",
            "192k",
            mp3_path,
        ],
        capture_output=True,
        check=True,
    )
    if os.path.exists(temp_wav):
        os.remove(temp_wav)
    return mp3_path


async def prefetch_all_voices(steps, voice, assets_dir="assets", language=None):
    """Generate every step's TTS in parallel (same files/quality as sequential).

    `language` rides along so a provider failure mid-render falls back to
    edge_tts *in the script's language* rather than in English.
    """
    os.makedirs(assets_dir, exist_ok=True)
    sem = asyncio.Semaphore(8)  # cap concurrent Edge TTS connections

    async def one(i, step):
        path = audio_path_for(assets_dir, i, voice, language)
        say = (step.get("say") or "").strip() or " "
        dur = float(step.get("duration", 0))
        if dur <= 0:
            dur = max(3.0, min(10.0, len(say or step.get("add", "") or "     ") / 14.0))
        async with sem:
            await generate_voice(say, voice, path, duration=dur, language=language)
        return path

    paths = await asyncio.gather(*[one(i, s) for i, s in enumerate(steps)])
    print(f"Prefetched {len(paths)} voice clips in parallel.")
    return list(paths)


DEFAULT_DIAGRAM_TITLE = "Architecture"


#: Cap on concurrent Manim processes during the view prefetch. Each one holds a
#: full Manim import and an ffmpeg encode, so past a handful they contend for
#: the same cores and the wall clock stops improving.
VIEW_PREFETCH_WORKERS = int(os.environ.get("SYNC_VIDEO_VIEW_WORKERS") or 0)


def _view_prefetch_workers(n_jobs: int) -> int:
    """How many processes to warm the view cache with.

    PROCESSES, not threads, and that distinction is load-bearing: Manim's
    `tempconfig` mutates process-global config, so two scenes rendering
    concurrently in one process corrupt each other (verified — one job silently
    produced no output while the other succeeded). A separate process has its
    own config and its own Manim import, so it is safe where a thread is not.
    Set SYNC_VIDEO_VIEW_WORKERS=1 to force the serial path.
    """
    if VIEW_PREFETCH_WORKERS:
        return max(1, min(VIEW_PREFETCH_WORKERS, n_jobs))
    if n_jobs < 2:
        return 1
    # Each worker pays a one-off Manim import, so a short job list is not worth
    # spreading thin. The cap of 4 is measured, not guessed: on a 12-core box,
    # 20 diagram jobs took 63s serial, 43s on 4 workers, and got WORSE at 6 (56s)
    # and 8 (54s) — Manim's own ffmpeg encode is threaded, so more workers just
    # oversubscribe the same cores.
    return max(1, min(4, (os.cpu_count() or 2) // 2, n_jobs))


def _render_view_job(job):
    """Render one prefetch job in this process. Must stay module level and
    picklable — ProcessPoolExecutor uses spawn on Windows."""
    kind, payload, title, dur, i = job
    from scribeo.manim_engine import render_manim_diagram
    from scribeo.manim_views import render_manim_view

    tmp_out = os.path.join(MANIM_CACHE_DIR, f"_prefetch_tmp_{i}.mp4")
    try:
        if kind == "diagram":
            success = render_manim_diagram(payload, dur, tmp_out, title=title, fps=FPS)
        else:
            success = render_manim_view(kind, payload, dur, tmp_out, title=title, fps=FPS)
        return (i, kind, bool(success), "")
    except Exception as exc:
        return (i, kind, False, str(exc))
    finally:
        try:
            os.remove(tmp_out)
        except OSError:
            pass


def _prefetch_views_parallel(jobs, workers):
    """Warm the view cache across processes. Falls back to serial on failure."""
    from concurrent.futures import ProcessPoolExecutor

    ok = 0
    failures = []
    try:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for i, kind, success, msg in pool.map(_render_view_job, jobs):
                if success:
                    ok += 1
                else:
                    failures.append((i, kind, msg or "render returned False"))
    except Exception as exc:
        # A pool that cannot start (sandboxing, frozen interpreter) must not
        # cost the render; the cache is just cold and the clip loop rebuilds.
        print(f"[view prefetch] parallel prefetch unavailable ({exc}); serial")
        for job in jobs:
            i, kind, success, msg = _render_view_job(job)
            if success:
                ok += 1
            else:
                failures.append((i, kind, msg or "render returned False"))
    return ok, failures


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
    from scribeo.manim_engine import manim_available, render_manim_diagram, resolve_diagram
    from scribeo.manim_views import render_manim_view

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
            resolved = dict(resolved)
            step_reveal = str(step.get("reveal") or "progressive")
            if step_reveal != "progressive":
                resolved["reveal"] = step_reveal
            title = resolved.get("title") or DEFAULT_DIAGRAM_TITLE
            jobs.append(("diagram", resolved, title, dur, i))
        elif action == "math":
            math_spec = step.get("math") or {}
            title = (
                math_spec.get("caption") if isinstance(math_spec, dict) else None
            ) or "Equation"
            jobs.append(("math", math_spec, title, dur, i))
        elif action == "whiteboard":
            wb = dict(step.get("whiteboard") or {})
            if "reveal" in step and "reveal" not in wb:
                wb["reveal"] = step["reveal"]
            jobs.append(("whiteboard", wb, "Derivation", dur, i))
        elif action == "listing":
            listing = dict(step.get("listing") or {})
            if "reveal" in step and "reveal" not in listing:
                listing["reveal"] = step["reveal"]
            jobs.append(("listing", listing, "Code", dur, i))
        else:  # slide
            slide = dict(step.get("slide") or {})
            if "reveal" in step and "reveal" not in slide:
                slide["reveal"] = step["reveal"]
            jobs.append(("slide", slide, slide.get("title") or "", dur, i))

    if not jobs:
        return

    workers = _view_prefetch_workers(len(jobs))
    if workers > 1:
        ok, failures = _prefetch_views_parallel(jobs, workers)
        for i, kind, msg in failures:
            print(f"[view prefetch] step {i} ({kind}): {msg}")
        print(f"Prefetched {ok}/{len(jobs)} Manim views across {workers} processes.")
        return

    ok = 0
    for kind, payload, title, dur, i in jobs:
        tmp_out = os.path.join(MANIM_CACHE_DIR, f"_prefetch_tmp_{i}.mp4")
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


def _notebook_cell_add(add_code, active_cell_code):
    """Map file `add` text onto the notebook cell body.

    Scripts often prefix the next problem with ``\\n`` so the on-disk file keeps
    a blank line between sections. After a ``run``, the notebook starts a fresh
    cell — that separator would become blank line 1 and misalign highlight
    line numbers (duplicate painted lines). Strip leading newlines only when
    the cell is empty. The full ``add`` (with separator) still goes to ``files``.
    """
    add_code = add_code or ""
    if not (active_cell_code or "").strip():
        return add_code.lstrip("\n")
    return add_code


def _notebook_view(
    completed_cells, active_code, cursor="", running=False, exec_n=None, output=None
):
    """Build the cells list shown on screen for a given notebook moment."""
    cells = [dict(c) for c in completed_cells]
    # Show an open input cell when typing, or when run has an output, or empty book.
    show_active = bool(active_code) or bool(cursor) or output is not None or not cells
    if show_active:
        cells.append(
            {
                "code": active_code or "",
                "output": output,
                "n": exec_n,
                "active": True,
                "cursor": cursor or "",
            }
        )
    return cells


def make_type_clip(
    title,
    files,
    active_file,
    terminal_lines,
    add_code,
    audio_clip,
    focus=None,
    completed_cells=None,
    active_code="",
    ide=DEFAULT_IDE,
    chrome=None,
    tabs=None,
    file_add=None,
):
    """Type `add_code` into the CURRENT notebook cell (not the whole file view).

    `file_add` is the step's full `add` for the file view when it differs from
    the cell text: `_notebook_cell_add` drops a leading blank-line separator for
    a fresh notebook cell (after a run), but the file keeps it. The editor shows
    that separator from the first frame; before, it was typed without it and the
    blank line popped in only when the next step began, shifting the code down.

    `completed_cells` are prior problems already run (each with its own Out[]).
    `active_code` is whatever is already in this cell before this type step.

    Talk + code stay in one window: keys move for nearly the full TTS length so
    the voice is not talking over a finished, frozen editor. Short voice + long
    code extends the clip (silence after speech) rather than flashing text.
    """
    audio_dur = snap_duration(audio_clip.duration or 0.5)
    files_snapshot = dict(files)
    base_file = files_snapshot[active_file]
    base_active = active_code or ""
    new_len = len(add_code)
    completed_snap = [dict(c) for c in (completed_cells or [])]
    file_lead = ""
    if file_add and file_add != add_code and file_add.endswith(add_code):
        file_lead = file_add[: len(file_add) - len(add_code)]

    # Typing pacing:
    # 1. Natural typing speed target: 24-38 chars/sec ("normal") or a steady
    #    18-24 chars/sec ("slow", the script's `"pace": "slow"`): realistic
    #    typing, linear, never stretched to fill the sentence (user, 2026-11-05:
    #    stretched typing at ~2 chars/sec "not like real").
    # 2. Leave comfortable reading hold after typing finishes before clip cut.
    slow = TYPE_PACE == "slow"
    HOLD_AFTER = max(0.50, min(1.20, audio_dur * 0.18))
    MIN_TYPE_WINDOW = 0.80
    natural_cps, max_cps = (18.0, 24.0) if slow else (24.0, 38.0)

    if new_len <= 0:
        type_window = 0.0
        duration = audio_dur
    else:
        # Available room while narrator is speaking
        room = max(MIN_TYPE_WINDOW, audio_dur - HOLD_AFTER)
        # Natural typing time at ~24 chars/sec
        natural_time = new_len / natural_cps
        # Fit smoothly inside available room without sluggish stretching
        type_window = min(room, max(natural_time, MIN_TYPE_WINDOW))
        # Cap max typing speed for long blocks
        min_window = new_len / max_cps
        type_window = max(type_window, min_window)
        duration = snap_duration(max(audio_dur, type_window + HOLD_AFTER))

    def chars_at(t: float) -> int:
        """Smooth char progress over the whole voice window (not line jumps)."""
        if new_len == 0 or type_window <= 0:
            return new_len
        if t >= type_window:
            return new_len
        # Ease-in slightly so the first moments lag with speech, not ahead.
        p = max(0.0, min(1.0, t / type_window))
        # Gentle ease-out: more characters mid-speech, settle at the end.
        # Slow pace stays linear: smoothstep's mid-block burst is 1.5x speed.
        if not slow:
            p = p * p * (3.0 - 2.0 * p)  # smoothstep
        return min(new_len, int(p * new_len + 1e-6))

    def make_frame(t):
        chars = chars_at(t)
        partial = add_code[:chars]
        if chars < new_len:
            cursor = "_" if int(t * 2) % 2 == 0 else " "
        else:
            cursor = ""
        snap = dict(files_snapshot)
        snap[active_file] = base_file + file_lead + partial
        cells = _notebook_view(completed_snap, base_active + partial, cursor=cursor)
        return frame_from_state(
            title,
            snap,
            active_file,
            terminal_lines if ide == "vscode" else [],
            cursor=cursor,
            focus=focus,
            cells=cells,
            ide=ide,
            chrome=chrome,
            tabs=tabs,
        )

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_hold_clip(
    title,
    files,
    active_file,
    terminal_lines,
    audio_clip,
    focus=None,
    completed_cells=None,
    active_code="",
    ide=DEFAULT_IDE,
    chrome=None,
    tabs=None,
):
    duration = snap_duration(audio_clip.duration or 0.5)
    cells = _notebook_view(completed_cells or [], active_code if active_code is not None else "")
    frame = frame_from_state(
        title,
        dict(files),
        active_file,
        list(terminal_lines or []),
        focus=focus,
        cells=cells,
        ide=ide,
        chrome=chrome,
        tabs=tabs,
    )

    def make_frame(_t):
        return frame

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


def make_run_clip(
    title,
    files,
    active_file,
    terminal_before,
    cmd,
    output,
    audio_clip,
    focus=None,
    completed_cells=None,
    active_code="",
    exec_n=1,
    ide=DEFAULT_IDE,
    chrome=None,
    label_after="",
    prompt_after=True,
    tabs=None,
    files_after=None,
):
    """Run a command. In a notebook, Out[n] appears at once. In VS Code the
    command is typed at the prompt like a person would, Enter, its output
    streams in, and a fresh prompt comes back (`prompt_after=False` while a
    dev server keeps the terminal). Files the command wrote (`files_after`)
    reach the explorer when it finishes, marked as new, not before."""
    duration = snap_duration(audio_clip.duration or 0.5)
    files_snapshot = dict(files)
    cell_out = output if output is not None else ""

    if ide == "vscode" and cmd:
        frame_at, done = _terminal_timeline(
            list(terminal_before or []),
            cmd,
            cell_out,
            duration,
            label_after=label_after,
            prompt_after=prompt_after,
        )
        after = dict(files_after) if files_after is not None else files_snapshot
        fresh = sorted(set(after) - set(files_snapshot))

        def make_terminal_frame(t):
            lines, show_cursor = frame_at(float(t))
            finished = float(t) >= done
            return frame_from_state(
                title,
                after if finished else files_snapshot,
                active_file,
                lines,
                focus=focus,
                ide=ide,
                chrome=chrome,
                term_cursor=show_cursor,
                tabs=tabs,
                fresh=fresh if finished else None,
            )

        return VideoClip(make_terminal_frame, duration=duration).with_fps(FPS)

    completed_snap = [dict(c) for c in (completed_cells or [])]
    # Instant result — cell already has its Out[] for the whole clip.
    cells = _notebook_view(
        completed_snap,
        active_code or "",
        exec_n=exec_n,
        output=cell_out,
    )
    term_after = list(terminal_before or [])
    if ide == "vscode":
        term_after.extend((cell_out or "").splitlines())
        term_after = term_after[-TERM_ROWS_DEFAULT:]

    # Brief Run-button flash only (≤0.15s), output is already visible.
    flash_end = min(0.12, duration * 0.15)

    def make_frame(t):
        pressed = bool(float(t) < flash_end)
        return frame_from_state(
            title,
            files_snapshot,
            active_file,
            term_after if ide == "vscode" else [],
            focus=focus,
            run_pressed=pressed,
            cells=cells,
            ide=ide,
            chrome=chrome,
        )

    return VideoClip(make_frame, duration=duration).with_fps(FPS)


#: Terminal pacing. A person types a command at ~20 keys/s, pauses, hits
#: Enter; output then arrives line by line, quickly — but never so slowly that
#: the narration ends before the result is on screen.
TERM_TYPE_CPS = 20.0
TERM_PROMPT_WAIT = 0.35  # cursor blinks at the empty prompt before typing
TERM_ENTER_PAUSE = 0.25  # finished line, then Enter
TERM_LINE_GAP = 0.06  # between output lines


def _terminal_timeline(before, cmd, output, duration, *, label_after="", prompt_after=True):
    """Frame state for a typed command: (t -> (terminal lines, cursor shown),
    the time its output is complete)."""
    history = list(before)
    if history and _is_idle_prompt(history[-1]):
        history.pop()
    if _is_rerun(history, cmd):
        history = []
    label = getattr(cmd, "label", "")
    prompt = getattr(cmd, "prompt", "")
    prefix = f"{prompt} " if prompt else _prompt_line("", label)
    text = str(cmd)
    out_lines = (output or "").splitlines()
    rows = _vs_terminal_rows()

    # `^C` is one keystroke, not something typed; it lands on the server's log.
    typed = text != "^C"
    wait = TERM_PROMPT_WAIT if typed else 0.15
    type_window = min(len(text) / TERM_TYPE_CPS, max(0.4, duration * 0.35)) if typed else 0.0
    keys = _key_times(text, type_window) if typed else []
    enter = wait + type_window + (TERM_ENTER_PAUSE if typed else 0.0)
    first = enter + 0.15
    gap = TERM_LINE_GAP
    if out_lines:
        gap = min(gap, max(0.01, duration * 0.3 - 0.15) / len(out_lines))
    done = first + gap * max(0, len(out_lines) - 1)
    after = _prompt_line("", label_after if label_after else label)

    def blink(t):
        return int(t * 2.2) % 2 == 0

    def frame_at(t):
        if t < enter:
            if t < wait:
                shown = 0
                cursor = blink(t)
            else:
                shown = bisect.bisect_right(keys, t - wait) if typed else len(text)
                cursor = True
            line = prefix + text[:shown] if typed else text
            return ([*history, line])[-rows:], cursor
        lines = [*history, _prompt_line(cmd, label) if typed else text]
        if t >= first and out_lines:
            lines += out_lines[: min(len(out_lines), int((t - first) / gap) + 1)]
        if t >= done + 0.1 and prompt_after:
            return ([*lines, after])[-rows:], blink(t - done)
        return lines[-rows:], False

    return frame_at, done


# ============================================================================
# Main pipeline
# ============================================================================


def main():
    # Paths: everything lives under projects/<slug>/ — see paths.py. Naming the
    # script is enough; its video and assets directory are derived from it.
    script_arg = os.environ.get("SYNC_VIDEO_SCRIPT")
    out_arg = os.environ.get("SYNC_VIDEO_OUT")
    assets_arg = os.environ.get("SYNC_VIDEO_ASSETS")

    # CLI overrides: [<slug>/<stem> | *.json] [*.mp4] / --script / --out
    positional = [a for a in sys.argv[1:] if not a.startswith("-")]
    for a in positional:
        if a.endswith(".mp4"):
            out_arg = a
        else:
            script_arg = a

    for i, a in enumerate(sys.argv[1:]):
        if a in ("--out", "-o") and i + 1 < len(sys.argv) - 1:
            out_arg = sys.argv[i + 2]
        elif a in ("--script", "-s", "--project", "-p") and i + 1 < len(sys.argv) - 1:
            script_arg = sys.argv[i + 2]

    script_path, out_path, assets_dir = paths.resolve(script_arg, out_arg, assets_arg)
    if not script_path.exists():
        known = ", ".join(p.slug for p in paths.list_projects()) or "(none yet)"
        raise SystemExit(
            f"Script not found: {script_path}\n"
            f"Pass a script as <project-slug>/<script-stem>. Projects: {known}"
        )
    script_path, out_path, assets_dir = str(script_path), str(out_path), str(assets_dir)

    os.makedirs(assets_dir, exist_ok=True)
    paths.ensure_caches()

    with open(script_path, encoding="utf-8") as f:
        data = normalize_script(json.load(f))

    title = data.get("title", "AI Tutorial")
    # Only the files that already have a body are on screen at frame one; the
    # empty declarations appear at the step that creates or opens them. Same
    # rule the validator replays — see `script_model.workspace_seed`.
    files = sm.workspace_seed(data)
    active_file = data["active_file"]
    terminal_lines = []
    # Notebook state: each type/create grows the active cell; each run freezes
    # that cell with its own Out[] delta and starts a fresh cell for the next
    # problem so learners see one problem → one output block.
    completed_cells = []  # [{code, output, n, active:False}, ...]
    active_cell_code = ""
    prev_full_output = ""
    next_exec = 1
    # Resolve the narration language and provider once, here, and pass the
    # concrete spec downstream. Everything after this point — the clip-task
    # tuples, `voice_ext`, the muxer — sees a spec that is already routed, so
    # the audio filenames and the files TTS actually writes cannot disagree.
    plan = speech.plan_voice(data.get("voice", DEFAULT_VOICE), data.get("language"))
    voice = plan.spec
    language = plan.language.code
    ide = data.get("ide", DEFAULT_IDE)
    steps = data.get("steps", [])
    global TYPE_PACE
    TYPE_PACE = (data.get("pace") or "normal").strip().lower()

    if not steps:
        raise SystemExit(f"{script_path} has no steps.")
    global STATUS_COLORS
    STATUS_COLORS = sm.uses_workspace(data) or any(
        languages.is_tool_command(s.get("cmd") or "") for s in steps if s.get("action") == "run"
    )

    print(f"Script:  {script_path}")
    print(f"Output:  {out_path}")
    print(f"Assets:  {assets_dir}")
    print(f"IDE:     {ide}")
    print(f"Voice:   {voice} ({plan.language.name})")
    if plan.note:
        print(f"         note: {plan.note}")
    print(f"Workers: {NUM_WORKERS}")
    print(f"GPU:     {'Enabled' if USE_GPU and _check_gpu_available() else 'Disabled'}")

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
    # The prefetch's return value — not a second guess at the same filenames —
    # is what every later stage reads. See `audio_path_for`.
    audio_paths = asyncio.run(
        prefetch_all_voices(steps, voice, assets_dir=assets_dir, language=language)
    )
    missing = [p for p in audio_paths if not os.path.exists(p)]
    if missing:
        raise SystemExit(f"TTS produced no file for {len(missing)} step(s), first: {missing[0]}")
    stale = purge_stale_audio(assets_dir, audio_paths)
    if stale:
        print(f"Removed {stale} stale narration clip(s) from a previous render.")
    durations = []
    for path in audio_paths:
        try:
            durations.append(snap_duration(AudioFileClip(path).duration or 0.5))
        except Exception:
            durations.append(None)
    prefetch_all_views(steps, durations=durations)

    # Clip generation is serial. Frame rendering dominates it, and measurement
    # shows it cannot be moved off-thread or off-process at this frame size:
    #   - threads: 1.3x only. PIL holds the GIL through most of a frame (the
    #     cost is many small draw calls, not one long C call).
    #   - processes: 0.6x, i.e. SLOWER, and not because of worker startup
    #     (1.3s, amortized). A 1920x1080 RGB frame is 6.2 MB; shipping it back
    #     through pickle costs more than rendering it (~27ms vs ~12ms). Sending
    #     lossless PNG instead does not help either — the parent's decode is
    #     serial and as expensive as the render it replaced.
    # If you want this parallel, workers must never return pixels: each would
    # have to encode its own segment and the parent concatenate with stream
    # copy. That is a quality decision (per-segment rate control, forced
    # keyframes) and touches the per-clip audio attachment that exists to stop
    # voice drift — so it is deliberately not done here.
    print(f"Generating {len(steps)} clips...")

    # Prepare clip generation tasks
    clip_tasks = []
    # Files open as editor tabs: what the lesson created or opened. A file a
    # command wrote (`uv init`, `startproject`) is only in the explorer.
    opened: list[str] = list(files)
    # A script that opts into a persistent workspace gets one per pass; the
    # second pass replays the first from the run cache (see workspace.py).
    plan_ws = stacks.open_workspace(data)
    chrome_plan = sm.terminal_plan(data)  # None: classic always-on terminal
    prompt_labels: dict[int, str] = {}  # step index -> venv shown in the prompt
    after_labels: dict[int, str] = {}  # step index -> venv on the prompt that follows
    serve_cmd = ""  # the running server's command, for the port a request shows
    for i, step in enumerate(steps):
        action = step.get("action", "type")
        target = step.get("file") or active_file
        add_code = step.get("add", "")
        if action == "serve":
            serve_cmd = step.get("cmd", "").strip()
        cmd = sm.terminal_command(step, sm.serve_port(serve_cmd))
        if step.get("prompt"):
            cmd = _Cmd(cmd, prompt=step["prompt"].strip())
        output = step.get("output", "")

        # An IDE action is what brings its file into existence on screen; a
        # view step (slide/diagram/…) must not, or a `slide` before the first
        # `create` would open that file's tab early. Neither may a terminal
        # command: `uv init` makes main.py, the editor doesn't (as simulate()).
        terminal = action in sm.TERMINAL_ACTIONS
        if action in sm.CODE_ACTIONS and target and not (terminal and target not in files):
            files.setdefault(target, "")
            if not terminal and target not in opened:
                opened.append(target)

        # If switching to a new file/module, start a fresh notebook session
        if target and target in files and (action == "create" or target != active_file):
            files.setdefault(target, "")
            active_file = target
            completed_cells = []
            active_cell_code = ""
            prev_full_output = ""
            next_exec = 1

        clip_tasks.append(
            (
                step,
                dict(files),
                active_file,
                list(terminal_lines),
                list(completed_cells),
                active_cell_code,
                audio_paths[i],
                states,
                i,
                prev_full_output,
                next_exec,
                list(opened),
            )
        )

        # Update state for next step
        if action in ("create", "type") and add_code:
            cell_add = _notebook_cell_add(add_code, active_cell_code)
            files[active_file] = files.get(active_file, "") + add_code
            active_cell_code += cell_add
        elif action == "browser":
            if EXECUTE_RUN_STEPS:
                code_runner.run_step(step, files, code_runner.RunnerConfig(), workspace=plan_ws)
        elif action in sm.TERMINAL_ACTIONS:
            real_output = output
            # The prompt shows the venv that was active *before* this command:
            # `source .venv/bin/activate` itself still runs at a plain `$`.
            label = plan_ws.venv_label if plan_ws is not None else ""
            prompt_labels[i] = label
            if EXECUTE_RUN_STEPS and cmd:
                _show_execute_banner()
                result = code_runner.run_step(
                    step, files, code_runner.RunnerConfig(), workspace=plan_ws
                )
                if result.source in ("executed", "cached"):
                    real_output = code_runner.display_output(result)
                    files.update(result.files)  # what the command created, into the explorer
                else:
                    _note_execute_fallback(result, cmd)

            cell_output, full_output = _resolve_run_output(
                prev_full_output,
                real_output or "",
                output or "",
            )
            completed_cells.append(
                {
                    "code": active_cell_code,
                    "output": cell_output,
                    "n": next_exec,
                    "active": False,
                }
            )
            active_cell_code = ""
            next_exec += 1
            prev_full_output = full_output

            after_labels[i] = plan_ws.venv_label if plan_ws is not None else ""
            if ide == "vscode":
                # The same text the step's own clip shows (see the second pass),
                # so a server's timestamp doesn't change between two steps. A dev
                # server keeps the terminal: no prompt until it is stopped.
                _append_command(
                    terminal_lines,
                    cmd,
                    output or real_output,
                    label=label,
                    label_after=after_labels[i],
                    prompt_after=action != "serve" and not _is_session_step(step),
                    rows=_vs_terminal_rows(),
                )
            else:
                _append_command(terminal_lines, cmd, full_output, label=label, prompt_after=False)

    if plan_ws is not None:
        plan_ws.close()  # frees a server's port before the second pass starts its own

    # Generate clips sequentially (moviepy has thread locks that prevent multiprocessing)
    video_clips = []
    clip_ws = stacks.open_workspace(data)
    serve_cmd = ""
    for i, task in enumerate(clip_tasks):
        (
            step,
            files_state,
            active_file,
            terminal_lines,
            completed_cells,
            active_cell_code,
            audio_path,
            states,
            step_index,
            prev_full_output,
            exec_n,
            tabs,
        ) = task
        if ide != "vscode":
            tabs = None  # the notebook layout has no tab strip to keep apart
        step_chrome = chrome_plan[step_index] if chrome_plan is not None else None
        action = step.get("action", "type")

        print(f"Processing step {i + 1}/{len(clip_tasks)} [{action}]")

        # Deliberately outside the try below: that handler logs and moves on, so
        # a narration clip that failed to load would silently drop the step from
        # the video instead of stopping the render.
        audio = AudioFileClip(audio_path)

        try:
            focus = sm.resolve_focus(states[step_index]) if step_index < len(states) else None

            browser_clip = None
            if action == "browser" and EXECUTE_RUN_STEPS:
                result = code_runner.run_step(
                    step, files_state, code_runner.RunnerConfig(), workspace=clip_ws
                )
                if result.shots:
                    url = sm.request_url(step, sm.serve_port(serve_cmd)).split("://", 1)[-1]
                    browser_clip = make_browser_clip(list(result.shots), url, audio)
                else:
                    print(
                        f"  [browser] no screenshots ({result.source}: {result.reason or result.stderr.strip()})"
                        " — holding the editor instead",
                        file=sys.stderr,
                    )

            if browser_clip is not None:
                clip = browser_clip
            elif action == "browser":
                clip = make_hold_clip(
                    title,
                    files_state,
                    active_file,
                    terminal_lines,
                    audio,
                    completed_cells=completed_cells,
                    active_code=active_cell_code,
                    ide=ide,
                    chrome=step_chrome,
                    tabs=tabs,
                )
            elif action in VIEW_ACTIONS:
                reveal = step.get("reveal", "progressive")
                if action == "diagram":
                    diagram = step.get("diagram") or {}
                    dtitle = (
                        diagram.get("title") if isinstance(diagram, dict) else None
                    ) or DEFAULT_DIAGRAM_TITLE
                    clip = make_diagram_clip(diagram, audio, reveal, title=dtitle)
                elif action == "math":
                    math_spec = step.get("math") or {}
                    mtitle = (
                        math_spec.get("caption") if isinstance(math_spec, dict) else None
                    ) or "Equation"
                    clip = make_manim_view_clip("math", math_spec, audio, title=mtitle)
                elif action == "whiteboard":
                    wb = dict(step.get("whiteboard") or {})
                    if "reveal" in step and "reveal" not in wb:
                        wb["reveal"] = step["reveal"]
                    clip = make_manim_view_clip("whiteboard", wb, audio, title="Derivation")
                elif action == "listing":
                    listing = dict(step.get("listing") or {})
                    if "reveal" in step and "reveal" not in listing:
                        listing["reveal"] = step["reveal"]
                    clip = make_manim_view_clip("listing", listing, audio, title="Code")
                else:  # slide
                    slide = dict(step.get("slide") or {})
                    if "reveal" in step and "reveal" not in slide:
                        slide["reveal"] = step["reveal"]
                    stitle = slide.get("title") or ""
                    clip = make_manim_view_clip("slide", slide, audio, title=stitle)
            else:
                target = step.get("file") or active_file
                add_code = step.get("add", "")
                if action == "serve":
                    serve_cmd = step.get("cmd", "").strip()
                cmd = _Cmd(
                    sm.terminal_command(step, sm.serve_port(serve_cmd)),
                    prompt_labels.get(step_index, ""),
                    prompt=(step.get("prompt") or "").strip(),
                )
                output = step.get("output", "")

                if action == "open":
                    if target not in files_state:
                        files_state[target] = ""
                    clip = make_hold_clip(
                        title,
                        files_state,
                        target,
                        terminal_lines,
                        audio,
                        focus=focus,
                        completed_cells=completed_cells,
                        active_code=active_cell_code,
                        ide=ide,
                        chrome=step_chrome,
                        tabs=tabs,
                    )
                elif action == "create":
                    if target not in files_state:
                        files_state[target] = ""
                    if add_code:
                        cell_add = _notebook_cell_add(add_code, active_cell_code)
                        clip = make_type_clip(
                            title,
                            files_state,
                            target,
                            terminal_lines,
                            cell_add,
                            audio,
                            focus=focus,
                            completed_cells=completed_cells,
                            active_code=active_cell_code,
                            ide=ide,
                            chrome=step_chrome,
                            tabs=tabs,
                            file_add=add_code,
                        )
                    else:
                        clip = make_hold_clip(
                            title,
                            files_state,
                            target,
                            terminal_lines,
                            audio,
                            focus=focus,
                            completed_cells=completed_cells,
                            active_code=active_cell_code,
                            ide=ide,
                            chrome=step_chrome,
                            tabs=tabs,
                        )
                elif action in sm.TERMINAL_ACTIONS:
                    real_output = output
                    files_before = dict(files_state)
                    if EXECUTE_RUN_STEPS and cmd:
                        _show_execute_banner()
                        result = code_runner.run_step(
                            step,
                            files_state,
                            code_runner.RunnerConfig(),
                            workspace=clip_ws,
                        )
                        if result.source in ("executed", "cached"):
                            real_output = code_runner.display_output(result)
                            files_state.update(result.files)
                        else:
                            _note_execute_fallback(result, cmd)

                    cell_output, _ = _resolve_run_output(
                        prev_full_output,
                        real_output or "",
                        output or "",
                    )
                    if ide == "vscode":
                        # A terminal re-run prints everything again; only a
                        # notebook cell shows just what is new since the last run.
                        # The authored (validated) output wins, as in the history.
                        cell_output = output or real_output or ""
                    if not active_cell_code.strip():
                        active_cell_code = files_state.get(target, "")
                    clip = make_run_clip(
                        title,
                        files_before if ide == "vscode" else files_state,
                        target,
                        terminal_lines,
                        cmd,
                        cell_output,
                        audio,
                        focus=focus,
                        completed_cells=completed_cells,
                        active_code=active_cell_code,
                        exec_n=exec_n,
                        ide=ide,
                        chrome=step_chrome,
                        label_after=after_labels.get(step_index, ""),
                        prompt_after=action != "serve" and not _is_session_step(step),
                        tabs=tabs,
                        files_after=dict(files_state),
                    )
                else:  # type
                    if target not in files_state:
                        files_state[target] = ""
                    cell_add = _notebook_cell_add(add_code, active_cell_code)
                    clip = make_type_clip(
                        title,
                        files_state,
                        target,
                        terminal_lines,
                        cell_add,
                        audio,
                        focus=focus,
                        completed_cells=completed_cells,
                        active_code=active_cell_code,
                        ide=ide,
                        chrome=step_chrome,
                        tabs=tabs,
                        file_add=add_code,
                    )

            video_clips.append(sync_clip_to_audio(clip, audio))

        except Exception as e:
            print(f"  Error: {e}", file=sys.stderr)

    if clip_ws is not None:
        clip_ws.close()  # stops a server the script left running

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

    # Use GPU acceleration if available
    codec, extra_args = _get_ffmpeg_codec()
    threads = _get_ffmpeg_threads()

    print(f"Encoding with {codec} ({threads} threads)...")
    temp_audio = os.path.join(
        out_dir or ".",
        f".temp-audio-{os.path.splitext(os.path.basename(out_path))[0]}.m4a",
    )
    final_video.write_videofile(
        out_path,
        fps=FPS,
        codec=codec,
        audio_codec="aac",
        temp_audiofile=temp_audio,
        # Deliberately not remove_temp=True — see _drop_temp_audio.
        remove_temp=False,
        threads=threads,
        ffmpeg_params=extra_args,
    )
    _drop_temp_audio(temp_audio)
    print(f"Done! {out_path} created.")


if __name__ == "__main__":
    main()
