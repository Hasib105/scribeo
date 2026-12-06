"""Layout and edge routing — the parts that used to only be checkable by eye.

Every case here is a defect that shipped in rendered videos: a title running off
both edges, an arrow drawn through the middle of a node's label, two opposite
edges collapsed onto one line, a self-edge that drew nothing, and every diagram
coming out as the same single row of boxes.
"""

import pytest

from scribeo import diagram_layout as dl


def _boxes(nodes):
    return [dl.box_of(n) for n in nodes]


def _overlap(a: dl.Box, b: dl.Box) -> bool:
    return a.x < b.x1 and a.x1 > b.x and a.y < b.y1 and a.y1 > b.y


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


def test_long_label_wraps_instead_of_staying_one_line():
    lines = dl.wrap_label("Incoming HTTP Request Handler")
    assert len(lines) > 1
    assert all(len(ln) <= dl.WRAP_CHARS for ln in lines)
    # Wrapping must never lose words — the label is the content.
    assert " ".join(lines).split() == "Incoming HTTP Request Handler".split()


def test_wrap_keeps_every_word_even_past_the_line_cap():
    text = " ".join(f"word{i}" for i in range(30))
    lines = dl.wrap_label(text)
    assert len(lines) <= dl.MAX_LINES
    assert " ".join(lines).split() == text.split()


def test_explicit_newlines_win_over_wrapping():
    assert dl.wrap_label("Read\nWrite") == ["Read", "Write"]


def test_box_grows_to_fit_its_label():
    narrow = dl.auto_size(dl.wrap_label("Hi"))
    wide = dl.auto_size(dl.wrap_label("Authentication Middleware"))
    assert wide[0] > narrow[0] or wide[1] > narrow[1]


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


def test_edges_produce_ranks_not_one_row():
    """The core repetitiveness bug: everything came out on a single line."""
    nodes = [{"id": c, "label": c} for c in "abcd"]
    edges = [{"from": "a", "to": "c"}, {"from": "b", "to": "c"}, {"from": "c", "to": "d"}]
    placed = dl.layout_nodes(nodes, edges, "auto")
    ys = {n["y"] for n in placed}
    xs = {n["x"] for n in placed}
    assert len(ys) > 1, "fan-in collapsed onto one row"
    assert len(xs) > 1, "ranks collapsed onto one column"
    # a and b are the same rank, so they share a column and differ in y.
    by = {n["id"]: n for n in placed}
    assert by["a"]["x"] == by["b"]["x"]
    assert by["a"]["y"] != by["b"]["y"]
    assert by["c"]["x"] > by["a"]["x"]


@pytest.mark.parametrize("kind", dl.LAYOUTS)
def test_every_layout_places_nodes_on_frame_without_overlap(kind):
    nodes = [{"id": f"n{i}", "label": f"Node {i}"} for i in range(6)]
    edges = [{"from": f"n{i}", "to": f"n{i + 1}"} for i in range(5)]
    placed = dl.layout_nodes(nodes, edges, kind, has_title=True)
    boxes = _boxes(placed)
    for i, a in enumerate(boxes):
        for b in boxes[i + 1 :]:
            assert not _overlap(a, b), f"{kind}: nodes overlap"
        assert a.x >= -1 and a.y >= -1
        assert a.x1 <= dl.FRAME_W + 1 and a.y1 <= dl.FRAME_H + 1


def test_title_band_is_kept_clear():
    nodes = [{"id": f"n{i}", "label": f"N{i}"} for i in range(4)]
    placed = dl.layout_nodes(nodes, [], "grid", has_title=True)
    assert min(n["y"] for n in placed) >= dl.MARGIN + dl.TITLE_BAND


def test_hand_placed_nodes_are_left_exactly_where_the_author_put_them():
    nodes = [
        {"id": "a", "label": "A", "x": 11, "y": 22, "w": 33, "h": 44},
        {"id": "b", "label": "B", "x": 55, "y": 66, "w": 77, "h": 88},
    ]
    placed = dl.layout_nodes(nodes, [], "cycle")
    assert [(n["x"], n["y"], n["w"], n["h"]) for n in placed] == [
        (11, 22, 33, 44),
        (55, 66, 77, 88),
    ]


