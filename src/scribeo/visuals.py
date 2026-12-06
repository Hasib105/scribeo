"""The registry that turns a node's `shape` into something drawable.

`shape` used to be a lookup into one table: ~100 hand-drawn Manim primitives,
and anything else silently became a box. That table is the right home for the
shapes a tutorial reaches for constantly, and a bad home for everything else —
covering chemistry, biology, electronics and astronomy by hand is a few hundred
more shapes at ~25 lines each, and the table can never be finished.

So `shape` is a resolver chain instead, tried in order:

    1. `manim_engine`'s drawn primitives   on-brand, offline, deterministic
    2. `plot`   -> plots.render_plot        curves: distributions, decay, titration
    3. `icon:*` -> icon_pack.resolve        ~338,000 Iconify glyphs, by concept
    4. the drawn fallback                   and it says so, rather than silently

The split matters. Parametric generators beat enumerated names wherever the
subject is parametric: no icon set contains "titration curve", because that is a
plot, and searching all 338,000 glyphs for it returns zero. Icons cover the long
tail of *things*; generators cover the long tail of *shapes of data*.

Everything a provider produces is content-hash cached under `.cache/visuals/`,
and every provider's version is folded into `version_key()` so the Manim clip
cache cannot serve a diagram drawn with a glyph that has since changed.
"""

from __future__ import annotations

from scribeo import domain_visuals, icon_pack, plots

#: Prefix -> provider. A shape with no prefix is a drawn primitive.
PROVIDERS = ("icon", "mol")
#: Providers spelled as a bare word, because their argument is a dict that
#: cannot fit in a shape string.
PROVIDER_WORDS = ("plot", "circuit")

#: A plot is a panel, not a glyph, so it gets a box sized like one.
PLOT_W, PLOT_H = 620, 440


def split(shape) -> tuple[str, str]:
    """`"icon:beaker"` -> `("icon", "beaker")`; `"plot"` -> `("plot", "")`.

    A shape that names no provider returns `("", shape)`, which is every
    hand-drawn primitive.
    """
    # A SMILES string is case-significant (`c` aromatic vs `C` aliphatic), so the
    # argument is NOT lowercased for `mol:`.
    raw = str(shape or "").strip()
    lowered = raw.lower()
    if lowered in PROVIDER_WORDS:
        return lowered, ""
    if lowered.startswith("mol:"):
        arg = raw[4:].strip()
        return ("mol", arg) if arg else ("", lowered)
    raw = lowered
    for prefix in PROVIDERS:
        if raw.startswith(prefix + ":"):
            arg = raw[len(prefix) + 1 :].strip()
            # An empty argument is NOT a provider shape. `catalog` takes the
            # same view, and the two have to agree: otherwise `icon:` fails
            # validation as an unknown shape and then the renderer still tries
            # to resolve a nameless glyph.
            if arg:
                return prefix, arg
            return "", raw
    return "", raw


def provider_of(shape) -> str:
    return split(shape)[0]


def is_provider_shape(shape) -> bool:
    return bool(provider_of(shape))


def version_key() -> list:
    """Folded into the Manim clip cache key by `manim_engine._cache_key`.

    Without this, changing the default icon set or a plot's styling would keep
    serving every cached clip drawn the old way — the same trap
    `RENDERER_VERSION` exists for.
    """
    return [
        icon_pack.PACK_VERSION,
        plots.PLOT_VERSION,
        domain_visuals.DOMAIN_VERSION,
        icon_pack.DEFAULT_SET,
    ]


def build(node: dict, mw: float, mh: float, stroke: str):
    """A Manim mobject for a provider-backed node, or None to fall through.

    Returning None rather than raising is deliberate: a cold network, an icon
    nobody has, or a typo in an expression must cost the node its glyph, not
    cost the render its life. The caller draws the plain shape instead.
    """
    provider, arg = split(node.get("shape"))
    if provider == "icon":
        return _icon(arg, mw, mh, stroke)
    if provider == "plot":
        return _plot(node.get("plot") or {}, mw, mh)
    if provider == "circuit":
        return _from_png(
            domain_visuals.render_circuit(node.get("circuit") or {}),
            mw,
            mh,
            "a 'circuit' node has no 'circuit' spec" if not node.get("circuit") else "",
        )
    if provider == "mol":
        return _from_png(domain_visuals.render_mol(arg), mw, mh, "")
    return None


