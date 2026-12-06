"""Where a diagram's boxes go, and how its arrows get from one to the next.

Pure geometry: no Manim import, no rendering, no I/O. `manim_engine` draws what
this module decides, which is what makes any of it testable — the old layout and
routing lived inside a 1500-line Scene closure and could only be checked by
rendering a video and looking at it.

## Why this exists

`_autolayout` could produce exactly two arrangements: one row (LR) or one column
(TD). Everything else was the script author's problem — the LLM writing a script
had to emit `x`, `y`, `w`, `h` in pixels for every node. An LLM is a poor layout
engine, so it fell back to the one arrangement it can compute reliably: a row of
boxes. A pipeline, a hierarchy, a comparison and a state machine all came out
looking identical, which is the "every diagram is the same diagram" complaint.

So the author now declares *what kind of picture this is* (`layout=`) and this
module places it. Explicit `x`/`y` is still honoured whenever it is supplied, so
hand-placed diagrams keep rendering exactly as before.

## Coordinates

Pixel space, matching the diagram JSON that scripts are written in: `x`/`y` are a
node's TOP-LEFT corner and y grows DOWNWARD. `manim_engine._to_manim` converts to
Manim's centered y-up space at draw time. Keeping this module in the authoring
space means a debug dump reads the same as the JSON that produced it.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# Authoring canvas. Mirrors manim_engine.PIXEL_W/PIXEL_H, but as a default
# argument rather than an import, so this module stays free of the Manim and
# PIL dependency chain and can be unit-tested on its own.
FRAME_W, FRAME_H = 1920, 1080

#: Room reserved at the top for the diagram title. Content is laid out below it,
#: which is what stops a title from being drawn over the first rank of nodes.
TITLE_BAND = 150
#: Keep-out border so nothing renders flush against the frame edge.
MARGIN = 90

#: Approximate advance width and line height of the node-label font at its
#: nominal size, in this pixel space. Used to size a box from its text instead
#: of trusting an author-supplied `w`/`h` that the label may not fit inside.
CHAR_W = 26.0
LINE_H = 46.0

MIN_W, MIN_H = 170, 96
#: Icon pictograms (server racks, phones, DB cylinders) carry their own detail
#: and caption, so they need a taller box than a text-only node.
ICON_W, ICON_H = 210, 190

#: Label wrapping. A node label is a caption, not a paragraph: past three lines
#: it stops being readable at diagram scale and belongs in an annotation.
WRAP_CHARS = 15
MAX_LINES = 3

LAYOUTS = (
    "auto",
    "flow",
    "layers",
    "tree",
    "cycle",
    "grid",
    "hub",
    "compare",
    "timeline",
    "matrix",
)

#: Shapes drawn as pictograms with their caption underneath. They are sized as a
#: unit rather than from the label, because the glyph — not the text — sets the
#: footprint. Kept as a local name set so `manim_engine` staying the authority on
#: *drawing* doesn't force an import cycle here.
ICONISH = {
    "phone",
    "mobile",
    "client_phone",
    "load_balancer",
    "lb",
    "balancer",
    "server",
    "app",
    "app_server",
    "servers",
    "server_farm",
    "server_group",
    "database",
    "db",
    "postgres",
    "sql",
    "redis",
    "cache",
    "cube",
    "dns",
    "book",
    "table",
    "schema",
    "card",
    "cpu",
    "gear",
    "lock",
    "robot",
    "docker",
    "thread",
    "network",
    "queue",
    "hash_table",
    "binary_tree",
    "linked_list",
    "stack",
    # Glyphs that draw their own content scaled to the box they are given. Their
    # footprint has nothing to do with how long the label is, so sizing them
    # from the text produced a 512px star beside a 96px-tall atom in the same
    # row — wildly different visual weight for nodes of equal importance.
    "star",
    "atom",
    "wave",
    "eye",
    "magnet",
    "spring",
    "pendulum",
}


# ---------------------------------------------------------------------------
# Boxes
# ---------------------------------------------------------------------------


@dataclass
class Box:
    """One node's placed rectangle, in pixel space."""

    x: float
    y: float
    w: float
    h: float
    shape: str = "box"

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2

    @property
    def x1(self) -> float:
        return self.x + self.w

    @property
    def y1(self) -> float:
        return self.y + self.h

    def inflated(self, pad: float) -> Box:
        return Box(self.x - pad, self.y - pad, self.w + 2 * pad, self.h + 2 * pad, self.shape)