def test_a_cycle_in_the_edges_does_not_hang_the_ranker():
    nodes = [{"id": c, "label": c} for c in "abc"]
    edges = [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}, {"from": "c", "to": "a"}]
    placed = dl.layout_nodes(nodes, edges, "flow")
    assert len(placed) == 3


def test_layout_survives_edges_naming_unknown_nodes():
    nodes = [{"id": "a", "label": "A"}]
    placed = dl.layout_nodes(nodes, [{"from": "a", "to": "ghost"}], "auto")
    assert len(placed) == 1 and "x" in placed[0]


# ---------------------------------------------------------------------------
# Routing
# ---------------------------------------------------------------------------


def test_arrow_detours_around_a_node_standing_between_its_ends():
    a = dl.Box(100, 500, 180, 100)
    mid = dl.Box(860, 500, 180, 100)
    b = dl.Box(1620, 500, 180, 100)
    pts = dl.route_edge(a, b, [a, mid, b])
    assert len(pts) > 2, "still a straight line through the middle node"
    blocked = mid.inflated(dl.CLEARANCE)
    assert not dl._path_hits(pts, [blocked]), "route still crosses the node"


def test_a_clear_edge_stays_a_straight_line():
    a = dl.Box(100, 500, 180, 100)
    b = dl.Box(900, 500, 180, 100)
    assert len(dl.route_edge(a, b, [a, b])) == 2


def test_opposite_edges_do_not_land_on_the_same_line():
    a = dl.Box(200, 500, 180, 100)
    b = dl.Box(1400, 500, 180, 100)
    fan = dl.sibling_groups([{"from": "a", "to": "b"}, {"from": "b", "to": "a"}])
    assert fan == [(0, 2), (1, 2)]
    ab = dl.route_edge(a, b, [a, b], sibling_index=0, sibling_count=2)
    ba = dl.route_edge(b, a, [a, b], sibling_index=1, sibling_count=2)
    # Compare where each passes the horizontal middle: they must differ.
    assert abs(dl.path_midpoint(ab)[1] - dl.path_midpoint(ba)[1]) > 20


def test_self_edge_draws_a_real_loop():
    a = dl.Box(400, 500, 200, 200)
    pts = dl.route_edge(a, a, [a])
    assert len(pts) > 2
    assert max(abs(p[0] - a.cx) for p in pts) > 10, "loop has no extent"


def test_self_loop_flips_below_when_there_is_no_room_above():
    high = dl.Box(400, 250, 200, 200)
    above = dl.route_edge(dl.Box(400, 700, 200, 200), dl.Box(400, 700, 200, 200), [], top_limit=240)
    below = dl.route_edge(high, high, [], top_limit=240)
    assert min(p[1] for p in above) < 700, "roomy node should loop upward"
    assert max(p[1] for p in below) > high.y1, "cramped node should loop downward"


@pytest.mark.parametrize("shape", ["circle", "diamond", "box", "hexagon"])
def test_border_point_lands_on_the_shape_not_its_bounding_box(shape):
    box = dl.Box(0, 0, 200, 200, shape)
    px, py = dl.border_point(box, (1000, box.cy))  # straight out to the right
    assert abs(py - box.cy) < 1e-6
    # On the center line every shape reaches its right edge, give or take the
    # deliberate inset the polygon approximation applies.
    assert 0.9 <= (px - box.cx) / (box.w / 2) <= 1.0

    # On the diagonal a circle or diamond must stop well short of the box
    # corner — clipping every shape as a rectangle is what left an arrow into
    # a circle visibly detached from the outline.
    dx, dy = dl.border_point(box, (1000, 1000))
    corner_dist = ((box.x1 - box.cx) ** 2 + (box.y1 - box.cy) ** 2) ** 0.5
    got = ((dx - box.cx) ** 2 + (dy - box.cy) ** 2) ** 0.5
    if shape in ("circle", "diamond"):
        assert got < corner_dist - 1
    else:
        assert got <= corner_dist + 1e-6


