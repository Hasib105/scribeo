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

from canvas import _sanitize_mathtext, looks_like_math, render_latex_to_image, resolve_math_reveal
from manim_engine import (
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
RENDERER_VERSION = 11




def _view_cache_key(kind: str, payload: dict, duration: float, title: str, fps: int) -> str:
    payload_json = json.dumps(
        {"v": RENDERER_VERSION, "kind": kind, "p": payload, "t": round(duration, 2),
         "title": title, "fps": fps, **({"px": _PX_KEY} if _PX_KEY else {})},
        sort_keys=True, ensure_ascii=False,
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
    color_rgb = tuple(int(hexs[i:i + 2], 16) for i in (0, 2, 4))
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


def _add_chrome(scene_steps: list, mode_label: str, title: str):
    """Mode label + title, matching the diagram scene's chrome.

    There used to be a header-bar Rectangle here too, built with
    `fill_opacity=0.0` and never appended to `scene_steps` — invisible twice
    over. Removed rather than revived: the chrome has read as label + title in
    every rendered clip to date.
    """
    if mode_label:
        mode_txt = _text(mode_label.upper(), font_size=16, color=_color("gray"))
        mode_txt.move_to(_to_manim(MARGIN_PX + 60, 26))
        mode_txt.align_to(_to_manim(MARGIN_PX, 26), direction=__import__("numpy").array([-1, 0, 0]))
        scene_steps.append(("write", mode_txt, 6.0))
    if title:
        title_txt = _text(title.upper()[:64], font_size=34, color=_color("cyan"))
        title_txt.move_to(_to_manim(PIXEL_W / 2, 60))
        scene_steps.append(("write", title_txt, 10.0))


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
        png = _mathtex_png(_sanitize_mathtext(line), fontsize=int(font_size * 1.8), color_hex=color_hex)
        if png:
            from manim import ImageMobject
            img = ImageMobject(png)
            target_h = _size(0, font_size * 1.6)[1]
            if img.height > 0:
                img.scale_to_fit_height(target_h)
            return img
    return _text(line, font_size=font_size, color=color_hex, weight="NORMAL")


# ---------------------------------------------------------------------------
# listing / whiteboard — numbered or bulleted progressive reveal
# ---------------------------------------------------------------------------

def build_listing_scene(payload: dict, title: str, duration: float, mode_label=None, dim_previous: bool = True):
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
            _add_chrome(steps, mode_label, title)

            body_top = _to_manim(MARGIN_PX, HEADER_BAR_H_PX + 50)
            prev_mob = None
            row_h = _size(0, 68)[1]
            weight_each = 14.0
            # Width available to a line, after the margins and the marker.
            max_line_w = _size(PIXEL_W - 2 * MARGIN_PX, 0)[0] - 0.8

            built = []
            idx = 0
            for raw in lines:
                if not raw.strip():
                    built.append(None)
                    continue
                idx += 1
                content = _typeset_line(raw, font_size=30, color_hex=PALETTE["ink"])
                # A long bullet ran clean off the right edge — keep slightly-over lines legible.
                if content.width > max_line_w:
                    content.scale_to_fit_width(max_line_w)
                if numbered:
                    marker = _text(f"{idx}", font_size=22, color=BG)
                    badge = Circle(radius=0.25, color=_color("orange"), fill_opacity=1)
                    marker.move_to(badge.get_center())
                    group_marker = VGroup(badge, marker)
                else:
                    import math

                    from manim import RegularPolygon
                    group_marker = RegularPolygon(
                        n=3, color=_color("cyan"), fill_opacity=1, stroke_width=0,
                    ).scale(0.12).rotate(-math.pi / 2)
                content.next_to(group_marker, __import__("numpy").array([1, 0, 0]), buff=0.35)
                content.align_to(group_marker, direction=__import__("numpy").array([0, 0, 0]))
                built.append(_wrap_row(group_marker, content))

            rows = [r for r in built if r is not None]
            # Top-align bullets starting cleanly below the title header rather than
            # pushing 2-3 bullets into the vertical middle of the screen.
            top_limit = body_top[1] - _size(0, 15)[1]
            spacing = row_h * (0.45 if len(rows) <= 4 else 0.28)
            y = top_limit

            for item in built:
                if item is None:
                    y -= row_h * 0.5
                    continue
                item.move_to([body_top[0] + 0.28 + item.width / 2,
                              y - item.height / 2, 0])
                if dim_previous:
                    steps.append(("dim_write", (item, prev_mob), weight_each))
                else:
                    steps.append(("write", item, weight_each))
                prev_mob = item
                y -= item.height + spacing

            pill_group = None
            if footer:
                pill_text = _text(footer, font_size=24, color=BG, weight="BOLD")
                pill = RoundedRectangle(
                    width=min(FRAME_W - 1.0, pill_text.width + 0.9),
                    height=pill_text.height + 0.5,
                    corner_radius=0.25, fill_color=_color("orange"), fill_opacity=1, stroke_width=0,
                )
                pill_text.move_to(pill.get_center())
                pill_group = VGroup(pill, pill_text)
                pill_group.move_to(_to_manim(PIXEL_W / 2, PIXEL_H - 70))
                steps.append(("fade", pill_group, 12.0))

            if reveal == "all":
                from manim import AnimationGroup, FadeIn, Write
                chrome_anims = [_reveal_anim(mob, Write, FadeIn) for _, mob, w in steps if w in (6.0, 10.0)]
                row_anims = [_reveal_anim(item, Write, FadeIn) for item in built if item is not None]
                if pill_group is not None:
                    row_anims.append(FadeIn(pill_group))
                enter_rt = min(0.65, max(0.25, duration * 0.2))
                if chrome_anims:
                    self.play(AnimationGroup(*chrome_anims), run_time=min(0.35, enter_rt * 0.6))
                if row_anims:
                    self.play(AnimationGroup(*row_anims), run_time=enter_rt)
                elapsed = (min(0.35, enter_rt * 0.6) if chrome_anims else 0) + (enter_rt if row_anims else 0)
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
                title_mob = _text(slide_title.upper()[:64], font_size=46, color=_color("orange"), weight="BOLD")
                if subtitle:
                    sub_mob = _text(subtitle[:80], font_size=28, color=_color("cyan"), weight="NORMAL")
                    sub_mob.next_to(title_mob, __import__("numpy").array([0, -1, 0]), buff=0.45)
                    group = VGroup(title_mob, sub_mob)
                else:
                    group = VGroup(title_mob)
                group.move_to(_to_manim(PIXEL_W / 2, PIXEL_H / 2))

                # Snappy entrance so it is centered and immediately visible
                enter_rt = min(0.6, max(0.25, duration * 0.25))
                self.play(FadeIn(group), run_time=enter_rt)
                hold_time = max(0.1, duration - enter_rt)
                self.wait(hold_time)

        return CenteredTitleScene

    listing_payload = {"lines": bullets, "style": style,
                       "footer": payload.get("highlight") or "",
                       "reveal": reveal}
    return build_listing_scene(listing_payload, slide_title, duration, mode_label="", dim_previous=False)



# ---------------------------------------------------------------------------
# Public entry point — mirrors manim_engine.render_manim_diagram's contract
# ---------------------------------------------------------------------------

_BUILDERS = {
    "listing": build_listing_scene,
    "whiteboard": build_listing_scene,
    "math": build_math_scene,
    "slide": build_slide_scene,
}


def render_manim_view(kind: str, payload: dict, duration: float, out_mp4: str,
                       title: str = "", fps: int = 15) -> bool:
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
    from manim_engine import render_scene_to_mp4 as _render
    return _render(scene_cls, canonical_kind, key, out_mp4, fps=fps)
