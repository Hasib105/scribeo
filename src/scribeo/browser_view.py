"""Draw a `browser` step: its screenshots inside a browser window, animated.

The stills come from browser.py at 2x; here each is scaled into a browser
window (title dots, address bar) on the video canvas. Motion is drawn, not
recorded: a cursor glides to whatever was clicked and leaves a ripple, typing
steps through its frames, and the rest of the narration is spread as holds on
each result — so the picture stays sharp and the timing follows the voice.
"""

from __future__ import annotations

import numpy as np
from PIL import Image, ImageDraw

from scribeo import browser
from scribeo.canvas import ACTIVE_THEME, BG, HEIGHT, MUTED, PANEL, TEXT, WIDTH, load_font

MARGIN = 36
BAR_H = 64
RADIUS = 14
MOVE_S = 0.55  # cursor travel to a click target
RIPPLE_S = 0.40  # click ripple after the page changed
TYPE_S = 0.11  # per typing frame
FRAME_S = 0.10  # per animation frame
ACCENT = ACTIVE_THEME.ui["browser_accent"]


def _layout():
    """(window box, content box) on the canvas; content keeps the viewport's
    aspect ratio so the screenshot is never stretched."""
    vw, vh = browser.VIEWPORT
    ch = HEIGHT - 2 * MARGIN - BAR_H
    cw = round(ch * vw / vh)
    if cw > WIDTH - 2 * MARGIN:
        cw = WIDTH - 2 * MARGIN
        ch = round(cw * vh / vw)
    x0 = (WIDTH - cw) // 2
    y0 = (HEIGHT - ch - BAR_H) // 2
    return (x0, y0, x0 + cw, y0 + BAR_H + ch), (x0, y0 + BAR_H, x0 + cw, y0 + BAR_H + ch)


def _chrome(url: str) -> Image.Image:
    win, content = _layout()
    img = Image.new("RGB", (WIDTH, HEIGHT), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(
        (win[0] + 6, win[1] + 10, win[2] + 6, win[3] + 10),
        RADIUS,
        fill=ACTIVE_THEME.ui["browser_shadow"],
    )
    d.rounded_rectangle(win, RADIUS, fill=PANEL)
    cy = win[1] + BAR_H // 2
    for i, color in enumerate(((237, 106, 94), (245, 191, 79), (98, 197, 84))):
        cx = win[0] + 26 + i * 24
        d.ellipse((cx - 7, cy - 7, cx + 7, cy + 7), fill=color)
    pill = (win[0] + 110, cy - 19, win[2] - 110, cy + 19)
    d.rounded_rectangle(pill, 19, fill=ACTIVE_THEME.ui["browser_pill"])
    font = load_font(22)
    d.text((pill[0] + 22, cy), url, font=font, fill=TEXT, anchor="lm")
    rx, r = pill[2] - 34, 9  # a drawn reload arrow: no font has to carry ↻
    d.arc((rx - r, cy - r, rx + r, cy + r), 40, 330, fill=MUTED, width=3)
    d.polygon([(rx + r + 4, cy - 6), (rx + r - 6, cy - 6), (rx + r - 1, cy + 2)], fill=MUTED)
    d.rectangle(content, fill=(255, 255, 255))
    return img


def _to_canvas(x: float, y: float) -> tuple[float, float]:
    _win, (cx0, cy0, cx1, cy1) = _layout()
    vw, vh = browser.VIEWPORT
    return cx0 + x / vw * (cx1 - cx0), cy0 + y / vh * (cy1 - cy0)


def _draw_cursor(img: Image.Image, x: float, y: float, ripple: float | None) -> None:
    d = ImageDraw.Draw(img, "RGBA")
    if ripple is not None and 0 <= ripple < 1:
        r = 12 + 34 * ripple
        alpha = int(170 * (1 - ripple))
        d.ellipse((x - r, y - r, x + r, y + r), outline=(*ACCENT, alpha), width=5)
        d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=(*ACCENT, int(alpha * 0.6)))
    s = 1.35
    arrow = [(0, 0), (0, 25), (6.5, 19), (11, 29), (15, 27), (10.5, 17.5), (19, 17.5)]
    pts = [(x + px * s, y + py * s) for px, py in arrow]
    d.polygon([(px + 2, py + 2) for px, py in pts], fill=(0, 0, 0, 90))
    d.polygon(pts, fill=(255, 255, 255, 255), outline=(20, 20, 20, 255))