def test_path_midpoint_follows_the_curve_not_the_endpoints():
    pts = [(0.0, 0.0), (50.0, 100.0), (100.0, 0.0)]
    _, my = dl.path_midpoint(pts)
    assert my > 50, "midpoint ignored the bow"


# ---------------------------------------------------------------------------
# Catalog sync
# ---------------------------------------------------------------------------


def test_catalog_layouts_all_exist_in_the_renderer():
    """The prompt advertises these names; an unimplemented one silently falls
    back to `auto`, so the LLM would be told about an arrangement it can't get.
    """
    from scribeo import catalog

    unknown = [n for n in catalog.LAYOUT_NAMES if n not in dl.LAYOUTS]
    assert not unknown, f"catalog advertises layouts diagram_layout lacks: {unknown}"


def test_every_advertised_layout_actually_arranges_differently():
    """Two layouts that place nodes identically are one layout with two names.

    The graph has to BRANCH to tell them apart: on a straight chain a tree is a
    degenerate one-node-per-level tree, which is genuinely the same picture as
    `layers`, and the two agreeing there is correct rather than a defect.
    """
    from scribeo import catalog

    nodes = [{"id": f"n{i}", "label": f"N{i}"} for i in range(5)]
    edges = [
        {"from": "n0", "to": "n1"},
        {"from": "n0", "to": "n2"},
        {"from": "n1", "to": "n3"},
        {"from": "n1", "to": "n4"},
    ]
    seen: dict[tuple, str] = {}
    for name in catalog.LAYOUT_NAMES:
        placed = dl.layout_nodes(nodes, edges, name)
        key = tuple(sorted((n["x"], n["y"]) for n in placed))
        if key in seen and seen[key] != "auto" and name != "auto":
            raise AssertionError(f"{name!r} places identically to {seen[key]!r}")
        seen.setdefault(key, name)


def test_round_shapes_get_a_bigger_box_than_a_rectangle_for_the_same_label():
    """A circle only offers its full width along the center line, so sizing it
    like a rectangle spilled the label out over the outline on both sides."""
    lines = dl.wrap_label("Callbacks")
    box_w, _ = dl.auto_size(lines, "box")
    for shape in ("circle", "diamond", "triangle"):
        w, _h = dl.auto_size(lines, shape)
        assert w > box_w, f"{shape} sized like a rectangle"


def test_a_circle_box_is_square_so_its_diameter_covers_the_label():
    """The renderer takes a circle's radius from min(w, h), so a wide-but-short
    box draws a small circle and the label overflows it on both sides."""
    w, h = dl.auto_size(dl.wrap_label("Callbacks"), "circle")
    assert w == h, "circle box is not square"
    # min(w, h) is the diameter, and it has to clear the text it contains.
    assert min(w, h) > len("Callbacks") * dl.CHAR_W


# ---------------------------------------------------------------------------
# reveal
# ---------------------------------------------------------------------------


def test_reveal_all_collapses_the_animation_into_one_beat():
    """`reveal` was threaded from the script to `make_diagram_clip` and then
    dropped, so the field did nothing for diagrams."""
    from scribeo import manim_engine as me

    steps = [("write", object(), 1.0) for _ in range(9)]
    assert len(me._beats(steps, "all")) == 1
    assert len(me._beats(steps, "progressive")) > 1
    assert sum(len(b) for b in me._beats(steps, "all")) == 9
    assert sum(len(b) for b in me._beats(steps, "progressive")) == 9


def test_reveal_changes_the_cache_key_so_variants_cannot_share_a_clip():
    from scribeo import manim_engine as me

    base = {"nodes": [{"id": "a", "label": "A"}], "edges": []}
    with_all = {**base, "reveal": "all"}
    assert me._cache_key(base, 5.0, "T", 15) != me._cache_key(with_all, 5.0, "T", 15)