def normalize_shape(shape) -> str:
    """Canonical shape name.

    Hyphens fold to underscores for drawn primitives (`use-case` ==
    `use_case`), but NOT for a provider-backed shape: `icon:flask-outline` is a
    real Iconify name and `icon:flask_outline` is not.
    """
    raw = str(shape or "box").strip()
    lowered = raw.lower()
    # A SMILES string is case-significant: `c1ccccc1` (aromatic benzene) is not
    # `C1CCCCC1` (cyclohexane), so `mol:` keeps the argument exactly as written.
    if lowered.startswith("mol:"):
        return "mol:" + raw[4:].strip()
    if lowered in ("plot", "circuit") or lowered.startswith("icon:"):
        return lowered
    return lowered.replace("-", "_")


def box_of(node: dict) -> Box:
    return Box(
        float(node.get("x", 0)),
        float(node.get("y", 0)),
        float(node.get("w", MIN_W)),
        float(node.get("h", MIN_H)),
        normalize_shape(node.get("shape")),
    )


# ---------------------------------------------------------------------------
# Text
# ---------------------------------------------------------------------------


def wrap_label(text, width: int = WRAP_CHARS, max_lines: int = MAX_LINES) -> list[str]:
    """Break a node label into short lines on word boundaries.

    The renderer only ever *shrank* an over-long label to fit its box, so
    "Incoming HTTP Request Handler" was squeezed to an unreadable size beside a
    normally-sized edge label. Wrapping first keeps every label at the same
    legible size. An explicit newline in the label is always honoured.
    """
    raw = str(text or "").replace("\\n", "\n")
    out: list[str] = []
    for para in raw.split("\n"):
        words = para.split()
        if not words:
            continue
        line = words[0]
        for word in words[1:]:
            if len(line) + 1 + len(word) <= width:
                line += " " + word
            else:
                out.append(line)
                line = word
        out.append(line)
    if not out:
        return []
    if len(out) > max_lines:
        # Fold the overflow back into the last kept line rather than dropping
        # words: a truncated label is a wrong label.
        head = out[: max_lines - 1]
        head.append(" ".join(out[max_lines - 1 :]))
        out = head
    return out


#: How much bigger than its text a shape has to be for the text to fit INSIDE
#: it. A rectangle needs almost nothing; a circle only offers its full width
#: along the center line, and a diamond or triangle less again. Sizing every
#: shape like a rectangle is why a circle node's label spilled out over the
#: outline on both sides.
_SHAPE_PAD = {
    "circle": (1.15, 1.15),
    "ellipse": (1.30, 1.30),
    "ring": (1.15, 1.15),
    "diamond": (1.55, 1.55),
    "decision": (1.55, 1.55),
    "rhombus": (1.55, 1.55),
    "triangle": (1.85, 1.55),
    "star": (1.30, 1.30),
    "blob": (1.30, 1.30),
    "hexagon": (1.18, 1.10),
    "pentagon": (1.30, 1.25),
    "octagon": (1.12, 1.12),
    "cloud": (1.35, 1.35),
}

#: Shapes the renderer draws from `min(width, height)` — a circle's radius is
#: half the SMALLER side, so widening its box alone does nothing and the label
#: keeps spilling out. These get a square box sized by whichever side is larger.
_SQUARE_SHAPES = {"circle", "ring", "star", "octagon"}


#: A provider-backed shape (`icon:…`, `plot`) is sized by what the provider
#: draws, not by its caption — see `visuals`. Kept as string prefixes so this
#: module stays free of the Manim/network import chain.
PLOT_W, PLOT_H = 620, 440


def provider_size(shape: str) -> tuple[float, float] | None:
    """Footprint for a provider-backed shape, or None if it isn't one."""
    raw = str(shape or "").strip().lower()
    if raw in ("plot", "circuit") or raw.startswith("mol:"):
        return float(PLOT_W), float(PLOT_H)
    if raw.startswith("icon:"):
        return float(ICON_W), float(ICON_H)
    return None


def auto_size(label_lines: list[str], shape: str = "box") -> tuple[float, float]:
    """A box big enough for its own label, in this shape."""
    provided = provider_size(shape)
    if provided is not None:
        return provided
    if shape in ICONISH:
        return float(ICON_W), float(ICON_H)
    if not label_lines:
        return float(MIN_W), float(MIN_H)
    longest = max(len(ln) for ln in label_lines)
    w = max(MIN_W, longest * CHAR_W + 56)
    h = max(MIN_H, len(label_lines) * LINE_H + 46)
    pad_w, pad_h = _SHAPE_PAD.get(shape, (1.0, 1.0))
    w, h = w * pad_w, h * pad_h
    if shape in _SQUARE_SHAPES:
        w = h = max(w, h)
    return float(w), float(h)


# ---------------------------------------------------------------------------
# Graph helpers
# ---------------------------------------------------------------------------


