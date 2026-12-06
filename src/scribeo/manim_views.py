"""Manim renderers for whiteboard/listing/math/slide — unified with the IDE
look (warm charcoal bg, cream text, peach accents, Consolas mono). Previously
only `diagram` used Manim; math/whiteboard used PIL+matplotlib directly
(canvas.py) and `slide` had no renderer at all. This module reuses the
harness in manim_engine.render_scene_to_mp4.

Math text still comes from matplotlib **mathtext** (not Manim MathTex/Tex —
there is no LaTeX distribution on this machine, so MathTex/Tex cannot be used
at all). canvas.render_latex_to_image already implements mathtext rendering;
here we cache it to PNG and wrap it in a Manim ImageMobject so it animates
like everything else.
"""

from __future__ import annotations

import hashlib
import json
import os

from scribeo import boards, themes
from scribeo.canvas import (
    _sanitize_mathtext,
    looks_like_math,
    render_latex_to_image,
    resolve_math_reveal,
)
from scribeo.manim_engine import (
    _PX_KEY,
    ASSETS_MANIM_DIR,
    BG,
    FRAME_W,
    PALETTE,
    PIXEL_H,
    PIXEL_W,
    _color,
    _size,
    _text,
    _to_manim,
    manim_available,
)

TEX_CACHE_DIR = os.path.join(ASSETS_MANIM_DIR, "tex")
# v3: manim_engine PIXEL_W/PIXEL_H 1280x720 -> 1920x1080 changes final pixels
# for unchanged scene content, so old cache entries must not be reused.
# v4: slide view drops the "Notes" kicker label and the highlight footer
# pill — same payload, different pixels.
# v6: Centered chapter title cards + non-dimmed slide bullets.
# v7: math view drops its redundant "EQUATION" kicker.
# v8: listing/slide rows are centred in the body and a long line is fitted
# rather than running off the right edge; slide.highlight renders again (v4
# dropped it while scripts and the authoring guide kept advertising it).
# v9: top-align slide bullet lists below header; support reveal: "all" for instant reveal.
# v10: support 1-by-1 progressive reveal with top-aligned positioning.
# v11: larger slide bullet font size (30px) for improved readability.
# v12: one type scale for titles and bullets. Text wraps to the frame width
# instead of being squeezed per line, every bullet in a list shares one size,
# the list is fitted to the body height, and long titles wrap (no [:64] cut).
RENDERER_VERSION = 12