def _ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t * t * (3 - 2 * t)


def _continues(shot: dict, nxt: dict) -> bool:
    """Whether `nxt` is the same action still happening: an animation frame,
    or more typing into the same field. No hold goes between those."""
    if nxt["action"] == "frame":
        return True
    return shot["action"] == nxt["action"] == "type" and shot.get("cursor") == nxt.get("cursor")


def build(shots: list[dict], url: str, duration: float):
    """A `make_frame(t)` for the step. `shots` are browser.py's dicts."""
    chrome = _chrome(url)
    _win, content = _layout()
    size = (content[2] - content[0], content[3] - content[1])
    bases = []
    for shot in shots:
        frame = chrome.copy()
        with Image.open(shot["path"]) as im:
            frame.paste(im.convert("RGB").resize(size, Image.Resampling.LANCZOS), content[:2])
        bases.append(frame)

    # Timeline: fixed-length motion segments, and holds that share the rest.
    vw, vh = browser.VIEWPORT
    pos = (vw * 0.5, vh * 0.86)
    shown = False  # the cursor appears with the first action
    segs = []  # (kind, length, image index, from, to, visible)
    holds = [len(segs)]
    segs.append(["hold", 0.0, 0, pos, pos, False])
    for i, shot in enumerate(shots[1:], start=1):
        kind = shot["action"]
        target = tuple(shot["cursor"]) if shot.get("cursor") else pos
        if kind in ("click", "type") and (target != pos or not shown):
            segs.append(["move", MOVE_S, i - 1, pos, target, True])
            shown = True
        if kind == "click":
            segs.append(["ripple", RIPPLE_S, i, target, target, True])
        elif kind == "type":
            segs.append(["still", TYPE_S, i, target, target, True])
        elif kind == "frame":
            segs.append(["still", FRAME_S, i, target, target, shown])
        pos = target
        if i == len(shots) - 1 or not _continues(shot, shots[i + 1]):
            holds.append(len(segs))
            segs.append(["hold", 0.0, i, pos, pos, shown])

    fixed = sum(s[1] for s in segs)
    spare = duration - fixed
    if spare < 0:  # narration shorter than the motion: compress the motion
        scale = duration / fixed if fixed else 1.0
        for s in segs:
            s[1] *= scale
        spare = 0.0
    weights = [2.0] + [1.0] * (len(holds) - 1)  # the first page gets a longer look
    for h, w in zip(holds, weights, strict=True):
        segs[h][1] = spare * w / sum(weights)

    starts, t = [], 0.0
    for s in segs:
        starts.append(t)
        t += s[1]
    arrays = [np.asarray(b) for b in bases]

    def make_frame(t: float):
        k = max(
            0,
            min(
                len(segs) - 1,
                next((j for j in range(len(segs)) if starts[j] + segs[j][1] > t), len(segs) - 1),
            ),
        )
        kind, length, idx, a, b, visible = segs[k]
        if not visible:
            return arrays[idx]
        local = (t - starts[k]) / length if length else 1.0
        if kind == "move":
            e = _ease(local)
            x, y = a[0] + (b[0] - a[0]) * e, a[1] + (b[1] - a[1]) * e
            ripple = None
        else:
            x, y = b
            ripple = local if kind == "ripple" else None
        img = bases[idx].copy()
        _draw_cursor(img, *_to_canvas(x, y), ripple)
        return np.asarray(img)

    return make_frame