def edge_pairs(edges: list) -> list[tuple[str, str]]:
    """`(from, to)` for every edge that names both ends."""
    out = []
    for e in edges or []:
        src = str(e.get("from") or e.get("from_") or "")
        dst = str(e.get("to") or "")
        if src and dst:
            out.append((src, dst))
    return out


def _rank_nodes(ids: list[str], pairs: list[tuple[str, str]]) -> list[list[str]]:
    """Longest-path layering, with cycles broken by DFS back-edge removal.

    This is what turns a flat node list into the *levels* a reader expects:
    sources first, then everything one hop downstream, and so on. A cyclic graph
    (a retry loop, a state machine) still has to be drawn, so back edges are
    dropped for ranking only — they are still rendered, just routed around.
    """
    index = {nid: i for i, nid in enumerate(ids)}
    adj: dict[str, list[str]] = {nid: [] for nid in ids}
    for src, dst in pairs:
        if src in adj and dst in index and src != dst:
            adj[src].append(dst)

    # Remove back edges so the ranking recursion terminates on a cyclic graph.
    state: dict[str, int] = dict.fromkeys(ids, 0)  # 0 unvisited, 1 active, 2 done
    forward: dict[str, list[str]] = {nid: [] for nid in ids}

    def visit(start: str) -> None:
        stack = [(start, iter(adj[start]))]
        state[start] = 1
        while stack:
            nid, it = stack[-1]
            advanced = False
            for nxt in it:
                if state[nxt] == 1:
                    continue  # back edge: drop from the ranking DAG
                forward[nid].append(nxt)
                if state[nxt] == 0:
                    state[nxt] = 1
                    stack.append((nxt, iter(adj[nxt])))
                    advanced = True
                    break
            if not advanced:
                state[nid] = 2
                stack.pop()

    for nid in ids:
        if state[nid] == 0:
            visit(nid)

    incoming: dict[str, int] = dict.fromkeys(ids, 0)
    for outs in forward.values():
        for dst in outs:
            incoming[dst] += 1

    rank = dict.fromkeys(ids, 0)
    queue = [nid for nid in ids if incoming[nid] == 0] or list(ids)
    seen = set(queue)
    while queue:
        nid = queue.pop(0)
        for nxt in forward[nid]:
            if rank[nxt] < rank[nid] + 1:
                rank[nxt] = rank[nid] + 1
            if nxt not in seen:
                seen.add(nxt)
                queue.append(nxt)

    depth = max(rank.values()) + 1 if rank else 1
    levels: list[list[str]] = [[] for _ in range(depth)]
    for nid in ids:
        levels[rank[nid]].append(nid)

    # Barycenter ordering: pull each node toward the average position of its
    # predecessors so edges between ranks cross as little as possible.
    preds: dict[str, list[str]] = {nid: [] for nid in ids}
    for src, outs in forward.items():
        for dst in outs:
            preds[dst].append(src)
    for li in range(1, len(levels)):
        prev_pos = {nid: i for i, nid in enumerate(levels[li - 1])}

        def key(nid: str, _pp=prev_pos, _ix=index) -> tuple[float, int]:
            ps = [_pp[p] for p in preds[nid] if p in _pp]
            return (sum(ps) / len(ps) if ps else 1e9, _ix[nid])

        levels[li].sort(key=key)
    return [lv for lv in levels if lv]


# ---------------------------------------------------------------------------
# Placement
# ---------------------------------------------------------------------------


@dataclass
class Region:
    """The rectangle a layout may fill (frame minus margins and title band)."""

    x: float
    y: float
    w: float
    h: float

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


def content_region(frame=(FRAME_W, FRAME_H), has_title: bool = False) -> Region:
    fw, fh = frame
    top = MARGIN + (TITLE_BAND if has_title else 0)
    return Region(MARGIN, top, fw - 2 * MARGIN, fh - top - MARGIN)


def _place_row(ids, sizes, region: Region, y: float, gap: float = 90) -> dict:
    total = sum(sizes[i][0] for i in ids) + gap * max(0, len(ids) - 1)
    if total > region.w and len(ids) > 1:
        gap = max(28.0, (region.w - sum(sizes[i][0] for i in ids)) / (len(ids) - 1))
        total = sum(sizes[i][0] for i in ids) + gap * (len(ids) - 1)
    x = region.cx - total / 2
    out = {}
    for nid in ids:
        w, h = sizes[nid]
        out[nid] = (x, y - h / 2, w, h)
        x += w + gap
    return out