def test_glyph_shapes_are_sized_by_their_glyph_not_their_label():
    """A star and an atom in the same rank must carry the same visual weight.

    Sizing them from label text gave a 512px star next to a 96px-tall atom,
    because a glyph's footprint has nothing to do with how long its caption is.
    """
    big = dl.auto_size(dl.wrap_label("White Sunlight"), "star")
    small = dl.auto_size(dl.wrap_label("Air"), "atom")
    assert big == small == (dl.ICON_W, dl.ICON_H)


def test_wave_and_star_caption_below_instead_of_centering_on_themselves():
    from scribeo import manim_engine as me

    for shape in ("wave", "star"):
        assert shape not in me.CONTAINER_SHAPES


def test_a_dashed_straight_edge_actually_renders_dashed():
    """`style: "dashed"` was honoured only on routed (curved) edges. A straight
    edge took the Arrow fast path, which draws one solid stroke, so the style
    was silently dropped for the common case."""
    pytest.importorskip("manim")
    from manim import DashedVMobject

    from scribeo import manim_engine as me

    diagram = {
        "layout": "layers",
        "nodes": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "edges": [{"from": "a", "to": "b", "style": "dashed"}],
    }
    scene_cls = me._build_scene_class(diagram, "T", 4.0)
    captured = []

    class Probe(scene_cls):  # type: ignore[valid-type,misc]
        def play(self, *anims, **kw):
            captured.extend(anims)

        def wait(self, *a, **kw):
            pass

    Probe().construct()

    def walk(mob):
        yield mob
        for child in getattr(mob, "submobjects", []) or []:
            yield from walk(child)

    mobs = [
        m
        for anim in captured
        for target in getattr(anim, "animations", [anim])
        for m in walk(getattr(target, "mobject", target))
    ]
    assert any(isinstance(m, DashedVMobject) for m in mobs), "edge rendered solid"


# ---------------------------------------------------------------------------
# Reveal order
# ---------------------------------------------------------------------------


def test_a_flow_reveals_stage_by_stage_not_all_nodes_then_all_arrows():
    """The old order drew every box, then every arrow — so a pipeline's arrows
    all arrived after its last stage, and the walk-through arrived last."""
    nodes = [{"id": c} for c in "abc"]
    edges = [{"from": "a", "to": "b"}, {"from": "b", "to": "c"}]
    nseq, eseq = dl.reveal_order(nodes, edges, "flow")
    # Each arrow lands between the two nodes it joins.
    assert nseq["a"] < eseq[0] < nseq["b"] < eseq[1] < nseq["c"]


def test_a_fan_in_reveals_both_sources_together():
    nodes = [{"id": c} for c in "abc"]
    edges = [{"from": "a", "to": "c"}, {"from": "b", "to": "c"}]
    nseq, _ = dl.reveal_order(nodes, edges, "auto")
    assert nseq["a"] == nseq["b"] < nseq["c"]


def test_a_cycle_reveals_around_the_ring():
    nodes = [{"id": c} for c in "abcd"]
    edges = [
        {"from": "a", "to": "b"},
        {"from": "b", "to": "c"},
        {"from": "c", "to": "d"},
        {"from": "d", "to": "a"},
    ]
    nseq, _ = dl.reveal_order(nodes, edges, "cycle")
    assert [nseq[c] for c in "abcd"] == sorted(nseq[c] for c in "abcd")
    assert len(set(nseq.values())) == 4, "ring nodes should not share a beat"


def test_a_layout_with_no_reading_order_stays_flat():
    """A grid or an edgeless diagram has no path to walk, so nodes-then-edges
    is still right and nothing should be interleaved."""
    nodes = [{"id": f"n{i}"} for i in range(4)]
    nseq, eseq = dl.reveal_order(nodes, [{"from": "n0", "to": "n1"}], "grid")
    assert set(nseq.values()) == {0}
    assert set(eseq.values()) == {1}