def drawable(node: dict) -> bool:
    """Whether a provider-backed node will really get its picture.

    Cheap after the first call: icons resolve from the vendored set or the
    on-disk cache, and a SMILES string parses offline. A drawn primitive is
    always drawable.
    """
    provider, arg = split(node.get("shape"))
    if provider == "icon":
        return icon_pack.resolve(arg) is not None
    if provider == "mol":
        return domain_visuals.available("mol") and domain_visuals.parse_smiles(arg) is not None
    if provider == "circuit":
        return domain_visuals.available("circuit") and bool(node.get("circuit"))
    if provider == "plot":
        return bool(node.get("plot"))
    return True


def settle(diagram: dict) -> dict:
    """The diagram with every node that cannot get its picture turned into a
    plain labelled box, BEFORE layout and before the clip cache key.

    The fallback used to happen at draw time, after layout had already sized
    the node for a picture: a molecule with no rdkit became a large empty
    rectangle, its arrow stopping short in mid-air, and an unknown icon an
    empty box with its caption hanging underneath. Settling first gives the
    node a box sized for its label, with the label inside and arrows that meet
    it. Because the cache key is computed from the settled diagram, a clip
    drawn while offline is not reused once the picture becomes available.
    """
    nodes = diagram.get("nodes") or []
    if not any(isinstance(n, dict) and is_provider_shape(n.get("shape")) for n in nodes):
        return diagram
    out_nodes = []
    for n in nodes:
        if isinstance(n, dict) and is_provider_shape(n.get("shape")) and not drawable(n):
            shape = n.get("shape")
            print(f"[visuals] no picture for {shape!r} — drawing a labelled box")
            n = {k: v for k, v in n.items() if k not in ("plot", "circuit")}
            n["shape"] = "box"
            # An unlabelled icon node would become an empty box: name the
            # concept instead (icon:beaker -> "beaker").
            if not str(n.get("label") or "").strip():
                n["label"] = split(shape)[1] or str(n.get("id") or "")
        out_nodes.append(n)
    return {**diagram, "nodes": out_nodes}


def _from_png(path, mw: float, mh: float, complaint: str):
    if path is None:
        if complaint:
            print(f"[visuals] {complaint}")
        return None
    try:
        from manim import ImageMobject

        mob = ImageMobject(str(path))
    except Exception as exc:
        print(f"[visuals] {path.name} did not load ({exc})")
        return None
    return _fit(mob, mw, mh)


def _icon(name: str, mw: float, mh: float, stroke: str):
    path = icon_pack.resolve(name)
    if path is None:
        print(f"[visuals] no icon for {name!r} — drawing the plain shape")
        return None
    try:
        from manim import SVGMobject

        mob = SVGMobject(
            str(path), stroke_color=stroke, stroke_width=2.5, fill_color=stroke, fill_opacity=1.0
        )
    except Exception as exc:
        print(f"[visuals] icon {name!r} did not parse ({exc})")
        return None
    return _fit(mob, mw, mh)


def _plot(spec: dict, mw: float, mh: float):
    if not spec:
        print("[visuals] a 'plot' node has no 'plot' spec")
        return None
    path = plots.render_plot(spec)
    if path is None:
        return None
    try:
        from manim import ImageMobject

        mob = ImageMobject(str(path))
    except Exception as exc:
        print(f"[visuals] plot did not load ({exc})")
        return None
    return _fit(mob, mw, mh)


def _fit(mob, mw: float, mh: float):
    """Scale into the node's box, preserving aspect, never upscaling past it."""
    try:
        if mob.width > 1e-6 and mob.height > 1e-6 and mw > 0 and mh > 0:
            scale = min(mw / mob.width, mh / mob.height)
            if scale > 0:
                mob.scale(scale)
    except Exception:
        pass
    return mob