def _place_column(ids, sizes, region: Region, x: float, gap: float = 70) -> dict:
    is_vertical = region.h > region.w * 1.2
    n = len(ids)
    sum_h = sum(sizes[i][1] for i in ids)
    if is_vertical and n > 1 and sum_h + gap * (n - 1) < region.h:
        gap = min(200.0, (region.h - sum_h) / max(1, n))
    total = sum_h + gap * max(0, n - 1)
    if total > region.h and n > 1:
        gap = max(24.0, (region.h - sum_h) / (n - 1))
        total = sum_h + gap * (n - 1)
    y = region.cy - total / 2
    out = {}
    for nid in ids:
        w, h = sizes[nid]
        out[nid] = (x - w / 2, y, w, h)
        y += h + gap
    return out


def _layered(levels, sizes, region: Region, horizontal: bool) -> dict:
    """Ranks along one axis, each rank centered on the other."""
    placed: dict[str, tuple] = {}
    n = len(levels)
    is_vertical = region.h > region.w * 1.2
    if horizontal:
        widths = [max((sizes[i][0] for i in lv), default=MIN_W) for lv in levels]
        total = sum(widths) + 130 * max(0, n - 1)
        gap = 130.0 if total <= region.w else max(50.0, (region.w - sum(widths)) / max(1, n - 1))
        x = region.cx - (sum(widths) + gap * (n - 1)) / 2
        for lv, band_w in zip(levels, widths, strict=False):
            placed.update(_place_column(lv, sizes, region, x + band_w / 2))
            x += band_w + gap
    else:
        heights = [max((sizes[i][1] for i in lv), default=MIN_H) for lv in levels]
        sum_h = sum(heights)
        gap = 110.0
        if is_vertical and n > 1 and sum_h + gap * (n - 1) < region.h:
            gap = min(200.0, (region.h - sum_h) / max(1, n))
        total = sum_h + gap * max(0, n - 1)
        if total > region.h and n > 1:
            gap = max(44.0, (region.h - sum_h) / (n - 1))
            total = sum_h + gap * (n - 1)
        y = region.y + max(0.0, (region.h - total) / 2)
        for lv, band_h in zip(levels, heights, strict=False):
            placed.update(_place_row(lv, sizes, region, y + band_h / 2))
            y += band_h + gap
    return placed


def _ring(ids, sizes, region: Region, center_first: bool = False) -> dict:
    """Nodes evenly around an ellipse — cycles, and hubs (first node centered)."""
    placed = {}
    spokes = list(ids)
    if center_first and spokes:
        hub = spokes.pop(0)
        w, h = sizes[hub]
        placed[hub] = (region.cx - w / 2, region.cy - h / 2, w, h)
    n = len(spokes)
    if n == 0:
        return placed
    biggest_w = max(sizes[i][0] for i in spokes)
    biggest_h = max(sizes[i][1] for i in spokes)
    rx = max(200.0, region.w / 2 - biggest_w / 2)
    ry = max(150.0, region.h / 2 - biggest_h / 2)
    # Start at the top and go clockwise, so a cycle reads the way a clock does.
    for k, nid in enumerate(spokes):
        ang = -math.pi / 2 + 2 * math.pi * k / n
        w, h = sizes[nid]
        placed[nid] = (
            region.cx + rx * math.cos(ang) - w / 2,
            region.cy + ry * math.sin(ang) - h / 2,
            w,
            h,
        )
    return placed


def _grid(ids, sizes, region: Region, cols: int = 0) -> dict:
    n = len(ids)
    if n == 0:
        return {}
    cols = cols or max(1, round(math.sqrt(n * region.w / max(1.0, region.h))))
    cols = min(cols, n)
    rows = [ids[i : i + cols] for i in range(0, n, cols)]
    heights = [max(sizes[i][1] for i in r) for r in rows]
    gap_y = 80.0
    total_h = sum(heights) + gap_y * max(0, len(rows) - 1)
    if total_h > region.h and len(rows) > 1:
        gap_y = max(28.0, (region.h - sum(heights)) / (len(rows) - 1))
        total_h = sum(heights) + gap_y * (len(rows) - 1)
    y = region.cy - total_h / 2
    placed = {}
    for row, band_h in zip(rows, heights, strict=False):
        placed.update(_place_row(row, sizes, region, y + band_h / 2))
        y += band_h + gap_y
    return placed