def test_reveal_order_survives_an_empty_or_cyclic_diagram():
    assert dl.reveal_order([], [], "flow") == ({}, {})
    nodes = [{"id": c} for c in "ab"]
    nseq, _ = dl.reveal_order(nodes, [{"from": "a", "to": "b"}, {"from": "b", "to": "a"}], "flow")
    assert len(nseq) == 2


# ---------------------------------------------------------------------------
# View chrome (manim_views)
# ---------------------------------------------------------------------------


def test_slide_highlight_reaches_the_listing_footer():
    """`slide.highlight` is in the schema, in the authoring guide, and set by
    three scripts in projects/ — but v4 stopped rendering it, so their
    narration referred to something that was not on screen."""
    from scribeo import manim_views

    captured = {}
    real = manim_views.build_listing_scene

    def spy(payload, title, duration, **kw):
        captured.update(payload)
        return real(payload, title, duration, **kw)

    manim_views.build_listing_scene = spy
    try:
        manim_views.build_slide_scene(
            {"title": "T", "bullets": ["a", "b"], "highlight": "the takeaway"}, "T", 5.0
        )
    finally:
        manim_views.build_listing_scene = real
    assert captured.get("footer") == "the takeaway"


# ---------------------------------------------------------------------------
# Everything on screen
# ---------------------------------------------------------------------------


def _bounds(nodes):
    return (
        min(n["x"] for n in nodes),
        min(n["y"] for n in nodes),
        max(n["x"] + n["w"] for n in nodes),
        max(n["y"] + n["h"] for n in nodes),
    )


def test_fill_region_shrinks_a_layout_that_does_not_fit():
    region = dl.Region(0, 0, 400, 300)
    placed = {"a": (-200.0, 0.0, 100.0, 50.0), "b": (700.0, 900.0, 100.0, 50.0)}
    out = dl._fill_region(placed, region)
    for x, y, w, h in out.values():
        assert region.x - 1e-6 <= x and x + w <= region.x + region.w + 1e-6
        assert region.y - 1e-6 <= y and y + h <= region.y + region.h + 1e-6


def _chain_tree(depth: int):
    nodes = [{"id": f"n{i}", "label": f"N{i}", "shape": "circle"} for i in range(depth)]
    edges = [{"from": f"n{i}", "to": f"n{i + 1}"} for i in range(depth - 1)]
    return nodes, edges


def test_deep_tree_turns_left_to_right_and_stays_on_screen():
    # Seven levels top-down cannot fit a 16:9 frame at a readable size.
    nodes, edges = _chain_tree(7)
    placed = dl.layout_nodes(nodes, edges, layout="tree", has_title=True)
    x0, y0, x1, y1 = _bounds(placed)
    assert x1 - x0 > y1 - y0, "a deep, narrow tree should be laid out across"
    assert x0 >= 0 and y0 >= 0 and x1 <= dl.FRAME_W and y1 <= dl.FRAME_H


def test_shallow_tree_stays_top_down():
    nodes = [{"id": i, "label": i} for i in "abc"]
    edges = [{"from": "a", "to": "b"}, {"from": "a", "to": "c"}]
    placed = {n["id"]: n for n in dl.layout_nodes(nodes, edges, layout="tree")}
    assert placed["a"]["y"] < placed["b"]["y"]


def test_every_layout_stays_inside_the_frame():
    nodes = [{"id": f"n{i}", "label": f"Service number {i}"} for i in range(14)]
    edges = [{"from": f"n{i}", "to": f"n{i + 1}"} for i in range(13)]
    for layout in ("flow", "tree", "ring", "grid", "layered"):
        for frame in ((dl.FRAME_W, dl.FRAME_H), (dl.FRAME_H, dl.FRAME_W)):
            placed = dl.layout_nodes(nodes, edges, layout=layout, frame=frame, has_title=True)
            x0, y0, x1, y1 = _bounds(placed)
            assert x0 >= -1e-6 and y0 >= -1e-6, (layout, frame)
            assert x1 <= frame[0] + 1e-6 and y1 <= frame[1] + 1e-6, (layout, frame)