def _view_cache_key(kind: str, payload: dict, duration: float, title: str, fps: int) -> str:
    payload_json = json.dumps(
        {
            "v": RENDERER_VERSION,
            "kind": kind,
            "p": payload,
            "t": round(duration, 2),
            "title": title,
            "fps": fps,
            **({"px": _PX_KEY} if _PX_KEY else {}),
            # Empty for the default theme, so clips cached before themes stay valid.
            **themes.cache_tag(),
            **boards.cache_tag(),
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha1(payload_json.encode("utf-8")).hexdigest()[:16]


def _mathtex_png(latex: str, fontsize: int = 56, color_hex: str | None = None) -> str | None:
    """Cached matplotlib-mathtext render to a transparent PNG file path."""
    if color_hex is None:
        color_hex = PALETTE["ink"]
    key = hashlib.sha1(f"{latex}|{fontsize}|{color_hex}".encode()).hexdigest()[:16]
    os.makedirs(TEX_CACHE_DIR, exist_ok=True)
    path = os.path.join(TEX_CACHE_DIR, f"tex_{key}.png")
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return path
    hexs = color_hex.lstrip("#")
    color_rgb = tuple(int(hexs[i : i + 2], 16) for i in (0, 2, 4))
    result = render_latex_to_image(latex, fontsize=fontsize, color=color_rgb)
    if result is None:
        return None
    img, _w, _h = result
    img.save(path)
    return path


def require_math_backend(context: str = "") -> None:
    try:
        import matplotlib  # noqa: F401
    except ImportError as exc:
        raise SystemExit(
            "Math typesetting needs matplotlib (mathtext backend), which is not installed"
            f"{f' ({context})' if context else ''}. Run: pip install matplotlib"
        ) from exc


# ---------------------------------------------------------------------------
# Shared chrome + timing helpers
# ---------------------------------------------------------------------------

HEADER_BAR_H_PX = 88
MARGIN_PX = 80


def _add_chrome(scene_steps: list, mode_label: str, title: str) -> float:
    """Mode label + title, matching the diagram scene's chrome.

    There used to be a header-bar Rectangle here too, built with
    `fill_opacity=0.0` and never appended to `scene_steps` — invisible twice
    over. Removed rather than revived: the chrome has read as label + title in
    every rendered clip to date.

    Returns the y pixel where the header ends, so the body starts below a
    title that wrapped onto two lines.
    """
    if mode_label:
        mode_txt = _text(mode_label.upper(), font_size=16, color=_color("gray"))
        mode_txt.move_to(_to_manim(MARGIN_PX + 60, 26))
        mode_txt.align_to(_to_manim(MARGIN_PX, 26), direction=__import__("numpy").array([-1, 0, 0]))
        scene_steps.append(("write", mode_txt, 6.0))
    bottom_px = float(HEADER_BAR_H_PX)
    if title:
        # Wrap to the frame instead of the old unmeasured 34pt line cut at 64
        # chars, which ran off both edges on a long headline.
        max_w = _size(PIXEL_W - 2 * MARGIN_PX, 0)[0]
        size, lines = _fit_wrapped(title.upper(), TITLE_SIZES, max_w, max_lines=2)
        title_txt = _text_block(lines, size, _color("cyan"), center=True)
        if title_txt.width > max_w:
            title_txt.scale_to_fit_width(max_w)
        top_px = 42
        title_txt.move_to(_to_manim(PIXEL_W / 2, top_px))
        title_txt.align_to(_to_manim(0, top_px), direction=__import__("numpy").array([0, 1, 0]))
        scene_steps.append(("write", title_txt, 10.0))
        title_h_px = title_txt.height / _size(0, 1)[1]
        bottom_px = max(bottom_px, top_px + title_h_px + 14)
    return bottom_px


def _wrap_row(*parts):
    """Group a row's mobjects, picking VGroup when possible.

    Write() type-checks only the CONTAINER passed to it, not its children —
    Write(Group(text, text)) raises 'only works for vectorized Mobjects' even
    though every child is plain Text, because Group itself isn't a VMobject.
    A listing row can also legitimately contain an ImageMobject (mathtext PNG
    for a math-looking line), which forces Group. Picking the right container
    up front means the reveal animation just checks isinstance() on the row.
    """
    from manim import Group, VGroup, VMobject

    if all(isinstance(p, VMobject) for p in parts):
        return VGroup(*parts)
    return Group(*parts)


def _reveal_anim(mob, cls_write, cls_fade):
    from manim import VMobject

    return cls_write(mob) if isinstance(mob, VMobject) else cls_fade(mob)


def _play_queue(scene, steps, duration: float, draw_frac: float = 0.82):
    """Same timing model as the diagram scene: proportional run-time by
    weight, floored at one frame, rescaled if the floor makes it overrun."""
    from manim import AnimationGroup, Create, FadeIn, FadeOut, Write

    draw_budget = max(0.5, duration * draw_frac)
    hold = max(0.15, duration - draw_budget)
    if not steps:
        scene.wait(duration)
        return

    total_w = sum(w for _, _, w in steps) or 1.0
    fps = 15
    floor_rt = 1.0 / fps
    raw_rts = [max(floor_rt, draw_budget * (w / total_w)) for _, _, w in steps]
    scale = draw_budget / sum(raw_rts) if sum(raw_rts) > draw_budget else 1.0

    for (kind, mob, _w), rt in zip(steps, raw_rts, strict=True):
        rt = max(floor_rt, rt * scale)
        if kind == "create":
            scene.play(Create(mob), run_time=rt)
        elif kind == "write":
            scene.play(_reveal_anim(mob, Write, FadeIn), run_time=rt)
        elif kind == "fade":
            scene.play(FadeIn(mob), run_time=rt)
        elif kind == "fade_replace":
            prev, cur = mob
            if prev is None:
                scene.play(FadeIn(cur), run_time=rt)
            else:
                scene.play(AnimationGroup(FadeOut(prev), FadeIn(cur)), run_time=rt)
        elif kind == "dim_write":
            target_mob, prev_mob = mob
            anims = [_reveal_anim(target_mob, Write, FadeIn)]
            if prev_mob is not None:
                anims.append(prev_mob.animate.set_opacity(0.45))
            scene.play(AnimationGroup(*anims), run_time=rt)
    scene.wait(hold)


def _is_math_only(line: str) -> bool:
    """looks_like_math() alone over-triggers: a prose sentence containing a
    single stray '=' or '^' (e.g. "Returns x squared: x^2") would get sent
    whole to mathtext, which renders spaces as math-mode spacing and
    concatenates words into one squashed token. Only treat a line as a
    formula when it isn't mostly English prose — i.e. it has at most one
    real word (3+ letters) outside of the math itself."""
    import re as _re

    if not looks_like_math(line):
        return False
    words = _re.findall(r"[A-Za-z]{3,}", line)
    return len(words) <= 1


def _typeset_line(line: str, *, font_size: int, color_hex: str):
    """A single content line -> a Manim mobject: mathtext image if the WHOLE
    line is a formula, else plain monospace text (same font as the IDE code)."""
    if _is_math_only(line):
        png = _mathtex_png(
            _sanitize_mathtext(line), fontsize=int(font_size * 1.8), color_hex=color_hex
        )
        if png:
            from manim import ImageMobject

            img = ImageMobject(png)
            target_h = _size(0, font_size * 1.6)[1]
            if img.height > 0:
                img.scale_to_fit_height(target_h)
            return img
    return _text(line, font_size=font_size, color=color_hex, weight="NORMAL")


# ---------------------------------------------------------------------------
# Type scale: wrap to the width, shrink only as a last resort, and shrink a
# whole block together so lines that belong together keep one size.
# ---------------------------------------------------------------------------

#: Font sizes tried, largest first, per role. A role never goes below its last
#: entry by stepping; past that a block is scaled down as one unit.
TITLE_SIZES = (34, 32, 30, 28, 26, 24)
CARD_TITLE_SIZES = (56, 52, 48, 44, 40, 36, 32)
CARD_SUB_SIZES = (30, 28, 26, 24, 22)
BULLET_SIZES = (32, 30, 28, 26, 24, 22, 20)


def _text_width(line: str, font_size: int, weight: str = "NORMAL") -> float:
    key = (line, font_size, weight)
    hit = _WIDTH_CACHE.get(key)
    if hit is None:
        hit = _text(line, font_size=font_size, color="#FFFFFF", weight=weight).width
        _WIDTH_CACHE[key] = hit
    return hit


_WIDTH_CACHE: dict = {}


def _wrap_words(text: str, font_size: int, max_w: float, weight: str = "NORMAL") -> list[str]:
    """Greedy word wrap measured with the real font, so it holds for any
    script (Bangla falls back to a proportional face, unlike the mono code)."""
    lines: list[str] = []
    cur = ""
    for word in text.split():
        cand = f"{cur} {word}" if cur else word
        if cur and _text_width(cand, font_size, weight) > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = cand
    if cur:
        lines.append(cur)
    return lines or [""]


def _fits(lines: list[str], font_size: int, max_w: float, weight: str) -> bool:
    return all(_text_width(ln, font_size, weight) <= max_w for ln in lines)


def _fit_wrapped(text: str, sizes, max_w: float, max_lines: int, weight: str = "NORMAL"):
    """(font_size, lines): the largest size whose wrap fits `max_lines` lines
    of `max_w`. If none does, the smallest size with an unlimited wrap — the
    caller then scales the finished block, never one line on its own."""
    for size in sizes:
        lines = _wrap_words(text, size, max_w, weight)
        if len(lines) <= max_lines and _fits(lines, size, max_w, weight):
            return size, lines
    size = sizes[-1]
    return size, _wrap_words(text, size, max_w, weight)


def _text_block(
    lines: list[str], font_size: int, color: str, *, weight: str = "NORMAL", center: bool = False
):
    """Lines stacked with a gap that scales with the font, left- or centre-aligned."""
    from manim import VGroup

    parts = [_text(ln, font_size=font_size, color=color, weight=weight) for ln in lines]
    if len(parts) == 1:
        return parts[0]
    block = VGroup(*parts)
    block.arrange(
        __import__("numpy").array([0, -1, 0]),
        buff=0.16 * font_size / 30,
        aligned_edge=__import__("numpy").array([0, 0, 0] if center else [-1, 0, 0]),
    )
    return block


# ---------------------------------------------------------------------------
# listing / whiteboard — numbered or bulleted progressive reveal
# ---------------------------------------------------------------------------


def build_listing_scene(
    payload: dict, title: str, duration: float, mode_label=None, dim_previous: bool = True
):
    """Numbered or bulleted progressive reveal. `payload["footer"]` (used by
    the slide builder) adds a highlighted pill after the last line.

    mode_label: overrides the default "Derivation"/"Notes" kicker above the
    title — pass "" to show just the title (the slide builder does this;
    a slide is the title card itself, not annotated notes)."""
    from manim import Circle, RoundedRectangle, Scene, VGroup

    lines = [str(x) for x in (payload.get("lines") or [])]
    numbered = payload.get("style", "numbered") != "bullet"
    footer = payload.get("footer") or ""
    reveal = str(payload.get("reveal") or "progressive").lower()
    if mode_label is None:
        mode_label = "Derivation" if numbered else "Notes"

    class ListingScene(Scene):
        def construct(self):
            steps = []
            weight_each = 14.0
            header_px = _add_chrome(steps, mode_label, title)
            np_ = __import__("numpy")

            # ---- geometry: body box between the header and the footer ----
            body_top_px = header_px + 60
            body_bottom_px = PIXEL_H - (150 if footer else MARGIN_PX)
            avail_h = _size(0, body_bottom_px - body_top_px)[1]
            marker_w = 0.5 if numbered else 0.24
            marker_gap = 0.35
            text_w = _size(PIXEL_W - 2 * MARGIN_PX, 0)[0] - 0.28 - marker_w - marker_gap

            items = [raw.strip() for raw in lines]
            text_items = [t for t in items if t and not _is_math_only(t)]

            def plan(size):
                """Wrapped lines per text item at `size`, or None if a bullet
                needs more than 3 lines at this size."""
                out = {}
                for t in text_items:
                    wrapped = _wrap_words(t, size, text_w)
                    if len(wrapped) > 3 or not _fits(wrapped, size, text_w, "NORMAL"):
                        return None
                    out[t] = wrapped
                return out

            def build_rows(size, wrapped_by_text):
                built, idx = [], 0
                for t in items:
                    if not t:
                        built.append(None)
                        continue
                    idx += 1
                    if t in wrapped_by_text:
                        content = _text_block(wrapped_by_text[t], size, PALETTE["ink"])
                        first = content[0] if len(wrapped_by_text[t]) > 1 else content
                    else:  # a whole-line formula: mathtext image at the shared size
                        content = _typeset_line(t, font_size=size, color_hex=PALETTE["ink"])
                        if content.width > text_w:
                            content.scale_to_fit_width(text_w)
                        first = content
                    if numbered:
                        badge = Circle(
                            radius=0.25 * size / 30, color=_color("orange"), fill_opacity=1
                        )
                        num = _text(f"{idx}", font_size=int(22 * size / 30), color=BG)
                        num.move_to(badge.get_center())
                        marker = VGroup(badge, num)
                    else:
                        import math

                        from manim import RegularPolygon

                        marker = (
                            RegularPolygon(
                                n=3,
                                color=_color("cyan"),
                                fill_opacity=1,
                                stroke_width=0,
                            )
                            .scale(0.12 * size / 30)
                            .rotate(-math.pi / 2)
                        )
                    # Marker sits on the FIRST line; wrapped lines hang under the text.
                    content.next_to(marker, np_.array([1, 0, 0]), buff=marker_gap)
                    content.shift(np_.array([0, marker.get_center()[1] - first.get_center()[1], 0]))
                    built.append(_wrap_row(marker, content))
                return built

            # One size for the whole list: the largest where every bullet wraps
            # in <= 3 lines AND the stack fits the body. Long bullets used to be
            # squeezed onto one line each, so one slide mixed 30pt and 14pt text.
            chosen = None
            for size in BULLET_SIZES:
                wrapped = plan(size)
                if wrapped is None:
                    continue
                built = build_rows(size, wrapped)
                gap = _size(0, size * 1.1)[1]
                rows_ = [r for r in built if r is not None]
                blanks = sum(1 for r in built if r is None)
                total = sum(r.height for r in rows_) + gap * max(0, len(rows_) - 1) + gap * blanks
                if total <= avail_h:
                    chosen = (size, built, gap)
                    break
            if chosen is None:  # too much text even at the smallest size
                size = BULLET_SIZES[-1]
                wrapped = {t: _wrap_words(t, size, text_w) for t in text_items}
                built = build_rows(size, wrapped)
                gap = _size(0, size * 1.1)[1]
                chosen = (size, built, gap)
            size, built, gap = chosen

            # Stack rows top-down from the body top, left edges aligned.
            x_left = _to_manim(MARGIN_PX, 0)[0] + 0.28
            y = _to_manim(0, body_top_px)[1]
            for item in built:
                if item is None:
                    y -= gap
                    continue
                item.move_to(np_.array([x_left + item.width / 2, y - item.height / 2, 0]))
                y -= item.height + gap

            rows = [r for r in built if r is not None]
            if rows:
                overflow = _to_manim(0, body_bottom_px)[1] - min(r.get_bottom()[1] for r in rows)
                if overflow > 0:
                    # Last resort: shrink the WHOLE list together, top-left anchored.
                    top_y = _to_manim(0, body_top_px)[1]
                    h = top_y - min(r.get_bottom()[1] for r in rows)
                    k = avail_h / h
                    for r in rows:
                        r.scale(k, about_point=np_.array([x_left, top_y, 0]))

            prev_mob = None
            for item in rows:
                if dim_previous:
                    steps.append(("dim_write", (item, prev_mob), weight_each))
                else:
                    steps.append(("write", item, weight_each))
                prev_mob = item

            pill_group = None
            if footer:
                pill_text = _text(footer, font_size=24, color=BG, weight="BOLD")
                pill = RoundedRectangle(
                    width=min(FRAME_W - 1.0, pill_text.width + 0.9),
                    height=pill_text.height + 0.5,
                    corner_radius=0.25,
                    fill_color=_color("orange"),
                    fill_opacity=1,
                    stroke_width=0,
                )
                pill_text.move_to(pill.get_center())
                pill_group = VGroup(pill, pill_text)
                pill_group.move_to(_to_manim(PIXEL_W / 2, PIXEL_H - 70))
                steps.append(("fade", pill_group, 12.0))

            if reveal == "all":
                from manim import AnimationGroup, FadeIn, Write

                chrome_anims = [
                    _reveal_anim(mob, Write, FadeIn) for _, mob, w in steps if w in (6.0, 10.0)
                ]
                row_anims = [
                    _reveal_anim(item, Write, FadeIn) for item in built if item is not None
                ]
                if pill_group is not None:
                    row_anims.append(FadeIn(pill_group))
                enter_rt = min(0.65, max(0.25, duration * 0.2))
                if chrome_anims:
                    self.play(AnimationGroup(*chrome_anims), run_time=min(0.35, enter_rt * 0.6))
                if row_anims:
                    self.play(AnimationGroup(*row_anims), run_time=enter_rt)
                elapsed = (min(0.35, enter_rt * 0.6) if chrome_anims else 0) + (
                    enter_rt if row_anims else 0
                )
                hold_time = max(0.1, duration - elapsed)
                self.wait(hold_time)
            else:
                _play_queue(self, steps, duration)

    return ListingScene


# ---------------------------------------------------------------------------
# math — matplotlib mathtext PNG -> ImageMobject, progressive reveal via parts
# ---------------------------------------------------------------------------


def build_math_scene(payload: dict, title: str, duration: float):
    from manim import Scene

    formula = payload.get("formula") or ""
    caption = payload.get("caption") or ""
    _, n_chunks = resolve_math_reveal(payload, 1)
    n_chunks = max(1, n_chunks)

    class MathScene(Scene):
        def construct(self):
            require_math_backend("math view")
            steps = []
            # No "EQUATION" kicker. The caption already titles the frame, so
            # the kicker was a second, tinier, grey label in the corner saying
            # what the big centered one said — it read as a rendering artifact.
            # The slide view dropped its "Notes" kicker for the same reason (v4).
            _add_chrome(steps, "", title or caption or "Key equation")

            prefixes = []
            for k in range(1, n_chunks + 1):
                revealed, _ = resolve_math_reveal(payload, k)
                prefixes.append(revealed or formula)
            if not prefixes:
                prefixes = [formula]

            prev_img = None
            weight_each = 20.0
            for prefix in prefixes:
                latex = _sanitize_mathtext(prefix) or "y"
                png = _mathtex_png(latex, fontsize=64, color_hex=PALETTE["ink"])
                if png is None:
                    text_mob = _text(latex, font_size=40, color=PALETTE["ink"])
                    text_mob.move_to(_to_manim(PIXEL_W / 2, PIXEL_H / 2))
                    steps.append(("fade_replace", (prev_img, text_mob), weight_each))
                    prev_img = text_mob
                    continue
                from manim import ImageMobject

                img = ImageMobject(png)
                max_w = _size(PIXEL_W - 2 * MARGIN_PX, 0)[0]
                if img.width > max_w:
                    img.scale_to_fit_width(max_w)
                img.move_to(_to_manim(PIXEL_W / 2, PIXEL_H / 2 - 10))
                steps.append(("fade_replace", (prev_img, img), weight_each))
                prev_img = img

            if caption:
                cap = _text(caption, font_size=22, color=_color("gray"))
                cap.move_to(_to_manim(PIXEL_W / 2, PIXEL_H - 56))
                steps.append(("write", cap, 8.0))

            _play_queue(self, steps, duration)

    return MathScene


# ---------------------------------------------------------------------------
# slide — just title + bullets (restores the action deleted in commit
# 1971102); no "Notes" kicker and no highlight footer pill, so it reads as a
# clean title card rather than an annotated notes page.
# ---------------------------------------------------------------------------


def build_slide_scene(payload: dict, title: str, duration: float):
    slide_title = payload.get("title") or title or ""
    subtitle = payload.get("subtitle") or ""
    bullets = [str(x) for x in (payload.get("bullets") or [])]
    centered = payload.get("centered", False) or (not bullets and bool(slide_title))
    style = payload.get("style", "bullet")
    reveal = payload.get("reveal", "progressive")

    if centered or (not bullets and bool(slide_title)):
        from manim import FadeIn, Scene, VGroup

        class CenteredTitleScene(Scene):
            def construct(self):
                # Wrap and fit both lines to the frame. They were unmeasured
                # 46pt/28pt lines cut at 64/80 chars, so a long card title ran
                # off both edges and still lost its tail.
                max_w = _size(PIXEL_W - 2 * MARGIN_PX, 0)[0]
                t_size, t_lines = _fit_wrapped(
                    slide_title.upper(), CARD_TITLE_SIZES, max_w, max_lines=3, weight="BOLD"
                )
                title_mob = _text_block(
                    t_lines, t_size, _color("orange"), weight="BOLD", center=True
                )
                if subtitle:
                    s_size, s_lines = _fit_wrapped(subtitle, CARD_SUB_SIZES, max_w, max_lines=2)
                    sub_mob = _text_block(s_lines, s_size, _color("cyan"), center=True)
                    sub_mob.next_to(title_mob, __import__("numpy").array([0, -1, 0]), buff=0.45)
                    group = VGroup(title_mob, sub_mob)
                else:
                    group = VGroup(title_mob)
                max_h = _size(0, PIXEL_H - 2 * MARGIN_PX)[1]
                if group.width > max_w:
                    group.scale_to_fit_width(max_w)
                if group.height > max_h:
                    group.scale_to_fit_height(max_h)
                group.move_to(_to_manim(PIXEL_W / 2, PIXEL_H / 2))

                # Snappy entrance so it is centered and immediately visible
                enter_rt = min(0.6, max(0.25, duration * 0.25))
                self.play(FadeIn(group), run_time=enter_rt)
                hold_time = max(0.1, duration - enter_rt)
                self.wait(hold_time)

        return CenteredTitleScene

    listing_payload = {
        "lines": bullets,
        "style": style,
        "footer": payload.get("highlight") or "",
        "reveal": reveal,
    }
    return build_listing_scene(
        listing_payload, slide_title, duration, mode_label="", dim_previous=False
    )


# ---------------------------------------------------------------------------
# Public entry point — mirrors manim_engine.render_manim_diagram's contract
# ---------------------------------------------------------------------------

_BUILDERS = {
    "listing": build_listing_scene,
    "whiteboard": build_listing_scene,
    "math": build_math_scene,
    "slide": build_slide_scene,
}


def render_manim_view(
    kind: str, payload: dict, duration: float, out_mp4: str, title: str = "", fps: int = 15
) -> bool:
    """Render a listing/whiteboard/math/slide view to a cached mp4."""
    if not manim_available():
        return False
    builder = _BUILDERS.get(kind)
    if builder is None:
        raise ValueError(f"unknown Manim view kind: {kind!r}")
    canonical_kind = "listing" if kind == "whiteboard" else kind
    duration = max(0.8, float(duration))
    payload = payload or {}
    key = _view_cache_key(canonical_kind, payload, duration, title, fps)
    scene_cls = builder(payload, title, duration)
    from scribeo.manim_engine import render_scene_to_mp4 as _render

    return _render(scene_cls, canonical_kind, key, out_mp4, fps=fps)