def _tree(ids, pairs, sizes, region: Region) -> dict:
    """Parent above, children spread beneath — a real hierarchy, not a column."""
    children: dict[str, list[str]] = {nid: [] for nid in ids}
    has_parent: set[str] = set()
    for src, dst in pairs:
        if src in children and dst in children and src != dst and dst not in has_parent:
            children[src].append(dst)
            has_parent.add(dst)
    roots = [nid for nid in ids if nid not in has_parent] or [ids[0]]

    levels: list[list[str]] = []
    seen: set[str] = set()
    level = roots
    while level:
        keep = [n for n in level if n not in seen]
        if not keep:
            break
        seen.update(keep)
        levels.append(keep)
        nxt: list[str] = []
        for nid in keep:
            nxt.extend(children[nid])
        level = nxt
    orphans = [nid for nid in ids if nid not in seen]
    if orphans:
        levels.append(orphans)
    down = _layered(levels, sizes, region, horizontal=False)
    # A deep, narrow tree (five levels of a trie, a shortest-path chain) does
    # not fit top-down in a wide frame: it had to shrink until its labels
    # barely fit. Lay it out left-to-right instead, root on the left like a
    # file tree, when that keeps it clearly bigger. A tree that fits top-down
    # is never turned.
    s_down = _fit_scale(down, region)
    if s_down < 1.0:
        across = _layered(levels, sizes, region, horizontal=True)
        if _fit_scale(across, region) > s_down * 1.15:
            return across
    return down


def _fit_scale(placed: dict, region: Region) -> float:
    """How much `placed` must scale to fit `region` (below 1 = it overflows)."""
    if not placed:
        return 1.0
    x0 = min(v[0] for v in placed.values())
    y0 = min(v[1] for v in placed.values())
    x1 = max(v[0] + v[2] for v in placed.values())
    y1 = max(v[1] + v[3] for v in placed.values())
    return min(region.w / max(x1 - x0, 1.0), region.h / max(y1 - y0, 1.0))


def _compare(ids, nodes_by_id, sizes, region: Region) -> dict:
    """Two columns — the side-by-side an author means by 'before vs after'.

    Explicit `node["side"]` ("left"/"right") wins; otherwise the list splits in
    half, which is what a two-option comparison looks like when written out.
    """
    left: list[str] = []
    right: list[str] = []
    for nid in ids:
        side = str(nodes_by_id[nid].get("side") or "").lower()
        if side in ("l", "left", "a", "before"):
            left.append(nid)
        elif side in ("r", "right", "b", "after"):
            right.append(nid)
    if not left and not right:
        half = (len(ids) + 1) // 2
        left, right = ids[:half], ids[half:]
    else:
        rest = [n for n in ids if n not in left and n not in right]
        for i, nid in enumerate(rest):
            (left if i % 2 == 0 else right).append(nid)
    placed = {}
    quarter = region.w / 4
    if left:
        placed.update(_place_column(left, sizes, region, region.x + quarter))
    if right:
        placed.update(_place_column(right, sizes, region, region.x + 3 * quarter))
    return placed


def layout_nodes(
    nodes: list,
    edges: list,
    layout: str = "auto",
    direction: str = "LR",
    frame=(FRAME_W, FRAME_H),
    has_title: bool = False,
) -> list:
    """Place every node, returning new node dicts with x/y/w/h filled in.

    A node that already carries BOTH `x` and `y` keeps them — hand-placed
    diagrams must keep rendering exactly as they were authored. Everything else
    is placed by `layout`, which is the whole point: the author says what kind
    of picture this is and never computes a pixel.
    """
    nodes = [dict(n) for n in nodes or []]
    if not nodes:
        return nodes
    for i, n in enumerate(nodes):
        if not str(n.get("id") or ""):
            n["id"] = f"n{i}"
    ids = [str(n["id"]) for n in nodes]
    by_id = {str(n["id"]): n for n in nodes}
    pairs = [(s, d) for s, d in edge_pairs(edges) if s in by_id and d in by_id]

    sizes: dict[str, tuple[float, float]] = {}
    for n in nodes:
        shape = normalize_shape(n.get("shape"))
        aw, ah = auto_size(wrap_label(n.get("label") or ""), shape)
        # An explicit w/h is a floor, never a ceiling: honour an author asking
        # for a bigger box, but never shrink below what the label needs.
        sizes[str(n["id"])] = (max(aw, float(n.get("w") or 0)), max(ah, float(n.get("h") or 0)))

    pinned = {str(n["id"]) for n in nodes if "x" in n and "y" in n}
    if len(pinned) == len(ids):
        return nodes

    region = content_region(frame, has_title)
    kind = (layout or "auto").lower().strip()
    if kind == "matrix":
        kind = "grid"

    is_vertical = region.h > region.w * 1.2
    if kind == "cycle":
        placed = _ring(ids, sizes, region)
    elif kind == "hub":
        placed = _ring(ids, sizes, region, center_first=True)
    elif kind == "grid":
        placed = _grid(ids, sizes, region)
    elif kind == "tree":
        placed = _tree(ids, pairs, sizes, region)
    elif kind == "compare":
        placed = _compare(ids, by_id, sizes, region)
    elif kind == "timeline":
        placed = (
            _place_column(ids, sizes, region, region.cx)
            if is_vertical
            else _place_row(ids, sizes, region, region.cy)
        )
    elif kind == "layers":
        placed = _layered([[i] for i in ids], sizes, region, horizontal=False)
    elif kind == "flow":
        placed = _layered(
            _rank_nodes(ids, pairs) if pairs else [[i] for i in ids],
            sizes,
            region,
            horizontal=not is_vertical,
        )
    else:  # auto
        levels = _rank_nodes(ids, pairs) if pairs else []
        if not levels or len(levels) == 1:
            placed = (
                _grid(ids, sizes, region)
                if len(ids) > 3
                else _place_row(ids, sizes, region, region.cy)
            )
        else:
            placed = _layered(
                levels, sizes, region, horizontal=direction.upper() not in ("TD", "TB")
            )

    placed = _fill_region(placed, region)

    for n in nodes:
        nid = str(n["id"])
        if nid in pinned or nid not in placed:
            n.setdefault("w", sizes[nid][0])
            n.setdefault("h", sizes[nid][1])
            continue
        x, y, w, h = placed[nid]
        n["x"], n["y"], n["w"], n["h"] = round(x), round(y), round(w), round(h)
    return nodes


#: Cap on the fill-to-region upscale. Past this a two-node diagram turns into
#: two billboards, which reads as a mistake rather than as emphasis.
MAX_UPSCALE = 1.45


def _fill_region(placed: dict, region: Region) -> dict:
    """Scale a placed diagram to the space it was given, then recenter: grow a
    small one (capped), shrink one that does not fit.

    Layouts space nodes by fixed gaps, so a small diagram used to sit in a thin
    band with roughly half the frame empty around it — readable on a monitor
    while editing, thin on a phone. This scales the whole arrangement (positions
    AND boxes, so proportions hold) until it meets an edge.
    """
    if not placed:
        return placed
    x0 = min(v[0] for v in placed.values())
    y0 = min(v[1] for v in placed.values())
    x1 = max(v[0] + v[2] for v in placed.values())
    y1 = max(v[1] + v[3] for v in placed.values())
    bw, bh = x1 - x0, y1 - y0
    if bw <= 1 or bh <= 1:
        return placed
    # A single node IS the diagram, so let it fill: the usual cap exists to
    # stop a two-node diagram becoming two billboards, which cannot happen here.
    is_vertical = region.h > region.w * 1.2
    cap = 2.4 if len(placed) == 1 else (1.95 if is_vertical else MAX_UPSCALE)
    # Shrink as well as grow: a layout wider or taller than its region (a deep
    # tree of circles, a long flow) used to be returned as-is and ran off the
    # bottom or the side of the frame, hiding whole nodes from the viewer.
    scale = min(region.w / bw, region.h / bh, cap)
    if abs(scale - 1.0) <= 0.001:
        return placed
    bcx, bcy = (x0 + x1) / 2, (y0 + y1) / 2
    return {
        nid: (
            region.cx + (x - bcx) * scale - w * scale / 2,
            region.cy + (y - bcy) * scale - h * scale / 2,
            w * scale,
            h * scale,
        )
        for nid, (x, y, w, h) in (
            (k, (v[0] + v[2] / 2, v[1] + v[3] / 2, v[2], v[3])) for k, v in placed.items()
        )
    }


# ---------------------------------------------------------------------------
# Reveal order
# ---------------------------------------------------------------------------


def reveal_order(
    nodes: list,
    edges: list,
    layout: str = "auto",
) -> tuple[dict[str, int], dict[int, int]]:
    """A sequence number per node id and per edge index, for the animation.

    Every diagram used to animate the same way — title, then every node in JSON
    order, then every arrow, then the annotations — regardless of what the
    picture was. That reads as a list being populated, not as an idea being
    built: a pipeline's arrows all appeared after its last stage, so the thing
    the viewer is being walked through arrived last.

    Interleaving by the layout's own reading order fixes it, and costs nothing:
    a flow builds stage by stage with each arrow arriving between the two boxes
    it joins, a tree grows a level at a time, a cycle goes around the ring.

    Returns `(node_seq, edge_seq)`; the caller stable-sorts its animation steps
    by these, so anything not covered keeps the order it was built in.
    """
    ids = [str(n.get("id")) for n in nodes or [] if isinstance(n, dict)]
    if not ids:
        return {}, {}
    index = {nid: i for i, nid in enumerate(ids)}
    pairs = [(s, d) for s, d in edge_pairs(edges) if s in index and d in index]
    kind = (layout or "auto").lower().strip()

    if kind == "cycle":
        # Around the ring: node, its outgoing edge, the next node, and so on.
        rank_of = {nid: i for i, nid in enumerate(ids)}
    elif kind in ("auto", "flow", "tree", "layers") and pairs:
        levels = _rank_nodes(ids, pairs)
        rank_of = {nid: r for r, level in enumerate(levels) for nid in level}
    else:
        # No reading order to speak of (grid, compare, timeline, an edgeless
        # diagram): keep it flat, nodes then edges, as before.
        return ({nid: 0 for nid in ids}, {i: 1 for i in range(len(edge_pairs(edges)))})

    node_seq = {nid: rank_of.get(nid, 0) * 2 for nid in ids}
    # An edge belongs to the beat between its two ranks, so it lands after the
    # node it leaves and before the node it reaches.
    edge_seq = {}
    for i, (src, _dst) in enumerate(edge_pairs(edges)):
        edge_seq[i] = rank_of.get(src, 0) * 2 + 1 if src in rank_of else 1
    return node_seq, edge_seq


# ---------------------------------------------------------------------------
# Edge routing
# ---------------------------------------------------------------------------

#: Clearance kept between an arrow and any node box it is not attached to.
CLEARANCE = 26.0
#: Perpendicular separation between two edges joining the same pair of nodes.
PARALLEL_GAP = 70.0


def border_point(box: Box, toward: tuple[float, float]) -> tuple[float, float]:
    """Where a line from the box's center toward `toward` leaves the shape.

    Shape-aware on purpose. Every shape used to be clipped as a rectangle, so an
    arrow into a circle stopped at the bounding box corner — visibly short of
    the outline — and an arrow into a diamond overshot into the node.
    """
    cx, cy = box.cx, box.cy
    dx, dy = toward[0] - cx, toward[1] - cy
    if abs(dx) < 1e-9 and abs(dy) < 1e-9:
        return cx, cy
    rx, ry = box.w / 2, box.h / 2
    shape = box.shape

    if shape in ("circle", "ellipse", "blob", "ring", "donut"):
        # Ellipse: scale the ray until it satisfies (x/rx)^2 + (y/ry)^2 = 1.
        denom = math.hypot(dx / rx, dy / ry)
        t = 1.0 / denom if denom > 1e-9 else 0.0
    elif shape in ("diamond", "decision", "rhombus"):
        # Rhombus: |x|/rx + |y|/ry = 1.
        denom = abs(dx) / rx + abs(dy) / ry
        t = 1.0 / denom if denom > 1e-9 else 0.0
    elif shape in ("triangle", "hexagon", "pentagon", "octagon", "star"):
        # Regular-ish polygons sit between their inscribed and circumscribed
        # ellipse; splitting the difference beats both extremes visibly.
        denom = math.hypot(dx / rx, dy / ry)
        t = (1.0 / denom if denom > 1e-9 else 0.0) * 0.94
    else:  # rectangle, and everything drawn inside one
        sx = rx / abs(dx) if abs(dx) > 1e-9 else float("inf")
        sy = ry / abs(dy) if abs(dy) > 1e-9 else float("inf")
        t = min(sx, sy)
    return cx + dx * t, cy + dy * t


def _seg_hits_box(p0, p1, box: Box) -> bool:
    """Does segment p0->p1 pass through the box? (Liang-Barsky slab test)"""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - box.x), (dx, box.x1 - x0), (-dy, y0 - box.y), (dy, box.y1 - y0)):
        if abs(p) < 1e-9:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return False
            t0 = max(t0, r)
        else:
            if r < t0:
                return False
            t1 = min(t1, r)
    return t0 <= t1


def _path_hits(points, boxes) -> bool:
    return any(
        _seg_hits_box(points[i], points[i + 1], b) for i in range(len(points) - 1) for b in boxes
    )


def _quad(p0, ctrl, p2, steps: int = 14) -> list[tuple[float, float]]:
    """Quadratic bezier sampled into a polyline."""
    out = []
    for i in range(steps + 1):
        t = i / steps
        u = 1 - t
        out.append(
            (
                u * u * p0[0] + 2 * u * t * ctrl[0] + t * t * p2[0],
                u * u * p0[1] + 2 * u * t * ctrl[1] + t * t * p2[1],
            )
        )
    return out


def self_loop(box: Box, size: float = 0.0, headroom: float = 1e9) -> list[tuple[float, float]]:
    """A loop leaving one side of a node and coming back into it.

    A self-edge used to produce a zero-length arrow that drew nothing at all,
    while its label was still placed — so a retry loop showed up as a caption
    floating over empty space.

    `headroom` is how much clear space sits above the node. The loop goes above
    when it fits and below when it doesn't, because a node near the top of the
    frame would otherwise throw its loop into the title band.
    """
    r = size or max(70.0, min(box.w, box.h) * 0.62)
    need = r * 1.9
    up = headroom >= need
    edge_y = box.y if up else box.y1
    lift = edge_y - need if up else edge_y + need
    start = (box.cx - box.w * 0.22, edge_y)
    end = (box.cx + box.w * 0.22, edge_y)
    peak = (box.cx, lift - r * 0.15 if up else lift + r * 0.15)
    return (
        _quad(start, (start[0] - r * 0.9, lift), peak, 8)
        + _quad(peak, (end[0] + r * 0.9, lift), end, 8)[1:]
    )


def route_edge(
    src: Box,
    dst: Box,
    obstacles: list[Box],
    *,
    sibling_index: int = 0,
    sibling_count: int = 1,
    top_limit: float = 0.0,
) -> list[tuple[float, float]]:
    """Points from the source border to the target border, avoiding obstacles.

    Three things the old straight center-to-center line got wrong:

    * it drove straight THROUGH any node standing between the two endpoints,
      striking a line across that node's label;
    * two edges joining the same pair (A->B and B->A) landed on the identical
      line and read as one double-headed arrow;
    * a self-edge collapsed to zero length and drew nothing.

    A straight line is still used whenever it is clear — it is the most readable
    option and most edges get it. Only a blocked or doubled edge is bowed.
    """
    if src is dst:
        return self_loop(src, headroom=src.y - top_limit)

    others = [b for b in obstacles if b is not src and b is not dst]
    start = border_point(src, (dst.cx, dst.cy))
    end = border_point(dst, (src.cx, src.cy))

    # Fan parallel edges apart before anything else, so A->B and B->A separate
    # even when both are otherwise unobstructed.
    offset = 0.0
    if sibling_count > 1:
        offset = (sibling_index - (sibling_count - 1) / 2.0) * PARALLEL_GAP
        # The perpendicular is derived from THIS edge's direction, so it points
        # the opposite way for A->B and B->A. Without canonicalising, the two
        # offsets cancel that flip out and both edges bow to the same side —
        # which is the overlap the fan exists to prevent. Order the pair by
        # position so both members of a pair agree on which side is "positive".
        if (src.cx, src.cy) > (dst.cx, dst.cy):
            offset = -offset

    vx, vy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(vx, vy)
    if length < 1e-6:
        return self_loop(src, headroom=src.y - top_limit)
    px, py = -vy / length, vx / length  # unit perpendicular

    blockers = [b.inflated(CLEARANCE) for b in others]
    if abs(offset) < 1e-6 and not _path_hits([start, end], blockers):
        return [start, end]

    mid = ((start[0] + end[0]) / 2, (start[1] + end[1]) / 2)
    # Try increasing bows, on the offset side first, then the other.
    bows = [offset] if abs(offset) > 1e-6 else []
    for step in (1.0, 1.8, 2.7, 3.8):
        lift = max(CLEARANCE * 2.4, length * 0.18) * step
        bows.extend([offset + lift, offset - lift])
    for bow in bows:
        ctrl = (mid[0] + px * bow * 2.0, mid[1] + py * bow * 2.0)
        pts = _quad(border_point(src, ctrl), ctrl, border_point(dst, ctrl))
        if not _path_hits(pts, blockers):
            return pts
    # Nothing was clear; the least-bad bow still beats a line through a label.
    last = bows[-1] if bows else CLEARANCE
    ctrl = (mid[0] + px * last * 2.0, mid[1] + py * last * 2.0)
    return _quad(border_point(src, ctrl), ctrl, border_point(dst, ctrl))


def sibling_groups(edges: list) -> list[tuple[int, int]]:
    """For each edge, its index within its node pair and that pair's size.

    The pair is unordered, so A->B and B->A count as siblings and get fanned
    apart instead of being drawn on top of each other.
    """
    pairs = edge_pairs(edges)
    groups: dict[tuple[str, str], list[int]] = {}
    for i, (a, b) in enumerate(pairs):
        groups.setdefault((a, b) if a <= b else (b, a), []).append(i)
    out = [(0, 1)] * len(pairs)
    for members in groups.values():
        for k, i in enumerate(members):
            out[i] = (k, len(members))
    return out


def path_midpoint(points) -> tuple[float, float]:
    """The point halfway ALONG a routed path, for anchoring its label.

    Labels used to be placed from the straight midpoint of the two endpoints,
    which is nowhere near the arrow once the arrow bows around an obstacle.
    """
    if not points:
        return (0.0, 0.0)
    if len(points) == 1:
        return points[0]
    spans = [math.dist(points[i], points[i + 1]) for i in range(len(points) - 1)]
    half = sum(spans) / 2
    run = 0.0
    for i, span in enumerate(spans):
        if run + span >= half:
            t = (half - run) / span if span > 1e-9 else 0.0
            p0, p1 = points[i], points[i + 1]
            return (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
        run += span
    return points[-1]
